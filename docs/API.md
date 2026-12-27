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

## Endpoints

**W** = window only, **W+A** = window and agents. The fields of the types are listed below and in `app/src/api/types.ts`.

### Status

- `GET /status` (W+A) At a glance: ComfyUI, queue, folders, the change that can be undone.
  - reply `Status`
- `POST /comfy/start` (W+A) Opens ComfyUI and replies when it is ready (can take 20-60 s); replies at once if it is open.
  - reply `ComfyStatus`
- `GET /setup` (W+A) What is ready and what is missing to generate the first image. Starts and downloads nothing.
  - reply `Setup`
- `GET /options` (W+A) Lists of models, samplers and schedulers.
  - reply `Options`
- `POST /comfy/test` (W) Whether the saved address responds, and in how many ms.
  - reply `ComfyTest`
- `POST /comfy/restart` (W) Closes and reopens ComfyUI. Returns "job_running" (409) while a job runs; with force the job is paused and can be resumed later.
  - body `Restart`; reply `ComfyStatus`
- `POST /setup/use-models` (W) Puts the model files offered by GET /setup (action "use_model") into the templates.
  - body `UseModels`; reply `Setup`
- `GET /folders` (W) Real path of the folders in the settings, and whether they exist.
  - reply `FolderStatus[]`
- `GET /settings` (W) Settings
  - reply `Settings`
- `PATCH /settings` (W) Only the fields sent are changed (fields: Settings).
  - body `Record<string, unknown>`; reply `Settings`
- `POST /close` (W) Closes the engine cleanly; a running image finishes in ComfyUI and is picked up at the next start.
  - reply `Ok`

### Characters

- `GET /characters` (W+A) All characters and their variants, by name.
  - reply `Character[]`
- `POST /characters` (W+A) Add from a LoRA or by hand; with character_id, as a new variant. dry_run: only shows the result.
  - body `AddCharacter`; reply `NewRecord`
- `GET /characters/{query}` (W+A) By id or name. LoRA page links are only included here.
  - reply `Character`
- `POST /characters/png` (W+A) Add with all the settings of a ComfyUI PNG.
  - body `AddPng`; reply `NewRecord`
- `POST /variants` (W+A) Copy of an existing variant (Ctrl+D).
  - body `AddVariant`; reply `NewRecord`
- `PATCH /characters/{character_id}` (W+A) Name, series, favorite, notes, default variant.
  - body `CharacterChanges`; reply `Character`
- `PATCH /variants/{variant_id}` (W+A) Saved at once; every change is written to the history. Repeated changes, as from a slider, make one history record.
  - body `VariantChanges`; reply `Variant`
- `POST /characters/repair` (W+A) Fixes the paths of moved LoRAs and models; empty variants: all records (window only).
  - body `SelectVersions`; reply `Repair`
- `GET /history` (W+A) Changes, newest first. character: only that one's; before: older than this time.
  - query: `character`?, `before`?, `count`?
  - reply `HistoryRecord[]`
- `POST /variants/delete` (W) Deletes variants; a character with no variants left goes too. Ctrl+Z brings them back.
  - body `SelectVersions`; reply `Ok`
- `POST /characters/merge` (W) Moves the variants of the selected characters to the target; workflows and file names do not change.
  - body `Merge`; reply `CharacterResult`
- `POST /characters/split` (W) Splits variants into a separate character and returns it.
  - body `Split`; reply `CharacterResult`
- `POST /characters/bulk` (W) Bulk edit; dry_run=true previews it. All of it is one history record.
  - body `BulkRequest`; reply `BulkResult`
- `POST /history/undo` (W) Ctrl+Z: the user's last change.
  - reply `UndoResult`
- `POST /history/redo` (W) Redo
  - reply `UndoResult`
- `POST /history/{record}/undo` (W) Undoes only this record; "conflict" if the same character was changed later.
  - reply `UndoResult`
- `GET /broken-records` (W) Characters whose file cannot be read.
  - reply `BrokenRecord[]`
- `POST /broken-records/{character_id}/rescue` (W) Restores the last state in its history; the broken file is kept next to it.
  - reply `Character`
- `POST /history/{record}/back` (W) Returns to the state before or after that record (this can be undone too).
  - body `Restore`; reply `Ok`

### LoRAs and templates

- `GET /loras` (W+A) LoRA files and folders; read from disk if ComfyUI is closed.
  - query: `folder`?, `family`?, `search`?
  - reply `LoraList`
- `GET /lora` (W+A) One LoRA: family, note file, page link, characters that use it.
  - query: `name`
  - reply `LoraDetail`
- `GET /templates` (W+A) Templates
  - reply `Template[]`
- `PATCH /templates/{family}` (W+A) Edit Template
  - body `TemplateChanges`; reply `Template`
- `GET /tag` (W+A) Danbooru tag completion.
  - query: `q`, `count`?
  - reply `TagSuggestion[]`
- `POST /tag-check` (W+A) Tags that are not in the Danbooru list, or are aliases.
  - body `TagList`; reply `TagProblem[]`
- `GET /test-prompts` (W) Test Prompts
  - reply `TestPrompt[]`
- `PUT /test-prompts` (W) The whole list, in order; id 0 is a new prompt.
  - body `TestPrompts`; reply `TestPrompt[]`
- `POST /test-prompts/previous` (W) Returns to the list before the last save.
  - reply `TestPrompt[]`

### Generation

- `POST /generate` (W+A) One or more characters × one or more prompts, as one job. dry_run: the plan; wait: replies when the job is finished.
  - body `GenerationRequest`; reply `GenerationResult`
- `POST /variation` (W+A) Images similar to a generated one.
  - body `VariationRequest`; reply `GenerationResult`
- `POST /upscale` (W+A) Start Upscale
  - body `UpscaleRequest`; reply `GenerationResult`
- `GET /upscale/ability` (W+A) Method -> what is missing in ComfyUI [{missing, solution}]; empty list = available.
  - reply `Record<string, Record<string, string>[]>`
- `GET /upscale/info` (W+A) Whether the image can be redrawn (hires, face).
  - query: `image`
  - reply `UpscaleInfo`

### Queue

- `GET /queue` (W+A) Queue
  - reply `QueueStatus`
- `GET /jobs` (W+A) Finished and stopped jobs, newest first. kind: can be several, separated by commas.
  - query: `count`?, `before`?, `kind`?, `source`?, `grid`?
  - reply `JobSummary[]`
- `GET /jobs/{job_id}` (W+A) Id, the last part of the id, or "last".
  - reply `JobDetail`
- `DELETE /jobs/{job_id}` (W) Deletes only the job record; the images stay.
  - reply `Ok`
- `GET /jobs/{job_id}/wait` (W+A) Waits until the job finishes (or stops). For a grid an agent started whose content is hidden, only the status is returned.
  - query: `contact`?, `duration`? At most this many seconds; 0 = until finished
  - reply `GenerationResult`
- `POST /jobs/{job_id}/stop` (W+A) now=false: the running image finishes; true: it is interrupted. A queued job leaves the queue. Agents can only stop agent jobs.
  - body `Stop`; reply `Ok`
- `POST /jobs/{job_id}/resume` (W+A) Only the missing images, with the same settings and seeds, in the same job.
  - query: `approved`?, `wait`?
  - reply `GenerationResult`
- `POST /queue/sort` (W) Reorder
  - body `Reorder`; reply `QueueStatus`
- `POST /queue/resume` (W) Resumes all paused jobs (after a restart).
  - reply `Ok`
- `POST /jobs/{job_id}/approve` (W) Queues an agent job that is waiting for approval (to reject it: stop).
  - reply `Ok`
- `POST /jobs/{job_id}/free` (W) Lets this job run without waiting for the epoch test.
  - reply `Ok`

### Images

- `GET /image/{image}` (W+A) Output image. size: thumbnail (WebP); without size, the original PNG.
  - query: `size`? Long side (rounded to 128, 256, 512, 1024 or 1536); 0 = original, `v`?
  - reply `file`
- `GET /image-info` (W+A) Prompt and seed stored in the image, its character, and the part outside the base (extra).
  - query: `image`
  - reply `ImageInfo`
- `GET /outputs` (W+A) Output index, newest first. before/after: time (paging).
  - query: `count`?, `before`?, `after`?, `character`?, `variant`?, `favorite`?, `upscale`?, `search`?
  - reply `Outputs`
- `POST /contact` (W+A) Joins the images in one labeled sheet; returns the file paths.
  - body `ImageList`; reply `ContactResult`
- `POST /upload` (W+A) A dropped image (body: the file's bytes): returns a name for img2img, upscale or adding from a PNG.
  - query: `name`
  - reply `Uploaded`
- `GET /png-summary` (W+A) Before adding a character from a PNG: the prompt fields and settings found.
  - query: `image`
  - reply `PngSummary`
- `POST /draft` (W+A) Prompt draft from a PNG or .txt (body: the file's bytes); the character's base prompt is left out.
  - query: `name`
  - reply `PromptDraft`
- `GET /draft` (W+A) Prompt draft from a generated image ("Add to tests", "Move to Studio").
  - query: `image`
  - reply `PromptDraft`
- `GET /input/{name}` (W) Uploaded input image (before/after comparison).
  - query: `size`? Long side (rounded to 128, 256, 512, 1024 or 1536); 0 = original
  - reply `file`
- `POST /outputs/scan` (W) Finds images added or deleted outside the app; the "outputs" event is sent when done.
  - reply `Ok`
- `POST /favorite` (W) Turns the favorite on or off (FAV in the file name); returns the image's new name.
  - body `SelectImage`; reply `SelectImage`
- `POST /show-in-folder` (W) Opens in File Explorer.
  - body `ShowFolder`; reply `Ok`

### Lab

- `POST /test` (W+A) Builds and starts a comparison grid: character or LoRA columns, optionally with one setting sweep.
  - body `TestRequest`; reply `GenerationResult`
- `GET /grids` (W) Tables
  - reply `GridRecord[]`
- `POST /grids` (W) New Table
  - body `SaveGrid`; reply `Grid`
- `GET /grids/{grid_id}` (W) Columns, rows, cells and their state. The grid of an epoch test is opened with "e:<project>".
  - reply `Grid`
- `PUT /grids/{grid_id}` (W) The whole definition. If a removed column or row is added back, its images are still there.
  - body `SaveGrid`; reply `Grid`
- `POST /grids/{grid_id}/generate` (W) Generates missing, old and faulty cells. The previous grid of the same kind stays, older ones are cleaned up.
  - body `GenerateGrid`; reply `GenerationResult`
- `PATCH /grids/{grid_id}/column` (W) Finalist / eliminated mark and note. Epoch grids use the same endpoint (e:<project>).
  - query: `key`
  - body `ColumnMark`; reply `Ok`
- `POST /grids/{grid_id}/apply` (W) Applies the column to the character, or makes a new variant or character from it.
  - body `ApplyColumn`; reply `AppliedColumn`
- `POST /grids/{grid_id}/save` (W) Saves the grid as one JPEG.
  - body `GridImage`; reply `PathResult`

### Release

- `GET /release` (W+A) Releases
  - reply `string[]`
- `POST /release` (W) Renamed, verified copy of the winner + notes.json.
  - body `ReleaseRequest`; reply `Release`
- `GET /release-summary` (W+A) Releases, and trainings with a winner that is not prepared for release yet.
  - reply `ReleaseSummary[]`
- `GET /release/{name}` (W+A) Everything about the winning LoRA (for the page text an agent writes); also finds an unreleased winner.
  - reply `Release`
- `POST /release/{name}/showcase` (W+A) Adds showcase images with their prompts and seeds.
  - body `AddShowcase`; reply `Release`

### Agent area

- `GET /guide` (W+A) Main guide and list of topics.
  - reply `Guide`
- `GET /guide/{topic}` (W+A) Text of the topic (message): the app's part + the user's notes.
  - reply `Ok`
- `POST /note` (W+A) Short note for a topic or character; the previous state is kept.
  - body `WriteNote`; reply `NoteResult`
- `GET /llm` (W) The agent folder, where the img2agent command is, and a ready MCP configuration.
  - reply `LlmLink`

### Gallery

- `GET /gallery` (W) One page of the output folder, newest first. character "-": images not linked to a character; folder ".": only the main folder.
  - query: `count`?, `cursor`?, `search`?, `character`?, `variant`?, `folder`?, `favorite`?, `upscale`?, `after`?, `before`?
  - reply `GalleryPage`
- `GET /gallery/filters` (W) Gallery Filters
  - reply `GalleryFilters`

### Epoch test

- `GET /epoch` (W) Trainings in the training folder; new: number of epochs not seen yet.
  - reply `Trainings`
- `GET /epoch/{project}` (W) The whole project; set up the first time it is opened.
  - reply `EpochProject`
- `PATCH /epoch/{project}` (W) Edit Project
  - body `EpochSetup`; reply `EpochProject`
- `POST /epoch/{project}/seen` (W) Clears the "new epoch" mark.
  - reply `Ok`
- `POST /epoch/{project}/generate` (W) Missing, old and faulty cells. If the project's lock is on, other jobs wait until the test finishes. The previous test stays, older ones are cleaned up.
  - body `GenerateGrid`; reply `GenerationResult`
- `POST /epoch/{project}/winner` (W) Winner
  - body `SelectWinner`; reply `EpochProject`
- `GET /dataset` (W) Dataset folders with captions.
  - reply `DatasetFolder[]`
- `GET /dataset/frame` (W) Dataset frame ("Original" column).
  - query: `dataset`, `name`, `size`? Long side (rounded to 128, 256, 512, 1024 or 1536); 0 = original
  - reply `file`
- `POST /epoch/{project}/blind` (W) New blind comparison: eliminated, missing, old and faulty cells are left out.
  - body `StartBlind`; reply `BlindSession`
- `GET /blind/{session}` (W) Blind
  - reply `BlindSession`
- `DELETE /blind/{session}` (W) Cancel Blind
  - reply `Ok`
- `POST /blind/{session}/select` (W) The result opens when the last row is chosen.
  - body `BlindSelection`; reply `BlindSession`
- `GET /blind/{session}/{no}/{position}` (W) Image of an option; the reply never contains the file name or epoch.
  - query: `size`? Long side (rounded to 128, 256, 512, 1024 or 1536); 0 = original
  - reply `file`

### Backup

- `GET /backup` (W) Backups
  - reply `BackupStatus`
- `POST /backup` (W) Back up now; send: to the Git repository too.
  - query: `send`?
  - reply `BackupStatus`
- `POST /backup/test` (W) Whether the Git repository can be reached; sends and saves nothing.
  - body `GitUrl`; reply `Ok`
- `POST /backup/remote` (W) Downloads the latest data from the Git repository and switches to it. The engine restarts; the current state is backed up first.
  - body `GitUrl`; reply `Ok`
- `POST /backup/{name}/restore` (W) The engine closes; when it opens again the data is as in that backup. The current state is backed up first.
  - reply `Ok`

## Events (`/events`)

| Event | Data | When |
|---|---|---|
| `hello` | `{ version: string }` | Connected; read the state with GET /status. |
| `comfy` | `ComfyStatus` | ComfyUI opened, closed or is starting. |
| `job` | `JobSummary` | Status or counts of the job changed (also sent after every image). |
| `item` | `{ job_id: string; no: number; status: 'running' \| 'finished' \| 'error'; image?: string; seed?: number \| null; duration?: number; error?: string; estimated_seconds?: number; cell?: [string, string] \| null }` | One image started, finished or failed. |
| `progress` | `{ job_id: string; no: number; value: number; max: number; node: string }` | Step progress, at most 4 per second. node: KSampler, ImageUpscaleWithModel, FaceDetailer… |
| `queue` | `Record<string, never>` | The queue changed or is empty; GET /queue. |
| `characters` | `{ ids: string[]; history: number }` | These characters changed (empty list: all). GET returns 404 for a deleted one. |
| `templates` | `{ family: 'anima' \| 'sdxl' }` | A template changed. |
| `test_prompts` | `Record<string, never>` | The test prompts changed. |
| `grid` | `{ id: string }` | Definition, mark or note of the grid changed. |
| `epoch` | `{ id: string }` | The epoch project changed. |
| `release` | `{ name: string }` | A release was prepared or its showcase changed. |
| `outputs` | `Record<string, never>` | The output index was refreshed (counts, latest generations). |
| `favorite` | `{ old: string; image: string; favorite: boolean }` | The image name (favorite) changed. |
| `settings` | `Record<string, never>` | Settings changed. |

## Types

### Settings

- `comfy_address: string`
- `comfy_launcher: string`
- `comfy_auto_start: boolean`
- `output_folder: string`
- `lora_folder: string`
- `training_folder: string`
- `trial_folder: string`
- `dataset_folder: string`
- `grid_folder: string`
- `timeout: number`
- `error_limit: number`
- `live_preview: boolean`
- `notification: boolean`
- `approval_limit: number`
- `llm_enabled: boolean`
- `llm_can_edit_characters: boolean`
- `llm_can_edit_templates: boolean`
- `backup_count: number`
- `backup_git_url: string`
- `thumbnail_mb: number`
- `ui: Record<string, unknown>`

### AddLora

- `name: string`
- `strength?: number | null` Empty: by family (Anima 1.0, SDXL 0.85, style 0.8)

### Overrides

Setting changes, applied to the record (PATCH) or to a single generation or column. An empty field stays as it is. LoRA target: its number in the chain ("1"), "character" (its own LoRA), "style", or part of the LoRA name.

- `model?: string | null`
- `width?: number | null`
- `height?: number | null`
- `steps?: number | null`
- `cfg?: number | null`
- `sampler?: string | null`
- `scheduler?: string | null`
- `clip_skip?: number | null`
- `negative?: string | null`
- `base_prompt?: string | null`
- `lora_strength?: Record<string, number>`
- `lora_change?: Record<string, string>`
- `lora_add?: AddLora[]`
- `lora_remove?: string[]`

### VariantChanges

- `model?: string | null`
- `width?: number | null`
- `height?: number | null`
- `steps?: number | null`
- `cfg?: number | null`
- `sampler?: string | null`
- `scheduler?: string | null`
- `clip_skip?: number | null`
- `negative?: string | null`
- `base_prompt?: string | null`
- `lora_strength?: Record<string, number>`
- `lora_change?: Record<string, string>`
- `lora_add?: AddLora[]`
- `lora_remove?: string[]`
- `name?: string | null` Variant name (Base, Artstyle, 2…)
- `full_name?: string | null` Unique name; a prefix that was not customized follows it
- `prefix?: string | null` File name prefix; empty text returns it to the full name

### LoraInfo

- `no: number`
- `name: string`
- `strength: number | null`
- `style: boolean`
- `link: string`

### Problem

- `kind: 'lora' | 'model'`
- `name: string`
- `no: number | null`
- `suggestion: string` The new path, if exactly one other file has the same name
- `candidate_count: number`

### Variant

- `id: string`
- `character_id: string`
- `name: string`
- `full_name: string`
- `family: 'anima' | 'sdxl'`
- `base_prompt: string`
- `negative: string | null`
- `model: string | null`
- `width: number | null`
- `height: number | null`
- `steps: number | null`
- `cfg: number | null`
- `sampler: string | null`
- `scheduler: string | null`
- `clip_skip: number | null`
- `prefix: string`
- `loras: LoraInfo[]`
- `warnings: string[]`
- `problems: Problem[]`
- `image_count: number`
- `last_generation: number | null`
- `updated: string`
- `seconds: number | null` Estimated seconds per image; only when a single character is read

### Character

- `id: string`
- `name: string`
- `series: string`
- `favorite: boolean`
- `note: string`
- `llm_note: string` Note the agent reads when it works with this character
- `default: string`
- `variants: Variant[]`
- `image_count: number`
- `last_generation: number | null`

### CharacterChanges

- `name?: string | null`
- `series?: string | null` Empty text: detect from the LoRA folder
- `favorite?: boolean | null`
- `note?: string | null`
- `llm_note?: string | null`
- `default?: string | null`

### AddCharacter

Adds by hand or from a LoRA. With lora: the family template + the LoRA + the 2nd line of its note.

- `name: string`
- `character_id?: string` If given, added to this character as a new variant
- `variant_name?: string`
- `lora?: string`
- `lora_strength?: number | null`
- `style_lora?: string`
- `family?: 'anima' | 'sdxl' | null` Empty: detected from the LoRA file
- `identity?: string | null` Trigger + identity appended to the base; None: from the LoRA note
- `settings?: Overrides | null` Settings written over the template
- `prefix?: string`
- `dry_run?: boolean = False`

### AddPng

Adds from a PNG that was uploaded with POST /upload or is in the output folder.

- `image: string`
- `name: string`
- `character_id?: string`
- `variant_name?: string`
- `base_prompt?: string | null`
- `prompt_field?: string` <node>.<field>; empty: automatic
- `prefix?: string`

### AddVariant

Copy of an existing variant, with optional changes.

- `source: string`
- `name?: string` Name of the new variant
- `full_name?: string`
- `changes?: Overrides | null`
- `separate_character?: boolean = False`

### Merge

- `target: string`
- `characters: string[]`

### Split

- `variants: string[]`
- `name?: string`

### SelectVersions

- `variants: string[]`

### TextOperation

- `operation: 'add' | 'find' | 'change'`
- `text?: string`
- `find?: string`
- `replacement?: string`

### LoraOperation

- `operation: 'strength' | 'add' | 'remove' | 'change'`
- `name: string` LoRA name, or "character" / "style"
- `strength?: number | null`
- `new?: string`

### BulkRequest

- `variants: string[]`
- `dry_run?: boolean = True`
- `model?: string`
- `width?: number | null`
- `height?: number | null`
- `steps?: number | null`
- `cfg?: number | null`
- `sampler?: string`
- `scheduler?: string`
- `base?: TextOperation | null`
- `negative?: TextOperation | null`
- `lora?: LoraOperation | null`

### Diff

- `field: string`
- `old: string`
- `new: string`
- `variant: string`

### BulkRow

- `id: string`
- `name: string`
- `diffs: Diff[]`

### BulkResult

- `selected: number`
- `changing: BulkRow[]`
- `same: number`
- `errors: Record<string, string>[]`
- `applied: boolean`
- `history: number` History record: POST /history/{record}/undo reverts only this

### HistoryCharacter

- `id: string`
- `name: string`
- `before_exists: boolean`
- `after_exists: boolean`
- `diffs: Diff[]`

### HistoryRecord

- `id: number`
- `time: number`
- `source: string`
- `kind: string`
- `summary: string`
- `undone: boolean`
- `characters: HistoryCharacter[]`

### Restore

- `side?: 'before' | 'after' = 'before'`
- `characters?: string[]`

### GenerationRequest

- `characters?: string[]` Ids or names; separate images for each, same seeds
- `prompt?: string`
- `rows?: boolean = False` Each line of prompt is a separate prompt ('#seed:', '#require:', '||| seed')
- `prompts?: string[]` Ready list of prompts (instead of prompt)
- `count?: number = 1` Images per prompt and character
- `seed?: number | null`
- `use_base?: boolean = True`
- `negative_add?: string`
- `required?: string[]`
- `overrides?: Overrides | null`
- `img2img?: string` Image: uploaded name, output name or full path
- `denoise?: number[]`
- `dry_run?: boolean = False`
- `approved?: boolean = False` Agent: the user explicitly asked for this number
- `ask_approval?: boolean = False` Agent: the job waits until it is approved in the app
- `source?: string` An image the user liked: character, scene, seed and size come from it; fields given here take priority
- `add?: string` With source: tags to add to the scene
- `remove?: string[]` With source: tags to remove from the scene
- `short_seed?: boolean = False` Seeds that are not given become short and consecutive (keeps agent output short)
- `wait?: boolean = False` The reply comes when the job is finished
- `contact?: number = 0` With wait: one contact sheet with this cell size

### VariationRequest

- `image: string`
- `count?: number = 4`
- `similarity?: 'very-similar' | 'similar' | 'free' = 'similar'`
- `approved?: boolean = False`
- `wait?: boolean = False`

### UpscaleRequest

- `images: string[]`
- `method?: 'esrgan' | 'hires' | 'face' = 'esrgan'`
- `factor?: number | null` 1.5, 2, 4; empty with hires = depends on the model
- `strength?: number = 0.4`
- `approved?: boolean = False`
- `wait?: boolean = False`

### PlanRow

- `no: number`
- `character: string`
- `prompt: string`
- `final_prompt: string`
- `seed: number | null` Empty: picked at random when generating
- `label: string`
- `dropped: string[]`
- `missing: string[]`

### PlanSummary

- `total: number`
- `estimated_seconds: number`
- `rows: PlanRow[]`
- `notes: string[]`
- `negatives: string[]`
- `chains: Record<string, unknown>[]`
- `needs_approval: boolean`
- `approval_limit: number`

### JobSummary

- `id: string`
- `kind: 'generation' | 'variation' | 'upscale' | 'grid' | 'epoch'`
- `title: string`
- `source: string` "user" or "llm:<name>"
- `status: 'awaiting_approval' | 'queued' | 'paused' | 'running' | 'finished' | 'stopped'`
- `held: boolean` Waits until the epoch test is finished
- `created: number`
- `started: number | null`
- `finished: number | null`
- `total: number`
- `completed: number`
- `failed: number`
- `missing: number` Number of images that can still be completed
- `seconds_left: number | null`
- `message: string`
- `grid: string`
- `first_prompt: string`
- `first_image: string`

### JobItem

- `no: number`
- `status: 'waiting' | 'running' | 'finished' | 'error'`
- `variant_id: string`
- `character: string`
- `prompt: string`
- `final_prompt: string`
- `seed: number | null`
- `label: string`
- `cell: string[] | null`
- `width: number | null`
- `height: number | null`
- `image: string` Name for GET /image/{image}; empty: not ready yet
- `input: string` Upscale/img2img source; GET /input/{input}
- `duration: number | null`
- `cache: boolean`
- `error: string`

### JobDetail

- `id: string`
- `kind: 'generation' | 'variation' | 'upscale' | 'grid' | 'epoch'`
- `title: string`
- `source: string` "user" or "llm:<name>"
- `status: 'awaiting_approval' | 'queued' | 'paused' | 'running' | 'finished' | 'stopped'`
- `held: boolean` Waits until the epoch test is finished
- `created: number`
- `started: number | null`
- `finished: number | null`
- `total: number`
- `completed: number`
- `failed: number`
- `missing: number` Number of images that can still be completed
- `seconds_left: number | null`
- `message: string`
- `grid: string`
- `first_prompt: string`
- `first_image: string`
- `items: JobItem[]`
- `contact: string[]`

### QueueStatus

- `running: JobSummary | null`
- `queued: JobSummary[]`
- `paused: number`
- `locked: boolean` An epoch test holds the queue

### Reorder

- `ids: string[]` New order of the queued jobs (the ones left out go last)

### Stop

- `now?: boolean = False`

### Column

variant: saved variant (+ overrides); lora: template + LoRA file (+ overrides); epoch: column of an epoch test.

- `kind?: 'variant' | 'lora' | 'epoch' = 'variant'`
- `variant_id?: string`
- `file?: string` lora/epoch: path relative to the LoRA folder
- `strength?: number | null`
- `overrides?: Overrides | null`
- `identity?: string | null` lora: identity appended to the base; None = from the LoRA note
- `label?: string` Empty: automatic

### Row

- `name?: string`
- `prompt?: string`
- `seed?: number = 1000`
- `size?: number[] | null` [width, height]; None: the column's own size
- `frame?: string` Dataset frame (Original column)
- `dataset?: string`
- `set?: '' | 'fidelity' | 'flexibility' | 'overfit'`

### Sweep

Setting sweep: one column per value for each variant (or LoRA file).

- `column: Column`
- `extra_columns?: Column[]` Other characters swept with the same values
- `setting: 'lora' | 'cfg' | 'steps' | 'model' | 'sampler' | 'scheduler' | 'resolution'`
- `target?: string` lora: which LoRA (name); empty: the character's own LoRA
- `values?: string[]` Text: "0.85", "euler", "832x1216"

### CellRequest

- `column: string`
- `row: string`

### GenerateGrid

- `cells?: CellRequest[] | null` None: all missing, old and faulty cells
- `refresh?: boolean = False` Generate the given cells again even if they are ready
- `dry_run?: boolean = False`
- `approved?: boolean = False`

### ColumnInfo

- `key: string`
- `label: string`
- `detail: string`
- `family: string`
- `reference: boolean`
- `status: 'candidate' | 'finalist' | 'eliminated'`
- `note: string`
- `loras: LoraInfo[]`
- `width: number | null`
- `height: number | null`
- `error: string` Why the column cannot be generated (missing file…)
- `definition: Record<string, unknown>`
- `epoch: number | null`
- `file: string`
- `strength: number | null`
- `training: string`

### RowInfo

- `key: string`
- `name: string`
- `prompt: string`
- `seed: number`
- `width: number | null`
- `height: number | null`
- `frame: string`
- `dataset: string`
- `set: string`

### Cell

- `column: string`
- `row: string`
- `image: string`
- `status: 'clean' | 'old' | 'faulty'`
- `reasons: string[]` Why the cell is old or faulty, as readable text
- `lora: 'verified' | 'problem' | 'unverified' | 'none'`
- `lora_message: string`
- `seed: number | null`
- `digest: string`
- `time: number`

### GridCounts

Eliminated columns are not counted and not generated.

- `total: number`
- `ready: number`
- `missing: number`
- `old: number`
- `faulty: number`
- `unverified: number`
- `estimated_seconds: number`

### Grid

- `id: string`
- `name: string`
- `columns: ColumnInfo[]`
- `rows: RowInfo[]`
- `cells: Cell[]`
- `counts: GridCounts`
- `diffs: string[]` Settings other than the LoRA that differ between columns; empty: all the same
- `jobs: string[]` Unfinished jobs that generate this grid
- `updated: number`
- `kind: 'character' | 'setting' | 'epoch'`
- `definition: SaveGrid | null` Saved definition (none for an epoch test)

### SaveGrid

Columns: columns or sweep. Rows: the marked test prompts (in list order), then rows.

- `name?: string`
- `kind?: 'character' | 'setting' = 'character'` Only used for a new grid
- `columns?: Column[]`
- `sweep?: Sweep | null`
- `test_prompts?: number[]`
- `rows?: Row[]`

### ColumnMark

- `status?: 'candidate' | 'finalist' | 'eliminated' | null`
- `note?: string | null`

### ApplyColumn

Writes the column's settings to the character, or saves them as a new record.

- `key: string`
- `new?: boolean = False`
- `name?: string` Name of the new variant or character
- `separate_character?: boolean = False`
- `strength?: number | null` lora/epoch column: LoRA strength to save

### GridImage

- `columns?: string[] | null`
- `rows?: string[] | null`
- `convert?: boolean = False`
- `original?: boolean = True`

### EpochFile

- `key: string` Training + epoch (+ content); stays the same when the folder is renamed
- `file: string` Current path; the last known one if the file is gone
- `epoch: number | null`
- `step: number | null`
- `size_mb: number`
- `time: number`
- `new: boolean`
- `gone: boolean` It has images, but the file is no longer in the folder

### TrainingInfo

- `dim: number | null`
- `alpha: string | null`
- `lr: string | null`
- `optimizer: string`
- `image: number | null`
- `total_epoch: number | null`
- `steps: number | null`
- `resolution: string`
- `model: string`
- `finished: number | null`
- `labels: [string, number][]`

### Training

- `id: string`
- `name: string`
- `family: 'anima' | 'sdxl'`
- `trigger: string`
- `epochs: EpochFile[]`
- `info: TrainingInfo`
- `new: number` Number of epochs not seen before
- `project_exists: boolean`
- `in_folder: boolean`
- `winner: string`

### Trainings

- `folder: string`
- `folder_exists: boolean`
- `trainings: Training[]`

### OwnPrompt

- `name?: string`
- `prompt: string`

### Reference

- `kind: 'variant' | 'lora' | 'winner'`
- `value: string` Variant id, LoRA path or, for winner, the release name
- `strength?: number | null`

### SecondTraining

- `id: string`
- `epochs?: string[]` Epoch keys; empty: the last three epochs
- `base?: string | null` Empty: the main base with its own trigger

### EpochSetup

PATCH: only the fields sent are changed. All of them are remembered.

- `base?: string | null`
- `trigger?: string | null`
- `epochs?: string[] | null` Keys of the selected epochs
- `strengths?: number[] | null`
- `fidelity?: boolean | null`
- `flexibility?: boolean | null`
- `overfit?: boolean | null`
- `dataset?: string | null` Folder relative to the dataset folder
- `frames?: string[] | null`
- `test_prompts?: number[] | null`
- `prompts?: OwnPrompt[] | null`
- `seed_count?: number | null`
- `quality?: 'draft' | 'quality' | null`
- `size?: number[] | null`
- `references?: Reference[] | null`
- `extras?: SecondTraining[] | null`
- `lock?: boolean | null` No other job starts until the test is finished
- `final?: boolean | null` Final round: only the finalists, with extra seeds
- `final_seed?: number | null`
- `step?: number | null` Last step shown in the window
- `new_seed?: boolean = False`

### DatasetFrame

- `name: string`
- `caption: string`
- `size: number[]`
- `source: number[]`

### SetScore

- `score: number`
- `shows: number`

### ColumnScore

- `key: string`
- `total: SetScore`
- `fidelity: SetScore`
- `flexibility: SetScore`
- `overfit: SetScore`

### Scores

- `row: number` Choices that count
- `invalid: number` Choices that do not count: the cell changed later, or they are from an old setup
- `old_setup: boolean` No choices with the current setup; the scores are from the previous one
- `columns: ColumnScore[]`

### Candidate

- `id: string`
- `name: string`
- `detail: string`

### EpochProject

- `id: string`
- `name: string`
- `family: 'anima' | 'sdxl'`
- `trigger: string`
- `base: string`
- `in_folder: boolean`
- `info: TrainingInfo`
- `epoch_list: EpochFile[]`
- `epochs: string[]`
- `strengths: number[]`
- `fidelity: boolean`
- `flexibility: boolean`
- `overfit: boolean`
- `dataset: string`
- `dataset_frames: DatasetFrame[]`
- `frames: string[]`
- `test_prompts: number[]`
- `prompts: OwnPrompt[]`
- `seeds: number[]`
- `seed_count: number`
- `quality: 'draft' | 'quality'`
- `size: number[]`
- `references: Reference[]`
- `extras: SecondTraining[]`
- `sibling_trainings: Candidate[]` Candidates for the second training; same character first
- `previous_winners: Candidate[]` From the release folder; same character first
- `lock: boolean`
- `final: boolean`
- `final_seed: number`
- `step: number`
- `same_setup: boolean` The setup matches the last test, apart from the selected epochs
- `winner: string`
- `winner_strength: number | null`
- `release_warnings: string[]` Reasons to confirm before releasing the winner; empty for a clean test
- `release_block: string` Why the winner cannot be released as it is
- `release: string` Name of the release folder; empty: not prepared yet
- `release_lora: string` Named copy of the winner in the LoRA folder; empty: not copied
- `suggested_name: string` Name of the last release with this training's character in it; empty: no release yet
- `character: string`
- `grid: Grid`
- `scores: Scores`
- `blind: string` Unfinished blind comparison
- `blind_completed: number`
- `blind_total: number`

### SelectWinner

- `key: string` Column key; empty text clears the choice
- `strength?: number | null` Recommended strength

### StartBlind

- `columns?: string[] | null`
- `finalists_only?: boolean = False`

### BlindRow

- `no: number`
- `name: string`
- `prompt: string`
- `seed: number`
- `set: string`
- `frame: string`
- `dataset: string`
- `options: number`
- `selection: number | null` Index from 0; -1 = tie

### BlindSession

No field shows epoch names until the session ends. Image: /epoch/{project}/blind/{id}/{no}/{index}

- `id: string`
- `project: string`
- `rows: BlindRow[]`
- `next: number | null`
- `finished: boolean`
- `left_out: number` Cells left out because they are missing, old or faulty
- `result: Scores | null`

### BlindSelection

- `no: number`
- `selection: number | null` Index from 0, -1 for a tie, None takes the choice back

### ReleaseRequest

- `project: string`
- `name: string` Folder and file name
- `folder?: string | null` Folder inside the LoRA folder for the copy, created if missing. None: no copy
- `strength?: number | null`
- `overwrite?: boolean = False` The old file is kept next to it with the .old suffix
- `approved?: boolean = False` The warnings (release_warnings) were seen; otherwise 409 release_warning

### AddShowcase

- `images: string[]`

### Release

- `name: string`
- `folder: string`
- `file: string`
- `info: Record<string, unknown>`
- `released: boolean` False: a winner is selected but the release is not prepared
- `updated: string` Character whose LoRA was switched to the new copy

### ReleaseSummary

- `name: string`
- `released: boolean`
- `epoch: number | null`
- `showcase: number`

### GuideTopic

- `name: string`
- `description: string`
- `size: number`
- `app: boolean` Has a part that ships with the app
- `personal: boolean` Has a part in the user's notes folder

### Guide

- `main: string`
- `topics: GuideTopic[]`

### WriteNote

Adds a short entry to a topic file or to a character's agent note; with replacement, that line is replaced.

- `target: string` Topic name or character
- `text: string`
- `replacement?: string` Text found in exactly one line; that line is replaced
- `section?: string` Heading in the topic file; added at the end if missing

### NoteResult

- `target: string`
- `kind: 'topic' | 'character'`
- `previous: string` The replaced line
- `size: number`
- `warning: string`

### LlmLink

- `folder: string`
- `command: string`
- `mcp: string` JSON to paste into an MCP client

### TestRequest

Comparison grid built by the agent; also shown in the Lab.

- `characters?: string[]`
- `loras?: AddLora[]` LoRAs without a character, on the family template
- `prompts?: string[]` May contain '||| seed'
- `saved?: boolean = False` The user's test prompts; their text and images are not returned to the agent
- `sweep?: string` setting=value,value (cfg, steps, model, sampler, scheduler, resolution, lora or lora:<name>)
- `extra_loras?: AddLora[]` Each one is a separate column per character
- `bare?: boolean = False` With extra_loras: add a column without them
- `size?: number[] | null`
- `name?: string`
- `dry_run?: boolean = False`
- `approved?: boolean = False`

### Output

- `image: string`
- `time: number`
- `favorite: boolean`
- `upscale: boolean`
- `width: number | null`
- `height: number | null`
- `seed: number | null`
- `prompt: string`
- `character_id: string`
- `variant_id: string`
- `size: number`

### Outputs

- `total: number`
- `items: Output[]`
- `scanning: boolean`

### GalleryPage

- `total: number | null` Only on the first page
- `items: Output[]`
- `cursor: string` For the next page; empty: no more

### GalleryCount

- `name: string`
- `count: number`

### GalleryFilters

- `folders: GalleryCount[]` "." is the main folder; the others include their subfolders
- `months: GalleryCount[]` YYYY-MM, newest first
- `unread: number` Images whose prompt has not been read yet
- `scanning: boolean`

### ImageInfo

- `image: string`
- `time: number`
- `favorite: boolean`
- `upscale: boolean`
- `width: number | null`
- `height: number | null`
- `seed: number | null`
- `prompt: string`
- `character_id: string`
- `variant_id: string`
- `size: number`
- `extra: string` The part of the prompt outside the base
- `path: string`
- `source: string` If upscaled, the image it was made from; prompt and seed are from that one
- `family: string`
- `model: string`
- `steps: number | null`
- `cfg: number | null`
- `sampler: string`
- `scheduler: string`

### PromptDraft

- `prompt: string`
- `full_prompt: string`
- `seed: number | null`
- `size: number[] | null`
- `family: string`
- `characters: string[]`
- `variants: string[]`

### SelectImage

- `image: string`

### ShowFolder

- `place: 'image' | 'output' | 'lora' | 'training' | 'trial' | 'dataset' | 'grid' | 'release' | 'data'`
- `name?: string` image: image name (opened selected); release: release name

### ImageList

- `images: string[]`
- `cell?: number = 320`

### TestPrompt

- `id?: number = 0`
- `name?: string`
- `prompt: string`
- `seed?: number | null`
- `family?: 'anima' | 'sdxl' = 'anima'`
- `size?: number[] | null`

### TestPrompts

- `prompts: TestPrompt[]`

### Template

- `family: 'anima' | 'sdxl'`
- `source: string`
- `previous_exists: boolean`
- `setting: Variant`

### TemplateChanges

- `changes?: Overrides | null`
- `source_variant?: string` Use this variant's settings (without LoRAs and base) as the template
- `revert?: boolean = False`

### LoraRecord

- `name: string`
- `family: string`
- `style: boolean`
- `used_by: string[]`

### LoraList

- `loras: LoraRecord[]`
- `folders: [string, number][]`
- `comfy_open: boolean`

### LoraDetail

- `name: string`
- `family: string`
- `family_source: string`
- `note: string`
- `identity: string`
- `link: string`
- `used_by: string[]`

### TagList

- `tags: string[]`

### TagProblem

- `tag: string`
- `original: string` The real tag if this is an alias; empty: not in the list
- `suggestion: string[]`

### TagSuggestion

- `tag: string`
- `kind: string`
- `count: number`
- `alias: string`

### ComfyStatus

- `status: 'open' | 'closed' | 'starting' | 'unknown'`
- `message: string`
- `address: string`
- `gpu: string`

### ComfyTest

- `open: boolean`
- `ms: number`
- `message: string`

### Restart

- `force?: boolean = False` Even if it interrupts a running job

### UseModels

- `ids?: string[]` Items of GET /setup; empty: all that are offered

### SetupAction

What fixes the item. start: open ComfyUI; choose_program: the file that starts ComfyUI is not known; address: the typed address; folder: choose the folder in the settings; use_model: the file in value can go into the template; link: page to download from.

- `kind: 'start' | 'choose_program' | 'address' | 'folder' | 'use_model' | 'link'`
- `value: string`

### SetupItem

- `id: 'comfy' | 'output_folder' | 'lora_folder' | 'anima_model' | 'anima_text_encoder' | 'anima_vae' | 'sdxl_model' | 'upscale' | 'face'`
- `state: 'ok' | 'missing' | 'optional' | 'unknown'` unknown: ComfyUI has to run first
- `title: string`
- `detail: string`
- `action: SetupAction | null`

### Setup

- `connected: boolean` ComfyUI answers and its output folder is known
- `models: boolean` One model family has all its files
- `items: SetupItem[]`

### FolderStatus

- `field: string` Field name in Settings
- `path: string` Full path in use; empty: unknown
- `exists: boolean`
- `automatic: boolean` Not chosen by hand, detected

### Status

- `version: string`
- `root: string`
- `windowed: boolean`
- `comfy: ComfyStatus`
- `queue: QueueStatus`
- `character: number`
- `variant_count: number`
- `output_folder: string`
- `lora_folder: string`
- `approval_limit: number`
- `client: 'app' | 'llm'`
- `undo: string | null`
- `redo: string | null`
- `news: string` Work completed at this start (backup restored)
- `warnings: string[]` Files repaired, or not repairable, at start (window only)

### Options

- `models: Record<string, string[]>` anima / sdxl
- `samplers: string[]`
- `schedulers: string[]`
- `current: boolean` False: ComfyUI is closed, this is the last known list

### BackupRecord

- `name: string`
- `time: number`
- `size: number`

### BackupStatus

- `backups: BackupRecord[]`
- `git_url: string`
- `git_last: number | null`
- `git_message: string`
- `git_pending: boolean` The latest changes are not pushed yet; it is retried automatically

### GitUrl

- `address: string`

### ErrorReply

Every error has this shape (HTTP 4xx/5xx).

- `error: string`
- `hint: string`
- `code: string`

### Ok

- `ok: boolean`
- `message: string`
- `id: string`

### GeneratedImage

- `no: number`
- `character: string`
- `image: string`
- `path: string`
- `seed: number | null`
- `label: string`
- `size: number[] | null` Upscale: size of the output
- `input_size: number[] | null` Upscale: size of the source

### GenerationResult

Reply of the endpoints that start a generation. dry_run: only the plan; wait: the images when finished; otherwise job.

- `plan: PlanSummary | null`
- `job: JobSummary | null`
- `images: GeneratedImage[]`
- `hidden: boolean` The images are not available to the agent; the user sees them in the Lab
- `errors: string[]`
- `contact: string[]` Paths of the contact sheet files

### Uploaded

- `image: string` Name to use as 'image' in the other endpoints
- `name: string`
- `width: number`
- `height: number`

### PngSummary

- `prompt_field: string`
- `prompt: string`
- `fields: Record<string, string>[]`
- `family: string`
- `settings: Record<string, unknown>`

### UpscaleInfo

- `input: string`
- `name: string`
- `width: number`
- `height: number`
- `redrawable: boolean`
- `reason: string`
- `family: string`
- `auto_factor: number`

### Repair

- `fixed: string[]`
- `left: string[]`
- `history: number`

### UndoResult

- `history: number`
- `summary: string`
- `characters: string[]`

### NewRecord

- `character: Character`
- `variant_id: string`
- `dry_run: boolean`
- `history: number`

### CharacterResult

Merge and split: the resulting character and the history record.

- `character: Character`
- `history: number`

### BrokenRecord

A character whose file cannot be read; not listed and not usable for generation.

- `id: string`
- `name: string`
- `reason: string`
- `recoverable: boolean` Its history has a state to return to

### GridRecord

- `id: string`
- `name: string`
- `kind: 'character' | 'setting'`
- `updated: number`
- `cell: number`

### DatasetFolder

- `path: string`
- `count: number`

### AppliedColumn

- `character_id: string`
- `variant_id: string`
- `history: number`

### ContactResult

- `contact: string[]`

### PathResult

- `path: string`

### Event

WebSocket text message. A binary message = live preview: 4 bytes of header length (big-endian) + JSON {job_id, no, kind} + the image.

- `kind: string`
- `data: Record<string, unknown>`
