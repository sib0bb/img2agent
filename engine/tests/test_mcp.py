"""MCP server: a real stdio session with the SDK's own client."""

from __future__ import annotations

import base64
import io
import sys

import anyio
from mcp import Client, StdioServerParameters
from PIL import Image
from test_cli import SOURCE, Scene, scene  # noqa: F401

LIMIT = 4000          # tool definitions are read in every session


def text_of(result) -> str:
    return "\n".join(c.text for c in result.content if c.type == "text")


def test_session_over_stdio(scene: Scene):  # noqa: F811
    async def session() -> None:
        server = StdioServerParameters(command=sys.executable, args=["-m", "img2agent", "mcp"], env=scene.env, cwd=str(SOURCE))
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            assert [t.name for t in tools] == ["status", "character", "generate", "result", "release", "guide"]
            assert sum(len(t.model_dump_json(exclude_none=True)) for t in tools) < LIMIT

            async def call(name: str, /, **args):
                return await client.call_tool(name, args)

            assert "ComfyUI open" in text_of(await call("status"))
            assert "sunny" in text_of(await call("character", name="Irène")) and "Blair" in text_of(await call("character"))
            assert text_of(await call("guide", topic="anima")).startswith("# anima")
            out = await call("generate", characters=["Irène", "Blair"], prompts=["park ||| 1", "night ||| 2"], size="1216x832", contact=True)
            assert text_of(out) == "Irène_{00001-00002}_.png\nBlair_{00003-00004}_.png"
            picture = next(c for c in out.content if c.type == "image")
            with Image.open(io.BytesIO(base64.b64decode(picture.data))) as image:
                assert max(image.size) <= 1000
            assert scene.fake.submitted[0]["7"]["inputs"]["width"] == 1216
            assert scene.window("/jobs", method="GET")[0]["source"] == "llm:Trial"
            # The limit is in the engine; the message names MCP's own option.
            over = await call("generate", characters=["Irène"], prompts=["a"], count=11)
            assert over.is_error and "approved=true" in text_of(over) and "--" not in text_of(over)
            assert (await call("character", name="Nobody")).is_error
            assert text_of(await call("release")) == "No training has a winner yet."
            assert "1 image" in text_of(await call("generate", characters=["Irène"], prompts=["a"], dry_run=True))
            assert "Blair_{00003-00004}_.png" in text_of(await call("result"))
            # Unfinished job
            scene.fake.fail_runtime_at = {5}
            assert "ERROR" in text_of(await call("generate", characters=["Irène"], prompts=["a"]))
            assert "Irène_00005_.png" in text_of(await call("result", operation="resume"))

    anyio.run(session)


def test_long_job_returns_its_number(scene, monkeypatch):  # noqa: F811
    from img2agent import mcp_server

    monkeypatch.setattr(mcp_server, "WAIT", 0.3)
    for key, value in scene.env.items():
        monkeypatch.setenv(key, value)
    scene.run("status")
    scene.fake.hold.clear()
    text = mcp_server.generate(["Irène"], ["a"])
    assert "0/1 running" in text and "result: " in text and "img2agent" not in text
    scene.fake.hold.set()
    monkeypatch.setattr(mcp_server, "WAIT", 20)
    assert "Irène_00001_.png" in mcp_server.result(text.rpartition("result: ")[2].strip(". "))
