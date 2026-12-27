from __future__ import annotations

import pytest

from xknxeditor.vendor.ibus.analog import encode, pack
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import Device, Edits, PageState, Table


class FakeDevice:
    """Answers as the analog devices do: a request written into property 201 decides what
    reading 201 returns next, an index written into 204 (or 200) which configuration the
    other properties return. ``echo`` answers what is not set up with zeros after the
    channel or item asked for."""

    def __init__(self, *, echo: bool = False) -> None:
        self.echo = echo
        self.answers: dict[tuple[int, bytes], bytes] = {}
        self.configs: dict[tuple[int, int, int], bytes] = {}
        self.fixed: dict[tuple[int, int], bytes] = {}
        self.selected: dict[int, int] = {}
        self.content: dict[int, bytes] = {}
        self.writes: list[tuple[int, int, bytes]] = []
        self.reads: list[tuple[int, int, int, int]] = []
        self.refused: set[bytes] = set()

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
        assert (count, start_index, verify) == (len(data), 1, False)
        self.writes.append((object_index, property_id, data))
        if data in self.refused:
            return b""
        if property_id in (200, 204) and len(data) == 1:
            self.selected[object_index] = data[0]
        if property_id == 201:
            answer = self.answers.get((object_index, data), b"")
            if not answer and self.echo:
                head = bytes((0x80 | data[0], *data[1:])) if len(data) > 1 else data
                answer = (b"\0" + head if len(data) == 1 else head) + bytes(32)
            self.content[object_index] = answer
        return data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        assert 1 <= count <= 10
        self.reads.append((object_index, property_id, count, start_index))
        if property_id == 201:
            content = self.content.get(object_index, b"")
        elif (object_index, property_id) in self.fixed:
            content = self.fixed[object_index, property_id]
        else:
            index = self.selected.get(object_index, 0)
            content = self.configs.get((object_index, property_id, index), b"")
            if not content and self.echo:
                content = bytes((index,)) + bytes(63)
        part = content[start_index - 1 : start_index - 1 + count]
        return part if len(part) == count else b""

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")

    def values(self, object_index: int = 5, property_id: int = 202) -> list[bytes]:
        return [d for o, p, d in self.writes if (o, p) == (object_index, property_id)]


def threshold_config(target: int, in_use: bool) -> bytes:
    return bytes((target, int(in_use))) + bytes(30)


def channel_answer(channel: int, flags: int, value: bytes) -> bytes:
    return bytes((0x8F, channel, flags, 0x12, 0x34)) + value


def threshold_answer(target: int, lower: bytes, upper: bytes, state: int) -> bytes:
    return bytes((0x94, target, 1)) + lower + upper + bytes((state,))


def add_input(
    fake: FakeDevice,
    channel: int,
    config: bytes,
    value: bytes,
    *,
    flags: int = 0,
    object_index: int = 5,
    limits: tuple[int, int] = (10, 30),
) -> None:
    fake.configs[object_index, 205, channel] = config
    fake.answers[object_index, bytes((15, channel))] = channel_answer(
        channel, flags, value
    )
    for threshold in range(2):
        target = pack(channel, threshold)
        fake.configs[object_index, 206, target] = threshold_config(
            target, threshold == 0
        )
        fake.answers[object_index, bytes((20, target))] = threshold_answer(
            target,
            encode(limits[0], config[2]),
            encode(limits[1] + threshold, config[2]),
            threshold,
        )


def bus(fake: FakeDevice) -> Bus:
    return Bus(fake, interval=0)


async def check_malformed_edits(
    found: Device, page: str, wrong: list[Edits], *, item: int | None = None
) -> None:
    """Edits that do not fit the table fail before the device is asked anything."""
    for edits in wrong:
        fake = FakeDevice(echo=True)
        with pytest.raises(ValueError):
            await found.run(
                bus(fake), page, "write_thresholds", 0, {}, edits=edits, item=item
            )
        assert (fake.reads, fake.writes) == ([], [])


MALFORMED: list[Edits] = [
    {"3": {"lower": 1.0}},
    {"01": {"lower": 1.0}},
    {"1": {"middle": 1.0}},
    {"1": {"in_use": True}},
    {"1": {"lower": "low"}},
    {"1": {}},
    {},
]


async def check_examples(found: tuple[Device, ...]) -> None:
    """Every page reads from a device that answers zeros for the channel or item asked
    for, and every action resolves."""
    for example in found:
        for page in example.pages():
            state = await example.read(
                Bus(FakeDevice(echo=True), interval=0), page.key, 0
            )
            assert isinstance(state, PageState)
            keys = [action.key for action in page.actions]
            for block in page.blocks:
                if isinstance(block, Table):
                    keys += [action.key for action in block.actions]
                    if block.apply is not None:
                        keys.append(block.apply.key)
            for key in keys:
                action, _ = page.action(key)
                action.check({})
