"""Reading and writing files: atomic JSON, text encoding, hashes."""

from __future__ import annotations

import codecs
import errno
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from img2agent import AppError
from img2agent.i18n import _
from img2agent.locks import slow


def locked_hint() -> str:
    return _("Another program may be using the file (sync, backup, text editor); close it and try again.")


def read_text_file(path: Path | str) -> str:
    """Reads a text file, guessing its encoding: Windows tools may write the same file as UTF-8 with BOM, UTF-16
    or ANSI (mbcs: this computer's code page). latin-1 never fails, so it comes last."""
    raw = Path(path).read_bytes()
    text = ""
    if raw.startswith(codecs.BOM_UTF8):
        text = raw.decode("utf-8-sig")
    elif raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        text = raw.decode("utf-32")
    elif raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = raw.decode("utf-16")
    else:
        for enc in ("utf-8", "mbcs" if os.name == "nt" else "cp1252", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    return text.replace("\ufeff", "")


def read_json(path: Path, default: Any = None) -> Any:
    """Returns default if the file is missing or broken."""
    for attempt in range(4):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return default
        except OSError:      # Windows: the file may be being replaced right now
            time.sleep(0.03 * (attempt + 1))
    return default


def load_json(path: Path) -> Any:
    """Like read_json but raises: FileNotFoundError if missing, ValueError if broken, OSError if locked."""
    for attempt in range(12):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            raise
        except OSError:
            if attempt == 11:
                raise
            time.sleep(0.03 * (attempt + 1))


def read_shared(path: Path) -> bytes:
    """Also reads a file that is being written right now: Windows denies access briefly during a replace."""
    for attempt in range(12):
        try:
            return path.read_bytes()
        except PermissionError as exc:
            if attempt == 11:
                raise AppError(_("Could not read {name}.", name=path.name), locked_hint(), "file_locked", 409) from exc
            time.sleep(0.02 * (attempt + 1))
    return b""


def copy_shared(source: str, target: str) -> str:
    """For shutil.copytree."""
    Path(target).write_bytes(read_shared(Path(source)))
    return target


def write_error(path: Path, exc: OSError) -> AppError:
    """Readable reason for a file that could not be written."""
    if exc.errno == errno.ENOSPC:
        return AppError(_("The disk is full; could not write {name}.", name=path.name), _("Free up some space and try again."), "disk_full", 507)
    if isinstance(exc, PermissionError):
        return AppError(_("Could not write {name}.", name=path.name), locked_hint(), "file_locked", 409)
    return AppError(_("Could not write {name} ({reason}).", name=path.name, reason=exc.strerror or exc.__class__.__name__),
                    _("Check the folder: {path}", path=path.parent), "write_failed", 409)


def write_bytes(path: Path, data: bytes, sync: bool = True) -> None:
    """Atomic write: a reader never sees half a file, and a crash leaves the old one."""
    tmp = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            if sync:
                os.fsync(f.fileno())
        replace(tmp, path)
    except BaseException as exc:
        if tmp:
            Path(tmp).unlink(missing_ok=True)
        if isinstance(exc, OSError):
            raise write_error(path, exc) from exc
        raise


def write_json(path: Path, data: Any, indent: int | None = 2) -> None:
    write_bytes(path, json.dumps(data, ensure_ascii=False, indent=indent).encode("utf-8"))


def replace(source: str | Path, target: Path) -> None:
    """os.replace; Windows refuses while another process reads the target, so it is retried at short intervals."""
    for attempt in range(12):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 11:
                raise
            time.sleep(0.02 * (attempt + 1))


def sha256(path: Path) -> str:
    slow(f"hash of {path.name}")
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def free_path(target: Path) -> Path:
    """If the file exists, "name (2).ext": nothing is overwritten."""
    candidate, number = target, 1
    while candidate.exists():
        number += 1
        candidate = target.with_name(f"{target.stem} ({number}){target.suffix}")
    return candidate


def window_file(root: Path) -> Path:
    """The window's connection file: kept in the user profile so its key is not in the data folder agents work in."""
    base = os.environ.get("APPDATA")
    name = hashlib.sha1(str(root).casefold().encode("utf-8")).hexdigest()[:12]
    return (Path(base) if base else Path.home() / ".config") / "img2agent" / "engine" / f"{name}.json"


def gallery_dir(root: Path) -> Path:
    """Gallery index and thumbnails: not in the data folder agents work in. Not in AppData either: an engine started
    from inside an agent's app may see its own copy there."""
    base = os.environ.get("IMG2AGENT_GALLERY")
    name = hashlib.sha1(str(root).casefold().encode("utf-8")).hexdigest()[:12]
    return (Path(base) if base else Path.home() / ".img2agent") / "gallery" / name


def documents_dir() -> Path:
    return _shell_folder("Personal", "Documents")


def desktop_dir() -> Path:
    return _shell_folder("Desktop", "Desktop")


def _shell_folder(key: str, fallback: str) -> Path:
    """On Windows, Documents and Desktop may have been moved (OneDrive); the registry has the real place."""
    if os.name == "nt":
        import winreg

        try:
            name = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, name) as handle:
                found = Path(os.path.expandvars(str(winreg.QueryValueEx(handle, key)[0])))
            if found.is_dir():
                return found
        except OSError:
            pass
    return Path.home() / fallback
