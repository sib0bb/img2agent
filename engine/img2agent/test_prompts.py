"""Test prompts: a separate list per family (Anima has its own prompt style). Each has a fixed seed, so that the
difference between two columns comes from the settings and not from chance."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from img2agent import AppError, fileio, models, prompts
from img2agent.events import Events
from img2agent.i18n import _
from img2agent.repair import Repair


def starters() -> list[tuple[str, str, str, int]]:
    """The set of a new installation: (family, name, prompt, seed)."""
    return [
        ("anima", _("Portrait"), "portrait, looking at viewer, light smile, knit sweater, soft window light, simple background", 1001),
        ("anima", _("Full body"), "full body, standing, arms at sides, white shirt, long skirt, loafers, simple background", 1002),
        ("anima", _("Scene"), "cowboy shot, walking, light jacket, jeans, city street, trees, sunset, looking to the side", 1003),
        ("sdxl", _("Portrait"), "portrait, looking at viewer, light smile, knit sweater, simple background", 1001),
        ("sdxl", _("Scene"), "full body, walking, light jacket, jeans, sneakers, outdoors, park, trees, day", 1003),
    ]


def _check(data: Any) -> None:
    for row in data["prompts"]:
        models.TestPrompt.model_validate(row)


class TestPrompts:
    __test__ = False

    def __init__(self, path: Path, events: Events, repair: Repair) -> None:
        self.path, self.events, self.repair = path, events, repair

    def _read(self) -> dict[str, Any]:
        return self.repair.json(self.path, _("Test prompts"), _check) or {}

    def load(self) -> list[models.TestPrompt]:
        rows = self._read().get("prompts")
        if rows is None:
            rows = [{"id": n, "name": name, "prompt": p, "seed": s, "family": fam} for n, (fam, name, p, s) in enumerate(starters(), 1)]
        return [models.TestPrompt.model_validate(r) for r in rows]

    def save(self, items: list[models.TestPrompt]) -> list[models.TestPrompt]:
        """Writes the whole list (the order is kept); the previous list stays next to it."""
        used: set[int] = set()
        clean: list[dict[str, Any]] = []
        top = max((i.id for i in items), default=0)
        for item in items:
            text = ", ".join(prompts.split_top(item.prompt))
            if not text:
                raise AppError(_("A test prompt cannot be empty."))
            if item.id <= 0 or item.id in used:
                top += 1
                item.id = top
            used.add(item.id)
            if item.size is not None and (len(item.size) != 2 or any(v < 64 or v % 8 for v in item.size)):
                raise AppError(_("The size must be [width, height] in multiples of 8."))
            clean.append({"id": item.id, "name": " ".join(item.name.split()) or _("Test {n}", n=item.id), "prompt": text,
                          "seed": (item.seed if item.seed is not None else 1000 + item.id) % (prompts.MAX_SEED + 1),
                          "family": item.family, "size": item.size})
        old = self._read()
        fileio.write_json(self.path, {"schema": 1, "prompts": clean,
                                     "previous": old.get("prompts")})
        self.events.emit("test_prompts")
        return self.load()

    def previous(self) -> list[models.TestPrompt]:
        rows = self._read().get("previous")
        if not rows:
            raise AppError(_("The list has no previous state."))
        return self.save([models.TestPrompt.model_validate(r) for r in rows])

    def by_ids(self, ids: list[int]) -> list[models.TestPrompt]:
        table = {p.id: p for p in self.load()}
        return [table[i] for i in ids if i in table]
