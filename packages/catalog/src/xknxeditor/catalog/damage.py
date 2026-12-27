"""A damaged catalog database: told apart from one that is only locked or not readable, and put
aside so a new one can take its place."""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

# What SQLite says of a file that is no database (any more), or whose pages make no sense.
_DAMAGED = {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}
# What it says when it cannot use the file now. Nothing is known then of what is in it.
_UNUSABLE = {
    sqlite3.SQLITE_AUTH,
    sqlite3.SQLITE_BUSY,
    sqlite3.SQLITE_CANTOPEN,
    sqlite3.SQLITE_FULL,
    sqlite3.SQLITE_IOERR,
    sqlite3.SQLITE_LOCKED,
    sqlite3.SQLITE_PERM,
    sqlite3.SQLITE_READONLY,
}
# How often a file another program has open right now is tried again (Windows), and the pause.
_ATTEMPTS = 25
_PAUSE = 0.02
REPLACEMENT_PREFIX = ".xknxcatalog-replacement-"


class CatalogUnusableError(OSError):
    """The catalog cannot be used now, but nothing tells that it is damaged: another program has
    locked it, or access to it is denied. ``detail`` is what the database or the system says."""

    def __init__(self, path: Path, detail: str) -> None:
        super().__init__(f"the product catalog {path} cannot be used now: {detail}")
        self.path = path
        self.detail = detail


@dataclass(frozen=True, slots=True)
class DamagedCatalog:
    """A damaged catalog that was replaced by a new one, and the file it is kept in."""

    path: Path
    kept: Path


_lock = threading.Lock()
_reports: list[DamagedCatalog] = []


def report_damaged(found: DamagedCatalog) -> None:
    with _lock:
        _reports.append(found)


def take_damaged() -> list[DamagedCatalog]:
    """The damaged catalogs put aside since the last call, whichever service noticed them."""
    if not _reports:
        return []
    with _lock:
        taken = list(_reports)
        _reports.clear()
        return taken


def _sqlite_error(error: BaseException) -> sqlite3.Error | None:
    """``error`` as SQLite raised it (SQLAlchemy keeps it as ``orig``)."""
    original = getattr(error, "orig", None) or error
    return original if isinstance(original, sqlite3.Error) else None


def _code(error: sqlite3.Error) -> int:
    """The primary result code; 0 for an error of Python's module, which has none."""
    return getattr(error, "sqlite_errorcode", 0) & 0xFF


def tells_damage(error: BaseException) -> bool:
    """Whether ``error`` tells that the database is damaged."""
    found = _sqlite_error(error)
    if found is None:
        return False
    # A text that is no text any more is found by Python only.
    return _code(found) in _DAMAGED or str(found).startswith(
        "Could not decode to UTF-8"
    )


def tells_replaced(error: BaseException) -> bool:
    """Whether ``error`` tells that the open file is no longer the catalog: another editor put it
    aside, or the new one is not filled with its tables yet."""
    found = _sqlite_error(error)
    if found is None:
        return False
    return getattr(
        found, "sqlite_errorcode", 0
    ) == sqlite3.SQLITE_READONLY_DBMOVED or str(found).startswith("no such table")


def unusable_detail(error: BaseException) -> str | None:
    """What ``error`` says when it tells that the catalog cannot be used now, else None."""
    if isinstance(error, OSError):
        return error.strerror or str(error)
    found = _sqlite_error(error)
    return str(found) if found is not None and _code(found) in _UNUSABLE else None


def is_damaged(path: Path) -> bool:
    """Whether the database at ``path`` is damaged (reads all of it). Raises ``sqlite3.Error``
    when it cannot be used now, so that nothing is known."""
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(path)) as db:
            return db.execute("PRAGMA integrity_check(1)").fetchone() != ("ok",)
    except sqlite3.DatabaseError as exc:
        if tells_damage(exc):
            return True
        raise


def _free_name(path: Path) -> Path:
    """A name beside ``path`` no other file has, taken by an empty file."""
    number = 1
    while True:
        kept = path.with_name(
            f"{path.name}.damaged" + (f"-{number}" if number > 1 else "")
        )
        try:
            os.close(os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            number += 1
            continue
        return kept


def publish(temporary: Path, path: Path) -> None:
    """Leave a catalog another editor has just created alone. If publishing
    fails (e.g. no hard links), mend still creates the schema at the real path."""
    with contextlib.suppress(OSError):
        if os.name == "nt":
            _move(temporary, path, replace=False)
        else:
            os.link(temporary, path)


def _move(source: Path, target: Path, *, replace: bool = True) -> None:
    for attempt in range(_ATTEMPTS):
        try:
            if replace:
                os.replace(source, target)
            else:
                os.rename(source, target)
            return
        except PermissionError:
            # Windows: another program has the file open right now.
            if os.name != "nt" or attempt == _ATTEMPTS - 1:
                raise
            time.sleep(_PAUSE)


def put_aside(path: Path) -> Path:
    """Rename the database ``path``, with its journal, to a free name beside it, which is
    returned. Raises ``OSError``, and leaves it, when that is not possible."""
    kept = _free_name(path)
    try:
        _move(path, kept)
    except OSError:
        with contextlib.suppress(OSError):
            kept.unlink()
        raise
    # Left behind, it would be taken for the journal of the new database.
    with contextlib.suppress(FileNotFoundError):
        _move(
            path.with_name(f"{path.name}-journal"),
            kept.with_name(f"{kept.name}-journal"),
        )
    return kept
