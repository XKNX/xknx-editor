"""An export for an older ETS leaves the devices out that it cannot read, from a copy: the open
project keeps them."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from threading import Event

import pytest

from xknxeditor.app import settings
from xknxeditor.app.export_snapshot import ExportSnapshot, capture_export
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.schema_products import (
    devices_of_manufacturers,
    leave_out_manufacturers,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.newer_product_support import (
    NEW,
    NEW_NAME,
    OLD,
    newer_product_project,
)
from xknxeditor.proj import ExportResult
from xknxeditor.proj.core import knxproj_export as core_export
from xknxeditor.proj.core.damaged_files import DamagedProductFiles
from xknxeditor.proj.core.product_data import unzip_members, zip_members

# pyright: reportPrivateUsage=false


def _no_download(**_options: object) -> bytes:
    raise OSError("offline")


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path / "config")
    monkeypatch.setattr(core_export, "fetch_master_xml", _no_download)
    made = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    made.set_logger(Logger(LogService(), "project"))
    made.import_knxproj(
        newer_product_project(tmp_path / "in.knxproj"), tmp_path / "p.xknx"
    )
    yield made
    made.close()


def _export(prepared: ExportSnapshot, dest: Path) -> ExportResult:
    inputs = prepared.evaluate(Event(), lambda _done, _text: None)
    return prepared.write_knxproj(dest, inputs, schema="20")


def _state(project: ProjectService) -> tuple[object, ...]:
    return (
        project.state_key,
        project.can_undo(),
        project.can_redo(),
        project.history(),
        sorted(d.name for d in project.devices),
        len(project.device_links()),
    )


def test_the_file_has_nothing_of_the_devices_and_the_project_keeps_them(
    project: ProjectService, tmp_path: Path
) -> None:
    # A step to undo and one to do again.
    assert project.create_group_address("5/0/1", "Kept") is not None
    assert project.create_group_address("5/0/2", "Undone") is not None
    assert project.undo()
    before = _state(project)
    assert before[1:3] == (True, True)

    prepared = capture_export(project, project._catalog, project.download_generation)
    try:
        first = _export(prepared, tmp_path / "first.knxproj")
        assert first.schema_incompatible_products == [NEW]
        named = devices_of_manufacturers(prepared.source, [NEW])
        left_out = prepared.leave_out([NEW])
        dest = tmp_path / "second.knxproj"
        second = _export(prepared, dest)
    finally:
        prepared.cleanup()

    assert left_out == named
    ((node_id, label),) = left_out
    assert NEW_NAME in label
    assert second.schema_incompatible_products == []
    assert second.missing_references == []
    assert second.unverifiable_folders == []
    assert (first.device_count, second.device_count) == (2, 1)
    assert first.group_address_count == second.group_address_count == 9
    assert first.line_count == second.line_count
    assert first.room_count == second.room_count == 1

    with zipfile.ZipFile(tmp_path / "first.knxproj") as archive:
        names = archive.namelist()
        assert f"{NEW}.signature" in names
        assert b"P2PLink" in b"".join(
            archive.read(name) for name in names if name.endswith("/0.xml")
        )
    with zipfile.ZipFile(dest) as archive:
        # The master data lists every manufacturer there is.
        names = [name for name in archive.namelist() if name != "knx_master.xml"]
        content = b"".join(archive.read(name) for name in names)
        (installation,) = [
            archive.read(name).decode() for name in names if name.endswith("/0.xml")
        ]
    assert f"{OLD}.signature" in names
    assert not [name for name in names if name.startswith(NEW)]
    assert NEW.encode() not in content
    # Its line, room, trade and group address are still there, without it.
    for kept in ("Second", "Its room", "Its trade", "Only newer", "Kept"):
        assert f'Name="{kept}"' in installation
    assert "DeviceInstanceRef" not in installation
    assert "P2PLink" not in installation
    assert installation.count("<DeviceInstance ") == 1

    assert project.find_device_by_node_id(node_id) is not None
    assert _state(project) == before
    assert project.redo()


def test_the_file_opens_again_without_the_device(
    project: ProjectService, tmp_path: Path
) -> None:
    prepared = capture_export(project, project._catalog, project.download_generation)
    try:
        prepared.leave_out([NEW])
        _export(prepared, tmp_path / "out.knxproj")
    finally:
        prepared.cleanup()
    links = {
        link.group_address_id
        for link in project.device_links()
        if link.device_id != _newer(project)
    }
    project.close()
    project.import_knxproj(tmp_path / "out.knxproj", tmp_path / "again.xknx")
    assert len(project.devices) == 1
    assert project.unloaded_devices == []
    assert len({link.group_address_id for link in project.device_links()}) == len(links)


def _newer(project: ProjectService) -> int:
    return next(d.node_id for d in project.devices if d.name == NEW_NAME)


def _stored_members(source: Path) -> tuple[set[str], list[str]]:
    with closing(sqlite3.connect(source)) as db:
        ((blob,),) = db.execute("SELECT imported_product_members FROM projects")
        rows = [
            r for (r,) in db.execute("SELECT hardware2program_ref_id FROM product_data")
        ]
    return {name.split("/")[0] for name in unzip_members(blob)}, rows


def test_the_product_data_stored_for_added_devices_goes_too(
    project: ProjectService, tmp_path: Path
) -> None:
    source = tmp_path / "copy.xknx"
    project.copy_to(source)
    with closing(sqlite3.connect(source)) as db, db:
        db.executemany(
            "INSERT INTO product_data (hardware2program_ref_id, product_ref_ids, data)"
            " VALUES (?, '[]', ?)",
            [
                (
                    f"{folder}_H-1_HP-1",
                    zip_members({f"{folder}/Hardware.xml": b"<KNX/>"}),
                )
                for folder in (OLD, NEW)
            ],
        )
    assert NEW in _stored_members(source)[0]
    (left_out,) = leave_out_manufacturers(source, [NEW])
    assert left_out[0] == _newer(project)
    folders, rows = _stored_members(source)
    assert folders == {OLD, f"{OLD}.signature"}
    assert rows == [f"{OLD}_H-1_HP-1"]
    # Nothing is left to leave out.
    assert leave_out_manufacturers(source, [NEW]) == []
    assert devices_of_manufacturers(source, [OLD]) != []


def test_a_damaged_product_file_is_named(
    project: ProjectService, tmp_path: Path
) -> None:
    source = tmp_path / "copy.xknx"
    project.copy_to(source)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(f"{NEW}/help.bin", b"product data")
    damaged = buffer.getvalue().replace(b"product data", b"product_data")
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE projects SET imported_product_members = ?", (damaged,))
    with pytest.raises(DamagedProductFiles, match=f"{NEW}/help.bin"):
        leave_out_manufacturers(source, [NEW])


def test_a_device_whose_program_is_of_another_manufacturer_is_found(
    project: ProjectService, tmp_path: Path
) -> None:
    source = tmp_path / "copy.xknx"
    project.copy_to(source)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute(
            "UPDATE devices SET application_program_ref_id = 'M-00F2_A-1' WHERE id = ?",
            (_newer(project),),
        )
    assert [i for i, _ in devices_of_manufacturers(source, ["M-00F2"])] == [
        _newer(project)
    ]


def test_a_project_without_other_devices_keeps_its_group_addresses(
    project: ProjectService, tmp_path: Path
) -> None:
    prepared = capture_export(project, project._catalog, project.download_generation)
    try:
        assert len(prepared.leave_out([OLD, NEW])) == 2
        result = _export(prepared, tmp_path / "out.knxproj")
    finally:
        prepared.cleanup()
    assert (result.device_count, result.group_address_count) == (0, 8)
    assert (result.manufacturer_count, result.missing_references) == (0, [])
