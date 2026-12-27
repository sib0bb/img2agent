"""Fake ComfyUI server: runs the client and the queue for real, without a GPU.

Behaviour copied from the real one: a finished job moves to the history, steps come over the websocket, a LoRA loader
is cached within a session, "lora key not loaded" warnings go to the log, /free empties the cache."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from PIL import Image
from PIL.PngImagePlugin import PngInfo

LORAS = ["Series\\character.safetensors", "Series\\other.safetensors", "xExtra\\detail.safetensors"]
# The Anima tests add these to LORAS themselves (other tests check the number of LoRAs).
ANIMA_LORAS = ["Anima\\girl.safetensors", "Anima\\Anima Artstyle\\series_style.safetensors"]
#: Sample layer names from real LoRAs (the family is read from them).
ANIMA_KEYS = ["lora_unet_blocks_0_cross_attn_k_proj.lora_down.weight"]
SDXL_KEYS = ["lora_te1_text_model_encoder_layers_0_mlp_fc1.lora_down.weight",
            "lora_unet_input_blocks_4_1_proj_in.lora_down.weight"]


def write_lora(path: Path, keys: list[str], metadata: dict[str, str] | None = None) -> Path:
    """A small but valid .safetensors: 8-byte length + JSON header + data."""
    header: dict[str, Any] = {k: {"dtype": "F16", "shape": [1], "data_offsets": [2 * i, 2 * i + 2]}
                              for i, k in enumerate(keys)}
    if metadata is not None:
        header["__metadata__"] = metadata
    raw = json.dumps(header).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(len(raw).to_bytes(8, "little") + raw + b"\0\0" * len(keys))
    return path


def sample_workflow(loras: int = 1) -> dict[str, Any]:
    """A common SDXL workflow: checkpoint -> clip skip -> LoRA chain -> KSampler."""
    wf: dict[str, Any] = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "model_a.safetensors"}},
        "2": {"class_type": "CLIPSetLastLayer", "inputs": {"stop_at_clip_layer": -2, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "(masterpiece, best quality), 1girl, T0k3n, red hair,", "clip": ["2", 0]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "watermark, text", "clip": ["2", 0]}},
        "5": {"class_type": "KSampler", "inputs": {
            "seed": 123456789012345, "steps": 25, "cfg": 7.0, "sampler_name": "euler",
            "scheduler": "normal", "denoise": 1.0, "model": ["1", 0], "positive": ["3", 0],
            "negative": ["4", 0], "latent_image": ["6", 0]}},
        "6": {"class_type": "EmptyLatentImage", "inputs": {"width": 832, "height": 1216, "batch_size": 1}},
        "7": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "8": {"class_type": "VAELoader", "inputs": {"vae_name": "vae.safetensors"}},
        "9": {"class_type": "SaveImage", "inputs": {"filename_prefix": "ComfyUI", "images": ["7", 0]}},
    }
    model, clip = ["1", 0], ["2", 0]
    for i in range(loras):
        node = str(10 + i)
        wf[node] = {"class_type": "LoraLoader", "inputs": {
            "lora_name": LORAS[-1] if (loras == 2 and i == 0) else LORAS[0],
            "strength_model": 0.8 if (loras == 2 and i == 0) else 0.85,
            "strength_clip": 0.8 if (loras == 2 and i == 0) else 0.85,
            "model": list(model), "clip": list(clip)}}
        model, clip = [node, 0], [node, 1]
    wf["5"]["inputs"]["model"] = list(model)
    wf["3"]["inputs"]["clip"] = list(clip)
    wf["4"]["inputs"]["clip"] = list(clip)
    return wf


UNETS = ["anima_turbo.safetensors", "anima_base.safetensors"]


def anima_workflow(loras: int = 0) -> dict[str, Any]:
    """An Anima workflow: separate loaders for the model, text encoder and VAE, no clip skip.
    LoRAs connect to UNETLoader + CLIPLoader."""
    wf: dict[str, Any] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": UNETS[0], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen.safetensors", "type": "stable_diffusion", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_vae.safetensors"}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "masterpiece, best quality, nsfw, 1girl,", "clip": ["2", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "worst quality, low quality", "clip": ["2", 0]}},
        "7": {"class_type": "EmptyLatentImage", "inputs": {"width": 832, "height": 1216, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "seed": 8001, "steps": 10, "cfg": 1.5, "sampler_name": "er_sde", "scheduler": "simple",
            "denoise": 1.0, "model": ["1", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0]}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "Anima"}},
    }
    model, clip = ["1", 0], ["2", 0]
    for i in range(loras):
        node = str(11 + i)
        wf[node] = {"class_type": "LoraLoader", "inputs": {
            "lora_name": ANIMA_LORAS[i % len(ANIMA_LORAS)], "strength_model": 1.0, "strength_clip": 1.0,
            "model": list(model), "clip": list(clip)}}
        model, clip = [node, 0], [node, 1]
    wf["8"]["inputs"]["model"] = list(model)
    wf["5"]["inputs"]["clip"] = list(clip)
    wf["6"]["inputs"]["clip"] = list(clip)
    return wf


def without_prefix(workflow: dict[str, Any]) -> dict[str, Any]:
    """The workflow without its file name (filename_prefix): two records with different names differ only in
    that field, so this compares the rest."""
    flow = json.loads(json.dumps(workflow))
    for node in flow.values():
        node.get("inputs", {}).pop("filename_prefix", None)
    return flow


def jpeg_bytes(size: tuple[int, int] = (16, 24), color=(90, 120, 200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


def ws_frame(opcode: int, payload: bytes) -> bytes:
    """A websocket frame from server to client (unmasked). opcode: 1 text, 2 binary, 8 close, 10 pong."""
    size = len(payload)
    if size < 126:
        head = bytes([0x80 | opcode, size])
    elif size < 65536:
        head = bytes([0x80 | opcode, 126]) + size.to_bytes(2, "big")
    else:
        head = bytes([0x80 | opcode, 127]) + size.to_bytes(8, "big")
    return head + payload


def png_bytes(workflow: dict | None = None, size: tuple[int, int] = (64, 96), color=(200, 60, 60)) -> bytes:
    """A PNG with embedded 'prompt' data, like the ones ComfyUI makes."""
    info = PngInfo()
    if workflow is not None:
        info.add_text("prompt", json.dumps(workflow))
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG", pnginfo=info)
    return out.getvalue()


class FakeComfy:
    def __init__(self) -> None:
        self.submitted: list[dict[str, Any]] = []     # workflows received
        self.uploads: list[str] = []                  # file names uploaded with /upload/image
        self.interrupts = 0
        self.fail_validation_for: str | None = None   # answers 400 for this LoRA name
        self.fail_runtime_at: set[int] = set()        # jobs with these numbers (from 1) fail
        self.fail_all = False
        self.polls_before_done = 0                    # how often /history answers empty
        self.lose_jobs = False                        # as if ComfyUI had restarted: the job is neither queued nor in the history
        self.output_dir: Path | None = None           # when set, PNGs are really written
        # Websocket (optional): with ws_steps > 0, /ws is open and every job sends that many "progress" steps and
        # ends with "executing node=None"; with ws_previews each step also sends a JPEG frame.
        self.ws_steps = 0
        self.ws_previews = False
        self.ws_step_delay = 0.01
        self.extra_data: list[dict[str, Any]] = []    # extra_data received with /prompt (preview request)
        # Upscale check: nodes that are not installed, and the list of upscale models.
        self.missing_nodes: set[str] = set()
        self.upscale_models = ["RealESRGAN_x4plus_anime_6B.pth", "4x-UltraSharp.pth"]
        # LoRA check: number of warnings logged while this LoRA loads; logs_broken: the endpoint is missing.
        self.lora_warnings: dict[str, int] = {}
        self.warning_key = "lora_unet_x_{n}.alpha"
        self.logs_broken = False
        self.log: list[dict[str, str]] = []
        self.loaded: set[str] = set()                 # execution cache (looks only at the name, like the real one)
        self.frees = 0
        self.interrupted: list[str] = []
        self.loras = list(LORAS)
        # Setup check: more dropdown lists by node, start arguments, the folders ComfyUI reports.
        self.lists: dict[str, dict[str, list[str]]] = {}
        self.argv: list[str] | None = None
        self.folder_paths: dict[str, list[str]] | None = None
        self.upload_sizes: dict[str, tuple[int, int]] = {}
        self.painter: Callable[[dict[str, Any]], bytes] = lambda flow: png_bytes(flow, self.upscaled_size(flow) or (64, 96))    # draws the image (window tests want the real size)
        self.hold = threading.Event()                 # while cleared, jobs do not finish (stop tests)
        self.hold.set()
        self._sockets: dict[str, Any] = {}            # clientId -> handler of the open websocket
        self._playing: dict[str, dict[str, Any]] = {} # jobs played over the websocket; they move to the history when done
        self._polls: dict[str, int] = {}
        self._history: dict[str, dict[str, Any]] = {}
        self._counter = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # noqa: ANN002
                pass

            def _send(self, code: int, body: Any, content_type: str = "application/json") -> None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def ws_send(self, opcode: int, payload: bytes) -> None:
                with self.ws_lock:
                    self.wfile.write(ws_frame(opcode, payload))
                    self.wfile.flush()

            def _websocket(self, client_id: str) -> None:
                """Like the real ComfyUI: connects with a client id, and messages go only to that client."""
                key = self.headers.get("Sec-WebSocket-Key", "") + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                # Registered before the handshake, so a client that sends a job right after connecting misses no message.
                self.ws_lock = threading.Lock()
                fake._sockets[client_id] = self
                self.send_response(101, "Switching Protocols")
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", base64.b64encode(hashlib.sha1(key.encode()).digest()).decode())
                self.end_headers()
                self.wfile.flush()
                try:
                    while True:                       # client frames: close and ping get an answer
                        head = self.rfile.read(2)
                        if len(head) < 2:
                            break
                        opcode, size = head[0] & 0x0F, head[1] & 0x7F
                        if size >= 126:
                            size = int.from_bytes(self.rfile.read(2 if size == 126 else 8), "big")
                        mask = self.rfile.read(4) if head[1] & 0x80 else b"\0\0\0\0"
                        data = bytes(b ^ mask[i % 4] for i, b in enumerate(self.rfile.read(size)))
                        if opcode == 8:
                            self.ws_send(8, data[:2])
                            break
                        if opcode == 9:
                            self.ws_send(10, data)
                except OSError:
                    pass
                finally:
                    if fake._sockets.get(client_id) is self:
                        del fake._sockets[client_id]
                    self.close_connection = True

            def do_GET(self) -> None:  # noqa: N802
                url = urlsplit(self.path)
                if url.path == "/ws" and fake.ws_steps and self.headers.get("Upgrade", "").lower() == "websocket":
                    self._websocket(parse_qs(url.query).get("clientId", [""])[0])
                    return
                if url.path == "/system_stats":
                    argv = ["main.py"]
                    if fake.output_dir is not None:
                        argv += ["--output-directory", str(fake.output_dir),
                                 "--base-directory", str(fake.output_dir.parent)]
                    argv = argv if fake.argv is None else fake.argv
                    self._send(200, {"system": {"argv": argv}, "devices": [{"name": "cuda:0 Fake GPU : x"}]})
                elif url.path == "/internal/folder_paths" and fake.folder_paths is not None:
                    self._send(200, fake.folder_paths)
                elif url.path == "/queue":
                    # Like the real ComfyUI: an unfinished job (not yet in the history) shows as running in the queue.
                    running = [[n, pid, {}, {}, []] for n, pid in enumerate(list(fake._history))
                               if fake._polls.get(pid, 0) <= fake.polls_before_done]
                    running += [[len(running) + n, pid, {}, {}, []] for n, pid in enumerate(list(fake._playing))]
                    self._send(200, {"queue_running": running, "queue_pending": []})
                elif url.path.startswith("/object_info/"):
                    cls = url.path.rsplit("/", 1)[1]
                    if cls in fake.missing_nodes:
                        self._send(200, {})                   # like the real ComfyUI: empty for an unknown node
                        return
                    table = {
                        "UpscaleModelLoader": {"model_name": fake.upscale_models},
                        "UltralyticsDetectorProvider": {"model_name": ["bbox/face_yolov8m.pt", "segm/person_yolov8m-seg.pt"]},
                        "CheckpointLoaderSimple": {"ckpt_name": ["model_a.safetensors", "model_b.safetensors"]},
                        "UNETLoader": {"unet_name": UNETS},
                        "LoraLoader": {"lora_name": fake.loras},
                        "KSampler": {"sampler_name": ["euler", "euler_ancestral", "dpmpp_2m", "er_sde"],
                                     "scheduler": ["normal", "karras", "simple"]},
                    }
                    required = {k: [v, {}] for k, v in {**table, **fake.lists}.get(cls, {}).items()}
                    self._send(200, {cls: {"input": {"required": required}}})
                elif url.path.startswith("/history/"):
                    pid = url.path.rsplit("/", 1)[1]
                    fake._polls[pid] = fake._polls.get(pid, 0) + 1
                    if pid in fake._history and fake._polls[pid] > fake.polls_before_done:
                        self._send(200, {pid: fake._history[pid]})
                    else:
                        self._send(200, {})
                elif url.path == "/internal/logs/raw" and not fake.logs_broken:
                    self._send(200, {"entries": fake.log[-300:], "size": {}})
                elif url.path == "/view":
                    name = parse_qs(url.query).get("filename", [""])[0]
                    self._send(200, png_bytes(None), "image/png") if name else self._send(404, {})
                else:
                    self._send(404, {})

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                if self.path == "/upload/image":
                    # Like the real ComfyUI: file name and subfolder from the multipart body; the answer has the saved name.
                    name = re.search(rb'filename="([^"]+)"', raw)
                    sub = re.search(rb'name="subfolder"\r\n\r\n([^\r]*)', raw)
                    fake.remember_size(name.group(1).decode() if name else "", raw)
                    fake.uploads.append(name.group(1).decode() if name else "")
                    self._send(200, {"name": name.group(1).decode() if name else "x.png",
                                     "subfolder": sub.group(1).decode() if sub else "", "type": "input"})
                    return
                body = json.loads(raw or b"{}")
                if self.path == "/interrupt":
                    fake.interrupts += 1
                    fake.interrupted.append(str(body.get("prompt_id")))
                    fake.hold.set()
                    self._send(200, {})
                    return
                if self.path == "/free":
                    fake.frees += 1
                    fake.loaded.clear()
                    self._send(200, {})
                    return
                if self.path == "/queue":
                    self._send(200, {})
                    return
                if self.path != "/prompt":
                    self._send(404, {})
                    return
                workflow = body.get("prompt") or {}
                loras = [n["inputs"]["lora_name"] for n in workflow.values() if "lora_name" in n.get("inputs", {})]
                if fake.fail_validation_for and fake.fail_validation_for in loras:
                    self._send(400, {
                        "error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation"},
                        "node_errors": {"10": {"class_type": "LoraLoader", "errors": [{
                            "type": "value_not_in_list", "message": "Value not in list",
                            "details": "lora_name: not in list",
                            "extra_info": {"input_name": "lora_name", "received_value": fake.fail_validation_for}}]}},
                    })
                    return
                fake.submitted.append(workflow)
                fake.extra_data.append(body.get("extra_data") or {})
                index = len(fake.submitted)
                pid = f"p{index}"
                if fake.lose_jobs:
                    pass                                      # accepted, but the job will not show up anywhere
                elif fake.fail_all or index in fake.fail_runtime_at:
                    fake._history[pid] = {"status": {"status_str": "error", "completed": False, "messages": [
                        ["execution_error", {"node_type": "KSampler", "exception_message": "CUDA out of memory"}]]},
                        "outputs": {}}
                else:
                    fake._counter += 1
                    # Like the real ComfyUI: the file name comes from the save node's filename_prefix.
                    prefix = next((n["inputs"]["filename_prefix"] for n in workflow.values()
                                   if isinstance(n, dict) and isinstance(n.get("inputs", {}).get("filename_prefix"), str)),
                                  "ComfyUI")
                    name = f"{prefix}_{fake._counter:05d}_.png"
                    saved = any(n.get("class_type") == "SaveImage" for n in workflow.values())
                    folder = fake.output_dir if saved or fake.output_dir is None else fake.output_dir.parent / "temp"
                    if folder is not None:
                        folder.mkdir(exist_ok=True)
                        (folder / name).write_bytes(fake.painter(workflow))
                    fake._history[pid] = {"status": {"status_str": "success", "completed": True},
                                          "outputs": {"9": {"images": [{"filename": name, "subfolder": "", "type": "output" if saved else "temp"}]}}}
                listener = fake._sockets.get(str(body.get("client_id") or ""))
                if listener is not None and pid in fake._history:
                    # Like the real ComfyUI: not in the history until done; steps come over the websocket.
                    fake._playing[pid] = fake._history.pop(pid)
                    sampler = next((k for k, n in workflow.items() if isinstance(n, dict)
                                    and n.get("class_type") == "KSampler"), "1")
                    threading.Thread(target=fake._play, args=(listener, pid, sampler, workflow), daemon=True).start()
                self._send(200, {"prompt_id": pid})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _play(self, listener: Any, pid: str, node: str, workflow: dict[str, Any]) -> None:
        """"Runs" the job over the websocket: steps (and frames), then the finished message."""
        def say(kind: str, data: dict[str, Any]) -> None:
            listener.ws_send(1, json.dumps({"type": kind, "data": data}).encode())
        try:
            say("execution_start", {"prompt_id": pid})
            loaders = {k: n["inputs"]["lora_name"] for k, n in workflow.items() if "lora_name" in n.get("inputs", {})}
            say("execution_cached", {"nodes": [k for k, name in loaders.items() if name in self.loaded], "prompt_id": pid})
            for key, name in loaders.items():
                if name not in self.loaded:
                    say("executing", {"node": key, "prompt_id": pid})
                    self.loaded.add(name)
                    for n in range(self.lora_warnings.get(name, 0)):
                        self.log.append({"t": datetime.now().isoformat(), "m": "lora key not loaded: " + self.warning_key.format(n=n) + "\n"})
            say("executing", {"node": node, "prompt_id": pid})
            for value in range(1, self.ws_steps + 1):
                time.sleep(self.ws_step_delay)
                say("progress", {"value": value, "max": self.ws_steps, "prompt_id": pid, "node": node})
                if self.ws_previews:              # the frame gets brighter with each step, so the change is visible
                    shade = 40 + 200 * value // self.ws_steps
                    image = jpeg_bytes(color=(shade, shade // 2, 255 - shade))
                    listener.ws_send(2, (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + image)
            self.hold.wait(20)
            if pid in self.interrupted:
                self._playing[pid] = {"status": {"status_str": "error", "completed": False, "messages": [
                    ["execution_interrupted", {"prompt_id": pid}]]}, "outputs": {}}
        except OSError:
            pass                                      # the client closed the connection
        finally:
            self._history[pid] = self._playing.pop(pid)
        try:
            say("executing", {"node": None, "prompt_id": pid})
        except OSError:
            pass

    def remember_size(self, name: str, body: bytes) -> None:
        start = body.find(b"\x89PNG")
        if start >= 0:
            with Image.open(io.BytesIO(body[start:])) as image:
                self.upload_sizes[name] = image.size

    def upscaled_size(self, workflow: dict[str, Any]) -> tuple[int, int] | None:
        """Output size of the upscale chain in the real ComfyUI: input × model factor (4) × downscale; None without an upscale."""
        nodes = {n["class_type"]: n["inputs"] for n in workflow.values()}
        if "ImageUpscaleWithModel" not in nodes:
            return None
        size = self.upload_sizes.get(str(nodes["LoadImage"]["image"]).rsplit("/", 1)[-1])
        factor = 4 * nodes.get("ImageScaleBy", {}).get("scale_by", 1)
        return (round(size[0] * factor), round(size[1] * factor)) if size else None

    def close(self) -> None:
        for listener in list(self._sockets.values()):
            try:
                listener.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.server.shutdown()
        self.server.server_close()
