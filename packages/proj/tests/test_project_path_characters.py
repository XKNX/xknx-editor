"""A project's path is taken as it is: ``%20`` is no space, and ``?`` does not end it."""

from __future__ import annotations

import os
import sqlite3
import stat
import sys
from contextlib import closing
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService, ProjectStorageError, ensure_sqlite_writable
from xknxeditor.proj.db import make_engine, url_for

_NAMES = [
    "Haus%201",
    "Umbau 50%fertig",
    "EG #1",
    "Licht & Co",
    "a+b=c;d@e",
    # Windows allows no question mark in a name.
    *([] if sys.platform == "win32" else ["Haus?mode=ro", "a:b"]),
]


@pytest.mark.parametrize("name", _NAMES)
def test_a_project_lies_in_the_file_named(tmp_path: Path, name: str) -> None:
    folder = tmp_path / name
    folder.mkdir()
    path = folder / f"{name}.xknx"
    service = ProjectService()
    service.close(service.create(path, name="Haus"))
    service.close(service.open(path))
    assert [p.name for p in folder.iterdir()] == [path.name]
    assert [p.name for p in tmp_path.iterdir()] == [name]


@pytest.mark.parametrize("name", _NAMES)
def test_a_folder_that_can_be_written_is_found_so(tmp_path: Path, name: str) -> None:
    folder = tmp_path / name
    folder.mkdir()
    ensure_sqlite_writable(folder / "p.xknx")
    assert list(folder.iterdir()) == []
    assert [p.name for p in tmp_path.iterdir()] == [name]


def test_the_project_beside_it_is_another_one(tmp_path: Path) -> None:
    service = ProjectService()
    paths = [tmp_path / "Haus 1.xknx", tmp_path / "Haus%201.xknx"]
    for path in paths:
        service.close(service.create(path, name=path.stem))
    for path in paths:
        service.close(service.open(path))
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT name FROM projects").fetchall() == [(path.stem,)]


def test_a_message_names_the_file_as_it_is_called(tmp_path: Path) -> None:
    blocker = tmp_path / "Haus%201"
    blocker.write_bytes(b"")
    path = blocker / "p.xknx"
    with pytest.raises(ProjectStorageError) as error:
        make_engine(url_for(path))
    assert f"database {path}. " in str(error.value)


@pytest.mark.skipif(
    sys.platform != "win32" and os.geteuid() == 0, reason="root may write everything"
)
def test_the_message_about_a_write_protected_file_names_it(tmp_path: Path) -> None:
    path = tmp_path / "Haus%201.xknx"
    path.write_bytes(b"")
    path.chmod(stat.S_IREAD)
    try:
        with pytest.raises(ProjectStorageError) as error:
            make_engine(url_for(path))
    finally:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert f"The project file {path} is write-protected" in str(error.value)
