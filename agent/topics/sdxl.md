# sdxl: writing prompts for SDXL / Illustrious characters
- Danbooru tags only, lower case, separated by commas. No sentences. About 8 to 15 tags are enough for a scene.
- Order: pose and expression, clothes, place, light. Earlier tags count more.
- Weights: `(tag:1.2)`. Above 1.4 the image usually breaks. `tag:1.2` without parentheses is not a weight.
- One exact tag is stronger than a description: `smirk`, `from behind`, `pleated skirt`.
- Many background tags pull attention away from the character; one or two are enough.
- Check the spelling with `img2agent tag "a, b"`.
