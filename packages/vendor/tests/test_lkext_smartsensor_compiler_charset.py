"""The display character set of the SmartSensor: from the S19 text of the device data to the
form the configuration compiler reads.

The synthetic expectations follow the glyph layouts, not the code under test. The original
compiler output and its project are optional local test data.
"""

import zipfile

import pytest
from lkext_smartsensor_compiler_support import DEVICE, ORACLE, PROJECT

from xknxeditor.vendor.lkext import LkExtError, read_blob
from xknxeditor.vendor.lkext.smartsensor.charset import CHARSET_SIZE, convert_charset
from xknxeditor.vendor.lkext.x19 import parse_hex, read_x19

FONT = 0x100D6 + 25  # the character set in the display block


def s19(address: int, data: bytes) -> str:
    raw = bytes((len(data) + 3,)) + address.to_bytes(2, "big") + data
    return "S1" + (raw + bytes((0xFF - sum(raw) & 0xFF,))).hex().upper()


def glyph(*pixels: tuple[int, int]) -> bytes:
    """A 12-byte source glyph with the pixels (column, row) set: one big-endian word per
    column, bit 0 the top row."""
    columns = [0] * 6
    for column, row in pixels:
        columns[column] |= 1 << row
    return b"".join(word.to_bytes(2, "big") for word in columns)


def converted(*pixels: tuple[int, int], index: int = 0) -> bytes:
    """The compiled glyph ``index`` of a character set holding only that glyph."""
    text = "SX Version: 1. 0\r\nS00600004844521B\r\n" + s19(12 * index, glyph(*pixels))
    result = convert_charset((text + "\r\nS9030000FC\r\n").encode("latin-1"))
    assert len(result) == CHARSET_SIZE
    return result[8 * index : 8 * index + 8]


def test_top_rows_one_byte_per_column() -> None:
    assert converted((0, 0)) == bytes((0x80, 0, 0, 0, 0, 0, 0, 0))
    assert converted((0, 7), (5, 1)) == bytes((0x01, 0, 0, 0, 0, 0x40, 0, 0))


def test_rows_8_and_9_two_bits_per_column() -> None:
    assert converted((0, 8), (0, 9)) == bytes((0, 0, 0, 0, 0, 0, 0xC0, 0))
    assert converted((3, 9)) == bytes((0, 0, 0, 0, 0, 0, 0x01, 0))
    assert converted((4, 8), (5, 9)) == bytes((0, 0, 0, 0, 0, 0, 0, 0x90))


def test_glyph_position() -> None:
    assert converted((2, 3), index=0x41) == bytes((0, 0, 0x10, 0, 0, 0, 0, 0))


def test_bytes_missing_from_the_records_read_as_set() -> None:
    assert convert_charset(b"") == b"\xff" * CHARSET_SIZE


def test_malformed_record() -> None:
    with pytest.raises(LkExtError):
        convert_charset(b"S1050000ZZ\r\n")


def test_original_character_set() -> None:
    if not (PROJECT.is_file() and ORACLE.is_file()):
        pytest.skip("Optional original compiler output is not installed")
    with zipfile.ZipFile(PROJECT) as project:
        stream = read_blob(project.read(DEVICE)).stream
    assert stream is not None
    font = parse_hex(read_x19(ORACLE.read_bytes()).section("UserSoftwareRBG"))
    expected = bytes(font[FONT + i] for i in range(CHARSET_SIZE))
    assert convert_charset(stream.section("CharSet").content) == expected
