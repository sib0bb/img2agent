"""Characters: saving, history, undo, crash safety, merging, bulk edits, repairing, adding."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import add_anima, add_sdxl, anima_lora, make_engine
from fake_comfy import LORAS, png_bytes, sample_workflow, without_prefix

from img2agent import AppError, adding, characters, fileio, models
from img2agent import workflow as wf

Edit, Overrides = models.VariantChanges, models.Overrides


def edit(m, version, **kw):
    return adding.edit(m, version.id, Edit(**kw), "user")


def test_edit_is_saved_at_once_and_undone(quiet):
    v = add_sdxl(quiet)
    edit(quiet, v, cfg=4.5, lora_strength={"character": 0.6}, negative="ugly")
    path = quiet.characters.folder / f"{quiet.characters.version(v.id)[0]['id']}.json"
    saved = json.loads(path.read_text(encoding="utf-8"))["variants"][0]["workflow"]
    assert saved["5"]["inputs"]["cfg"] == 4.5 and saved["10"]["inputs"]["strength_clip"] == 0.6
    changes = quiet.characters.history()[0]["characters"][0]["diffs"]
    assert {c["field"] for c in changes} == {"CFG", "LoRAs", "Negative prompt"}
    quiet.characters.step(False)
    assert quiet.characters.version(v.id)[1].params["cfg"] == 7.0
    quiet.characters.step(True)
    assert quiet.characters.version(v.id)[1].params["cfg"] == 4.5


def test_undo_goes_back_to_before_creation_and_new_edit_ends_redo(quiet):
    v = add_sdxl(quiet)
    edit(quiet, v, cfg=4)
    quiet.characters.step(False)
    quiet.characters.step(False)
    assert quiet.characters.all() == []
    quiet.characters.step(True)
    edit(quiet, v, cfg=3)
    with pytest.raises(AppError):
        quiet.characters.step(True)
    # The redo chain ends, but the undone state stays in the history and can be returned to.
    old = next(h for h in quiet.characters.history() if h["undone"])
    quiet.characters.restore(old["id"], "after", "user")
    assert quiet.characters.version(v.id)[1].params["cfg"] == 4


def test_slider_drag_is_one_history_entry(quiet):
    v = add_sdxl(quiet)
    for value in (0.1, 0.2, 0.3):
        edit(quiet, v, lora_strength={"1": value})
    edit(quiet, v, cfg=2)
    assert len(quiet.characters.history()) == 3          # adding, slider, cfg
    quiet.characters.step(False)
    quiet.characters.step(False)
    assert quiet.characters.version(v.id)[1].params["loras"][0]["strength"] == 0.85


def test_undo_never_overwrites_an_llm_edit(quiet):
    v = add_sdxl(quiet)
    edit(quiet, v, cfg=4)
    adding.edit(quiet, v.id, Edit(steps=30), "llm:Claude")
    with pytest.raises(AppError) as error:
        quiet.characters.step(False)
    assert error.value.code == "conflict"
    assert quiet.characters.version(v.id)[1].params["steps"] == 30


def test_interrupted_write_is_finished_on_next_start(tmp_path, fake, monkeypatch):
    m = make_engine(tmp_path / "root", fake.url)
    a, b = add_sdxl(m, "A"), add_sdxl(m, "B")
    real, calls = characters.Characters._put, []

    def crash(self, char_id, doc):
        if calls:
            raise RuntimeError("crash")
        calls.append(1)
        real(self, char_id, doc)

    monkeypatch.setattr(characters.Characters, "_put", crash)
    with pytest.raises(RuntimeError):
        adding.bulk(m, models.BulkRequest(variants=[a.id, b.id], dry_run=False, cfg=1.5), "user")
    monkeypatch.setattr(characters.Characters, "_put", real)
    m.close()
    again = make_engine(tmp_path / "root", fake.url)
    assert [again.characters.version(x.id)[1].params["cfg"] for x in (a, b)] == [1.5, 1.5]
    again.close()


def test_atomic_json_keeps_the_old_file_when_writing_fails(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    fileio.write_json(path, {"a": 1})
    monkeypatch.setattr(fileio, "replace", lambda *_: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(AppError):
        fileio.write_json(path, {"a": 2})
    assert fileio.read_json(path) == {"a": 1} and list(tmp_path.iterdir()) == [path]


def test_find_by_name_and_version_ignores_case_and_accents(quiet):
    v = add_anima(quiet, "Élise (Anima)")
    doc = quiet.characters.version(v.id)[0]
    quiet.characters.update_character(doc["id"], "user", name="Élise")
    second = adding.add_copy(quiet, models.AddVariant(source=v.id, name="Artstyle"), "user")[1]
    find = lambda q: quiet.characters.find(q)[1].id          # noqa: E731
    assert find("ELISE") == find("élise") == v.id
    assert find("Élise/Artstyle") == find("elise artstyle") == second.id
    with pytest.raises(AppError):
        find("none")


def test_chinese_and_japanese_names_are_found_and_stay_apart(quiet):
    names = ("雷电将军", "バ", "パ", "ハ")
    made = {name: add_sdxl(quiet, name).id for name in names}          # voicing marks make different letters: no clash
    find = lambda q: quiet.characters.find(q)[1].id          # noqa: E731
    assert {name: find(name) for name in names} == made and find("将军") == made["雷电将军"]
    assert find("ﾊﾞ") == made["バ"] and characters.fold("ＡＢＣ") == "abc"


def test_rename_follows_prefix_unless_customised_and_keeps_counts(quiet, fake):
    v = add_sdxl(quiet, "Aqua")
    (fake.output_dir / "Aqua_00001_.png").write_bytes(png_bytes())
    char = quiet.characters.version(v.id)[0]["id"]
    quiet.characters.update_character(char, "user", name="Azure")
    now = quiet.characters.version(v.id)[1]
    assert (now.full_name, now.prefix, now.old_prefixes) == ("Azure", "Azure", ["Aqua"])
    quiet.outputs.scan()
    assert quiet.describe_characters()[0].image_count == 1        # images saved under the old name count too
    edit(quiet, v, prefix="Custom")
    quiet.characters.update_character(char, "user", name="Blue")
    assert quiet.characters.version(v.id)[1].prefix == "Custom"
    with pytest.raises(AppError):
        edit(quiet, v, prefix="a/b")


def test_merge_and_split_never_touch_workflows(quiet):
    a, b = add_anima(quiet, "Alice (Anima)"), add_sdxl(quiet, "Alice 2")
    chars = [quiet.characters.version(x.id)[0]["id"] for x in (a, b)]
    before = {x.id: quiet.characters.version(x.id)[1] for x in (a, b)}
    quiet.characters.merge(chars[0], [chars[1]], "user")
    assert len(quiet.characters.all()) == 1
    for x in (a, b):
        now = quiet.characters.version(x.id)[1]
        assert (now.workflow, now.full_name) == (before[x.id].workflow, before[x.id].full_name)
    new = quiet.characters.split([b.id], "Alice XL", "user")
    assert quiet.characters.get(new)["variants"][0]["workflow"] == before[b.id].workflow
    quiet.characters.step(False)
    quiet.characters.step(False)
    assert len(quiet.characters.all()) == 2


def test_delete_one_version_or_all(quiet):
    v = add_sdxl(quiet, "Trial")
    other = adding.add_copy(quiet, models.AddVariant(source=v.id, changes=Overrides(cfg=2)), "user")[1]
    assert (other.name, other.full_name, other.prefix, other.params["cfg"]) == ("2", "Trial 2", "Trial 2", 2.0)
    quiet.characters.delete([v.id], "user")
    assert quiet.characters.all()[0]["default"] == other.id
    quiet.characters.delete([other.id], "user")
    assert quiet.characters.all() == []
    quiet.characters.step(False)
    assert len(quiet.characters.all()) == 1


def test_restored_name_taken_meanwhile_gets_a_suffix(quiet):
    v = add_sdxl(quiet, "Aqua")
    entry = quiet.characters.delete([v.id], "user")
    add_sdxl(quiet, "Aqua")
    quiet.characters.restore(entry, "before", "user")
    assert quiet.characters.version(v.id)[1].full_name == "Aqua (restored)"


def test_bulk_edit_previews_then_applies_as_one_step(quiet):
    a, b, c = add_sdxl(quiet, "A"), add_sdxl(quiet, "B", 2), add_anima(quiet, "C (Anima)")
    req = dict(variants=[a.id, b.id, c.id], steps=20, model="model_b", lora=models.LoraOperation(operation="strength", name="character", strength=0.5),
               base=models.TextOperation(operation="add", text="1girl, outdoors"))
    preview = adding.bulk(quiet, models.BulkRequest(**req), "user")
    assert (preview.selected, len(preview.changing), preview.applied) == (3, 3, False)
    assert quiet.characters.version(a.id)[1].params["steps"] == 25
    adding.bulk(quiet, models.BulkRequest(**req, dry_run=False), "user")
    pa, pb, pc = (quiet.characters.version(x.id)[1].params for x in (a, b, c))
    assert pa["checkpoint"] == "model_b.safetensors" and pc["checkpoint"].startswith("anima")   # not written to the other family
    assert pb["loras"][0]["strength"] == 0.8 and pb["loras"][1]["strength"] == 0.5              # the helper LoRA is not touched
    assert quiet.characters.version(a.id)[1].base_prompt.endswith("red hair, outdoors")          # an existing tag is not repeated
    quiet.characters.step(False)
    assert quiet.characters.version(b.id)[1].params["steps"] == 25


@pytest.mark.parametrize("kw", [{}, {"width": 832}, {"sampler": "absent"}, {"base": models.TextOperation(operation="change", text="x")},
                                {"base": models.TextOperation(operation="find")}])
def test_bulk_mistakes_change_nothing(quiet, kw):
    v = add_sdxl(quiet)
    with pytest.raises(AppError):
        adding.bulk(quiet, models.BulkRequest(variants=[v.id], dry_run=False, **kw), "user")
    assert len(quiet.characters.history()) == 1


def test_text_find_and_replace_cleans_commas():
    op = models.TextOperation
    assert adding.apply_text("a, b, c", op(operation="find", find="b")) == "a, c"
    assert adding.apply_text("a, b", op(operation="find", find="a")) == "b"
    assert adding.apply_text("a, b", op(operation="find", find="b", replacement="d")) == "a, d"


def test_moved_lora_is_reported_and_fixed_only_on_request(quiet, fake):
    v = add_sdxl(quiet)
    fake.loras = ["New\\character.safetensors", *LORAS[1:]]
    quiet.link.client()._options = None
    problem = quiet.describe_characters()[0].variants[0].problems[0]
    assert (problem.kind, problem.suggestion) == ("lora", "New\\character.safetensors")
    assert quiet.characters.version(v.id)[1].params["loras"][0]["name"] == LORAS[0]
    assert len(adding.repair(quiet, [], "user")["fixed"]) == 1
    assert quiet.characters.version(v.id)[1].params["loras"][0]["name"] == "New\\character.safetensors"
    fake.loras = ["A\\character.safetensors", "B\\character.safetensors"]          # two candidates: no guessing
    quiet.link.client()._options = None
    assert adding.repair(quiet, [v.id], "user")["left"]


def test_add_from_lora_uses_the_family_template_and_note(quiet, fake):
    path = anima_lora(quiet, fake, "Series\\girl.safetensors")
    path.with_suffix(".txt").write_text("https://example.com/1\nk1z, blue eyes\nmy own note", encoding="utf-8")
    dry, _ = adding.add(quiet, models.AddCharacter(name="Girl", lora="girl", dry_run=True), "user")
    assert quiet.characters.all() == [] and dry["name"] == "Girl"
    doc, v = adding.add(quiet, models.AddCharacter(name="Girl", lora="girl"), "user")
    template = quiet.templates.load("anima")
    assert (doc["name"], v.full_name, v.prefix) == ("Girl", "Girl (Anima)", "Girl (Anima)")
    assert v.base_prompt == f"{template.base_prompt} k1z, blue eyes"
    assert v.params["loras"] == [{"name": "Series\\girl.safetensors", "strength": 1.0}]
    assert quiet.characters.series()[doc["id"]] == "Series"
    assert quiet.lora_detail("girl").link == "https://example.com/1"
    sdxl = adding.add(quiet, models.AddCharacter(name="Girl", lora="other", character_id=doc["id"], variant_name="SDXL"), "user")[1]
    assert (sdxl.name, sdxl.family, sdxl.params["loras"][0]["strength"]) == ("SDXL", "sdxl", 0.85)
    assert len(quiet.characters.get(doc["id"])["variants"]) == 2


def test_wrong_family_lora_is_refused(quiet, fake):
    v = add_anima(quiet)
    with pytest.raises(AppError) as error:
        edit(quiet, v, lora_add=[models.AddLora(name="other")])
    assert error.value.code == "family"


def test_add_from_png(quiet):
    image = quiet.inputs.add(png_bytes(sample_workflow(1)), "Nice image.png")
    doc, v = adding.add_from_png(quiet, models.AddPng(image=image.name, name="Png"), "user")
    assert v.base_prompt.startswith("(masterpiece, best quality)") and v.prefix == "Png"
    assert without_prefix(v.workflow) == without_prefix(sample_workflow(1))
    with pytest.raises(AppError):
        adding.add_from_png(quiet, models.AddPng(image=quiet.inputs.add(png_bytes(), "empty.png").name, name="Empty"), "user")


def test_templates_are_independent_and_can_go_back(quiet):
    v = add_sdxl(quiet)
    quiet.templates.edit("sdxl", models.TemplateChanges(source_variant=v.id))
    assert quiet.templates.load("sdxl").params["loras"] == []
    quiet.templates.edit("sdxl", models.TemplateChanges(changes=Overrides(steps=11)))
    edit(quiet, v, steps=40)
    assert quiet.templates.load("sdxl").params["steps"] == 11
    quiet.templates.edit("sdxl", models.TemplateChanges(revert=True))
    assert quiet.templates.load("sdxl").params["steps"] == 25
    with pytest.raises(AppError):
        quiet.templates.edit("anima", models.TemplateChanges(source_variant=v.id))


def test_test_prompts_keep_order_ids_and_previous(quiet):
    T = models.TestPrompt
    first = quiet.test_prompts.save([T(prompt="b,, c", name="Two", family="sdxl"), T(prompt="a", seed=5)])
    assert [(p.id, p.prompt, p.seed) for p in first] == [(1, "b, c", 1001), (2, "a", 5)]
    quiet.test_prompts.save([first[1]])
    assert [p.id for p in quiet.test_prompts.previous()] == [1, 2]
    with pytest.raises(AppError):
        quiet.test_prompts.save([T(prompt=" , ")])


def test_settings_tolerate_garbage(tmp_path):
    from img2agent.settings import SettingsStore
    from img2agent.repair import Repair

    path = tmp_path / "a.json"
    path.write_text(json.dumps({"timeout": "abc", "comfy_address": "localhost:8188/", "old": 1}), encoding="utf-8")
    s = SettingsStore(path, Repair(tmp_path, tmp_path / "backups"))
    assert (s.current.timeout, s.current.comfy_host) == (1800, "http://localhost:8188")
    with pytest.raises(AppError):
        s.update({"output_folder": str(tmp_path / "none")})
    with pytest.raises(AppError):
        s.update({"absent": 1})
    path.write_text("{broken", encoding="utf-8")
    assert SettingsStore(path, Repair(tmp_path, tmp_path / "backups")).current.error_limit == 5


def test_lora_folder_paths_cannot_escape(quiet):
    for name in ("..\\hidden.safetensors", "C:\\x.safetensors"):
        with pytest.raises(AppError):
            quiet.library.path(name)
    assert Path(quiet.lora_dir()).is_dir() and wf
