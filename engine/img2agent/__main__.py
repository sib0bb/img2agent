"""Starts the engine: one instance, random port, new key on every start, closes when idle.

Agents read the connection from <root>/.engine.json; the window's file is kept out of the folder agents work in (fileio.window_file).
JSON lines are written to stdout:
  {"ready": true, "port": …, "window": "<connection file>"}
  {"ready": false, "running": true, …}   another engine is open (exit code 3)
  {"ready": false, "closing": true}      the previous engine is finishing its backup; this one starts when it is done
  {"ready": false, "error": …, "hint": …}  could not start"""

from __future__ import annotations

import argparse
import asyncio
import http.client
import json
import logging
import logging.handlers
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from typing import IO, Any

IDLE_SECONDS = 60.0
CHECK_SECONDS = 5.0
ALREADY_RUNNING, STUCK = 3, 4
#: The engine holding the lock may stay silent (no reply, not marked as closing) this long before waiting ends (s).
LOCK_PATIENCE, CLOSING_PATIENCE = 25.0, 90.0
#: Time for a running write request (release copy, backup) at shutdown; after uvicorn, its thread keeps the rest.
GRACE_SECONDS = 1
PENDING_PUSH_DELAY = 10.0
PORTS = range(20_000, 60_000)


def acquire(root: Path) -> IO[bytes] | None:
    """One engine per root. The lock dies with the process, so a crash leaves nothing to clean up."""
    root.mkdir(parents=True, exist_ok=True)
    handle = open(root / ".engine.lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def answers(port: Any) -> bool:
    """Whether our engine answers on this port (a request without a key gets the "bad_key" error)."""
    connection = http.client.HTTPConnection("127.0.0.1", int(port), timeout=1.5)
    try:
        connection.request("GET", "/status")
        return b"bad_key" in connection.getresponse().read(2000)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def wait_lock(root: Path, patience: float = LOCK_PATIENCE, closing_patience: float = CLOSING_PATIENCE) -> IO[bytes] | int:
    """The lock; ALREADY_RUNNING if an engine answers, STUCK if the holder is silent. A closing engine is waited for."""
    from img2agent import fileio
    from img2agent.i18n import _

    started, told = time.monotonic(), False
    while (lock := acquire(root)) is None:
        info = fileio.read_json(root / ".engine.json", {})
        info = info if isinstance(info, dict) else {}
        if info.get("closing") and not told:
            told = True
            say(ready=False, closing=True)
        elif not told and info.get("port") and answers(info["port"]):
            say(ready=False, running=True, port=info["port"], pid=info.get("pid"), window=str(fileio.window_file(root)))
            return ALREADY_RUNNING
        if time.monotonic() - started > (closing_patience if told else patience):
            say(ready=False, error=_("The running engine does not respond."),
                hint=_("End engine.exe in Task Manager and try again."))
            return STUCK
        time.sleep(0.1)
    return lock


def listen_socket(port: int = 0) -> socket.socket:
    """port 0: random. The port Windows would pick is not used: it can start at 1024, and browser engines refuse to
    connect to some ports in that range (6000, 6666, 10080…), so the window could not reach the engine at all."""
    for left in range(50, 0, -1):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind(("127.0.0.1", port or secrets.choice(PORTS)))
            return sock
        except OSError:                 # busy, or reserved by Windows
            sock.close()
            if port or left == 1:
                raise
    raise AssertionError


def setup_log(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(folder / "engine.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


def say(**data: Any) -> None:
    if sys.stdout is not None:          # a packaged build without a console may have no stdout
        print(json.dumps(data, ensure_ascii=True), flush=True)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["cli"]:                # thin client: the engine's libraries are not loaded
        from img2agent import cli

        return cli.main(argv[1:])
    if argv[:1] == ["mcp"]:
        from img2agent import mcp_server

        return mcp_server.main()
    parser = argparse.ArgumentParser(prog="img2agent")
    parser.add_argument("--root", help="data root (default: IMG2AGENT_ROOT or Documents/img2agent)")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--stay-open", action="store_true", help="do not close when idle")
    parser.add_argument("--idle", type=float, default=IDLE_SECONDS, help="idle time before closing (s)")
    parser.add_argument("--origin", action="append", default=[], help="extra allowed Origin (development)")
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args(argv)

    from img2agent import __version__

    if args.version:
        say(version=__version__)
        return 0

    from img2agent.engine import default_root

    root = Path(args.root).resolve() if args.root else default_root().resolve()
    lock = wait_lock(root)
    if isinstance(lock, int):
        return lock
    setup_log(root / "cache")
    code = run(root, lock, args)
    logging.shutdown()
    if sys.stdout is not None:
        sys.stdout.flush()
    os._exit(code)          # a pending request (such as waiting for ComfyUI to start) must not keep the process alive


def run(root: Path, lock: IO[bytes], args: argparse.Namespace) -> int:
    from img2agent import AppError, __version__, fileio

    log = logging.getLogger("engine")
    info, window = root / ".engine.json", fileio.window_file(root)

    def mark_closing() -> None:
        """Makes a new window or command wait for this engine to close instead of connecting to it."""
        window.unlink(missing_ok=True)
        fileio.write_json(info, {"closing": True, "pid": os.getpid(), "version": __version__})

    import uvicorn

    from img2agent import api
    from img2agent.engine import Engine

    try:
        engine = Engine(root)
    except Exception as exc:  # noqa: BLE001 - the window shows the reason
        log.exception("engine could not start")
        say(ready=False, error=str(exc) if isinstance(exc, AppError) else f"{exc.__class__.__name__}: {exc}", hint=getattr(exc, "hint", ""))
        lock.close()
        return 1

    sock = listen_socket(args.port)
    port = sock.getsockname()[1]
    keys = api.Keys(secrets.token_urlsafe(24), secrets.token_urlsafe(24))
    server: uvicorn.Server
    stopping = threading.Event()
    clock = [time.monotonic()]

    def step(name: str) -> None:
        """Lets the log show which step a slow shutdown is waiting on."""
        now = time.monotonic()
        log.info("%s (%.1f s)", name, now - clock[0] if stopping.is_set() else 0)
        clock[0] = now

    def stop() -> None:
        if not stopping.is_set():
            stopping.set()
            clock[0] = time.monotonic()
            try:
                mark_closing()
            except (OSError, AppError):
                log.exception("closing could not be announced")
            engine.interrupt()
            step("closing requested")
        server.should_exit = True

    app = api.create(engine, keys, port, tuple(args.origin), stop)
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, ws="websockets-sansio", lifespan="off",
                                           timeout_graceful_shutdown=GRACE_SECONDS, timeout_keep_alive=30))

    def routine(delay: float = 0) -> None:
        if not stopping.wait(delay):
            engine.backups.routine()

    async def serve() -> None:
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started and not task.done():
            await asyncio.sleep(0.01)
        if server.started:
            base = {"port": port, "pid": os.getpid(), "version": __version__, "start": time.time()}
            fileio.write_json(window, {**base, "root": str(root), "key": keys.app})
            fileio.write_json(info, {**base, "key": keys.llm})
            say(ready=True, port=port, pid=os.getpid(), window=str(window))
            if engine.backups.pending:
                threading.Thread(target=routine, args=(PENDING_PUSH_DELAY,), name="pending-backup", daemon=True).start()
        checked = time.time()
        while not task.done():
            await asyncio.wait({task}, timeout=CHECK_SECONDS)
            now, activity = time.time(), app.state.activity
            if engine.has_window or activity.requests or engine.queue.has_work():
                activity.last = now
            elif not args.stay_open and now - activity.last > args.idle:
                log.info("idle; closing")
                stop()
            if now - checked > 3600 and not engine.queue.busy and not stopping.is_set():
                checked = now
                if engine.backups.due() or engine.backups.pending:
                    threading.Thread(target=routine, name="backup", daemon=True).start()
        await task

    code, send = 0, False
    try:
        engine.start()
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    except Exception:
        log.exception("engine stopped")
        code = 1
    finally:
        stop()
        step("server stopped")
        engine.queue.close()
        step("queue stopped")
        engine.outputs.close()
        step("index stopped")
        send = engine.backups.closing()
        step("backup finished")
        engine.db.close()
        info.unlink(missing_ok=True)
        lock.close()
    if send:                # the lock is released: a new window does not wait for this push
        engine.backups.finish_push()
    return code


if __name__ == "__main__":
    sys.exit(main())
