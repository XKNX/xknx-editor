"""The temp-file import + atomic swap: a .knxproj is parsed/written into a sibling temp file, then
os.replace'd into place and opened, so we never rewrite the project file under an open SQLite
connection. Re-importing over the currently-open project used to raise "malformed database schema";
this covers that path end to end against the real fixture.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import psutil
import pytest
from xknxproject.exceptions import UnexpectedFileContent

from xknxeditor.app.instances import Instance
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.app.runtime.projects import add_recent
from xknxeditor.app.settings import save_settings

_GA_EXPORT = """<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">
  <GroupRange Name="Licht" RangeStart="2048" RangeEnd="4095">
    <GroupRange Name="EG" RangeStart="2048" RangeEnd="2303">
      <GroupAddress Name="Wohnen" Address="1/0/1" DPTs="DPST-1-1" />
    </GroupRange>
  </GroupRange>
</GroupAddress-Export>"""


def _fixture() -> Path | None:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent
            / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
        )
        if cand.exists():
            return cand
    return None


def _project(tmp_path: Path) -> ProjectService:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    return proj


def test_reimport_over_open_project_swaps_cleanly(tmp_path: Path) -> None:
    fx = _fixture()
    if fx is None:
        pytest.skip("knxproj fixture not available")
    proj = _project(tmp_path)
    dest = tmp_path / "p.xknx"

    proj.import_knxproj(fx, dest)
    assert proj.path == dest  # opened the imported project
    # Group addresses are project data (catalog-independent), so a real parse populates them
    # regardless of the device-view/catalog resolution.
    first_gas = len(proj.group_addresses)
    assert first_gas > 0

    # Re-import over the SAME open project file — the case that raced the schema DDL and crashed.
    proj.import_knxproj(fx, dest)
    assert len(proj.group_addresses) == first_gas

    # No temp artifact left behind, and the previously-crashing read paths work.
    assert not list(tmp_path.glob("*.import-*.tmp"))
    _ = proj.get_unassigned_devices()
    _ = proj.group_address_style


def test_import_leaves_no_temp_file(tmp_path: Path) -> None:
    fx = _fixture()
    if fx is None:
        pytest.skip("knxproj fixture not available")
    proj = _project(tmp_path)
    proj.import_knxproj(fx, tmp_path / "Haus 2.0")
    # A dot in the name is no extension.
    assert proj.path == tmp_path / "Haus 2.0.xknx"
    assert proj.path.exists()
    assert not list(tmp_path.glob("*.import-*.tmp"))


def _crash_during_write(path: Path) -> None:
    """Leave the project file ``path`` as a crash in the middle of a write does: half written,
    with the journal SQLite would undo that write from."""
    crashed = path.with_name("crashed.xknx")
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        # A tiny cache, so SQLite writes to the file before the transaction ends.
        db.execute("PRAGMA cache_size = 5")
        db.execute("CREATE TABLE filler (content TEXT)")
        db.executemany("INSERT INTO filler VALUES (?)", [("a" * 1000,)] * 300)
        db.execute("BEGIN")
        db.execute("UPDATE filler SET content = replace(content, 'a', 'b')")
        shutil.copyfile(path, crashed)
        shutil.copyfile(f"{path}-journal", f"{crashed}-journal")
        db.execute("ROLLBACK")
    crashed.replace(path)
    Path(f"{crashed}-journal").replace(f"{path}-journal")


@pytest.mark.parametrize("kind", ["knxproj", "ga_export"])
def test_import_over_a_crashed_project_ignores_its_journal(
    tmp_path: Path, kind: str
) -> None:
    """A crash leaves the old project's journal beside the file. SQLite must not apply it to the
    project imported in its place, which would destroy that one."""
    proj = _project(tmp_path)
    dest = tmp_path / "p.xknx"
    proj.new(dest)
    proj.close()
    _crash_during_write(dest)

    if kind == "knxproj":
        fx = _fixture()
        if fx is None:
            pytest.skip("knxproj fixture not available")
        proj.import_knxproj(fx, dest)
    else:
        export = tmp_path / "addresses.xml"
        export.write_text(_GA_EXPORT, encoding="utf-8")
        proj.import_ga_export(export, dest)

    assert proj.group_addresses
    proj.close()
    with closing(sqlite3.connect(dest)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def _write(proj: ProjectService, kind: str, dest: Path) -> None:
    if kind == "new":
        proj.new(dest)
    elif kind == "save_as":
        proj.new_untitled()
        proj.save_as(dest)
    elif kind == "ga_export":
        export = dest.with_name("addresses.xml")
        export.write_text(_GA_EXPORT, encoding="utf-8")
        proj.import_ga_export(export, dest)
    else:
        fx = _fixture()
        if fx is None:
            pytest.skip("knxproj fixture not available")
        proj.import_knxproj(fx, dest)


@pytest.mark.parametrize("kind", ["new", "save_as", "ga_export", "knxproj"])
def test_what_a_killed_editor_left_beside_the_file_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    dest = tmp_path / "p [1].xknx"
    running, ended = 4711, 4712
    monkeypatch.setattr(
        project_file.psutil, "pid_exists", lambda pid: pid in (running, os.getpid())
    )
    left = [
        f"{dest.name}.{step}-{writer}.tmp{journal}"
        # In a container, an editor started again has the number of the one that was killed.
        for writer in (ended, os.getpid())
        for step in ("new", "save-as", "import")
        for journal in ("", "-journal")
    ]
    kept = [
        # Another editor writes it now.
        f"{dest.name}.import-{running}.tmp",
        # The project before, which an import was replacing.
        f"{dest.name}.import-{ended}.old",
        # Of another project, or not of the editor at all.
        f"other.xknx.import-{ended}.tmp",
        f"{dest.name}.import-{ended}.tmp.bak",
        f"{dest.name}.tmp",
        # No process has such a number.
        f"{dest.name}.import-99999999999.tmp",
    ]
    for name in (*left, *kept):
        (tmp_path / name).write_bytes(b"unfinished")
    proj = _project(tmp_path)
    _write(proj, kind, dest)
    proj.close()
    names = {path.name for path in tmp_path.iterdir()}
    assert names.isdisjoint(left)
    assert names >= {dest.name, *kept}


def _leftover(tmp_path: Path, step: str) -> Path:
    """A complete project a killed editor left as its temporary file for p.xknx."""
    proj = _project(tmp_path)
    proj.new(tmp_path / "made.xknx", name="Rescued")
    proj.close()
    ended = next(n for n in range(999_999_999, 0, -1) if not psutil.pid_exists(n))
    return (tmp_path / "made.xknx").replace(tmp_path / f"p.xknx.{step}-{ended}.tmp")


@pytest.mark.parametrize("kind", ["new", "save_as", "ga_export", "knxproj"])
def test_an_unfinished_file_opened_as_a_project_is_kept(
    tmp_path: Path, kind: str
) -> None:
    """It can hold what the user rescued from it."""
    leftover = _leftover(tmp_path, "import")
    proj = _project(tmp_path)
    proj.open(leftover)
    # Every way to open a project adds it to Open Recent.
    add_recent(str(leftover))
    # Other projects, one of the same name.
    add_recent(str(tmp_path / "elsewhere" / leftover.name))
    add_recent(str(tmp_path / "house.xknx"))
    if kind == "save_as":
        proj.save_as(tmp_path / "p.xknx")
    else:
        proj.close()
        # SQLite needs it to undo a write that did not finish.
        journal = Path(f"{leftover}-journal")
        journal.write_bytes(b"unfinished")
        _write(proj, kind, tmp_path / "p.xknx")
        assert journal.exists()
    proj.close()
    assert leftover.exists()


def test_an_unfinished_file_open_in_another_editor_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    leftover = _leftover(tmp_path, "import")
    other = Instance(1, "window", "", 1, "", str(leftover), 0.0)
    monkeypatch.setattr(project_file, "others", lambda: [other])
    proj = _project(tmp_path)
    proj.new(tmp_path / "p.xknx")
    proj.close()
    assert leftover.exists()


@pytest.mark.parametrize("recent", [5, True, None, [7, ""]])
def test_a_broken_settings_file_does_not_make_writing_fail(
    tmp_path: Path, recent: object
) -> None:
    leftover = _leftover(tmp_path, "new")
    save_settings("app", {"recent_files": recent})
    proj = _project(tmp_path)
    proj.new(tmp_path / "p.xknx")
    assert proj.path == tmp_path / "p.xknx"
    proj.close()
    assert not leftover.exists()


@pytest.mark.parametrize("kind", ["new", "save_as"])
def test_the_open_project_stays_when_writing_another_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    leftover = _leftover(tmp_path, "import")
    proj = _project(tmp_path)
    proj.open(leftover)

    def full(*_args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(project_file.os, "replace", full)
    with pytest.raises(OSError, match="disk full"):
        if kind == "save_as":
            proj.save_as(tmp_path / "p.xknx")
        else:
            proj.new(tmp_path / "p.xknx")
    monkeypatch.undo()
    assert proj.path == leftover and leftover.exists()
    proj.close()


def test_a_failed_import_removes_nothing(tmp_path: Path) -> None:
    leftover = _leftover(tmp_path, "import")
    source = tmp_path / "broken.knxproj"
    source.write_bytes(b"no archive")
    proj = _project(tmp_path)
    with pytest.raises(UnexpectedFileContent):
        proj.import_knxproj(source, tmp_path / "p.xknx")
    assert leftover.exists()


def test_import_resolves_embedded_products_without_catalog_xml(tmp_path: Path) -> None:
    """Regression for #52: a .knxproj embeds its product data WITHOUT a Catalog.xml (only
    Hardware.xml + application XMLs). The import must still ingest it so devices resolve their
    application - previously the strict archive validator rejected the whole set and every device
    showed 'product data missing'."""
    fx = _fixture()
    if fx is None:
        pytest.skip("knxproj fixture not available")
    proj = _project(tmp_path)
    proj.import_knxproj(fx, tmp_path / "p.xknx")
    assert proj.devices, "the embedded-product device should resolve"
    assert proj.unloaded_devices == []
    app = proj.devices[0].app
    assert app is not None
    assert app.id == "M-0002_A-A066-14-550B"


def test_resolve_app_falls_back_to_application_ref(tmp_path: Path) -> None:
    """When a device's hardware-program id is not in the catalog (old / reissued product ids), the
    application still resolves via the device's exact application-program ref (#51)."""
    fx = _fixture()
    if fx is None:
        pytest.skip("knxproj fixture not available")
    proj = _project(tmp_path)
    proj.import_knxproj(fx, tmp_path / "p.xknx")
    app = proj.devices[0].app
    assert app is not None
    app_id = app.id  # ingested application id (e.g. M-0002_A-A066-14-550B)

    # Unknown hardware program + the exact application ref -> resolves via the fallback.
    assert proj._resolve_app("M-9999_H-x_HP-x", app_id) is not None
    # Unknown hardware program + no application ref -> unresolved.
    assert proj._resolve_app("M-9999_H-x_HP-x", None) is None
