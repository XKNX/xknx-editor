"""The image file (``.pid``) the SmartTouch configuration tool writes for the panel's SD card."""

from dataclasses import replace
from functools import cache

import pytest

from packages.vendor.tests.smarttouch_fixtures import (
    APP,
    PRODUCT,
    fixture_path,
    synthetic,
)
from xknxeditor.download.image import (
    DownloadImage,
    GroupCommunication,
    MemorySegment,
    ObjectMemorySegment,
    RelativeSegment,
    build_image,
    with_second_program,
)
from xknxeditor.namespaces.intermediate import (
    ApplicationProgram,
    LdCtrlRelSegment,
    LdCtrlWriteProp,
    LoadProcedures,
    LoadProceduresLoadProcedure,
)
from xknxeditor.prod import Registry, load
from xknxeditor.vendor.smarttouch.pid import (
    Resource,
    crc,
    image_resources,
    load_properties,
    pid_file,
    pid_file_name,
)

# The properties the load procedure of the SmartTouch 7 application writes.
PROPERTIES = [
    (0, 86, bytes.fromhex("0064")),
    (0, 52, b"\x33"),
    (0, 51, b"\x60"),
    (0, 85, bytes.fromhex("4268")),
    (4, 16, b"\x0a"),
    (4, 13, bytes.fromhex("0007613632")),
]
MANY = [
    *(
        (0, p, bytes([n]))
        for n, p in enumerate(
            (
                5,
                12,
                5,
                30,
                2,
                12,
                99,
                41,
                7,
                200,
                13,
                66,
                5,
                77,
                88,
                3,
                150,
                151,
                152,
                1,
            )
        )
    ),
    (3, 7, b"\x01\x02"),
    (1, 9, b""),
]
SMARTTOUCH = [
    Resource(3, bytes.fromhex("0002d307d307")),
    Resource(1, bytes.fromhex("00010901")),
    Resource(2, bytes.fromhex("000100000001")),
    Resource(5, bytes.fromhex("0102030405")),
    Resource(
        4, bytes.fromhex("b000ffff4dc20200"), 0, bytes.fromhex("ffff0000ffffffff")
    ),
]

# The files the original tool writes for the same input.
GOLDEN = {
    "smarttouch": (
        "0010110A000007B007B00005000000160006000000B300000002000000000000000800"
        "00008E0000009600002D9B0000000300000000000000050000009E00000000000073C6"
        "000000040000000000000004000000A30000000000009399000000050000000000000006"
        "000000A70000000000008B4E000000060000000000000006000000AD000000000000F361"
        "B000FFFF4DC20200FFFF0000FFFFFFFF0102030405000109010001000000010002D307D3"
        "070000003300016000000034000133000000560002006400000055000242680004001000"
        "010A0004000D00050007613632"
    ),
    "powerline": (
        "00100101123417B017B000020000001600010000004B0000000200000007000000010000"
        "0046000000000000D83C000000050000000000000004000000470000000000018249AA02"
        "01020300000056000101"
    ),
    "properties": (
        "0010FFFF000007B007B000010000001600130000002F0000000200000000000000010000"
        "002E000000000000CC9C00000000960001100000001E0001030000004200010B00000097"
        "00011100000063000106000000980001120000000300010F000000C80001090000005800"
        "010E0000000D00010A0000000C000105000000070001080000000500010C000000290001"
        "070000004D00010D00000002000104000000010001130001000900000003000700020102"
    ),
}


def _resources(data: bytes) -> list[tuple[int, int, bytes, bytes | None, int, int]]:
    """The resources of a file: type, offset, data, mask, association flag and CRC."""
    count, table = int.from_bytes(data[10:12]), int.from_bytes(data[12:16])
    found: list[tuple[int, int, bytes, bytes | None, int, int]] = []
    for n in range(count):
        entry = data[table + 24 * n : table + 24 * (n + 1)]
        kind, offset, size, at, mask_at = (
            int.from_bytes(entry[i : i + 4]) for i in range(0, 20, 4)
        )
        found.append(
            (
                kind,
                offset,
                data[at : at + size],
                data[mask_at : mask_at + size] if mask_at else None,
                int.from_bytes(entry[20:22]),
                int.from_bytes(entry[22:24]),
            )
        )
    return found


def _properties(data: bytes) -> list[tuple[int, int, bytes]]:
    count, at = int.from_bytes(data[16:18]), int.from_bytes(data[18:22])
    found: list[tuple[int, int, bytes]] = []
    for _ in range(count):
        index, property_id, size = (
            int.from_bytes(data[at + i : at + i + 2]) for i in (0, 2, 4)
        )
        found.append((index, property_id, data[at + 6 : at + 6 + size]))
        at += 6 + size
    return found


@pytest.mark.parametrize(
    ("name", "resources", "properties", "address", "powerline", "domain"),
    [
        ("smarttouch", SMARTTOUCH, PROPERTIES, 0x110A, False, 0),
        (
            "powerline",
            [Resource(2, bytes.fromhex("02010203")), Resource(4, b"\xaa", 7)],
            [(0, 86, b"\x01")],
            0x0101,
            True,
            0x1234,
        ),
        ("properties", [Resource(4, b"\x00")], MANY, 0xFFFF, False, 0),
    ],
)
def test_files_are_written_as_the_original_writes_them(
    name: str,
    resources: list[Resource],
    properties: list[tuple[int, int, bytes]],
    address: int,
    powerline: bool,
    domain: int,
) -> None:
    data = pid_file(
        resources, properties, address, powerline=powerline, domain_address=domain
    )
    assert data.hex().upper() == GOLDEN[name]


def test_layout_of_a_file() -> None:
    data = pid_file(SMARTTOUCH, PROPERTIES, 0x110A)
    assert data[:10] == bytes.fromhex("0010 110A 0000 07B0 07B0")
    assert int.from_bytes(data[12:16]) == 22
    by_object = {r.object_index: r for r in SMARTTOUCH}
    assert _resources(data) == [
        (
            kind,
            0,
            by_object[index].data,
            by_object[index].mask,
            0,
            crc(by_object[index].data),
        )
        for kind, index in ((2, 4), (3, 5), (4, 1), (5, 2), (6, 3))
    ]
    # Each object's properties in the order of its hash table.
    assert _properties(data) == [PROPERTIES[i] for i in (2, 1, 0, 3, 4, 5)]
    assert int.from_bytes(data[18:22]) == len(data) - sum(
        6 + len(p[2]) for p in PROPERTIES
    )


def test_an_association_table_of_one_octet_fields_is_marked() -> None:
    wide = pid_file([Resource(2, bytes.fromhex("0001 0003 0004"))], [], 1)
    narrow = pid_file([Resource(2, bytes.fromhex("0102 0304"))], [], 1)
    assert [r[4] for r in _resources(wide) + _resources(narrow)] == [0, 1]


def test_pid_file_name() -> None:
    assert pid_file_name(0x110A) == "010110.pid"
    assert pid_file_name(0x0000) == "000000.pid"
    assert pid_file_name(0xFFFF) == "1515255.pid"


def test_crc() -> None:
    assert crc(b"123456789") == 0xE5CC
    assert crc(b"") == 0x1D0F


def test_memory_the_file_cannot_hold_is_left_out() -> None:
    plain = pid_file([Resource(4, b"\x01")], [], 1)
    assert (
        pid_file(
            [Resource(4, b"\x01"), Resource(0, b"\x02"), Resource(6, b"\x03")], [], 1
        )
        == plain
    )
    assert pid_file([Resource(4, b"\x01"), Resource(1, b"")], [], 1) == plain


@pytest.mark.parametrize(
    ("resources", "properties", "message"),
    [
        (
            [Resource(4, b"\x01"), Resource(4, b"\x02")],
            [],
            "Two memory images of object 4",
        ),
        ([], [(6, 1, b"\x00")], "No property of object 6"),
        ([Resource(2, b"\x00")], [], "no entry count"),
        ([], [(0, p, b"") for p in range(662)], "Too many properties"),
    ],
)
def test_invalid_input_is_refused(
    resources: list[Resource], properties: list[tuple[int, int, bytes]], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        pid_file(resources, properties, 1)


def test_load_properties() -> None:
    program = synthetic().program

    def write(
        index: int | None, property_id: int, data: bytes | None
    ) -> LdCtrlWriteProp:
        return LdCtrlWriteProp(
            obj_idx=index, prop_id=property_id, verify=False, inline_data=data
        )

    def with_procedures(*procedures: LoadProceduresLoadProcedure) -> ApplicationProgram:
        static = replace(
            program.static,
            load_procedures=LoadProcedures(load_procedure=list(procedures)),
        )
        return replace(program, static=static)

    procedures = with_procedures(
        LoadProceduresLoadProcedure(merge_id=1, choice=[write(0, 9, b"\x01")]),
        LoadProceduresLoadProcedure(
            merge_id=2,
            choice=[
                LdCtrlRelSegment(lsm_idx=4, size=10, mode=1, fill=0),
                write(0, 86, b"\x00\x64"),
                write(4, 13, b"\x00\x07"),
            ],
        ),
    )
    assert load_properties(procedures) == [(0, 86, b"\x00\x64"), (4, 13, b"\x00\x07")]
    assert load_properties(program) == []
    with pytest.raises(ValueError, match="Property 52 written without object index"):
        load_properties(
            with_procedures(
                LoadProceduresLoadProcedure(
                    merge_id=2, choice=[write(None, 52, b"\x33")]
                )
            )
        )


def test_image_resources() -> None:
    image = DownloadImage(
        segments=(),
        properties=(),
        relative_segments=(
            RelativeSegment(1, b"\x00\x00"),
            RelativeSegment(2, b"\x00\x01\x00\x00\x00\x01"),
            RelativeSegment(9, b"\x00\x01\x03\x07"),
            RelativeSegment(6, b"\xff"),
        ),
        application_segments=(
            ObjectMemorySegment(4, MemorySegment(0, b"\xb0\x00")),
            ObjectMemorySegment(3, MemorySegment(0, b"\x2e\xe9\x00\x00")),
            ObjectMemorySegment(5, MemorySegment(2, b"\x01")),
        ),
    )
    # The group object table replaces the code segment of its object.
    assert image_resources(image) == [
        Resource(4, b"\xb0\x00"),
        Resource(5, b"\x01", 2),
        Resource(1, b"\x00\x00"),
        Resource(2, b"\x00\x01\x00\x00\x00\x01"),
        Resource(3, b"\x00\x01\x03\x07"),
    ]


# -- the SmartTouch 7 product (an optional local file) -----------------------------------


@cache
def _product() -> Registry | None:
    path = fixture_path(PRODUCT)
    return load(path) if path.is_file() else None


def test_file_of_the_smarttouch_application() -> None:
    found = _product()
    if found is None:
        pytest.skip(f"Local SmartTouch product file unavailable: {PRODUCT}")
    application = found.applications[APP]
    assert load_properties(application.program) == PROPERTIES
    image = with_second_program(
        build_image(
            application, group_communication=GroupCommunication(0x110A, links=())
        ),
        found.applications["M-0007_A-6136-33-C695"],
    )
    data = pid_file(
        image_resources(image), load_properties(application.program), 0x110A
    )
    resources = _resources(data)
    assert [(kind, len(memory)) for kind, _, memory, *_ in resources] == [
        (2, 427394),
        (3, 34),
        (4, 2),
        (5, 2),
        (6, len(image.relative_segments[2].data)),
    ]
    assert resources[0][2] == next(
        s.memory.data for s in image.application_segments if s.object_index == 4
    )
    assert all(mask is None for _, _, _, mask, *_ in resources)
    assert _properties(data) == [PROPERTIES[i] for i in (2, 1, 0, 3, 4, 5)]
