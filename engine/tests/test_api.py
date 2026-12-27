"""HTTP/WebSocket API: keys, agent limits, the waiting request, events, serving images; and the engine process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from conftest import add_anima, add_sdxl, anima_lora, finish, wait
from fastapi.testclient import TestClient
from fake_comfy import png_bytes, sample_workflow

from img2agent import api, comfy, fileio, models

APP, LLM = {"x-key": "window"}, {"x-key": "artificial", "x-client": "Claude"}


@pytest.fixture
def web(m):
    app = api.create(m, api.Keys("window", "artificial"), origins=("http://localhost:5173",))
    with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        yield client


def body(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def test_key_origin_and_host_are_required(m):
    client = TestClient(api.create(m, api.Keys("a", "b"), port=5000), base_url="http://127.0.0.1:5000")
    assert body(client.get("/status"), 401)["code"] == "bad_key"
    assert client.get("/status", headers={"x-key": "a"}).status_code == 200
    assert client.get("/status", headers={"x-key": "a", "origin": "https://bad.example"}).status_code == 403
    assert client.get("/status", headers={"x-key": "a", "host": "bad.example:5000"}).status_code == 403
    assert client.post("/queue/resume?key=a").status_code == 401            # a key in the address only works for GET


def test_llm_can_produce_but_not_delete_or_change_settings(web, m):
    v = add_sdxl(m, "Aqua")
    for method, path in (("GET", "/settings"), ("PATCH", "/settings"), ("POST", "/variants/delete"), ("POST", "/characters/bulk"),
                         ("GET", "/epoch"), ("GET", "/test-prompts"), ("POST", "/history/undo"), ("POST", "/close"), ("GET", "/grids")):
        assert web.request(method, path, headers=LLM, json={}).status_code == 403, path
    body(web.patch(f"/variants/{v.id}", headers=LLM, json={"cfg": 5}))
    assert m.characters.history()[0]["source"] == "llm:Claude"
    m.update_settings({"llm_can_edit_characters": False})
    assert web.patch(f"/variants/{v.id}", headers=LLM, json={"cfg": 6}).status_code == 403
    assert web.patch("/templates/sdxl", headers=LLM, json={"changes": {"steps": 9}}).status_code == 403
    m.update_settings({"llm_enabled": False})
    assert body(web.get("/status", headers=LLM), 403)["code"] == "llm_disabled"
    assert web.get("/status", headers=APP).status_code == 200


def test_approval_limit_is_enforced_by_the_engine(web, m, fake):
    add_sdxl(m, "Aqua")
    m.update_settings({"approval_limit": 3})
    req = {"characters": ["Aqua"], "prompt": "a", "count": 4}
    assert body(web.post("/generate", headers=LLM, json={**req, "dry_run": True}))["plan"]["needs_approval"]
    assert body(web.post("/generate", headers=LLM, json=req), 403)["code"] == "needs_approval" and fake.submitted == []
    asked = body(web.post("/generate", headers=LLM, json={**req, "ask_approval": True}))["job"]
    assert asked["status"] == "awaiting_approval" and web.post(f"/jobs/{asked['id']}/approve", headers=LLM).status_code == 403
    body(web.post(f"/jobs/{asked['id']}/approve", headers=APP))
    assert finish(m, asked["id"]).completed == 4
    assert body(web.post("/generate", headers=LLM, json={**req, "approved": True, "wait": True}))["job"]["completed"] == 4
    assert body(web.post("/generate", headers=APP, json={**req, "wait": True}))["job"]["source"] == "user"


def test_one_request_many_characters_and_prompts_waits_for_the_end(web, m):
    add_sdxl(m, "Aqua"), add_anima(m, "Alice (Anima)")
    out = body(web.post("/generate", headers=LLM, json={"characters": ["Aqua", "Alice"], "prompts": ["a", "b"], "wait": True, "contact": 200}))
    assert (out["job"]["status"], len(out["images"]), out["job"]["source"]) == ("finished", 4, "llm:Claude")
    assert out["images"][0]["seed"] == out["images"][2]["seed"]
    assert all(Path(g["path"]).is_file() for g in out["images"]) and Path(out["contact"][0]).is_file()
    again = body(web.get(f"/jobs/{out['job']['id'][-4:]}/wait", headers=LLM))
    assert len(again["images"]) == 4


def test_llm_stops_only_llm_jobs(web, m, fake):
    add_sdxl(m, "Aqua")
    fake.hold.clear()
    mine = body(web.post("/generate", headers=APP, json={"characters": ["Aqua"], "prompt": "a"}))["job"]["id"]
    wait(lambda: m.queue.row(mine)["status"] == "running")
    theirs = body(web.post("/generate", headers=LLM, json={"characters": ["Aqua"], "prompt": "b"}))["job"]["id"]
    assert web.post(f"/jobs/{mine}/stop", headers=LLM, json={}).status_code == 403
    body(web.post(f"/jobs/{theirs}/stop", headers=LLM, json={}))
    assert body(web.get("/queue", headers=LLM))["queued"] == []


def test_epoch_material_is_hidden_from_llms(web, m, fake):
    anima_lora(m, fake, "Training\\girl-05.safetensors", ss_output_name="girl", ss_epoch="5")
    m.update_settings({"training_folder": "Training"})
    body(web.patch("/epoch/girl", headers=APP, json={"lock": True, "prompts": [{"prompt": "hidden"}]}))
    job = body(web.post("/epoch/girl/generate", headers=APP, json={}))["job"]
    done = finish(m, job["id"])
    assert job["kind"] == "epoch" and done.completed
    image = done.items[0].image
    assert web.get(f"/jobs/{job['id']}", headers=LLM).status_code == 403
    assert body(web.get("/jobs", headers=LLM)) == []
    assert body(web.get("/outputs", headers=LLM))["total"] == 0 and body(web.get("/outputs", headers=APP))["total"] > 0
    for path in (f"/image/{image}", f"/image-info?image={image}", f"/draft?image={image}"):
        assert web.get(path, headers=LLM).status_code == 403
        assert web.get(path, headers=APP).status_code == 200
    table = body(web.get("/grids/e:girl", headers=APP))
    key = table["columns"][0]["key"]
    body(web.patch("/grids/e:girl/column", headers=APP, params={"key": key}, json={"status": "finalist", "note": "good"}))
    body(web.post("/epoch/girl/winner", headers=APP, json={"key": key}))
    body(web.post("/release", headers=APP, json={"project": "girl", "name": "Girl"}))
    info = body(web.get("/release/Girl", headers=LLM))["info"]
    assert info["winner"]["note"] == "good" and "hidden" not in json.dumps(info)
    assert web.post("/release/Girl/showcase", headers=LLM, json={"images": [image]}).status_code == 403
    outside = m.root / "x.png"
    outside.write_bytes(png_bytes())
    assert web.post("/release/Girl/showcase", headers=LLM, json={"images": [str(outside)]}).status_code == 403


def test_llm_sees_only_character_and_own_images(web, m, fake):
    """Epoch images made elsewhere cannot be recognised from the records, so the list names what is allowed."""
    anima_lora(m, fake, "Training\\girl-05.safetensors", ss_output_name="girl", ss_epoch="5")
    m.update_settings({"training_folder": "Training"})
    v = add_anima(m, "Alice (Anima)")
    old = "girl film e8_00001_.png"
    for name in (old, "Alice (Anima)_00077_.png"):
        (fake.output_dir / name).write_bytes(png_bytes(sample_workflow(1)))
    m.outputs.scan()
    body(web.patch("/epoch/girl", headers=APP, json={"references": [{"kind": "variant", "value": v.id}], "prompts": [{"prompt": "hidden"}]}))
    done = finish(m, body(web.post("/epoch/girl/generate", headers=APP, json={}))["job"]["id"])
    tests = [o.image for o in done.items]
    mine = finish(m, body(web.post("/upscale", headers=APP, json={"images": [tests[0]], "method": "esrgan"}))["job"]["id"])
    m.db.run("DELETE FROM cells")               # hidden even if the test was cleaned up
    assert [i["image"] for i in body(web.get("/outputs", headers=LLM))["items"]] == ["Alice (Anima)_00077_.png"]
    assert body(web.get("/jobs", headers=LLM)) == []
    assert "hidden" not in web.get("/queue", headers=LLM).text + web.get("/status", headers=LLM).text
    assert web.get(f"/jobs/{mine.id}", headers=LLM).status_code == 403
    source = m.db.value("SELECT input FROM job_items WHERE job_id=?", mine.id)
    for ref in (old, *tests, mine.items[0].image, source, str(fake.output_dir / old)):
        for path in ("/upscale/info", "/png-summary"):
            assert web.get(path, headers=LLM, params={"image": ref}).status_code == 403, ref
        for path, req in (("/generate", {"characters": [v.id], "img2img": ref}), ("/upscale", {"images": [ref]}), ("/variation", {"image": ref}),
                          ("/characters/png", {"image": ref, "name": "X"})):
            assert web.post(path, headers=LLM, json=req).status_code == 403, (path, ref)
        if ref != source and not Path(ref).is_absolute():
            for path in (f"/image/{ref}", f"/image-info?image={ref}", f"/draft?image={ref}"):
                assert web.get(path, headers=LLM).status_code == 403, path
            assert web.post("/contact", headers=LLM, json={"images": [ref]}).status_code == 403
            assert web.post("/favorite", headers=LLM, json={"image": ref}).status_code == 403
    assert web.get(f"/input/{source}", headers=LLM).status_code == 403
    assert web.get("/image/Alice (Anima)_00077_.png", headers=LLM).status_code == 200
    own = body(web.post("/generate", headers=LLM, json={"characters": [v.id], "prompt": "park", "wait": True}))["images"][0]["image"]
    m.characters.delete([v.id], "user")             # its own job's image stays available even if the character is deleted
    assert web.get(f"/image/{own}", headers=LLM).status_code == 200
    up = body(web.post("/upload?name=outside.png", headers=LLM, content=png_bytes(sample_workflow(1))))["image"]
    assert web.get("/png-summary", headers=LLM, params={"image": up}).status_code == 200


def test_images_thumbnails_and_caching(web, m, fake):
    (fake.output_dir / "Sub").mkdir()
    (fake.output_dir / "Sub" / "Aqua_00001_.png").write_bytes(png_bytes(sample_workflow(1), size=(800, 1200)))
    big = web.get("/image/Sub/Aqua_00001_.png?key=window&v=1")
    assert big.headers["content-type"] == "image/png" and "immutable" in big.headers["cache-control"]
    small = web.get("/image/Sub/Aqua_00001_.png?size=200", headers=APP)
    assert small.headers["content-type"] == "image/webp" and len(small.content) < len(big.content) or small.content[:4] == b"RIFF"
    assert web.get("/image/Sub/Aqua_00001_.png?size=200", headers={**APP, "if-none-match": small.headers["etag"]}).status_code == 304
    assert web.get("/image/Sub/Aqua_00001_.png", headers={**APP, "range": "bytes=0-9"}).status_code == 206
    for bad in ("../hidden.png", "Sub/..%2F..%2Fx.png", "C:%5Cx.png"):
        assert web.get(f"/image/{bad}", headers=APP).status_code in (400, 404)
    new = body(web.post("/favorite", headers=APP, json={"image": "Sub/Aqua_00001_.png"}))["image"]
    assert new == "Sub/Aqua_00001_FAV.png"
    assert web.get("/image/Sub/Aqua_00001_.png", headers=APP).status_code == 200         # found under the old name too


def test_uploads_drafts_and_png_character(web, m):
    v = add_sdxl(m, "Aqua", base="(masterpiece, best quality), 1girl, T0k3n")
    data = png_bytes(sample_workflow(1))
    draft = body(web.post("/draft?name=x.png", headers=APP, content=data))
    assert draft["prompt"] == "red hair" and draft["variants"] == [v.id] and draft["family"] == "sdxl"
    text = "# note\n(masterpiece, best quality), 1girl, T0k3n, park ||| 7\nfree text".encode()
    assert body(web.post("/draft?name=x.txt", headers=APP, content=text))["prompt"] == "# note\npark ||| 7\nfree text"
    up = body(web.post("/upload?name=source.png", headers=APP, content=data))
    assert (up["name"], up["width"]) == ("source.png", 64)
    assert body(web.get("/png-summary", headers=APP, params={"image": up["image"]}))["prompt_field"] == "3.text"
    assert body(web.post("/characters/png", headers=APP, json={"image": up["image"], "name": "New"}))["character"]["name"] == "New"
    assert body(web.post("/upload?name=x.png", headers=APP, content=b"broken"), 400)["error"].startswith("This file is not an image")
    assert body(web.get("/upscale/info", headers=APP, params={"image": up["image"]}))["auto_factor"] == 2


def test_errors_are_readable(web):
    assert "steps" in body(web.post("/generate", headers=APP, json={"characters": ["x"], "overrides": {"steps": 0}}), 422)["error"]
    assert body(web.post("/generate", headers=APP, json={"characters": ["none"], "prompt": "a"}), 404)["code"] == "not_found"
    assert "absent" in body(web.post("/generate", headers=APP, json={"characters": ["x"], "absent": 1}), 422)["error"]


def test_events_and_window_state(web, m, fake):
    add_sdxl(m, "Aqua")
    fake.ws_previews = True
    with web.websocket_connect("/events?key=window") as ws:
        assert ws.receive_json()["kind"] == "hello"
        wait(lambda: m.has_window)
        ws.send_json({"kind": "watch", "open": True})
        wait(lambda: m.watching)
        body(web.post("/generate", headers=APP, json={"characters": ["Aqua"], "prompt": "a"}))
        kinds, frame = [], None
        while "job" not in kinds or kinds[-1] != "queue":
            message = ws.receive()
            if message.get("bytes"):
                size = int.from_bytes(message["bytes"][:4], "big")
                frame = (json.loads(message["bytes"][4:4 + size]), message["bytes"][4 + size:][:2])
            else:
                kinds.append(json.loads(message["text"])["kind"])
        assert frame[0]["kind"] == "image/jpeg" and frame[1] == b"\xff\xd8" and "progress" in kinds and "comfy" in kinds
    wait(lambda: not m.has_window and not m.watching)
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), web.websocket_connect("/events?key=artificial") as ws:
        ws.receive_json()


def test_window_notices_comfy_closing_and_opening(web, m, fake):
    with web.websocket_connect("/events?key=window"):
        wait(lambda: m.link.state == "open")
        m.settings.current.comfy_address = "127.0.0.1:9"
        m.link.reset()
        wait(lambda: m.link.state == "closed")
        m.settings.current.comfy_address = fake.url
        wait(lambda: m.link.state == "open")


def test_every_route_and_model_is_documented():
    docs = Path(__file__).resolve().parents[2] / "docs" / "API.md"
    text = docs.read_text(encoding="utf-8")
    routes = [r for r in _routes() if r not in text]
    assert not routes, f"missing in API.md: {routes} (run tools/generate_docs.py)"


def test_typescript_types_are_current():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "tools" / "generate_docs.py"
    spec = importlib.util.spec_from_file_location("generate_docs", path)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert tool.TYPES.read_text(encoding="utf-8") == tool.typescript(), "run tools/generate_docs.py"


def _routes() -> list[str]:
    from tools_path import routes

    return [f"`{method} {path}`" for method, path in routes()]


# --- Process ----------------------------------------------------------------------------------------------

def start(root: Path, *extra: str) -> tuple[subprocess.Popen, dict]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([sys.executable, "-m", "img2agent", "--root", str(root), *extra], stdout=subprocess.PIPE, text=True,
                            env=env, cwd=Path(__file__).resolve().parents[1])
    return proc, json.loads(proc.stdout.readline())


def call(root: Path, path: str, method: str = "GET", window: bool = True):
    info = json.loads((fileio.window_file(root) if window else root / ".engine.json").read_text(encoding="utf-8"))
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}{path}", method=method, headers={"x-key": info["key"]})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def test_engine_process_single_instance_shutdown_and_backup(tmp_path):
    root = tmp_path / "root"
    (root / "data").mkdir(parents=True)
    (root / "data" / "settings.json").write_text(json.dumps({"comfy_address": "127.0.0.1:9", "comfy_auto_start": False}), encoding="utf-8")
    proc, ready = start(root)
    try:
        assert ready["ready"] and call(root, "/status")["client"] == "app"
        assert call(root, "/status", window=False)["client"] == "llm"
        second, info = start(root)
        assert second.wait(20) == 3 and info == {
            "ready": False, "running": True, "port": ready["port"], "pid": ready["pid"], "window": ready["window"]}
        call(root, "/close", "POST")
        assert proc.wait(20) == 0
    finally:
        proc.kill()
    # The window's key is never written to the folder agents work in; it is deleted on closing.
    assert not Path(ready["window"]).is_relative_to(root) and not Path(ready["window"]).exists()
    assert not (root / ".engine.json").exists() and len(list((root / "backups").glob("backup-*.zip"))) == 1


def test_idle_engine_closes_itself(tmp_path):
    root = tmp_path / "root"
    started = time.time()
    proc, _ = start(root, "--idle", "0.5")
    try:
        assert proc.wait(25) == 0 and time.time() - started < 25
    finally:
        proc.kill()


def test_concurrent_edits_are_safe(web, m):
    versions = [add_sdxl(m, f"K{n}") for n in range(4)]
    errors = []

    def work(v):
        for n in range(8):
            r = web.patch(f"/variants/{v.id}", headers=APP, json={"steps": 10 + n})
            if r.status_code != 200:
                errors.append(r.text)

    threads = [threading.Thread(target=work, args=(v,)) for v in versions]
    [t.start() for t in threads], [t.join() for t in threads]
    assert not errors and all(m.characters.version(v.id)[1].params["steps"] == 17 for v in versions)
    assert models.Status(**body(web.get("/status", headers=APP))).variant_count == 4


def test_restart_asks_before_cutting_a_running_job(web, m, fake, monkeypatch):
    launcher, closed = Path("C:/x/ComfyUI.exe"), []
    monkeypatch.setattr(comfy, "find_launcher", lambda _c="": launcher)
    monkeypatch.setattr(comfy, "close_app", lambda path, _alive, *_a: closed.append(path) or True)
    v = add_sdxl(m, "Aqua")
    fake.hold.clear()
    job = body(web.post("/generate", headers=APP, json={"characters": [v.id], "prompt": "park"}))["job"]["id"]
    wait(lambda: m.queue.busy)
    assert body(web.post("/comfy/restart", headers=APP, json={}), 409)["code"] == "job_running" and not closed
    assert body(web.post("/comfy/restart", headers=APP, json={"force": True}))["status"] == "open" and closed == [launcher]
    fake.hold.set()
    finish(m, job)
    fake._history.clear()
    body(web.post("/comfy/restart", headers=APP, json={}))
    m.update_settings({"comfy_address": "192.0.2.1:8000"})
    assert "another computer" in body(web.post("/comfy/restart", headers=APP, json={}), 400)["error"]


def test_closing_the_app_falls_back_to_force(monkeypatch):
    scripts = []
    monkeypatch.setattr(comfy.subprocess, "run", lambda args, **_kw: scripts.append(args[-1]))
    monkeypatch.setattr(comfy.time, "sleep", lambda _s: None)
    assert comfy.close_app(Path("C:/x/ComfyUI.exe"), lambda: len(scripts) < 2, 0.05)
    assert "CloseMainWindow" in scripts[0] and "taskkill" in scripts[1]


def test_settings_page_helpers(web, m, fake, tmp_path):
    assert body(web.post("/comfy/test", headers=APP))["open"] is True
    rows = {r["field"]: r for r in body(web.get("/folders", headers=APP))}
    assert rows["output_folder"]["exists"] and rows["output_folder"]["automatic"]
    assert not rows["training_folder"]["exists"] and rows["training_folder"]["path"].endswith("LoRA Test")
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "store.git")], check=True)
    assert body(web.post("/backup/test", headers=APP, json={"address": str(tmp_path / "store.git")}))["ok"]
    failed = body(web.post("/backup/test", headers=APP, json={"address": str(tmp_path / "none.git")}), 400)
    assert "none.git" not in failed["error"] and failed["hint"]
    v = add_sdxl(m, "Aqua")
    done = finish(m, body(web.post("/generate", headers=APP, json={"characters": [v.id], "prompt": "park"}))["job"]["id"])
    info = body(web.get("/image-info", headers=APP, params={"image": done.items[0].image}))
    assert (info["steps"], info["cfg"], info["model"], info["extra"]) == (25, 7, "model_a.safetensors", "park")
    assert len(body(web.get("/jobs?kind=generation,upscale", headers=APP))) == 1 and not body(web.get("/jobs?kind=upscale,grid", headers=APP))
