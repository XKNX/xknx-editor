"""Writing a file as a whole: it gets its new content completely, or stays as it was."""

from __future__ import annotations

import os
import secrets
from pathlib import Path


def write_whole(path: str | Path, data: bytes) -> None:
    """Write ``data`` to ``path`` next to it first and move it there when complete, so a write that
    fails leaves no partial file and an existing one unchanged."""
    # Behind a link its target is written, as the link itself would be replaced.
    dest = Path(os.path.realpath(path))
    partial = dest.with_name(f".{dest.name}.{secrets.token_hex(8)}.part")
    try:
        partial.write_bytes(data)
        os.replace(partial, dest)
    finally:
        partial.unlink(missing_ok=True)
