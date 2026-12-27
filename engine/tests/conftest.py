"""Shared setup: every test runs in its own temporary data root with its own fake ComfyUI; real data, the real
ComfyUI and the desktop are not touched."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest
from fake_comfy import ANIMA_KEYS, LORAS, SDXL_KEYS, FakeComfy, anima_workflow, sample_workflow, write_lora

from img2agent import comfy, connection, fileio, locks, models
from img2agent.characters import Version
from img2agent.engine import Engine


locks.STRICT = True          # any path that breaks the lock order, or does slow work under a lock, fails in the tests


@pytest.fixture(autouse=True)
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMG2AGENT_ROOT", str(tmp_path / "default"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("IMG2AGENT_GALLERY", str(tmp_path / "custom"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("IMG2AGENT_COMFY_PORTS", "9")          # a real ComfyUI is never looked for
    monkeypatch.setattr(fileio, "desktop_dir", lambda: tmp_path / "Desktop")
    monkeypatch.setattr(comfy, "find_launcher", lambda _configured="": None)
    monkeypatch.setattr(comfy, "launch_detached", lambda _p: pytest.fail("tried to open the real ComfyUI"))
    monkeypatch.setattr(connection, "RETRY_SECONDS", 0.1)
    monkeypatch.setattr(connection, "FAILURE_CACHE", 0.0)


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[FakeComfy]:
    server = FakeComfy()
    server.ws_steps, server.ws_step_delay = 2, 0.001
    server.output_dir = tmp_path / "ComfyUI" / "output"
    server.output_dir.mkdir(parents=True)
    loras = tmp_path / "ComfyUI" / "models" / "loras"
    for name in LORAS:
        write_lora(loras / name.replace("\\", "/"), SDXL_KEYS)
    yield server
    server.hold.set()
    server.close()


def make_engine(root: Path, url: str) -> Engine:
    m = Engine(root)
    m.free_delay = 0
    m.settings.update({"comfy_address": url, "comfy_auto_start": False})
    return m


@pytest.fixture
def m(tmp_path: Path, fake: FakeComfy) -> Iterator[Engine]:
    """Engine with a running queue."""
    engine = make_engine(tmp_path / "root", fake.url)
    engine.start()
    yield engine
    fake.hold.set()
    engine.close()


@pytest.fixture
def quiet(tmp_path: Path, fake: FakeComfy) -> Iterator[Engine]:
    """Engine whose threads are not started: jobs stay in the queue."""
    engine = make_engine(tmp_path / "root", fake.url)
    yield engine
    engine.close()


def add_sdxl(m: Engine, name: str = "Trial", loras: int = 1, base: str = "masterpiece, 1girl, T0k3n, red hair,", **kw: Any) -> Version:
    flow = sample_workflow(loras)
    flow["9"]["inputs"]["filename_prefix"] = name
    return m.characters.create(Version("", "", name, base, "3", "text", flow), "user", name, **kw)[1]


def add_anima(m: Engine, name: str = "Anime (Anima)", loras: int = 0, base: str = "score_7, 1girl, k1z,", **kw: Any) -> Version:
    flow = anima_workflow(loras)
    flow["10"]["inputs"]["filename_prefix"] = name
    return m.characters.create(Version("", "", name, base, "5", "text", flow), "user", name, **kw)[1]


def anima_lora(m: Engine, fake: FakeComfy, name: str, keys: list[str] | None = None, **meta: str) -> Path:
    if name not in fake.loras:
        fake.loras.append(name)
    return write_lora(Path(m.lora_dir()) / name.replace("\\", "/"), keys or ANIMA_KEYS, meta or None)


def wait(check: Callable[[], Any], seconds: float = 15) -> Any:
    end = time.time() + seconds
    while time.time() < end:
        if value := check():
            return value
        time.sleep(0.01)
    raise AssertionError("the expected state did not come")


def finish(m: Engine, job_id: str) -> models.JobDetail:
    """Waits until the job is finished."""
    wait(lambda: m.queue.row(job_id)["status"] in ("finished", "stopped", "paused") and m.queue.running != job_id)
    return m.queue.detail(job_id)


def request(names: list[str], prompt: str = "smile, park", **kw: Any) -> models.GenerationRequest:
    return models.GenerationRequest(characters=names, prompt=prompt, **kw)
