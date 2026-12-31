"""Regular download images and live table evidence recover through the shared pipeline."""

from __future__ import annotations

from dataclasses import replace

import pytest
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import PropertyValueRead, PropertyValueResponse

from editor_gui.plugins.recover.tests.gira_gateway_recovery_support import ref, sample
from packages.recover.tests._fakes import FakeConnection
from xknxeditor.app.plugin_providers.gira_gateway_recovery import decode
from xknxeditor.dali.gira_gateway_model import (
    read_ecgs,
    read_effect,
    read_scene,
)
from xknxeditor.dali.profiles import GIRA_R3, GIRA_TW, GiraGatewayProfile
from xknxeditor.download import build_image
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters
from xknxeditor.recover.recover import search_again
from xknxeditor.recover.snapshot import devices_from_snapshot, snapshots_json

APP = "M-0008_A-C020-12-1234"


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
    "profile",
    [
        GIRA_TW,
        GIRA_R3,
        replace(GIRA_TW, manufacturer=0x0009),
        replace(GIRA_R3, manufacturer=0x001E, version=0x21),
    ],
    ids=["tw", "r3", "hager", "feller"],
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

    from editor_mcp.tests.server_support import _build_ctx
    from xknx import XKNX

    import xknxeditor.recover.recover as recover_module
    from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService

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
    from xknxeditor.app.plugins.recover.service import _search_hooks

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

    from editor_mcp.server import build_server
    from editor_mcp.tests.gira_gateway_support import data
    from fastmcp import Client

    from xknxeditor.app.gira_gateway import configuration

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
    # The gateway's own decoder only counts them.
    assert result.differences == ()
    assert result.unlocated_bytes == result.differing_bytes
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
