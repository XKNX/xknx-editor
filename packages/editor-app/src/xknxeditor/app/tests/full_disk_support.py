"""A disk that becomes full while a file is written."""

from __future__ import annotations

import errno
from pathlib import Path
from typing import Any

import pytest


def fill_disk(monkeypatch: pytest.MonkeyPatch, part: str = "") -> list[Path]:
    """From now on each file written whose content has ``part`` in it ends after half of it, with
    the error of a full disk. Returns the files this happened to."""
    write_bytes, write_text = Path.write_bytes, Path.write_text
    failed: list[Path] = []

    def full(path: Path) -> OSError:
        failed.append(path)
        return OSError(errno.ENOSPC, "disk full", str(path))

    def half_bytes(path: Path, data: bytes) -> int:
        if part.encode() not in data:
            return write_bytes(path, data)
        write_bytes(path, data[: len(data) // 2])
        raise full(path)

    def half_text(path: Path, data: str, *args: Any, **kwargs: Any) -> int:
        if part not in data:
            return write_text(path, data, *args, **kwargs)
        write_text(path, data[: len(data) // 2], *args, **kwargs)
        raise full(path)

    monkeypatch.setattr(Path, "write_bytes", half_bytes)
    monkeypatch.setattr(Path, "write_text", half_text)
    return failed
