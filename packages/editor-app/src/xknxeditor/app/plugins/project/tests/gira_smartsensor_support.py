from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugin_providers import gira_lkext as lkext
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.vendor.lkext.blob import read_blob
from xknxeditor.vendor.lkext.smartsensor.model import Device as Model

APP = "M-0008_A-5012-01-0000"
TYPES = {
    1: "1 Bit",
    2: "2 Bit",
    4: "4 Bit",
    8: "1 Byte",
    9: "2 Bytes",
    10: "3 Bytes",
    11: "4 Bytes",
    14: "10 Bytes",
    15: "14 Bytes",
}
OBJECTS = 102
CHARSET = (
    b"SX Version: 1. 0 Typ:ECON/Characterset_SmartSensor\r\n"
    b"S107000001020304EE\r\nS9030000FC\r\n"
)


def _ref(n: int, object_type: int) -> str:
    return f"{APP}_O-{n}_R-{n * 16 + object_type}"


def application_xml() -> bytes:
    objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="Object {n}" Text="Object {n}" Number="{n}" '
        f'FunctionText="" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
        f'CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" '
        f'ReadOnInitFlag="Disabled" />'
        for n in range(OBJECTS)
    )
    refs = "".join(
        f'<ComObjectRef Id="{_ref(n, t)}" RefId="{APP}_O-{n}" ObjectSize="{size}" />'
        for n in range(OBJECTS)
        for t, size in TYPES.items()
    )
    enumeration = "".join(
        f'<Enumeration Text="Type {t}" Value="{t}" Id="{APP}_PT-Objekttyp_EN-{t}" />'
        for t in (0, *TYPES)
    )
    parameters = "".join(
        f'<Parameter Id="{APP}_P-{52 + n}" Name="Objekt {n}" Text="Objekt {n}" '
        f'ParameterType="{APP}_PT-Objekttyp" Value="0" Access="None" />'
        for n in range(OBJECTS)
    ) + (
        f'<Parameter Id="{APP}_P-200" Name="DeviceId" Text="DeviceId" '
        f'ParameterType="{APP}_PT-Id" Value="0" Access="None" />'
    )
    parameter_refs = (
        "".join(
            f'<ParameterRef Id="{APP}_P-{52 + n}_R-{52 + n}" RefId="{APP}_P-{52 + n}" />'
            for n in range(OBJECTS)
        )
        + f'<ParameterRef Id="{APP}_P-200_R-200" RefId="{APP}_P-200" />'
    )
    chosen = "".join(
        f'<ParameterRefRef RefId="{APP}_P-{52 + n}_R-{52 + n}" />'
        f'<choose ParamRefId="{APP}_P-{52 + n}_R-{52 + n}">'
        + "".join(
            f'<when test="{t}"><ComObjectRefRef RefId="{_ref(n, t)}" /></when>'
            for t in TYPES
        )
        + "</choose>"
        for n in range(OBJECTS)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-0008"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" ApplicationNumber="20498" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-0012" Name="SmartSensor"
    LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="de-DE"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes>
<ParameterType Id="{APP}_PT-Objekttyp" Name="Objekttyp">
<TypeRestriction Base="Value" SizeInBit="8">{enumeration}</TypeRestriction></ParameterType>
<ParameterType Id="{APP}_PT-Id" Name="Id">
<TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" />
</ParameterType>
</ParameterTypes>
<Parameters>{parameters}</Parameters>
<ParameterRefs>{parameter_refs}</ParameterRefs>
<ComObjectTable>{objects}</ComObjectTable>
<ComObjectRefs>{refs}</ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="General">
<ParameterRefRef RefId="{APP}_P-200_R-200" />
{chosen}
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>
""".encode()


def sensor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app: Any,
    service: ProjectService | None = None,
) -> tuple[ProjectService, int]:
    """A project with a SmartSensor of ``app``, not set up yet."""
    proj = service or ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "project.xknx")
    monkeypatch.setattr(proj, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(proj, "_application_source", lambda *args: None)
    node_id = proj.add_device("P-1", "HP-1", "SmartSensor", app)
    assert node_id is not None
    return proj, node_id


def current(proj: ProjectService, node_id: int) -> Device:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def model(proj: ProjectService, node_id: int) -> Model:
    data = proj.device_binary_data(current(proj, node_id), lkext.BLOB_NAME)
    assert data is not None
    stream = read_blob(data).stream
    assert stream is not None
    return Model.read(stream)


def _png(width: int, height: int, colour: str = "black") -> bytes:
    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new(
        "1" if colour in ("black", "white") else "RGB", (width, height), colour
    ).save(buffer, "PNG")
    return buffer.getvalue()
