"""Synthetic instruction streams and malformed method headers."""

import struct

import pytest

from xknxeditor.vendor.rcp.pdb.il import (
    ExceptionRegion,
    IlError,
    decode_il,
    read_body,
    read_exception_section,
)


def test_constants_tokens_and_two_byte_opcodes() -> None:
    code = b"\x1f\xfe\x21" + struct.pack("<q", -(1 << 40))
    code += b"\x22" + struct.pack("<f", 1.25)
    code += b"\x72" + struct.pack("<I", 0x70000001) + b"\xfe\x01\x2a"
    instructions = decode_il(code)
    assert [(i.offset, i.opcode) for i in instructions] == [
        (0, "ldc.i4.s"),
        (2, "ldc.i8"),
        (11, "ldc.r4"),
        (16, "ldstr"),
        (21, "ceq"),
        (23, "ret"),
    ]
    assert [i.operand for i in instructions] == [
        -2,
        -(1 << 40),
        1.25,
        0x70000001,
        None,
        None,
    ]


def test_signed_branches_and_switch_targets() -> None:
    assert decode_il(b"\x00\x2b\xfd")[1].operand == 0
    code = b"\x45" + struct.pack("<Iii", 2, 0, 1) + b"\x00\x2a"
    assert decode_il(code)[0].operand == (13, 14)


@pytest.mark.parametrize(
    "code",
    [
        b"\xfe",
        b"\x24",
        b"\x20\x00",
        b"\x2b\x7f",
        b"\x2b\xff",
        b"\x45\xff\xff\xff\xff",
        b"\x45\x01\x00\x00\x00\x00",
    ],
)
def test_invalid_instructions_are_located(code: bytes) -> None:
    with pytest.raises(IlError, match="IL_0000"):
        decode_il(code)


def test_tiny_and_fat_bodies() -> None:
    assert read_body(b"\x06\x2a").code == b"\x2a"
    header = struct.pack("<HHII", 0x301B, 12, 1, 0x11000001)
    body = read_body(header + b"\x2a")
    assert (body.code, body.max_stack, body.local_signature, body.has_sections) == (
        b"\x2a",
        12,
        0x11000001,
        True,
    )


@pytest.mark.parametrize("fat", [False, True])
def test_exception_regions_are_bounded_and_preserve_catch_tokens(fat: bool) -> None:
    clause = (0, 4, 20, 24, 3, 0x01000002)
    payload = struct.pack("<6I" if fat else "<HHBHBI", *clause)
    data = bytes([0x41 if fat else 1, len(payload) + 4, 0, 0]) + payload
    assert read_exception_section(data, 30) == (ExceptionRegion(*clause),)
    with pytest.raises(IlError, match="outside method"):
        read_exception_section(data, 26)
    with pytest.raises(IlError, match="size"):
        read_exception_section(data[:-1], 30)


@pytest.mark.parametrize(
    "data", [b"", b"\x01\x03\0\0", b"\x02\x04\0\0", b"\x01\x05\0\0\0"]
)
def test_invalid_exception_sections(data: bytes) -> None:
    with pytest.raises(IlError):
        read_exception_section(data, 30)


@pytest.mark.parametrize(
    "data",
    [b"", b"\x00", b"\x0a\x2a", b"\x03", struct.pack("<HHII", 0x3003, 8, 1 << 30, 0)],
)
def test_bad_method_headers(data: bytes) -> None:
    with pytest.raises(IlError):
        read_body(data)
