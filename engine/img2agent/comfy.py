"""ComfyUI HTTP/WebSocket client.

Sends one job to the queue and waits until it ends. The end is followed over the websocket; in case a message is
missed, /history is checked now and then even while the websocket is open, and polled if there is no websocket. Waiting
does not raise errors but returns them in JobResult: one error should not stop a whole batch.

Step progress ("progress": value / max, which node) and live preview frames (binary messages) are also read from the
websocket; both are passed on through optional callbacks.
"""

from __future__ import annotations

import json
import os
import re
import select
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit

import requests
import websocket

from img2agent import AppError
from img2agent.i18n import _
from img2agent.locks import slow

POLL_INTERVAL = 2.0
WS_HISTORY_CHECK_INTERVAL = 15.0
#: If ComfyUI cannot be reached at all for this many seconds, stop waiting (it was closed or crashed).
UNREACHABLE_AFTER = 90.0
#: If the port of a ComfyUI on this computer refuses connections, the process is dead (a busy ComfyUI accepts and answers
#: late): stop waiting after this many checks in a row at this interval.
DEAD_CHECKS, DEAD_INTERVAL = 3, 0.3
#: While the job is not in the history, look at the queue this often. If it is in neither, ComfyUI was restarted (or the
#: job was deleted from the queue) and the job will never finish.
QUEUE_CHECK_INTERVAL = 10.0
#: How many checks in a row must miss the job in both places before it counts as lost.
LOST_CHECKS = 2
#: Model and LoRA lists are kept in memory this many seconds (so that new files show up soon).
OPTIONS_TTL = 20.0
#: A busy ComfyUI answers late but accepts the connection at once; an address where nothing is should not hold a request.
CONNECT_SECONDS = 3.0

#: Live preview method requested from ComfyUI (only for this app's jobs; ComfyUI's own setting does not change). In a new
#: ComfyUI "auto" is latent2rgb: a cheap, small image at every step.
PREVIEW_METHOD = "auto"
#: ComfyUI's binary websocket messages: the first 4 bytes are the event type. 1: [image type (1 JPEG, 2 PNG)][image];
#: 4: [JSON length][JSON (prompt_id …)][image] (only sent to clients that support it).
_PREVIEW_IMAGE = 1
_PREVIEW_WITH_METADATA = 4
_IMAGE_TYPES = {1: "image/jpeg", 2: "image/png"}

#: Kinds of errors
CONNECTION = "connection"   # ComfyUI cannot be reached
VALIDATION = "validation"   # the job was refused (missing model/LoRA...); trying again is pointless
RUNTIME = "runtime"         # an error while generating (VRAM, node error, timeout)


class ComfyError(AppError):
    def __init__(self, message: str, kind: str = RUNTIME, hint: str = "") -> None:
        super().__init__(message, hint, "comfy_closed" if kind == CONNECTION else "comfy", 502)
        self.kind = kind


@dataclass
class JobResult:
    prompt_id: str = ""
    ok: bool = False
    error: str = ""
    error_kind: str = ""
    images: list[dict[str, Any]] = field(default_factory=list)
    duration: float = 0.0
    #: Nodes that really ran in this job, and nodes that came from ComfyUI's cache (for the LoRA check).
    executed: set[str] = field(default_factory=set)
    cached: set[str] | None = None
    #: When the job started, and the websocket session; if the session changed, ComfyUI may have restarted.
    started_at: float = 0.0
    session: int = 0


class ComfyClient:
    def __init__(
        self,
        base_url: str,
        ws_url: str = "",
        http_timeout: float = 10.0,
        use_websocket: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.ws_url = ws_url or ("ws" + self.base_url[4:] + "/ws")
        self.client_id = uuid.uuid4().hex
        self.http_timeout = http_timeout
        self.use_websocket = use_websocket
        self.session = 0             # goes up with every new websocket connection
        self._ws: Any = None
        self._session = requests.Session()
        self._options: tuple[float, dict[str, list[str]]] | None = None
        self._stats: tuple[float, dict[str, Any]] | None = None

    # --- Info --------------------------------------------------------------------

    def _get_json(self, path: str, timeout: float | None = None) -> Any:
        slow(f"ComfyUI {path}")
        try:
            r = self._session.get(f"{self.base_url}{path}", timeout=(CONNECT_SECONDS, timeout or self.http_timeout))
            r.raise_for_status()
            return r.json()
        except requests.RequestException as exc:
            raise ComfyError(
                _("Could not connect to ComfyUI ({url}): {error}", url=self.base_url, error=exc.__class__.__name__),
                CONNECTION,
                _("ComfyUI may be closed; start it or check its address in Settings."),
            ) from exc
        except ValueError as exc:
            raise ComfyError(
                _("Unexpected answer from {url}; is it the address of ComfyUI?", url=self.base_url), CONNECTION
            ) from exc

    def system_stats(self) -> dict[str, Any]:
        """Raises if something else than ComfyUI answers."""
        # Remembered for a few seconds: one request may need it more than once.
        if self._stats and time.time() - self._stats[0] < 3:
            return self._stats[1]
        data = self._get_json("/system_stats")
        if not (isinstance(data, dict) and isinstance(data.get("system"), dict) and isinstance(data.get("devices"), list)):
            raise ComfyError(_("Unexpected answer from {url}; is it the address of ComfyUI?", url=self.base_url), CONNECTION)
        self._stats = (time.time(), data)
        return data

    def check(self) -> tuple[bool, str]:
        """(can it be reached, short message)."""
        try:
            data = self.system_stats()
        except ComfyError as exc:
            return False, str(exc)
        devices = data.get("devices") or []
        name = str(devices[0].get("name", "")) if devices and isinstance(devices[0], dict) else ""
        # "cuda:0 NVIDIA GeForce RTX 5060 Ti : cudaMallocAsync" -> the graphics card's name is enough
        name = name.split(" : ")[0].replace("cuda:0 ", "")
        text = _("ComfyUI is reachable ({url})", url=self.base_url)
        return True, f"{text} · {name}" if name else text

    def model_folders(self) -> dict[str, list[str]]:
        """Kind of model -> the folders ComfyUI reads, extra model paths included. Empty if this ComfyUI does not tell."""
        try:
            data = self._get_json("/internal/folder_paths")
        except ComfyError:
            return {}
        return {str(k): [str(p) for p in v if Path(str(p)).is_absolute()] for k, v in data.items()
                if isinstance(v, list)} if isinstance(data, dict) else {}

    def directories(self, near: Path | None = None) -> dict[str, Any]:
        """{base, output, models: {kind: folders}} as far as ComfyUI tells. near: folder of the program that starts it; the
        portable version reports a relative path to main.py."""
        try:
            argv = [str(a) for a in self.system_stats()["system"].get("argv") or []]
        except ComfyError:
            return {}
        found: dict[str, Any] = {}
        for flag, key in (("--output-directory", "output"), ("--base-directory", "base")):
            value = _argument(argv, flag)
            if value and Path(value).is_absolute():
                found[key] = value
        folders = self.model_folders()
        if "base" not in found:
            main = Path(argv[0]) if argv and argv[0].lower().endswith(".py") else None
            own = next((Path(p).parent for p in folders.get("custom_nodes", []) if Path(p).name == "custom_nodes"), None)
            if main and main.is_absolute():
                own = main.parent
            elif own is None and main and near and (near / main).is_file():
                own = (near / main).parent
            if own:
                found["base"] = str(own)
        if "output" not in found:
            # ComfyUI also reads models saved under its output folder, so that folder shows up in the lists.
            models = str(Path(found["base"]) / "models").lower() if "base" in found else ""
            checkpoints = {str(Path(p).parent).lower() for p in folders.get("checkpoints", []) if Path(p).name == "checkpoints"}
            near_loras = [str(Path(p).parent) for p in folders.get("loras", []) if Path(p).name == "loras"]
            outputs = [p for p in near_loras if p.lower() != models and p.lower() in checkpoints and Path(p).name.lower() == "output"]
            if outputs:
                found["output"] = outputs[-1]
        kept = {k: folders[k] for k in ("loras", "checkpoints", "diffusion_models", "text_encoders") if folders.get(k)}
        if kept:
            found["models"] = kept
        return found

    def queue_info(self) -> dict[str, int]:
        data = self._get_json("/queue")
        if not isinstance(data, dict):
            return {"running": 0, "pending": 0}
        return {
            "running": len(data.get("queue_running") or []),
            "pending": len(data.get("queue_pending") or []),
        }

    def options(self, fresh: bool = False) -> dict[str, list[str]]:
        """The checkpoint, LoRA, sampler and scheduler names ComfyUI knows.

        "unets": models in the diffusion_models folder (such as Anima; loaded with UNETLoader).
        """
        if self._options is not None and not fresh and time.time() - self._options[0] < OPTIONS_TTL:
            return self._options[1]
        wanted = {
            "checkpoints": ("CheckpointLoaderSimple", "ckpt_name"),
            "unets": ("UNETLoader", "unet_name"),
            "loras": ("LoraLoader", "lora_name"),
            "samplers": ("KSampler", "sampler_name"),
            "schedulers": ("KSampler", "scheduler"),
        }
        cache: dict[str, Any] = {}
        out: dict[str, list[str]] = {}
        for key, (cls, field_name) in wanted.items():
            if cls not in cache:
                cache[cls] = self._get_json(f"/object_info/{cls}", timeout=30)
            try:
                spec = cache[cls][cls]["input"]["required"][field_name]
                # Old format: [[list], {...}]   New format: ["COMBO", {"options": [...]}]
                values = spec[0] if isinstance(spec[0], list) else spec[1].get("options", [])
                out[key] = [str(v) for v in values]
            except (KeyError, IndexError, TypeError, AttributeError):
                out[key] = []
        self._options = (time.time(), out)
        return out

    def node_options(self, cls: str, field_name: str) -> list[str] | None:
        """The values in a node's dropdown (such as UpscaleModelLoader's models). None if ComfyUI does not have the node
        (its extension is not installed); an empty list if the field is not found."""
        data = self._get_json(f"/object_info/{cls}", timeout=30)
        info = data.get(cls) if isinstance(data, dict) else None
        if not isinstance(info, dict):
            return None
        inputs = info.get("input") if isinstance(info.get("input"), dict) else {}
        spec = (inputs.get("required") or {}).get(field_name) or (inputs.get("optional") or {}).get(field_name)
        try:
            values = spec[0] if isinstance(spec[0], list) else spec[1].get("options", [])
            return [str(v) for v in values]
        except (KeyError, IndexError, TypeError, AttributeError):
            return []

    def upload_image(self, data: bytes, filename: str, subfolder: str = "img2agent") -> str:
        """Uploads an image to ComfyUI's input folder; returns the name to give to LoadImage.

        If a different image has the same name, ComfyUI adds something like "(1)" and does not overwrite it.
        """
        slow("ComfyUI /upload")
        try:
            r = self._session.post(
                f"{self.base_url}/upload/image",
                files={"image": (filename, data)},
                data={"subfolder": subfolder, "type": "input", "overwrite": "false"},
                timeout=max(self.http_timeout, 60),
            )
            r.raise_for_status()
            info = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise ComfyError(_("The image could not be uploaded to ComfyUI: {name}", name=filename), CONNECTION) from exc
        name, sub = str(info.get("name") or filename), str(info.get("subfolder") or "")
        return f"{sub}/{name}" if sub else name

    def view(self, filename: str, subfolder: str = "", kind: str = "output") -> bytes:
        """The bytes of a generated image (works even if the output folder is not known)."""
        query = urlencode({"filename": filename, "subfolder": subfolder, "type": kind})
        try:
            r = self._session.get(f"{self.base_url}/view?{query}", timeout=30)
            r.raise_for_status()
            return r.content
        except requests.RequestException as exc:
            raise ComfyError(_("The image could not be read from ComfyUI: {name}", name=filename), CONNECTION) from exc

    # --- Websocket ----------------------------------------------------------------

    def _ensure_ws(self) -> Any:
        if not self.use_websocket:
            return None
        if self._ws is not None:
            return self._ws
        try:
            ws = websocket.WebSocket()
            ws.connect(f"{self.ws_url}?{urlencode({'clientId': self.client_id})}", timeout=self.http_timeout)
            ws.settimeout(1.0)
            self._ws = ws
            self.session += 1
        except Exception:  # noqa: BLE001 - without it, polling is used
            self._ws = None
        return self._ws

    def port_closed(self) -> bool:
        """Whether the port of a local ComfyUI is closed. For a remote one a network failure looks the same: False."""
        parts = urlsplit(self.base_url)
        if not is_local(self.base_url):
            return False
        try:
            socket.create_connection((parts.hostname, parts.port or 80), timeout=0.6).close()
        except OSError:
            return True
        return False

    def _drop_ws(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:  # noqa: BLE001
                pass
        self._ws = None

    def close(self) -> None:
        self._drop_ws()
        self._session.close()

    # --- Queue -------------------------------------------------------------------

    def queue_prompt(self, workflow: dict[str, Any], preview: str = "") -> str:
        """preview: live preview method for this job ("" = ComfyUI's own setting). An old ComfyUI ignores the unknown
        extra_data key."""
        body: dict[str, Any] = {"prompt": workflow, "client_id": self.client_id}
        if preview:
            body["extra_data"] = {"preview_method": preview}
        slow("ComfyUI /prompt")
        try:
            r = self._session.post(f"{self.base_url}/prompt", json=body, timeout=self.http_timeout)
        except requests.RequestException as exc:
            raise ComfyError(_("The job could not be sent: {error}", error=exc.__class__.__name__), CONNECTION) from exc
        if r.status_code >= 400:
            raise format_prompt_error(r)
        try:
            prompt_id = str(r.json().get("prompt_id", ""))
        except (ValueError, AttributeError) as exc:
            raise ComfyError(_("ComfyUI's answer is not in the expected format; is the address right?"), CONNECTION) from exc
        if not prompt_id:
            raise ComfyError(_("ComfyUI did not return a job number."), RUNTIME)
        return prompt_id

    def history(self, prompt_id: str) -> dict[str, Any] | None:
        return self._history_entry(prompt_id)[1]

    def _history_entry(self, prompt_id: str) -> tuple[bool, dict[str, Any] | None]:
        """(was ComfyUI reached, the job's history entry or None). "Not reached" and "not finished yet" are kept apart:
        if the first lasts too long, waiting stops."""
        slow("ComfyUI /history")
        try:
            r = self._session.get(f"{self.base_url}/history/{prompt_id}", timeout=self.http_timeout)
            r.raise_for_status()
            data = r.json()
        except (requests.RequestException, ValueError):
            return False, None
        entry = data.get(prompt_id) if isinstance(data, dict) else None
        return True, entry if isinstance(entry, dict) else None

    def has_jobs(self) -> bool:
        """Whether ComfyUI has running or waiting jobs (including ones started by hand)."""
        data = self._get_json("/queue")
        return isinstance(data, dict) and any(data.get(k) for k in ("queue_running", "queue_pending"))

    def in_queue(self, prompt_id: str) -> bool | None:
        """Whether the job is in ComfyUI's queue (running or waiting). Each item there is [number, prompt_id, workflow, …].
        None if ComfyUI cannot be reached or the format is unknown: the job is then not counted as lost, so that another
        ComfyUI version does not drop a long job by mistake."""
        try:
            data = self._get_json("/queue")
        except ComfyError:
            return None
        keys = ("queue_running", "queue_pending")
        if not isinstance(data, dict) or not all(isinstance(data.get(k), list) for k in keys):
            return None
        ids: set[str] = set()
        for item in (item for k in keys for item in data[k]):
            if isinstance(item, list) and len(item) > 1:
                ids.add(str(item[1]))
            elif isinstance(item, dict) and (item.get("prompt_id") or item.get("id")):
                ids.add(str(item.get("prompt_id") or item.get("id")))
            else:
                return None
        return prompt_id in ids

    def _command(self, path: str, body: dict[str, Any]) -> bool:
        slow(f"ComfyUI {path}")
        try:       # also called from another thread, so the shared session is not used
            return requests.post(f"{self.base_url}{path}", json=body, timeout=self.http_timeout).ok
        except requests.RequestException:
            return False

    def interrupt(self, prompt_id: str) -> None:
        """Interrupts only this job: stops it if it is running, takes it out of ComfyUI's queue if it is waiting. A job the
        user started by hand in ComfyUI is not touched."""
        self._command("/queue", {"delete": [prompt_id]})
        self._command("/interrupt", {"prompt_id": prompt_id})

    def free(self) -> bool:
        """Empties ComfyUI's execution cache and models, so that a LoRA changed under the same name is read again."""
        return self._command("/free", {"unload_models": True, "free_memory": True})

    def logs(self) -> list[dict[str, str]] | None:
        """ComfyUI's last log lines [{t, m}] (a limited window); None if it cannot be read."""
        try:
            data = self._get_json("/internal/logs/raw")
        except ComfyError:
            return None
        entries = data.get("entries") if isinstance(data, dict) else None
        return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else None

    # --- Waiting ------------------------------------------------------------------

    def wait(
        self,
        prompt_id: str,
        max_wait: float,
        on_tick: Callable[[], None] | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_preview: Callable[[bytes, str], None] | None = None,
        fresh: bool = False,
    ) -> JobResult:
        """Waits until the job ends. on_tick is called about once a second (more often when messages arrive).

        on_progress(value, max, node id): ComfyUI's progress (sampler step, upscale tile…). on_preview(bytes, type): a live
        preview frame. Both only arrive over the websocket. If ComfyUI does not answer for UNREACHABLE_AFTER seconds, or
        the job is in neither the queue nor the history (ComfyUI was restarted), it returns an error without waiting for
        max_wait.
        """
        started = time.time()
        executed: set[str] = set()
        cached: set[str] | None = None
        session = self.session
        ws_error = ""
        finished = False
        # A new job's messages are waiting in the websocket: looking at the history at once would skip them (steps, which
        # node ran) for a very quick job. A resumed job may have finished long ago.
        last_check = started if fresh else 0.0
        last_queue = started          # the job was just sent; the first queue check comes a little later
        down_since: float | None = None
        missing = 0

        def done(result: JobResult) -> JobResult:
            result.duration = time.time() - started
            result.executed, result.started_at = executed, started
            result.cached = cached if cached is not None else result.cached
            result.session = session if session == self.session else 0
            return result

        def from_history(entry: dict[str, Any]) -> JobResult:
            result = _result_from_history(prompt_id, entry)
            if not result.ok and ws_error:
                result.error = ws_error
            return done(result)

        dead = 0
        while time.time() - started < max_wait:
            if on_tick is not None:
                on_tick()
            if (self._ws is None and self.use_websocket) or down_since:
                dead = dead + 1 if self.port_closed() else 0
                if dead >= DEAD_CHECKS:
                    return done(JobResult(prompt_id, error=_("ComfyUI was closed or crashed."), error_kind=CONNECTION))
                if dead:
                    time.sleep(DEAD_INTERVAL)
                    continue
            ws = self._ensure_ws()
            if ws is None and self.use_websocket and self.port_closed():
                continue            # it closed just now: asking for the history would take seconds
            if ws is not None:
                try:
                    raw = ws.recv()
                except Exception as exc:  # noqa: BLE001 - including a timeout
                    if not _is_timeout(exc):
                        self._drop_ws()
                        time.sleep(DEAD_INTERVAL)       # give a dying process time to close its port, which is checked next
                    raw = None
                if isinstance(raw, (bytes, bytearray)):
                    frame = _preview_frame(raw, prompt_id) if on_preview is not None else None
                    if frame is not None:
                        on_preview(*frame)
                    raw = None
                msg = None
                if raw:
                    try:
                        msg = json.loads(raw)
                    except (json.JSONDecodeError, TypeError):
                        msg = None
                data = msg.get("data") if isinstance(msg, dict) and isinstance(msg.get("data"), dict) else {}
                # Another job's message is skipped (but not the history check below).
                if isinstance(msg, dict) and data.get("prompt_id") in (None, prompt_id):
                    mtype = str(msg.get("type", ""))
                    if mtype == "progress":
                        if on_progress is not None:
                            _report_progress(data, on_progress)
                    elif mtype == "execution_cached":
                        cached = {str(n) for n in data.get("nodes") or []}
                    elif mtype == "executing" and data.get("node") is not None:
                        executed.add(str(data["node"]))
                    elif mtype == "execution_error":
                        ws_error, finished = _format_exec_error(data), True
                    elif mtype == "execution_interrupted":
                        ws_error, finished = _("The generation was interrupted."), True
                    elif mtype == "executing" and data.get("node") is None and data.get("prompt_id"):
                        finished = True

            ws_due = ws is not None and time.time() - last_check > WS_HISTORY_CHECK_INTERVAL
            if finished or ws is None or ws_due:
                last_check = time.time()
                reached, entry = self._history_entry(prompt_id)
                if entry is not None:
                    return from_history(entry)
                if finished:
                    return done(
                        JobResult(prompt_id, ok=not ws_error, error=ws_error,
                                  error_kind=RUNTIME if ws_error else "")
                    )
                if not reached:
                    down_since = down_since or time.time()
                    if time.time() - down_since >= UNREACHABLE_AFTER:
                        return done(JobResult(
                            prompt_id, error=_("ComfyUI has not answered for {n} seconds; it may have been closed or crashed.",
                                               n=int(UNREACHABLE_AFTER)), error_kind=CONNECTION))
                else:
                    down_since = None
                    if time.time() - last_queue >= QUEUE_CHECK_INTERVAL:
                        last_queue = time.time()
                        queued = self.in_queue(prompt_id)
                        if queued is False:
                            # Not in the queue: it may have finished meanwhile, so look at the history once more.
                            reached, entry = self._history_entry(prompt_id)
                            if entry is not None:
                                return from_history(entry)
                            missing += 1 if reached else 0
                            if missing >= LOST_CHECKS:
                                return done(JobResult(
                                    prompt_id, error=_("The job is no longer in ComfyUI: ComfyUI may have been restarted or the job "
                                                       "deleted from its queue."), error_kind=RUNTIME))
                        elif queued:
                            missing = 0
                if ws is None:
                    time.sleep(POLL_INTERVAL)

        return done(
            JobResult(prompt_id, error=_("The generation did not finish within {n} seconds (timeout).", n=int(max_wait)),
                      error_kind=RUNTIME)
        )

    def run(
        self,
        workflow: dict[str, Any],
        max_wait: float,
        on_tick: Callable[[], None] | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_preview: Callable[[bytes, str], None] | None = None,
        on_queued: Callable[[str], None] | None = None,
    ) -> JobResult:
        """Send + wait. Does not raise; fills JobResult.error.

        The websocket is opened BEFORE the job is sent, so that the first steps are not missed. If on_preview is given and
        there is a websocket, ComfyUI is asked for a live preview of this job (PREVIEW_METHOD)."""
        live = self._ensure_ws() is not None
        started = time.time()        # before sending: the log lines of the first nodes belong to this job too
        try:
            prompt_id = self.queue_prompt(workflow, preview=PREVIEW_METHOD if live and on_preview else "")
        except ComfyError as exc:
            return JobResult(error=str(exc), error_kind=exc.kind)
        if on_queued is not None:
            on_queued(prompt_id)
        result = self.wait(prompt_id, max_wait, on_tick, on_progress, on_preview, fresh=live)
        result.started_at = started
        return result


# --- Formatting errors -----------------------------------------------------------

def _is_timeout(exc: BaseException) -> bool:
    return "timeout" in exc.__class__.__name__.lower() or "timed out" in str(exc).lower()


def _report_progress(data: dict[str, Any], on_progress: Callable[[int, int, str], None]) -> None:
    value, maximum = data.get("value"), data.get("max")
    numbers = all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (value, maximum))
    if numbers and maximum > 0:
        on_progress(int(value), int(maximum), str(data.get("node") or ""))


def _preview_frame(raw: bytes | bytearray, prompt_id: str) -> tuple[bytes, str] | None:
    """The preview frame in a binary websocket message: (bytes, type), or None if it is something else."""
    if len(raw) < 8:
        return None
    event, head = int.from_bytes(raw[:4], "big"), int.from_bytes(raw[4:8], "big")
    if event == _PREVIEW_IMAGE:
        kind, image = _IMAGE_TYPES.get(head), bytes(raw[8:])
    elif event == _PREVIEW_WITH_METADATA:
        try:
            meta = json.loads(bytes(raw[8:8 + head]))
        except ValueError:
            return None
        if not isinstance(meta, dict) or meta.get("prompt_id") not in (None, prompt_id):
            return None
        kind = meta.get("image_type") if meta.get("image_type") in _IMAGE_TYPES.values() else "image/jpeg"
        image = bytes(raw[8 + head:])
    else:
        return None
    return (image, kind) if kind and image else None


def format_prompt_error(response: Any) -> ComfyError:
    """Reduces a /prompt 400 answer to one line and keeps what matters (which value)."""
    try:
        data = response.json()
    except Exception:  # noqa: BLE001
        return ComfyError(_("ComfyUI refused the request (HTTP {status}).", status=response.status_code), VALIDATION)

    parts: list[str] = []
    hint = ""
    node_errors = data.get("node_errors") if isinstance(data, dict) else None
    if isinstance(node_errors, dict):
        for node_id, info in list(node_errors.items())[:3]:
            if not isinstance(info, dict):
                continue
            cls = info.get("class_type") or ""
            for err in (info.get("errors") or [])[:2]:
                if not isinstance(err, dict):
                    continue
                extra = err.get("extra_info") if isinstance(err.get("extra_info"), dict) else {}
                where = f"node {node_id}" + (f" ({cls})" if cls else "")
                if err.get("type") == "value_not_in_list" and extra.get("input_name"):
                    parts.append(_("{node}: ComfyUI does not have this value for '{input}': {value}", node=where,
                                   input=extra["input_name"], value=extra.get("received_value")))
                    if extra["input_name"] == "lora_name":
                        hint = _("If the file was moved or renamed, fix the character's LoRA.")
                    elif extra["input_name"] == "ckpt_name":
                        hint = _("Pick a model that is in the list.")
                else:
                    detail = str(err.get("details") or "").strip()
                    message = str(err.get("message") or "").strip()
                    parts.append(f"{where}: {message}" + (f" ({detail})" if detail else ""))
    if not parts:
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            parts.append(": ".join(str(err.get(k)).strip() for k in ("message", "details") if err.get(k)))
        elif err:
            parts.append(str(err))
    text = " | ".join(p for p in parts if p) or _("ComfyUI refused the request (HTTP {status}).", status=response.status_code)
    return ComfyError(text, VALIDATION, hint)


def _format_exec_error(data: dict[str, Any]) -> str:
    node = data.get("node_type") or data.get("node_id") or "?"
    message = data.get("exception_message") or data.get("exception_type") or _("unknown error")
    return _("Generation error ({node}): {error}", node=node, error=" ".join(str(message).split()))


def _result_from_history(prompt_id: str, entry: dict[str, Any]) -> JobResult:
    status = entry.get("status") if isinstance(entry.get("status"), dict) else {}
    outputs = entry.get("outputs") if isinstance(entry.get("outputs"), dict) else {}
    images: list[dict[str, Any]] = []
    for node_output in outputs.values():
        if isinstance(node_output, dict) and isinstance(node_output.get("images"), list):
            images.extend(i for i in node_output["images"] if isinstance(i, dict))

    failed = status.get("status_str") == "error" or (status.get("completed") is False and not images)
    cached = next(({str(n) for n in m[1].get("nodes") or []} for m in status.get("messages") or []
                   if isinstance(m, list) and len(m) == 2 and m[0] == "execution_cached" and isinstance(m[1], dict)), None)
    if not failed:
        return JobResult(prompt_id, ok=True, images=images, cached=cached)
    error = _("The generation ended with an error in ComfyUI.")
    for message in reversed(status.get("messages") or []):
        if isinstance(message, list) and len(message) == 2 and isinstance(message[1], dict):
            if message[0] == "execution_error":
                error = _format_exec_error(message[1])
                break
            if message[0] == "execution_interrupted":
                error = _("The generation was interrupted.")
                break
    return JobResult(prompt_id, error=error, error_kind=RUNTIME, images=images)


# --- Finding ComfyUI ------------------------------------------------------------

#: 8188: portable and manual installs; 8000: ComfyUI Desktop.
DEFAULT_PORTS = "8188,8000"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def automatic_ports() -> list[int]:
    """Where to look for ComfyUI. Automated tests never reach a real one: nothing listens on port 9."""
    text = os.environ.get("IMG2AGENT_COMFY_PORTS") or ("9" if os.environ.get("IMG2AGENT_TEST") == "1" else DEFAULT_PORTS)
    return [int(p) for p in text.split(",") if p.strip().isdigit()]


def is_local(url: str) -> bool:
    return urlsplit(url).hostname in LOCAL_HOSTS


def _argument(argv: list[str], flag: str) -> str:
    """Value of "--flag value" or "--flag=value"; the last one counts."""
    found = ""
    for i, arg in enumerate(argv):
        if arg == flag and i + 1 < len(argv):
            found = argv[i + 1]
        elif arg.startswith(flag + "="):
            found = arg[len(flag) + 1:]
    return found


def open_hosts(urls: list[str], timeout: float) -> list[str]:
    """The addresses that accept a connection, in the given order. All are tried at once: Windows needs about 2 s to give up on
    a closed local port, while an open one answers at once."""
    slow("ComfyUI probe")
    waiting: dict[socket.socket, str] = {}
    done: set[str] = set()
    try:
        for url in urls:
            parts = urlsplit(url)
            try:
                family, kind, proto, _name, address = socket.getaddrinfo(parts.hostname, parts.port or 80, socket.AF_INET, socket.SOCK_STREAM)[0]
            except (OSError, IndexError):
                continue
            sock = socket.socket(family, kind, proto)
            sock.setblocking(False)
            waiting[sock] = url
            sock.connect_ex(address)
        end = time.monotonic() + timeout
        while waiting and (left := end - time.monotonic()) > 0:
            _r, ready, failed = select.select([], list(waiting), list(waiting), left)
            for sock in {*ready, *failed}:
                url = waiting.pop(sock)
                if sock in ready and sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                    done.add(url)
                    end = min(end, time.monotonic() + 0.1)          # a better candidate would have answered by now too
                sock.close()
    finally:
        for sock in waiting:
            sock.close()
    return [u for u in urls if u in done]


# --- Starting ComfyUI -----------------------------------------------------------

SCRIPTS = (".bat", ".cmd")


def find_launcher(configured: str = "") -> Path | None:
    """The chosen program, otherwise ComfyUI Desktop where its installer puts it."""
    if configured.strip():
        return Path(configured) if Path(configured).is_file() else None
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for name in ("Comfy Desktop\\Comfy Desktop.exe", "ComfyUI\\ComfyUI.exe", "@comfyorgcomfyui-electron\\ComfyUI.exe", "comfyui-electron\\ComfyUI.exe"):
            path = Path(local, "Programs", *name.split("\\"))
            if path.is_file():
                return path
    return None


def launcher_port(launcher: Path | None) -> int | None:
    """The port in a start script ("--port 8189"); None if it is not written there."""
    if launcher is None or launcher.suffix.lower() not in SCRIPTS:
        return None
    try:
        text = launcher.read_text(encoding="utf-8", errors="replace")[:65536]
    except OSError:
        return None
    lines = [l for l in text.splitlines() if not re.match(r"\s*@?(?:rem\b|::)", l, re.I)]
    found = re.findall(r"--port[ =]+\"?(\d{1,5})\b", "\n".join(lines))
    return int(found[-1]) if found and 0 < int(found[-1]) < 65536 else None


def _powershell(script: str, timeout: float = 30, **values: Any) -> str:
    """Runs a script; values reach it as environment variables, so a path needs no escaping."""
    env = {**os.environ, **{f"I2A_{k.upper()}": str(v) for k, v in values.items()}}
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], env=env, capture_output=True,
                              timeout=timeout, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (done.stdout or b"").decode("utf-8", "replace").strip() if done else ""


def shortcut_target(launcher: Path) -> Path:
    """The program behind a .lnk; anything else is returned as it is."""
    if launcher.suffix.lower() != ".lnk":
        return launcher
    target = _powershell("(New-Object -ComObject WScript.Shell).CreateShortcut($env:I2A_PATH).TargetPath", path=launcher)
    return Path(target) if target else launcher


def launch_detached(launcher: Path) -> None:
    """Starts ComfyUI INDEPENDENT of our process and console.

    Started directly (os.startfile), ComfyUI would be our child process and, being an Electron app, would attach to the
    parent's console. When a console window closes, Windows ends every process attached to it, so closing img2agent
    would close ComfyUI too.

    Starting it through Explorer is the same as a double click: we are not the parent and there is no console to attach to.
    """
    if launcher.suffix.lower() in SCRIPTS:
        _launch_script(launcher)
        return
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    try:
        subprocess.Popen(["explorer.exe", str(launcher)], close_fds=True, **quiet)
        return
    except OSError:
        pass
    # Fallback: without a console and in its own process group; Electron is told not to attach to a console.
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen(
            [str(launcher)],
            creationflags=flags,
            env=dict(os.environ, ELECTRON_NO_ATTACH_CONSOLE="1"),
            cwd=str(launcher.parent),
            close_fds=True,
            **quiet,
        )
    except OSError:
        os.startfile(str(launcher))  # type: ignore[attr-defined]  # for files that do not run directly, such as .lnk


def _launch_script(launcher: Path) -> None:
    """A start script gets its own folder and its own minimised console, which stays when img2agent closes."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "_PYI", "_MEI", "IMG2AGENT_", "ELECTRON_"))}
    startup = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=7)         # SW_SHOWMINNOACTIVE
    shell = os.environ.get("COMSPEC") or "cmd.exe"
    packed = getattr(sys, "_MEIPASS", None)
    if packed:              # the packaged engine's DLL folder would be passed on and break ComfyUI's own Python
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        subprocess.Popen(f'"{shell}" /d /s /c ""{launcher}""', cwd=launcher.parent, env=env, startupinfo=startup,
                         creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
    finally:
        if packed:
            ctypes.windll.kernel32.SetDllDirectoryW(packed)


def _wait_closed(alive: Callable[[], bool], patience: float) -> bool:
    end = time.time() + patience
    while time.time() < end:
        if not alive():
            time.sleep(1.0)             # let it release its single instance lock
            return True
        time.sleep(0.5)
    return False


def close_app(launcher: Path, alive: Callable[[], bool], patience: float = 15.0) -> bool:
    """Closes only the processes of this .exe: first its window is asked to close, then the process tree is ended. True once
    the server stops answering."""
    match = "Get-Process -Name $env:I2A_NAME -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $env:I2A_PATH }"
    steps = (f"{match} | ForEach-Object {{ [void]$_.CloseMainWindow() }}",
             f"{match} | ForEach-Object {{ taskkill /F /T /PID $_.Id }}")
    for script in steps:
        _powershell(script, name=launcher.stem, path=launcher)
        if _wait_closed(alive, patience):
            return True
    return False


#: Finds who listens on the port and goes up through its python and cmd parents. Only a process that is provably the chosen
#: ComfyUI is ended: the console that runs the start script, or a python from the script's folder that runs main.py.
_CLOSE_SCRIPT = r"""
$id = (Get-NetTCPConnection -LocalPort $env:I2A_PORT -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
$end = $null; $child = $null
for ($n = 0; $id -and $n -lt 6; $n++) {
  $p = Get-CimInstance Win32_Process -Filter "ProcessId=$id"
  if (-not $p -or $p.Name -notmatch '^(python\w*|cmd)\.exe$') { break }
  if ($child -and $p.CreationDate -gt $child.CreationDate) { break }
  $line = "$($p.CommandLine)"
  if ($p.Name -eq 'cmd.exe') { if ($line.IndexOf($env:I2A_PATH, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $end = $p.ProcessId } }
  elseif ("$($p.ExecutablePath)".StartsWith($env:I2A_FOLDER, [StringComparison]::OrdinalIgnoreCase) -and $line -match 'main\.py') { $end = $p.ProcessId }
  $child = $p; $id = $p.ParentProcessId
}
if ($end) { [void](taskkill /F /T /PID $end); 'ended' }
"""


def close_script(launcher: Path, port: int, alive: Callable[[], bool], patience: float = 15.0) -> bool:
    """Ends the ComfyUI that this start script runs. False if the program on the port cannot be shown to be that one."""
    ended = _powershell(_CLOSE_SCRIPT, port=port, path=launcher, folder=str(launcher.parent).rstrip("\\") + "\\")
    return "ended" in ended and _wait_closed(alive, patience)


def start_and_wait(check: Callable[[], tuple[bool, str]], launcher: Path, max_wait: float = 150.0,
                   stopped: Callable[[], bool] = lambda: False) -> tuple[bool, str]:
    """Starts ComfyUI and waits until its API is ready. check: whether it answers, and a short message.

    ComfyUI Desktop uses a single instance lock: starting it while it is open is harmless.
    """
    ok, message = check()
    if ok:
        return True, message
    try:
        launch_detached(launcher)
    except (OSError, AttributeError) as exc:
        return False, _("ComfyUI could not be started ({path}): {error}", path=launcher, error=exc)
    started = time.time()
    while time.time() - started < max_wait:
        time.sleep(1.0)
        if stopped():
            return False, _("img2agent is closing.")
        ok, message = check()
        if ok:
            return True, message
    return False, _("ComfyUI did not answer within {n} seconds; check its window.", n=int(max_wait))
