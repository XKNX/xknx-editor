"""A project file that cannot be written any more: the user is told what to do, and Save As keeps
the project, also when its own file is gone."""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy.exc import DatabaseError

from editor_gui.plugins.project.tests._tree_user import build_project
from editor_gui.strings import set_locale
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.app.plugins.project.tests._damage import damaged_page
from xknxeditor.app.plugins.project.tests._missing_drive import CODES, drive_gone
from xknxeditor.app.plugins.project.tests._replaced_file import HOW, take_file
from xknxeditor.proj import (
    ProjectStorageError,
    ProjectUnreachableError,
    ProjectWriteError,
    WriteProblem,
)
from xknxeditor.proj.core.ga_export import read_group_address_file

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


@pytest.fixture
def project(tmp_path: Path, path: Path) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(path)
    project.create_group_address(address="1/1/1", name="first")
    return project


def _addresses(project: ProjectService) -> list[str]:
    return [ga.address for ga in project.group_addresses]


@_not_on_windows
def test_message_names_the_file_and_what_helps(
    project: ProjectService, path: Path
) -> None:
    path.rename(path.with_name("renamed.xknx"))
    with pytest.raises(ProjectWriteError) as caught:
        project.create_group_address(address="1/1/2", name="second")
    text = str(caught.value)
    assert str(path) in text
    assert '"File > Save As…"' in text
    assert "sqlite" not in text.lower()
    assert _addresses(project) == ["1/1/1"]


@_not_on_windows
def test_message_is_in_the_ui_language(project: ProjectService, path: Path) -> None:
    path.unlink()
    set_locale("de")
    try:
        with pytest.raises(ProjectWriteError, match="Die Änderung wurde nicht"):
            project.create_group_address(address="1/1/2", name="second")
    finally:
        set_locale("en")


@pytest.mark.parametrize("problem", list(WriteProblem))
def test_every_problem_has_a_message(
    project: ProjectService, path: Path, problem: WriteProblem
) -> None:
    text = project._svc.write_error_text(problem, path)  # pyright: ignore[reportPrivateUsage]
    assert str(path) in text
    assert "{" not in text
    assert "local copy" not in text


@_not_on_windows
@pytest.mark.parametrize("same_name", [False, True], ids=["new name", "same name"])
def test_save_as_without_the_project_file(
    project: ProjectService, path: Path, tmp_path: Path, same_name: bool
) -> None:
    moved = path.with_name("renamed.xknx")
    path.rename(moved)
    session = project.download_generation
    target = path if same_name else tmp_path / "saved.xknx"

    assert project.save_as(target) == target

    assert project.path == target
    assert project.download_generation == session
    project.create_group_address(address="1/1/2", name="second")
    project.close()
    project.open(target)
    assert _addresses(project) == ["1/1/1", "1/1/2"]
    project.open(moved)
    assert _addresses(project) == ["1/1/1"]


@_not_on_windows
def test_save_as_onto_the_renamed_file(project: ProjectService, path: Path) -> None:
    moved = path.with_name("renamed.xknx")
    path.rename(moved)
    assert project.save_as(moved) == moved
    project.create_group_address(address="1/1/2", name="second")
    assert _addresses(project) == ["1/1/1", "1/1/2"]


@pytest.mark.parametrize("gone", [False, pytest.param(True, marks=_not_on_windows)])
def test_failed_save_as_keeps_the_project_open(
    project: ProjectService,
    path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gone: bool,
) -> None:
    if gone:
        path.unlink()

    def full(_pid: str, dest: Path) -> None:
        dest.write_bytes(b"half")
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(project._svc, "copy_to", full)  # pyright: ignore[reportPrivateUsage]
    target = tmp_path / "saved" / "saved.xknx"
    target.parent.mkdir()
    target.write_bytes(b"another file")
    generation = project.generation

    with pytest.raises(sqlite3.OperationalError):
        project.save_as(target)

    assert project.is_open
    assert project.path == path
    assert project.generation == generation
    assert _addresses(project) == ["1/1/1"]
    # The file it was to replace is as it was, with nothing left beside it.
    assert target.read_bytes() == b"another file"
    assert list(target.parent.iterdir()) == [target]


@_needs_permissions
def test_write_protected_file_is_told_on_opening(
    project: ProjectService, path: Path, tmp_path: Path
) -> None:
    assert project.read_only_notice is None
    project.close()
    path.chmod(0o444)
    project.open(path)
    notice = project.read_only_notice
    assert notice is not None and f"{path} is write-protected" in notice
    with pytest.raises(ProjectWriteError) as caught:
        project.create_group_address(address="1/1/2", name="second")
    assert caught.value.problem is WriteProblem.READ_ONLY
    # The copy can be edited.
    project.save_as(tmp_path / "copy.xknx")
    assert project.read_only_notice is None
    project.create_group_address(address="1/1/2", name="second")
    project.close()
    assert project.read_only_notice is None


@_not_on_windows
def test_product_data_that_cannot_be_stored_does_not_keep_the_project_open(
    project: ProjectService, path: Path
) -> None:
    from xknxeditor.app.plugins.project.service import (
        _ProductJob,  # pyright: ignore[reportPrivateUsage]
    )

    log = LogService()
    project.set_logger(Logger(log, "project"))
    job = _ProductJob(
        generation=project._load_generation,  # pyright: ignore[reportPrivateUsage]
        missing={"M-0001_H-1_HP-1": []},
        needed={},
    )
    rows = {"M-0001_H-1_HP-1": (list[str](), b"")}
    project._product_results.append((job, rows))  # pyright: ignore[reportPrivateUsage]
    path.unlink()
    project.close()
    assert not project.is_open
    assert [r.event for r in log.get_records() if r.level == "warning"] == [
        "could not add product data to the project"
    ]


def _exported(project: ProjectService, dest: Path) -> list[str]:
    """The names in the group address export ``dest``, XML or CSV, of the project."""
    if dest.suffix == ".xml":
        assert project.export_ga_export(dest) == 1
    else:
        written = project.export_ga_csv(dest, layout="3/1", separator=";", header=False)
        assert written.addresses == 1
    return [ga.name for ga in read_group_address_file(dest).addresses]


@_not_on_windows
@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("name", ["ga.xml", "ga.csv"])
def test_group_address_export_without_the_project_file(
    project: ProjectService, path: Path, tmp_path: Path, name: str, how: str
) -> None:
    take_file(path, how)
    assert _exported(project, tmp_path / name) == ["first"]
    assert path.exists() is (how == "replaced")
    # The project stays as it was.
    assert project.save_as(path) == path
    assert project.undo()
    assert project.redo()
    assert _addresses(project) == ["1/1/1"]


@pytest.mark.parametrize("name", ["ga.xml", "ga.csv"])
def test_group_address_export_of_a_locked_file(
    project: ProjectService, path: Path, tmp_path: Path, name: str
) -> None:
    connection = project._svc.connection(project.pid or "")  # pyright: ignore[reportPrivateUsage]
    connection.exec_driver_sql("PRAGMA busy_timeout = 50")
    other = sqlite3.connect(path)
    try:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(ProjectWriteError) as caught:
            _exported(project, tmp_path / name)
        assert caught.value.problem is WriteProblem.IN_USE
        assert not (tmp_path / name).exists()
    finally:
        other.close()
    assert _exported(project, tmp_path / name) == ["first"]


@_not_on_windows
def test_save_as_over_a_file_that_took_its_place(
    project: ProjectService, path: Path
) -> None:
    assert project.file_in_place
    path.unlink()
    path.write_bytes(b"another file")
    assert not project.file_in_place
    assert project.save_as(path) == path
    assert project.file_in_place
    project.close()
    project.open(path)
    assert _addresses(project) == ["1/1/1"]


@_needs_permissions
def test_save_as_into_a_write_protected_folder(
    project: ProjectService,
    path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path / "data")
    folder = tmp_path / "protected"
    folder.mkdir()
    folder.chmod(0o555)
    try:
        with pytest.raises(PermissionError):
            project.save_as(folder / "house.xknx")
    finally:
        folder.chmod(0o755)
    assert project.path == path
    assert not list((tmp_path / "data" / "mirrors").iterdir())
    project.create_group_address(address="1/1/2", name="second")


@pytest.fixture
def locked(
    project: ProjectService,
    path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """The closed project, in a folder that cannot be written."""
    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path / "data")
    project.close()
    path.parent.chmod(0o555)
    yield path
    path.parent.chmod(0o755)


@_needs_permissions
def test_a_folder_that_cannot_be_written_is_told_on_opening(
    project: ProjectService, locked: Path
) -> None:
    def close() -> str | None:
        project.take_notices()
        project.close()
        return project.last_write_back

    project.open(locked)
    ((level, text),) = project.notices
    assert level == "warning"
    assert str(locked.parent) in text
    assert '"File > Save As…"' in text

    assert close() == "unchanged"
    assert project.notices == []

    project.open(locked)
    project.create_group_address(address="1/1/2", name="second")
    assert close() == "failed"
    assert [level for level, _ in project.notices] == ["error"]

    project.open(locked)
    assert _addresses(project) == ["1/1/1", "1/1/2"]
    locked.parent.chmod(0o755)
    assert close() == "written"
    assert project.notices == []
    project.open(locked)
    assert not project.mirroring_active
    assert _addresses(project) == ["1/1/1", "1/1/2"]


@_needs_permissions
def test_save_as_from_a_folder_that_cannot_be_written(
    project: ProjectService, locked: Path, tmp_path: Path
) -> None:
    project.open(locked)
    project.create_group_address(address="1/1/2", name="second")
    project.take_notices()
    target = tmp_path / "saved.xknx"

    assert project.save_as(target) == target

    # The old project is not written back, which would fail.
    assert project.take_notices() == []
    assert project.path == target
    assert not project.mirroring_active
    assert _addresses(project) == ["1/1/1", "1/1/2"]


@_needs_permissions
def test_a_new_project_in_a_folder_that_cannot_be_written(
    project: ProjectService, locked: Path, tmp_path: Path
) -> None:
    project.new(locked.with_name("new.xknx"))
    ((level, text),) = project.take_notices()
    assert level == "warning"
    assert str(locked.parent) in text

    project.save_as(tmp_path / "saved.xknx")
    assert project.take_notices() == []


@pytest.fixture
def no_sqlite(
    project: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Folders take plain files, but SQLite cannot use them, as on some network drives."""

    def refuse(home: Path) -> None:
        raise ProjectStorageError(str(home))

    project.close()
    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path / "data")
    monkeypatch.setattr(project_file, "ensure_sqlite_writable", refuse)


@pytest.mark.usefixtures("no_sqlite")
def test_a_folder_only_sqlite_cannot_use_is_written_back(
    project: ProjectService, path: Path
) -> None:
    assert project.location_needs_local_copy(path)
    assert project.unwritable_notice(path) is None
    assert list(path.parent.iterdir()) == [path]
    project.open(path)
    assert project.mirroring_active
    assert project.notices == []


@pytest.mark.usefixtures("no_sqlite")
def test_save_as_tells_that_the_drive_of_the_old_project_is_gone(
    project: ProjectService, path: Path, tmp_path: Path
) -> None:
    project.open(path)
    project.create_group_address(address="1/1/2", name="second")
    shutil.rmtree(path.parent)
    project.save_as(tmp_path / "saved.xknx")
    ((level, text),) = project.take_notices()
    assert level == "error"
    assert str(path) in text


@_needs_permissions
@pytest.mark.usefixtures("no_sqlite")
@pytest.mark.parametrize("told_before", [False, True])
def test_save_as_tells_that_the_old_folder_is_no_longer_writable(
    project: ProjectService, path: Path, tmp_path: Path, told_before: bool
) -> None:
    try:
        if told_before:
            # A notice on an earlier opening does not count for this one.
            path.parent.chmod(0o555)
            project.open(path)
            assert [level for level, _ in project.take_notices()] == ["warning"]
            path.parent.chmod(0o755)
        project.open(path)
        assert project.notices == []
        project.create_group_address(address="1/1/2", name="second")
        path.parent.chmod(0o555)

        project.save_as(tmp_path / "saved.xknx")

        ((level, text),) = project.take_notices()
        assert level == "error"
        assert str(path) in text
        assert _addresses(project) == ["1/1/1", "1/1/2"]
    finally:
        path.parent.chmod(0o755)


@_needs_permissions
def test_a_project_that_fails_to_open_does_not_tell_where_its_changes_stay(
    project: ProjectService, locked: Path
) -> None:
    locked.parent.chmod(0o755)
    damaged_page(locked)
    locked.parent.chmod(0o555)
    with pytest.raises(DatabaseError):
        project.open(locked)
    assert project.notices == []


@pytest.mark.parametrize("code", CODES)
def test_a_missing_drive_is_told_whatever_needs_the_file(
    tmp_path: Path, code: int
) -> None:
    build_project(tmp_path)
    path = tmp_path / "p.xknx"
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.open(path)
    device = project.devices[0]

    def select() -> None:
        project.selected_device = device
        project.get_device_info(device.node_id)

    actions: list[Callable[[], object]] = [
        lambda: project.create_group_address(address="5/1/1", name="new"),
        select,
        project.undo,
    ]
    with drive_gone(project, code):
        for action in actions:
            with pytest.raises(ProjectUnreachableError) as caught:
                action()
            assert str(caught.value) == (
                f"The project file {path} cannot be reached. Connect its drive again, then "
                "open the project again."
            )
        # As the message says; the dead file does not keep the project open.
        project.open(path)
        assert project.create_group_address(address="5/1/1", name="new")
    project.close()
