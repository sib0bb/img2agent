"""Queue: the one place all generation goes through. It lives on disk; one job runs at a time.

Job states: awaiting_approval, queued, running, paused, finished, stopped.
When the engine starts again, waiting jobs stay paused; jobs an agent started without a window continue on their own.
If an epoch test holds the queue (lock), other jobs wait until the test is done.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from datetime import datetime
from itertools import islice
from typing import TYPE_CHECKING, Any, Callable

from img2agent import AppError, NotFound, models, planner
from img2agent import workflow as wf
from img2agent.i18n import _, n_
from img2agent.outputs import make_ref
from img2agent.comfy import CONNECTION, ComfyClient, ComfyError, JobResult, PREVIEW_METHOD, VALIDATION
from img2agent.locks import OrderedLock
from img2agent.lora_verify import UNKNOWN
from img2agent.planner import Plan

if TYPE_CHECKING:
    from img2agent.engine import Engine

log = logging.getLogger("engine")
WAITING, RUNNING, PAUSED, DONE, STOPPED, APPROVAL = (
    "queued", "running", "paused", "finished", "stopped", "awaiting_approval")
FINAL = (DONE, STOPPED, PAUSED)
#: Lock: 1 = this job holds the queue (epoch test), 2 = may run despite the lock (the user allowed it).
HOLD, FREE = 1, 2
PROGRESS_EVERY = 0.25
KEEP_JOBS = 400


class Queue:
    def __init__(self, m: "Engine") -> None:
        self.m, self.db = m, m.db
        self._wake = threading.Condition()
        self._closed = False
        self._thread: threading.Thread | None = None
        self._client: ComfyClient | None = None
        self.running: str = ""                     # id of the running job
        self._stop = ""                            # "" | "gentle" | "now" (for the running job)
        self._prompt_id = ""
        self._state_lock = OrderedLock("queue")

    @property
    def busy(self) -> bool:
        return bool(self.running)

    # --- Life cycle --------------------------------------------------------------------------

    def start(self) -> None:
        with self.db.write() as c:
            c.execute("UPDATE job_items SET status='waiting' WHERE status='running'")
            c.execute("UPDATE jobs SET status=CASE WHEN auto=1 THEN 'queued' ELSE 'paused' END, "
                      "message=CASE WHEN auto=1 THEN message ELSE ? END WHERE status IN ('running','queued')",
                      (_("The app was closed; you can resume where it stopped."),))
        self._thread = threading.Thread(target=self._loop, name="queue", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """A running image is not interrupted: ComfyUI finishes it and the next start takes the result from its history."""
        with self._wake:
            self._closed = True
            self._wake.notify_all()
        if self._thread:
            self._thread.join(timeout=3)

    def _poke(self) -> None:
        with self._wake:
            self._wake.notify_all()

    def has_work(self) -> bool:
        return self.busy or bool(self.db.value("SELECT 1 FROM jobs WHERE status='queued' LIMIT 1"))

    # --- Adding --------------------------------------------------------------------------------------

    def add(self, plan: Plan, source: str = "user", hold: bool = False, needs_approval: bool = False) -> str:
        if not plan.items:
            raise AppError(_("There are no images to generate."), code="empty")
        now = time.time()
        with self.db.write() as c:
            job_id = self._new_id()
            order = (self.db.value("SELECT MAX(position) FROM jobs") or 0) + 1
            headless = source != "user" and not self.m.has_window
            c.execute("INSERT INTO jobs(id,kind,title,source,status,position,created,total,auto,lock,grid,detail) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (job_id, plan.kind, plan.title, source, APPROVAL if needs_approval else WAITING, order, now,
                       len(plan.items), int(headless), HOLD if hold else 0, plan.table, planner.dumps(plan.detail)))
            c.executemany("INSERT INTO job_templates VALUES(?,?,?)",
                          [(job_id, n, planner.dumps(t)) for n, t in enumerate(plan.templates)])
            c.executemany(
                "INSERT INTO job_items(job_id,no,template,node,field,variant_id,character,prompt,final_prompt,seed,label,cell,speed,input,"
                "width,height) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(job_id, n, i.template, i.node, i.prompt_field, i.version_id, i.character, i.prompt, i.final, i.seed,
                  i.label, planner.dumps(i.cell) if i.cell else None, i.speed, i.source, i.width, i.height)
                 for n, i in enumerate(plan.items, 1)])
        self._changed(job_id)
        self._poke()
        return job_id

    def _new_id(self) -> str:
        stamp = datetime.now().strftime("%m%d-%H%M%S-")
        while True:
            candidate = stamp + secrets.token_hex(2)
            if not self.db.value("SELECT 1 FROM jobs WHERE id=?", candidate):
                return candidate

    # --- Info ----------------------------------------------------------------------------------------

    def row(self, job_id: str) -> Any:
        """A job; "last" is the one started last, and the end of an id is enough (…-3fa2)."""
        if job_id in ("last", ""):
            found = self.db.one("SELECT * FROM jobs WHERE started IS NOT NULL ORDER BY started DESC LIMIT 1")
        else:
            found = self.db.one("SELECT * FROM jobs WHERE id=?", job_id) or self.db.one(
                "SELECT * FROM jobs WHERE id LIKE ? ORDER BY created DESC LIMIT 1", "%" + job_id.replace("%", ""))
        if found is None:
            raise NotFound(_("Job not found.") if job_id not in ("last", "") else _("There are no jobs yet."))
        return found

    def brief(self, row: Any, speeds: dict[str, float] | None = None) -> models.JobSummary:
        counts = {r[0]: r[1] for r in self.db.all("SELECT status, COUNT(*) FROM job_items WHERE job_id=? GROUP BY status", row["id"])}
        done, failed = counts.get("finished", 0), counts.get("error", 0)
        first = self.db.one("SELECT prompt FROM job_items WHERE job_id=? AND no=1", row["id"])
        cover = self.db.one("SELECT file, subfolder, place FROM job_items WHERE job_id=? AND status='finished' ORDER BY no LIMIT 1", row["id"])
        left = None
        if row["status"] not in (DONE, STOPPED):
            table = self.m.speeds.table() if speeds is None else speeds
            left = round(sum(self.m.speeds.of(table, r["speed"] or "", r["variant_id"] or "") * r["n"] for r in self.db.all(
                "SELECT speed, variant_id, COUNT(*) n FROM job_items WHERE job_id=? AND status IN ('waiting','running') "
                "GROUP BY speed, variant_id", row["id"])), 1)
        return models.JobSummary(
            id=row["id"], kind=row["kind"], title=row["title"], source=row["source"], status=row["status"],
            held=row["status"] == WAITING and row["lock"] == 0 and self.locked(), created=row["created"],
            started=row["started"], finished=row["finished"], total=row["total"], completed=done, failed=failed,
            missing=row["total"] - done, seconds_left=left, message=row["message"] or "", grid=row["grid"] or "",
            first_prompt=first["prompt"] if first else "", first_image=make_ref(cover["file"], cover["subfolder"], cover["place"]) if cover else "")

    def detail(self, job_id: str) -> models.JobDetail:
        row = self.row(job_id)
        items = [models.JobItem(
            no=r["no"], status=r["status"], variant_id=r["variant_id"] or "", character=r["character"] or "", prompt=r["prompt"] or "",
            last=r["final_prompt"] or "", seed=r["seed"], label=r["label"] or "", cell=json.loads(r["cell"]) if r["cell"] else None,
            width=r["width"], height=r["height"], image=make_ref(r["file"], r["subfolder"], r["place"]) if r["file"] else "",
            input=r["input"] or "", duration=r["duration"], cache=bool(r["cache"]), error=r["error"] or "")
            for r in self.db.all("SELECT * FROM job_items WHERE job_id=? ORDER BY no", row["id"])]
        return models.JobDetail(**self.brief(row).model_dump(), items=items)

    def list(self, limit: int = 30, before: float = 0, kind: str = "", source: str = "", table: str = "",
             visible: Callable[[Any], bool] | None = None) -> list[models.JobSummary]:
        """Finished and stopped jobs, newest first. visible: skips jobs the client may not see."""
        where, args = ["status IN ('finished','stopped')"], []
        kinds = [k for k in kind.split(",") if k]
        if kinds:
            where.append(f"kind IN ({','.join('?' * len(kinds))})")
            args += kinds
        if table:
            where.append("grid=?")
            args.append(table)
        if source:
            where.append("source LIKE ?")
            args.append(source + "%")
        if before:
            where.append("created<?")
            args.append(before)
        rows = self.db.all(f"SELECT * FROM jobs WHERE {' AND '.join(where)} ORDER BY created DESC" + ("" if visible else " LIMIT ?"),
                           *args, *(() if visible else (limit,)))
        return [self.brief(r) for r in islice((r for r in rows if visible is None or visible(r)), limit)]

    def locked(self) -> bool:
        return bool(self.db.value("SELECT 1 FROM jobs WHERE lock=1 AND status IN ('queued','running') LIMIT 1"))

    def state(self) -> models.QueueStatus:
        speeds = self.m.speeds.table()
        rows = self.db.all("SELECT * FROM jobs WHERE status IN ('awaiting_approval','queued','paused','running') ORDER BY position")
        jobs = [self.brief(r, speeds) for r in rows]
        return models.QueueStatus(running=next((j for j in jobs if j.status == RUNNING), None),
                                     queued=[j for j in jobs if j.status != RUNNING],
                                     paused=sum(j.status == PAUSED for j in jobs), locked=self.locked())

    def _changed(self, job_id: str) -> None:
        self.m.events.emit("job", **self.brief(self.row(job_id)).model_dump())

    # --- Control ----------------------------------------------------------------------------------------

    def stop(self, job_id: str, immediate: bool = False) -> None:
        """A running job: gentle = the current image finishes, now = it is interrupted. A waiting job leaves the queue.
        Generated images and the plan stay, so the missing ones can be completed later."""
        with self._state_lock:
            row = self.row(job_id)
            if row["status"] == RUNNING:
                if immediate or not self._stop:
                    self._stop = "now" if immediate else "gentle"
                client, prompt_id = self._client, self._prompt_id
                running = True
            elif row["status"] in (DONE, STOPPED):
                raise AppError(_("This job is already finished."), code="finished")
            else:
                running = False
                self.db.update("jobs", {"id": row["id"]}, status=STOPPED, message=_("Removed from the queue."), finished=time.time())
        if running:
            if immediate and prompt_id and client:
                client.interrupt(prompt_id)
            return
        self._changed(row["id"])

    def resume(self, job_id: str) -> int:
        """Only the missing images of a paused or unfinished job, with the same settings and seeds, in the same job.
        Returns the number of images queued."""
        with self._state_lock:
            row = self.row(job_id)
            if row["status"] in (WAITING, RUNNING, APPROVAL):
                raise AppError(_("This job is already in the queue."), code="queued")
            left = self.db.value("SELECT COUNT(*) FROM job_items WHERE job_id=? AND status<>'finished'", row["id"])
            if not left:
                raise AppError(_("This job has no missing images."), code="empty")
            with self.db.write() as c:
                c.execute("UPDATE job_items SET status='waiting', error='' WHERE job_id=? AND status='error'", (row["id"],))
                order = row["position"] if row["status"] == PAUSED else (self.db.value("SELECT MAX(position) FROM jobs") or 0) + 1
                c.execute("UPDATE jobs SET status='queued', message='', finished=NULL, position=? WHERE id=?", (order, row["id"]))
        self._changed(row["id"])
        self._poke()
        return left

    def resume_all(self) -> int:
        ids = [r["id"] for r in self.db.all("SELECT id FROM jobs WHERE status='paused' ORDER BY position")]
        for job_id in ids:
            self.resume(job_id)
        return len(ids)

    def approve(self, job_id: str) -> None:
        row = self.row(job_id)
        if row["status"] != APPROVAL:
            raise AppError(_("This job is not waiting for approval."))
        self.db.update("jobs", {"id": row["id"]}, status=WAITING)
        self._changed(row["id"])
        self._poke()

    def reorder(self, ids: list[str]) -> None:
        with self.db.write() as c:
            waiting = [r["id"] for r in self.db.all(
                "SELECT id FROM jobs WHERE status IN ('queued','paused','awaiting_approval') ORDER BY position")]
            order = [i for i in dict.fromkeys(ids) if i in waiting]
            order += [i for i in waiting if i not in order]
            top = self.db.value("SELECT MAX(position) FROM jobs") or 0
            c.executemany("UPDATE jobs SET position=? WHERE id=?", [(top + n, i) for n, i in enumerate(order, 1)])
        self.m.events.emit("queue")

    def set_hold(self, table: str, on: bool) -> None:
        """The epoch test's lock can be switched on and off while the test runs."""
        self.db.run("UPDATE jobs SET lock=? WHERE grid=? AND status IN ('queued','running','paused')",
                    HOLD if on else 0, table)
        self.m.events.emit("queue")
        self._poke()

    def release(self, job_id: str) -> None:
        """Lets this job run without waiting for the epoch test."""
        row = self.row(job_id)
        if row["lock"] == 0:
            self.db.update("jobs", {"id": row["id"]}, lock=FREE)
        self._changed(row["id"])
        self._poke()

    def forget(self, job_id: str) -> None:
        """Deletes the record; the images stay."""
        row = self.row(job_id)
        if row["status"] in (RUNNING, WAITING):
            raise AppError(_("The record of a running or waiting job cannot be deleted."), _("Stop it first."))
        self.delete([row["id"]])
        self.m.events.emit("queue")

    def delete(self, ids: list[str]) -> None:
        with self.db.write() as c:
            for table, column in (("jobs", "id"), ("job_templates", "job_id"), ("job_items", "job_id")):
                c.executemany(f"DELETE FROM {table} WHERE {column}=?", [(i,) for i in ids])

    def _prune(self) -> None:
        """Keeps the last KEEP_JOBS jobs of each kind (grid cells are stored separately and are not affected)."""
        for row in self.db.all("SELECT kind, COUNT(*) n FROM jobs GROUP BY kind HAVING n>?", KEEP_JOBS):
            self.delete([r["id"] for r in self.db.all(
                "SELECT id FROM jobs WHERE kind=? AND status IN ('finished','stopped') ORDER BY created LIMIT ?",
                row["kind"], row["n"] - KEEP_JOBS)])

    # --- Running ---------------------------------------------------------------------------------------

    def _next(self) -> Any:
        rows = self.db.all("SELECT * FROM jobs WHERE status='queued' ORDER BY position")
        if any(r["lock"] == HOLD for r in rows):
            rows = [r for r in rows if r["lock"]]
        return rows[0] if rows else None

    def _loop(self) -> None:
        while True:
            with self._wake:
                while not self._closed and (row := self._next()) is None:
                    self._wake.wait()
                if self._closed:
                    return
            try:
                with self._state_lock:
                    # It may have left the queue between being picked and being started.
                    if self.row(row["id"])["status"] != WAITING:
                        continue
                    # Starting ComfyUI is part of the job too: it shows as running and can be stopped.
                    self.db.update("jobs", {"id": row["id"]}, status=RUNNING, started=time.time(), message="")
                    self.running, self._stop, self._prompt_id = row["id"], "", ""
                self._changed(row["id"])
                self._run(self.row(row["id"]))
            except Exception as exc:  # noqa: BLE001 - an unexpected error does not kill the queue
                log.exception("job failed")
                self._finish(row["id"], STOPPED, _("Unexpected error: {error}", error=f"{exc.__class__.__name__}: {exc}"))
            finally:
                self.running = ""
            if self._next() is None:
                self.m.events.emit("queue")
                self.m.outputs.request_scan()

    def _finish(self, job_id: str, state: str, message: str) -> None:
        row = self.row(job_id)
        now = time.time()
        self.db.run("UPDATE job_items SET status='waiting' WHERE job_id=? AND status='running'", job_id)
        self.db.update("jobs", {"id": job_id}, status=state, message=message, finished=None if state == PAUSED else now,
                       elapsed=(row["elapsed"] or 0) + (now - (row["started"] or now)))
        self.running = ""
        self._prune()
        self._changed(job_id)

    def _make_client(self) -> ComfyClient:
        host = self.m.link.host()
        if self._client is None or self._client.base_url != host:
            if self._client:
                self._client.close()
            self._client = ComfyClient(host)
        return self._client

    def _run(self, row: Any) -> None:
        job_id = row["id"]
        problem = self.m.link.ensure()
        if self._stop:
            return self._finish(job_id, STOPPED, _("Stopped."))
        if problem:
            # The other waiting jobs would fail for the same reason: all pause, and the user resumes them with one button.
            self.db.run("UPDATE jobs SET status='paused', message=? WHERE status='queued'", problem)
            return self._finish(job_id, PAUSED, problem)
        client = self._make_client()
        templates = {r["no"]: json.loads(r["workflow"]) for r in self.db.all("SELECT * FROM job_templates WHERE job_id=?", job_id)}
        renamed = self._upload(client, job_id)
        limit = self.m.settings.current.error_limit
        bad: dict[int, str] = {}          # templates that failed validation: trying again is pointless
        streak, last_model = 0, None
        items = self.db.all("SELECT * FROM job_items WHERE job_id=? AND status='waiting' ORDER BY no", job_id)
        for item in items:
            if self._closed:
                return          # the process is closing; the job continues at the next start
            if self._stop:
                break
            template = templates[item["template"]]
            if item["template"] in bad:
                self._item_failed(item, _("Skipped (same validation error): {error}", error=bad[item["template"]]))
                continue
            workflow = wf.fill(template, item["node"], item["field"], item["final_prompt"], item["seed"] or 0)
            for node in workflow.values():
                name = node.get("inputs", {}).get("image")
                if isinstance(name, str) and name in renamed:
                    node["inputs"]["image"] = renamed[name]
            if self.m.no_save:
                workflow = wf.without_saving(workflow)
            result = self._produce(client, row, item, workflow)
            if self._closed:
                return
            if result.ok:
                streak = 0
                model = (item["speed"] or "").split("|")[0]
                self._learn(item, result, warm=model == last_model)
                last_model = model
                continue
            if self._stop == "now":
                break
            if result.error_kind == CONNECTION:
                return self._finish(job_id, PAUSED, _("The connection to ComfyUI was lost: {error}", error=result.error))
            self._item_failed(item, result.error or _("Unknown generation error"))
            if result.error_kind == VALIDATION:
                bad[item["template"]] = result.error
                continue
            streak += 1
            if limit and streak >= limit:
                return self._finish(job_id, STOPPED, _(
                    "Stopped after {n} errors in a row. ComfyUI may have crashed or the graphics card may be out of memory. "
                    "Last error: {error}", n=streak, error=result.error))
        self._end(job_id)

    def _end(self, job_id: str) -> None:
        counts = {r[0]: r[1] for r in self.db.all("SELECT status, COUNT(*) FROM job_items WHERE job_id=? GROUP BY status", job_id)}
        done, failed = counts.get("finished", 0), counts.get("error", 0)
        left = counts.get("waiting", 0) + counts.get("running", 0)
        parts = [_("Stopped.")] if left else []
        parts.append(n_(done, "{n} image ready.", "{n} images ready."))
        if failed:
            parts.append(n_(failed, "{n} image failed.", "{n} images failed."))
        if left:
            parts.append(n_(left, "{n} image not generated.", "{n} images not generated."))
        self._finish(job_id, STOPPED if left else DONE, " ".join(parts))

    def _upload(self, client: ComfyClient, job_id: str) -> dict[str, str]:
        """Uploads the job's input images to ComfyUI; returns the mapping where ComfyUI chose another name."""
        out = {}
        for row in self.db.all("SELECT DISTINCT input FROM job_items WHERE job_id=? AND input<>'' AND status='waiting'", job_id):
            wanted = self.m.inputs.comfy_name(row["input"])
            got = client.upload_image(self.m.inputs.path(row["input"]).read_bytes(), row["input"])
            if got != wanted:
                out[wanted] = got
        return out

    def _item_failed(self, item: Any, message: str) -> None:
        self.db.update("job_items", {"job_id": item["job_id"], "no": item["no"]}, status="error", error=message, comfy_id="")
        self.m.events.emit("item", job_id=item["job_id"], no=item["no"], status="error", error=message)

    def _learn(self, item: Any, result: JobResult, warm: bool) -> None:
        """Speed measurement; a model's first image includes loading time, so it only counts if there is no other."""
        key = item["speed"]
        if not key or result.duration <= 0 or self._was_cached(result):
            return
        if warm or self.db.value("SELECT 1 FROM speeds WHERE key=?", key) is None:
            self.m.speeds.learn(key, result.duration)

    @staticmethod
    def _was_cached(result: JobResult) -> bool:
        """No node ran: the image came from ComfyUI's cache, same prompt and seed."""
        return bool(result.cached) and not result.executed

    def _produce(self, client: ComfyClient, job: Any, item: Any, workflow: dict[str, Any]) -> JobResult:
        key = {"job_id": item["job_id"], "no": item["no"]}
        checks = bool(item["cell"])
        prepared = None
        if checks:
            try:
                prepared = self.m.lora_check.prepare(client, workflow)
            except (OSError, AppError) as exc:
                return JobResult(error=_("The LoRA file could not be read: {error}", error=exc))
        else:
            self.m.lora_check.forget_cache()
        self.db.update("job_items", key, status="running", error="")
        self.m.events.emit("item", **key, status="running", estimated_seconds=self.m.speeds.of(
            self.m.speeds.table(), item["speed"] or "", item["variant_id"] or ""))
        last = 0.0

        def on_queued(prompt_id: str) -> None:
            self._prompt_id = prompt_id
            self.db.update("job_items", key, comfy_id=prompt_id)
            if self._stop == "now":          # the stop arrived while the job was being sent
                client.interrupt(prompt_id)

        def on_progress(value: int, total: int, node: str) -> None:
            nonlocal last
            now = time.time()
            if now - last >= PROGRESS_EVERY or value >= total:
                last = now
                self.m.events.emit("progress", **key, value=min(value, total), max=total, node=wf.node_class(workflow, node))

        sent = 0.0

        def on_preview(data: bytes, kind: str) -> None:
            nonlocal sent
            now = time.time()
            if self.m.watching and now - sent >= PROGRESS_EVERY:
                sent = now
                self.m.events.emit("preview", **key, kind=kind, data=data)

        def tick() -> None:
            if self._closed:
                raise _Closing

        preview = on_preview if self.m.watching and self.m.settings.current.live_preview else None
        timeout = self.m.settings.current.timeout
        try:
            old = item["comfy_id"]
            entry = client.history(old) if old else None
            if entry is not None or (old and client.in_queue(old)):
                # A job left in ComfyUI when the engine closed: take its result instead of generating again.
                on_queued(old)
                result = client.wait(old, timeout, tick, on_progress, preview)
                if result.ok and checks and self.m.lora_check.verdict(client, workflow, prepared, result).state == UNKNOWN:
                # That session did not show whether the LoRA loaded: generate once more with an empty cache.
                    self.m.lora_check.forget_cache()
                    prepared = self.m.lora_check.prepare(client, workflow)
                    result = client.run(workflow, timeout, tick, on_progress, preview, on_queued)
                elif not result.ok:
                    result = client.run(workflow, timeout, tick, on_progress, preview, on_queued)
            else:
                result = client.run(workflow, timeout, tick, on_progress, preview, on_queued)
        except _Closing:
            return JobResult(error="Closing.")
        except ComfyError as exc:
            result = JobResult(error=str(exc), error_kind=exc.kind)
        finally:
            self._prompt_id = ""
        if result.ok:
            files = [i for i in result.images if i.get("filename")]
            if not files:
                return JobResult(error=_("ComfyUI finished the job but returned no image."))
            self._store(client, job, item, workflow, prepared, result, files)
        return result

    def _store(self, client: ComfyClient, job: Any, item: Any, workflow: dict[str, Any], prepared: Any,
               result: JobResult, files: list[dict[str, Any]]) -> None:
        first = files[0]
        name, sub = str(first["filename"]), str(first.get("subfolder") or "").replace("\\", "/")
        place = "temp" if first.get("type") == "temp" else "output"
        ref = make_ref(name, sub, place)
        # The log is read from ComfyUI before taking the database lock, or a slow answer would block the whole engine.
        verdict = self.m.lora_check.verdict(client, workflow, prepared, result) if item["cell"] else None
        with self.db.write():
            self.db.update("job_items", {"job_id": item["job_id"], "no": item["no"]}, status="finished", file=name, subfolder=sub,
                           place=place, duration=round(result.duration, 1), cache=int(self._was_cached(result)), comfy_id="",
                           files=json.dumps([make_ref(str(f["filename"]), str(f.get("subfolder") or ""), place)
                                                for f in files]) if len(files) > 1 else None)
            if verdict is not None:
                self.m.tables.store_cell(job, item, workflow, verdict, name, sub, place)
        if place == "output":
            self.m.outputs.note_result(name, sub, item["final_prompt"] or "", item["seed"])
        self.m.events.emit("item", job_id=item["job_id"], no=item["no"], status="finished", image=ref, seed=item["seed"],
                           duration=round(result.duration, 1), cell=json.loads(item["cell"]) if item["cell"] else None)
        self._changed(item["job_id"])


class _Closing(Exception):
    pass


__all__ = ["Queue", "PREVIEW_METHOD"]
