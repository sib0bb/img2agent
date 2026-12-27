"""Output index, thumbnails, local backup and git (only a local bare repository)."""

from __future__ import annotations

import json
import os
import subprocess
import time
import zipfile

import pytest
from conftest import add_sdxl, make_engine
from fake_comfy import png_bytes, sample_workflow

from img2agent import AppError, models
from img2agent.outputs import parse_name


def put(fake, name, workflow=True, when=0.0):
    path = fake.output_dir / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(png_bytes(sample_workflow(1) if workflow else None))
    if when:
        os.utime(path, (when, when))
    return path


def test_name_rules():
    assert parse_name("Aqua 2_00031_.png") == parse_name("Aqua 2_00031_FAV.png") == ("aqua 2", False)
    assert parse_name("Aqua 2_00031_FAV Upscale Hires_00001_.png") == ("aqua 2", True)
    assert parse_name("manual.png") == ("", False)


def test_index_is_incremental_and_maps_images_to_versions(quiet, fake):
    v = add_sdxl(quiet, "Aqua")
    put(fake, "Aqua_00001_.png", when=100)
    put(fake, "Old/Aqua_00002_FAV.png", when=200)
    put(fake, "Aqua_00001_ Upscale_00001_.png", when=300)
    out = quiet.outputs
    assert out.scan() and not out.scan()
    while out.read_pending():
        pass
    listed = out.list()
    assert [(i.image, i.favorite, i.upscale) for i in listed.items] == [
        ("Aqua_00001_ Upscale_00001_.png", False, True), ("Old/Aqua_00002_FAV.png", True, False), ("Aqua_00001_.png", False, False)]
    assert {i.variant_id for i in listed.items} == {v.id} and listed.items[0].seed == 123456789012345
    assert out.stats()["aqua"] == (2, 200)
    assert out.list(star=True).total == 1 and out.list(before=200).items[0].image == "Aqua_00001_.png"
    assert out.list(text="red hair").total == 3 and out.list(version_id="none").total == 0
    (fake.output_dir / "Old" / "Aqua_00002_FAV.png").rename(fake.output_dir / "Aqua_00002_FAV.png")
    (fake.output_dir / "Old").rmdir()
    assert out.scan() and out.stats()["aqua"][0] == 2
    assert out.locate("Aqua_00002_").name == "Aqua_00002_FAV.png"


def test_index_waits_while_generating(m, fake, monkeypatch):
    scans = []
    monkeypatch.setattr(m.outputs, "scan", lambda: scans.append(1))
    m.queue.running = "x"
    m.outputs.request_scan()
    time.sleep(0.1)
    assert scans == []
    m.queue.running = ""
    m.outputs.request_scan()
    end = time.time() + 5
    while not scans and time.time() < end:
        time.sleep(0.01)
    assert scans


def test_image_info_splits_the_scene_from_the_base(quiet, fake):
    v = add_sdxl(quiet, "Aqua", base="1girl, T0k3n")
    put(fake, "Aqua_00001_.png")
    info = quiet.outputs.image_info("Aqua_00001_.png")
    assert info.variant_id == v.id and info.extra == "(masterpiece, best quality), red hair" and info.family == "sdxl"


def test_star_refuses_to_overwrite(quiet, fake):
    put(fake, "A_00001_.png"), put(fake, "A_00001_FAV.png")
    with pytest.raises(AppError):
        quiet.outputs.toggle_star("A_00001_.png")
    assert (fake.output_dir / "A_00001_.png").is_file()


def test_thumbnail_cache_is_reused_and_pruned(quiet, fake):
    path = put(fake, "A_00001_.png")
    first = quiet.outputs.thumb(path, 200)
    stamp = first.stat().st_mtime_ns
    assert quiet.outputs.thumb(path, 256) == first and first.stat().st_mtime_ns == stamp
    old, new = first, quiet.outputs.thumb(path, 512)
    os.utime(old, (1, 1))
    quiet.settings.current.thumbnail_mb = 0
    quiet.outputs.prune_thumbs()
    assert not old.exists()
    assert not new.exists() or new.stat().st_size


def test_snapshot_only_when_changed_rotates_and_restores(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    v = add_sdxl(m, "Aqua")
    name = m.backups.take()
    assert name and m.backups.take() == "" and not m.backups.due()
    with zipfile.ZipFile(m.backups.folder / name) as z:
        assert {"engine.sqlite", "settings.json"} <= set(z.namelist())
    m.characters.delete([v.id], "user")
    m.update_settings({"backup_count": 2})
    m.backups.request_restore(name)
    m.close()
    again = make_engine(tmp_path / "root", fake.url)
    assert again.characters.version(v.id)[1].full_name == "Aqua"
    for n in range(4):
        add_sdxl(again, f"K{n}")
        again.backups.take()
    assert len(again.backups.list()) <= 20 and not (again.root / "backups" / "restore.json").exists()
    again.close()


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def test_git_backup_sends_only_data_to_a_local_bare_repo(tmp_path, quiet):
    with pytest.raises(AppError):
        quiet.backups.push()                      # off until an address is entered
    remote = tmp_path / "remote.git"
    remote.mkdir()
    git("init", "-q", "--bare", "-b", "main", cwd=remote)
    add_sdxl(quiet, "Aqua")
    quiet.settings.update({"backup_git_url": str(remote)})
    assert quiet.backups.push() == "Pushed." and quiet.backups.push() == "No changes; the repository is up to date."
    files = git("ls-tree", "-r", "--name-only", "data", cwd=remote).split("\n")
    assert any(f.startswith("data/characters/") for f in files) and any(f.startswith("history/") for f in files)
    assert not any(f.endswith((".sqlite", ".png", ".safetensors", ".py")) for f in files)
    # A new installation is added to a repository with data without overwriting its history.
    import shutil

    shutil.rmtree(quiet.backups.folder / "git", ignore_errors=False, onexc=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    add_sdxl(quiet, "Alice")
    quiet.backups.push()
    assert len(git("log", "--oneline", "data", cwd=remote).strip().split("\n")) == 2
    quiet.settings.update({"backup_git_url": str(tmp_path / "none.git")})
    with pytest.raises(AppError) as error:
        quiet.backups.push()
    assert "none.git" not in str(error.value) and quiet.backups.describe().git_message
    assert json.dumps(quiet.settings.current.model_dump()) and models


def test_git_backup_restores_on_a_new_computer(tmp_path, fake):
    remote = tmp_path / "remote.git"
    remote.mkdir()
    git("init", "-q", "--bare", "-b", "main", cwd=remote)
    old = make_engine(tmp_path / "old", fake.url)
    v = add_sdxl(old, "Aqua")
    extra = add_sdxl(old, "Deleted")
    old.characters.delete([extra.id], "user")
    old.db.set_meta("trial", "line\u2028end")
    old.knowledge.folder.mkdir(exist_ok=True)
    (old.knowledge.folder / "custom.md").write_text("# custom: note\n", encoding="utf-8")
    info = old.releases.folder / "series-aqua" / "info.json"
    info.parent.mkdir(parents=True)
    info.write_text('{"name": "series-aqua"}', encoding="utf-8")
    old.settings.update({"backup_git_url": str(remote)})
    old.backups.push()
    history = [(h["id"], h["summary"]) for h in old.characters.history()]
    documents = old.characters.all()
    old.close()

    new = make_engine(tmp_path / "new", fake.url)
    new.settings.update({"backup_git_url": str(remote)})
    with pytest.raises(AppError) as error:
        new.backups.push()                                      # an empty installation cannot overwrite a backup with data
    assert "nothing was overwritten" in str(error.value)
    new.backups.request_restore(new.backups.download(str(remote)))
    new.close()
    again = make_engine(tmp_path / "new", fake.url)
    assert again.characters.all() == documents and again.characters.version(v.id)[1].full_name == "Aqua"
    assert [(h["id"], h["summary"]) for h in again.characters.history()] == history
    again.characters.undo(history[0][0])                       # the content of the history is intact too
    assert again.characters.version(extra.id)[1].full_name == "Deleted"
    assert again.db.meta("trial") == "line\u2028end" and (again.root / "notes" / "custom.md").is_file()
    assert (again.root / "Releases" / "series-aqua" / "info.json").is_file()
    assert again.backups.push() == "Pushed." and len(git("log", "--oneline", "data", cwd=remote).strip().split("\n")) == 2
    again.close()


def test_download_refuses_a_repository_without_data(tmp_path, quiet):
    remote = tmp_path / "empty.git"
    remote.mkdir()
    git("init", "-q", "--bare", "-b", "main", cwd=remote)
    with pytest.raises(AppError):
        quiet.backups.download(str(remote))
    assert not quiet.backups.list()
