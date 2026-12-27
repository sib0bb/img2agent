# character: adding and editing characters
Every change is kept in the history and the user can undo it.

    img2agent loras <search>                                 a single result also shows its note (trigger)
    img2agent character-add "Name" --lora "<file>[:strength]" --dry-run    template of the LoRA's family + LoRA, not saved
        --identity "<trigger>, <series tag>, <hair, eyes>"   default: 2nd line of the LoRA's note
        --style "<style LoRA>"                               second LoRA for the art style
        --to "Name" --variant "Winter"                       a new variant instead of a new character
    img2agent character-add "Name" --png <image> --base "…"  settings from a ComfyUI image
    img2agent character-add "New name" --copy "Name"         a copy to experiment on
    img2agent character-edit "Name" --size 832x1216 --lora-strength character=0.8 --lora-change "2=new_file"
    img2agent character-edit "Name" --repair                 finds a moved LoRA or model after a PROBLEM line

- The base prompt holds only what is always true: quality tags, trigger, identity. No scene tags.
- `--base` replaces the whole text; read the current one first with `img2agent character "Name"`.
- Default strengths: Anima 1.0, SDXL 0.85. If the LoRA's note gives another value, use that.
- If the trigger is not in the note, ask the user. Do not guess it.
- If a LoRA is refused because of its family, ask before using `--family`.
- Templates (`img2agent template anima`) only affect characters added later.
