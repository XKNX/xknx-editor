"""Wide and short panel tables, including internal connection indices."""

from __future__ import annotations

import struct
from dataclasses import dataclass, replace

from .blob import RcpError

INTERNAL_BASE = 0xF800


def _word(value: int, name: str) -> int:
    if isinstance(value, bool) or not 0 <= value <= 65535:
        raise RcpError(f"Invalid table {name}")
    return value


@dataclass(frozen=True)
class Address:
    number: int
    internal: bool = False
    speaker: bool = False

    @property
    def key(self) -> tuple[int, bool]:
        return self.number, self.internal


@dataclass(frozen=True)
class Association:
    connection: int
    object_index: int
    sending: bool


@dataclass(frozen=True)
class Object:
    flags: int
    type: int


@dataclass(frozen=True)
class Tables:
    addresses: bytes
    associations: bytes
    objects: bytes
    speakers: bytes
    short: bool = False


@dataclass(frozen=True)
class RecoveredAssociation:
    object_index: int
    address: int
    internal: bool
    first_for_object: bool


@dataclass(frozen=True)
class RecoveredTables:
    """First associations identify sending candidates, not original link editor flags."""

    addresses: tuple[Address, ...]
    associations: tuple[RecoveredAssociation, ...]
    objects: tuple[Object, ...]


def format_tables(
    addresses: tuple[Address, ...],
    associations: tuple[Association, ...],
    objects: tuple[Object, ...],
    *,
    short: bool = False,
) -> Tables:
    """Deduplicate, assign internal addresses, sort and rebase zero-based references."""
    for count in (len(addresses), len(associations), len(objects)):
        _word(count, "entry count")
    for address in addresses:
        _word(address.number, "address")
        if not address.internal and address.number >= INTERNAL_BASE:
            raise RcpError("External group address overlaps internal address space")
    for association in associations:
        if not 0 <= association.connection < len(
            addresses
        ) or not 0 <= association.object_index < len(objects):
            raise RcpError("Association references an absent address or object")
    for obj in objects:
        if not 0 <= obj.flags <= 255 or not 0 <= obj.type <= 255:
            raise RcpError("Invalid communication object descriptor")
    unique = list(addresses)
    positions: dict[tuple[int, bool], set[int]] = {}
    for index, entry in enumerate(unique):
        positions.setdefault(entry.key, set()).add(index)
    cursor = 0
    while cursor < len(unique):
        entry = unique[cursor]
        for duplicate in sorted(positions[entry.key] - {cursor}):
            while duplicate < len(unique) and unique[duplicate].key == entry.key:
                unique[cursor] = replace(
                    unique[cursor],
                    speaker=unique[cursor].speaker or unique[duplicate].speaker,
                )
                last = len(unique) - 1
                moved = unique[last]
                positions[entry.key].discard(duplicate)
                positions[moved.key].discard(last)
                if duplicate < last:
                    unique[duplicate] = moved
                    positions[moved.key].add(duplicate)
                unique.pop()
        cursor += 1
    next_internal = INTERNAL_BASE
    numbered: list[tuple[Address, tuple[int, bool]]] = []
    for entry in unique:
        number = entry.number
        if entry.internal:
            if next_internal > 65535:
                raise RcpError("Internal address capacity exceeded")
            number = next_internal
            next_internal += 1
        numbered.append((replace(entry, number=number), entry.key))
    numbered.sort(key=lambda pair: pair[0].number)
    indices = {key: index for index, (_, key) in enumerate(numbered)}
    external = [entry for entry, _ in numbered if not entry.internal]
    address_data = struct.pack(">H", len(external)) + b"".join(
        struct.pack(">H", a.number) for a in external
    )
    speakers = bytearray((len(external) + 7) // 8 if addresses else 1)
    for index, address in enumerate(external):
        if address.speaker:
            speakers[index // 8] |= 1 << (index & 7)
    ordered = [a for a in associations if a.sending] + [
        a for a in associations if not a.sending
    ]
    association_data = bytearray(struct.pack(">H", len(ordered)))
    for association in ordered:
        connection = indices[addresses[association.connection].key] + 1
        object_number = association.object_index + 1
        if short and max(connection, object_number) > 255:
            raise RcpError("Short association table capacity exceeded")
        association_data.extend(
            struct.pack(">BB" if short else ">HH", connection, object_number)
        )
    object_data = struct.pack(">H", len(objects)) + bytes(
        v for obj in objects for v in (obj.flags, obj.type)
    )
    return Tables(
        address_data, bytes(association_data), object_data, bytes(speakers), short
    )


def _rows(data: bytes, width: int) -> int:
    if len(data) < 2:
        raise RcpError("Truncated panel table header")
    count = int.from_bytes(data[:2], "big")
    if len(data) != 2 + count * width:
        raise RcpError("Panel table size does not match its count")
    return count


def recover_tables(tables: Tables) -> RecoveredTables:
    """Read effective descriptors and links; internal numbers are compiled identities."""
    address_count = _rows(tables.addresses, 2)
    object_count = _rows(tables.objects, 2)
    _rows(tables.associations, 2 if tables.short else 4)
    if len(tables.speakers) != (address_count + 7) // 8 and not (
        address_count == 0 and tables.speakers == b"\0"
    ):
        raise RcpError("Group speaker bitmap size does not match the address table")
    numbers: tuple[int, ...] = tuple(
        int(row[0]) for row in struct.iter_unpack(">H", tables.addresses[2:])
    )
    if numbers != tuple(sorted(set(numbers))) or any(
        n >= INTERNAL_BASE for n in numbers
    ):
        raise RcpError("Invalid external address table ordering or range")
    if address_count & 7 and tables.speakers[-1] >> (address_count & 7):
        raise RcpError("Group speaker bitmap has bits outside the address table")
    addresses = tuple(
        Address(n, False, bool(tables.speakers[i // 8] & (1 << (i & 7))))
        for i, n in enumerate(numbers)
    )
    objects = tuple(
        Object(*row) for row in struct.iter_unpack(">BB", tables.objects[2:])
    )
    associations: list[RecoveredAssociation] = []
    seen: set[int] = set()
    for connection, object_number in struct.iter_unpack(
        ">BB" if tables.short else ">HH", tables.associations[2:]
    ):
        if connection == 0 or not 1 <= object_number <= object_count:
            raise RcpError("Invalid association table reference")
        connection, object_number = int(connection), int(object_number)
        internal = connection > address_count
        address = (
            INTERNAL_BASE + connection - address_count - 1
            if internal
            else numbers[connection - 1]
        )
        _word(address, "internal address")
        object_index = object_number - 1
        associations.append(
            RecoveredAssociation(
                object_index, address, internal, object_index not in seen
            )
        )
        seen.add(object_index)
    return RecoveredTables(addresses, tuple(associations), objects)


def format_functions(functions: tuple[tuple[int, int], ...]) -> bytes:
    """Write relocated parameter pointers and one-byte function codes in supplied order."""
    _word(len(functions), "function count")
    for address, code in functions:
        if not 0 <= address < 1 << 32 or not 0 <= code <= 255:
            raise RcpError("Invalid function table entry")
    return struct.pack(">H", len(functions)) + b"".join(
        struct.pack(">IB", *entry) for entry in functions
    )
