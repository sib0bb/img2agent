"""Characters and their variants.

Each character is one JSON file (data/characters/<id>.json) that holds its variants with their complete workflows.
Every change is written to the history with its before and after state: it can be undone, redone or returned to.

The write order survives a crash: history row (ok=0) -> files -> ok=1. If the process dies halfway, the change is
completed at the next start; if a file cannot be written, the history row is taken back too. A bulk edit exists as a
whole or not at all. An unreadable file does not silently leave the list: it shows as "broken" and can be brought back
from its last state in the history.
"""

from __future__ import annotations

import copy
import json
import re
import time
import unicodedata
import uuid
import zlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from img2agent import AppError, NotFound, fileio, library
from img2agent import workflow as wf
from img2agent.i18n import _, n_
from img2agent.locks import OrderedLock
from img2agent.events import Events
from img2agent.database import Database

#: Repeated changes of the same field (a slider) within this time are one history entry (seconds).
MERGE_WINDOW = 1.5
BASE_VERSION = "Base"
_ID = re.compile(r"[0-9a-z][0-9a-z-]{0,59}")


def fold(text: str) -> str:
    """For searching and comparing names: ignores case, accents and full-width or half-width forms. The voicing marks of
    kana (combining class 8) stay, because they make a different letter."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(text or "")) if unicodedata.combining(c) in (0, 8))
    return unicodedata.normalize("NFC", plain.casefold())


def now_iso() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def clean_name(name: Any) -> str:
    return " ".join(str(name or "").split())


@dataclass
class Version:
    """The unit of generation: a complete workflow + base prompt. full_name is unique and the default prefix."""

    id: str
    name: str
    full_name: str
    base_prompt: str
    prompt_node: str
    prompt_field: str
    workflow: dict[str, Any]
    source: str = ""
    created: str = ""
    updated: str = ""
    #: Prefixes used before: earlier images still count for this variant after a rename.
    old_prefixes: list[str] = field(default_factory=list)

    _MAP = (("id", "id"), ("name", "name"), ("full_name", "full_name"), ("base_prompt", "base_prompt"),
            ("prompt_node", "prompt_node"), ("prompt_field", "prompt_field"), ("source", "source"),
            ("created", "created"), ("updated", "updated"), ("old_prefixes", "old_prefixes"),
            ("workflow", "workflow"))

    def to_dict(self) -> dict[str, Any]:
        return {key: copy.deepcopy(getattr(self, attr)) for key, attr in self._MAP}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Version":
        return cls(**{attr: copy.deepcopy(data[key]) for key, attr in cls._MAP if key in data})

    @property
    def params(self) -> dict[str, Any]:
        return wf.read_params(self.workflow)

    @property
    def family(self) -> str:
        return wf.family(self.workflow)

    @property
    def prefix(self) -> str:
        return str(self.params.get("prefix") or "")


# --- Difference between two variants ------------------------------------------------------------


def lora_label(name: Any, strength: Any) -> str:
    try:
        return f"{library.stem(str(name))} ({float(strength):g})"
    except (TypeError, ValueError):
        return library.stem(str(name))


def _loras(p: dict[str, Any], full: bool = False) -> str:
    rows = p.get("loras") or []
    return ", ".join(f"{l['name']} ({l['strength']:g})" if full else lora_label(l["name"], l["strength"])
                     for l in rows) or _("(none)")


def version_diff(old: Version, new: Version) -> list[dict[str, str]]:
    """old -> new differences, ready to show: [{field, old, new}]."""
    a, b = old.params, new.params
    rows: list[dict[str, str]] = []

    def add(label: str, before: Any, after: Any) -> None:
        if before != after:
            rows.append({"field": label, "old": "" if before is None else str(before),
                         "new": "" if after is None else str(after)})

    def size(p: dict[str, Any]) -> str | None:
        return f"{p['width']}x{p['height']}" if "width" in p and "height" in p else None

    add(_("Name"), old.full_name, new.full_name)
    if old.full_name == new.full_name:
        add(_("Variant name"), old.name, new.name)
    add(_("Base prompt"), old.base_prompt, new.base_prompt)
    add(_("Negative prompt"), a.get("negative"), b.get("negative"))
    add(_("Model"), a.get("checkpoint"), b.get("checkpoint"))
    add(_("Size"), size(a), size(b))
    for key, label in (("steps", _("Steps")), ("cfg", _("CFG")), ("sampler", _("Sampler")), ("scheduler", _("Scheduler")),
                       ("clip_skip", _("Clip skip"))):
        add(label, a.get(key), b.get(key))
    if a.get("loras") != b.get("loras"):
        same = _loras(a) == _loras(b)          # only the folder changed: show the full path
        add(_("LoRAs"), _loras(a, same), _loras(b, same))
    add(_("File name"), a.get("prefix"), b.get("prefix"))
    if not rows and (old.workflow, old.prompt_node, old.prompt_field) != (new.workflow, new.prompt_node, new.prompt_field):
        rows.append({"field": _("Workflow"), "old": "", "new": _("another detail")})
    return rows


def document_diff(old: dict[str, Any] | None, new: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Differences between two states of a character; rows per variant."""
    if old is None or new is None:
        return []
    rows: list[dict[str, Any]] = []

    def add(label: str, before: Any, after: Any, version: str = "") -> None:
        if before != after:
            rows.append({"variant": version, "field": label, "old": str(before), "new": str(after)})

    add(_("Character name"), old["name"], new["name"])
    add(_("Series"), old.get("series") or _("(from the folder)"), new.get("series") or _("(from the folder)"))
    add(_("Favorite"), _("yes") if old.get("favorite") else _("no"), _("yes") if new.get("favorite") else _("no"))
    add(_("Note"), old.get("note") or "", new.get("note") or "")
    add(_("Agent note"), old.get("llm_note") or "", new.get("llm_note") or "")
    before, after = ({v["id"]: v for v in d["variants"]} for d in (old, new))
    if old.get("default") != new.get("default") and new.get("default") in after and old.get("default") in after:
        add(_("Default variant"), after[old["default"]]["name"], after[new["default"]]["name"])
    for vid, data in after.items():
        if vid not in before:
            add(_("Variant"), "", _("{name} added", name=data["name"]), data["name"])
        else:
            rows += [{"variant": data["name"], **row}
                     for row in version_diff(Version.from_dict(before[vid]), Version.from_dict(data))]
    for vid, data in before.items():
        if vid not in after:
            add(_("Variant"), data["name"], _("removed"), data["name"])
    return rows


def _pack(doc: dict[str, Any] | None) -> bytes | None:
    return None if doc is None else zlib.compress(json.dumps(doc, ensure_ascii=False).encode("utf-8"), 6)


def _unpack(raw: bytes | None) -> dict[str, Any] | None:
    return None if raw is None else json.loads(zlib.decompress(raw))


Change = tuple[str, dict[str, Any] | None, dict[str, Any] | None]       # (character id, before, after)


class Characters:
    def __init__(self, db: Database, folder: Path, events: Events) -> None:
        self.db, self.folder, self.events = db, folder, events
        self.lock = OrderedLock("character")
        self._docs: dict[str, dict[str, Any]] = {}
        #: Unreadable files: character id -> "locked" | "corrupt".
        self._broken: dict[str, str] = {}
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("*.json"):
            self._read(path)
        self._finish_interrupted()

    def _read(self, path: Path) -> bool:
        self._broken.pop(path.stem, None)
        try:
            doc = fileio.load_json(path)
            if not self._valid(doc) or doc["id"] != path.stem:
                raise ValueError
        except FileNotFoundError:
            return False
        except OSError:
            self._broken[path.stem] = "locked"
        except (ValueError, TypeError, AttributeError):
            self._broken[path.stem] = "corrupt"
        else:
            self._docs[doc["id"]] = doc
        return path.stem in self._docs

    @staticmethod
    def _valid(doc: Any) -> bool:
        return (isinstance(doc, dict) and bool(doc.get("id")) and isinstance(doc.get("variants"), list)
                and bool(doc["variants"]) and all(isinstance(v.get("workflow"), dict) for v in doc["variants"]))

    def _finish_interrupted(self) -> None:
        """Only if the character has not changed since: a half-written row never overwrites something saved later."""
        for row in self.db.all("SELECT id, undo FROM history WHERE ok=0 ORDER BY id"):
            for item in self.db.all("SELECT * FROM history_item WHERE history_id=?", row["id"]):
                char_id = item["character_id"]
                source, target = (_unpack(item[side]) for side in (("after", "before") if row["undo"] else ("before", "after")))
                now = self._docs.get(char_id)
                later = self.db.value("SELECT 1 FROM history_item WHERE character_id=? AND history_id>? LIMIT 1", char_id, row["id"])
                # In a merged entry (a slider) the file is in between: neither before nor after, but older than after.
                between = (not row["undo"] and now is not None and target is not None
                           and source is not None and source.get("updated", "") < now.get("updated", "") < target.get("updated", ""))
                if char_id not in self._broken and not later and (now == source or between):
                    self._put(char_id, target)
            self.db.run("UPDATE history SET ok=1 WHERE id=?", row["id"])

    # --- Broken files ----------------------------------------------------------------------

    def broken(self) -> list[dict[str, Any]]:
        """Unreadable characters: {id, name, reason, recoverable}."""
        reasons = {"locked": _("The file cannot be read because another program is using it."), "corrupt": _("The file is corrupt.")}
        with self.lock:
            out = []
            for char_id, reason in self._broken.items():
                known = self._last_known(char_id)
                name = known["name"] if known else self.db.value(
                    "SELECT name FROM history_item WHERE character_id=? ORDER BY history_id DESC LIMIT 1", char_id)
                out.append({"id": char_id, "name": name or f"{char_id}.json", "reason": reasons[reason], "recoverable": known is not None})
            return sorted(out, key=lambda b: fold(b["name"]))

    def _last_known(self, char_id: str) -> dict[str, Any] | None:
        """The character's last state according to the history."""
        last = self.db.one("SELECT o.after FROM history_item o JOIN history g ON g.id=o.history_id "
                           "WHERE o.character_id=? AND g.undo=0 ORDER BY g.id DESC LIMIT 1", char_id)
        if last is not None:
            return _unpack(last["after"])
        first = self.db.one("SELECT before FROM history_item WHERE character_id=? ORDER BY history_id LIMIT 1", char_id)
        return _unpack(first["before"]) if first else None

    def recover(self, char_id: str) -> str:
        """Brings back a broken character: the file itself if it can be read again, otherwise its last state in the history."""
        with self.lock:
            if char_id not in self._broken:
                raise NotFound(_("The broken character was not found."), _("It may already be back."))
            path = self.folder / f"{char_id}.json"
            if not self._read(path):
                doc = self._last_known(char_id)
                if doc is None:
                    raise AppError(_("This character's history has no state to return to."),
                                   _("Restore a backup in Settings > Backup."))
                self._check_restored([(char_id, doc)])
                if path.exists():               # the corrupt file is kept next to the new one
                    try:
                        path.rename(fileio.free_path(path.with_name(f"{path.name}.broken-{datetime.now():%Y%m%d-%H%M%S}")))
                    except OSError as exc:
                        self._read(path)
                        raise fileio.write_error(path, exc) from exc
                self._put(char_id, doc)
                self._broken.pop(char_id, None)
            name = self._docs[char_id]["name"]
        self.events.emit("characters", ids=[char_id], history=0)
        return name

    def _put(self, char_id: str, doc: dict[str, Any] | None) -> None:
        path = self.folder / f"{char_id}.json"
        if doc is None:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                raise fileio.write_error(path, exc) from exc
            self._docs.pop(char_id, None)
            self._broken.pop(char_id, None)
        else:
            fileio.write_json(path, doc)
            self._docs[char_id] = doc

    # --- Reading ---------------------------------------------------------------------------

    def all(self) -> list[dict[str, Any]]:
        """Documents by name. Read only; use get() to change one."""
        with self.lock:
            return sorted(self._docs.values(), key=lambda d: fold(d["name"]))

    def get(self, char_id: str) -> dict[str, Any]:
        with self.lock:
            doc = self._docs.get(char_id)
            if doc is None:
                raise NotFound(_("Character not found."), _("It may have been deleted; you can bring it back from the history."))
            return copy.deepcopy(doc)

    def versions(self) -> list[tuple[dict[str, Any], Version]]:
        with self.lock:
            return [(doc, Version.from_dict(v)) for doc in self.all() for v in doc["variants"]]

    def version(self, version_id: str) -> tuple[dict[str, Any], Version]:
        with self.lock:
            for doc in self._docs.values():
                for v in doc["variants"]:
                    if v["id"] == version_id:
                        return copy.deepcopy(doc), Version.from_dict(v)
        raise NotFound(_("Variant not found."), _("It may have been deleted; you can bring it back from the history."))

    def find(self, query: str) -> tuple[dict[str, Any], Version]:
        """By id, character name (its default variant), full name ("Alice + Artstyle"), "Character/Variant" or a part
        that matches only one. Case and accents are ignored."""
        text = clean_name(query)
        if not text:
            raise AppError(_("No character is given."))
        key = fold(text)
        with self.lock:
            pairs = [(doc, v) for doc in self.all() for v in doc["variants"]]

            def default(doc: dict[str, Any]) -> dict[str, Any]:
                return next((v for v in doc["variants"] if v["id"] == doc.get("default")), doc["variants"][0])

            found = [(d, v) for d, v in pairs if v["id"] == text]
            found = found or [(d, default(d)) for d in self._docs.values() if d["id"] == text]
            found = found or [(d, default(d)) for d in self.all() if fold(d["name"]) == key]
            found = found or [(d, v) for d, v in pairs if fold(v["full_name"]) == key]
            found = found or [(d, v) for d, v in pairs if fold(f"{d['name']}/{v['name']}") == key.replace(" / ", "/")]
            found = found or [(d, v) for d, v in pairs if key in fold(v["full_name"])]
            if len(found) == 1:
                return copy.deepcopy(found[0][0]), Version.from_dict(found[0][1])
            if found:
                names = [v["full_name"] for _, v in found]
                shown = ", ".join(names[:12]) + (f" (+{len(names) - 12})" if len(names) > 12 else "")
                raise AppError(_("'{text}' matches more than one variant: {names}. Write the full name.", text=text, names=shown),
                               code="uncertain")
        raise NotFound(_("Character not found: {name}", name=text))

    def series(self) -> dict[str, str]:
        """Character id -> series. The one written by hand; otherwise the top folder of the character's own LoRA. That is
        the LoRA used by the fewest variants (helper and style LoRAs are shared), on a tie the last one in the chain."""
        with self.lock:
            chains = {doc["id"]: [[l["name"] for l in Version.from_dict(v).params.get("loras", [])]
                                  for v in doc["variants"]] for doc in self._docs.values()}
            usage: dict[str, int] = {}
            for lists in chains.values():
                for name in {n for chain in lists for n in chain}:
                    usage[name] = usage.get(name, 0) + 1
            out = {}
            for char_id, lists in chains.items():
                own = None
                for name in (n for chain in lists for n in chain if not library.is_style(n)):
                    if own is None or usage[name] <= usage[own]:
                        own = name
                parts = library.folder_parts(own) if own else []
                out[char_id] = self._docs[char_id].get("series") or (parts[0] if parts else "")
            return out

    def prefixes(self) -> dict[str, tuple[str, str]]:
        """File name prefix (lower case) -> (character, variant). A current prefix wins over old ones."""
        out: dict[str, tuple[str, str]] = {}
        pairs = self.versions()
        for doc, v in pairs:
            if v.prefix:
                out[v.prefix.lower()] = (doc["id"], v.id)
        for doc, v in pairs:
            for old in v.old_prefixes:
                out.setdefault(old.lower(), (doc["id"], v.id))
        return out

    def _names(self, except_ids: Iterable[str] = ()) -> set[str]:
        skip = set(except_ids)
        return {fold(v["full_name"]) for d in self._docs.values() for v in d["variants"] if v["id"] not in skip}

    def check_name(self, name: Any, except_id: str = "") -> str:
        text = clean_name(name)
        if not text:
            raise AppError(_("The name cannot be empty."))
        if len(text) > 100:
            raise AppError(_("The name can have at most 100 characters."), _("It has {n} now; shorten it.", n=len(text)), "long")
        if fold(text) in self._names([except_id]):
            raise AppError(_("The name '{name}' is already used.", name=text), _("Choose another name."), "name_exists")
        return text

    def free_name(self, name: str) -> str:
        taken, candidate, number = self._names(), clean_name(name), 1
        while fold(candidate) in taken:
            number += 1
            candidate = f"{clean_name(name)} {number}"
        return candidate

    # --- Writing ---------------------------------------------------------------------------

    def commit(self, changes: list[Change], kind: str, summary: str, source: str, key: str = "") -> int:
        """Writes the changes as one history entry and returns its id."""
        changes = [c for c in changes if c[1] != c[2]]
        if not changes:
            return 0
        with self.lock:
            entry = self._merge_target(changes, source, key)
            cancel = self._cancel_merge(entry) if entry else None
            with self.db.write() as c:
                if entry:
                    c.execute("UPDATE history SET time=?, summary=?, ok=0 WHERE id=?", (time.time(), summary, entry))
                    for char_id, _, after in changes:
                        c.execute("UPDATE history_item SET after=? WHERE history_id=? AND character_id=?",
                                  (_pack(after), entry, char_id))
                else:
                    redo = [r["id"] for r in c.execute("SELECT id FROM history WHERE undo=1")]
                    c.execute("UPDATE history SET undo=2 WHERE undo=1")      # a new change ends the redo chain
                    entry = c.execute("INSERT INTO history(time,source,kind,summary,key) VALUES(?,?,?,?,?)",
                                      (time.time(), source, kind, summary, key)).lastrowid
                    for char_id, before, after in changes:
                        c.execute("INSERT INTO history_item VALUES(?,?,?,?,?)",
                                  (entry, char_id, (after or before or {})["name"], _pack(before), _pack(after)))
                    cancel = self._cancel_new(entry, redo)
            self._write(entry, [(i, after) for i, _, after in changes], cancel)
        self.events.emit("characters", ids=[c[0] for c in changes], history=entry)
        return int(entry)

    def _merge_target(self, changes: list[Change], source: str, key: str) -> int | None:
        if not key:
            return None
        last = self.db.one("SELECT * FROM history ORDER BY id DESC LIMIT 1")
        if not last or last["key"] != key or last["source"] != source or last["undo"] \
                or time.time() - last["time"] > MERGE_WINDOW:
            return None
        ids = {r["character_id"] for r in self.db.all("SELECT character_id FROM history_item WHERE history_id=?", last["id"])}
        return last["id"] if ids == {c[0] for c in changes} else None

    def _cancel_new(self, entry: int, redo: list[int]) -> Callable[[], None]:
        def cancel() -> None:
            with self.db.write() as c:
                c.execute("DELETE FROM history WHERE id=?", (entry,))
                c.execute("DELETE FROM history_item WHERE history_id=?", (entry,))
                c.executemany("UPDATE history SET undo=1 WHERE id=?", [(i,) for i in redo])
        return cancel

    def _cancel_merge(self, entry: int) -> Callable[[], None]:
        row = self.db.one("SELECT time, summary FROM history WHERE id=?", entry)
        items = [(r["after"], entry, r["character_id"]) for r in self.db.all("SELECT * FROM history_item WHERE history_id=?", entry)]

        def cancel() -> None:
            with self.db.write() as c:
                c.execute("UPDATE history SET time=?, summary=?, ok=1 WHERE id=?", (row["time"], row["summary"], entry))
                c.executemany("UPDATE history_item SET after=? WHERE history_id=? AND character_id=?", items)
        return cancel

    def _write(self, entry: int, docs: list[tuple[str, dict[str, Any] | None]], cancel: Callable[[], None]) -> None:
        """Writes the files. If one fails, the written ones and the history go back: the screen, the disk and the history
        always agree."""
        written: list[tuple[str, dict[str, Any] | None]] = []
        try:
            for char_id, doc in docs:
                before = self._docs.get(char_id)
                self._put(char_id, doc)
                written.append((char_id, before))
        except Exception:
            stuck = 0
            for char_id, before in reversed(written):
                try:
                    self._put(char_id, before)
                except AppError:
                    stuck += 1
            if not stuck:
                cancel()
            else:               # some files could not go forward or back: the history entry stays as a way back
                self.db.run("UPDATE history SET ok=1 WHERE id=?", entry)
            raise
        self.db.run("UPDATE history SET ok=1 WHERE id=?", entry)

    def edit_versions(self, edits: dict[str, Version], kind: str, summary: str, source: str, key: str = "") -> int:
        """Writes the variants' new states (one history entry, even across characters)."""
        with self.lock:
            changes: list[Change] = []
            for char_id in {self.version(vid)[0]["id"] for vid in edits}:
                before = self.get(char_id)
                after = copy.deepcopy(before)
                for i, data in enumerate(after["variants"]):
                    new = edits.get(data["id"])
                    if new is None:
                        continue
                    old = Version.from_dict(data)
                    if old.prefix and new.prefix.lower() != old.prefix.lower():
                        new.old_prefixes = [p for p in dict.fromkeys([*new.old_prefixes, old.prefix]) if p != new.prefix]
                    if new.to_dict() != data:
                        new.updated = now_iso()
                        after["variants"][i] = new.to_dict()
                if after != before:
                    after["updated"] = now_iso()
                changes.append((char_id, before, after))
            return self.commit(changes, kind, summary, source, key)

    def create(self, version: Version, source: str, name: str = "", char_id: str = "", save: bool = True,
               note: str = "") -> tuple[dict[str, Any], Version]:
        """A new character (or a new variant of char_id if given). save=False only checks."""
        with self.lock:
            version.full_name = self.check_name(version.full_name)
            wf.validate(version.workflow)
            wf.get_text(version.workflow, version.prompt_node, version.prompt_field)
            version.id = version.id or new_id()
            version.created = version.updated = now_iso()
            version.base_prompt = version.base_prompt.strip()
            if char_id:
                before = self.get(char_id)
                doc = copy.deepcopy(before)
                version.name = self.free_version_name(doc, version.name or "2")
                doc["variants"].append(version.to_dict())
                doc["updated"] = now_iso()
            else:
                before = None
                version.name = version.name or BASE_VERSION
                doc = {"schema": 1, "id": new_id(), "name": clean_name(name) or version.full_name, "series": None,
                       "favorite": False, "note": note, "default": version.id, "created": now_iso(),
                       "updated": now_iso(), "variants": [version.to_dict()]}
            if save:
                self.commit([(doc["id"], before, doc)], "add", _("{name} added", name=version.full_name), source)
            return doc, version

    @staticmethod
    def free_version_name(doc: dict[str, Any], wanted: str) -> str:
        taken = {fold(v["name"]) for v in doc["variants"]}
        name, number = clean_name(wanted), 2
        while fold(name) in taken:
            name, number = (f"{clean_name(wanted)} {number}" if not wanted.isdigit() else str(number + 1)), number + 1
        return name

    def update_character(self, char_id: str, source: str, **fields: Any) -> int:
        """name, series, favorite, note_, llm_note, default. A new name also carries over to the variants' full names and
        to the prefixes that were not customized."""
        with self.lock:
            before = self.get(char_id)
            doc = copy.deepcopy(before)
            if fields.get("name") is not None:
                name = clean_name(fields["name"])
                if not name:
                    raise AppError(_("The name cannot be empty."))
                for i, data in enumerate(doc["variants"]):
                    v = Version.from_dict(data)
                    if v.full_name == before["name"] or v.full_name.startswith(before["name"] + " "):
                        full = self.check_name(name + v.full_name[len(before["name"]):], v.id)
                        rename(v, full)
                        doc["variants"][i] = v.to_dict()
                doc["name"] = name
            if fields.get("default") is not None:
                if fields["default"] not in {v["id"] for v in doc["variants"]}:
                    raise AppError(_("The default variant does not belong to this character."))
                doc["default"] = fields["default"]
            if "series" in fields:
                doc["series"] = clean_name(fields["series"]) or None
            if fields.get("favorite") is not None:
                doc["favorite"] = bool(fields["favorite"])
            if fields.get("note_") is not None:
                doc["note"] = str(fields["note_"])
            if fields.get("llm_note") is not None and fields["llm_note"].strip() != doc.get("llm_note", ""):
                doc["llm_note"] = fields["llm_note"].strip()
            if doc == before:
                return 0
            doc["updated"] = now_iso()
            rows = document_diff(before, doc)
            text = f"{doc['name']}: " + ", ".join(dict.fromkeys(r["field"] for r in rows))
            return self.commit([(char_id, before, doc)], "edit", text, source, f"k:{char_id}:{','.join(sorted(fields))}")

    def delete(self, version_ids: Iterable[str], source: str) -> int:
        """Deletes variants; a character with none left goes too. The history can bring them back."""
        with self.lock:
            wanted = set(version_ids)
            changes: list[Change] = []
            names = []
            for doc in self.all():
                gone = [v for v in doc["variants"] if v["id"] in wanted]
                if not gone:
                    continue
                names += [v["full_name"] for v in gone]
                after = copy.deepcopy(doc)
                after["variants"] = [v for v in after["variants"] if v["id"] not in wanted]
                if after["variants"] and after["default"] in wanted:
                    after["default"] = after["variants"][0]["id"]
                changes.append((doc["id"], copy.deepcopy(doc), after if after["variants"] else None))
            if not changes:
                raise NotFound(_("There is nothing to delete."))
            text = _("{name} deleted", name=names[0]) if len(names) == 1 else n_(len(names), "{n} variant deleted", "{n} variants deleted")
            return self.commit(changes, "delete", text, source)

    def merge(self, target_id: str, char_ids: list[str], source: str) -> int:
        """Moves other characters' variants to the target. Workflow, full name and prefix stay the same."""
        with self.lock:
            before = self.get(target_id)
            doc = copy.deepcopy(before)
            changes: list[Change] = []
            for char_id in dict.fromkeys(char_ids):
                if char_id == target_id:
                    continue
                other = self.get(char_id)
                for v in other["variants"]:
                    moved = copy.deepcopy(v)
                    name = v["name"] if v["name"] != BASE_VERSION else suggest_version_name(doc["name"], v["full_name"])
                    moved["name"] = self.free_version_name(doc, name)
                    doc["variants"].append(moved)
                doc["favorite"] = doc["favorite"] or other.get("favorite", False)
                for key in ("note", "llm_note"):
                    if other.get(key) and other[key] not in (doc.get(key) or ""):
                        doc[key] = "\n".join(x for x in (doc.get(key), other[key]) if x)
                changes.append((char_id, other, None))
            if not changes:
                raise AppError(_("Pick another character to merge."))
            doc["updated"] = now_iso()
            return self.commit([(target_id, before, doc), *changes], "merge",
                               n_(len(changes), "{name}: {n} character merged", "{name}: {n} characters merged", name=doc["name"]), source)

    def split(self, version_ids: list[str], name: str, source: str) -> str:
        """Splits variants off into a separate character and returns its id."""
        with self.lock:
            owner = self.version(version_ids[0])[0] if version_ids else None
            if owner is None:
                raise AppError(_("No variant is selected to split off."))
            moved = [v for v in owner["variants"] if v["id"] in set(version_ids)]
            rest = [v for v in owner["variants"] if v["id"] not in set(version_ids)]
            if not rest:
                raise AppError(_("Not all variants of a character can be split off."), _("At least one variant has to stay."))
            if len(moved) != len(set(version_ids)):
                raise AppError(_("The variants to split off must belong to the same character."))
            after = {**owner, "variants": rest, "updated": now_iso()}
            if after["default"] not in {v["id"] for v in rest}:
                after["default"] = rest[0]["id"]
            if len(moved) == 1:
                moved[0]["name"] = BASE_VERSION
            doc = {**copy.deepcopy(owner), "id": new_id(), "name": clean_name(name) or moved[0]["full_name"], "note": "",
                   "default": moved[0]["id"], "variants": moved, "created": now_iso(), "updated": now_iso()}
            self.commit([(owner["id"], self.get(owner["id"]), after), (doc["id"], None, doc)], "split",
                        n_(len(moved), "{name}: {n} variant split off", "{name}: {n} variants split off", name=owner["name"]), source)
            return doc["id"]

    # --- History ---------------------------------------------------------------------------

    def history(self, char_id: str = "", before: float = 0, limit: int = 50, details: bool = True) -> list[dict[str, Any]]:
        where, args = ["1=1"], []
        if char_id:
            where.append("id IN (SELECT history_id FROM history_item WHERE character_id=?)")
            args.append(char_id)
        if before:
            where.append("time<?")
            args.append(before)
        rows = self.db.all(f"SELECT * FROM history WHERE {' AND '.join(where)} ORDER BY time DESC, id DESC LIMIT ?", *args, limit)
        out = []
        for row in rows:
            items = self.db.all("SELECT * FROM history_item WHERE history_id=?" + (" AND character_id=?" if char_id else ""),
                                *((row["id"], char_id) if char_id else (row["id"],)))
            out.append({"id": row["id"], "time": row["time"], "source": row["source"], "kind": row["kind"],
                        "summary": row["summary"], "undone": row["undo"] > 0,
                        "characters": [{"id": i["character_id"], "name": i["name"], "before_exists": i["before"] is not None,
                                         "after_exists": i["after"] is not None,
                                         "diffs": document_diff(_unpack(i["before"]), _unpack(i["after"]))
                                         if details and len(items) <= 20 else []} for i in items]})
        return out

    def last_entry(self, char_id: str, kind: str) -> int:
        """The character's last history entry of this kind."""
        return self.db.value("SELECT MAX(g.id) FROM history g JOIN history_item o ON o.history_id=g.id WHERE o.character_id=? AND g.kind=?",
                             char_id, kind) or 0

    def undo_state(self) -> dict[str, Any]:
        """What Ctrl+Z and Ctrl+Shift+Z would do."""
        undo = self.db.one("SELECT summary FROM history WHERE undo=0 AND source='user' ORDER BY id DESC LIMIT 1")
        redo = self.db.one("SELECT summary FROM history WHERE undo=1 ORDER BY id LIMIT 1")
        return {"undo": undo["summary"] if undo else None, "redo": redo["summary"] if redo else None}

    def step(self, forward: bool) -> dict[str, Any]:
        """Undo (forward=False) or redo. Only the user's own changes; if another change (agent, import) came in between,
        it is not overwritten."""
        with self.lock:
            row = self.db.one("SELECT * FROM history WHERE undo=1 ORDER BY id LIMIT 1" if forward else
                              "SELECT * FROM history WHERE undo=0 AND source='user' ORDER BY id DESC LIMIT 1")
            if row is None:
                raise AppError(_("There is nothing to redo.") if forward else _("There is nothing to undo."), code="empty")
            return self._flip(row, forward)

    def undo(self, entry: int) -> dict[str, Any]:
        """Undoes only this change (the "Undo" in a notice); other changes made since do not matter."""
        with self.lock:
            row = self.db.one("SELECT * FROM history WHERE id=? AND undo=0 AND source='user'", entry)
            if row is None:
                raise AppError(_("This change is already undone."), _("You can return to any state from the character's history."), "empty")
            return self._flip(row, False)

    def _flip(self, row: Any, forward: bool) -> dict[str, Any]:
        with self.lock:
            items = self.db.all("SELECT * FROM history_item WHERE history_id=?", row["id"])
            here, there = ("before", "after") if forward else ("after", "before")
            for item in items:
                if self._docs.get(item["character_id"]) != _unpack(item[here]):
                    raise AppError(_("{name} was changed by something else since, so this cannot be undone.", name=item["name"]),
                                    _("Return to the state you want from the character's history."), "conflict")
            docs = [(i["character_id"], _unpack(i[there])) for i in items]
            self._check_restored(docs)
            self.db.run("UPDATE history SET undo=?, ok=0 WHERE id=?", 0 if forward else 1, row["id"])
            self._write(row["id"], docs, lambda: self.db.run("UPDATE history SET undo=?, ok=1 WHERE id=?", row["undo"], row["id"]))
        self.events.emit("characters", ids=[d[0] for d in docs], history=row["id"])
        return {"history": row["id"], "summary": row["summary"], "characters": [d[0] for d in docs]}

    def _check_restored(self, docs: list[tuple[str, dict[str, Any] | None]]) -> None:
        """A returning name that is now used by another character gets "(restored)" at the end."""
        ids = {d[0] for d in docs}
        taken = {fold(v["full_name"]) for d in self._docs.values() if d["id"] not in ids for v in d["variants"]}
        for _id, doc in docs:
            for v in (doc or {}).get("variants", []):
                name, number = v["full_name"], 1
                while fold(v["full_name"]) in taken:
                    v["full_name"] = _("{name} (restored)", name=name) if number == 1 else _("{name} (restored {n})", name=name, n=number)
                    number += 1
                taken.add(fold(v["full_name"]))

    def restore(self, entry: int, side: str, source: str, char_ids: list[str] | None = None) -> int:
        """Returns to the state before or after a history entry. This is written to the history as well."""
        with self.lock:
            items = [i for i in self.db.all("SELECT * FROM history_item WHERE history_id=?", entry)
                     if not char_ids or i["character_id"] in char_ids]
            if not items:
                raise NotFound(_("This history entry does not exist."))
            docs = [(i["character_id"], _unpack(i[side])) for i in items]
            if any(doc is None for _, doc in docs):
                raise AppError(_("The character did not exist in that state, so there is nothing to return to."),
                               _("Pick the other side of the entry."))
            self._check_restored(docs)
            changes: list[Change] = []
            for char_id, doc in docs:
                changes.append((char_id, copy.deepcopy(self._docs.get(char_id)), doc))
            names = [i["name"] for i in items]
            text = _("{name} returned to an earlier state", name=names[0]) if len(names) == 1 else n_(
                len(names), "{n} character returned to an earlier state", "{n} characters returned to an earlier state")
            return self.commit(changes, "restore", text, source)


def rename(v: Version, full_name: str) -> None:
    """Changes the full name; the prefix follows if it equals the name (not customized)."""
    if v.prefix and v.prefix == wf.default_prefix(v.full_name):
        old = v.prefix
        wf.set_param(v.workflow, "prefix", wf.default_prefix(full_name))
        if v.prefix.lower() != old.lower():
            v.old_prefixes = [p for p in dict.fromkeys([*v.old_prefixes, old]) if p != v.prefix]
    v.full_name = full_name


def suggest_version_name(char_name: str, full_name: str) -> str:
    """When merging: "Alice 2" joining "Alice" -> "2", "Alice + Artstyle" -> "Artstyle"."""
    text = full_name
    if fold(text).startswith(fold(char_name)):
        text = text[len(char_name):]
    return " ".join(text.replace("+", " ").replace("(", " ").replace(")", " ").split()) or "2"
