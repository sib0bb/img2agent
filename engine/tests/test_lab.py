"""Grids, clean cells and the LoRA check."""

from __future__ import annotations

import pytest
from conftest import add_anima, add_sdxl, anima_lora, finish
from PIL import Image
from fake_comfy import ANIMA_KEYS, LORAS, UNETS, SDXL_KEYS, write_lora

from img2agent import AppError, adding, models

Column, Row, Overrides = models.Column, models.Row, models.Overrides
ROWS = [Row(name="Portrait", prompt="portrait", seed=11), Row(name="Full body", prompt="full body", seed=12, size=[1216, 832])]


def table(m, cols, rows=ROWS):
    return m.tables.save("", models.SaveGrid(name="T", columns=cols, rows=rows))


def produce(m, tid, **kw):
    return finish(m, m.queue.add(m.tables.build(tid, models.GenerateGrid(**kw))))


def cells(m, tid):
    return {(c.column, c.row): c for c in m.tables.open(tid).cells}


def test_only_missing_and_stale_cells_are_produced(m, fake):
    v = add_sdxl(m, "Aqua")
    tid = table(m, [Column(variant_id=v.id), Column(variant_id=v.id, overrides=Overrides(cfg=4))])
    assert m.tables.open(tid).counts.missing == 4
    produce(m, tid)
    view = m.tables.open(tid)
    assert (view.counts.ready, view.counts.missing) == (4, 0) and [c.label for c in view.columns] == ["Aqua", "CFG 4"]
    assert [w["5"]["inputs"]["cfg"] for w in fake.submitted] == [7.0, 7.0, 4.0, 4.0]            # column by column
    assert fake.submitted[1]["6"]["inputs"]["width"] == 1216 and {w["5"]["inputs"]["seed"] for w in fake.submitted} == {11, 12}
    with pytest.raises(AppError) as error:
        m.tables.build(tid, models.GenerateGrid())
    assert error.value.code == "empty"
    adding.edit(m, v.id, models.VariantChanges(steps=14), "user")
    view = m.tables.open(tid)
    assert view.counts.old == 4 and view.cells[0].reasons == ["Different steps: 25"]
    produce(m, tid)
    assert m.tables.open(tid).counts.ready == 4 and len(fake.submitted) == 8


def test_pending_cells_are_not_queued_twice(quiet):
    v = add_sdxl(quiet, "Aqua")
    tid = table(quiet, [Column(variant_id=v.id)])
    quiet.queue.add(quiet.tables.build(tid, models.GenerateGrid()))
    with pytest.raises(AppError):
        quiet.tables.build(tid, models.GenerateGrid())


def test_artstyle_column_with_and_without_style(m, fake):
    v = add_sdxl(m, "Aqua")
    fake.loras.append("Series\\Series Artstyle\\style.safetensors")
    write_lora(m.library.path(LORAS[0]).parent / "Series Artstyle" / "style.safetensors", SDXL_KEYS)
    col = Column(variant_id=v.id, overrides=Overrides(lora_add=[models.AddLora(name="style", strength=0.8)]))
    produce(m, table(m, [Column(variant_id=v.id), col], ROWS[:1]))
    assert [len([n for n in w.values() if n["class_type"] == "LoraLoader"]) for w in fake.submitted] == [1, 2]
    assert len(m.characters.version(v.id)[1].params["loras"]) == 1


def test_bare_lora_column_becomes_a_character(m, fake):
    anima_lora(m, fake, "New\\girl.safetensors")
    tid = table(m, [Column(kind="lora", file="New\\girl.safetensors", strength=0.9, identity="k1z")], ROWS[:1])
    produce(m, tid)
    key = m.tables.open(tid).columns[0].key
    done = m.tables.apply(tid, models.ApplyColumn(key=key, new=True, name="Girl"), "user")
    v = m.characters.version(done["variant_id"])[1]
    assert (v.full_name, v.params["loras"][0]["strength"]) == ("Girl (Anima)", 0.9) and v.base_prompt.endswith("k1z")


def test_apply_a_sweep_column_to_the_character_or_as_a_new_version(quiet):
    v = add_sdxl(quiet, "Aqua")
    tid = table(quiet, [Column(variant_id=v.id, overrides=Overrides(lora_strength={"character": 0.7}))])
    key = quiet.tables.open(tid).columns[0].key
    new = quiet.tables.apply(tid, models.ApplyColumn(key=key, new=True, name="Light"), "user")
    assert quiet.characters.version(new["variant_id"])[1].name == "Light"
    quiet.tables.apply(tid, models.ApplyColumn(key=key), "user")
    assert quiet.characters.version(v.id)[1].params["loras"][0]["strength"] == 0.7


def test_marks_deleted_images_and_missing_columns(m, fake):
    v = add_sdxl(m, "Aqua")
    tid = table(m, [Column(variant_id=v.id), Column(variant_id="none"), Column(kind="lora", file="None\\none.safetensors")], ROWS[:1])
    view = m.tables.open(tid)
    assert [bool(c.error) for c in view.columns] == [False, True, True]
    job = produce(m, tid)
    assert job.total == 1
    key = view.columns[0].key
    m.tables.mark(tid, key, models.ColumnMark(status="finalist"))
    m.tables.mark(tid, key, models.ColumnMark(**{"note": "good"}))
    col = m.tables.open(tid).columns[0]
    assert (col.status, col.note_) == ("finalist", "good")
    (fake.output_dir / "Aqua_00001_.png").unlink()
    assert m.tables.open(tid).cells == []


def test_table_is_saved_as_one_image_without_overwriting(m, tmp_path):
    v = add_sdxl(m, "Aqua")
    tid = table(m, [Column(variant_id=v.id), Column(variant_id=v.id, overrides=Overrides(cfg=4))])
    with pytest.raises(AppError):
        m.tables.export(tid, models.GridImage())
    produce(m, tid)
    paths = [m.tables.export(tid, models.GridImage(convert=flip)) for flip in (False, True)]
    assert paths[0] != paths[1] and all(p.parent == tmp_path / "Desktop" for p in paths)
    with Image.open(paths[0]) as image:
        assert image.format == "JPEG" and image.width > 100


def test_sweep_columns_rows_from_test_prompts_and_honest_differences(m, fake):
    v = add_sdxl(m, "Aqua")
    m.test_prompts.save([models.TestPrompt(name="A", prompt="a", seed=1, family="sdxl", size=[1216, 832]), models.TestPrompt(name="B", prompt="b", seed=2, family="sdxl")])
    save = lambda setting, values, **kw: models.SaveGrid(kind="setting", sweep=models.Sweep(          # noqa: E731
        column=Column(variant_id=v.id), setting=setting, values=values, **kw), test_prompts=[2, 1], rows=[Row(prompt="own", seed=9)])
    tid = m.tables.save("", save("lora", ["0.7", "1"], target=LORAS[0]))
    view = m.tables.open(tid)
    assert [(c.label, c.detail, c.loras[0].strength) for c in view.columns] == [("0.7", "LoRA strength", 0.7), ("1", "LoRA strength", 1)]
    assert [r.name for r in view.rows] == ["A", "B", "own"] and view.diffs == [] and view.kind == "setting"
    m.tables.save(tid, save("cfg", ["3", "4.5"]))
    assert m.tables.open(tid).diffs == ["CFG"] and view.definition.sweep.setting == "lora"
    m.tables.save(tid, save("resolution", ["832x1216", "1024x1024"]))
    produce(m, tid)
    assert {(w["6"]["inputs"]["width"], w["6"]["inputs"]["height"]) for w in fake.submitted} == {(832, 1216), (1024, 1024)}
    assert m.tables.open(tid).diffs == ["size"]
    with pytest.raises(AppError):
        m.tables.save(tid, save("cfg", ["four"]))


def test_applying_a_style_column_keeps_its_images(m, fake):
    v = add_sdxl(m, "Aqua")
    fake.loras.append("Series\\Series Artstyle\\style.safetensors")
    write_lora(m.library.path(LORAS[0]).parent / "Series Artstyle" / "style.safetensors", SDXL_KEYS)
    styled = Column(variant_id=v.id, overrides=Overrides(lora_add=[models.AddLora(name="style", strength=0.8)]))
    tid = table(m, [Column(variant_id=v.id), styled], ROWS[:1])
    produce(m, tid)
    key = m.tables.open(tid).columns[1].key
    m.tables.mark(tid, key, models.ColumnMark(status="finalist"))
    m.tables.apply(tid, models.ApplyColumn(key=key), "user")
    view = m.tables.open(tid)
    assert len(view.columns) == 1 and view.counts.ready == 1 and view.columns[0].status == "finalist"
    assert len(m.characters.version(v.id)[1].params["loras"]) == 2


def test_moved_lora_does_not_make_cells_stale(m, fake):
    v = add_sdxl(m, "Aqua")
    tid = table(m, [Column(variant_id=v.id)], ROWS[:1])
    produce(m, tid)
    path = m.library.path(LORAS[0])
    new = "Moved\\character.safetensors"
    (path.parent.parent / "Moved").mkdir()
    path.rename(path.parent.parent / "Moved" / path.name)
    assert m.tables.open(tid).cells[0].status == "clean" and m.tables.open(tid).columns[0].error
    fake.loras.append(new)
    adding.edit(m, v.id, models.VariantChanges(lora_change={"1": new}), "user")
    assert m.tables.open(tid).counts.ready == 1


def test_older_tables_of_the_same_kind_are_cleaned(m, fake):
    v = add_sdxl(m, "Aqua")
    made = []
    for n in range(3):
        made.append(table(m, [Column(variant_id=v.id)], [Row(prompt=f"p{n}", seed=n)]))
        finish(m, m.queue.add(m.tables.produce(made[-1], models.GenerateGrid())))
    sweep = m.tables.save("", models.SaveGrid(kind="setting", columns=[Column(variant_id=v.id)], rows=ROWS[:1]))
    finish(m, m.queue.add(m.tables.produce(sweep, models.GenerateGrid())))
    assert {t["id"] for t in m.tables.list()} == {*made[1:], sweep}
    assert not m.db.value("SELECT COUNT(*) FROM cells WHERE grid=?", made[0]) and not m.db.value("SELECT COUNT(*) FROM jobs WHERE grid=?", made[0])
    assert len(list(fake.output_dir.glob("*.png"))) == 4


# --- LoRA check ---------------------------------------------------------------------------------

@pytest.fixture
def anima(m, fake):
    """An Anima variant whose model files are on disk, so the layers can be compared."""
    base = m.outputs.folder().parent / "models"
    write_lora(base / "diffusion_models" / UNETS[0], ["model.diffusion_model.blocks.0.cross_attn.k_proj.weight"])
    write_lora(base / "text_encoders" / "qwen.safetensors", ["model.layers.0.mlp.down_proj.weight"])
    anima_lora(m, fake, "Series\\girl.safetensors")
    v = add_anima(m)
    return v


def verdict(m, tid):
    cell = m.tables.open(tid).cells[-1]
    return cell.lora, cell.lora_message, cell.status


def lora_table(m, v, name="Series\\girl.safetensors", rows=ROWS[:1]):
    return table(m, [Column(variant_id=v.id, overrides=Overrides(lora_add=[models.AddLora(name=name)]))], rows)


def test_lora_is_verified_from_layers_and_comfys_log(m, fake, anima):
    tid = lora_table(m, anima, rows=ROWS)
    produce(m, tid)
    # In the second cell the loader comes from the cache; the evidence is the first load of the same session.
    assert [c.lora for c in m.tables.open(tid).cells] == ["verified", "verified"]
    plain = table(m, [Column(variant_id=anima.id)], ROWS[:1])
    produce(m, plain)
    assert verdict(m, plain)[0] == "none"


def test_lora_with_unloaded_layers_is_a_problem_and_is_made_again(m, fake, anima):
    fake.lora_warnings["Series\\girl.safetensors"] = 3
    tid = lora_table(m, anima)
    produce(m, tid)
    state, message, cell = verdict(m, tid)
    assert (state, cell) == ("problem", "faulty") and "3 layers did not load" in message
    assert m.tables.open(tid).counts.faulty == 1
    fake.lora_warnings.clear()
    fake.loaded.clear()
    produce(m, tid)
    assert verdict(m, tid)[0] == "verified"


def test_unreadable_log_is_never_reported_as_verified(m, fake, anima):
    fake.logs_broken = True
    tid = lora_table(m, anima)
    produce(m, tid)
    state, message, cell = verdict(m, tid)
    assert (state, cell) == ("unverified", "clean") and "log could not be read" in message


def test_full_log_window_without_warnings_is_not_proof(m, fake, anima):
    fake.log = [{"t": "9999", "m": "x"}] * 300
    tid = lora_table(m, anima)
    produce(m, tid)
    assert verdict(m, tid)[0] == "unverified"


def test_overflowing_warnings_of_one_lora_do_not_clear_the_other(m, fake, anima):
    anima_lora(m, fake, "Series\\clean.safetensors")
    anima_lora(m, fake, "Series\\girl.safetensors", [*ANIMA_KEYS, "lora_unet_blocks_7_mlp.lora_down.weight"])
    fake.lora_warnings["Series\\girl.safetensors"], fake.warning_key = 400, "lora_unet_blocks_7_mlp.alpha"
    tid = table(m, [Column(variant_id=anima.id, overrides=Overrides(lora_add=[models.AddLora(name=n) for n in ("girl", "clean")]))], ROWS[:1])
    produce(m, tid)
    state, message, _ = verdict(m, tid)
    assert state == "problem" and "at least" in message and "clean" not in message
    assert [k[1] for k in m.lora_check._evidence] == ["Series\\girl.safetensors"]          # no evidence was written for "clean"


def test_no_websocket_means_unverified(m, fake, anima):
    fake.ws_steps = 0
    tid = lora_table(m, anima)
    produce(m, tid)
    assert verdict(m, tid)[0] == "unverified"


def test_lora_that_fits_no_layer_is_a_problem(m, fake, anima):
    anima_lora(m, fake, "Series\\empty.safetensors", ["lora_unet_blocks_99_other.lora_down.weight"])
    tid = lora_table(m, anima, "Series\\empty.safetensors")
    produce(m, tid)
    assert verdict(m, tid)[0] == "problem"


def test_file_changed_under_the_same_name_is_stale_and_reloaded(m, fake, anima):
    tid = lora_table(m, anima)
    produce(m, tid)
    frees = fake.frees
    anima_lora(m, fake, "Series\\girl.safetensors", [*ANIMA_KEYS, "lora_unet_blocks_0_cross_attn_k_proj.alpha"])
    cell = m.tables.open(tid).cells[0]
    assert cell.status == "old" and "The LoRA file changed" in cell.reasons[0]
    produce(m, tid)
    # ComfyUI caches the loader by name: without emptying the cache it would generate with the old weights.
    assert fake.frees == frees + 1 and m.tables.open(tid).cells[0].status == "clean"


def test_sweep_over_several_characters_makes_character_times_value_columns(m, fake):
    a, b = add_sdxl(m, "Aqua", loras=1), add_sdxl(m, "Blair", loras=1)
    column = lambda v: models.Column(variant_id=v.id)          # noqa: E731
    tid = m.tables.save("", models.SaveGrid(kind="setting", rows=[models.Row(prompt="park")], sweep=models.Sweep(
        column=column(a), extra_columns=[column(b)], setting="cfg", values=["5", "7"])))
    view = m.tables.open(tid)
    assert [(c.detail, c.label) for c in view.columns] == [("Aqua", "5"), ("Aqua", "7"), ("Blair", "5"), ("Blair", "7")]
    finish(m, m.queue.add(m.tables.produce(tid, models.GenerateGrid())))
    assert m.tables.open(tid).counts.ready == 4 and len(fake.submitted) == 4
