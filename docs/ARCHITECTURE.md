# Architecture

img2agent has three parts: an engine that does all the work, a window for people, and a command and MCP server for AI agents.

```
window (Electron, React) ──┐
img2agent command ─────────┼── engine (Python, FastAPI, SQLite) ── ComfyUI
MCP server (stdio) ────────┘
```

| Folder | Contents |
|---|---|
| `engine/` | Python package `img2agent`: engine, command, MCP server, tests |
| `app/` | Electron main process (`electron/`), React window (`src/`), tests |
| `agent/` | Guide for AI agents, installed into the data folder |
| `docs/` | Manual, this file, [DEVELOPMENT.md](DEVELOPMENT.md), [API.md](API.md) (generated) |

## Rules that must stay true

1. The engine is the only one that generates and the only one that writes data. The window, the command and MCP talk to it.
2. The LoRA, dataset and ComfyUI folders are read only, with two exceptions: marking a favorite renames the output file, and Prepare release copies the winner into the LoRA folder the user picked. A file that img2agent did not make is never overwritten.
3. Nothing the user typed is lost silently. Every change to a character is kept in the history and can be undone.
4. An error says what happened and what to do. Something that was not verified is never shown as verified.
5. Limits for agents are enforced in the engine, not in the command.
6. The app sends nothing to the internet, except the backup to a Git repository if the user sets one, and only after checking that the repository is not public.

## Engine

- It listens on 127.0.0.1 only, on a random port, with a new key at every start. Host and Origin are checked.
- There are two keys: one for the window and one for agents. The agent key is in `.engine.json` in the data folder. The window's connection file is in `%APPDATA%\img2agent\engine\`, outside the folder agents work in. Endpoints marked `private` in `api.py` only accept the window's key.
- One engine per data folder. The window starts it; if it is closed, the command or MCP starts it without a window. It closes when no window is connected and there is nothing to do. A closing engine writes that to `.engine.json`, and the next one waits for the lock.
- News is pushed over a WebSocket (`/events`); the window does not poll. Live preview frames are only requested from ComfyUI while a window shows them.
- Locks are always taken in the order epoch, grid, character, queue, db. Slow work (HTTP, git, hashing) is not allowed under the last three. `locks.py` turns a violation into an error in the tests.

### Storage

| What | Where |
|---|---|
| Characters, templates, test prompts, settings | Readable JSON in `data/`, written atomically |
| Jobs, results, character history, grids, epoch tests | `data/engine.sqlite` (WAL, versioned schema) |
| Gallery index and thumbnails | `%USERPROFILE%\.img2agent\gallery\<id>\`, rebuilt from the images if lost |
| Notes for agents | `notes/*.md` |

The gallery index is a separate file so that agents working in the data folder do not come across it. Gallery search and favorites have no command or MCP tool: an agent can only find images by name or character.

A character change is written to the history first and then to the JSON file. If the process stops in between, the next start finishes the write, but only if the record has not changed since. A damaged file is replaced by the newest good backup; the damaged one stays next to it as `.broken-<time>`, and the user is told.

### Concepts

- **Character** and **variant**: a character has one or more variants. A variant is a complete ComfyUI workflow, a base prompt and a file name prefix. Every generation uses one variant.
- **Job**: a plan (list of items), a source (`user` or `llm:<name>`) and a kind. A dry run and a real run use the same plan. The queue stores the workflows, so a waiting job runs with the settings it was started with.
- **Grid**: columns (variant, variant with changes, LoRA file, epoch) and rows (prompt, seed, size). The whole Lab is built on it. An epoch test is the grid `e:<project>`.
- **Epoch**: identified by `<training>|<epoch>`, not by its path, so moving the folder does not break a test. If the content of the file changes, its cells become `old`.

### Decisions that are easy to break

- **Stopping** only interrupts our own job, never one started in ComfyUI by hand.
- **If ComfyUI closes**, the job is paused, not failed. A closed local port is noticed in about 3 seconds. An open port without an answer (a model is loading) gets 90 seconds.
- **Time estimates** come from measurements for the same model, size, steps and CFG, or are scaled from the same model.
- **LoRA verification**: `verified` needs proof that ComfyUI ran the loader for this image and logged no "not loaded" warning. If no layer of the file fits the model, that alone is a `problem`. ComfyUI caches loaders by file name, so a grid asks ComfyUI to free its models before a LoRA that is new or has changed. The log endpoint is internal to ComfyUI; if it disappears, results become `unverified`, never wrongly `verified`.
- **Blind comparison**: the order is shuffled per row and stays in the engine. The window only knows session, row and position until the end.
- **Scores**: one point per row, shared on a tie. If a row is judged again, the last choice counts. A row whose images changed later is not counted. Only votes made with the current setup count; if there are none, earlier ones are returned as `old_setup`.
- **Retention**: only the current test and the one before it are kept per kind, and one grid of the agents. Images are never deleted.
- **Agent seeds** are short and consecutive, so that the command can print `seed 41-44`.
- **Git backup**: on closing, the commit is made under the data lock and pushed afterwards for at most 5 seconds. Otherwise it is sent after the next start. The data goes to the branch `data`.

## Agents

`cli.py` holds the commands and the text format; `mcp_server.py` offers six tools on the same functions; `client.py` finds or starts the engine; `notes.py` installs the guide.

- At every start the engine writes `img2agent.cmd`, `img2agent`, `AGENTS.md`, `CLAUDE.md` and two copies of `SKILL.md` into the data folder. The source is `agent/`; edits in the data folder are overwritten.
- `[[topic: text]]` and the index line of a topic stay in `SKILL.md` only if the topic exists. The user's own notes are in `notes/`; a topic with the same name as one of the app's is joined to it.
- Output is short on purpose: no line that would not change the agent's next step.
- MCP clients often give up after 60 seconds. `generate` and `result` therefore wait 45 seconds and then return the job number.

## Window

- `electron/engine.ts` owns the engine process and the only connection to it. The key never reaches the page. `scheme.ts` serves the page and passes `app://img2agent/m/…` to the engine, so addresses stay the same when the port changes. Thumbnail requests are queued there (four at a time, the latest first).
- `electron/main.ts` has one way out, `exit()`: save open fields, close the engine (it makes a backup), quit. Do not add work to `will-quit`.
- `src/state/` holds the stores (zustand). `src/shared/` has controls and pickers, `src/image/` the viewer and image parts used by every screen. The screens are `studio`, `characters`, `lab`, `gallery` and `settings`.
- To add a screen, edit `shell/areas.ts` and `App.tsx`. Its shortcut follows from its place in the list.

Patterns to follow:

- Requests: `api('PATCH /variants/{id}', { path, body })` is typed from the engine's models. `attempt(() => …)` shows the error as a message; catch `ApiError` yourself to show it next to a field.
- Messages: `notify(text, { action })`. If an action can be undone, do not ask first; offer Undo. `askApproval` is only for what cannot be undone.
- Typed text: `makePersistent` for a store, `useInstantText` for a field that saves at once. Text that could not be saved stays on disk as a draft and is sent later. Add the key of a new field to `state/recovery.ts`, and let the saving function throw on failure.
- Anything that changes on every step belongs in a small component that alone subscribes to `useProgress`.
- Long lists use `VirtualList`. No screen draws hundreds of items at once.
- Screen shortcuts do nothing while a layer is open (`layerOpen()`).
- An event may arrive before the reply to a request that was sent earlier. The event is newer.
