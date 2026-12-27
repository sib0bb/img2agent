"""Fake ComfyUI with made-up data for the window tests and the screenshots.

    python tests/fake_server.py --root <data root> [--sample] [--training]

Prints one JSON line when ready ({"url", "output", "lora"}), then takes one command per line from stdin (parts split by tabs):
hold | drop | close | status | error <0/1> | steps <count> <seconds> | lora-move <old> <new> | epoch <training> <no> | folder <old> <new> |
lora-change <name> | warning <name> <count> | noise. Ends when stdin closes."""

from __future__ import annotations

import argparse
import io
import json
import math
import random
import re
import sys
from pathlib import Path
from typing import Any

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from conftest import add_anima, add_sdxl, make_engine, wait  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from PIL.PngImagePlugin import PngInfo  # noqa: E402
from fake_comfy import ANIMA_KEYS, SDXL_KEYS, FakeComfy, write_lora  # noqa: E402

from img2agent import comfy, models  # noqa: E402

SERIES = {
    "Lighthouse": ["Alice", "Dana", "Captain Reed", "Coral", "Gale"], "Paper Workshop": ["Bonnie", "Ivy", "Cotton", "Theo"],
    "Night Train": ["Asia", "Fay", "Conductor Nell", "Ruby", "Selene", "Stella"], "Winter Garden": ["Cherry", "Carnation", "Lilac", "Daffodil"],
    "Old Clock Tower": ["Scorpio", "Blair", "Pendulum", "Sprocket"], "Red Kite": ["Carol", "Daphne", "Owen"],
}
SCENES = ["upper body, city street at night, neon lights, rain, looking back", "forest, sunbeam, upper body, reading a book",
          "sitting on rooftop, night, city lights, moon, scarf", "full body, beach, blue sky, summer dress, wind",
          "close-up portrait, classroom, sunset light", "train window, morning light, tea, sweater"]


def scenery(workflow: dict[str, Any], noise: bool = False, upscaled: tuple[int, int] | None = None) -> bytes:
    """A made-up landscape that depends on the seed, in real size and with the workflow inside."""
    nodes = list(workflow.values())
    size = next(((n["inputs"]["width"], n["inputs"]["height"]) for n in nodes if "width" in n["inputs"] and "height" in n["inputs"]), (832, 1216))
    size = upscaled or size
    seed = next((n["inputs"]["seed"] for n in nodes if isinstance(n["inputs"].get("seed"), int)), 1)
    info = PngInfo()
    info.add_text("prompt", json.dumps(workflow))
    out = io.BytesIO()
    text = max((str(n["inputs"].get("text", "")) for n in nodes), key=len, default="")
    loras = [(n["inputs"]["lora_name"], n["inputs"]["strength_model"]) for n in nodes if "lora_name" in n["inputs"]]
    epoch = next((int(m.group(1)) for name, _ in loras if (m := re.search(r"-(\d+)\.safetensors$", name))), 0)
    tint = epoch * sum(s for _, s in loras)
    image = draw_scene(seed + sum(text.encode()) % 997, size, tint)
    if noise:
        image = Image.blend(image, Image.effect_noise(size, 60).convert("RGB"), 0.12)
    image.save(out, "PNG", pnginfo=info, compress_level=1)
    return out.getvalue()


def draw_scene(seed: int, size: tuple[int, int], tint: float = 0) -> Image.Image:
    """tint: the small change of the same scene from epoch to epoch."""
    rng = random.Random(seed)
    w, h = size
    top, low, hill = rng.choice([((22, 32, 74), (232, 138, 110), (38, 44, 80)), ((82, 150, 214), (236, 228, 204), (52, 110, 96)),
                                 ((28, 24, 52), (92, 84, 160), (24, 26, 50)), ((240, 176, 128), (250, 226, 190), (142, 84, 92)),
                                 ((112, 186, 196), (222, 240, 230), (44, 92, 108))])
    strip = Image.new("RGB", (1, 64))
    for y in range(64):
        strip.putpixel((0, y), tuple(round(a + (b - a) * y / 63) for a, b in zip(top, low)))
    image = strip.resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(image)
    r = w * rng.uniform(0.07, 0.13)
    x, y = w * rng.uniform(0.2, 0.8), h * rng.uniform(0.15, 0.4)
    y += tint * h * 0.004
    r *= 1 + tint * 0.012
    draw.ellipse((x - r, y - r, x + r, y + r), fill=(250, 236, max(60, 200 - round(tint * 6))))
    for layer in range(4):
        base, phase, step = h * (0.52 + layer * 0.13), rng.uniform(0, 6.3), rng.uniform(1.5, 3.5)
        ridge = [(px, base + h * 0.05 * math.sin(phase + step * px / w * 3) + h * 0.02 * math.sin(phase * 2 + px / w * 19)) for px in range(0, w + 9, 8)]
        shade = tuple(round(c * (1.25 - layer * 0.25)) for c in hill)
        draw.polygon([(0, h), *ridge, (w, h)], fill=shade)
    return image


comfy.OPTIONS_TTL = 0.0          # a new LoRA shows up at once


class Stage:
    def __init__(self, root: Path) -> None:
        self.fake = FakeComfy()
        self.fake.painter = lambda flow: scenery(flow, upscaled=self.fake.upscaled_size(flow))
        base = root.parent / "ComfyUI"
        self.fake.output_dir = base / "output"
        self.fake.output_dir.mkdir(parents=True, exist_ok=True)
        self.loras = base / "models" / "loras"
        self.fake.loras = []
        self.m = make_engine(root, self.fake.url)

    def lora(self, name: str, sdxl: bool = False, note: str = "", **meta: str) -> str:
        path = write_lora(self.loras / name.replace("\\", "/"), SDXL_KEYS if sdxl else ANIMA_KEYS, meta or None)
        if note:
            path.with_suffix(".txt").write_text(note, encoding="utf-8")
        self.fake.loras.append(name)
        return name

    def character(self, series: str, name: str) -> Any:
        key = name.split()[-1].lower()
        lora = self.lora(f"{series}\\{key}_anima.safetensors", note=f"https://example.com/loras/{key}\nTRIGGER: {key}_xy\nCANON OUTFIT: blue coat, scarf\nThis note is made up.")
        v = add_anima(self.m, f"{name} (Anima)", base=f"masterpiece, best quality, score_7, 1girl, {key}_xy, brown hair,")
        self.patch(v.id, lora_add=[models.AddLora(name=lora)])
        doc = self.m.characters.version(v.id)[0]
        self.m.characters.update_character(doc["id"], "user", name=name)
        return self.m.characters.version(v.id)

    def patch(self, version: str, **change: Any) -> None:
        from img2agent import adding

        adding.edit(self.m, version, models.VariantChanges(**change), "user")

    def produce(self, source: str, versions: list[str], prompt: str, count: int, stop_after: int = 0) -> None:
        from img2agent import planner

        plan = planner.build(self.m, models.GenerationRequest(characters=versions, prompt=prompt, count=count))
        if stop_after:
            self.fake.fail_runtime_at = {len(self.fake.submitted) + n for n in range(stop_after + 1, count + 1)}
        job = self.m.queue.add(plan, source)
        wait(lambda: self.m.queue.row(job)["status"] in ("finished", "stopped"), 60)

    def seed(self, rich: bool) -> None:
        self.m.settings.update({"backup_count": 5, "training_folder": "LoRA Test"})
        chosen = SERIES if rich else {k: v[:3] for k, v in list(SERIES.items())[:2]}
        made = [self.character(series, name) for series, names in chosen.items() for name in names]
        self.lora("Lighthouse\\Artstyle\\lantern_artstyle.safetensors")
        self.lora("New\\daisy_anima.safetensors", note="https://example.com/loras/daisy\ndaisy_xy, green eyes, white hair")
        self.lora("SDXL\\alice_sdxl.safetensors", sdxl=True)
        first, version = made[0]
        copy = self.m.characters.create(self._copy(version, "Alice Artstyle"), "user", "Alice", first["id"])[1]
        self.patch(copy.id, name="Artstyle", lora_add=[models.AddLora(name="lantern_artstyle")])
        sdxl = add_sdxl(self.m, "Alice SDXL", loras=0)
        self.m.characters.merge(first["id"], [self.m.characters.version(sdxl.id)[0]["id"]], "user")
        self.patch(sdxl.id, name="SDXL")
        for doc, _ in made[:1] + made[3:5] + made[7:9]:
            self.m.characters.update_character(doc["id"], "user", favorite=True)
        if not rich:
            return
        for n in range(90):                       # as crowded as a real library
            series = list(SERIES)[n % len(SERIES)]
            v = add_anima(self.m, f"Extra {n + 1:02d} (Anima)", base=f"1girl, extra{n}_xy,")
            doc = self.m.characters.version(v.id)[0]
            self.m.characters.update_character(doc["id"], "user", name=f"Extra {n + 1:02d}", series=series)
        self.lab()
        self.training("night_train", [6, 8], "train_xy")
        self.m.start()
        for n, scene in enumerate(SCENES):
            versions = [made[n * 3][1].id]
            self.produce("llm:Claude" if n % 2 else "user", versions, scene, 3 + n % 2, stop_after=2 if n == 4 else 0)
        ref = self.m.outputs.list(limit=3).items[1].image
        self.m.outputs.toggle_star(ref)

    def training(self, name: str, epochs: list[int], trigger: str = "lantern_xy") -> None:
        for e in epochs:
            self.lora(f"LoRA Test\\{name}-{e:06d}.safetensors", ss_output_name=name, ss_epoch=str(e), ss_num_epochs="20", ss_steps=str(e * 90),
                      ss_network_dim="32", ss_network_alpha="16", ss_learning_rate="1e-4", ss_sd_model_name="anima_baseV10.safetensors",
                      ss_dataset_dirs=json.dumps({"5_x": {"img_count": 14}}), ss_tag_frequency=json.dumps({"5_x": {trigger: 14, "1girl": 14, "scarf": 6}}))

    def lab(self) -> None:
        """Epoch test: two sibling trainings, a dataset with captions and test prompts."""
        self.training("lantern_girl_A", [8, 10, 12, 14])
        self.training("lantern_girl_B", [9, 11], "lanternb_xy")
        frames = self.loras.parents[2] / "dataset" / "lantern girl A" / "final"
        frames.mkdir(parents=True, exist_ok=True)
        for n in range(1, 15):
            draw_scene(900 + n, [(832, 1216), (1216, 832), (1024, 1024)][n % 3]).save(frames / f"frame {n:02d}.png", compress_level=1)
            (frames / f"frame {n:02d}.txt").write_text(f"lantern_xy, 1girl, {SCENES[n % len(SCENES)]}", encoding="utf-8")
        self.m.settings.update({"training_folder": "LoRA Test", "dataset_folder": str(frames.parents[1])})

    def _copy(self, version: Any, name: str) -> Any:
        import copy

        new = copy.deepcopy(version)
        new.id, new.full_name = "", name
        return new


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--sample", action="store_true", help="a large library for the screenshots")
    parser.add_argument("--training", action="store_true", help="trainings and a dataset for the epoch test")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    stage = Stage(root)
    stage.seed(args.sample)
    if args.training and not args.sample:
        stage.lab()
    stage.m.close()
    fake = stage.fake
    fake.ws_steps, fake.ws_step_delay, fake.ws_previews = 4, 0.05, True
    print(json.dumps({"url": fake.url, "output": str(fake.output_dir), "lora": str(stage.loras)}), flush=True)
    for line in sys.stdin:
        command, *rest = line.strip().split("\t")
        if command == "hold":
            fake.hold.clear()
        elif command == "drop":
            fake.hold.set()
        elif command == "steps":
            fake.ws_steps, fake.ws_step_delay = int(rest[0]), float(rest[1])
        elif command == "error":
            fake.fail_all = rest == ["1"]
        elif command == "lora-move":
            (stage.loras / rest[1]).parent.mkdir(parents=True, exist_ok=True)
            (stage.loras / rest[0].replace("\\", "/")).rename(stage.loras / rest[1].replace("\\", "/"))
            fake.loras[fake.loras.index(rest[0])] = rest[1]
        elif command == "epoch":
            stage.training(rest[0], [int(rest[1])])
        elif command == "folder":
            (stage.loras / rest[0]).rename(stage.loras / rest[1])
            fake.loras[:] = [n.replace(rest[0] + "\\", rest[1] + "\\") for n in fake.loras]
        elif command == "lora-change":
            path = stage.loras / rest[0].replace("\\", "/")
            path.write_bytes(path.read_bytes() + b"\0\0")
        elif command == "noise":          # an image that does not compress, so decoding takes a realistic time
            fake.painter = lambda flow: scenery(flow, noise=True, upscaled=fake.upscaled_size(flow))
        elif command == "warning":
            fake.lora_warnings[rest[0]] = int(rest[1])
        elif command == "close":
            fake.close()
        elif command == "status":
            print(json.dumps({"sent": len(fake.submitted), "interrupted": fake.interrupts}), flush=True)
            continue
        print(json.dumps({"ok": command}), flush=True)
    fake.hold.set()


if __name__ == "__main__":
    main()
