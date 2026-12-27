"""Output index: the images in ComfyUI's output folder (recent generations, counts, gallery).

Folders are read incrementally by modification time; prompt and seed are read from the PNGs in the background while
nothing is generating. Originals are never touched, except for favorites (FAV in the file name). Thumbnails are a
cache that can be deleted.

Image reference ("image"): "sub/name.png" relative to the output folder; a temporary output is "~temp/name.png".
"""

from __future__ import annotations

import difflib
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image

from img2agent import AppError, NotFound, fileio, models, prompts
from img2agent import workflow as wf
from img2agent.characters import fold
from img2agent.database import search_terms
from img2agent.i18n import _

if TYPE_CHECKING:
    from img2agent.engine import Engine

log = logging.getLogger("engine")
FAV = "FAV"
TEMP = "~temp/"
_COUNTED = re.compile(r"^(.*)_\d+_(?:FAV)?\.png$", re.IGNORECASE)
_UPSCALED = re.compile(r"^(.*)_\d+_(?:FAV)? Upscale(?: Hires| Face)?$", re.IGNORECASE)
SIZES = (128, 256, 512, 1024, 1536)
_READ = "width, height, seed, prompt"
READ_BATCH = 40
#: Epoch tests, and grids whose rows are the user's saved test prompts.
_TESTS = ("SELECT file FROM cells WHERE grid LIKE 'e:%' OR grid IN "
          "(SELECT id FROM grids WHERE definition LIKE '%\"test_prompts\":[%')")
_LLM_JOBS = "SELECT o.file FROM job_items o JOIN jobs i ON i.id=o.job_id WHERE i.source LIKE 'llm%' AND o.file<>''"


def parse_name(name: str) -> tuple[str, bool]:
    """(prefix in lower case, is it an upscale). The prefix is empty for a file the app did not name."""
    match = _COUNTED.match(name)
    if not match:
        return "", False
    up = _UPSCALED.match(match.group(1))
    return (up.group(1).lower(), True) if up else (match.group(1).lower(), False)


def is_fav(name: str) -> bool:
    return Path(name).stem.endswith(FAV)


def fav_twin(name: str) -> str:
    path = Path(name)
    return (path.stem[: -len(FAV)] if path.stem.endswith(FAV) else path.stem + FAV) + path.suffix


def loose(name: str) -> str:
    """The name without spelling differences: spaces, underscores, case, FAV and extension."""
    stem = re.sub(r"\.png$", "", name, flags=re.IGNORECASE)
    return " ".join(fold(re.sub(r"[_\s]+", " ", stem.removesuffix(FAV))).split())


def natural(text: str) -> list[tuple[int, int, str]]:
    """"old era 2" comes before "old era 10"."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, fold(p)) for p in re.split(r"(\d+)", text) if p]


def split_ref(ref: str) -> tuple[str, str, str]:
    """"sub/name.png" -> (place, subfolder, name). A path that leaves the folder is refused."""
    text, place = str(ref or ""), "output"
    if text.startswith(TEMP):
        text, place = text[len(TEMP):], "temp"
    parts = text.replace("\\", "/").split("/")
    if not text or any(p in ("", ".", "..") for p in parts) or ":" in text or "\0" in text:
        raise AppError(_("Invalid image name."))
    return place, "/".join(parts[:-1]), parts[-1]


def make_ref(name: str, sub: str = "", place: str = "output") -> str:
    if not name:
        return ""
    return (TEMP if place == "temp" else "") + (f"{sub}/{name}" if sub else name).replace("\\", "/")


def read_metadata(source: Path | bytes) -> tuple[str, int | None]:
    try:
        flow = wf.extract_from_png(source if isinstance(source, bytes) else str(source))
        node = wf.detect(flow).prompt_node
        return (node.text if node else ""), wf.read_seed(flow)
    except (AppError, OSError):
        return "", None


def read_settings(path: Path) -> dict[str, Any]:
    """The settings the image was made with; fields that cannot be read are left out."""
    try:
        params = wf.read_params(wf.extract_from_png(str(path)))
    except (AppError, OSError):
        return {}
    names = {"checkpoint": "model", "steps": "steps", "cfg": "cfg", "sampler": "sampler", "scheduler": "scheduler"}
    return {ours: params[key] for key, ours in names.items() if params.get(key) is not None}


class Outputs:
    def __init__(self, m: "Engine", thumbs: Path) -> None:
        self.m, self.db, self.thumbs = m, m.db, thumbs
        self.scanning = False
        self._wake = threading.Event()
        self._closed = False
        self._scan_lock = threading.Lock()
        #: Images that left their place in this scan: (name, time, size) -> what was read from them.
        self._moved: dict[tuple[str, float, int], tuple[Any, ...]] = {}
        self._stats: dict[str, tuple[int, float]] | None = None
        self._thumb_gate = threading.Semaphore(3)
        self._thumb_writes = 0
        self._thread: threading.Thread | None = None

    # --- Folder ----------------------------------------------------------------------------

    def folder(self) -> Path:
        base = self.m.output_dir()
        if not base:
            raise AppError(_("The ComfyUI output folder is not known."),
                            _("It is found automatically once ComfyUI has been opened, or choose it in Settings."), "folder_missing")
        if not Path(base).is_dir():
            raise AppError(_("ComfyUI output folder not found: {path}", path=base), code="folder_missing")
        return Path(base)

    def locate(self, ref: str, forgive: bool = True) -> Path:
        """The image's file, also under its other name if it became a favorite. The extension is optional."""
        place, sub, name = split_ref(ref)
        if not Path(name).suffix:
            name += ".png"
        root = self.folder() if place == "output" else Path(self.m.comfy_base()) / "temp"
        for candidate in (name, fav_twin(name)):
            path = root / sub / candidate
            if path.is_file():
                return path
        if place == "output" and not sub:      # users sort their images into subfolders
            row = self.db.one("SELECT subfolder, name FROM outputs WHERE name IN (?,?) LIMIT 1", name, fav_twin(name))
            if row and (root / row["subfolder"] / row["name"]).is_file():
                return root / row["subfolder"] / row["name"]
        near = self._similar(name) if place == "output" and forgive else []
        if len(near) == 1 and loose(near[0][1]) == loose(name):
            return root / near[0][0] / near[0][1]
        raise NotFound(_("Image not found: {name}", name=name),
                       _("Closest: {names}", names=", ".join(own for _sub, own in near)) if near
                       else _("It may have been deleted from the output folder or moved."))

    def _similar(self, name: str) -> list[tuple[str, str]]:
        """The image that differs only in spaces, underscores or case; otherwise the closest names. Test images are not suggested."""
        wanted, root = loose(name), self.folder()
        rows = {(r["subfolder"], r["name"]): loose(r["name"]) for r in self.db.all("SELECT subfolder, name FROM outputs ORDER BY mtime DESC")}
        same = [k for k, text in rows.items() if text == wanted and (root / k[0] / k[1]).is_file()]
        if same:
            return same if len(same) == 1 else [k for k in same if self.llm_visible(k[1])][:4]
        close = difflib.get_close_matches(wanted, list(dict.fromkeys(rows.values()))[:5000], n=8, cutoff=0.75)
        return [k for text in close for k, own in rows.items() if own == text and self.llm_visible(k[1])][:4]

    def upscale_source(self, name: str) -> str:
        """The source of an upscaled image ("" = not one, or unknown): from the job record, otherwise from the file name."""
        if not parse_name(name)[1]:
            return ""
        row = self.db.one("SELECT input FROM job_items WHERE file IN (?,?) AND input<>'' LIMIT 1", name, fav_twin(name))
        original = str(row["input"])[13:] if row else re.sub(r" Upscale(?: Hires| Face)?_\d+_(?:FAV)?\.png$", "", name, flags=re.IGNORECASE) + ".png"
        try:
            return self.ref_of(self.locate(original, forgive=False))
        except AppError:
            return ""

    def ref_of(self, path: Path) -> str:
        return path.relative_to(self.folder()).as_posix()

    # --- Scan ------------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="output-dir", daemon=True)
        self._thread.start()

    def request_scan(self) -> None:
        self._wake.set()

    def close(self) -> None:
        self._closed = True
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            if self._closed:
                return
            if self.m.queue.busy:
                continue            # the queue wakes this up again when the job ends
            try:
                self.scanning = True
                changed = self.scan()
                while not self._closed and not self.m.queue.busy and self.read_pending():
                    changed = True
                    time.sleep(0.02)
            except AppError:
                changed = False
            except Exception:  # noqa: BLE001 - an index error does not stop the app
                log.exception("could not read the output folder")
                changed = False
            finally:
                self.scanning = False
            if changed:
                self.m.events.emit("outputs")

    def scan(self) -> bool:
        """Reads the folders that changed; True if anything is different."""
        with self._scan_lock:
            root = self.folder()
            known = {r["subfolder"]: r["mtime"] for r in self.db.all("SELECT * FROM output_folders")}
            seen: set[str] = set()
            changed = False
            self._moved.clear()
            stack = [""]
            while stack:
                sub = stack.pop()
                seen.add(sub)
                try:
                    stamp = (root / sub).stat().st_mtime_ns
                    if known.get(sub) == stamp:
                        # The list of subfolders did not change; walk the known ones.
                        head = f"{sub}/" if sub else ""
                        stack += [a for a in known if a and a.startswith(head) and "/" not in a[len(head):]]
                        continue
                    files, folders = self._list(root / sub)
                except OSError:
                    continue
                stack += [f"{sub}/{f}" if sub else f for f in folders]
                changed |= self._store(sub, files, stamp)      # changes already known, such as a favorite, are not announced
            gone = set(known) - seen
            if gone:
                changed = True
                with self.db.write() as c:
                    c.executemany("DELETE FROM outputs WHERE subfolder=?", [(g,) for g in gone])
                    c.executemany("DELETE FROM output_folders WHERE subfolder=?", [(g,) for g in gone])
            if changed:
                self._stats = None
            return changed

    @staticmethod
    def _list(folder: Path) -> tuple[dict[str, tuple[float, int]], list[str]]:
        files, folders = {}, []
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(entry.name)
                    elif entry.name.lower().endswith(".png"):
                        stat = entry.stat()
                        files[entry.name] = (stat.st_mtime, stat.st_size)
                except OSError:
                    continue
        return files, folders

    def _store(self, sub: str, files: dict[str, tuple[float, int]], stamp: int) -> bool:
        old = {r["name"]: r for r in self.db.all("SELECT name, mtime, size FROM outputs WHERE subfolder=?", sub)}
        new = [(n, t, s) for n, (t, s) in files.items() if n not in old or (old[n]["mtime"], old[n]["size"]) != (t, s)]
        gone = [n for n in old if n not in files]
        with self.db.write() as c:
            for name in gone:
                row = c.execute(f"SELECT {_READ}, mtime, size FROM outputs WHERE subfolder=? AND name=? AND indexed=1", (sub, name)).fetchone()
                if row:
                    self._moved[(name, row["mtime"], row["size"])] = tuple(row)[:4]
                c.execute("DELETE FROM outputs WHERE subfolder=? AND name=?", (sub, name))
            for name, mtime, size in new:
                prefix, up = parse_name(name)
                # An image moved to another folder does not have its prompt read again.
                known = self._moved.get((name, mtime, size)) or c.execute(
                    f"SELECT {_READ} FROM outputs WHERE name=? AND mtime=? AND size=? AND indexed=1 LIMIT 1", (name, mtime, size)).fetchone()
                c.execute(f"INSERT OR REPLACE INTO outputs(subfolder,name,mtime,size,prefix,fav,upscale,indexed,{_READ}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          (sub, name, mtime, size, prefix, is_fav(name), up, bool(known), *(known or (None,) * 4)))
            c.execute("INSERT OR REPLACE INTO output_folders VALUES(?,?)", (sub, stamp))
        return bool(new or gone)

    def read_pending(self, limit: int = READ_BATCH) -> bool:
        """Reads the newest images whose prompt and seed are not read yet; True if there may be more."""
        rows = self.db.all("SELECT subfolder, name FROM outputs WHERE indexed=0 ORDER BY mtime DESC LIMIT ?", limit)
        if not rows:
            return False
        root, found = self.folder(), []
        for row in rows:
            path, size = root / row["subfolder"] / row["name"], (None, None)
            prompt, seed = self._read(path)
            try:
                with Image.open(path) as image:
                    size = image.size
            except OSError:
                pass
            found.append((*size, seed, prompt, row["subfolder"], row["name"]))
        with self.db.write() as c:
            c.executemany("UPDATE outputs SET width=?, height=?, seed=?, prompt=?, indexed=1 WHERE subfolder=? AND name=?", found)
        return True

    def _read(self, path: Path) -> tuple[str, int | None]:
        """A plain upscale has no prompt in its file; the source's prompt is used so that search finds it."""
        prompt, seed = read_metadata(path)
        source = "" if prompt else self.upscale_source(path.name)
        if source:
            try:
                return read_metadata(self.locate(source, forgive=False))
            except AppError:
                pass
        return prompt, seed

    def note_result(self, name: str, sub: str, prompt: str, seed: int | None) -> None:
        """A newly generated image enters the index at once, without waiting for a scan."""
        try:
            path = self.folder() / sub / name
            stat = path.stat()
            with Image.open(path) as image:
                size = image.size
        except (AppError, OSError):
            return
        prefix, up = parse_name(name)
        if up and not prompt:
            prompt, seed = self._read(path)
        self.db.insert("outputs", subfolder=sub, name=name, mtime=stat.st_mtime, size=stat.st_size, prefix=prefix,
                       fav=is_fav(name), upscale=up, width=size[0], height=size[1], seed=seed, prompt=prompt, indexed=1)
        self._stats = None

    # --- Queries ------------------------------------------------------------------------------

    def stats(self) -> dict[str, tuple[int, float]]:
        """Prefix -> (number of images, time of the newest); upscales do not count."""
        if self._stats is None:
            self._stats = {r[0]: (r[1], r[2]) for r in self.db.all(
                "SELECT prefix, COUNT(*), MAX(mtime) FROM outputs WHERE upscale=0 AND prefix<>'' GROUP BY prefix")}
        return self._stats

    def _row(self, row: Any, prefixes: dict[str, tuple[str, str]]) -> dict[str, Any]:
        owner = prefixes.get(row["prefix"], ("", ""))
        return {"image": make_ref(row["name"], row["subfolder"]), "time": row["mtime"], "favorite": bool(row["fav"]),
                "upscale": bool(row["upscale"]), "width": row["width"], "height": row["height"],
                "seed": row["seed"], "prompt": row["prompt"] or "", "character_id": owner[0], "variant_id": owner[1],
                "size": row["size"]}

    def list(self, *, limit: int = 50, before: float = 0, after: float = 0, char_id: str = "", version_id: str = "",
             star: bool | None = None, upscale: bool | None = None, text: str = "", llm: bool = False) -> models.Outputs:
        prefixes = self.m.characters.prefixes()
        where, args = ["1=1"], []
        if char_id or version_id:
            wanted = [p for p, (c, v) in prefixes.items() if (not char_id or c == char_id) and (not version_id or v == version_id)]
            where.append(f"prefix IN ({','.join('?' * len(wanted))})")
            args += wanted
        for column, value in (("fav", star), ("upscale", upscale)):
            if value is not None:
                where.append(f"{column}=?")
                args.append(int(value))
        for word in text.split():
            # Searching prompts belongs to the gallery; the agent finds images by name only.
            where.append("name LIKE ?" if llm else "(prompt LIKE ? OR name LIKE ?)")
            args += [f"%{word}%"] * (1 if llm else 2)
        if llm:
            where.append(f"(prefix IN ({','.join('?' * len(prefixes))}) OR name IN ({_LLM_JOBS})) AND name NOT IN ({_TESTS})")
            args += list(prefixes)
        base = " AND ".join(where)
        total = self.db.value(f"SELECT COUNT(*) FROM outputs WHERE {base}", *args)
        if before:
            base += " AND mtime<?"
            args.append(before)
        if after:
            base += " AND mtime>?"
            args.append(after)
        rows = self.db.all(f"SELECT * FROM outputs WHERE {base} ORDER BY mtime DESC, name DESC LIMIT ?", *args, limit)
        return models.Outputs(total=total, items=[models.Output(**self._row(r, prefixes)) for r in rows],
                                 scanning=self.scanning)

    def gallery(self, *, limit: int = 300, cursor: str = "", text: str = "", char_id: str = "", version_id: str = "", folder: str = "",
                star: bool = False, upscale: bool | None = None, after: float = 0, before: float = 0) -> models.GalleryPage:
        """One page of the gallery, newest first. char_id "-": images of no known character; folder ".": only the main
        folder, others include their subfolders. text: every comma separated phrase has to be in the prompt or name."""
        prefixes = self.m.characters.prefixes()
        where, args = ["1=1"], []
        if char_id == "-":
            where.append(f"prefix NOT IN ({','.join('?' * len(prefixes))})")
            args += list(prefixes)
        elif char_id or version_id:
            wanted = [p for p, (c, v) in prefixes.items() if (not char_id or c == char_id) and (not version_id or v == version_id)]
            where.append(f"prefix IN ({','.join('?' * len(wanted))})")
            args += wanted
        if folder == ".":
            where.append("subfolder=''")
        elif folder:
            where.append("(subfolder=? OR substr(subfolder,1,?)=?)")
            args += [folder, len(folder) + 1, folder + "/"]
        if star:
            where.append("fav=1")
        if upscale is not None:
            where.append("upscale=?")
            args.append(int(upscale))
        if after:
            where.append("mtime>=?")
            args.append(after)
        if before:
            where.append("mtime<?")
            args.append(before)
        for phrase in filter(None, (p.strip(" \t\r\n_\\") for p in re.split("[,，、]", text))):
            where.append("matches(?, ?, prompt, name)")
            args += search_terms(phrase)
        base = " AND ".join(where)
        total = None if cursor else self.db.value(f"SELECT COUNT(*) FROM outputs WHERE {base}", *args)
        if cursor:
            try:
                mtime, name, sub = json.loads(cursor)
                args += [float(mtime), str(name), str(sub)]
            except (ValueError, TypeError) as exc:
                raise AppError(_("Invalid page.")) from exc
            base += " AND (mtime, name, subfolder) < (?,?,?)"
        rows = self.db.all(f"SELECT * FROM outputs WHERE {base} ORDER BY mtime DESC, name DESC, subfolder DESC LIMIT ?", *args, limit + 1)
        more, rows = len(rows) > limit, rows[:limit]
        return models.GalleryPage(
            total=total, items=[models.Output(**self._row(r, prefixes)) for r in rows],
            cursor=json.dumps([rows[-1]["mtime"], rows[-1]["name"], rows[-1]["subfolder"]], ensure_ascii=False) if more else "")

    def facets(self) -> models.GalleryFilters:
        """The gallery's filter choices: folders (counted with their subfolders), months, images still to be read."""
        counts: dict[str, int] = {}
        for row in self.db.all("SELECT subfolder, COUNT(*) AS n FROM outputs GROUP BY subfolder"):
            parts = row["subfolder"].split("/") if row["subfolder"] else []
            for key in ["/".join(parts[:i]) for i in range(1, len(parts) + 1)] or ["."]:
                counts[key] = counts.get(key, 0) + row["n"]
        months = self.db.all("SELECT strftime('%Y-%m', mtime, 'unixepoch', 'localtime') AS month, COUNT(*) AS n FROM outputs GROUP BY month ORDER BY month DESC")
        pending = self.db.value("SELECT COUNT(*) FROM outputs WHERE indexed=0")
        return models.GalleryFilters(
            folders=[models.GalleryCount(name=k, count=n) for k, n in sorted(counts.items(), key=lambda kv: (kv[0] != ".", natural(kv[0])))],
            months=[models.GalleryCount(name=r["month"], count=r["n"]) for r in months], unread=pending, scanning=self.scanning)

    def llm_visible(self, name: str) -> bool:
        """The agent only sees images that belong to a character variant or came from an agent's job; epoch test images
        are neither."""
        names = (name, fav_twin(name))
        if self.db.value(f"SELECT 1 FROM ({_TESTS}) WHERE file IN (?,?) LIMIT 1", *names):
            return False
        source = self.upscale_source(name)
        if source and not self.llm_visible(source.rpartition("/")[2]):         # an upscaled test image
            return False
        return parse_name(name)[0] in self.m.characters.prefixes() or bool(
            self.db.value(f"SELECT 1 FROM ({_LLM_JOBS}) WHERE file IN (?,?) LIMIT 1", *names))

    def image_info(self, ref: str) -> models.ImageInfo:
        """The prompt and seed inside the image; if its character is known, also the part of the prompt outside the base."""
        path = self.locate(ref)
        prompt, seed = read_metadata(path)
        settings = read_settings(path)
        source = "" if ref.startswith(TEMP) else self.upscale_source(path.name)
        origin = self.locate(source) if source else None
        if origin is not None and not prompt:           # a plain upscale has no prompt in its file
            (prompt, seed), settings = read_metadata(origin), read_settings(origin)
        with Image.open(path) as image:
            width, height = image.size
        stat = path.stat()
        prefix, up = parse_name(path.name)
        prefix = parse_name(origin.name)[0] if origin is not None else prefix
        char_id, version_id = self.m.characters.prefixes().get(prefix, ("", ""))
        extra, family = prompt, ""
        if version_id:
            version = self.m.characters.version(version_id)[1]
            family = version.family
            base = {prompts._key(t) for t in prompts.split_top(version.base_prompt)}
            extra = ", ".join(t for t in prompts.split_top(prompt) if prompts._key(t) not in base)
        temp = ref.startswith(TEMP)
        return models.ImageInfo(
            image=ref if temp else self.ref_of(path), time=stat.st_mtime, favorite=is_fav(path.name), upscale=up,
            width=width, height=height, seed=seed, prompt=prompt, character_id=char_id, variant_id=version_id,
            size=stat.st_size, extra=extra, source=source, path=str(path), family=family, **settings)

    def toggle_star(self, ref: str) -> str:
        """Adds FAV to the file name or removes it; ComfyUI's counter is safe (the number after the prefix is the same)."""
        path = self.locate(ref)
        if path.suffix.lower() != ".png" or ref.startswith(TEMP):
            raise AppError(_("Only PNGs in the output folder can be favorites."))
        old = self.ref_of(path)
        target = path.with_name(fav_twin(path.name))
        if target.exists():
            raise AppError(_("A file with this name already exists: {name}", name=target.name), _("Rename one of the two by hand."))
        path.rename(target)
        new = self.ref_of(target)
        sub = new.rpartition("/")[0]
        with self.db.write() as c:
            c.execute("DELETE FROM outputs WHERE subfolder=? AND name=?", (sub, target.name))
            c.execute("UPDATE outputs SET name=?, fav=? WHERE subfolder=? AND name=?", (target.name, is_fav(target.name), sub, path.name))
            for table in ("job_items", "cells"):
                c.execute(f"UPDATE {table} SET file=? WHERE file=? AND subfolder=?", (target.name, path.name, sub))
        self.m.events.emit("favorite", old=old, image=new, favorite=is_fav(target.name))
        return new

    # --- Thumbnails ----------------------------------------------------------------------------

    def thumb(self, path: Path, side: int) -> Path:
        """A WebP whose long side is at most `side` (cached)."""
        side = next((s for s in SIZES if s >= side), SIZES[-1])
        stat = path.stat()
        key = hashlib.sha1(f"{path}|{stat.st_mtime_ns}|{stat.st_size}|{side}".encode()).hexdigest()
        target = self.thumbs / key[:2] / f"{key}.webp"
        if target.is_file():
            if time.time() - target.stat().st_mtime > 86400:
                os.utime(target)            # pruning should delete what was not looked at for the longest time
            return target
        with self._thumb_gate:
            if not target.is_file():
                with Image.open(path) as image:
                    small = image.convert("RGB")
                small.thumbnail((side, side), Image.Resampling.LANCZOS, reducing_gap=2.0)
                out = io.BytesIO()
                small.save(out, "WEBP", quality=84, method=3)
                fileio.write_bytes(target, out.getvalue(), sync=False)
                self._thumb_writes += 1
                if self._thumb_writes % 200 == 0:
                    self.prune_thumbs()
        return target

    def prune_thumbs(self) -> None:
        """Over the limit, deletes the least recently viewed first, down to 80% of the limit."""
        limit = self.m.settings.current.thumbnail_mb * 2**20
        files = [(s.st_mtime, s.st_size, p) for p in self.thumbs.rglob("*.webp") if (s := p.stat())]
        total = sum(f[1] for f in files)
        if total <= limit:
            return
        for _time, size, path in sorted(files, key=lambda f: f[0]):
            path.unlink(missing_ok=True)
            total -= size
            if total <= limit * 0.8:
                break
