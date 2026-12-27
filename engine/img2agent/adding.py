"""Adding characters (from a LoRA, by hand, from a PNG, as a copy), bulk edits and repairing moved LoRAs."""

from __future__ import annotations

import copy
import re
from typing import TYPE_CHECKING, Any

from img2agent import AppError, library, models, planner, prompts
from img2agent import workflow as wf
from img2agent.characters import BASE_VERSION, Version, clean_name, fold, version_diff
from img2agent.i18n import _, n_
from img2agent.templates import join_base

if TYPE_CHECKING:
    from img2agent.engine import Engine


def _place(m: "Engine", name: str, char_id: str, version_name: str) -> tuple[str, str]:
    """(variant name, character id); char_id may be an id or a name."""
    if not char_id:
        return version_name or BASE_VERSION, ""
    doc = m.characters.find(char_id)[0]
    return version_name or "2", doc["id"]


def lora_version(m: "Engine", name: str, lora: str, *, strength: float | None = None, style: str = "",
                 family: str | None = None, identity: str | None = None) -> Version:
    """The family's template + LoRA (+ style LoRA). The style LoRA's trigger word is not added to the base."""
    loras = m.options().get("loras", [])
    full = planner.resolve_option("LoRA", lora, loras)
    own = family or m.library.family(full)[0]
    template = m.templates.load(own)
    workflow = copy.deepcopy(template.workflow)
    default = planner.STRENGTHS[(own, library.is_style(full))]
    wf.add_lora(workflow, full, default if strength is None else strength)
    if style:
        style_full = planner.resolve_option("style LoRA", style, loras)
        m.library.check_family(own, [style_full], f"'{name}'")
        wf.add_lora(workflow, style_full, planner.STRENGTHS[(own, True)])
    if identity is None:
        identity = library.note_identity(m.library.note(full))
    return Version("", "", name, join_base(template.base_prompt, identity), template.prompt_node,
                   template.prompt_field, workflow, "LoRA")


def add(m: "Engine", req: models.AddCharacter, source: str) -> tuple[dict[str, Any], Version]:
    name = clean_name(req.name)
    if not name:
        raise AppError(_("Enter the character's name."))
    if req.lora:
        version = lora_version(m, name, req.lora, strength=req.lora_strength, style=req.style_lora, family=req.family,
                               identity=req.identity)
    else:
        template = m.templates.load(req.family or library.ANIMA)
        version = Version("", "", name, join_base(template.base_prompt, req.identity or ""), template.prompt_node,
                          template.prompt_field, copy.deepcopy(template.workflow), _("added by hand"))
    if version.family == library.ANIMA and not name.endswith("(Anima)"):
        version.full_name = f"{name} (Anima)"      # keeps it apart from the SDXL character of the same name and its files
    version = planner.changed(m, version, req.settings)
    return _create(m, version, name, req.character_id, req.variant_name, req.prefix, source, not req.dry_run)


def _create(m: "Engine", version: Version, name: str, char_id: str, version_name: str, prefix: str, source: str,
            save: bool = True) -> tuple[dict[str, Any], Version]:
    version.name, char_id = _place(m, name, char_id, version_name)
    if wf.prefix_nodes(version.workflow):
        wf.set_param(version.workflow, "prefix", prefix or wf.default_prefix(version.full_name))
    return m.characters.create(version, source, name, char_id, save)


def inspect(workflow: dict[str, Any]) -> dict[str, Any]:
    """What adding needs from a PNG's workflow."""
    found = wf.detect(workflow)
    if not found.text_nodes:
        raise AppError(_("The workflow has no node with a text field, so no character can be added from this image."))
    chosen = found.prompt_node
    return {"prompt_field": chosen.ref if chosen else "", "prompt": chosen.text if chosen else "",
            "fields": [{"field": t.ref, "label": t.label} for t in found.text_nodes],
            "family": wf.family(workflow), "settings": wf.read_params(workflow)}


def add_from_png(m: "Engine", req: models.AddPng, source: str) -> tuple[dict[str, Any], Version]:
    image = m.inputs.take(req.image)
    workflow = wf.extract_from_png(str(image.path))
    found = wf.detect(workflow)
    if req.prompt_field:
        node, sep, field = req.prompt_field.partition(".")
        if not sep:
            raise AppError(_("The prompt field must look like <node>.<field>, for example 3.text"))
    elif found.prompt_node:
        node, field = found.prompt_node.node_id, found.prompt_node.field
    else:
        raise AppError(_("The positive prompt field could not be found automatically."),
                        _("Pick it yourself: {fields}", fields=" | ".join(t.label for t in found.text_nodes[:8])), "prompt_field")
    text = wf.get_text(workflow, node, field)
    version = Version("", "", clean_name(req.name), text if req.base_prompt is None else req.base_prompt, node, field,
                      workflow, image.original)
    return _create(m, version, clean_name(req.name), req.character_id, req.variant_name, req.prefix, source)


def add_copy(m: "Engine", req: models.AddVariant, source: str) -> tuple[dict[str, Any], Version]:
    """A copy of a variant: a new variant of the same character or a separate character. The copy gets its own prefix."""
    doc, old = m.characters.find(req.source)
    version = planner.changed(m, old, req.changes)
    name = m.characters.free_version_name(doc, req.name or "2")
    if req.separate_character:
        full = clean_name(req.full_name or req.name) or m.characters.free_name(old.full_name)
    else:
        full = clean_name(req.full_name) or m.characters.free_name(f"{doc['name']} {name}")
    version.id, version.full_name, version.source, version.old_prefixes = "", full, old.full_name, []
    return _create(m, version, full, "" if req.separate_character else doc["id"],
                   "" if req.separate_character else name, "", source)


def edit(m: "Engine", version_id: str, req: models.VariantChanges, source: str) -> Version:
    """Saved at once. On an error nothing changes."""
    from img2agent.characters import rename

    ready = planner.resolved(m, m.characters.version(version_id)[1], req)       # uses the network: before the lock
    with m.characters.lock:
        doc, old = m.characters.version(version_id)
        new = planner.apply(old, ready)
        if req.full_name is not None:
            rename(new, m.characters.check_name(req.full_name, old.id))
        if req.name is not None:
            name = clean_name(req.name)
            if not name or fold(name) in {fold(v["name"]) for v in doc["variants"] if v["id"] != old.id}:
                raise AppError(_("The variant name is empty or already used by this character."), code="name_exists")
            new.name = name
        if req.prefix is not None:
            wf.set_param(new.workflow, "prefix", req.prefix.strip() or wf.default_prefix(new.full_name))
        rows = version_diff(old, new)
        if rows:
            fields = sorted(k for k in req.model_fields_set)
            targets = sorted(req.lora_strength)
            m.characters.edit_versions({old.id: new}, "edit",
                                       f"{new.full_name}: " + ", ".join(r["field"] for r in rows), source,
                                       f"s:{old.id}:{','.join(fields)}:{','.join(targets)}")
        return new


# --- Missing or moved model files -----------------------------------------------------------

def problems(version: Version, options: dict[str, list[str]], params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """LoRAs and models ComfyUI does not have. If the same file name exists in exactly one place, that path is the
    suggestion; nothing is fixed on its own."""
    params = version.params if params is None else params
    out = []

    def check(kind: str, current: str, pool: list[str], number: int | None = None) -> None:
        if not pool or current in pool:
            return
        same = [n for n in pool if library.file_name(n) == library.file_name(current)]
        out.append({"kind": kind, "name": current, "no": number, "suggestion": same[0] if len(same) == 1 else "",
                    "candidate_count": len(same)})

    for number, lora in enumerate(params.get("loras", []), 1):
        check("lora", str(lora["name"]), options.get("loras", []), number)
    if "checkpoint" in params:
        check("model", str(params["checkpoint"]), options.get(wf.model_list(version.workflow), []))
    return out


def repair(m: "Engine", version_ids: list[str], source: str) -> dict[str, Any]:
    """Fixes the paths of moved LoRAs and models, only where the file name exists in exactly one place."""
    options = m.options(live=True)
    with m.characters.lock:             # a prompt saved between the read and the write must not be lost
        return _repair(m, version_ids, options, source)


def _repair(m: "Engine", version_ids: list[str], options: dict[str, list[str]], source: str) -> dict[str, Any]:
    edits: dict[str, Version] = {}
    entry, fixed, left = 0, [], []
    pairs = [m.characters.version(i) for i in version_ids] if version_ids else m.characters.versions()
    for _doc, version in pairs:
        changes: dict[str, Any] = {}
        for p in problems(version, options):
            if not p["suggestion"]:
                if p["candidate_count"]:
                    left.append(_("{name}: {file} (several files have this name)", name=version.full_name, file=p["name"]))
                else:
                    left.append(_("{name}: {file} (no file has this name)", name=version.full_name, file=p["name"]))
                continue
            if p["kind"] == "lora":
                changes.setdefault("lora_name", {})[p["no"]] = p["suggestion"]
            else:
                changes["checkpoint"] = p["suggestion"]
            fixed.append(f"{version.full_name}: {p['name']} → {p['suggestion']}")
        if changes:
            wf.apply_changes(version.workflow, changes)
            edits[version.id] = version
    if edits:
        entry = m.characters.edit_versions(edits, "repair", n_(len(edits), "Moved files fixed in {n} variant",
                                                               "Moved files fixed in {n} variants"), source)
    return {"fixed": fixed, "left": left, "history": entry}


# --- Bulk edit --------------------------------------------------------------------------------

def apply_text(text: str, op: models.TextOperation) -> str:
    if op.operation == "change":
        return op.text.strip()
    if op.operation == "add":
        have = {prompts._key(t) for t in prompts.split_top(text)}
        new = [t for t in prompts.split_top(op.text) if prompts._key(t) not in have]
        if not new:
            return text
        return join_base(text.rstrip(), ", ".join(new))
    find = op.find.strip()
    if find not in text:
        return text
    # Collapse the empty commas a removed tag leaves behind.
    replaced = re.sub(r",(\s*,)+", ",", text.replace(find, op.replacement.strip()))
    return re.sub(r"^\s*,\s*", "", replaced)


def _check_bulk(m: "Engine", req: models.BulkRequest) -> dict[str, list[str]]:
    for label, op in ((_("Base prompt"), req.base), (_("Negative prompt"), req.negative)):
        if op and op.operation == "add" and not op.text.strip():
            raise AppError(_("{field}: enter the text to add.", field=label))
        if op and op.operation == "find" and not op.find.strip():
            raise AppError(_("{field}: enter the text to find.", field=label))
    if req.base and req.base.operation == "change":
        raise AppError(_("The base prompt cannot be replaced in bulk: it holds each character's identity."),
                       _("Use add or find and replace."))
    if (req.width is None) != (req.height is None):
        raise AppError(_("Enter both width and height for the size."))
    if req.lora:
        if not req.lora.name.strip() or (req.lora.operation == "change" and not req.lora.new.strip()):
            raise AppError(_("Pick a LoRA for the LoRA change."))
        if req.lora.operation == "strength" and req.lora.strength is None:
            raise AppError(_("Enter the LoRA's new strength."))
    given = [req.model, req.sampler, req.scheduler, req.base, req.negative, req.lora]
    if not any(given) and all(v is None for v in (req.width, req.steps, req.cfg)):
        raise AppError(_("There is nothing to change."), _("Fields left empty stay as they are."))
    options = m.options()
    for attr, pools in (("model", ("checkpoints", "unets")), ("sampler", ("samplers",)), ("scheduler", ("schedulers",))):
        value = getattr(req, attr)
        if value:
            setattr(req, attr, planner.resolve_option(attr, value, [n for p in pools for n in options.get(p, [])]))
    if req.lora:
        loras = options.get("loras", [])
        if req.lora.operation == "add":
            req.lora.name = planner.resolve_option("LoRA", req.lora.name, loras)
        if req.lora.operation == "change":
            req.lora.new = planner.resolve_option("LoRA", req.lora.new, loras)
        for name in (req.lora.name if req.lora.operation == "add" else "", req.lora.new):
            if name:
                m.library.family(name)          # reads the header now; under the lock it comes from the cache
    return options


def _bulk_change(m: "Engine", version: Version, req: models.BulkRequest, options: dict[str, list[str]]) -> Version:
    """The request applied to this variant. Parts that do not apply (missing LoRA, other family's model) are skipped."""
    new = copy.deepcopy(version)
    p = version.params
    changes: dict[str, Any] = {}
    for value, key in ((req.sampler, "sampler"), (req.scheduler, "scheduler"), (req.steps, "steps"), (req.cfg, "cfg"),
                       (req.width, "width"), (req.height, "height")):
        if value not in (None, "") and key in p:
            changes[key] = value
    pool = options.get(wf.model_list(version.workflow), [])
    if req.model and (req.model in pool or not pool):
        changes["checkpoint"] = req.model
    if req.negative and "negative" in p:
        changes["negative"] = apply_text(p["negative"], req.negative)
    if req.base:
        new.base_prompt = apply_text(version.base_prompt, req.base)
    if req.lora:
        names = [l["name"] for l in p.get("loras", [])]
        if req.lora.operation == "add":
            if req.lora.name not in names:
                m.library.check_family(version.family, [req.lora.name], f"'{version.full_name}'")
                strength = req.lora.strength
                if strength is None:
                    strength = planner.STRENGTHS[(version.family, library.is_style(req.lora.name))]
                changes["lora_add"] = [(req.lora.name, strength)]
        else:
            try:
                index = planner.lora_index(version, req.lora.name)
            except AppError:
                index = 0
            if index and req.lora.operation == "strength":
                changes["lora_strength"] = {index: req.lora.strength}
            elif index and req.lora.operation == "remove":
                changes["lora_remove"] = [index]
            elif index:
                m.library.check_family(version.family, [req.lora.new], f"'{version.full_name}'")
                changes["lora_name"] = {index: req.lora.new}
    wf.apply_changes(new.workflow, changes)
    return new


def bulk(m: "Engine", req: models.BulkRequest, source: str) -> models.BulkResult:
    """Dry run: only what would change. For real, everything is tried first; if one fails, nothing is written."""
    options = _check_bulk(m, req)
    with m.characters.lock:
        ids = list(dict.fromkeys(req.variants))
        if not ids:
            raise AppError(_("No character is selected."))
        edits: dict[str, Version] = {}
        rows, errors = [], []
        for version_id in ids:
            version = m.characters.version(version_id)[1]
            try:
                new = _bulk_change(m, version, req, options)
            except AppError as exc:
                errors.append({"name": version.full_name, "error": str(exc)})
                continue
            diff = version_diff(version, new)
            if diff:
                edits[version.id] = new
                rows.append(models.BulkRow(id=version.id, name=version.full_name,
                                                diffs=[models.Diff(**d) for d in diff]))
        result = models.BulkResult(selected=len(ids), changing=rows, same=len(ids) - len(rows) - len(errors), errors=errors)
        if req.dry_run:
            return result
        if errors:
            raise AppError(_("The change does not work for some characters, so nothing was changed: {errors}",
                             errors="; ".join(f"{e['name']} ({e['error']})" for e in errors[:5])))
        if edits:
            what = ", ".join(dict.fromkeys(f.field for r in rows for f in r.diffs))
            result.history = m.characters.edit_versions(edits, "bulk", n_(len(edits), "{n} variant edited: {fields}",
                                                                          "{n} variants edited: {fields}", fields=what), source)
        result.applied = True
        return result
