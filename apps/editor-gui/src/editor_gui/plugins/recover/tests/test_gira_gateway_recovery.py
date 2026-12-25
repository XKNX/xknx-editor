"""Regular download images and live table evidence recover through the shared pipeline."""

from __future__ import annotations

import pytest
from xknx.telegram.apci import PropertyValueRead, PropertyValueResponse

from editor_gui.plugin_providers.gira_gateway_recovery import decode
from packages.recover.tests._fakes import FakeConnection
from xknxeditor.dali.gira_gateway_model import (
    GiraGatewayEffectStep,
    GiraGatewayEffectValue,
    dimming_time,
    read_ecgs,
    read_effect,
    read_scene,
    set_effect,
    set_scene_member,
)
from xknxeditor.dali.profiles import GIRA_R3, GIRA_TW, HAGER_TW, GiraGatewayProfile
from xknxeditor.download import build_image
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters
from xknxeditor.recover.recover import search_again
from xknxeditor.recover.snapshot import devices_from_snapshot, snapshots_json

APP = "M-0008_A-C020-12-1234"


def program_id(profile: GiraGatewayProfile) -> str:
    return (
        f"M-{profile.manufacturer:04X}_A-{profile.application_number:04X}"
        f"-{profile.version:02X}-1234"
    )


def ref(number: int, profile: GiraGatewayProfile = GIRA_TW) -> str:
    return f"{program_id(profile)}_P-{number}_R-{number}"


def sample(
    *, gated: bool = False, profile: GiraGatewayProfile = GIRA_TW
) -> tuple[Application, dict[int, str]]:
    app_id = program_id(profile)
    manufacturer = f"M-{profile.manufacturer:04X}"

    def reference(n: int) -> str:
        return ref(n, profile)

    values = {
        65014: "4",
        65015: "47",
        737: "2147483649",
        65000: "16909060",
        65001: "4294967295",
        799: "0",
        798: "1",
        220: "305419896",
        224: "2309737967",
        228: "19",
        720: "5",
        721: "12",
        722: "258",
        723: "2026",
        1123: "1",
        2163: "1",
        1597: "8",
        2597: "8",
        1598: "1",
        2598: "2",
        26701: "8",
        26702: "8",
        27701: "1",
        27702: "1",
        501: str(0x123456),
        502: str(0xABCDEF),
        601: str(0x01000000),
        602: "0",
        1602: "1",
        65221: "1",
        65212: "1",
        65024: "1",
        65047: "1",
        65031: "2",
        65028: "1",
        65029: "1",
        65030: "12",
        65026: "0",
        65049: "5",
        1274: "0",
        2274: "0",
        101006: "123",
        101007: "5",
        101008: "127",
        101010: "456",
        101011: "7",
        101012: "93",
        65301: "1",
        65334: "1",
    }
    if not profile.tunable_white:
        values = {n: v for n, v in values.items() if n < 65100}
        values.update(
            {
                1597: "6",
                2597: "6",
                26701: "6",
                26702: "6",
                65026: "2",
                65048: "1",
                3163: "1",
                3597: "1",
                3274: "1",
                775: "4",
                776: "12",
                777: "45",
            }
        )
    values.update({1313 + i: str(v) for i, v in enumerate(dimming_time(0, 0, 30))})
    values.update(
        set_scene_member(
            values,
            1,
            34,
            included=True,
            brightness=110,
            kelvin=900,
            save_brightness=True,
            save_colour=profile.tunable_white,
            profile=profile,
        )
    )
    values.update(
        set_effect(
            values,
            1,
            [
                GiraGatewayEffectStep((GiraGatewayEffectValue(1, 81, 3700),)),
                GiraGatewayEffectStep((GiraGatewayEffectValue(34, 0, 900),)),
            ],
            profile=profile,
        )
    )
    controls = {
        401: "Lost name",
        1101: "Lost group name",
        1301: "0",
        1302: "0",
        1303: "5",
        28701: "0",
        28702: "0",
    }
    if gated:
        values.update({2123: "0", 2102: "73"})
        controls.update({716: "1"})
        if profile.tunable_white:
            controls.update({65225: "0", 65226: "0"})
    params = []
    for i, (n, value) in enumerate((values | controls).items()):
        kind = "T" if n in (401, 1101) else "N"
        if n in values:
            value = "0" if value != "0" else "1"
        memory = (
            '<Property ObjectIndex="0" PropertyId="78" Offset="0" BitOffset="0" />'
            if n == 720
            else (
                f'<Memory CodeSegment="{app_id}_AS-1000" Offset="{i * 4}" BitOffset="0" />'
                if n in values
                else ""
            )
        )
        params.append(
            f'<Parameter Id="{app_id}_P-{n}" Name="Field{n}" Text="Field {n}" ParameterType="{app_id}_PT-{kind}" Value="{value}" Access="None">{memory}</Parameter>'
        )
    refs = "".join(
        f'<ParameterRef Id="{reference(n)}" RefId="{app_id}_P-{n}" />'
        for n in values | controls
    )
    dynamic = []
    for n in values | (
        {n: "" for n in (716, 65225, 65226) if n in controls} if gated else {}
    ):
        node = f'<ParameterRefRef RefId="{reference(n)}" />'
        gate = None
        if gated:
            if 25700 <= n < 26700:
                gate = 65225 if profile.tunable_white else 716
            elif 700000 <= n < 710000:
                gate = 65226
            elif n == 2102:
                gate = 2123
        if gate is not None:
            node = f'<choose ParamRefId="{reference(gate)}"><when test="{0 if gate == 716 else 1}">{node}</when></choose>'
        dynamic.append(node)
    xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData><Manufacturer RefId="{manufacturer}"><ApplicationPrograms>
    <ApplicationProgram Id="{app_id}" ApplicationNumber="{profile.application_number}" ApplicationVersion="18" ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Sample" LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
    <Static><Code><AbsoluteSegment Id="{app_id}_AS-1000" Name="Data" Address="4096" Size="{4 * len(values)}" /></Code>
    <ParameterTypes><ParameterType Id="{app_id}_PT-N" Name="Number"><TypeNumber SizeInBit="32" Type="unsignedInt" minInclusive="0" maxInclusive="4294967295" /></ParameterType><ParameterType Id="{app_id}_PT-T" Name="Text"><TypeText SizeInBit="160" /></ParameterType></ParameterTypes>
    <Parameters>{"".join(params)}</Parameters><ParameterRefs>{refs}</ParameterRefs><Options DownloadInvisibleParameters="Background" /></Static>
    <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{app_id}_PB-1">{"".join(dynamic)}</ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
    return parse_application_xml(xml.encode(), manufacturer)[0], values


class Connection(FakeConnection):
    def _read_property(self, payload: PropertyValueRead) -> PropertyValueResponse:
        if payload.object_index == 7 and payload.property_id in (210, 211, 212, 214):
            size = {210: 3, 211: 4, 212: 6, 214: 1}[payload.property_id]
            data = self.properties[(7, payload.property_id)]
            start = (payload.start_index - 1) * size
            return PropertyValueResponse(
                object_index=7,
                property_id=payload.property_id,
                start_index=payload.start_index,
                count=payload.count,
                data=data[start : start + payload.count * size],
            )
        return super()._read_property(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("gated", [False, True])
@pytest.mark.parametrize(
    "profile", [GIRA_TW, GIRA_R3, HAGER_TW], ids=["tw", "r3", "hager"]
)
async def test_regular_image_to_programmer_to_recovery_and_snapshot(
    gated: bool,
    profile: GiraGatewayProfile,
    tmp_path,
    monkeypatch,
) -> None:
    app, values = sample(gated=gated, profile=profile)

    def reference(n: int) -> str:
        return ref(n, profile)

    ui = DynamicUI(app.program)
    ui.apply_parameter_values({reference(n): value for n, value in values.items()})
    if gated:
        ui.apply_parameter_values({reference(716): "0"})
        if profile.tunable_white:
            ui.apply_parameter_values({reference(65225): "1", reference(65226): "1"})
    image = build_image(app, ui=ui)
    connection = Connection(
        descriptor=0x07B0,
        object_types={0: 0, 1: 1, 2: 2, 3: 9, 4: 4, 5: 5, 6: 3, 7: 0xC351},
        memory={s.address: s.data for s in image.segments},
        properties={
            (6, 6): b"\x01",
            (6, 13): profile.app_info,
            (0, 78): bytes.fromhex("00000005"),
            (7, 210): bytes.fromhex("123456abcdef") + bytes(186),
            (7, 211): bytes.fromhex("01000000") + bytes(252),
            (7, 212): bytes.fromhex("000c010207ea"),
            (7, 214): bytes((int(values[26701]), int(values[26702]))) + bytes(62),
        },
    )
    from unittest.mock import AsyncMock

    from xknx import XKNX

    import xknxeditor.recover.recover as recover_module
    from editor_gui.plugins.mcp.tests.test_server import _build_ctx
    from editor_gui.plugins.recover.service import RecoverEntry, RecoverService

    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "recovered.xknx")
    xknx = XKNX()
    ctx.api.connection._xknx = xknx
    monkeypatch.setattr(recover_module, "connect", AsyncMock(return_value=connection))
    monkeypatch.setattr(type(xknx.management), "disconnect", AsyncMock())
    service = RecoverService(ctx.api)
    ctx.recover = service
    entry = RecoverEntry(
        address="1.1.8",
        mask_version=0x07B0,
        application=app,
        product_ref_id="P-1",
        hardware2program_ref_id="HP-1",
    )
    service.entries = [entry]
    await service._recover([entry])
    assert entry.error is None
    result = entry.recovered
    assert result is not None
    assert all(
        result.parameters.values[reference(n)] == v
        for n, v in values.items()
        if not gated or n != 2102
    )
    if gated:
        assert reference(2102) not in result.parameters.values
        assert f"{app.id}_P-2102" in result.parameters.unrecoverable
        if profile.tunable_white:
            assert result.parameters.values[reference(65225)] == "1"
            assert result.parameters.values[reference(65226)] == "1"
    assert result.parameters.values[reference(1303)] == "30"
    assert result.parameters.values[reference(28701)] == values[26701]
    assert f"{app.id}_P-401" in result.parameters.unrecoverable
    assert reference(401) not in result.parameters.values
    assert result.parameters.differing_bytes == 0
    assert not result.parameters.limited
    read = {
        int(k.rsplit("_P-", 1)[1].split("_", 1)[0]): v
        for k, v in result.parameters.values.items()
    }
    assert read_ecgs(read)[0].groups == (1,)
    if profile.tunable_white:
        assert read_scene(read, 1)[0].kelvin == 900
    else:
        assert read_scene(read, 1)[0].brightness == 110
        assert read[65026] == "2" and read[3274] == "1"
    assert read_effect(read, 1, profile=profile) == read_effect(
        values, 1, profile=profile
    )
    from editor_gui.plugins.recover.service import _search_hooks

    restored = devices_from_snapshot(snapshots_json([result]))[0]
    assert restored.parameters == result.parameters
    assert (
        search_again(
            restored, app, RecoveryEffort.FAST, **_search_hooks(app)
        ).parameters.values
        == result.parameters.values
    )
    assert {
        p.property_id for p in connection.requests if isinstance(p, PropertyValueRead)
    } >= {210, 211, 212, 214}

    from fastmcp import Client

    from editor_gui.gira_gateway import configuration
    from editor_gui.plugins.mcp.server import build_server
    from editor_gui.plugins.mcp.tests.test_gira_gateway import data

    cursor = ctx.api.project.cursor
    async with Client(build_server(ctx)) as client:
        added = await data(client, "recover_add_to_project")
        assert added["added"] == 1 and added["failed"] == 0
    device = ctx.api.project.find_device_by_address("1.1.8")
    assert device is not None
    recovered_values = configuration(device)
    assert all(
        recovered_values[n] == v for n, v in values.items() if not gated or n != 2102
    )
    assert device.encode_to_memory() == ui.encode_to_memory()
    assert ctx.api.project.undo()
    assert ctx.api.project.cursor == cursor
    assert ctx.api.project.find_device_by_address("1.1.8") is None


def test_cancelled_recovery_reports_partial_evidence() -> None:
    app, values = sample(gated=True)
    ui = DynamicUI(app.program)
    ui.apply_parameter_values({ref(n): value for n, value in values.items()})
    calls = 0

    def cancel() -> bool:
        nonlocal calls
        calls += 1
        return calls > 1

    result = recover_parameters(
        app, ui.encode_to_memory(), cancel=cancel, parameter_decoder=decode
    )
    assert calls == 2
    assert result.limited
    assert result.values
    assert result.unknown


def test_unreadable_memory_reports_loss_instead_of_default_values() -> None:
    app, values = sample()
    result = recover_parameters(app, {}, parameter_decoder=decode)
    assert ref(65015) not in result.values
    assert f"{APP}_P-65015" in result.not_found
    assert result.differing_bytes > 0
    assert len(result.unknown) >= len(values)


def test_linked_object_absent_from_configuration_is_a_difference() -> None:
    app, values = sample()
    ui = DynamicUI(app.program)
    ui.apply_parameter_values({ref(n): value for n, value in values.items()})
    result = recover_parameters(
        app, ui.encode_to_memory(), linked_objects={17}, parameter_decoder=decode
    )
    assert result.differing_bytes == 0
    assert result.differing_objects == 1
    assert not result.complete
