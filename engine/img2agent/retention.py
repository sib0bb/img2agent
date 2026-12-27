"""Retention: only the current test and the one before it are kept per kind; older ones are cleaned up when a new one starts.

Only records are deleted. Images, LoRA files and the Releases folder are not touched."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from img2agent.engine import Engine

KEEP = 2
#: Only the latest grid opened by an agent is kept; it never pushes out the user's grids.
KEEP_LLM = 1


def started(m: "Engine", table: str) -> None:
    """A test has started. An older test with a running, queued or unfinished job stays until that job is done."""
    present = {"e:" + k for k in m.epochs.scan()} if table.startswith("e:") else set()
    keep = KEEP
    with m.db.write():
        if table.startswith("e:"):
            m.db.update("epoch_projects", {"id": table[2:]}, started=time.time())
            rows = [("e:" + r["id"], r["started"]) for r in m.db.all("SELECT id, started FROM epoch_projects ORDER BY started DESC")]
            # A training that was opened but never started only has its setup; it stays as long as its files exist.
            old = [t for t, at in rows if at is None and t not in present]
        else:
            m.db.update("grids", {"id": table}, started=time.time())
            own = m.db.one("SELECT kind, source FROM grids WHERE id=?", table)
            llm = own is not None and own["source"].startswith("llm")
            keep = KEEP_LLM if llm else KEEP
            rows = [(r["id"], r["started"]) for r in (
                m.db.all("SELECT id, started FROM grids WHERE source LIKE 'llm%' ORDER BY started DESC") if llm else
                m.db.all("SELECT id, started FROM grids WHERE kind=? AND source NOT LIKE 'llm%' ORDER BY started DESC", own and own["kind"]))]
            old = [t for t, at in rows if at is None]
        old += [t for t, at in rows if at is not None][keep:]
        for other in old:
            if not m.db.value("SELECT 1 FROM jobs WHERE grid=? AND status NOT IN ('finished','stopped') LIMIT 1", other):
                _purge(m, other)


def _purge(m: "Engine", table: str) -> None:
    m.queue.delete([r["id"] for r in m.db.all("SELECT id FROM jobs WHERE grid=?", table)])
    statements: list[tuple[str, Any]] = [("DELETE FROM cells WHERE grid=?", table), ("DELETE FROM meta WHERE key=?", f"mark:{table}")]
    if table.startswith("e:"):
        statements += [("DELETE FROM epoch_projects WHERE id=?", table[2:]), ("DELETE FROM blind_sessions WHERE project=?", table[2:])]
    else:
        statements.append(("DELETE FROM grids WHERE id=?", table))
    for sql, arg in statements:
        m.db.run(sql, arg)
