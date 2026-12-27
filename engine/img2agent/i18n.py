"""User-facing text in the window's language. The English sentence is the key; translations are in locales/*.json.

Agents always get English. Text made outside a request (queue, startup) uses the window's last known language."""

from __future__ import annotations

import json
import os
from contextvars import ContextVar
from functools import cache
from pathlib import Path

LANGUAGES = ("en", "zh-CN", "ja")
_request: ContextVar[str | None] = ContextVar("language", default=None)
_default = "en"


def set_default(language: str | None) -> None:
    global _default
    if language in LANGUAGES:
        _default = language


def set_request(language: str | None) -> None:
    _request.set(language if language in LANGUAGES else None)


@cache
def catalog(language: str) -> dict[str, str]:
    if language == "en":
        return {}
    return json.loads((Path(__file__).parent / "locales" / f"{language}.json").read_text(encoding="utf-8"))


def _(text: str, /, **values: object) -> str:
    """_("Folder not found: {path}", path=path). Never pass an f-string: the text is the lookup key."""
    found = catalog(_request.get() or _default).get(text, text)
    return found.format(**values) if values else found


def n_(count: int, one: str, other: str, /, **values: object) -> str:
    """Plural: n_(count, "{n} image", "{n} images"). Only the plural form is translated."""
    if count == 1 and (_request.get() or _default) == "en":
        return one.format(n=count, **values)
    return _(other, n=count, **values)


set_default(os.environ.get("IMG2AGENT_LANGUAGE"))
