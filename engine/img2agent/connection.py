"""Link to ComfyUI: state, folders, model lists, and starting it when needed.

While a window is connected, the state comes from a websocket kept open to ComfyUI: nothing is done while it lasts, and
an event is sent when it breaks. Without a window nothing is watched."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import websocket

from img2agent import AppError, comfy, models
from img2agent.i18n import _

if TYPE_CHECKING:
    from img2agent.engine import Engine

log = logging.getLogger("engine")
RETRY_SECONDS = 5.0
FAILURE_CACHE = 5.0
PROBE_SECONDS = 0.6
#: Answer time given to a program found on one of the automatic ports; it may not be ComfyUI at all.
LOOK_SECONDS = 3.0
#: How long the folders ComfyUI reported are trusted.
FOLDERS_SECONDS = 60.0


class ComfyLink:
    def __init__(self, m: "Engine") -> None:
        self.m = m
        self.state: str = "unknown"
        self.message = ""
        self.gpu = self.version = ""
        #: Where ComfyUI answered last, when its address is not typed.
        self._found = ""
        self._client: comfy.ComfyClient | None = None
        self._failed_at = 0.0
        self._start_lock = threading.Lock()
        self._watch: threading.Thread | None = None
        self._watching = threading.Event()
        self._closed = threading.Event()
        self._ws: Any = None
        self._dirs: dict[str, Any] = m.db.meta("comfy_dirs", {})
        self._dirs_of: tuple[Any, float] = (None, 0.0)

    def host(self) -> str:
        """The address in use: the typed one, or where ComfyUI was found."""
        return self.m.settings.current.comfy_host or self._found or next(iter(self._candidates()), "http://127.0.0.1:8188")

    @property
    def local(self) -> bool:
        return comfy.is_local(self.host())

    def _candidates(self) -> list[str]:
        """Where to look when no address is typed."""
        chosen = self.m.settings.current.comfy_launcher
        port = comfy.launcher_port(comfy.find_launcher(chosen)) if chosen else None
        ports = [*([port] if port else []), *comfy.automatic_ports()]
        return list(dict.fromkeys([*([self._found] if self._found else []), *(f"http://127.0.0.1:{p}" for p in ports)]))

    def _reach(self) -> dict[str, Any]:
        """ComfyUI's system info. Without a typed address it is looked for; raises if there is none."""
        if typed := self.m.settings.current.comfy_host:
            if not comfy.open_hosts([typed], PROBE_SECONDS):
                raise comfy.ComfyError(_("Could not reach ComfyUI ({address}).", address=urlsplit(typed).netloc), comfy.CONNECTION)
            return self.client().system_stats()
        candidates = self._candidates()
        for url in comfy.open_hosts(candidates, PROBE_SECONDS):
            known = url == self._found
            client = self.client() if known else comfy.ComfyClient(url, http_timeout=LOOK_SECONDS, use_websocket=False)
            try:
                stats = client.system_stats()
            except comfy.ComfyError:
                continue
            finally:
                if not known:
                    client.close()
            self._found = url
            return stats
        raise comfy.ComfyError(_("No running ComfyUI was found on this computer (ports: {ports}).",
                                 ports=", ".join(str(urlsplit(u).port) for u in candidates)), comfy.CONNECTION)

    def client(self) -> comfy.ComfyClient:
        """Client shared by the API calls (generation has its own)."""
        host = self.host()
        if self._client is None or self._client.base_url != host:
            self._client = comfy.ComfyClient(host, use_websocket=False)
            self._failed_at = 0.0
        return self._client

    def reset(self) -> None:
        """The address changed: forget what is known."""
        self._client, self._failed_at, self._found = None, 0.0, ""
        self._dirs_of = (None, 0.0)
        self._set("unknown")
        self._drop()

    def _set(self, state: str, message: str = "") -> None:
        if (state, message) != (self.state, self.message):
            self.state, self.message = state, message
            self.m.events.emit("comfy", **self.describe().model_dump())

    def describe(self) -> models.ComfyStatus:
        return models.ComfyStatus(status=self.state, message=self.message, address=urlsplit(self.host()).netloc, gpu=self.gpu)

    def check(self, force: bool = False) -> bool:
        """Whether ComfyUI responds. Not asked repeatedly while closed (on Windows each try takes seconds)."""
        if not force and (time.time() - self._failed_at < FAILURE_CACHE or (self.m.has_window and self.state == "closed")):
            return False            # with a window open, the watcher notices when it starts
        try:
            stats = self._reach()
        except comfy.ComfyError as exc:
            self._failed_at = time.time()
            if self.state != "starting" and self._ws is None:       # an open watcher knows better than one late answer
                self._set("closed", str(exc))
            return False
        self._failed_at = 0.0
        devices = stats.get("devices") or [{}]
        self.gpu = str(devices[0].get("name", "")).split(" : ")[0].replace("cuda:0 ", "")
        self.version = str(stats["system"].get("comfyui_version") or "")
        self._read_folders(stats)
        self._set("open")
        return True

    def _read_folders(self, stats: dict[str, Any]) -> None:
        run = (self.host(), stats["system"].get("argv"))
        if self._dirs_of[0] == run and time.time() - self._dirs_of[1] < FOLDERS_SECONDS:
            return
        found: dict[str, Any] = {}
        if self.local:                   # paths of another computer mean nothing here
            launcher = comfy.find_launcher(self.m.settings.current.comfy_launcher)
            found = self.client().directories(launcher.parent if launcher else None)
            if folders := found.get("models", {}).get("loras"):
                found["loras"] = _main_folder(folders, found.get("base", ""))
        self._dirs_of = (run, time.time())
        if found != self._dirs and (found or not self.local):
            self._dirs = found
            self.m.db.set_meta("comfy_dirs", found)
            self.m.outputs.request_scan()

    def directory(self, key: str) -> str:
        """base, output or loras: the folder ComfyUI uses; "" if it is not known."""
        if not self._dirs and self.local:
            self.check()
        return self._dirs.get(key, "")

    def model_folders(self, kind: str) -> list[str]:
        """All folders ComfyUI reads this kind of model from (loras, checkpoints, diffusion_models, text_encoders)."""
        base = self._dirs.get("base")
        return self._dirs.get("models", {}).get(kind) or ([str(Path(base) / "models" / kind)] if base else [])

    def options(self, live: bool = False) -> dict[str, list[str]]:
        """Names ComfyUI knows; if it is closed, only the LoRAs on disk (other names cannot be verified)."""
        if self.check():
            try:
                found = self.client().options(fresh=live)
                if found != self.m.db.meta("options"):
                    self.m.db.set_meta("options", found)
                return found
            except comfy.ComfyError:
                pass
        if live:
            raise AppError(_("ComfyUI is closed; the file list is not available."), _("Start ComfyUI."), "comfy_closed")
        names = self.m.library.disk_names()
        return {"loras": names} if names else {}

    def choices(self) -> models.Options:
        live = self.options()
        fresh = "samplers" in live
        data = live if fresh else self.m.db.meta("options", {})
        return models.Options(models={"anima": data.get("unets", []), "sdxl": data.get("checkpoints", [])},
                                   samplers=data.get("samplers", []), schedulers=data.get("schedulers", []), current=fresh)

    # --- Starting -----------------------------------------------------------------------------

    def start(self) -> bool:
        """Starts ComfyUI and waits until it is ready; returns at once if it is open."""
        with self._start_lock:
            if self.check(force=True):
                return True
            if not self.local:
                raise AppError(_("ComfyUI runs on another computer; start it there."), code="comfy_closed")
            launcher = comfy.find_launcher(self.m.settings.current.comfy_launcher)
            if launcher is None:
                raise AppError(_("ComfyUI's executable was not found."),
                                _("Choose the file in Settings > ComfyUI, or start ComfyUI yourself."), "comfy_closed")
            self._set("starting")
            ok, message = comfy.start_and_wait(self._ready, launcher, stopped=self._closed.is_set)
            self._failed_at = 0.0
            if not ok:
                self._set("closed", message)
                return False
            return self.check(force=True)

    def _ready(self) -> tuple[bool, str]:
        try:
            self._reach()
        except comfy.ComfyError as exc:
            return False, str(exc)
        return True, ""

    def restart(self, force: bool = False) -> bool:
        """Closes and reopens ComfyUI. While a job runs, only with force."""
        settings = self.m.settings.current
        if not self.local:
            raise AppError(_("ComfyUI runs on another computer; it cannot be restarted from here."))
        launcher = comfy.find_launcher(settings.comfy_launcher)
        launcher = launcher and comfy.shortcut_target(launcher)
        kind = launcher.suffix.lower() if launcher else ""
        if launcher is None or kind != ".exe" and kind not in comfy.SCRIPTS:
            raise AppError(_("ComfyUI's executable is not known."),
                            _("Choose the program that starts ComfyUI in Settings > ComfyUI, or restart ComfyUI yourself."))
        if self.check(force=True):
            if not force and (self.m.queue.busy or self.client().has_jobs()):
                raise AppError(_("ComfyUI is running a job."), _("If you restart it, the current image is lost."), "job_running", 409)
            self._set("starting")
            port = urlsplit(self.host()).port or 80
            closed = comfy.close_app(launcher, self._alive) if kind == ".exe" else comfy.close_script(launcher, port, self._alive)
            if not closed:
                self._set("open")
                raise AppError(_("Could not close ComfyUI."), _("It was not started with the chosen program, or it does not close. Close the ComfyUI window yourself, then click Start."))
            self._client = None             # what the old process had cached is no longer valid
        return self.start()

    def _alive(self) -> bool:
        return bool(comfy.open_hosts([self.host()], PROBE_SECONDS))

    def ensure(self) -> str:
        """Before a generation: "" if it is open or could be started, otherwise the reason."""
        if self.check(force=True):
            return ""
        if not self.m.settings.current.comfy_auto_start:
            return _("ComfyUI is closed. Start ComfyUI and resume.")
        try:
            return "" if self.start() else self.message
        except AppError as exc:
            return f"{exc} {exc.hint}"

    # --- Watching --------------------------------------------------------------------------------

    def watch(self, on: bool) -> None:
        if on:
            self._watching.set()
            if self._watch is None:
                self._watch = threading.Thread(target=self._watch_loop, name="comfy-watch", daemon=True)
                self._watch.start()
        else:
            self._watching.clear()
            self._drop()

    def _drop(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                ws.shutdown()
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        self._closed.set()
        self.watch(False)
        self._watching.set()

    def _watch_loop(self) -> None:
        while not self._closed.is_set():
            self._watching.wait()
            if self._closed.is_set():
                return
            if self.check(force=True):
                url = self.host()
                try:
                    ws = websocket.WebSocket()
                    ws.connect(f"ws{url[4:]}/ws?clientId=img2agent-watcher", timeout=5)
                    ws.settimeout(None)
                    self._ws = ws
                    if url == self.host():
                        self._set("open")       # another check may have given up in the meantime
                    # If the address changed while connecting, reset() did not see this connection; do not wait on the old one.
                    while (self._ws is ws and self._watching.is_set() and url == self.host()
                           and ws.recv() not in ("", None)):
                        pass
                except Exception:  # noqa: BLE001 - a lost connection is expected
                    pass
                self._drop()
                if not self._watching.is_set():
                    continue
            self._closed.wait(RETRY_SECONDS)


def _main_folder(folders: list[str], base: str) -> str:
    """ComfyUI may read LoRAs from several folders (extra model paths): its own if there are LoRAs in it, otherwise the first
    one that has any."""
    own = [f for f in folders if base and Path(f).parent == Path(base) / "models"]
    order = [*own, *(f for f in folders if f not in own)]
    return next((f for f in order if next(Path(f).rglob("*.safetensors"), None)), order[0])


def base_dir(link: ComfyLink) -> str:
    return link.directory("base")


def default_output(link: ComfyLink) -> str:
    found = link.directory("output")
    return found or (str(Path(base_dir(link)) / "output") if base_dir(link) else "")
