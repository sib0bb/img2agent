"""Danbooru tag completion in the prompt boxes ("thig" -> "thighhighs").

List: tags/danbooru.csv from a1111-sd-webui-tagcomplete (MIT license; github.com/DominikDoom/
a1111-sd-webui-tagcomplete). Line format: tag,kind,use count,"alias,alias". The file is img2agent/data/danbooru.csv;
without it completion is quietly off and the rest of the app is not affected.

The first request reads it into memory as ONE TEXT (most used first, each line "name<TAB>alias…<SOH>kind<SOH>count").
Searching uses str.find for three prefixes: line start (name), tab (alias) and underscore (start of a word). Lines are
in order of use, so the first LIMIT matches are the most used ones. With 91,000 tags this takes about 4 MB and a few ms
per query; one Python object per line took about 16 MB and 120 ms for a query without matches.
"""

from __future__ import annotations

import csv
import re
import threading
from array import array
from bisect import bisect_right
from pathlib import Path
from typing import Any

TAG_FILE = Path(__file__).resolve().parent / "data" / "danbooru.csv"
#: Tags used less than this are left out (memory and noise).
MIN_COUNT = 50
LIMIT = 8
#: Danbooru tag kinds (the number in the csv).
KINDS = {0: "general", 1: "artist", 3: "series", 4: "character", 5: "meta"}

_text: str | None = None          # "\n" + lines + "\n"
_starts = array("I")              # where each line starts in _text (first letter of the name)
_lock = threading.Lock()


def _load() -> str:
    global _text, _starts
    with _lock:
        if _text is None:
            rows: list[tuple[int, str]] = []
            try:
                with open(TAG_FILE, encoding="utf-8", newline="") as f:
                    for row in csv.reader(f):
                        try:
                            name, kind, count = row[0].strip().lower(), int(row[1]), int(row[2])
                        except (IndexError, ValueError):
                            continue
                        if not name or count < MIN_COUNT or any(ch in name for ch in "\t\n\x01"):
                            continue
                        aliases = [a.strip().lower() for a in (row[3] if len(row) > 3 else "").split(",")]
                        aliases = [a for a in aliases if a and not any(ch in a for ch in "\t\n\x01")]
                        rows.append((count, "\t".join([name, *aliases]) + f"\x01{kind}\x01{count}"))
            except OSError:
                rows = []
            rows.sort(key=lambda r: -r[0])
            starts, position = array("I"), 1
            for _, line in rows:
                starts.append(position)
                position += len(line) + 1
            _text, _starts = "\n" + "\n".join(line for _, line in rows) + "\n", starts
        return _text


def available() -> bool:
    return len(_load()) > 2


def to_prompt(tag: str) -> str:
    """Danbooru name -> how it is written in a prompt: underscores become spaces ("white_shirt" -> "white shirt") and
    parentheses are escaped, because in a prompt they mean weight ("nazuna_(yofukashi_no_uta)" -> "nazuna \\(yofukashi
    no uta\\)"). Short faces without letters (^_^, o_o) stay as they are."""
    if len(tag) > 3 and any(ch.isalpha() for ch in tag):
        tag = tag.replace("_", " ")
    return tag.replace("(", "\\(").replace(")", "\\)")


def _first_lines(text: str, needle: str, limit: int) -> list[int]:
    """Index of the first `limit` lines that contain needle; matches in the info part (after SOH) do not count."""
    found: list[int] = []
    at = text.find(needle)
    while at != -1 and len(found) < limit:
        line = bisect_right(_starts, at + 1) - 1
        end = text.find("\x01", _starts[line])
        if at + 1 < end and (not found or found[-1] != line):
            found.append(line)
        at = text.find(needle, at + 1)
    return found


def suggest(query: str, limit: int = LIMIT) -> list[dict[str, Any]]:
    """Tags that match by prefix, most used first. The start of any word of the tag ("skirt" -> "pleated skirt") and
    its aliases match too. A space in the query counts as an underscore."""
    q = query.strip().lower().replace(" ", "_").replace("\\(", "(").replace("\\)", ")")
    if len(q) < 2 or any(ch in q for ch in "\t\n\x01"):
        return []
    text = _load()
    found: list[tuple[bool, int, dict[str, Any]]] = []
    for line in {n for needle in ("\n" + q, "\t" + q, "_" + q) for n in _first_lines(text, needle, limit)}:
        start = _starts[line]
        names, kind, count = text[start:text.find("\n", start)].split("\x01")
        name, *aliases = names.split("\t")
        direct = name.startswith(q) or "_" + q in name
        alias = "" if direct else next((a for a in aliases if a.startswith(q) or "_" + q in a), "")
        found.append((not direct, line, {"tag": to_prompt(name), "kind": KINDS.get(int(kind), ""), "count": int(count),
                                         **({"alias": alias.replace("_", " ")} if alias else {})}))
    # Matches by name first, those that only match by alias last (most used first in each group).
    return [item for _, _, item in sorted(found, key=lambda f: (f[0], f[1]))[:limit]]


def check(tags: list[str]) -> list[dict[str, Any]]:
    """Tags that are not in the list or are an alias: [{tag, original, suggestion}]. Weights and sentences (a period or
    more than 5 words) do not count."""
    text, out, seen = _load(), [], set()
    for raw in tags:
        tag = raw.strip().replace("\\(", "\x02").replace("\\)", "\x03").strip("() ")
        tag = tag.rpartition(":")[0] if tag.rpartition(":")[2].replace(".", "", 1).isdigit() and ":" in tag else tag
        tag = " ".join(tag.strip("() ").lower().split()).replace("\x02", "(").replace("\x03", ")")
        if not tag or tag in seen or "." in tag or len(tag.split()) > 5 or any(ch in tag for ch in "\t\n\x01"):
            continue
        seen.add(tag)
        name = tag.replace(" ", "_")
        if f"\n{name}\t" in text or f"\n{name}\x01" in text:
            continue
        at = next((p for p in (text.find(f"\t{name}{end}") for end in "\t\x01") if p != -1), -1)
        if at != -1:
            start = _starts[bisect_right(_starts, at) - 1]
            own = re.split("[\t\x01]", text[start:text.find("\n", start)], maxsplit=1)[0]
            out.append({"tag": tag, "original": to_prompt(own), "suggestion": []})
            continue
        near = suggest(tag, 3) or [s for word in sorted(tag.split(), key=len, reverse=True)[:1] for s in suggest(word, 3)]
        out.append({"tag": tag, "original": "", "suggestion": [s["tag"] for s in near]})
    return out
