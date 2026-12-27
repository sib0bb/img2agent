"""Nothing written is lost: a file that cannot be written, half-finished history, a broken character, lock order, a slow ComfyUI."""

from __future__ import annotations

import json
import threading
import time
import traceback

import pytest
from conftest import add_anima, add_sdxl, anima_lora, finish, make_engine, request

from img2agent import AppError, adding, comfy, fileio, locks, models, planner

Overrides = models.VariantChanges


def base(m, v) -> str:
    return m.characters.version(v.id)[1].base_prompt


def write(m, v, text: str) -> None:
    adding.edit(m, v.id, Overrides(base_prompt=text), "user")


def on_disk(m, v) -> dict:
    doc = m.characters.version(v.id)[0]
    return json.loads((m.characters.folder / f"{doc['id']}.json").read_text(encoding="utf-8"))


@pytest.fixture
def locked(monkeypatch):
    """Blocks writing of the given character files."""
    blocked: set[str] = set()
    real = fileio.replace

    def replace(source, target):
        if target.stem in blocked:
            raise PermissionError(13, "locked")
        real(source, target)

    monkeypatch.setattr(fileio, "replace", replace)
    return blocked


def test_failed_save_leaves_no_trace_and_does_not_come_back(quiet, locked, fake):
    v = add_sdxl(quiet, "Aqua", base="first")
    char = quiet.characters.version(v.id)[0]["id"]
    before = quiet.characters.history()
    locked.add(char)
    with pytest.raises(AppError) as error:
        write(quiet, v, "not written")
    assert error.value.code == "file_locked" and "program" in error.value.hint
    assert base(quiet, v) == "first" and quiet.characters.history() == before
    locked.clear()
    write(quiet, v, "new")
    again = make_engine(quiet.root, fake.url)
    assert base(again, v) == "new"
    again.close()


def test_failed_merged_save_keeps_the_earlier_one(quiet, locked):
    v = add_sdxl(quiet, "Aqua", base="first")
    write(quiet, v, "one")
    locked.add(quiet.characters.version(v.id)[0]["id"])
    with pytest.raises(AppError):
        write(quiet, v, "two")
    locked.clear()
    assert base(quiet, v) == "one"
    quiet.characters.step(False)
    assert base(quiet, v) == "first"
    quiet.characters.step(True)
    assert base(quiet, v) == "one"


def test_bulk_edit_is_all_or_nothing_when_one_file_is_locked(quiet, locked):
    versions = [add_sdxl(quiet, f"K{n}") for n in range(4)]
    before = [on_disk(quiet, v) for v in versions]
    count = len(quiet.characters.history())
    locked.add(quiet.characters.version(versions[2].id)[0]["id"])
    with pytest.raises(AppError):
        adding.bulk(quiet, models.BulkRequest(variants=[v.id for v in versions], dry_run=False, steps=33), "user")
    assert [on_disk(quiet, v) for v in versions] == before and len(quiet.characters.history()) == count
    assert all(quiet.characters.version(v.id)[1].params["steps"] == 25 for v in versions)


def test_failed_undo_can_be_tried_again(quiet, locked):
    v = add_sdxl(quiet, "Aqua", base="first")
    write(quiet, v, "two")
    locked.add(quiet.characters.version(v.id)[0]["id"])
    with pytest.raises(AppError):
        quiet.characters.step(False)
    locked.clear()
    assert quiet.characters.undo_state()["undo"] and base(quiet, v) == "two"
    quiet.characters.step(False)
    assert base(quiet, v) == "first"


def test_interrupted_change_is_finished_only_if_nothing_newer_exists(quiet, fake):
    v, w = add_sdxl(quiet, "Aqua", base="first"), add_sdxl(quiet, "Bella", base="first")
    write(quiet, v, "half done")
    char = quiet.characters.version(v.id)[0]["id"]
    entry = quiet.characters.history(char)[0]["id"]
    old = json.loads(json.dumps(quiet.characters.get(char)))
    old["variants"][0]["base_prompt"] = "first"
    # The process died before writing the file: the "before" of the history is on disk.
    first = quiet.characters._docs[char]
    quiet.db.run("UPDATE history SET ok=0 WHERE id=?", entry)
    from img2agent.characters import _unpack

    before = _unpack(quiet.db.value("SELECT before FROM history_item WHERE history_id=?", entry))
    fileio.write_json(quiet.characters.folder / f"{char}.json", before)
    # The other character has a new change after the row that looks half-finished.
    write(quiet, w, "old half")
    other = quiet.characters.version(w.id)[0]["id"]
    stale = quiet.characters.history(other)[0]["id"]
    quiet.characters.update_character(other, "user", **{"note_": "next"})
    write(quiet, w, "later text")
    quiet.db.run("UPDATE history SET ok=0 WHERE id=?", stale)
    again = make_engine(quiet.root, fake.url)
    assert base(again, v) == "half done" and base(again, w) == "later text" and first
    assert not again.db.value("SELECT COUNT(*) FROM history WHERE ok=0")
    again.close()


def test_undo_of_one_entry_ignores_later_work_on_others(quiet):
    v, w = add_sdxl(quiet, "Aqua"), add_sdxl(quiet, "Bella", base="first")
    entry = quiet.characters.delete([v.id], "user")
    write(quiet, w, "written later")
    assert quiet.characters.undo(entry)["history"] == entry
    assert quiet.characters.version(v.id) and base(quiet, w) == "written later"
    with pytest.raises(AppError) as error:
        quiet.characters.undo(entry)
    assert error.value.code == "empty"
    first = quiet.characters.history(quiet.characters.version(w.id)[0]["id"])[0]["id"]
    time.sleep(0.002)
    quiet.characters.update_character(quiet.characters.version(w.id)[0]["id"], "user", favorite=True)
    with pytest.raises(AppError) as error:
        quiet.characters.undo(first)
    assert error.value.code == "conflict"


def test_broken_character_is_shown_and_comes_back_from_history(quiet, fake):
    v = add_sdxl(quiet, "Aqua", base="first")
    write(quiet, v, "last state")
    char = quiet.characters.version(v.id)[0]["id"]
    path = quiet.characters.folder / f"{char}.json"
    path.write_text('{"id": "hal', encoding="utf-8")
    again = make_engine(quiet.root, fake.url)
    assert not again.characters.all()
    assert again.characters.broken() == [{"id": char, "name": "Aqua", "reason": "The file is corrupt.", "recoverable": True}]
    assert again.characters.recover(char) == "Aqua" and base(again, v) == "last state" and not again.characters.broken()
    assert len(list(path.parent.glob("*.broken-*"))) == 1
    write(again, v, "resume")
    again.close()


# --- Locks ---------------------------------------------------------------------------------------------------------

def test_lock_order_is_enforced():
    outer, inner = locks.OrderedLock("character"), locks.OrderedLock("db")
    with outer, inner, outer:
        pass
    with pytest.raises(locks.LockOrderError), inner, outer:
        pass
    with pytest.raises(locks.LockOrderError), inner:
        locks.slow("trial")
    with locks.OrderedLock("epoch"):
        locks.slow("free")


def test_everything_at_once_never_locks_up(m, fake):
    """Character edits, epoch setup, winner, grid, queue and backup at the same time; a deadlock runs out of time."""
    versions = [add_anima(m, f"K{n} (Anima)") for n in range(3)]
    for n in (8, 10):
        anima_lora(m, fake, f"Training\\girl_film-{n:06d}.safetensors", ss_output_name="girl_film", ss_epoch=str(n), ss_num_epochs="12")
    m.settings.update({"training_folder": "Training"})
    m.link.check()
    pid = "girl-film"
    m.epochs.load(pid)
    end, errors, turns = time.time() + 4, [], []

    def loop(work) -> None:
        count = 0
        while time.time() < end:
            try:
                work(count)
            except AppError:
                pass
            except BaseException:  # noqa: BLE001
                errors.append(traceback.format_exc())
                return
            count += 1
        turns.append(count)

    ref = [models.Reference(kind="variant", value=versions[0].id)]
    jobs = [
        lambda n: write(m, versions[0], f"text {n}"),
        lambda n: m.characters.update_character(m.characters.version(versions[1].id)[0]["id"], "user", favorite=bool(n % 2)),
        lambda n: m.epochs.update(pid, models.EpochSetup(references=ref if n % 2 else [], base=f"k1z, {n}")),
        lambda n: m.epochs.set_winner(pid, models.SelectWinner(key=f"e:{pid}|{8 + n % 2 * 2}|1")),
        lambda _n: m.epochs.view(pid),
        lambda n: m.tables.mark(f"e:{pid}", f"e:{pid}|8|1", models.ColumnMark(status="finalist" if n % 2 else "candidate")),
        lambda _n: (m.queue.add(planner.build(m, request([versions[2].id]))), time.sleep(0.05)),
        lambda _n: (m.queue.state(), m.describe_characters()),
        lambda _n: (m.backups.take(force=True), time.sleep(0.2)),
    ]
    threads = [threading.Thread(target=loop, args=(w,), daemon=True) for w in jobs]
    [t.start() for t in threads]
    [t.join(timeout=20) for t in threads]
    assert not errors, errors[0]
    assert not any(t.is_alive() for t in threads) and len(turns) == len(jobs)


def test_slow_comfy_log_does_not_block_the_engine(m, fake, monkeypatch):
    anima_lora(m, fake, "Training\\girl_film-000008.safetensors", ss_output_name="girl_film", ss_epoch="8")
    m.settings.update({"training_folder": "Training"})
    m.link.check()
    m.epochs.load("girl-film")
    real = comfy.ComfyClient.logs
    asked = []
    monkeypatch.setattr(comfy.ComfyClient, "logs", lambda self: (asked.append(time.sleep(1.2)), real(self))[1])
    job = m.queue.add(m.epochs.produce("girl-film", models.GenerateGrid()))
    longest, end = 0.0, time.time() + 2.5
    while time.time() < end:
        t = time.perf_counter()
        m.queue.state()
        longest = max(longest, time.perf_counter() - t)
        time.sleep(0.02)
    finish(m, job)
    assert asked and longest < 0.5
