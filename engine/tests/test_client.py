"""ComfyUI client: waiting, lost jobs, crashes, previews, error texts, starting."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from unittest import mock

import pytest
from fake_comfy import sample_workflow

from img2agent import comfy


@pytest.fixture
def client(fake, monkeypatch):
    monkeypatch.setattr(comfy, "POLL_INTERVAL", 0.02)
    fake.ws_steps = 0            # without a websocket: polling
    c = comfy.ComfyClient("http://" + fake.url)
    yield c
    c.close()


@pytest.fixture
def fast_loss(monkeypatch):
    monkeypatch.setattr(comfy, "UNREACHABLE_AFTER", 0.4)
    monkeypatch.setattr(comfy, "QUEUE_CHECK_INTERVAL", 0.05)


def test_check_and_directories(client, fake):
    ok, message = client.check()
    assert ok and "GPU" in message
    assert client.directories()["output"] == str(fake.output_dir)
    assert "euler" in client.options()["samplers"]


def test_validation_error_names_the_missing_value(client, fake):
    fake.fail_validation_for = "Series\\character.safetensors"
    result = client.run(sample_workflow(1), 5)
    assert not result.ok and result.error_kind == comfy.VALIDATION
    assert "Series\\character.safetensors" in result.error and "lora_name" in result.error


def test_waits_until_history_appears(client, fake):
    fake.polls_before_done = 3
    assert client.run(sample_workflow(1), 5).images[0]["filename"] == "ComfyUI_00001_.png"


def test_timeout(client, fake):
    fake.polls_before_done = 10**6
    assert "timeout" in client.run(sample_workflow(1), 0.2).error


def test_running_job_is_not_mistaken_for_a_lost_one(client, fake, fast_loss):
    fake.polls_before_done = 25
    assert client.run(sample_workflow(1), 10).ok


def test_unknown_queue_format_never_counts_as_lost(client):
    replies = iter([{"queue_running": [[0, "p9", {}, {}, []]], "queue_pending": []}, {"queue_running": [{"prompt_id": "p9"}], "queue_pending": []},
                    {"queue_running": [], "queue_pending": [[1, "other", {}, {}, []]]}, {"queue_running": ["odd"], "queue_pending": []}, {"running": []}])
    client._get_json = lambda path, timeout=None: next(replies)
    assert [client.in_queue("p9") for _ in range(5)] == [True, True, False, None, None]


def test_lost_job_after_comfy_restart_fails_fast(client, fake, fast_loss):
    fake.lose_jobs = True
    started = time.time()
    result = client.run(sample_workflow(1), 30)
    assert time.time() - started < 5 and "no longer" in result.error


def test_comfy_going_away_mid_job_fails_fast(client, fake, fast_loss):
    fake.polls_before_done = 10**6
    threading.Timer(0.1, fake.close).start()
    result = client.run(sample_workflow(1), 60)
    assert result.error_kind == comfy.CONNECTION and "closed" in result.error


def test_steps_previews_and_node_report_come_over_the_websocket(client, fake):
    fake.ws_steps, fake.ws_previews = 3, True
    steps, frames = [], []
    result = client.run(sample_workflow(1), 10, on_progress=lambda *s: steps.append(s), on_preview=lambda d, k: frames.append((d[:2], k)))
    assert result.ok and steps == [(1, 3, "5"), (2, 3, "5"), (3, 3, "5")]
    assert frames == [(b"\xff\xd8", "image/jpeg")] * 3
    assert fake.extra_data[-1] == {"preview_method": comfy.PREVIEW_METHOD}
    assert "10" in result.executed and result.session == 1
    # When no preview is wanted, ComfyUI's own setting applies; the LoRA loader comes from the cache this time.
    again = client.run(sample_workflow(1), 10)
    assert fake.extra_data[-1] == {} and "10" not in again.executed and "10" in again.cached


def test_preview_frames_are_read_from_binary_messages():
    def frame(event: int, head: int, body: bytes) -> bytes:
        return event.to_bytes(4, "big") + head.to_bytes(4, "big") + body

    meta, other = (json.dumps(d).encode() for d in ({"prompt_id": "p1", "image_type": "image/png"}, {"prompt_id": "other"}))
    assert comfy._preview_frame(frame(1, 1, b"\xff\xd8j"), "p1") == (b"\xff\xd8j", "image/jpeg")
    assert comfy._preview_frame(frame(4, len(meta), meta + b"\x89PNG"), "p1") == (b"\x89PNG", "image/png")
    for raw in (frame(4, len(other), other + b"\xff\xd8"), frame(3, 5, b"text"), frame(1, 9, b"\xff\xd8"), b"\0\0"):
        assert comfy._preview_frame(raw, "p1") is None


def test_only_our_own_prompt_is_interrupted(client, fake):
    client.interrupt("p7")
    assert fake.interrupted == ["p7"]


def test_comfy_is_started_through_the_shell_not_as_our_child(monkeypatch):
    monkeypatch.undo()           # conftest's safety net is not needed while the function itself is tested
    with mock.patch.object(comfy.subprocess, "Popen") as popen:
        comfy.launch_detached(Path("C:/x/ComfyUI.exe"))
    assert popen.call_args.args[0][0] == "explorer.exe"


def test_dead_comfy_is_noticed_within_seconds(fake):
    """When the process dies the port closes: no 90 second wait. A busy ComfyUI (open port) is waited for."""
    c = comfy.ComfyClient("http://" + fake.url)
    fake.hold.clear()
    threading.Timer(0.5, fake.close).start()
    started = time.time()
    result = c.run(sample_workflow(1), 120)
    fake.hold.set()
    assert result.error_kind == comfy.CONNECTION and "closed" in result.error and time.time() - started < 7
    assert not comfy.ComfyClient("http://192.0.2.1:8000").port_closed()
    c.close()
