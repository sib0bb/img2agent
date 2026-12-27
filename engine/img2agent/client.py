"""Agent client of the engine: connects, starts it without a window if it is closed, sends requests. Used by the
img2agent command and MCP.

Standard library only: the command starts anew on every call and has to be quick."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from img2agent import AppError, fileio

START_TIMEOUT = 40.0
#: Trace left by the tool that opened the terminal -> name shown as the source of the job.
_CALLERS = (("CLAUDECODE", "Claude"), ("CODEX_SANDBOX", "Codex"), ("CODEX_THREAD_ID", "Codex"), ("GEMINI_CLI", "Gemini"))


def data_root() -> Path:
    raw = os.environ.get("IMG2AGENT_ROOT")
    return (Path(raw) if raw else fileio.documents_dir() / "img2agent").resolve()


def caller() -> str:
    return os.environ.get("IMG2AGENT_CLIENT") or next((name for key, name in _CALLERS if os.environ.get(key)), "LLM")


class Engine:
    def __init__(self, root: Path | None = None, name: str = "") -> None:
        self.root = root or data_root()
        self.name = name or caller()

    # --- Connection -----------------------------------------------------------------------------

    def _open(self) -> tuple[http.client.HTTPConnection, str] | None:
        info = fileio.read_json(self.root / ".engine.json", None)
        if not isinstance(info, dict) or not info.get("port"):      # a closing engine: the new process waits for it
            return None
        connection = http.client.HTTPConnection("127.0.0.1", int(info["port"]), timeout=5)
        try:
            connection.connect()
        except OSError:                # file left by a crashed engine
            connection.close()
            return None
        connection.sock.settimeout(None)          # a generation can take hours
        return connection, str(info["key"])

    def _spawn(self) -> subprocess.Popen[bytes]:
        from img2agent.notes import launch_command

        flags = 0
        if os.name == "nt":
            # No console, so it gets no Ctrl+C; it also outlives the terminal that ran the command.
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        options: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": str(self.root)}
        command = [*launch_command(), "--root", str(self.root)]
        if extra := os.environ.get("IMG2AGENT_IDLE"):
            command += ["--idle", extra]
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            return subprocess.Popen(command, creationflags=flags | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0), **options)
        except PermissionError:        # the job object does not allow breaking away
            return subprocess.Popen(command, creationflags=flags, **options)

    def _connect(self) -> tuple[http.client.HTTPConnection, str]:
        """If several commands try to start the engine at once, one wins and the others connect to it."""
        end, child = time.monotonic() + START_TIMEOUT, None
        while True:
            if found := self._open():
                return found
            if child is None or child.poll() is not None:
                child = self._spawn()
            if time.monotonic() > end:
                raise AppError("Could not start the engine.", f"Details: {self.root / 'cache' / 'engine.log'}", "engine")
            for _ in range(10):
                time.sleep(0.05)
                if (self.root / ".engine.json").is_file():
                    break

    # --- Request -----------------------------------------------------------------------------------

    def _exchange(self, method: str, path: str, payload: bytes | None, kind: str) -> tuple[int, bytes, str]:
        connection, key = self._connect()
        try:
            headers = {"X-Key": key, "X-Client": self.name.encode("ascii", "ignore").decode() or "LLM"}
            if payload is not None:
                headers["Content-Type"] = kind
            connection.request(method, path, payload, headers)
            reply = connection.getresponse()
            return reply.status, reply.read(), reply.headers.get("Content-Type", "")
        finally:
            connection.close()

    def raw(self, method: str, path: str, payload: bytes | None = None, kind: str = "application/json") -> bytes:
        """In a separate thread: on Windows a waiting socket does not react to Ctrl+C."""
        box: list[Any] = []

        def work() -> None:
            try:
                box.append(self._exchange(method, path, payload, kind))
            except BaseException as exc:  # noqa: BLE001 - passed on to the caller
                box.append(exc)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        while thread.is_alive():
            thread.join(0.2)
        result = box[0]
        if isinstance(result, (OSError, http.client.HTTPException)):
            raise AppError("Lost the connection to the engine.", "`img2agent last` shows the state of the job.", "engine") from result
        if isinstance(result, BaseException):
            raise result
        status, body, _ = result
        if status >= 400:
            try:
                data = json.loads(body)
            except ValueError:
                data = {}
            raise AppError(data.get("error") or f"Engine error ({status}).", data.get("hint", ""), data.get("code", "error"), status)
        return body

    def call(self, method: str, path: str, body: Any = None, **query: Any) -> Any:
        query = {k: v for k, v in query.items() if v not in (None, "")}
        target = quote(path, safe="/:~") + ("?" + urlencode(query) if query else "")
        payload = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        return json.loads(self.raw(method, target, payload))

    def get(self, path: str, **query: Any) -> Any:
        return self.call("GET", path, **query)

    def post(self, path: str, body: Any = None, **query: Any) -> Any:
        return self.call("POST", path, {} if body is None else body, **query)


def utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
