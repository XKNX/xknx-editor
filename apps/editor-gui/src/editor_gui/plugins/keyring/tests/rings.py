"""Keyrings made up for the tests, and a search for their secrets in a text."""

from __future__ import annotations

import base64
from pathlib import Path

from xknxeditor.datasecure.crypto import compute_signature


def sign_file(path: Path, password: str) -> None:
    """Sign the file at ``path`` as it is, after a test changed its text."""
    data = path.read_bytes()
    start = data.index(b'Signature="') + len(b'Signature="')
    end = data.index(b'"', start)
    signature = base64.b64encode(compute_signature(data, password))
    path.write_bytes(data[:start] + signature + data[end:])
