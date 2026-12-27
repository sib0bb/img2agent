"""Start and shutdown of the engine process: waiting for a closing engine, hanging git, half-done restore, broken files."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from conftest import add_sdxl, make_engine, wait
from test_api import call, start

from img2agent import AppError, backup, fileio
from img2agent.__main__ import ALREADY_RUNNING, STUCK, acquire, wait_lock

OFFLINE = {"comfy_address": "127.0.0.1:9", "comfy_auto_start": False}


def prepare(root: Path, **settings) -> None:
    fileio.write_json(root / "data" / "settings.json", {**OFFLINE, **settings})


@pytest.fixture
def silent_server():
    """A server that accepts the connection and never replies: a hanging remote repository."""
    server = socket.create_server(("127.0.0.1", 0))
    kept: list[socket.socket] = []

    def loop() -> None:
        while True:
            try:
                kept.append(server.accept()[0])
            except OSError:
                return

    threading.Thread(target=loop, daemon=True).start()
    yield f"http://127.0.0.1:{server.getsockname()[1]}/store.git"
    server.close()
    [s.close() for s in kept]


def seeded_repo(root: Path) -> None:
    repo = root / "backups" / "git"
    repo.mkdir(parents=True)
    for args in (["init", "-q", "-b", "main"], ["config", "user.name", "x"], ["config", "user.email", "x@y"], ["commit", "-q", "--allow-empty", "-m", "first"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


# --- Lock --------------------------------------------------------------------------------------------------

def test_new_engine_waits_for_a_closing_one_and_starts_by_itself(tmp_path):
    root = (tmp_path / "root").resolve()
    prepare(root)
    lock = acquire(root)
    fileio.write_json(root / ".engine.json", {"closing": True, "pid": 1})
    proc, first = start(root)
    try:
        assert first == {"ready": False, "closing": True}
        time.sleep(0.5)
        assert proc.poll() is None
        lock.close()
        assert json.loads(proc.stdout.readline())["ready"] is True
        call(root, "/close", "POST")
        assert proc.wait(20) == 0
    finally:
        proc.kill()


def test_silent_lock_holder_is_reported_not_waited_forever(tmp_path, capsys):
    lock = acquire(tmp_path)
    assert wait_lock(tmp_path, patience=0.2) == STUCK
    assert "does not respond" in json.loads(capsys.readouterr().out)["error"]
    # A file left by a crashed engine does not mislead: it starts when the lock is released.
    fileio.write_json(tmp_path / ".engine.json", {"port": 9, "pid": 1})
    threading.Timer(0.3, lock.close).start()
    second = wait_lock(tmp_path, patience=10)
    assert not isinstance(second, int)
    second.close()
    assert ALREADY_RUNNING == 3


def test_closing_does_not_wait_for_a_hanging_git_server(tmp_path, silent_server):
    root = (tmp_path / "root").resolve()
    prepare(root, backup_git_url=silent_server)
    seeded_repo(root)
    proc, ready = start(root)
    second = None
    try:
        began = time.time()
        call(root, "/close", "POST")
        second, line = start(root)
        if line.get("closing"):
            line = json.loads(second.stdout.readline())
        assert line["ready"] and time.time() - began < 8          # the lock is not held during the push
        assert call(root, "/backup")["git_pending"] and "will be pushed" in call(root, "/backup")["git_message"]
        assert proc.wait(20) == 0 and time.time() - began < 20
        # A running push (the user clicked "Push now") does not delay closing.
        threading.Thread(target=lambda: pytest.raises(Exception, call, root, "/backup?send=true", "POST"), daemon=True).start()
        time.sleep(1.5)
        began = time.time()
        call(root, "/close", "POST")
        assert second.wait(25) == 0 and time.time() - began < 16
    finally:
        proc.kill()
        if second:
            second.kill()


def test_pending_push_is_sent_after_reopening(tmp_path, quiet):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    quiet.settings.update({"backup_git_url": str(remote)})
    add_sdxl(quiet, "Aqua")
    assert quiet.backups.closing() is False and quiet.backups.pending          # the first push is not done while closing
    quiet.backups.routine()
    assert not quiet.backups.pending and quiet.backups.describe().git_message == "Pushed."
    add_sdxl(quiet, "Alice")
    assert quiet.backups.closing() is True and quiet.backups.pending
    quiet.backups.finish_push()
    assert not quiet.backups.pending


def test_failed_start_says_why(tmp_path):
    root = tmp_path / "root"
    prepare(root)
    (root / "data" / backup.DB_NAME).mkdir()             # a folder instead of a file: cannot be opened
    proc, line = start(root)
    assert proc.wait(20) == 1 and line["ready"] is False and line["error"]


# --- Restore -------------------------------------------------------------------------------------------------

def test_broken_backup_is_refused_and_never_blocks_the_start(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    v = add_sdxl(m, "Aqua")
    name = m.backups.take()
    path = m.backups.folder / name
    whole = path.read_bytes()
    path.write_bytes(whole[: len(whole) // 2])
    with pytest.raises(AppError) as error:
        m.backups.request_restore(name)
    assert error.value.code == "backup_broken" and not (m.backups.folder / "restore.json").exists()
    # A backup that breaks after the request: the engine starts with the old data, says so, and does not try again.
    fileio.write_json(m.backups.folder / "restore.json", {"name": name})
    m.close()
    again = make_engine(tmp_path / "root", fake.url)
    assert again.characters.version(v.id) and "could not be restored" in again.repair.notices[0]
    assert not (again.backups.folder / "restore.json").exists()
    again.close()


def test_restore_survives_a_locked_file_and_a_crash_between_renames(tmp_path, fake, monkeypatch):
    m = make_engine(tmp_path / "root", fake.url)
    v = add_sdxl(m, "Aqua")
    name = m.backups.take()
    m.characters.delete([v.id], "user")
    m.backups.request_restore(name)
    m.close()
    root, rename = tmp_path / "root", Path.rename

    def locked(self, target):
        if self.name == "data.new":
            raise PermissionError(13, "locked")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", locked)
    assert "could not be restored" in backup.apply_pending_restore(root)[1] and (root / "data" / backup.DB_NAME).is_file()
    monkeypatch.setattr(Path, "rename", rename)
    fileio.write_json(root / "backups" / "restore.json", {"name": name})
    (root / "data").rename(root / "data.old")             # the process died between the two renames
    again = make_engine(root, fake.url)
    assert again.characters.version(v.id)[1].full_name == "Aqua" and "was restored" in again.news and not again.repair.notices
    again.close()


def test_oldest_backup_is_not_rotated_away_while_being_restored(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    m.settings.update({"backup_count": 2})
    v = add_sdxl(m, "Aqua")
    name = m.backups.take()
    m.characters.delete([v.id], "user")
    m.backups.take()
    m.backups.request_restore(name)
    m.close()
    again = make_engine(tmp_path / "root", fake.url)
    assert again.characters.version(v.id)
    again.close()


# --- Broken files ----------------------------------------------------------------------------------------------

def test_broken_settings_lists_and_database_come_back_from_the_backup(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    v = add_sdxl(m, "Aqua")
    m.settings.update({"approval_limit": 77})
    m.test_prompts.save([*m.test_prompts.load(), type(m.test_prompts.load()[0])(prompt="my own prompt", family="anima")])
    m.templates.save("anima", m.templates.load("anima"))
    count = len(m.test_prompts.load())
    m.backups.take()
    m.close()
    data = tmp_path / "root" / "data"
    for name in ("settings.json", "test_prompts.json", "templates/anima.json", backup.DB_NAME):
        (data / name).write_bytes(b"\0" * 5000)
    again = make_engine(tmp_path / "root", fake.url)
    assert again.settings.current.approval_limit == 77 and len(again.test_prompts.load()) == count
    again.templates.load("anima")
    assert again.characters.history()[0]["characters"] and again.characters.version(v.id)
    text = " ".join(again.repair.notices)
    assert all(word in text for word in ("Settings:", "Test prompts:", "Anima template:", "engine.sqlite"))
    assert len(list(data.rglob("*.broken-*"))) >= 4           # broken files were not deleted
    again.close()


def test_locked_settings_are_never_replaced_by_defaults(tmp_path, monkeypatch):
    from img2agent.settings import SettingsStore
    from img2agent.repair import Repair

    path = tmp_path / "settings.json"
    fileio.write_json(path, {"approval_limit": 77})
    monkeypatch.setattr(fileio, "open", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError(13, "locked")), raising=False)
    monkeypatch.setattr(fileio.time, "sleep", lambda _s: None)
    with pytest.raises(AppError) as error:
        SettingsStore(path, Repair(tmp_path, tmp_path / "backups"))
    assert error.value.code == "file_locked"
    monkeypatch.undo()
    assert json.loads(path.read_text(encoding="utf-8"))["approval_limit"] == 77


def test_backup_archives_are_checked_completely(tmp_path):
    from img2agent.repair import check_backup

    path = tmp_path / "backup.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("settings.json", "{}")
    with pytest.raises(AppError):
        check_backup(path, backup.DB_NAME)
    assert os.name and sys.executable and wait
