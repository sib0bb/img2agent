"""Prompt draft from an image or text: the scene part, without the base prompt."""

from __future__ import annotations

import locale
from typing import TYPE_CHECKING

from img2agent import AppError, models, prompts
from img2agent import workflow as wf
from img2agent.characters import Version
from img2agent.i18n import _

if TYPE_CHECKING:
    from img2agent.engine import Engine

_COUNTS = {"1girl", "1boy"}
MAX_TEXT = 1_000_000


def _keys(text: str) -> set[str]:
    return {prompts._key(t) for t in prompts.split_top(text)}


def match_base(m: "Engine", full: str, family: str | None) -> tuple[list[str], list[Version], set[str]]:
    """The variant whose base tags are all in the prompt (longest base wins): (tags, variants, keys to drop).
    Variants that share the same base are all returned: the prompt cannot tell them apart."""
    tags = prompts.split_top(full)
    present = {prompts._key(t) for t in tags}
    found = [(own, v) for own, v in ((_keys(v.base_prompt), v) for _, v in m.characters.versions())
             if (family is None or v.family == family) and own - _COUNTS and own <= present]
    if not found:
        return tags, [], set()
    best = max(len(own) for own, _ in found)
    top = [(own, v) for own, v in found if len(own) == best]
    drop = top[0][0]
    return tags, [v for own, v in top if own == drop], drop


def _draft(m: "Engine", versions: list[Version]) -> dict[str, list[str]]:
    chars = dict.fromkeys(m.characters.version(v.id)[0]["id"] for v in versions)
    return {"characters": list(chars), "variants": [v.id for v in versions]}


def from_png(m: "Engine", data: bytes) -> models.PromptDraft:
    """The base is removed: otherwise this character's identity would also go to the other characters in the test.
    If no character matches, only the tags of the family's template are dropped."""
    flow = wf.extract_from_png(data)
    node = wf.detect(flow).prompt_node
    full = node.text.strip() if node else ""
    if not full:
        raise AppError(_("No positive prompt was found in the image."), _("Use a PNG made by ComfyUI."))
    family = wf.family(flow)
    tags, versions, drop = match_base(m, full, family)
    if not versions:
        drop = _keys(m.templates.load(family).base_prompt)
    params = wf.read_params(flow)
    size = [params.get("width"), params.get("height")]
    valid = all(isinstance(v, int) and v >= 64 and v % 8 == 0 for v in size)
    return models.PromptDraft(prompt=", ".join(t for t in tags if prompts._key(t) not in drop), full_prompt=full,
                                  seed=wf.read_seed(flow), size=size if valid else None, family=family, **_draft(m, versions))


def from_text(m: "Engine", data: bytes) -> models.PromptDraft:
    """.txt, line by line: a known base is removed, an unknown line stays word for word. "#" lines and
    "||| seed" are kept."""
    if len(data) > MAX_TEXT:
        raise AppError(_("The text file is too large (at most 1 MB)."))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode(locale.getencoding(), errors="replace")      # an old editor saves in the system code page
    if not text.strip():
        raise AppError(_("The text file is empty."))
    lines, versions = [], {}
    for line in text.strip().splitlines():
        head, sep, tail = line.partition(prompts.SEED_SEP)
        if line.lstrip().startswith("#") or not head.strip():
            lines.append(line)
            continue
        tags, matched, drop = match_base(m, head.strip(), None)
        kept = ", ".join(t for t in tags if prompts._key(t) not in drop)
        if not matched or not kept:
            lines.append(line)
            continue
        lines.append(f"{kept} {sep}{tail}" if sep else kept)
        versions.update({v.id: v for v in matched})
    return models.PromptDraft(prompt="\n".join(lines), **_draft(m, list(versions.values())))
