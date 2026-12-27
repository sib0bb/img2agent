"""The core that needs no network: prompt handling, workflow graph, tag completion."""

from __future__ import annotations

import copy
import unittest

import pytest
from fake_comfy import LORAS, anima_workflow, png_bytes, sample_workflow

from img2agent import prompts, tags
from img2agent import workflow as wf


class PromptTests(unittest.TestCase):
    def test_split_keeps_groups_whole(self):
        self.assertEqual(
            prompts.split_top("(masterpiece, best quality:1.2), 1girl,, aqua (konosuba) ,"),
            ["(masterpiece, best quality:1.2)", "1girl", "aqua (konosuba)"],
        )

    def test_split_respects_escapes(self):
        self.assertEqual(prompts.split_top(r"chris \(konosuba\), smile"), [r"chris \(konosuba\)", "smile"])

    def test_combine_does_not_break_groups(self):
        # Splitting blindly at commas would drop '(masterpiece' here and leave the parentheses unbalanced.
        base = "(masterpiece, best quality,anime screencap), 1girl, long hair,"
        out = prompts.combine(base, "(masterpiece, detailed background:1.2), standing, 1girl, LONG  hair")
        self.assertEqual(
            out.text,
            "(masterpiece, best quality,anime screencap), 1girl, long hair, "
            "(masterpiece, detailed background:1.2), standing",
        )
        self.assertEqual(out.removed, ["1girl", "LONG hair"])

    def test_combine_keeps_weighted_variant(self):
        self.assertEqual(prompts.combine("smile", "(smile:1.2)").text, "smile, (smile:1.2)")

    def test_combine_empty_sides(self):
        self.assertEqual(prompts.combine("", "a, b").text, "a, b")
        self.assertEqual(prompts.combine("a,", "").text, "a")

    def test_has_tag_word_boundary(self):
        self.assertFalse(prompts.has_tag("standing, miniskirt", "skirt"))
        self.assertTrue(prompts.has_tag("standing, pleated skirt", "skirt"))
        self.assertTrue(prompts.has_tag("(Skirt:1.2), park", "skirt"))
        self.assertTrue(prompts.has_tag("from  behind, park", "from behind"))
        self.assertFalse(prompts.has_tag("long hair", "air"))

    def test_lint(self):
        self.assertTrue(any("not balanced" in w for w in prompts.lint("(smile, park")))
        self.assertTrue(any("without parentheses" in w for w in prompts.lint("1girl, large breasts:0.5")))
        self.assertTrue(any("is high" in w for w in prompts.lint("(smile:1.8)")))
        self.assertEqual(prompts.lint("(smile:1.2), embedding:Neg-v2, emilia (re:zero)"), [])
        # Weights are about 5 times weaker on Anima: 2.0 is normal, the warning starts above 2.5.
        self.assertEqual(prompts.lint("(underboob:2.0), (cameltoe:2.5)", prompts.ANIMA_WEIGHT_LIMIT), [])
        self.assertTrue(any("on Anima, above 2.5" in w for w in prompts.lint("(smile:3.0)", prompts.ANIMA_WEIGHT_LIMIT)))
        self.assertTrue(any("above 1.4" in w for w in prompts.lint("(underboob:2.0)")))

    def test_parse_lines_seeds_and_directives(self):
        text = "\n".join([
            "# a comment line",
            "standing, night ||| 1000",
            "#require: thighhighs, from behind",
            "#seed: 77",
            "sitting",
            "walking ||| 5",
            "#require:",
            "#seed:",
            "",
            "running",
        ])
        lines = prompts.parse_lines(text)
        self.assertEqual([(l.text, l.seed, l.required) for l in lines], [
            ("standing, night", 1000, []),
            ("sitting", 77, ["thighhighs", "from behind"]),
            ("walking", 5, ["thighhighs", "from behind"]),
            ("running", None, []),
        ])
        self.assertEqual(lines[0].lineno, 2)

    def test_seed_separator_without_number_is_text(self):
        self.assertEqual(prompts.parse_lines("a ||| b")[0].text, "a ||| b")

    def test_single_prompt_merges_lines(self):
        line = prompts.single_prompt("standing,\nnight ||| 42")[0]
        self.assertEqual((line.text, line.seed), ("standing, night", 42))
        self.assertEqual(prompts.single_prompt("  \n "), [])

    def test_natural_key(self):
        names = ["10.txt", "2.txt", "1.txt", "a2.txt"]
        self.assertEqual(sorted(names, key=prompts.natural_key), ["1.txt", "2.txt", "10.txt", "a2.txt"])


class WorkflowTests(unittest.TestCase):
    def test_png_roundtrip_and_errors(self):
        self.assertEqual(wf.extract_from_png(png_bytes(sample_workflow())), sample_workflow())
        with self.assertRaises(wf.WorkflowError):
            wf.extract_from_png(png_bytes(None))
        with self.assertRaises(wf.WorkflowError):
            wf.validate({"nodes": [], "links": []})

    def test_detects_positive_not_negative(self):
        d = wf.detect(sample_workflow(2))
        self.assertEqual(d.prompt_node.ref, "3.text")
        self.assertEqual(wf.trace_negative(sample_workflow(), "5").node_id, "4")

    def test_trace_through_intermediate_nodes(self):
        flow = sample_workflow()
        flow["20"] = {"class_type": "ConditioningCombine",
                      "inputs": {"conditioning_1": ["3", 0], "conditioning_2": ["4", 0]}}
        flow["5"]["inputs"]["positive"] = ["20", 0]
        self.assertEqual(wf.trace_positive(flow, "5").node_id, "3")

    def test_custom_advanced_sampler(self):
        flow = {
            "1": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["2", 0], "guider": ["3", 0]}},
            "2": {"class_type": "RandomNoise", "inputs": {"noise_seed": 5}},
            "3": {"class_type": "CFGGuider", "inputs": {"positive": ["4", 0], "negative": ["5", 0], "cfg": 4.0}},
            "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "positive"}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"text": "negative"}},
        }
        self.assertEqual(wf.detect(flow).prompt_node.text, "positive")
        self.assertEqual(wf.seed_fields(flow), [("2", "noise_seed")])
        self.assertEqual(wf.read_params(flow)["cfg"], 4.0)

    def test_read_params(self):
        p = wf.read_params(sample_workflow(2))
        self.assertEqual((p["checkpoint"], p["width"], p["height"], p["steps"], p["cfg"]),
                         ("model_a.safetensors", 832, 1216, 25, 7.0))
        self.assertEqual((p["sampler"], p["scheduler"], p["clip_skip"], p["negative"]),
                         ("euler", "normal", -2, "watermark, text"))
        # In the order they are applied: style/helper first, the character's LoRA after it.
        self.assertEqual([l["name"] for l in p["loras"]], [LORAS[2], LORAS[0]])

    def test_apply_changes(self):
        flow = sample_workflow(2)
        wf.apply_changes(flow, {"steps": "30", "cfg": 4.5, "width": 1024, "height": 1536,
                                "sampler": "euler_ancestral", "negative": "new",
                                "lora_strength": {"2": 0.6}, "lora_name": {1: "Series\\other.safetensors"}})
        p = wf.read_params(flow)
        self.assertEqual((p["steps"], p["cfg"], p["width"], p["sampler"], p["negative"]),
                         (30, 4.5, 1024, "euler_ancestral", "new"))
        self.assertEqual(p["loras"], [{"name": "Series\\other.safetensors", "strength": 0.8},
                                      {"name": "Series\\character.safetensors", "strength": 0.6}])
        self.assertEqual(flow["11"]["inputs"]["strength_clip"], 0.6)
        with self.assertRaises(wf.WorkflowError):
            wf.apply_changes(flow, {"lora_strength": {3: 1.0}})
        with self.assertRaises(wf.WorkflowError):
            wf.apply_changes(flow, {"steps": "many"})

    def test_add_and_remove_lora(self):
        flow = sample_workflow(0)
        wf.add_lora(flow, "Series\\character.safetensors", 0.9)
        self.assertEqual(flow["5"]["inputs"]["model"], ["10", 0])
        self.assertEqual(flow["3"]["inputs"]["clip"], ["10", 1])
        self.assertEqual(flow["4"]["inputs"]["clip"], ["10", 1])
        self.assertEqual(flow["10"]["inputs"]["model"], ["1", 0])
        self.assertEqual(flow["10"]["inputs"]["clip"], ["2", 0])
        wf.add_lora(flow, "Series\\other.safetensors")
        self.assertEqual([l["name"] for l in wf.read_params(flow)["loras"]],
                         ["Series\\character.safetensors", "Series\\other.safetensors"])
        wf.remove_lora(flow, 1)
        self.assertEqual([l["name"] for l in wf.read_params(flow)["loras"]], ["Series\\other.safetensors"])
        self.assertEqual(flow["11"]["inputs"]["model"], ["1", 0])
        wf.remove_lora(flow, 1)
        self.assertEqual(flow["5"]["inputs"]["model"], ["1", 0])
        self.assertEqual(flow["3"]["inputs"]["clip"], ["2", 0])
        self.assertEqual(wf.read_params(flow)["loras"], [])

    def test_standard_workflow_is_a_complete_character_skeleton(self):
        # Adding by hand: a skeleton made without a PNG must work the same way as one from a PNG.
        flow = wf.standard_workflow("model_a.safetensors", 832, 1216, 30, 5, "euler_ancestral", "karras", "watermark")
        self.assertEqual(wf.validate(flow), flow)
        self.assertEqual(wf.detect(flow).prompt_node.ref, ".".join(wf.STANDARD_PROMPT))
        p = wf.read_params(flow)
        self.assertEqual((p["checkpoint"], p["width"], p["height"], p["steps"], p["cfg"]),
                         ("model_a.safetensors", 832, 1216, 30, 5.0))
        self.assertEqual((p["sampler"], p["scheduler"], p["clip_skip"], p["negative"], p["loras"]),
                         ("euler_ancestral", "karras", -2, "watermark", []))

        wf.add_lora(flow, "style.safetensors", 0.8)
        wf.add_lora(flow, "character.safetensors", 0.9)
        self.assertEqual(wf.read_params(flow)["loras"], [{"name": "style.safetensors", "strength": 0.8},
                                                         {"name": "character.safetensors", "strength": 0.9}])
        # The usual links: 1 -> 2 -> 10 -> 11 -> sampler/prompts.
        self.assertEqual((flow["10"]["inputs"]["model"], flow["10"]["inputs"]["clip"]), (["1", 0], ["2", 0]))
        self.assertEqual((flow["11"]["inputs"]["model"], flow["11"]["inputs"]["clip"]), (["10", 0], ["10", 1]))
        self.assertEqual(flow["5"]["inputs"]["model"], ["11", 0])
        self.assertEqual((flow["3"]["inputs"]["clip"], flow["4"]["inputs"]["clip"]), (["11", 1], ["11", 1]))
        self.assertEqual(flow["7"]["inputs"]["vae"], ["1", 2])

        ready = wf.prepare(flow, *wf.STANDARD_PROMPT, "1girl, standing", 7, negative_extra="text")
        self.assertEqual((ready["3"]["inputs"]["text"], ready["4"]["inputs"]["text"], ready["5"]["inputs"]["seed"]),
                         ("1girl, standing", "watermark, text", 7))

    def test_anima_workflow(self):
        # Anima: the model is in UNETLoader (unet_name); in the app it is still the "checkpoint" parameter.
        flow = anima_workflow()
        self.assertEqual(wf.model_list(flow), "unets")
        self.assertEqual(wf.model_list(sample_workflow()), "checkpoints")
        self.assertEqual(wf.detect(flow).prompt_node.ref, "5.text")
        p = wf.read_params(flow)
        self.assertEqual((p["checkpoint"], p["steps"], p["cfg"], p["sampler"], p["scheduler"], p["negative"]),
                         ("anima_turbo.safetensors", 10, 1.5, "er_sde", "simple", "worst quality, low quality"))
        self.assertNotIn("clip_skip", p)
        wf.apply_changes(flow, {"checkpoint": "anima_base.safetensors", "steps": 30, "cfg": 4})
        self.assertEqual(flow["1"]["inputs"], {"unet_name": "anima_base.safetensors", "weight_dtype": "default"})
        self.assertEqual((flow["8"]["inputs"]["steps"], flow["8"]["inputs"]["cfg"]), (30, 4.0))
        # The LoRA chain goes between the model loader and the text encoder; both are LoraLoader.
        wf.add_lora(flow, "Anima\\girl.safetensors", 1.0)
        wf.add_lora(flow, "Anima\\Anima Artstyle\\series_style.safetensors", 1.0)
        self.assertEqual((flow["11"]["inputs"]["model"], flow["11"]["inputs"]["clip"]), (["1", 0], ["2", 0]))
        self.assertEqual((flow["12"]["inputs"]["model"], flow["12"]["inputs"]["clip"]), (["11", 0], ["11", 1]))
        self.assertEqual(flow["8"]["inputs"]["model"], ["12", 0])
        self.assertEqual((flow["5"]["inputs"]["clip"], flow["6"]["inputs"]["clip"]), (["12", 1], ["12", 1]))
        self.assertEqual([l["name"] for l in wf.read_params(flow)["loras"]],
                         ["Anima\\girl.safetensors", "Anima\\Anima Artstyle\\series_style.safetensors"])
        wf.remove_lora(flow, 1)
        self.assertEqual(flow["12"]["inputs"]["model"], ["1", 0])
        self.assertEqual(wf.model_list(flow), "unets")

    def test_upscale_workflows(self):
        self.assertEqual(wf.upscale_prefix("Alice (Anima)_00012_.png"), "Alice (Anima)_00012_ Upscale")
        self.assertEqual(wf.upscale_prefix("C:\\a\\b%date%:x.webp", hires=True), "b_date__x Upscale Hires")
        # ESRGAN: the model enlarges 4 times; for 2× it is halved with lanczos.
        two = wf.upscale_workflow("img2agent/a.png", "a Upscale", 2)
        self.assertEqual(wf.validate(two), two)
        classes = {n["class_type"]: n["inputs"] for n in two.values()}
        self.assertEqual(classes["UpscaleModelLoader"]["model_name"], "RealESRGAN_x4plus_anime_6B.pth")
        self.assertEqual((classes["ImageScaleBy"]["scale_by"], classes["ImageScaleBy"]["upscale_method"]), (0.5, "lanczos"))
        self.assertEqual(classes["SaveImage"]["filename_prefix"], "a Upscale")
        four = wf.upscale_workflow("a.png", "a Upscale", 4)
        self.assertNotIn("ImageScaleBy", {n["class_type"] for n in four.values()})
        with self.assertRaises(wf.WorkflowError):
            wf.upscale_workflow("a.png", "x", 3)
        with self.assertRaises(wf.WorkflowError):
            wf.hires_workflow(sample_workflow(), "a.png", "x", factor=4)          # hires has no 4×

        # Hires fix: the image's own workflow; the 2× enlarged image instead of the empty latent, low denoise.
        for original, vae in ((sample_workflow(1), ["1", 2]), (anima_workflow(1), ["3", 0])):
            frozen = copy.deepcopy(original)
            hires = wf.hires_workflow(original, "img2agent/a.png", "a Upscale Hires", 0.35)
            self.assertEqual(original, frozen)                                   # the original workflow did not change
            sampler = wf.find_samplers(hires)[0]
            inputs = hires[sampler]["inputs"]
            encoder = hires[inputs["latent_image"][0]]
            self.assertEqual((encoder["class_type"], encoder["inputs"]["vae"]), ("VAEEncode", vae))
            self.assertEqual(hires[encoder["inputs"]["pixels"][0]]["class_type"], "ImageScaleBy")
            self.assertEqual((inputs["denoise"], inputs["seed"]), (0.35, original[sampler]["inputs"]["seed"]))
            self.assertNotIn("EmptyLatentImage", {n["class_type"] for n in hires.values()})
            self.assertEqual(wf.read_params(hires)["prefix"], "a Upscale Hires")
            self.assertEqual(wf.read_params(hires)["loras"], wf.read_params(original)["loras"])
        with self.assertRaises(wf.WorkflowError):
            wf.hires_workflow(sample_workflow(), "a.png", "x", 1.5)             # strength out of range
        broken = sample_workflow()
        del broken["7"]                                                          # no VAE decoder
        with self.assertRaises(wf.WorkflowError):
            wf.hires_workflow(broken, "a.png", "x")

    def test_face_workflow(self):
        # Face fix: the ESRGAN upscale goes into FaceDetailer with the image's own model, prompts, VAE and seed; the
        # chain that made the original image (sampler, empty latent, decoder) is removed.
        self.assertEqual(wf.upscale_prefix("a_00001_.png", method="face"), "a_00001_ Upscale Face")
        for original, vae, clip in ((sample_workflow(1), ["1", 2], ["10", 1]), (anima_workflow(1), ["3", 0], ["11", 1])):
            frozen = copy.deepcopy(original)
            face = wf.face_workflow(original, "img2agent/a.png", "a Upscale Face", 0.45, factor=4)
            self.assertEqual(original, frozen)
            classes = {n["class_type"]: n["inputs"] for n in face.values()}
            fd = classes["FaceDetailer"]
            sampler = wf.find_samplers(original)[0]
            self.assertEqual((fd["vae"], fd["clip"], fd["denoise"]), (vae, clip, 0.45))
            self.assertEqual((fd["seed"], fd["steps"], fd["positive"]), (original[sampler]["inputs"]["seed"],
                             original[sampler]["inputs"]["steps"], original[sampler]["inputs"]["positive"]))
            self.assertEqual(classes["UltralyticsDetectorProvider"]["model_name"], "bbox/face_yolov8m.pt")
            self.assertNotIn("ImageScaleBy", classes)                                # 4×: no shrinking
            self.assertEqual(face[fd["image"][0]]["class_type"], "ImageUpscaleWithModel")
            for gone in ("KSampler", "EmptyLatentImage", "VAEDecode"):
                self.assertNotIn(gone, classes)
            save = classes["SaveImage"]
            self.assertEqual((face[save["images"][0]]["class_type"], save["filename_prefix"]), ("FaceDetailer", "a Upscale Face"))
        with self.assertRaises(wf.WorkflowError):
            wf.face_workflow(sample_workflow(), "a.png", "x", 0)                 # strength out of range

    def test_prepare_is_a_copy(self):
        original = sample_workflow()
        frozen = copy.deepcopy(original)
        ready = wf.prepare(original, "3", "text", "new prompt", 42, negative_extra="cigarette, text",
                           changes={"steps": 10})
        self.assertEqual(original, frozen)
        self.assertEqual(ready["3"]["inputs"]["text"], "new prompt")
        self.assertEqual(ready["4"]["inputs"]["text"], "watermark, text, cigarette")
        self.assertEqual((ready["5"]["inputs"]["seed"], ready["5"]["inputs"]["steps"]), (42, 10))

    def test_negative_extra_without_negative_node(self):
        flow = sample_workflow()
        del flow["5"]["inputs"]["negative"]
        with self.assertRaises(wf.WorkflowError):
            wf.prepare(flow, "3", "text", "x", 1, negative_extra="a")


def test_template_and_fill_equal_prepare():
    """The template the queue stores gives the same result as preparing the workflow directly."""
    for flow, node in ((sample_workflow(2), "3"), (anima_workflow(1), "5")):
        for changes in (None, {"cfg": 4.0, "lora_strength": {1: 0.5}}, {"init_image": ["x.png", 100, 100], "denoise": 0.5}):
            direct = wf.prepare(flow, node, "text", "a, b", 77, "extra", changes)
            assert wf.fill(wf.make_template(flow, node, "text", "extra", changes), node, "text", "a, b", 77) == direct


def test_digest_ignores_names_but_not_settings():
    flow = sample_workflow(1)
    base = wf.template_digest(wf.make_template(flow, "3", "text"))
    renamed = copy.deepcopy(flow)
    wf.set_param(renamed, "prefix", "Other")
    assert wf.template_digest(wf.make_template(renamed, "3", "text")) == base
    assert wf.template_digest(wf.make_template(wf.without_saving(flow), "3", "text")) == base
    assert wf.template_digest(wf.make_template(flow, "3", "text", None, {"steps": 14})) != base
    sent = wf.prepare(flow, "3", "text", "cat", 5)
    assert wf.digest_of_image(sent) == wf.cell_digest(base, "cat", 5)
    assert wf.digest_of_image(wf.prepare(flow, "3", "text", "cat", 6)) != wf.cell_digest(base, "cat", 5)


@pytest.fixture
def tag_file(tmp_path, monkeypatch):
    path = tmp_path / "danbooru.csv"
    monkeypatch.setattr(tags, "TAG_FILE", path)
    monkeypatch.setattr(tags, "_text", None)
    return path


def test_tag_suggestions(tag_file):
    tag_file.write_text(
        'thighs,0,500000,"thigh"\nthighhighs,0,900000,"thigh_highs,thighhigh"\npleated_skirt,0,300000,""\n'
        'nazuna_(yofukashi_no_uta),4,4000,""\n^_^,0,20000,""\nthigh_strap,0,30,""\nbroken line\n', encoding="utf-8")
    names = lambda q: [s["tag"] for s in tags.suggest(q)]      # noqa: E731
    assert names("thig") == ["thighhighs", "thighs"]           # most used first; the one with 30 uses is left out
    assert names("skirt") == names("pleated sk") == ["pleated skirt"]
    assert names("nazu") == ["nazuna \\(yofukashi no uta\\)"]
    assert names("^_") == ["^_^"]
    assert (names("t"), names("zzz")) == ([], [])


def test_missing_tag_list_turns_completion_off(tag_file):
    assert (tags.available(), tags.suggest("thig")) == (False, [])
