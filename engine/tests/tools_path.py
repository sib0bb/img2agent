"""Gives the tests access to the list of routes in tools/generate_docs.py."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from generate_docs import routes  # noqa: E402

__all__ = ["routes"]
