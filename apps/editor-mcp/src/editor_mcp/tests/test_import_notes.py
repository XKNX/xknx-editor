"""The MCP tools for the import and export of a .knxproj name what the import had to leave out."""

from __future__ import annotations

import base64
import re
import zipfile
from functools import partial
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.export_schema_support import _export_offline
from editor_mcp.tests.server_support import _build_ctx, _data
from packages.proj.tests.import_changes_support import DATA, damaged_copy
from packages.proj.tests.project_model_fixture import knxproj_fixture, knxproj_variant
from xknxeditor.app.plugins.project.tests.import_unreadable_product_support import (
    broken,
    exported_project,
    product_file,
)
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.core.import_notes import NEWEST_SCHEMA


async def test_what_is_missing_is_in_the_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
    )
    newer = str(NEWEST_SCHEMA + 1)
    source = knxproj_variant(
        tmp_path / "p.knxproj",
        schema=int(newer),
        installations=["1.xml"],
        password="secret",
    )
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_import_knxproj",
                source=str(source),
                dest=str(tmp_path / "p.xknx"),
                password="secret",
            )
            assert result["open"]
            exported = await _data(
                client, "project_export_knxproj", dest=str(tmp_path / "out.knxproj")
            )
            # Also later, when the project is opened again.
            await _data(client, "project_close")
            await _data(
                client, "project_open", path=str(tmp_path / "p.xknx"), password="secret"
            )
            info = await _data(client, "project_info")
    finally:
        project.close()

    notes = result["import_notes"]
    assert [(note["code"], note["detail"]) for note in notes] == [
        ("newer_project_schema", newer),
        ("newer_product_schema", newer),
        ("skipped_installations", "1.xml"),
    ]
    assert f"project format {newer}" in notes[0]["message"]
    assert "(1.xml)" in notes[2]["message"]
    assert exported["import_notes"] == notes
    assert info["import_notes"] == notes


async def test_a_damaged_product_file_is_named_by_the_import_and_the_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.export_snapshot.export_knxproj",
        partial(_export_offline, export_knxproj),
    )
    name = "M-0002/Baggages/help.bin"
    source = damaged_copy(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        {name: DATA},
        added={name: bytes(range(256)) * 20},
    )
    ctx = _build_ctx(tmp_path)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_import_knxproj",
                source=str(source),
                dest=str(tmp_path / "p.xknx"),
            )
            info = await _data(client, "project_info")
            with pytest.raises(ToolError, match=name):
                await _data(
                    client, "project_export_knxproj", dest=str(tmp_path / "out.knxproj")
                )
    finally:
        ctx.api.project.close()

    assert result["open"]
    (note,) = result["import_notes"]
    assert (note["code"], note["count"]) == ("damaged_product_files", 1)
    assert note["detail"] == name
    assert name in note["message"]
    assert info["import_notes"] == [note]
    assert not (tmp_path / "out.knxproj").exists()


async def test_nothing_to_say_about_a_known_format(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_import_knxproj",
                source=str(knxproj_fixture()),
                dest=str(tmp_path / "p.xknx"),
            )
    finally:
        ctx.api.project.close()
    assert result["import_notes"] == []


def test_a_device_is_there_once_its_product_is_in_the_catalog(tmp_path: Path) -> None:
    """What the note about newer product data tells the user to do."""
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    dest = tmp_path / "p.xknx"
    try:
        project.import_knxproj(
            knxproj_variant(tmp_path / "p.knxproj", schema=NEWEST_SCHEMA + 1), dest
        )
        assert project.devices == []
        ctx.api.catalog.import_project_products(knxproj_fixture())
        project.open(dest)
        assert len(project.devices) == 1
    finally:
        project.close()


async def test_a_product_that_cannot_be_read_is_named_until_it_is_imported(
    tmp_path: Path,
) -> None:
    source = broken(exported_project(tmp_path), tmp_path / "p.knxproj", 2)
    folder = tmp_path / "other"
    folder.mkdir()
    ctx = _build_ctx(folder)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_import_knxproj",
                source=str(source),
                dest=str(folder / "p.xknx"),
            )
            (note,) = result["import_notes"]
            assert (note["code"], note["count"], note["detail"]) == (
                "unreadable_products",
                2,
                "Dimmer ORDER-2 (1.1.2 Hall, 1.1.3 Kitchen)",
            )
            assert note["detail"] in note["message"]
            assert "online catalog" in note["message"]
            info = await _data(client, "project_info")
            assert info["import_notes"] == [note]

            assert len(ctx.api.project.unloaded_devices) == 2
            # What the note tells the user to do.
            await _data(
                client,
                "catalog_import_product",
                path=str(product_file(tmp_path / "dimmer.knxprod", 2)),
            )
            assert ctx.api.project.unloaded_devices == []
            assert len(ctx.api.project.devices) == 4
    finally:
        ctx.api.project.close()


async def test_broken_places_in_the_buildings_are_named(tmp_path: Path) -> None:
    source = tmp_path / "p.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(source, "w") as copy,
    ):
        for name in original.namelist():
            data = original.read(name)
            if name.endswith("/0.xml"):
                start, building, end = data.partition(b'<Space Type="Building"')
                attributes, _, rest = end.partition(b" />")
                assert building
                data = (
                    start
                    + b'<Space Type="Pool"'
                    + attributes
                    + b'><Function Id="P-01D2-0_F-1" Name="Pump" Type="FT-1" Puid="70">'
                    b'<GroupAddressRef Id="P-01D2-0_GF-1" RefId="P-01D2-0_GA-99" />'
                    b"</Function></Space>" + rest
                )
            copy.writestr(name, data)
    ctx = _build_ctx(tmp_path)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_import_knxproj",
                source=str(source),
                dest=str(tmp_path / "p.xknx"),
            )
            info = await _data(client, "project_info")
    finally:
        ctx.api.project.close()
    notes = result["import_notes"]
    assert [(note["code"], note["count"], note["detail"]) for note in notes] == [
        ("missing_function_addresses", 1, "Test2 / Pump (GA-99)"),
        ("unknown_space_types", 1, "Test2 (Pool)"),
    ]
    assert all(note["detail"] in note["message"] for note in notes)
    assert info["import_notes"] == notes


async def test_links_and_numbers_that_did_not_arrive_are_told(tmp_path: Path) -> None:
    source = tmp_path / "p.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(source, "w") as copy,
    ):
        for name in original.namelist():
            data = original.read(name)
            if name.endswith("/0.xml"):
                assert b'Address="2048"' in data
                # In no group of the project any more.
                data = data.replace(b'Address="2048"', b'Address="9000"')
                data = data.replace(b'Id="P-01D2-0_GA-7"', b'Id="P-01D2-0_GA-8"')
                start, address, end = data.partition(
                    b'<GroupAddress Id="P-01D2-0_GA-8"'
                )
                attributes, _, rest = end.partition(b" />")
                data = start + rest.replace(
                    b"</GroupAddresses>",
                    address + attributes + b" /></GroupAddresses>",
                )
            copy.writestr(name, data)
    ctx = _build_ctx(tmp_path)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_import_knxproj",
                source=str(source),
                dest=str(tmp_path / "p.xknx"),
            )
            info = await _data(client, "project_info")
    finally:
        ctx.api.project.close()
    link, numbers = result["import_notes"]
    assert (link["code"], link["count"]) == ("missing_link_addresses", 1)
    assert link["detail"].startswith("1.1.1 / ")
    assert link["detail"].endswith(" (GA-7)")
    assert link["detail"] in link["message"]
    assert numbers["code"] == "different_counts"
    assert numbers["detail"] == "group_addresses 7 6"
    assert "Group Addresses: 7 in the file, 6 in the project" in numbers["message"]
    assert info["import_notes"] == result["import_notes"]


async def test_the_certificates_of_a_project_are_listed_without_their_keys(
    tmp_path: Path,
) -> None:
    # Made up, as ETS writes them: the key in base64, the second one too short.
    key = base64.b64encode(bytes(range(16))).decode("ascii")
    entries = "".join(
        f'<DeviceCertificate SerialNumber="{serial}" FDSK="{code}" />'
        for serial, code in (("APoSNFZ4", key), ("APqHZUMh", key[:20]))
    )
    source = tmp_path / "p.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as old,
        zipfile.ZipFile(source, "w") as new,
    ):
        for name in old.namelist():
            data = old.read(name)
            if name.lower().endswith("/project.xml"):
                data, count = re.subn(
                    rb"(<ProjectInformation\b[^>]*?)(/?)>",
                    lambda m: (
                        m[1]
                        + f"><DeviceCertificates>{entries}</DeviceCertificates>".encode()
                        + (b"</ProjectInformation>" if m[2] else b"")
                    ),
                    data,
                )
                assert count == 1
            new.writestr(name, data)
    ctx = _build_ctx(tmp_path)
    try:
        async with Client(build_server(ctx)) as client:
            result = await _data(
                client,
                "project_import_knxproj",
                source=str(source),
                dest=str(tmp_path / "p.xknx"),
                project_password="secret",
            )
            node = ctx.api.project.devices[0]
            ctx.api.project.set_device_commissioning(
                node.node_id, serial_number="APoSNFZ4"
            )
            info = await _data(client, "project_info")
    finally:
        ctx.api.project.close()
    (note,) = result["import_notes"]
    assert (note["code"], note["detail"]) == ("unusable_certificates", "00FA:87654321")
    (certificate,) = info["device_certificates"]
    assert certificate["serial_number"] == "00FA:12345678"
    assert certificate["device"].startswith(f"{node.individual_address} ")
    assert key[:20] not in f"{result} {info}"
