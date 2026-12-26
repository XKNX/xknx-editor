"""A change that cannot be written to the open project's file raises a :class:`ProjectWriteError`
that says why; the project stays open and as it was."""

from __future__ import annotations

import contextlib
import os
import sqlite3
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError

from xknxeditor.proj import (
    ProjectService,
    ProjectStorageError,
    ProjectUnreachableError,
    ProjectWriteError,
    WriteProblem,
    export_knxproj,
    write_ga_export,
)
from xknxeditor.proj.core.compact import STEP_VACUUM
from xknxeditor.proj.core.ga_export import read_group_address_file, write_ga_csv
from xknxeditor.proj.core.product_data import zip_members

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


def _connection(svc: ProjectService, pid: str) -> sqlite3.Connection:
    connection = svc._state(pid).session.connection().connection.driver_connection  # pyright: ignore[reportPrivateUsage]
    assert isinstance(connection, sqlite3.Connection)
    return connection


def _limit_size(svc: ProjectService, pid: str) -> None:
    """Let the project file grow no further, as on a full disk."""
    # SQLite takes the present size.
    _connection(svc, pid).execute("PRAGMA max_page_count = 1")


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
    _connection(svc, pid).execute("PRAGMA busy_timeout = 0")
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
def test_group_address_exports_of_a_project_whose_file_is_gone(
    path: Path, tmp_path: Path
) -> None:
    svc, pid = _create(path)
    path.unlink()
    xml, csv = tmp_path / "ga.xml", tmp_path / "ga.csv"
    assert write_ga_export(svc.connection(pid), xml) == 1
    assert write_ga_csv(svc.connection(pid), csv).addresses == 1
    for file in (xml, csv):
        assert [ga.name for ga in read_group_address_file(file).addresses] == ["first"]
    assert not path.exists()
    # The connection stays the project's.
    assert _names(svc, pid) == ["first"]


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


@pytest.fixture
def locked(path: Path) -> Iterator[tuple[ProjectService, str]]:
    """A project whose file another program has locked, also for reading."""
    svc, pid = _create(path)
    _connection(svc, pid).execute("PRAGMA busy_timeout = 50")
    other = sqlite3.connect(path)
    other.execute("BEGIN EXCLUSIVE")
    yield svc, pid
    other.close()


def test_a_change_that_cannot_even_read_the_file(
    locked: tuple[ProjectService, str],
) -> None:
    svc, pid = locked
    with pytest.raises(ProjectWriteError) as caught:
        svc.create_group_address(pid, 0, 2, "second")
    assert caught.value.problem is WriteProblem.IN_USE


def test_a_copy_does_not_wait_for_a_locked_file_forever(
    locked: tuple[ProjectService, str], tmp_path: Path
) -> None:
    svc, pid = locked
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        svc.copy_to(pid, tmp_path / "copy.xknx")


def test_a_copy_while_another_program_reads(path: Path, tmp_path: Path) -> None:
    svc, pid = _create(path)
    other = sqlite3.connect(path)
    try:
        other.execute("BEGIN")
        other.execute("SELECT * FROM projects").fetchone()
        svc.copy_to(pid, tmp_path / "copy.xknx")
    finally:
        other.close()
    # The copy left no lock behind.
    svc.create_group_address(pid, 0, 2, "second")
    assert _names(svc, pid) == ["first", "second"]


@_not_on_windows
def test_whether_the_open_file_is_in_its_place(path: Path) -> None:
    svc, pid = _create(path)
    assert svc.file_in_place(pid)
    elsewhere = path.with_name("renamed.xknx")
    path.rename(elsewhere)
    assert not svc.file_in_place(pid)
    path.write_bytes(b"another file")
    assert not svc.file_in_place(pid)
    elsewhere.replace(path)
    assert svc.file_in_place(pid)
    svc.compact(pid)
    assert svc.file_in_place(pid)


@_not_on_windows
def test_exports_of_a_missing_file_put_none_in_its_place(
    path: Path, tmp_path: Path
) -> None:
    _create(path)
    path.unlink()
    with pytest.raises(FileNotFoundError, match=r"house\.xknx"):
        write_ga_export(path, tmp_path / "ga.xml")
    with pytest.raises(FileNotFoundError, match=r"house\.xknx"):
        write_ga_csv(path, tmp_path / "ga.csv")
    with pytest.raises(FileNotFoundError, match=r"house\.xknx"):
        export_knxproj(path, tmp_path / "house.knxproj")
    assert not path.exists()


@pytest.mark.parametrize("empty", [False, True], ids=["missing", "empty"])
def test_a_failed_open_names_the_file_the_user_knows(
    path: Path, tmp_path: Path, empty: bool
) -> None:
    if empty:
        path.touch()
    known = tmp_path / "known.xknx"
    with pytest.raises(FileNotFoundError) as caught:
        ProjectService().open(path)
    assert str(caught.value).startswith(f"{path} is missing")
    with pytest.raises(FileNotFoundError) as caught:
        ProjectService().open(path, copy_of=known)
    assert str(caught.value).startswith(f"{known} is missing")


def test_compact_keeps_its_result_when_the_file_cannot_shrink(path: Path) -> None:
    svc, pid = _create(path)
    data = zip_members({"M-0001/M-0001_A-1.xml": b"<KNX/>"})
    svc.store_product_rows(pid, {"M-0001_H-1_HP-1": ([], data)})
    _connection(svc, pid).execute("PRAGMA busy_timeout = 50")
    other = sqlite3.connect(path)

    def read_at_vacuum(step: str, done: int, _total: int) -> None:
        if (step, done) == (STEP_VACUUM, 0):
            other.execute("BEGIN")
            other.execute("SELECT * FROM projects").fetchone()

    try:
        result = svc.compact(pid, read_at_vacuum)
    finally:
        other.close()
    # The unused data is removed, only the file is as large as before.
    assert result.applied
    assert not svc.stored_products(pid)


@_needs_permissions
def test_a_protected_file_of_an_older_version_names_the_cause(path: Path) -> None:
    svc, pid = _create(path)
    svc.close(pid)
    with contextlib.closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA user_version = 4")
    path.chmod(0o444)
    with pytest.raises(ProjectStorageError, match="write-protected"):
        svc.open(path)


@contextmanager
def _failing(
    svc: ProjectService, pid: str, code: int, only: str = ""
) -> Generator[None]:
    """SQLite reports ``code`` for each statement that begins with ``only``."""

    def fail(_cursor: object, statement: str, *_args: object) -> None:
        if statement.startswith(only):
            error = sqlite3.OperationalError("disk I/O error")
            error.sqlite_errorcode = code
            raise error

    engine = svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]
    names = ("do_execute", "do_execute_no_params")
    for name in names:
        event.listen(engine, name, fail)
    try:
        yield
    finally:
        for name in names:
            event.remove(engine, name, fail)


_no_file = pytest.mark.parametrize(
    "code",
    [sqlite3.SQLITE_IOERR, sqlite3.SQLITE_IOERR_READ, sqlite3.SQLITE_CANTOPEN],
)


@_no_file
def test_a_file_that_cannot_be_reached(path: Path, code: int) -> None:
    svc, pid = _create(path)
    calls: list[Callable[[], object]] = [
        lambda: svc.create_group_address(pid, 0, 2, "second"),
        lambda: svc.undo(pid),
        lambda: svc.group_addresses(pid),
        lambda: svc.set_backbone_security(pid, "Off"),
    ]
    with _failing(svc, pid, code):
        for call in calls:
            with pytest.raises(ProjectUnreachableError) as caught:
                call()
            assert caught.value.problem is WriteProblem.UNREACHABLE
            text = str(caught.value)
            assert str(path) in text and "open the project again" in text
            assert "saved" not in text and "SQL" not in text
    assert _names(svc, pid) == ["first"]


@_no_file
def test_a_failed_write_to_a_file_that_is_there_is_told_as_before(
    path: Path, code: int
) -> None:
    svc, pid = _create(path)
    with _failing(svc, pid, code, "INSERT"):
        error = _refused(svc, pid)
    assert error.problem is WriteProblem.FAILED
    assert not isinstance(error, ProjectUnreachableError)


@_not_on_windows
def test_a_write_can_be_the_first_to_miss_the_file(path: Path) -> None:
    svc, pid = _create(path)
    with _failing(svc, pid, sqlite3.SQLITE_IOERR_WRITE, "INSERT"):
        path.unlink()
        with pytest.raises(ProjectWriteError) as caught:
            svc._state(pid).session.connection().exec_driver_sql(  # pyright: ignore[reportPrivateUsage]
                "INSERT INTO projects DEFAULT VALUES"
            )
    assert caught.value.problem is WriteProblem.UNREACHABLE


def test_a_file_that_cannot_be_opened_for_another_connection(path: Path) -> None:
    svc, pid = _create(path)
    engine = svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]

    def fail(*_args: object) -> None:
        error = sqlite3.OperationalError("unable to open database file")
        error.sqlite_errorcode = sqlite3.SQLITE_CANTOPEN
        raise error

    event.listen(engine, "do_connect", fail)
    engine.dispose()
    try:
        with pytest.raises(ProjectUnreachableError), engine.connect():
            pass
    finally:
        event.remove(engine, "do_connect", fail)


@pytest.mark.parametrize("code", [sqlite3.SQLITE_ERROR, sqlite3.SQLITE_FULL])
def test_other_errors_of_reading_stay_as_they_are(path: Path, code: int) -> None:
    svc, pid = _create(path)
    with _failing(svc, pid, code, "SELECT"), pytest.raises(OperationalError):
        svc.group_addresses(pid)
