"""Griesser JAX test data: the optional local files of a project's device configured with the
manufacturer's app (its binary data, its parameters and the product file), a synthetic
application with the app's parameters and synthetic cluster chains."""

import os
import xml.etree.ElementTree as ET
import zipfile
from functools import cache
from pathlib import Path

import pytest

from xknxeditor.prod import Application, parse_application_xml

PRODUCT_FILE = "GCHDB_JAX-x_2v1.knxprod"
APPLICATION_ID = "M-00EE_A-7009-21-6483"
CONFIG_FILE = "device_config_data.xml"
# Configured with the app (in its mode) and never opened in it.
DCA_DEVICE = "di1_device.xml"
CLASSIC_DEVICE = "di19_device.xml"
SYNTHETIC_ID = "M-00EE_A-7001-21-0000"


def fixture_path(name: str) -> Path:
    override = os.environ.get("XKNX_GRIESSER_JAX_FIXTURES")
    root = (
        Path(override)
        if override is not None
        else Path(__file__).resolve().parent / "fixtures" / "griesser_jax"
    )
    return root / name


def fixture(name: str) -> bytes:
    """A local file (skips without it)."""
    path = fixture_path(name)
    if not path.is_file():
        pytest.skip(f"Local Griesser JAX file unavailable: {name}")
    return path.read_bytes()


def _device(name: str) -> ET.Element:
    return ET.fromstring(fixture(name))


def device_values(name: str) -> dict[str, str]:
    """The stored parameter values of a device, by parameter ref id."""
    return {
        e.get("RefId", ""): e.get("Value", "")
        for e in _device(name).iter()
        if e.tag == "ParameterInstanceRef"
    }


def com_object_refs(name: str) -> list[dict[str, str]]:
    """The attributes of the device's com object instance refs."""
    return [
        dict(e.attrib) for e in _device(name).iter() if e.tag == "ComObjectInstanceRef"
    ]


@cache
def _product_member(member: str) -> bytes | None:
    path = fixture_path(PRODUCT_FILE)
    if not path.is_file():
        return None
    with zipfile.ZipFile(path) as archive:
        return archive.read(member)


def product_member(member: str) -> bytes:
    found = _product_member(member)
    if found is None:
        pytest.skip(f"Local Griesser JAX product file unavailable: {PRODUCT_FILE}")
    return found


@cache
def _application() -> Application:
    xml = product_member(f"M-00EE/{APPLICATION_ID}.xml")
    return parse_application_xml(xml, "M-00EE")[0]


def application() -> Application:
    """The 9-channel application of the product file (skips without it)."""
    product_member(f"M-00EE/{APPLICATION_ID}.xml")
    return _application()


def synthetic_xml(
    sectors: int = 63,
    size: int = 2052,
    raw_offset: int = 256,
    *,
    raw: bool = True,
    raw_segment: str = "RS-04-00000",
) -> bytes:
    """An application with ``FormatType``, the ``Sector<i>`` parameters (in unions, as the
    product has them), ``RawDataSectors`` and ``PID_CapabilitiesRequested``; by default the
    layout of the 1-channel application."""
    a = SYNTHETIC_ID
    segment = f"{a}_RS-04-00000"
    parameters = [
        f'<Parameter Id="{a}_P-1" Name="FormatType" ParameterType="{a}_PT-Format" '
        f'Text="FormatType" Value="2"><Memory CodeSegment="{segment}" Offset="0" '
        'BitOffset="0" /></Parameter>',
        f'<Parameter Id="{a}_P-3" Name="PID_CapabilitiesRequested" '
        f'ParameterType="{a}_PT-Raw100" Text="PID_CapabilitiesRequested" Value="">'
        '<Property ObjectType="50010" PropertyId="71" Offset="0" BitOffset="0" />'
        "</Parameter>",
    ]
    refs = [f'<ParameterRef Id="{a}_P-1_R-0" RefId="{a}_P-1" />']
    refs.append(f'<ParameterRef Id="{a}_P-3_R-0" RefId="{a}_P-3" />')
    if raw:
        parameters.append(
            f'<Parameter Id="{a}_P-2" Name="RawDataSectors" ParameterType="{a}_PT-Raw" '
            f'Text="RawDataSectors" Value=""><Memory CodeSegment="{a}_{raw_segment}" '
            f'Offset="{raw_offset}" BitOffset="0" /></Parameter>'
        )
        refs.append(f'<ParameterRef Id="{a}_P-2_R-0" RefId="{a}_P-2" />')
    for i in range(sectors):
        parameters.append(
            f'<Union SizeInBit="32"><Memory CodeSegment="{segment}" Offset="{4 + 4 * i}" '
            f'BitOffset="0" /><Parameter Id="{a}_UP-{i + 1}" Name="Sector{i}" '
            f'ParameterType="{a}_PT-tUINT32" Text="Sector{i}" Value="0" Offset="0" '
            'BitOffset="0" /></Union>'
        )
        refs.append(f'<ParameterRef Id="{a}_UP-{i + 1}_R-0" RefId="{a}_UP-{i + 1}" />')
    types = (
        f'<ParameterType Id="{a}_PT-Format" Name="Format"><TypeNumber SizeInBit="8" '
        'Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>'
        f'<ParameterType Id="{a}_PT-tUINT32" Name="tUINT32"><TypeNumber SizeInBit="32" '
        'Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" /></ParameterType>'
        f'<ParameterType Id="{a}_PT-Raw" Name="Raw"><TypeRawData '
        f'MaxSize="{max(1, size - raw_offset - 4)}" /></ParameterType>'
        f'<ParameterType Id="{a}_PT-Raw100" Name="Raw100"><TypeRawData MaxSize="100" />'
        "</ParameterType>"
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00EE"><ApplicationPrograms>
    <ApplicationProgram Id="{a}" ApplicationNumber="28673" ApplicationVersion="33"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="JAX test"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><RelativeSegment Id="{segment}" Size="{size}" LoadStateMachine="4"
            Offset="0" /></Code>
        <ParameterTypes>{types}</ParameterTypes>
        <Parameters>{"".join(parameters)}</Parameters>
        <ParameterRefs>{"".join(refs)}</ParameterRefs>
      </Static>
      <Dynamic><ChannelIndependentBlock /></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>""".encode()


def synthetic(xml: bytes | None = None) -> Application:
    return parse_application_xml(xml or synthetic_xml(), "M-00EE")[0]
