"""LoRA library (read only): notes, safetensors header, model family, file hash and the check whether a LoRA fits a
model."""

from __future__ import annotations

import glob
import json
import re
import struct
import threading
from pathlib import Path
from typing import Any

from img2agent import AppError, fileio
from img2agent.database import Database
from img2agent.i18n import _
from img2agent.locks import slow

ANIMA, SDXL = "anima", "sdxl"
FAMILY_NAMES = {ANIMA: "Anima", SDXL: "SDXL / Illustrious"}
_ANIMA_KEYS = ("lora_unet_blocks_", "diffusion_model.blocks.")
_SDXL_KEYS = ("lora_te1_", "lora_te2_", "lora_te_text_model", "lora_unet_input_blocks", "lora_unet_middle_block",
             "lora_unet_output_blocks", "lora_unet_down_blocks", "lora_unet_mid_block", "lora_unet_up_blocks",
             "diffusion_model.input_blocks", "diffusion_model.middle_block", "diffusion_model.output_blocks")
_HEADER_LIMIT = 64 * 1024 * 1024
#: The LoRA parts at the end of a layer name; without them the model's layer is left.
_PART = re.compile(r"\.(?:lora_(?:down|up|mid|A|B)(?:\.default)?\.weight|lora\.(?:down|up)\.weight|alpha|dora_scale|"
                   r"hada_\w+|lokr_\w+|oft_\w+|diff(?:_b)?|w_norm|b_norm|set_weight|reshape_weight)$")


def file_name(name: str) -> str:
    return str(name).replace("/", "\\").rsplit("\\", 1)[-1].lower()


def stem(name: str) -> str:
    """The LoRA's name without folder and extension."""
    base = str(name).replace("/", "\\").rsplit("\\", 1)[-1]
    return base[: -len(".safetensors")] if base.lower().endswith(".safetensors") else base


def folder_parts(name: str) -> list[str]:
    return str(name).replace("/", "\\").split("\\")[:-1]


def is_style(name: str) -> bool:
    """A LoRA in a folder with "style" in its name ("Styles", "<Series> Artstyle") is a style, not a character."""
    return any("style" in part.casefold() for part in folder_parts(name))


def read_header(path: Path) -> dict[str, Any] | None:
    """The .safetensors header (weights are not read); None if it cannot be read."""
    try:
        total = path.stat().st_size
        with open(path, "rb") as handle:
            size = struct.unpack("<Q", handle.read(8))[0]
            if not 0 < size <= min(_HEADER_LIMIT, total - 8):
                return None
            header = json.loads(handle.read(size))
    except (OSError, ValueError, struct.error):
        return None
    return header if isinstance(header, dict) else None


def metadata(header: dict[str, Any] | None) -> dict[str, Any]:
    meta = (header or {}).get("__metadata__")
    return meta if isinstance(meta, dict) else {}


def family_from_header(header: dict[str, Any] | None) -> str | None:
    """First the layer names (ComfyUI applies the LoRA by them), then what the training tool wrote."""
    if not header:
        return None
    keys = [k for k in header if k != "__metadata__"]
    if any(k.startswith(_ANIMA_KEYS) for k in keys):
        return ANIMA
    if any(k.startswith(_SDXL_KEYS) for k in keys):
        return SDXL
    meta = metadata(header)
    version = str(meta.get("ss_base_model_version") or "").lower()
    architecture = str(meta.get("modelspec.architecture") or "").lower()
    if "anima" in version or "anima" in architecture:
        return ANIMA
    if version.startswith(("sdxl", "sd_v1", "sd_v2")) or architecture.startswith("stable-diffusion"):
        return SDXL
    return None


# --- Notes ---------------------------------------------------------------------------

def _note_with_suffix(target: Path) -> Path | None:
    """A note with a personal suffix: 'name FAV.txt', or 'name third.safetensors' + 'name.txt' (not if the shorter
    name is another LoRA's own note)."""
    if not target.parent.is_dir():
        return None
    found = sorted(target.parent.glob(glob.escape(target.stem) + " *.txt"))
    if found:
        return found[0]
    name = target.stem
    while " " in name:
        name = name.rsplit(" ", 1)[0]
        shorter = target.with_name(name + ".txt")
        if shorter.is_file() and not shorter.with_suffix(".safetensors").is_file():
            return shorter
    return None


def note_identity(note: str) -> str:
    """The note's 2nd non-empty line: trigger + character identity."""
    lines = [line.strip() for line in (note or "").split("\n") if line.strip()]
    return lines[1] if len(lines) > 1 else ""


def note_link(note: str) -> str:
    first = (note or "").split("\n", 1)[0].strip()
    return first if re.fullmatch(r"https?://\S+", first) else ""


class Library:
    """File info (hash, family, training data) is cached in the database by size + modification time."""

    def __init__(self, db: Database, root_of: Any, all_of: Any = lambda: []) -> None:
        self.db = db
        self._root_of = root_of          # () -> LoRA root or ""
        self._all_of = all_of            # () -> every folder ComfyUI reads LoRAs from
        self._hash_lock = threading.Lock()
        self._fresh: dict[tuple[str, int, int], str] = {}
        self._layers: dict[tuple[str, int, int], frozenset[str]] = {}

    def root(self) -> str:
        return self._root_of()

    def roots(self) -> list[Path]:
        """The LoRA root first, then the other folders ComfyUI reads. Empty if the root is unknown."""
        base = self._root_of()
        return list(dict.fromkeys(Path(p) for p in (base, *self._all_of()))) if base else []

    def path(self, name: str) -> Path | None:
        """The LoRA's file, only inside the LoRA folders. None if they are unknown or the file does not exist."""
        roots = self.roots()
        if not roots:
            return None
        # The root may be a link (junction), so the path is checked by its parts, without resolving it.
        parts = [p for p in str(name).replace("\\", "/").split("/") if p]
        if not parts or ".." in parts or ":" in str(name):
            raise AppError(_("Invalid LoRA name."))
        return next((t for r in roots if (t := r.resolve().joinpath(*parts)).is_file()), None)

    def note(self, name: str, max_chars: int = 4000) -> str:
        roots = self.roots()
        if not roots:
            return ""
        parts = str(name).replace("\\", "/").split("/")
        root = next((r for r in roots if r.joinpath(*parts).is_file()), roots[0])
        target = root.joinpath(*parts).with_suffix(".txt")
        if ".." in target.parts:
            return ""
        if not target.is_file():
            target = _note_with_suffix(target)
        if target is None:
            return ""
        try:
            text = fileio.read_text_file(target).replace("\r\n", "\n").replace("\r", "\n").strip()
        except OSError:
            return ""
        return text if len(text) <= max_chars else text[:max_chars] + "\n" + _("… (shortened)")

    def disk_names(self) -> list[str]:
        return sorted({str(p.relative_to(r)).replace("/", "\\") for r in self.roots() if r.is_dir() for p in r.rglob("*.safetensors")})

    # --- Cached info ------------------------------------------------------------

    def info(self, path: Path) -> dict[str, Any]:
        """{family, meta} from the header; not read again until the file changes."""
        stat = path.stat()
        row = self.db.one("SELECT * FROM file_info WHERE path=?", str(path))
        if row and (row["mtime"], row["size"]) == (stat.st_mtime_ns, stat.st_size) and row["info"]:
            return json.loads(row["info"])
        if moved := self._moved(path, stat, "info"):
            return json.loads(moved)
        slow(f"file header {path.name}")
        header = read_header(path)
        data = {"family": family_from_header(header), "meta": metadata(header), "indexed": header is not None}
        same = row and (row["mtime"], row["size"]) == (stat.st_mtime_ns, stat.st_size)
        self.db.insert("file_info", path=str(path), mtime=stat.st_mtime_ns, size=stat.st_size,
                       sha256=row["sha256"] if same else None, info=json.dumps(data, ensure_ascii=False))
        return data

    def sha256(self, path: Path) -> str:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        row = self.db.one("SELECT * FROM file_info WHERE path=?", str(path))
        same = row and (row["mtime"], row["size"]) == stamp
        if same and row["sha256"]:
            return row["sha256"]
        if moved := self._moved(path, stat, "sha256"):
            return moved
        # Do not read the same large file twice. The database is not touched under this lock: another thread that holds
        # the database lock may be waiting here.
        with self._hash_lock:
            digest = self._fresh.get((str(path), *stamp))
            if digest is None:
                digest = fileio.sha256(path)
                after = path.stat()
                if (after.st_mtime_ns, after.st_size) != stamp:
                    raise AppError(_("The file changed while it was being read: {name}", name=path.name),
                                   _("Try again when copying is finished."))
                self._fresh = {**dict(list(self._fresh.items())[-32:]), (str(path), *stamp): digest}
        self.db.insert("file_info", path=str(path), mtime=stat.st_mtime_ns, size=stat.st_size, sha256=digest,
                       info=row["info"] if same else None)
        return digest

    def _moved(self, path: Path, stat: Any, column: str) -> str | None:
        """A file whose folder moved or was renamed: if name, size and modification time (ns) match, its info moves to
        the new path instead of reading hundreds of MB again."""
        for row in self.db.all("SELECT * FROM file_info WHERE mtime=? AND size=? AND path<>?", stat.st_mtime_ns, stat.st_size, str(path)):
            if row[column] and Path(row["path"]).name.lower() == path.name.lower():
                self.db.insert("file_info", path=str(path), mtime=stat.st_mtime_ns, size=stat.st_size, sha256=row["sha256"], info=row["info"])
                return row[column]
        return None

    def find(self, digest: str, size: int, first: str = "", avoid: str = "") -> str | None:
        """The LoRA whose content has this hash. first: path to look at first; avoid: files in this folder only count as first."""
        roots = [r for r in self.roots() if r.is_dir()]
        if not roots:
            return None
        skip = avoid.replace("/", "\\").strip("\\").lower() + "\\"
        others = [n for n in self.disk_names() if n != first and not (avoid and n.lower().startswith(skip))]
        for name in (*others, first) if avoid else (first, *others):
            path = next((p for r in roots if (p := r / name.replace("\\", "/")).is_file()), roots[0] / name)
            try:
                if name and path.is_file() and path.stat().st_size == size and self.sha256(path) == digest:
                    return name
            except (OSError, AppError):
                continue
        return None

    def hash_of(self, name: str) -> str | None:
        path = self.path(name)
        return self.sha256(path) if path else None

    def family(self, name: str) -> tuple[str, str]:
        """(family, "file" | "folder"). If the header cannot be read, the "Anima" folder decides."""
        path = self.path(name)
        if path is not None and path.suffix.lower() == ".safetensors":
            found = self.info(path)["family"]
            if found:
                return found, "file"
        parts = folder_parts(name)
        return (ANIMA if parts and parts[0].lower() == "anima" else SDXL), "folder"

    def check_family(self, own: str, names: list[str], who: str) -> None:
        """ComfyUI silently ignores a LoRA of the wrong family, so it is refused up front."""
        wrong = [n for n in names if self.family(n)[0] != own]
        if wrong:
            other = FAMILY_NAMES[SDXL if own == ANIMA else ANIMA]
            raise AppError(_("{who} uses {own}, but this LoRA belongs to {other}: {names}. A LoRA of the wrong family has no effect.",
                             who=who, own=FAMILY_NAMES[own], other=other, names=", ".join(stem(n) for n in wrong)),
                            _("Pick a LoRA of the {family} family.", family=FAMILY_NAMES[own]), "family")

    # --- Layer check ---------------------------------------------------------------

    def layers(self, path: Path) -> frozenset[str]:
        """Names of the layers in the file (without the LoRA parts)."""
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if key not in self._layers:
            header = read_header(path) or {}
            self._layers[key] = frozenset(_PART.sub("", k) for k in header if k != "__metadata__")
            while len(self._layers) > 64:
                self._layers.pop(next(iter(self._layers)))
        return self._layers[key]


def model_layer_names(model: frozenset[str], text: list[frozenset[str]]) -> set[str]:
    """The names ComfyUI accepts in LoRAs for the layers of these model files (same rules as comfy/lora.py).
    model: the diffusion model or SDXL checkpoint; text: separate text encoder files."""
    names: set[str] = set()
    for key in model:
        base = key[: -len(".weight")] if key.endswith(".weight") else key
        for prefix in ("model.diffusion_model.", "diffusion_model.", "net."):
            if base.startswith(prefix):
                inner = base[len(prefix):]
                names.update((f"lora_unet_{inner.replace('.', '_')}", f"diffusion_model.{inner}"))
                break
        clip_l = "conditioner.embedders.0.transformer."
        if base.startswith(clip_l):
            inner = base[len(clip_l):].replace(".", "_")
            names.update((f"lora_te1_{inner}", f"lora_te_{inner}"))
        clip_g = re.match(r"conditioner\.embedders\.1\.model\.transformer\.resblocks\.(\d+)\.", base)
        if clip_g:
            head = f"lora_te2_text_model_encoder_layers_{clip_g.group(1)}_"
            names.update(head + part for part in ("mlp_fc1", "mlp_fc2", "self_attn_k_proj", "self_attn_q_proj",
                                                  "self_attn_v_proj", "self_attn_out_proj"))
    for part in text:
        for key in part:
            base = key[: -len(".weight")] if key.endswith(".weight") else key
            if base.startswith("model."):
                names.add("lora_te_" + base[len("model."):].replace(".", "_"))
    return names


_DIFFUSERS = re.compile(r"_(?:down|up)_blocks_\d|_mid_block_|^(?:unet|text_encoder(?:_2)?|transformer)\.")
_LONG_TEXT = re.compile(r"^text_encoders\.[^.]+\.transformer\.model\.(.+)$")


def match_layers(layers: frozenset[str], names: set[str]) -> tuple[int, int, int]:
    """Number of (matching, not matching, undecidable) layers. ComfyUI translates Diffusers names with a separate table;
    that is not guessed here."""
    hit = miss = unknown = 0
    for layer in layers:
        long = _LONG_TEXT.match(layer)
        name = "lora_te_" + long.group(1).replace(".", "_") if long else layer
        if name in names:
            hit += 1
        elif _DIFFUSERS.search(layer):
            unknown += 1
        else:
            miss += 1
    return hit, miss, unknown
