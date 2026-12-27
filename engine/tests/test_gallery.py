"""Gallery: search, filters, paging, moved images, a separate index file, and no access for agents."""

from __future__ import annotations

import os
import sqlite3

import pytest
from conftest import add_sdxl, make_engine
from fastapi.testclient import TestClient
from fake_comfy import png_bytes, sample_workflow

from img2agent import AppError, api, cli, database, fileio, mcp_server, outputs

APP, LLM = {"x-key": "window"}, {"x-key": "artificial", "x-client": "Claude"}


def put(fake, name, prompt="1girl", when=100.0):
    flow = sample_workflow(1)
    for node in flow.values():
        if "red hair" in str(node["inputs"].get("text", "")):
            node["inputs"]["text"] = prompt
    path = fake.output_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png_bytes(flow))
    os.utime(path, (when, when))
    return path


def index(m):
    m.outputs.scan()
    while m.outputs.read_pending():
        pass


def names(page):
    return [i.image for i in page.items]


@pytest.fixture
def web(m):
    with TestClient(api.create(m, api.Keys("window", "artificial")), base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
        yield client


def test_search_matches_phrases_in_the_positive_prompt(quiet, fake):
    put(fake, "A_00001_.png", "1girl, red dress, park", 1)
    put(fake, "A_00002_.png", "1girl, layered dress", 2)
    put(fake, "A_00003_.png", "She wears a Red  Dress.\nIt is raining", 3)
    put(fake, "A_00004_.png", "1girl, (red_dress:1.2), rain", 4)
    put(fake, "A_00005_.png", r"red shoes, black dress, k1z \(film\)", 5)
    index(quiet)

    def found(text):
        return {name[6] for name in names(quiet.outputs.gallery(text=text))}        # A_0000N_
    assert found("red dress") == {"1", "3", "4"}
    assert found("RED DRE") == {"1", "3", "4"}              # half a word while typing
    assert found("red dress, rain") == {"3", "4"}           # comma: all of them
    assert found("k1z (film)") == {"5"} and found(r"k1z \(film") == {"5"}
    assert found("red dress, ") == {"1", "3", "4"} and len(found("")) == 5
    assert found("red dress，rain") == found("red dress、rain") == {"3", "4"}      # commas of Chinese and Japanese keyboards
    put(fake, "A_00006_.png", "少女在公园里，红色连衣裙", 6)
    index(quiet)
    assert found("公园") == found("连衣裙") == {"6"}           # no spaces between words: found anywhere
    assert found("A_00002") == {"2"}                        # file name
    assert found("blurry") == set()
    for odd in ("(", "[a", "*", "\\", "%", ",,"):          # regex characters do not cause errors
        found(odd)


def test_filters_combine(quiet, fake):
    v = add_sdxl(quiet, "Aqua")
    put(fake, "Aqua_00001_.png", when=100)
    put(fake, "old era 2/Aqua_00002_FAV.png", when=200)
    put(fake, "old era 10/sub/Aqua_00003_.png", when=300)
    put(fake, "old era 1/by hand.png", when=400)
    index(quiet)
    g = quiet.outputs.gallery
    assert g().total == 4 and names(g(star=True)) == ["old era 2/Aqua_00002_FAV.png"]
    assert g(version_id=v.id).total == 3 and names(g(char_id="-")) == ["old era 1/by hand.png"]
    assert names(g(folder=".")) == ["Aqua_00001_.png"]
    assert names(g(folder="old era 1")) == ["old era 1/by hand.png"]           # not mixed up with "old era 10"
    assert names(g(folder="old era 10")) == ["old era 10/sub/Aqua_00003_.png"]
    assert names(g(after=200, before=400)) == ["old era 10/sub/Aqua_00003_.png", "old era 2/Aqua_00002_FAV.png"]
    assert g(char_id="none").total == 0
    facets = quiet.outputs.facets()
    assert [(f.name, f.count) for f in facets.folders] == [(".", 1), ("old era 1", 1), ("old era 2", 1), ("old era 10", 1), ("old era 10/sub", 1)]
    assert sum(a.count for a in facets.months) == 4 and facets.unread == 0


def test_pages_never_skip_or_repeat_images_with_the_same_time(quiet, fake):
    for n in range(7):
        put(fake, f"A_0000{n}_.png", when=100)
        put(fake, f"old/A_0000{n}_.png", when=100)        # the counter started over: same names
    index(quiet)
    seen, cursor, pages = [], "", 0
    while True:
        page = quiet.outputs.gallery(limit=3, cursor=cursor)
        assert (page.total == 14) if not cursor else page.total is None
        seen, cursor, pages = seen + names(page), page.cursor, pages + 1
        if not cursor:
            break
    assert pages == 5 and len(seen) == len(set(seen)) == 14
    with pytest.raises(AppError):
        quiet.outputs.gallery(cursor="broken")


@pytest.mark.parametrize("target", ["old era 12", "Aaa"])      # must not depend on the scan order
def test_moved_images_keep_star_and_are_not_read_again(quiet, fake, monkeypatch, target):
    put(fake, "A_00001_FAV.png", "red dress")
    put(fake, "before/A_00002_.png", "blue dress")
    index(quiet)
    monkeypatch.setattr(outputs, "read_metadata", lambda _p: pytest.fail("read again"))
    (fake.output_dir / target).mkdir()
    (fake.output_dir / "A_00001_FAV.png").rename(fake.output_dir / target / "A_00001_FAV.png")
    (fake.output_dir / "before").rename(fake.output_dir / "after")           # the folder was renamed
    index(quiet)
    assert names(quiet.outputs.gallery(text="red dress", star=True)) == [f"{target}/A_00001_FAV.png"]
    assert names(quiet.outputs.gallery(text="blue dress")) == ["after/A_00002_.png"]
    assert quiet.outputs.gallery().total == 2


def test_same_name_with_other_content_is_read(quiet, fake):
    put(fake, "A_00001_.png", "red dress", 1)
    index(quiet)
    (fake.output_dir / "old").mkdir()
    (fake.output_dir / "A_00001_.png").rename(fake.output_dir / "old" / "A_00001_.png")
    put(fake, "A_00001_.png", "green coat", 2)
    index(quiet)
    assert names(quiet.outputs.gallery(text="green coat")) == ["A_00001_.png"]
    assert names(quiet.outputs.gallery(text="red dress")) == ["old/A_00001_.png"]


def test_plain_upscales_are_found_by_the_prompt_of_their_source(quiet, fake):
    put(fake, "A_00001_.png", "red dress", 1)
    (fake.output_dir / "A_00001_ Upscale_00001_.png").write_bytes(png_bytes(None))
    index(quiet)
    assert quiet.outputs.gallery(text="red dress", upscale=True).total == 1
    assert quiet.outputs.gallery(text="red dress", upscale=False).total == 1


def test_gallery_is_closed_to_llms(web, m, fake):
    add_sdxl(m, "Aqua")
    put(fake, "Aqua_00001_.png", "red dress")
    index(m)
    for path in ("/gallery", "/gallery/filters"):
        assert web.get(path, headers=APP).status_code == 200
        assert web.get(path, headers=LLM).status_code == 403 and web.get(path).status_code == 401
    assert web.post("/favorite", headers=LLM, json={"image": "Aqua_00001_.png"}).status_code == 403
    assert web.post("/outputs/scan", headers=LLM).status_code == 403
    # An image given by name or character is found and opened; there is no search in prompts.
    assert web.get("/outputs", headers=LLM, params={"search": "red dress"}).json()["total"] == 0
    assert web.get("/outputs", headers=LLM, params={"search": "Aqua_00001"}).json()["total"] == 1
    assert "red dress" in web.get("/image-info", headers=LLM, params={"image": "Aqua_00001_"}).json()["prompt"]
    for module in (cli, mcp_server):
        with open(module.__file__, encoding="utf-8") as f:
            source = f.read()
        assert "/gallery" not in source and "/favorite" not in source


def test_index_lives_outside_the_llm_folder_and_backups(tmp_path, fake):
    m = make_engine(tmp_path / "root", fake.url)
    put(fake, "A_00001_.png", "c0k-hidden-prompt")
    index(m)
    m.outputs.thumb(fake.output_dir / "A_00001_.png", 256)
    name = m.backups.take()
    gallery = m.gallery
    m.close()
    assert name and tmp_path / "root" not in gallery.parents and list(gallery.rglob("*.webp"))
    needle = b"c0k-hidden-prompt"
    assert needle in (gallery / "gallery.sqlite").read_bytes()
    for path in (tmp_path / "root").rglob("*"):
        assert path.suffix != ".webp"
        if path.is_file():
            assert needle not in path.read_bytes(), path


@pytest.mark.parametrize("broken", [b"this is not a database" * 400, None])
def test_broken_or_outdated_index_is_rebuilt(tmp_path, fake, broken):
    root = tmp_path / "root"
    path = fileio.gallery_dir(root) / "gallery.sqlite"
    path.parent.mkdir(parents=True)
    if broken:
        path.write_bytes(broken)
    else:
        db = sqlite3.connect(path)
        db.executescript("CREATE TABLE outputs(x); PRAGMA user_version=99;")
        db.close()
    m = make_engine(root, fake.url)
    put(fake, "A_00001_.png", "red dress")
    index(m)
    assert m.outputs.gallery(text="red dress").total == 1 and not m.repair.notices
    m.close()
