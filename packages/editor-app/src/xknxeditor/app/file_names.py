"""Names of the files the editor writes and opens."""

from __future__ import annotations

from pathlib import Path


def with_ending(path: str | Path, ending: str) -> Path:
    """``path`` with ``ending`` (".xknx") added unless it ends with it, in capitals too. A dot in
    the name is part of the name: "Haus 2.0" becomes "Haus 2.0.xknx"."""
    path = Path(path)
    if path.name.lower().endswith(ending.lower()):
        return path
    return path.with_name(f"{path.name}{ending}")


def file_name(name: str) -> str:
    """``name`` usable as a file name on every operating system."""
    cleaned = "".join("_" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in name)
    return cleaned.strip().rstrip(". ")
