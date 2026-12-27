---
name: img2agent
description: Generates character images with ComfyUI through img2agent, writes prompts, compares LoRAs and settings, adds characters, upscales images and gives LoRA release facts. Use it when the user asks for an image, a prompt, a character, a LoRA test, an upscale or a release text.
---
# img2agent

Run the command in the data folder: `.\img2agent` in PowerShell and cmd, `./img2agent` in Git Bash. ComfyUI and the engine start by themselves; do not check the status first.

## Flow
1. Once, before the first image: [[user: `img2agent guide user`, then ]]`img2agent guide anima` or `img2agent guide sdxl`, whichever family the character uses.
2. `img2agent character "<name>"`: base prompt, notes, variants and LoRAs. To find a name: `img2agent characters <search>`.
3. `img2agent generate "<name>" "<prompt>"`: waits, then prints file names and seeds (only names if you gave every seed).

A variant is written `Character/Variant` (`Alice/Winter`) and works wherever a name does.

## Base prompt
Your text is added after the character's base prompt, which already has the quality tags, the LoRA trigger and the identity (hair, eyes). Do not repeat them. Write the scene: pose, expression, clothes, framing, place, light.

## generate
    img2agent generate "A,B" "prompt 1" "prompt 2 ||| 1000"   same prompts and seeds for each character
    img2agent generate A --file workspace/p.txt               one prompt per line (- = stdin)
    img2agent generate --source <image> --add "umbrella" --remove "hat"
                          change an image: same character, scene, seed and size
    --count N             per prompt and character
    --seed N              +1 for each repeat; fix it to compare
    --size 1216x832       this job only; so are --steps, --cfg, --model, --base
    --lora-strength character=0.8,style=0.6   --lora-add "name:0.7"   --lora-remove style
    --negative-add "a, b"   --require "a, b" (if one is missing, nothing is generated)
    --img2img <image> --denoise 0.5,0.6
    --dry-run             time, limits and warnings only; use it before a large job
    --contact             one sheet with all images; only if you will look at it
    --no-wait             return at once; later `img2agent last --wait`
`||| 1000` sets the seed of a line. In a file, `#require: a, b` and `#seed: N` apply to the lines after them.
A job goes on if the command is cut off: `img2agent last`. If it is incomplete: `img2agent resume`.

## Other commands
`upscale <image> [--hires|--face] [--factor 2]` · `variation <image>` · `image <name>` (prompt and seed) · `tag "a, b"` (spelling) · `loras <search>` · `status` · `stop` · `setup` (checks ComfyUI, folders and models; run it when something does not work). Options: `img2agent <command> --help`.

## Rules
- Above the approval limit, add `--approved` only if the user asked for that number of images. Otherwise ask.
- Do not open images to judge them unless the user asks.
- Do not delete files. Characters can only be deleted by the user, in the app. Change a template only on request.
- Report errors and PROBLEM lines as they are; do not work around them.
- To remember something: `img2agent note <character or topic> "<one sentence>"`; `--replace "<part of the old line>"` updates it.

## Topics: `img2agent guide <topic>`, only when needed
- `test`: compare characters, LoRAs and settings in a grid
- `character`: add, edit and repair characters
- `release`: facts about a winning LoRA for its page
- `tasks`: the user's notes on recurring jobs
- `showcase`: the user's notes on showcase images
- `tiers`: the user's own content rules
