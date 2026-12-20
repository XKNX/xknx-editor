"""ABB Line Coupler LK/S 4.2 (Busch-Jaeger 6187-104).

The router object of the coupler holds one octet per direction for group telegrams and one for
the other telegrams; its filter table is a bit per group address, eight addresses per octet with
the lowest address in the lowest bit. The pages only read.
"""

from __future__ import annotations

import contextlib
from collections.abc import Collection, Mapping

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Device,
    Edits,
    Field,
    IbusError,
    Label,
    Page,
    PageState,
    ParamValue,
    Product,
    Row,
    Table,
    Value,
    Values,
)

APPLICATION = 0xA014
# The application versions on the coupler's mask 0912.
VERSIONS = frozenset({0x30, 0x31})

DEVICE_OBJECT, MANUFACTURER_ID, DEVICE_DESCRIPTOR = 0, 12, 83
_MANUFACTURER = b"\x00\x02"
_DESCRIPTOR = b"\x09\x12"
ROUTER_OBJECT = 1
MAIN_LINE_CONFIG, SUBLINE_CONFIG = 52, 53
MAIN_LINE_GROUP_CONFIG, SUBLINE_GROUP_CONFIG = 54, 55
FILTER_TABLE = 201

# The filter table: 1024 elements of eight octets, read in 146 parts of seven and the
# last two elements on their own.
_ELEMENT_SIZE = 8
_TABLE_ELEMENTS = 1024
_ELEMENTS_PER_READ = 7
_PARTS = 146

FILTER = Label("Filter")
FORWARD = Label("Forward")
BLOCK = Label("Block")
INVALID = Label("Invalid")
ONLY_IF_ROUTED = Label("Only if routed")
ALWAYS = Label("Always")

COUPLER_NOTE = Label(
    "These settings have no effect while the coupler works as a repeater."
)
REPEATER_NOTE = Label("These settings apply while the coupler works as a repeater.")
INCOMPLETE_NOTE = Label("Part of the filter table could not be read.")

_GROUP_ROUTING = {3: FILTER, 1: FORWARD, 2: BLOCK}
_INDIVIDUAL_ROUTING = {3: FILTER, 2: BLOCK}
_CONFIRMATION = {0x60: ONLY_IF_ROUTED, 0x80: ALWAYS}


def line_values(group: int, other: int) -> dict[str, dict[str, Value]]:
    """The fields of a line page from the octet for group telegrams and the one for the
    others."""
    return {
        "routing": {
            "groups_low": _GROUP_ROUTING.get(group & 0x03, INVALID),
            "groups_high": _GROUP_ROUTING.get((group & 0x0C) >> 2, INVALID),
            "individual": _INDIVIDUAL_ROUTING.get(other & 0x03, INVALID),
            "broadcast": BLOCK if other & 0x08 else FORWARD,
        },
        "other": {
            "repeat_group": bool(group & 0x10),
            "repeat_individual": bool(other & 0x04),
            "repeat_broadcast": bool(other & 0x10),
            "confirmation": _CONFIRMATION.get(other & 0xE0, INVALID),
        },
    }


def group_address(raw: int) -> str:
    return f"{raw >> 11}/{(raw >> 8) & 7}/{raw & 0xFF}"


def addresses(table: bytes) -> list[int]:
    """The group addresses of a filter table."""
    return [
        8 * index + bit
        for index, octet in enumerate(table)
        for bit in range(8)
        if octet & (1 << bit)
    ]


async def read_config(bus: Bus, property_id: int) -> int:
    answer = await bus.read(ROUTER_OBJECT, property_id)
    if len(answer) != 1:
        raise IbusError(f"The coupler did not answer property {property_id}")
    return answer[0]


async def _read_elements(bus: Bus, table: bytearray, start: int, count: int) -> bool:
    """Read ``count`` elements from ``start`` into ``table``; False when the coupler does
    not give them all."""
    answer = await bus.read(ROUTER_OBJECT, FILTER_TABLE, count=count, start=start)
    if len(answer) != count * _ELEMENT_SIZE:
        return False
    offset = (start - 1) * _ELEMENT_SIZE
    table[offset : offset + len(answer)] = answer
    return True


async def read_filter_table(bus: Bus) -> tuple[bytes, bool]:
    """The filter table, and whether each of its 146 parts was read; a part the coupler
    refuses stays empty. The last two elements are added when the coupler gives them;
    without them the table still counts as complete."""
    table = bytearray(_ELEMENT_SIZE * _TABLE_ELEMENTS)
    complete = True
    for part in range(_PARTS):
        start = part * _ELEMENTS_PER_READ + 1
        complete &= await _read_elements(bus, table, start, _ELEMENTS_PER_READ)
    start = _PARTS * _ELEMENTS_PER_READ + 1
    with contextlib.suppress(IbusError):
        await _read_elements(bus, table, start, _TABLE_ELEMENTS + 1 - start)
    return bytes(table), complete


def _line_page(key: str, title: str) -> Page:
    return Page(
        key,
        title,
        (
            Values(
                "routing",
                "Routing",
                (
                    Field("groups_low", "Main Groups 0 to 13"),
                    Field("groups_high", "Main Groups 14 to 31"),
                    Field("individual", "Physically Addressed Telegrams"),
                    Field("broadcast", "Broadcast Telegrams"),
                ),
            ),
            Values(
                "other",
                "Other Settings",
                (
                    Field("repeat_group", "Repeat Group Telegrams on Errors"),
                    Field(
                        "repeat_individual",
                        "Repeat Physically Addressed Telegrams on Errors",
                    ),
                    Field("repeat_broadcast", "Repeat Broadcast Telegrams on Errors"),
                    Field("confirmation", "Telegram Confirmation"),
                ),
            ),
        ),
    )


MAIN_PAGE = _line_page("main_to_subline", "Main Line to Subline")
SUBLINE_PAGE = _line_page("subline_to_main", "Subline to Main Line")
FILTER_PAGE = Page(
    "filter_table",
    "Filter Table",
    (
        Values("summary", "Filter Table", (Field("count", "Group Addresses"),)),
        Table("addresses", "Group Addresses", ()),
    ),
)
CONFIGURATION_PAGE = Page(
    "configuration",
    "Configuration",
    (
        Values(
            "repeat",
            "Repeat Group Telegrams on Errors",
            (Field("main", "Main Line"), Field("subline", "Subline")),
        ),
    ),
)

# The page of each direction: its octet for group telegrams and the one for the others.
_LINES = {
    MAIN_PAGE.key: (MAIN_LINE_GROUP_CONFIG, MAIN_LINE_CONFIG),
    SUBLINE_PAGE.key: (SUBLINE_GROUP_CONFIG, SUBLINE_CONFIG),
}


class LineCoupler(Device):
    """The coupler's routing as it is in the device. Whether it works as a line or area
    coupler or as a repeater is a parameter, so every page is offered."""

    def pages(self) -> tuple[Page, ...]:
        return (MAIN_PAGE, SUBLINE_PAGE, FILTER_PAGE, CONFIGURATION_PAGE)

    async def identify(
        self, bus: Bus, number: int, version: int, manufacturers: Collection[int] = ()
    ) -> None:
        """The coupler has no application object: it is told by its manufacturer (ABB)
        and its device descriptor."""
        manufacturer = await bus.read(DEVICE_OBJECT, MANUFACTURER_ID)
        if len(manufacturer) < 2 or manufacturer[-2:] != _MANUFACTURER:
            raise IbusError(
                f"The device reports manufacturer {manufacturer.hex() or 'none'}, not "
                "ABB: is the individual address right?"
            )
        descriptor = await bus.read(DEVICE_OBJECT, DEVICE_DESCRIPTOR)
        if descriptor[:2] != _DESCRIPTOR:
            raise IbusError(
                f"The device reports device descriptor {descriptor.hex() or 'none'}, "
                "not the coupler's 0912: is the individual address right?"
            )

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        if page in _LINES:
            group, other = _LINES[page]
            return PageState(
                values=line_values(
                    await read_config(bus, group), await read_config(bus, other)
                ),
                notes=[COUPLER_NOTE],
            )
        if page == CONFIGURATION_PAGE.key:
            main = await read_config(bus, MAIN_LINE_GROUP_CONFIG)
            subline = await read_config(bus, SUBLINE_GROUP_CONFIG)
            return PageState(
                values={
                    "repeat": {
                        "main": bool(main & 0x10),
                        "subline": bool(subline & 0x10),
                    }
                },
                notes=[REPEATER_NOTE],
            )
        table, complete = await read_filter_table(bus)
        found = addresses(table)
        return PageState(
            values={"summary": {"count": len(found)}},
            rows={"addresses": [Row(str(raw), group_address(raw)) for raw in found]},
            notes=[] if complete else [INCOMPLETE_NOTE],
        )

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
        self.page(page).action(action)
        return None


_NAMES = {ABB: "LK/S 4.2", BUSCH_JAEGER: "6187-104"}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The LK/S 4.2 of ABB and the 6187-104 of Busch-Jaeger."""
    name = _NAMES.get(manufacturer)
    if name is None or number != APPLICATION or version not in VERSIONS:
        return None
    return LineCoupler(Product(name), version)


def examples() -> tuple[Device, ...]:
    """A device of each kind and version branch, for the labels and the tests."""
    return tuple(
        found
        for manufacturer, version in ((ABB, 0x31), (BUSCH_JAEGER, 0x30))
        if (found := device(manufacturer, APPLICATION, version)) is not None
    )
