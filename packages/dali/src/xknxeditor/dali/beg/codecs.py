"""How a parameter value maps to the bytes of the DALI answer it is read from and of
the command it is written with. A parameter's byte codes say which bytes: 0 to 9 a
byte, 10 to 19 a nibble, 20 and 21 fade time and rate, 30 to 32 push-button
actions, 60 minutes and seconds, 80, 128 and 130 colour temperatures, 253 an arc
power level in percent, 255 presence of an answer, 256 a 16-bit value, above 2000
a memory location (bank * 1000 + offset; several codes for a multi-byte value)."""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache

from xknxeditor.dali.beg.blob import ParameterRow
from xknxeditor.dali.beg.catalog import ParameterDefinition
from xknxeditor.dali.beg.data.commands import COMMANDS
from xknxeditor.dali.beg.parameters import MASK

# fmt: off
PERCENT_TO_DAPC: tuple[int, ...] = (
    0, 86, 110, 125, 136, 145, 151, 157, 162, 166, 170, 173, 177, 179, 182, 185, 187,
    189, 191, 193, 195, 197, 199, 200, 201, 203, 204, 205, 207, 208, 210, 211, 212,
    213, 214, 215, 216, 217, 218, 219, 220, 221, 222, 223, 224, 225, 225, 226, 227,
    228, 228, 229, 230, 231, 231, 232, 232, 233, 234, 234, 235, 235, 236, 236, 237,
    238, 238, 239, 239, 240, 240, 241, 242, 242, 243, 243, 244, 244, 244, 245, 246,
    246, 246, 247, 247, 248, 248, 249, 249, 249, 250, 250, 251, 251, 252, 252, 252,
    253, 253, 254, 254,
)
"""Arc power level of each percentage 0 to 100."""

DAPC_TO_PERCENT: tuple[int, ...] = (
    0, *[1] * 100, *[2] * 19, *[3] * 12, *[4] * 9, *[5] * 7, *[6] * 6, *[7] * 6,
    *[8] * 4, *[9] * 4, *[10] * 4, *[11] * 3, *[12] * 3, *[13] * 3, *[14] * 3,
    15, 15, 16, 16, 16, 17, 17, 18, 18, 19, 19, 20, 21, 21, 22, 22, 23, 24, 24, 25,
    26, 26, 27, 28, 28, 29, 30, 31, 32, 33, 34, 34, 35, 36, 37, 38, 40, 41, 42, 43,
    44, 45, 47, 48, 49, 50, 52, 53, 55, 56, 58, 59, 61, 63, 65, 66, 68, 70, 72, 74,
    76, 78, 80, 83, 85, 87, 90, 92, 95, 97, 100,
)
"""Percentage of each arc power level 0 to 254."""
# fmt: on

# Push-button action codes of the answer byte, and back.
_ACTIONS_SHORT = (0, 2, 3, 4, 5, 7, 10, 11, 13, 14, 8, 9, 12, 1, 6)
_ACTIONS_LONG = (3, 4, 5, 6, 7, 9, 12, 13, 15, 16, 10, 11, 14, 8, 0, 1, 2)
_ACTIONS_SHORT_BACK = (0, 13, 1, 2, 3, 4, 14, 5, 10, 11, 6, 7, 12, 8, 9)
_ACTIONS_LONG_BACK = (14, 15, 16, 0, 1, 2, 3, 4, 13, 5, 10, 11, 6, 7, 12, 8, 9)


def dapc_to_percent(level: int) -> int:
    """The percentage of an arc power level; 255 (mask) gives 101."""
    return MASK if level == 255 else DAPC_TO_PERCENT[level]


def percent_to_dapc(percent: int) -> int:
    """The arc power level of a percentage; 101 and 255 give the mask 255."""
    return 255 if percent in (MASK, 255) else PERCENT_TO_DAPC[percent]


def memory_location(code: int) -> tuple[int, int]:
    """Memory bank and offset of a memory byte code (above 2000)."""
    return divmod(code, 1000)


@cache
def _answer_types() -> dict[str, str]:
    return {command.name: command.answer_type for command in COMMANDS}


def _byte(data: Sequence[int], index: int) -> int:
    return data[index] if index < len(data) else 0


def decode_parameter(
    definition: ParameterDefinition, data: Sequence[int]
) -> int | None:
    """The value of a parameter from the answer bytes of a received answer of its
    read command (for a multi-byte memory value, the bytes read from its locations in
    order). Missing bytes of a fixed layout count as 0, as in the app; None where the
    app cannot take a value from the answer (byte index or action code out of range,
    a code without a reading)."""
    codes = definition.codes
    if len(codes) == 2:
        return _byte(data, 0) << 8 | _byte(data, 1)
    if len(codes) != 1:
        return None
    code = codes[0]
    if _answer_types().get(definition.read_type) == "binary":
        data = [(_byte(data, 0) >> bit) & 1 for bit in range(8)]
    if code == 255:
        return 1
    if code == 256:
        return _byte(data, 0) * 256 + _byte(data, 1)
    if code == 253:
        return dapc_to_percent(_byte(data, 0))
    if code == 60:
        return _byte(data, 1) * 60 + _byte(data, 2)
    if code == 80:
        if _byte(data, 0) == 255:
            return 255
        mirek = _byte(data, 0) << 8 | _byte(data, 1)
        return 1000000 // mirek if mirek else 6535
    if code == 40:
        return _byte(data, 0) << 8 | _byte(data, 1)
    if code == 20:
        return _byte(data, 0) >> 4
    if code == 21:
        return _byte(data, 0) & 0x0F
    if 10 <= code <= 19:
        index, high = divmod(code % 10, 2)
        if index >= len(data):
            return None
        return data[index] >> 4 if high else data[index] & 0x0F
    if code in (30, 31, 32):
        index = 0 if code == 30 else 1
        if index >= len(data):
            return None
        action = data[index]
        if code == 32 and action > 14:
            action = 0
        table = _ACTIONS_LONG if code == 31 else _ACTIONS_SHORT
        return table[action] if action < len(table) else None
    if code > 2000:
        return data[0] if data else None
    if code < len(data):
        if code == 0 and "SCENE" in definition.name and "SBA" in definition.section:
            return dapc_to_percent(data[0])
        return data[code]
    return None


def _set(data: list[int], index: int, value: int) -> None:
    data.extend([0] * (index + 1 - len(data)))
    data[index] = value


def encode_parameter(
    definition: ParameterDefinition, row: ParameterRow, data: Sequence[int] = ()
) -> tuple[int, ...]:
    """The bytes the write command of a parameter sends, starting from ``data``, the
    bytes other parameters of the same command and section already put there.
    A colour temperature limit gives mirek low and high byte, 1 for the warm limit
    (code 128) or 0 for the cool one (130), and 0."""
    codes = definition.codes
    value = row.value
    if len(codes) == 2:
        return (value >> 8 & 0xFF, value & 0xFF)
    if len(codes) != 1:
        raise ValueError(f"no encoding for the byte codes {codes}")
    code = {20: 0, 21: 1}.get(codes[0], codes[0])
    out = list(data)
    if code == 256:
        return (value // 256 & 0xFF, value % 256)
    if code == 253:
        return (percent_to_dapc(value),)
    if code == 60:
        _set(out, 2, value % 60)
        out[1] = value // 60
        return tuple(out)
    if 10 <= code <= 19:
        index, high = divmod(code % 10, 2)
        _set(out, index, _byte(out, index))
        if high:
            out[index] = (out[index] & 0x0F) + (value << 4)
        else:
            out[index] = (out[index] & 0xF0) + value
        return tuple(out)
    if code in (30, 31, 32):
        table = _ACTIONS_LONG_BACK if code == 31 else _ACTIONS_SHORT_BACK
        _set(out, 0 if code == 30 else 1, table[value])
        return tuple(out)
    if code == 80:
        mirek = 1000000 // value
        return (mirek & 0xFF, mirek >> 8 & 0xFF)
    if "LNG_PARAM_INSTANCE_ACTIVE" in definition.name:
        return (definition.instance or 0,)
    if (
        definition.name != "LNG_PARAM_INSTANCE_GROUP"
        and "_INSTANCE_" in definition.name
    ):
        return (value,)
    if code < len(out):
        out[code] = value
        return tuple(out)
    if code in (128, 130):
        mirek = 1000000 // (value or 4000)
        return (mirek & 0xFF, mirek >> 8 & 0xFF, int(code == 128), 0)
    if code > 2000:
        return (value,)
    if code <= 9:
        _set(out, code, value)
        return tuple(out)
    raise ValueError(f"no encoding for the byte code {code}")
