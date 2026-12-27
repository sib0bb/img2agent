"""img2agent command: with a real engine process and real subprocesses; ComfyUI is fake."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from conftest import add_anima, add_sdxl, anima_lora, make_engine, wait
from fake_comfy import png_bytes

from img2agent import cli, fileio, models, notes
from img2agent.client import Engine

SOURCE = Path(__file__).resolve().parents[1]


class Scene:
    def __init__(self, root: Path, fake) -> None:
        self.root, self.fake = root, fake
        self.env = {**os.environ, "IMG2AGENT_ROOT": str(root), "IMG2AGENT_IDLE": "60", "PYTHONPATH": str(SOURCE), "IMG2AGENT_CLIENT": "Trial"}

    def run(self, *args: str, text: str | None = None, cwd: Path | None = None, code: int = 0) -> str:
        done = subprocess.run([sys.executable, "-m", "img2agent", "cli", *args], env=self.env, cwd=cwd or self.root, capture_output=True,
                              input=None if text is None else text.encode("utf-8"), timeout=60, stdin=subprocess.DEVNULL if text is None else None)
        out = (done.stdout + done.stderr).decode("utf-8").replace("\r\n", "\n").strip()
        assert done.returncode == code, out
        return out

    def json(self, *args: str, **kw):
        return json.loads(self.run(*args, "--json", **kw))

    def window(self, path: str, body=None, method: str = "POST"):
        """The window's request."""
        info = json.loads(fileio.window_file(self.root).read_text(encoding="utf-8"))
        req = urllib.request.Request(f"http://127.0.0.1:{info['port']}{path}", None if method == "GET" else json.dumps(body or {}).encode(), method=method,
                                     headers={"x-key": info["key"], "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())

    def background(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-m", "img2agent", "cli", *args], env=self.env, cwd=self.root, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


@pytest.fixture
def scene(tmp_path, fake):
    """Data root with a space and non-ASCII letters in its name; the engine is closed."""
    root = tmp_path / "Café data"
    m = make_engine(root, fake.url)
    add_anima(m, "Irène (Anima)", base="masterpiece, 1girl, irn_xy, red hair,")
    add_sdxl(m, "Blair")
    doc = m.characters.find("Irène (Anima)")[0]
    m.characters.update_character(doc["id"], "user", name="Irène", llm_note="Likes sunny scenes.")
    m.templates.load("anima")
    m.close()
    s = Scene(root, fake)
    yield s
    fake.hold.set()
    try:
        s.window("/close")
    except OSError:
        pass


def test_first_command_starts_the_engine_and_output_is_compact(scene):
    out = scene.run("generate", "Irène", "smile, park", "night, rain", "--count", "2")
    assert re.fullmatch(r"Irène_\{00001-00004\}_\.png seed (\d+)-(\d+)", out), out
    first, last = map(int, re.search(r"seed (\d+)-(\d+)", out).groups())
    assert last - first == 3 and last < 1_100_000
    assert scene.window("/jobs", method="GET")[0]["source"] == "llm:Trial"
    # Seeds that were given and text that was sent are not repeated.
    assert scene.run("generate", "Irène,Blair", "a ||| 5", "b ||| 9") == "Irène_{00005-00006}_.png\nBlair_{00007-00008}_.png"
    shared = scene.run("generate", "Irène,Blair", "a", "b", "--contact")
    assert re.fullmatch(r"Irène_\{00009-00010\}_\.png\nBlair_\{00011-00012\}_\.png seed \d+-\d+ \(each\)\ncontact: workspace\\contact\\\S+\.jpg", shared), shared
    assert (scene.root / shared.splitlines()[-1].removeprefix("contact: ")).is_file()


def test_prompt_file_stdin_quotes_and_non_ascii(scene, tmp_path):
    folder = tmp_path / "folder with spaces"
    folder.mkdir()
    file = folder / "request ñ.txt"
    file.write_text('#seed: 70\nstanding, "OPEN" sign\n\n# comment\n(rain:1.2), it\'s night ||| 1000\n', encoding="utf-8-sig")
    scene.run("generate", "Irène", "--file", str(file))
    texts = [max((n["inputs"].get("text", "") for n in w.values()), key=len) for w in scene.fake.submitted]
    assert texts[0].endswith('red hair, standing, "OPEN" sign') and texts[1].endswith("(rain:1.2), it's night")
    assert [w["8"]["inputs"]["seed"] for w in scene.fake.submitted] == [70, 1000]
    scene.run("generate", "Irène", "--file", "-", text="night, café light ||| 7\n")
    assert scene.fake.submitted[-1]["5"]["inputs"]["text"].endswith("night, café light")
    assert "MISSING required tags: skirt" in scene.run("generate", "Irène", "--file", "-", "--dry-run", text="#require: skirt\npark\n")
    assert scene.run("generate", "Irène", "park", "--require", "skirt", code=1).startswith("ERROR The required tag check failed")


def test_overrides_reach_the_workflow_and_leave_the_record(scene):
    scene.run("generate", "Blair", "park", "--size", "1216x832", "--steps", "9", "--cfg", "3", "--lora-strength", "character=0.4", "--negative-add", "fog", "--seed", "3",
              "--lora-add", "other:0.3")
    flow = scene.fake.submitted[-1]
    assert (flow["6"]["inputs"]["width"], flow["5"]["inputs"]["steps"], flow["5"]["inputs"]["cfg"], flow["5"]["inputs"]["seed"]) == (1216, 9, 3, 3)
    assert flow["10"]["inputs"]["strength_model"] == 0.4 and flow["4"]["inputs"]["text"].endswith("fog")
    assert any("other" in n["inputs"].get("lora_name", "") and n["inputs"]["strength_model"] == 0.3 for n in flow.values())
    assert "832x1216 · 25 steps · CFG 7" in scene.run("character", "Blair")
    assert scene.run("generate", "Blair", "park", "--size", "wide", code=2).startswith("ERROR Size not understood")
    dry = scene.run("generate", "Blair", "park, red hair", "--lora-strength", "0.5", "--dry-run")
    assert dry.startswith("1 image, ~") and "already in the base: red hair" in dry and "character 0.5" in dry


def test_img2img_variation_upscale_and_image_info(scene):
    name = scene.run("generate", "Irène", "park, smile ||| 11")
    assert scene.run("image", name) == "seed 11 64x96: park, smile"
    out = scene.run("generate", "Irène", "park ||| 1", "--img2img", name, "--denoise", "0.5,0.6")
    assert out.splitlines() == ["denoise 0.5: Irène_00002_.png", "denoise 0.6: Irène_00003_.png"]
    outside = scene.root / "workspace" / "outside image ñ.png"
    outside.write_bytes(png_bytes())
    scene.run("generate", "Irène", "park", "--img2img", str(outside))
    assert "seed" in scene.run("variation", name, "--count", "2")
    assert "Upscale" in scene.run("upscale", name) and "64x96" in scene.run("upscale", name, "--dry-run")
    assert scene.run("image", "--count", "2", "--character", "Irène").count("seed") == 2
    sheet = scene.run("image", name, "--contact").splitlines()[-1].removeprefix("contact: ")
    assert (scene.root / sheet).is_file()


def test_errors_say_what_to_do_and_exit_codes_differ(scene):
    assert scene.run("character", "No One", code=3).startswith("ERROR Character not found")
    assert "--approved" in scene.run("generate", "Irène", "a", "--count", "11", code=4) and not scene.fake.submitted
    assert "waiting for the user's approval" in scene.run("generate", "Irène", "a", "--count", "11", "--ask-approval")
    assert scene.run("generate", "Irène", "a", "--nonsense", code=2) == "ERROR unknown option: --nonsense · img2agent --help"
    assert scene.run("generate", code=2).startswith("ERROR missing: character")
    assert scene.run("generate", "Irène", code=2).startswith("ERROR No prompt")
    assert scene.json("character", "Nobody", code=3)["code"] == "not_found"
    scene.fake.fail_runtime_at = {1}
    out = scene.run("generate", "Irène", "a", "b", code=6)
    assert "CUDA" in out and "img2agent resume" in out
    assert re.fullmatch(r"Irène_00002_\.png, Irène_00001_\.png seed \d+-\d+", scene.run("resume"))
    scene.window("/settings", {"llm_enabled": False}, "PATCH")
    assert "Settings" in scene.run("status", code=4)


def test_comfy_down_pauses_the_job_and_it_continues(scene, fake):
    scene.run("status")
    scene.window("/settings", {"comfy_address": "127.0.0.1:9"}, "PATCH")
    out = scene.run("generate", "Irène", "a", code=5)
    assert "paused" in out and "img2agent resume" in out
    scene.window("/settings", {"comfy_address": fake.url}, "PATCH")
    assert "Irène_00001_.png" in scene.run("resume")


def test_queue_line_parallel_callers_and_stopping(scene, fake):
    scene.run("status")
    fake.hold.clear()
    first = scene.background("generate", "Irène", "a")
    wait(lambda: fake.submitted)
    second = scene.background("generate", "Blair", "b")
    wait(lambda: len(scene.window("/queue", method="GET")["queued"]) == 1)
    assert "running" in scene.run("status") and "queued" in scene.run("status")
    assert "queued" in scene.run("last") or "running" in scene.run("last")
    started = scene.run("generate", "Blair", "c", "--no-wait")
    short = re.search(r"img2agent last (\w+) --wait", started).group(1)
    assert "Stopped jobs: 1" in scene.run("stop", short)
    fake.hold.set()
    texts = [p.communicate(timeout=30)[0].decode("utf-8") for p in (first, second)]
    assert "Queued" not in texts[0] and "jobs ahead: 1" in texts[1] and "Blair_00002_.png" in texts[1]


def test_simultaneous_first_commands_share_one_engine(scene):
    results: list[str] = []
    threads = [threading.Thread(target=lambda n=n: results.append(scene.run("generate", "Irène", f"p{n} ||| {n}"))) for n in range(4)]
    [t.start() for t in threads], [t.join() for t in threads]
    names = sorted(re.search(r"_(\d{5})_", r).group(1) for r in results)
    assert names == ["00001", "00002", "00003", "00004"]
    assert scene.window("/jobs", method="GET")[0]["total"] == 1


def test_ctrl_c_and_closed_terminal_leave_the_job(scene, fake):
    if os.name != "nt":
        pytest.skip("Windows")
    import signal

    scene.run("status")
    fake.hold.clear()
    caller = scene.background("generate", "Irène", "a")
    wait(lambda: fake.submitted)
    time.sleep(0.5)
    caller.send_signal(signal.CTRL_BREAK_EVENT)          # process group: Ctrl+Break is sent instead of Ctrl+C
    caller.wait(10)
    killed = scene.background("generate", "Blair", "b")
    wait(lambda: len(scene.window("/queue", method="GET")["queued"]) == 1)
    killed.kill()
    killed.wait(10)
    fake.hold.set()
    wait(lambda: len(scene.window("/jobs", method="GET")) == 2)
    assert "Blair_00002_.png" in scene.run("last", "--wait") and len(scene.run("last", "--list").splitlines()) == 2


def test_interrupted_wait_says_how_to_look(monkeypatch):
    class Fake:
        root = Path(".")

        def get(self, path, **_q):
            if path == "/queue":
                return {"running": None, "queued": []}
            raise KeyboardInterrupt

    text, _, code = cli.follow(Fake(), {"job": {"id": "1222-1-ab12", "status": "queued", "total": 1, "seconds_left": 5}}, wait=True)
    assert code == 130 and "img2agent last ab12" in text and "img2agent stop ab12" in text


def test_idle_engine_stops_and_the_next_command_reopens_it(scene):
    scene.env["IMG2AGENT_IDLE"] = "0.5"
    scene.run("status")
    pid = json.loads((scene.root / ".engine.json").read_text(encoding="utf-8"))["pid"]
    wait(lambda: not (scene.root / ".engine.json").exists(), 20)
    scene.run("status")
    assert json.loads((scene.root / ".engine.json").read_text(encoding="utf-8"))["pid"] != pid


def test_stale_connection_file_of_a_crashed_engine(scene):
    scene.root.joinpath(".engine.json").write_text(json.dumps({"port": 9, "pid": 1, "key": "x"}), encoding="utf-8")
    assert "ComfyUI open" in scene.run("status")


def test_epoch_test_holds_the_queue_and_its_material_stays_hidden(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    add_anima(m, "Irène (Anima)")
    anima_lora(m, fake, "Training\\girl-05.safetensors", ss_output_name="girl", ss_epoch="5", ss_network_dim="32", ss_network_alpha="16",
               ss_learning_rate="1e-4", ss_datasets=json.dumps([{"resolution": [1024, 1024]}]))
    m.update_settings({"training_folder": "Training"})
    m.close()
    s = Scene(tmp_path / "root", fake)
    s.run("status")
    try:
        s.window("/epoch/girl", {"lock": True, "prompts": [{"prompt": "hidden scene"}]}, "PATCH")
        fake.hold.clear()
        s.window("/epoch/girl/generate")
        wait(lambda: fake.submitted)
        caller = s.background("generate", "Irène", "a")
        wait(lambda: len(s.window("/queue", method="GET")["queued"]) == 1)
        assert "hidden" not in s.run("status") + s.run("status", "--json")
        assert "waiting for the epoch test" in s.run("status")
        fake.hold.set()
        out = caller.communicate(timeout=30)[0].decode("utf-8")
        assert out.startswith("An epoch test holds the queue") and "Irène (Anima)_" in out
        # A winner without a release: the same information, clearly marked.
        keys = [c["key"] for c in s.window("/grids/e:girl", method="GET")["columns"]]
        s.window(f"/grids/e:girl/column?key={urllib.parse.quote(keys[0])}", {"note": "the cleanest"}, "PATCH")
        s.window("/epoch/girl/winner", {"key": keys[0]})
        assert s.run("release") == "girl (epoch 5 won, not prepared for release)"
        text = s.run("release", "girl")
        assert text.startswith("NOT PREPARED FOR RELEASE") and "resolution 1024x1024" in text and "dim/alpha 32/16" in text
        assert "the cleanest" in text and "hidden" not in text and "hidden" not in s.run("release", "girl", "--json")
        s.run("release", "girl", "--showcase", "x.png", code=1)
        s.window("/release", {"project": "girl", "name": "Girl Film"})
        image = s.run("generate", "Irène", "showcase scene ||| 77")
        assert s.run("release", "girl f", "--showcase", image) == "Images added: 1, now in the showcase: 1."
        text = s.run("release", "Girl Film")
        assert "NOT PREPARED" not in text and "seed 77" in text and "showcase scene" in text and "hidden" not in text
    finally:
        fake.hold.set()
        s.window("/close")


def test_comparison_tables(scene, fake):
    out = scene.run("test", "Irène,Blair", "park", "night", "--contact")
    assert out.splitlines()[:2] == ["Irène: Irène_{00001-00002}_.png", "Blair: Blair_{00003-00004}_.png"]
    assert out.splitlines()[2] == "seed 1000-1001 (in row order) · the grid is in the app's Lab" and (scene.root / out.splitlines()[3].removeprefix("contact: ")).is_file()
    sweep = scene.run("test", "Blair", "park", "--sweep", "cfg=4,5")
    assert sweep.splitlines()[:2] == ["4: Blair_00005_.png", "5: Blair_00006_.png"]
    assert [w["5"]["inputs"]["cfg"] for w in fake.submitted[-2:]] == [4, 5]
    assert len(scene.run("test", "Blair", "park ||| 4", "--extra-lora", "other:0.5", "--bare").splitlines()) == 3
    assert scene.run("test", "", "park", "--lora", "other", "--dry-run").startswith("1 image")
    assert "--approved" in scene.run("test", "Blair", "park", "--sweep", "steps=" + ",".join(map(str, range(5, 17))), code=4)
    assert "not understood" in scene.run("test", "Blair", "park", "--sweep", "speed=4", code=1)
    before = len(scene.window("/grids", method="GET"))
    scene.run("test", "Irène", "park", "--dry-run")
    assert len(scene.window("/grids", method="GET")) == before
    # The user's own test prompts: generated, but neither text nor file names are returned.
    hidden = scene.window("/test-prompts", method="GET")
    out = scene.run("test", "Irène", "--saved")
    raw = scene.json("test", "Irène", "--saved", "--dry-run")
    assert "Lab" in out and "_0" not in out and raw["plan"]["rows"] == []
    scene.run("generate", "Irène", "lake")
    listed = scene.run("image", "--count", "50", "--json") + scene.run("last", "--json") + scene.run("last", "--list", "--json")
    assert all(p["prompt"] not in out + listed for p in hidden)


def test_characters_are_added_edited_and_never_deleted(scene, fake):
    listed = scene.run("characters")
    assert "Irène" in listed and "Blair SDXL" in listed and scene.run("characters", "IRÈNE").count("\n") == 0
    text = scene.run("character", "irène")
    assert "base: masterpiece, 1girl, irn_xy, red hair," in text and text.endswith("NOTE\nLikes sunny scenes.") and "s/image" in text
    note = Path(fake.output_dir.parent / "models" / "loras" / "Series" / "other.txt")
    note.write_text("https://example.com/x\noth_xy, blue eyes", encoding="utf-8")
    assert "oth_xy" in scene.run("loras", "other") and "character" in scene.run("loras", "series")
    dry = scene.run("character-add", "Other", "--lora", "other:0.7", "--dry-run")
    assert "Not saved" in dry and "oth_xy" in dry and scene.run("characters", "Other", code=3)
    scene.run("character-add", "Other", "--lora", "other:0.7", "--size", "1024x1024")
    assert "1024x1024" in scene.run("character", "Other") and "other 0.7" in scene.run("character", "Other")
    scene.run("character-add", "Other Two", "--copy", "Other", "--variant", "2")
    assert "Other/2: LoRA: 1 other 0.7" in scene.run("character", "Other")
    diff = scene.run("character-edit", "Other/2", "--steps", "12", "--lora-strength", "character=0.5")
    assert "-> 12" in diff and "0.5" in diff.replace("0,5", "0.5")
    assert scene.window("/history", method="GET")[0]["source"] == "llm:Trial"
    image = scene.run("generate", "Blair", "park ||| 1")
    assert "sdxl" in scene.run("character-add", "Copy", "--png", image, "--dry-run")
    scene.run("character-add", "From PNG", "--png", image, "--base", "1girl, png")
    assert "base: 1girl, png" in scene.run("character", "From PNG")
    scene.run("template", "sdxl", "--steps", "30", code=4)
    scene.window("/settings", {"llm_can_edit_templates": True}, "PATCH")
    assert "30 steps" in scene.run("template", "sdxl", "--steps", "30") and "euler" in scene.run("options")
    old = note.with_name("other.safetensors")
    (old.parent.parent / "New").mkdir()
    shutil.move(old, old.parent.parent / "New" / "other.safetensors")
    fake.loras[fake.loras.index("Series\\other.safetensors")] = "New\\other.safetensors"
    time.sleep(0.1)
    scene.window("/comfy/test")
    client = Engine(scene.root, "Trial")
    assert "PROBLEM" in wait(lambda: (t := cli.character(client, "Other")[0]) and "PROBLEM" in t and t, 40)
    assert "New" in scene.run("character-edit", "Other", "--repair")


def test_tag_check(scene):
    assert scene.run("tag", "smile, thighhighs, (standing:1.3), She sits on a wooden bench by the lake.") == "All of them are on Danbooru."
    out = scene.run("tag", "smile, thighighs")
    assert out.startswith("thighighs: ") and "smile" not in out
    assert (scene.root / "workspace").is_dir()                    # the folder the guide points to is ready from the first start
    (scene.root / "workspace" / "p.txt").write_text("smile, thighighs ||| 1\n#note: thighighs\nsmile\nstanding, thighighs\n", encoding="utf-8")
    assert scene.run("tag", "--file", "workspace/p.txt").startswith("thighighs (line 1,4): ")


def test_notes_keep_history_and_warn_when_they_grow(scene):
    assert scene.run("note", "Irène", "The red hat is in the LoRA.") == "Added."
    assert "Replaced, was: - The red" in scene.run("note", "Irène", "The blue hat is in the LoRA.", "--replace", "The red hat")
    text = scene.run("character", "Irène")
    assert "- The blue hat" in text and "The red" not in text
    assert [d["field"] for d in scene.window("/history", method="GET")[0]["characters"][0]["diffs"]] == ["Agent note"]
    assert "limit 2000" in scene.run("note", "Irène", "long " * 390)
    folder = scene.root / "notes"
    folder.mkdir(exist_ok=True)
    (folder / "tasks.md").write_text("# tasks: kinds of work\n\n## Duration\n- 60 s\n\n## Other\n- x\n", encoding="utf-8")
    scene.run("note", "tasks", "90 s", "--section", "Duration")
    assert "- 60 s\n- 90 s\n\n## Other" in (folder / "tasks.md").read_text(encoding="utf-8")
    assert "- 60 s\n\n" in next((folder / ".history").glob("tasks.*.md")).read_text(encoding="utf-8")
    assert scene.run("note", "tasks", "y", "--replace", "0 s", code=3).startswith("ERROR '0 s' is in 2 lines")
    scene.run("note", "Nobody Here", "x", code=3)
    # A note on one of the app's topics goes to the user's file; both come in one reply.
    scene.run("note", "anima", "My own note.")
    topic = scene.run("guide", "anima")
    assert topic.startswith("# anima") and topic.endswith("- My own note.")
    guide = scene.run("guide")
    assert "`tasks`" in guide and "MOVE" not in guide
    assert "Topics:" in scene.run("guide", "none-topic", code=3)


def test_shell_scripts(scene, tmp_path):
    """The installed img2agent.cmd and img2agent: PowerShell, cmd and Git Bash; spaces, quotes, non-ASCII letters."""
    scene.run("status")
    scene.env.pop("PYTHONPATH"), scene.env.pop("IMG2AGENT_ROOT")
    prompt = "park, (rain:1.2) ||| 5"
    env = {**scene.env, "PYTHONIOENCODING": ""}

    def shell(command: list[str] | str) -> str:
        done = subprocess.run(command, env=env, cwd=scene.root, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout.decode("utf-8").strip()

    if os.name != "nt":
        pytest.skip("Windows")
    assert shell(f'cmd /c .\\img2agent generate "Irène" "{prompt}"') == "Irène_00001_.png"
    power = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
    assert shell(["powershell", "-NoProfile", "-Command", power + f'.\\img2agent generate "Irène" "{prompt}"']) == "Irène_00002_.png"
    bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    if bash.is_file():
        assert shell([str(bash), "-c", f"./img2agent generate 'Irène' '{prompt}, \"q\"'".replace('||| 5, "q"', ', "q" ||| 5')]) == "Irène_00003_.png"
        assert scene.fake.submitted[-1]["5"]["inputs"]["text"].endswith('(rain:1.2), "q"')
    texts = [w["5"]["inputs"]["text"] for w in scene.fake.submitted[:2]]
    assert all(t.endswith("park, (rain:1.2)") for t in texts)


def test_installed_guide_is_the_single_source(tmp_path):
    notes.install(tmp_path)
    template = (notes.GUIDE / "SKILL.md").read_text(encoding="utf-8")
    source = notes.render(template, tmp_path / "notes")
    # Topics missing from an empty notes folder are not mentioned; once a topic exists it is in the index.
    assert "guide user" not in source and "showcase`" not in source and "[[" not in source and "img2agent guide anima" in source
    (tmp_path / "notes").mkdir()
    for name in notes.OWN_TOPICS:
        (tmp_path / "notes" / f"{name}.md").write_text(f"# {name}\n", encoding="utf-8")
    notes.install(tmp_path)
    full = (tmp_path / notes.SKILLS[0]).read_text(encoding="utf-8")
    assert "`img2agent guide user`" in full and "[[" not in full and all(f"- `{n}`:" in full for n in ("tiers", "tasks", "showcase"))
    source = full
    assert all((tmp_path / name).read_text(encoding="utf-8") == source for name in notes.SKILLS)
    assert notes.main_text(tmp_path / "notes") in source and 3000 <= len(source) <= 4000
    head = source.split("---\n")[1]
    assert re.search(r"^name: img2agent$", head, re.M) and re.search(r"^description: .{40,1024}$", head, re.M)
    # Every command and long option in the guide really exists.
    texts = [source, *(p.read_text(encoding="utf-8") for p in (notes.GUIDE / "topics").glob("*.md"))]
    parser = cli.build()
    commands = next(a for a in parser._actions if a.dest == "command").choices
    options = {o for c in commands.values() for a in c._actions for o in a.option_strings}
    for text in texts:
        assert set(re.findall(r"(?m)(?:`|^ {4})(?:\.[\\/])?img2agent ([a-z][a-z-]+)", text)) <= set(commands), text[:40]
        assert set(re.findall(r"(?<![\w-])--[a-z0-9][a-z0-9-]*", text)) <= options, text[:40]
    for topic in re.findall(r"^- ((?:`[a-z]+`(?:, )?)+):", source, re.M):
        for name in re.findall(r"`([a-z]+)`", topic):
            assert (notes.GUIDE / "topics" / f"{name}.md").is_file() or name in ("user", "tiers", "tasks", "showcase")
    old = (tmp_path / "AGENTS.md").stat().st_mtime_ns
    notes.install(tmp_path)
    assert (tmp_path / "AGENTS.md").stat().st_mtime_ns == old


def test_backup_carries_the_knowledge(m):
    folder = m.knowledge.folder
    folder.mkdir()
    (folder / "anima.md").write_text("# anima\n- old\n", encoding="utf-8")
    name = m.backups.take()
    assert name and not m.backups.take()
    (folder / "anima.md").write_text("# anima\n- new\n", encoding="utf-8")
    m.backups.request_restore(name)
    from img2agent.backup import apply_pending_restore

    root = m.root
    m.close()
    apply_pending_restore(root)
    assert "old" in (folder / "anima.md").read_text(encoding="utf-8") and not (root / "data" / "notes").exists()


@pytest.mark.parametrize(("meta", "expected"), [
    ({"ss_resolution": "(1024, 1024)"}, "1024x1024"), ({"ss_resolution": "768"}, "768x768"),
    ({"ss_resolution": "None", "ss_datasets": json.dumps([{"resolution": [1024, 1024]}, {"resolution": [512, 768]}, {"resolution": [1024, 1024]}])}, "1024x1024, 512x768"),
    ({"modelspec.resolution": "1024x1024"}, "1024x1024"), ({"ss_resolution": "(640, 640)", "modelspec.resolution": "1024x1024"}, "640x640"),
    ({"ss_datasets": "broken"}, ""), ({}, "")])
def test_training_resolution_variants(meta, expected):
    from img2agent.epoch import training_info

    assert training_info(meta).resolution == expected


def test_compact_ranges():
    assert cli.file_ranges(["a_00001_.png", "a_00002_.png", "b_00003_.png", "a_00009_FAV.png"]) == "a_{00001-00002}_.png, b_00003_.png, a_00009_FAV.png"
    assert cli.number_ranges([5, 6, 7, 1, 3]) == "5-7,1,3"
    assert models.TestRequest().prompts == []


def test_like_this_but_with_a_difference(scene):
    first = scene.run("generate", "Irène", "park, smile, hat", "--seed", "11")          # fake PNG 64x96: the size comes from the image itself
    name = re.search(r"\S.*?\.png", first).group()
    out = scene.json("generate", "--source", name, "--add", "holding umbrella", "--remove", "hat")
    flow = scene.fake.submitted[-1]
    text = max((str(n["inputs"].get("text", "")) for n in flow.values()), key=len)
    assert "park, smile, holding umbrella" in text and "hat" not in text.split(", ") and out["images"][0]["seed"] == 11
    assert (64, 96) in [(n["inputs"].get("width"), n["inputs"].get("height")) for n in flow.values()]
    # Spelling differences are forgiven; option errors say what to do.
    assert "seed 11" in scene.run("image", name.replace("_", " ").replace(".png", "").upper())
    assert "Not in the image's scene: boat" in scene.run("generate", "--source", name, "--remove", "boat", code=2)
    assert "--add" in scene.run("generate", "Irène", "sea", "--add", "x", code=2) and "--source" in scene.run("generate", "--source", name, "--file", "x", code=2)
    near = scene.run("image", name.replace("00001", "00009"), code=3)
    assert "Closest" in near and name in near


def test_upscale_says_sizes_and_the_factor_is_real(scene):
    name = re.search(r"\S.*?\.png", scene.run("generate", "Irène", "park, smile", "--seed", "11")).group()
    for args, size in (((), "128x192"), (("--factor", "4"), "256x384"), (("--factor", "1.5"), "96x144"), (("--hires",), "96x144")):
        out = scene.run("upscale", name, *args)
        assert f"64x96 → {size}" in out, out
    big = re.search(r"\S.*?Upscale.*?\.png", scene.run("upscale", name)).group()
    line = scene.run("image", big)
    assert line.startswith("seed 11 128x192 (upscale") and name in line and line.endswith("park, smile")


def test_dry_run_names_the_limit_and_the_option(scene):
    out = scene.run("generate", "Irène,Blair", *[f"p{n}" for n in range(6)], "--dry-run")
    assert out.startswith("12 images") and "limit 10" in out and "--approved" in out


def test_character_lists_every_version_with_differences(scene):
    scene.run("character-add", "Irène 2", "--copy", "Irène", "--variant", "2", "--size", "1024x1024", "--base", "masterpiece, 1girl, irn_xy, blue hair")
    out = scene.run("character", "Irène")
    assert "no LoRA" in out and "Irène/2: no LoRA · 1024x1024 · base + blue hair · base − red hair" in out


def test_missing_own_topic_is_not_an_error(scene):
    assert "No notes on this topic yet" in scene.run("guide", "user")


def test_llm_tables_never_push_out_the_users(m):
    from conftest import finish

    v = add_sdxl(m, "Aqua")
    spec = lambda text: models.SaveGrid(columns=[models.Column(variant_id=v.id)], rows=[models.Row(prompt=text)])     # noqa: E731

    def run(text: str, source: str) -> str:
        table = m.tables.save("", spec(text), source)
        finish(m, m.queue.add(m.tables.produce(table, models.GenerateGrid()), source))
        return table

    mine = [run("a", "user"), run("b", "user")]
    others = [run(t, "llm:Claude") for t in "cde"]
    assert {t["id"] for t in m.tables.list()} == {*mine, others[-1]}
    m.tables.save(others[-1], spec("changed by the user"))                  # now the user's
    last = run("f", "llm:Claude")
    assert {t["id"] for t in m.tables.list()} == {*mine, others[-1], last}


def test_upscaled_test_image_does_not_reveal_its_prompt(m, fake):
    from conftest import finish

    from img2agent import upscale

    v = add_sdxl(m, "Aqua")
    m.test_prompts.save([models.TestPrompt(name="G", prompt="hidden test prompt", seed=5, family="sdxl")])
    table = m.tables.save("", models.SaveGrid(columns=[models.Column(variant_id=v.id)], test_prompts=[m.test_prompts.load()[0].id]))
    done = finish(m, m.queue.add(m.tables.produce(table, models.GenerateGrid())))
    big = finish(m, m.queue.add(upscale.build(m, models.UpscaleRequest(images=[done.items[0].image])))).items[0].image
    assert "test prompt" in m.outputs.image_info(big).extra and not m.outputs.llm_visible(big)
