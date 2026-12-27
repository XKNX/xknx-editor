"""The drive with the open project's file is gone, without touching a drive: SQLite reports for
every statement what it does then."""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import event

from xknxeditor.app.plugins.project.service import ProjectService

# macOS, Windows and Linux do not all report the same.
CODES = (sqlite3.SQLITE_IOERR_READ, sqlite3.SQLITE_CANTOPEN)


@contextmanager
def drive_gone(
    project: ProjectService, code: int = sqlite3.SQLITE_IOERR_READ
) -> Generator[None]:
    """Only for the project that is open now: one opened meanwhile can be read."""

    def fail(*_args: object) -> None:
        error = sqlite3.OperationalError("disk I/O error")
        error.sqlite_errorcode = code
        raise error

    assert project._pid is not None  # pyright: ignore[reportPrivateUsage]
    engine = project._svc._state(project._pid).engine  # pyright: ignore[reportPrivateUsage]
    names = ("do_execute", "do_execute_no_params", "do_executemany")
    for name in names:
        event.listen(engine, name, fail)
    try:
        yield
    finally:
        for name in names:
            event.remove(engine, name, fail)
