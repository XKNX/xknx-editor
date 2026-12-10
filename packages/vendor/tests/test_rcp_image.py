"""Synthetic resource image vectors and malformed region boundaries."""

import struct
from dataclasses import replace

import pytest

from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.image import Image, Property, Relocation, Resource, crc


def example() -> Image:
    return Image(
        3,
        0x1234,
        0x5678,
        0x17B0,
        2,
        (Resource(5, 0x5A1000, b"123456789"),),
        (Property(0, 52, b"\x33"),),
    )


def test_header_directory_checksum_and_property_vector() -> None:
    expected = bytes.fromhex(
        "030034127856b017020001001600000001003f000000"
        "0500000000105a0009000000360000000000000000000000000000000000cce5"
        "313233343536373839"
        "00003400010033"
    )
    assert crc(b"") == 0x1D0F
    assert crc(b"123456789") == 0xE5CC
    assert example().write() == expected
    assert Image.read(expected) == example()


@pytest.mark.parametrize("version", [2, 3])
def test_masks_and_multiple_resource_relocation_offsets(version: int) -> None:
    image = Image(
        version,
        0,
        0,
        0x17B0,
        0,
        (
            Resource(4, 0x4000, b"abcd", b"\xff\x00\x0f\xf0", (Relocation(0, 198, 2),)),
            Resource(5, 0x5A1000, b"1234", relocations=(Relocation(2, 1, 3),)),
            Resource(6, 0, b""),
        ),
        (Property(5, 13, b"xyz"), Property(0, 73, b"\xef")),
    )
    data = image.write()
    assert Image.read(data) == image
    first_offset = struct.unpack_from("<I", data, 22 + 24)[0]
    second_offset = struct.unpack_from("<I", data, 54 + 24)[0]
    assert second_offset == first_offset + 8
    assert data[first_offset : second_offset + 8] == bytes.fromhex(
        "00000000c60002000200000001000300"
    )


def test_only_address_header_changes_when_destination_changes() -> None:
    original = example().write()
    changed = replace(example(), individual_address=0x1122).write()
    assert [
        i
        for i, pair in enumerate(zip(original, changed, strict=True))
        if pair[0] != pair[1]
    ] == [2, 3]


@pytest.mark.parametrize(
    "offset,value", [(12, 0), (18, 0), (22 + 12, 22), (22 + 8, 1000), (22 + 24, 1)]
)
def test_invalid_offsets_sizes_and_overlap(offset: int, value: int) -> None:
    data = bytearray(example().write())
    struct.pack_into("<I", data, offset, value)
    with pytest.raises(RcpError):
        Image.read(bytes(data))


def test_corrupt_checksum_and_unaccounted_bytes() -> None:
    data = bytearray(example().write())
    data[54] ^= 1
    with pytest.raises(RcpError, match="checksum"):
        Image.read(bytes(data))
    with pytest.raises(RcpError, match="trailing"):
        Image.read(example().write() + b"\0")


@pytest.mark.parametrize(
    "resource",
    [
        Resource(4, 0, b"ab", b"\xff"),
        Resource(4, (1 << 32) - 1, b"ab"),
        Resource(3, 0, b"ab"),
        Resource(4, 0, b"ab", relocations=(Relocation(2, 1, 0),)),
    ],
)
def test_invalid_resource_is_refused_before_writing(resource: Resource) -> None:
    with pytest.raises(RcpError):
        replace(example(), resources=(resource,)).write()


def test_duplicate_resources_and_properties() -> None:
    with pytest.raises(RcpError, match="unique ascending"):
        replace(example(), resources=example().resources * 2).write()
    with pytest.raises(RcpError, match="Duplicate image property"):
        replace(example(), properties=example().properties * 2).write()


def test_empty_image_and_empty_property_payload() -> None:
    empty = Image(2, 0, 0, 0, 0, ())
    assert len(empty.write()) == 22
    assert Image.read(empty.write()) == empty
    properties = replace(empty, properties=(Property(0, 1, b""),))
    assert Image.read(properties.write()) == properties
