"""ABB EnOcean Gateway EG/A 32.2.1: 32 channels with up to five EnOcean devices each.

Object 5 holds the reception of the 160 device slots: property 211 one bit per slot (slot 0
of every channel first, the lowest bit first), property 212 one byte per slot (the five of
channel 0 first), the strength of the last telegram received in -dBm, 0 for none.

Device data are read from resource tables of object 4: the read command 35 into property 201,
the table, the offset (high, low) and the length into the ten bytes of property 202, the start
into property 203. Property 205 then holds the answer: the length and the data for the device
information, the data alone for an EnOcean id.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Column,
    Device,
    Edits,
    Field,
    IbusError,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Product,
    Row,
    Table,
    Value,
    Values,
)

NUMBER = 0x0019
CHANNEL_COUNT = 32
SLOT_COUNT = 5

_COMMAND_OBJECT = 4
_READ_COMMAND, _PARAMETERS, _START, _RESULT = 201, 202, 203, 205
_READ_ITEM = 35
_RECEPTION_OBJECT = 5
_RECEIVED, _STRENGTH = 211, 212
_BLOCK = 10
_DEVICE_INFO_TABLE, _CHIP_ID_TABLE = 0, 9
_DEVICE_INFO_SIZE = 12
_CHIP_ID_SIZE = 4
# The two reads of the device information (offset, length); the second answer is placed after
# the first.
_DEVICE_INFO_PARTS = ((0, 9), (1, 3))

NOT_USED = Label("Not used")


async def read_table(bus: Bus, table: int, offset: int, length: int) -> bytes:
    """The answer to a read of ``length`` bytes from ``offset`` of a resource table."""
    if not (0 <= table <= 0xFF and 0 <= offset <= 0xFFFF and 1 <= length <= _BLOCK):
        raise ValueError("Invalid read of a resource table")
    parameters = bytes((table, offset >> 8, offset & 0xFF, length)) + bytes(_BLOCK - 4)
    await bus.write(_COMMAND_OBJECT, _READ_COMMAND, bytes((_READ_ITEM,)))
    # The parameters are one element of ten bytes.
    await bus.write(_COMMAND_OBJECT, _PARAMETERS, parameters, count=1)
    await bus.write(_COMMAND_OBJECT, _START, b"\x01")
    return await bus.read(_COMMAND_OBJECT, _RESULT)


async def read_device_info(bus: Bus) -> bytes:
    """The twelve bytes of the device information, each answer after the one before."""
    info = bytearray(_DEVICE_INFO_SIZE)
    filled = 0
    for offset, length in _DEVICE_INFO_PARTS:
        answer = await read_table(bus, _DEVICE_INFO_TABLE, offset, length)
        count = answer[0] if answer else -1
        if not 0 <= count < len(answer) or filled + count > _DEVICE_INFO_SIZE:
            raise IbusError(
                "The EnOcean gateway did not answer the read of its device information"
            )
        info[filled : filled + count] = answer[1 : 1 + count]
        filled += count
    return bytes(info)


async def read_chip_id(bus: Bus, channel: int, slot: int) -> str:
    """The EnOcean id of the device in a slot, in hexadecimal."""
    offset = (SLOT_COUNT * channel + slot) * _CHIP_ID_SIZE
    answer = await read_table(bus, _CHIP_ID_TABLE, offset, _CHIP_ID_SIZE)
    if len(answer) < _CHIP_ID_SIZE:
        raise IbusError(
            f"The EnOcean gateway did not answer the read of the id in slot {slot + 1} "
            f"of channel {channel + 1}"
        )
    return " ".join(f"{octet:02X}" for octet in answer[:_CHIP_ID_SIZE])


async def _block(bus: Bus, property_id: int, start: int) -> bytes:
    answer = await bus.read(_RECEPTION_OBJECT, property_id, count=_BLOCK, start=start)
    if len(answer) != _BLOCK:
        raise IbusError(
            f"The EnOcean gateway answered property {property_id} from {start} with "
            f"{len(answer)} bytes"
        )
    return answer


async def read_received(bus: Bus) -> bytes:
    """The reception bits of all slots."""
    return await _block(bus, _RECEIVED, 1) + await _block(bus, _RECEIVED, 1 + _BLOCK)


def received(bits: bytes, channel: int, slot: int) -> bool:
    bit = slot * CHANNEL_COUNT + channel
    return bool(bits[bit // 8] >> (bit % 8) & 1)


async def read_strengths(bus: Bus, channels: Sequence[int]) -> dict[int, bytes]:
    """The signal strengths of the slots of ``channels``; each read holds two channels."""
    found: dict[int, bytes] = {}
    for pair in sorted({channel // 2 for channel in channels}):
        block = await _block(bus, _STRENGTH, 1 + pair * _BLOCK)
        for channel in (2 * pair, 2 * pair + 1):
            found[channel] = block[
                (channel % 2) * SLOT_COUNT : (channel % 2 + 1) * SLOT_COUNT
            ]
    return found


def signal_level(strength: int) -> int:
    """The level from 1 to 5 of a strength in -dBm."""
    for level, weakest in ((5, 64), (4, 74), (3, 84), (2, 92)):
        if strength <= weakest:
            return level
    return 1


def signal_quality(strength: int) -> float:
    """The strength as a share of the range from -96 dBm (0 %) to -40 dBm (100 %)."""
    return round(min(100.0, max(0.0, 100 + 100 * (40 - strength) / 56)), 1)


def _signal(strength: int) -> dict[str, Value]:
    if not strength:
        return {}
    return {
        "signal": -strength,
        "level": signal_level(strength),
        "quality": signal_quality(strength),
    }


_CHANNEL = Param("channel", "Channel", minimum=1, maximum=CHANNEL_COUNT, default=1)
_SIGNAL_COLUMNS = (
    Column("signal", "Signal Strength", "dBm"),
    Column("level", "Signal Level"),
    Column("quality", "Signal Quality", "%"),
)

OVERVIEW_PAGE = Page(
    "channels",
    "Channel Overview",
    (
        Table(
            "channels",
            "Channels",
            (
                Column("received", "Received"),
                Column("devices", "Devices"),
                *_SIGNAL_COLUMNS,
            ),
        ),
    ),
)

CHANNEL_PAGE = Page(
    "channel",
    "Channel Details",
    (
        Table(
            "devices",
            "Devices",
            (
                Column("chip_id", "Chip ID"),
                Column("received", "Received"),
                *_SIGNAL_COLUMNS,
            ),
        ),
    ),
    item=_CHANNEL,
)

DEVICE_PAGE = Page(
    "device",
    "Device Information",
    (
        Values(
            "device",
            "Device Information",
            (
                Field("receive_channels", "Receive Channels"),
                Field("transmit_channels", "Transmit Channels"),
                Field("nodes", "Device Nodes"),
                Field("configuration_valid", "Configuration Valid"),
                Field("last_download", "Last Configuration Download"),
                Field("objects", "Communication Objects"),
            ),
        ),
    ),
)


async def read_overview(bus: Bus) -> PageState:
    bits = await read_received(bus)
    strengths = await read_strengths(bus, range(CHANNEL_COUNT))
    rows: list[Row] = []
    for channel in range(CHANNEL_COUNT):
        slots = [
            (received(bits, channel, slot), strengths[channel][slot])
            for slot in range(SLOT_COUNT)
        ]
        cells: dict[str, Value] = {
            "received": any(new for new, _ in slots),
            "devices": sum(1 for new, strength in slots if new or strength),
        }
        # The strongest signal of the devices just received, else of all of the channel.
        shown = [strength for new, strength in slots if new] or [
            strength for _, strength in slots
        ]
        heard = [strength for strength in shown if strength]
        if heard:
            cells |= _signal(min(heard))
        rows.append(Row(str(channel), channel + 1, cells))
    return PageState(rows={"channels": rows})


async def read_channel(bus: Bus, channel: int) -> PageState:
    bits = await read_received(bus)
    strengths = (await read_strengths(bus, (channel,)))[channel]
    rows: list[Row] = []
    for slot in range(SLOT_COUNT):
        new, strength = received(bits, channel, slot), strengths[slot]
        cells: dict[str, Value] = {
            "chip_id": await read_chip_id(bus, channel, slot)
            if new or strength
            else NOT_USED,
            "received": new,
        }
        cells |= _signal(strength)
        rows.append(Row(str(slot), slot + 1, cells))
    return PageState(rows={"devices": rows})


async def read_device(bus: Bus) -> PageState:
    info = await read_device_info(bus)
    return PageState(
        values={
            "device": {
                "receive_channels": info[1],
                "transmit_channels": info[2],
                "nodes": info[3],
                "configuration_valid": info[4] == 1,
                "last_download": "{:02d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(
                    *info[8:11], info[7], info[6], info[5]
                ),
                "objects": info[11],
            }
        }
    )


class EnOceanGateway(Device):
    def pages(self) -> tuple[Page, ...]:
        return (OVERVIEW_PAGE, CHANNEL_PAGE, DEVICE_PAGE)

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        if page == OVERVIEW_PAGE.key:
            return await read_overview(bus)
        if page == CHANNEL_PAGE.key:
            number = _CHANNEL.check(_CHANNEL.default if item is None else item)
            return await read_channel(bus, int(number) - 1)
        return await read_device(bus)

    async def run(
        self,
        bus: Bus,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        *,
        row: str | None = None,
        edits: Edits | None = None,
        item: ParamValue | None = None,
    ) -> PageState | None:
        # The gateway's pages only show what it receives.
        self.page(page)
        raise ValueError(f"Unknown action {action} on page {page}")


PRODUCT = Product("EG/A 32.2.1")


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The EG/A 32.2.1 of ABB and Busch-Jaeger, every version."""
    if number != NUMBER or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    return EnOceanGateway(PRODUCT, version)


def examples() -> tuple[Device, ...]:
    found = device(ABB, NUMBER, 0x10)
    return (found,) if found is not None else ()
