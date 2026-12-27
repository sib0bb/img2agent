"""Generation plan: a dry run and a real run use the same plan.

Plan items point to shared workflow templates; the queue writes the templates to disk, so a queued job runs with the
settings it was started with, even if the character changes later.
"""

from __future__ import annotations

import copy
import difflib
import json
import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from img2agent import AppError, library, models, prompts
from img2agent import workflow as wf
from img2agent.characters import Version
from img2agent.i18n import _, n_

if TYPE_CHECKING:
    from img2agent.engine import Engine

MAX_ITEMS = 5000
DEFAULT_SECONDS = 15.0
STRENGTHS = {("anima", False): 1.0, ("anima", True): 1.0, ("sdxl", False): 0.85, ("sdxl", True): 0.8}
#: Variation similarity -> denoise (low = close to the image).
LIKENESS = {"very-similar": 0.4, "similar": 0.55, "free": 0.7}


@dataclass
class Item:
    template: int
    prompt: str
    final: str
    seed: int | None
    node: str = ""
    prompt_field: str = ""
    version_id: str = ""
    character: str = ""
    label: str = ""
    cell: tuple[str, str] | None = None        # (column, row) keys
    speed: str = ""
    source: str = ""                           # input file to upload (its name in workspace/inputs)
    width: int | None = None
    height: int | None = None
    removed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    drawn: bool = False


@dataclass
class Plan:
    items: list[Item] = field(default_factory=list)
    templates: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    negatives: list[str] = field(default_factory=list)
    chains: list[dict[str, Any]] = field(default_factory=list)
    kind: str = "generation"
    title: str = ""
    table: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    def add_template(self, template: dict[str, Any]) -> int:
        self.templates.append(template)
        return len(self.templates) - 1


# --- Resolving names ------------------------------------------------------------------------------

def _kind_name(kind: str) -> str:
    return {"model": _("model"), "sampler": _("sampler"), "scheduler": _("scheduler"), "style LoRA": _("style LoRA")}.get(kind, kind)


def resolve_option(kind: str, value: str, options: list[str]) -> str:
    """Turns a name into its exact entry in ComfyUI's list (a part that matches only one is enough). If the list is empty
    (ComfyUI is closed) the name stays as written."""
    value = str(value or "").strip()
    if not options:
        return value
    key = value.lower()
    for option in options:
        if option.lower() == key:
            return option
    partial = [o for o in options if key and key in o.lower()]
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise AppError(_("'{value}' matches more than one {kind}.", value=value, kind=_kind_name(kind)),
                        _("Write more of the name. Matches: {names}", names=" | ".join(partial[:6])), "uncertain")
    close = difflib.get_close_matches(value, options, n=4, cutoff=0.4)
    raise AppError(_("ComfyUI has no such {kind}: {value}", kind=_kind_name(kind), value=value),
                    _("Closest: {names}", names=" | ".join(close)) if close else _("Check that the file is in place."), "option_missing")


def lora_index(version: Version, target: str) -> int:
    """LoRA target -> number in the chain. "character" and "style" find the right LoRA in every variant: the number of
    LoRAs differs per variant, so "number 2" is a different LoRA in each."""
    names = [str(l["name"]) for l in version.params.get("loras", [])]
    text = str(target).strip()
    if text.isdigit():
        if not 1 <= int(text) <= len(names):
            raise AppError(n_(len(names), "'{name}' has no LoRA number {no} (it has {n} LoRA).",
                              "'{name}' has no LoRA number {no} (it has {n} LoRAs).", name=version.full_name, no=text))
        return int(text)
    key = text.casefold()
    if key in ("character", "style", "artstyle"):
        style = key != "character"
        found = [i for i, n in enumerate(names, 1) if library.is_style(n) == style]
        if not found:
            raise AppError(_("'{name}' has no style LoRA.", name=version.full_name) if style
                           else _("'{name}' has no character LoRA.", name=version.full_name))
        return found[-1]         # helper LoRAs come first in the chain, the character's own last
    exact = [i for i, n in enumerate(names, 1) if key in (library.stem(n).casefold(), n.casefold())]
    partial = exact or [i for i, n in enumerate(names, 1) if key and key in n.casefold()]
    if len(partial) != 1:
        raise AppError(_("'{name}' has no LoRA named '{lora}'.", name=version.full_name, lora=text) if not partial
                       else _("'{lora}' matches more than one LoRA of '{name}'.", name=version.full_name, lora=text))
    return partial[0]


def resolved(m: "Engine", version: Version, change: models.Overrides | None) -> models.Overrides | None:
    """A copy with exact ComfyUI names and with empty LoRA strengths filled in; the LoRA family is checked. Uses the
    network and files, so it is never called under the character lock."""
    if change is None or not (change.model or change.sampler or change.scheduler or change.lora_change or change.lora_add):
        return change
    options, kind = m.options(), wf.model_list(version.workflow)
    new: dict[str, Any] = {}
    for key, pool, label in (("model", kind, "model"), ("sampler", "samplers", "sampler"), ("scheduler", "schedulers", "scheduler")):
        if value := getattr(change, key):
            new[key] = resolve_option(label, value, options.get(pool, []))
    loras = options.get("loras", [])
    new["lora_change"] = {k: resolve_option("LoRA", v, loras) for k, v in change.lora_change.items()}
    added = [(resolve_option("LoRA", l.name, loras), l.strength) for l in change.lora_add]
    new["lora_add"] = [models.AddLora(name=n, strength=STRENGTHS[(version.family, library.is_style(n))] if g is None else g) for n, g in added]
    m.library.check_family(version.family, [*new["lora_change"].values(), *(n for n, _ in added)], f"'{version.full_name}'")
    return change.model_copy(update=new)


def to_changes(version: Version, change: models.Overrides | None) -> dict[str, Any]:
    """Overrides that went through resolved() -> the dict for workflow.apply_changes."""
    out: dict[str, Any] = {}
    if change is None:
        return out
    for attr, key in (("width", "width"), ("height", "height"), ("steps", "steps"), ("cfg", "cfg"),
                      ("clip_skip", "clip_skip"), ("negative", "negative")):
        value = getattr(change, attr)
        if value is not None:
            out[key] = value
    for key in ("width", "height"):
        if key in out and out[key] % 8:
            raise AppError(_("Width and height must be multiples of 8: {value}", value=out[key]), _("Example: 832x1216"))
    for attr, key in (("model", "checkpoint"), ("sampler", "sampler"), ("scheduler", "scheduler")):
        if value := getattr(change, attr):
            out[key] = value
    if change.lora_change:
        out["lora_name"] = {lora_index(version, k): v for k, v in change.lora_change.items()}
    if change.lora_add:
        out["lora_add"] = [(l.name, l.strength) for l in change.lora_add]
    if change.lora_strength:
        out["lora_strength"] = {lora_index(version, k): v for k, v in change.lora_strength.items()}
    if change.lora_remove:
        out["lora_remove"] = sorted({lora_index(version, k) for k in change.lora_remove})
    return out


def changed(m: "Engine", version: Version, change: models.Overrides | None) -> Version:
    """A changed copy of the variant (not saved)."""
    return apply(version, resolved(m, version, change))


def apply(version: Version, change: models.Overrides | None) -> Version:
    """changed() with a change whose names are already resolved."""
    new = copy.deepcopy(version)
    if change is None:
        return new
    if change.base_prompt is not None:
        new.base_prompt = change.base_prompt.strip()
    changes = to_changes(version, change)
    if changes:
        wf.apply_changes(new.workflow, changes)
    return new


# --- Time estimate ------------------------------------------------------------------------------

def speed_key(params: dict[str, Any]) -> str:
    """At CFG 1 there is no negative pass, so a step is twice as fast; that is why it is part of the key."""
    double = "2" if isinstance(params.get("cfg"), (int, float)) and params["cfg"] != 1 else "1"
    return "|".join(str(x) for x in (params.get("checkpoint", ""), params.get("width", 0), params.get("height", 0),
                                     params.get("steps", 0), double))


class Speeds:
    def __init__(self, m: "Engine") -> None:
        self.db = m.db

    def table(self) -> dict[str, float]:
        return {r["key"]: r["seconds"] for r in self.db.all("SELECT * FROM speeds")}

    @staticmethod
    def of(table: dict[str, float], key: str, version_id: str = "") -> float:
        """The measurement for the same settings; else scaled (pixels × steps) from the same model; else the variant's old speed."""
        if key in table:
            return table[key]
        parts = key.split("|")
        if len(parts) == 5:
            work = float(parts[1]) * float(parts[2]) * float(parts[3]) * float(parts[4])
            for other, seconds in table.items():
                o = other.split("|")
                if len(o) == 5 and o[0] == parts[0]:
                    base = float(o[1]) * float(o[2]) * float(o[3]) * float(o[4])
                    if base and work:
                        return seconds * work / base
        return table.get(f"variant:{version_id}", DEFAULT_SECONDS)

    def total(self, items: list[Any]) -> float:
        table = self.table()
        return round(sum(self.of(table, i.speed, i.version_id) for i in items), 1)

    def learn(self, key: str, seconds: float) -> None:
        """Exponential average: one slow image does not spoil the estimate."""
        old = self.db.value("SELECT seconds FROM speeds WHERE key=?", key)
        self.db.insert("speeds", key=key, seconds=round(seconds if old is None else old * 0.7 + seconds * 0.3, 2))


# --- Building the plan -----------------------------------------------------------------------------------

def weight_limit(version: Version) -> float:
    return prompts.ANIMA_WEIGHT_LIMIT if version.family == "anima" else prompts.WEIGHT_LIMIT


def _lines(req: models.GenerationRequest) -> list[prompts.PromptLine]:
    if req.prompts:
        lines = [line for text in req.prompts for line in prompts.single_prompt(text)]
    elif req.rows:
        lines = prompts.parse_lines(req.prompt)
    else:
        lines = prompts.single_prompt(req.prompt)
        if not lines and req.use_base:
            return [prompts.PromptLine("")]        # generate with the base prompt only
    if not lines:
        raise AppError(_("The prompt is empty."), _("Write at least one prompt."))
    for number, line in enumerate(lines, 1):
        line.lineno = line.lineno if req.rows else number
    return lines


def _prompt_notes(lines: list[prompts.PromptLine], versions: list[Version]) -> list[str]:
    """Prompt warnings; the weight limit depends on the family (2.0 breaks SDXL, on Anima it is normal)."""
    notes = []
    limits = {v.family: weight_limit(v) for v in versions}
    for line in lines:
        found = {fam: prompts.lint(line.text, limit) for fam, limit in limits.items()}
        for text in dict.fromkeys(w for ws in found.values() for w in ws):
            only = [fam for fam, ws in found.items() if text in ws]
            if len(lines) > 1:
                text = _("{warning} (line {line})", warning=text, line=line.lineno)
            if len(only) < len(found):
                text = _("{warning} [{family} characters]", warning=text, family=library.FAMILY_NAMES[only[0]])
            notes.append(text)
    return notes


def chain_of(version: Version) -> dict[str, Any]:
    return {"name": version.full_name, "loras": [{"no": i, "name": l["name"], "strength": l["strength"]}
                                                  for i, l in enumerate(version.params.get("loras", []), 1)]}


def from_source(m: "Engine", req: models.GenerationRequest) -> models.GenerationRequest:
    """"I like this one, do it like that": the image's character, scene, seed and size + the requested difference."""
    if req.prompt or req.prompts:
        raise AppError("The source image's own prompt is used; do not give another prompt.", "Write the difference with --add and --remove.", "usage")
    info = m.outputs.image_info(req.source)
    if not info.variant_id and not req.characters:
        raise AppError(_("The character of this image is not saved here."), _("Name the character too, or pick another image."))
    tags, gone = prompts.split_top(info.extra), {prompts._key(t): t for t in prompts.parse_tag_list(",".join(req.remove))}
    missing = [t for key, t in gone.items() if key not in {prompts._key(x) for x in tags}]
    if missing:
        raise AppError(f"Not in the image's scene: {', '.join(missing)}", f"Scene: {info.extra or '(empty)'}", "usage")
    scene = ", ".join([*(t for t in tags if prompts._key(t) not in gone), *prompts.split_top(req.add)])
    change = req.overrides.model_copy() if req.overrides else models.Overrides()
    if change.width is None and change.height is None and info.width and info.height:
        change.width, change.height = info.width, info.height
    seed = req.seed if req.seed is not None else info.seed
    return req.model_copy(update={"characters": req.characters or [info.variant_id], "prompt": scene, "seed": seed, "overrides": change,
                                  "source": ""})


def build(m: "Engine", req: models.GenerationRequest) -> Plan:
    if req.source.strip():
        req = from_source(m, req)
    elif req.add or req.remove:
        raise AppError("add and remove only work with a source image.", code="usage")
    found = [m.characters.find(q)[1] for q in req.characters if str(q).strip()]
    versions = list({v.id: v for v in found}.values())
    if not versions:
        raise AppError(_("No character is given."))
    if req.overrides and req.overrides.base_prompt is not None and not req.use_base:
        raise AppError(_("The base prompt cannot be both changed and turned off."))
    lines = _lines(req)
    init = m.inputs.take(req.img2img) if req.img2img.strip() else None
    if req.denoise and init is None:
        raise AppError(_("Denoise only works when generating from an image (img2img)."))
    denoises: list[float | None] = list(req.denoise) or ([wf.IMG2IMG_DENOISE] if init else [None])
    if len(lines) * req.count * len(versions) * len(denoises) > MAX_ITEMS:
        raise AppError(_("One job can generate at most {n} images.", n=MAX_ITEMS), _("Split the job."))

    plan = Plan(notes=_prompt_notes(lines, versions))
    # The seed is drawn once per prompt and is the same for every character (and denoise): the difference should come
    # from the character, not from chance.
    rng = random.Random()
    drawn = {(r, i): rng.randint(0, prompts.MAX_SEED) for r in range(req.count) for i in range(len(lines))}
    if req.short_seed:
        start = rng.randrange(1000, 1_000_000)
        drawn = {(r, i): start + r * len(lines) + i for r, i in drawn}
    show_chain = bool(req.overrides and (req.overrides.lora_strength or req.overrides.lora_remove or req.overrides.lora_add or req.overrides.lora_change))
    extra_negative = req.negative_add.strip(" ,")
    for version in versions:
        current = changed(m, version, req.overrides)
        if show_chain:
            plan.chains.append(chain_of(current))
        params = current.params
        variants = []
        for denoise in denoises:
            changes = {"init_image": [m.inputs.comfy_name(init.name), *init.size], "denoise": denoise} if init else None
            # A wrong override or a missing negative node shows up here, before any GPU time is spent.
            variants.append((denoise, plan.add_template(wf.make_template(
                current.workflow, current.prompt_node, current.prompt_field, extra_negative, changes))))
        if extra_negative:
            plan.negatives += [n for n in (t.text for t in wf.negative_targets(plan.templates[variants[0][1]],
                                                                             current.prompt_node))
                               if n not in plan.negatives]
        base = current.base_prompt if req.use_base else ""
        for r in range(req.count):
            for i, line in enumerate(lines):
                combined = prompts.combine(base, line.text)
                if not combined.text:
                    raise AppError(_("The prompt for '{name}' is empty (the base prompt is empty too).", name=version.full_name))
                fixed = line.seed if line.seed is not None else req.seed
                # The same prompt and seed give the same image: repeats move the seed by 1.
                seed = drawn[(r, i)] if fixed is None else (fixed + r) % (prompts.MAX_SEED + 1)
                required = list(dict.fromkeys([*prompts.parse_tag_list(",".join(req.required)), *line.required]))
                for denoise, template in variants:
                    label = " · ".join(x for x in (f"denoise {denoise:g}" if denoise is not None else "",
                                                   _("line {line}", line=line.lineno) if len(lines) > 1 else "") if x)
                    plan.items.append(Item(
                        template, line.text, combined.text, seed, current.prompt_node, current.prompt_field,
                        version.id, version.full_name, label, speed=speed_key(params), source=init.name if init else "",
                        width=params.get("width"), height=params.get("height"), removed=combined.removed,
                        missing=[t for t in required if not prompts.has_tag(combined.text, t)], drawn=fixed is None))
    if req.count > 1 and (req.seed is not None or any(l.seed is not None for l in lines)):
        plan.notes.append(_("The fixed seed goes up by 1 for each repeat ({n} images).", n=req.count))
    plan.title = versions[0].full_name + (f" +{len(versions) - 1}" if len(versions) > 1 else "")
    return plan


def variation(m: "Engine", req: models.VariationRequest) -> Plan:
    """Images similar to a generated one: same variant and scene prompt, img2img from the image, new seeds."""
    info = m.outputs.image_info(req.image)
    if not info.variant_id:
        raise AppError(_("The character of this image is not saved here, so no variation can be made."),
                        _("The character may have been deleted, or the image was saved under another name."))
    plan = build(m, models.GenerationRequest(characters=[info.variant_id], prompt=info.extra, count=req.count,
                                          img2img=req.image, denoise=[LIKENESS[req.similarity]]))
    plan.kind = "variation"
    plan.title = _("{name}, variation", name=plan.title)
    return plan


def check_required(plan: Plan) -> None:
    bad = [(n, i.missing) for n, i in enumerate(plan.items, 1) if i.missing]
    if bad:
        shown = "; ".join(f"#{n}: {', '.join(tags)}" for n, tags in bad[:10])
        more = f" (+{len(bad) - 10})" if len(bad) > 10 else ""
        raise AppError(_("The required tag check failed and nothing was generated. Missing: {tags}", tags=shown + more),
                        _("Add the missing tags to the prompt; a dry run shows the full list."), "required")


def summary(m: "Engine", plan: Plan, limit: int = 0) -> models.PlanSummary:
    """The result of a dry run. Random seeds are not shown: a real run draws them again."""
    return models.PlanSummary(
        total=len(plan.items), estimated_seconds=m.speeds.total(plan.items), notes=plan.notes, negatives=plan.negatives,
        chains=plan.chains, needs_approval=bool(limit and len(plan.items) > limit), approval_limit=limit,
        rows=[models.PlanRow(no=n, character=i.character, prompt=i.prompt, final_prompt=i.final,
                                      seed=None if i.drawn else i.seed, label=i.label, dropped=i.removed, missing=i.missing)
                  for n, i in enumerate(plan.items, 1)])


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
