"""New-project overwrite + Save as.

Regression: "New project" onto an existing .xknx (the save dialog lets you pick one to overwrite)
re-seeded into the old database and raised "UNIQUE constraint failed: installations.index". New now
starts from a fresh file. Save as snapshots the (auto-persisted) project to a chosen location.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


def _project(tmp_path: Path) -> ProjectService:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    return proj


def test_new_over_existing_file_starts_fresh(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    p = tmp_path / "p.xknx"
    proj.new(p)
    proj.create_group_address(address="1/2/3", name="old")
    proj.new(p)  # overwrite the same path — must not collide, must be empty
    assert [g.address for g in proj.group_addresses] == []


@pytest.mark.parametrize("step", ["create", "replace"])
def test_a_failed_new_project_keeps_the_file_and_the_open_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    proj = _project(tmp_path)
    old, current = tmp_path / "old.xknx", tmp_path / "current.xknx"
    proj.new(old)
    proj.create_group_address(address="1/2/3", name="keep")
    proj.new(current)

    def full(*_args: object, **_kwargs: object) -> None:
        raise OSError("No space left on device")

    with monkeypatch.context() as patch:
        if step == "create":
            patch.setattr("xknxeditor.proj.core.service.seed_new_project", full)
        else:
            patch.setattr(
                "xknxeditor.app.plugins.project.service_mixins.project_file.os.replace",
                full,
            )
        with pytest.raises(OSError, match="No space left"):
            proj.new(old)
    assert sorted(p.name for p in tmp_path.glob("*.xknx*")) == [
        "c.xknxcatalog",
        "current.xknx",
        "old.xknx",
    ]
    # The project open before is open again.
    assert proj.path == current
    proj.open(old)
    assert [g.address for g in proj.group_addresses] == ["1/2/3"]


def test_save_as_preserves_data_and_switches_file(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    proj.new(tmp_path / "untitled.xknx")
    proj.create_group_address(address="1/2/3", name="keep")
    saved = proj.save_as(tmp_path / "final")  # no suffix -> .xknx appended
    assert saved == tmp_path / "final.xknx"
    assert proj.path == saved
    assert [g.address for g in proj.group_addresses] == ["1/2/3"]


def test_save_as_over_existing_target(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    # A pre-existing project at the target path must be cleanly overwritten by save as.
    other = _project(tmp_path)
    other.new(tmp_path / "target.xknx")
    other.create_group_address(address="7/7/7", name="stale")
    other.close()

    proj.new(tmp_path / "untitled.xknx")
    proj.create_group_address(address="1/1/1", name="new")
    proj.save_as(tmp_path / "target.xknx")
    assert [g.address for g in proj.group_addresses] == ["1/1/1"]


def test_save_as_onto_its_own_file_keeps_it(tmp_path: Path) -> None:
    # Regression: the file was deleted before the copy from it, so the project was lost.
    proj = _project(tmp_path)
    path = tmp_path / "p.xknx"
    proj.new(path)
    proj.create_group_address(address="1/2/3", name="keep")
    for target in (path, tmp_path / "p"):
        assert proj.save_as(target) is not None
        assert proj.path == path
    proj.close()
    proj.open(path)
    assert [g.address for g in proj.group_addresses] == ["1/2/3"]


def test_download_session_continues_only_through_save_as(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    original = tmp_path / "original.xknx"
    proj.new(original)
    session, pid = proj.download_generation, proj.pid
    saved = proj.save_as(tmp_path / "copy.xknx")
    assert saved is not None
    assert proj.download_generation == session
    proj.open(original)
    assert proj.pid == pid
    assert proj.download_generation != session
    reopened = proj.download_generation
    proj.close()
    assert proj.download_generation != reopened
    proj.open(original)
    assert proj.download_generation != reopened
    proj.close()


def test_the_generation_changes_with_every_opened_file(tmp_path: Path) -> None:
    """Unlike the session, also after Save As."""
    proj = _project(tmp_path)
    original = tmp_path / "original.xknx"
    seen = [proj.generation]
    for switch in (
        lambda: proj.new(original),
        lambda: proj.save_as(tmp_path / "copy.xknx"),
        lambda: proj.open(original),
        proj.close,
    ):
        switch()
        seen.append(proj.generation)
    assert seen == sorted(set(seen))


def test_a_dot_in_the_name_is_no_extension(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    proj.new(tmp_path / "Haus 2.0")
    assert proj.path == tmp_path / "Haus 2.0.xknx"
    proj.create_group_address(address="1/2/3", name="Licht")
    assert proj.save_as(tmp_path / "Haus 3.0") == tmp_path / "Haus 3.0.xknx"
    proj.export_ga_export(tmp_path / "GA 1.0")
    proj.export_ga_csv(tmp_path / "GA 1.0", layout="3/1", separator=";", header=False)
    proj.import_ga_export(tmp_path / "GA 1.0.xml", tmp_path / "Haus 4.0")
    assert proj.path == tmp_path / "Haus 4.0.xknx"
    assert [g.address for g in proj.group_addresses] == ["1/2/3"]
    assert sorted(p.name for p in tmp_path.iterdir() if "." in p.stem) == [
        "GA 1.0.csv",
        "GA 1.0.xml",
        "Haus 2.0.xknx",
        "Haus 3.0.xknx",
        "Haus 4.0.xknx",
    ]
