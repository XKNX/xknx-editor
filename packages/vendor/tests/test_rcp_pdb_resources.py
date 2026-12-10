"""Build small managed resource streams entirely from invented data."""

import struct

import pytest

from xknxeditor.vendor.rcp.pdb import PdbError
from xknxeditor.vendor.rcp.pdb.resources import Reader, read_resources


def _seven(value: int) -> bytes:
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def _string(value: str, encoding: str = "utf-8") -> bytes:
    data = value.encode(encoding)
    return _seven(len(data)) + data


def resources(
    version: int, entries: list[tuple[str, bytes]], types: tuple[str, ...] = ()
) -> bytes:
    data = struct.pack("<IIIIII", 0xBEEFCACE, 1, 0, version, len(entries), len(types))
    data += b"".join(_string(t) for t in types)
    data += b"\0" * (-len(data) % 8)
    names, values = bytearray(), bytearray()
    positions: list[int] = []
    for key, value in entries:
        positions.append(len(names))
        names += _string(key, "utf-16-le") + struct.pack("<I", len(values))
        values += value
    data += b"\0" * (4 * len(entries))
    data += b"".join(struct.pack("<I", pos) for pos in positions)
    data += struct.pack("<I", len(data) + 4 + len(names))
    return data + names + values


@pytest.mark.parametrize("version", [1, 2])
def test_unicode_strings_and_opaque_objects(version: int) -> None:
    kind = b"\0" if version == 1 else b"\x01"
    types = (
        ("System.String, Example", "Example.Opaque")
        if version == 1
        else ("Example.Opaque",)
    )
    opaque = b"\x01" if version == 1 else b"\x40"
    stream = resources(
        version,
        [
            ("Caption", kind + _string("Größe 日本語")),
            ("Other", opaque + b"never decode this"),
        ],
        types,
    )
    result = read_resources(stream)
    assert result.strings == {"Caption": "Größe 日本語"}
    assert result.other_types == {"Other": "Example.Opaque"}


def test_null_resource_v1() -> None:
    result = read_resources(resources(1, [("Empty", b"\xff\xff\xff\xff\x0f")]))
    assert result.other_types == {"Empty": "null"}


def test_seven_bit_length_above_127() -> None:
    result = read_resources(resources(2, [("Long", b"\x01" + _string("a" * 300))]))
    assert result.strings["Long"] == "a" * 300


def test_every_truncation_fails() -> None:
    valid = resources(2, [("A", b"\x01" + _string("Value"))])
    for size in range(len(valid)):
        with pytest.raises(PdbError):
            read_resources(valid[:size])


@pytest.mark.parametrize(
    "payload", [b"\xff\xff\xff\xff\xff", b"\xff\xff\xff\xff\x10", b"\x80"]
)
def test_invalid_seven_bit_integer(payload: bytes) -> None:
    with pytest.raises(PdbError):
        Reader(payload).seven_bit()


def test_duplicate_names_and_bad_type_indices() -> None:
    for data in [
        resources(2, [("A", b"\x01\x00"), ("A", b"\x01\x00")]),
        resources(1, [("A", b"\x00\x00")]),
        resources(2, [("A", b"\x40\x00")]),
        resources(2, [("A", b"\x01\x01\xff")]),
    ]:
        with pytest.raises(PdbError):
            read_resources(data)


def test_entry_count_limit() -> None:
    data = bytearray(resources(2, []))
    struct.pack_into("<I", data, 16, 0x7FFFFFFF)
    with pytest.raises(PdbError, match="count limit"):
        read_resources(bytes(data))
