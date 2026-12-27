"""Setting templates (Anima, SDXL): the starting settings for characters added from a LoRA and for the epoch test.

A template is copied from a variant and then lives on its own. File: data/templates/<family>.json, with its previous
state."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import TYPE_CHECKING, Any

from img2agent import AppError, fileio, library, models, planner
from img2agent import workflow as wf
from img2agent.characters import Version, now_iso
from img2agent.i18n import _

if TYPE_CHECKING:
    from img2agent.engine import Engine

_ANIMA_DEFAULT = {
    "unet": "anima-turbo-v1.1.safetensors", "clip": "qwen_3_06b_base.safetensors", "vae": "qwen_image_vae.safetensors",
    "width": 832, "height": 1216, "steps": 10, "cfg": 1.5, "sampler": "er_sde", "scheduler": "simple",
    "negative": "worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, artist name, "
                "monochrome, signature, watermark, text, logo, nsfw",
}
_ANIMA_BASE = "masterpiece, best quality, score_7, safe, anime screencap, 1girl,"


def _name(family: str) -> str:
    return _("{family} template", family=library.FAMILY_NAMES[family])


def default_template(family: str) -> Version:
    if family == library.ANIMA:
        workflow, (node, field), base = wf.anima_workflow(**_ANIMA_DEFAULT), wf.ANIMA_PROMPT, _ANIMA_BASE
    else:
        workflow = wf.standard_workflow("waiIllustriousSDXL_v170.safetensors", 832, 1216, 25, 5.0, "euler_ancestral",
                                        "normal", negative="bad quality, worst quality, worst detail, sketch, nsfw")
        (node, field), base = wf.STANDARD_PROMPT, "masterpiece, best quality, amazing quality, 1girl,"
    return Version(f"template-{family}", _("Template"), _name(family), base, node, field, workflow)


def loader_files(workflow: dict[str, Any], kind: str, field: str) -> list[str]:
    """File names in the workflow's loader nodes of this class."""
    return [str(n["inputs"][field]) for n in workflow.values() if n.get("class_type") == kind and field in n.get("inputs", {})]


def _check(data: Any) -> None:
    wf.read_params(Version.from_dict(data["template"]).workflow)


class Templates:
    def __init__(self, m: "Engine", folder: Path) -> None:
        self.m, self.folder = m, folder

    def _raw(self, family: str) -> dict[str, Any]:
        return self.m.repair.json(self.folder / f"{family}.json", _name(family), _check) or {}

    def load(self, family: str) -> Version:
        data = self._raw(family).get("template")
        return Version.from_dict(data) if isinstance(data, dict) else default_template(family)

    def describe(self, family: str) -> models.Template:
        version = self.load(family)
        return models.Template(family=family, source=version.source, previous_exists=bool(self._raw(family).get("previous")),
                               setting=self.m.describe_version(version, ""))

    def save(self, family: str, version: Version) -> None:
        version.updated = now_iso()
        fileio.write_json(self.folder / f"{family}.json", {
            "schema": 1, "template": version.to_dict(), "previous": self.load(family).to_dict()})
        self.m.events.emit("templates", family=family)

    def use_files(self, family: str, files: dict[tuple[str, str], str]) -> None:
        """Changes the file names in the loader nodes: {(node class, field): file}."""
        version = copy.deepcopy(self.load(family))
        old = version.params
        for (kind, field), name in files.items():
            for node in version.workflow.values():
                if node.get("class_type") == kind and field in node.get("inputs", {}):
                    node["inputs"][field] = name
        new = str(files.get(("UNETLoader", "unet_name")) or "")
        # The default steps and CFG are for a turbo model; a base model needs more of both.
        if new and "turbo" not in new.lower() and "turbo" in str(old.get("checkpoint")).lower() and \
                (old.get("steps"), old.get("cfg")) == (_ANIMA_DEFAULT["steps"], _ANIMA_DEFAULT["cfg"]):
            wf.apply_changes(version.workflow, {"steps": 30, "cfg": 4.5})
        self.save(family, version)

    def edit(self, family: str, req: models.TemplateChanges) -> models.Template:
        if req.revert:
            previous = self._raw(family).get("previous")
            if not previous:
                raise AppError(_("The template has no previous state."))
            version = Version.from_dict(previous)
        elif req.source_variant:
            version = self._from_version(family, self.m.characters.find(req.source_variant)[1])
        else:
            version = self.load(family)
        if req.changes is not None:
            version = planner.changed(self.m, version, req.changes)
        self.save(family, version)
        return self.describe(family)

    def _from_version(self, family: str, source: Version) -> Version:
        if source.family != family:
            raise AppError(_("'{name}' is an {own} character, so it cannot be the {family} template.", name=source.full_name,
                             own=library.FAMILY_NAMES[source.family], family=library.FAMILY_NAMES[family]))
        workflow = without_loras(source.workflow)
        wf.add_lora(copy.deepcopy(workflow), "trial.safetensors")       # check that a LoRA can be added
        workflow[source.prompt_node]["inputs"][source.prompt_field] = ""
        if wf.prefix_nodes(workflow):
            wf.set_param(workflow, "prefix", wf.FALLBACK_PREFIX)
        base = self.load(family).base_prompt
        return Version(f"template-{family}", _("Template"), _name(family), base,
                       source.prompt_node, source.prompt_field, workflow, source.full_name, now_iso())


def without_loras(workflow: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(workflow)
    for index in range(len(wf.read_params(out).get("loras", [])), 0, -1):
        wf.remove_lora(out, index)
    return out


def join_base(head: str, tail: str) -> str:
    head, tail = (head or "").strip(), (tail or "").strip()
    if not head or not tail:
        return head or tail
    return f"{head} {tail}" if head.endswith(",") else f"{head}, {tail}"
