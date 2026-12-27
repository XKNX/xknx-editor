"""An MCP client reads times and numbers with their unit, as the parameter view shows them (#397):
a bare 300 for a follow-up time can be taken for seconds as well as for minutes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.prod.application import parse_application_xml

APP = "M-00FA_A-0003-01-0000"

# The name, type and value of each parameter; a time has its unit and the format it is shown in.
_PARAMETERS = {
    "Follow-up": (
        'Unit="PackedDaysHoursMinutesAndSeconds" UIHint="Duration_hhmmss"',
        300,
    ),
    "Delay": ('Unit="Milliseconds" UIHint="Time_ssfff"', 1500),
    # The shown "00:04" and "00:05" alone could be minutes and seconds as well.
    "Hold": ('Unit="Seconds" UIHint="Duration_hhmm"', 240),
    "Pulse": ('Unit="Seconds" UIHint="Duration_mmss"', 5),
    "Cycle": ('Unit="Minutes"', 5),
    "Steps": ('Unit="HundredMilliseconds"', 15),
}


def _ref(name: str) -> str:
    n = 9 if name == "Dim" else list(_PARAMETERS).index(name)
    return f"{APP}_P-{n}_R-{n}"


def _application() -> bytes:
    types = parameters = refs = shown = ""
    for n, (name, (attributes, value)) in enumerate(_PARAMETERS.items()):
        types += (
            f'<ParameterType Id="{APP}_PT-{n}" Name="T{n}"><TypeTime SizeInBit="24"'
            f' {attributes} minInclusive="1" maxInclusive="86400" /></ParameterType>'
        )
        parameters += (
            f'<Parameter Id="{APP}_P-{n}" Name="{name}" ParameterType="{APP}_PT-{n}"'
            f' Text="{name}" Value="{value}" />'
        )
    types += (
        f'<ParameterType Id="{APP}_PT-9" Name="N"><TypeNumber SizeInBit="8"'
        ' Type="unsignedInt" minInclusive="0" maxInclusive="100" /></ParameterType>'
    )
    parameters += (
        f'<Parameter Id="{APP}_P-9" Name="Dim" ParameterType="{APP}_PT-9" Text="Dim"'
        ' SuffixText="%" Value="50" />'
    )
    for name in (*_PARAMETERS, "Dim"):
        ref = _ref(name)
        refs += f'<ParameterRef Id="{ref}" RefId="{ref.rpartition("_")[0]}" />'
        shown += f'<ParameterRefRef RefId="{ref}" />'
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" ApplicationNumber="3" ApplicationVersion="1"
  ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Units"
  LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
  DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static><ParameterTypes>{types}</ParameterTypes><Parameters>{parameters}</Parameters>
<ParameterRefs>{refs}</ParameterRefs></Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="Main">
{shown}</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>""".encode()


@pytest.fixture
def server(tmp_path: Path) -> Any:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    app = parse_application_xml(_application(), "M-00FA")[0]
    node_id = project.add_device("P-1", "HP-1", "Timer", app)
    yield build_server(ctx), node_id
    project.close()


@pytest.mark.parametrize(
    ("name", "text", "unit", "shape"),
    [
        # Packed only when written to the device: the value counts seconds.
        ("Follow-up", "300 seconds (00:05:00 hh:mm:ss)", "seconds", "hh:mm:ss"),
        ("Delay", "1500 ms (01.500 ss.fff)", "ms", "ss.fff"),
        ("Hold", "240 seconds (00:04 hh:mm)", "seconds", "hh:mm"),
        ("Pulse", "5 seconds (00:05 mm:ss)", "seconds", "mm:ss"),
        ("Cycle", "5 minutes", "minutes", None),
        ("Steps", "15 x 100 ms", "x 100 ms", None),
    ],
)
async def test_a_time_says_what_its_value_counts(
    server: Any, name: str, text: str, unit: str, shape: str | None
) -> None:
    mcp, node_id = server
    async with Client(mcp) as client:
        data = await _data(
            client,
            "project_get_parameter",
            node_id=node_id,
            parameter_ref_id=_ref(name),
        )
    assert data["value"] == str(_PARAMETERS[name][1])
    assert data["value_text"] == text
    assert data["widget"]["unit"] == unit
    assert data["widget"].get("format") == shape


async def test_a_number_has_the_unit_shown_after_its_field(server: Any) -> None:
    mcp, node_id = server
    async with Client(mcp) as client:
        rows = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        compact = (
            await _data(
                client, "project_list_parameters", node_id=node_id, compact=True
            )
        )["items"]
    for row in (rows[-1], compact[-1]):
        assert (row["label"], row["value"], row["suffix"]) == ("Dim", "50", "%")
        assert "value_text" not in row
    # A time without one, and the short rows name the time as well.
    assert "suffix" not in rows[0]
    assert compact[0] == {
        "ref_id": _ref("Follow-up"),
        "label": "Follow-up",
        "value": "300",
        "value_text": "300 seconds (00:05:00 hh:mm:ss)",
    }


async def test_setting_a_time_tells_what_was_set(server: Any) -> None:
    mcp, node_id = server
    async with Client(mcp) as client:
        # Meant as five minutes, the value is five seconds.
        result = await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=_ref("Follow-up"),
            value="5",
        )
        assert result["value"] == "5"
        assert result["value_text"] == "5 seconds (00:00:05 hh:mm:ss)"
        found = await _data(
            client, "project_resolve_parameter", node_id=node_id, label="Follow-up"
        )
        assert found["value_text"] == result["value_text"]
        result = await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=_ref("Dim"),
            value="60",
        )
        assert "value_text" not in result
