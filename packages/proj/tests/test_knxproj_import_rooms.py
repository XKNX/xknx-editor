"""Tests for room assignment during .knxproj import, especially with IA conflicts."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import export_knxproj, import_knxproj
from xknxeditor.proj.core import knxproj_import
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device

_REAL = Path(__file__).parent / "fixtures" / "xknx_test_project_no_password.knxproj"

_DEVICE_ATTRS = (
    'ProductRefId="M-0002_H-2CDG.20110.20121.20R0011-1_P-2CDG.20110.20121.20R0011" '
    'Hardware2ProgramRefId="M-0002_H-2CDG.20110.20121.20R0011-1_HP-A066-14-550B" '
    'Comment="" Description="" CompletionStatus="Accepted" '
    'IsActivityCalculated="true" LastModified="2022-04-25T14:58:32.9818931Z"'
)


def _device_xml(
    identifier: str,
    *,
    address: str | None = "1",
    name: str = "",
    puid: int = 7,
) -> str:
    addr_attr = f'Address="{address}" ' if address is not None else ""
    return (
        f'<DeviceInstance Id="{identifier}" {addr_attr}Name="{name}" '
        f'{_DEVICE_ATTRS} Puid="{puid}" />'
    )


def _rewrite_zero_xml(
    tmp_path: Path, filename: str, *, devices_xml: str, locations_xml: str
) -> Path:
    out = tmp_path / filename
    with zipfile.ZipFile(_REAL) as zin, zipfile.ZipFile(out, "w") as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name.endswith("/0.xml"):
                text = data.decode("utf-8")
                text, n_dev = re.subn(
                    r"<DeviceInstance\b.*?</DeviceInstance>",
                    devices_xml,
                    text,
                    count=1,
                    flags=re.DOTALL,
                )
                assert n_dev == 1
                text, n_loc = re.subn(
                    r"<Locations>.*?</Locations>",
                    locations_xml,
                    text,
                    count=1,
                    flags=re.DOTALL,
                )
                assert n_loc == 1
                data = text.encode("utf-8")
            zout.writestr(name, data)
    return out


def _rooms_by_device_id(xknx: Path) -> dict[str, str | None]:
    with Session(make_engine(url_for(xknx))) as s:
        return {
            dev.source_id: (dev.space.name if dev.space is not None else None)
            for dev in s.query(Device).all()
        }


def test_two_devices_with_same_address_in_two_rooms(tmp_path: Path) -> None:
    knxproj = _rewrite_zero_xml(
        tmp_path,
        "conflict_two.knxproj",
        devices_xml=(
            _device_xml("P-01D2-0_DI-1", address="1", name="First", puid=7)
            + _device_xml("P-01D2-0_DI-2", address="1", name="Second", puid=20)
        ),
        locations_xml=(
            "<Locations>"
            '<Space Type="Building" Id="P-01D2-0_BP-1" Name="House" Puid="6">'
            '<Space Type="Room" Id="P-01D2-0_BP-2" Name="Living" Puid="21">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
            "</Space>"
            '<Space Type="Room" Id="P-01D2-0_BP-3" Name="Kitchen" Puid="22">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-2" />'
            "</Space>"
            "</Space>"
            "</Locations>"
        ),
    )
    xknx = tmp_path / "p.xknx"
    import_knxproj(knxproj, xknx)

    assert _rooms_by_device_id(xknx) == {
        "P-01D2-0_DI-1": "Living",
        "P-01D2-0_DI-2": "Kitchen",
    }


def test_three_devices_with_same_address_one_in_no_room(tmp_path: Path) -> None:
    knxproj = _rewrite_zero_xml(
        tmp_path,
        "conflict_three.knxproj",
        devices_xml=(
            _device_xml("P-01D2-0_DI-1", address="1", name="First", puid=7)
            + _device_xml("P-01D2-0_DI-2", address="1", name="Second", puid=20)
            + _device_xml("P-01D2-0_DI-3", address="1", name="Unplaced", puid=23)
        ),
        locations_xml=(
            "<Locations>"
            '<Space Type="Building" Id="P-01D2-0_BP-1" Name="House" Puid="6">'
            '<Space Type="Room" Id="P-01D2-0_BP-2" Name="Living" Puid="21">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
            "</Space>"
            '<Space Type="Room" Id="P-01D2-0_BP-3" Name="Kitchen" Puid="22">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-2" />'
            "</Space>"
            "</Space>"
            "</Locations>"
        ),
    )
    xknx = tmp_path / "p.xknx"
    import_knxproj(knxproj, xknx)

    assert _rooms_by_device_id(xknx) == {
        "P-01D2-0_DI-1": "Living",
        "P-01D2-0_DI-2": "Kitchen",
        "P-01D2-0_DI-3": None,
    }


def test_device_without_address_keeps_its_room(tmp_path: Path) -> None:
    knxproj = _rewrite_zero_xml(
        tmp_path,
        "addressless.knxproj",
        devices_xml=_device_xml(
            "P-01D2-0_DI-1", address=None, name="Power Supply", puid=7
        ),
        locations_xml=(
            "<Locations>"
            '<Space Type="Building" Id="P-01D2-0_BP-1" Name="House" Puid="6">'
            '<Space Type="Room" Id="P-01D2-0_BP-2" Name="Utility" Puid="21">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
            "</Space>"
            "</Space>"
            "</Locations>"
        ),
    )
    xknx = tmp_path / "p.xknx"
    import_knxproj(knxproj, xknx)

    assert _rooms_by_device_id(xknx) == {"P-01D2-0_DI-1": "Utility"}


def test_two_devices_with_same_address_survive_export_and_reimport(
    tmp_path: Path,
) -> None:
    knxproj = _rewrite_zero_xml(
        tmp_path,
        "conflict_two.knxproj",
        devices_xml=(
            _device_xml("P-01D2-0_DI-1", address="1", name="First", puid=7)
            + _device_xml("P-01D2-0_DI-2", address="1", name="Second", puid=20)
        ),
        locations_xml=(
            "<Locations>"
            '<Space Type="Building" Id="P-01D2-0_BP-1" Name="House" Puid="6">'
            '<Space Type="Room" Id="P-01D2-0_BP-2" Name="Living" Puid="21">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
            "</Space>"
            '<Space Type="Room" Id="P-01D2-0_BP-3" Name="Kitchen" Puid="22">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-2" />'
            "</Space>"
            "</Space>"
            "</Locations>"
        ),
    )
    first_xknx = tmp_path / "first.xknx"
    import_knxproj(knxproj, first_xknx)

    exported = tmp_path / "exported.knxproj"
    export_knxproj(first_xknx, exported)

    second_xknx = tmp_path / "second.xknx"
    import_knxproj(exported, second_xknx)

    assert _rooms_by_device_id(second_xknx) == {
        "P-01D2-0_DI-1": "Living",
        "P-01D2-0_DI-2": "Kitchen",
    }


def test_malformed_skipped_device_with_space_id_does_not_break_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    knxproj = _rewrite_zero_xml(
        tmp_path,
        "skipped.knxproj",
        devices_xml=(
            _device_xml("P-01D2-0_DI-1", address="1", name="Good", puid=7)
            + _device_xml("P-01D2-0_DI-2", address="2", name="Broken", puid=20)
        ),
        locations_xml=(
            "<Locations>"
            '<Space Type="Building" Id="P-01D2-0_BP-1" Name="House" Puid="6">'
            '<Space Type="Room" Id="P-01D2-0_BP-2" Name="Living" Puid="21">'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
            '<DeviceInstanceRef RefId="P-01D2-0_DI-2" />'
            "</Space>"
            "</Space>"
            "</Locations>"
        ),
    )
    real_build_device = knxproj_import._build_device

    def _fail_second(xdevice: object, state: knxproj_import._ImportState) -> object:
        if getattr(xdevice, "identifier", None) == "P-01D2-0_DI-2":
            raise ValueError("malformed device")
        return real_build_device(xdevice, state)  # type: ignore[arg-type]

    monkeypatch.setattr(knxproj_import, "_build_device", _fail_second)
    xknx = tmp_path / "p.xknx"
    import_knxproj(knxproj, xknx)

    assert _rooms_by_device_id(xknx) == {"P-01D2-0_DI-1": "Living"}


def test_legacy_fake_without_space_id_still_uses_address_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = SimpleNamespace(
        address=5,
        identifier="P-TEST-0_DI-1",
        individual_address="1.1.5",
        name="Dev",
        product_ref="M-1_H-1_P-1",
        hardware_program_ref="M-1_H-1_HP-1",
        description="",
        order_number="",
        hardware_name="",
        product_name="",
        manufacturer_name="",
        com_object_instance_refs=[],
        parameter_instance_refs={},
        module_instances=[],
    )
    line = SimpleNamespace(
        address=1, name="Line 1", medium_type="MT-0", devices=[device]
    )
    area = SimpleNamespace(address=1, name="Area 1", lines=[line])
    room = SimpleNamespace(
        identifier="SP-ROOM",
        name="Living",
        space_type=SimpleNamespace(value="Room"),
        number="1",
        usage_text="",
        description="",
        spaces=[],
        devices=["1.1.5"],
        functions=[],
    )
    parser = SimpleNamespace(
        project_info=SimpleNamespace(
            name="Test",
            group_address_style=SimpleNamespace(value="ThreeLevel"),
            guid="GUID-1",
            created_by="ETS6",
            last_modified="2020-01-01",
            schema_version="20",
            tool_version="6.0.0",
        ),
        areas=[area],
        group_ranges=[],
        group_addresses=[],
        spaces=[room],
        functions=[],
        devices=[device],
    )
    monkeypatch.setattr(
        knxproj_import,
        "_parse",
        lambda *_a, **_k: (parser, knxproj_import._RawExtras()),
    )
    xknx = tmp_path / "legacy.xknx"
    import_knxproj("unused.knxproj", xknx)

    assert _rooms_by_device_id(xknx) == {"P-TEST-0_DI-1": "Living"}
