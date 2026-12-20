"""The ABB Line Coupler LK/S 4.2 against a coupler that answers its property reads."""

from __future__ import annotations

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.lks import (
    ALWAYS,
    BLOCK,
    COUPLER_NOTE,
    FILTER,
    FORWARD,
    INCOMPLETE_NOTE,
    INVALID,
    ONLY_IF_ROUTED,
    REPEATER_NOTE,
    LineCoupler,
    addresses,
    device,
    examples,
    group_address,
    line_values,
)
from xknxeditor.vendor.ibus.model import IbusError, Values


class FakeCoupler:
    """The router object with its four configuration octets and its filter table, and the
    device object with the manufacturer and the device descriptor; a filter table read
    from a start in ``refused`` gets an empty answer, one in ``unanswered`` none."""

    def __init__(self, config: dict[int, int], table: bytes = bytes(8192)) -> None:
        self.config = config
        self.table = table
        self.device = {12: b"\x00\x02", 83: b"\x09\x12"}
        self.refused: set[int] = set()
        self.unanswered: set[int] = set()
        self.reads: list[tuple[int, int, int]] = []

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        if object_index == 0:
            assert (count, start_index) == (1, 1)
            return self.device.get(property_id, b"")
        assert object_index == 1
        self.reads.append((property_id, count, start_index))
        if property_id == 201:
            if start_index in self.unanswered:
                raise TimeoutError
            if start_index in self.refused:
                return b""
            return self.table[(start_index - 1) * 8 : (start_index - 1 + count) * 8]
        assert (count, start_index) == (1, 1)
        value = self.config.get(property_id)
        return b"" if value is None else bytes((value,))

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
        raise AssertionError("the coupler is only read")

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("the coupler is only read")


# The demo coupler of the vendor tool: main line 54 = 0x76, 52 = 0x17; subline 55 = 0x7F,
# 53 = 0xD6.
_DEMO = {54: 0x76, 52: 0x17, 55: 0x7F, 53: 0xD6}


def _coupler() -> LineCoupler:
    found = device(ABB, 0xA014, 0x31)
    assert isinstance(found, LineCoupler)
    return found


@pytest.mark.parametrize(
    ("manufacturer", "version", "name"),
    [
        (ABB, 0x31, "LK/S 4.2"),
        (ABB, 0x30, "LK/S 4.2"),
        (BUSCH_JAEGER, 0x30, "6187-104"),
        (BUSCH_JAEGER, 0x31, "6187-104"),
    ],
)
def test_applications(manufacturer: int, version: int, name: str) -> None:
    found = device(manufacturer, 0xA014, version)
    assert isinstance(found, LineCoupler)
    assert found.product.name == name and found.channels == ()
    assert found.version == version


@pytest.mark.parametrize(
    ("manufacturer", "number", "version"),
    [
        (VIMAR, 0xA014, 0x31),
        (0x0048, 0xA014, 0x31),
        (ABB, 0xA014, 0x10),  # the LK/S 4.1 applications
        (ABB, 0xA014, 0x20),
        (ABB, 0xA0EE, 0x10),  # LK/S 4.3
        (ABB, 0xA015, 0x31),
    ],
)
def test_other_applications(manufacturer: int, number: int, version: int) -> None:
    assert device(manufacturer, number, version) is None


@pytest.mark.parametrize(
    ("group", "other", "routing", "other_settings"),
    [
        (
            0x76,
            0x17,
            {
                "groups_low": BLOCK,
                "groups_high": FORWARD,
                "individual": FILTER,
                "broadcast": FORWARD,
            },
            {
                "repeat_group": True,
                "repeat_individual": True,
                "repeat_broadcast": True,
                "confirmation": INVALID,
            },
        ),
        (
            0x1F,
            0x77,
            {
                "groups_low": FILTER,
                "groups_high": FILTER,
                "individual": FILTER,
                "broadcast": FORWARD,
            },
            {
                "repeat_group": True,
                "repeat_individual": True,
                "repeat_broadcast": True,
                "confirmation": ONLY_IF_ROUTED,
            },
        ),
        (
            0x00,
            0x8A,
            {
                "groups_low": INVALID,
                "groups_high": INVALID,
                "individual": BLOCK,
                "broadcast": BLOCK,
            },
            {
                "repeat_group": False,
                "repeat_individual": False,
                "repeat_broadcast": False,
                "confirmation": ALWAYS,
            },
        ),
        (
            0x09,
            0x01,
            {
                "groups_low": FORWARD,
                "groups_high": BLOCK,
                "individual": INVALID,
                "broadcast": FORWARD,
            },
            {
                "repeat_group": False,
                "repeat_individual": False,
                "repeat_broadcast": False,
                "confirmation": INVALID,
            },
        ),
    ],
)
def test_line_values(
    group: int,
    other: int,
    routing: dict[str, object],
    other_settings: dict[str, object],
) -> None:
    assert line_values(group, other) == {"routing": routing, "other": other_settings}


async def test_main_line_page_reads_its_two_octets() -> None:
    fake = FakeCoupler(_DEMO)
    state = await _coupler().read(Bus(fake), "main_to_subline", 0)
    assert fake.reads == [(54, 1, 1), (52, 1, 1)]
    assert state.values == line_values(0x76, 0x17)
    assert state.notes == [COUPLER_NOTE]


async def test_subline_page_reads_its_two_octets() -> None:
    fake = FakeCoupler(_DEMO)
    state = await _coupler().read(Bus(fake), "subline_to_main", 0)
    assert fake.reads == [(55, 1, 1), (53, 1, 1)]
    assert state.values["routing"] == {
        "groups_low": FILTER,
        "groups_high": FILTER,
        "individual": BLOCK,
        "broadcast": FORWARD,
    }
    assert state.values["other"]["confirmation"] == INVALID


async def test_configuration_page_shows_the_group_repetitions() -> None:
    fake = FakeCoupler({54: 0x10, 55: 0x0F})
    state = await _coupler().read(Bus(fake), "configuration", 0)
    assert fake.reads == [(54, 1, 1), (55, 1, 1)]
    assert state.values == {"repeat": {"main": True, "subline": False}}
    assert state.notes == [REPEATER_NOTE]


async def test_a_missing_octet_is_an_error() -> None:
    fake = FakeCoupler({54: 0x76})
    with pytest.raises(IbusError, match="property 52"):
        await _coupler().read(Bus(fake), "main_to_subline", 0)


def _demo_table() -> bytes:
    table = bytearray(8192)
    # The demo filter table of the vendor tool, in parts of 56 octets.
    table[0] = 0x02
    table[9 * 56 + 44] = 0xFF
    table[50 * 56 + 15] = 0x80
    table[8191] = 0x80
    return bytes(table)


async def test_filter_table_lists_its_group_addresses() -> None:
    fake = FakeCoupler({}, _demo_table())
    state = await _coupler().read(Bus(fake), "filter_table", 0)
    labels = [row.label for row in state.rows["addresses"]]
    assert labels == [
        "0/0/1",
        *(f"2/1/{sub}" for sub in range(32, 40)),
        "10/7/255",
        "31/7/255",
    ]
    assert state.rows["addresses"][0].key == "1"
    assert state.values == {"summary": {"count": 11}}
    assert not state.notes
    # Seven elements of eight octets per read, the last two elements on their own.
    assert len(fake.reads) == 147
    assert fake.reads[:2] == [(201, 7, 1), (201, 7, 8)]
    assert fake.reads[-1] == (201, 2, 1023)


async def test_a_refused_part_of_the_filter_table_is_noted() -> None:
    fake = FakeCoupler({}, _demo_table())
    fake.refused = {1}
    state = await _coupler().read(Bus(fake), "filter_table", 0)
    labels = [row.label for row in state.rows["addresses"]]
    assert "0/0/1" not in labels and "2/1/32" in labels and "31/7/255" in labels
    assert state.notes == [INCOMPLETE_NOTE]


@pytest.mark.parametrize("change", ["refused", "unanswered"])
async def test_the_last_two_elements_are_optional(change: str) -> None:
    fake = FakeCoupler({}, _demo_table())
    getattr(fake, change).add(1023)
    state = await _coupler().read(Bus(fake), "filter_table", 0)
    labels = [row.label for row in state.rows["addresses"]]
    assert labels[-1] == "10/7/255" and len(labels) == 10
    assert not state.notes
    assert len(fake.reads) == 147


async def test_an_unanswered_part_of_the_filter_table_is_an_error() -> None:
    fake = FakeCoupler({}, _demo_table())
    fake.unanswered = {8}
    with pytest.raises(IbusError, match="property 201"):
        await _coupler().read(Bus(fake), "filter_table", 0)


async def test_identify_by_manufacturer_and_device_descriptor() -> None:
    fake = FakeCoupler(_DEMO)
    for version in (0x30, 0x31, 0x10):
        await _coupler().identify(Bus(fake), 0xA014, version)
    assert not fake.reads


@pytest.mark.parametrize(
    ("property_id", "answer", "message"),
    [
        (12, b"\x00\x07", "manufacturer 0007, not ABB"),
        (12, b"\x02", "manufacturer 02, not ABB"),
        (12, b"", "manufacturer none"),
        (83, b"\x07\xb0", "device descriptor 07b0"),
        (83, b"\x12\x09", "device descriptor 1209"),
        (83, b"", "device descriptor none"),
    ],
)
async def test_identify_refuses_another_device(
    property_id: int, answer: bytes, message: str
) -> None:
    fake = FakeCoupler(_DEMO)
    fake.device[property_id] = answer
    with pytest.raises(IbusError, match=message):
        await _coupler().identify(Bus(fake), 0xA014, 0x31)


def test_addresses_and_their_names() -> None:
    assert addresses(bytes((0x81, 0x00, 0x01))) == [0, 7, 16]
    assert group_address(0xFFFF) == "31/7/255"
    assert group_address(0x0801) == "1/0/1"


async def test_pages_and_channel_are_checked() -> None:
    bus = Bus(FakeCoupler(_DEMO))
    with pytest.raises(ValueError, match="Unknown page"):
        await _coupler().read(bus, "nothing", 0)
    with pytest.raises(ValueError, match="channel"):
        await _coupler().read(bus, "configuration", 1)
    with pytest.raises(ValueError, match="Unknown action"):
        await _coupler().run(bus, "configuration", "nothing", 0, {})


def test_examples_are_consistent() -> None:
    found = examples()
    assert [d.product.name for d in found] == ["LK/S 4.2", "6187-104"]
    for example in found:
        pages = example.pages()
        assert [p.key for p in pages] == [
            "main_to_subline",
            "subline_to_main",
            "filter_table",
            "configuration",
        ]
        for page in pages:
            assert not page.actions and page.item is None
            assert all(isinstance(b, Values) or not b.actions for b in page.blocks)
