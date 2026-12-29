"""Tests for importing ETS 4 / 5.0-5.5 ``Buildings``/``BuildingPart`` trees and unsigned archives."""

import zipfile
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import import_knxproj
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, Function, Project, Space

_FIXTURE = Path(__file__).parent / "fixtures" / "xknx_test_project_no_password.knxproj"

_OLD_BUILDING = '<Space Type="Building" Id="P-01D2-0_BP-1" Name="Test2" Puid="6" />'
_NEW_BUILDING = (
    '<BuildingPart Type="Building" Id="P-01D2-0_BP-1" Name="Test2" Puid="6">'
    '<BuildingPart Type="Room" Id="P-01D2-0_BP-2" Name="Room 1" Puid="901">'
    '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'
    '<Function Id="P-01D2-0_F-1" Name="Light" Type="FT-1" Puid="902" />'
    "</BuildingPart>"
    "</BuildingPart>"
)


@pytest.mark.parametrize("schema_version", ["11", "12", "13"])
def test_ets4_and_early_ets5_building_parts_keep_rooms_functions_and_devices(
    tmp_path: Path, schema_version: str
) -> None:
    """Schemas 11 (ETS 4) and 12-13 (ETS 5.0-5.5) use ``Buildings`` and ``BuildingPart``.
    Import preserves the building, room, function, and device-to-room assignment."""
    archive = tmp_path / f"schema_{schema_version}.knxproj"
    target_ns = f"knx.org/xml/project/{schema_version}".encode("ascii")

    with zipfile.ZipFile(_FIXTURE) as zin, zipfile.ZipFile(archive, "w") as zout:
        for name in zin.namelist():
            data = zin.read(name)
            if name.endswith(".xml"):
                data = data.replace(b"knx.org/xml/project/20", target_ns)
            if name.endswith("/0.xml"):
                data = data.replace(b"Locations>", b"Buildings>").replace(
                    _OLD_BUILDING.encode("utf-8"),
                    _NEW_BUILDING.encode("utf-8"),
                )
            if schema_version == "11" and name.endswith("/project.xml"):
                name = name.replace("/project.xml", "/Project.xml")
            zout.writestr(name, data)

    xknx = tmp_path / f"p_{schema_version}.xknx"
    import_knxproj(archive, xknx)

    with Session(make_engine(url_for(xknx))) as session:
        project = session.query(Project).one()
        assert project.schema_version == schema_version

        building = session.query(Space).filter_by(space_type="Building").one()
        assert building.name == "Test2"

        room = session.query(Space).filter_by(space_type="Room").one()
        assert room.name == "Room 1"
        assert room.parent_id == building.id

        function = session.query(Function).one()
        assert function.name == "Light"
        assert function.function_type == "FT-1"
        assert function.space_id == room.id

        device = session.query(Device).one()
        assert device.source_id == "P-01D2-0_DI-1"
        assert device.space_id == room.id


def test_import_without_signature_file(tmp_path: Path) -> None:
    """Archives without ``P-XXXX.signature`` still import their project and devices."""
    archive = tmp_path / "unsigned.knxproj"
    with zipfile.ZipFile(_FIXTURE) as zin, zipfile.ZipFile(archive, "w") as zout:
        for name in zin.namelist():
            if name.endswith(".signature"):
                continue
            zout.writestr(name, zin.read(name))

    xknx = tmp_path / "unsigned.xknx"
    import_knxproj(archive, xknx)

    with Session(make_engine(url_for(xknx))) as session:
        device = session.query(Device).one()
        assert device.source_id == "P-01D2-0_DI-1"
