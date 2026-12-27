"""Did the LoRA really load? There are three answers: "verified", "problem", "unverified". Nothing is guessed.

Evidence:
1. The file's layer names are compared with the layers of the model (and text encoder) in use.
2. If the LoRA loader node really ran in this job, ComfyUI's log is searched for "lora key not loaded" / "NOT LOADED".
   If the node came from the cache, earlier evidence from the same ComfyUI session counts.

"verified" needs the second one. ComfyUI caches the loader by name only, so its cache is emptied before a LoRA whose
file changed under the same name; otherwise it would generate with the old weights.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from img2agent import AppError, library
from img2agent import workflow as wf
from img2agent.comfy import ComfyClient, JobResult
from img2agent.i18n import _, n_

if TYPE_CHECKING:
    from img2agent.engine import Engine

OK, BAD, UNKNOWN, NONE = "verified", "problem", "unverified", "none"
_WARNING = re.compile(r"(?:lora key not loaded:|NOT LOADED:?)\s*(\S+)")
#: Size of ComfyUI's log window; if it is full, the lines from the start of the job may be gone.
LOG_CAPACITY = 300
_MODEL_FOLDERS = {"unet_name": ("diffusion_models", "unet"), "ckpt_name": ("checkpoints",),
                  "clip_name": ("text_encoders", "clip")}


@dataclass
class Verdict:
    state: str = NONE
    message: str = ""
    hashes: dict[str, str] = field(default_factory=dict)


@dataclass
class Prepared:
    """State of the files, taken right before generating."""

    loras: dict[str, tuple[str, float]] = field(default_factory=dict)      # node -> (name, strength)
    stamps: dict[str, tuple[int, int] | None] = field(default_factory=dict)
    hashes: dict[str, str] = field(default_factory=dict)


class LoraCheck:
    def __init__(self, m: "Engine") -> None:
        self.m = m
        #: (session, LoRA, file stamp) -> (layers not loaded, whole log seen, layers in the file), None = loaded cleanly.
        #: It only counts for that session.
        self._evidence: dict[tuple[int, str, Any], tuple[int, bool, int] | None] = {}
        self._used: dict[tuple[int, str], Any] = {}
        self._clean = False

    def _stamp(self, name: str) -> tuple[int, int] | None:
        path = self.m.library.path(name)
        if path is None:
            return None
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size

    def forget_cache(self) -> None:
        """Another kind of job ran: ComfyUI's cache may hold LoRAs we did not follow."""
        self._clean = False

    def prepare(self, client: ComfyClient, workflow: dict[str, Any]) -> Prepared:
        """Hashes the files and empties ComfyUI's cache if needed."""
        out = Prepared()
        client._ensure_ws()
        for node_id in workflow:
            inputs = wf.node_inputs(workflow, node_id)
            if isinstance(inputs.get("lora_name"), str):
                out.loras[str(node_id)] = (inputs["lora_name"], float(inputs.get("strength_model") or 0))
        session = client.session
        for name in dict.fromkeys(n for n, _ in out.loras.values()):
            out.stamps[name] = self._stamp(name)
            digest = self.m.library.hash_of(name)
            if digest:
                out.hashes[name] = digest
        changed = any(self._used.get((session, n), s) != s for n, s in out.stamps.items())
        unproven = any((session, n, s) not in self._evidence for n, s in out.stamps.items())
        if out.loras and (changed or (unproven and not self._clean)):
            self._clean = client.free()
            # ComfyUI reads the flag in its job loop; the next job must not start before the cache is emptied.
            time.sleep(self.m.free_delay)
        for name, stamp in out.stamps.items():
            self._used[(session, name)] = stamp
        return out

    def verdict(self, client: ComfyClient, workflow: dict[str, Any], before: Prepared, result: JobResult) -> Verdict:
        if not before.loras:
            return Verdict()
        out = Verdict(OK, "", before.hashes)
        log: tuple[list[str], bool] | None = None
        read = False
        states: list[tuple[str, str]] = []
        for node_id, (name, strength) in before.loras.items():
            label, stamp = library.stem(name), before.stamps.get(name)
            if stamp is None:
                states.append((UNKNOWN, _("{lora}: the file was not found, so its layers could not be checked", lora=label)))
                continue
            if self._stamp(name) != stamp:
                states.append((BAD, _("{lora}: the file changed during generation", lora=label)))
                continue
            if strength == 0:
                states.append((UNKNOWN, _("{lora}: the strength is 0, so ComfyUI does not apply it", lora=label)))
                continue
            path = self.m.library.path(name)
            layers = self.m.library.layers(path)
            hit, miss, unknown = library.match_layers(layers, self._model_names(workflow))
            if not layers:
                states.append((BAD, _("{lora}: the file cannot be read or has no layers", lora=label)))
                continue
            if hit == 0 and miss and not unknown and self._model_names(workflow):
                states.append((BAD, _("{lora}: none of its layers fit this model", lora=label)))
                continue
            key = (result.session, name, stamp)
            if node_id in result.executed and result.session:
                if not read:
                    log, read = self._warnings(client, result), True
                if log is None:
                    states.append((UNKNOWN, _("{lora}: the ComfyUI log could not be read", lora=label)))
                    continue
                warnings, whole = log
                mine = [w for w in warnings if self._belongs(w, layers, before)]
                if not mine and not whole:
                    states.append((UNKNOWN, _("{lora}: the start of the ComfyUI log is gone, so loading could not be seen", lora=label)))
                    continue
                self._evidence[key] = (len(mine), whole, len(layers)) if mine else None
            if not result.session or key not in self._evidence:
                states.append((UNKNOWN, _("{lora}: ComfyUI used its cache, so loading could not be seen", lora=label) if result.session
                               else _("{lora}: the ComfyUI connection could not be followed, so loading could not be seen", lora=label)))
                continue
            bad = self._evidence[key]
            if bad:
                count, whole, total = bad
                states.append((BAD, n_(count, "{lora}: {n} layer did not load (the file has {total})",
                                       "{lora}: {n} layers did not load (the file has {total})", lora=label, total=total) if whole
                               else n_(count, "{lora}: at least {n} layer did not load (the file has {total})",
                                       "{lora}: at least {n} layers did not load (the file has {total})", lora=label, total=total)))
            else:
                states.append((OK, ""))
        for state in (BAD, UNKNOWN):
            texts = [t for s, t in states if s == state]
            if texts:
                out.state, out.message = state, "; ".join(texts)
                break
        return out

    def _belongs(self, key: str, layers: frozenset[str], before: Prepared) -> bool:
        """Whether the layer in the warning is this LoRA's; if no file in the chain has it (ComfyUI changed the name), it counts for all."""
        base = library._PART.sub("", key)
        if base in layers:
            return True
        paths = [self.m.library.path(n) for n, _ in before.loras.values()]
        return not any(base in self.m.library.layers(p) for p in paths if p is not None)

    def _warnings(self, client: ComfyClient, result: JobResult) -> tuple[list[str], bool] | None:
        """("not loaded" warnings written during the job, whether the log still has the job's start); None if the log cannot be read."""
        entries = client.logs()
        if entries is None:
            return None
        start = datetime.fromtimestamp(result.started_at).isoformat()
        text = "".join(str(e.get("m", "")) for e in entries if str(e.get("t", "")) >= start)
        whole = len(entries) < LOG_CAPACITY or str(entries[0].get("t", "")) < start
        return _WARNING.findall(text), whole

    def _model_names(self, workflow: dict[str, Any]) -> set[str]:
        """The layer names LoRAs should have for the workflow's model files; empty if a file is not found (no verdict)."""
        paths: dict[str, list[Path]] = {}
        for node_id in workflow:
            for key, folders in _MODEL_FOLDERS.items():
                name = wf.node_inputs(workflow, node_id).get(key)
                if isinstance(name, str):
                    found = next((p for kind in folders for f in self.m.link.model_folders(kind)
                                  if (p := Path(f) / name.replace("\\", "/")).is_file()), None)
                    if found is None:
                        return set()
                    paths.setdefault(key, []).append(found)
        key = tuple(str(p) for ps in paths.values() for p in ps)
        cache = self.__dict__.setdefault("_names", {})
        if key not in cache:
            try:
                model = [self.m.library.layers(p) for k in ("unet_name", "ckpt_name") for p in paths.get(k, [])]
                text = [self.m.library.layers(p) for p in paths.get("clip_name", [])]
            except (OSError, AppError):
                return set()
            cache[key] = library.model_layer_names(frozenset().union(*model), text) if model else set()
        return cache[key]
