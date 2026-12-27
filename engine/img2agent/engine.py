"""The engine: joins all parts on one data root."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from img2agent import adding, backup, connection, fileio, library, models, notes, planner, prompts, repair
from img2agent.settings import SettingsStore
from img2agent.outputs import Outputs
from img2agent.epoch import Blind, Epochs
from img2agent.inputs import Inputs
from img2agent.characters import Characters, Version
from img2agent.queue import Queue
from img2agent.lora_verify import LoraCheck
from img2agent.events import Events
from img2agent.templates import Templates
from img2agent.grid import Tables
from img2agent.test_prompts import TestPrompts
from img2agent.release import Releases


def default_root() -> Path:
    override = os.environ.get("IMG2AGENT_ROOT")
    return Path(override) if override else fileio.documents_dir() / "img2agent"


class Engine:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        done, restored = backup.apply_pending_restore(root)
        #: Good news from this start, told once.
        self.news = restored if done else ""
        self.data, self.cache, self.work = root / "data", root / "cache", root / "workspace"
        self.work.mkdir(exist_ok=True)            # the guide tells agents to write prompt files there
        self.repair = repair.Repair(self.data, root / "backups")
        if not done:
            self.repair.tell(restored)
        self.events = Events()
        self.gallery = fileio.gallery_dir(root)
        self.db = self.repair.database(self.data / backup.DB_NAME, self.gallery / "gallery.sqlite")
        self.settings = SettingsStore(self.data / "settings.json", self.repair)
        #: For trials: no image is written to ComfyUI's output folder.
        self.no_save = os.environ.get("IMG2AGENT_NO_SAVE") == "1"
        self.free_delay = 0.5
        self._windows = self._watchers = 0
        self._lock = threading.Lock()
        self.library = library.Library(self.db, self.lora_dir, lambda: self.link.model_folders("loras"))
        self.outputs = Outputs(self, self.gallery / "small")
        self.link = connection.ComfyLink(self)
        self.characters = Characters(self.db, self.data / "characters", self.events)
        self.templates = Templates(self, self.data / "templates")
        self.test_prompts = TestPrompts(self.data / "test_prompts.json", self.events, self.repair)
        self.inputs = Inputs(self, self.work / "input")
        self.speeds = planner.Speeds(self)
        self.lora_check = LoraCheck(self)
        self.queue = Queue(self)
        self.tables = Tables(self)
        self.epochs = Epochs(self)
        self.blind = Blind(self)
        self.releases = Releases(self, root / "Releases")
        self.knowledge = notes.Knowledge(self, root / "notes")
        self.backups = backup.Backups(self, root / "backups")
        self._started = False

    def start(self) -> None:
        self._started = True
        self.queue.start()
        self.outputs.start()
        self.inputs.prune()
        notes.install(self.root)

    def interrupt(self) -> None:
        """Closing has started: waiting for ComfyUI or a running git push must not delay it."""
        self.link.close()
        self.backups.abort()

    def close(self) -> None:
        self.interrupt()
        if self._started:
            self.queue.close()
            self.outputs.close()
        self.db.close()

    # --- Window --------------------------------------------------------------------------------------

    @property
    def has_window(self) -> bool:
        return self._windows > 0

    @property
    def watching(self) -> bool:
        """Whether someone is watching the live preview; if not, it is not requested from ComfyUI at all."""
        return self._watchers > 0

    def window(self, delta: int) -> None:
        with self._lock:
            before = self._windows
            self._windows += delta
            now = self._windows
        if (before > 0) != (now > 0):
            self.link.watch(now > 0)
            if now:
                self.outputs.request_scan()

    def watcher(self, delta: int) -> None:
        with self._lock:
            self._watchers += delta

    # --- Folders ---------------------------------------------------------------------------------------

    def output_dir(self) -> str:
        return self.settings.current.output_folder or connection.default_output(self.link)

    def comfy_base(self) -> str:
        return connection.base_dir(self.link)

    def lora_dir(self) -> str:
        base = self.settings.current.lora_folder or self.link.directory("loras")
        return base or (str(Path(self.comfy_base()) / "models" / "loras") if self.comfy_base() else "")

    def folders(self) -> list[models.FolderStatus]:
        s, lora = self.settings.current, self.lora_dir()

        def under_lora(name: str) -> str:
            return str(Path(lora) / name) if lora and name else ""

        rows = (("output_folder", self.output_dir(), not s.output_folder), ("lora_folder", lora, not s.lora_folder),
                ("training_folder", under_lora(s.training_folder), False), ("trial_folder", under_lora(s.trial_folder), False),
                ("dataset_folder", s.dataset_folder, False),
                ("grid_folder", s.grid_folder or str(fileio.desktop_dir()), not s.grid_folder))
        return [models.FolderStatus(field=a, path=p, exists=bool(p) and Path(p).is_dir(), automatic=auto) for a, p, auto in rows]

    def options(self, live: bool = False) -> dict[str, list[str]]:
        return self.link.options(live)

    def update_settings(self, changes: dict[str, Any]) -> Any:
        before = self.settings.current
        new = self.settings.update(changes)
        if new.comfy_host != before.comfy_host or new.comfy_launcher != before.comfy_launcher:
            self.link.reset()
        if new.output_folder != before.output_folder:
            with self.db.write() as c:
                c.execute("DELETE FROM outputs")
                c.execute("DELETE FROM output_folders")
            self.outputs._stats = None
            self.outputs.request_scan()
        self.events.emit("settings")
        return new

    # --- Presentation -------------------------------------------------------------------------------------

    def describe_version(self, v: Version, char_id: str, options: dict[str, list[str]] | None = None,
                         stats: dict[str, tuple[int, float]] | None = None, links: dict[str, str] | None = None) -> models.Variant:
        p = v.params
        count, last = 0, None
        for prefix in {str(p.get("prefix") or "").lower(), *(o.lower() for o in v.old_prefixes)}:
            n, newest = (stats or {}).get(prefix, (0, 0.0))
            count, last = count + n, max(last or 0, newest) or None
        limit = prompts.ANIMA_WEIGHT_LIMIT if v.family == "anima" else prompts.WEIGHT_LIMIT
        return models.Variant(
            id=v.id, character_id=char_id, name=v.name, full_name=v.full_name, family=v.family, base_prompt=v.base_prompt,
            negative=p.get("negative"), model=p.get("checkpoint"), width=p.get("width"), height=p.get("height"),
            steps=p.get("steps"), cfg=p.get("cfg"), sampler=p.get("sampler"), scheduler=p.get("scheduler"),
            clip_skip=p.get("clip_skip"), prefix=str(p.get("prefix") or ""), image_count=count, last_generation=last,
            warnings=prompts.lint(v.base_prompt, limit), updated=v.updated,
            loras=[models.LoraInfo(no=i, name=l["name"], strength=l["strength"], style=library.is_style(l["name"]),
                                        link=(links or {}).get(l["name"], "")) for i, l in enumerate(p.get("loras", []), 1)],
            problems=[models.Problem(**x) for x in adding.problems(v, options or {}, p)])

    def describe_characters(self, ids: list[str] | None = None, details: bool = False) -> list[models.Character]:
        """details: links of the LoRA pages (reads the note files, so not used for the list)."""
        # The window does not wait for ComfyUI to be probed; it asks again on the "comfy" event sent when connected.
        ready = self.link.state == "open" or (self.link.state != "closed" and not self.has_window)
        options = self.options() if ready else {}
        options = options if "samplers" in options else {}         # no "missing file" reports while it is closed
        stats, series = self.outputs.stats(), self.characters.series()
        docs = [self.characters.get(i) for i in ids] if ids is not None else self.characters.all()
        speeds = self.speeds.table() if details else {}
        out = []
        for doc in docs:
            versions = [Version.from_dict(v) for v in doc["variants"]]
            links = {l["name"]: library.note_link(self.library.note(l["name"])) for v in versions
                     for l in v.params.get("loras", [])} if details else {}
            shown = [self.describe_version(v, doc["id"], options, stats, links) for v in versions]
            for v, s in zip(versions, shown) if details else ():
                s.seconds = round(self.speeds.of(speeds, planner.speed_key(v.params), v.id), 1)
            out.append(models.Character(
                id=doc["id"], name=doc["name"], series=series.get(doc["id"], ""), favorite=doc.get("favorite", False), note_=doc.get("note") or "",
                llm_note=doc.get("llm_note") or "",
                default=doc["default"], variants=shown, image_count=sum(v.image_count for v in shown),
                last_generation=max((v.last_generation or 0 for v in shown), default=0) or None))
        return out

    # --- LoRA list ------------------------------------------------------------------------------------------

    def lora_usage(self) -> dict[str, list[str]]:
        users: dict[str, list[str]] = {}
        for _, v in self.characters.versions():
            for lora in v.params.get("loras", []):
                users.setdefault(lora["name"], []).append(v.full_name)
        return users

    def loras(self, folder: str = "", family: str = "", text: str = "") -> models.LoraList:
        """folder: "" = all; subfolders included."""
        options = self.options()
        names = options.get("loras", [])
        counts: dict[str, int] = {}
        for name in names:
            parts = library.folder_parts(name)
            for depth in range(1, len(parts) + 1):
                key = "\\".join(parts[:depth])
                counts[key] = counts.get(key, 0) + 1
        head = folder.replace("/", "\\").strip("\\ ").lower()
        users = self.lora_usage()
        rows = []
        for name in names:
            if head and not name.replace("/", "\\").lower().startswith(head + "\\"):
                continue
            if not all(w in name.lower() for w in text.lower().split()):
                continue
            own = self.library.family(name)[0]
            if family and own != family:
                continue
            rows.append(models.LoraRecord(name=name, family=own, style=library.is_style(name), used_by=users.get(name, [])))
        return models.LoraList(loras=rows, comfy_open="samplers" in options,
                                    folders=sorted(counts.items(), key=lambda kv: kv[0].lower()))

    def lora_detail(self, name: str) -> models.LoraDetail:
        full = planner.resolve_option("LoRA", name, self.options().get("loras", []))
        note = self.library.note(full)
        family, origin = self.library.family(full)
        return models.LoraDetail(name=full, family=family, family_source=origin, note_=note, identity=library.note_identity(note),
                                    link=library.note_link(note), used_by=self.lora_usage().get(full, []))


