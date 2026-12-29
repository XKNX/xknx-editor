"""Reading a parameter-backed DALI gateway with Block Bus Writes on (``--no-bus-writes``), as
"Read DALI Bus" does. The telegrams go through a real ``XKNX`` to a simulated device."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from xknx.telegram.apci import PropertyValueRead

from xknxeditor.app.plugins.connection.write_guard import BusWritesBlocked
from xknxeditor.app.plugins.project.tests.online_runner_ends_support import (
    _Connection,
    _Device,
)
from xknxeditor.app.programming_dali import run_gira_dali_operation
from xknxeditor.dali.gira_gateway import GiraGateway, GiraGatewayBusState
from xknxeditor.dali.profiles import (
    GIRA_TW,
    GiraGatewayProfile,
)

_APPLICATION, _DALI = 6, 7


def _gateway(connection: _Connection, profile: GiraGatewayProfile) -> _Device:
    """A commissioned gateway with ECG 1 in group 3."""
    device = connection.device
    model = device.model
    model.object_types = {0: 0, 1: 1, 2: 2, 3: 9, 4: 4, 5: 5}
    model.object_types |= {_APPLICATION: 3, _DALI: profile.object_type}
    model.properties |= {
        (_APPLICATION, 6): b"\x01",
        (_APPLICATION, 13): profile.app_info,
        (_DALI, 209): bytes(profile.command_size),
        (_DALI, 210): bytes.fromhex("123456") + bytes(63 * 3),
        (_DALI, 211): (1 << 2).to_bytes(4, "little") + bytes(63 * 4),
        (_DALI, 212): bytes.fromhex("000c010207ea"),
        (_DALI, 214): b"\x08" + bytes(63),
    }
    for pid, size in ((210, 3), (211, 4), (214, 1)):
        model.property_element_sizes[_DALI, pid] = size
    return device


@pytest.mark.parametrize(
    "profile",
    [GIRA_TW, replace(GIRA_TW, manufacturer=9)],
    ids=["gira", "hager"],
)
async def test_reading_sends_only_reads_while_a_command_is_refused(
    profile: GiraGatewayProfile,
) -> None:
    connection = _Connection(asyncio.get_running_loop())
    connection.blocked = True
    device = _gateway(connection, profile)
    assert connection.xknx is not None

    async def read(programmer: Any) -> tuple[GiraGatewayBusState, bytes]:
        gateway = GiraGateway(programmer, profile=profile, poll_interval=0)
        state = await gateway.scan()
        scanned = {
            f.payload.property_id
            for f in device.frames
            if isinstance(f.payload, PropertyValueRead)
            and f.payload.object_index == _DALI
        }
        # The state of the last command is not among them, though a plain read gives it too.
        assert {210, 211, 212, 214} <= scanned and 209 not in scanned
        idle = await programmer.read_property(state.object_index, 209)
        with pytest.raises(BusWritesBlocked):
            await gateway.switch(1, True)
        return state, idle

    state, idle = await run_gira_dali_operation(connection.xknx, "1.1.5", None, read)
    assert state.project_id.hex() == "000c010207ea"
    assert state.ecgs[0].long_address == 0x123456
    assert state.ecgs[0].groups == (3,)
    assert idle == bytes(profile.command_size)
    assert device.writes == []
