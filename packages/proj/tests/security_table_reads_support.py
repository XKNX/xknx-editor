from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session


@contextmanager
def _rows_read(session: Session, having: str = "") -> Iterator[list[int]]:
    """The number of rows each query inside (of those ``having`` this) gives."""
    asked: list[tuple[str, Any]] = []
    rows: list[int] = []

    def note(_connection: Any, _cursor: Any, statement: str, given: Any, *_: Any):
        if having in " ".join(statement.split()):
            asked.append((statement, given))

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield rows
    finally:
        event.remove(engine, "before_cursor_execute", note)
    connection = session.connection()
    rows += [len(connection.exec_driver_sql(*query).all()) for query in asked]
