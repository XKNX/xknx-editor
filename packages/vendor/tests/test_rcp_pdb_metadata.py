"""Minimal byte-built PE and CLI headers for defensive parsing checks."""

import struct

import pytest

from xknxeditor.vendor.rcp.pdb import PdbError
from xknxeditor.vendor.rcp.pdb.metadata import _Image


def _image() -> bytearray:
    image = bytearray(0x600)
    image[:2] = b"MZ"
    struct.pack_into("<I", image, 60, 0x80)
    image[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", image, 0x86, 1)
    struct.pack_into("<H", image, 0x94, 0xE0)
    struct.pack_into("<H", image, 0x98, 0x10B)
    struct.pack_into("<I", image, 0xF4, 16)
    struct.pack_into("<II", image, 0x168, 0x2000, 72)
    struct.pack_into("<III", image, 0x184, 0x2000, 0x400, 0x200)
    struct.pack_into("<II", image, 0x208, 0x2080, 0x80)
    struct.pack_into("<IHHII", image, 0x280, 0x424A5342, 1, 1, 0, 4)
    image[0x290:0x294] = b"v1\0\0"
    struct.pack_into("<HHII", image, 0x294, 0, 1, 0x28, 0x20)
    image[0x2A0:0x2A4] = b"#~\0\0"
    return image


def test_pe_section_translation_is_bounded() -> None:
    image = _Image(bytes(_image()))
    assert image.offset(0x2080, 4) == 0x280
    assert image.rva(0x2080, 4) == b"BSJB"
    for address, size in [(0x1FFF, 4), (0x23FF, 2), (0x2400, 1)]:
        with pytest.raises(PdbError):
            image.rva(address, size)


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        (60, 0xFFFFFFF0),
        (0x18C, 0xFFFFFFF0),
        (0x208, 0xFFFFFFF0),
        (0x20C, 0xFFFFFFF0),
        (0x28C, 0xFFFFFFF0),
        (0x298, 0xFFFFFFF0),
        (0x29C, 0xFFFFFFF0),
    ],
)
def test_bad_pe_and_metadata_spans_fail_before_metadata_loading(
    offset: int, value: int
) -> None:
    image = _image()
    struct.pack_into("<I", image, offset, value)
    with pytest.raises(PdbError):
        _Image(bytes(image))


def test_metadata_row_bomb_is_rejected() -> None:
    image = _image()
    struct.pack_into("<Q", image, 0x2B0, 1)
    struct.pack_into("<I", image, 0x2C0, 0x7FFFFFFF)
    with pytest.raises(PdbError, match="row count limit"):
        _Image(bytes(image))


def test_generic_signature_preserves_type_and_argument_identity() -> None:
    from xknxeditor.vendor.rcp.pdb.metadata import Assembly

    assembly = Assembly.__new__(Assembly)
    assembly.type_tokens = {0x01000001: 1}
    assembly.names = {1: "Example.List`1"}
    signature = assembly.signature(bytes.fromhex("06 15 12 05 01 08"))
    assert signature.result == "Example.List`1<i4>"
    signature = assembly.signature(bytes.fromhex("00 02 01 13 00 1e 01"))
    assert signature.parameters == ("!0", "!!1")
    with pytest.raises(PdbError, match="Generic argument"):
        assembly.signature(bytes.fromhex("06 15 12 05 00"))
    with pytest.raises(PdbError):
        assembly.signature(bytes.fromhex("06 15 12 05 01"))
