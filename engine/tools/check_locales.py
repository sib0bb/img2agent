"""Compares the text in the source with the translations: missing or unused keys, and placeholders that do not match.

    python engine/tools/check_locales.py            # report; exit code 1 if something is wrong
    python engine/tools/check_locales.py --missing zh-CN     # the missing keys as JSON, to translate"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE, APP = ROOT / "engine" / "img2agent", ROOT / "app"
LITERAL = r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\""
CALLS = re.compile(rf"(?<![\w.$])(?:t\(\s*({LITERAL})|tn\((?:[^'\"()]|\([^()]*\))*,\s*(?:{LITERAL}),\s*({LITERAL}))")
LANGUAGES = ("zh-CN", "ja")


def engine_keys() -> set[str]:
    found = set()
    for path in ENGINE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("_", "n_"):
                arg = node.args[0 if node.func.id == "_" else 2]
                if isinstance(arg, ast.Constant):
                    found.add(arg.value)
                elif path.name != "i18n.py":
                    raise SystemExit(f"{path.name}:{node.lineno}: the text must be a literal string")
    return found


def app_keys() -> set[str]:
    found = set()
    for folder in ("src", "electron"):
        for path in (APP / folder).rglob("*.ts*"):
            for match in CALLS.finditer(path.read_text(encoding="utf-8")):
                literal = match[1] or match[2]
                found.add(ast.literal_eval(literal))
    return found


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parts = (("app", app_keys(), APP / "src" / "i18n"), ("engine", engine_keys(), ENGINE / "locales"))
    wrong = 0
    for name, keys, folder in parts:
        for language in LANGUAGES:
            texts = json.loads((folder / f"{language}.json").read_text(encoding="utf-8"))
            missing = sorted(keys - set(texts))
            if sys.argv[1:] == ["--missing", language]:
                print(json.dumps({name: missing}, ensure_ascii=False, indent=1))
                continue
            unused = sorted(set(texts) - keys)
            fields = [k for k, v in texts.items() if set(re.findall(r"\{\w+\}", k)) != set(re.findall(r"\{\w+\}", v))]
            print(f"{name} {language}: {len(texts)}/{len(keys)} texts, {len(missing)} missing, {len(unused)} unused, {len(fields)} with wrong placeholders")
            for title, rows in (("unused", unused), ("placeholders", fields)):
                for row in rows:
                    print(f"  {title}: {row}")
            wrong += len(missing) + len(unused) + len(fields)
    return 1 if wrong and "--missing" not in sys.argv else 0


if __name__ == "__main__":
    sys.exit(main())
