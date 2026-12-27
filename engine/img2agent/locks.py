"""Lock order of the engine, from outer to inner: epoch -> grid -> character -> queue -> db (database).

A thread never asks for a lock further out than the one it holds; otherwise two threads could wait for each other forever.
No slow work (HTTP, git, hashing large files, waiting) under the character, queue and db locks: the whole engine waits for them.
STRICT is on in the tests and turns both into errors."""

from __future__ import annotations

import threading
from typing import Any

ORDER = ("epoch", "grid", "character", "queue", "db")
#: No slow work under these.
FAST = ("character", "queue", "db")
STRICT = False
_held = threading.local()


class LockOrderError(AssertionError):
    pass


def _stack() -> list[str]:
    if not hasattr(_held, "names"):
        _held.names = []
    return _held.names


class OrderedLock:
    """Reentrant lock; its place in the order comes from its name."""

    def __init__(self, name: str) -> None:
        self.name, self._rank, self._lock = name, ORDER.index(name), threading.RLock()

    def __enter__(self) -> "OrderedLock":
        held = _stack()
        if STRICT and self.name not in held and any(ORDER.index(h) > self._rank for h in held):
            raise LockOrderError(f"lock order: '{self.name}' requested while holding '{held[-1]}'")
        self._lock.acquire()
        held.append(self.name)
        return self

    def __exit__(self, *_exc: Any) -> None:
        _stack().pop()
        self._lock.release()


def slow(what: str) -> None:
    """Called at the start of slow work."""
    if STRICT and (held := [h for h in _stack() if h in FAST]):
        raise LockOrderError(f"slow work under the '{held[-1]}' lock: {what}")
