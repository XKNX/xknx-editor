"""Reading the configuration of each kind of device, undisturbed and disturbed at each of its
telegrams. What cannot be read is named, and never taken for a value of the device; nothing is
written, and reading stops when it is canceled.

Where the contents of each device come from (a real one, or only the code) is said at its
function in :mod:`_read_device`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, cast

import pytest
from _read_device import (
    APP,
    M112_ADDRESSES,
    PARAMETERS,
    PROPERTY,
    PROPERTY_VALUE,
    RELATIVE,
    TABLES,
    USER,
    Contents,
    Device,
    Fault,
    bcu1,
    bcu2,
    bim_m112,
    bim_m112_0700,
    kinds,
    system_300,
    system_b,
)
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    MemoryRead,
    PropertyDescriptionRead,
    PropertyValueRead,
)

import xknxeditor.download.programmer as programmer_module
from xknxeditor.download import DeviceProgrammer
from xknxeditor.download.errors import (
    LoadStateError,
    SegmentNotAllocated,
    VerificationError,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure as LoadProcedure,
)
from xknxeditor.recover import devices_from_snapshot, snapshots_json
from xknxeditor.recover.read_config import (
    RawGroupCommunication,
    absent_properties,
    read_group_communication,
    read_object_indices,
    read_parameter_memory,
    read_property_values,
)
from xknxeditor.recover.recover import recover_device
from xknxeditor.recover.tables_decode import TableDecodeError

_KINDS = list(kinds())
_ADDRESSES = "group address table"
_ASSOCIATIONS = "association table"
_GROUP_OBJECTS = "group object table"
_PROPERTY_NAME = "property 201 of object 4"
_ASSOCIATION_POINTERS = (
    MemoryRead(address=0x0111, count=1),
    MemoryRead(address=0xB6F8, count=2),
    PropertyValueRead(object_index=2, property_id=7),
)


@pytest.fixture(autouse=True)
def _repeat_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(programmer_module, "_TRANSIENT_RETRY_DELAY", 0)


@dataclass
class _Read:
    tables: RawGroupCommunication
    segments: dict[str, bytes]
    properties: dict[tuple[int | None, int | None, int, int], bytes]
    unread: list[str]


async def _read(device: Device) -> _Read:
    """Everything :mod:`xknxeditor.recover.read_config` reads off a device, in the order
    ``recover_device`` does."""
    programmer = DeviceProgrammer(device)
    application = device.contents.application
    tables = await read_group_communication(programmer, application)
    if application is None:
        return _Read(tables, {}, {}, list(tables.unread))
    unread: list[str] = []
    segments = await read_parameter_memory(programmer, application, unread=unread)
    properties = await read_property_values(programmer, application, unread=unread)
    return _Read(tables, segments, properties, [*tables.unread, *unread])


def _links(tables: RawGroupCommunication) -> list[tuple[int, int, bool]]:
    return [
        (link.group_address, link.group_object_number, link.sending)
        for link in tables.links
    ]


# --- undisturbed ----------------------------------------------------------------


@pytest.mark.parametrize("make", [bcu1, bcu2])
async def test_bcu_contents(make: Callable[[], Contents]) -> None:
    read = await _read(Device(make()))
    assert read.tables.device_address == 0x1133
    assert read.tables.group_addresses == [0x0801, 0x0802, 0x0803]
    assert _links(read.tables) == [
        (0x0802, 1, False),
        (0x0801, 1, True),
        (0x0803, 2, True),
    ]
    assert [
        (n, go.object_size, go.write) for n, go in read.tables.group_objects.items()
    ] == [(0, "1 Bit", False), (1, "1 Bit", True), (2, "2 Bytes", False)]
    assert set(read.segments) == {TABLES, PARAMETERS}
    assert read.segments[PARAMETERS] == bytes(range(0x30, 0x44))


@pytest.mark.parametrize("make", [bim_m112, bim_m112_0700])
async def test_bim_m112_contents(make: Callable[[], Contents]) -> None:
    read = await _read(Device(make()))
    assert read.tables.device_address == 0x114A
    addresses = read.tables.group_addresses
    assert len(addresses) == 18
    assert (addresses[0], addresses[-1]) == (0x0B00, 0x2828)
    # The first and the last association of the device: 12 to object 0, 4 to object 122.
    links = _links(read.tables)
    assert len(links) == 18
    assert (links[0], links[-1]) == ((0x1802, 0, True), (0x0B2B, 122, True))
    assert len(read.tables.group_objects) == 123
    assert read.properties == {PROPERTY: PROPERTY_VALUE}
    assert not read.unread


async def test_system_300_contents() -> None:
    read = await _read(Device(system_300()))
    assert read.tables.group_addresses == list(range(0x0800, 0x0808))
    assert _links(read.tables) == [
        (0x0800, 5, True),
        (0x0801, 7, True),
        (0x0802, 7, False),
        (0x0803, 5, False),
        (0x0804, 5, False),
        (0x0805, 5, False),
    ]
    assert read.tables.group_objects == {}
    assert not read.unread


@pytest.mark.parametrize("with_application", [True, False])
async def test_system_b_contents(with_application: bool) -> None:
    read = await _read(Device(system_b(with_application=with_application)))
    # As recorded: 43 addresses from 1/3/8 on, 44 associations, 200 group object records.
    assert read.tables.group_addresses[:2] == [0x0B08, 0x0B09]
    assert len(read.tables.group_addresses) == 43
    assert _links(read.tables)[:3] == [
        (0x0B08, 1, True),
        (0x0B08, 2, True),
        (0x0B0A, 10, True),
    ]
    assert len(read.tables.links) == 44
    assert len(read.tables.group_objects) == 51
    assert read.tables.group_objects[1].object_size == "1 Byte"
    if with_application:
        assert read.segments == {
            RELATIVE: bytes.fromhex("577a456e060300ff000000000000003c")
        }
    assert not read.unread


async def test_devices_without_tables_give_only_their_parameters() -> None:
    parameters = bytes(range(0x30, 0x44))
    for kind in ("System 300, memory", "coupler"):
        read = await _read(Device(kinds()[kind]))
        assert read.tables == RawGroupCommunication(None, [], [], {})
        assert read.segments == {PARAMETERS: parameters}
        assert not read.unread
    read = await _read(Device(kinds()["user memory"]))
    assert read.segments == {PARAMETERS: parameters, USER: bytes(range(0x50, 0x64))}
    assert not read.unread


# --- disturbed at each telegram ---------------------------------------------------


def _wrong(read: _Read, whole: _Read) -> list[str]:
    """What ``read`` tells other than ``whole`` without naming it as not read."""
    wrong: list[str] = []
    # A table named as not read gives nothing, not a part of it.
    for name, got, held in (
        (_ADDRESSES, read.tables.group_addresses, whole.tables.group_addresses),
        (_ASSOCIATIONS, read.tables.links, whole.tables.links),
    ):
        if got != ([] if name in read.unread else held):
            wrong.append(name)
    if read.tables.group_objects != whole.tables.group_objects and (
        read.tables.group_objects or _GROUP_OBJECTS not in read.unread
    ):
        wrong.append("group objects")
    for segment_id, data in whole.segments.items():
        named = f"memory segment {segment_id}" in read.unread
        if read.segments.get(segment_id) != (None if named else data):
            wrong.append(segment_id)
    for key, data in whole.properties.items():
        got = read.properties.get(key, b"")
        name = _PROPERTY_NAME + (f" after octet {len(got)}" if got else "")
        if got != data and (name not in read.unread or not data.startswith(got)):
            wrong.append(_PROPERTY_NAME)
    return wrong


@pytest.mark.parametrize("fault", list(Fault))
@pytest.mark.parametrize("kind", _KINDS)
async def test_what_a_fault_leaves_unread_is_named(kind: str, fault: Fault) -> None:
    contents = kinds()[kind]
    undisturbed = Device(contents)
    whole = await _read(undisturbed)
    ended = named = 0
    for step in range(1, len(undisturbed.requests) + 1):
        device = Device(contents, step, fault)
        try:
            read = await _read(device)
        except Exception as exc:
            # The error of a read that ends names the part, once.
            assert str(exc).count(" while reading the ") == 1, (step, exc)
            ended += 1
            continue
        assert _wrong(read, whole) == [], (step, device.disturbed, read.unread)
        named += read.unread != whole.unread
    if fault in (Fault.LOST, Fault.WRONG_KEY):
        # Nothing read before is given out as the device's configuration.
        assert ended == len(undisturbed.requests)
    elif fault is Fault.ACCESS_DENIED:
        assert named or kind == "System B, no application"


@pytest.mark.parametrize("kind", _KINDS)
async def test_reading_stops_when_it_is_canceled(kind: str) -> None:
    contents = kinds()[kind]
    undisturbed = Device(contents)
    await _read(undisturbed)
    for step in range(1, len(undisturbed.requests) + 1):
        device = Device(contents, step, hold=True)
        task = asyncio.create_task(_read(device))
        await device.held.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(device.requests) == step


async def test_the_part_in_which_the_connection_is_lost_is_named() -> None:
    contents = bim_m112()
    undisturbed = Device(contents)
    await _read(undisturbed)
    parts: list[str] = []
    for step in range(1, len(undisturbed.requests) + 1):
        with pytest.raises(Exception) as error:
            await _read(Device(contents, step, Fault.LOST))
        part = str(error.value).split(" while reading the ")[1]
        if part not in parts:
            parts.append(part)
    assert parts == [
        "group address table",
        "association table",
        _GROUP_OBJECTS,
        f"memory segment {TABLES}",
        f"memory segment {PARAMETERS}",
        _PROPERTY_NAME,
    ]


async def test_a_recovered_device_and_its_snapshot_name_what_was_not_read() -> None:
    contents = system_b()
    contents.properties[4, 7] = (4, bytes(4))  # no segment allocated
    contents.properties[4, 5] = (1, b"\x00")
    assert contents.application is not None
    device = await recover_device(
        DeviceProgrammer(Device(contents)), contents.application, address="1.1.5"
    )
    # The values found fit what was read, which says nothing of the setting in the segment.
    assert device.parameters.complete
    assert f"{APP}_P-9" not in "".join(device.parameters.values)
    assert device.unread == (f"memory segment {RELATIVE}",)
    (again,) = devices_from_snapshot(snapshots_json([device]))
    assert again.unread == device.unread


_PROPERTY_READ = PropertyValueRead(object_index=4, property_id=201)
_PROPERTY_DESCRIPTION = PropertyDescriptionRead(object_index=4, property_id=201)


async def _recovered(contents: Contents, *disturbed: tuple[APCI, Fault]) -> Any:
    """What ``recover_device`` tells of a device that meets each of ``disturbed``."""
    device = Device(contents)
    answer = device.request

    async def request(payload: APCI, expected: type[APCI] | None) -> Telegram:
        for refused, fault in disturbed:
            if payload == refused:
                if fault is Fault.NO_ANSWER:
                    raise ManagementConnectionTimeout("no response received")
                return await Device(contents, 1, fault).request(payload, expected)
        return await answer(payload, expected)

    device.request = request
    assert contents.application is not None
    return await recover_device(
        DeviceProgrammer(device), contents.application, address="1.1.5"
    )


async def test_a_property_the_device_does_not_have_is_not_missing() -> None:
    whole = await _recovered(system_b())
    assert (whole.unread, whole.property_values) == ((), {PROPERTY: PROPERTY_VALUE})
    contents = system_b()
    del contents.properties[4, 201]
    device = await _recovered(contents)
    assert (device.unread, device.property_values) == ((), {})
    # Another part it does not give is still named.
    contents.properties[4, 7] = (4, bytes(4))
    contents.properties[4, 5] = (1, b"\x00")
    assert (await _recovered(contents)).unread == (f"memory segment {RELATIVE}",)


async def test_a_property_the_device_protects_is_named() -> None:
    device = await _recovered(system_b(), (_PROPERTY_READ, Fault.ACCESS_DENIED))
    assert device.unread == (_PROPERTY_NAME,)
    # One read in part is there: nobody asks whether it is.
    count = PropertyValueRead(object_index=4, property_id=201, count=1, start_index=0)
    device = await _recovered(system_b(), (count, Fault.ACCESS_DENIED))
    assert device.unread == (f"{_PROPERTY_NAME} after octet 1",)


async def test_a_device_that_does_not_describe_its_properties_is_recovered() -> None:
    contents = system_b()
    del contents.properties[4, 201]
    device = await _recovered(contents, (_PROPERTY_DESCRIPTION, Fault.NO_ANSWER))
    assert device.unread == (_PROPERTY_NAME,)
    assert len(device.links) == 44


async def test_a_property_is_absent_with_its_object() -> None:
    """Of properties addressed by the type of their object: one there, one the object does not
    have, one of an object the device does not have."""
    refused = {
        "there": (None, 3, 0, 201),
        "no property": (None, 3, 0, 202),
        "no object": (None, 50001, 0, 201),
        "no second object": (None, 3, 1, 201),
    }
    contents = system_b()
    programmer = DeviceProgrammer(Device(contents))
    assert await absent_properties(programmer, refused) == set(refused) - {"there"}
    # The object at index 4 does not tell its type: what is there or behind it is not known.
    types = PropertyValueRead(object_index=4, property_id=1, count=1, start_index=1)
    probe = Device(contents)
    with pytest.raises(LoadStateError):
        await DeviceProgrammer(probe).locate_object(50001)
    step = probe.requests.index(types) + 1
    programmer = DeviceProgrammer(Device(contents, step, Fault.ACCESS_DENIED))
    assert await absent_properties(programmer, refused) == set()


async def test_an_object_past_the_one_octet_index_is_not_known_to_be_absent() -> None:
    device = Device(system_b())
    index = programmer_module.extended_object_index(3, 1)
    assert not await DeviceProgrammer(device).lacks_property(index, 201)
    assert device.requests == []


async def test_fewer_elements_than_asked_for_do_not_move_the_next_ones() -> None:
    """Eight one-octet elements in two frames, one octet missing in the first: the elements
    of the second are not taken for those before them."""

    class Programmer:
        async def read_property(
            self, index: int, pid: int, *, count: int = 1, start_index: int = 1
        ) -> bytes:
            if start_index == 0:
                return b"\x00\x04"
            data = PROPERTY_VALUE[start_index - 1 : start_index - 1 + count]
            return data[:-1] if start_index == 2 else data

        def property_chunk_size(self, width: int) -> int:
            return 2

    application = system_b().application
    assert application is not None
    unread: list[str] = []
    values = await read_property_values(
        cast(DeviceProgrammer, Programmer()), application, unread=unread
    )
    assert values == {PROPERTY: PROPERTY_VALUE[:1]}
    assert unread == [f"{_PROPERTY_NAME} after octet 1"]


async def test_objects_that_cannot_be_located_have_no_index() -> None:
    """The objects a load procedure writes by type: a type the device does not tell is left
    out, a lost connection ends the reading."""
    contents = system_b()
    assert contents.application is not None
    contents.application.program.static.load_procedures = LoadProcedures(
        load_procedure=[
            LoadProcedure(
                choice=[
                    LdCtrlWriteProp(obj_type=object_type, prop_id=51, verify=False)
                    for object_type in (3, 9, 50001)
                ]
            )
        ]
    )

    async def indices(device: Device) -> dict[tuple[int, int], int]:
        assert contents.application is not None
        return await read_object_indices(DeviceProgrammer(device), contents.application)

    assert await indices(Device(contents)) == {(3, 0): 4, (9, 0): 3}
    # The object at index 4 does not tell its type: the application program is not found.
    assert await indices(Device(contents, 5, Fault.ACCESS_DENIED)) == {(9, 0): 3}
    with pytest.raises(ManagementConnectionError):
        await indices(Device(contents, 1, Fault.LOST))


async def test_segments_without_a_place_are_named() -> None:
    contents = system_b()
    assert contents.application is not None
    static = contents.application.program.static
    assert static.code is not None
    static.code.relative_segment[0].id = "SEGMENT"
    unread: list[str] = []
    read = await read_parameter_memory(
        DeviceProgrammer(Device(contents)), contents.application, unread=unread
    )
    assert (read, unread) == ({}, ["memory segment SEGMENT"])


# --- tables: empty, full, damaged, longer than announced, unloaded -------------------


def _tables(contents: Contents) -> Awaitable[RawGroupCommunication]:
    return read_group_communication(
        DeviceProgrammer(Device(contents)), contents.application
    )


def _patch(contents: Contents, address: int, data: bytes) -> Contents:
    """``contents`` with ``data`` at ``address`` of its memory, whose block it may extend."""
    for start, octets in contents.memory.items():
        if start <= address < start + len(octets):
            offset = address - start
            contents.memory[start] = (
                octets[:offset] + data + octets[offset + len(data) :]
            )
            return contents
    raise AssertionError(f"nothing at {address:#x}")


_M112_TABLE = 0x4000 + 22
_M112_ASSOCIATIONS = _M112_TABLE + len(M112_ADDRESSES)
_B_ADDRESSES, _B_ASSOCIATIONS, _B_OBJECTS = 13312, 13570, 13828


async def test_empty_memory_mapped_tables() -> None:
    # One entry, the device's own address, and no association.
    contents = _patch(bim_m112(), _M112_TABLE, b"\x01")
    tables = await _tables(_patch(contents, _M112_ASSOCIATIONS, b"\x00"))
    assert tables.device_address == 0x114A
    assert (tables.group_addresses, tables.links) == ([], [])
    assert not tables.unread


async def test_an_address_table_without_the_device_address_is_no_table() -> None:
    with pytest.raises(TableDecodeError, match=r"count 0: .*the group address table"):
        await _tables(_patch(bim_m112(), _M112_TABLE, b"\x00"))


async def test_full_memory_mapped_tables() -> None:
    """255 entries, the most a count of one octet announces."""
    addresses = range(1, 255)
    table = b"\xff\x11\x4a" + b"".join(a.to_bytes(2, "big") for a in addresses)
    links = b"\xff" + b"".join(bytes([n % 254 + 1, n % 123]) for n in range(255))
    contents = bim_m112()
    contents.memory[0x5000] = links
    contents.properties[2, 7] = (2, b"\x50\x00")
    contents.memory = {
        _M112_TABLE: table,
        **{start: data for start, data in contents.memory.items() if start != 0x4000},
        0x4000 + 128: bytes(1),
    }
    tables = await _tables(contents)
    assert tables.group_addresses == list(addresses)
    assert len(tables.links) == 255
    assert _links(tables)[-1] == (1, 254 % 123, False)


async def test_a_memory_mapped_table_that_ends_too_early_is_no_table() -> None:
    contents = bim_m112()
    contents.memory[0x4000] = contents.memory[0x4000][: 22 + 10]
    with pytest.raises(VerificationError, match="while reading the group address"):
        await _tables(contents)


async def test_octets_behind_the_count_are_no_entries() -> None:
    contents = _patch(bim_m112(), _M112_TABLE, b"\x03")
    tables = await _tables(
        _patch(contents, _M112_ASSOCIATIONS, b"\x02\x01\x00\x02\x05")
    )
    assert tables.group_addresses == [0x0B00, 0x0B02]
    assert _links(tables) == [(0x0B00, 0, True), (0x0B02, 5, True)]
    contents = _patch(system_b(), _B_ADDRESSES, b"\x00\x02")
    tables = await _tables(_patch(contents, _B_ASSOCIATIONS, b"\x00\x01"))
    assert tables.group_addresses == [0x0B08, 0x0B09]
    assert _links(tables) == [(0x0B08, 1, True)]


async def test_an_association_with_no_address_of_the_table_is_no_link() -> None:
    contents = _patch(bim_m112(), _M112_ASSOCIATIONS, b"\x03\x00\x01\x13\x02\x12\x03")
    assert _links(await _tables(contents)) == [(0x2828, 3, True)]
    contents = _patch(system_b(), _B_ASSOCIATIONS, b"\x00\x03\x00\x01\x2c\x02\x2b\x03")
    assert _links(await _tables(contents)) == [(0x0B32, 3, True)]


async def test_empty_system_b_tables() -> None:
    contents = system_b()
    for address in (_B_ADDRESSES, _B_ASSOCIATIONS, _B_OBJECTS):
        _patch(contents, address, b"\x00\x00")
    assert await _tables(contents) == RawGroupCommunication(None, [], [], {})


async def test_full_system_b_tables() -> None:
    """Two octets for each number: 1000 addresses, each linked to an object of its own."""
    count = 1000
    numbers = range(1, count + 1)
    contents = system_b(with_application=False)
    table = count.to_bytes(2, "big") + b"".join(n.to_bytes(2, "big") for n in numbers)
    associations = count.to_bytes(2, "big") + b"".join(
        n.to_bytes(2, "big") * 2 for n in numbers
    )
    objects = count.to_bytes(2, "big") + b"\x4f\x07" * count
    for index, base, data in (
        (1, 0x5000, table),
        (2, 0x6000, associations),
        (3, 0x8000, objects),
    ):
        contents.memory[base] = data
        contents.properties[index, 7] = (4, base.to_bytes(4, "big"))
    contents.properties[2, 23] = (4, associations[2:])
    tables = await _tables(contents)
    assert tables.group_addresses == list(numbers)
    assert _links(tables) == [(n, n, True) for n in numbers]
    assert list(tables.group_objects) == list(numbers)


@pytest.mark.parametrize(
    ("address", "part"),
    [
        (_B_ADDRESSES, "group address table"),
        (_B_ASSOCIATIONS, "association table"),
        (_B_OBJECTS, _GROUP_OBJECTS),
    ],
)
async def test_a_system_b_count_past_the_table_is_no_table(
    address: int, part: str
) -> None:
    with pytest.raises(VerificationError, match=f"while reading the {part}"):
        await _tables(_patch(system_b(), address, b"\x40\x00"))


@pytest.mark.parametrize(
    ("index", "part"),
    [(1, "group address table"), (2, "association table"), (3, _GROUP_OBJECTS)],
)
async def test_an_unloaded_system_b_table_is_not_an_empty_one(
    index: int, part: str
) -> None:
    contents = system_b()
    contents.properties[index, 7] = (4, bytes(4))
    contents.properties[index, 5] = (1, b"\x00")
    with pytest.raises(SegmentNotAllocated, match=rf"unloaded .* the {part}"):
        await _tables(contents)


async def test_empty_system_300_tables() -> None:
    contents = system_300()
    contents.properties[1, 23] = (2, b"")
    contents.properties[2, 23] = (2, b"")

    assert await _tables(contents) == RawGroupCommunication(None, [], [], {})


# --- tables the device refuses a part of ----------------------------------------------


def _within(request: MemoryRead, block: APCI) -> bool:
    return (
        isinstance(block, MemoryRead)
        and block.address <= request.address
        and request.address + request.count <= block.address + block.count
    )


async def _read_disturbed(contents: Contents, disturbed: APCI, fault: Fault) -> _Read:
    undisturbed = Device(contents)
    await _read(undisturbed)
    step = undisturbed.requests.index(disturbed) + 1
    device = Device(contents, step, fault)
    read = await _read(device)
    # Nothing is asked for that is not asked for undisturbed, but parts of what was refused
    # (the programmer asks for a refused block of memory again in smaller ones).
    assert all(
        request in undisturbed.requests
        or (isinstance(request, MemoryRead) and _within(request, disturbed))
        for request in device.requests
    )
    return read


@pytest.mark.parametrize(
    ("make", "pointer"),
    [
        (bcu1, _ASSOCIATION_POINTERS[0]),
        (bcu2, _ASSOCIATION_POINTERS[2]),
        (bim_m112, _ASSOCIATION_POINTERS[2]),
        (bim_m112_0700, _ASSOCIATION_POINTERS[1]),
    ],
)
async def test_a_refused_pointer_to_the_association_table_gives_no_links(
    make: Callable[[], Contents], pointer: APCI
) -> None:
    whole = await _read(Device(make()))
    read = await _read_disturbed(make(), pointer, Fault.ACCESS_DENIED)
    assert (read.tables.links, read.tables.unread) == ([], (_ASSOCIATIONS,))
    # The rest of the device is still read.
    assert read.tables.group_addresses == whole.tables.group_addresses
    assert read.tables.group_objects == whole.tables.group_objects
    assert read.segments[PARAMETERS] == whole.segments[PARAMETERS]


@pytest.mark.parametrize("make", [bcu2, bim_m112])
async def test_half_a_pointer_to_the_association_table_gives_no_links(
    make: Callable[[], Contents],
) -> None:
    # One octet of the two is another address, which the device may well answer at.
    read = await _read_disturbed(make(), _ASSOCIATION_POINTERS[2], Fault.TOO_FEW_OCTETS)
    assert (read.tables.links, read.tables.unread) == ([], (_ASSOCIATIONS,))


async def test_a_pointer_of_0_leaves_an_unprogrammed_device_empty() -> None:
    contents = _patch(bim_m112(), _M112_TABLE, b"\x01")
    contents.properties[2, 7] = (2, bytes(2))
    tables = await _tables(_patch(contents, 0x4000 + 100, b"\x00"))
    assert (tables.group_addresses, tables.links, tables.unread) == ([], [], ())


@pytest.mark.parametrize("fault", [Fault.ACCESS_DENIED, Fault.TOO_FEW_OCTETS])
@pytest.mark.parametrize(
    ("table", "start", "count"), [(1, 0, 1), (1, 6, 3), (2, 0, 1), (2, 1, 5)]
)
async def test_a_system_300_table_read_in_part_is_no_table(
    table: int, start: int, count: int, fault: Fault
) -> None:
    disturbed = PropertyValueRead(
        object_index=table, property_id=23, count=count, start_index=start
    )
    read = await _read_disturbed(system_300(), disturbed, fault)
    assert read.tables.links == []
    if table == 1:
        # Without the addresses, the associations tell no link either.
        assert read.tables.group_addresses == []
        assert read.tables.unread == (_ADDRESSES, _ASSOCIATIONS)
    else:
        assert read.tables.group_addresses == list(range(0x0800, 0x0808))
        assert read.tables.unread == (_ASSOCIATIONS,)
    assert read.segments == {PARAMETERS: bytes(range(0x30, 0x44))}


_WIDTH = PropertyDescriptionRead(object_index=2, property_id=23)


def _system_b_tables(
    addresses: list[int], associations: list[tuple[int, int]], *, wide: bool
) -> Contents:
    """A System B device with tables of its own, whose associations have two octets for each
    number (``wide``) or one."""
    contents = system_b()
    octets = 2 if wide else 1
    entries = b"".join(
        number.to_bytes(octets, "big") for entry in associations for number in entry
    )
    for index, base, data in (
        (
            1,
            0x5000,
            len(addresses).to_bytes(2, "big")
            + b"".join(address.to_bytes(2, "big") for address in addresses),
        ),
        # More octets follow, as in the memory of a device.
        (2, 0x6000, len(associations).to_bytes(2, "big") + entries + b"\xff" * 64),
    ):
        contents.memory[base] = data
        contents.properties[index, 7] = (4, base.to_bytes(4, "big"))
    contents.properties[2, 23] = (2 * octets, entries)
    return contents


_FEW = [0x0B08, 0x0B09]
_MANY = list(range(1, 601))


@pytest.mark.parametrize("fault", [Fault.ACCESS_DENIED, Fault.NO_ANSWER])
@pytest.mark.parametrize(
    ("addresses", "associations", "wide", "known"),
    [
        # Computed with one octet for each number, as few addresses and objects need it.
        (_FEW, [(1, 1), (2, 200)], False, True),
        (_FEW, [(1, 1), (2, 2)], True, False),
        # Computed with two, as so many addresses need it.
        (_MANY, [(1, 1), (600, 200)], True, True),
        (_MANY, [(1, 5), (2, 6)], False, False),
        # 0105h and 0206h are addresses of the table as well: they may be either.
        (_MANY, [(0x0105, 0x0206), (0x0107, 0x0208)], True, False),
        # No entry has no width.
        (_FEW, [], True, True),
        (_MANY, [], False, True),
    ],
)
async def test_an_untold_width_of_the_system_b_associations_gives_no_other_links(
    addresses: list[int],
    associations: list[tuple[int, int]],
    wide: bool,
    known: bool,
    fault: Fault,
) -> None:
    contents = _system_b_tables(addresses, associations, wide=wide)
    links = [(addresses[index - 1], number, True) for index, number in associations]
    whole = await _read(Device(contents))
    assert (_links(whole.tables), whole.unread) == (links, [])
    undisturbed = Device(contents)
    await _read(undisturbed)
    step = undisturbed.requests.index(_WIDTH) + 1
    read = await _read(Device(contents, step, fault))
    assert _links(read.tables) == (links if known else [])
    assert read.tables.unread == (() if known else (_ASSOCIATIONS,))
    assert read.tables.group_addresses == addresses
    assert read.tables.group_objects == whole.tables.group_objects


async def test_the_recorded_system_b_links_need_no_told_width() -> None:
    whole = await _read(Device(system_b()))
    read = await _read_disturbed(system_b(), _WIDTH, Fault.ACCESS_DENIED)
    assert read == whole


async def test_without_the_links_the_linked_group_objects_are_not_read() -> None:
    contents = _system_b_tables(_FEW, [(1, 1), (2, 2)], wide=True)
    device = Device(contents)
    del contents.properties[2, 23]
    tables = await read_group_communication(
        DeviceProgrammer(device), contents.application, linked_objects_only=True
    )
    assert tables == RawGroupCommunication(
        None, _FEW, [], {}, unread=(_ASSOCIATIONS, _GROUP_OBJECTS)
    )
