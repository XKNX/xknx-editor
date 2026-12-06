"""The image file (``.pid``) the SmartTouch configuration tool writes for the panel's SD card:
the device's memory image and the properties its load procedure writes.

All numbers are big-endian. Layout:

- header (22 octets): version ``u16`` 16, individual address ``u16``, domain address ``u16``
  (0 on twisted pair), mask version ``u16`` twice (``0x07B0``, on any other medium than twisted
  pair ``0x17B0``), resource count ``u16``, offset of the resource table ``u32`` (22), property
  count ``u16``, offset of the property table ``u32``;
- resource table, 24 octets per resource in the order application program, PEI program,
  address table, association table, group object table: resource type ``u32`` (2 application
  program, 3 PEI program, 4 address table, 5 association table, 6 group object table), start
  offset in the object's memory ``u32``, length ``u32``, offset of the data ``u32``, offset of the
  mask ``u32`` (0 without one), ``u16`` 1 for an association table not of two-octet fields (its
  length below ``count * 4 + 2``) else 0, CRC ``u16`` of the data;
- the data of each resource in that order, each followed by its mask if it has one;
- property table: per property object index ``u16``, property id ``u16``, length ``u16``, data.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from xknxeditor.download.image import DownloadImage
from xknxeditor.namespaces.intermediate import ApplicationProgram, LdCtrlWriteProp

_VERSION = 16
_MASK_VERSIONS = (0x07B0, 0x17B0)
_HEADER = 22
# Resource type in the file by interface object index.
_RESOURCE_TYPES = {4: 2, 5: 3, 1: 4, 2: 5, 3: 6}
_PROPERTY_OBJECTS = 6
# The objects of the group communication tables by their interface object type: address
# table, association table, group object table.
_TABLE_OBJECTS = {1: 1, 2: 2, 9: 3}
# The sizes a .NET Hashtable grows through.
_SIZES = (3, 7, 17, 37, 89, 197, 431, 919)


@dataclass(frozen=True)
class Resource:
    """The memory of an interface object: ``object_index`` 1 (address table), 2 (association
    table), 3 (group object table), 4 (application program) or 5 (PEI program); ``offset`` where
    ``data`` starts in its memory; ``mask`` one octet per data octet, if any."""

    object_index: int
    data: bytes
    offset: int = 0
    mask: bytes | None = None


def pid_file_name(individual_address: int) -> str:
    """The name the tool proposes, e.g. ``010110.pid`` for 1.1.10."""
    area, line, device = (
        individual_address >> 12,
        (individual_address >> 8) & 0xF,
        individual_address & 0xFF,
    )
    return f"{area:02d}{line:02d}{device:02d}.pid"


def crc(data: bytes) -> int:
    """CRC-16 with the polynomial 0x1021, starting at 0xFFFF, with 16 zero bits appended."""
    value = 0xFFFF
    for byte in data:
        for bit in range(7, -1, -1):
            carry = value & 0x8000
            value = ((value << 1) & 0xFFFF) | ((byte >> bit) & 1)
            if carry:
                value ^= 0x1021
    for _ in range(16):
        carry = value & 0x8000
        value = (value << 1) & 0xFFFF
        if carry:
            value ^= 0x1021
    return value


def _table_order(keys: Iterable[int]) -> list[int]:
    """The order a .NET ``Hashtable`` enumerates integer keys stored in the order given: open
    addressing by double hashing, grown when full to 72 %, enumerated from its last bucket."""
    buckets: list[int | None] = [None] * 3
    count = 0

    def put(table: list[int | None], key: int) -> bool:
        size = len(table)
        step = 1 + ((key * 101) & 0xFFFFFFFF) % (size - 1)
        n = key % size
        while table[n] is not None:
            if table[n] == key:
                return False
            n = (n + step) % size
        table[n] = key
        return True

    for key in keys:
        if count >= int(0.72 * len(buckets)):
            if len(buckets) == _SIZES[-1]:
                raise ValueError("Too many properties of one object")
            grown: list[int | None] = [None] * _SIZES[_SIZES.index(len(buckets)) + 1]
            for k in buckets:
                if k is not None:
                    put(grown, k)
            buckets = grown
        count += put(buckets, key)
    return [k for k in reversed(buckets) if k is not None]


def pid_file(
    resources: Iterable[Resource],
    properties: Sequence[tuple[int, int, bytes]],
    individual_address: int,
    *,
    powerline: bool = False,
    domain_address: int = 0,
) -> bytes:
    """The ``.pid`` file of a device: ``resources`` its memory, ``properties`` the
    ``(object index, property id, data)`` its load procedure writes, in the procedure's order (a
    property written again keeps its place and takes the later data)."""
    by_type: dict[int, Resource] = {}
    for resource in resources:
        kind = _RESOURCE_TYPES.get(resource.object_index)
        if kind is None or not resource.data:
            continue
        if kind in by_type:
            raise ValueError(f"Two memory images of object {resource.object_index}")
        by_type[kind] = resource
    values: list[dict[int, bytes]] = [{} for _ in range(_PROPERTY_OBJECTS)]
    for index, property_id, data in properties:
        if not 0 <= index < _PROPERTY_OBJECTS:
            raise ValueError(f"No property of object {index} can be written")
        values[index][property_id] = data

    ordered = [by_type[k] for k in sorted(by_type)]
    position = _HEADER + 24 * len(ordered)
    table = bytearray()
    blocks = bytearray()
    for resource in ordered:
        kind = _RESOURCE_TYPES[resource.object_index]
        mask = resource.mask or b""
        data_offset = position + len(blocks)
        mask_offset = data_offset + len(resource.data) if mask else 0
        narrow = 0
        if kind == 5:
            if len(resource.data) < 2:
                raise ValueError("The association table has no entry count")
            narrow = int(len(resource.data) < int.from_bytes(resource.data[:2]) * 4 + 2)
        table += kind.to_bytes(4) + resource.offset.to_bytes(4)
        table += len(resource.data).to_bytes(4) + data_offset.to_bytes(4)
        table += (
            mask_offset.to_bytes(4)
            + narrow.to_bytes(2)
            + crc(resource.data).to_bytes(2)
        )
        blocks += resource.data + mask

    records = bytearray()
    count = 0
    for index, written in enumerate(values):
        for property_id in _table_order(written):
            data = written[property_id]
            records += index.to_bytes(2) + property_id.to_bytes(2)
            records += len(data).to_bytes(2) + data
            count += 1

    mask_version = _MASK_VERSIONS[powerline]
    header = b"".join(
        (
            _VERSION.to_bytes(2),
            individual_address.to_bytes(2),
            (domain_address if powerline else 0).to_bytes(2),
            mask_version.to_bytes(2) * 2,
            len(ordered).to_bytes(2),
            _HEADER.to_bytes(4),
            count.to_bytes(2),
            (position + len(blocks)).to_bytes(4),
        )
    )
    return header + table + blocks + records


def load_properties(program: ApplicationProgram) -> list[tuple[int, int, bytes]]:
    """The ``(object index, property id, data)`` the ``LdCtrlWriteProp`` controls of the load
    procedure with merge id 2 write, in their order."""
    procedures = program.static.load_procedures
    found: list[tuple[int, int, bytes]] = []
    for procedure in procedures.load_procedure if procedures is not None else ():
        if procedure.merge_id != 2:
            continue
        for control in procedure.choice:
            if not isinstance(control, LdCtrlWriteProp):
                continue
            if control.obj_idx is None or control.inline_data is None:
                raise ValueError(
                    f"Property {control.prop_id} written without object index or data"
                )
            found.append((control.obj_idx, control.prop_id, control.inline_data))
    return found


def image_resources(image: DownloadImage) -> list[Resource]:
    """The memory of a download image as the download writes it: application and PEI program
    by load state machine, the group communication tables by their objects (they replace a
    code segment of the same object)."""
    tables = {
        _TABLE_OBJECTS[s.object_type]: Resource(_TABLE_OBJECTS[s.object_type], s.data)
        for s in image.relative_segments
        if s.object_type in _TABLE_OBJECTS
    }
    segments = [
        Resource(s.object_index, s.memory.data, s.memory.address)
        for s in image.application_segments
        if s.object_index not in tables
    ]
    return [*segments, *tables.values()]
