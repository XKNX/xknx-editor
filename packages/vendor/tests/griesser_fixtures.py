"""Griesser actuator test data: the optional local product file and a small synthetic
application with the parameters of the product and motor choice per channel."""

import os
from functools import cache
from pathlib import Path

import pytest

from xknxeditor.prod import Application, Registry, load, parse_application_xml
from xknxeditor.vendor.griesser import (
    DESCRIPTION,
    MOTOR,
    PRODUCT,
    find_motor,
    find_product,
    parameter,
)
from xknxeditor.vendor.griesser.library import MOTOR_PARAMETERS, PRODUCT_PARAMETERS

PRODUCT_FILE = "M-00EE.knxprod"
# The applications with their number of channels.
APPLICATIONS = {
    "M-00EE_A-6002-21-959F": 2,
    "M-00EE_A-6006-21-81B5": 6,
    "M-00EE_A-6109-21-8E60": 9,
}
S = "M-00EE_A-6109-21-0000"
CHANNELS = 2


def fixture_path(name: str) -> Path:
    override = os.environ.get("XKNX_GRIESSER_FIXTURES")
    root = (
        Path(override)
        if override is not None
        else Path(__file__).resolve().parent / "fixtures" / "griesser"
    )
    return root / name


@cache
def _product() -> Registry | None:
    path = fixture_path(PRODUCT_FILE)
    return load(path) if path.is_file() else None


def product() -> Registry:
    """The local Griesser product file (skips without it)."""
    found = _product()
    if found is None:
        pytest.skip(f"Local Griesser product file unavailable: {PRODUCT_FILE}")
    return found


def synthetic_xml(channels: int = CHANNELS) -> bytes:
    default = find_product("GENERAL", 2052)
    motor = find_motor(1)
    assert default is not None and motor is not None
    parameters: list[str] = []
    refs: list[str] = []
    blocks: list[str] = []

    def add(name: str, kind: str, value: str) -> str:
        number = len(parameters) + 1
        pid = f"{S}_P-{number}"
        parameters.append(
            f'<Parameter Id="{pid}" Name="{name}" ParameterType="{S}_PT-{kind}" '
            f'Text="{name}" Value="{value}" />'
        )
        rid = f"{pid}_R-{number}"
        refs.append(f'<ParameterRef Id="{rid}" RefId="{pid}" />')
        return rid

    for n in range(1, channels + 1):
        visible = add(parameter("PID_KANAL_SICHTBAR", n), "Number", "1")
        own = [
            add(parameter(PRODUCT, n), "Text", ""),
            add(parameter(MOTOR, n), "Number", "1"),
            add(parameter(DESCRIPTION, n), "Text", f"Window {n}"),
        ]
        own += [
            add(parameter(name, n), "Number", str(value))
            for name, value in zip(PRODUCT_PARAMETERS, default.values, strict=True)
        ]
        own += [
            add(parameter(name, n), "Number", str(value))
            for name, value in zip(MOTOR_PARAMETERS, motor.values, strict=True)
        ]
        # The channel's settings are shown while the channel is.
        blocks.append(
            f'<ParameterBlock Id="{S}_PB-{n}" Name="Channel {n}" Text="Channel {n}">'
            f'<ParameterRefRef RefId="{visible}" />'
            f'<choose ParamRefId="{visible}"><when test="1">'
            + "".join(f'<ParameterRefRef RefId="{r}" />' for r in own)
            + "</when></choose></ParameterBlock>"
        )
    types = (
        f'<ParameterType Id="{S}_PT-Text" Name="Text"><TypeText SizeInBit="400" />'
        "</ParameterType>"
        f'<ParameterType Id="{S}_PT-Number" Name="Number"><TypeNumber SizeInBit="16" '
        'Type="signedInt" minInclusive="-32768" maxInclusive="32767" /></ParameterType>'
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/14" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00EE"><ApplicationPrograms>
    <ApplicationProgram Id="{S}" ApplicationNumber="24841" ApplicationVersion="33"
        ProgramType="ApplicationProgram" MaskVersion="MV-0020" Name="Griesser test"
        LoadProcedureStyle="DefaultProcedure" PeiType="0" DefaultLanguage="de-DE"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <ParameterTypes>{types}</ParameterTypes>
        <Parameters>{"".join(parameters)}</Parameters>
        <ParameterRefs>{"".join(refs)}</ParameterRefs>
      </Static>
      <Dynamic><ChannelIndependentBlock>{"".join(blocks)}</ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>""".encode()


@cache
def synthetic() -> Application:
    return parse_application_xml(synthetic_xml(), "M-00EE")[0]
