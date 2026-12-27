"""The temp-file import + atomic swap: a .knxproj is parsed/written into a sibling temp file, then
os.replace'd into place and opened, so we never rewrite the project file under an open SQLite
connection. Re-importing over the currently-open project used to raise "malformed database schema";
this covers that path end to end against the real fixture.
"""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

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
