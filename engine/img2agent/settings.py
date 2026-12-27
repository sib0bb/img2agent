"""Settings: data/settings.json. An empty folder field means it is detected."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError

from img2agent import AppError, fileio
from img2agent.i18n import _
from img2agent.repair import Repair


class Settings(BaseModel):
    comfy_address: str = ""             # empty = looked for on this computer
    comfy_launcher: str = ""           # .exe/.lnk/.bat; empty = detected
    comfy_auto_start: bool = True       # opened if ComfyUI is closed when there is a job
    output_folder: str = ""
    lora_folder: str = ""
    training_folder: str = "LoRA Test"   # folder of the epochs (relative to the LoRA folder)
    trial_folder: str = ""            # newly downloaded LoRAs (relative to the LoRA folder)
    dataset_folder: str = ""
    grid_folder: str = ""             # saved grids; empty = desktop
    timeout: int = Field(1800, ge=10, le=86400)
    error_limit: int = Field(5, ge=0, le=100)      # consecutive errors; 0 = never stops
    live_preview: bool = True
    notification: bool = True
    approval_limit: int = Field(10, ge=0, le=5000)    # most images an agent can start without approval; 0 = no limit
    llm_enabled: bool = True
    llm_can_edit_characters: bool = True          # adding and editing; never deleting
    llm_can_edit_templates: bool = False
    backup_count: int = Field(20, ge=1, le=200)
    backup_git_url: str = ""                     # empty = local backups only
    thumbnail_mb: int = Field(500, ge=20, le=20000)
    ui: dict[str, Any] = Field(default_factory=dict)   # the window's own preferences (theme…)

    @property
    def comfy_host(self) -> str:
        """The typed address; "" if it is looked for (see ComfyLink.host)."""
        return normalize_host(self.comfy_address)


def normalize_host(raw: str) -> str:
    raw = (raw or "").strip().rstrip("/")
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        raw = "http://" + raw
    parts = urlsplit(raw)
    return f"{parts.scheme}://{parts.netloc}"


def _valid_address(raw: str) -> bool:
    try:
        parts = urlsplit(normalize_host(raw))
        return not raw or parts.hostname not in (None, "http", "https") and (parts.port is None or parts.port > 0)
    except ValueError:
        return False


def _is_object(data: Any) -> None:
    if not isinstance(data, dict):
        raise ValueError("not an object")


class SettingsStore:
    def __init__(self, path: Path, repair: Repair) -> None:
        self.path, self.repair = path, repair
        self.current = self._load()

    def _load(self) -> Settings:
        """A broken file is repaired from a backup; a broken value returns to its default and the rest is kept. Both are reported."""
        raw = self.repair.json(self.path, _("Settings"), _is_object) or {}
        raw = {k: v for k, v in raw.items() if k in Settings.model_fields}
        while True:
            try:
                return Settings.model_validate(raw)
            except ValidationError as exc:
                bad = {str(e["loc"][0]) for e in exc.errors() if e["loc"]} & set(raw)
                if not bad:
                    return Settings()
                self.repair.tell(_("Invalid settings were reset to their defaults: {names}", names=", ".join(sorted(bad))))
                raw = {k: v for k, v in raw.items() if k not in bad}

    def update(self, changes: dict[str, Any]) -> Settings:
        unknown = set(changes) - set(Settings.model_fields)
        if unknown:
            raise AppError(_("Unknown setting: {names}", names=", ".join(sorted(unknown))))
        cleaned = {k: v.strip() if isinstance(v, str) else v for k, v in changes.items()}
        try:
            new = Settings.model_validate({**self.current.model_dump(), **cleaned})
        except ValidationError as exc:
            raise AppError(_("Invalid setting: {names}", names=", ".join(str(e["loc"][0]) for e in exc.errors() if e["loc"]))) from exc
        if "comfy_address" in cleaned and not _valid_address(new.comfy_address):
            raise AppError(_("Not a valid address: {address}", address=new.comfy_address),
                           _("Type it like 127.0.0.1:8188, or leave the field empty to find ComfyUI automatically."))
        for key in ("output_folder", "lora_folder", "dataset_folder"):
            value = getattr(new, key)
            if key in cleaned and value and not Path(value).is_dir():
                raise AppError(_("Folder not found: {path}", path=value), _("Choose an existing folder or leave the field empty."))
        fileio.write_json(self.path, new.model_dump())
        self.current = new
        return new
