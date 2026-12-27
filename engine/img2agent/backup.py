"""Backups: rotating local copies of the data and an optional remote Git repository (data only).

Taken once a day if something changed, and on closing. Without a Git address nothing is sent to the internet. On closing, the
commit is prepared under the data lock and pushed briefly after the lock is released; if that fails it goes at the next start."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator
from urllib.parse import urlsplit

import requests

from img2agent import AppError, NotFound, __version__, fileio, models, repair
from img2agent.i18n import _
from img2agent.locks import slow
from img2agent.database import MIGRATIONS

if TYPE_CHECKING:
    from img2agent.engine import Engine

log = logging.getLogger("engine")
DAY = 86400
DB_NAME = "engine.sqlite"
#: Branch of the data in the remote repository; the same repository may hold something else on its main branch.
BRANCH = "data"
TABLES = ("grids", "cells", "epoch_projects", "blind_sessions", "speeds", "meta")
STAMP = "version.json"
_NAME = re.compile(r"backup-\d{8}-\d{6}(?:-\d+)?\.zip")
KNOWLEDGE = "notes"         # inside the data folder in a backup, next to it in the root
#: Tables that can be rebuilt are left out of backups; the gallery index is a separate file anyway.
_REBUILT = ("file_info",)
_QUIET = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
#: Time for a push while the app closes (s); if it is not enough, it is pushed at the next start.
CLOSING_PUSH_SECONDS = 5


def _later() -> str:
    return _("There was no time while closing; it will be pushed automatically while the app is open.")


def _kill_tree(process: subprocess.Popen[str]) -> None:
    """git's network helper is a separate process; if only git is killed, it holds the output pipe and the wait never ends."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=False, **_QUIET)
    process.kill()
    try:
        process.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        pass


class Aborted(AppError):
    """The app is closing: the running git work was cut off."""


class NotPrivate(AppError):
    """The backup holds characters, prompts and notes: it is only pushed where strangers cannot read it."""


def _web_address(url: str) -> str:
    """The address anyone could open in a browser, without sign-in data; "" for a folder on this computer or network."""
    if match := re.fullmatch(r"(?:ssh://)?(?:[^@/\\]+@)([^:/\\]+)(?::\d+/|[:/])/?(.+)", url):
        return f"https://{match[1]}/{match[2]}"
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https", "git", "ssh"):
        return ""
    if parts.scheme in ("http", "https"):
        return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}{parts.path}"
    return f"https://{parts.hostname}{parts.path}"


def ensure_private(url: str, timeout: float = 15) -> None:
    """Asks for the repository without signing in, as a stranger would. Readable, or no clear answer: nothing is sent."""
    address = _web_address(url.strip())
    if not address:
        return
    slow("http")
    try:
        # The empty auth keeps a saved .netrc sign-in out of the request.
        reply = requests.get(address.rstrip("/") + "/info/refs", params={"service": "git-upload-pack"}, timeout=timeout,
                             auth=lambda request: request, stream=True, headers={"User-Agent": "git/2 (img2agent)"})
        status = reply.status_code
        reply.close()
    except requests.RequestException:
        status = 0
    if 200 <= status < 300:
        raise NotPrivate(_("This Git repository is public: anyone could read your characters, prompts and notes. Nothing was sent."),
                         _("Make the repository private, or enter the address of a private one."), "repository_public")
    if status not in (401, 403, 404):
        raise NotPrivate(_("Could not check that the Git repository is private. Nothing was sent."),
                         _("Check your internet connection and the address, then try again."), "repository_unverified")


class Backups:
    def __init__(self, m: "Engine", folder: Path) -> None:
        self.m, self.folder = m, folder
        self._lock = threading.Lock()              # local backup
        self._git_lock = threading.Lock()          # repository; waiting for the network must not hold up the local backup
        self._status_lock = threading.Lock()
        self._abort = threading.Event()

    @property
    def pending(self) -> bool:
        return bool(self.m.settings.current.backup_git_url and self._status().get("git_pending"))

    def _status(self) -> dict[str, Any]:
        data = fileio.read_json(self.folder / "status.json", {})
        return data if isinstance(data, dict) else {}

    def _save_status(self, **values: Any) -> None:
        with self._status_lock:
            fileio.write_json(self.folder / "status.json", {**self._status(), **values})

    def _fingerprint(self) -> str:
        """Whether the data changed: file times and the latest records of the tables."""
        files = sorted((p.relative_to(self.m.data).as_posix(), p.stat().st_mtime_ns) for p in self.m.data.rglob("*.json"))
        files += sorted((p.name, p.stat().st_mtime_ns) for p in self.m.knowledge.folder.glob("*.md"))
        marks = [self.m.db.value(sql) for sql in (
            "SELECT MAX(id) FROM history", "SELECT MAX(time) FROM history", "SELECT MAX(created) FROM jobs", "SELECT MAX(finished) FROM jobs",
            "SELECT MAX(time) FROM cells", "SELECT MAX(updated) FROM epoch_projects", "SELECT MAX(updated) FROM grids",
            "SELECT MAX(finished) FROM blind_sessions")]
        return format(zlib.crc32(json.dumps([files, marks]).encode()), "x")

    def list(self) -> list[models.BackupRecord]:
        if not self.folder.is_dir():
            return []
        files = sorted((p for p in self.folder.glob("backup-*.zip") if _NAME.fullmatch(p.name)), key=lambda p: p.name, reverse=True)
        return [models.BackupRecord(name=p.name, time=p.stat().st_mtime, size=p.stat().st_size) for p in files]

    def describe(self) -> models.BackupStatus:
        s = self._status()
        return models.BackupStatus(backups=self.list(), git_url=self.m.settings.current.backup_git_url,
                                    git_last=s.get("git_last"), git_message=s.get("git_message", ""),
                                    git_pending=self.pending)

    def take(self, force: bool = False, keep: str = "") -> str:
        """Makes a copy if something changed; returns its name ("" if not). keep: a backup that rotation must not delete."""
        with self._lock:
            mark = self._fingerprint()
            if not force and mark == self._status().get("fingerprint"):
                return ""
            self.folder.mkdir(parents=True, exist_ok=True)
            target = fileio.free_path(self.folder / f"backup-{datetime.now():%Y%m%d-%H%M%S}.zip")
            target = target.with_name(target.name.replace(" (", "-").replace(")", ""))
            partial = target.with_suffix(".writing")
            try:
                with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
                    copy = Path(tmp) / DB_NAME
                    self.m.db.snapshot(copy)
                    slim = sqlite3.connect(copy)
                    for table in _REBUILT:
                        slim.execute(f"DELETE FROM {table}")
                    slim.commit()
                    slim.execute("VACUUM")
                    slim.close()
                    with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                        z.write(copy, DB_NAME)
                        files = [(p, p.relative_to(self.m.data).as_posix()) for p in sorted(self.m.data.rglob("*.json"))]
                        files += [(p, f"{KNOWLEDGE}/{p.name}") for p in sorted(self.m.knowledge.folder.glob("*.md"))]
                        for path, name in files:
                            try:
                                z.writestr(name, fileio.read_shared(path))
                            except FileNotFoundError:
                                continue        # deleted while the backup was made
                with zipfile.ZipFile(partial) as z:
                    if z.testzip() is not None:
                        raise AppError(_("The backup file was not written correctly."))
                fileio.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
            self._save_status(fingerprint=mark, last=time.time())
            for old in self.list()[self.m.settings.current.backup_count:]:
                if old.name != keep:
                    (self.folder / old.name).unlink(missing_ok=True)
            return target.name

    def due(self) -> bool:
        return time.time() - float(self._status().get("last") or 0) >= DAY

    def routine(self) -> None:
        """Daily and closing backup; an error does not stop the app, the result is in the status."""
        try:
            changed = self.take()
            if self.m.settings.current.backup_git_url and (changed or self.pending):
                self.push()
        except Aborted:
            pass
        except AppError as exc:
            log.warning("backup: %s", exc)
        except Exception:  # noqa: BLE001
            log.exception("backup failed")

    # --- Closing ------------------------------------------------------------------------------------

    def abort(self) -> None:
        """Cuts off running git work; closing does not wait for it."""
        self._abort.set()

    def closing(self) -> bool:
        """Under the data lock, with the database open: local backup and commit. True if there is a commit to push."""
        try:
            changed = self.take()
        except Exception:  # noqa: BLE001 - the app closes even if the backup fails
            log.exception("backup failed")
            changed = ""
        url = self.m.settings.current.backup_git_url
        if not url or not (changed or self.pending):
            return False
        try:
            self._save_status(git_pending=True, git_message=_later())
            if not self._git_lock.acquire(timeout=5):
                return False
            try:
                self._abort.clear()
                # The first push downloads the repository's history: not while closing, but at the next start.
                if not (self.folder / "git" / ".git").is_dir() or self._git("rev-parse", "-q", "--verify", "HEAD", check=False).returncode:
                    return False
                self._prepare(url)
                return True
            finally:
                self._git_lock.release()
        except Exception:  # noqa: BLE001
            log.exception("commit could not be prepared")
            return False

    def finish_push(self) -> None:
        """After the data lock is released: pushes the prepared commit; if time runs out it is left for the next start."""
        try:
            self._send(CLOSING_PUSH_SECONDS)
            self._save_status(git_last=time.time(), git_message=_("Pushed."), git_pending=False)
        except Exception as exc:  # noqa: BLE001 - the status already says "pending"
            log.warning("could not push while closing: %s", exc.__class__.__name__)

    # --- Restoring ----------------------------------------------------------------------------------

    def request_restore(self, name: str) -> None:
        """The restore happens when the engine starts again (files are not swapped under an open database).
        The current state is backed up first."""
        if not _NAME.fullmatch(name) or not (self.folder / name).is_file():
            raise NotFound(_("Backup not found."))
        try:
            repair.check_backup(self.folder / name, DB_NAME)
        except AppError as exc:
            raise AppError(_("This backup cannot be restored. {reason}", reason=exc), _("Choose another backup from the list; your data is unchanged."),
                            "backup_broken") from exc
        self.take(force=True, keep=name)
        fileio.write_json(self.folder / "restore.json", {"name": name})

    def download(self, url: str) -> str:
        """Downloads the latest data from the repository as a local backup that can be restored; returns its name. Current data is not touched."""
        url = url.strip()
        if not url or url.startswith("-"):
            raise AppError(_("The repository address is not valid."), _("Example: https://github.com/user/repo.git"))
        self.folder.mkdir(parents=True, exist_ok=True)
        with self._git_lock, tempfile.TemporaryDirectory(dir=self.folder, ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp) / "store"
            try:
                self._git("-c", "core.autocrlf=false", "clone", "-q", "--depth", "1", "--branch", BRANCH, "--", url, str(repo),
                          timeout=300, folder=self.folder, ask=True)
            except FileNotFoundError as exc:
                raise AppError(_("Git is not installed."), _("Install Git for Windows and try again.")) from exc
            except subprocess.TimeoutExpired as exc:
                raise AppError(_("The Git repository did not respond."), _("Check your internet connection.")) from exc
            except Aborted:
                raise
            except AppError as exc:
                raise AppError(_("Could not download the backup. {reason}", reason=str(exc).replace(url, "(repository)")),
                                _("Check the address and your sign-in; the repository must contain a data backup.")) from exc
            target = fileio.free_path(self.folder / f"backup-{datetime.now():%Y%m%d-%H%M%S}.zip")
            target = target.with_name(target.name.replace(" (", "-").replace(")", ""))
            partial = target.with_suffix(".writing")
            try:
                self._from_export(repo, Path(tmp) / DB_NAME, partial)
                repair.check_backup(partial, DB_NAME)
                fileio.replace(partial, target)
            except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
                raise AppError(_("Could not read the backup in the repository ({error}).", error=exc.__class__.__name__), _("Your data is unchanged.")) from exc
            finally:
                partial.unlink(missing_ok=True)
            for info in (repo / "release").glob("*.json"):
                own = self.m.releases.folder / info.stem / "info.json"
                if not own.exists():
                    own.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(info, own)
        return target.name

    @staticmethod
    def _from_export(repo: Path, database: Path, target: Path) -> None:
        """The reverse of _export: a database and a backup archive from the text files."""
        stamp = fileio.read_json(repo / STAMP, {})
        schema = stamp.get("schema") if isinstance(stamp, dict) else None
        if not isinstance(schema, int) or not (repo / "data").is_dir():
            raise AppError(_("There is no img2agent data backup in this repository."), _("Check the address."))
        if schema > len(MIGRATIONS):
            raise AppError(_("The backup was made with a newer version of img2agent."), _("Update the app first."))

        def rows(path: Path) -> Iterator[dict[str, Any]]:
            if path.is_file():
                with open(path, encoding="utf-8", newline="\n") as f:
                    yield from (json.loads(line) for line in f if line.strip())

        db = sqlite3.connect(database)
        try:
            for script in MIGRATIONS[:schema]:
                db.executescript(script)
            db.execute(f"PRAGMA user_version={schema}")

            def insert(table: str, row: dict[str, Any]) -> None:
                columns = [c[1] for c in db.execute(f"PRAGMA table_info({table})") if c[1] in row]
                db.execute(f"INSERT OR IGNORE INTO {table}({','.join(columns)}) VALUES({','.join('?' * len(columns))})", [row[c] for c in columns])

            for name in TABLES:
                for row in rows(repo / "grids" / f"{name}.jsonl"):
                    insert(name, row)
            for path in sorted((repo / "history").glob("*.jsonl")):
                for row in rows(path):
                    for side in ("before", "after"):
                        if row[side] is not None:
                            row[side] = zlib.compress(json.dumps(row[side], ensure_ascii=False).encode("utf-8"), 6)
                    insert("history", row)
                    insert("history_item", {**row, "history_id": row["id"]})
            db.commit()
        finally:
            db.close()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.write(database, DB_NAME)
            for path in sorted((repo / "data").rglob("*.json")):
                z.write(path, path.relative_to(repo / "data").as_posix())
            for path in sorted((repo / KNOWLEDGE).glob("*.md")):
                z.write(path, f"{KNOWLEDGE}/{path.name}")

    # --- Git (data only) ------------------------------------------------------------------------------------

    def _git(self, *args: str, timeout: int = 60, check: bool = True,
             folder: Path | None = None, ask: bool = False) -> subprocess.CompletedProcess[str]:
        slow("git")
        if self._abort.is_set():
            raise Aborted(_("Closing."))
        # ask: the user is present; on a new computer the Git host's own sign-in window may open.
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "auto" if ask else "never"}
        process = subprocess.Popen(["git", *args], cwd=folder or self.folder / "git", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env, **_QUIET)
        end = time.monotonic() + timeout
        while True:
            try:
                out, err = process.communicate(timeout=0.2)
                break
            except subprocess.TimeoutExpired as exc:
                if self._abort.is_set() or time.monotonic() > end:
                    _kill_tree(process)
                    if self._abort.is_set():
                        raise Aborted(_("Closing.")) from exc
                    raise
        done = subprocess.CompletedProcess(process.args, process.returncode, out, err)
        if check and done.returncode:
            lines = [l.strip() for l in (done.stderr or done.stdout).splitlines() if l.strip()]
            raise AppError("Git: " + (lines[-1] if lines else f"exit code {done.returncode}"))
        return done

    def probe(self, url: str) -> str:
        """Tries to reach the repository; sends nothing."""
        url = url.strip()
        if not url or url.startswith("-"):
            raise AppError(_("The repository address is not valid."), _("Example: https://github.com/user/repo.git"))
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            self._git("ls-remote", "--heads", url, timeout=30, folder=self.folder)
        except FileNotFoundError as exc:
            raise AppError(_("Git is not installed."), _("Install Git for Windows and try again.")) from exc
        except subprocess.TimeoutExpired as exc:
            raise AppError(_("The Git repository did not respond."), _("Check your internet connection.")) from exc
        except AppError as exc:
            raise AppError(_("Could not reach the Git repository. {reason}", reason=str(exc).replace(url, "(repository)")),
                            _("Check the address and your access to the repository.")) from exc
        ensure_private(url)
        return _("The Git repository can be reached.")

    def push(self) -> str:
        """Writes the data to the repository as readable text and pushes it. Never forces a push."""
        url = self.m.settings.current.backup_git_url
        if not url:
            raise AppError(_("No Git repository address is set."))
        with self._git_lock:
            try:
                message = self._push(url)
                self._save_status(git_last=time.time(), git_message=message, git_pending=False)
            except Aborted:
                self._save_status(git_message=_later(), git_pending=True)
                raise
            except NotPrivate as exc:
                self._save_status(git_message=str(exc), git_pending=True)
                raise
            except (AppError, OSError, subprocess.SubprocessError) as exc:
                text = _("Git is not installed.") if isinstance(exc, FileNotFoundError) else (
                    _("The push timed out.") if isinstance(exc, subprocess.TimeoutExpired) else str(exc).replace(url, "(repository)"))
                self._save_status(git_message=text, git_pending=True)
                raise AppError(_("Could not push the backup. {reason}", reason=text),
                                _("Check your internet connection and your access to the repository.")) from exc
        return message

    def _send(self, timeout: int) -> None:
        """The only place where data leaves the computer."""
        url = self._git("remote", "get-url", "--push", "origin").stdout.strip()
        ensure_private(url, min(timeout, 15))
        self._git("push", "-q", "origin", f"HEAD:{BRANCH}", timeout=timeout)

    def _push(self, url: str) -> str:
        ensure_private(url)
        changed = self._prepare(url)
        self._send(180)
        return _("Pushed.") if changed else _("No changes; the repository is up to date.")

    def _prepare(self, url: str) -> bool:
        """Writes the data to the repository and commits it; True if something changed."""
        repo = self.folder / "git"
        repo.mkdir(parents=True, exist_ok=True)
        if not (repo / ".git").is_dir():
            self._git("init", "-q", "-b", BRANCH)
            for key, value in (("user.name", "img2agent"), ("user.email", "img2agent@localhost"), ("core.autocrlf", "false"),
                               ("http.postBuffer", "104857600")):          # GitHub rejects chunked pushes with 401
                self._git("config", key, value)
        self._git("remote", "remove", "origin", check=False)
        self._git("remote", "add", "origin", url)
        if self._git("rev-parse", "-q", "--verify", "HEAD", check=False).returncode:
            # New installation, repository with data: added on top of its history.
            if self._git("fetch", "-q", "origin", BRANCH, check=False, timeout=120).returncode == 0:
                if not self.m.characters.all() and self._git("ls-tree", "--name-only", "FETCH_HEAD", "data/characters/").stdout.strip():
                    raise AppError(_("The repository has a backup of characters, but there are none here; nothing was overwritten."),
                                    _("First restore from the Git repository in Settings > Backup."))
                self._git("reset", "-q", "--soft", "FETCH_HEAD")
        self._export(repo)
        self._git("add", "-A")
        changed = self._git("diff", "--cached", "--quiet", check=False).returncode != 0
        if changed:
            self._git("commit", "-q", "-m", f"Data backup {datetime.now():%Y-%m-%d %H:%M}")
        return changed

    def _export(self, repo: Path) -> None:
        for path in repo.iterdir():
            if path.name != ".git":
                shutil.rmtree(path) if path.is_dir() else path.unlink()
        shutil.copytree(self.m.data, repo / "data", ignore=lambda _d, names: [n for n in names if not n.endswith(".json") and "." in n],
                        copy_function=fileio.copy_shared)
        for info in self.m.releases.folder.glob("*/info.json") if self.m.releases.folder.is_dir() else []:
            (repo / "release").mkdir(exist_ok=True)
            shutil.copyfile(info, repo / "release" / f"{info.parent.name}.json")
        if self.m.knowledge.folder.is_dir():
            shutil.copytree(self.m.knowledge.folder, repo / KNOWLEDGE, ignore=shutil.ignore_patterns(".*"))
        tables = repo / "grids"
        tables.mkdir()
        fileio.write_json(repo / STAMP, {"app": __version__, "schema": len(MIGRATIONS)})
        for name in TABLES:
            with open(tables / f"{name}.jsonl", "w", encoding="utf-8", newline="\n") as f:
                for row in self.m.db.all(f"SELECT * FROM {name}"):
                    f.write(json.dumps(dict(row), ensure_ascii=False) + "\n")
        # History is split by month: each backup changes only the latest month's file, and no single file keeps growing.
        (repo / "history").mkdir()
        months: dict[str, list[str]] = {}
        for row in self.m.db.all("SELECT g.*, o.character_id, o.name, o.before, o.after FROM history g JOIN history_item o ON o.history_id=g.id "
                                 "ORDER BY g.id, o.character_id"):
            data = dict(row)
            for side in ("before", "after"):
                data[side] = json.loads(zlib.decompress(data[side])) if data[side] is not None else None
            months.setdefault(f"{datetime.fromtimestamp(row['time']):%Y-%m}", []).append(json.dumps(data, ensure_ascii=False))
        for month, lines in months.items():
            (repo / "history" / f"{month}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def apply_pending_restore(root: Path) -> tuple[bool, str]:
    """At engine start, before the database is opened. (whether it worked, a sentence with the result; "" without a request).
    Any step may be cut off: the data folder is either the old or the new one. On failure the old data is used and it is not tried again."""
    backups, data = root / "backups", root / "data"
    marker, fresh, old = backups / "restore.json", root / "data.new", root / "data.old"
    if old.exists() and not data.exists():
        old.rename(data)            # an earlier try was cut off between the two renames
    if not marker.exists():
        return True, ""
    wanted = fileio.read_json(marker)
    name = str(wanted.get("name")) if isinstance(wanted, dict) else ""
    try:
        source = backups / name
        if not _NAME.fullmatch(name) or not source.is_file():
            raise AppError(_("Backup file not found."))
        repair.check_backup(source, DB_NAME)
        repair.clear_folder(fresh)
        with zipfile.ZipFile(source) as z:
            z.extractall(fresh)
        repair.clear_folder(old)
        if data.exists():
            data.rename(old)
        try:
            fresh.rename(data)
        except OSError:
            old.rename(data)
            raise
    except (OSError, AppError, zipfile.BadZipFile) as exc:
        log.exception("backup could not be restored")
        shutil.rmtree(fresh, ignore_errors=True)
        marker.unlink(missing_ok=True)
        reason = str(exc) if isinstance(exc, AppError) else _("Another program may be using a file in the data folder.")
        return False, _("The backup could not be restored; your data is unchanged. {reason}", reason=reason)
    marker.unlink(missing_ok=True)
    try:
        if (data / KNOWLEDGE).is_dir():
            (root / KNOWLEDGE).mkdir(exist_ok=True)
            wanted_topics = {p.name for p in (data / KNOWLEDGE).glob("*.md")}
            for path in (data / KNOWLEDGE).glob("*.md"):
                fileio.replace(path, root / KNOWLEDGE / path.name)
            for path in (root / KNOWLEDGE).glob("*.md"):
                if path.name not in wanted_topics:
                    path.unlink()
            (data / KNOWLEDGE).rmdir()
    except OSError:
        log.exception("notes folder could not be restored")
        return False, _("The backup of {date} was restored, but a file in the agent notes folder could not be written.", date=repair.backup_label(name))
    shutil.rmtree(old, ignore_errors=True)
    return True, _("The backup of {date} was restored.", date=repair.backup_label(name))
