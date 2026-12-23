"""A project file that cannot be written any more: the user is told what to do, and Save As keeps
the project, also when its own file is gone."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project import service as service_mod
from editor_gui.plugins.project.service import ProjectService
from editor_gui.strings import set_locale
from xknxeditor.proj import ProjectWriteError, WriteProblem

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
    from editor_gui.plugins.project.service import (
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


@_not_on_windows
@pytest.mark.parametrize("export", ["xml", "csv"])
def test_save_as_under_its_name_after_a_failed_export(
    project: ProjectService, path: Path, tmp_path: Path, export: str
) -> None:
    path.unlink()
    with pytest.raises(FileNotFoundError):
        if export == "xml":
            project.export_ga_export(tmp_path / "ga.xml")
        else:
            project.export_ga_csv(
                tmp_path / "ga.csv", layout="3/1", separator=";", header=False
            )
    assert project.save_as(path) == path
    project.close()
    project.open(path)
    assert _addresses(project) == ["1/1/1"]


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
    monkeypatch.setattr(service_mod, "config_dir", lambda: tmp_path / "data")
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
