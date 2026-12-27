"""Broken files: unreadable settings, templates, lists or databases are set aside and restored from the newest good backup.

Never silent: what happened goes to the notices and is shown when the window opens. The broken file is kept next to it."""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from img2agent import AppError, fileio
from img2agent.database import Database
from img2agent.i18n import _

log = logging.getLogger("engine")
_BACKUP_ERRORS = (OSError, zipfile.BadZipFile, KeyError, ValueError, sqlite3.Error, AppError)


def backup_label(name: str) -> str:
    """backup-20261219-174900.zip -> "2026-12-19 17:49"."""
    try:
        return f"{datetime.strptime(name[7:22], '%Y%m%d-%H%M%S'):%Y-%m-%d %H:%M}"
    except ValueError:
        return name


class Repair:
    def __init__(self, data: Path, backups: Path) -> None:
        self.data, self.backups = data, backups
        self.notices: list[str] = []

    def tell(self, text: str) -> None:
        log.warning("%s", text)
        if text not in self.notices:
            self.notices.append(text)

    def newest(self, name: str, take: Callable[[bytes], Any]) -> tuple[Any, str] | None:
        """Newest good backup of the file: (what take returned, name of the backup)."""
        files = sorted(self.backups.glob("backup-*.zip"), key=lambda p: p.name, reverse=True) if self.backups.is_dir() else []
        for path in files:
            try:
                with zipfile.ZipFile(path) as z:
                    return take(z.read(name)), path.name
            except _BACKUP_ERRORS:
                continue
        return None

    def set_aside(self, path: Path) -> Path:
        target = fileio.free_path(path.with_name(f"{path.name}.broken-{datetime.now():%Y%m%d-%H%M%S}"))
        path.rename(target)
        return target

    def json(self, path: Path, label: str, check: Callable[[Any], Any]) -> Any:
        """Content of the file; None if missing. check raises if invalid. A broken file is restored from a backup; None without one."""
        try:
            data = fileio.load_json(path)
            check(data)
            return data
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise AppError(_("Could not read {name}.", name=path.name), fileio.locked_hint(), "file_locked", 503) from exc
        except Exception:  # noqa: BLE001 - broken content; repaired below
            pass

        def valid(raw: bytes) -> Any:
            found = json.loads(raw)
            check(found)
            return found

        found = self.newest(path.relative_to(self.data).as_posix(), valid)
        aside = self.set_aside(path)
        if found is None:
            self.tell(_("{name}: the file was damaged and there is no intact backup; it was reset. Damaged file: {file}", name=label, file=aside.name))
            return None
        fileio.write_json(path, found[0])
        self.tell(_("{name}: the file was damaged; it was restored from the backup of {date}.", name=label, date=backup_label(found[1])))
        return found[0]

    def database(self, path: Path, gallery: Path | None = None) -> Database:
        """The database; if it is too broken to open, the one from the newest backup."""
        try:
            return Database(path, gallery)
        except sqlite3.OperationalError:
            raise                       # locked or no permission: the file is not broken
        except sqlite3.DatabaseError as exc:
            log.warning("database damaged: %s", exc)

        def usable(raw: bytes) -> bytes:
            with tempfile.TemporaryDirectory() as tmp:
                copy = Path(tmp) / "trial.sqlite"
                copy.write_bytes(raw)
                check_database(copy)
            return raw

        found = self.newest(path.name, usable)
        aside = self.set_aside(path)
        for tail in ("-wal", "-shm"):
            extra = path.with_name(path.name + tail)
            if extra.exists():
                self.set_aside(extra)
        if found:
            fileio.write_bytes(path, found[0])
            self.tell(_("History and test records (engine.sqlite) were damaged and were restored from the backup of {date}. Your characters are not affected.", date=backup_label(found[1])))
        else:
            self.tell(_("History and test records (engine.sqlite) were damaged and have no intact backup, so they start empty. Your characters are not affected. Damaged file: {file}", file=aside.name))
        return Database(path, gallery)


def check_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        if connection.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise AppError(_("The database in the backup is damaged."))
    finally:
        connection.close()


def check_backup(path: Path, database: str) -> None:
    """Whether the backup can be restored: the archive is sound, the database opens, the JSON files can be read."""
    try:
        with zipfile.ZipFile(path) as z, tempfile.TemporaryDirectory() as tmp:
            broken = z.testzip()
            if broken is not None:
                raise AppError(_("A file in the archive is damaged: {name}", name=broken))
            check_database(Path(z.extract(database, tmp)))
            for name in z.namelist():
                if name.endswith(".json"):
                    json.loads(z.read(name))
    except AppError:
        raise
    except KeyError as exc:
        raise AppError(_("There is no database in it.")) from exc
    except (OSError, zipfile.BadZipFile, sqlite3.Error, ValueError) as exc:
        raise AppError(_("The backup file is damaged ({error}).", error=exc.__class__.__name__)) from exc


def clear_folder(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
