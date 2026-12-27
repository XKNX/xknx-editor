"""Damages a made-up project file, for the tests of restoring a backup over it."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path


def damage(path: Path, table: str) -> bytes:
    """Fill the first page of ``table`` in the project file ``path`` with zeros, also while the
    project is open. Returns the content of the file."""
    data = bytearray(path.read_bytes())
    size, page = _first_page(path, table)
    data[(page - 1) * size : page * size] = bytes(size)
    return _write(path, data)


def empty_table(path: Path, table: str) -> bytes:
    """As :func:`damage`, but the first page is a valid one without rows: SQLite reads the table as
    empty, without an error."""
    data = bytearray(path.read_bytes())
    size, page = _first_page(path, table)
    # A leaf of a table with no cells, whose content starts at the end of the page.
    empty = b"\x0d" + bytes(4) + (size % 65536).to_bytes(2) + bytes(size - 7)
    data[(page - 1) * size : page * size] = empty
    return _write(path, data)


def halve_page(path: Path, table: str, text: str) -> bytes:
    """As :func:`damage`, but for the second half of the page with the row of ``table`` that
    contains ``text``, as after a block written only in part: SQLite reads the table without an
    error, but not all of its rows."""
    data = bytearray(path.read_bytes())
    size, page = _first_page(path, table)
    start = (page - 1) * size
    assert data[start] == 0x05, "the table fits on one page"
    cells = int.from_bytes(data[start + 3 : start + 5])
    places = [
        int.from_bytes(data[at : at + 2])
        for at in range(start + 12, start + 12 + 2 * cells, 2)
    ]
    leaves = [
        *(int.from_bytes(data[start + at : start + at + 4]) for at in places),
        int.from_bytes(data[start + 8 : start + 12]),
    ]
    halves = [(leaf * size - size // 2, leaf * size) for leaf in leaves]
    found = [h for h in halves if text.encode() in data[slice(*h)]]
    assert found, "the row is in the first half of its page: add more or fewer rows"
    (half,) = found
    data[slice(*half)] = bytes(size // 2)
    return _write(path, data)


def _first_page(path: Path, table: str) -> tuple[int, int]:
    """The size of a page, and the number of the first one of ``table``."""
    with closing(sqlite3.connect(path)) as db:
        (size,) = db.execute("PRAGMA page_size").fetchone()
        (page,) = db.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)
        ).fetchone()
    return size, page


def _write(path: Path, data: bytearray) -> bytes:
    # The change counter: an open connection drops the pages it has read.
    data[24:28] = (int.from_bytes(data[24:28]) + 1).to_bytes(4)
    with path.open("r+b") as file:
        file.write(data)
    return bytes(data)
