"""Events inside the engine: state changes go from here to the connected clients (WebSocket)."""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

log = logging.getLogger("engine")
Listener = Callable[[str, dict[str, Any]], None]


class Events:
    def __init__(self) -> None:
        self._listeners: list[Listener] = []
        self._lock = threading.Lock()

    def listen(self, listener: Listener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def stop() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)
        return stop

    def emit(self, kind: str, /, **data: Any) -> None:
        for listener in list(self._listeners):
            try:
                listener(kind, data)
            except Exception:  # noqa: BLE001 - a failing listener must not stop generation
                log.exception("event could not be delivered: %s", kind)
