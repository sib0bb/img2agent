"""ComfyUI workflows: reading them from PNGs, finding the prompt node, reading and writing parameters.

The format handled here is ComfyUI's **API format**:

    {"3": {"class_type": "KSampler",
           "inputs": {"seed": 123, "positive": ["6", 0], ...}}, ...}

An input of the form ["node_id", output_index] is a link, anything else is a literal value. All graph
walking builds on that difference. The module does not depend on the network.

The workflow itself is the source of truth for a character. The editable parameters (checkpoint,
LoRA, negative, size, steps, cfg, sampler...) are **found** inside the workflow and written back in
place; there is no separate copy that could disagree.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable

from PIL import Image

from img2agent import AppError, prompts
from img2agent.i18n import _, n_

#: Inputs that are never followed while tracing the prompt chain.
_SKIP_INPUTS = {"negative", "latent_image", "model", "vae", "clip", "image", "samples"}
#: Inputs that typically make a node a sampler.
_SAMPLER_INPUT_HINTS = {"positive", "guider", "noise", "seed", "noise_seed", "latent_image"}
#: Input names that can hold text.
_TEXT_KEYS = ("text", "text_g", "text_l", "string", "prompt", "value", "populated_text")

#: Editable number/text parameters: name -> (input name(s) in the workflow, type).
#: "checkpoint" comes in two forms: an SDXL checkpoint file (ckpt_name) or, as with Anima, a file
#: with only the diffusion model (UNETLoader, unet_name). Everywhere in the app both are the
#: "checkpoint" parameter; model_list says which list to pick from.
_SCALARS: dict[str, tuple[str | tuple[str, ...], type]] = {
    "steps": ("steps", int),
    "cfg": ("cfg", float),
    "sampler": ("sampler_name", str),
    "scheduler": ("scheduler", str),
    "width": ("width", int),
    "height": ("height", int),
    "checkpoint": (("ckpt_name", "unet_name"), str),
    "clip_skip": ("stop_at_clip_layer", int),
}

#: Model kind -> key in ComfyUI's option lists (comfy.ComfyClient.options).
MODEL_LISTS = {"ckpt_name": "checkpoints", "unet_name": "unets"}


#: File name prefix of the node that saves the image (SaveImage); "File name" in the window.
_PREFIX_KEY = "filename_prefix"
#: Characters not allowed in file names (Windows), and separators ComfyUI would read as subfolders.
_PREFIX_BAD = '<>:"/\\|?*'
#: Prefix used when a character has no name (and in ComfyUI's own workflows).
FALLBACK_PREFIX = "ComfyUI"


class WorkflowError(AppError):
    """A workflow error that can be shown to the user as it is."""


# --- Naming (the prefix of output files) ---------------------------------------

def default_prefix(name: str) -> str:
    """The prefix made from a character's name: "Nazuna 2" -> "Nazuna 2_00001_.png".

    Characters not allowed in file names become underscores; without a name, ComfyUI's default.
    """
    cleaned = "".join("_" if (ch in _PREFIX_BAD or ord(ch) < 32) else ch for ch in str(name or ""))
    return " ".join(cleaned.split()) or FALLBACK_PREFIX


def check_prefix(value: Any) -> str:
    """Checks a prefix written by hand; says what is wrong instead of changing it silently."""
    text = " ".join(str(value or "").split())
    if not text:
        raise WorkflowError(_("The file name cannot be empty."))
    bad = sorted({ch for ch in text if ch in _PREFIX_BAD or ord(ch) < 32})
    if bad:
        raise WorkflowError(
            _("The file name has characters that are not allowed: {characters}", characters=" ".join(bad)),
            _('These cannot be used: < > : " / \\ | ? *'),
        )
    if len(text) > 100:
        raise WorkflowError(_("The file name can have at most 100 characters."))
    return text


def prefix_nodes(workflow: dict) -> list[str]:
    """Nodes whose file name prefix can be written (the ones that save the image)."""
    return [str(n) for n in workflow if isinstance(node_inputs(workflow, n).get(_PREFIX_KEY), str)]


# --- Helpers ------------------------------------------------------------------

def is_link(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], (str, int))
        and isinstance(value[1], int)
        and not isinstance(value[1], bool)
    )


def node_inputs(workflow: dict, node_id: Any) -> dict[str, Any]:
    node = workflow.get(str(node_id))
    if not isinstance(node, dict):
        return {}
    inputs = node.get("inputs")
    return inputs if isinstance(inputs, dict) else {}


def node_class(workflow: dict, node_id: Any) -> str:
    node = workflow.get(str(node_id))
    return str(node.get("class_type", "")) if isinstance(node, dict) else ""


def _numeric_key(node_id: Any) -> tuple[int, str]:
    try:
        return (int(node_id), "")
    except (TypeError, ValueError):
        return (10**9, str(node_id))


def validate(data: Any) -> dict[str, Any]:
    """Checks for the API format; the UI format gets a clear error."""
    if not isinstance(data, dict) or not data:
        raise WorkflowError(_("The workflow data is empty or not in the expected format."))
    if isinstance(data.get("nodes"), list):
        raise WorkflowError(_("This is ComfyUI's UI format. Generating needs the API format (the 'prompt' data in the PNG)."))
    if not any(isinstance(v, dict) and "class_type" in v for v in data.values()):
        raise WorkflowError(_("The workflow has no nodes; it is not the API format."))
    return data


# --- PNG metadata -----------------------------------------------------------------

def extract_from_png(source: str | bytes) -> dict[str, Any]:
    """The API workflow embedded in a PNG (the 'prompt' data).

    ComfyUI embeds two things in every PNG: 'workflow' (UI format, cannot be sent to the API) and
    'prompt' (API format). Only the second one is useful.
    """
    try:
        handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
        with Image.open(handle) as img:
            if (img.format or "").upper() != "PNG":
                raise WorkflowError(_("The file is not a PNG. Only PNGs hold ComfyUI metadata."))
            info = dict(img.info or {})
    except WorkflowError:
        raise
    except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds of errors
        # Pillow's own text ("cannot identify image file <_io.BytesIO …>") tells the user nothing.
        raise WorkflowError(_("The file could not be opened: it is not an image or it is corrupt. Pick a PNG made by ComfyUI.")) from exc

    raw = info.get("prompt")
    if isinstance(raw, str) and raw.strip():
        try:
            return validate(json.loads(raw))
        except json.JSONDecodeError as exc:
            raise WorkflowError(_("The workflow data in the PNG is corrupt: {error}", error=exc)) from exc
    if isinstance(info.get("workflow"), str):
        raise WorkflowError(_("This PNG only has the workflow in the UI format, not the API format. "
                              "Generate the image again in ComfyUI and use that PNG."))
    raise WorkflowError(_("The PNG has no ComfyUI metadata. The image must come from ComfyUI and must not have been saved "
                          "again by another program."))


# --- Finding the sampler and prompt node ------------------------------------------------

@dataclass
class TextNode:
    node_id: str
    field: str
    class_type: str
    text: str

    @property
    def ref(self) -> str:
        return f"{self.node_id}.{self.field}"

    @property
    def label(self) -> str:
        preview = " ".join(self.text.split())
        if len(preview) > 70:
            preview = preview[:70] + "…"
        return f"{self.ref} · {self.class_type}: {preview or _('(empty)')}"


def find_samplers(workflow: dict) -> list[str]:
    """Ids of the sampler nodes in numeric order."""
    found: list[str] = []
    for raw_id, node in workflow.items():
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type", "")).lower()
        inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
        named = "sampler" in cls or "guider" in cls
        # SamplerCustomAdvanced has neither positive nor seed; it is linked through noise/guider.
        shaped = bool(_SAMPLER_INPUT_HINTS & set(inputs))
        has_both = "positive" in inputs and ("seed" in inputs or "noise_seed" in inputs)
        if (named and shaped) or has_both:
            found.append(str(raw_id))
    found.sort(key=_numeric_key)
    return found


def _text_fields(workflow: dict, node_id: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for key, value in node_inputs(workflow, node_id).items():
        if not isinstance(value, str):
            continue
        lower = key.lower()
        if lower in _TEXT_KEYS or "text" in lower or "prompt" in lower:
            out.append((key, value))
    out.sort(key=lambda f: (f[0].lower() != "text", f[0]))
    return out


def find_text_nodes(workflow: dict) -> list[TextNode]:
    """For picking by hand: all nodes with a text field."""
    out: list[TextNode] = []
    for raw_id in workflow:
        node_id = str(raw_id)
        for field, value in _text_fields(workflow, node_id):
            out.append(TextNode(node_id, field, node_class(workflow, node_id), value))
    out.sort(key=lambda t: (_numeric_key(t.node_id), t.field))
    return out


def _trace_conditioning(workflow: dict, sampler_id: str, side: str) -> TextNode | None:
    """Walks back from the sampler's positive/negative input to the text node.

    Depth first, in the order of the inputs. Conditioning nodes in between (Combine, ControlNet,
    hook...) are passed through; inputs named after the other side are never followed.
    """
    other = "positive" if side == "negative" else "negative"

    def children(node_id: str, first: bool) -> list[Any]:
        inputs = node_inputs(workflow, node_id)
        if first and is_link(inputs.get(side)):
            return [inputs[side]]
        links = []
        for key, value in inputs.items():
            lower = key.lower()
            if other in lower or (lower in _SKIP_INPUTS and lower != side):
                continue
            if is_link(value):
                links.append(value)
        return links

    stack: list[Any] = list(reversed(children(str(sampler_id), True)))
    seen: set[str] = set()
    while stack:
        node_id = str(stack.pop()[0])
        if node_id in seen or node_id not in workflow:
            continue
        seen.add(node_id)
        fields = _text_fields(workflow, node_id)
        if fields:
            return TextNode(node_id, fields[0][0], node_class(workflow, node_id), fields[0][1])
        stack.extend(reversed(children(node_id, False)))
    return None


def trace_positive(workflow: dict, sampler_id: str) -> TextNode | None:
    return _trace_conditioning(workflow, sampler_id, "positive")


def trace_negative(workflow: dict, sampler_id: str) -> TextNode | None:
    return _trace_conditioning(workflow, sampler_id, "negative")


@dataclass
class Detection:
    samplers: list[str]
    prompt_node: TextNode | None
    text_nodes: list[TextNode]


def detect(workflow: dict) -> Detection:
    """What adding a character needs: the positive prompt node + the list for picking by hand."""
    validate(workflow)
    samplers = find_samplers(workflow)
    prompt_node = None
    for sampler in samplers:
        prompt_node = trace_positive(workflow, sampler)
        if prompt_node is not None:
            break
    return Detection(samplers, prompt_node, find_text_nodes(workflow))


def get_text(workflow: dict, node_id: str, field: str) -> str:
    value = node_inputs(workflow, node_id).get(field)
    if not isinstance(value, str):
        raise WorkflowError(_("{field} is not a text field or is not in the workflow.", field=f"{node_id}.{field}"))
    return value


# --- Parameters -----------------------------------------------------------------

def _ancestors(workflow: dict, start: str) -> list[str]:
    """start and all nodes that feed it (near to far)."""
    order: list[str] = []
    seen = {str(start)}
    queue = deque([str(start)])
    while queue:
        node_id = queue.popleft()
        if node_id not in workflow:
            continue
        order.append(node_id)
        for value in node_inputs(workflow, node_id).values():
            if is_link(value) and str(value[0]) not in seen:
                seen.add(str(value[0]))
                queue.append(str(value[0]))
    return order


def _main_sampler(workflow: dict) -> str | None:
    samplers = find_samplers(workflow)
    return samplers[0] if samplers else None


def _find_scalar(
    workflow: dict, nodes: list[str], key: str | tuple[str, ...]
) -> tuple[str, str, Any] | None:
    """(node, input name, value): the first node that has one of the given names."""
    keys = key if isinstance(key, tuple) else (key,)
    for node_id in nodes:
        inputs = node_inputs(workflow, node_id)
        for name in keys:
            value = inputs.get(name)
            if value is not None and not is_link(value):
                return node_id, name, value
    return None


def model_list(workflow: dict) -> str:
    """The ComfyUI list the character's model is picked from: "checkpoints" (SDXL) or "unets" (Anima:
    UNETLoader). "checkpoints" if the workflow's model is not found."""
    sampler = _main_sampler(workflow)
    scope = _ancestors(workflow, sampler) if sampler else [str(n) for n in workflow]
    found = _find_scalar(workflow, scope, _SCALARS["checkpoint"][0])
    return MODEL_LISTS[found[1]] if found else "checkpoints"


def _lora_nodes(workflow: dict, sampler: str | None) -> list[str]:
    """LoRA nodes in the order they are applied (closest to the checkpoint first)."""
    scope = _ancestors(workflow, sampler) if sampler else [str(n) for n in workflow]
    loras = [n for n in scope if isinstance(node_inputs(workflow, n).get("lora_name"), str)]
    # The one farther from the sampler comes earlier in the chain; _ancestors goes from near to far.
    loras.reverse()
    return loras


def read_params(workflow: dict) -> dict[str, Any]:
    """Current values of the editable parameters. A key that is not found is left out."""
    sampler = _main_sampler(workflow)
    scope = _ancestors(workflow, sampler) if sampler else [str(n) for n in workflow]
    out: dict[str, Any] = {}
    for name, (key, _typ) in _SCALARS.items():
        found = _find_scalar(workflow, scope, key)
        if found is not None:
            out[name] = found[2]
    if sampler:
        negative = trace_negative(workflow, sampler)
        if negative is not None:
            out["negative"] = negative.text
    out["loras"] = [
        {
            "name": node_inputs(workflow, n)["lora_name"],
            "strength": node_inputs(workflow, n).get("strength_model"),
        }
        for n in _lora_nodes(workflow, sampler)
    ]
    savers = prefix_nodes(workflow)
    if savers:
        out["prefix"] = node_inputs(workflow, savers[0])[_PREFIX_KEY]
    return out


def set_param(workflow: dict, name: str, value: Any) -> None:
    """Writes one parameter into its place in the workflow."""
    sampler = _main_sampler(workflow)
    if name == "negative":
        targets = negative_targets(workflow)
        if not targets:
            raise WorkflowError(_("This workflow has no negative prompt node."))
        for target in targets:
            workflow[target.node_id]["inputs"][target.field] = str(value)
        return
    if name == "prefix":
        savers = prefix_nodes(workflow)
        if not savers:
            raise WorkflowError(_("This workflow has no node that saves the image, so the file name cannot be changed."))
        text = check_prefix(value)
        for node_id in savers:
            workflow[node_id]["inputs"][_PREFIX_KEY] = text
        return
    if name not in _SCALARS:
        raise WorkflowError(_("Unknown parameter: {name}", name=name))
    key, typ = _SCALARS[name]
    scope = _ancestors(workflow, sampler) if sampler else [str(n) for n in workflow]
    found = _find_scalar(workflow, scope, key)
    if found is None:
        label = key if isinstance(key, str) else key[0]
        raise WorkflowError(_("This workflow has no '{field}' field, so '{name}' cannot be changed.", field=label, name=name))
    try:
        typed = typ(float(value)) if typ is int else typ(value)
    except (TypeError, ValueError) as exc:
        raise WorkflowError(_("Invalid value for '{name}': {value}", name=name, value=repr(value))) from exc
    if typ is int and name in ("width", "height", "steps") and typed <= 0:
        raise WorkflowError(_("'{name}' must be positive.", name=name))
    workflow[found[0]]["inputs"][found[1]] = typed


def _lora_node(workflow: dict, index: int) -> str:
    loras = _lora_nodes(workflow, _main_sampler(workflow))
    if not 1 <= index <= len(loras):
        raise WorkflowError(n_(len(loras), "There is no LoRA #{index}; this workflow has {n} LoRA (numbers start at 1).",
                               "There is no LoRA #{index}; this workflow has {n} LoRAs (numbers start at 1).", index=index))
    return loras[index - 1]


def set_lora(workflow: dict, index: int, name: str | None = None, strength: Any = None) -> None:
    """Changes the name and/or strength of LoRA number index (starting at 1)."""
    inputs = workflow[_lora_node(workflow, index)]["inputs"]
    if name is not None:
        inputs["lora_name"] = str(name)
    if strength is not None:
        try:
            value = float(strength)
        except (TypeError, ValueError) as exc:
            raise WorkflowError(_("Invalid LoRA strength: {value}", value=repr(strength))) from exc
        for key in ("strength_model", "strength_clip"):
            if key in inputs and not is_link(inputs[key]):
                inputs[key] = value


def _replace_links(workflow: dict, old: list, new: list, skip: str | None = None) -> None:
    for node_id, node in workflow.items():
        if str(node_id) == skip or not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key, value in inputs.items():
            if is_link(value) and str(value[0]) == str(old[0]) and value[1] == old[1]:
                inputs[key] = list(new)


def add_lora(workflow: dict, name: str, strength: float = 0.85) -> None:
    """Adds a LoraLoader at the end of the chain (closest to the sampler)."""
    sampler = _main_sampler(workflow)
    if sampler is None:
        raise WorkflowError(_("The workflow has no sampler, so a LoRA cannot be added."))
    model_link = next(
        (
            node_inputs(workflow, n)["model"]
            for n in _ancestors(workflow, sampler)
            if is_link(node_inputs(workflow, n).get("model"))
        ),
        None,
    )
    positive = trace_positive(workflow, sampler)
    clip_link = node_inputs(workflow, positive.node_id).get("clip") if positive else None
    if model_link is None or not is_link(clip_link):
        raise WorkflowError(_("This workflow's model/clip chain is not standard, so a LoRA cannot be added automatically."))
    new_id = str(max((_numeric_key(n)[0] for n in workflow if _numeric_key(n)[1] == ""), default=0) + 1)
    workflow[new_id] = {
        "inputs": {
            "lora_name": str(name),
            "strength_model": float(strength),
            "strength_clip": float(strength),
            "model": list(model_link),
            "clip": list(clip_link),
        },
        "class_type": "LoraLoader",
        "_meta": {"title": "Load LoRA"},
    }
    _replace_links(workflow, model_link, [new_id, 0], skip=new_id)
    _replace_links(workflow, clip_link, [new_id, 1], skip=new_id)


def remove_lora(workflow: dict, index: int) -> None:
    """Removes a LoRA node; what was linked to it is linked to the previous one in the chain."""
    node_id = _lora_node(workflow, index)
    inputs = node_inputs(workflow, node_id)
    if not is_link(inputs.get("model")):
        raise WorkflowError(_("The model input of this LoRA node is not standard, so it cannot be removed."))
    _replace_links(workflow, [node_id, 0], inputs["model"])
    if is_link(inputs.get("clip")):
        _replace_links(workflow, [node_id, 1], inputs["clip"])
    del workflow[node_id]


def apply_changes(workflow: dict, changes: dict[str, Any]) -> None:
    """Applies parameter changes (an edit, or overrides for one generation).

    Keys of changes: the _SCALARS names, "negative", "prefix" (file name prefix of the output),
    "lora_strength": {1: 0.7}, "lora_name": {1: "x.safetensors"},
    "lora_add": [("name", strength)], "lora_remove": [2],
    "init_image": [name in ComfyUI's input, width, height] + "denoise": 0.6 (img2img; applied last,
    so the image is scaled to the new size if the size changed)
    """
    for name, value in changes.items():
        if value is None or name.startswith("lora_") or name in _IMG2IMG_KEYS:
            continue
        set_param(workflow, name, value)
    for index, name in (changes.get("lora_name") or {}).items():
        set_lora(workflow, int(index), name=name)
    for index, strength in (changes.get("lora_strength") or {}).items():
        set_lora(workflow, int(index), strength=strength)
    # Remove from the highest number down, so that the numbers do not shift.
    for index in sorted({int(i) for i in changes.get("lora_remove") or []}, reverse=True):
        remove_lora(workflow, index)
    for name, strength in changes.get("lora_add") or []:
        add_lora(workflow, name, strength)
    if changes.get("init_image"):
        image, width, height = changes["init_image"]
        use_init_image(workflow, str(image), (int(width), int(height)), changes.get("denoise", IMG2IMG_DENOISE))


# --- img2img ---------------------------------------------------------------------
# An image instead of the empty latent: LoadImage -> (ImageScale if the size differs) -> VAEEncode -> sampler.
# The image is scaled to the generation size with lanczos and cropped at the center if the ratio differs
# (ImageScale "center"): the size setting wins, so the composition may lose its edges.

_IMG2IMG_KEYS = ("init_image", "denoise")
#: Used when img2img gets no denoise.
IMG2IMG_DENOISE = 0.6


def use_init_image(workflow: dict, image: str, size: tuple[int, int], denoise: Any = IMG2IMG_DENOISE) -> None:
    """Replaces the sampler's empty latent with an image (in place). image: its name in ComfyUI's input folder;
    size: the image's (width, height)."""
    samplers = find_samplers(workflow)
    if len(samplers) != 1:
        raise WorkflowError(_("img2img only works for characters with a single KSampler."))
    inputs = node_inputs(workflow, samplers[0])
    latent = inputs.get("latent_image")
    if not is_link(latent) or "denoise" not in inputs or node_class(workflow, latent[0]) != "EmptyLatentImage":
        raise WorkflowError(_("This character's sampler does not support img2img (KSampler + Empty Latent Image expected)."))
    decoders = [n for n in workflow if node_inputs(workflow, n).get("samples") == [samplers[0], 0]
                and is_link(node_inputs(workflow, n).get("vae"))]
    if not decoders:
        raise WorkflowError(_("This character's workflow has no VAE decoder, so img2img is not possible."))
    try:
        strength = float(denoise)
    except (TypeError, ValueError) as exc:
        raise WorkflowError(_("Invalid denoise: {value}", value=repr(denoise))) from exc
    if not 0.05 <= strength <= 1.0:
        raise WorkflowError(_("Denoise must be between 0.05 and 1 (low = close to the image; 0.5-0.7 is recommended)."))
    target = node_inputs(workflow, latent[0])
    width, height = int(target["width"]), int(target["height"])

    def node(cls: str, title: str, **values: Any) -> dict[str, Any]:
        return {"inputs": values, "class_type": cls, "_meta": {"title": title}}

    start = _next_id(workflow)
    workflow[str(start)] = node("LoadImage", "Load Image", image=str(image))
    pixels = [str(start), 0]
    if tuple(size) != (width, height):
        workflow[str(start + 1)] = node("ImageScale", "Upscale Image", image=pixels, upscale_method="lanczos",
                                        width=width, height=height, crop="center")
        pixels = [str(start + 1), 0]
    workflow[str(start + 2)] = node("VAEEncode", "VAE Encode", pixels=pixels,
                                    vae=list(node_inputs(workflow, decoders[0])["vae"]))
    inputs["latent_image"] = [str(start + 2), 0]
    inputs["denoise"] = strength
    _drop_unused(workflow, [str(latent[0])])


# --- Standard skeleton --------------------------------------------------------------

#: The positive prompt field in standard_workflow (node, input).
STANDARD_PROMPT = ("3", "text")


def standard_workflow(
    checkpoint: str,
    width: int,
    height: int,
    steps: int,
    cfg: float,
    sampler: str,
    scheduler: str,
    negative: str = "",
    clip_skip: int = -2,
) -> dict[str, Any]:
    """The standard txt2img skeleton for creating a character without a PNG.

    checkpoint -> CLIP skip -> positive/negative -> empty latent -> KSampler -> VAE decode -> save.
    The VAE comes from the checkpoint itself. There is no LoRA; add_lora puts LoRAs into the chain
    (they get the numbers 10, 11...).
    """

    def node(cls: str, title: str, **inputs: Any) -> dict[str, Any]:
        return {"inputs": inputs, "class_type": cls, "_meta": {"title": title}}

    return {
        "1": node("CheckpointLoaderSimple", "Load Checkpoint", ckpt_name=str(checkpoint)),
        "2": node("CLIPSetLastLayer", "CLIP Set Last Layer", stop_at_clip_layer=int(clip_skip), clip=["1", 1]),
        "3": node("CLIPTextEncode", "CLIP Text Encode (Prompt)", text="", clip=["2", 0]),
        "4": node("CLIPTextEncode", "CLIP Text Encode (Prompt)", text=str(negative), clip=["2", 0]),
        "5": node(
            "KSampler", "KSampler",
            seed=0, steps=int(steps), cfg=float(cfg), sampler_name=str(sampler), scheduler=str(scheduler),
            denoise=1.0, model=["1", 0], positive=["3", 0], negative=["4", 0], latent_image=["6", 0],
        ),
        "6": node("EmptyLatentImage", "Empty Latent Image", width=int(width), height=int(height), batch_size=1),
        "7": node("VAEDecode", "VAE Decode", samples=["5", 0], vae=["1", 2]),
        "9": node("SaveImage", "Save Image", filename_prefix="ComfyUI", images=["7", 0]),
    }


#: The positive prompt field in anima_workflow (node, input).
ANIMA_PROMPT = ("5", "text")


def anima_workflow(
    unet: str,
    clip: str,
    vae: str,
    width: int,
    height: int,
    steps: int,
    cfg: float,
    sampler: str,
    scheduler: str,
    negative: str = "",
) -> dict[str, Any]:
    """The Anima skeleton.

    An Anima model is not a checkpoint: the diffusion model (UNETLoader), the text encoder (CLIPLoader,
    type "stable_diffusion") and the VAE are separate files. There is no CLIP skip. add_lora puts LoRAs
    behind UNETLoader and CLIPLoader (they get the numbers 11, 12...).
    """

    def node(cls: str, title: str, **inputs: Any) -> dict[str, Any]:
        return {"inputs": inputs, "class_type": cls, "_meta": {"title": title}}

    return {
        "1": node("UNETLoader", "Load Diffusion Model", unet_name=str(unet), weight_dtype="default"),
        "2": node("CLIPLoader", "Load CLIP", clip_name=str(clip), type="stable_diffusion", device="default"),
        "3": node("VAELoader", "Load VAE", vae_name=str(vae)),
        "5": node("CLIPTextEncode", "CLIP Text Encode (Prompt)", text="", clip=["2", 0]),
        "6": node("CLIPTextEncode", "CLIP Text Encode (Prompt)", text=str(negative), clip=["2", 0]),
        "7": node("EmptyLatentImage", "Empty Latent Image", width=int(width), height=int(height), batch_size=1),
        "8": node(
            "KSampler", "KSampler",
            seed=0, steps=int(steps), cfg=float(cfg), sampler_name=str(sampler), scheduler=str(scheduler),
            denoise=1.0, model=["1", 0], positive=["5", 0], negative=["6", 0], latent_image=["7", 0],
        ),
        "9": node("VAEDecode", "VAE Decode", samples=["8", 0], vae=["3", 0]),
        "10": node("SaveImage", "Save Image", filename_prefix=FALLBACK_PREFIX, images=["9", 0]),
    }


# --- Upscale -------------------------------------------------------------------------
# The image is uploaded to ComfyUI's input folder and enlarged in one of two ways. ESRGAN: the model
# enlarges 4 times; for 2× the result is halved with lanczos (the file is about 4 times smaller and the
# model's clean lines stay). Hires fix: on top of that, the image is drawn once more at low strength with
# its own embedded workflow (model, LoRA, prompt, seed); the composition stays and detail is added.
# Hires has no 4× (redrawing is slow and may not fit in VRAM).

UPSCALE_MODEL = "RealESRGAN_x4plus_anime_6B.pth"
#: The model's own factor; the requested factor is reached by shrinking the result.
UPSCALE_MODEL_FACTOR = 4
#: The factors to choose from. Hires fix has no 4× (slow, VRAM). 1.5× is for hires on Anima, which gets noisy
#: above about 1536² (~2.4 MP); at 2× (832x1216 -> ~4 MP) the result is pale and dotted.
UPSCALE_FACTORS = (1.5, 2, 4)
HIRES_FACTORS = (1.5, 2)
#: Not allowed in the prefix: what file names forbid + ComfyUI's %variable% pattern.
_UPSCALE_PREFIX_BAD = _PREFIX_BAD + "%"


#: Method -> what is added to the output name (after the source image's name).
UPSCALE_SUFFIXES = {"esrgan": " Upscale", "hires": " Upscale Hires", "face": " Upscale Face"}


def upscale_prefix(file_name: str, hires: bool = False, method: str | None = None) -> str:
    """The source image's name (without extension) + " Upscale" (" Upscale Hires" for hires fix, " Upscale Face"
    for face fix)."""
    stem = str(file_name).replace("\\", "/").rsplit("/", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    clean = "".join("_" if ch in _UPSCALE_PREFIX_BAD else ch for ch in stem).strip() or "Image"
    return clean + UPSCALE_SUFFIXES[method or ("hires" if hires else "esrgan")]


def _upscale_nodes(start: int, image: str, factor: float, model: str) -> tuple[dict[str, Any], list]:
    """LoadImage -> enlarge with the model (-> shrink). (nodes, link to the enlarged image)."""
    if factor not in UPSCALE_FACTORS:
        raise WorkflowError(_("The upscale factor must be one of {values}, not {value}.",
                              values=", ".join(f"{f:g}" for f in UPSCALE_FACTORS), value=factor))

    def node(cls: str, title: str, **inputs: Any) -> dict[str, Any]:
        return {"inputs": inputs, "class_type": cls, "_meta": {"title": title}}

    ids = [str(start + i) for i in range(4)]
    nodes = {
        ids[0]: node("LoadImage", "Load Image", image=str(image)),
        ids[1]: node("UpscaleModelLoader", "Load Upscale Model", model_name=str(model)),
        ids[2]: node("ImageUpscaleWithModel", "Upscale Image (using Model)",
                     upscale_model=[ids[1], 0], image=[ids[0], 0]),
    }
    out = [ids[2], 0]
    if factor != UPSCALE_MODEL_FACTOR:
        nodes[ids[3]] = node("ImageScaleBy", "Upscale Image By", image=[ids[2], 0],
                             upscale_method="lanczos", scale_by=factor / UPSCALE_MODEL_FACTOR)
        out = [ids[3], 0]
    return nodes, out


def upscale_workflow(image: str, prefix: str, factor: float = 2, model: str = UPSCALE_MODEL) -> dict[str, Any]:
    """Enlarging only (ESRGAN). image: its name in ComfyUI's input folder (may include a subfolder)."""
    workflow, out = _upscale_nodes(1, image, factor, model)
    workflow["9"] = {"inputs": {"filename_prefix": str(prefix), "images": out},
                     "class_type": "SaveImage", "_meta": {"title": "Save Image"}}
    return workflow


def _redraw_parts(workflow: dict[str, Any], denoise: Any) -> tuple[str, dict[str, Any], list, float]:
    """What redrawing with the image's own workflow needs (shared by hires fix and face fix): (sampler, sampler inputs,
    VAE link, strength). A clear error if the image is not suitable."""
    samplers = find_samplers(workflow)
    if len(samplers) != 1:
        raise WorkflowError(
            _("This image's workflow has no sampler; redrawing (hires fix, face fix) needs exactly one KSampler.") if not samplers
            else _("This image's workflow has more than one sampler; redrawing (hires fix, face fix) needs exactly one KSampler."))
    sampler = samplers[0]
    inputs = node_inputs(workflow, sampler)
    if not is_link(inputs.get("latent_image")) or "denoise" not in inputs:
        raise WorkflowError(_("This image's sampler does not support redrawing (KSampler expected)."))
    decoders = [n for n in workflow
                if is_link(node_inputs(workflow, n).get("samples"))
                and str(node_inputs(workflow, n)["samples"][0]) == sampler
                and is_link(node_inputs(workflow, n).get("vae"))]
    if not decoders:
        raise WorkflowError(_("This image's workflow has no VAE decoder, so it cannot be redrawn."))
    try:
        strength = float(denoise)
    except (TypeError, ValueError) as exc:
        raise WorkflowError(_("Invalid strength: {value}", value=repr(denoise))) from exc
    if not 0.05 <= strength <= 1.0:
        raise WorkflowError(_("The strength must be between 0.05 and 1 (0.3-0.5 is recommended)."))
    return sampler, inputs, list(node_inputs(workflow, decoders[0])["vae"]), strength


def _next_id(workflow: dict[str, Any]) -> int:
    return max((_numeric_key(n)[0] for n in workflow if _numeric_key(n)[1] == ""), default=0) + 1


def _drop_unused(workflow: dict[str, Any], node_ids: Iterable[str]) -> None:
    """Removes nodes nothing links to any more (ComfyUI would not run them anyway; the record stays simple)."""
    for node_id in node_ids:
        if not any(is_link(v) and str(v[0]) == str(node_id)
                   for n in workflow for v in node_inputs(workflow, n).values()):
            workflow.pop(str(node_id), None)


def hires_workflow(
    original: dict[str, Any], image: str, prefix: str, denoise: float = 0.4, model: str = UPSCALE_MODEL,
    factor: float = 2,
) -> dict[str, Any]:
    """Hires fix: the image's own workflow (from the PNG), with the enlarged image instead of the empty latent.

    Model, LoRAs, prompts, seed and sampler settings stay as in the PNG; only the sampler's input (the enlarged
    image encoded with the VAE) and the denoise change.
    """
    workflow = copy.deepcopy(validate(original))
    _sampler, inputs, vae, strength = _redraw_parts(workflow, denoise)
    if factor not in HIRES_FACTORS:
        raise WorkflowError(_("Hires fix only supports these factors: {values}", values=", ".join(f"{f:g}×" for f in HIRES_FACTORS)))
    start = _next_id(workflow)
    nodes, upscaled = _upscale_nodes(start, image, factor, model)
    workflow.update(nodes)
    encoder = str(start + 4)
    workflow[encoder] = {"inputs": {"pixels": upscaled, "vae": vae},
                         "class_type": "VAEEncode", "_meta": {"title": "VAE Encode"}}
    old_latent = str(inputs["latent_image"][0])
    inputs["latent_image"] = [encoder, 0]
    inputs["denoise"] = strength
    _drop_unused(workflow, [old_latent])
    for node_id in prefix_nodes(workflow):
        workflow[node_id]["inputs"][_PREFIX_KEY] = str(prefix)
    return workflow


#: Face fix (FaceDetailer of the Impact Pack) finds the face with this model (ComfyUI models/ultralytics).
FACE_DETECTOR = "bbox/face_yolov8m.pt"
#: The face region is enlarged to this size and drawn (at most FACE_MAX_SIZE). The region stays small because Anima gets
#: noisy above about 1536²; the size of the whole image does not matter.
FACE_GUIDE_SIZE = 768
FACE_MAX_SIZE = 1024


def face_workflow(
    original: dict[str, Any], image: str, prefix: str, denoise: float = 0.4, model: str = UPSCALE_MODEL,
    factor: float = 2,
) -> dict[str, Any]:
    """Face fix: the image is enlarged with ESRGAN, then only the face(s) are redrawn with the image's own model, LoRAs,
    prompts and seed and pasted back (like ADetailer in A1111).

    Faster than hires fix, which redraws the whole image (only a small region is sampled), and it does not break Anima
    at large sizes. If no face is found, the result is just the ESRGAN upscale.
    """
    workflow = copy.deepcopy(validate(original))
    sampler, inputs, vae, strength = _redraw_parts(workflow, denoise)
    positive = node_inputs(workflow, str(inputs["positive"][0]))
    if not is_link(positive.get("clip")):
        raise WorkflowError(_("This image's positive prompt has no text encoder link, so the face cannot be fixed."))
    start = _next_id(workflow)
    nodes, upscaled = _upscale_nodes(start, image, factor, model)
    workflow.update(nodes)
    detector, detailer = str(start + 5), str(start + 6)
    workflow[detector] = {"inputs": {"model_name": FACE_DETECTOR},
                          "class_type": "UltralyticsDetectorProvider", "_meta": {"title": "Face detector"}}
    workflow[detailer] = {"class_type": "FaceDetailer", "_meta": {"title": "FaceDetailer"}, "inputs": {
        "image": upscaled, "model": list(inputs["model"]), "clip": list(positive["clip"]), "vae": vae,
        "positive": list(inputs["positive"]), "negative": list(inputs["negative"]),
        "seed": inputs.get("seed", 0), "steps": inputs["steps"], "cfg": inputs["cfg"],
        "sampler_name": inputs["sampler_name"], "scheduler": inputs["scheduler"], "denoise": strength,
        "guide_size": FACE_GUIDE_SIZE, "guide_size_for": True, "max_size": FACE_MAX_SIZE,
        "feather": 5, "noise_mask": True, "force_inpaint": True,
        "bbox_threshold": 0.5, "bbox_dilation": 10, "bbox_crop_factor": 3.0, "bbox_detector": [detector, 0],
        "sam_detection_hint": "center-1", "sam_dilation": 0, "sam_threshold": 0.93, "sam_bbox_expansion": 0,
        "sam_mask_hint_threshold": 0.7, "sam_mask_hint_use_negative": "False",
        "drop_size": 10, "wildcard": "", "cycle": 1,
    }}
    savers = prefix_nodes(workflow)
    if not savers:
        raise WorkflowError(_("This image's workflow has no node that saves the image."))
    for node_id in savers:
        workflow[node_id]["inputs"]["images"] = [detailer, 0]
        workflow[node_id]["inputs"][_PREFIX_KEY] = str(prefix)
    # The chain that made the original image (sampler -> decoder, empty latent) is not used any more.
    decoders = [n for n in workflow if node_inputs(workflow, n).get("samples") == [sampler, 0]]
    _drop_unused(workflow, decoders)
    _drop_unused(workflow, [sampler])
    _drop_unused(workflow, [str(inputs["latent_image"][0])])
    return workflow


# --- Preparing to generate --------------------------------------------------------

def seed_fields(workflow: dict, node_ids: Iterable[str] | None = None) -> list[tuple[str, str]]:
    """Literal (not linked) seed/noise_seed fields."""
    targets = [str(n) for n in node_ids] if node_ids is not None else [str(n) for n in workflow]
    out: list[tuple[str, str]] = []
    for node_id in targets:
        inputs = node_inputs(workflow, node_id)
        for key in ("seed", "noise_seed"):
            value = inputs.get(key)
            if value is not None and not is_link(value):
                out.append((node_id, key))
    out.sort(key=lambda p: (_numeric_key(p[0]), p[1]))
    return out


def read_seed(workflow: dict) -> int | None:
    fields = seed_fields(workflow)
    if not fields:
        return None
    value = node_inputs(workflow, fields[0][0]).get(fields[0][1])
    return value if isinstance(value, int) else None


def negative_targets(workflow: dict, exclude_node_id: str | None = None) -> list[TextNode]:
    """The text nodes on the samplers' negative side (without repeats)."""
    targets: list[TextNode] = []
    seen: set[str] = set()
    for sampler in find_samplers(workflow):
        node = trace_negative(workflow, sampler)
        if node is None or node.node_id in seen:
            continue
        if exclude_node_id is not None and node.node_id == str(exclude_node_id):
            continue
        seen.add(node.node_id)
        targets.append(node)
    return targets


def append_negative(workflow: dict, extra: str, exclude_node_id: str | None = None) -> list[str]:
    """Adds to the end of the negative prompt and returns the new negative texts.

    Without a negative node it is an error: dropping the addition silently would let something into the
    image that the user believes is excluded.
    """
    targets = negative_targets(workflow, exclude_node_id)
    if not targets:
        raise WorkflowError(_("No negative prompt node was found, so nothing can be added to the negative in this workflow."))
    result: list[str] = []
    for target in targets:
        text = prompts.combine(target.text, extra).text
        workflow[target.node_id]["inputs"][target.field] = text
        result.append(text)
    return result


def prepare(
    workflow: dict,
    prompt_node: str,
    prompt_field: str,
    final_prompt: str,
    seed: int,
    negative_extra: str | None = None,
    changes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A copy ready to send; the saved workflow is not touched."""
    wf = copy.deepcopy(workflow)
    if changes:
        apply_changes(wf, changes)
    node = wf.get(str(prompt_node))
    if not isinstance(node, dict) or prompt_field not in (node.get("inputs") or {}):
        raise WorkflowError(_("The prompt field {field} is not in the workflow; pick the character's prompt node again.",
                              field=f"{prompt_node}.{prompt_field}"))
    node["inputs"][prompt_field] = final_prompt
    if negative_extra and negative_extra.strip(" ,"):
        append_negative(wf, negative_extra, exclude_node_id=prompt_node)
    for node_id, key in seed_fields(wf):
        wf[node_id]["inputs"][key] = int(seed)
    return wf


# --- Template and digest -------------------------------------------------------------------
# The queue does not store the whole workflow per item: items with the same settings share one template (empty prompt,
# seed 0). fill(template) == prepare(...), which a test guarantees. The cell digest comes from the template too.

def make_template(
    workflow: dict, prompt_node: str, prompt_field: str,
    negative_extra: str | None = None, changes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return prepare(workflow, prompt_node, prompt_field, "", 0, negative_extra, changes)


def fill(template: dict, prompt_node: str, prompt_field: str, final_prompt: str, seed: int) -> dict[str, Any]:
    wf = copy.deepcopy(template)
    if prompt_node:
        wf[str(prompt_node)]["inputs"][prompt_field] = final_prompt
        for node_id, key in seed_fields(wf):
            wf[node_id]["inputs"][key] = int(seed)
    return wf


def template_digest(template: dict) -> str:
    """Digest of everything that affects the image; the file name prefix and node titles (_meta) do not count."""
    bare = {}
    for node_id, node in template.items():
        inputs = {k: v for k, v in node_inputs(template, node_id).items() if k != _PREFIX_KEY}
        cls = node_class(template, node_id)
        bare[str(node_id)] = ["SaveImage" if cls == "PreviewImage" else cls, inputs]
    raw = json.dumps(bare, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def cell_digest(digest: str, final_prompt: str, seed: int) -> str:
    return hashlib.sha256(f"{digest}\n{int(seed)}\n{final_prompt}".encode("utf-8")).hexdigest()[:32]


def digest_of_image(workflow: dict) -> str | None:
    """The cell digest from the workflow of a generated PNG."""
    node, seed = detect(workflow).prompt_node, read_seed(workflow)
    if node is None or seed is None:
        return None
    return cell_digest(template_digest(make_template(workflow, node.node_id, node.field)), node.text, seed)


def without_saving(workflow: dict) -> dict[str, Any]:
    """Turns the saving nodes into previews: nothing is written to the output folder (for tests)."""
    wf = copy.deepcopy(workflow)
    for node_id in prefix_nodes(wf):
        wf[node_id] = {"class_type": "PreviewImage", "inputs": {"images": wf[node_id]["inputs"]["images"]}}
    return wf


def family(workflow: dict) -> str:
    return "anima" if model_list(workflow) == "unets" else "sdxl"
