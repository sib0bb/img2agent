# test: comparison grids
Rows are prompts with a fixed seed. Columns are characters, LoRAs or values of one setting. The grid also opens in the app's Lab.

    img2agent test "A,B" "prompt 1" "prompt 2"               characters side by side
    img2agent test "A,B" "prompt" --sweep lora=0.7,0.85,1    LoRA strength (one LoRA: lora:style=…)
    img2agent test A "prompt" --sweep cfg=4,5,6              or steps, model, sampler, scheduler, resolution
    img2agent test "" "prompt" --lora "new_lora:0.8"         a LoRA without a character
    img2agent test A "prompt" --extra-lora "style_x:0.6" --bare    with and without an extra LoRA
    --saved                                                  the user's saved test prompts; only the user sees the result

- Change one setting at a time. Without `||| seed` the rows use 1000, 1001 and so on.
- Name the clothes in the prompt, or each LoRA picks its own and the comparison is unfair.
- Do not compare Anima and SDXL characters in one grid; they need different prompts.
- Only your latest grid is kept. The user's grids are not touched.
- To look at the result add `--contact`. To keep a value: `img2agent character-edit A --lora-strength character=0.85`.
