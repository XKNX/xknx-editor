"""Classic gateway configuration and property frames on an in-memory connection."""

import asyncio
from collections import deque
from dataclasses import replace

import pytest
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
)

from packages.recover.tests._fakes import FakeConnection
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_classic_model import (
    calculated_parameters,
    reconstructed_parameters,
)
from xknxeditor.dali.gira_gateway import GiraGateway, GiraGatewaySelectionTest
from xknxeditor.dali.gira_gateway_model import (
    GiraGatewayEcg,
    GiraGatewaySceneValue,
    configure_ecg,
    read_ecgs,
    read_scene,
    set_scene_member,
)
from xknxeditor.dali.gira_xml import (
    GatewayXml,
    ObjectAssociation,
    for_profile,
    parse,
    serialize,
)
from xknxeditor.dali.profiles import (
    GIRA_CLASSIC,
    GIRA_R3,
    GIRA_TW,
    gira_gateway_profile,
)
from xknxeditor.download import DeviceProgrammer


class ClassicConnection(FakeConnection):
    def __init__(self, states=()):
        super().__init__(
            descriptor=0x0705,
            properties={(3, 6): b"\x01", (3, 13): bytes.fromhex("0008c00c13")},
        )
        self.states = deque(states)
        self.tables = {
            210: bytes.fromhex("123456") + bytes(189),
            211: bytes.fromhex("01000080") + bytes(252),
            212: b"123456",
        }
        self.writes = []

    async def request(self, payload, expected=None):
        if isinstance(payload, PropertyValueWrite):
            self.requests.append(payload)
            self.writes.append(payload)
            return self.response(payload, payload.data)
        return await super().request(payload, expected)

    async def send_data(self, payload, wait_for_ack=True):
        assert isinstance(payload, PropertyValueWrite)
        self.requests.append(payload)
        self.writes.append(payload)

    @staticmethod
    def response(payload, data):
        return Telegram(
            destination_address=IndividualAddress("1.1.8"),
            payload=PropertyValueResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                start_index=payload.start_index,
                count=payload.count,
                data=data,
            ),
        )

    def _read_property(self, payload):
        if payload.property_id in (6, 13):
            assert payload.object_index == 3
            return super()._read_property(payload)
        assert payload.object_index == 5
        if payload.property_id == 209:
            data = self.states.popleft() if self.states else bytes(3)
        else:
            size = {210: 3, 211: 4, 212: 6}[payload.property_id]
            data = self.tables[payload.property_id][
                (payload.start_index - 1) * size : (
                    payload.start_index - 1 + payload.count
                )
                * size
            ]
        return self.response(payload, data).payload


def gateway(connection):
    return GiraGateway(
        DeviceProgrammer(connection), profile=GIRA_CLASSIC, poll_interval=0
    )


def test_classic_profile_and_independent_assignment_storage():
    assert gira_gateway_profile("M-0008_A-C00C-13-1234-O000A") == GIRA_CLASSIC
    assert GIRA_CLASSIC.mask_version == 0x0705 and GIRA_CLASSIC.command_size == 3
    assert GIRA_CLASSIC.help_files == {
        "en": "KnxDaliGateway_0409.chm",
        "de": "KnxDaliGateway_0407.chm",
        "fr": "KnxDaliGateway_040C.chm",
    }
    values = {1123: "1", 32123: "1", 401: "Desk", 501: "1193046", 601: "16777344"}
    ecg = read_ecgs(values, profile=GIRA_CLASSIC)[0]
    assert ecg == GiraGatewayEcg(
        1,
        name="Desk",
        long_address=0x123456,
        groups=(1, 32),
        assigned=True,
        device_type=255,
        found_type=255,
    )
    assert configure_ecg(values, ecg, profile=GIRA_CLASSIC) == {
        401: "Desk",
        501: "1193046",
        601: "16777344",
    }
    assert (
        configure_ecg(values, replace(ecg, assigned=False), profile=GIRA_CLASSIC)[601]
        == "0"
    )
    with pytest.raises(ValueError, match="Create"):
        configure_ecg(values, replace(ecg, groups=(2,)), profile=GIRA_CLASSIC)


def test_classic_derived_flags_fades_and_channel_cleanup():
    values = {
        1123: "1",
        32123: "0",
        737: "16777344",
        742: "1",
        601: "16777344",
        1301: "0",
        1302: "0",
        1303: "30",
        1313: "256",
        1314: "3",
        1315: "135",
        1609: "16777344",
        1642: "128",
        727: "0",
        739: "1",
        740: "1",
    }
    updates = calculated_parameters(values, {32123, 1303, 727})
    assert updates.items() >= {
        737: "16777216",
        742: "0",
        601: "16777216",
        1313: "512",
        1314: "1",
        1315: "135",
        1609: "16777216",
        1642: "0",
        739: "0",
        740: "0",
    }.items() - {(1315, "135")}
    assert reconstructed_parameters({1313: "512", 1314: "1", 1315: "135"}) == {
        1301: "0",
        1302: "0",
        1303: "30",
    }


def test_scene_banks_and_xml_direction():
    values = {1602: "1", 32123: "1"}
    values.update(
        set_scene_member(
            values,
            1,
            32,
            included=True,
            brightness=173,
            save_brightness=True,
            profile=GIRA_CLASSIC,
        )
    )
    assert values[1609] == values[1642] == "128" and values[1641] == "173"
    assert read_scene(values, 1) == (GiraGatewaySceneValue(32, 173, 2700, True, False),)
    for channel, brightness in ((33, 1), (1, 174)):
        with pytest.raises(ValueError):
            set_scene_member(
                values,
                1,
                channel,
                included=True,
                brightness=brightness,
                profile=GIRA_CLASSIC,
            )
    doc = GatewayXml(
        0xC00C,
        0x12,
        8,
        {"Group32": {32123: "1"}},
        (ObjectAssociation(207, 4, ("1/0/1",)), ObjectAssociation(208, 4, ("1/0/2",))),
    )
    upgraded = for_profile(parse(serialize(doc)), GIRA_CLASSIC)
    assert upgraded == replace(doc, version=0x13)
    assert for_profile(upgraded, GIRA_R3).objects[1].number == 1505
    for invalid in (
        replace(doc, version=20),
        replace(doc, application=0xC00D),
        replace(doc, application=0xC020),
        replace(doc, manufacturer=9),
    ):
        with pytest.raises(ValueError, match="does not match"):
            for_profile(invalid, GIRA_CLASSIC)
    assert (
        GIRA_R3.scene_brightness_maximum == GIRA_CLASSIC.scene_brightness_maximum == 173
    )
    assert GIRA_TW.scene_brightness_maximum == 254


@pytest.mark.asyncio
async def test_fixed_objects_table_batches_and_no_type_table():
    c = ClassicConnection()
    state = await gateway(c).scan()
    assert state.object_index == 5 and state.project_id == b"123456"
    assert state.ecgs[0].long_address == 0x123456 and state.ecgs[0].groups == (1, 32)
    assert all(e.device_type == e.found_type == 255 for e in state.ecgs)
    assert not c.writes
    reads = [p for p in c.requests if isinstance(p, PropertyValueRead)]
    assert {p.property_id for p in reads} == {6, 13, 210, 211, 212}
    assert [(p.start_index, p.count) for p in reads if p.property_id == 210] == [
        (n, min(3, 65 - n)) for n in range(1, 65, 3)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["mask", "application", "run_state", "width"])
async def test_classic_identity_and_command_size_fail_before_writes(failure):
    c = ClassicConnection()
    if failure == "mask":
        c.descriptor = 0x07B0
    if failure == "application":
        c.properties[3, 13] = GIRA_R3.app_info
    if failure == "run_state":
        c.properties[3, 6] = b"\x00"
    if failure == "width":
        c.states.append(bytes(5))
    with pytest.raises(DaliCommissioningError):
        await gateway(c).switch(1, True)
    assert not c.writes


@pytest.mark.asyncio
async def test_classic_commissioning_test_and_scene_frames():
    c = ClassicConnection([bytes(3), bytes((1, 3, 2)), bytes(3)])
    g = gateway(c)
    progress = []
    await g.search(progress=lambda *v: progress.append(v))
    assert progress == [(3, 2), (0, 0)]
    c.states.extend([bytes(3), bytes(3), bytes((3, 1, 1))])
    await g.program([GiraGatewayEcg(1, groups=(1, 32))], addresses=False)
    await g.switch(255, True)
    await g.brightness(64, 173)
    await g.switch_group(32, False)
    await g.group_brightness(32, 89)
    await g.relative_dim(32, up=True, start=True)
    await g.recall_scene(16)
    await g.write_scene(16, [GiraGatewaySceneValue(32, 111, 2700, False, False)])
    await g.close_test()
    assert [(p.property_id, p.start_index, p.data) for p in c.writes] == [
        (209, 1, bytes((1, 0, 0))),
        (211, 1, bytes.fromhex("01000080")),
        (209, 1, bytes((3, 1, 0))),
        (209, 1, bytes((255, 0, 0))),
        *[
            (209, 1, bytes(v))
            for v in (
                (10, 255, 1),
                (12, 64, 173),
                (20, 32, 0),
                (22, 32, 89),
                (24, 32, 9),
                (30, 16, 0),
                (31, 16, 1),
                (32, 32, 111),
                (31, 16, 0),
                (24, 32, 8),
            )
        ],
    ]
    c.states.extend([bytes(3), bytes((23, 32, 100)), bytes(3)])
    assert (await g.read_scene([GiraGatewaySceneValue(32, 111, 2700, True, False)]))[
        0
    ].brightness == 100
    await g.clear_groups()
    assert [(p.start_index, p.count, p.data) for p in c.writes if p.property_id == 211][
        -32:
    ] == [(n, 2, bytes(8)) for n in range(1, 65, 2)]


@pytest.mark.asyncio
async def test_classic_selection_watchdog_cleanup_and_rejected_capabilities():
    c = ClassicConnection()
    g = gateway(c)
    for operation in (
        g.program([GiraGatewayEcg(1)], addresses=True),
        g.search(compatibility=True),
        g.search(partial=True),
        g.reset(),
        g.effect(1, start=True),
        g.colour_temperature(1, 3000),
        g.selected([1], function=3, data=1),
    ):
        with pytest.raises(ValueError):
            await operation
    assert not c.requests
    session = GiraGatewaySelectionTest(profile=GIRA_CLASSIC)
    with pytest.raises(ValueError):
        session.select([1], function=3, data=1)
    session.select([1, 64], function=2, data=3)
    task = asyncio.create_task(session.run(g, tick=0.001, watchdog=0.001))
    async with asyncio.timeout(1):
        while not any(p.property_id == 209 for p in c.writes):
            await asyncio.sleep(0.001)
        session.stop()
        await task
    assert c.writes[0].property_id == 213
    assert c.writes[0].data == bytes.fromhex("02010000000000008003")
    assert c.writes[-1].data == bytes.fromhex("01010000000000008000")
    assert session.finished and not session.error


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["search", "groups", "scene"])
async def test_classic_failed_transactions_close_the_three_byte_command(operation):
    c = ClassicConnection()
    g = gateway(c)
    if operation == "search":
        c.states.extend([bytes(3), bytes((100, 0, 0))])
        pending = g.search()
        closing = bytes((255, 0, 0))
    elif operation == "groups":
        c.states.extend([bytes(3), bytes(3), bytes((3, 1, 2))])
        pending = g.program([GiraGatewayEcg(1, groups=(1,))], addresses=False)
        closing = bytes((255, 0, 0))
    else:
        c.states.extend([bytes(3), bytes((100, 0, 0))])
        pending = g.write_scene(1, [GiraGatewaySceneValue(1, 173, 2700, False, False)])
        closing = bytes((31, 1, 0))
    with pytest.raises(DaliCommissioningError):
        await pending
    assert c.writes[-1].property_id == 209 and c.writes[-1].data == closing


@pytest.mark.asyncio
async def test_classic_live_status_uses_response_value_bytes():
    c = ClassicConnection(
        [
            bytes(3),
            bytes((14, 64, 5)),
            bytes(3),
            bytes(3),
            bytes((13, 64, 173)),
            bytes(3),
        ]
    )
    assert await gateway(c).read_status(64) == {"status": 5, "brightness": 173}
