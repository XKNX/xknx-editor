"""Damaged project files for the tests that open them."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path


def garbage(path: Path) -> None:
    """The file is no database at all, so opening fails at once."""
    path.write_bytes(b"This is not a project. " * 100)


def damaged_page(path: Path) -> None:
    """The group addresses cannot be read, which is found only after the file was opened."""
    with closing(sqlite3.connect(path)) as db:
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        root = db.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'group_addresses'"
        ).fetchone()[0]
    with path.open("r+b") as file:
        file.seek((root - 1) * page_size)
        file.write(bytes(page_size))


def damaged_text(path: Path) -> None:
    """A text the project cannot use, in a file that SQLite finds intact. It is found only after
    the file was opened."""
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE installations SET extra_attributes = '{'")
        db.commit()


def undecodable_schema(path: Path) -> None:
    """A byte in the name of a table is no UTF-8, so SQLite's own message cannot be read."""
    data = path.read_bytes()
    name = b"ON function_group_addresses ("
    assert name in data
    path.write_bytes(data.replace(name, b"ON func\x96ion_group_addresses (", 1))
