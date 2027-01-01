"""Group addresses: one 16-bit integer rendered three ways.

A KNX group address is just a 16-bit value; :class:`GroupAddressStyle` picks how it splits into a
string and how deep the named ``GroupRange`` tree goes. The integer is canonical and
style-independent — format/parse/range are pure functions of (value, style).
"""

from collections.abc import Container
from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True)
class RangeNames:
    """The names of the ``GroupRange`` folders made for a group address whose main or middle
    group does not exist yet: ``main`` with ``{main}``, ``middle`` with ``{main}`` and
    ``{middle}``, and ``free``, the folder of the Free style."""

    main: str = "Main group {main}"
    middle: str = "Middle group {main}/{middle}"
    free: str = "Group addresses"


class GroupAddressStyle(StrEnum):
    FREE = "Free"
    TWO_LEVEL = "TwoLevel"
    THREE_LEVEL = "ThreeLevel"


def format_ga(address: int, style: GroupAddressStyle) -> str:
    """Format a group-address value to a string for ``style``."""
    if style is GroupAddressStyle.FREE:
        return str(address)
    if style is GroupAddressStyle.TWO_LEVEL:
        return f"{address >> 11}/{address & 0x7FF}"
    return f"{address >> 11}/{(address >> 8) & 0x7}/{address & 0xFF}"


def is_group_address(address: int) -> bool:
    """Whether the raw value ``address`` is one a group address can have (0 is reserved)."""
    return 1 <= address <= 0xFFFF


# Why a group address cannot go into a group of the wrong level (see holds_group_addresses).
HOLDS_NO_GROUP_ADDRESSES = "this group holds no group addresses"


def holds_group_addresses(style: GroupAddressStyle, *, main: bool) -> bool:
    """Whether a group of this level holds group addresses: with three levels a middle group,
    with two a main group (``main``, one without a group above it), in the free style any."""
    if style is GroupAddressStyle.FREE:
        return True
    return main is (style is GroupAddressStyle.TWO_LEVEL)


def _group_span(style: GroupAddressStyle) -> int:
    """How many numbers a middle group (three levels) or main group (two levels) spans, a power of
    two; in the free style, which has no such groups, the whole address space."""
    if style is GroupAddressStyle.FREE:
        return 0x10000
    return 0x800 if style is GroupAddressStyle.TWO_LEVEL else 0x100


def group_capacity(style: GroupAddressStyle) -> int:
    """The most group addresses that fit in a row (see :func:`free_block`): those of one middle or
    main group, in the free style all there are."""
    return min(_group_span(style), 0xFFFF)


def in_same_group(first: int, second: int, style: GroupAddressStyle) -> bool:
    """Whether both addresses are in the same middle group (three levels) or main group (two
    levels). In the free style they always are."""
    span = _group_span(style)
    return first // span == second // span


def free_block(
    used: Container[int], start: int, count: int, style: GroupAddressStyle
) -> int | None:
    """The first address of the next ``count`` free ones in a row from ``start`` on, or ``None``
    when there are none up to the last address.

    They are all in one middle group (three levels) or main group (two levels); in the free style
    they only follow each other. Address 0 is reserved and never among them. Raises ``ValueError``
    for a ``count`` no group can hold."""
    most = group_capacity(style)
    if not 1 <= count <= most:
        raise ValueError(
            f"{count} group addresses in a row are not possible (1 to {most})"
        )
    span = _group_span(style)
    address = max(start, 1)
    while True:
        while address in used:
            address += 1
        last = address + count - 1
        if last > 0xFFFF:
            return None
        group_end = address | (span - 1)
        if last > group_end:
            address = group_end + 1
            continue
        # From the end, so that everything up to the last used address is skipped at once.
        for value in range(last, address, -1):
            if value in used:
                address = value + 1
                break
        else:
            return address


def numbered_start(range_start: int) -> int:
    """Where the numbers of the group starting at ``range_start`` count from: its start, but 0
    for main group 0 and middle group 0/0, whose range starts at 1 as address 0 is reserved."""
    return 0 if range_start == 1 else range_start


def parse_ga(text: str, style: GroupAddressStyle) -> int:
    """Turn a ``style`` group-address string back into its 16-bit value.

    Raises ``ValueError`` for anything else, also for a part that is too large: composed as it
    is, it would run over into the part before it ("1/0/300" would become 1/1/44)."""
    text = text.strip()
    try:
        parts = [int(p) for p in text.split("/")]
        if style is GroupAddressStyle.FREE:
            (address,) = parts
        elif style is GroupAddressStyle.TWO_LEVEL:
            main, sub = parts
            address = (main << 11) | sub
        else:
            main, middle, sub = parts
            address = (main << 11) | (middle << 8) | sub
    except ValueError:
        address = 0
    if not is_group_address(address) or format_ga(address, style) != text:
        raise ValueError(
            f"{text!r} is not a group address "
            f"({format_ga(1, style)} to {format_ga(0xFFFF, style)})"
        )
    return address


def format_ia(area: int, line: int, device: int) -> str:
    """Join topology parts into an ``area.line.device`` string (e.g. ``1.1.5``)."""
    return f"{area}.{line}.{device}"


def check_topology_number(kind: str, number: object) -> None:
    """Raise ``ValueError`` unless an area or a line (``kind`` "area" or "line") can have the
    ``number``: 0 to 15."""
    if type(number) is not int or not 0 <= number <= 15:
        raise ValueError(f"{kind} number {number!r} is not a number from 0 to 15")


def parse_ia(text: str) -> tuple[int, int, int]:
    """Split an ``area.line.device`` string into its three numbers.

    Raises ``ValueError`` unless they are numbers from 0.0.0 to 15.15.255."""
    try:
        area, line, device = (int(p) for p in text.split("."))
    except ValueError:
        area = line = device = -1
    if not (0 <= area <= 15 and 0 <= line <= 15 and 0 <= device <= 255):
        raise ValueError(f"{text!r} is not an individual address (0.0.0 to 15.15.255)")
    return area, line, device


def format_group_range(range_start: int, style: GroupAddressStyle, level: int) -> str:
    """The number shown for a ``GroupRange`` folder: its main group (``level`` 0) or main/middle
    group (``level`` 1), derived from ``range_start``. Empty for Free, which has no numbered
    folders."""
    if style is GroupAddressStyle.FREE:
        return ""
    main = range_start >> 11
    if style is GroupAddressStyle.TWO_LEVEL or level <= 0:
        return str(main)
    middle = (range_start >> 8) & 0x7
    return f"{main}/{middle}"


def ranges_for(
    address: int, style: GroupAddressStyle, names: RangeNames | None = None
) -> list[tuple[int, int, str]]:
    """The ``GroupRange`` chain (top → leaf) ``address`` belongs under in this style.

    Entries are ``(range_start, range_end, name)``: ThreeLevel gives main + middle, TwoLevel a lone
    main, Free one catch-all (a group address always sits under some range), named by ``names``.
    Since address 0 is reserved, the first range begins at 1."""
    names = names or RangeNames()
    main = address >> 11
    if style is GroupAddressStyle.FREE:
        return [(1, 0xFFFF, names.free)]
    main_name = names.main.format(main=main)
    if style is GroupAddressStyle.TWO_LEVEL:
        main_base = main << 11
        return [(max(1, main_base), main_base + 0x7FF, main_name)]
    middle = (address >> 8) & 0x7
    main_base = main << 11
    middle_base = main_base + (middle << 8)
    return [
        (max(1, main_base), main_base + 0x7FF, main_name),
        (
            max(1, middle_base),
            middle_base + 0xFF,
            names.middle.format(main=main, middle=middle),
        ),
    ]
