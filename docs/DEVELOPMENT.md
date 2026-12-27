# Development

You need Windows 10 or 11, Python 3.14, Node.js 24 and Git. ComfyUI is not needed: the tests use a fake one. Read [ARCHITECTURE.md](ARCHITECTURE.md) first.

## Set up

```
cd engine
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt

cd ..\app
npm install
node node_modules/electron/install.js
npm run start
```

`npm run start` builds the window and opens it with the data folder `dev-data\` in the repository. Only the packaged app uses `Documents\img2agent`.

## Test

| Command | Folder | What |
|---|---|---|
| `.venv\Scripts\python -m pytest` | `engine` | Engine, command and MCP, in parallel |
| `npm run typecheck` | `app` | Types |
| `npm test` | `app` | Unit tests of the window |
| `npm run e2e` | `app` | Real window and real engine with a fake ComfyUI; windows open off screen |
| `npx playwright test -c playwright.screens.config.ts` | `app` | Screenshots in `docs/screens` (not in Git), made-up data |
| `npx playwright test lifecycle --workers=5` with `ROUNDS=20` | `app` | Many starts and exits |

Do not run the engine tests and the window tests at the same time; both use all cores.

The tests in `app/tests/real` use a real ComfyUI and real LoRAs. They only run with `REAL=1` (or `PACKAGE=1` for the packaged app) and `playwright.real.config.ts`; read the top of each file first.

Every test uses its own temporary data folder. Keep it that way: never point a test at real data or at a real output folder.

## Environment variables

| Variable | Use |
|---|---|
| `IMG2AGENT_ROOT` | Data folder |
| `IMG2AGENT_PROFILE` | Window profile. Only one window can run per profile |
| `IMG2AGENT_GALLERY` | Folder of the gallery index and thumbnails |
| `IMG2AGENT_TEST=1` | The window opens off screen, takes no focus and prints notifications to the console |
| `IMG2AGENT_NO_SAVE=1` | Images go to ComfyUI's temp folder instead of the output folder |
| `IMG2AGENT_COMFY_PORTS` | Ports where ComfyUI is looked for, separated by commas (default `8188,8000`) |
| `IMG2AGENT_LANGUAGE` | Language of engine texts made before the window connects |
| `IMG2AGENT_CLIENT` | Name an agent's jobs are shown under |
| `IMG2AGENT_IDLE` | Seconds until an engine started by the command closes |

## Run the engine alone

```
cd engine
.venv\Scripts\python -m img2agent --root ..\dev-data --stay-open --origin http://localhost:5173
.venv\Scripts\python -m img2agent cli status
```

The second line uses `IMG2AGENT_ROOT` or `Documents\img2agent`, so set the variable first. How to connect, and all endpoints: [API.md](API.md).

## After a change

- **A model or endpoint in the engine:** run `.venv\Scripts\python tools\generate_docs.py`. It writes `docs/API.md` and `app/src/api/types.ts`; a test fails if they are out of date. The introduction of `API.md` is `docs/API-intro.md`.
- **A text the user can read:** write the English sentence in the code with `t('…')` or `tn(…)` in the window, `_("…")` or `n_(…)` in the engine. The sentence is the key of the translations in `app/src/i18n/*.json` and `engine/img2agent/locales/*.json`. Use whole sentences and named placeholders, never a template literal or f-string. `python engine/tools/check_locales.py` lists missing, unused and wrong translations. A missing translation falls back to English. Agents always get English.
- **The agent guide:** edit `agent/`. `SKILL.md` has a size limit that a test checks, because agents read it in every session, and every command and option in it must exist.
- **The database:** add a step to `MIGRATIONS` in `database.py`. Never change an old step.

## Package

```
cd engine
.venv\Scripts\python -m PyInstaller engine.spec --noconfirm

cd ..\app
npm run package        # dist\package\win-unpacked
npm run installer      # dist\package\img2agent-Setup-<version>.exe
```

The engine has to be built first; the app package includes it. The installer is not signed.
