"""Drawing: contact sheets (one cheap image for an agent) and the saved test grid."""

from __future__ import annotations

import functools
import io
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFont

from img2agent import AppError, fileio
from img2agent.i18n import _

#: Longest side of one sheet (models that read images shrink anything larger).
SHEET_MAX = 1568

#: Pillow has no font fallback, so one font has to cover all text of an image. Kana means Japanese; Chinese characters
#: without kana use a Chinese font.
_KANA, _CJK = re.compile(r"[\u3040-\u30ff]"), re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
_FONTS = {
    "": (("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"), ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")),
    "ja": (("YuGothB.ttc", "meiryob.ttc"), ("YuGothM.ttc", "meiryo.ttc", "msgothic.ttc")),
    "zh": (("msyhbd.ttc", "simhei.ttf"), ("msyh.ttc", "simsun.ttc")),
}


def _script(texts: Iterable[str]) -> str:
    text = "".join(texts)
    return "ja" if _KANA.search(text) else "zh" if _CJK.search(text) else ""


@functools.lru_cache(maxsize=64)
def _font(size: int, bold: bool = False, script: str = "") -> ImageFont.ImageFont:
    for key in dict.fromkeys((script, "")):
        heavy, plain = _FONTS[key]
        for name in (heavy if bold else ()) + plain:
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size)
    except TypeError:  # pragma: no cover - old Pillow
        return ImageFont.load_default()


def _fit(text: str, font: ImageFont.ImageFont, width: int, draw: ImageDraw.ImageDraw) -> str:
    if draw.textlength(text, font=font) <= width:
        return text
    while len(text) > 1 and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text + "…"


def contact_sheets(
    folder: Path,
    cells: list[tuple[Path | bytes | None, str]],
    name: str,
    cell: int = 320,
    columns: int | None = None,
    row_labels: list[str] | None = None,
    column_labels: list[str] | None = None,
) -> list[Path]:
    """Joins images into labeled grids and returns the file paths.

    cells: (image, label) pairs, row by row. The cell stays empty if the image is None.
    With row_labels/column_labels the grid gets headings like a table; without them each cell has its own
    label below it. If one sheet would exceed SHEET_MAX, the rows are split over several sheets.
    """
    if not cells:
        raise AppError(_("There are no images for the contact sheet."))
    cell = max(96, min(int(cell), 768))
    tabular = bool(row_labels and column_labels)
    if tabular:
        columns = len(column_labels)  # type: ignore[arg-type]
    elif not columns:
        columns = max(1, min(len(cells), round(math.sqrt(len(cells) * 1.5))))

    # Cell size from the ratio of the first image (character images are usually upright).
    ratio = 1.0
    for source, _label in cells:
        if source is None:
            continue
        handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
        try:
            with Image.open(handle) as img:
                ratio = img.width / img.height
            break
        except OSError:
            continue
    if ratio >= 1:
        cw, ch = cell, max(1, round(cell / ratio))
    else:
        cw, ch = max(1, round(cell * ratio)), cell

    font = _font(max(12, cell // 22), script=_script([*(row_labels or []), *(column_labels or []), *(label for _image, label in cells)]))
    pad = 4
    label_h = 0 if tabular else font.size + 8
    head_h = font.size + 10 if tabular else 0
    side_w = min(220, max(90, cell // 2)) if tabular else 0

    columns = max(1, min(columns, max(1, (SHEET_MAX - side_w) // (cw + pad))))
    rows_per_sheet = max(1, (SHEET_MAX - head_h) // (ch + label_h + pad))
    rows = [cells[i : i + columns] for i in range(0, len(cells), columns)]

    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%m%d-%H%M%S")
    written: list[Path] = []
    for page, start in enumerate(range(0, len(rows), rows_per_sheet), start=1):
        chunk = rows[start : start + rows_per_sheet]
        width = side_w + columns * (cw + pad) + pad
        height = head_h + len(chunk) * (ch + label_h + pad) + pad
        sheet = Image.new("RGB", (width, height), (24, 24, 27))
        draw = ImageDraw.Draw(sheet)
        if tabular:
            for c, text in enumerate(column_labels or []):
                x = side_w + pad + c * (cw + pad)
                draw.text((x + 4, 4), _fit(text, font, cw - 8, draw), fill=(235, 235, 240), font=font)
        for r, row in enumerate(chunk):
            y = head_h + pad + r * (ch + label_h + pad)
            if tabular:
                text = (row_labels or [])[start + r] if start + r < len(row_labels or []) else ""
                draw.text((6, y + 4), _fit(text, font, side_w - 10, draw), fill=(235, 235, 240), font=font)
            for c, (source, label) in enumerate(row):
                x = side_w + pad + c * (cw + pad)
                if source is not None:
                    handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
                    try:
                        with Image.open(handle) as img:
                            thumb = img.convert("RGB")
                            thumb.thumbnail((cw, ch), Image.Resampling.LANCZOS)
                            sheet.paste(thumb, (x + (cw - thumb.width) // 2, y + (ch - thumb.height) // 2))
                    except OSError:
                        source = None
                if source is None:
                    draw.rectangle([x, y, x + cw - 1, y + ch - 1], outline=(90, 90, 96))
                    draw.text((x + 8, y + 8), "no image", fill=(150, 150, 156), font=font)
                if label_h:
                    draw.text((x + 2, y + ch + 2), _fit(label, font, cw - 4, draw),
                              fill=(235, 235, 240), font=font)
        suffix = f"_{page}" if len(rows) > rows_per_sheet else ""
        target = fileio.free_path(folder / f"{name}_{stamp}{suffix}.jpg")
        sheet.save(target, "JPEG", quality=82, optimize=True)
        written.append(target)
    return written


# --- Test grid (saved image) ----------------------------------------------
# The window's result grid as a single file, saved to look at the test later. Unlike a contact sheet it is not a
# shrunken overview: images keep their real size as far as the limits allow, with the prompts and each column's LoRAs below.

#: Limits for total pixels (memory and file size) and the longest side; above them the cells shrink.
TABLE_MAX_PIXELS = 48_000_000
TABLE_MAX_SIDE = 16_000
#: Cell size if no image can be read.
TABLE_CELL = (832, 1216)
#: A dark background, so that the images stand out.
_BG, _SURFACE, _SUNKEN, _BORDER = (14, 16, 19), (22, 25, 30), (29, 33, 39), (42, 47, 55)
_TEXT, _MUTED, _ACCENT = (231, 233, 238), (150, 158, 171), (10, 132, 255)


@functools.lru_cache(maxsize=32)
def _corner(radius: int) -> Image.Image:
    """A smooth quarter circle: the mask of the top left corner (255 inside, 0 outside)."""
    big = Image.new("L", (radius * 4, radius * 4), 0)
    ImageDraw.Draw(big).ellipse([0, 0, radius * 8 - 1, radius * 8 - 1], fill=255)
    return big.resize((radius, radius), Image.Resampling.LANCZOS)


def _corners(radius: int) -> list[tuple[Image.Image, int, int]]:
    """For the four corners: (mask, is it on the right, is it at the bottom)."""
    tile = _corner(radius)
    return [
        (tile, 0, 0),
        (tile.transpose(Image.Transpose.FLIP_LEFT_RIGHT), 1, 0),
        (tile.transpose(Image.Transpose.FLIP_TOP_BOTTOM), 0, 1),
        (tile.transpose(Image.Transpose.ROTATE_180), 1, 1),
    ]


@functools.lru_cache(maxsize=8)
def _rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    width, height = size
    radius = max(0, min(radius, width // 2, height // 2))
    mask = Image.new("L", size, 255)
    if radius:
        for tile, right, bottom in _corners(radius):
            mask.paste(tile, ((width - radius) * right, (height - radius) * bottom))
    return mask


def _rounded_box(sheet: Image.Image, box: tuple[int, int, int, int], radius: int,
                 fill: tuple[int, int, int], back: tuple[int, int, int]) -> None:
    """A filled box with rounded corners. back: the color behind it (used to smooth the corners)."""
    x0, y0, x1, y1 = box
    ImageDraw.Draw(sheet).rectangle([x0, y0, x1 - 1, y1 - 1], fill=fill)
    radius = max(0, min(radius, (x1 - x0) // 2, (y1 - y0) // 2))
    if not radius:
        return
    inside, outside = Image.new("RGB", (radius, radius), fill), Image.new("RGB", (radius, radius), back)
    for tile, right, bottom in _corners(radius):
        sheet.paste(Image.composite(inside, outside, tile),
                    (x1 - radius if right else x0, y1 - radius if bottom else y0))


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, width: int, max_lines: int = 0) -> list[str]:
    """Splits text into lines that fit the width. Long parts without spaces (LoRA file names, Chinese and Japanese text)
    break after a separator (_ - . ,) if possible, otherwise at a letter. Beyond max_lines it is cut with "…"."""
    def fits(piece: str) -> bool:
        return draw.textlength(piece, font=font) <= width

    lines: list[str] = []
    line = ""
    for word in str(text).split():
        if fits(f"{line} {word}".strip()):
            line = f"{line} {word}".strip()
            continue
        if line:
            lines.append(line)
        while len(word) > 1 and not fits(word):
            cut = len(word) - 1
            while cut > 1 and not fits(word[:cut]):
                cut -= 1
            soft = max(word.rfind(mark, 0, cut) for mark in "_-.,") + 1
            if soft > cut // 2:
                cut = soft
            lines.append(word[:cut])
            word = word[cut:]
        line = word
    if line:
        lines.append(line)
    if max_lines and len(lines) > max_lines:
        last = lines[max_lines - 1]
        while last and not fits(last + "…"):
            last = last[:-1]
        lines = lines[: max_lines - 1] + [last + "…"]
    return lines or [""]


def _open_rgb(source: Path | bytes | None) -> Image.Image | None:
    if source is None:
        return None
    handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    try:
        with Image.open(handle) as img:
            return img.convert("RGB")
    except OSError:
        return None


def table_image(
    title: str,
    stamp: str,
    subtitle: str,
    corner: str,
    row_labels: list[str],
    column_labels: list[str],
    cells: dict[tuple[int, int], Path | bytes | None],
    row_notes: list[str] | None = None,
    column_notes: list[str] | None = None,
    legend: list[tuple[str, list[tuple[str, str]]]] | None = None,
) -> Image.Image:
    """Draws the test grid as one image, looking like it does in the window.

    cells: (row, column) -> image; a missing or unreadable cell becomes an empty box.
    row_notes / column_notes: the pale text below a label (such as "seed 1040").
    legend: [(heading, [(name, description)])], the lists of details below the grid.
    """
    if not row_labels or not column_labels:
        raise AppError(_("A test grid needs rows and columns."))
    n_rows, n_cols = len(row_labels), len(column_labels)
    row_notes = list(row_notes or []) + [""] * n_rows
    column_notes = list(column_notes or []) + [""] * n_cols
    legend = [(head, entries) for head, entries in (legend or []) if entries]
    font_of = functools.partial(_font, script=_script([title, subtitle, corner, *row_labels, *column_labels,
                                                       *(text for head, entries in legend for pair in entries for text in (head, *pair))]))

    native = TABLE_CELL
    for source in cells.values():
        if source is None:
            continue
        handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
        try:
            with Image.open(handle) as img:
                native = img.size
            break
        except OSError:
            continue

    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))

    def tall(font: ImageFont.ImageFont) -> int:   # line height
        return round(font.size * 1.28)

    def layout(factor: float) -> dict[str, Any]:
        cw, ch = max(1, round(native[0] * factor)), max(1, round(native[1] * factor))
        unit = max(0.5, min(cw / 832, 1.5))     # scale of text and spacing: stays readable when cells shrink

        def px(value: float) -> int:
            return max(1, round(value * unit))

        L: dict[str, Any] = {"cw": cw, "ch": ch, "px": px}
        L["margin"], L["pad"], L["gap"] = px(32), px(32), px(14)
        L["f_title"], L["f_stamp"], L["f_sub"] = font_of(px(40), True), font_of(px(26)), font_of(px(24))
        L["f_brand"], L["f_head"], L["f_row"] = font_of(px(24), True), font_of(px(28), True), font_of(px(28), True)
        L["f_note"], L["f_corner"] = font_of(px(22)), font_of(px(20))
        L["f_leg"], L["f_leg_b"] = font_of(px(23)), font_of(px(23), True)
        label_w = L["label_w"] = max(px(190), min(px(320), round(cw * 0.36)))
        inner = L["inner"] = label_w + n_cols * (L["gap"] + cw)

        L["sub_lines"] = _wrap(probe, subtitle, L["f_sub"], inner, 2)
        L["title_h"] = tall(L["f_title"]) + px(4) + len(L["sub_lines"]) * tall(L["f_sub"]) + px(22)

        L["heads"] = [_wrap(probe, text, L["f_head"], cw - px(10), 3) for text in column_labels]
        L["corner_lines"] = _wrap(probe, corner, L["f_corner"], label_w - px(12), 2)
        note_h = tall(L["f_note"])
        L["head_h"] = px(12) + max(
            [len(lines) * tall(L["f_head"]) + (note_h if column_notes[j] else 0) for j, lines in enumerate(L["heads"])]
            + [len(L["corner_lines"]) * tall(L["f_corner"])]
        )
        L["rows"] = [
            _wrap(probe, text, L["f_row"], label_w - px(16),
                  max(1, (ch - (note_h if row_notes[i] else 0)) // tall(L["f_row"])))
            for i, text in enumerate(row_labels)
        ]

        legend_h, sections = 0, []
        for head, entries in legend:
            widest = max(round(probe.textlength(name, font=L["f_leg_b"])) for name, _text in entries)
            name_w = min(round(inner * 0.3), widest + 2)
            items = []
            for name, text in entries:
                left = _wrap(probe, name, L["f_leg_b"], name_w, 2)
                right = _wrap(probe, text, L["f_leg"], inner - name_w - px(22), 5)
                items.append((left, right, max(len(left), len(right)) * tall(L["f_leg"]) + px(8)))
            sections.append((head, name_w, items))
            legend_h += px(8) + tall(L["f_leg_b"]) + px(10) + sum(item[2] for item in items) + px(12)
        L["sections"] = sections
        L["legend_h"] = legend_h + (px(40) if sections else 0)

        L["width"] = 2 * (L["margin"] + L["pad"]) + inner
        L["height"] = (2 * (L["margin"] + L["pad"]) + L["title_h"] + L["head_h"]
                       + n_rows * (ch + L["gap"]) - L["gap"] + L["legend_h"])
        return L

    factor = 1.0
    L = layout(factor)
    while (L["width"] * L["height"] > TABLE_MAX_PIXELS or max(L["width"], L["height"]) > TABLE_MAX_SIDE) and L["cw"] > 96:
        factor *= 0.92
        L = layout(factor)

    px, cw, ch, gap = L["px"], L["cw"], L["ch"], L["gap"]
    sheet = Image.new("RGB", (L["width"], L["height"]), _BG)
    draw = ImageDraw.Draw(sheet)
    m, line = L["margin"], max(1, px(2))
    _rounded_box(sheet, (m, m, L["width"] - m, L["height"] - m), px(28), _BORDER, _BG)
    _rounded_box(sheet, (m + line, m + line, L["width"] - m - line, L["height"] - m - line),
                 px(28) - line, _SURFACE, _BORDER)

    x0, y = m + L["pad"], m + L["pad"]
    right = x0 + L["inner"]
    # Heading: title and date on the left, the app's name on the right; the summary below.
    draw.text((x0, y), title, fill=_TEXT, font=L["f_title"])
    after = x0 + round(draw.textlength(title, font=L["f_title"])) + px(16)
    draw.text((after, y + round((L["f_title"].size - L["f_stamp"].size) * 0.8)), stamp, fill=_MUTED, font=L["f_stamp"])
    brand = "img2agent"
    brand_w, logo = round(draw.textlength(brand, font=L["f_brand"])), px(24)
    brand_y = y + round((L["f_title"].size - L["f_brand"].size) * 0.8)
    if after + round(draw.textlength(stamp, font=L["f_stamp"])) + px(40) < right - brand_w - logo - px(10):
        draw.text((right - brand_w, brand_y), brand, fill=_MUTED, font=L["f_brand"])
        _rounded_box(sheet, (right - brand_w - px(10) - logo, brand_y + px(5), right - brand_w - px(10), brand_y + px(5) + logo),
                     px(7), _ACCENT, _SURFACE)
    y += tall(L["f_title"]) + px(4)
    for text in L["sub_lines"]:
        draw.text((x0, y), text, fill=_MUTED, font=L["f_sub"])
        y += tall(L["f_sub"])
    y += px(22)

    # Column headings: aligned to the bottom, centered.
    bottom = y + L["head_h"] - px(12)
    cy = bottom - len(L["corner_lines"]) * tall(L["f_corner"])
    for text in L["corner_lines"]:
        draw.text((x0, cy), text, fill=_MUTED, font=L["f_corner"])
        cy += tall(L["f_corner"])
    column_x = [x0 + L["label_w"] + gap + j * (cw + gap) for j in range(n_cols)]
    for j, lines in enumerate(L["heads"]):
        hy = bottom - len(lines) * tall(L["f_head"]) - (tall(L["f_note"]) if column_notes[j] else 0)
        for text in lines:
            draw.text((column_x[j] + (cw - draw.textlength(text, font=L["f_head"])) / 2, hy), text, fill=_TEXT, font=L["f_head"])
            hy += tall(L["f_head"])
        if column_notes[j]:
            note = _fit(column_notes[j], L["f_note"], cw - px(10), draw)
            draw.text((column_x[j] + (cw - draw.textlength(note, font=L["f_note"])) / 2, hy), note, fill=_MUTED, font=L["f_note"])
    y += L["head_h"]

    radius = px(18)
    for i in range(n_rows):
        lines = L["rows"][i]
        block = len(lines) * tall(L["f_row"]) + (tall(L["f_note"]) if row_notes[i] else 0)
        ty = y + max(0, (ch - block) // 2)
        for text in lines:
            draw.text((x0, ty), text, fill=_TEXT, font=L["f_row"])
            ty += tall(L["f_row"])
        if row_notes[i]:
            draw.text((x0, ty), _fit(row_notes[i], L["f_note"], L["label_w"] - px(16), draw), fill=_MUTED, font=L["f_note"])
        for j in range(n_cols):
            x = column_x[j]
            image = _open_rgb(cells.get((i, j)))
            if image is None:
                _rounded_box(sheet, (x, y, x + cw, y + ch), radius, _SUNKEN, _SURFACE)
                empty = _("no image")
                draw.text((x + (cw - draw.textlength(empty, font=L["f_note"])) / 2, y + (ch - L["f_note"].size) // 2),
                          empty, fill=_MUTED, font=L["f_note"])
                continue
            scale = min(cw / image.width, ch / image.height)
            size = (max(1, min(cw, round(image.width * scale))), max(1, min(ch, round(image.height * scale))))
            if size != image.size:
                image = image.resize(size, Image.Resampling.LANCZOS)
            if size != (cw, ch):   # a different ratio: the rest is filled with the cell background
                _rounded_box(sheet, (x, y, x + cw, y + ch), radius, _SUNKEN, _SURFACE)
            sheet.paste(image, (x + (cw - size[0]) // 2, y + (ch - size[1]) // 2), _rounded_mask(size, radius))
        y += ch + gap
    y -= gap

    if L["sections"]:
        y += px(40)
        draw.line([(x0, y - px(14)), (right, y - px(14))], fill=_BORDER, width=line)
        for head, name_w, items in L["sections"]:
            y += px(8)
            draw.text((x0, y), head, fill=_MUTED, font=L["f_leg_b"])
            y += tall(L["f_leg_b"]) + px(10)
            for left, right_lines, height in items:
                for k, text in enumerate(left):
                    draw.text((x0, y + k * tall(L["f_leg"])), text, fill=_TEXT, font=L["f_leg_b"])
                for k, text in enumerate(right_lines):
                    draw.text((x0 + name_w + px(22), y + k * tall(L["f_leg"])), text, fill=_MUTED, font=L["f_leg"])
                y += height
            y += px(12)
    return sheet
