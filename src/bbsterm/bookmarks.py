"""Bookmark storage for bbsterm (~/.config/bbs/bookmarks.json)."""

from __future__ import annotations

import json
import os
from pathlib import Path


def get_bookmarks_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "bbs" / "bookmarks.json"


def load_bookmarks(path: Path | None = None) -> dict:
    target = path or get_bookmarks_path()
    if not target.exists():
        return {"default": None, "bookmarks": {}}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"default": None, "bookmarks": {}}
        data.setdefault("default", None)
        data.setdefault("bookmarks", {})
        return data
    except Exception:
        return {"default": None, "bookmarks": {}}


def save_bookmarks(data: dict, path: Path | None = None) -> None:
    target = path or get_bookmarks_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
