"""MCP server (stdio): the same engine, limits and short replies for apps without a terminal.

Most clients time out a tool call after 60 s: so that a long job is not cut off, generate and result wait at most WAIT
seconds and then return the job number."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from img2agent import AppError, __version__, cli
from img2agent.client import Engine

WAIT = 45.0
SIDE = 1000          # long side of the contact sheet
_HINTS = {"needs_approval": "If the user explicitly asked for this number, send approved=true; otherwise ask."}

server = MCPServer("img2agent", version=__version__, log_level="WARNING", instructions=(
    "Generates character images with ComfyUI. Read guide() before the first job; before writing prompts, character(name) and guide('anima' or 'sdxl'). "
    "These tools match the `img2agent` commands in the guide."))


def _engine() -> Engine:
    client = Engine()
    if client.name == "LLM":
        client.name = "MCP"
    return client


def _run(work: Any) -> Any:
    try:
        return work()
    except AppError as exc:
        raise ToolError(f"{exc} {_HINTS.get(exc.code, exc.hint)}".strip()) from exc


def _reply(text: str, data: dict[str, Any]) -> Any:
    text = text.replace("img2agent last ", "result: ").replace(" --wait", "")
    sheets = data.get("contact") or []
    if not sheets:
        return text
    from PIL import Image as Picture

    # The image itself instead of its path: the client may not see this computer's disk.
    text = "\n".join(l for l in text.splitlines() if not l.startswith("contact: "))
    out = io.BytesIO()
    with Picture.open(Path(sheets[0])) as picture:
        picture.thumbnail((SIDE, SIDE))
        picture.convert("RGB").save(out, "JPEG", quality=80)
    return [text, Image(data=out.getvalue(), format="jpeg")]


@server.tool(structured_output=False)
def status() -> str:
    """ComfyUI, queued jobs, most images allowed without approval."""
    return _run(lambda: cli.status(_engine())[0])


@server.tool(structured_output=False)
def character(name: Annotated[str, Field(description="Character name")] = "", search: Annotated[str, Field(description="Search the list; if name is empty")] = "") -> str:
    """Base prompt, settings and note of a character; without a name, the character list."""
    return _run(lambda: (cli.character(_engine(), name) if name else cli.characters(_engine(), search))[0])


@server.tool(structured_output=False)
def generate(
    characters: Annotated[list[str], Field(description="Empty: the source image's character")] = [],
    prompts: Annotated[list[str], Field(description="Each is a separate prompt; the base prompt is added automatically. '||| 1000' at the end = seed")] = [],
    source: Annotated[str, Field(description="An image the user liked: same character, scene, seed and size; change it with `add` and `remove`, without prompts")] = "",
    add: str = "",
    remove: str = "",
    count: Annotated[int, Field(ge=1, description="Per prompt and character")] = 1,
    size: Annotated[str, Field(description="WxH; empty: the character's")] = "",
    negative_add: str = "",
    dry_run: Annotated[bool, Field(description="Time and warnings without generating")] = False,
    approved: Annotated[bool, Field(description="The user explicitly asked for a number above the approval limit")] = False,
    contact: Annotated[bool, Field(description="Return the images as one small sheet; only if you will look at it")] = False,
) -> Any:
    """Generates images; if not finished in 45 s it returns the job number, wait for it with result."""
    def work() -> Any:
        body: dict[str, Any] = {"characters": characters, "prompts": prompts, "count": count, "negative_add": negative_add, "dry_run": dry_run,
                                "approved": approved}
        if source:
            body |= {"source": source, "add": add, "remove": cli.split_names(remove)}
        if size:
            width, height = cli.size_of(size)
            body["overrides"] = {"width": width, "height": height}
        lines: list[str] = []
        text, data, _ = cli.produce(_engine(), body, wait=True, seconds=WAIT, sheet=cli.SHEET if contact else 0, notify=lines.append,
                                     known_seeds=bool(prompts) and all("|||" in p for p in prompts))
        running = (data.get("job") or {}).get("status") in ("queued", "running")
        return _reply("\n".join([*(lines if running else []), text]), data)
    return _run(work)


@server.tool(structured_output=False)
def result(
    job_no: Annotated[str, Field(description="Default: the last job")] = "last",
    operation: Annotated[Literal["wait", "stop", "resume"], Field(description="resume: generates only what is missing")] = "wait",
    contact: bool = False,
) -> Any:
    """Result of a started job (waits up to 45 s); can also stop the job or complete what is missing."""
    def work() -> Any:
        client, job = _engine(), job_no
        if operation != "wait":
            if job == "last":
                job = cli.last(client)[1]["job"]["id"]
            client.post(f"/jobs/{job}/{operation}", {} if operation == "stop" else None)
            if operation == "stop":
                return "Stopped; the current image will finish."
        text, data, _ = cli.last(client, job, wait=True, seconds=WAIT, sheet=cli.SHEET if contact else 0)
        return _reply(text, data)
    return _run(work)


@server.tool(structured_output=False)
def release(name: str = "") -> str:
    """Everything about the winning LoRA for its Civitai page; empty name: list."""
    return _run(lambda: (cli.release(_engine(), name) if name else cli.releases(_engine()))[0])


@server.tool(structured_output=False)
def guide(topic: Annotated[str, Field(description="Empty: main guide and topic list")] = "") -> str:
    """Guide: workflow, prompt writing, rules."""
    return _run(lambda: cli.guide(_engine(), topic)[0])


def main() -> int:
    server.run("stdio")
    return 0
