"""The requests of the ABB EnOcean Gateway EG/A 32.2.1 against a gateway that answers them."""

from __future__ import annotations

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.enocean import (
    NOT_USED,
    EnOceanGateway,
    device,
    examples,
    read_chip_id,
    read_device_info,
    read_table,
    received,
    signal_level,
    signal_quality,
)
from xknxeditor.vendor.ibus.model import IbusError, ParamValue

# The answers of ABB's simulations: the device information as the older simulation file has
# it, the ids and strengths of channels 1 and 2 as the tool simulates them.
DEVICE_INFO_ANSWERS = {
    (0, 0, 9): bytes((9, 1, 1, 0, 1, 1, 17, 2, 7, 14)),
    (0, 1, 3): bytes((3, 1, 0, 1, 1, 1, 17, 2, 7, 14)),
}
CHIP_ID_ANSWERS = {
    (9, 0, 4): bytes((8, 12, 13, 14, 22)),
    (9, 4, 4): bytes((8, 12, 13, 14, 23)),
    (9, 8, 4): bytes((8, 12, 13, 15, 22)),
    (9, 12, 4): bytes((8, 12, 15, 14, 22)),
    (9, 16, 4): bytes((8, 12, 13, 14, 22)),
    (9, 20, 4): bytes((18, 12, 13, 14, 22)),
}
STRENGTHS_OF_CHANNELS_1_AND_2 = bytes((65, 85, 76, 66, 95, 72, 0, 0, 0, 0))


def _chip_id(channel: int, slot: int) -> bytes:
    return bytes((0x01, 0x8A, channel, slot)) + bytes(6)


class FakeGateway:
    """Answers as the gateway does: object 4 runs resource table reads, object 5 holds the
    reception bits and the signal strengths."""

    def __init__(self) -> None:
        self.bits = bytearray(20)
        self.strengths = bytearray(160)
        self.answers = {
            (9, 4 * slot, 4): _chip_id(slot // 5, slot % 5) for slot in range(160)
        }
        self.answers |= DEVICE_INFO_ANSWERS
        self.writes: list[tuple[int, bytes]] = []
        self.reads: list[tuple[int, int, int, int]] = []
        self.command = 0
        self.parameters = bytes(10)
        self.result = bytes(10)
        self.refused: set[int] = set()

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> bytes:
        assert (object_index, start_index, verify) == (4, 1, False)
        assert count == (1 if property_id == 202 else len(data))
        self.writes.append((property_id, data))
        if property_id in self.refused:
            return b""
        if property_id == 201:
            self.command = data[0]
        elif property_id == 202:
            assert len(data) == 10 and not any(data[4:])
            self.parameters = data
        elif property_id == 203 and data == b"\x01" and self.command == 35:
            table, high, low, length = self.parameters[:4]
            self.result = self.answers[table, high << 8 | low, length]
        return data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        self.reads.append((object_index, property_id, count, start_index))
        if (object_index, property_id) == (4, 205):
            assert (count, start_index) == (1, 1)
            return self.result
        assert object_index == 5 and property_id in (211, 212) and count == 10
        source = self.bits if property_id == 211 else self.strengths
        return bytes(source[start_index - 1 : start_index - 1 + count])

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")

    def receive(self, channel: int, slot: int, strength: int, *, new: bool) -> None:
        self.strengths[5 * channel + slot] = strength
        if new:
            bit = 32 * slot + channel
            self.bits[bit // 8] |= 1 << (bit % 8)

    def table_reads(self) -> list[bytes]:
        return [data for pid, data in self.writes if pid == 202]


def _bus(fake: FakeGateway) -> Bus:
    return Bus(fake, interval=0)


def _gateway() -> EnOceanGateway:
    found = device(ABB, 0x0019, 0x10)
    assert isinstance(found, EnOceanGateway)
    return found


@pytest.mark.parametrize("manufacturer", [ABB, BUSCH_JAEGER])
@pytest.mark.parametrize("version", [0x10, 0x11, 0x20])
def test_device_matches_the_gateway(manufacturer: int, version: int) -> None:
    found = device(manufacturer, 0x0019, version)
    assert isinstance(found, EnOceanGateway)
    assert found.product.name == "EG/A 32.2.1" and found.channels == ()


@pytest.mark.parametrize(
    ("manufacturer", "number"),
    [(VIMAR, 0x0019), (0x0048, 0x0019), (ABB, 0x0018), (ABB, 0xA0BD)],
)
def test_device_refuses_other_applications(manufacturer: int, number: int) -> None:
    assert device(manufacturer, number, 0x10) is None


@pytest.mark.parametrize(
    ("strength", "level", "quality"),
    [
        (30, 5, 100.0),
        (40, 5, 100.0),
        (64, 5, 57.1),
        (65, 4, 55.4),
        (74, 4, 39.3),
        (75, 3, 37.5),
        (84, 3, 21.4),
        (85, 2, 19.6),
        (92, 2, 7.1),
        (93, 1, 5.4),
        (96, 1, 0.0),
        (120, 1, 0.0),
    ],
)
def test_signal_level_and_quality(strength: int, level: int, quality: float) -> None:
    assert signal_level(strength) == level
    assert signal_quality(strength) == quality


def test_reception_bits_are_slot_major() -> None:
    bits = bytearray(20)
    bits[0] = 0b1000
    bits[10] = 0b10000
    assert received(bytes(bits), 3, 0)
    # Slot 2 of channel 16 is the first bit of the second half.
    assert received(bytes(bits), 20, 2)
    assert not received(bytes(bits), 3, 1)


async def test_a_table_read_is_a_command_of_four_steps() -> None:
    fake = FakeGateway()
    assert await read_table(_bus(fake), 9, 636, 4) == _chip_id(31, 4)
    assert fake.writes == [
        (201, b"\x23"),
        (202, bytes((9, 2, 124, 4, 0, 0, 0, 0, 0, 0))),
        (203, b"\x01"),
    ]
    assert fake.reads == [(4, 205, 1, 1)]


@pytest.mark.parametrize(
    ("table", "offset", "length"),
    [(256, 0, 4), (-1, 0, 4), (9, -1, 4), (9, 0x10000, 4), (9, 0, 0), (9, 0, 11)],
)
async def test_a_table_read_checks_every_field_before_writing(
    table: int, offset: int, length: int
) -> None:
    fake = FakeGateway()
    with pytest.raises(ValueError, match="resource table"):
        await read_table(_bus(fake), table, offset, length)
    assert not fake.writes


@pytest.mark.parametrize("refused", [201, 202, 203])
async def test_a_refused_step_is_an_error(refused: int) -> None:
    fake = FakeGateway()
    fake.refused = {refused}
    with pytest.raises(IbusError, match="refused"):
        await read_table(_bus(fake), 0, 0, 9)
    assert not fake.reads


async def test_chip_ids_are_the_first_four_bytes_of_the_answer() -> None:
    fake = FakeGateway()
    fake.answers |= CHIP_ID_ANSWERS
    bus = _bus(fake)
    assert [await read_chip_id(bus, 0, slot) for slot in range(5)] == [
        "08 0C 0D 0E",
        "08 0C 0D 0E",
        "08 0C 0D 0F",
        "08 0C 0F 0E",
        "08 0C 0D 0E",
    ]
    assert await read_chip_id(bus, 1, 0) == "12 0C 0D 0E"


async def test_a_short_chip_id_is_an_error() -> None:
    fake = FakeGateway()
    fake.answers[9, 24, 4] = bytes((1, 2, 3))
    with pytest.raises(IbusError, match="id in slot 2 of channel 2"):
        await read_chip_id(_bus(fake), 1, 1)


async def test_device_information_is_read_as_the_tool_reads_it() -> None:
    fake = FakeGateway()
    # The second answer follows the first nine bytes.
    assert await read_device_info(_bus(fake)) == bytes(
        (1, 1, 0, 1, 1, 17, 2, 7, 14, 1, 0, 1)
    )
    assert fake.table_reads() == [
        bytes((0, 0, 0, 9, 0, 0, 0, 0, 0, 0)),
        bytes((0, 0, 1, 3, 0, 0, 0, 0, 0, 0)),
    ]
    state = await _gateway().read(_bus(fake), "device", 0)
    assert state.values["device"] == {
        "receive_channels": 1,
        "transmit_channels": 0,
        "nodes": 1,
        "configuration_valid": True,
        "last_download": "14-01-00 07:02:17",
        "objects": 1,
    }


async def test_shorter_device_information_leaves_zeros() -> None:
    fake = FakeGateway()
    fake.answers[0, 0, 9] = bytes((2, 5, 6))
    fake.answers[0, 1, 3] = bytes((1, 7))
    assert await read_device_info(_bus(fake)) == bytes((5, 6, 7)) + bytes(9)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (b"", bytes((3, 1, 0, 1))),
        (bytes((10,)) + bytes(9), bytes((3, 1, 0, 1))),
        (bytes((9,)) + bytes(9), bytes((4, 1, 0, 1, 1))),
    ],
)
async def test_device_information_that_does_not_fit_is_an_error(
    first: bytes, second: bytes
) -> None:
    fake = FakeGateway()
    fake.answers[0, 0, 9] = first
    fake.answers[0, 1, 3] = second
    with pytest.raises(IbusError, match="device information"):
        await read_device_info(_bus(fake))


async def test_channel_overview() -> None:
    fake = FakeGateway()
    fake.receive(0, 0, 65, new=False)
    fake.receive(0, 3, 50, new=False)
    fake.receive(8, 0, 50, new=False)
    fake.receive(8, 2, 0, new=True)
    fake.receive(17, 1, 90, new=True)
    fake.receive(17, 3, 80, new=True)
    fake.receive(17, 4, 45, new=False)
    fake.receive(31, 4, 0, new=True)
    state = await _gateway().read(_bus(fake), "channels", 0)
    rows = state.rows["channels"]
    assert [(r.key, r.label) for r in rows] == [(str(n), n + 1) for n in range(32)]
    assert dict(rows[0].cells) == {
        "received": False,
        "devices": 2,
        "signal": -50,
        "level": 5,
        "quality": 82.1,
    }
    # A new telegram without a strength: no older strength of another device beside it.
    assert dict(rows[8].cells) == {"received": True, "devices": 2}
    # The strongest of the devices just received, not the strongest of the channel.
    assert dict(rows[17].cells) == {
        "received": True,
        "devices": 3,
        "signal": -80,
        "level": 3,
        "quality": 28.6,
    }
    assert dict(rows[31].cells) == {"received": True, "devices": 1}
    assert dict(rows[5].cells) == {"received": False, "devices": 0}
    assert fake.reads == [(5, 211, 10, 1), (5, 211, 10, 11)] + [
        (5, 212, 10, 1 + 10 * n) for n in range(16)
    ]
    assert not fake.writes


async def test_channel_details_read_the_ids_of_slots_in_use() -> None:
    fake = FakeGateway()
    fake.receive(3, 0, 70, new=True)
    fake.receive(3, 2, 0, new=True)
    fake.receive(3, 4, 88, new=False)
    fake.receive(2, 1, 60, new=True)
    state = await _gateway().read(_bus(fake), "channel", 0, item=4)
    rows = state.rows["devices"]
    assert [(r.key, r.label) for r in rows] == [(str(n), n + 1) for n in range(5)]
    assert dict(rows[0].cells) == {
        "chip_id": "01 8A 03 00",
        "received": True,
        "signal": -70,
        "level": 4,
        "quality": 46.4,
    }
    assert dict(rows[1].cells) == {"chip_id": NOT_USED, "received": False}
    assert dict(rows[2].cells) == {"chip_id": "01 8A 03 02", "received": True}
    assert dict(rows[4].cells) == {
        "chip_id": "01 8A 03 04",
        "received": False,
        "signal": -88,
        "level": 2,
        "quality": 14.3,
    }
    assert fake.reads[:3] == [(5, 211, 10, 1), (5, 211, 10, 11), (5, 212, 10, 11)]
    assert fake.table_reads() == [
        bytes((9, 0, 60, 4)) + bytes(6),
        bytes((9, 0, 68, 4)) + bytes(6),
        bytes((9, 0, 76, 4)) + bytes(6),
    ]


async def test_channel_details_of_the_simulated_gateway() -> None:
    fake = FakeGateway()
    fake.answers |= CHIP_ID_ANSWERS
    fake.strengths[:10] = STRENGTHS_OF_CHANNELS_1_AND_2
    gateway = _gateway()
    first = (await gateway.read(_bus(fake), "channel", 0)).rows["devices"]
    assert [r.cells["chip_id"] for r in first] == [
        "08 0C 0D 0E",
        "08 0C 0D 0E",
        "08 0C 0D 0F",
        "08 0C 0F 0E",
        "08 0C 0D 0E",
    ]
    assert [r.cells["signal"] for r in first] == [-65, -85, -76, -66, -95]
    second = (await gateway.read(_bus(fake), "channel", 0, item=2)).rows["devices"]
    assert second[0].cells["chip_id"] == "12 0C 0D 0E"
    assert [r.cells["chip_id"] for r in second[1:]] == [NOT_USED] * 4


@pytest.mark.parametrize("item", [0, 33, 1.5, True])
async def test_channel_details_check_the_channel(item: ParamValue) -> None:
    fake = FakeGateway()
    with pytest.raises(ValueError, match="channel"):
        await _gateway().read(_bus(fake), "channel", 0, item=item)
    assert not fake.reads


async def test_a_short_reception_answer_is_an_error() -> None:
    fake = FakeGateway()
    fake.strengths = fake.strengths[:155]
    with pytest.raises(IbusError, match="property 212 from 151 with 5 bytes"):
        await _gateway().read(_bus(fake), "channels", 0)


async def test_pages_actions_and_channels_are_checked() -> None:
    gateway = _gateway()
    bus = _bus(FakeGateway())
    with pytest.raises(ValueError, match="Unknown page"):
        await gateway.read(bus, "nothing", 0)
    with pytest.raises(ValueError, match="channel"):
        await gateway.read(bus, "channels", 1)
    with pytest.raises(ValueError, match="Unknown action"):
        await gateway.run(bus, "channels", "anything", 0, {})


async def test_examples_read_every_page() -> None:
    (example,) = examples()
    assert isinstance(example, EnOceanGateway)
    assert [page.key for page in example.pages()] == ["channels", "channel", "device"]
    for page in example.pages():
        assert not page.actions
        await example.read(_bus(FakeGateway()), page.key, 0)
