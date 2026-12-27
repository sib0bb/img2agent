"""Setup check: what a new user still has to do before the first image. Reads only; nothing is started or downloaded."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from img2agent import comfy, library, upscale
from img2agent.i18n import _
from img2agent.models import Setup, SetupAction, SetupItem
from img2agent.templates import loader_files

if TYPE_CHECKING:
    from img2agent.engine import Engine

ANIMA_PAGE = "https://huggingface.co/circlestone-labs/Anima"
_ANIMA = re.compile(r"(?i:anima)(?![a-z])")            # not "animagine"
_OTHER_CHECKPOINTS = re.compile(r"flux|sd3|inpaint|refiner|svd|video|ltx|hunyuan|qwen|lumina|audio|_ace|sd.?1.?5|v1-5|v2-1", re.I)
_SDXL = re.compile(r"xl|illustrious|noob|pony|wai|animagine", re.I)


def _natural(name: str) -> list[Any]:
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", library.file_name(name))]


def _best(names: list[str], *preferred: str) -> str:
    """The newest version of the first preferred kind."""
    for word in preferred:
        found = [n for n in names if re.search(word, library.file_name(n))]
        if found:
            return max(found, key=lambda n: [(isinstance(p, str), p) for p in _natural(n)])
    return ""


def _anima_model(names: list[str]) -> str:
    fits = [n for n in names if _ANIMA.search(library.stem(n))]
    return _best(fits, r"turbo", r"base", r"aesthetic", r"")


def _anima_text(names: list[str]) -> str:
    return _best(names, r"qwen.?3.*0\.?6b")


def _anima_vae(names: list[str]) -> str:
    return _best(names, r"qwen.?image.*vae|qwen.?vae")


def _sdxl_model(names: list[str]) -> str:
    fits = [n for n in names if not _OTHER_CHECKPOINTS.search(library.file_name(n))]
    return _best([n for n in fits if _SDXL.search(library.file_name(n))], r"") or _best(fits, r"")


def _model_items() -> tuple[tuple[Any, ...], ...]:
    """(id, family, title, loader node, field, folder under models, how to pick another file that fits)"""
    return (
        ("anima_model", "anima", _("Anima model"), "UNETLoader", "unet_name", "diffusion_models", _anima_model),
        ("anima_text_encoder", "anima", _("Anima text encoder"), "CLIPLoader", "clip_name", "text_encoders", _anima_text),
        ("anima_vae", "anima", _("Anima VAE"), "VAELoader", "vae_name", "vae", _anima_vae),
        ("sdxl_model", "sdxl", _("SDXL checkpoint"), "CheckpointLoaderSimple", "ckpt_name", "checkpoints", _sdxl_model),
    )


def _replacement(wanted: str, names: list[str], pick: Callable[[list[str]], str]) -> str:
    """The same file in another folder, otherwise another file that fits."""
    same = [n for n in names if library.file_name(n) == library.file_name(wanted)]
    return same[0] if same else pick(names)


def _comfy(m: "Engine", connected: bool) -> SetupItem:
    s, link = m.settings.current, m.link
    item = SetupItem(id="comfy", state="ok" if connected else "missing", title="ComfyUI")
    address = link.host().split("://", 1)[1]
    if not link.local and not (s.output_folder and s.lora_folder):
        item.state, item.action = "missing", SetupAction(kind="folder")
        item.detail = _("{address} is another computer. This version works with a ComfyUI on this computer. To try it anyway, share that computer's "
                        "output and LoRA folders and choose them in Settings > Folders.", address=address)
    elif connected:
        item.detail = _("Version {version}, connected at {address}", version=link.version, address=address) if link.version else _("Connected at {address}", address=address)
    elif link.state == "starting":
        item.state, item.detail = "unknown", _("ComfyUI is starting.")
    elif s.comfy_address:
        item.detail = _("ComfyUI does not answer at {address}. Start it, or clear the address to find it automatically.", address=address)
        item.action = SetupAction(kind="start" if link.local and comfy.find_launcher(s.comfy_launcher) else "address")
    elif s.comfy_launcher and not Path(s.comfy_launcher).is_file():
        item.detail = _("The chosen program was not found: {path}", path=s.comfy_launcher)
        item.action = SetupAction(kind="choose_program")
    elif comfy.find_launcher(s.comfy_launcher):
        item.detail, item.action = _("ComfyUI is not running."), SetupAction(kind="start")
    else:
        item.detail = _("ComfyUI is not running. Start it yourself, or choose the program that starts it. For the portable version that is run_nvidia_gpu.bat.")
        item.action = SetupAction(kind="choose_program")
    return item


def _folder(m: "Engine", field: str, title: str, path: str, connected: bool) -> SetupItem:
    item = SetupItem(id=field, state="ok", title=title, detail=path)                    # type: ignore[arg-type]
    if path and Path(path).is_dir():
        return item
    if not path and not connected:
        item.state, item.detail = "unknown", _("Found once ComfyUI is running.")
        return item
    item.state, item.action = "missing", SetupAction(kind="folder", value=field)
    item.detail = _("Folder not found: {path}", path=path) if path else _("ComfyUI did not tell where this folder is. Choose it.")
    return item


def _models(m: "Engine", client: comfy.ComfyClient, connected: bool) -> tuple[list[SetupItem], dict[str, dict[tuple[str, str], str]], bool]:
    """(items, files that can go into the templates by family, whether one family is complete)"""
    items: list[SetupItem] = []
    offers: dict[str, dict[tuple[str, str], str]] = {}
    complete = {"anima": connected, "sdxl": connected}
    workflows = {f: m.templates.load(f).workflow for f in complete}
    for key, family, title, node, field, folder, pick in _model_items():
        files = loader_files(workflows[family], node, field)
        if not files:                       # a template copied from a workflow with other loaders
            continue
        item = SetupItem(id=key, state="unknown", title=title, detail=_("Checked once ComfyUI is running."))
        items.append(item)
        if not connected:
            continue
        names = client.node_options(node, field) or []
        absent = [f for f in files if f not in names]
        if not absent:
            item.state, item.detail = "ok", ", ".join(files)
            continue
        complete[family] = False
        wanted, other = absent[0], _replacement(absent[0], names, pick)
        if other:
            offers.setdefault(family, {})[(node, field)] = other
            item.state, item.action = "optional", SetupAction(kind="use_model", value=other)
            item.detail = _("The template uses {wanted}, which ComfyUI does not have. {other} fits too.", wanted=wanted, other=other)
            continue
        base = m.link.directory("base")
        place = str(Path(base) / "models" / folder) if base else f"ComfyUI\\models\\{folder}"
        item.state = "missing"
        if family == "sdxl":
            item.detail = _("Put any SDXL or Illustrious checkpoint in {folder}. Not needed if you use Anima.", folder=place)
        else:
            item.detail = _("Download {file} and put it in {folder}.", file=wanted.replace("/", "\\").rsplit("\\", 1)[-1], folder=place)
            item.action = SetupAction(kind="link", value=ANIMA_PAGE)
    ready = any(complete.values())
    for item in items:                      # one family is enough to start
        if item.state == "missing" and (ready or item.id == "sdxl_model"):
            item.state = "optional"
    return items, offers, ready


def _extras(m: "Engine", client: comfy.ComfyClient, connected: bool) -> list[SetupItem]:
    items = []
    for key, title, method in (("upscale", _("Upscale model"), "esrgan"), ("face", _("Fix face"), "face")):
        item = SetupItem(id=key, state="unknown", title=title, detail=_("Checked once ComfyUI is running."))        # type: ignore[arg-type]
        if connected:
            gaps = upscale.missing(m, method, client)
            if key == "face":               # the upscale model has its own line
                shared = [g["missing"] for g in upscale.missing(m, "esrgan", client)]
                gaps = [g for g in gaps if g["missing"] not in shared]
            item.state = "optional" if gaps else "ok"
            item.detail = " ".join(f"{g['missing']}. {g['solution']}" for g in gaps) or _("Ready")
        items.append(item)
    return items


def _read(m: "Engine") -> tuple[Setup, dict[str, dict[tuple[str, str], str]]]:
    connected = m.link.check()
    client = m.link.client()                # the address may change while this runs
    first = _comfy(m, connected)
    output = _folder(m, "output_folder", _("Output folder"), m.output_dir(), connected)
    lora = _folder(m, "lora_folder", _("LoRA folder"), m.lora_dir(), connected)
    try:
        models, offers, ready = _models(m, client, connected)
        extras = _extras(m, client, connected)
    except comfy.ComfyError as exc:         # closed in the meantime
        first.state, first.detail, connected = "missing", str(exc), False
        models, offers, ready = _models(m, client, False)
        extras = _extras(m, client, False)
    done = first.state == output.state == "ok"
    return Setup(connected=done, models=ready, items=[first, output, lora, *models, *extras]), offers


def check(m: "Engine") -> Setup:
    return _read(m)[0]


def use_models(m: "Engine", ids: list[str]) -> None:
    offers: dict[str, dict[tuple[str, str], str]] = _read(m)[1]
    for key, family, _title, node, field, *_rest in _model_items():
        if ids and key not in ids:
            offers.get(family, {}).pop((node, field), None)
    for family, files in offers.items():
        if files:
            m.templates.use_files(family, files)
