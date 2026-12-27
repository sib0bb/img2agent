"""Release: a renamed copy of the winning epoch, info.json for the agent, and showcase images added later.

The same copy also goes into the LoRA folder the user picked, and the character uses that one. The original is never
touched and nothing is overwritten silently. Prompts and images of the test do not end up here."""

from __future__ import annotations

import copy
import hashlib
import os
import re
import shutil
import time
from contextvars import copy_context
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from img2agent import AppError, NotFound, fileio, i18n, library, models
from img2agent import workflow as wf
from img2agent.outputs import read_metadata
from img2agent.epoch import epoch_of, find_trigger, key_epoch, number, resolution, split_key, training_info
from img2agent.characters import Version, fold
from img2agent.i18n import _

if TYPE_CHECKING:
    from img2agent.engine import Engine

INFO = "info.json"
SHOWCASE = "showcase"


def copy_verified(source: Path, target: Path) -> str:
    """Copies, then compares the hash of what was read with what is on disk. A partial file never has the target name."""
    free = shutil.disk_usage(target.parent).free
    if free < source.stat().st_size + 50 * 2**20:
        raise AppError(_("There is not enough disk space for the copy."), _("Free some space and try again."))
    partial = target.with_name(target.name + ".copying")
    digest = hashlib.sha256()
    try:
        with open(source, "rb") as src, open(partial, "wb") as dst:
            while chunk := src.read(4 * 2**20):
                digest.update(chunk)
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        if fileio.sha256(partial) != digest.hexdigest():
            raise AppError(_("The copy is not identical to the original, so it was not added to the release folder."),
                           _("Check the disk and try again."))
        fileio.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)
    return digest.hexdigest()


def next_name(name: str, taken: Callable[[str], bool]) -> str:
    """The first free name in the user's own style: "series-name-v2" or "name 2"."""
    if not taken(name):
        return name
    join = "-v" if "-" in name else " "
    base, number = re.sub(r"-v\d+$", "", name) if join == "-v" else name, 2
    while taken(f"{base}{join}{number}"):
        number += 1
    return f"{base}{join}{number}"


class Releases:
    def __init__(self, m: "Engine", folder: Path) -> None:
        self.m, self.folder = m, folder

    def _dir(self, name: str) -> Path:
        clean = wf.check_prefix(name).rstrip(" .")
        if not clean or clean.startswith("."):
            raise AppError(_("Invalid release name."))
        return self.folder / clean

    def suggest(self, p: dict[str, Any]) -> str:
        """Follows the last release's name: "series-alice-s1-anima" + training "mira r" -> "series-mira-s1-anima"."""
        for name in self.names():
            info = fileio.read_json(self.folder / name / INFO, {})
            if info.get("model_family") != library.FAMILY_NAMES[p["family"]]:
                continue
            if info.get("source", {}).get("training") == p["id"]:         # another epoch of the same test keeps the name
                return name
            old, new = (fold(str(t or "").replace("_", " ").replace("-", " ")).split() for t in (info.get("training", {}).get("name"), p["name"]))
            if old and new:
                name = "".join(new[0] if fold(part) == old[0] else part for part in re.split(r"([-_ ])", name))
            return next_name(name, lambda n: (self.folder / n).exists())
        return ""

    def _library_target(self, folder: str, name: str) -> tuple[Path, str]:
        """(file, its name in ComfyUI); only inside the LoRA root and outside the training folder."""
        base = self.m.library.root()
        if not base or not Path(base).is_dir():
            raise AppError(_("The LoRA folder was not found."), _("Check Settings > Folders."))
        parts = [wf.check_prefix(part).rstrip(" .") for part in folder.replace("/", "\\").split("\\") if part.strip()]
        if not all(parts):
            raise AppError(_("Invalid folder name."))
        training = [part.lower() for part in self.m.settings.current.training_folder.replace("/", "\\").split("\\") if part]
        if training and [part.lower() for part in parts[:len(training)]] == training:
            raise AppError(_("This is the test folder of your trainings."), _("Pick the folder where the LoRA will stay for good."))
        return Path(base).joinpath(*parts, f"{name}.safetensors"), "\\".join([*parts, f"{name}.safetensors"])

    def _relink(self, char_id: str, old: str, new: str) -> str:
        """If the character added from this test still uses the file in the training folder, it moves to the permanent copy."""
        with self.m.characters.lock:
            try:
                doc = self.m.characters.get(char_id)
            except NotFound:
                return ""
            edits = {}
            for data in doc["variants"]:
                version = Version.from_dict(copy.deepcopy(data))
                numbers = [i for i, l in enumerate(version.params["loras"], 1) if l["name"] == old]
                if numbers:
                    wf.apply_changes(version.workflow, {"lora_name": {i: new for i in numbers}})
                    edits[version.id] = version
            if not edits:
                return ""
            self.m.characters.edit_versions(edits, "edit", _("{name}: LoRA linked to the permanent copy", name=doc["name"]), "user")
            return doc["name"]

    def _concerns(self, p: dict[str, Any], found: Any, scores: models.Scores) -> tuple[list[str], str]:
        """The warnings as info.json keeps them. It is read by agents and compared at the next release, so the text is
        always English."""
        def run() -> tuple[list[str], str]:
            i18n.set_request("en")
            return self.m.epochs.concerns(p, found, scores)
        return copy_context().run(run)

    def publish(self, req: models.ReleaseRequest) -> models.Release:
        """An error if the name belongs to another file; for the same file only the info is refreshed."""
        p = self.m.epochs.load(req.project)
        if not p["winner"]:
            raise AppError(_("Pick the winning epoch first."), code="no_winner")
        key, tested = split_key(p["winner"])
        entry = self.m.epochs._files(self.m.epochs.scan()).get(key)
        file = entry.file if entry else ""
        source = self.m.library.path(file) if file else None
        if source is None:
            raise NotFound(_("The winning epoch's file is not in the folder."), _("If you moved it, put it back."))
        if p["winner"] in self.m.epochs.replaced(p["id"]):
            raise AppError(_("The winning epoch's file changed after the test; it is not the file you tested."),
                            _("Generate this epoch again and check it, or put the old file back."), "changed")
        folder = self._dir(req.name)
        found = self.m.epochs.scan()
        scores = self.m.blind.scores(p["id"], found)
        warnings, blocker = self.m.epochs.concerns(p, found, scores)
        if blocker:
            raise AppError(blocker, _("Generate this epoch again and check it, then release it."), "lora_not_loaded", 409)
        old = fileio.read_json(folder / INFO, {})
        old = old if isinstance(old, dict) else {}
        if warnings and not req.approved and old.get("warnings") != self._concerns(p, found, scores)[0]:
            raise AppError(" ".join(warnings), _("Confirm if you want to release it anyway."), "release_warning", 409)
        target = folder / f"{folder.name}.safetensors"
        digest = self.m.library.sha256(source)
        placed, lora = self._library_target(req.folder, folder.name) if req.folder is not None else (None, p.get("release_lora", ""))
        targets = [t for t in (target, placed) if t]
        # Everything is checked first: if one is blocked, nothing is copied.
        for t in targets:
            if t.exists() and (found_digest := fileio.sha256(t)) != digest:
                example = next_name(folder.name, lambda n: (self.folder / n).exists() or bool(placed and placed.with_name(f"{n}.safetensors").exists()))
                hint = _("Choose another name, for example: {name}", name=example)
                if t == placed and found_digest != old.get("sha256"):        # not a copy we made: never overwritten
                    raise AppError(_("The LoRA folder already has a different file named '{name}'.", name=folder.name), hint, "lora_exists")
                if not req.overwrite:
                    raise AppError(_("Another LoRA is already released as '{name}'.", name=folder.name), hint, "exists")
        for t in targets:
            try:
                t.parent.mkdir(parents=True, exist_ok=True)
                if t.exists() and fileio.sha256(t) != digest:
                    fileio.replace(t, fileio.free_path(t.with_name(f"{t.name}.{datetime.now():%Y%m%d-%H%M%S}.old")))
                same = t.exists() or copy_verified(source, t) == digest
            except OSError as exc:
                raise self._denied(exc, t.parent) from exc
            if not same:
                t.unlink(missing_ok=True)
                raise AppError(_("The epoch file changed while it was being copied."), _("Try again when the training is finished."))
        strength = req.strength if req.strength is not None else p.get("winner_strength") or tested
        info = self._info(p, folder.name, target, file, digest, strength)
        info["showcase"], info["lora"] = old.get("showcase", []), lora
        fileio.write_json(folder / INFO, info)
        with self.m.epochs.editing(req.project) as p:
            p["release"], p["release_lora"], p["winner_strength"] = folder.name, lora, strength
        if placed and self.m.link.state == "open":
            try:
                self.m.options(live=True)           # so the new file does not show as missing
            except AppError:
                pass                                # the list refreshes at the next read
        updated = self._relink(p["character"], file, lora) if placed and p["character"] else ""
        self.m.events.emit("release", name=folder.name)
        out = self.get(folder.name)
        out.updated = updated
        return out

    def _denied(self, exc: OSError, folder: Path) -> AppError:
        """The release or LoRA folder is read-only, full or locked."""
        if isinstance(exc, PermissionError):
            return AppError(_("Cannot write to the release folder.") if folder.parent == self.folder else _("Cannot write to the LoRA folder."),
                             _("The folder is read-only or another program is using it: {path}", path=folder), "release_write_failed", 409)
        return fileio.write_error(folder, exc)

    def _info(self, p: dict[str, Any], name: str, target: Path, file: str, digest: str, strength: float) -> dict[str, Any]:
        """target: the released copy, or the epoch file itself if it is not released yet."""
        meta = self.m.library.info(self.m.library.path(file))["meta"]
        training = training_info(meta)
        marks = self.m.tables._marks(f"e:{p['id']}")
        found = self.m.epochs.scan()
        scores = self.m.blind.scores(p["id"], found)
        warnings, blocker = self._concerns(p, found, scores)

        def describe(key: str) -> dict[str, Any]:
            epoch, strength = split_key(key)
            row: dict[str, Any] = {"training": epoch.rpartition("|")[0], "epoch": key_epoch(epoch), "strength": strength}
            if marks.get(key, {}).get("note"):
                row["note"] = marks[key]["note"]
            points = next((s for s in scores.columns if s.key == key), None)
            if points:
                row["score"] = {k: f"{getattr(points, k).score:g}/{getattr(points, k).shows}"
                               for k in ("total", "fidelity", "flexibility", "overfit") if getattr(points, k).shows}
            return row

        winner = p["winner"]
        keys = [k for k in marks if k.startswith("e:") and k != winner]
        own = split_key(winner)[0]
        training_id = own.rpartition("|")[0]
        # The trigger may have been corrected by hand; a second training's trigger comes from its own file.
        trigger = p["trigger"] if training_id == p["id"] else find_trigger(meta)
        return {
            "name": name, "file": target.name, "sha256": digest, "size": target.stat().st_size, "size_mb": round(target.stat().st_size / 2**20, 1),
            "date": datetime.now().isoformat(timespec="seconds"), "model_family": library.FAMILY_NAMES[p["family"]],
            "trigger": trigger or p["trigger"], "suggested_strength": strength, "source": {"training": training_id, "file": file},
            "training": {"name": " ".join(epoch_of(meta, library.stem(file))[0].replace("_", " ").split()), "base_model": training.model, "epoch": key_epoch(own),
                       "total_epoch": training.total_epoch, "steps": number(meta.get("ss_steps")) or training.steps,
                       "dim": training.dim, "alpha": training.alpha, "lr": training.lr, "optimizer": training.optimizer,
                       "resolution": training.resolution, "dataset_image": training.image,
                       "featured_tags": [t for t, _ in training.labels]},
            "winner": describe(winner), "blind_comparison_row": scores.row,
            "scores_from_old_setup": scores.old_setup, "warnings": [*([blocker] if blocker else []), *warnings],
            "finalists": [describe(k) for k in keys if marks[k].get("status") == "finalist"],
            "eliminated_columns": [describe(k) for k in keys if marks[k].get("status") == "eliminated"],
            "showcase": [],
        }

    def get(self, name: str) -> models.Release:
        folder = self._dir(name)
        info = fileio.read_json(folder / INFO)
        if not isinstance(info, dict):
            raise NotFound(_("Release not found: {name}", name=name), _("Available: {names}", names=", ".join(self.names()) or _("(none)")))
        return models.Release(name=folder.name, folder=str(folder), file=str(folder / info.get("file", "")), info=info)

    def names(self) -> list[str]:
        if not self.folder.is_dir():
            return []
        found = [(p.stat().st_mtime, p.parent.name) for p in self.folder.glob(f"*/{INFO}")]
        return [n for _, n in sorted(found, reverse=True)]

    def _pending(self) -> dict[str, dict[str, Any]]:
        """Trainings with a winner that is not released yet: name -> project."""
        done = set(self.names())
        rows = [self.m.epochs.load(r["id"]) for r in self.m.db.all("SELECT id FROM epoch_projects")]
        return {" ".join(str(p.get("name") or p["id"]).replace("_", " ").split()): p for p in rows
                if p.get("winner") and p.get("release") not in done}

    def overview(self) -> list[models.ReleaseSummary]:
        out = []
        for name in self.names():
            info = fileio.read_json(self.folder / name / INFO, {})
            out.append(models.ReleaseSummary(name=name, released=True, epoch=info.get("training", {}).get("epoch"), showcase=len(info.get("showcase", []))))
        return out + [models.ReleaseSummary(name=name, released=False, epoch=key_epoch(split_key(p["winner"])[0])) for name, p in self._pending().items()]

    def facts(self, query: str) -> models.Release:
        """A release or an unreleased winner; a part of the name that matches only one is enough."""
        published, pending = self.names(), self._pending()
        every, key = [*published, *pending], fold(query.replace("_", " "))
        found = [n for n in every if fold(n.replace("_", " ")) == key] or [n for n in every if key in fold(n.replace("_", " "))]
        if len(found) != 1:
            raise NotFound(f"'{query}' matches more than one release: {', '.join(found)}" if found else f"There is no release or winner named '{query}'.",
                           "" if found else "Available: " + (", ".join(every) or "(none)"))
        name = found[0]
        if name in published:
            return self.get(name)
        p = pending[name]
        key, tested = split_key(p["winner"])
        entry = self.m.epochs._files(self.m.epochs.scan()).get(key)
        source = self.m.library.path(entry.file) if entry else None
        if source is None:
            raise NotFound("The winning epoch's file is not in the training folder.", "If the user moved it, it has to go back.")
        info = self._info(p, name, source, entry.file, self.m.library.sha256(source), p.get("winner_strength") or tested)
        return models.Release(name=name, folder=str(source.parent), file=str(source), info=info, released=False)

    def add_showcase(self, name: str, refs: list[str]) -> models.Release:
        """Copies images to the showcase folder; prompt and seed are read from the PNG."""
        release = self.get(name)
        folder = Path(release.folder) / SHOWCASE
        paths = [Path(r) if Path(r).is_absolute() else self.m.outputs.locate(r) for r in refs]
        for path in paths:
            if not path.is_file():
                raise NotFound(_("Image not found: {name}", name=path.name))
        folder.mkdir(exist_ok=True)
        info = release.info
        known = {v.get("sha256") for v in info["showcase"]}
        for path in paths:
            digest = fileio.sha256(path)
            if digest in known:
                continue
            known.add(digest)
            target = fileio.free_path(folder / path.name)
            shutil.copy2(path, target)
            prompt, seed = read_metadata(target)
            info["showcase"].append({"file": f"{SHOWCASE}/{target.name}", "prompt": prompt, "seed": seed, "sha256": digest,
                                   "added": time.time()})
        fileio.write_json(Path(release.folder) / INFO, info)
        self.m.events.emit("release", name=release.name)
        return self.get(release.name)
