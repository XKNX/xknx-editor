"""The character set of the SmartSensor display.

The device data keeps it as Motorola S19 text (the ``CharSet`` section): 256 glyphs of 12 bytes,
six big-endian 16-bit column words each, bit 0 the top row. The configuration compiler reads it
in the form ``convert_charset`` returns: 256 glyphs of 8 bytes.
"""

from __future__ import annotations

from xknxeditor.vendor.lkext.x19 import parse_hex

__all__ = ["CHARSET_SIZE", "convert_charset"]

CHARSET_SIZE = 0x800
_SOURCE_SIZE = 0xC00
_GLYPH_SIZE = 12
_COLUMNS = 6


def convert_charset(s19: bytes) -> bytes:
    """The character set as the compiler reads it, from its S19 text.

    Bytes the records leave out read as 0xFF. A compiled glyph holds the top eight rows of the
    six columns (one byte per column, the top row in bit 7), then rows 8 and 9 of the columns
    two bits each: columns 0 to 3 in the seventh byte, 4 and 5 in the eighth. Raises
    ``LkExtError`` for a malformed record.
    """
    data = parse_hex(s19.decode("latin-1").split("\n"))
    memory = bytes(data.get(address, 0xFF) for address in range(_SOURCE_SIZE))
    result = bytearray()
    for start in range(0, _SOURCE_SIZE, _GLYPH_SIZE):
        glyph = memory[start : start + _GLYPH_SIZE]
        top = [_reversed(glyph[2 * column + 1]) for column in range(_COLUMNS)]
        bottom = [_reversed(glyph[2 * column]) for column in range(_COLUMNS)]
        result += bytes(top)
        result.append(bottom[0] | bottom[1] >> 2 | bottom[2] >> 4 | bottom[3] >> 6)
        result.append(bottom[4] | bottom[5] >> 2)
    return bytes(result)


def _reversed(value: int) -> int:
    return int(f"{value:08b}"[::-1], 2)
