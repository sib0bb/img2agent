"""Epoch test: compare the epochs of your own trained LoRA and pick the one to release.

Training = the .safetensors files in the training folder that come from the same run (grouped by ss_output_name in the
header). The epoch key is "<training>|<epoch>", not a path: cells, notes, marks and the winner stay in place when the
folder moves or is renamed. The cell keeps a hash of the file's content; if that changes, the cell becomes "old".
Project = per training, the remembered setup, marks, notes, blind comparisons and winner. Its cells are in the shared
grid model (grid id "e:<project>"). The training and dataset folders are read only.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator

from PIL import Image

from img2agent import AppError, NotFound, fileio, library, models, prompts, retention
from img2agent import workflow as wf
from img2agent.characters import Version, fold, new_id
from img2agent.grid import Column, Row, make_row
from img2agent.i18n import _, n_
from img2agent.locks import OrderedLock
from img2agent.templates import join_base

if TYPE_CHECKING:
    from img2agent.engine import Engine

IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")
#: Draft = the template itself; quality only exists for Anima (the SDXL template is already at full quality).
QUALITY = {"steps": 30, "cfg": 1.5, "sampler": "er_sde", "scheduler": "simple"}
SETS = ("fidelity", "flexibility", "overfit")
#: Tags that can appear in every frame and do not count as a trigger.
GENERIC = {"1girl", "1boy", "2girls", "solo", "safe", "sensitive", "questionable", "explicit", "nsfw", "anime screenshot",
           "anime screencap", "anime coloring", "official art", "simple background", "masterpiece", "best quality",
           "looking at viewer"}
SEEDS = 8           # the first 4 are for the test, the last 4 for the final round
SEEN = "epoch_seen"       # old epochs should not show as "new" again after the test is cleared
_EPOCH_NAME = re.compile(r"^(.*?)[-_](\d{1,6})$")
#: The fields that make up "the same setup" (everything except the choice of epochs).
SETUP = ("base", "strengths", "fidelity", "flexibility", "overfit", "dataset", "frames", "test_prompts", "prompts",
         "seeds", "seed_count", "quality", "size", "references", "extras")


def number(value: Any) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def project_id(name: str) -> str:
    return re.sub(r"[\W_]+", "-", fold(name)).strip("-")[:60] or "training"


def tag_counts(meta: dict[str, Any]) -> dict[str, int]:
    try:
        raw = json.loads(meta.get("ss_tag_frequency") or "{}")
    except ValueError:
        return {}
    counts: dict[str, int] = {}
    for folder in raw.values() if isinstance(raw, dict) else []:
        for tag, n in (folder.items() if isinstance(folder, dict) else []):
            key = " ".join(str(tag).strip().lower().split())
            counts[key] = counts.get(key, 0) + (number(n) or 0)
    return counts


def image_count(meta: dict[str, Any]) -> int | None:
    """The real number of images in the dataset (without repeats)."""
    try:
        dirs = json.loads(meta.get("ss_dataset_dirs") or "{}")
        return sum(number(d.get("img_count")) or 0 for d in dirs.values() if isinstance(d, dict)) or None
    except (ValueError, AttributeError):
        return None


def find_trigger(meta: dict[str, Any]) -> str:
    """The tag that is in every frame and is not generic; one with a digit (p0w3r) comes first."""
    counts = tag_counts(meta)
    if not counts:
        return ""
    total = image_count(meta) or max(counts.values())
    common = [t for t, n in counts.items() if n >= total * 0.95 and t not in GENERIC]
    common.sort(key=lambda t: (not any(ch.isdigit() for ch in t), -counts[t], t))
    return common[0] if common else ""


def epoch_of(meta: dict[str, Any], stem: str) -> tuple[str, int | None]:
    match = _EPOCH_NAME.match(stem)
    name = str(meta.get("ss_output_name") or "").strip() or (match.group(1) if match else stem)
    epoch = number(meta.get("ss_epoch"))
    if epoch is None and match and match.group(1) == name:
        epoch = int(match.group(2))
    return name, epoch if epoch is not None else number(meta.get("ss_num_epochs"))


def epoch_key(training: str, epoch: int | None, stem: str) -> str:
    return f"{training}|{stem if epoch is None else epoch}"


def split_key(column: str) -> tuple[str, float]:
    """"e:girl-film|10|0.8" -> (epoch key, strength)."""
    key, _sep, strength = column.removeprefix("e:").rpartition("|")
    return key, float(strength or 1)


def key_epoch(key: str) -> int | None:
    return number(key.rpartition("|")[2].partition("~")[0])


def resolution(meta: dict[str, Any]) -> str:
    """Training resolution. When training with a dataset config file, kohya does not write ss_resolution; the value is per
    dataset in ss_datasets. modelspec.resolution is the last resort."""
    try:
        sets = json.loads(meta.get("ss_datasets") or "[]")
    except (ValueError, TypeError):
        sets = []
    sources = [meta.get("ss_resolution"), *(d.get("resolution") for d in sets if isinstance(d, dict)), meta.get("modelspec.resolution")]
    found = []
    for value in sources:
        sizes = re.findall(r"\d+", str(value or ""))[:2]
        if sizes:
            found.append("x".join(sizes if len(sizes) == 2 else sizes * 2))
    own = found[:-1] if len(found) > 1 and sources[-1] else found
    return ", ".join(dict.fromkeys(own))


def training_info(meta: dict[str, Any]) -> models.TrainingInfo:
    tags = sorted(tag_counts(meta).items(), key=lambda kv: (-kv[1], kv[0]))
    text = lambda key: str(meta[key]) if meta.get(key) not in (None, "None", "") else None      # noqa: E731
    try:
        finished = float(meta.get("ss_training_finished_at") or 0) or None
    except ValueError:
        finished = None
    return models.TrainingInfo(
        dim=number(meta.get("ss_network_dim")), alpha=text("ss_network_alpha"), lr=text("ss_unet_lr") or text("ss_learning_rate"),
        optimizer=(text("ss_optimizer") or "").split("(")[0].rsplit(".", 1)[-1], image=image_count(meta) or number(meta.get("ss_num_train_images")),
        total_epoch=number(meta.get("ss_num_epochs")), steps=number(meta.get("ss_max_train_steps")),
        resolution=resolution(meta), model=text("ss_sd_model_name") or "", finished=finished, labels=tags[:30])


def row_size(width: int, height: int) -> list[int]:
    """About 1 MP in the frame's ratio, sides in multiples of 64: the bucket size kohya trains with."""
    ratio = width / height if width > 0 and height > 0 else 1.0
    w = max(512, min(1536, round((1024 * 1024 * ratio) ** 0.5 / 64) * 64))
    return [w, max(512, min(1536, round(1024 * 1024 / w / 64) * 64))]


def siblings(a: str, b: str) -> bool:
    """Whether they are versions of the same character: the names differ only in the last part (femme_A ~ femme_B)."""
    ta, tb = (re.split(r"[-_ ]+", fold(x).strip()) for x in (a, b))
    return ta != tb and ((len(ta) > 1 and ta[:-1] == tb[:-1]) or ta == tb[:-1] or tb == ta[:-1])


def short_names(names: list[str]) -> list[str]:
    """Drops the shared first words: "femme A", "femme B" -> "A", "B"."""
    words = [n.split() for n in names]
    common = 0
    while len(words) > 1 and all(len(w) > common + 1 for w in words) and len({w[common] for w in words}) == 1:
        common += 1
    return [" ".join(w[common:]) or n for w, n in zip(words, names)]


class Epochs:
    def __init__(self, m: "Engine") -> None:
        self.m, self.db = m, m.db
        self.lock = OrderedLock("epoch")
        self._frames: dict[Path, tuple[Any, models.DatasetFrame]] = {}

    # --- Trainings -----------------------------------------------------------------------------------

    def folder(self) -> Path | None:
        base, name = self.m.lora_dir(), self.m.settings.current.training_folder.strip("\\/ ")
        return Path(base) / name if base and name else None

    def scan(self) -> dict[str, dict[str, Any]]:
        """Trainings in the folder: id -> {name, training, family, trigger, info, epochs}; newest training first."""
        folder = self.folder()
        if folder is None or not folder.is_dir():
            return {}
        root = Path(self.m.lora_dir())
        groups: dict[str, dict[str, Any]] = {}
        for path in sorted(folder.rglob("*.safetensors")):
            try:
                info, stat = self.m.library.info(path), path.stat()
            except OSError:
                continue
            meta = info["meta"]
            name, epoch = epoch_of(meta, path.stem)
            group = groups.setdefault(project_id(name), {"training": name, "name": " ".join(name.replace("_", " ").split()),
                                                         "epochs": [], "_last": -1})
            group["epochs"].append(models.EpochFile(
                key=epoch_key(project_id(name), epoch, path.stem), file=str(path.relative_to(root)).replace("/", "\\"), epoch=epoch, step=number(meta.get("ss_steps")),
                size_mb=round(stat.st_size / 2**20, 1), time=stat.st_mtime))
            if (epoch or 0) >= group["_last"]:
                group.update(_last=epoch or 0, family=info["family"] or library.ANIMA, trigger=find_trigger(meta), info=training_info(meta))
        for pid, group in groups.items():
            group["epochs"].sort(key=lambda e: (e.epoch is None, e.epoch or 0, e.file))
            if len({e.key for e in group["epochs"]}) < len(group["epochs"]):
                group["epochs"] = self._separate(pid, group["epochs"])
        return dict(sorted(groups.items(), key=lambda kv: -max(e.time for e in kv[1]["epochs"])))

    def _separate(self, pid: str, files: list[models.EpochFile]) -> list[models.EpochFile]:
        """Several files of one epoch: identical content counts once, different content is a separate epoch. The plain
        key stays with the content that was tested before."""
        known = (self._projects().get(pid) or {}).get("files", {})
        groups: dict[str, dict[str, models.EpochFile]] = {}
        for e in files:
            try:
                digest = self.m.library.hash_of(e.file) or e.file
            except (OSError, AppError):
                digest = e.file
            groups.setdefault(e.key, {}).setdefault(digest, e)
        out = []
        for key, found in groups.items():
            first = (known.get(key) or {}).get("sha256")
            plain = first if first in found else next(iter(found))
            for digest, e in found.items():
                e.key = key if digest == plain else f"{key}~{digest[:8]}"
                out.append(e)
        return out

    def _projects(self) -> dict[str, dict[str, Any]]:
        return {r["id"]: json.loads(r["data"]) for r in self.db.all("SELECT * FROM epoch_projects ORDER BY updated DESC")}

    def trainings(self) -> models.Trainings:
        found, projects = self.scan(), self._projects()
        seen = set(self.db.meta(SEEN, []))
        out = []
        for pid, group in found.items():
            for e in group["epochs"]:
                e.new = e.key not in seen
            out.append(models.Training(id=pid, name=group["name"], family=group["family"], trigger=group["trigger"], info=group["info"],
                                       epochs=group["epochs"], new=sum(e.new for e in group["epochs"]),
                                       project_exists=pid in projects, winner=projects.get(pid, {}).get("winner", "")))
        for pid, p in projects.items():
            if pid not in found:
                out.append(models.Training(id=pid, name=p["name"], family=p["family"], trigger=p.get("trigger", ""), epochs=[],
                                           info=models.TrainingInfo(**p.get("info", {})), project_exists=True, in_folder=False,
                                           winner=p.get("winner", "")))
        folder = self.folder()
        return models.Trainings(folder=str(folder or ""), folder_exists=bool(folder and folder.is_dir()), trainings=out)

    # --- Dataset (read only) ---------------------------------------------------------------------------

    def dataset_root(self) -> Path | None:
        base = self.m.settings.current.dataset_folder
        return Path(base) if base and Path(base).is_dir() else None

    def _dataset(self, rel: str) -> Path | None:
        root = self.dataset_root()
        if not rel or root is None:
            return None
        target = (root / rel).resolve()
        if root.resolve() not in (target, *target.parents):
            raise AppError(_("The dataset folder must be inside the dataset root chosen in Settings."))
        return target if target.is_dir() else None

    @staticmethod
    def _pairs(folder: Path) -> list[Path]:
        try:
            return sorted((p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES and p.with_suffix(".txt").is_file()),
                          key=lambda p: prompts.natural_key(p.name))
        except OSError:
            return []

    def datasets(self) -> list[dict[str, Any]]:
        root = self.dataset_root()
        if root is None:
            return []
        out = []
        # Asking the disk per file takes seconds with thousands of frames; each folder is listed once.
        for folder, _dirs, names in os.walk(root):
            captions = {Path(n).stem.lower() for n in names if n.lower().endswith(".txt")}
            count = sum(Path(n).suffix.lower() in IMAGE_TYPES and Path(n).stem.lower() in captions for n in names)
            if count:
                out.append({"path": "" if Path(folder) == root else Path(folder).relative_to(root).as_posix(), "count": count})
        return sorted(out, key=lambda d: d["path"])

    def find_dataset(self, training: str) -> str:
        """The folder with captions whose path matches the training's name (an inner folder like "training_<name>" matches
        too). The innermost match wins, then one with "final" in its name, then the one with the most images."""
        def norm(text: str) -> str:
            return " ".join(w for w in fold(re.sub(r"[_\-]+", " ", text)).split() if w not in ("done", "finished", "training"))

        wanted, options = norm(training), []
        for d in self.datasets():
            parts = d["path"].split("/")
            depth = max((n for n, part in enumerate(parts, 1) if norm(part) == wanted), default=0)
            if depth:
                options.append((-depth, "final" not in fold(parts[-1]), -d["count"], d["path"]))
        return min(options)[-1] if options else ""

    def frames(self, rel: str) -> list[models.DatasetFrame]:
        folder = self._dataset(rel)
        out = []
        for path in self._pairs(folder) if folder else []:
            try:
                stamp = tuple((s.st_mtime_ns, s.st_size) for s in (path.stat(), path.with_suffix(".txt").stat()))
                if self._frames.get(path, (None,))[0] != stamp:       # do not open hundreds of images at every setting change
                    with Image.open(path) as image:
                        size = image.size
                    caption = " ".join(fileio.read_text_file(path.with_suffix(".txt")).split())
                    self._frames[path] = (stamp, models.DatasetFrame(name=path.name, caption=caption, size=row_size(*size), source=list(size)))
                out.append(self._frames[path][1])
            except Exception:  # noqa: BLE001 - a corrupt frame is skipped
                continue
        return out

    def frame_path(self, rel: str, name: str) -> Path:
        folder = self._dataset(rel)
        path = folder / name if folder and Path(name).name == name else None
        if path is None or path.suffix.lower() not in IMAGE_TYPES or not path.is_file():
            raise NotFound(_("Dataset frame not found: {name}", name=name))
        return path

    # --- Project ----------------------------------------------------------------------------------------------

    def _new(self, pid: str, group: dict[str, Any]) -> dict[str, Any]:
        rng = random.Random()
        base = self.m.templates.load(group["family"]).base_prompt
        tests = [p.id for p in self.m.test_prompts.load() if p.family == group["family"]]
        dataset = self.find_dataset(group["training"])
        return {"id": pid, "name": group["name"], "training": group["training"], "family": group["family"], "trigger": group["trigger"],
                "base": join_base(base, ", ".join(t for t in (group["trigger"], "solo") if t)),
                "epochs": [e.key for e in group["epochs"][-4:]], "strengths": [1.0], "fidelity": True, "flexibility": True,
                "overfit": True, "dataset": dataset, "frames": [], "test_prompts": tests[:4], "prompts": [],
                "seeds": [rng.randint(0, prompts.MAX_SEED) for _ in range(SEEDS)], "seed_count": 1, "quality": "draft",
                "size": [832, 1216], "references": [], "extras": [], "lock": False, "final": False, "final_seed": 2, "step": 1,
                "files": {}, "last_setup": None, "winner": "", "winner_strength": None, "release": "", "character": ""}

    def load(self, pid: str) -> dict[str, Any]:
        raw = self.db.value("SELECT data FROM epoch_projects WHERE id=?", pid)
        if raw is not None:
            return json.loads(raw)
        group = self.scan().get(pid)
        if group is None:
            raise NotFound(_("This training was not found."), _("The epoch files may have been moved or deleted."))
        project = self._new(pid, group)
        with self.lock:
            raw = self.db.value("SELECT data FROM epoch_projects WHERE id=?", pid)
            if raw is not None:             # another request created it at the same moment
                return json.loads(raw)
            self._store(project)
        return project

    @contextmanager
    def editing(self, pid: str) -> Iterator[dict[str, Any]]:
        """The only way to change a project: it is written when the block ends, and not at all after an error."""
        with self.lock:
            p = self.load(pid)
            yield p
            self._store(p)

    def _store(self, project: dict[str, Any]) -> None:
        now = time.time()
        old = self.db.one("SELECT created, started FROM epoch_projects WHERE id=?", project["id"])
        self.db.insert("epoch_projects", id=project["id"], name=project["name"], data=json.dumps(project, ensure_ascii=False),
                       created=old["created"] if old else now, updated=now, started=old["started"] if old else None)
        self.m.events.emit("epoch", id=project["id"])

    def update(self, pid: str, req: models.EpochSetup) -> None:
        """Only the fields that were sent; if one is invalid, none is written."""
        given = {k: v for k, v in req.model_dump().items() if k in req.model_fields_set and v is not None and k != "new_seed"}
        with self.editing(pid) as p:
            if "strengths" in given:
                given["strengths"] = sorted({round(float(v), 3) for v in given["strengths"]})
                if not given["strengths"] or not all(0 < v <= 2 for v in given["strengths"]) or len(given["strengths"]) > 6:
                    raise AppError(_("The LoRA strength must be between 0 and 2 (at most 6 values)."), _("Example: 0.8, 0.9, 1"))
            if "size" in given:
                make_row(models.Row(size=given["size"]))
            if given.get("dataset") and self._dataset(given["dataset"]) is None:
                raise AppError(_("Dataset folder not found: {path}", path=given["dataset"]))
            if "dataset" in given and given["dataset"] != p["dataset"]:
                given.setdefault("frames", [])
            for ref in given.get("references", []):
                self._reference({**p, **given}, models.Reference(**ref))
            found = self.scan() if "extras" in given else {}
            for extra in given.get("extras", []):
                other = found.get(extra["id"])
                if other is None or extra["id"] == pid:
                    raise AppError(_("The second training was not found in the folder."))
                if other["family"] != p["family"]:
                    raise AppError(_("{name} was trained for another model family, so it cannot be compared in the same grid.", name=other["name"]))
                extra["epochs"] = extra["epochs"] or [e.key for e in other["epochs"][-3:]]
                if extra["base"] is None:
                    extra["base"] = self._extra_base(given.get("base", p["base"]), p["trigger"], other["trigger"])
            if "trigger" in given:
                given["trigger"] = " ".join(given["trigger"].split())
                given.setdefault("base", self._extra_base(p["base"], p["trigger"], given["trigger"]))
            p.update(given)
            if req.new_seed:
                p["seeds"] = [random.randint(0, prompts.MAX_SEED) for _ in range(SEEDS)]
        if "lock" in given:
            self.m.queue.set_hold(f"e:{pid}", given["lock"])

    @staticmethod
    def _extra_base(base: str, main: str, trigger: str) -> str:
        """The base with the main trigger replaced by the given one."""
        if not trigger or trigger == main:
            return base
        tags = prompts.split_top(base)
        if main and any(prompts._key(t) == prompts._key(main) for t in tags):
            return ", ".join(trigger if prompts._key(t) == prompts._key(main) else t for t in tags)
        return join_base(base, trigger)

    def seen(self, pid: str) -> None:
        """The epochs in the folder were seen: the "new" mark goes away."""
        p, found = self.load(pid), self.scan()
        with self.db.write():
            old = set(self.db.meta(SEEN, []))
            keys = {e.key for key in (pid, *(x["id"] for x in p["extras"])) for e in found.get(key, {}).get("epochs", [])}
            if keys - old:
                self.db.set_meta(SEEN, sorted(old | keys))
        if keys - old:
            self.m.events.emit("epoch", id=pid)

    # --- Columns and rows ------------------------------------------------------------------------------------

    def _preset(self, version: Version, p: dict[str, Any]) -> Version:
        if p["quality"] == "quality" and p["family"] == library.ANIMA:
            wf.apply_changes(version.workflow, dict(QUALITY))
        return version

    @staticmethod
    def _files(found: dict[str, dict[str, Any]]) -> dict[str, models.EpochFile]:
        return {e.key: e for group in found.values() for e in group["epochs"]}

    def _trained(self, p: dict[str, Any], file: str, strength: float, name: str, base: str) -> Version:
        """The test's template + this LoRA."""
        template = self.m.templates.load(p["family"])
        wf.add_lora(template.workflow, file, strength)
        wf.set_param(template.workflow, "prefix", wf.default_prefix(name))
        return self._preset(Version("", "", name, base, template.prompt_node, template.prompt_field, template.workflow), p)

    def _epoch_column(self, p: dict[str, Any], key: str, strength: float, name: str, base: str, files: dict[str, models.EpochFile],
                      training: str, tag: str = "", many: bool = False) -> Column:
        file, epoch = files.get(key), key_epoch(key)
        tail = key.rpartition("|")[2]
        label = tail
        if epoch is not None:
            label = _("Epoch {n}", n=epoch) + (f" ({tail.partition('~')[2]})" if "~" in tail else "")
        path = file.file if file else (p["files"].get(key) or {}).get("file", "")
        col = Column(f"e:{key}|{strength:g}", f"{tag} {label}".strip(), _("strength {value}", value=f"{strength:g}") if many else name,
                     definition=models.Column(kind="epoch", file=path, strength=strength),
                     extra={"epoch": epoch, "file": path, "strength": strength, "training": training})
        if file is None:
            col.error = _("The epoch file is not in the folder")
            return col
        full = f"{name} e{tail}" if epoch is not None else tail
        col.version = self._trained(p, path, strength, full if strength == 1 else f"{full} s{strength:g}", base)
        return col

    def _reference(self, p: dict[str, Any], ref: models.Reference) -> Column:
        """A comparison column. Steps, CFG, model and so on match the test; its own LoRAs and base stay. The file name is not
        the character's, so test images do not show up among the character's (and the agent's) images."""
        if ref.kind == "variant":
            col = self.m.tables.column(models.Column(kind="variant", variant_id=ref.value))
        elif ref.kind == "lora":
            col = self.m.tables.column(models.Column(kind="lora", file=ref.value, strength=ref.strength))
        else:
            col = self._winner_column(p, ref)
        col.reference, col.strip = True, p["trigger"]
        col.sub = _("Previous winner") if ref.kind == "winner" else _("Reference")
        if col.version is None:
            return col
        if col.version.family != p["family"]:
            raise AppError(_("'{name}' is from the other model family, so it cannot be compared with this training.", name=col.label),
                            _("Pick a reference of the {family} family.", family=library.FAMILY_NAMES[p["family"]]), "family")
        own = col.version.params
        shared = self._preset(self.m.templates.load(p["family"]), p).params
        wf.apply_changes(col.version.workflow, {k: v for k, v in shared.items() if k in own and k not in ("loras", "prefix")})
        if wf.prefix_nodes(col.version.workflow):
            wf.set_param(col.version.workflow, "prefix", wf.default_prefix(f"{p['name']} ref {col.version.full_name}"))
        return col

    def _winner_column(self, p: dict[str, Any], ref: models.Reference) -> Column:
        """A winner from the release folder. ComfyUI only loads from the LoRA folder, so a file with the same content is searched there."""
        info = self.m.releases.get(ref.value).info
        strength = ref.strength if ref.strength is not None else float(info.get("suggested_strength") or 1)
        col = Column(f"y:{ref.value}|{strength:g}", str(info.get("name") or ref.value),
                     definition=models.Column(kind="lora", file=info.get("source", {}).get("file", ""), strength=strength))
        file = self.m.library.find(info["sha256"], int(info.get("size") or 0), info.get("source", {}).get("file", ""))
        if file is None:
            col.error = _("Its file is not in the LoRA folder; copy it there from the release folder")
            return col
        col.extra = {"file": file, "strength": strength}
        col.version = self._trained(p, file, strength, col.label, self._extra_base(p["base"], p["trigger"], info.get("trigger", "")))
        if info.get("model_family") != library.FAMILY_NAMES[p["family"]]:
            raise AppError(_("'{name}' is from the other model family, so it cannot be compared with this training.", name=col.label), code="family")
        return col

    def published_copy(self, file: str, placed: str = "") -> str | None:
        """If the winner is also outside the training folder, the character uses that copy: clearing the training folder does not break it."""
        path = self.m.library.path(file)
        if path is None:
            return None
        if placed and self.m.library.hash_of(placed) == self.m.library.sha256(path):
            return placed
        return self.m.library.find(self.m.library.sha256(path), path.stat().st_size, avoid=self.m.settings.current.training_folder)

    def set_character(self, pid: str, char_id: str) -> None:
        with self.editing(pid) as p:
            p["character"] = char_id

    def columns(self, p: dict[str, Any], found: dict[str, dict[str, Any]]) -> list[Column]:
        """The main training (A), further trainings (B…), references. In the final round only the finalists."""
        extras = [x for x in p["extras"]]
        names = [p["name"], *((found.get(x["id"]) or {}).get("name") or x["id"] for x in extras)]
        tags = short_names(names) if extras else [""]
        out: list[Column] = []
        files = self._files(found)
        groups = [(p["id"], p["epochs"], p["base"], p["trigger"]),
                  *((x["id"], x["epochs"], x["base"] or p["base"], (found.get(x["id"]) or {}).get("trigger", p["trigger"])) for x in extras)]
        for (training, keys, base, trigger), name, tag in zip(groups, names, tags):
            for key in sorted(keys, key=lambda k: (key_epoch(k) is None, key_epoch(k) or 0, k)):
                for strength in p["strengths"]:
                    col = self._epoch_column(p, key, strength, name, base, files, training, tag, len(p["strengths"]) > 1)
                    # The other training's trigger must not stay in the row's caption; its own is in its base.
                    col.strip = p["trigger"] if trigger != p["trigger"] else ""
                    out.append(col)
        for raw in p["references"]:
            try:
                out.append(self._reference(p, models.Reference(**raw)))
            except AppError as exc:
                out.append(Column(f"r:{raw['kind']}:{raw['value']}", _("Reference"), _("Reference"), error=str(exc), reference=True))
        if p["final"]:
            marks = self.m.tables._marks(f"e:{p['id']}")
            out = [c for c in out if c.reference or marks.get(c.key, {}).get("status") == "finalist"]
        return list({c.key: c for c in out}.values())

    def rows(self, p: dict[str, Any]) -> list[Row]:
        """Fidelity (dataset captions), Flexibility (test prompts + the user's own), Overfit (only the base)."""
        seeds = p["seeds"][: p["seed_count"]] + (p["seeds"][4: 4 + p["final_seed"]] if p["final"] else [])
        raw: list[models.Row] = []
        if p["fidelity"] and p["frames"]:
            table = {f.name: f for f in self.frames(p["dataset"])}
            raw += [models.Row(name=Path(name).stem, prompt=table[name].caption, size=table[name].size, frame=name,
                                   dataset=p["dataset"], set="fidelity") for name in p["frames"] if name in table]
        if p["flexibility"]:
            raw += [models.Row(name=t.name, prompt=t.prompt, size=t.size or p["size"], set="flexibility")
                    for t in self.m.test_prompts.by_ids(p["test_prompts"])]
            raw += [models.Row(name=o["name"] or _("Own {n}", n=n), prompt=o["prompt"], size=p["size"], set="flexibility")
                    for n, o in enumerate(p["prompts"], 1) if o["prompt"].strip()]
        if p["overfit"]:
            raw.append(models.Row(name=_("Overfit"), prompt="", size=p["size"], set="overfit"))
        out = [make_row(r.model_copy(update={"seed": seed}), p["quality"]) for r in raw for seed in seeds]
        return list({r.key: r for r in out}.values())

    def parts(self, pid: str) -> tuple[str, list[Column], list[Row], float]:
        p = self.load(pid)
        return p["name"], self.columns(p, self.scan()), self.rows(p), 0

    # --- View ----------------------------------------------------------------------------------------------------

    def _setup(self, p: dict[str, Any]) -> str:
        return json.dumps([p.get(k) for k in SETUP], sort_keys=True, ensure_ascii=False)

    def view(self, pid: str) -> models.EpochProject:
        p, found = self.load(pid), self.scan()
        group = found.get(pid)
        table = f"e:{pid}"
        listed = list(group["epochs"]) if group else []
        seen = set(self.db.meta(SEEN, []))
        for e in listed:
            e.new = e.key not in seen
        # Epochs gone from the folder stay in the list if they have images or are selected.
        used = {split_key(r["column"])[0] for r in self.db.all("SELECT DISTINCT column FROM cells WHERE grid=? AND column LIKE 'e:%'", table)}
        for key in sorted(({k for k in used if k.startswith(pid + "|")} | set(p["epochs"])) - {e.key for e in listed}):
            listed.append(models.EpochFile(key=key, file=p["files"].get(key, {}).get("file", ""), epoch=key_epoch(key), gone=True))
        if group and p.get("info") != (info := group["info"].model_dump(mode="json")):
            with self.lock:                 # keep the training info even if the files are deleted
                p = {**self.load(pid), "info": info}
                self.db.update("epoch_projects", {"id": pid}, data=json.dumps(p, ensure_ascii=False))
        others = [(k, g) for k, g in found.items() if k != pid and g["family"] == p["family"]]
        others.sort(key=lambda kg: not siblings(kg[1]["training"], p["training"]))
        cols, rows = self.columns(p, found), self.rows(p)
        fields = {k: p[k] for k in ("id", "name", "family", "trigger", "base", "epochs", "strengths", "fidelity", "flexibility", "overfit",
                                    "dataset", "frames", "test_prompts", "prompts", "seeds", "seed_count", "quality", "size",
                                    "references", "extras", "lock", "final", "final_seed", "step", "winner", "winner_strength", "release",
                                    "character")}
        session, done, total = self.m.blind.progress(pid)
        scores = self.m.blind.scores(pid, found)
        warnings, blocker = self.concerns(p, found, scores)
        return models.EpochProject(
            **fields, in_folder=group is not None, info=models.TrainingInfo(**p.get("info", {})), epoch_list=listed,
            dataset_frames=self.frames(p["dataset"]), same_setup=p["last_setup"] == self._setup(p),
            sibling_trainings=[models.Candidate(id=k, name=g["name"], detail=n_(len(g["epochs"]), "{n} epoch", "{n} epochs")) for k, g in others],
            previous_winners=self._winners(p), grid=self.m.tables.view(table, p["name"], cols, rows), scores=scores,
            release_warnings=warnings, release_block=blocker, release_lora=p.get("release_lora", ""), suggested_name=self.m.releases.suggest(p),
            blind=session, blind_completed=done, blind_total=total)

    def every_column(self, p: dict[str, Any], found: dict[str, dict[str, Any]], keys: Iterable[str]) -> dict[str, Column]:
        """The epoch columns, also for given keys that are no longer selected. Strengths are those of the setup and of the keys."""
        wanted = {split_key(k)[0] for k in keys if k.startswith("e:")}

        def with_own(training: str, chosen: list[str]) -> list[str]:
            return list(dict.fromkeys([*chosen, *(k for k in wanted if k.startswith(training + "|"))]))

        wide = {**p, "final": False, "references": [], "epochs": with_own(p["id"], p["epochs"]),
                "extras": [{**x, "epochs": with_own(x["id"], x["epochs"])} for x in p["extras"]]}
        return {c.key: c for c in self.columns(wide, found)}

    def every_row(self, p: dict[str, Any]) -> dict[str, Row]:
        """The rows of the current setup, including the final round's."""
        return {r.key: r for final in (False, True) for r in self.rows({**p, "final": final})}

    def concerns(self, p: dict[str, Any], found: dict[str, dict[str, Any]], scores: models.Scores) -> tuple[list[str], str]:
        """What to know before releasing the winner: (warnings to confirm, reason that blocks the release)."""
        winner = p["winner"]
        if not winner:
            return [], ""
        cells = [c for c in self.db.all("SELECT * FROM cells WHERE grid=? AND column=?", f"e:{p['id']}", winner) if self.m.tables._exists(c)]
        if not cells:
            return [_("This epoch was never generated; you are releasing it without seeing an image.")], ""
        out, rows = [], self.every_row(p)
        strength = split_key(winner)[1]
        col = self.every_column({**p, "strengths": sorted({*p["strengths"], strength})}, found, [winner]).get(winner)
        mine = [c for c in cells if c["row"] in rows] if col else []
        bad = [c for c in mine or cells if c["lora_status"] == "problem"]
        if len(bad) == len(mine or cells):
            return [], _("The LoRA did not load in any image of this epoch: the images you saw are without the LoRA.")
        if bad:
            out.append(_("The LoRA did not load in {bad} of {total} images.", bad=len(bad), total=len(mine or cells)))
        if not mine:
            out.append(_("This epoch was never generated with the current setup; its images are from an old one."))
        elif col.version is not None:
            self.m.tables._load_hashes(col)
            states = [self.m.tables._reasons(c, col, rows[c["row"]])[0] for c in mine]
            if stale := states.count("old"):
                out.append(n_(stale, "{n} image was made with different settings than the current ones.",
                              "{n} images were made with different settings than the current ones."))
            if unsure := sum(s == "clean" and c["lora_status"] == "unverified" for s, c in zip(states, mine)):
                out.append(n_(unsure, "For {n} image it could not be verified that the LoRA loaded.",
                              "For {n} images it could not be verified that the LoRA loaded."))
        if scores.old_setup:
            out.append(_("The scores are from an old setup; there is no blind comparison with the current one."))
        return out, ""

    def _winners(self, p: dict[str, Any]) -> list[models.Candidate]:
        out = []
        for name in self.m.releases.names():
            info = self.m.releases.get(name).info
            training = info.get("training", {})
            if info.get("model_family") != library.FAMILY_NAMES[p["family"]] or not info.get("sha256"):
                continue
            near = info.get("trigger") == p["trigger"] or siblings(training.get("name", "").replace(" ", "_"), p["training"])
            detail = _("{training}, epoch {n}", training=training.get("name", ""), n=training.get("epoch"))
            out.append((not near, models.Candidate(id=name, name=name, detail=detail)))
        return [a for _, a in sorted(out, key=lambda x: x[0])]

    def produce(self, pid: str, req: models.GenerateGrid) -> Any:
        """The plan for missing, old and faulty cells; a real run remembers the setup as the "last test"."""
        plan = self.m.tables.build(f"e:{pid}", req)
        if not req.dry_run:
            self.seen(pid)
            files = self._files(self.scan())
            with self.editing(pid) as p:
                p["last_setup"], p["step"] = self._setup(p), 2
                for key in (*p["epochs"], *(k for x in p["extras"] for k in x["epochs"])):
                    if key in files:
                        p["files"][key] = {"file": files[key].file, "sha256": self.m.library.hash_of(files[key].file)}
            retention.started(self.m, f"e:{pid}")
        return plan

    def set_winner(self, pid: str, req: models.SelectWinner) -> None:
        with self.editing(pid) as p:
            if req.key and (not req.key.startswith("e:") or req.key not in {c.key for c in self.columns({**p, "final": False}, self.scan())}):
                raise AppError(_("The winner must be an epoch in the grid."))
            if req.key != p["winner"]:
                p["release"], p["release_lora"], p["character"] = "", "", ""
            p["winner"], p["winner_strength"] = req.key, req.strength if req.strength is not None else (split_key(req.key)[1] if req.key else None)

    def replaced(self, pid: str) -> set[str]:
        """Epoch columns whose file content changed after the test."""
        files, now, out = self._files(self.scan()), {}, set()
        for r in self.db.all("SELECT DISTINCT column, lora_hash FROM cells WHERE grid=? AND column LIKE 'e:%'", f"e:{pid}"):
            key = split_key(r["column"])[0]
            if key not in now:
                try:
                    now[key] = self.m.library.hash_of(files[key].file) if key in files else None
                except (OSError, AppError):
                    now[key] = None
            tested = json.loads(r["lora_hash"] or "{}").values()
            if now[key] and tested and now[key] not in tested:
                out.add(r["column"])
        return out


class Blind:
    """Blind comparison. The order is shuffled per row and kept on the server: until the session ends, the window does not
    know which image is which epoch. On a tie the row's point is shared between the options."""

    def __init__(self, m: "Engine") -> None:
        self.m, self.db = m, m.db

    def _load(self, session: str) -> dict[str, Any]:
        raw = self.db.value("SELECT data FROM blind_sessions WHERE id=?", session)
        if raw is None:
            raise NotFound(_("The blind comparison was not found."))
        return json.loads(raw)

    def _store(self, data: dict[str, Any]) -> None:
        done = all(r["selection"] is not None for r in data["rows"])
        old = self.db.one("SELECT * FROM blind_sessions WHERE id=?", data["id"])
        self.db.insert("blind_sessions", id=data["id"], project=data["project"], data=json.dumps(data, ensure_ascii=False),
                       created=old["created"] if old else time.time(), finished=time.time() if done else None)

    def progress(self, pid: str) -> tuple[str, int, int]:
        """An unfinished session: (id, chosen, total)."""
        raw = self.db.value("SELECT data FROM blind_sessions WHERE project=? AND finished IS NULL ORDER BY created DESC LIMIT 1", pid)
        if raw is None:
            return "", 0, 0
        data = json.loads(raw)
        return data["id"], sum(r["selection"] is not None for r in data["rows"]), len(data["rows"])

    def start(self, pid: str, req: models.StartBlind) -> models.BlindSession:
        table = self.m.tables.open(f"e:{pid}")
        cols = [c for c in table.columns if not c.reference and c.status != "eliminated"
                and (req.columns is None or c.key in req.columns) and (not req.finalists_only or c.status == "finalist")]
        cells = {(c.column, c.row): c for c in table.cells}
        rows, skipped = [], 0
        rng = random.SystemRandom()
        for row in table.rows:
            options = []
            for col in cols:
                cell = cells.get((col.key, row.key))
                if cell is not None and cell.status == "clean":
                    options.append({"column": col.key, "image": cell.image, "time": cell.time})
                else:
                    skipped += 1
            if len(options) < 2:
                continue
            rng.shuffle(options)
            rows.append({"key": row.key, "name": row.name, "prompt": row.prompt, "seed": row.seed, "set": row.set,
                         "frame": row.frame, "dataset": row.dataset, "options": options, "selection": None})
        if not rows:
            raise AppError(_("A blind comparison needs clean images of at least two epochs in the same row."),
                            _("Generate the missing or faulty cells."), "insufficient")
        # A new session replaces an unfinished one; finished ones stay with their scores.
        self.db.run("DELETE FROM blind_sessions WHERE project=? AND finished IS NULL", pid)
        data = {"id": new_id(), "project": pid, "rows": rows, "left_out": skipped}
        self._store(data)
        return self.view(data["id"])

    def view(self, session: str) -> models.BlindSession:
        data = self._load(session)
        rows = [models.BlindRow(no=n, name=r["name"], prompt=r["prompt"], seed=r["seed"], set=r["set"], frame=r["frame"], dataset=r["dataset"],
                                   options=len(r["options"]), selection=r["selection"]) for n, r in enumerate(data["rows"])]
        left = next((r.no for r in rows if r.selection is None), None)
        return models.BlindSession(id=session, project=data["project"], rows=rows, next=left, finished=left is None,
                                   left_out=data["left_out"], result=self._score([data]) if left is None else None)

    def choose(self, session: str, req: models.BlindSelection) -> models.BlindSession:
        with self.db.write():
            data = self._load(session)
            if not 0 <= req.no < len(data["rows"]):
                raise AppError(_("There is no such row."))
            row = data["rows"][req.no]
            if req.selection is not None and not -1 <= req.selection < len(row["options"]):
                raise AppError(_("There is no such option."))
            row["selection"] = req.selection
            self._store(data)
        self.m.events.emit("epoch", id=data["project"])
        return self.view(session)

    def image(self, session: str, row: int, option: int) -> str:
        data = self._load(session)
        try:
            return data["rows"][row]["options"][option]["image"]
        except IndexError as exc:
            raise NotFound(_("Image not found.")) from exc

    def cancel(self, session: str) -> None:
        self.db.run("DELETE FROM blind_sessions WHERE id=? AND finished IS NULL", session)

    def scores(self, pid: str, found: dict[str, dict[str, Any]] | None = None) -> models.Scores:
        """The total of the finished sessions."""
        return self._score([json.loads(r["data"]) for r in self.db.all(
            "SELECT data FROM blind_sessions WHERE project=? AND finished IS NOT NULL ORDER BY created", pid)], found)

    def _score(self, sessions: list[dict[str, Any]], found: dict[str, dict[str, Any]] | None = None) -> models.Scores:
        """1 point per row. If a row was voted on in several sessions, the last one counts. A row does not count if a cell was
        generated again, turned out faulty, or its LoRA file changed. If there are votes with the current setup (rows,
        base, strength, quality) only those count; otherwise the earlier ones are returned as "old setup"."""
        latest = {row["key"]: row for data in sessions for row in data["rows"] if row["selection"] is not None}
        if not latest:
            return models.Scores()
        pid, epochs, tables = sessions[0]["project"], self.m.epochs, self.m.tables
        p, found = epochs.load(pid), epochs.scan() if found is None else found
        replaced, rows = epochs.replaced(pid), epochs.every_row(p)
        columns_now = epochs.every_column(p, found, {o["column"] for r in latest.values() for o in r["options"]})
        for col in columns_now.values():
            if col.version is not None:
                tables._load_hashes(col)
        now: list[dict[str, Any]] = []
        before: list[dict[str, Any]] = []
        invalid = 0
        for row in latest.values():
            cells = {r["column"]: r for r in self.db.all("SELECT * FROM cells WHERE grid=? AND row=?", f"e:{pid}", row["key"])}
            keys = [o["column"] for o in row["options"]]
            if any(k not in cells or cells[k]["time"] != o["time"] or cells[k]["lora_status"] == "problem" or k in replaced
                   for k, o in zip(keys, row["options"])):
                invalid += 1
                continue
            same = row["key"] in rows and all(
                k in columns_now and tables._reasons(cells[k], columns_now[k], rows[row["key"]])[0] == "clean" for k in keys)
            (now if same else before).append(row)
        counted = now or before
        out: dict[str, dict[str, list[float]]] = {}
        for row in counted:
            options = row["options"]
            for n, option in enumerate(options):
                point = 1 / len(options) if row["selection"] == -1 else float(n == row["selection"])
                for name in ("total", row["set"] or "flexibility"):
                    entry = out.setdefault(option["column"], {}).setdefault(name, [0.0, 0])
                    entry[0] += point
                    entry[1] += 1
        columns = []
        for key, sets in out.items():
            parts = {name: models.SetScore(score=round(sets[name][0], 3), shows=int(sets[name][1])) if name in sets
                     else models.SetScore() for name in ("total", *SETS)}
            columns.append(models.ColumnScore(key=key, **parts))
        columns.sort(key=lambda c: (-c.total.score, c.key))
        return models.Scores(row=len(counted), invalid=invalid + (len(before) if now else 0), old_setup=not now and bool(before), columns=columns)
