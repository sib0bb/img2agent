"""Finding ComfyUI, its folders and models on an unknown computer, and the setup check. No real ComfyUI is contacted."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import add_sdxl, finish, make_engine, request, wait
from fake_comfy import ANIMA_KEYS, SDXL_KEYS, FakeComfy, write_lora
from test_api import APP, LLM, body, web  # noqa: F401

from img2agent import AppError, comfy, connection, models, planner, setup
from img2agent.engine import Engine

real_find_launcher, real_launch = comfy.find_launcher, comfy.launch_detached
FILES = {"UNETLoader": {"unet_name": ["anima-turbo-v1.1.safetensors"]}, "CLIPLoader": {"clip_name": ["qwen_3_06b_base.safetensors"]},
         "VAELoader": {"vae_name": ["qwen_image_vae.safetensors"]}}


def port_of(fake: FakeComfy) -> str:
    return fake.url.rsplit(":", 1)[1]


def items(m: Engine) -> dict[str, models.SetupItem]:
    return {i.id: i for i in setup.check(m).items}


@pytest.fixture
def stranger():
    """Another program on one of the ports: answers everything with an empty JSON object."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # noqa: ANN002
            pass

        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def auto(tmp_path, fake, monkeypatch):
    """An engine without a typed address."""
    monkeypatch.setenv("IMG2AGENT_COMFY_PORTS", f"9,{port_of(fake)}")
    engine = make_engine(tmp_path / "root", "")
    yield engine
    engine.close()


# --- Address ---------------------------------------------------------------------------------------------------

def test_default_ports_and_tests_never_look_at_them(monkeypatch):
    monkeypatch.delenv("IMG2AGENT_COMFY_PORTS")
    assert comfy.automatic_ports() == [8188, 8000]
    monkeypatch.setenv("IMG2AGENT_TEST", "1")
    assert comfy.automatic_ports() == [9]


def test_comfy_is_found_on_the_second_port_and_generates(auto, fake):
    started = time.time()
    assert auto.link.check() and time.time() - started < 2
    assert auto.link.host() == f"http://{fake.url}" and auto.link.describe().address == fake.url
    auto.start()
    v = add_sdxl(auto)
    assert finish(auto, auto.queue.add(planner.build(auto, request([v.id])), "user")).status == "finished"


def test_another_program_on_the_port_is_not_taken_for_comfy(auto, fake, stranger, monkeypatch):
    monkeypatch.setenv("IMG2AGENT_COMFY_PORTS", f"{stranger},{port_of(fake)}")
    assert auto.link.check() and auto.link.host().endswith(port_of(fake))
    auto.update_settings({"comfy_address": f"127.0.0.1:{stranger}"})        # a typed address is used as it is
    assert not auto.link.check() and "is it the address of ComfyUI" in auto.link.message


def test_comfy_that_moved_to_the_other_port_is_found_again(auto, fake, monkeypatch):
    assert auto.link.check()
    second = FakeComfy()
    monkeypatch.setenv("IMG2AGENT_COMFY_PORTS", f"9,{port_of(second)}")
    try:
        assert auto.link.host() == f"http://{fake.url}"
        fake.close()
        assert auto.link.check(force=True) and auto.link.host() == f"http://{second.url}"
    finally:
        second.close()


def test_not_found_says_where_it_looked_and_does_not_wait(auto, monkeypatch):
    monkeypatch.setenv("IMG2AGENT_COMFY_PORTS", "9,19")
    started = time.time()
    assert not auto.link.check() and time.time() - started < 1.5
    assert "ports: 9, 19" in auto.link.message


def test_port_in_the_start_script_is_tried_first(auto, fake, tmp_path, monkeypatch):
    monkeypatch.setattr(comfy, "find_launcher", real_find_launcher)
    monkeypatch.setenv("IMG2AGENT_COMFY_PORTS", "9")
    script = tmp_path / "run_nvidia_gpu.bat"
    script.write_text(f"rem --port 1\n.\\python_embeded\\python.exe -s ComfyUI\\main.py --port {port_of(fake)}\npause\n", encoding="utf-8")
    assert not auto.link.check()
    auto.update_settings({"comfy_launcher": str(script)})
    assert auto.link.check() and auto.link.host() == f"http://{fake.url}"
    script.write_text("main.py --port=%PORT%", encoding="utf-8")
    assert comfy.launcher_port(script) is None


@pytest.mark.parametrize("address", ["127.0.0.1:x", "127.0.0.1:99999", "http://"])
def test_a_typed_address_that_cannot_work_is_refused(quiet, address):
    with pytest.raises(AppError, match="Not a valid address"):
        quiet.update_settings({"comfy_address": address})


def test_a_late_check_does_not_hide_an_open_connection(auto, fake, monkeypatch):
    auto.window(1)
    try:
        wait(lambda: auto.link._ws is not None and auto.link.state == "open")
        monkeypatch.setattr(comfy, "open_hosts", lambda *_a: [])
        assert not auto.link.check(force=True) and auto.link.state == "open"
        fake.close()
        wait(lambda: auto.link.state == "closed")
    finally:
        auto.window(-1)


# --- Program ---------------------------------------------------------------------------------------------------

def test_desktop_app_is_found_where_its_installer_puts_it(tmp_path):
    assert real_find_launcher() is None
    for name in ("comfyui-electron\\ComfyUI.exe", "ComfyUI\\ComfyUI.exe", "Comfy Desktop\\Comfy Desktop.exe"):
        path = tmp_path / "local" / "Programs" / name.replace("\\", "/")
        path.parent.mkdir(parents=True)
        path.touch()
        assert real_find_launcher() == path
    chosen = tmp_path / "my comfy.bat"
    assert real_find_launcher(str(chosen)) is None          # a chosen file that is gone is not replaced by another ComfyUI
    chosen.touch()
    assert real_find_launcher(str(chosen)) == chosen


SERVER = '''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        raw = json.dumps({"system": {"argv": sys.argv, "cwd": os.getcwd(), "pid": os.getpid()}, "devices": []}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
HTTPServer(("127.0.0.1", int(sys.argv[2])), H).serve_forever()
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows start scripts")
def test_start_script_runs_in_its_folder_and_only_that_comfy_is_closed(tmp_path):
    """Real processes: a stand-in for the portable ComfyUI, started by a .bat in a folder with a space and an ampersand."""
    folder, port = tmp_path / "Comfy & portable", free_port()
    (folder / "ComfyUI").mkdir(parents=True)
    (folder / "ComfyUI" / "main.py").write_text(SERVER, encoding="utf-8")
    script = folder / "run_nvidia_gpu.bat"
    script.write_text(f'@"{sys.executable}" ComfyUI\\main.py --port {port}\n@pause\n', encoding="utf-8")
    other = folder / "other.bat"
    other.touch()
    client = comfy.ComfyClient(f"http://127.0.0.1:{port}", use_websocket=False)
    alive = lambda: bool(comfy.open_hosts([client.base_url], 0.6))  # noqa: E731
    pid = 0
    try:
        real_launch(script)
        wait(alive, 20)
        info = client.system_stats()["system"]
        pid = info["pid"]
        assert Path(info["cwd"]) == folder
        assert client.directories(folder)["base"] == str(folder / "ComfyUI")
        assert not comfy.close_script(other, port, alive, 1) and alive()        # not the one that was chosen
        assert comfy.close_script(script, port, alive) and not alive()
        pid = 0
    finally:
        client.close()
        if pid:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False)


def test_restart_uses_the_way_that_fits_the_program(auto, tmp_path, monkeypatch):
    calls = []
    script = tmp_path / "run.bat"
    script.touch()
    monkeypatch.setattr(comfy, "find_launcher", lambda _c="": script)
    monkeypatch.setattr(comfy, "close_script", lambda path, port, _alive: calls.append((path, port)) or True)
    assert auto.link.restart() and calls == [(script, int(auto.link.host().rsplit(":", 1)[1]))]
    monkeypatch.setattr(comfy, "close_script", lambda *_a: False)
    with pytest.raises(AppError) as error:
        auto.link.restart()
    assert "yourself" in error.value.hint and auto.link.state == "open"
    monkeypatch.setattr(comfy, "find_launcher", lambda _c="": tmp_path / "notes.txt")
    with pytest.raises(AppError, match="not known"):
        auto.link.restart()


# --- Folders ---------------------------------------------------------------------------------------------------

def folders_of(base: Path, output: Path, *more: Path) -> dict[str, list[str]]:
    def of(kind: str) -> list[str]:
        return [str(p) for p in (base / "models" / kind, *(m / kind for m in more), output / kind)]
    return {"custom_nodes": [str(base / "custom_nodes")], "configs": [str(base / "models" / "configs")],
            **{k: of(k) for k in ("loras", "checkpoints", "diffusion_models", "text_encoders", "vae")}}


@pytest.mark.parametrize("argv", [["ComfyUI\\main.py", "--windows-standalone-build"], ["main.py"], []])
def test_portable_and_manual_installs_report_their_folders(auto, fake, tmp_path, argv):
    base = tmp_path / "ComfyUI"
    fake.argv, fake.folder_paths = argv, folders_of(base, base / "output")
    assert Path(auto.comfy_base()) == base and Path(auto.output_dir()) == base / "output"
    assert Path(auto.lora_dir()) == base / "models" / "loras" and auto.library.disk_names()


def test_old_comfy_without_the_folder_list(auto, fake, tmp_path, monkeypatch):
    portable = tmp_path / "ComfyUI"
    (portable / "main.py").touch()
    fake.argv = ["ComfyUI\\main.py"]
    assert not auto.output_dir()                              # a relative path alone says nothing
    script = tmp_path / "run_nvidia_gpu.bat"
    script.touch()
    monkeypatch.setattr(comfy, "find_launcher", lambda _c="": script)
    auto.update_settings({"comfy_launcher": str(script)})
    assert Path(auto.output_dir()) == portable / "output" and Path(auto.lora_dir()) == portable / "models" / "loras"
    fake.argv = [str(portable / "main.py"), "--output-directory=" + str(tmp_path / "pictures")]
    auto.link.reset()
    assert auto.link.check()
    assert Path(auto.output_dir()) == tmp_path / "pictures" and Path(auto.comfy_base()) == portable


def test_shared_model_folders_of_the_desktop_app(auto, fake, tmp_path):
    """The program's own LoRA folder is empty; the files are in a shared folder (extra model paths)."""
    base, shared = tmp_path / "Installs" / "one" / "ComfyUI", tmp_path / "Shared"
    (base / "models" / "loras").mkdir(parents=True)
    write_lora(shared / "models" / "loras" / "Sea" / "coral.safetensors", ANIMA_KEYS)
    (shared / "models" / "loras" / "Sea" / "coral.txt").write_text("https://example.com\ncoral_xy", encoding="utf-8")
    fake.argv = [str(base / "main.py"), "--output-directory", str(shared / "output")]
    fake.folder_paths = folders_of(base, shared / "output", shared / "models")
    assert Path(auto.lora_dir()) == shared / "models" / "loras" and Path(auto.output_dir()) == shared / "output"
    write_lora(base / "models" / "loras" / "new.safetensors", SDXL_KEYS)          # files in both folders are known
    assert auto.library.disk_names() == ["Sea\\coral.safetensors", "new.safetensors"]
    assert auto.library.family("new.safetensors") == ("sdxl", "file") and auto.library.family("Sea\\coral.safetensors") == ("anima", "file")
    assert "coral_xy" in auto.library.note("Sea\\coral.safetensors") and auto.library.hash_of("new.safetensors")


# --- Setup check -------------------------------------------------------------------------------------------------

def test_nothing_is_running(quiet, tmp_path, monkeypatch):
    monkeypatch.setattr(comfy, "find_launcher", real_find_launcher)
    quiet.update_settings({"comfy_address": ""})
    state = setup.check(quiet)
    found = {i.id: i for i in state.items}
    assert not state.connected and not state.models
    assert found["comfy"].state == "missing" and found["comfy"].action.kind == "choose_program" and "run_nvidia_gpu.bat" in found["comfy"].detail
    assert {i.state for i in state.items if i.id != "comfy"} == {"unknown"}
    script = tmp_path / "run.bat"
    script.touch()
    quiet.update_settings({"comfy_launcher": str(script)})
    assert items(quiet)["comfy"].action.kind == "start"
    script.unlink()
    assert "was not found" in items(quiet)["comfy"].detail and items(quiet)["comfy"].action.kind == "choose_program"
    quiet.update_settings({"comfy_launcher": "", "comfy_address": "127.0.0.1:9"})
    assert items(quiet)["comfy"].action.kind == "address"


def test_everything_is_ready(quiet, fake):
    fake.lists = FILES
    state = setup.check(quiet)
    found = {i.id: i for i in state.items}
    assert state.connected and state.models and found["comfy"].detail == f"Connected at {fake.url}"
    assert all(found[k].state == "ok" for k in ("comfy", "output_folder", "lora_folder", "anima_model", "anima_text_encoder", "anima_vae", "upscale", "face"))
    assert found["sdxl_model"].state == "optional"             # one family is enough


def test_missing_files_name_the_file_and_the_folder(quiet, fake):
    fake.lists = {"UNETLoader": {"unet_name": ["flux1-dev.safetensors"]}, "CheckpointLoaderSimple": {"ckpt_name": ["flux1-dev-fp8.safetensors"]}}
    fake.missing_nodes = {"FaceDetailer"}
    state = setup.check(quiet)
    found = {i.id: i for i in state.items}
    assert state.connected and not state.models
    for key, file, folder in (("anima_model", "anima-turbo-v1.1.safetensors", "diffusion_models"), ("anima_text_encoder", "qwen_3_06b_base.safetensors", "text_encoders"),
                              ("anima_vae", "qwen_image_vae.safetensors", "vae")):
        assert found[key].state == "missing" and file in found[key].detail and found[key].detail.endswith(f"models\\{folder}.")
        assert found[key].action.model_dump() == {"kind": "link", "value": setup.ANIMA_PAGE}
    assert found["sdxl_model"].state == "optional" and found["sdxl_model"].action is None
    assert found["face"].state == "optional" and "Impact Pack" in found["face"].detail and found["upscale"].state == "ok"


def test_other_files_that_fit_are_offered_and_used(web, m, fake):  # noqa: F811
    fake.lists = {**FILES, "UNETLoader": {"unet_name": ["animagine-unet.safetensors", "New\\anima-base-v1.0.safetensors", "anima-preview.safetensors"]},
                  "CheckpointLoaderSimple": {"ckpt_name": ["flux1-dev-fp8.safetensors", "sd_xl_base_1.0.safetensors", "sd_xl_refiner_1.0.safetensors"]}}
    before = {i["id"]: i for i in body(web.get("/setup", headers=LLM))["items"]}
    assert before["anima_model"]["state"] == "optional" and before["anima_model"]["action"] == {"kind": "use_model", "value": "New\\anima-base-v1.0.safetensors"}
    assert web.post("/setup/use-models", headers=LLM, json={}).status_code == 403
    half = body(web.post("/setup/use-models", headers=APP, json={"ids": ["sdxl_model"]}))
    assert {i["id"]: i["state"] for i in half["items"]}["anima_model"] == "optional" and half["models"]
    after = body(web.post("/setup/use-models", headers=APP, json={}))
    assert after["models"] and all(i["state"] == "ok" for i in after["items"])
    anima, sdxl = m.templates.load("anima").params, m.templates.load("sdxl").params
    assert anima["checkpoint"] == "New\\anima-base-v1.0.safetensors" and (anima["steps"], anima["cfg"]) == (30, 4.5)
    assert sdxl["checkpoint"] == "sd_xl_base_1.0.safetensors" and sdxl["steps"] == 25
    assert m.templates.describe("anima").previous_exists
    # A first character without a LoRA uses the new files.
    new = body(web.post("/characters", headers=APP, json={"name": "Alice", "family": "anima", "identity": "1girl, red hair"}))
    assert new["character"]["variants"][0]["model"] == "New\\anima-base-v1.0.safetensors" and not new["character"]["variants"][0]["loras"]


def test_a_moved_file_and_the_newest_turbo_win(quiet, fake):
    names = ["anima-base-v1.0.safetensors", "anima-turbo-v1.0.safetensors", "anima-turbo-v1.2.safetensors"]
    fake.lists = {**FILES, "UNETLoader": {"unet_name": names}}
    assert items(quiet)["anima_model"].action.value == "anima-turbo-v1.2.safetensors"
    setup.use_models(quiet, [])
    assert quiet.templates.load("anima").params["steps"] == 10          # still a turbo model
    fake.lists["UNETLoader"]["unet_name"] = ["a\\anima-turbo-v1.2.safetensors", "anima-turbo-v2.0.safetensors"]
    assert items(quiet)["anima_model"].action.value == "a\\anima-turbo-v1.2.safetensors"


def test_a_folder_that_is_gone_and_one_that_is_not_told(quiet, fake, tmp_path):
    fake.argv = ["main.py"]
    quiet.link.reset()
    found = items(quiet)
    assert found["output_folder"].state == "missing" and found["output_folder"].action.model_dump() == {"kind": "folder", "value": "output_folder"}
    assert not setup.check(quiet).connected
    chosen = tmp_path / "pictures"
    chosen.mkdir()
    quiet.update_settings({"output_folder": str(chosen)})
    assert setup.check(quiet).connected
    chosen.rmdir()
    assert "Folder not found" in items(quiet)["output_folder"].detail


def test_comfy_on_another_computer(quiet, tmp_path):
    quiet.update_settings({"comfy_address": "192.0.2.1:8188"})
    first = items(quiet)["comfy"]
    assert first.state == "missing" and "another computer" in first.detail and first.action.kind == "folder"
    with pytest.raises(AppError, match="another computer"):
        quiet.link.start()
    quiet.update_settings({"output_folder": str(tmp_path), "lora_folder": str(tmp_path)})
    assert "another computer" not in items(quiet)["comfy"].detail


def test_setup_command(quiet, fake, capsys, monkeypatch):
    from img2agent import cli

    answer = lambda: json.loads(setup.check(quiet).model_dump_json())  # noqa: E731
    client = type("Client", (), {"get": lambda _self, _path: answer()})()
    text, data, code = cli.setup(client)
    assert code == 0 and text.startswith("Not ready to generate.") and "MISSING · Anima VAE: Download qwen_image_vae.safetensors" in text
    fake.lists = FILES
    text, *_ = cli.setup(client)
    assert text.splitlines()[0] == "Ready to generate." and len(text.splitlines()) == 2 and "SDXL" in text
    assert cli.build().parse_args(["setup"]).command == "setup" and connection.PROBE_SECONDS < 1
