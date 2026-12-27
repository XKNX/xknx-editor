"""Every way to use a project file works with the characters an address of a database would read
in another way, in the name of the file and of its folder, and touches only that file."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.plugins.backups.service import BackupService
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj

_NAMES = [
    "Haus%201",
    "Haus%fe",
    "EG #1",
    "Licht & Co",
    # Windows allows no question mark in a name.
    *([] if sys.platform == "win32" else ["Haus?mode=ro"]),
]


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    data = tmp_path / "data"
    data.mkdir()
    project = ProjectService(CatalogService(data / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    yield project
    project.close()


@pytest.fixture(params=_NAMES)
def path(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    folder = tmp_path / "projects" / request.param
    folder.mkdir(parents=True)
    return folder / f"{request.param}.xknx"


def _addresses(project: ProjectService) -> list[str]:
    return [g.address for g in project.group_addresses]


def _files(path: Path) -> list[str]:
    """The files in the folder of ``path``, which is the only folder there."""
    assert [p.name for p in path.parent.parent.iterdir()] == [path.parent.name]
    return sorted(p.name for p in path.parent.iterdir())


def test_create_edit_open_and_save_as(project: ProjectService, path: Path) -> None:
    project.new(path)
    # Taken for a network drive, the project would be worked on in a local copy.
    assert not project.location_needs_local_copy(path)
    assert not project.mirroring_active
    project.create_group_address(address="1/2/3", name="Licht")
    project.close()
    project.open(path)
    assert _addresses(project) == ["1/2/3"]

    copy = path.with_name(f"2 {path.name}")
    assert project.save_as(copy) == copy
    project.create_group_address(address="1/2/4", name="Licht 2")
    project.open(path)
    assert _addresses(project) == ["1/2/3"]
    project.open(copy)
    assert _addresses(project) == ["1/2/3", "1/2/4"]
    assert _files(path) == sorted([path.name, copy.name])


def test_export_and_import(project: ProjectService, path: Path) -> None:
    project.new(path)
    project.create_group_address(address="1/2/3", name="Licht")
    addresses = path.with_suffix(".xml")
    project.export_ga_export(addresses)
    archive = path.with_suffix(".knxproj")
    working = project.working_path
    assert working is not None
    export_knxproj(working, archive, schema="20")

    for source in (addresses, archive):
        project.import_ga_export(source, path) if source is addresses else (
            project.import_knxproj(source, path)
        )
        assert project.path == path
        assert _addresses(project) == ["1/2/3"]
    assert _files(path) == sorted([path.name, addresses.name, archive.name])


def test_backup_and_restore(
    project: ProjectService, path: Path, tmp_path: Path
) -> None:
    # The backups lie in a folder with the characters too.
    root = tmp_path / "backups" / path.parent.name
    log = Logger(LogService(), "backups")
    backups = BackupService(project, project.io_lock, log)
    backups.set_settings(BackupSettings(folder=str(root)))
    project.new(path)
    project.create_group_address(address="1/2/3", name="Licht")
    backup = backups.create().future.result(timeout=30)
    assert backup is not None
    assert backups.check(backup) is None
    project.create_group_address(address="1/2/4", name="Licht 2")

    backups.restore(backup)
    backups.wait_idle(30)

    assert _addresses(project) == ["1/2/3"]
    assert _files(path) == [path.name]
    copy = path.with_name(f"2 {path.name}")
    backups.export(backup, copy)
    project.open(copy)
    assert _addresses(project) == ["1/2/3"]


def test_two_projects_that_differ_in_the_escape_only(
    project: ProjectService, tmp_path: Path
) -> None:
    paths = {
        "1/1/1": tmp_path / "Haus 1.xknx",
        "2/2/2": tmp_path / "Haus%201.xknx",
    }
    for address, path in paths.items():
        project.new(path)
        project.create_group_address(address=address, name="Licht")
    for address, path in paths.items():
        project.open(path)
        assert _addresses(project) == [address]
        project.create_group_address(address="3/3/3", name="Licht")
        project.close()
        other = next(p for p in paths.values() if p != path)
        project.open(other)
        assert ("3/3/3" in _addresses(project)) == (other == paths["1/1/1"])
