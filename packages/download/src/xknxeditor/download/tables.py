"""Build the group communication tables a device links group addresses through.

The formats follow KNX Standard v3.0.0, Chapter 3/5/1 "Resources": the Group
Address Table (section 4.16 "Group Address Table (GrAT)"), the Group Object
Association Table (section 4.17 "Group Object Association Table (GrOAT)") and the
Group Object Table (section 4.18). This module produces the Realisation Type
using a 1-octet count with the device's own individual address leading the group
address table:

- the group address table lists the addresses the device sends and receives on,
  led by the device's own individual address;
- the association table maps each configured link to a ``(group address, group
  object)`` pair, referencing the group address by its index in the address table.

These formats are validated byte-exact against real hardware; the 2-octet-count
System B realisation of the same tables is produced by :mod:`.tables_systemb`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import cast

from .errors import ImageError, TooManyEntries


@dataclass(frozen=True, slots=True)
class Association:
    """One link: a group address (by address-table index) to a group object."""

    group_address_index: int
    group_object_number: int
    sending: bool = True


@dataclass(frozen=True, slots=True)
class GroupLink:
    """A group address linked to a group object, as the group tables tell it."""

    group_address: int
    group_object_number: int
    # The address the object sends on: one per object, told by the order of the table.
    sending: bool


@dataclass(frozen=True, slots=True)
class GroupTableMemory:
    """Where a download writes the group tables at absolute addresses."""

    # The start and the end of the group address table.
    addresses: tuple[int, int] | None = None
    # Those of the association table, and of the octet that points to it.
    associations: tuple[tuple[int, int], ...] = ()
    # The group object table: the address of object 0's flag octet, the size of a record and
    # the number of records. The octet after the flags holds the size code.
    objects: tuple[int, int, int] | None = None


@dataclass(frozen=True, slots=True)
class GroupTableContents:
    """What the group address table and the association table hold."""

    group_addresses: tuple[int, ...]
    # ``None``: the association table is not known.
    links: tuple[GroupLink, ...] | None
    # Where a download writes them, unless it is relative memory.
    memory: GroupTableMemory | None = None


@dataclass(frozen=True, slots=True)
class GroupTableLimits:
    """How many group addresses and links a device's tables hold, as far as a download is
    certain to refuse more (see :func:`xknxeditor.download.image.group_table_limits`)."""

    # ``None``: no limit is known.
    addresses: int | None = None
    links: int | None = None
    # The octets both tables share, two for each group address and link: fewer group
    # addresses leave room for more links.
    shared: int | None = None
    # With more group addresses than this, nothing is known of the links.
    links_known_to: int | None = None

    def link_places(self, addresses: int) -> int | None:
        """How many links fit beside ``addresses`` group addresses; ``None``: not known."""
        if self.links_known_to is not None and addresses > self.links_known_to:
            return None
        if self.shared is None:
            return self.links
        room = max(0, self.shared // 2 - addresses)
        return room if self.links is None else min(room, self.links)

    def hold_any(self, links: int) -> bool:
        """Whether nothing is known to refuse up to ``links`` links, whatever number of group
        addresses they are on."""
        return (
            (self.addresses is None or links <= self.addresses)
            and (self.links is None or links <= self.links)
            and (self.shared is None or 2 * links <= self.shared // 2)
        )

    def hold(self, addresses: int, links: int) -> bool:
        """Whether nothing is known to refuse ``addresses`` group addresses and ``links``."""
        places = self.link_places(addresses)
        return (self.addresses is None or addresses <= self.addresses) and (
            places is None or links <= places
        )


def table_links(
    associations: Sequence[Association],
    group_addresses: Sequence[int],
    *,
    first_index: int,
    reserved_slots: bool = False,
    low_object_octet: bool = False,
) -> tuple[GroupLink, ...]:
    """The links of ``associations``, in the order of their table, whose address indexes count
    the ``group_addresses`` from ``first_index``. A device sends on the first association of an
    object, with ``reserved_slots`` (BCU1/BCU2, see :func:`association_slots`) on the one in the
    object's own slot. With ``low_object_octet`` the table holds that octet of a number alone (see
    :func:`build_association_list`), so objects that share it are one there."""
    seen: set[int] = set()
    links: list[GroupLink] = []
    for slot, association in enumerate(associations):
        position = association.group_address_index - first_index
        number = association.group_object_number
        held = number & 0xFF if low_object_octet else number
        if not 0 <= position < len(group_addresses):
            continue
        links.append(
            GroupLink(
                group_addresses[position],
                number,
                number == slot if reserved_slots else held not in seen,
            )
        )
        seen.add(held)
    return tuple(links)


def in_table_order(associations: Sequence[Association]) -> list[Association]:
    """``associations`` as an association table without reserved slots orders them: the sending
    ones first, then by group object number, then by group address index."""
    return sorted(
        associations,
        key=lambda a: (not a.sending, a.group_object_number, a.group_address_index),
    )


def build_group_address_table(
    device_address: int, group_addresses: Sequence[int]
) -> bytes:
    """Return the group address table bytes.

    Layout: ``[count:1][device address:2][group address:2]*`` (big-endian). The
    count includes the leading device-address entry. ``group_addresses`` is sorted
    ascending and de-duplicated; the resulting order defines the 1-based index the
    association table references (index 0 is the device address).
    """
    addresses = sorted(set(group_addresses))
    count = 1 + len(addresses)
    if count > 0xFF:
        raise TooManyEntries(f"group address table has too many entries: {count}")
    out = bytearray()
    out.append(count)
    out += _u16(device_address)
    for address in addresses:
        out += _u16(address)
    return bytes(out)


def group_address_index(group_addresses: Sequence[int]) -> dict[int, int]:
    """Map each group address to its 1-based index in the address table."""
    return {address: i + 1 for i, address in enumerate(sorted(set(group_addresses)))}


def build_association_table(
    associations: Sequence[Association], *, low_object_octet: bool = False
) -> bytes:
    """Return the association table bytes.

    Layout: ``[count:1]`` then one ``[group address index:1][group object
    number:1]`` entry per association. Ordering (per the Group Object Association Table):
    sending associations first, then by group object number, then by group
    address index. With ``low_object_octet`` a group object number above 255 is written
    as its low octet (see :func:`build_association_list`).
    """
    return build_association_list(
        in_table_order(associations), low_object_octet=low_object_octet
    )


def build_association_list(
    associations: Sequence[Association], *, low_object_octet: bool = False
) -> bytes:
    """Return ``[count:1]`` and a ``[group address index:1][group object number:1]``
    entry per association, in the given order. With ``low_object_octet`` a group object
    number above 255 is written as its low octet, as a BIM M112 download writes it (the
    table has one octet for it; 715 links object 203); else it is refused."""
    if len(associations) > 0xFF:
        raise TooManyEntries(
            f"association table has too many entries: {len(associations)}"
        )
    out = bytearray()
    out.append(len(associations))
    for association in associations:
        _require_octet(association.group_address_index, "group address index")
        number = association.group_object_number
        if low_object_octet:
            number &= 0xFF
        _require_octet(number, "group object number")
        out.append(association.group_address_index)
        out.append(number)
    return bytes(out)


# The group address index of a reserved BCU1/BCU2 association slot that holds no
# association.
UNUSED_SLOT = 0xFE


def association_slots(
    associations: Sequence[Association], object_count: int
) -> list[Association]:
    """The BCU1/BCU2 association list: one reserved slot per group object first.

    Slot *i* holds the sending association of object *i*, or ``UNUSED_SLOT`` when the
    object sends on none; a second sending association of an object counts as a
    receiving one. The other associations follow in their order. While the list is
    longer than the slots, an unused slot takes the first of them whose group address is
    not one an object sends on from its own slot.
    """
    table: list[Association | None] = [None] * object_count
    for association in associations:
        number = association.group_object_number
        if association.sending:
            if number < object_count and table[number] is None:
                table[number] = association
                continue
            association = replace(association, sending=False)
        table.append(association)
    for slot in range(object_count):
        if len(table) <= object_count:
            break
        if table[slot] is not None:
            continue
        for candidate in range(object_count, len(table)):
            index = cast(Association, table[candidate]).group_address_index
            if not any(
                entry is not None
                and entry.group_address_index == index
                and entry.group_object_number == number
                for number, entry in enumerate(table[:object_count])
            ):
                table[slot] = table.pop(candidate)
                break
    return [
        entry if entry is not None else Association(UNUSED_SLOT, number, sending=False)
        for number, entry in enumerate(table)
    ]


# --- com object table -------------------------------------------------------

# ComObjectSize value -> KNX size code (Chapter 3/5/1 Resources, Group Object Table).
_SIZE_CODE: dict[str, int] = {
    "1 Bit": 0,
    "2 Bit": 1,
    "3 Bit": 2,
    "4 Bit": 3,
    "5 Bit": 4,
    "6 Bit": 5,
    "7 Bit": 6,
    "1 Byte": 7,
    "2 Bytes": 8,
    "3 Bytes": 9,
    "4 Bytes": 10,
    "6 Bytes": 11,
    "8 Bytes": 12,
    "10 Bytes": 13,
    "14 Bytes": 14,
    "5 Bytes": 15,
    "7 Bytes": 16,
    "9 Bytes": 17,
    "11 Bytes": 18,
    "12 Bytes": 19,
    "13 Bytes": 20,
}

# Communication flag byte bit layout (bits 0-1 priority, then enables).
_PRIORITY_BITS: dict[str, int] = {"System": 0, "High": 1, "Alert": 2, "Low": 3}
# Bit 5 of the flag byte: "value read on initialisation" in a System B descriptor, but
# the segment selector of the value's data pointer in a memory-mapped record (BCU1,
# BCU2, M112; KNX Standard v3.0.0, 3/5/1 4.18.3.1.2.1). That one belongs to the product.
SEGMENT_SELECTOR_BIT = 0x20
# Bit 2 of the flag byte: the object communicates (sends and receives).
COMMUNICATION_FLAG = 0x04


def com_object_flag_byte(
    *,
    priority: str,
    communication: bool,
    read: bool,
    write: bool,
    transmit: bool,
    update: bool,
    read_on_init: bool,
) -> int:
    """Encode a com object's flags into the descriptor flag byte.

    ``read_on_init`` is bit 5 of a System B descriptor; a memory-mapped record keeps its
    own bit 5 (:data:`SEGMENT_SELECTOR_BIT`) instead.
    """
    value = _PRIORITY_BITS.get(priority, 3)
    if communication:
        value |= COMMUNICATION_FLAG
    if read:
        value |= 0x08
    if write:
        value |= 0x10
    if read_on_init:
        value |= 0x20
    if transmit:
        value |= 0x40
    if update:
        value |= 0x80
    return value


_OCTETS = re.compile(r"(\d+) Bytes")


def _code(object_size: str) -> int | None:
    """The size code of a ``ComObjectSize``, the same in every group object table: the
    variable-length ``LegacyVarData`` is 15 (as ``5 Bytes``), 15 to 50 octets are 21 to 56
    (KNX Standard v3.0.2, 3/5/1 4.18.6.2.4), ``None`` for any other text."""
    if object_size in _SIZE_CODE:
        return _SIZE_CODE[object_size]
    if object_size == "LegacyVarData":
        return 15
    octets = _OCTETS.fullmatch(object_size)
    if octets is not None and 15 <= int(octets.group(1)) <= 50:
        return int(octets.group(1)) + 6
    return None


def size_code(object_size: str) -> int:
    """Return the KNX size code for a ``ComObjectSize`` value string."""
    code = _code(object_size)
    if code is None:
        raise ImageError(
            f"com object size {object_size!r} is not implemented; known sizes are "
            f"{sorted(_SIZE_CODE)}, LegacyVarData and 15 to 50 Bytes (KNX Standard "
            f"v3.0.0, 3/5/1 group object descriptor). Please file a bug report with the "
            f"product data so this size can be added."
        )
    return code


def memory_size_code(object_size: str) -> int:
    """Return the type of a BCU1/BCU2 group object record for a ``ComObjectSize``.

    The size code (see :func:`size_code`); a size without a code is 0.
    """
    code = _code(object_size)
    return 0 if code is None else code


# Inverse lookups, for decoding tables read back off a device.
_PRIORITY_NAME: dict[int, str] = {bits: name for name, bits in _PRIORITY_BITS.items()}
_SIZE_NAME: dict[int, str] = {code: name for name, code in _SIZE_CODE.items()}


def priority_from_bits(value: int) -> str:
    """Return the priority name for the low two bits of a flag byte (default Low)."""
    return _PRIORITY_NAME.get(value & 0x03, "Low")


def object_size_name(size_code_value: int) -> str | None:
    """Return the ``ComObjectSize`` string for a KNX size code, or ``None``.

    15 is ``5 Bytes`` (``LegacyVarData`` gives it too)."""
    if 21 <= size_code_value <= 56:
        return f"{size_code_value - 6} Bytes"
    return _SIZE_NAME.get(size_code_value)


def memory_object_size_name(type_value: int) -> str | None:
    """Return the ``ComObjectSize`` string for the type of a BCU1/BCU2 group object record.

    Inverse of :func:`memory_size_code`. ``None`` for a type no size gives, and for 15,
    which both ``LegacyVarData`` and ``5 Bytes`` give.
    """
    if type_value == 15:
        return None
    return object_size_name(type_value)


@dataclass(frozen=True, slots=True)
class ComObjectDescriptor:
    """One com object's table entry: its number, flag byte and size code."""

    number: int
    flags: int
    size: int


def build_com_object_table(
    seed: bytes,
    descriptors: Sequence[ComObjectDescriptor],
    *,
    header_size: int = 5,
    record_size: int = 4,
) -> tuple[bytes, bytes]:
    """Overlay com object descriptors onto the segment seed.

    Each record is ``[flag byte][size code][data pointer:2]`` at
    ``header_size + number * record_size``. Only the flag and size bytes are
    written (from ``descriptors``); the header and the manufacturer's data
    pointers are kept from ``seed``. Returns ``(data, mask)`` where the mask marks
    the two written bytes of each descriptor, so a download touches nothing else.
    """
    data = bytearray(seed)
    mask = bytearray(len(seed))
    for descriptor in descriptors:
        offset = header_size + descriptor.number * record_size
        if offset + 2 > len(data):
            continue
        _require_octet(descriptor.flags, "com object flags")
        _require_octet(descriptor.size, "com object size code")
        # Read-modify-write per the Group Object Table descriptor: the flag byte keeps
        # bit 5 (the segment selector) from the seed, and the size byte keeps its
        # top two bits (the size code occupies only the low six bits).
        data[offset] = (data[offset] & SEGMENT_SELECTOR_BIT) | (
            descriptor.flags & ~SEGMENT_SELECTOR_BIT
        )
        data[offset + 1] = (data[offset + 1] & 0xC0) | (descriptor.size & 0x3F)
        mask[offset] = 0xFF
        mask[offset + 1] = 0xFF
    return bytes(data), bytes(mask)


def _u16(value: int) -> bytes:
    if not 0 <= value <= 0xFFFF:
        raise ImageError(f"value {value} does not fit in two octets")
    return value.to_bytes(2, "big")


def _require_octet(value: int, what: str) -> None:
    if not 0 <= value <= 0xFF:
        raise ImageError(f"{what} {value} does not fit in one octet")
