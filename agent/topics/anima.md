# anima: writing prompts for Anima characters
Anima understands Danbooru tags and plain English sentences. A mix works well.
- Tags first, for what must be in the image: pose, expression, clothes, framing. Then one to three short sentences: where it is, the light, what happens.
  `sitting, crossed legs, smile, white sundress, straw hat. She sits on a wooden bench by a lake at sunset, warm light on the water.`
- Tags are lower case with spaces instead of underscores. Escape parentheses in names: `bar \(place\)`.
- Weights are about 5 times weaker than on SDXL: `(tag:2.0)` is clearly visible, `(tag:1.2)` hardly is, above 2.5 the composition usually breaks.
- At CFG 1 the negative prompt has no effect, and at low CFG only a little. Describe what you want instead.
- SDXL LoRAs have no effect on Anima; the app refuses to mix the two families.
