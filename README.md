# img2agent

**Character and LoRA studio for ComfyUI, for you and your AI agent.**

![img2agent: a scene prompt on the left, the generated image in the middle, recent images below](docs/images/studio.png)

**Manual:** [English](docs/MANUAL.md) · [简体中文](docs/MANUAL.zh-CN.md) · [日本語](docs/MANUAL.ja.md)

## What it does

- Keeps your characters: base prompt, LoRAs, model and settings, with variants and a history you can undo
- Generates from a short scene prompt, with Danbooru tag completion, a queue and live preview
- Compares characters, LoRAs and settings in grids with fixed seeds
- Tests the epochs of a LoRA you trained, with a blind comparison, and prepares the winner for release
- Upscales, fixes faces and makes variations
- Shows ComfyUI's output folder as a gallery you can search by prompt
- Lets an AI agent do the same work through a command or MCP, within limits you set

## Requirements

- Windows 10 or 11
- [ComfyUI](https://github.com/comfyanonymous/ComfyUI) on the same computer
- An Anima or SDXL (Illustrious) model. img2agent does not include or download models

## Install

1. Download the installer from [Releases](../../releases/latest) and run it.
2. The installer is not signed, so Windows SmartScreen shows a warning. Click **More info**, then **Run anyway**.
3. Follow the [quick start](docs/MANUAL.md#1-quick-start) in the manual.

The app is in English, Simplified Chinese and Japanese.

## Connect your agent

Open the data folder in Claude Code, Codex, Gemini CLI or a similar agent (**Settings › AI agents › Open agent folder**) and ask:

```
Make four images of Alice reading in a café, rainy evening.
I like the second one. Same scene, but with a red scarf.
Compare her LoRA at 0.7, 0.85 and 1.0.
```

For apps that support MCP, use **Copy configuration** on the same page. [More about agents](docs/MANUAL.md#connect-an-ai-agent)

## Privacy

img2agent has no account and no telemetry, and it works with the ComfyUI on your computer. The only thing it ever sends is an optional backup to your own Git repository, and it refuses public ones.

## Build from source

You need Python 3.14 and Node.js 24. See [Development](docs/DEVELOPMENT.md) for the steps and [Architecture](docs/ARCHITECTURE.md) for how the parts fit together.

## Translations

The Chinese and Japanese texts were made with AI. If something reads wrong, corrections are welcome as an issue or pull request.

## License

[MIT](LICENSE). Work by others that is included: [THIRD_PARTY.md](THIRD_PARTY.md).

img2agent is an independent project and is not affiliated with Comfy Org.
