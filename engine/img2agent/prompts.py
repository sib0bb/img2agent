"""Prompt text: splitting, combining, checking and parsing prompt files.

Independent of the network and ComfyUI. Main rule: a comma only separates outside parentheses.
`(masterpiece, best quality:1.2)` is one part and is never touched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from img2agent.i18n import _

#: A seed for one prompt at the end of its line:  "pose, night ||| 12345"
SEED_SEP = "|||"

MAX_SEED = 2**32 - 1


# --- Splitting and combining -----------------------------------------------------

def split_top(text: str) -> list[str]:
    """Splits the text at commas outside parentheses and drops empty parts.

    Line breaks separate too. Escaped `\\(` and `\\)` do not change the depth.
    """
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    i = 0
    text = text or ""
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            current.append(text[i : i + 2])
            i += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if (ch == "," and depth == 0) or ch in "\r\n":
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    parts.append("".join(current))
    cleaned = (" ".join(p.split()) for p in parts)
    return [p for p in cleaned if p]


def _key(item: str) -> str:
    return " ".join(item.lower().split())


@dataclass
class Combined:
    text: str
    #: Parts dropped as duplicates (shown in a dry run).
    removed: list[str] = field(default_factory=list)


def combine(base: str, extra: str) -> Combined:
    """base + extra. An identical part does not appear twice; the first one stays.

    A weighted part (`(smile:1.2)`) counts as different from the plain one (`smile`):
    whoever wrote it added it on purpose.
    """
    seen: set[str] = set()
    kept: list[str] = []
    removed: list[str] = []
    for item in split_top(base) + split_top(extra):
        key = _key(item)
        if key in seen:
            removed.append(item)
            continue
        seen.add(key)
        kept.append(item)
    return Combined(", ".join(kept), removed)


# --- Checks ----------------------------------------------------------------------

_BARE_WEIGHT = re.compile(r"^[^()]*[^():\s]\s*:\s*\d+(?:\.\d+)?$")
_WEIGHT = re.compile(r":\s*(\d+(?:\.\d+)?)\s*\)")


#: A weight above this gives a warning. SDXL breaks above 1.4 (tolerated up to 1.5); Anima's weights are about
#: 5 times weaker (SDXL 1.2 = Anima 2.0, normal) and only break the composition above 2.5.
WEIGHT_LIMIT = 1.5
ANIMA_WEIGHT_LIMIT = 2.5


def lint(text: str, max_weight: float = WEIGHT_LIMIT) -> list[str]:
    """Likely mistakes in the prompt (they do not stop the generation).

    max_weight: a larger weight gives a warning (ANIMA_WEIGHT_LIMIT for Anima characters).
    """
    warnings: list[str] = []
    depth = 0
    lowest = 0
    i = 0
    text = text or ""
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            lowest = min(lowest, depth)
        i += 1
    if lowest < 0 or depth != 0:
        warnings.append(_("The parentheses are not balanced; weights may apply in unexpected ways."))

    for item in split_top(text):
        if _BARE_WEIGHT.match(item):
            warnings.append(_("'{part}' is a weight without parentheses: ComfyUI ignores it, write ({part}).", part=item))
    for raw in _WEIGHT.findall(text):
        if float(raw) > max_weight:
            warnings.append(
                _("Weight {weight} is high; on Anima, above 2.5 usually breaks the composition.", weight=raw)
                if max_weight >= ANIMA_WEIGHT_LIMIT else
                _("Weight {weight} is high; above 1.4 usually breaks the image.", weight=raw)
            )
    # Do not repeat the same warning.
    return list(dict.fromkeys(warnings))


def has_tag(text: str, required: str) -> bool:
    """Whether the required tag appears at a word boundary.

    `skirt` matches `pleated skirt` and `(skirt:1.2)`, but not `miniskirt`.
    """
    needle = _key(required)
    if not needle:
        return True
    pattern = r"(?<!\w)" + r"\s+".join(re.escape(w) for w in needle.split()) + r"(?!\w)"
    return re.search(pattern, (text or "").lower()) is not None


def parse_tag_list(raw: str | None) -> list[str]:
    return [t for t in (_key(p) for p in (raw or "").split(",")) if t]


# --- Prompt lines -------------------------------------------------------------

@dataclass
class PromptLine:
    text: str
    seed: int | None = None
    #: Tags required for this line (from the file's #require: directive).
    required: list[str] = field(default_factory=list)
    lineno: int = 0


def _split_seed(line: str) -> tuple[str, int | None]:
    """'pose, night ||| 4242' -> ('pose, night', 4242). Without the separator the seed is None."""
    if SEED_SEP in line:
        body, _sep, tail = line.rpartition(SEED_SEP)
        try:
            return body.strip(), int(tail.strip())
        except ValueError:
            pass  # not a number after the separator: treat it as text so nothing is lost
    return line.strip(), None


def _clean(text: str) -> str:
    return ", ".join(split_top(text))


def single_prompt(text: str) -> list[PromptLine]:
    """The whole text is one prompt (lines are joined). Empty text gives an empty list."""
    body, seed = _split_seed((text or "").strip())
    body = _clean(body)
    return [PromptLine(body, seed, lineno=1)] if body else []


def parse_lines(text: str) -> list[PromptLine]:
    """Every non-empty line is a separate prompt.

    Lines starting with `#` are comments; two of them are directives that apply to
    the lines after them (an empty value resets them):

        #require: thighhighs, from behind
        #seed: 1000
    """
    lines: list[PromptLine] = []
    group_required: list[str] = []
    group_seed: int | None = None
    for no, raw in enumerate((text or "").splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            name, sep, value = line[1:].partition(":")
            name = _key(name)
            if sep and name == "require":
                group_required = parse_tag_list(value)
            elif sep and name == "seed":
                try:
                    group_seed = int(value.strip()) if value.strip() else None
                except ValueError:
                    group_seed = None
            continue
        body, seed = _split_seed(line)
        body = _clean(body)
        if not body:
            continue
        lines.append(
            PromptLine(body, seed if seed is not None else group_seed, list(group_required), no)
        )
    return lines


# --- Names ------------------------------------------------------------------------

def natural_key(name: str) -> tuple:
    """Numeric order: 2.txt comes before 10.txt."""
    parts = re.split(r"(\d+)", name)
    return tuple((0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts if p != "")
