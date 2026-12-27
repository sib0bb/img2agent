"""img2agent command: the thin client agents use from a terminal.

Output rule: no line that would not change the agent's next step, and nothing the caller sent is repeated.
Exit codes: 0 ok · 1 error · 2 wrong usage · 3 not found/ambiguous · 4 approval or permission needed ·
5 no ComfyUI or engine · 6 job finished incomplete · 130 stopped waiting (the job goes on)."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

from img2agent import AppError, fileio
from img2agent.client import Engine, data_root, utf8_streams

SHEET = 320
_EXITS = {"not_found": 3, "uncertain": 3, "option_missing": 3, "needs_approval": 4, "permission": 4, "llm_disabled": 4,
          "comfy_closed": 5, "comfy": 5, "engine": 5}
#: Command version of hints the engine writes in API terms.
_HINTS = {"needs_approval": "If the user explicitly asked for this number, add --approved; otherwise ask (or --ask-approval: they approve it in the app)."}
Reply = tuple[str, Any, int]                  # (text, --json data, exit code)


# --- Format ----------------------------------------------------------------------------------------

def duration(seconds: float | None) -> str:
    seconds = float(seconds or 0)
    return f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min" if seconds < 5400 else f"{seconds / 3600:.1f} h"


def count_of(images: int) -> str:
    return f"{images} image" + ("s" if images != 1 else "")


def number_ranges(values: list[int]) -> str:
    """1,2,3,7 -> "1-3,7"; the order is kept."""
    out: list[list[int]] = []
    for v in values:
        if out and v == out[-1][1] + 1:
            out[-1][1] = v
        else:
            out.append([v, v])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def file_ranges(names: list[str]) -> str:
    """Name_00012_.png … Name_00015_.png -> "Name_{00012-00015}_.png"."""
    out: list[list[str]] = []                 # [head, first, last, tail]
    for name in names:
        match = re.fullmatch(r"(.*_)(\d+)(_[^/]*)", name)
        head, number, tail = match.groups() if match else (name, "", "")
        last = out[-1] if out else None
        if last and number and (last[0], last[3]) == (head, tail) and len(last[2]) == len(number) and int(number) == int(last[2]) + 1:
            last[2] = number
        else:
            out.append([head, number, number, tail])
    return ", ".join(f"{h}{a}{t}" if a == b else f"{h}{{{a}-{b}}}{t}" for h, a, b, t in out)


def show_path(path: str, root: Path) -> str:
    """Short path when the command runs in the data folder."""
    try:
        return str(Path(path).relative_to(root)) if Path.cwd() == root else path
    except (ValueError, OSError):
        return path


def groups_of(images: list[dict[str, Any]], detailed: bool) -> list[tuple[str, list[dict[str, Any]]]]:
    """Result groups: per character; in grids and denoise trials, by label."""
    out: dict[str, list[dict[str, Any]]] = {}
    for image in images:
        label = image["label"]
        key = label.rpartition(" / ")[2] if detailed else " ".join(re.findall(r"denoise [\d.]+", label))
        out.setdefault(f"{image['character']}\t{key}", []).append(image)
    return [(key.partition("\t")[2], found) for key, found in out.items()]


def size_change(image: dict[str, Any]) -> str:
    before, after = image.get("input_size"), image.get("size")
    return f"{before[0]}x{before[1]} → {after[0]}x{after[1]}" if before and after else ""


def result_text(data: dict[str, Any], root: Path, known_seeds: bool = False) -> Reply:
    job, images = data["job"], data["images"]
    done, total, state = job["completed"], job["total"], job["status"]
    short = job["id"].rpartition("-")[2]
    lines = []
    if data.get("hidden"):
        lines.append(f"{done}/{total} images ready; these are the user's own test prompts, so only the user sees the result.")
    groups = groups_of(images, job["kind"] == "grid")
    seeds = [number_ranges([i["seed"] for i in found if i["seed"] is not None]) for _, found in groups]
    common = len(set(seeds)) == 1
    for (label, found), own in zip(groups, seeds):
        line = (f"{label}: " if label else "") + file_ranges([i["image"] for i in found])
        lines.append(line + (f" seed {own}" if own and not known_seeds and not common else ""))
    if common and seeds[0] and not known_seeds:
        lines[-1] += f" seed {seeds[0]}" + (" (each)" if len(groups) > 1 else "")
    changes = [size_change(i) for i in images]
    if job["kind"] == "upscale" and any(changes):
        lines += [changes[0]] if len(set(changes)) == 1 else [f"{i['image']}: {c}" for i, c in zip(images, changes)]
    if job["kind"] == "grid" and (images or data.get("hidden")):
        lines.append(("" if data.get("hidden") else f"seed {number_ranges(list(dict.fromkeys(i['seed'] for i in images)))} (in row order) · ")
                     + "the grid is in the app's Lab")
    lines += [f"contact: {show_path(p, root)}" for p in data["contact"]]
    lines += [f"ERROR {e}" for e in data["errors"]]
    code = 0
    if state in ("queued", "running", "awaiting_approval"):
        what = {"queued": "queued", "running": "running", "awaiting_approval": "waiting for the user's approval in the app"}[state]
        lines.append(f"{done}/{total} {what}" + (f", ~{duration(job['seconds_left'])}" if job["seconds_left"] else "") + f". To wait: img2agent last {short} --wait")
    elif state == "paused":
        lines.append(f"{done}/{total}, job paused: {job['message']} When fixed: img2agent resume {short}")
        code = 5
    elif done < total:
        lines.append(f"{done}/{total}. {job['message']} Missing ones: img2agent resume {short}")
        code = 6
    return "\n".join(lines), data, code


def plan_text(plan: dict[str, Any], full: bool) -> str:
    rows = plan["rows"]
    lines = [f"{count_of(plan['total'])}, ~{duration(plan['estimated_seconds'])}" + (f"; limit {plan['approval_limit']}: --approved if the user asked for this number" if plan["needs_approval"] else "")]
    lines += plan["notes"]
    for title, key in (("dropped, already in the base", "dropped"), ("MISSING required tags", "missing")):
        seen: dict[str, list[int]] = {}
        for row in rows:
            for tag in row[key]:
                seen.setdefault(tag, []).append(row["no"])
        if seen:
            lines.append(f"{title}: " + ", ".join(t + (f" (#{number_ranges(n)})" if len(n) < len(rows) else "") for t, n in seen.items()))
    for chain in plan["chains"]:
        lines.append(f"LoRA {chain['name']}: " + " | ".join(f"{l['no']} {lora_name(l['name'])} {l['strength']:g}" for l in chain["loras"]))
    if full:
        lines += [f"#{r['no']} {r['character']}: {r['final_prompt']}" for r in rows]
    return "\n".join(lines)


def lora_name(name: str) -> str:
    return re.split(r"[\\/]", name)[-1].removesuffix(".safetensors")


# --- Jobs (shared by the command and MCP) ---------------------------------------------------------------------

def waiting_line(queue: dict[str, Any], job_id: str) -> str:
    """One line if other jobs are ahead, otherwise empty."""
    jobs = [j for j in [queue["running"], *queue["queued"]] if j]
    mine = next((n for n, j in enumerate(jobs) if j["id"] == job_id), None)
    if mine is None:
        return ""
    ahead = [j for j in jobs[:mine] if j["status"] in ("running", "queued")]
    left = duration(sum(j["seconds_left"] or 0 for j in ahead))
    if jobs[mine]["held"]:
        return f"An epoch test holds the queue (~{left}); the job starts by itself when it finishes."
    return f"Queued: jobs ahead: {len(ahead)} (~{left})." if ahead else ""


def follow(e: Engine, started: dict[str, Any], *, wait: bool, sheet: int = 0, known_seeds: bool = False,
           notify: Callable[[str], None] | None = None, seconds: float = 0) -> Reply:
    """Waits until the started job finishes."""
    job = started["job"]
    short = job["id"].rpartition("-")[2]
    if job["status"] == "awaiting_approval":
        return f"The job is waiting for the user's approval in the app. After that: img2agent last {short} --wait", started, 0
    if job["status"] in ("queued", "running"):
        line = waiting_line(e.get("/queue"), job["id"])
        if line and notify:
            notify(line)
        if not wait:
            text = f"Started: {count_of(job['total'])}, ~{duration(job['seconds_left'])}. Result: img2agent last {short} --wait"
            return text, started, 0
    try:
        data = e.get(f"/jobs/{job['id']}/wait", contact=sheet or None, duration=seconds or None)
    except KeyboardInterrupt:
        return f"Stopped waiting, the job goes on. Check: img2agent last {short} · stop: img2agent stop {short}", started, 130
    return result_text(data, e.root, known_seeds)


def produce(e: Engine, body: dict[str, Any], *, full: bool = False, **options: Any) -> Reply:
    out = e.post("/generate", {"short_seed": True, **body})
    if out["plan"]:
        return plan_text(out["plan"], full), out, 0
    return follow(e, out, **options)


def status(e: Engine, start: bool = False) -> Reply:
    data = e.get("/status")
    if start and data["comfy"]["status"] != "open":
        e.post("/comfy/start")
        data = e.get("/status")
    comfy, queue = data["comfy"], data["queue"]
    state = {"open": "open", "closed": "closed, opens when a generation starts"}.get(comfy["status"], "starting")
    lines = [f"ComfyUI {state} · max {data['approval_limit'] or 'unlimited'} images without approval · output folder {data['output_folder']}"]
    names = {"running": "running", "queued": "queued", "paused": "paused", "awaiting_approval": "needs approval"}
    for job in [queue["running"], *queue["queued"]]:
        if job:
            lines.append(f"{job['id'].rpartition('-')[2]} {job['title']} {job['completed']}/{job['total']} {names[job['status']]}"
                         + (" (waiting for the epoch test)" if job["held"] else "") + (f" ~{duration(job['seconds_left'])}" if job["seconds_left"] else "")
                         + (f" [{'agent' if job['source'].startswith('llm') else 'user'}]"))
    return "\n".join(lines), data, 0


def setup(e: Engine) -> Reply:
    data = e.get("/setup")
    marks = {"missing": "MISSING", "optional": "optional", "unknown": "not checked"}
    lines = [f"{marks[i['state']]} · {i['title']}: {i['detail']}" for i in data["items"] if i["state"] != "ok"]
    ready = data["connected"] and data["models"]
    return "\n".join(["Ready to generate." if ready else "Not ready to generate.", *lines]), data, 0


def characters(e: Engine, text: str = "") -> Reply:
    data = e.get("/characters")
    words = text.casefold().split()
    data = [k for k in data if all(w in " ".join([k["name"], k["series"], *(s["full_name"] for s in k["variants"])]).casefold() for w in words)]
    if not data:
        return "No matching character.", data, 3
    series: dict[str, list[str]] = {}
    for k in data:
        default = next((s for s in k["variants"] if s["id"] == k["default"]), k["variants"][0])
        extra = [s["name"] for s in k["variants"] if s is not default]
        family = "" if default["family"] == "anima" else " SDXL"
        series.setdefault(k["series"] or "No series", []).append(k["name"] + family + (f" (/{', /'.join(extra)})" if extra else ""))
    return "\n".join(f"{name}: {', '.join(rows)}" for name, rows in sorted(series.items())), data, 0


def version_text(s: dict[str, Any], full: bool = False) -> list[str]:
    head = [s["full_name"], s["family"], f"{s['width']}x{s['height']}", f"{s['steps']} steps", f"CFG {s['cfg']:g}" if s["cfg"] is not None else ""]
    if s.get("seconds"):
        head.append(f"~{s['seconds']:.0f} s/image")
    if full:
        head += [str(s["sampler"]), str(s["scheduler"]), lora_name(s["model"] or ""), f"file name {s['prefix']}"]
    lines = [" · ".join(x for x in head if x), f"base: {s['base_prompt'] or '(empty)'}"]
    if s["negative"] and (full or s["family"] == "sdxl"):       # Anima at CFG 1 mostly ignores the negative
        lines.append(f"negative: {s['negative']}")
    lines.append(lora_line(s))
    lines += [f"PROBLEM: {p['name']} is missing" + (f"; fix: img2agent character-edit \"{s['full_name']}\" --repair" if p["suggestion"] else "") for p in s["problems"]]
    return lines + s["warnings"]


def lora_line(s: dict[str, Any]) -> str:
    return "LoRA: " + " | ".join(f"{l['no']} {lora_name(l['name'])} {l['strength']:g}" for l in s["loras"]) if s["loras"] else "no LoRA"


def version_change(old: dict[str, Any], new: dict[str, Any]) -> str:
    """Another variant in one line: its LoRAs and what differs from the first variant."""
    out = [lora_line(new)]
    size = lambda s: f"{s['width']}x{s['height']}"            # noqa: E731
    out += [f"{label}{value(new)}" for label, value in (("", lambda s: s["family"]), ("", size), ("steps ", lambda s: s["steps"]), ("CFG ", lambda s: s["cfg"]))
            if value(old) != value(new)]
    before, after = ([t.strip() for t in s["base_prompt"].split(",") if t.strip()] for s in (old, new))
    plus, minus = [t for t in after if t not in before], [t for t in before if t not in after]
    out += [f"base {sign}{', '.join(tags)}" for sign, tags in (("+ ", plus), ("− ", minus)) if tags]
    return " · ".join(out)


def character(e: Engine, name: str, full: bool = False) -> Reply:
    k = e.get(f"/characters/{name}")
    key = " ".join(name.split()).casefold()
    chosen = next((s for s in k["variants"] if key in (s["full_name"].casefold(), s["id"], f"{k['name']}/{s['name']}".casefold())), None)
    chosen = chosen or next((s for s in k["variants"] if s["id"] == k["default"]), k["variants"][0])
    lines = version_text(chosen, full)
    lines += [f"{k['name']}/{s['name']}: {version_change(chosen, s)}" for s in k["variants"] if s is not chosen]
    lines += [f"user's note: {k['note']}"] if k["note"] else []
    lines += ["NOTE", k["llm_note"]] if k["llm_note"] else []
    return "\n".join(lines), k, 0


def last(e: Engine, job: str = "last", *, wait: bool = False, sheet: int = 0, seconds: float = 0) -> Reply:
    if job == "last":                  # the agent's last job, not the user's
        queue = e.get("/queue")
        mine = [j for j in [queue["running"], *queue["queued"]] if j and j["source"].startswith("llm")]
        done = e.get("/jobs", source="llm", count=1)
        if not mine and not done:
            raise AppError("There is no agent job to show.", code="not_found")
        job = max([*mine, *done], key=lambda j: j["created"])["id"]
    return result_text(e.get(f"/jobs/{job}/wait", contact=sheet or None, duration=(seconds or None) if wait else 0.001), e.root)


def release(e: Engine, name: str) -> Reply:
    data = e.get(f"/release/{name}")
    info, t = data["info"], data["info"]["training"]

    def scores(row: dict[str, Any]) -> str:
        return ", ".join(f"{k} {v}" for k, v in row.get("score", {}).items())

    def rival(row: dict[str, Any]) -> str:
        other = f"{row['training']} " if row["training"] != info["winner"]["training"] else ""
        return f"{other}epoch {row['epoch']} (strength {row['strength']:g})" + (f" [{scores(row)}]" if scores(row) else "") + (f": {row['note']}" if row.get("note") else "")

    def pairs(*items: tuple[str, Any]) -> str:
        return " · ".join(f"{k} {v}" for k, v in items if v not in (None, "", []))

    lines = [] if data["released"] else ["NOT PREPARED FOR RELEASE: a winner is selected; the user makes its copy in the app with Prepare release."]
    lines.append(f"file: {data['file']} ({info['size_mb']:g} MB)")
    lines.append(pairs(("trigger:", info["trigger"]), ("strength", f"{info['suggested_strength']:g}"), ("family", info["model_family"]), ("base model", t["base_model"])))
    lines.append("training: " + pairs(("epoch", f"{t['epoch']}/{t['total_epoch']}" if t["total_epoch"] else t["epoch"]), ("steps", t["steps"]), ("dim/alpha", f"{t['dim']}/{t['alpha']}"),
                                    ("LR", t["lr"]), ("optimizer", t["optimizer"]), ("resolution", t["resolution"]), ("dataset", f"{t['dataset_image']} images" if t["dataset_image"] else "")))
    if t["featured_tags"]:
        lines.append("dataset tags (most frequent first): " + ", ".join(t["featured_tags"]))
    if scores(info["winner"]):
        lines.append(f"blind comparison ({info['blind_comparison_row']} rows; won/shown): {scores(info['winner'])}")
    lines += [f"WARNING: {w}" for w in info.get("warnings", [])]
    if info["winner"].get("note"):
        lines.append(f"user's note: {info['winner']['note']}")
    for title, key in (("finalist", "finalists"), ("eliminated", "eliminated_columns")):
        lines += [f"{title}: {rival(r)}" for r in info[key]]
    lines += [f"showcase {Path(v['file']).name} seed {v['seed']}: {v['prompt']}" for v in info["showcase"]] or ["no showcase images"]
    return "\n".join(lines), data, 0


def releases(e: Engine) -> Reply:
    data = e.get("/release-summary")
    rows = [r["name"] + (f" (epoch {r['epoch']}, {r['showcase']} showcase images)" if r["released"] else f" (epoch {r['epoch']} won, not prepared for release)") for r in data]
    return "\n".join(rows) or "No training has a winner yet.", data, 0


def guide(e: Engine, topic: str = "") -> Reply:
    if topic:
        data = e.get(f"/guide/{topic}")
        return data["message"], data, 0
    data = e.get("/guide")
    known = data["main"]
    more = [f"- `{t['name']}`: {t['description']}" for t in data["topics"] if f"`{t['name']}`" not in known]
    return "\n".join([known, *more]), data, 0


# --- Commands ---------------------------------------------------------------------------------------------------

def size_of(text: str) -> list[int]:
    match = re.fullmatch(r"\s*(\d+)\s*[xX×*]\s*(\d+)\s*", text)
    if not match:
        raise AppError(f"Size not understood: {text}", "Example: 832x1216", "usage")
    return [int(match.group(1)), int(match.group(2))]


def lora_of(text: str) -> dict[str, Any]:
    name, colon, strength = text.rpartition(":")
    try:
        return {"name": name, "strength": float(strength)} if colon and name else {"name": text}
    except ValueError:
        return {"name": text}


def pair_map(items: list[str], number: bool) -> dict[str, Any]:
    out = {}
    for part in (p for item in items for p in (item.split(",") if number else [item]) if p.strip()):
        key, equals, value = part.rpartition("=")
        key = key.strip() or "character"           # just "0.8": the character's own LoRA
        try:
            out[key] = float(value) if number else value.strip()
        except ValueError:
            raise AppError(f"LoRA value not understood: {part}", "Example: --lora-strength character=0.8,style=0.6", "usage") from None
        if not number and not equals:
            raise AppError(f"LoRA change not understood: {part}", 'Example: --lora-change "2=new_name"', "usage")
    return out


def overrides(a: argparse.Namespace) -> dict[str, Any]:
    out = {k: getattr(a, k) for k in ("steps", "cfg", "sampler", "scheduler", "model", "clip_skip", "negative") if getattr(a, k, None) is not None}
    if a.size:
        out["width"], out["height"] = size_of(a.size)
    if a.base is not None:
        out["base_prompt"] = a.base
    if a.lora_strength:
        out["lora_strength"] = pair_map(a.lora_strength, True)
    if getattr(a, "lora_change", None):
        out["lora_change"] = pair_map(a.lora_change, False)
    if a.lora_add:
        out["lora_add"] = [lora_of(x) for x in a.lora_add]
    if a.lora_remove:
        out["lora_remove"] = a.lora_remove
    return out


def read_prompts(source: str) -> str:
    if source != "-":
        path = Path(source)
        path = path if path.is_file() else data_root() / source
        if not path.is_file():
            raise AppError(f"Prompt file not found: {source}", code="not_found")
        return fileio.read_text_file(path)
    raw = sys.stdin.buffer.read()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("mbcs" if sys.platform == "win32" else "latin-1")


def split_names(items: list[str] | str) -> list[str]:
    return [n.strip() for item in ([items] if isinstance(items, str) else items) for n in item.split(",") if n.strip()]


def prompt_body(a: argparse.Namespace) -> tuple[dict[str, Any], bool]:
    """(request fields, whether the caller gave every seed)."""
    if a.file and a.prompt:
        raise AppError("Give the prompt either directly or with --file.", code="usage")
    if not a.file and not a.prompt:
        raise AppError("No prompt.", 'Example: img2agent generate "Character" "standing, smile" · for the base only: ""', "usage")
    if a.file:
        text = read_prompts(a.file)
        rows = [l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
        return {"prompt": text, "rows": True}, bool(rows) and all("|||" in l for l in rows)
    if a.prompt == [""]:
        return {"prompt": ""}, False
    return {"prompts": a.prompt}, all("|||" in p for p in a.prompt)


def cmd_generate(e: Engine, a: argparse.Namespace) -> Reply:
    if a.source:
        path = Path(a.source)
        if a.prompt or a.file:
            raise AppError("--source uses the image's prompt; give the changes with --add and --remove.", code="usage")
        body, known = {"source": str(path.resolve()) if path.is_file() else a.source, "add": a.add or "", "remove": split_names(a.remove or "")}, False
    else:
        if not a.character:
            raise AppError("missing: character", 'Example: img2agent generate "Character" "standing, smile"', "usage")
        if a.add or a.remove:
            raise AppError("--add and --remove only work with --source.", code="usage")
        body, known = prompt_body(a)
    body |= {"characters": split_names(a.character or ""), "count": a.count, "dry_run": a.dry_run, "approved": a.approved, "ask_approval": a.ask_approval,
             "use_base": not a.no_base, "negative_add": a.negative_add or "", "required": split_names(a.require or ""), "overrides": overrides(a) or None}
    if a.seed is not None:
        body["seed"], known = a.seed, True
    if a.img2img:
        path = Path(a.img2img)
        body["img2img"] = str(path.resolve()) if path.is_file() else a.img2img
        body["denoise"] = [float(x) for x in (a.denoise or "").split(",") if x.strip()]
    elif a.denoise:
        raise AppError("--denoise only works with --img2img.", code="usage")
    return produce(e, body, full=a.full, wait=not a.no_wait, sheet=a.contact, known_seeds=known, notify=a.notify)


def cmd_test(e: Engine, a: argparse.Namespace) -> Reply:
    body: dict[str, Any] = {"characters": split_names(a.character or ""), "loras": [lora_of(x) for x in a.lora], "saved": a.saved,
                            "sweep": a.sweep or "", "extra_loras": [lora_of(x) for x in a.extra_lora], "bare": a.bare, "name": a.name or "",
                            "dry_run": a.dry_run, "approved": a.approved, "size": size_of(a.size) if a.size else None}
    if not a.saved:
        text, _ = prompt_body(a)
        lines = text["prompt"].splitlines() if a.file else text.get("prompts", [""])
        body["prompts"] = [l for l in lines if l.strip() and not l.lstrip().startswith("#")]
    out = e.post("/test", body)
    if out["plan"]:
        return plan_text(out["plan"], False), out, 0
    return follow(e, out, wait=not a.no_wait, sheet=0 if a.saved else a.contact, known_seeds=True, notify=a.notify)


def cmd_variation(e: Engine, a: argparse.Namespace) -> Reply:
    out = e.post("/variation", {"image": a.image, "count": a.count, "similarity": a.similarity, "approved": a.approved})
    return follow(e, out, wait=not a.no_wait, sheet=a.contact, notify=a.notify)


def cmd_upscale(e: Engine, a: argparse.Namespace) -> Reply:
    method = "hires" if a.hires else "face" if a.face else "esrgan"
    names = [str(Path(g).resolve()) if Path(g).is_file() else g for g in a.images]
    if a.dry_run:
        rows = [e.get("/upscale/info", image=g) for g in names]
        missing = [m["missing"] for m in e.get("/upscale/ability").get(method, [])]
        lines = [f"{r['name']} {r['width']}x{r['height']}" + ("" if method == "esrgan" or r["redrawable"] else f": not suitable, {r['reason']}") for r in rows]
        return "\n".join(lines + ([f"missing in ComfyUI: {', '.join(missing)}"] if missing else [])), rows, 0
    out = e.post("/upscale", {"images": names, "method": method, "factor": a.factor, "strength": a.strength, "approved": a.approved})
    return follow(e, out, wait=not a.no_wait, sheet=a.contact, known_seeds=True, notify=a.notify)


def cmd_last(e: Engine, a: argparse.Namespace) -> Reply:
    if a.list:
        data = e.get("/jobs", count=a.list, source="llm")
        return "\n".join(f"{j['id'].rpartition('-')[2]} {j['title']} {j['completed']}/{j['total']} {j['first_prompt'][:60]}" for j in data) or "No finished agent jobs.", data, 0
    return last(e, a.no, wait=a.wait, sheet=a.contact)


def image_line(d: dict[str, Any]) -> str:
    note = (f" (upscale; prompt and seed are from: {d['source']})" if d["source"] else " (upscale, source not found)") if d["upscale"] else ""
    seed = "" if d["seed"] is None else f"seed {d['seed']} "
    return f"{seed}{d['width']}x{d['height']}{note}: {d['extra'] or '(no prompt)'}"


def cmd_image(e: Engine, a: argparse.Namespace) -> Reply:
    if a.names:
        data = [e.get("/image-info", image=n) for n in a.names]
        lines = [(f"{d['image']} " if len(data) > 1 else "") + image_line(d) for d in data]
    else:
        char = e.get(f"/characters/{a.character}")["id"] if a.character else ""
        data = e.get("/outputs", count=a.count, character=char, search=a.search or "")["items"]
        lines = [f"{d['image']} seed {d['seed']}" for d in data]
    if not data:
        return "No matching image.", data, 3
    if a.contact:
        sheets = e.post("/contact", {"images": [d["image"] for d in data], "cell": a.contact})["contact"]
        lines += [f"contact: {show_path(p, e.root)}" for p in sheets]
    return "\n".join(lines), data, 0


def cmd_stop(e: Engine, a: argparse.Namespace) -> Reply:
    if a.no:
        jobs = [a.no]
    else:
        queue = e.get("/queue")
        jobs = [j["id"] for j in [queue["running"], *queue["queued"]] if j and j["source"].startswith("llm") and j["status"] != "paused"]
        if not jobs:
            return "No agent job is running.", [], 0
    data = [e.post(f"/jobs/{j}/stop", {"now": a.now}) for j in jobs]
    return f"Stopped jobs: {len(data)}" + ("." if a.now else "; the current image will finish."), data, 0


def cmd_resume(e: Engine, a: argparse.Namespace) -> Reply:
    job = a.no
    if job == "last":
        job = last(e)[1]["job"]["id"]
    out = e.post(f"/jobs/{job}/resume", approved="true" if a.approved else None)
    return follow(e, out, wait=not a.no_wait, sheet=a.contact, notify=a.notify)


def cmd_loras(e: Engine, a: argparse.Namespace) -> Reply:
    data = e.get("/loras", search=" ".join(a.search), family=a.family or "", folder=a.folder or "")
    rows = data["loras"]
    if not rows:
        return "No matching LoRA.", data, 3
    if len(rows) == 1:
        one = e.get("/lora", name=rows[0]["name"])
        note = one["note"].strip()
        lines = [f"{one['name']} · {one['family'] or 'unknown family'}" + (f" · used by: {', '.join(one['used_by'])}" if one["used_by"] else "")]
        return "\n".join(lines + ([note[:1200] + (" …" if len(note) > 1200 else "")] if note else ["No note file."])), one, 0
    lines = [r["name"] + ("" if r["family"] == "anima" else f" [{r['family'] or '?'}]") + (f" · {', '.join(r['used_by'][:3])}" if r["used_by"] else "") for r in rows[:a.count]]
    if len(rows) > a.count:
        lines.append(f"+{len(rows) - a.count} more; narrow the search or use --count.")
    return "\n".join(lines), data, 0


def cmd_options(e: Engine, a: argparse.Namespace) -> Reply:
    data = e.get("/options")
    lines = [f"{k}: {', '.join(v)}" for k, v in data["models"].items()]
    return "\n".join([*lines, "sampler: " + ", ".join(data["samplers"]), "scheduler: " + ", ".join(data["schedulers"])]), data, 0


def cmd_tag(e: Engine, a: argparse.Namespace) -> Reply:
    text = read_prompts(a.file) if a.file else ", ".join(a.tags)
    where: dict[str, list[int]] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.lstrip().startswith("#"):
            for tag in re.sub(r"\|\|\|.*", "", line).split(","):
                if tag.strip() and number not in where.setdefault(tag.strip(), []):
                    where[tag.strip()].append(number)
    data = e.post("/tag-check", {"tags": list(where)})

    def place(tag: str) -> str:
        return f" (line {number_ranges(where[tag])})" if a.file and tag in where else ""

    lines = [f"{r['tag']}{place(r['tag'])}: not in the list" + (f"; close: {', '.join(r['suggestion'])}" if r["suggestion"] else "") if not r["original"] else f"{r['tag']}{place(r['tag'])}: the real tag is {r['original']}" for r in data]
    return "\n".join(lines) or "All of them are on Danbooru.", data, 0


def cmd_character_add(e: Engine, a: argparse.Namespace) -> Reply:
    parent = e.get(f"/characters/{a.to}") if a.to else None
    where = {"character_id": parent["id"], "variant_name": a.variant or ""} if parent else {}
    changes = overrides(a) or None
    if a.copy:
        source = e.get(f"/characters/{a.copy}")
        chosen = next((s for s in source["variants"] if a.copy.casefold() in (s["full_name"].casefold(), f"{source['name']}/{s['name']}".casefold())), None)
        version = chosen["id"] if chosen else source["default"]
        out = e.post("/variants", {"source": version, "name": a.variant or "", "full_name": a.name, "changes": changes, "separate_character": not a.variant})
    elif a.png:
        path = Path(a.png)
        image = str(path.resolve()) if path.is_file() else a.png
        if a.dry_run:
            data = e.get("/png-summary", image=image)
            return f"{data['family']} · {', '.join(f'{k} {v}' for k, v in data['settings'].items() if isinstance(v, (int, float, str)))}\nprompt: {data['prompt']}", data, 0
        out = e.post("/characters/png", {"image": image, "name": a.name, "base_prompt": a.base, "prefix": a.prefix or "", **where})
    else:
        lora = lora_of(a.lora) if a.lora else {}
        out = e.post("/characters", {"name": a.name, "lora": lora.get("name", ""), "lora_strength": lora.get("strength"), "style_lora": a.style or "", "family": a.family,
                                      "identity": a.identity, "settings": changes, "prefix": a.prefix or "", "dry_run": a.dry_run, **where})
    version = next(s for s in out["character"]["variants"] if s["id"] == out["variant_id"])
    lines = ["Not saved (dry run):" if out["dry_run"] else "Added:", *version_text(version)]
    if out["dry_run"] and a.lora:
        note = e.get("/lora", name=lora_of(a.lora)["name"])["note"].strip()
        lines.append(f"LoRA note: {note[:1200]}" if note else "The LoRA has no note file; ask the user for the trigger.")
    return "\n".join(lines), out, 0


def cmd_character_edit(e: Engine, a: argparse.Namespace) -> Reply:
    k = e.get(f"/characters/{a.character}")
    key = " ".join(a.character.split()).casefold()
    version = next((s for s in k["variants"] if key in (s["full_name"].casefold(), f"{k['name']}/{s['name']}".casefold())), None)
    version_id = version["id"] if version else k["default"]
    char = {key: value for key, value in (("name", a.name), ("series", a.series)) if value is not None} | ({"default": version_id} if a.default else {})
    edit = overrides(a) | {key: value for key, value in (("name", a.variant), ("prefix", a.prefix)) if value is not None}
    if not (char or edit or a.repair):
        raise AppError("Nothing to change was given.", code="usage")
    before = next(iter(e.get("/history", character=k["id"], count=1)), {"id": 0})["id"]
    if a.repair:
        e.post("/characters/repair", {"variants": [version_id]})
    if edit:
        e.call("PATCH", f"/variants/{version_id}", edit)
    if char:
        e.call("PATCH", f"/characters/{k['id']}", char)
    rows = [r for r in e.get("/history", character=k["id"], count=5) if r["id"] > before]
    diffs = [d for r in reversed(rows) for c in r["characters"] for d in c["diffs"]]
    return "\n".join(f"{d['field']}: {d['old'] or '(empty)'} -> {d['new'] or '(empty)'}" for d in diffs) or "Nothing changed.", diffs, 0


def cmd_template(e: Engine, a: argparse.Namespace) -> Reply:
    changes = overrides(a)
    if changes:
        if not a.family:
            raise AppError("Which template: anima or sdxl.", code="usage")
        data = [e.call("PATCH", f"/templates/{a.family}", {"changes": changes})]
    else:
        data = [t for t in e.get("/templates") if a.family in (None, t["family"])]
    return "\n".join(line for t in data for line in version_text(t["setting"], True)), data, 0


def cmd_release(e: Engine, a: argparse.Namespace) -> Reply:
    if not a.name:
        return releases(e)
    if a.showcase:
        name = e.get(f"/release/{a.name}")
        if not name["released"]:
            raise AppError("This LoRA is not prepared for release yet; showcase images cannot be added.", "The user has to finish Prepare release in the app first.")
        before = len(name["info"]["showcase"])
        data = e.post(f"/release/{name['name']}/showcase", {"images": [str(Path(g).resolve()) if Path(g).is_file() else g for g in a.showcase]})
        count = len(data["info"]["showcase"])
        return f"Images added: {count - before}, now in the showcase: {count}.", data, 0
    return release(e, a.name)


def cmd_note(e: Engine, a: argparse.Namespace) -> Reply:
    data = e.post("/note", {"target": a.target, "text": a.text, "replacement": a.replace or "", "section": a.section or ""})
    text = f"Replaced, was: {data['previous']}" if data["previous"] else "Added."
    return "\n".join(x for x in (text, data["warning"]) if x), data, 0


# --- Arguments -----------------------------------------------------------------------------------------------------

class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        text = re.sub(r"^unrecognized arguments: ", "unknown option: ", message)
        text = re.sub(r"^the following arguments are required: ", "missing: ", text)
        text = re.sub(r"^argument (\S+): invalid choice: (.+?) \(choose from (.*)\)$", r"\1: \2 is not an option; choose from \3", text)
        text = re.sub(r"^argument (\S+): expected .*", r"\1 needs a value", text)
        sys.stderr.write(f"ERROR {text} · {self.prog} --help\n")
        raise SystemExit(2)


def build() -> argparse.ArgumentParser:
    root = Parser(prog="img2agent", description="img2agent command for agents. Guide: img2agent guide", add_help=True)
    sub = root.add_subparsers(dest="command", required=True, metavar="command", parser_class=Parser)
    common = Parser(add_help=False)
    common.add_argument("--json", action="store_true", help="raw JSON for programs")
    running = Parser(add_help=False)
    running.add_argument("--contact", type=int, nargs="?", const=SHEET, default=0, metavar="PX", help="join the images in one sheet (cell size, 320)")
    running.add_argument("--no-wait", action="store_true", help="start the job without waiting for it")
    running.add_argument("--approved", action="store_true", help="the user explicitly asked for a number above the approval limit")

    def settings(p: argparse.ArgumentParser, lasting: bool) -> None:
        g = p.add_argument_group("settings" + ("" if lasting else " (this generation only)"))
        g.add_argument("--size", metavar="WxH")
        g.add_argument("--steps", type=int)
        g.add_argument("--cfg", type=float)
        g.add_argument("--sampler")
        g.add_argument("--scheduler")
        g.add_argument("--model", help="part of the name is enough")
        g.add_argument("--base", metavar="TEXT", help="the whole base prompt")
        g.add_argument("--lora-strength", action="append", metavar="NAME=STRENGTH", help="name: character, style, number in the chain or part of the name; several with commas")
        g.add_argument("--lora-add", action="append", metavar="NAME[:STRENGTH]")
        g.add_argument("--lora-remove", action="append", metavar="NAME")
        if lasting:
            g.add_argument("--negative", metavar="TEXT", help="the whole negative")
            g.add_argument("--clip-skip", type=int)
            g.add_argument("--lora-change", action="append", metavar="OLD=NEW")

    def add(name: str, fn: Callable[[Engine, argparse.Namespace], Reply], text: str, *parents: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=text, description=text, parents=[common, *parents])
        p.set_defaults(fn=fn)
        return p

    p = add("generate", cmd_generate, "Generate images and wait for them", running)
    p.add_argument("character", nargs="?", help="name; several with commas (same prompts, same seeds)")
    p.add_argument("prompt", nargs="*", help="each is a separate prompt; '||| 1000' at the end sets its seed")
    p.add_argument("--file", metavar="PATH", help="one prompt per line; - = stdin; '#require: a, b' and '#seed: N' apply to the lines after them")
    p.add_argument("--source", metavar="IMAGE", help="use this image's character, scene, seed and size; change it with --add / --remove")
    p.add_argument("--add", metavar="TAGS")
    p.add_argument("--remove", metavar="TAGS")
    p.add_argument("--count", type=int, default=1, help="images per prompt and character")
    p.add_argument("--seed", type=int, help="+1 for each repeat")
    p.add_argument("--negative-add", metavar="TAGS")
    p.add_argument("--require", metavar="TAGS", help="every prompt must contain them; if one is missing, nothing is generated")
    p.add_argument("--no-base", action="store_true", help="leave out the base prompt (and the LoRA trigger in it)")
    p.add_argument("--img2img", metavar="IMAGE")
    p.add_argument("--denoise", metavar="a,b", help="a separate image for each; default 0.6")
    p.add_argument("--dry-run", action="store_true", help="do not generate; show time, warnings and missing tags")
    p.add_argument("--full", action="store_true", help="with --dry-run, the combined prompts")
    p.add_argument("--ask-approval", action="store_true", help="start when the user approves it in the app")
    settings(p, False)

    p = add("characters", lambda e, a: characters(e, " ".join(a.search)), "Characters by series; /name = another variant (Character/name)")
    p.add_argument("search", nargs="*")
    p = add("character", lambda e, a: character(e, a.name, a.full), "Base prompt, settings and note of a character")
    p.add_argument("name")
    p.add_argument("--full", action="store_true", help="also sampler, model and negative")
    p = add("last", cmd_last, "Result of the agent's last job (or the given one)")
    p.add_argument("no", nargs="?", default="last")
    p.add_argument("--wait", action="store_true", help="wait until it finishes")
    p.add_argument("--list", type=int, nargs="?", const=10, metavar="N", help="the last N jobs")
    p.add_argument("--contact", type=int, nargs="?", const=SHEET, default=0, metavar="PX")
    p = add("image", cmd_image, "Seed and prompt (without the base) of a generated image; without a name: the newest")
    p.add_argument("names", nargs="*")
    p.add_argument("--character")
    p.add_argument("--search", help="part of the file name")
    p.add_argument("--count", type=int, default=10)
    p.add_argument("--contact", type=int, nargs="?", const=512, default=0, metavar="PX", help="small copy to look at (96-768)")
    p = add("upscale", cmd_upscale, "Upscale an image", running)
    p.add_argument("images", nargs="+")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--hires", action="store_true", help="redraws the whole image")
    mode.add_argument("--face", action="store_true", help="redraws only the face")
    p.add_argument("--factor", type=float, choices=(1.5, 2.0, 4.0), help="default 2; with --hires Anima 1.5, SDXL 2")
    p.add_argument("--strength", type=float, default=0.4, help="redraw strength (0.3-0.5)")
    p.add_argument("--dry-run", action="store_true")
    p = add("variation", cmd_variation, "Images similar to a generated one", running)
    p.add_argument("image")
    p.add_argument("--count", type=int, default=4)
    p.add_argument("--similarity", choices=("very-similar", "similar", "free"), default="similar")
    p = add("stop", cmd_stop, "Stop the agent's jobs (or the given one)")
    p.add_argument("no", nargs="?")
    p.add_argument("--now", action="store_true", help="also cut off the current image")
    p = add("resume", cmd_resume, "Generate only what is missing from an unfinished job", running)
    p.add_argument("no", nargs="?", default="last")
    p = add("status", lambda e, a: status(e, a.start), "ComfyUI, queue and limits")
    p.add_argument("--start", action="store_true", help="open ComfyUI if it is closed")

    add("setup", lambda e, a: setup(e), "What is missing to generate: ComfyUI, folders, model files")

    p = add("test", cmd_test, "Comparison grid: characters, LoRAs or values of one setting", running)
    p.add_argument("character", nargs="?", default="", help="several with commas; \"\" to test only with --lora")
    p.add_argument("prompt", nargs="*")
    p.add_argument("--file", metavar="PATH")
    p.add_argument("--saved", action="store_true", help="the user's test prompts; the result is only shown in the Lab")
    p.add_argument("--sweep", metavar="SETTING=a,b", help="cfg, steps, model, sampler, scheduler, resolution, lora, lora:<name>")
    p.add_argument("--lora", action="append", default=[], metavar="NAME[:STRENGTH]", help="also a column for a LoRA without a character")
    p.add_argument("--extra-lora", action="append", default=[], metavar="NAME[:STRENGTH]", help="a separate column for the character + this LoRA")
    p.add_argument("--bare", action="store_true", help="also a column without --extra-lora")
    p.add_argument("--size", metavar="WxH")
    p.add_argument("--name")
    p.add_argument("--dry-run", action="store_true")

    p = add("loras", cmd_loras, "Search LoRAs; a single result includes its note (trigger)")
    p.add_argument("search", nargs="*")
    p.add_argument("--family", choices=("anima", "sdxl"))
    p.add_argument("--folder")
    p.add_argument("--count", type=int, default=40)
    add("options", cmd_options, "Names of models, samplers and schedulers")
    p = add("tag", cmd_tag, "Check tags against the Danbooru list; prints only the problems")
    p.add_argument("tags", nargs="*")
    p.add_argument("--file", metavar="PATH")

    p = add("character-add", cmd_character_add, "Add a character from a LoRA, a PNG or a copy")
    p.add_argument("name")
    p.add_argument("--lora", metavar="NAME[:STRENGTH]")
    p.add_argument("--style", metavar="NAME", help="style LoRA of the series")
    p.add_argument("--identity", metavar="TAGS", help="trigger + identity; default: 2nd line of the LoRA note")
    p.add_argument("--family", choices=("anima", "sdxl"), help="only if the file reports the wrong family")
    p.add_argument("--png", metavar="IMAGE", help="take the settings from this ComfyUI image")
    p.add_argument("--copy", metavar="CHARACTER")
    p.add_argument("--to", metavar="CHARACTER", help="a new variant of this one, not a separate character")
    p.add_argument("--variant", metavar="NAME", help="variant name")
    p.add_argument("--prefix", help="file name prefix")
    p.add_argument("--dry-run", action="store_true")
    settings(p, True)
    p = add("character-edit", cmd_character_edit, "Change a record (can be undone from the history)")
    p.add_argument("character")
    p.add_argument("--name", help="new name")
    p.add_argument("--variant", help="new name of the variant")
    p.add_argument("--prefix", help="file name prefix; \"\" = back to the name")
    p.add_argument("--series")
    p.add_argument("--default", action="store_true", help="make this variant the default")
    p.add_argument("--repair", action="store_true", help="fix the path of a moved LoRA or model")
    settings(p, True)
    p = add("template", cmd_template, "Starting settings of new records; options change them")
    p.add_argument("family", nargs="?", choices=("anima", "sdxl"))
    settings(p, True)

    p = add("release", cmd_release, "Everything about the winning LoRA for writing its page; without a name: list")
    p.add_argument("name", nargs="?")
    p.add_argument("--showcase", nargs="+", metavar="IMAGE", help="add showcase images")
    p = add("note", cmd_note, "Add a short note to a topic or character")
    p.add_argument("target", help="guide topic or character")
    p.add_argument("text")
    p.add_argument("--replace", metavar="PART", help="replace the line that contains this")
    p.add_argument("--section", metavar="HEADING")
    p = add("guide", lambda e, a: guide(e, a.topic), "The guide, or one of its topics")
    p.add_argument("topic", nargs="?", default="")
    return root


def main(argv: list[str] | None = None) -> int:
    utf8_streams()
    args = build().parse_args(argv)
    args.notify = (lambda line: print(line, file=sys.stderr, flush=True)) if args.json else (lambda line: print(line, flush=True))
    try:
        text, data, code = args.fn(Engine(), args)
    except AppError as exc:
        hint = _HINTS.get(exc.code, exc.hint)
        if args.json:
            print(json.dumps({"error": str(exc), "hint": hint, "code": exc.code}, ensure_ascii=False))
        else:
            print(f"ERROR {exc} {hint}".rstrip(), file=sys.stderr)
        return 2 if exc.code == "usage" else _EXITS.get(exc.code, 1)
    except KeyboardInterrupt:
        return 130
    print(json.dumps(data, ensure_ascii=False) if args.json else text)
    return code


if __name__ == "__main__":
    sys.exit(main())
