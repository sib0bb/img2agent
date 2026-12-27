"""Lab grid: columns (variant, variant + change, LoRA file, epoch) × rows (prompt + seed).

Each cell carries a hash of the settings and of the LoRA files it was made with. When shown, it is compared with the
column's CURRENT settings: if they changed it is "old", if the LoRA did not load it is "faulty". A LoRA is compared by
content, not by path: moving a file does not make the cell old, changing it under the same name does. Only missing, old
and faulty cells are generated."""

from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from img2agent import AppError, NotFound, adding, fileio, imaging, library, models, planner, prompts, retention
from img2agent import workflow as wf
from img2agent.characters import Version, lora_label, new_id
from img2agent.i18n import _, n_
from img2agent.locks import OrderedLock
from img2agent.lora_verify import Verdict
from img2agent.outputs import fav_twin, make_ref
from img2agent.planner import Item, Plan

if TYPE_CHECKING:
    from img2agent.engine import Engine

MAX_COLUMNS, MAX_ROWS = 60, 500
SWEEPS = ("lora", "cfg", "steps", "model", "sampler", "scheduler", "resolution")


def _param_labels() -> tuple[tuple[str, str], ...]:
    return (("steps", _("steps")), ("cfg", _("CFG")), ("sampler", _("sampler")), ("scheduler", _("scheduler")),
            ("checkpoint", _("model")), ("clip_skip", _("clip skip")))


def sweep_name(setting: str) -> str:
    return {"lora": _("LoRA strength"), "cfg": _("CFG"), "steps": _("Steps"), "model": _("Model"), "sampler": _("Sampler"),
            "scheduler": _("Scheduler"), "resolution": _("Size")}[setting]


@dataclass
class Column:
    key: str
    label: str
    sub: str = ""
    version: Version | None = None
    error: str = ""
    definition: models.Column | None = None
    reference: bool = False
    strip: str = ""                 # trigger to remove from the row's prompt (one this column does not know)
    extra: dict[str, Any] = field(default_factory=dict)      # epoch, file, strength, training
    hashes: dict[str, str] = field(default_factory=dict)     # LoRA name -> the file's current hash
    _templates: dict[tuple[int, int] | None, dict[str, Any]] = field(default_factory=dict)
    _digests: dict[tuple[int, int] | None, str] = field(default_factory=dict)

    def template(self, size: tuple[int, int] | None) -> dict[str, Any]:
        if size not in self._templates:
            v = self.version
            changes = {"width": size[0], "height": size[1]} if size else None
            self._templates[size] = wf.make_template(v.workflow, v.prompt_node, v.prompt_field, None, changes)
        return self._templates[size]

    def digest(self, size: tuple[int, int] | None) -> str:
        if size not in self._digests:
            self._digests[size] = content_digest(self.template(size), self.hashes)
        return self._digests[size]

    def final(self, prompt: str) -> str:
        if self.strip:
            key = prompts._key(self.strip)
            prompt = ", ".join(t for t in prompts.split_top(prompt) if prompts._key(t) != key)
        return prompts.combine(self.version.base_prompt, prompt).text


@dataclass
class Row:
    key: str
    name: str
    prompt: str
    seed: int
    size: tuple[int, int] | None = None
    frame: str = ""
    dataset: str = ""
    group: str = ""


def content_digest(template: dict[str, Any], hashes: dict[str, str]) -> str:
    """Hash of the settings, with the LoRA file's content instead of its path. A file without a known hash counts by name."""
    flow = {}
    for node_id, node in template.items():
        name = wf.node_inputs(template, node_id).get("lora_name")
        flow[node_id] = {**node, "inputs": {**node["inputs"], "lora_name": hashes.get(name, name)}} if isinstance(name, str) else node
    return wf.template_digest(flow)


def row_key(prompt: str, seed: int, size: Any, scope: str = "") -> str:
    head = f"{scope}|" if scope else ""
    return f"{head}{seed}|{'x'.join(map(str, size)) if size else ''}|{prompt}"


def make_row(raw: models.Row, scope: str = "") -> Row:
    text = " ".join(raw.prompt.split())
    if raw.size is not None and (len(raw.size) != 2 or any(v < 64 or v > 8192 or v % 8 for v in raw.size)):
        raise AppError(_("Invalid size: {size}", size=raw.size), _("Use [width, height] in multiples of 8."))
    size = tuple(raw.size) if raw.size else None
    scope += f"/{raw.frame}" if raw.frame else ""         # two frames with the same caption have different originals
    return Row(row_key(text, raw.seed, size, scope), " ".join(raw.name.split()) or text[:40] or _("Base only"), text,
               raw.seed, size, raw.frame, raw.dataset, raw.set)


def number_text(value: float) -> str:
    return f"{value:g}"


def sweep_columns(sweep: models.Sweep) -> list[models.Column]:
    """Character × value: all values of the first character come first. The heading is the value itself."""
    values: list[tuple[dict[str, Any], str]] = []
    for text in dict.fromkeys(v.strip() for v in sweep.values if v.strip()):
        try:
            if sweep.setting == "lora":
                change, label = {"lora_strength": {sweep.target or "character": float(text)}}, number_text(float(text))
            elif sweep.setting == "cfg":
                change, label = {"cfg": float(text)}, number_text(float(text))
            elif sweep.setting == "steps":
                change, label = {"steps": int(text)}, text
            elif sweep.setting == "resolution":
                width, height = (int(v) for v in text.split("x"))
                change, label = {"width": width, "height": height}, f"{width}×{height}"
            else:
                change, label = {sweep.setting: text}, library.stem(text)
            values.append((change, label))
        except ValueError as exc:
            raise AppError(_("Invalid value for {setting}: {value}", setting=sweep_name(sweep.setting), value=text)) from exc
    return [base.model_copy(update={"overrides": models.Overrides(**{**(base.overrides.model_dump(exclude_defaults=True) if base.overrides else {}), **change}),
                                    "label": label}) for base in (sweep.column, *sweep.extra_columns) for change, label in values]


def _short(change: models.Overrides) -> str:
    return hashlib.sha1(json.dumps(change.model_dump(exclude_defaults=True), sort_keys=True).encode()).hexdigest()[:10]


def change_label(change: models.Overrides) -> str:
    parts = [f"LoRA {number_text(v)}" if k == "character" else _("style {strength}", strength=number_text(v)) if k == "style"
             else f"{library.stem(k)} {number_text(v)}"
             for k, v in change.lora_strength.items()]
    parts += [f"+ {lora_label(l.name, l.strength)}" if l.strength is not None else f"+ {library.stem(l.name)}" for l in change.lora_add]
    parts += [f"− {k}" for k in change.lora_remove] + [library.stem(v) for v in change.lora_change.values()]
    if change.width or change.height:
        parts.append(f"{change.width or '?'}×{change.height or '?'}")
    if change.cfg is not None:
        parts.append(f"CFG {number_text(change.cfg)}")
    if change.steps is not None:
        parts.append(_("Steps {n}", n=change.steps))
    parts += [str(v) for v in (change.sampler, change.scheduler) if v]
    if change.model:
        parts.append(library.stem(change.model))
    if change.base_prompt is not None:
        parts.append(_("base changed"))
    if change.negative is not None:
        parts.append(_("negative changed"))
    if change.clip_skip is not None:
        parts.append(_("Clip skip {n}", n=change.clip_skip))
    return " · ".join(parts)


class Tables:
    def __init__(self, m: "Engine") -> None:
        self.m, self.db = m, m.db
        self.lock = OrderedLock("grid")

    # --- Columns -------------------------------------------------------------------------------

    def column(self, raw: models.Column) -> Column:
        """Turns the column into a variant ready to generate. If that is not possible, the reason is in the column's error."""
        change = raw.overrides if raw.overrides and raw.overrides.model_dump(exclude_defaults=True) else None
        tail = f":{_short(change)}" if change else ""
        if raw.kind == "variant":
            key = f"s:{raw.variant_id}{tail}"
        else:
            strength = "" if raw.strength is None else f"{raw.strength:g}"
            identity = f":{hashlib.sha1(raw.identity.encode()).hexdigest()[:6]}" if raw.identity is not None else ""
            key = f"l:{raw.file}|{strength}{identity}{tail}"
        col = Column(key, raw.label or library.stem(raw.file) or _("Column"), definition=raw)
        try:
            if raw.kind == "variant":
                doc, version = self.m.characters.version(raw.variant_id)
                col.sub = self.m.characters.series().get(doc["id"], "")
                name = version.full_name
            elif raw.file:
                version = adding.lora_version(self.m, library.stem(raw.file), raw.file, strength=raw.strength,
                                              identity=raw.identity)
                name = version.full_name
                loras = version.params["loras"]
                col.extra = {"file": loras[-1]["name"], "strength": loras[-1]["strength"]}
                wf.set_param(version.workflow, "prefix", wf.default_prefix(name))
                col.sub = _("LoRA file, strength {value}", value=number_text(loras[-1]["strength"]))
            else:
                raise AppError(_("No variant or LoRA is chosen for the column."))
            col.version = planner.changed(self.m, version, change)
            col.label = raw.label or (change_label(change) if change else name)
            if change:
                col.sub = name
            self._check_files(col)
        except AppError as exc:
            col.error = str(exc)
        return col

    def _check_files(self, col: Column) -> None:
        """A missing LoRA file should show before generating (if the LoRA folder is known)."""
        if not self.m.lora_dir():
            return
        for lora in col.version.params.get("loras", []):
            if self.m.library.path(str(lora["name"])) is None:
                raise AppError(_("The LoRA file is missing: {name}", name=lora["name"]))

    # --- View -----------------------------------------------------------------------------------

    def _marks(self, table: str) -> dict[str, dict[str, str]]:
        return self.db.meta(f"mark:{table}", {})

    def mark(self, table: str, key: str, change: models.ColumnMark) -> None:
        with self.db.write():
            marks = self._marks(table)
            entry = marks.setdefault(key, {"status": "candidate", "note": ""})
            if change.status is not None:
                entry["status"] = change.status
            if change.note_ is not None:
                entry["note"] = change.note_[:2000]
            self.db.set_meta(f"mark:{table}", marks)
        self.m.events.emit("grid", id=table)

    def _load_hashes(self, col: Column) -> None:
        for lora in col.version.params.get("loras", []):
            try:
                digest = self.m.library.hash_of(lora["name"])
            except (OSError, AppError):
                digest = None
            if digest:
                col.hashes[lora["name"]] = digest

    def _reasons(self, cell: Any, col: Column, row: Row) -> tuple[str, list[str]]:
        """(state, reasons): whether the cell was made with the column's current settings and file."""
        bad = cell["lora_status"] == "problem"
        if col.version is None or (col.error and len(col.hashes) < len(col.version.params.get("loras", []))):
            # The column's file is gone: it cannot be compared, and the column shows why.
            return ("faulty", [cell["lora_message"]]) if bad else ("clean", [])
        reasons: list[str] = []
        final = col.final(row.prompt)
        if cell["digest"] and cell["digest"] != wf.cell_digest(col.digest(row.size), final, row.seed):
            old, new = json.loads(cell["param"] or "{}"), wf.read_params(col.template(row.size))
            reasons += [_("Different {setting}: {value}", setting=label, value=number_text(old[key]) if isinstance(old[key], float) else old[key])
                        for key, label in _param_labels()
                        if key in old and old[key] != new.get(key)]
            if (old.get("width"), old.get("height")) != (new.get("width"), new.get("height")) and "width" in old:
                reasons.append(_("Different size: {size}", size=f"{old['width']}×{old['height']}"))
            reasons += self._lora_reasons(old.get("loras", []), json.loads(cell["lora_hash"] or "{}"), new.get("loras", []), col.hashes)
            if "negative" in old and old["negative"] != new.get("negative"):
                reasons.append(_("Different negative prompt"))
            if "prompt" in old and old["prompt"] != final:
                reasons.append(_("Different prompt"))
            reasons = reasons or [_("Different settings")]
        if bad:
            return "faulty", [cell["lora_message"], *reasons]
        return ("old" if reasons else "clean"), reasons

    @staticmethod
    def _lora_reasons(old: list[Any], old_hashes: dict[str, str], new: list[Any], new_hashes: dict[str, str]) -> list[str]:
        if len(old) == len(new) and all(o["strength"] == n["strength"] for o, n in zip(old, new)):
            changed = [n for o, n in zip(old, new) if old_hashes.get(o["name"], o["name"]) != new_hashes.get(n["name"], n["name"])]
            if all(library.file_name(o["name"]) == library.file_name(n["name"]) for o, n in zip(old, new)):
                return [_("The LoRA file changed: {name}", name=library.stem(n["name"])) for n in changed]
        elif not old and not new:
            return []
        else:
            changed = new or old
        if not changed:
            return []
        return [_("Different LoRA or strength: {loras}", loras=", ".join(lora_label(l["name"], l["strength"]) for l in old) or _("no LoRA"))]

    @staticmethod
    def _differences(cols: list[Column], rows: list[Row]) -> list[str]:
        """Settings other than the LoRA that differ between columns: "same settings" may only be claimed if this is empty."""
        params = [wf.read_params(c.version.workflow) for c in cols if c.version is not None]
        labels = [*_param_labels(), ("negative", _("negative prompt"))]
        out = [label for key, label in labels if len({json.dumps(p.get(key)) for p in params}) > 1]
        if any(r.size is None for r in rows) and len({(p.get("width"), p.get("height")) for p in params}) > 1:
            out.append(_("size"))
        return out

    def _exists(self, cell: Any) -> bool:
        if cell["place"] != "output":
            return True
        base = self.m.output_dir()
        folder = Path(base) / cell["subfolder"] if base else None
        if folder is None or not Path(base).is_dir():
            return True                      # the folder is not known: does not count as deleted
        return (folder / cell["file"]).is_file() or (folder / fav_twin(cell["file"])).is_file()

    def view(self, table: str, name: str, cols: list[Column], rows: list[Row], updated: float = 0) -> models.Grid:
        marks = self._marks(table)
        stored = {(r["column"], r["row"]): r for r in self.db.all("SELECT * FROM cells WHERE grid=?", table)}
        cells, tally = [], {"clean": 0, "old": 0, "faulty": 0}
        unverified, todo = 0, []
        used = {key for key, _ in stored}
        # An eliminated column is not generated or counted; its images stay, and the gaps are filled if it returns.
        out = {c.key for c in cols if marks.get(c.key, {}).get("status") == "eliminated"}
        for col in cols:
            if col.version is not None and col.key in used:       # a column without images does not have its file read
                self._load_hashes(col)
            for row in rows:
                raw = stored.get((col.key, row.key))
                if raw is not None and not self._exists(raw):
                    raw = None
                if raw is not None:
                    state, reasons = self._reasons(raw, col, row)
                    if col.key not in out:
                        tally[state] += 1
                        unverified += state == "clean" and raw["lora_status"] == "unverified"
                    cells.append(models.Cell(
                        column=col.key, row=row.key, image=make_ref(raw["file"], raw["subfolder"], raw["place"]), status=state,
                        reasons=reasons, lora=raw["lora_status"] or "none", lora_message=raw["lora_message"] or "",
                        seed=raw["seed"], digest=raw["digest"] or "", time=raw["time"] or 0))
                    if state == "clean":
                        continue
                if col.version is not None and not col.error and col.key not in out:
                    todo.append(self._item(col, row, 0))
        ready = tally["clean"]
        total = (len(cols) - len(out)) * len(rows)
        return models.Grid(
            id=table, name=name, updated=updated, cells=cells,
            columns=[self._describe(c, marks.get(c.key, {})) for c in cols],
            rows=[models.RowInfo(key=r.key, name=r.name, prompt=r.prompt, seed=r.seed, frame=r.frame, dataset=r.dataset,
                                          set=r.group, width=r.size[0] if r.size else None,
                                          height=r.size[1] if r.size else None) for r in rows],
            counts=models.GridCounts(total=total, ready=ready, missing=total - sum(tally.values()), old=tally["old"],
                                      faulty=tally["faulty"], unverified=unverified, estimated_seconds=self.m.speeds.total(todo)),
            diffs=self._differences(cols, rows), kind="epoch" if table.startswith("e:") else "character",
            jobs=[r["id"] for r in self.db.all("SELECT id FROM jobs WHERE grid=? AND status IN "
                                               "('queued','running','paused') ORDER BY position", table)])

    def _describe(self, col: Column, mark: dict[str, str]) -> models.ColumnInfo:
        p = col.version.params if col.version else {}
        return models.ColumnInfo(
            key=col.key, label=col.label, detail=col.sub, family=col.version.family if col.version else "",
            reference=col.reference, status=mark.get("status", "candidate"), note_=mark.get("note", ""), error=col.error,
            loras=[models.LoraInfo(no=i, name=l["name"], strength=l["strength"], style=library.is_style(l["name"]))
                     for i, l in enumerate(p.get("loras", []), 1)],
            width=p.get("width"), height=p.get("height"),
            definition=col.definition.model_dump(exclude_defaults=True) if col.definition else {}, **col.extra)

    # --- Generating ----------------------------------------------------------------------------------------

    def _item(self, col: Column, row: Row, template: int) -> Item:
        v = col.version
        params = wf.read_params(col.template(row.size))
        return Item(template, row.prompt, col.final(row.prompt), row.seed, v.prompt_node, v.prompt_field, v.id, v.full_name,
                    f"{row.name} / {col.label}", (col.key, row.key), planner.speed_key(params),
                    width=params.get("width"), height=params.get("height"))

    def _pending(self, table: str) -> set[tuple[str, str]]:
        return {tuple(json.loads(r["cell"])) for r in self.db.all(
            "SELECT o.cell FROM job_items o JOIN jobs i ON i.id=o.job_id WHERE i.grid=? AND i.status IN "
            "('queued','running','paused') AND o.status IN ('waiting','running') AND o.cell IS NOT NULL", table)}

    def plan(self, view: models.Grid, cols: list[Column], rows: list[Row], req: models.GenerateGrid,
             kind: str = "grid") -> Plan:
        """Goes column by column: the same LoRA comes in a row, so ComfyUI does not load it again for every image."""
        clean = {(c.column, c.row) for c in view.cells if c.status == "clean"}
        wanted = None if req.cells is None else {(h.column, h.row) for h in req.cells}
        pending = self._pending(view.id)
        eliminated = {c.key for c in view.columns if c.status == "eliminated"} if wanted is None else set()
        plan = Plan(kind=kind, title=view.name, table=view.id)
        broken = []
        for col in cols:
            if col.key in eliminated:
                continue
            if col.error or col.version is None:
                broken.append(f"{col.label}: {col.error}")
                continue
            templates: dict[Any, int] = {}
            for row in rows:
                cell = (col.key, row.key)
                if (wanted is not None and cell not in wanted) or cell in pending or (cell in clean and not req.refresh):
                    continue
                if row.size not in templates:
                    templates[row.size] = plan.add_template(col.template(row.size))
                plan.items.append(self._item(col, row, templates[row.size]))
        if broken:
            plan.notes.append(_("Skipped columns that cannot be generated: {columns}", columns="; ".join(broken)))
        if not plan.items:
            raise AppError(_("There are no images to generate."), "; ".join(broken) or _("All cells are ready or already queued."), "empty")
        if len(plan.items) > planner.MAX_ITEMS:
            raise AppError(_("One job can generate at most {n} images.", n=planner.MAX_ITEMS))
        return plan

    def store_cell(self, job: Any, item: Any, workflow: dict[str, Any], verdict: Verdict, name: str, sub: str, place: str) -> None:
        """Called by the queue. The hash comes from the workflow that was really sent."""
        col, row = json.loads(item["cell"])
        bare = wf.make_template(workflow, item["node"], item["field"])
        params = {k: v for k, v in wf.read_params(workflow).items() if k != "prefix"}
        params["prompt"] = item["final_prompt"]
        self.db.insert("cells", grid=job["grid"], column=col, row=row, file=name, subfolder=sub, place=place, seed=item["seed"],
                       digest=wf.cell_digest(content_digest(bare, verdict.hashes), item["final_prompt"], item["seed"]), param=planner.dumps(params),
                       lora_status=verdict.state, lora_message=verdict.message, lora_hash=planner.dumps(verdict.hashes),
                       job_id=job["id"], time=time.time())

    # --- Saved grids ---------------------------------------------------------------------------------

    def _load(self, table: str) -> tuple[Any, models.SaveGrid]:
        row = self.db.one("SELECT * FROM grids WHERE id=?", table)
        if row is None:
            raise NotFound(_("Grid not found."))
        return row, models.SaveGrid.model_validate_json(row["definition"])

    def list(self) -> list[dict[str, Any]]:
        return [{"id": r["id"], "name": r["name"], "kind": r["kind"], "updated": r["updated"], "cell": r["n"]} for r in self.db.all(
            "SELECT t.*, (SELECT COUNT(*) FROM cells h WHERE h.grid=t.id) n FROM grids t ORDER BY updated DESC")]

    def save(self, table: str, req: models.SaveGrid, source: str = "user") -> str:
        """Writes the definition (table is empty for a new grid). A user who changes an agent's grid takes it over. The cells
        of a removed column or row are kept as long as the test exists, so their images are back if it is added again."""
        columns = sweep_columns(req.sweep) if req.sweep else req.columns
        if len(columns) > MAX_COLUMNS or len(req.rows) + len(req.test_prompts) > MAX_ROWS:
            raise AppError(_("A grid can have at most {columns} columns and {rows} rows.", columns=MAX_COLUMNS, rows=MAX_ROWS))
        for row in req.rows:
            make_row(row)
        now = time.time()
        if table:
            with self.lock, self.db.write():
                old = self._load(table)[0]
                self.db.update("grids", {"id": table}, name=req.name or old["name"], definition=req.model_dump_json(exclude_defaults=True),
                               updated=now, source=source)
        else:
            table = f"t:{new_id()}"
            self.db.insert("grids", id=table, source=source, kind=req.kind,
                           name=req.name or (_("Character grid") if req.kind == "character" else _("Setting sweep")),
                           definition=req.model_dump_json(exclude_defaults=True), created=now, updated=now)
        self.m.events.emit("grid", id=table)
        return table

    def parts(self, table: str) -> tuple[str, list[Column], list[Row], float]:
        """(name, columns, rows, updated): a saved grid or an epoch project."""
        if table.startswith("e:"):
            return self.m.epochs.parts(table[2:])
        row, spec = self._load(table)
        cols, rows = self.resolve(spec)
        return row["name"], cols, rows, row["updated"]

    def resolve(self, spec: models.SaveGrid) -> tuple[list[Column], list[Row]]:
        cols = [self.column(c) for c in (sweep_columns(spec.sweep) if spec.sweep else spec.columns)]
        if spec.sweep:
            for col in cols:                # the setting's name for one character, the character's name for several
                if not spec.sweep.extra_columns or not col.sub:
                    col.sub = sweep_name(spec.sweep.setting)
        wanted = set(spec.test_prompts)
        raw = [models.Row(name=p.name, prompt=p.prompt, seed=p.seed, size=p.size) for p in self.m.test_prompts.load() if p.id in wanted]
        rows = [make_row(r) for r in (*raw, *(r for r in spec.rows if r.prompt.strip()))]
        if spec.sweep and spec.sweep.setting == "resolution":       # the prompt's own size must not override the swept one
            rows = [make_row(models.Row(name=r.name, prompt=r.prompt, seed=r.seed)) for r in rows]
        return list({c.key: c for c in cols}.values()), list({r.key: r for r in rows}.values())

    def open(self, table: str) -> models.Grid:
        name, cols, rows, updated = self.parts(table)
        view = self.view(table, name, cols, rows, updated)
        if not table.startswith("e:"):
            row, view.definition = self._load(table)
            view.kind = row["kind"]
        return view

    def build(self, table: str, req: models.GenerateGrid) -> Plan:
        name, cols, rows, updated = self.parts(table)
        return self.plan(self.view(table, name, cols, rows, updated), cols, rows, req, "epoch" if table.startswith("e:") else "grid")

    def produce(self, table: str, req: models.GenerateGrid) -> Plan:
        plan = self.build(table, req)
        if not req.dry_run:
            retention.started(self.m, table)
        return plan

    def requested(self, req: models.TestRequest) -> models.SaveGrid:
        """An agent's test request -> grid definition."""
        versions = [self.m.characters.find(q)[1] for q in req.characters]
        loras = self.m.options().get("loras", [])
        columns = [models.Column(variant_id=v.id) for v in versions]
        columns += [models.Column(kind="lora", file=planner.resolve_option("LoRA", x.name, loras), strength=x.strength) for x in req.loras]
        if not columns:
            raise AppError("There are no columns.", "Give at least one character or LoRA.")
        families = {v.family for v in versions} | {self.m.library.family(c.file)[0] for c in columns if c.file}
        if req.extra_loras:
            extra = [c.model_copy(update={"overrides": models.Overrides(lora_add=[x])}) for c in columns for x in req.extra_loras]
            columns = (columns if req.bare else []) + extra
        sweep = None
        if req.sweep:
            head, _, values = req.sweep.partition("=")
            setting, _, target = head.strip().partition(":")
            if setting not in SWEEPS or not values.strip():
                raise AppError(f"The sweep was not understood: {req.sweep}", "Format: cfg=1,1.5,2 · settings: " + ", ".join(SWEEPS))
            sweep = models.Sweep(column=columns[0], extra_columns=columns[1:], setting=setting, target=target.strip(), values=values.split(","))
        if req.saved and req.prompts:
            raise AppError("Your own prompts and the saved test prompts cannot be in the same grid.")
        rows = []
        for n, text in enumerate(req.prompts):
            for line in prompts.single_prompt(text):
                rows.append(models.Row(prompt=line.text, seed=1000 + n if line.seed is None else line.seed, size=req.size))
        saved = [p.id for p in self.m.test_prompts.load() if p.family in families] if req.saved else []
        if not rows and not saved:
            raise AppError("There are no rows.", "Give a prompt or choose the user's saved test prompts.")
        return models.SaveGrid(name=req.name, kind="setting" if sweep else "character", columns=[] if sweep else columns, sweep=sweep,
                                    rows=rows, test_prompts=saved)

    def dry(self, spec: models.SaveGrid) -> Plan:
        """The plan without saving."""
        cols, rows = self.resolve(spec)
        return self.plan(self.view("t:dry_run", spec.name, cols, rows), cols, rows, models.GenerateGrid(dry_run=True))

    def private(self, table: str) -> bool:
        """A grid whose rows are the user's saved test prompts is not shown to the agent."""
        row = self.db.one("SELECT definition FROM grids WHERE id=?", table)
        return row is None or bool(models.SaveGrid.model_validate_json(row["definition"]).test_prompts)

    # --- Applying a column to a character ---------------------------------------------------------------------------

    def apply(self, table: str, req: models.ApplyColumn, source: str) -> dict[str, Any]:
        """The chosen column overwrites its variant or becomes a new variant or a new character."""
        col = next((c for c in self.parts(table)[1] if c.key == req.key), None)
        if col is None or col.version is None:
            raise AppError(_("The column was not found or cannot be used."), col.error if col else "")
        raw = col.definition
        if raw is not None and raw.kind == "variant":
            change = raw.overrides or models.Overrides()
            if req.new:
                doc, version = adding.add_copy(self.m, models.AddVariant(
                    source=raw.variant_id, name=req.name, changes=change, separate_character=req.separate_character), source)
                return {"character_id": doc["id"], "variant_id": version.id}
            version = adding.edit(self.m, raw.variant_id, models.VariantChanges(**change.model_dump(exclude_defaults=True)), source)
            if change.lora_add:
                self._settle(table, col)
            return {"character_id": self.m.characters.version(version.id)[0]["id"], "variant_id": version.id}
        version = copy.deepcopy(col.version)
        number = next((i for i, l in enumerate(version.params["loras"], 1) if l["name"] == col.extra.get("file")), 0)
        if number:
            better = self.m.epochs.published_copy(col.extra["file"], self.m.epochs.load(table[2:]).get("release_lora", "")) if table.startswith("e:") else None
            wf.apply_changes(version.workflow, {"lora_name": {number: better} if better else {},
                                                "lora_strength": {number: req.strength} if req.strength is not None else {}})
        name = " ".join(req.name.split()) or col.label
        version.id, version.source, version.old_prefixes = "", col.label, []
        version.full_name = f"{name} (Anima)" if version.family == "anima" and not name.endswith("(Anima)") else name
        wf.set_param(version.workflow, "prefix", wf.default_prefix(version.full_name))
        doc, version = self.m.characters.create(version, source, name)
        if table.startswith("e:"):
            self.m.epochs.set_character(table[2:], doc["id"])
        return {"character_id": doc["id"], "variant_id": version.id}

    def _settle(self, table: str, col: Column) -> None:
        """The added LoRA is now part of the variant: the column goes back to the plain variant and keeps its images and mark."""
        with self.lock:
            self._settle_locked(table, col)

    def _settle_locked(self, table: str, col: Column) -> None:
        _, spec = self._load(table)
        if spec.sweep:
            return
        bare = models.Column(variant_id=col.definition.variant_id)
        key = self.column(bare).key
        spec.columns = [bare if self.column(c).key == col.key else c for c in spec.columns if self.column(c).key != key]
        with self.db.write():
            self.db.run("DELETE FROM cells WHERE grid=? AND column=?", table, key)
            self.db.run("UPDATE cells SET column=? WHERE grid=? AND column=?", key, table, col.key)
            marks = self._marks(table)
            if col.key in marks:
                marks[key] = marks.pop(col.key)
                self.db.set_meta(f"mark:{table}", marks)
            self.save(table, spec)

    # --- Saving as one image ------------------------------------------------------------------------------

    def export(self, table: str, req: models.GridImage) -> Path:
        name, cols, rows, _updated = self.parts(table)
        cols = [c for c in cols if req.columns is None or c.key in req.columns]
        rows = [r for r in rows if req.rows is None or r.key in req.rows]
        stored = {(r["column"], r["row"]): r for r in self.db.all("SELECT * FROM cells WHERE grid=?", table)}
        original = req.original and any(r.frame for r in rows)
        labels = ([_("Original")] if original else []) + [c.label for c in cols]
        cells: dict[tuple[int, int], Path | None] = {}
        made = 0
        for i, row in enumerate(rows):
            if original and row.frame:
                try:
                    cells[(i, 0)] = self.m.epochs.frame_path(row.dataset, row.frame)
                except AppError:
                    pass
            for j, col in enumerate(cols, int(original)):
                raw = stored.get((col.key, row.key))
                if raw is not None:
                    try:
                        cells[(i, j)] = self.m.outputs.locate(make_ref(raw["file"], raw["subfolder"], raw["place"]))
                        made += 1
                    except AppError:
                        pass
        if not made:
            raise AppError(_("There are no images to save."), _("Generate the grid first."))
        names, notes = [r.name for r in rows], [f"seed {r.seed}" for r in rows]
        when = datetime.now()
        corner = _("prompt ↓ · column →")
        if req.convert:
            cells = {(c, r): v for (r, c), v in cells.items()}
            corner = _("column ↓ · prompt →")
        sheet = imaging.table_image(
            title=name, stamp=f"{when:%Y-%m-%d %H:%M}",
            subtitle=n_(made, "{rows} × {columns}, {n} image", "{rows} × {columns}, {n} images",
                        rows=n_(len(rows), "{n} prompt", "{n} prompts"), columns=n_(len(cols), "{n} column", "{n} columns")),
            corner=corner, row_labels=labels if req.convert else names, column_labels=names if req.convert else labels,
            row_notes=None if req.convert else notes, column_notes=notes if req.convert else None, cells=cells,
            legend=[(_("Prompts"), [(r.name, f"seed {r.seed} · {r.prompt}") for r in rows]),
                    (_("LoRAs"), [(c.label, ", ".join(lora_label(l["name"], l["strength"]) for l in c.version.params.get("loras", []))
                                   or _("(no LoRA)")) for c in cols if c.version])])
        folder = Path(self.m.settings.current.grid_folder or fileio.desktop_dir())
        folder.mkdir(parents=True, exist_ok=True)
        stem = wf.default_prefix(f"{name} {when:%Y-%m-%d %H.%M}")[:120].rstrip(" .")
        target = fileio.free_path(folder / f"{stem}.jpg")
        sheet.save(target, "JPEG", quality=90, subsampling=0, optimize=True)
        return target
