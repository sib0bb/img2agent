"""Input images (img2img, upscale, adding from a PNG): copies in workspace/inputs, named by content hash.

They are uploaded to ComfyUI when a job starts; the copy is still there when the queue resumes from disk."""

from __future__ import annotations

import hashlib
import io
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PIL import Image

from img2agent import AppError, NotFound, fileio
from img2agent.i18n import _

if TYPE_CHECKING:
    from img2agent.engine import Engine

SUBFOLDER = "img2agent"
KEEP_DAYS = 14
MAX_BYTES = 200 * 1024 * 1024


@dataclass
class InputImage:
    name: str           # name in the folder: <hash>_<original name>
    original: str       # name of the dropped file
    size: tuple[int, int]
    path: Path


class Inputs:
    def __init__(self, m: "Engine", folder: Path) -> None:
        self.m, self.folder = m, folder

    def add(self, data: bytes, original: str) -> InputImage:
        if len(data) > MAX_BYTES:
            raise AppError(_("The image is too large (at most 200 MB)."))
        try:
            with Image.open(io.BytesIO(data)) as image:
                size = image.size
        except Exception as exc:  # noqa: BLE001 - not an image
            raise AppError(_("This file is not an image or cannot be read: {name}", name=Path(original).name)) from exc
        clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(original.replace("\\", "/")).name).strip(" .") or "image.png"
        name = f"{hashlib.sha256(data).hexdigest()[:12]}_{clean[-100:]}"
        path = self.folder / name
        if not path.is_file():
            fileio.write_bytes(path, data, sync=False)
        return InputImage(name, clean, size, path)

    def path(self, name: str) -> Path:
        target = self.folder / name
        if Path(name).name != name or not target.is_file():
            raise NotFound(_("The input image was not found."), _("Drop the image again."))
        return target

    def take(self, reference: str) -> InputImage:
        """Reference: an input uploaded earlier, an output image ("sub/name.png") or a full path."""
        ref = reference.strip().strip('"')
        if Path(ref).name == ref and re.match(r"[0-9a-f]{12}_", ref) and (self.folder / ref).is_file():
            with Image.open(self.folder / ref) as image:
                return InputImage(ref, ref[13:], image.size, self.folder / ref)
        path = Path(ref) if Path(ref).is_absolute() else self.m.outputs.locate(ref)
        if not path.is_file():
            raise NotFound(_("Image not found: {name}", name=path.name), _("It may have been moved or deleted."))
        return self.add(path.read_bytes(), path.name)

    @staticmethod
    def comfy_name(name: str) -> str:
        return f"{SUBFOLDER}/{name}"

    def prune(self) -> None:
        """Deletes old copies that no unfinished job uses."""
        if not self.folder.is_dir():
            return
        used = {r["input"] for r in self.m.db.all(
            "SELECT DISTINCT input FROM job_items WHERE status='waiting' AND input<>''")}
        limit = time.time() - KEEP_DAYS * 86400
        for path in self.folder.iterdir():
            if path.name not in used and path.is_file() and path.stat().st_mtime < limit:
                path.unlink(missing_ok=True)
