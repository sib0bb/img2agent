"""SQLite: queue, jobs, history, grids, epoch projects, output index. The schema is versioned (user_version)."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from img2agent import AppError
from img2agent.i18n import _
from img2agent.locks import OrderedLock

_V1 = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE history(id INTEGER PRIMARY KEY, time REAL, source TEXT, kind TEXT, summary TEXT, key TEXT,
  undo INTEGER DEFAULT 0, ok INTEGER DEFAULT 0);
CREATE TABLE history_item(history_id INTEGER, character_id TEXT, name TEXT, before BLOB, after BLOB,
  PRIMARY KEY(history_id, character_id)) WITHOUT ROWID;
CREATE INDEX history_item_k ON history_item(character_id, history_id);
CREATE TABLE jobs(id TEXT PRIMARY KEY, kind TEXT, title TEXT, source TEXT, status TEXT, position REAL, created REAL,
  started REAL, finished REAL, elapsed REAL DEFAULT 0, total INTEGER, message TEXT DEFAULT '', auto INTEGER DEFAULT 0,
  lock INTEGER DEFAULT 0, grid TEXT DEFAULT '', detail TEXT DEFAULT '{}');
CREATE INDEX jobs_status ON jobs(status, position);
CREATE INDEX jobs_time ON jobs(created);
CREATE TABLE job_templates(job_id TEXT, no INTEGER, workflow TEXT, PRIMARY KEY(job_id, no)) WITHOUT ROWID;
CREATE TABLE job_items(job_id TEXT, no INTEGER, status TEXT DEFAULT 'waiting', template INTEGER, node TEXT, field TEXT,
  variant_id TEXT, character TEXT, prompt TEXT, final_prompt TEXT, seed INTEGER, label TEXT DEFAULT '', cell TEXT, speed TEXT,
  input TEXT DEFAULT '', width INTEGER, height INTEGER, file TEXT DEFAULT '', subfolder TEXT DEFAULT '',
  place TEXT DEFAULT 'output', files TEXT, duration REAL, cache INTEGER DEFAULT 0, error TEXT DEFAULT '',
  comfy_id TEXT DEFAULT '', PRIMARY KEY(job_id, no)) WITHOUT ROWID;
CREATE INDEX job_items_file ON job_items(file);
CREATE TABLE grids(id TEXT PRIMARY KEY, name TEXT, kind TEXT DEFAULT 'character', source TEXT DEFAULT 'user', definition TEXT, created REAL,
  updated REAL, started REAL);
CREATE TABLE cells(grid TEXT, column TEXT, row TEXT, file TEXT, subfolder TEXT, place TEXT DEFAULT 'output', seed INTEGER,
  digest TEXT, param TEXT, lora_status TEXT, lora_message TEXT DEFAULT '', lora_hash TEXT DEFAULT '{}', job_id TEXT,
  time REAL, PRIMARY KEY(grid, column, row)) WITHOUT ROWID;
CREATE INDEX cells_file ON cells(file);
CREATE TABLE epoch_projects(id TEXT PRIMARY KEY, name TEXT, data TEXT, created REAL, updated REAL, started REAL);
CREATE TABLE blind_sessions(id TEXT PRIMARY KEY, project TEXT, data TEXT, created REAL, finished REAL);
CREATE TABLE file_info(path TEXT PRIMARY KEY, mtime INTEGER, size INTEGER, sha256 TEXT, info TEXT) WITHOUT ROWID;
CREATE TABLE speeds(key TEXT PRIMARY KEY, seconds REAL) WITHOUT ROWID;
"""
#: Applied in order; new versions go at the end, existing ones are never edited.
MIGRATIONS = [_V1]

#: Gallery index: attached to the main database as "gallery", kept outside the agent folder, not in backups.
#: Can be rebuilt from the images; when its schema changes, raise the version and it is read again from scratch.
GALLERY_VERSION = 1
GALLERY = """
CREATE TABLE gallery.outputs(subfolder TEXT, name TEXT, mtime REAL, size INTEGER, prefix TEXT, fav INTEGER, upscale INTEGER,
  width INTEGER, height INTEGER, seed INTEGER, prompt TEXT, indexed INTEGER DEFAULT 0,
  PRIMARY KEY(subfolder, name)) WITHOUT ROWID;
CREATE INDEX gallery.outputs_time ON outputs(mtime, name, subfolder);
CREATE INDEX gallery.outputs_name ON outputs(name);
CREATE INDEX gallery.outputs_prefix ON outputs(prefix, mtime);
CREATE INDEX gallery.outputs_indexed ON outputs(indexed, mtime);
CREATE TABLE gallery.output_folders(subfolder TEXT PRIMARY KEY, mtime INTEGER) WITHOUT ROWID;
"""


def search_terms(phrase: str) -> tuple[str, str]:
    """The first two arguments of "matches": a regular expression, and the longest word as a cheap pre-filter.

    A phrase matches from the start of a word ("red dress" is not found in "layered dress"); its last word may be partial.
    Chinese and Japanese do not separate words, so a phrase starting with such a character matches anywhere."""
    words = re.split(r"[\s_]+", phrase.replace("\\", "").strip())
    plain = max((w for w in re.findall(r"\w+", " ".join(words)) if w.isascii()), key=len, default="")
    start = "" if re.match(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]", phrase.strip()) else r"(?<!\w)"
    return start + r"[\s_]+".join(re.escape(w) for w in words if w), plain.lower()


def _matches(pattern: str, word: str, *texts: str | None) -> bool:
    """SQL function "matches". The escape sign in prompts ("\\(") is ignored when searching."""
    return any(t and word in t.lower() and re.search(pattern, t.replace("\\", ""), re.IGNORECASE) for t in texts)


class Database:
    """One connection, one lock: the engine's threads take turns with short queries. It is the innermost lock: inside
    write() no other lock is taken and no slow work (file hashes, HTTP) is done (locks.py)."""

    def __init__(self, path: Path, gallery: Path | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = OrderedLock("db")
        self._depth = 0
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._conn.row_factory = sqlite3.Row
        try:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.create_function("matches", -1, _matches, deterministic=True)
            self._attach(gallery)
            self._migrate()
        except BaseException:
            self._conn.close()              # lets a broken file be set aside
            raise

    def _attach(self, path: Path | None) -> None:
        """Attaches the gallery index; if broken or in an old format it is rebuilt (read again from the images)."""
        if path is None:
            self._conn.execute("ATTACH ':memory:' AS gallery")
            self._conn.executescript(GALLERY)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(2):
            try:
                self._conn.execute("ATTACH ? AS gallery", (str(path),))
                self._conn.execute("PRAGMA gallery.journal_mode=WAL")
                version = self._conn.execute("PRAGMA gallery.user_version").fetchone()[0]
                if version == GALLERY_VERSION:
                    return
                if version == 0 and not self._conn.execute("SELECT 1 FROM gallery.sqlite_master LIMIT 1").fetchone():
                    self._conn.executescript(f"BEGIN;{GALLERY};PRAGMA gallery.user_version={GALLERY_VERSION};COMMIT;")
                    return
            except sqlite3.OperationalError:
                raise                       # locked or no permission
            except sqlite3.DatabaseError:
                if attempt:
                    raise
            if any(r[1] == "gallery" for r in self._conn.execute("PRAGMA database_list")):
                self._conn.execute("DETACH gallery")
            for tail in ("", "-wal", "-shm"):
                path.with_name(path.name + tail).unlink(missing_ok=True)

    def _migrate(self) -> None:
        current = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if current > len(MIGRATIONS):
            raise AppError(_("The database was opened with a newer version of img2agent."), _("Update the app."))
        for number, script in enumerate(MIGRATIONS[current:], current + 1):
            self._conn.executescript(f"BEGIN;{script};PRAGMA user_version={number};COMMIT;")

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """One transaction; nested calls join the outer one. On an error all of it is rolled back."""
        with self._lock:
            if self._depth == 0:
                self._conn.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self._conn
            except BaseException:
                self._depth -= 1
                if self._depth == 0:
                    self._conn.execute("ROLLBACK")
                raise
            self._depth -= 1
            if self._depth == 0:
                self._conn.execute("COMMIT")

    def all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, args).fetchone()

    def value(self, sql: str, *args: Any) -> Any:
        row = self.one(sql, *args)
        return row[0] if row is not None else None

    def run(self, sql: str, *args: Any) -> int:
        with self.write() as c:
            return c.execute(sql, args).rowcount

    def insert(self, table: str, **values: Any) -> int:
        marks = ",".join("?" * len(values))
        with self.write() as c:
            return c.execute(f"INSERT OR REPLACE INTO {table}({','.join(values)}) VALUES({marks})",
                             tuple(values.values())).lastrowid or 0

    def update(self, table: str, where: dict[str, Any], **values: Any) -> int:
        sets, cond = ",".join(f"{k}=?" for k in values), " AND ".join(f"{k}=?" for k in where)
        return self.run(f"UPDATE {table} SET {sets} WHERE {cond}", *values.values(), *where.values())

    def meta(self, key: str, default: Any = None) -> Any:
        raw = self.value("SELECT value FROM meta WHERE key=?", key)
        return json.loads(raw) if raw is not None else default

    def set_meta(self, key: str, value: Any) -> None:
        self.insert("meta", key=key, value=json.dumps(value, ensure_ascii=False))

    def snapshot(self, target: Path) -> None:
        """Consistent copy while running."""
        with self._lock:
            copy = sqlite3.connect(target)
            try:
                self._conn.backup(copy)
            finally:
                copy.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
