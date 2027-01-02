"""A project carries the product data of its devices: a device added from the catalog brings its
product data into the project file, and a project opened where the catalog lacks a product imports
it from there, so its devices are editable on any computer."""

from __future__ import annotations

import io
import shutil
import sqlite3
import zipfile
from pathlib import Path

import pytest

import xknxeditor.app.master_data
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.proj.core.manufacturer_xml import merge_members
from xknxeditor.proj.core.product_data import unzip_members, zip_members
from xknxeditor.proj.core.service import ProjectService as CoreProjectService

_APP_ID = "M-0008_A-7072-21-5CC3-O000A"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


@pytest.fixture(autouse=True)
def _master_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's master data without a download: the fixture product's own."""
    with zipfile.ZipFile(_fixture()) as zf:
        master = zf.read("knx_master.xml")
    monkeypatch.setattr(xknxeditor.app.master_data, "master_xml_bytes", lambda: master)


def _service(catalog: CatalogService) -> ProjectService:
    proj = ProjectService(catalog)
    proj.set_logger(Logger(LogService(), "project"))
    return proj


def _members(path: Path) -> dict[str, bytes]:
    """The members of the product data the project stores per hardware program."""
    with sqlite3.connect(path) as db:
        blobs = [blob for (blob,) in db.execute("SELECT data FROM product_data")]
    members: dict[str, bytes] = {}
    for blob in blobs:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            members |= {name: zf.read(name) for name in zf.namelist()}
    return members


def _project_with_device(tmp_path: Path) -> tuple[Path, int, str]:
    """A project with one device of the fixture product, added from a catalog that has it."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    app = catalog.get_application(_APP_ID)
    assert app is not None and product.hardware2program_ref_id is not None
    proj = _service(catalog)
    path = tmp_path / "p.xknx"
    proj.new(path)
    device_id = proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    assert device_id is not None
    proj.close()
    return path, device_id, product.hardware2program_ref_id


def test_added_device_brings_its_product_data(tmp_path: Path) -> None:
    path, _device_id, program = _project_with_device(tmp_path)
    members = _members(path)
    # The device's hardware, product and program, its application program and its catalog entry.
    assert f"M-0008/{_APP_ID}.xml" in members
    assert program.encode() in members["M-0008/Hardware.xml"]
    assert "M-0008/Catalog.xml" in members
    # Only the manufacturer's data, no master data (that is the app's).
    assert all(name.startswith("M-0008") for name in members)


def test_product_data_is_stored_while_the_project_is_open(tmp_path: Path) -> None:
    """The background sync's result is stored by the main thread (every frame), not only on close."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    app = catalog.get_application(_APP_ID)
    assert app is not None and product.hardware2program_ref_id is not None
    proj = _service(catalog)
    path = tmp_path / "p.xknx"
    proj.new(path)
    proj.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )
    wait_until(
        lambda: _members(path),
        "the product data in the project file",
        step=proj.take_product_data,
        pause=0.05,
    )
    assert f"M-0008/{_APP_ID}.xml" in _members(path)
    proj.close()


def test_project_opens_with_its_product_data_on_another_computer(
    tmp_path: Path,
) -> None:
    path, device_id, program = _project_with_device(tmp_path)

    # A computer whose catalog has never seen the product.
    other = CatalogService(tmp_path / "other.xknxcatalog")
    assert other.get_program_source(program) is None
    proj = _service(other)
    # The open's progress dialog hears the import: started, then each application program.
    heard: list[tuple[int, int]] = []
    proj.product_import_progress = lambda done, total: heard.append((done, total))
    # ... and the share of their XML parsed.
    shares: list[float] = []
    proj.product_import_share = shares.append
    proj.open(path)
    assert heard[0] == (0, 0)
    assert heard[-1] == (1, 1)
    assert shares[-1] == 1.0
    (device,) = proj.devices
    assert device.node_id == device_id
    assert device.app is not None and device.app.id == _APP_ID
    assert proj.unloaded_devices == []
    # The catalog has the product now, for further devices of it too.
    assert other.get_program_source(program) is not None
    proj.close()


def _second_product() -> dict[str, bytes]:
    """The members of the fixture product as another one: its own hardware, program and
    application program, the same pictures and catalog sections."""
    ids = {
        _APP_ID: _APP_ID.replace("7072", "7073"),
        "205192.2000-0": "205193.2000-0",
        "HP-7072": "HP-7073",
    }
    members: dict[str, bytes] = {}
    with zipfile.ZipFile(_fixture()) as zf:
        for name in zf.namelist():
            data = zf.read(name)
            if name.endswith(".xml"):
                for old, new in ids.items():
                    data = data.replace(old.encode(), new.encode())
            members[name.replace(_APP_ID, ids[_APP_ID])] = data
    return members


def _catalog_rows(path: Path) -> dict[str, list[tuple[object, ...]]]:
    """Every table of a catalog, with the paths of the store as file names only."""
    with sqlite3.connect(path) as db:
        tables = [
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        return {
            table: sorted(
                (
                    tuple(
                        Path(value).name
                        if isinstance(value, str) and value.endswith(".knxprod")
                        else value
                        for value in row
                    )
                    for row in db.execute(f'SELECT * FROM "{table}"')
                ),
                key=repr,
            )
            for table in tables
        }


def test_the_catalog_gets_the_same_as_from_product_data_packed_again(
    tmp_path: Path,
) -> None:
    """Opening a project hands its product data over as it is packed in the project. The catalog
    has the same products, programs and stored file as from an archive with every member packed
    again, and neither it nor the project gets larger."""
    path, _device_id, first = _project_with_device(tmp_path)
    second = first.replace("205192", "205193").replace("HP-7072", "HP-7073")
    core = CoreProjectService()
    pid = core.open(path)
    core.add_device(
        pid,
        None,
        "M-0008_H-8.20.2F.2F.205193.2000-0-O000A_P-5192.2000",
        hardware2program_ref_id=second,
        application_program_ref_id=_APP_ID.replace("7072", "7073"),
    )
    assert core.add_product_data(pid, _second_product())
    core.close(pid)
    with sqlite3.connect(path) as db:
        rows = [
            data
            for (data,) in db.execute(
                "SELECT data FROM product_data ORDER BY hardware2program_ref_id"
            )
        ]
    assert len(rows) == 2
    members: dict[str, bytes] = {}
    for data in rows:
        members = merge_members(members, unzip_members(data))
    master = xknxeditor.app.master_data.master_xml_bytes()
    assert master is not None
    for folder in ("other", "expected"):
        (tmp_path / folder).mkdir()
    expected = CatalogService(tmp_path / "expected" / "c.xknxcatalog")
    expected.import_project_archive(zip_members({"knx_master.xml": master, **members}))
    size = path.stat().st_size

    other = CatalogService(tmp_path / "other" / "c.xknxcatalog")
    proj = _service(other)
    proj.open(path)
    assert len(proj.devices) == 2
    assert proj.unloaded_devices == []
    proj.close()

    assert {p.hardware2program_ref_id for p in other.get_products()} == {first, second}
    assert other.get_products() == expected.get_products()
    assert _catalog_rows(tmp_path / "other" / "c.xknxcatalog") == _catalog_rows(
        tmp_path / "expected" / "c.xknxcatalog"
    )
    stored, wanted = (
        {f.name: f.read_bytes() for f in (tmp_path / folder).rglob("*.knxprod")}
        for folder in ("other", "expected")
    )
    assert len(stored) == 1
    assert stored == wanted
    # The project keeps its product data as it was.
    with sqlite3.connect(path) as db:
        assert rows == [
            data
            for (data,) in db.execute(
                "SELECT data FROM product_data ORDER BY hardware2program_ref_id"
            )
        ]
        (page,) = db.execute("PRAGMA page_size").fetchone()
        (snapshots,) = db.execute("SELECT count(*) FROM device_snapshots").fetchone()
    # New are only the snapshots of the devices (about 2 KB each), not product data (over 1 MB).
    assert snapshots == 2
    assert path.stat().st_size <= size + snapshots * page


def _move(tmp_path: Path, *, with_files: bool) -> Path:
    """The data folder's catalog and project on another computer, where its old path is gone."""
    moved = tmp_path / "moved"
    moved.mkdir()
    shutil.copy(tmp_path / "c.xknxcatalog", moved)
    shutil.copy(tmp_path / "p.xknx", moved)
    if with_files:
        shutil.copytree(tmp_path / "knxprod", moved / "knxprod")
    shutil.rmtree(tmp_path / "knxprod")
    return moved


@pytest.mark.parametrize("snapshot", [True, False])
@pytest.mark.parametrize("with_files", [True, False])
def test_project_opens_after_the_data_folder_was_moved(
    tmp_path: Path, with_files: bool, snapshot: bool
) -> None:
    """From the moved product files, else from the product data the project carries."""
    path, device_id, program = _project_with_device(tmp_path)
    if snapshot:  # made when the project is opened
        proj = _service(CatalogService(tmp_path / "c.xknxcatalog"))
        proj.open(path)
        assert len(proj.devices) == 1
        proj.close()
    with sqlite3.connect(path) as db:
        (count,) = db.execute("SELECT count(*) FROM device_snapshots").fetchone()
    assert count == int(snapshot)
    moved = _move(tmp_path, with_files=with_files)

    catalog = CatalogService(moved / "c.xknxcatalog")
    assert catalog.has_product_file(program) == with_files
    proj = _service(catalog)
    imported: list[tuple[int, int]] = []
    proj.product_import_progress = lambda done, total: imported.append((done, total))
    proj.open(moved / "p.xknx")
    assert [d.node_id for d in proj.devices] == [device_id]
    assert proj.unloaded_devices == []
    assert bool(imported) == (not with_files)
    assert catalog.has_product_file(program)
    app = catalog.get_application(_APP_ID)
    assert app is not None and app.id == _APP_ID
    proj.close()


def test_a_missing_product_file_is_offered_and_imported_again(tmp_path: Path) -> None:
    """Neither the moved catalog nor the project has the product's data: the program is reported
    as missing, as one the catalog does not know, and importing it again loads the device."""
    path, device_id, program = _project_with_device(tmp_path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE projects SET imported_product_members = NULL")
        db.execute("DELETE FROM product_data")
    moved = _move(tmp_path, with_files=False)

    catalog = CatalogService(moved / "c.xknxcatalog")
    proj = _service(catalog)
    proj.open(moved / "p.xknx")
    assert [d.node_id for d in proj.unloaded_devices] == [device_id]
    assert proj.missing_program_refs() == [program]

    catalog.import_knxprod(_fixture())
    proj.refresh_catalog_resolution(rebuild=True)
    assert [d.node_id for d in proj.devices] == [device_id]
    assert proj.missing_program_refs() == []
    proj.close()


@pytest.mark.parametrize("rebuild", [True, False])
@pytest.mark.parametrize("saved_as", [True, False])
@pytest.mark.parametrize("snapshot", [True, False])
def test_a_download_cut_off_is_recorded_once_the_product_data_is_there(
    tmp_path: Path, rebuild: bool, saved_as: bool, snapshot: bool
) -> None:
    """In the session the product is imported in, also after Save As; a download that session
    runs itself is none. With the ``snapshot`` of its last state the device is shown without
    its product data, which then is not there for its Tool Key."""
    path, device_id, _program = _project_with_device(tmp_path)
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    proj = _service(catalog)
    proj.open(path)
    proj.record_download(device_id, "full", b"\x00\xfa\x01\x02\x03\x04")
    proj.note_running_download(device_id, "full")
    proj.close()
    with sqlite3.connect(path) as db:
        db.execute("UPDATE projects SET imported_product_members = NULL")
        db.execute("DELETE FROM product_data")
        if not snapshot:
            db.execute("DELETE FROM device_snapshots")
    moved = _move(tmp_path, with_files=False)

    catalog = CatalogService(moved / "c.xknxcatalog")
    proj = _service(catalog)
    proj.open(moved / "p.xknx")
    assert bool(proj.devices) == snapshot
    # Nothing arrived yet: it goes on waiting.
    proj.refresh_catalog_resolution(rebuild=rebuild)
    if saved_as:
        proj.save_as(moved / "other.xknx")
    assert proj.pending_downloads() == {}
    catalog.import_knxprod(_fixture())
    proj.refresh_catalog_resolution(rebuild=rebuild)
    assert "application_program" in proj.pending_downloads()[device_id]

    proj.record_download(device_id, "full", b"\x00\xfa\x01\x02\x03\x04")
    proj.note_running_download(device_id, "full")
    proj.refresh_catalog_resolution(rebuild=rebuild)
    assert proj.pending_downloads() == {}
    proj.close()


def test_without_master_data_the_devices_stay_unloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, device_id, _program = _project_with_device(tmp_path)
    monkeypatch.setattr(xknxeditor.app.master_data, "master_xml_bytes", lambda: None)

    proj = _service(CatalogService(tmp_path / "other.xknxcatalog"))
    proj.open(path)
    assert proj.devices == []
    assert [d.node_id for d in proj.unloaded_devices] == [device_id]
    proj.close()
    # The project keeps its product data for the next open.
    assert f"M-0008/{_APP_ID}.xml" in _members(path)


def test_older_project_gets_the_product_data_when_opened(tmp_path: Path) -> None:
    """A project saved before it carried product data gets it from the catalog it is opened with."""
    path, _device_id, _program = _project_with_device(tmp_path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE projects SET imported_product_members = NULL")
        db.execute("DELETE FROM product_data")

    proj = _service(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.open(path)
    proj.close()
    assert f"M-0008/{_APP_ID}.xml" in _members(path)


def test_device_without_product_file_leaves_the_project_as_it_is(
    tmp_path: Path,
) -> None:
    path, _device_id, _program = _project_with_device(tmp_path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE projects SET imported_product_members = NULL")
        db.execute("DELETE FROM product_data")

    # Neither the catalog nor the project has the product: nothing to add, nothing fails.
    proj = _service(CatalogService(tmp_path / "other.xknxcatalog"))
    proj.open(path)
    proj.set_device_name(proj.unloaded_devices[0].node_id, "Button", "Renamed")
    proj.close()
    assert _members(path) == {}


def test_compact_removes_the_product_data_of_removed_devices(tmp_path: Path) -> None:
    path, device_id, _program = _project_with_device(tmp_path)
    proj = _service(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.open(path)
    # A removed device keeps its product data (undo brings the device back) ...
    proj.remove_device(device_id)
    assert _members(path)
    # ... until the project is compacted.
    proj.compact()
    proj.close()
    assert _members(path) == {}
