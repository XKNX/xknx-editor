"""Comparing with a password-protected project asks for its password."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from xknxproject.exceptions import UnexpectedFileContent

from xknxeditor.app.plugins.project.project_diff import (
    DiffJob,
    DiffOutcome,
    DiffResult,
    diff_projects,
)
from xknxeditor.app.plugins.project.project_file_diff import (
    compare_project_file,
    resolve_on_ui,
)
from xknxeditor.app.plugins.project.project_snapshot import read_project_snapshot
from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj


def _project(path: Path, password: str | None, *, secure: bool = False) -> Path:
    svc = ProjectService()
    pid = svc.create(path, "P-1234", name="Other")
    svc.create_group_address(pid, 0, 0x0801, "GA One")
    svc.close(pid)
    if secure:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "UPDATE group_addresses SET data_secure = 1, "
                "security_key = 'AAECAwQFBgcICQoLDA0ODw=='"
            )
    if password:
        pid = svc.open(path)
        svc.set_project_password(pid, password)
        svc.close(pid)
    return path


def _diff(
    path: Path,
    password: str | None,
    *,
    network: bool = False,
    job: DiffJob | None = None,
) -> DiffOutcome:
    # The open project is an empty one: everything of the other one is added.
    opened = path.with_name("open.xknx")
    if not opened.exists():
        svc = ProjectService()
        svc.close(svc.create(opened, "P-0001", name="Open"))

    def compare_projects(
        mine: ProjectService,
        mine_pid: str,
        svc: ProjectService,
        pid: str,
        name: str,
        **_options: Any,
    ) -> DiffResult:
        return diff_projects(
            read_project_snapshot(mine, mine_pid, "current"),
            read_project_snapshot(svc, pid, name),
        )

    def warning(*args: object, **kwargs: object) -> None:
        pass

    api: Any = SimpleNamespace(
        log=SimpleNamespace(warning=warning),
        main_thread=None,
        project=SimpleNamespace(
            working_path=opened,
            project_password=None,
            compare_projects=compare_projects,
            is_on_network_drive=lambda _path: network,
        ),
    )
    return compare_project_file(api, str(path), password, job)


def _protected_archive(tmp_path: Path, schema: str) -> Path:
    out = tmp_path / "other.knxproj"
    project = _project(tmp_path / "p.xknx", "geheim")
    export_knxproj(project, out, schema=schema, password="geheim")
    return out


@pytest.mark.parametrize("operation", ["compare", "export"])
def test_reading_a_project_leaves_its_file_unchanged(
    tmp_path: Path, operation: str
) -> None:
    """Comparing with a project or exporting it only reads its file: no table is added to it
    (the export input cache is created by its first write)."""
    path = _project(tmp_path / "other.xknx", None)
    with closing(sqlite3.connect(path)) as connection:
        tables = {
            name for (name,) in connection.execute("SELECT name FROM sqlite_master")
        }
    assert "device_export_inputs" not in tables
    before = path.read_bytes()
    if operation == "compare":
        assert _diff(path, None).result is not None
    else:
        export_knxproj(path, tmp_path / "export.knxproj")
    assert path.read_bytes() == before


def _as_saved_by_an_older_editor(path: Path) -> None:
    """Take the project file back to an earlier schema, which opening it brings up to date."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE group_addresses DROP COLUMN unfiltered")
        db.execute("PRAGMA user_version = 5")


@pytest.fixture(autouse=True)
def _nothing_stays_in_the_temporary_folder(  # pyright: ignore[reportUnusedFunction]
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """However a comparison ends, its copy of the other project is removed."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    yield
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize("network", [False, True])
@pytest.mark.parametrize("write_protected", [False, True])
@pytest.mark.parametrize("password", [None, "geheim"])
def test_comparing_leaves_a_file_of_an_older_editor_unchanged(
    tmp_path: Path, password: str | None, write_protected: bool, network: bool
) -> None:
    folder = tmp_path / "other"
    folder.mkdir()
    path = _project(folder / "other.xknx", password)
    expected = _diff(path, password).result
    _as_saved_by_an_older_editor(path)
    before = path.read_bytes()
    if write_protected:
        path.chmod(0o444)
    try:
        outcome = _diff(path, password, network=network)
        assert path.read_bytes() == before
    finally:
        path.chmod(0o644)
    assert expected is not None
    assert outcome.result == expected
    assert not outcome.error


def test_comparing_leaves_a_password_kept_in_the_clear_in_the_file(
    tmp_path: Path,
) -> None:
    """Early versions kept the project's password in the clear. Opening such a project protects
    it with that password, comparing with it must not."""
    path = _project(tmp_path / "other.xknx", None)
    expected = _diff(path, None).result
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("ALTER TABLE projects ADD COLUMN password VARCHAR")
        db.execute("UPDATE projects SET password = 'geheim'")
    before = path.read_bytes()
    outcome = _diff(path, None)
    assert path.read_bytes() == before
    assert expected is not None
    assert outcome.result == expected


def test_a_project_another_editor_changes_is_compared_as_last_saved(
    tmp_path: Path,
) -> None:
    path = _project(tmp_path / "other.xknx", None)
    with closing(sqlite3.connect(path)) as editor:
        editor.execute("UPDATE group_addresses SET name = 'Unfinished'")
        outcome = _diff(path, None)
        editor.rollback()
    assert outcome.result is not None
    assert [e.detail for e in outcome.result.group_addresses] == ["GA One"]


@pytest.mark.parametrize("network", [False, True])
def test_a_project_whose_editor_crashed_is_restored_only_in_the_copy(
    tmp_path: Path, network: bool
) -> None:
    source = _project(tmp_path / "source.xknx", None)
    path = tmp_path / "other.xknx"
    journal = tmp_path / "other.xknx-journal"
    with closing(sqlite3.connect(source)) as editor:
        # So little memory that the unfinished change is written to the file already.
        editor.execute("PRAGMA cache_size = 1")
        editor.execute("UPDATE group_addresses SET name = 'Unfinished'")
        editor.execute("CREATE TABLE filler (x)")
        editor.executemany("INSERT INTO filler VALUES (?)", [("x" * 4000,)] * 50)
        shutil.copyfile(source, path)
        shutil.copyfile(f"{source}-journal", journal)
        editor.rollback()
    before = path.read_bytes(), journal.read_bytes()
    assert b"Unfinished" in before[0]
    outcome = _diff(path, None, network=network)
    assert outcome.result is not None, outcome.error
    assert [e.detail for e in outcome.result.group_addresses] == ["GA One"]
    assert (path.read_bytes(), journal.read_bytes()) == before


def test_a_file_another_program_keeps_locked_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _project(tmp_path / "other.xknx", None)
    connect = sqlite3.connect

    def impatient(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        return connect(*args, **{"timeout": 0.05} | kwargs)

    with closing(connect(path)) as program:
        program.execute("BEGIN EXCLUSIVE")
        monkeypatch.setattr(sqlite3, "connect", impatient)
        outcome = _diff(path, None)
        program.rollback()
    assert outcome.result is None
    assert "locked" in outcome.error


@pytest.mark.parametrize("network", [False, True])
def test_a_canceled_comparison_stops_while_the_file_is_copied(
    tmp_path: Path, network: bool
) -> None:
    path = _project(tmp_path / "other.xknx", None)
    job = DiffJob()
    job.cancel()
    assert _diff(path, None, network=network, job=job).canceled


@pytest.mark.parametrize("network", [False, True])
@pytest.mark.parametrize("content", [None, b"", b"no project" * 1000])
def test_a_file_that_is_no_project_is_reported(
    tmp_path: Path, content: bytes | None, network: bool
) -> None:
    path = tmp_path / "other.xknx"
    if content is not None:
        path.write_bytes(content)
    outcome = _diff(path, None, network=network)
    assert outcome.result is None and not outcome.needs_password
    assert ("not a database" if content else str(path)) in outcome.error
    assert (path.read_bytes() if path.exists() else None) == content


@pytest.mark.parametrize("damage", ["cut off", "empty", "web page"])
@pytest.mark.parametrize("password", [None, "geheim"])
@pytest.mark.parametrize("protected", [False, True])
def test_a_damaged_archive_is_told_like_by_the_import(
    tmp_path: Path, protected: bool, password: str | None, damage: str
) -> None:
    """Its password is not asked for: none would open it."""
    if protected:
        path = _protected_archive(tmp_path, "23")
    else:
        path = tmp_path / "other.knxproj"
        export_knxproj(_project(tmp_path / "p.xknx", None), path)
    whole = path.read_bytes()
    path.write_bytes(
        {
            "cut off": whole[: len(whole) // 2],
            "empty": b"",
            "web page": b"<!DOCTYPE html><html><body>Sign in</body></html>",
        }[damage]
    )
    with pytest.raises(UnexpectedFileContent) as told:
        import_knxproj(path, tmp_path / "imported.xknx")
    outcome = _diff(path, password)
    assert outcome == DiffOutcome(None, str(told.value))
    assert "may be damaged" in outcome.error


# ETS 5 (schema 20) and ETS 6 (schema 23) encrypt a protected project differently.
@pytest.mark.parametrize("kind", ["xknx", "20", "23"])
def test_a_protected_project_needs_its_password(tmp_path: Path, kind: str) -> None:
    path = (
        _project(tmp_path / "other.xknx", "geheim")
        if kind == "xknx"
        else _protected_archive(tmp_path, kind)
    )
    first = _diff(path, None)
    assert (first.result, first.error, first.needs_password) == (None, "", True)
    wrong = _diff(path, "falsch")
    assert wrong.needs_password and wrong.error
    right = _diff(path, "geheim")
    assert right.result is not None and not right.needs_password
    assert [e.key for e in right.result.group_addresses] == ["1/0/1"]


@pytest.mark.parametrize("password", [None, "geheim"])
def test_an_unprotected_archive_with_secure_data_needs_no_password(
    tmp_path: Path, password: str | None
) -> None:
    out = tmp_path / "other.knxproj"
    export_knxproj(_project(tmp_path / "p.xknx", None, secure=True), out)
    outcome = _diff(out, password)
    assert outcome.result is not None and not outcome.needs_password


def test_the_worker_looks_applications_up_on_the_ui_thread() -> None:
    """The catalog serves another thread only while the UI thread does not use it, so the
    comparison's worker hands each lookup to the UI thread and waits for it."""
    import threading

    from xknxeditor.app.concurrency import MainThreadExecutor

    executor = MainThreadExecutor()
    threads: list[threading.Thread] = []

    def resolve_application(program: str | None, application: str | None) -> str:
        threads.append(threading.current_thread())
        return f"{program}/{application}"

    api: Any = SimpleNamespace(
        main_thread=executor,
        project=SimpleNamespace(resolve_application=resolve_application),
    )
    found: list[object] = []
    worker = threading.Thread(
        target=lambda: found.append(resolve_on_ui(api, "HP-1", "A-1"))
    )
    worker.start()
    while worker.is_alive():
        executor.drain()
        worker.join(timeout=0.01)
    assert found == ["HP-1/A-1"]
    assert threads == [threading.current_thread()]
