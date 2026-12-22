"""A change that cannot be written to the open project's file raises a :class:`ProjectWriteError`
that says why; the project stays open and as it was."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from xknxeditor.proj import ProjectService, ProjectWriteError, WriteProblem

_not_on_windows = pytest.mark.skipif(
    os.name == "nt", reason="Windows does not rename or delete an open project file"
)
_needs_permissions = pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    folder = tmp_path / "folder"
    folder.mkdir()
    return folder / "house.xknx"


def _create(path: Path) -> tuple[ProjectService, str]:
    svc = ProjectService()
    pid = svc.create(path, name="House")
    svc.create_group_address(pid, 0, 1, "first")
    return svc, pid


def _names(svc: ProjectService, pid: str) -> list[str | None]:
    return [ga.name for ga in svc.group_addresses(pid)]


def _limit_size(svc: ProjectService, pid: str) -> sqlite3.Connection:
    """Let the project file grow no further, as on a full disk."""
    connection = svc._state(pid).session.connection().connection.driver_connection  # pyright: ignore[reportPrivateUsage]
    assert isinstance(connection, sqlite3.Connection)
    connection.execute("PRAGMA max_page_count = 1")  # SQLite takes the present size
    return connection


def _refused(svc: ProjectService, pid: str) -> ProjectWriteError:
    """The error of an edit; the project is as it was before it."""
    before, steps = _names(svc, pid), len(svc.history(pid))
    with pytest.raises(ProjectWriteError) as caught:
        svc.create_group_address(pid, 0, 2, "x" * 100_000)
    assert _names(svc, pid) == before
    assert len(svc.history(pid)) == steps
    return caught.value


@_not_on_windows
@pytest.mark.parametrize(
    "move",
    [
        lambda path: path.rename(path.with_name("renamed.xknx")),
        lambda path: path.unlink(),
        lambda path: path.parent.rename(path.parent.with_name("moved")),
    ],
    ids=["renamed", "deleted", "folder moved"],
)
def test_moved_file(path: Path, move: Callable[[Path], object]) -> None:
    svc, pid = _create(path)
    move(path)
    error = _refused(svc, pid)
    assert error.problem is WriteProblem.MOVED
    assert str(path) in str(error)
    assert "SQL" not in str(error)
    with pytest.raises(ProjectWriteError):
        svc.undo(pid)
    assert _names(svc, pid) == ["first"]


@_not_on_windows
def test_edits_go_on_once_the_file_is_back(path: Path) -> None:
    svc, pid = _create(path)
    elsewhere = path.with_name("renamed.xknx")
    path.rename(elsewhere)
    _refused(svc, pid)
    elsewhere.rename(path)
    svc.create_group_address(pid, 0, 2, "second")
    assert _names(svc, pid) == ["first", "second"]


@_needs_permissions
def test_write_protected_folder(path: Path) -> None:
    svc, pid = _create(path)
    path.parent.chmod(0o555)
    try:
        assert _refused(svc, pid).problem is WriteProblem.READ_ONLY
    finally:
        path.parent.chmod(0o755)


@_needs_permissions
def test_write_protected_file(path: Path) -> None:
    svc, pid = _create(path)
    svc.close(pid)
    path.chmod(0o444)
    pid = svc.open(path)
    assert _refused(svc, pid).problem is WriteProblem.READ_ONLY


def test_full_disk(path: Path) -> None:
    svc, pid = _create(path)
    _limit_size(svc, pid)
    assert _refused(svc, pid).problem is WriteProblem.FULL


def test_file_in_use_by_another_program(path: Path) -> None:
    svc, pid = _create(path)
    connection = svc._state(pid).session.connection().connection.driver_connection  # pyright: ignore[reportPrivateUsage]
    assert isinstance(connection, sqlite3.Connection)
    connection.execute("PRAGMA busy_timeout = 0")
    other = sqlite3.connect(path)
    try:
        other.execute("BEGIN IMMEDIATE")
        assert _refused(svc, pid).problem is WriteProblem.IN_USE
    finally:
        other.close()


def test_the_text_is_the_callers(path: Path) -> None:
    svc, pid = _create(path)
    svc.write_error_text = lambda problem, file: f"{problem.name} {file.name}"
    _limit_size(svc, pid)
    assert str(_refused(svc, pid)) == "FULL house.xknx"


def test_other_database_errors_stay_as_they_are(path: Path) -> None:
    svc, pid = _create(path)
    with pytest.raises(OperationalError, match="no such table"):
        svc._state(pid).session.connection().exec_driver_sql("SELECT * FROM missing")  # pyright: ignore[reportPrivateUsage]


@_not_on_windows
def test_copy_of_a_project_whose_file_is_gone(path: Path, tmp_path: Path) -> None:
    svc, pid = _create(path)
    path.unlink()
    copy = tmp_path / "copy.xknx"
    svc.copy_to(pid, copy)
    assert not path.exists()
    copied = ProjectService()
    copied_pid = copied.open(copy)
    assert _names(copied, copied_pid) == ["first"]
    assert len(copied.history(copied_pid)) == len(svc.history(pid))


@_not_on_windows
def test_changes_outside_the_undo_history_fail_the_same_way(path: Path) -> None:
    svc, pid = _create(path)
    elsewhere = path.with_name("renamed.xknx")
    path.rename(elsewhere)
    with pytest.raises(ProjectWriteError):
        svc.set_backbone_security(pid, "Off")
    with pytest.raises(ProjectWriteError):
        svc.store_product_rows(pid, {"M-0001_H-1_HP-1": ([], b"")})
    elsewhere.rename(path)
    svc.create_group_address(pid, 0, 2, "second")
    # What failed is not written along with a later change.
    assert svc.backbone_security(pid) is None
    assert not svc.stored_products(pid)
