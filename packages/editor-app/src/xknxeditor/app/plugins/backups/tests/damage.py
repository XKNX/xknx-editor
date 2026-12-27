"""Damages a made-up project file, for the tests of restoring a backup over it."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path


def damage(path: Path, table: str) -> bytes:
    """Fill the first page of ``table`` in the project file ``path`` with zeros, also while the
    project is open. Returns the content of the file."""
    with closing(sqlite3.connect(path)) as db:
        (size,) = db.execute("PRAGMA page_size").fetchone()
        (page,) = db.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)
        ).fetchone()
    data = bytearray(path.read_bytes())
    data[(page - 1) * size : page * size] = bytes(size)
    # The change counter: an open connection drops the pages it has read.
    data[24:28] = (int.from_bytes(data[24:28]) + 1).to_bytes(4)
    with path.open("r+b") as file:
        file.write(data)
    return bytes(data)
