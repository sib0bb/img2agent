"""Plan and queue: dry run, seed rules, stopping, resuming, error brake, lock, upscale, img2img."""

from __future__ import annotations

import pytest
from conftest import add_anima, add_sdxl, finish, make_engine, request, wait
from fake_comfy import png_bytes, sample_workflow

from img2agent import AppError, models, planner, upscale
from img2agent import workflow as wf

Overrides = models.Overrides


def build(m, *names, **kw):
    return planner.build(m, request(list(names), **kw))


def run(m, plan, **kw):
    return finish(m, m.queue.add(plan, **kw))


def test_seeds_are_shared_between_characters_and_shift_on_repeats(quiet):
    add_sdxl(quiet, "A"), add_sdxl(quiet, "B")
    plan = build(quiet, "A", "B", prompt="x\ny", rows=True, count=2)
    seeds = [i.seed for i in plan.items]
    assert len(seeds) == 8 and seeds[:4] == seeds[4:] and len(set(seeds)) == 4
    fixed = build(quiet, "A", seed=2**32 - 1, count=2)
    assert [i.seed for i in fixed.items] == [2**32 - 1, 0]
    lines = build(quiet, "A", prompt="#seed: 5\n#require: skirt\nskirt\npleated skirt ||| 9\nminiskirt", rows=True)
    assert [i.seed for i in lines.items] == [5, 9, 5] and [bool(i.missing) for i in lines.items] == [False, False, True]
    with pytest.raises(AppError):
        planner.check_required(lines)


def test_dry_run_hides_random_seeds_and_shows_the_same_plan(quiet, fake):
    add_sdxl(quiet, "A")
    plan = build(quiet, "A", prompt="1girl, park", overrides=Overrides(lora_strength={"character": 0.4}), negative_add="hat")
    out = planner.summary(quiet, plan, 0)
    assert out.rows[0].seed is None and out.rows[0].dropped == ["1girl"] and out.negatives == ["watermark, text, hat"]
    assert out.chains[0]["loras"][0]["strength"] == 0.4 and fake.submitted == []


@pytest.mark.parametrize("kw", [{"overrides": Overrides(lora_strength={"7": 1})}, {"overrides": Overrides(sampler="absent")}, {"overrides": Overrides(width=833)},
                                {"prompt": "", "use_base": False}, {"denoise": [0.5]}])
def test_mistakes_fail_before_anything_is_sent(quiet, fake, kw):
    add_sdxl(quiet, "A")
    with pytest.raises(AppError):
        build(quiet, "A", **kw)
    assert fake.submitted == []


def test_weight_warning_follows_the_family(quiet):
    add_sdxl(quiet, "W"), add_anima(quiet, "N (Anima)")
    notes = build(quiet, "W", "N (Anima)", prompt="(smile:2.0)").notes
    assert len(notes) == 1 and "[SDXL / Illustrious characters]" in notes[0]


def test_job_runs_and_records_everything(m, fake):
    v = add_sdxl(m, "Aqua")
    events = []
    m.events.listen(lambda kind, data: events.append(kind))
    job = run(m, build(m, "Aqua", count=2, seed=7))
    assert (job.status, job.completed, job.source) == ("finished", 2, "user")
    assert [i.image for i in job.items] == ["Aqua_00001_.png", "Aqua_00002_.png"]
    assert [w["5"]["inputs"]["seed"] for w in fake.submitted] == [7, 8]
    assert {"job", "item", "progress"} <= set(events) and "preview" not in events
    listed = m.outputs.list()
    assert listed.total == 2 and listed.items[0].variant_id == v.id and listed.items[0].seed == 8
    assert m.queue.list()[0].id == job.id


def test_preview_is_requested_only_while_someone_watches(m, fake):
    add_sdxl(m, "A")
    fake.ws_previews = True
    frames = []
    m.events.listen(lambda kind, data: frames.append(data["data"]) if kind == "preview" else None)
    run(m, build(m, "A"))
    assert frames == [] and fake.extra_data[-1] == {}
    m.watcher(1)
    run(m, build(m, "A"))
    assert frames and frames[0].startswith(b"\xff\xd8")


def test_single_failure_does_not_stop_and_missing_is_completed_later(m, fake):
    v = add_sdxl(m, "A")
    fake.fail_runtime_at = {2}
    job = run(m, build(m, "A", count=3, seed=1))
    assert (job.status, job.completed, job.failed, job.missing) == ("finished", 2, 1, 1) and "CUDA" in job.items[1].error
    from img2agent import adding
    adding.edit(m, v.id, models.VariantChanges(cfg=1), "user")          # completed with the same settings even if edited since
    m.queue.resume(job.id)
    job = finish(m, job.id)
    assert (job.completed, job.missing) == (3, 0)
    assert fake.submitted[-1]["5"]["inputs"]["cfg"] == 7.0 and fake.submitted[-1]["5"]["inputs"]["seed"] == 2


def test_consecutive_errors_stop_the_job(m, fake):
    add_sdxl(m, "A")
    m.update_settings({"error_limit": 2})
    fake.fail_all = True
    job = run(m, build(m, "A", count=5))
    assert job.status == "stopped" and job.failed == 2 and job.missing == 5 and "errors in a row" in job.message


def test_validation_error_skips_only_that_character(m, fake):
    add_sdxl(m, "A"), add_anima(m, "B (Anima)")
    fake.fail_validation_for = "Series\\character.safetensors"
    job = run(m, build(m, "A", "B (Anima)", count=2))
    assert [i.status for i in job.items] == ["error", "error", "finished", "finished"] and "Skipped" in job.items[1].error
    assert len(fake.submitted) == 2


def test_gentle_and_immediate_stop(m, fake):
    add_sdxl(m, "A")
    fake.hold.clear()
    job_id = m.queue.add(build(m, "A", count=3))
    wait(lambda: fake.submitted)
    m.queue.stop(job_id)
    fake.hold.set()
    job = finish(m, job_id)
    assert (job.status, job.completed) == ("stopped", 1)
    fake.hold.clear()
    m.queue.resume(job_id)
    wait(lambda: len(fake.submitted) == 2 and m.queue._prompt_id)
    m.queue.stop(job_id, immediate=True)
    job = finish(m, job_id)
    assert (job.status, job.completed, job.missing) == ("stopped", 1, 2) and fake.interrupted == ["p2"]


def test_job_can_be_stopped_while_comfy_is_still_opening(m, fake, monkeypatch):
    import threading

    add_sdxl(m, "A")
    opening = threading.Event()
    monkeypatch.setattr(m.link, "ensure", lambda: "" if opening.wait(10) else "did not open")
    job_id = m.queue.add(build(m, "A"))
    wait(lambda: m.queue.running)
    assert m.queue.state().running.id == job_id
    m.queue.stop(job_id)
    opening.set()
    assert finish(m, job_id).status == "stopped" and fake.submitted == []


def test_order_removal_and_epoch_hold(m, fake):
    add_sdxl(m, "A")
    fake.hold.clear()
    first = m.queue.add(build(m, "A"))
    wait(lambda: m.queue.running == first)
    a, b, c = (m.queue.add(build(m, "A", prompt=p)) for p in ("a", "b", "c"))
    plan = build(m, "A", prompt="epoch")
    plan.kind = "epoch"
    test = m.queue.add(plan, hold=True)
    m.queue.reorder([c, a])
    assert [j.id for j in m.queue.state().queued] == [c, a, b, test]
    assert m.queue.state().locked and m.queue.state().queued[0].held
    m.queue.stop(b)
    m.queue.release(a)               # the user allowed this job to run without waiting
    fake.hold.set()
    for job in (first, a, c, test):
        finish(m, job)
    done = [fake.submitted[n]["3"]["inputs"]["text"].rsplit(", ", 1)[-1] for n in range(4)]
    assert done == ["park", "a", "epoch", "c"]          # the held job started by itself when the test ended


def test_restart_pauses_user_jobs_and_continues_headless_llm_jobs(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    add_sdxl(m, "A")
    mine, llm = m.queue.add(build(m, "A", count=2)), m.queue.add(build(m, "A", prompt="llm"), "llm:Claude")
    m.close()
    again = make_engine(tmp_path / "root", fake.url)
    again.start()
    assert finish(again, llm).status == "finished"
    job = again.queue.detail(mine)
    assert (job.status, job.completed) == ("paused", 0) and "you can resume" in job.message
    assert again.queue.resume_all() == 1 and finish(again, mine).completed == 2
    again.close()


def test_image_finished_while_the_engine_was_closed_is_not_made_twice(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    m.start()
    add_sdxl(m, "A")
    fake.hold.clear()
    job_id = m.queue.add(build(m, "A"), "llm:Claude")
    wait(lambda: m.db.value("SELECT comfy_id FROM job_items WHERE job_id=?", job_id))
    m.close()
    fake.hold.set()
    again = make_engine(tmp_path / "root", fake.url)
    again.start()
    assert finish(again, job_id).completed == 1 and len(fake.submitted) == 1
    again.close()


def test_closed_comfy_pauses_the_whole_queue(m, fake):
    add_sdxl(m, "A")
    plans = [build(m, "A"), build(m, "A")]
    m.update_settings({"comfy_address": "127.0.0.1:9"})
    jobs = [m.queue.add(p) for p in plans]
    assert finish(m, jobs[0]).status == "paused"
    wait(lambda: m.queue.state().paused == 2)
    m.update_settings({"comfy_address": fake.url})
    m.queue.resume_all()
    assert [finish(m, j).status for j in jobs] == ["finished", "finished"]


def test_img2img_uploads_once_and_sweeps_denoise(m, fake):
    add_sdxl(m, "A")
    image = m.inputs.add(png_bytes(size=(100, 200)), "source.png")
    job = run(m, build(m, "A", img2img=image.name, denoise=[0.4, 0.7]))
    assert len(fake.uploads) == 1 and job.items[0].seed == job.items[1].seed
    flow = fake.submitted[0]
    assert flow["5"]["inputs"]["denoise"] == 0.4 and any(n["class_type"] == "ImageScale" for n in flow.values())
    loader = next(n for n in flow.values() if n["class_type"] == "LoadImage")
    assert loader["inputs"]["image"] == f"img2agent/{image.name}" and job.items[0].label == "denoise 0.4"


def test_variation_of_an_output(m, fake):
    v = add_sdxl(m, "A")
    made = run(m, build(m, "A", prompt="smile, park"))
    plan = planner.variation(m, models.VariationRequest(image=made.items[0].image, count=3))
    assert (len(plan.items), plan.kind, plan.items[0].prompt, plan.items[0].version_id) == (3, "variation", "smile, park", v.id)


def test_upscale_checks_parts_then_uses_the_images_own_workflow(m, fake):
    image = m.inputs.add(png_bytes(sample_workflow(1)), "Aqua_00005_.png").name
    fake.missing_nodes = {"FaceDetailer"}
    with pytest.raises(AppError) as error:
        upscale.build(m, models.UpscaleRequest(images=[image], method="face"))
    assert "Impact Pack" in error.value.hint and upscale.abilities(m)["esrgan"] == []
    fake.missing_nodes = set()
    job = run(m, upscale.build(m, models.UpscaleRequest(images=[image], method="hires")))
    assert job.kind == "upscale" and job.items[0].image == "Aqua_00005_ Upscale Hires_00001_.png"
    assert fake.submitted[-1]["5"]["inputs"]["denoise"] == 0.4 and job.items[0].input == image
    with pytest.raises(AppError):
        upscale.build(m, models.UpscaleRequest(images=[image], method="hires", factor=4))
    with pytest.raises(AppError):            # an image without a workflow cannot be redrawn
        upscale.build(m, models.UpscaleRequest(images=[m.inputs.add(png_bytes(), "x.png").name], method="hires"))


def test_time_estimate_learns_and_scales(quiet):
    v = add_sdxl(quiet, "A")
    speeds = quiet.speeds
    assert speeds.total(build(quiet, "A").items) == planner.DEFAULT_SECONDS
    speeds.learn(planner.speed_key(v.params), 10)
    assert speeds.total(build(quiet, "A", count=2).items) == 20
    assert speeds.total(build(quiet, "A", overrides=Overrides(steps=50)).items) == 20


def test_no_save_mode_leaves_the_output_folder_empty(m, fake):
    add_sdxl(m, "A")
    m.no_save = True
    job = run(m, build(m, "A"))
    assert job.items[0].image.startswith("~temp/") and list(fake.output_dir.iterdir()) == []
    assert m.outputs.locate(job.items[0].image).is_file() and wf
