# release: facts about a winning LoRA
`img2agent release` lists the trainings that have a winner. `img2agent release "<name>"` gives everything known about one; you do not need to open the LoRA file.
- Scores are `won/shown` from the user's blind comparison: fidelity (like the training images), flexibility (new scenes), overfit (does not just repeat the training images).
- Use only what is listed. If something is missing, ask the user.
- Test prompts and test images are not included, and you should not ask for them.
- Example images come from the showcase. Add some with `img2agent release "<name>" --showcase <image> <image>`; prompt and seed are read from the files.
- Tell the user about WARNING and NOT PREPARED FOR RELEASE lines. Do not put them on the page.
