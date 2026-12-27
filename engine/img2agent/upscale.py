"""Upscale: plain enlarging (ESRGAN), hires fix, face fix. A missing model or extension is reported before the job starts."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

from img2agent import AppError, library, models
from img2agent import workflow as wf
from img2agent.comfy import ComfyClient, ComfyError
from img2agent.adding import problems
from img2agent.characters import Version
from img2agent.i18n import _, n_
from img2agent.planner import Item, Plan

if TYPE_CHECKING:
    from img2agent.engine import Engine

METHODS = ("esrgan", "hires", "face")
_BUILD = {"hires": wf.hires_workflow, "face": wf.face_workflow}


def _name(method: str) -> str:
    return {"esrgan": _("Enlarge"), "hires": _("Hires fix"), "face": _("Fix face")}[method]


def _needs() -> tuple[tuple[Any, ...], ...]:
    """(methods, node, field, value, if the node is missing, if the value is missing)"""
    return (
        (METHODS, "UpscaleModelLoader", "model_name", wf.UPSCALE_MODEL,
         (_("The upscale model loader (UpscaleModelLoader) is missing"), _("Update ComfyUI.")),
         (_("The upscale model is missing: {name}", name=wf.UPSCALE_MODEL), _("Put it in ComfyUI's models/upscale_models folder."))),
        (("face",), "FaceDetailer", "", "",
         (_("FaceDetailer is missing (ComfyUI Impact Pack is not installed)"),
          _("Install \"ComfyUI Impact Pack\" from ComfyUI Manager and restart ComfyUI.")), None),
        (("face",), "UltralyticsDetectorProvider", "model_name", wf.FACE_DETECTOR,
         (_("The face detector is missing (ComfyUI Impact Subpack is not installed)"),
          _("Install \"ComfyUI Impact Subpack\" from ComfyUI Manager and restart ComfyUI.")),
         (_("The face detection model is missing: {name}", name=wf.FACE_DETECTOR),
          _("Put face_yolov8m.pt in ComfyUI's models/ultralytics/bbox folder."))),
    )


def missing(m: "Engine", method: str, client: ComfyClient | None = None) -> list[dict[str, str]]:
    """What ComfyUI lacks: [{missing, solution}]; if empty, the method can be used."""
    client, out = client or m.link.client(), []
    for methods, node, field, value, no_node, no_value in _needs():
        if method not in methods:
            continue
        values = client.node_options(node, field)
        gap = no_node if values is None else no_value if value and value not in values else None
        if gap:
            out.append({"missing": gap[0], "solution": gap[1]})
    return out


def abilities(m: "Engine") -> dict[str, list[dict[str, str]]]:
    if not m.link.check():
        raise AppError(_("ComfyUI is closed, so the available methods could not be checked."), _("Start ComfyUI."), "comfy_closed")
    return {method: missing(m, method) for method in METHODS}


def auto_factor(workflow: dict[str, Any]) -> float:
    """Anima gets noisy above about 1536²: hires uses 1.5×; SDXL gains detail at 2×."""
    return 1.5 if wf.family(workflow) == "anima" else 2.0


def inspect(m: "Engine", ref: str) -> dict[str, Any]:
    """Which methods suit the image and where it comes from."""
    image = m.inputs.take(ref)
    out: dict[str, Any] = {"input": image.name, "name": image.original, "width": image.size[0], "height": image.size[1],
                           "redrawable": False, "reason": "", "family": "", "auto_factor": 2}
    try:
        workflow = wf.extract_from_png(str(image.path))
        wf.hires_workflow(workflow, "x.png", "x")
        out.update(redrawable=True, family=wf.family(workflow), auto_factor=auto_factor(workflow))
    except AppError as exc:
        out["reason"] = str(exc)
    return out


def _repair(m: "Engine", workflow: dict[str, Any], name: str) -> None:
    """A LoRA or model in an old PNG may have moved: if the file name exists in one place the path is fixed, otherwise
    it is reported before the job."""
    options = m.options()
    if "samplers" not in options:
        return
    found = problems(Version("", "", name, "", "", "", workflow), options)
    gone = [p["name"] for p in found if not p["suggestion"]]
    if gone:
        raise AppError(_("{name}: ComfyUI does not have the file this image uses: {files}", name=name, files=", ".join(gone)),
                        _("If it was deleted or renamed, this image cannot be redrawn; pick 'Enlarge'."))
    changes: dict[str, Any] = {}
    for p in found:
        if p["kind"] == "lora":
            changes.setdefault("lora_name", {})[p["no"]] = p["suggestion"]
        else:
            changes["checkpoint"] = p["suggestion"]
    wf.apply_changes(workflow, changes)


def build(m: "Engine", req: models.UpscaleRequest) -> Plan:
    method = req.method
    if not req.images:
        raise AppError(_("There are no images to upscale."))
    allowed = wf.HIRES_FACTORS if method == "hires" else wf.UPSCALE_FACTORS
    if req.factor is not None and req.factor not in allowed:
        raise AppError(_("The factor for {method} must be one of: {values}", method=_name(method), values=", ".join(f"{f:g}" for f in allowed)))
    try:
        gaps = missing(m, method) if m.link.check() else []
    except ComfyError:
        gaps = []
    if gaps:
        raise AppError(_("ComfyUI is not ready for {method}: {missing}.", method=_name(method), missing="; ".join(g["missing"] for g in gaps)),
                        " ".join(dict.fromkeys(g["solution"] for g in gaps)), "missing")
    plan = Plan(kind="upscale", title=n_(len(req.images), "{method}, {n} image", "{method}, {n} images", method=_name(method)))
    for ref in req.images:
        image = m.inputs.take(ref)
        comfy_name, prefix = m.inputs.comfy_name(image.name), wf.upscale_prefix(image.original, method=method)
        seed, version_id, family, factor = None, "", "", req.factor or 2
        if method == "esrgan":
            workflow = wf.upscale_workflow(comfy_name, prefix, factor)
        else:
            try:
                original = wf.extract_from_png(str(image.path))
                factor = req.factor or (auto_factor(original) if method == "hires" else 2)
                _repair(m, original, image.original)
                workflow = _BUILD[method](original, comfy_name, prefix, req.strength, factor=factor)
            except AppError as exc:
                raise AppError(_("{name}: {method} is not possible. {reason}", name=image.original, method=_name(method), reason=exc),
                                exc.hint or _("Pick 'Enlarge' for this image.")) from exc
            seed, family = wf.read_seed(original), library.FAMILY_NAMES[wf.family(original)]
        plan.items.append(Item(
            plan.add_template(copy.deepcopy(workflow)), image.original, "", seed, version_id=version_id,
            character=f"{_name(method)} {factor:g}×", label=image.original, speed=f"upscale:{method}:{factor:g}:{family}",
            source=image.name, width=round(image.size[0] * factor), height=round(image.size[1] * factor)))
    return plan
