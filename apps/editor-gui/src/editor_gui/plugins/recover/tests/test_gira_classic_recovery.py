"""Absolute memory images restored through the regular recovery service."""

from unittest.mock import AsyncMock

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.gira_gateway_support import data
from editor_mcp.tests.server_support import _build_ctx
from fastmcp import Client
from xknx import XKNX
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import MemoryWrite, PropertyValueWrite

from packages.recover.tests._fakes import FakeConnection
from xknxeditor.app.gira_gateway import configuration
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.dali.gira_gateway_model import dimming_time
from xknxeditor.dali.profiles import GIRA_CLASSIC
from xknxeditor.download import build_image
from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

APP = "M-0008_A-C00C-13-1234"


def ref(number: int) -> str:
    return f"{APP}_P-{number}_R-{number}"


def sample():
    values = {
        721: "19",
        722: "4097",
        723: "2026",
        737: "16777344",
        1123: "1",
        32123: "1",
        501: "1193046",
        564: "11259375",
        601: "16777344",
        664: "128",
        1610: "111",
        1641: "173",
        1609: "16777344",
        1642: "128",
        **{n * 1000 + 602: "1" if n == 1 else "0" for n in range(1, 17)},
        **{1313 + i: str(v) for i, v in enumerate(dimming_time(0, 0, 30))},
    }
    controls = {
        401: "Lost gear name",
        1101: "Lost group name",
        741: "1",
        1301: "0",
        1302: "0",
        1303: "5",
    }
    parameters = []
    refs = []
    visible = []
    for i, (n, value) in enumerate((values | controls).items()):
        kind = "Text" if n in (401, 1101) else "Number"
        memory = (
            f'<Memory CodeSegment="{APP}_AS-43FF" Offset="{i * 4}" BitOffset="0" />'
            if n in values
            else ""
        )
        default = "0" if n in values else value
        parameters.append(
            f'<Parameter Id="{APP}_P-{n}" Name="Field{n}" Text="Field {n}" ParameterType="{APP}_PT-{kind}" Value="{default}" Access="None">{memory}</Parameter>'
        )
        refs.append(f'<ParameterRef Id="{ref(n)}" RefId="{APP}_P-{n}" />')
        visible.append(f'<ParameterRefRef RefId="{ref(n)}" />')
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="M-0008"><ApplicationPrograms>
    <ApplicationProgram Id="{APP}" ApplicationNumber="49164" ApplicationVersion="19" ProgramType="ApplicationProgram" MaskVersion="MV-0705" Name="Sample Gateway" LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
    <Static><Code><AbsoluteSegment Id="{APP}_AS-43FF" Name="Configuration" Address="17407" Size="{4 * len(values)}" /></Code>
    <ParameterTypes><ParameterType Id="{APP}_PT-Number" Name="Number"><TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" /></ParameterType><ParameterType Id="{APP}_PT-Text" Name="Text"><TypeText SizeInBit="160" /></ParameterType></ParameterTypes>
    <Parameters>{"".join(parameters)}</Parameters><ParameterRefs>{"".join(refs)}</ParameterRefs><Options DownloadInvisibleParameters="Background" /></Static>
    <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1">{"".join(visible)}</ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    return parse_application_xml(xml.encode(), "M-0008")[0], values


@pytest.mark.asyncio
async def test_regular_image_to_fake_device_to_service_and_mcp(tmp_path, monkeypatch):
    import xknxeditor.recover.recover as recover_module

    app, values = sample()
    ui = DynamicUI(app.program)
    ui.apply_parameter_values({ref(n): v for n, v in values.items()})
    image = build_image(app, ui=ui)
    connection = FakeConnection(
        descriptor=0x0705,
        object_types={0: 0, 1: 1, 2: 2, 3: 3},
        memory={s.address: s.data for s in image.segments},
        properties={(3, 6): b"\x01", (3, 13): GIRA_CLASSIC.app_info},
    )
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "recovered.xknx")
    xknx = XKNX()
    xknx.current_address = IndividualAddress("1.1.250")
    ctx.api.connection._xknx = xknx
    monkeypatch.setattr(recover_module, "connect", AsyncMock(return_value=connection))
    monkeypatch.setattr(type(xknx.management), "disconnect", AsyncMock())
    service = RecoverService(ctx.api)
    ctx.recover = service
    entry = RecoverEntry(
        address="1.1.8",
        mask_version=0x0705,
        application=app,
        product_ref_id="P-1",
        hardware2program_ref_id="HP-1",
    )
    service.entries = [entry]
    await service._recover([entry])
    assert entry.error is None
    result = entry.recovered
    assert result is not None
    assert {
        ref(n): v for n, v in values.items()
    }.items() <= result.parameters.values.items()
    assert result.parameters.values[ref(1303)] == "30"
    assert result.parameters.values[ref(741)] == "0"
    assert {f"{APP}_P-401", f"{APP}_P-1101"} <= set(result.parameters.unrecoverable)
    assert not result.parameters.differing_bytes and not result.parameters.limited
    assert not any(
        isinstance(p, (MemoryWrite, PropertyValueWrite)) for p in connection.requests
    )
    async with Client(build_server(ctx)) as client:
        added = await data(client, "recover_add_to_project")
        assert added["added"] == 1 and not added["failed"]
    device = ctx.api.project.find_device_by_address("1.1.8")
    assert device is not None
    assert values.items() <= configuration(device).items()
    assert device.encode_to_memory() == ui.encode_to_memory()
    assert ctx.api.project.undo()
    assert ctx.api.project.find_device_by_address("1.1.8") is None
