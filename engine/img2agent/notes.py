"""Agent area: the app's guide and the user's notes collected for agents.

The guide ships with the app (agent/); it is installed into the data root at start and overwritten by updates. The user's
notes are only in the notes/ folder of the data root, and the app only adds lines to them with `note`. If a topic exists in
both, they are joined in one reply, so an agent needs a single command per topic."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from img2agent import AppError, NotFound, fileio, models
from img2agent.characters import fold

if TYPE_CHECKING:
    from img2agent.engine import Engine

_PACKED = Path(__file__).resolve().parent / "data" / "agent"
GUIDE = _PACKED if _PACKED.is_dir() else Path(__file__).resolve().parents[2] / "agent"
SKILLS = (".agents/skills/img2agent/SKILL.md", ".claude/skills/img2agent/SKILL.md")
TOPIC_LIMIT, CHARACTER_LIMIT = 6000, 2000        # characters; the writer is warned above this
HISTORY = 20
_TOPIC = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def launch_command() -> list[str]:
    """Command that starts the engine from this installation (packaged: engine.exe)."""
    return [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "img2agent"]


def _plain(path: str) -> str:
    """cmd reads a batch file with the console's code page: a non-ASCII path is written as its short (8.3) name."""
    if path.isascii() or os.name != "nt":
        return path
    import ctypes

    buffer = ctypes.create_unicode_buffer(1024)
    return buffer.value if ctypes.windll.kernel32.GetShortPathNameW(path, buffer, 1024) and buffer.value.isascii() else path


def _write(path: Path, text: str) -> None:
    data = text.encode("utf-8")
    if not path.is_file() or path.read_bytes() != data:
        fileio.write_bytes(path, data, sync=False)


#: Topics that may be in the user's notes folder; without a file, the guide does not mention them.
OWN_TOPICS = ("user", "tiers", "tasks", "showcase")


def render(text: str, folder: Path) -> str:
    """The guide as it applies to this data root: [[topic: text]] stays only if the topic exists; the index lists no missing topic."""
    exists = lambda name: (folder / f"{name}.md").is_file() or (GUIDE / "topics" / f"{name}.md").is_file()      # noqa: E731
    text = re.sub(r"\[\[(\w+): (.*?)\]\]", lambda m: m.group(2) if exists(m.group(1)) else "", text)
    lines = [l for l in text.splitlines() if not (found := re.match(r"- `([a-z]+)`:", l)) or exists(found.group(1))]
    return "\n".join(lines) + "\n"


def install(root: Path) -> None:
    """Installs the guide and the img2agent command. The command is written at every start, so it follows the app when it is moved."""
    skill = render((GUIDE / "SKILL.md").read_text(encoding="utf-8"), root / "notes")
    for name in SKILLS:
        _write(root / name, skill)
    for name in ("AGENTS.md", "CLAUDE.md"):
        _write(root / name, (GUIDE / name).read_text(encoding="utf-8"))
    command = launch_command()
    source = "" if getattr(sys, "frozen", False) else str(Path(__file__).resolve().parents[1])
    rest = "".join(f" {c}" for c in command[1:])
    lines = ["@echo off", "setlocal", 'set "IMG2AGENT_ROOT=%~dp0."', *([f'set "PYTHONPATH={_plain(source)}"'] if source else []),
             f"\"{_plain(command[0]).replace('%', '%%')}\"{rest} cli %*"]
    _write(root / "img2agent.cmd", "\r\n".join(lines) + "\r\n")
    # Git Bash runs a .cmd file through cmd, which breaks quotes and special characters.
    shell = ['#!/bin/sh', 'IMG2AGENT_ROOT="$(cd "$(dirname "$0")" && (pwd -W 2>/dev/null || pwd))"', "export IMG2AGENT_ROOT",
             *([f"export PYTHONPATH='{source}'"] if source else []),
             f"exec '{command[0].replace(chr(92), '/')}'{rest} cli \"$@\""]
    _write(root / "img2agent", "\n".join(shell) + "\n")


def connection(root: Path) -> models.LlmLink:
    command, *args = launch_command()
    entry: dict[str, object] = {"command": command, "args": [*args, "mcp"]}
    if root != fileio.documents_dir() / "img2agent":
        entry["env"] = {"IMG2AGENT_ROOT": str(root)}
    return models.LlmLink(folder=str(root), command=str(root / "img2agent.cmd"),
                                  mcp=json.dumps({"mcpServers": {"img2agent": entry}}, ensure_ascii=False, indent=2))


def main_text(folder: Path) -> str:
    """Body of the guide: the installed SKILL.md without its front matter."""
    return render((GUIDE / "SKILL.md").read_text(encoding="utf-8"), folder).split("---\n", 2)[2].strip()


def _headline(text: str) -> str:
    """Description in the first heading: "# name: description"."""
    first = next((l for l in text.splitlines() if l.strip()), "")
    return first.lstrip("# ").partition(":")[2].strip() or first.lstrip("# ").strip()


class Knowledge:
    def __init__(self, m: "Engine", folder: Path) -> None:
        self.m, self.folder = m, folder
        self._lock = threading.Lock()

    def _topics(self) -> dict[str, tuple[Path | None, Path | None]]:
        """name -> (the app's file, the user's file). Files not named in lower case (MOVE.md) are not topics."""
        app = {p.stem: p for p in (GUIDE / "topics").glob("*.md")}
        own = {p.stem: p for p in self.folder.glob("*.md") if _TOPIC.fullmatch(p.stem)} if self.folder.is_dir() else {}
        return {n: (app.get(n), own.get(n)) for n in sorted({*app, *own})}

    def guide(self) -> models.Guide:
        rows = []
        for name, files in self._topics().items():
            texts = [f.read_text(encoding="utf-8") if f else "" for f in files]
            rows.append(models.GuideTopic(name=name, description=_headline(texts[0] or texts[1]), size=sum(map(len, texts)),
                                              app=bool(files[0]), personal=bool(files[1])))
        return models.Guide(main=main_text(self.folder), topics=rows)

    def topic(self, name: str) -> str:
        found = self._topics()
        files = found.get(self.slug(name))
        if files is None and self.slug(name) in OWN_TOPICS:
            return "No notes on this topic yet; continue with the guide."
        if files is None:
            raise NotFound(f"No such topic in the guide: {name}", "Topics: " + ", ".join(found))
        return "\n\n".join(f.read_text(encoding="utf-8").strip() for f in files if f)

    @staticmethod
    def slug(name: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")[:40]

    def is_character(self, target: str) -> bool:
        return self.slug(target) not in self._topics()

    # --- Notes -----------------------------------------------------------------------------------------

    def note(self, req: models.WriteNote, source: str) -> models.NoteResult:
        """Writes to the topic if the target is a topic name, otherwise to the character."""
        text = " ".join(req.text.split())
        if not text:
            raise AppError("The note is empty.")
        slug = self.slug(req.target)
        if not self.is_character(req.target):
            return self._topic_note(slug, text, req, source)
        try:
            doc, _ = self.m.characters.find(req.target)
        except NotFound as exc:
            raise NotFound(f"No topic or character named '{req.target}'.", "Topics: " + ", ".join(self._topics())) from exc
        with self.m.characters.lock:
            new, old = self._merge(self.m.characters.get(doc["id"]).get("llm_note") or "", text, req)
            self.m.characters.update_character(doc["id"], source, llm_note=new)
        return self._result(doc["name"], "character", old, new, CHARACTER_LIMIT)

    def _topic_note(self, name: str, text: str, req: models.WriteNote, source: str) -> models.NoteResult:
        path = self.folder / f"{name}.md"
        with self._lock:
            before = path.read_text(encoding="utf-8") if path.is_file() else f"# {name}\n"
            new, old = self._merge(before, text, req)
            if path.is_file():
                history = self.folder / ".history"
                who = re.sub(r"[^\w-]+", "-", source)
                fileio.write_bytes(fileio.free_path(history / f"{name}.{datetime.now():%Y%m%d-%H%M%S}.{who}.md"), before.encode("utf-8"))
                for stale in sorted(history.glob(f"{name}.*.md"), key=lambda p: (p.stat().st_mtime_ns, p.name))[:-HISTORY]:
                    stale.unlink(missing_ok=True)
            fileio.write_bytes(path, new.encode("utf-8"))
        return self._result(name, "topic", old, new, TOPIC_LIMIT)

    @staticmethod
    def _merge(body: str, text: str, req: models.WriteNote) -> tuple[str, str]:
        """(new text, replaced line)."""
        lines = body.rstrip().splitlines()
        if req.replacement.strip():
            needle = fold(" ".join(req.replacement.split()))
            hits = [n for n, l in enumerate(lines) if needle in fold(" ".join(l.split()))]
            if len(hits) != 1:
                raise AppError(f"'{req.replacement}' is in {len(hits)} lines; it must be in exactly one.",
                                "Give a longer, more specific part of the line to replace.", "uncertain")
            old = lines[hits[0]]
            head = re.match(r"\s*(?:[-*]|\d+\.|#+)\s+", old)
            lines[hits[0]] = (head.group() if head else "") + re.sub(r"^(?:[-*]|\d+\.|#+)\s+", "", text)
            return "\n".join(lines) + "\n", old.strip()
        entry = "- " + re.sub(r"^[-*]\s+", "", text)
        if entry in lines:
            raise AppError("This note already exists.", code="exists")
        if req.section.strip():
            title = fold(req.section.strip().lstrip("# "))
            at = next((n for n, l in enumerate(lines) if l.startswith("#") and fold(l.lstrip("# ")) == title), None)
            if at is None:
                lines += ["", f"## {req.section.strip().lstrip('# ')}", entry]
            else:
                end = next((n for n in range(at + 1, len(lines)) if lines[n].startswith("#")), len(lines))
                while not lines[end - 1].strip():
                    end -= 1
                lines.insert(end, entry)
        else:
            lines.append(entry)
        return "\n".join(lines).lstrip("\n") + "\n", ""

    @staticmethod
    def _result(target: str, kind: str, old: str, new: str, limit: int) -> models.NoteResult:
        size = len(new)
        warning = f"{size} characters now (limit {limit}); tell the user which lines are outdated or repeated." if size > limit else ""
        return models.NoteResult(target=target, kind=kind, previous=old, size=size, warning=warning)
