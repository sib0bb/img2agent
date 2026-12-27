# Engine API

This file is generated: the introduction comes from `docs/API-intro.md`, the rest from the engine's models (`python engine/tools/generate_docs.py`). The tests check that it is up to date.

## Connecting

Start the engine with `python -m img2agent` (packaged: `engine.exe`).

| Option | Use |
|---|---|
| `--root <folder>` | Data root. Default: `IMG2AGENT_ROOT`, then `Documents\img2agent` |
| `--port <n>` | Default: random |
| `--stay-open`, `--idle <seconds>` | Do not close when idle / idle time before closing (default 60 s) |
| `--origin <origin>` | Extra allowed Origin (`http://localhost:5173` in development) |

- When ready, it writes one line to stdout: `{"ready": true, "port": 51234, "pid": 1, "window": "<connection file>"}`.
- If an engine already runs on the same root, the exit code is **3** and the line is `{"ready": false, "running": true, "port": …}`: connect to that one.
- `<root>/.engine.json` holds `{port, pid, version, start, key}` for agent clients. While closing it becomes `{closing: true}`, and it is deleted at the end. The window's connection file is outside the data root; the engine writes its path to stdout (`window`).
- The engine closes itself when no window is connected and there are no jobs or requests. A window counts as connected while its `/events` connection is open.

Every request needs the `X-Key` header. Where a header cannot be sent (only GET and `/events`), `?key=` also works. An agent client gives its name with `X-Client: Claude`; the source of its jobs is then `llm:Claude`. Allowed Origins: `app://img2agent` and the ones given with `--origin`.

## Errors

The body of an HTTP 4xx/5xx is always an `ErrorReply`: `{error, hint, code}`. `error` and `hint` are shown to the user as they are. Codes:

`bad_key` (401) · `permission`, `llm_disabled`, `needs_approval` (403) · `not_found` (404) · `invalid` (422) · `comfy_closed`, `comfy` (502) · `name_exists` · `family` (the LoRA is from the other model family) · `uncertain` (the name matches more than one record) · `empty` (nothing to do) · `conflict` (the record to undo was changed later) · `missing` (an upscale component) · `folder_missing` · `prompt_field` · `option_missing` · `exists` (the release name is taken) · `insufficient` (blind comparison) · `required`

## Concepts

- **Image name (`image`)**: `sub/name.png`, relative to the output folder. Marking a favorite changes the file name (`FAV`); the old name keeps working. Add `&v=<time>` to the address for caching: the reply is cached without a time limit.
- **Finding a character**: wherever a character is expected you can give its id, its name (the default variant), the full name of a variant, or `Character/Variant`.
- **Saving**: `PATCH /variants/{id}` writes at once. Repeated changes to the same field within 1.5 s make one history record, so it can be sent while a slider is dragged (about every 150 ms is enough).
- **Generation**: endpoints that start one return a `GenerationResult`. `dry_run` shows the plan; `wait` replies when the job is finished (no polling needed; turn off the client timeout).
- **Grid**: a cell is identified by `(column, row)`. `status`: `clean`, `old` (a setting or the LoRA file changed later), `faulty` (the LoRA was not loaded). `lora`: `verified`, `problem`, `unverified`, `none`. `unverified` is not an error, but must not be shown as verified either; the reason is in `lora_message`.
- **An epoch test** is a grid too; its id is `e:<project>`. Marks, notes and saving a single image use the `/grids/e:<project>/…` endpoints.
- **Lock**: when a test is started with the project's `lock` on, other jobs are `held` until it finishes, then start on their own.
- **Restart**: unfinished jobs stay `paused`; use `POST /queue/resume` or `POST /jobs/{id}/resume`.

## `/events` (WebSocket, window only)

Text messages are `{kind, data}`. To get the live preview send `{"kind": "watch", "open": true}`, and `false` when it is no longer visible: with no viewer it is not requested from ComfyUI at all. Frames are binary: 4 bytes of big-endian header length, JSON `{job_id, no, kind}`, then the image bytes.
