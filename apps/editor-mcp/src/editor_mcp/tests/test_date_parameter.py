"""A date parameter stores the years 1990 to 2089: any other is refused, as in the window."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import (
    _build_ctx,  # pyright: ignore[reportPrivateUsage]
    _data,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.prod.application import parse_application_xml

_APP = "M-00FA_A-0014-01-0000"
_DATE = f"{_APP}_P-1_R-1"
_XML = f"""<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{_APP}" ApplicationNumber="20" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Date"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes><ParameterType Id="{_APP}_PT-D" Name="D"><TypeDate Encoding="DPT 11" /></ParameterType></ParameterTypes>
<Parameters><Parameter Id="{_APP}_P-1" Name="Start" ParameterType="{_APP}_PT-D" Text="Start" Value="2026-12-24" /></Parameters>
<ParameterRefs><ParameterRef Id="{_DATE}" RefId="{_APP}_P-1" /></ParameterRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="General">
<ParameterRefRef RefId="{_DATE}" /></ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""


async def test_a_date_that_cannot_be_stored_is_refused(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    application = parse_application_xml(_XML.encode(), "M-00FA")[0]
    node_id = project.add_device("P-1", "HP-1", "Clock", application, address=5)
    assert node_id is not None
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    edit = {"node_id": node_id, "parameter_ref_id": _DATE, "value": "2090-01-15"}
    revision = project.project_revision
    async with Client(build_server(ctx)) as client:
        refusal = "outside 1990-01-01..2089-12-31"
        with pytest.raises(ToolError, match=re.escape(refusal)):
            await client.call_tool("project_set_parameter", edit)
        batch = await _data(
            client,
            "project_batch",
            operations=[{"op": "set_parameter", "params": edit}],
        )
        assert refusal in str(batch)
        assert project.project_revision == revision
        await client.call_tool("project_set_parameter", {**edit, "value": "2089-12-31"})
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    assert device.get_param_value(_DATE) == "2089-12-31"
