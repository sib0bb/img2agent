"""Local HTTP + WebSocket API. 127.0.0.1 only; every request needs the client's key.

There are two kinds of client: the app (window) and agents. Endpoints on the "public" router are open to both, the ones
on "private" only to the window; the limits for agents are enforced here and at the entry to the queue.
"""

import asyncio
import hmac
import json
import logging
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Callable

from fastapi import APIRouter, Body, Depends, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image
from starlette.concurrency import run_in_threadpool

from img2agent import AppError, NotFound, __version__, adding, drafts, fileio, i18n, imaging, models, notes, planner, setup, tags, upscale
from img2agent import workflow as wf
from img2agent.i18n import _, n_
from img2agent.settings import Settings
from img2agent.queue import FINAL
from img2agent.engine import Engine
from img2agent.planner import Plan

log = logging.getLogger("engine")
APP, LLM = "app", "llm"
#: Origin of the window; in development the Vite server is added with --origin.
APP_ORIGIN = "app://img2agent"
M = models


class Keys:
    def __init__(self, app: str, llm: str) -> None:
        self.app, self.llm = app, llm

    def caller_of(self, key: str) -> str | None:
        for name, wanted in ((APP, self.app), (LLM, self.llm)):
            if hmac.compare_digest(key.encode(), wanted.encode()):
                return name
        return None


class Activity:
    """Whether the engine is idle; closing on its own depends on this."""

    def __init__(self) -> None:
        self.requests = 0
        self.last = time.time()


def _error(exc: AppError) -> JSONResponse:
    return JSONResponse(M.ErrorReply(error=str(exc), hint=exc.hint, code=exc.code).model_dump(), exc.status)


def reveal(path: Path, select: bool) -> None:
    """Opens in File Explorer; select: with the file selected."""
    if sys.platform == "win32":
        subprocess.Popen(f'explorer.exe /select,"{path}"' if select else ["explorer.exe", str(path)])  # noqa: S603
    else:
        subprocess.Popen(["xdg-open", str(path.parent if select else path)])  # noqa: S603, S607


def create(m: Engine, keys: Keys, port: int = 0, origins: tuple[str, ...] = (), stop: Callable[[], None] | None = None) -> FastAPI:
    activity = Activity()
    allowed = {APP_ORIGIN, *origins}

    def client_of(request: Request) -> str:
        key = request.headers.get("x-key") or ""
        if not key and request.method == "GET":
            key = request.query_params.get("key") or ""        # <img src> cannot send a header
        caller = keys.caller_of(key)
        if caller is None:
            raise AppError(_("Invalid key."), _("The engine may have restarted; read .engine.json again."), "bad_key", 401)
        if caller == LLM and not m.settings.current.llm_enabled:
            raise AppError("Agent access is off.", "The user can turn it on in Settings > AI agents.", "llm_disabled", 403)
        return caller

    def app_only(caller: Annotated[str, Depends(client_of)]) -> str:
        if caller != APP:
            raise AppError("This action is not available to agents.", "The user has to do it in the app.", "permission", 403)
        return caller

    Caller = Annotated[str, Depends(client_of)]

    def source_of(request: Request, caller: Caller) -> str:
        if caller == APP:
            return "user"
        name = "".join(ch for ch in request.headers.get("x-client", "") if ch.isalnum() or ch in " .-_")[:40].strip()
        return f"llm:{name or 'LLM'}"

    Source = Annotated[str, Depends(source_of)]
    public = APIRouter(dependencies=[Depends(client_of)])
    private = APIRouter(dependencies=[Depends(app_only)], responses={403: {"model": M.ErrorReply}})      # 403: "window only" in the docs

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield

    app = FastAPI(title="img2agent engine", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  # Tracing and metrics are off: the engine sends nothing out.
                  telemetry={"tracing": False, "metrics": False, "logs": False, "operation_spans": False, "auto_configure": False})
    app.state.activity = activity

    @app.exception_handler(AppError)
    async def easy_error(_r: Request, exc: AppError) -> JSONResponse:
        return _error(exc)

    @app.exception_handler(RequestValidationError)
    async def bad_request(_r: Request, exc: RequestValidationError) -> JSONResponse:
        parts = [f"{'.'.join(str(p) for p in e['loc'][1:]) or 'body'}: {e['msg']}" for e in exc.errors()[:5]]
        return JSONResponse(M.ErrorReply(error=_("Invalid request. {details}", details="; ".join(parts)), code="invalid").model_dump(), 422)

    @app.exception_handler(PermissionError)
    async def locked(_r: Request, exc: PermissionError) -> JSONResponse:
        log.warning("file locked: %s", exc)
        name = Path(str(exc.filename2 or exc.filename or "")).name
        return _error(AppError(_("Could not open or write {name}.", name=name) if name else _("Could not open or write a file."), fileio.locked_hint(), "file_locked", 409))

    @app.exception_handler(Exception)
    async def crash(_r: Request, exc: Exception) -> JSONResponse:
        log.exception("unexpected error", exc_info=exc)
        return JSONResponse(M.ErrorReply(error=_("Unexpected error: {name}", name=exc.__class__.__name__),
                                   hint=_("Details are in cache/engine.log."), code="inner").model_dump(), 500)

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        """Host and Origin: keeps other web pages (DNS rebinding included) away from the engine."""
        host = request.headers.get("host", "")
        if port and host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return _error(AppError("Address not allowed.", code="host", status=403))
        origin = request.headers.get("origin")
        if origin and origin not in allowed:
            return _error(AppError("Origin not allowed.", code="origin", status=403))
        window = keys.caller_of(request.headers.get("x-key") or request.query_params.get("key") or "") == APP
        i18n.set_request(request.headers.get("x-language") if window else "en")
        if window:
            i18n.set_default(request.headers.get("x-language"))
        activity.requests += 1
        try:
            return await call_next(request)
        finally:
            activity.requests -= 1
            activity.last = time.time()

    app.add_middleware(CORSMiddleware, allow_origins=sorted(allowed), allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["ETag"], max_age=86400)

    # --- Starting a generation (shared) -----------------------------------------------------------------

    async def wait_for(job_id: str, seconds: float = 0) -> None:
        """Waits until the job finishes (or stops), without polling. seconds: at most this long."""
        loop, done = asyncio.get_running_loop(), asyncio.Event()

        def on_event(kind: str, data: dict[str, Any]) -> None:
            if kind == "job" and data["id"] == job_id and data["status"] in FINAL:
                loop.call_soon_threadsafe(done.set)

        off = m.events.listen(on_event)
        try:
            row = await run_in_threadpool(m.queue.row, job_id)
            if row["status"] not in FINAL:
                await asyncio.wait_for(done.wait(), seconds or None)
        except TimeoutError:
            pass
        finally:
            off()

    def sizes(item: M.JobItem, path: Path | None) -> dict[str, Any]:
        """Before and after of an upscale, from the files themselves."""
        out: dict[str, Any] = {}
        for key, find in (("size", lambda: path), ("input_size", lambda: m.inputs.path(item.input))):
            try:
                with Image.open(find()) as image:
                    out[key] = list(image.size)
            except (AppError, OSError, AttributeError, ValueError):
                continue
        return out

    def result_of(job_id: str, sheet: int = 0, caller: str = APP) -> M.GenerationResult:
        job = m.queue.detail(job_id)
        if caller == LLM and job.kind == "grid" and m.tables.private(job.grid):
            brief = M.JobSummary(**{k: getattr(job, k) for k in M.JobSummary.model_fields})
            return M.GenerationResult(job=brief.model_copy(update={"first_prompt": "", "first_image": ""}), hidden=True)
        images, cells = [], []
        for item in job.items:
            if not item.image:
                continue
            try:
                path = m.outputs.locate(item.image)
            except AppError:
                path = None
            images.append(M.GeneratedImage(no=item.no, character=item.character, image=item.image, path=str(path or ""),
                                           seed=item.seed, label=item.label, **(sizes(item, path) if job.kind == "upscale" else {})))
            cells.append((path, f"{item.no}" + (f" {item.character}" if len({i.character for i in job.items}) > 1 else "")
                          + f" · seed {item.seed}" + (f" · {item.label}" if item.label else "")))
        sheets = []
        if sheet and cells and job.kind == "grid":
            by_cell = {tuple(i.cell): (i, c[0]) for i, c in zip([i for i in job.items if i.image], cells) if i.cell}
            cols, rows = (list(dict.fromkeys(k[n] for k in by_cell)) for n in (0, 1))
            names = [{k[n]: i.label.rpartition(" / ")[2 * (1 - n)] for k, (i, _) in by_cell.items()} for n in (0, 1)]
            sheets = imaging.contact_sheets(m.work / "contact", [(by_cell.get((c, r), (None, None))[1], "") for r in rows for c in cols],
                                           f"job_{job_id}", sheet, row_labels=[names[1][r] for r in rows], column_labels=[names[0][c] for c in cols])
        elif sheet and cells:
            sheets = imaging.contact_sheets(m.work / "contact", cells, f"job_{job_id}", sheet)
        errors = list(dict.fromkeys(f"#{i.no} {i.character}: {i.error}" for i in job.items if i.error))
        return M.GenerationResult(job=M.JobSummary(**{k: getattr(job, k) for k in M.JobSummary.model_fields}), images=images,
                              errors=errors[:20], contact=[str(s) for s in sheets])

    async def launch(make: Callable[[], Plan], source: str, *, dry: bool = False, approved: bool = False, ask: bool = False,
                     wait: bool = False, sheet: int = 0, hold: bool = False) -> M.GenerationResult:
        """Builds the plan, checks the limits, queues it. A dry run shows the same plan."""
        def start() -> tuple[M.PlanSummary | None, str]:
            plan = make()
            limit = m.settings.current.approval_limit if source != "user" else 0
            if dry:
                return planner.summary(m, plan, limit), ""
            planner.check_required(plan)
            over = bool(limit) and len(plan.items) > limit
            if over and not approved and not ask:
                raise AppError(f"This would generate {len(plan.items)} images (about {round(m.speeds.total(plan.items) / 60, 1):g} min); "
                                f"more than {limit} images need the user's approval.",
                                "If the user explicitly asked for this number, send approved=true; otherwise ask "
                                "(or use ask_approval=true so they approve it in the app).", "needs_approval", 403)
            return None, m.queue.add(plan, source, hold, needs_approval=over and not approved)

        summary, job_id = await run_in_threadpool(start)
        if summary is not None:
            return M.GenerationResult(plan=summary)
        if wait:
            await wait_for(job_id)
            return await run_in_threadpool(result_of, job_id, sheet)
        return M.GenerationResult(job=await run_in_threadpool(lambda: m.queue.brief(m.queue.row(job_id))))

    # --- Status and settings ------------------------------------------------------------------------------

    @public.get("/status", response_model=M.Status, tags=["Status"])
    def status(caller: Caller) -> Any:
        """At a glance: ComfyUI, queue, folders, the change that can be undone."""
        if not m.has_window:            # with a window open the state is already watched
            m.link.check()
        docs = m.characters.all()
        undo = m.characters.undo_state()
        queue = m.queue.state()
        if caller == LLM:
            hide_queue(queue)
        return M.Status(version=__version__, root=str(m.root), windowed=m.has_window, comfy=m.link.describe(), queue=queue,
                       character=len(docs), variant_count=sum(len(d["variants"]) for d in docs), output_folder=m.output_dir(),
                       lora_folder=m.lora_dir(), approval_limit=m.settings.current.approval_limit, client=caller, warnings=m.repair.notices if caller == APP else [], news=m.news if caller == APP else "", **undo)

    @public.post("/comfy/start", response_model=M.ComfyStatus, tags=["Status"])
    def start_comfy() -> Any:
        """Opens ComfyUI and replies when it is ready (can take 20-60 s); replies at once if it is open."""
        m.link.start()
        return m.link.describe()

    @private.post("/comfy/test", response_model=M.ComfyTest, tags=["Status"])
    def probe_comfy() -> Any:
        """Whether the saved address responds, and in how many ms."""
        started = time.perf_counter()
        ok = m.link.check(force=True)
        return M.ComfyTest(open=ok, ms=round((time.perf_counter() - started) * 1000), message=m.link.message)

    @private.post("/comfy/restart", response_model=M.ComfyStatus, tags=["Status"])
    def restart_comfy(req: M.Restart) -> Any:
        """Closes and reopens ComfyUI. Returns "job_running" (409) while a job runs; with force the job is paused and can be resumed later."""
        m.link.restart(req.force)
        return m.link.describe()

    @public.get("/setup", response_model=M.Setup, tags=["Status"])
    def setup_state() -> Any:
        """What is ready and what is missing to generate the first image. Starts and downloads nothing."""
        return setup.check(m)

    @private.post("/setup/use-models", response_model=M.Setup, tags=["Status"])
    def use_models(req: M.UseModels) -> Any:
        """Puts the model files offered by GET /setup (action "use_model") into the templates."""
        setup.use_models(m, req.ids)
        return setup.check(m)

    @private.get("/folders", response_model=list[M.FolderStatus], tags=["Status"])
    def folders() -> Any:
        """Real path of the folders in the settings, and whether they exist."""
        return m.folders()

    @public.get("/options", response_model=M.Options, tags=["Status"])
    def choices() -> Any:
        """Lists of models, samplers and schedulers."""
        return m.link.choices()

    @private.get("/settings", response_model=Settings, tags=["Status"])
    def settings() -> Any:
        return m.settings.current

    @private.patch("/settings", response_model=Settings, tags=["Status"])
    def edit_settings(changes: Annotated[dict[str, Any], Body()]) -> Any:
        """Only the fields sent are changed (fields: Settings)."""
        return m.update_settings(changes)

    @private.post("/close", response_model=M.Ok, tags=["Status"])
    def shutdown() -> Any:
        """Closes the engine cleanly; a running image finishes in ComfyUI and is picked up at the next start."""
        if stop:
            stop()
        return M.Ok()

    # --- Characters ----------------------------------------------------------------------------------------

    def can_edit(caller: Caller) -> None:
        if caller == LLM and not m.settings.current.llm_can_edit_characters:
            raise AppError("Adding and editing characters is off for agents.", "The user can turn it on in Settings > AI agents.", "permission", 403)

    Editor = Depends(can_edit)

    def character(char_id: str, details: bool = False) -> M.Character:
        return m.describe_characters([char_id], details)[0]

    def added(char_id: str, version_id: str) -> M.NewRecord:
        return M.NewRecord(character=character(char_id), variant_id=version_id, history=m.characters.last_entry(char_id, "add"))

    @public.get("/characters", response_model=list[M.Character], tags=["Characters"])
    def characters() -> Any:
        """All characters and their variants, by name."""
        return m.describe_characters()

    @public.get("/characters/{query:path}", response_model=M.Character, tags=["Characters"])
    def one_character(query: str) -> Any:
        """By id or name. LoRA page links are only included here."""
        return character(m.characters.find(query)[0]["id"], True)

    @public.post("/characters", response_model=M.NewRecord, tags=["Characters"], dependencies=[Editor])
    def add_character(req: M.AddCharacter, source: Source) -> Any:
        """Add from a LoRA or by hand; with character_id, as a new variant. dry_run: only shows the result."""
        doc, version = adding.add(m, req, source)
        if req.dry_run:
            shown = M.Character(id=doc["id"], name=doc["name"], default=version.id, variants=[m.describe_version(version, doc["id"])])
            return M.NewRecord(character=shown, variant_id=version.id, dry_run=True)
        return added(doc["id"], version.id)

    @public.post("/characters/png", response_model=M.NewRecord, tags=["Characters"], dependencies=[Editor])
    def add_png(req: M.AddPng, source: Source, caller: Caller) -> Any:
        """Add with all the settings of a ComfyUI PNG."""
        allowed_source(caller, req.image)
        doc, version = adding.add_from_png(m, req, source)
        return added(doc["id"], version.id)

    @public.post("/variants", response_model=M.NewRecord, tags=["Characters"], dependencies=[Editor])
    def add_version(req: M.AddVariant, source: Source) -> Any:
        """Copy of an existing variant (Ctrl+D)."""
        doc, version = adding.add_copy(m, req, source)
        return added(doc["id"], version.id)

    @public.patch("/characters/{character_id}", response_model=M.Character, tags=["Characters"], dependencies=[Editor])
    def edit_character(character_id: str, req: M.CharacterChanges, source: Source) -> Any:
        """Name, series, favorite, notes, default variant."""
        m.characters.update_character(character_id, source, **req.model_dump(exclude_unset=True))
        return character(character_id)

    @public.patch("/variants/{variant_id}", response_model=M.Variant, tags=["Characters"], dependencies=[Editor])
    def edit_version(variant_id: str, req: M.VariantChanges, source: Source) -> Any:
        """Saved at once; every change is written to the history. Repeated changes, as from a slider, make one history record."""
        version = adding.edit(m, variant_id, req, source)
        char_id = m.characters.version(variant_id)[0]["id"]
        return m.describe_version(version, char_id, m.options() if m.link.state == "open" else None, m.outputs.stats())

    @private.post("/variants/delete", response_model=M.Ok, tags=["Characters"])
    def delete_versions(req: M.SelectVersions, source: Source) -> Any:
        """Deletes variants; a character with no variants left goes too. Ctrl+Z brings them back."""
        return M.Ok(id=str(m.characters.delete(req.variants, source)))

    @private.post("/characters/merge", response_model=M.CharacterResult, tags=["Characters"])
    def merge(req: M.Merge, source: Source) -> Any:
        """Moves the variants of the selected characters to the target; workflows and file names do not change."""
        entry = m.characters.merge(req.target, req.characters, source)
        return M.CharacterResult(character=character(req.target), history=entry)

    @private.post("/characters/split", response_model=M.CharacterResult, tags=["Characters"])
    def split(req: M.Split, source: Source) -> Any:
        """Splits variants into a separate character and returns it."""
        new = m.characters.split(req.variants, req.name, source)
        return M.CharacterResult(character=character(new), history=m.characters.last_entry(new, "split"))

    @private.post("/characters/bulk", response_model=M.BulkResult, tags=["Characters"])
    def bulk(req: M.BulkRequest, source: Source) -> Any:
        """Bulk edit; dry_run=true previews it. All of it is one history record."""
        return adding.bulk(m, req, source)

    @public.post("/characters/repair", response_model=M.Repair, tags=["Characters"], dependencies=[Editor])
    def repair(req: M.SelectVersions, source: Source, caller: Caller) -> Any:
        """Fixes the paths of moved LoRAs and models; empty variants: all records (window only)."""
        if caller == LLM and not req.variants:
            raise AppError("An agent can only repair characters it names.", code="permission", status=403)
        return adding.repair(m, req.variants, source)

    @public.get("/history", response_model=list[M.HistoryRecord], tags=["Characters"])
    def history(character: str = "", before: float = 0, count: Annotated[int, Query(ge=1, le=200)] = 50) -> Any:
        """Changes, newest first. character: only that one's; before: older than this time."""
        return m.characters.history(character, before, count)

    @private.post("/history/undo", response_model=M.UndoResult, tags=["Characters"])
    def undo() -> Any:
        """Ctrl+Z: the user's last change."""
        return m.characters.step(False)

    @private.post("/history/redo", response_model=M.UndoResult, tags=["Characters"])
    def redo() -> Any:
        return m.characters.step(True)

    @private.post("/history/{record}/undo", response_model=M.UndoResult, tags=["Characters"])
    def undo_entry(record: int) -> Any:
        """Undoes only this record; "conflict" if the same character was changed later."""
        return m.characters.undo(record)

    @private.get("/broken-records", response_model=list[M.BrokenRecord], tags=["Characters"])
    def broken_characters() -> Any:
        """Characters whose file cannot be read."""
        return m.characters.broken()

    @private.post("/broken-records/{character_id}/rescue", response_model=M.Character, tags=["Characters"])
    def recover_character(character_id: str) -> Any:
        """Restores the last state in its history; the broken file is kept next to it."""
        m.characters.recover(character_id)
        return character(character_id)

    @private.post("/history/{record}/back", response_model=M.Ok, tags=["Characters"])
    def restore(record: int, req: M.Restore, source: Source) -> Any:
        """Returns to the state before or after that record (this can be undone too)."""
        return M.Ok(id=str(m.characters.restore(record, req.side, source, req.characters)))

    # --- LoRAs, templates, test prompts, tags -----------------------------------------------------------------

    @public.get("/loras", response_model=M.LoraList, tags=["LoRAs and templates"])
    def loras(folder: str = "", family: str = "", search: str = "") -> Any:
        """LoRA files and folders; read from disk if ComfyUI is closed."""
        return m.loras(folder, family, search)

    @public.get("/lora", response_model=M.LoraDetail, tags=["LoRAs and templates"])
    def lora(name: str) -> Any:
        """One LoRA: family, note file, page link, characters that use it."""
        return m.lora_detail(name)

    @public.get("/templates", response_model=list[M.Template], tags=["LoRAs and templates"])
    def templates() -> Any:
        return [m.templates.describe(f) for f in ("anima", "sdxl")]

    @public.patch("/templates/{family}", response_model=M.Template, tags=["LoRAs and templates"])
    def edit_template(family: str, req: M.TemplateChanges, caller: Caller) -> Any:
        if caller == LLM and not m.settings.current.llm_can_edit_templates:
            raise AppError("Editing templates is off for agents.", "The user can turn it on in Settings > AI agents.", "permission", 403)
        if family not in ("anima", "sdxl"):
            raise NotFound(_("Template not found. Available: anima, sdxl."))
        return m.templates.edit(family, req)

    @private.get("/test-prompts", response_model=list[M.TestPrompt], tags=["LoRAs and templates"])
    def test_prompts() -> Any:
        return m.test_prompts.load()

    @private.put("/test-prompts", response_model=list[M.TestPrompt], tags=["LoRAs and templates"])
    def save_test_prompts(req: M.TestPrompts) -> Any:
        """The whole list, in order; id 0 is a new prompt."""
        return m.test_prompts.save(req.prompts)

    @private.post("/test-prompts/previous", response_model=list[M.TestPrompt], tags=["LoRAs and templates"])
    def previous_test_prompts() -> Any:
        """Returns to the list before the last save."""
        return m.test_prompts.previous()

    @public.get("/tag", response_model=list[M.TagSuggestion], tags=["LoRAs and templates"])
    def tag(q: str, count: Annotated[int, Query(ge=1, le=30)] = 8) -> Any:
        """Danbooru tag completion."""
        return tags.suggest(q, count)

    @public.post("/tag-check", response_model=list[M.TagProblem], tags=["LoRAs and templates"])
    def check_tags(req: M.TagList) -> Any:
        """Tags that are not in the Danbooru list, or are aliases."""
        return tags.check(req.tags)

    # --- Generation --------------------------------------------------------------------------------------------

    @public.post("/generate", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Generation"])
    async def generate(req: M.GenerationRequest, source: Source, caller: Caller) -> Any:
        """One or more characters × one or more prompts, as one job. dry_run: the plan; wait: replies when the job is finished."""
        for ref in (req.img2img, req.source):
            await run_in_threadpool(allowed_source, caller, ref)
        return await launch(lambda: planner.build(m, req), source, dry=req.dry_run, approved=req.approved, ask=req.ask_approval,
                            wait=req.wait, sheet=req.contact)

    @public.post("/variation", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Generation"])
    async def variation(req: M.VariationRequest, source: Source, caller: Caller) -> Any:
        """Images similar to a generated one."""
        await run_in_threadpool(allowed_source, caller, req.image)
        return await launch(lambda: planner.variation(m, req), source, approved=req.approved, wait=req.wait)

    @public.post("/upscale", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Generation"])
    async def start_upscale(req: M.UpscaleRequest, source: Source, caller: Caller) -> Any:
        for ref in req.images:
            await run_in_threadpool(allowed_source, caller, ref)
        return await launch(lambda: upscale.build(m, req), source, approved=req.approved, wait=req.wait)

    @public.get("/upscale/ability", response_model=dict[str, list[dict[str, str]]], tags=["Generation"])
    def upscale_abilities() -> Any:
        """Method -> what is missing in ComfyUI [{missing, solution}]; empty list = available."""
        return upscale.abilities(m)

    @public.get("/upscale/info", response_model=M.UpscaleInfo, tags=["Generation"])
    def upscale_info(image: str, caller: Caller) -> Any:
        """Whether the image can be redrawn (hires, face)."""
        allowed_source(caller, image)
        return upscale.inspect(m, image)

    # --- Jobs and queue ----------------------------------------------------------------------------------------------

    def llm_may_see(row: Any) -> bool:
        """Lab jobs (test prompts), and upscales made from a test image, are closed to agents."""
        if row["kind"] in ("epoch", "grid"):
            return row["kind"] == "grid" and row["source"].startswith("llm") and not m.tables.private(row["grid"])
        return row["source"].startswith("llm") or all(m.outputs.llm_visible(r["input"][13:]) for r in m.db.all(
            "SELECT DISTINCT input FROM job_items WHERE job_id=? AND input<>''", row["id"]))

    def hide_queue(state: M.QueueStatus) -> None:
        def hide(job: M.JobSummary) -> M.JobSummary:
            return job if llm_may_see(m.queue.row(job.id)) else job.model_copy(update={"first_prompt": "", "first_image": ""})

        state.queued = [hide(j) for j in state.queued]
        state.running = hide(state.running) if state.running else None

    def job_for(caller: str, job_id: str) -> Any:
        row = m.queue.row(job_id)
        if caller == LLM and not llm_may_see(row):
            raise AppError("Details of Lab tests are not available to agents.", "For the winner's details: GET /release", "permission", 403)
        return row

    @public.get("/queue", response_model=M.QueueStatus, tags=["Queue"])
    def queue(caller: Caller) -> Any:
        state = m.queue.state()
        if caller == LLM:
            hide_queue(state)
        return state

    @private.post("/queue/sort", response_model=M.QueueStatus, tags=["Queue"])
    def reorder(req: M.Reorder) -> Any:
        m.queue.reorder(req.ids)
        return m.queue.state()

    @private.post("/queue/resume", response_model=M.Ok, tags=["Queue"])
    def resume_all() -> Any:
        """Resumes all paused jobs (after a restart)."""
        return M.Ok(message=n_(m.queue.resume_all(), "{n} job resumed.", "{n} jobs resumed."))

    @public.get("/jobs", response_model=list[M.JobSummary], tags=["Queue"])
    def jobs(caller: Caller, count: Annotated[int, Query(ge=1, le=200)] = 30, before: float = 0, kind: str = "", source: str = "",
             grid: str = "") -> Any:
        """Finished and stopped jobs, newest first. kind: can be several, separated by commas."""
        return m.queue.list(count, before, kind, source, grid, llm_may_see if caller == LLM else None)

    @public.get("/jobs/{job_id}", response_model=M.JobDetail, tags=["Queue"])
    def job(job_id: str, caller: Caller) -> Any:
        """Id, the last part of the id, or "last"."""
        return m.queue.detail(job_for(caller, job_id)["id"])

    @public.get("/jobs/{job_id}/wait", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Queue"])
    async def wait_job(job_id: str, caller: Caller, contact: Annotated[int, Query(ge=0, le=768)] = 0,
                       duration: Annotated[float, Query(ge=0, le=86400, description="At most this many seconds; 0 = until finished")] = 0) -> Any:
        """Waits until the job finishes (or stops). For a grid an agent started whose content is hidden, only the status is returned."""
        row = await run_in_threadpool(m.queue.row, job_id)
        if not (row["kind"] == "grid" and row["source"].startswith("llm")):
            row = await run_in_threadpool(job_for, caller, job_id)
        await wait_for(row["id"], duration)
        return await run_in_threadpool(result_of, row["id"], contact, caller)

    @public.post("/jobs/{job_id}/stop", response_model=M.Ok, tags=["Queue"])
    def stop_job(job_id: str, req: M.Stop, source: Source) -> Any:
        """now=false: the running image finishes; true: it is interrupted. A queued job leaves the queue. Agents can only stop agent jobs."""
        row = m.queue.row(job_id)
        if source != "user" and not row["source"].startswith("llm"):
            raise AppError("The user started this job; an agent cannot stop it.", code="permission", status=403)
        m.queue.stop(row["id"], req.now)
        return M.Ok(id=row["id"])

    @public.post("/jobs/{job_id}/resume", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Queue"])
    async def resume_job(job_id: str, caller: Caller, approved: bool = False, wait: bool = False) -> Any:
        """Only the missing images, with the same settings and seeds, in the same job."""
        def start() -> str:
            row = job_for(caller, job_id)
            left, limit = row["total"] - m.queue.brief(row).completed, m.settings.current.approval_limit
            if caller == LLM and limit and left > limit and not approved:
                raise AppError(f"This would generate {left} images; more than {limit} need the user's approval.",
                                "If the user asked for it, send approved=true.", "needs_approval", 403)
            m.queue.resume(row["id"])
            return row["id"]

        resumed = await run_in_threadpool(start)
        if wait:
            await wait_for(resumed)
        return await run_in_threadpool(result_of, resumed, 0, caller)

    @private.post("/jobs/{job_id}/approve", response_model=M.Ok, tags=["Queue"])
    def approve(job_id: str) -> Any:
        """Queues an agent job that is waiting for approval (to reject it: stop)."""
        m.queue.approve(job_id)
        return M.Ok()

    @private.post("/jobs/{job_id}/free", response_model=M.Ok, tags=["Queue"])
    def release(job_id: str) -> Any:
        """Lets this job run without waiting for the epoch test."""
        m.queue.release(job_id)
        return M.Ok()

    @private.delete("/jobs/{job_id}", response_model=M.Ok, tags=["Queue"])
    def forget(job_id: str) -> Any:
        """Deletes only the job record; the images stay."""
        m.queue.forget(job_id)
        return M.Ok()

    # --- Images --------------------------------------------------------------------------------------------------------

    def serve(request: Request, path: Path, side: int, versioned: bool) -> Response:
        """Thumbnail or original. The ETag comes from the file's time and size; an address with "v" is cached forever."""
        stat = path.stat()
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}-{side}"'
        headers = {"ETag": etag, "Cache-Control": "private, max-age=31536000, immutable" if versioned else "private, no-cache"}
        if etag in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers=headers)
        if side:
            return FileResponse(m.outputs.thumb(path, side), media_type="image/webp", headers=headers)
        return FileResponse(path, headers=headers)

    def allowed_image(caller: str, path: Path) -> None:
        if caller == LLM and not m.outputs.llm_visible(path.name):
            raise AppError("Agents can only see images of characters and of their own jobs; test images are not available.",
                            code="permission", status=403)

    def allowed_source(caller: str, ref: str) -> None:
        """An image given to an action (img2img, upscale, reading a PNG): keeps test images from being read indirectly."""
        if caller != LLM or not ref.strip():
            return
        ref = ref.strip().strip('"')
        if (m.inputs.folder / Path(ref).name).is_file() and Path(ref).name == ref:
            if m.db.value("SELECT 1 FROM job_items o JOIN jobs i ON i.id=o.job_id WHERE o.input=? AND i.source='user' LIMIT 1", ref):
                allowed_image(caller, Path(ref[13:]))
            return
        path = Path(ref) if Path(ref).is_absolute() else m.outputs.locate(ref)
        roots = [Path(r).resolve() for r in (m.output_dir(), m.comfy_base() and Path(m.comfy_base()) / "temp") if r]
        if any(r in path.resolve().parents for r in roots):
            allowed_image(caller, path)

    Side = Annotated[int, Query(ge=0, le=1536, description="Long side (rounded to 128, 256, 512, 1024 or 1536); 0 = original")]

    @public.get("/image/{image:path}", tags=["Images"], response_class=FileResponse)
    def image(request: Request, image: str, caller: Caller, size: Side = 0, v: str = "") -> Response:
        """Output image. size: thumbnail (WebP); without size, the original PNG."""
        path = m.outputs.locate(image)
        allowed_image(caller, path)
        return serve(request, path, size, bool(v))

    @private.get("/input/{name}", tags=["Images"], response_class=FileResponse)
    def input_image(request: Request, name: str, size: Side = 0) -> Response:
        """Uploaded input image (before/after comparison)."""
        return serve(request, m.inputs.path(name), size, True)

    @public.get("/image-info", response_model=M.ImageInfo, tags=["Images"])
    def image_info(image: str, caller: Caller) -> Any:
        """Prompt and seed stored in the image, its character, and the part outside the base (extra)."""
        allowed_image(caller, m.outputs.locate(image))
        return m.outputs.image_info(image)

    @public.get("/outputs", response_model=M.Outputs, tags=["Images"])
    def outputs(caller: Caller, count: Annotated[int, Query(ge=1, le=500)] = 50, before: float = 0, after: float = 0, character: str = "",
                variant: str = "", favorite: bool | None = None, upscale: bool | None = None, search: str = "") -> Any:
        """Output index, newest first. before/after: time (paging)."""
        return m.outputs.list(limit=count, before=before, after=after, char_id=character, version_id=variant, star=favorite, upscale=upscale,
                              text=search, llm=caller == LLM)

    @private.post("/outputs/scan", response_model=M.Ok, tags=["Images"])
    def scan() -> Any:
        """Finds images added or deleted outside the app; the "outputs" event is sent when done."""
        m.outputs.request_scan()
        return M.Ok()

    # The gallery is for the window only: none of its endpoints is open to agents (nor is it in the CLI or MCP).

    @private.get("/gallery", response_model=M.GalleryPage, tags=["Gallery"])
    def gallery(count: Annotated[int, Query(ge=1, le=5000)] = 300, cursor: str = "", search: str = "", character: str = "", variant: str = "",
                folder: str = "", favorite: bool = False, upscale: bool | None = None, after: float = 0, before: float = 0) -> Any:
        """One page of the output folder, newest first. character "-": images not linked to a character; folder ".": only the main folder."""
        return m.outputs.gallery(limit=count, cursor=cursor, text=search, char_id=character, version_id=variant, folder=folder, star=favorite,
                                 upscale=upscale, after=after, before=before)

    @private.get("/gallery/filters", response_model=M.GalleryFilters, tags=["Gallery"])
    def gallery_filters() -> Any:
        return m.outputs.facets()

    @private.post("/favorite", response_model=M.SelectImage, tags=["Images"])
    def star(req: M.SelectImage) -> Any:
        """Turns the favorite on or off (FAV in the file name); returns the image's new name."""
        return M.SelectImage(image=m.outputs.toggle_star(req.image))

    @public.post("/contact", response_model=M.ContactResult, tags=["Images"])
    def contact(req: M.ImageList, caller: Caller) -> Any:
        """Joins the images in one labeled sheet; returns the file paths."""
        cells = []
        for ref in req.images:
            path = m.outputs.locate(ref)
            allowed_image(caller, path)
            cells.append((path, path.stem))
        return M.ContactResult(contact=[str(p) for p in imaging.contact_sheets(m.work / "contact", cells, "images", req.cell)])

    @private.post("/show-in-folder", response_model=M.Ok, tags=["Images"])
    def show(req: M.ShowFolder) -> Any:
        """Opens in File Explorer."""
        if req.place == "image":
            reveal(m.outputs.locate(req.name), True)
            return M.Ok()
        folders = {**{f.field.removesuffix("_folder"): f.path for f in m.folders()}, "release": m.releases.folder / req.name, "data": m.root}
        folder = folders.get(req.place)
        if not folder or not Path(folder).is_dir():
            raise NotFound(_("Folder not found."), _("Check Settings > Folders."))
        reveal(Path(folder), False)
        return M.Ok()

    @public.post("/upload", response_model=M.Uploaded, tags=["Images"])
    async def upload(request: Request, name: str) -> Any:
        """A dropped image (body: the file's bytes): returns a name for img2img, upscale or adding from a PNG."""
        got = await run_in_threadpool(m.inputs.add, await request.body(), name)
        return M.Uploaded(image=got.name, name=got.original, width=got.size[0], height=got.size[1])

    @public.get("/png-summary", response_model=M.PngSummary, tags=["Images"])
    def png_summary(image: str, caller: Caller) -> Any:
        """Before adding a character from a PNG: the prompt fields and settings found."""
        allowed_source(caller, image)
        return adding.inspect(wf.extract_from_png(str(m.inputs.take(image).path)))

    @public.post("/draft", response_model=M.PromptDraft, tags=["Images"])
    async def draft(request: Request, name: str) -> Any:
        """Prompt draft from a PNG or .txt (body: the file's bytes); the character's base prompt is left out."""
        make = drafts.from_text if name.lower().endswith(".txt") else drafts.from_png
        return await run_in_threadpool(make, m, await request.body())

    @public.get("/draft", response_model=M.PromptDraft, tags=["Images"])
    def draft_of(image: str, caller: Caller) -> Any:
        """Prompt draft from a generated image ("Add to tests", "Move to Studio")."""
        path = m.outputs.locate(image)
        allowed_image(caller, path)
        return drafts.from_png(m, path.read_bytes())

    # --- Lab -------------------------------------------------------------------------------------------------------------

    @private.get("/grids", response_model=list[M.GridRecord], tags=["Lab"])
    def tables() -> Any:
        return m.tables.list()

    @private.post("/grids", response_model=M.Grid, tags=["Lab"])
    def new_table(req: M.SaveGrid) -> Any:
        return m.tables.open(m.tables.save("", req))

    @private.get("/grids/{grid_id}", response_model=M.Grid, tags=["Lab"])
    def table(grid_id: str) -> Any:
        """Columns, rows, cells and their state. The grid of an epoch test is opened with "e:<project>"."""
        return m.tables.open(grid_id)

    @private.put("/grids/{grid_id}", response_model=M.Grid, tags=["Lab"])
    def save_table(grid_id: str, req: M.SaveGrid) -> Any:
        """The whole definition. If a removed column or row is added back, its images are still there."""
        return m.tables.open(m.tables.save(grid_id, req))

    @private.post("/grids/{grid_id}/generate", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Lab"])
    async def produce_table(grid_id: str, req: M.GenerateGrid, source: Source) -> Any:
        """Generates missing, old and faulty cells. The previous grid of the same kind stays, older ones are cleaned up."""
        return await launch(lambda: m.tables.produce(grid_id, req), source, dry=req.dry_run)

    @private.patch("/grids/{grid_id}/column", response_model=M.Ok, tags=["Lab"])
    def mark(grid_id: str, key: str, req: M.ColumnMark) -> Any:
        """Finalist / eliminated mark and note. Epoch grids use the same endpoint (e:<project>)."""
        m.tables.mark(grid_id, key, req)
        return M.Ok()

    @private.post("/grids/{grid_id}/apply", response_model=M.AppliedColumn, tags=["Lab"])
    def apply(grid_id: str, req: M.ApplyColumn, source: Source) -> Any:
        """Applies the column to the character, or makes a new variant or character from it."""
        out = m.tables.apply(grid_id, req, source)
        char_id = out["character_id"]
        return M.AppliedColumn(**out, history=max(m.characters.last_entry(char_id, "add"), m.characters.last_entry(char_id, "edit")))

    @private.post("/grids/{grid_id}/save", response_model=M.PathResult, tags=["Lab"])
    def export(grid_id: str, req: M.GridImage) -> Any:
        """Saves the grid as one JPEG."""
        return M.PathResult(path=str(m.tables.export(grid_id, req)))

    @public.post("/test", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Lab"])
    async def llm_test(req: M.TestRequest, source: Source) -> Any:
        """Builds and starts a comparison grid: character or LoRA columns, optionally with one setting sweep."""
        spec = await run_in_threadpool(m.tables.requested, req)

        def make() -> Plan:
            plan = m.tables.dry(spec)
            limit = m.settings.current.approval_limit if source != "user" else 0
            if req.dry_run or (limit and len(plan.items) > limit and not req.approved):
                return plan             # a request without approval leaves no grid behind; launch reports the limit
            return m.tables.produce(m.tables.save("", spec, source), M.GenerateGrid())

        out = await launch(make, source, dry=req.dry_run, approved=req.approved)
        if out.plan and req.saved:
            out.plan.rows = []
        out.hidden = req.saved
        return out

    # --- Epoch test ---------------------------------------------------------------------------------------------------------

    @private.get("/epoch", response_model=M.Trainings, tags=["Epoch test"])
    def trainings() -> Any:
        """Trainings in the training folder; new: number of epochs not seen yet."""
        return m.epochs.trainings()

    @private.get("/epoch/{project}", response_model=M.EpochProject, tags=["Epoch test"])
    def project(project: str) -> Any:
        """The whole project; set up the first time it is opened."""
        return m.epochs.view(project)

    @private.patch("/epoch/{project}", response_model=M.EpochProject, tags=["Epoch test"])
    def edit_project(project: str, req: M.EpochSetup) -> Any:
        m.epochs.update(project, req)
        return m.epochs.view(project)

    @private.post("/epoch/{project}/seen", response_model=M.Ok, tags=["Epoch test"])
    def seen(project: str) -> Any:
        """Clears the "new epoch" mark."""
        m.epochs.seen(project)
        return M.Ok()

    @private.post("/epoch/{project}/generate", response_model=M.GenerationResult, response_model_by_alias=True, tags=["Epoch test"])
    async def produce_epochs(project: str, req: M.GenerateGrid, source: Source) -> Any:
        """Missing, old and faulty cells. If the project's lock is on, other jobs wait until the test finishes. The previous
        test stays, older ones are cleaned up."""
        hold = bool((await run_in_threadpool(m.epochs.load, project))["lock"])
        return await launch(lambda: m.epochs.produce(project, req), source, dry=req.dry_run, hold=hold)

    @private.post("/epoch/{project}/winner", response_model=M.EpochProject, tags=["Epoch test"])
    def winner(project: str, req: M.SelectWinner) -> Any:
        m.epochs.set_winner(project, req)
        return m.epochs.view(project)

    @private.get("/dataset", response_model=list[M.DatasetFolder], tags=["Epoch test"])
    def datasets() -> Any:
        """Dataset folders with captions."""
        return m.epochs.datasets()

    @private.get("/dataset/frame", tags=["Epoch test"], response_class=FileResponse)
    def frame(request: Request, dataset: str, name: str, size: Side = 0) -> Response:
        """Dataset frame ("Original" column)."""
        return serve(request, m.epochs.frame_path(dataset, name), size, False)

    @private.post("/epoch/{project}/blind", response_model=M.BlindSession, tags=["Epoch test"])
    def start_blind(project: str, req: M.StartBlind) -> Any:
        """New blind comparison: eliminated, missing, old and faulty cells are left out."""
        return m.blind.start(project, req)

    @private.get("/blind/{session}", response_model=M.BlindSession, tags=["Epoch test"])
    def blind(session: str) -> Any:
        return m.blind.view(session)

    @private.post("/blind/{session}/select", response_model=M.BlindSession, tags=["Epoch test"])
    def choose(session: str, req: M.BlindSelection) -> Any:
        """The result opens when the last row is chosen."""
        return m.blind.choose(session, req)

    @private.delete("/blind/{session}", response_model=M.Ok, tags=["Epoch test"])
    def cancel_blind(session: str) -> Any:
        m.blind.cancel(session)
        return M.Ok()

    @private.get("/blind/{session}/{no}/{position}", tags=["Epoch test"], response_class=FileResponse)
    def blind_image(request: Request, session: str, no: int, position: int, size: Side = 0) -> Response:
        """Image of an option; the reply never contains the file name or epoch."""
        return serve(request, m.outputs.locate(m.blind.image(session, no, position)), size, False)

    # --- Release -----------------------------------------------------------------------------------------------------------------

    @private.post("/release", response_model=M.Release, tags=["Release"])
    def publish(req: M.ReleaseRequest) -> Any:
        """Renamed, verified copy of the winner + notes.json."""
        return m.releases.publish(req)

    @public.get("/release", response_model=list[str], tags=["Release"])
    def releases() -> Any:
        return m.releases.names()

    @public.get("/release-summary", response_model=list[M.ReleaseSummary], tags=["Release"])
    def release_overview() -> Any:
        """Releases, and trainings with a winner that is not prepared for release yet."""
        return m.releases.overview()

    @public.get("/release/{name}", response_model=M.Release, tags=["Release"])
    def release(name: str) -> Any:
        """Everything about the winning LoRA (for the page text an agent writes); also finds an unreleased winner."""
        return m.releases.facts(name)

    @public.post("/release/{name}/showcase", response_model=M.Release, tags=["Release"])
    def showcase(name: str, req: M.AddShowcase, caller: Caller) -> Any:
        """Adds showcase images with their prompts and seeds."""
        for ref in req.images:
            path = m.outputs.locate(ref) if not Path(ref).is_absolute() else Path(ref)
            if caller == LLM and Path(m.output_dir()).resolve() not in path.resolve().parents:
                raise AppError("Only images from ComfyUI's output folder can be added to the showcase.", code="permission", status=403)
            allowed_image(caller, path)
        return m.releases.add_showcase(name, req.images)

    # --- Agent area ----------------------------------------------------------------------------------------------------------------

    @public.get("/guide", response_model=M.Guide, tags=["Agent area"])
    def guide() -> Any:
        """Main guide and list of topics."""
        return m.knowledge.guide()

    @public.get("/guide/{topic}", response_model=M.Ok, tags=["Agent area"])
    def guide_topic(topic: str) -> Any:
        """Text of the topic (message): the app's part + the user's notes."""
        return M.Ok(message=m.knowledge.topic(topic), id=topic)

    @public.post("/note", response_model=M.NoteResult, tags=["Agent area"])
    def write_note(req: M.WriteNote, source: Source, caller: Caller) -> Any:
        """Short note for a topic or character; the previous state is kept."""
        if m.knowledge.is_character(req.target):
            can_edit(caller)
        return m.knowledge.note(req, source)

    @private.get("/llm", response_model=M.LlmLink, tags=["Agent area"])
    def llm_connection() -> Any:
        """The agent folder, where the img2agent command is, and a ready MCP configuration."""
        return notes.connection(m.root)

    # --- Backup --------------------------------------------------------------------------------------------------------------------

    @private.get("/backup", response_model=M.BackupStatus, tags=["Backup"])
    def backups() -> Any:
        return m.backups.describe()

    @private.post("/backup", response_model=M.BackupStatus, tags=["Backup"])
    def backup_now(send: bool = False) -> Any:
        """Back up now; send: to the Git repository too."""
        m.backups.take(force=True)
        if send:
            m.backups.push()
        return m.backups.describe()

    @private.post("/backup/test", response_model=M.Ok, tags=["Backup"])
    def probe_repository(req: M.GitUrl) -> Any:
        """Whether the Git repository can be reached; sends and saves nothing."""
        return M.Ok(message=m.backups.probe(req.address))

    @private.post("/backup/remote", response_model=M.Ok, tags=["Backup"])
    def restore_remote(req: M.GitUrl) -> Any:
        """Downloads the latest data from the Git repository and switches to it. The engine restarts; the current state is backed up first."""
        m.backups.request_restore(m.backups.download(req.address))
        if stop:
            stop()
        return M.Ok(message=_("It will be restored when the engine restarts."))

    @private.post("/backup/{name}/restore", response_model=M.Ok, tags=["Backup"])
    def restore_backup(name: str) -> Any:
        """The engine closes; when it opens again the data is as in that backup. The current state is backed up first."""
        m.backups.request_restore(name)
        if stop:
            stop()
        return M.Ok(message=_("It will be restored when the engine restarts."))

    app.include_router(public)
    app.include_router(private)

    # --- Events -------------------------------------------------------------------------------------------------------------------------

    @app.websocket("/events")
    async def events(ws: WebSocket) -> None:
        """The window's event stream. Client message: {"kind": "watch", "open": true} asks for the live preview."""
        host, origin = ws.headers.get("host", ""), ws.headers.get("origin")
        if (port and host not in (f"127.0.0.1:{port}", f"localhost:{port}")) or (origin and origin not in allowed) \
                or keys.caller_of(ws.query_params.get("key", "")) != APP:
            await ws.close(4401)
            return
        await ws.accept()
        loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        box: asyncio.Queue[str | bytes] = asyncio.Queue()
        watching = False

        def push(message: str | bytes, droppable: bool) -> None:
            if not droppable or box.qsize() < 50:          # a slow window skips progress, never results
                box.put_nowait(message)

        def on_event(kind: str, data: dict[str, Any]) -> None:
            if kind == "preview":
                if not watching:
                    return
                head = json.dumps({k: data[k] for k in ("job_id", "no", "kind")}).encode()
                message: str | bytes = len(head).to_bytes(4, "big") + head + data["data"]
            else:
                message = json.dumps({"kind": kind, "data": data}, ensure_ascii=False)
            loop.call_soon_threadsafe(push, message, kind in ("preview", "progress"))

        off = m.events.listen(on_event)
        await run_in_threadpool(m.window, 1)

        async def sender() -> None:
            while True:
                message = await box.get()
                await (ws.send_bytes(message) if isinstance(message, bytes) else ws.send_text(message))

        task = asyncio.create_task(sender())
        try:
            await ws.send_text(json.dumps({"kind": "hello", "data": {"version": __version__}}))
            while True:
                message = await ws.receive_json()
                if isinstance(message, dict) and message.get("kind") == "watch" and bool(message.get("open")) != watching:
                    watching = not watching
                    m.watcher(1 if watching else -1)
        except (WebSocketDisconnect, ValueError, RuntimeError, KeyError):
            pass
        finally:
            task.cancel()
            off()
            if watching:
                m.watcher(-1)
            await run_in_threadpool(m.window, -1)
            activity.last = time.time()

    return app
