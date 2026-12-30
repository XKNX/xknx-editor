"""A project file is created with few commits: each one waits for the disk several times, which
takes seconds on an SD card or a NAS when every table is one."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine

from xknxeditor.proj import ensure_sqlite_writable
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Base


def _commits(path: Path) -> int:
    """How often the file was written: SQLite counts it in the header."""
    return int.from_bytes(path.read_bytes()[24:28], "big")


def _tables(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as db:
        return {
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }


def _older_file(path: Path) -> str:
    """Make ``path`` the project file of an editor that lacked a table; returns its name."""
    make_engine(url_for(path)).dispose()
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TABLE project_times")
    return "project_times"


@pytest.fixture
def statements() -> Iterator[list[str]]:
    """What SQLite runs, on every connection made meanwhile."""
    seen: list[str] = []

    def trace(connection: Any, _record: Any) -> None:
        connection.set_trace_callback(seen.append)

    event.listen(Engine, "connect", trace)
    yield seen
    event.remove(Engine, "connect", trace)


def test_new_file_gets_all_tables_in_one_commit(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    make_engine(url_for(path)).dispose()
    # The second one stores the version of the schema.
    assert _commits(path) == 2
    expected = {
        name
        for name, table in Base.metadata.tables.items()
        if not table.info.get("created_on_write")
    }
    assert _tables(path) == expected


def test_opening_a_current_file_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    make_engine(url_for(path)).dispose()
    before = path.read_bytes()
    # Not even a lock: the file can be opened while another program writes to it.
    with closing(sqlite3.connect(path)) as other:
        other.execute("BEGIN IMMEDIATE")
        make_engine(url_for(path)).dispose()
        other.rollback()
    assert path.read_bytes() == before


def test_missing_table_waits_for_another_program(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    missing = _older_file(path)
    locked = threading.Event()

    def write() -> None:
        with closing(sqlite3.connect(path)) as other:
            other.execute("BEGIN IMMEDIATE")
            other.execute("PRAGMA user_version = 1")
            locked.set()
            time.sleep(0.3)
            other.rollback()

    writer = threading.Thread(target=write)
    writer.start()
    try:
        assert locked.wait(60)
        make_engine(url_for(path)).dispose()
    finally:
        writer.join()
    assert missing in _tables(path)


def test_failed_creation_leaves_no_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "p.xknx"
    create_all = Base.metadata.create_all

    def fail(*args: Any, **kwargs: Any) -> None:
        create_all(*args, **kwargs)
        raise RuntimeError("the disk is gone")

    monkeypatch.setattr(Base.metadata, "create_all", fail)
    with pytest.raises(RuntimeError, match="the disk is gone"):
        make_engine(url_for(path))
    assert _tables(path) == set()


def test_write_probe_is_one_commit(tmp_path: Path, statements: list[str]) -> None:
    ensure_sqlite_writable(tmp_path / "p.xknx")
    kinds = [statement.split()[0] for statement in statements]
    assert [kind for kind in kinds if kind != "PRAGMA"] == [
        "BEGIN",
        "CREATE",
        "INSERT",
        "COMMIT",
    ]
    assert list(tmp_path.iterdir()) == []


def test_write_probe_really_stores(tmp_path: Path) -> None:
    """Some network folders take the data and fail to store it for good, which only a commit that
    waits for the disk notices. So the probe does not save that time."""
    synchronous: list[int] = []

    def look(conn: Connection) -> None:
        synchronous.append(conn.exec_driver_sql("PRAGMA synchronous").scalar_one())

    event.listen(Engine, "commit", look)
    try:
        ensure_sqlite_writable(tmp_path / "p.xknx")
    finally:
        event.remove(Engine, "commit", look)
    assert synchronous == [2]  # FULL
