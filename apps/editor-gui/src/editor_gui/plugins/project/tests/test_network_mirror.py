"""SMB/network-drive fallback: a project whose home is on a location SQLite can't use is worked on
via a LOCAL mirror and written back to the home on close/switch/exit.

We can't mount a real share in a unit test, so we force the "network" branch by monkeypatching the
detection (`_needs_mirror`) and redirect the mirror store into ``tmp_path`` by patching the
facade's ``config_dir``.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from editor_gui.strings import set_locale
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.app.plugins.project.tests._replaced_file import (
    HOW,
    not_on_windows,
    take_file,
)
from xknxeditor.proj import ProjectWriteError, WriteProblem


def _setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[ProjectService, Path]:
    """A ProjectService whose mirror store is under tmp_path, plus a ``net`` dir that is treated as
    a network location (everything under it is mirrored)."""
    cfg = tmp_path / "cfg"
    monkeypatch.setattr(project_file, "config_dir", lambda: cfg)
    net = tmp_path / "net"
    net.mkdir()

    def _is_net(home: Path) -> bool:
        return str(Path(home)).startswith(str(net))

    monkeypatch.setattr(ProjectService, "_needs_mirror", staticmethod(_is_net))
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    return proj, net


def _ga_count(xknx: Path) -> int:
    con = sqlite3.connect(str(xknx))
    try:
        return con.execute("SELECT COUNT(*) FROM group_addresses").fetchone()[0]
    finally:
        con.close()


def test_new_mirrored_uses_local_working(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home = net / "p.xknx"
    proj.new(home)
    assert proj.path == home
    assert proj.mirroring_active
    assert proj.working_path is not None and proj.working_path != home
    assert (tmp_path / "cfg" / "mirrors") in proj.working_path.parents
    assert not home.exists()  # nothing written to the "share" until close


@pytest.mark.parametrize("folder", ["net", "local"])
@pytest.mark.parametrize(("given", "shown"), [(None, "My House"), ("Villa", "Villa")])
def test_the_building_of_a_new_project_is_named_after_its_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    folder: str,
    given: str | None,
    shown: str,
) -> None:
    # Regression: on a network drive it was named after the local copy, a hash.
    proj, _net = _setup(tmp_path, monkeypatch)
    (tmp_path / "local").mkdir()
    home = tmp_path / folder / "My House.xknx"
    proj.new(home, building_name=given)
    assert proj.mirroring_active is (folder == "net")
    assert [space.name for space in proj.get_space_tree()] == [shown]
    proj.close()
    proj.open(home)
    assert [space.name for space in proj.get_space_tree()] == [shown]


def test_close_writes_back_to_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home = net / "p.xknx"
    proj.new(home)
    proj.create_group_address(address="1/2/3", name="keep")
    assert not home.exists()
    proj.close()
    assert home.exists()  # written back
    assert not Path(f"{home}-journal").exists()  # clean, no stray journal
    assert _ga_count(home) == 1  # the edit made it to the share copy


def test_crash_recovery_reuses_unsynced_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home = net / "p.xknx"
    proj.new(home)
    proj.create_group_address(address="4/5/6", name="unsynced")
    # Simulate a crash: the process dies without teardown, so home was never written but the local
    # mirror holds the committed edit. A fresh service opening the same home must reuse that mirror.
    assert not home.exists()
    proj2 = ProjectService(CatalogService(tmp_path / "c2.xknxcatalog"))
    proj2.set_logger(Logger(LogService(), "project"))
    assert proj2.can_open(home)  # mirror present even though home is missing
    proj2.open(home)
    assert [g.address for g in proj2.group_addresses] == ["4/5/6"]


@not_on_windows
@pytest.mark.parametrize("how", HOW)
def test_the_open_project_is_exported_without_its_local_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    proj.new(net / "p.xknx")
    proj.create_group_address(address="1/1/1", name="open")
    assert proj.mirroring_active and proj.working_path is not None
    take_file(proj.working_path, how)
    dest = tmp_path / "ga.xml"
    assert proj.export_ga_export(dest) == 1
    assert 'Name="open"' in dest.read_text(encoding="utf-8-sig")


def test_writeback_failure_keeps_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    log = LogService()
    proj.set_logger(Logger(log, "project"))
    home = net / "p.xknx"
    proj.new(home)
    proj.create_group_address(address="7/7/7", name="keep")
    working = proj.working_path
    assert working is not None

    def _boom(src: str, dst: str) -> None:
        raise OSError("share gone")

    monkeypatch.setattr(shutil, "copyfile", _boom)
    proj.close()  # write-back fails; must not raise, must log, must keep the mirror
    assert any(r.level == "error" for r in log.get_records())
    assert working.exists()
    assert _ga_count(working) == 1  # local copy still holds the data


def test_local_project_not_mirrored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, _net = _setup(tmp_path, monkeypatch)
    home = tmp_path / "local.xknx"  # NOT under net -> not mirrored
    proj.new(home)
    assert not proj.mirroring_active
    assert proj.working_path == home
    assert home.exists()


def test_distinct_shares_same_filename_distinct_mirrors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    proj.new(net / "a" / "p.xknx")  # same basename, different share dir
    working_a = proj.working_path
    proj.new(net / "b" / "p.xknx")
    working_b = proj.working_path
    assert working_a is not None and working_b is not None and working_a != working_b


def test_save_as_to_network_writes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    proj.new(tmp_path / "local.xknx")  # local, not mirrored
    proj.create_group_address(address="1/1/1", name="x")
    home = net / "saved.xknx"
    proj.save_as(home)
    assert proj.path == home
    assert proj.mirroring_active
    assert _ga_count(home) == 1  # there at once, not only after closing
    proj.close()
    assert _ga_count(home) == 1


def _knxproj_fixture() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        fx = (
            parent
            / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
        )
        if fx.is_file():
            return fx
    return None


def test_import_to_network_mirrors_then_writes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fx = _knxproj_fixture()
    if fx is None:
        pytest.skip("knxproj fixture not available")
    proj, net = _setup(tmp_path, monkeypatch)
    dest = net / "imported.xknx"
    proj.import_knxproj(fx, dest)
    assert proj.path == dest
    assert proj.mirroring_active
    # No SQLite written next to the network dest before close; a temp/db there would mean the import
    # wrote to the share.
    assert not dest.exists()
    proj.close()
    assert dest.exists()


@pytest.mark.parametrize("content", ["missing", "empty", "no project"])
def test_a_failed_open_names_the_project_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home = net / "p.xknx"
    if content == "empty":
        home.touch()
    elif content == "no project":
        other = tmp_path / "other.xknx"
        proj.new(other)
        proj.close()
        with closing(sqlite3.connect(other)) as db:
            db.execute("DELETE FROM projects")
            db.commit()
        shutil.copyfile(other, home)
    with pytest.raises((FileNotFoundError, ValueError)) as caught:
        proj.open(home)
    assert str(caught.value).startswith(f"{home} is ")
    assert "mirrors" not in str(caught.value)


@pytest.mark.skipif(
    os.name == "nt", reason="Windows does not delete an open project file"
)
def test_a_failed_change_names_the_project_file_and_its_local_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home = net / "p.xknx"
    proj.new(home)
    assert proj.working_path is not None
    proj.working_path.unlink()
    with pytest.raises(ProjectWriteError) as caught:
        proj.create_group_address(address="1/1/1")
    text = str(caught.value)
    assert f"the project file {home} (the editor's local copy of it) was" in text
    assert "mirrors" not in text


@pytest.mark.parametrize("locale", ["en", "de"])
@pytest.mark.parametrize("problem", list(WriteProblem))
def test_every_write_problem_names_the_local_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: WriteProblem, locale: str
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home = net / "p.xknx"
    proj.new(home)
    assert proj.working_path is not None
    set_locale(locale)
    try:
        text = proj._svc.write_error_text(problem, proj.working_path)  # pyright: ignore[reportPrivateUsage]
    finally:
        set_locale("en")
    copy = {"en": "the editor's local copy of it", "de": "lokale Kopie des Editors"}
    assert f"{home} ({copy[locale]})" in text
    assert "mirrors" not in text


@pytest.mark.skipif(
    os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permissions do not stop this user from writing",
)
def test_a_write_protected_local_copy_is_told_with_the_project_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home = net / "p.xknx"
    proj.new(home)
    copy = proj.working_path
    assert copy is not None
    proj.close()
    copy.chmod(0o444)
    proj.open(home)
    notice = proj.read_only_notice
    assert notice is not None
    assert f"{home} (the editor's local copy of it) is write-protected" in notice
    assert "mirrors" not in notice


@pytest.mark.parametrize("folder", ["net", "local"])
def test_the_open_project_stays_when_there_is_no_file_to_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, folder: str
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    before = net / "open.xknx"
    proj.new(before)
    proj.create_group_address(address="1/1/1")
    generation = proj.generation
    wrong = tmp_path / folder / "wrong.xknx"
    wrong.parent.mkdir(exist_ok=True)
    files = sorted((tmp_path / "cfg" / "mirrors").iterdir())
    with pytest.raises(FileNotFoundError, match=r"wrong\.xknx is missing"):
        proj.open(wrong)
    assert (proj.path, proj.generation) == (before, generation)
    assert [ga.address for ga in proj.group_addresses] == ["1/1/1"]
    assert proj.take_notices() == []
    assert sorted((tmp_path / "cfg" / "mirrors").iterdir()) == files
    assert not wrong.exists()
    proj.create_group_address(address="1/1/2")
    proj.close()
    assert _ga_count(before) == 2


def test_an_empty_local_copy_is_not_taken_for_the_file_on_the_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, net = _setup(tmp_path, monkeypatch)
    home, other = net / "p.xknx", tmp_path / "other.xknx"
    proj.new(other)
    proj.new(home)
    copy = proj.working_path
    assert copy is not None
    proj.close()
    copy.write_bytes(b"")
    shutil.copyfile(other, home)
    with pytest.raises(FileNotFoundError) as caught:
        proj.open(home, on_conflict="local")
    assert f"{home} (the editor's local copy of it) is missing" in str(caught.value)
    proj.open(home, on_conflict="network")
    assert proj.path == home
