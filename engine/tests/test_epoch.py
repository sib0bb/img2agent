"""Epoch test: discovery, setup, column/row rules, blind comparison, scores, final round, release."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import add_anima, add_sdxl, anima_lora, finish
from PIL import Image
from fake_comfy import SDXL_KEYS

from img2agent import AppError, fileio, i18n, models

Setup, Generate = models.EpochSetup, models.GenerateGrid
TAGS = json.dumps({"5_x": {"k1z": 31, "1girl": 31, "smile": 12, "cat ears": 2}})


def train(m, fake, name: str, epochs, trigger="k1z", keys=None, folder="Training"):
    for epoch in epochs:
        anima_lora(m, fake, f"{folder}\\{name}-{epoch:02d}.safetensors", keys, ss_output_name=name, ss_epoch=str(epoch),
                   ss_num_epochs="20", ss_steps=str(epoch * 100), ss_network_dim="32", ss_network_alpha="16", ss_learning_rate="1e-4",
                   ss_dataset_dirs=json.dumps({"5_x": {"img_count": 31}}), ss_tag_frequency=TAGS.replace("k1z", trigger),
                   ss_sd_model_name="anima_baseV10.safetensors")


@pytest.fixture
def lab(m, fake, tmp_path):
    """An engine with a training of two epochs, its dataset and two test prompts."""
    data = tmp_path / "dataset" / "girl film" / "final"
    data.mkdir(parents=True)
    for n in (1, 2, 10):
        Image.new("RGB", (900, 1300)).save(data / f"frame {n}.png")
        (data / f"frame {n}.txt").write_text(f"k1z, 1girl, scene {n}", encoding="utf-8")
    m.settings.update({"training_folder": "Training", "dataset_folder": str(tmp_path / "dataset")})
    m.test_prompts.save([models.TestPrompt(name="Portrait", prompt="portrait", seed=1), models.TestPrompt(name="W", prompt="w", family="sdxl")])
    train(m, fake, "girl_film", (8, 10))
    return m


def setup(m, pid="girl-film", **kw):
    m.epochs.update(pid, Setup(**kw))


def produce(m, pid="girl-film", hold=False):
    return finish(m, m.queue.add(m.epochs.produce(pid, Generate()), hold=hold))


def test_trainings_are_discovered_from_headers(lab, fake):
    found = lab.epochs.trainings()
    t = found.trainings[0]
    assert found.folder_exists and (t.id, t.name, t.trigger, t.family, t.new, t.project_exists) == ("girl-film", "girl film", "k1z", "anima", 2, False)
    assert [e.epoch for e in t.epochs] == [8, 10] and (t.info.dim, t.info.alpha, t.info.image) == (32, "16", 31)
    p = lab.epochs.view("girl-film")
    assert (p.dataset, len(p.dataset_frames), p.dataset_frames[1].name) == ("girl film/final", 3, "frame 2.png")
    assert p.test_prompts == [1] and "k1z" in p.base and p.dataset_frames[0].size == [832, 1280]
    lab.epochs.seen("girl-film")
    train(lab, fake, "girl_film", (12,))
    assert [e.epoch for e in lab.epochs.trainings().trainings[0].epochs if e.new] == [12]


def test_rows_share_everything_but_the_epoch(lab, fake):
    setup(lab, frames=["frame 1.png"], prompts=[models.OwnPrompt(prompt="in space")], seed_count=2, strengths=[1, 0.8])
    view = lab.epochs.view("girl-film").grid
    assert [r.set for r in view.rows] == ["fidelity"] * 2 + ["flexibility"] * 4 + ["overfit"] * 2
    assert len(view.columns) == 4 and (view.rows[0].width, view.rows[0].height) == (832, 1280)
    produce(lab)
    by_row = {}
    for w in fake.submitted:
        lora = next(k for k, n in w.items() if n["class_type"] == "LoraLoader")
        bare = {k: {**n["inputs"], "filename_prefix": ""} for k, n in w.items() if k != lora}
        by_row.setdefault((w["8"]["inputs"]["seed"], w["5"]["inputs"]["text"]), set()).add(json.dumps(bare, sort_keys=True))
    assert len(by_row) == 8 and all(len(v) == 1 for v in by_row.values())
    done = lab.epochs.view("girl-film")
    assert done.grid.counts.ready == 32 and done.same_setup and done.step == 2
    assert all(len(json.loads(r["lora_hash"])) == 1 for r in lab.db.all("SELECT lora_hash FROM cells"))
    assert "girl film e8 s0.8_" in "".join(p.name for p in fake.output_dir.iterdir())


def test_setup_is_remembered_and_changes_make_cells_stale(lab):
    setup(lab, overfit=False)
    produce(lab)
    setup(lab, base="score_7, k1z, solo, hat")
    p = lab.epochs.view("girl-film")
    assert not p.same_setup and p.grid.counts.old == 2 and p.grid.cells[0].reasons == ["Different prompt"]
    setup(lab, quality="quality")            # quality is a separate row: the draft images are not lost
    p = lab.epochs.view("girl-film")
    assert p.grid.counts.missing == 2 and len(p.grid.rows) == 1
    setup(lab, quality="draft")
    assert lab.epochs.view("girl-film").grid.counts.old == 2
    setup(lab, trigger="new_trigger")
    assert lab.epochs.load("girl-film")["base"] == "score_7, new_trigger, solo, hat"


def test_invalid_setup_writes_nothing(lab):
    before = lab.epochs.load("girl-film")
    for bad in ({"strengths": [3]}, {"dataset": "../outside"}, {"size": [100, 100]}, {"extras": [models.SecondTraining(id="none")]}):
        with pytest.raises(AppError):
            setup(lab, seed_count=4, **bad)
    assert lab.epochs.load("girl-film") == before


def test_second_training_uses_its_own_trigger(lab, fake):
    train(lab, fake, "girl_film_2", (5, 6), trigger="gIrl2")
    p = lab.epochs.view("girl-film")
    assert p.sibling_trainings[0].id == "girl-film-2"
    setup(lab, extras=[models.SecondTraining(id="girl-film-2")], frames=["frame 1.png"], flexibility=False, overfit=False)
    produce(lab)
    texts = {w["5"]["inputs"]["text"] for w in fake.submitted}
    assert len(texts) == 2
    other = next(t for t in texts if "girl2" in t)
    assert "k1z" not in other and "scene 1" in other
    train(lab, fake, "sdxl_training", (1,), keys=SDXL_KEYS)
    with pytest.raises(AppError):
        setup(lab, extras=[models.SecondTraining(id="sdxl-training")])


def test_reference_columns(lab, fake):
    old, sdxl = add_anima(lab, "Old (Anima)"), add_sdxl(lab, "W")
    anima_lora(lab, fake, "Other\\downloaded.safetensors")
    train(lab, fake, "girl_film_old", (3,))
    key = lab.epochs.view("girl-film-old").grid.columns[0].key
    lab.epochs.set_winner("girl-film-old", models.SelectWinner(key=key, strength=0.9))
    lab.releases.publish(models.ReleaseRequest(project="girl-film-old", name="Girl_v0", approved=True))
    lab.db.run("DELETE FROM epoch_projects")           # the winner comes from the releases even if the test is cleared
    assert [(w.id, w.detail) for w in lab.epochs.view("girl-film").previous_winners] == [("Girl_v0", "girl film old, epoch 3")]
    lab.characters.version(old.id)
    from img2agent import adding
    adding.edit(lab, old.id, models.VariantChanges(steps=44, cfg=9), "user")
    refs = [models.Reference(kind="variant", value=old.id), models.Reference(kind="lora", value="Other\\downloaded.safetensors"),
            models.Reference(kind="winner", value="Girl_v0")]
    setup(lab, references=refs, overfit=False, quality="quality")
    cols = lab.epochs.view("girl-film").grid.columns
    assert [c.reference for c in cols] == [False, False, True, True, True] and not any(c.error for c in cols)
    assert cols[-1].loras[-1].strength == 0.9 and cols[-1].detail == "Previous winner"
    produce(lab)
    assert {(w["8"]["inputs"]["steps"], w["8"]["inputs"]["cfg"]) for w in fake.submitted} == {(30, 1.5)}      # references use the test's settings too
    assert lab.epochs.view("girl-film").grid.diffs == []
    assert not any(p.name.startswith("Old (Anima)") for p in fake.output_dir.iterdir())
    lab.library.path("Training\\girl_film_old-03.safetensors").unlink()
    assert "not in the LoRA folder" in lab.epochs.view("girl-film").grid.columns[-1].error
    with pytest.raises(AppError):
        setup(lab, references=[models.Reference(kind="variant", value=sdxl.id)])


def play(m, session, pick):
    """pick(column keys) -> chosen index; it reads the database, because the visible session does not tell."""
    while (view := m.blind.view(session)).next is not None:
        row = m.blind._load(session)["rows"][view.next]
        m.blind.choose(session, models.BlindSelection(no=view.next, selection=pick([o["column"] for o in row["options"]], view.next)))
    return view


def test_blind_comparison_scores_total_and_per_set(lab):
    setup(lab, frames=["frame 1.png", "frame 2.png"], seed_count=1)
    produce(lab)
    view = lab.blind.start("girl-film", models.StartBlind())
    raw = view.model_dump_json()
    assert len(view.rows) == 4 and "safetensors" not in raw and " e8" not in raw and view.result is None
    assert lab.epochs.view("girl-film").blind == view.id
    best = next(c.key for c in lab.epochs.view("girl-film").grid.columns if c.epoch == 10)
    end = play(lab, view.id, lambda keys, n: -1 if n == 3 else keys.index(best))
    top = end.result.columns[0]
    assert (top.key, top.total.score, top.total.shows) == (best, 3.5, 4)
    assert (top.fidelity.score, top.flexibility.score, top.overfit.score) == (2, 1, 0.5)
    assert lab.epochs.view("girl-film").scores.row == 4


def test_blind_leaves_out_eliminated_and_dirty_cells_and_drops_changed_votes(lab, fake):
    train(lab, fake, "girl_film", (12,))
    setup(lab, epochs=[f"girl-film|{e}" for e in (8, 10, 12)], flexibility=True, overfit=True)
    produce(lab)
    cols = [c.key for c in lab.epochs.view("girl-film").grid.columns]
    lab.tables.mark("e:girl-film", cols[0], models.ColumnMark(status="eliminated"))
    lab.db.run("UPDATE cells SET lora_status='problem' WHERE column=? AND row LIKE '%|portrait'", cols[1])
    view = lab.blind.start("girl-film", models.StartBlind())
    assert [r.set for r in view.rows] == ["overfit"] and view.rows[0].options == 2 and view.left_out == 1
    play(lab, view.id, lambda keys, n: 0)
    lab.db.run("UPDATE cells SET time=time+1 WHERE column=?", cols[2])        # generated again since
    scores = lab.epochs.view("girl-film").scores
    assert (scores.row, scores.invalid) == (0, 1)


def test_eliminated_columns_are_not_produced(lab, fake):
    setup(lab, overfit=False)
    key = lab.epochs.view("girl-film").grid.columns[0].key
    lab.tables.mark("e:girl-film", key, models.ColumnMark(status="eliminated"))
    assert lab.epochs.view("girl-film").grid.counts.total == 1
    produce(lab)
    assert len(fake.submitted) == 1
    lab.tables.mark("e:girl-film", key, models.ColumnMark(status="candidate"))
    assert lab.epochs.view("girl-film").grid.counts.missing == 1


def test_final_round_adds_new_seeds_for_finalists_only(lab):
    setup(lab, overfit=False)
    produce(lab)
    key = lab.epochs.view("girl-film").grid.columns[1].key
    lab.tables.mark("e:girl-film", key, models.ColumnMark(status="finalist"))
    setup(lab, final=True, final_seed=2)
    view = lab.epochs.view("girl-film").grid
    assert [c.key for c in view.columns] == [key] and len(view.rows) == 3 and view.counts.missing == 2


def test_epoch_files_that_disappear_keep_their_images(lab):
    setup(lab, overfit=False)
    produce(lab)
    lab.library.path("Training\\girl_film-08.safetensors").unlink()
    p = lab.epochs.view("girl-film")
    assert [e.gone for e in p.epoch_list] == [False, True] and p.grid.columns[0].error and len(p.grid.cells) == 2


def test_publish_copies_verifies_and_writes_info_without_test_material(lab, tmp_path):
    setup(lab, prompts=[models.OwnPrompt(prompt="secret test prompt")])
    produce(lab)
    first, second = (c.key for c in lab.epochs.view("girl-film").grid.columns)
    with pytest.raises(AppError):
        lab.releases.publish(models.ReleaseRequest(project="girl-film", name="Girl_v1"))
    lab.tables.mark("e:girl-film", first, models.ColumnMark(**{"status": "eliminated", "note": "the face drifts"}))
    lab.epochs.set_winner("girl-film", models.SelectWinner(key=second, strength=0.9))
    out = lab.releases.publish(models.ReleaseRequest(project="girl-film", name="Girl_v1"))
    source = lab.library.path("Training\\girl_film-10.safetensors")
    info = fileio.read_json(Path(out.folder) / "info.json")
    assert Path(out.file).read_bytes() == source.read_bytes() and info["sha256"] == fileio.sha256(source)
    assert (info["trigger"], info["suggested_strength"], info["training"]["epoch"], info["training"]["dim"]) == ("k1z", 0.9, 10, 32)
    assert info["eliminated_columns"][0]["note"] == "the face drifts" and info["eliminated_columns"][0]["epoch"] == 8
    text = json.dumps(info, ensure_ascii=False)
    assert "secret test prompt" not in text and ".png" not in text
    # The same name with another winner: never overwritten silently; with permission the old one stays next to it.
    lab.epochs.set_winner("girl-film", models.SelectWinner(key=first))
    with pytest.raises(AppError) as error:
        lab.releases.publish(models.ReleaseRequest(project="girl-film", name="Girl_v1"))
    assert error.value.code == "exists" and "Girl_v1 2" in error.value.hint
    lab.releases.publish(models.ReleaseRequest(project="girl-film", name="Girl_v1", overwrite=True))
    assert len(list(Path(out.folder).glob("*.old"))) == 1


def test_showcase_images_are_added_with_prompt_and_seed(lab, fake):
    from conftest import request

    from img2agent import planner

    setup(lab, flexibility=False)
    produce(lab)
    lab.epochs.set_winner("girl-film", models.SelectWinner(key=lab.epochs.view("girl-film").grid.columns[0].key))
    lab.releases.publish(models.ReleaseRequest(project="girl-film", name="Girl"))
    add_anima(lab, "Showcase (Anima)")
    job = finish(lab, lab.queue.add(planner.build(lab, request(["Showcase (Anima)"], prompt="beach", seed=42))))
    for _ in range(2):          # adding it twice does not duplicate it
        out = lab.releases.add_showcase("Girl", [job.items[0].image])
    shown = out.info["showcase"]
    assert len(shown) == 1 and shown[0]["seed"] == 42 and shown[0]["prompt"].endswith("beach")
    assert (Path(out.folder) / shown[0]["file"]).is_file()


# --- Identity: folder, moving, changed file -----------------------------------------------------------------------

def move_folder(m, fake, old: str, new: str) -> None:
    root = Path(m.lora_dir())
    (root / old).rename(root / new)
    fake.loras[:] = [n.replace(old + "\\", new + "\\") for n in fake.loras]
    m.settings.update({"training_folder": new})


def test_renaming_the_training_folder_keeps_everything(lab, fake):
    setup(lab, frames=["frame 1.png"])
    produce(lab)
    key = lab.epochs.view("girl-film").grid.columns[1].key
    lab.tables.mark("e:girl-film", key, models.ColumnMark(**{"status": "finalist", "note": "clean"}))
    lab.epochs.set_winner("girl-film", models.SelectWinner(key=key))
    session = lab.blind.start("girl-film", models.StartBlind())
    play(lab, session.id, lambda keys, n: keys.index(key))
    reads = []
    original = fileio.sha256
    fileio.sha256 = lambda p: reads.append(p) or original(p)
    try:
        move_folder(lab, fake, "Training", "New name")
        p = lab.epochs.view("girl-film")
    finally:
        fileio.sha256 = original
    assert reads == []                                  # a moved file is not read again
    assert (p.grid.counts.ready, p.grid.counts.missing, p.grid.counts.old) == (6, 0, 0) and p.winner == key
    assert (p.grid.columns[1].status, p.grid.columns[1].note_, p.scores.row, p.scores.invalid) == ("finalist", "clean", 3, 0)
    assert not any(e.new or e.gone for e in p.epoch_list)
    lab.releases.publish(models.ReleaseRequest(project="girl-film", name="Girl"))
    setup(lab, seed_count=2)
    produce(lab)                                        # the missing ones are generated from the new path
    assert lab.epochs.view("girl-film").grid.counts.ready == 12


def test_replaced_file_makes_cells_votes_and_winner_stale(lab, fake):
    produce(lab)
    first = lab.epochs.view("girl-film").grid.columns[0].key
    play(lab, lab.blind.start("girl-film", models.StartBlind()).id, lambda keys, n: 0)
    lab.epochs.set_winner("girl-film", models.SelectWinner(key=first))
    path = lab.library.path("Training\\girl_film-08.safetensors")
    path.write_bytes(path.read_bytes() + b"xx")
    p = lab.epochs.view("girl-film")
    assert p.grid.counts.old == 2 and p.grid.cells[0].reasons == ["The LoRA file changed: girl_film-08"]
    assert (p.scores.row, p.scores.invalid) == (0, 2)
    with pytest.raises(AppError) as error:
        lab.releases.publish(models.ReleaseRequest(project="girl-film", name="Girl"))
    assert error.value.code == "changed"
    with pytest.raises(AppError):
        lab.blind.start("girl-film", models.StartBlind())
    produce(lab)
    assert lab.epochs.view("girl-film").grid.counts.ready == 4


def test_same_epoch_twice_is_one_if_identical_and_two_if_not(lab, fake):
    produce(lab)
    path = lab.library.path("Training\\girl_film-10.safetensors")
    (path.parent / "Alt").mkdir()
    twin = path.parent / "Alt" / path.name
    twin.write_bytes(path.read_bytes())
    assert len(lab.epochs.view("girl-film").epoch_list) == 2
    twin.write_bytes(path.read_bytes() + b"yy")                    # "Alt" comes first in the list; the plain key stays with the tested file
    p = lab.epochs.view("girl-film")
    keys = [e.key for e in p.epoch_list]
    assert len(keys) == 3 and "girl-film|10" in keys and any("~" in k for k in keys) and p.grid.counts.ready == 4


def test_publish_prefers_a_copy_outside_the_training_folder_for_the_character(lab, fake):
    produce(lab)
    key = lab.epochs.view("girl-film").grid.columns[1].key
    source = lab.library.path("Training\\girl_film-10.safetensors")
    apply = lambda: lab.tables.apply("e:girl-film", models.ApplyColumn(key=key, name="Girl", strength=0.9), "user")      # noqa: E731
    lora = lambda done: lab.characters.version(done["variant_id"])[1].params["loras"][0]                             # noqa: E731
    done = apply()
    assert lora(done) == {"name": "Training\\girl_film-10.safetensors", "strength": 0.9}
    assert lab.epochs.view("girl-film").character == done["character_id"]
    lab.characters.delete([done["variant_id"]], "user")
    (source.parent.parent / "Anima").mkdir(exist_ok=True)
    (source.parent.parent / "Anima" / "girl_v1.safetensors").write_bytes(source.read_bytes())
    assert lora(apply())["name"] == "Anima\\girl_v1.safetensors"


# --- Retention ------------------------------------------------------------------------------------------------------

def test_only_the_current_and_previous_tests_are_kept(lab, fake):
    for name in ("second", "third", "fourth"):
        train(lab, fake, name, (1, 2))
    lab.epochs.view("fourth")                                    # only looked at: its setup stays as long as its files exist
    produce(lab)
    play(lab, lab.blind.start("girl-film", models.StartBlind()).id, lambda keys, n: 0)
    images = len(list(fake.output_dir.iterdir()))
    produce(lab, "second")
    train(lab, fake, "girl_film", (12,))
    setup(lab, epochs=["girl-film|10", "girl-film|12"])
    produce(lab)                                                   # a new epoch: the same test
    assert {r["id"] for r in lab.db.all("SELECT id FROM epoch_projects")} == {"girl-film", "second", "fourth"}
    produce(lab, "third")
    assert {r["id"] for r in lab.db.all("SELECT id FROM epoch_projects")} == {"girl-film", "third", "fourth"}
    for table, column in (("cells", "grid"), ("jobs", "grid")):
        assert not lab.db.value(f"SELECT COUNT(*) FROM {table} WHERE {column}='e:second'")
    assert not any(e.new for t in lab.epochs.trainings().trainings if t.id == "second" for e in t.epochs)
    produce(lab, "second")
    assert not lab.db.value("SELECT COUNT(*) FROM blind_sessions") and not lab.db.meta("mark:e:girl-film")
    assert len(list(fake.output_dir.iterdir())) > images and lab.library.path("Training\\girl_film-10.safetensors")


def test_a_queued_test_is_never_cleaned(lab, fake):
    for name in ("second", "third"):
        train(lab, fake, name, (1, 2))
    fake.hold.clear()
    jobs = [lab.queue.add(lab.epochs.produce(p, Generate())) for p in ("girl-film", "second", "third")]
    assert lab.db.value("SELECT COUNT(*) FROM epoch_projects") == 3
    fake.hold.set()
    for job in jobs:
        finish(lab, job)
    assert lab.epochs.view("girl-film").grid.counts.ready == 4


def test_a_test_survives_a_restart_in_the_middle(lab, fake, tmp_path):
    from conftest import make_engine

    fake.hold.clear()
    job = lab.queue.add(lab.epochs.produce("girl-film", Generate()), hold=True)
    from conftest import wait
    wait(lambda: lab.queue.running == job)
    lab.queue.close()
    fake.hold.set()
    again = make_engine(lab.root, fake.url)
    again.start()
    try:
        view = again.epochs.view("girl-film")
        sent = len(fake.submitted)
        assert view.step == 2 and view.grid.jobs == [job] and again.queue.row(job)["status"] == "paused"
        again.queue.resume(job)
        finish(again, job)
        table = again.epochs.view("girl-film").grid
        # It was not seen whether the LoRA of the image running at the close had loaded: only that one was made again.
        assert table.counts.ready == 4 and {c.lora for c in table.cells} == {"verified"}
        assert sent == 1 and len(fake.submitted) == 5 and fake.submitted[0] == fake.submitted[1]
    finally:
        again.close()


def test_an_image_that_still_cannot_be_verified_after_a_restart_says_so(lab, fake):
    from conftest import make_engine, wait

    fake.hold.clear()
    fake.logs_broken = True
    job = lab.queue.add(lab.epochs.produce("girl-film", Generate()))
    wait(lambda: lab.db.value("SELECT comfy_id FROM job_items WHERE job_id=? AND comfy_id<>''", job))
    lab.queue.close()
    fake.hold.set()
    again = make_engine(lab.root, fake.url)
    again.start()
    try:
        again.queue.resume(job)
        assert finish(again, job).status == "finished" and len(fake.submitted) == 5       # tried once, no loop
        assert {c.lora for c in again.epochs.view("girl-film").grid.cells} == {"unverified"}
    finally:
        again.close()


def test_an_llm_job_waits_for_a_locked_test_and_starts_by_itself(lab, fake):
    from conftest import request, wait
    from img2agent import planner

    add_anima(lab, "Alice (Anima)")
    fake.hold.clear()
    test = lab.queue.add(lab.epochs.produce("girl-film", Generate()), hold=True)
    wait(lambda: lab.queue.running == test)
    other = lab.queue.add(planner.build(lab, request(["Alice (Anima)"])), "llm:Claude")
    assert lab.queue.state().queued[0].held and lab.queue.state().locked
    fake.hold.set()
    assert finish(lab, other).status == "finished"
    assert lab.queue.row(other)["started"] >= lab.queue.row(test)["finished"]


def test_dataset_is_found_in_an_inner_folder_named_after_the_training(lab):
    root = Path(lab.settings.current.dataset_folder)
    for folder, count in (("girl/girl final", 3), ("girl/training_girl_r/final_dataset", 1), ("girl/training_girl_r/raw", 2), ("girl/training_girl_s2_r/final_dataset", 2)):
        (root / folder).mkdir(parents=True)
        for n in range(count):
            Image.new("RGB", (64, 64)).save(root / folder / f"{n}.png")
            (root / folder / f"{n}.txt").write_text("k1z", encoding="utf-8")
    assert lab.epochs.find_dataset("girl_r") == "girl/training_girl_r/final_dataset"
    assert lab.epochs.find_dataset("girl") == "girl/girl final"
    assert lab.epochs.find_dataset("girl film") == "girl film/final" and lab.epochs.find_dataset("other") == ""


# --- An honest decision and release ------------------------------------------------------------------------------------------

E = "e:girl-film|{}|{}".format


def vote(m, epoch: int, strength: str = "1") -> None:
    play(m, m.blind.start("girl-film", models.StartBlind()).id, lambda keys, _n: keys.index(E(epoch, strength)))


def win(m, epoch: int, strength: str = "1") -> models.EpochProject:
    m.epochs.set_winner("girl-film", models.SelectWinner(key=E(epoch, strength)))
    return m.epochs.view("girl-film")


def publish(m, name: str = "girl_v1", **kw):
    return m.releases.publish(models.ReleaseRequest(project="girl-film", name=name, **kw))


def test_votes_of_an_old_setup_are_shown_as_old_and_never_mixed(lab):
    produce(lab)
    vote(lab, 10)
    view = win(lab, 10)
    assert not view.scores.old_setup and not view.release_warnings and not view.release_block
    setup(lab, base="score_7, k1z, solo, completely different")
    view = lab.epochs.view("girl-film")
    assert view.scores.old_setup and view.scores.row and any("old setup" in w for w in view.release_warnings)
    produce(lab)
    vote(lab, 8)
    scores = lab.epochs.view("girl-film").scores
    assert not scores.old_setup and scores.columns[0].key == E(8, "1")
    # Draft and quality count separately; going back brings the draft's votes back.
    setup(lab, quality="quality")
    produce(lab)
    vote(lab, 10)
    scores = lab.epochs.view("girl-film").scores
    assert (scores.columns[0].key, scores.columns[0].total.shows) == (E(10, "1"), scores.row)
    setup(lab, quality="draft")
    assert lab.epochs.view("girl-film").scores.columns[0].key == E(8, "1")
    # The strength changed: votes with the old strength do not belong to the current setup.
    setup(lab, strengths=[0.8])
    assert lab.epochs.view("girl-film").scores.old_setup


def test_deselected_epoch_and_final_round_do_not_make_votes_old(lab):
    produce(lab)
    vote(lab, 10)
    setup(lab, epochs=["girl-film|10"])
    assert not lab.epochs.view("girl-film").scores.old_setup
    setup(lab, epochs=["girl-film|8", "girl-film|10"])
    for n in (8, 10):
        lab.tables.mark("e:girl-film", E(n, "1"), models.ColumnMark(status="finalist"))
    setup(lab, final=True, final_seed=1)
    produce(lab)
    vote(lab, 10)
    during = lab.epochs.view("girl-film").scores.row
    setup(lab, final=False)
    after = lab.epochs.view("girl-film").scores
    assert not after.old_setup and after.row == during


def test_publishing_asks_only_when_something_is_wrong(lab, fake):
    win(lab, 10)
    with pytest.raises(AppError) as error:
        publish(lab)
    assert error.value.code == "release_warning" and "never generated" in str(error.value)
    produce(lab)
    assert publish(lab).info["warnings"] == []                    # a clean test: no question
    setup(lab, base="score_7, k1z, solo, completely different")
    with pytest.raises(AppError) as error:
        publish(lab, "girl_v2")
    assert "different settings" in str(error.value)
    out = publish(lab, "girl_v2", approved=True)
    assert "different settings" in out.info["warnings"][0]
    i18n.set_request("ja")                                           # info.json keeps English, so a new language does not ask again
    publish(lab, "girl_v2")                                          # the same warning is not asked twice
    i18n.set_request(None)
    fake.lora_warnings["Training\\girl_film-10.safetensors"] = 30
    lab.lora_check._evidence.clear()
    lab.lora_check._clean = False
    produce(lab)
    assert lab.epochs.view("girl-film").release_block
    with pytest.raises(AppError) as error:
        publish(lab, "girl_v3", approved=True)
    assert error.value.code == "lora_not_loaded"


def test_read_only_release_folder_says_so(lab, monkeypatch):
    from img2agent import release

    produce(lab)
    win(lab, 10)
    monkeypatch.setattr(release, "copy_verified", lambda *_a: (_ for _ in ()).throw(PermissionError(13, "read-only")))
    with pytest.raises(AppError) as error:
        publish(lab)
    assert error.value.code == "release_write_failed" and "read-only" in error.value.hint


def test_publish_places_the_named_copy_where_the_character_uses_it(lab, fake):
    produce(lab)
    win(lab, 10)
    old = "Training\\girl_film-10.safetensors"
    added = lab.tables.apply("e:girl-film", models.ApplyColumn(key=E(10, "1"), name="Girl"), "user")
    lora = lambda: lab.characters.version(added["variant_id"])[1].params["loras"][0]["name"]      # noqa: E731
    assert lora() == old
    out = publish(lab, "series-girl-s1-anima", folder="New Series")
    new, root = "New Series\\series-girl-s1-anima.safetensors", Path(lab.library.root())
    assert (root / new.replace("\\", "/")).read_bytes() == lab.library.path(old).read_bytes()     # the original is in place
    assert (lora(), out.updated, out.info["lora"]) == (new, "Girl", new) and lab.epochs.view("girl-film").release_lora == new
    assert publish(lab, "series-girl-s1-anima", folder="New Series").updated == ""
    lab.characters.delete([added["variant_id"]], "user")
    added = lab.tables.apply("e:girl-film", models.ApplyColumn(key=E(10, "1"), name="Girl"), "user")
    assert lora() == new


def test_publish_never_overwrites_a_foreign_lora(lab, fake):
    produce(lab)
    win(lab, 10)
    anima_lora(lab, fake, "Series\\series-girl-anima.safetensors")
    foreign = lab.library.path("Series\\series-girl-anima.safetensors")
    before = foreign.read_bytes()
    with pytest.raises(AppError) as error:
        publish(lab, "series-girl-anima", folder="Series", overwrite=True)
    assert error.value.code == "lora_exists" and "series-girl-anima-v2" in error.value.hint
    assert foreign.read_bytes() == before and not lab.releases.names()                          # nothing half done is left
    for bad in ("Training", "training/alt", "..", "C:\\x"):
        with pytest.raises(AppError):
            publish(lab, "series-girl-anima-v2", folder=bad)
    publish(lab, "series-girl-anima-v2", folder="Series")
    win(lab, 8)                                                                                 # our own copy: replaced after asking
    with pytest.raises(AppError) as error:
        publish(lab, "series-girl-anima-v2", folder="Series")
    assert error.value.code == "exists"
    publish(lab, "series-girl-anima-v2", folder="Series", overwrite=True)
    assert lab.library.hash_of("Series\\series-girl-anima-v2.safetensors") == lab.library.hash_of("Training\\girl_film-08.safetensors")
    assert len(list(foreign.parent.glob("*.old"))) == 1


def test_suggested_name_follows_the_last_release(lab, fake):
    assert lab.epochs.view("girl-film").suggested_name == ""
    produce(lab)
    win(lab, 10)
    publish(lab, "series-girl-trailer-anima-maker")
    train(lab, fake, "mira_s2_r", (3,), trigger="m1ra")
    train(lab, fake, "girl_new", (3,), trigger="k1z2")
    assert lab.epochs.view("mira-s2-r").suggested_name == "series-mira-trailer-anima-maker"
    assert lab.epochs.view("girl-new").suggested_name == "series-girl-trailer-anima-maker-v2"
    assert lab.epochs.view("girl-film").suggested_name == "series-girl-trailer-anima-maker"
