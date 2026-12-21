"""Part 13, the tables the display controller's blocks share: its texts, its datapoints and its
register table, and the conversions of text values."""

from __future__ import annotations

import math
import re
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from xknxeditor.vendor.lkext.asm import Block
from xknxeditor.vendor.lkext.blob import ENCODING
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    CompilerError,
    Context,
    enum_text,
)

__all__ = [
    "LINE_SLOTS",
    "ONE",
    "PERCENT",
    "Datapoint",
    "Texts",
    "add_datapoint",
    "ansi",
    "choice",
    "enum_error",
    "float_bits",
    "float_value",
    "ftol",
    "invalid_value",
    "longest",
    "scan_unsigned",
    "str_to_float",
    "str_to_int",
    "write_datapoints",
    "write_register_table",
]

ONE = 0x3F800000  # 1.0 as float32
PERCENT = 0x3EC8C8C9  # 100/255 as float32
LINE_SLOTS = 240
_ALARM_SLOTS = 12
_CALL_SLOTS = 20
_TEXT_WIDTH = 22
_ENUM_START = 0x16100

_MAX_DATAPOINTS = 180
_DATAPOINT_SIZE = 26
# The low and high nibble every writer gives the datapoint's packed byte (1 and 0).
_DATAPOINT_NIBBLES = 0x01

_REGISTER_SIZES = frozenset((*range(15), 22, 23, 24, 33))
# Storage kind and address of the registers with a fixed place, by register id.
_REGISTER_PLACES: dict[int, tuple[int, int]] = {
    0x00: (2, 0x1DFF4),
    0x01: (1, 0x00),
    0x02: (0, 0xB00),
    0x03: (1, 0x01),
    0x04: (1, 0x02),
    0x05: (0, 0xB02),
    0x06: (0, 0xB06),
    0x07: (0, 0xB08),
    0x08: (1, 0x06),
    0x09: (1, 0x06),
    0x0A: (1, 0x07),
    0x0B: (1, 0x0F),
    0x0C: (1, 0x17),
    0x0D: (1, 0x19),
    0x0E: (1, 0x1B),
    0x0F: (1, 0x23),
    0x10: (1, 0x2B),
    0x11: (1, 0x33),
    0x12: (1, 0x3B),
    0x13: (1, 0x43),
    0x14: (0, 0xB0A),
    0x15: (0, 0xB0C),
    0x16: (0, 0xB0E),
    0x17: (0, 0xB0F),
    0x18: (0, 0xB10),
    0x19: (0, 0xB12),
    0x1A: (0, 0xB14),
    0x1B: (0, 0xB16),
    0x1C: (0, 0xB18),
    0x1D: (0, 0xB1A),
    0x1E: (0, 0xB1C),
    0x1F: (0, 0x1D),
    0x20: (0, 0xB1E),
    0x21: (0, 0xB1F),
    0x22: (0, 0xB22),
    0x23: (0, 0xB25),
    0x24: (0, 0xB26),
    0x25: (0, 0xB27),
    0x26: (0, 0xB28),
    0x27: (0, 0xB29),
    0x28: (0, 0xB2D),
    0x29: (0, 0xB31),
    0x2A: (0, 0xB34),
    0x2B: (0, 0xB36),
    0x2C: (0, 0xB38),
    0x2D: (0, 0xB39),
    0xFE: (0, 0x10E8),
}
# Registers placed one after the other: first and last id, start address.
_POOL_A = (0x2E, 0x39, 0xB3A)
_POOL_B = (0x3A, 0xCD, 0xB6B)
_POOL_B_END = 0x10E8
_SKIPPED_TARGET = 1

_INT = re.compile(r" *([+-]?)(?:\$([0-9A-Fa-f]+)|([0-9]+))")
_FLOAT = re.compile(
    r" *[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[Ee][+-]?[0-9]+)? *"
)
_UNSIGNED = re.compile(r"[ \t\n\v\f\r]*([+-]?)([0-9]+)")


def ansi(text: str) -> bytes:
    """The text as the plug-in's single-byte strings hold it."""
    return text.encode(ENCODING, "surrogateescape")


def longest(*texts: str) -> int:
    """The length of the longest text, as a byte."""
    return max(len(ansi(text)) for text in texts) & 0xFF


class Texts:
    """The display texts: line, alarm and call texts in two languages and the value texts
    (``enums``), whose addresses the blocks referring to them hold."""

    def __init__(self, first: str, second: str) -> None:
        self.lines = ([""] * LINE_SLOTS, [""] * LINE_SLOTS)
        self.alarms = ([""] * _ALARM_SLOTS, [""] * _ALARM_SLOTS)
        self.calls = ([""] * _CALL_SLOTS, [""] * _CALL_SLOTS)
        self.enums: list[str] = []
        self.address = _ENUM_START
        self.add_enums(first, second)

    def set_line(self, slot: int, first: str, second: str) -> None:
        _set(self.lines, slot, first, second)

    def set_alarm(self, slot: int, first: str, second: str) -> None:
        _set(self.alarms, slot, first, second)

    def set_call(self, slot: int, first: str, second: str) -> None:
        _set(self.calls, slot, first, second)

    def add_enums(self, *texts: str, advance: int | None = None) -> int:
        """Appends value texts and moves the address on by ``advance`` (by their size when
        None); returns the address of the first."""
        address = self.address
        self.enums += texts
        if advance is None:
            advance = sum(len(ansi(text)) + 1 for text in texts)
        self.address += advance
        return address

    def write(self, ctx: Context) -> None:
        """The two language blocks (22 bytes per text, zero padded, truncated without
        terminator) and the value texts, each zero terminated."""
        for language, name in enumerate(("UserRBGeTexteSpr1", "UserRBGeTexteSpr2")):
            block = ctx.blocks[name]
            for texts in (self.lines, self.alarms, self.calls):
                for text in texts[language]:
                    block.add(_fixed(ansi(text), _TEXT_WIDTH))
        block = ctx.blocks["UserRBGeTexteEnum"]
        for text in self.enums:
            raw = ansi(text)
            block.add(_fixed(raw, len(raw) + 1))


def _set(
    texts: tuple[list[str], list[str]], slot: int, first: str, second: str
) -> None:
    if not 0 <= slot < len(texts[0]):
        raise CompilerError(
            f"Text slot {slot} is out of range", "Index überschreitet das Listenende"
        )
    texts[0][slot] = first
    texts[1][slot] = second


def _fixed(raw: bytes, width: int) -> bytes:
    """``width`` bytes: the text up to its first NUL, cut to ``width``, zero padded."""
    return raw.split(b"\0")[0][:width].ljust(width, b"\0")


@dataclass(eq=False)
class Datapoint:
    """An entry of the datapoint table: its number (1-based), its type, the auxiliary byte
    and 24-bit value a type 0 datapoint has, and six double words (the first only written
    for the other types)."""

    number: int
    kind: int
    aux: int
    value: int
    words: list[int]


def add_datapoint(datapoints: list[Datapoint], datapoint: Datapoint) -> None:
    datapoints.append(datapoint)
    if len(datapoints) > _MAX_DATAPOINTS:
        raise CompilerError(
            f"More than {_MAX_DATAPOINTS} datapoints",
            "Zu viele Datenpunke im Raumbediengerät\r\n\r\n"
            "Löschen Sie einige Zeilen oder Funktionen",
        )


def write_datapoints(block: Block, datapoints: list[Datapoint]) -> None:
    """The datapoints numbered up to 180 by number, a gap zero filled; a number taken twice
    leaves a gap of 0xFFFF entries."""
    written = 0
    for datapoint in sorted(datapoints, key=lambda d: d.number):
        if datapoint.number > _MAX_DATAPOINTS:
            continue
        gap = (datapoint.number - 1 - written) & 0xFFFF
        block.fill(0, gap * _DATAPOINT_SIZE & 0xFFFF)
        written += gap + 1
        block.add(_datapoint_descriptor(datapoint))


def _datapoint_descriptor(datapoint: Datapoint) -> bytes:
    words = [value & 0xFFFFFFFF for value in datapoint.words]
    if datapoint.kind == 0:
        head = (datapoint.value & 0xFFFFFF).to_bytes(3, "little")
        head += bytes((datapoint.aux & 0xFF,))
    else:
        head = words[0].to_bytes(4, "little")
    return (
        bytes((datapoint.kind & 0xFF,))
        + head
        + b"".join(word.to_bytes(4, "little") for word in words[1:4])
        + bytes((_DATAPOINT_NIBBLES,))
        + b"".join(word.to_bytes(4, "little") for word in words[4:])
    )


def write_register_table(ctx: Context) -> None:
    """Size, storage kind and address of every register not only in the main controller, in
    the order of the main controller's register table."""
    block = ctx.blocks["UserRBGeRegisterTabelle"]
    pool_a, pool_b = _POOL_A[2], _POOL_B[2]
    for register in sorted(ctx.registers, key=lambda r: (r.module_offset, r.number)):
        record = register.record
        if record.params[15] == _SKIPPED_TARGET:
            continue
        size = record.params[7] & 0xFF
        signed = size - 0x100 if size & 0x80 else size
        if signed not in _REGISTER_SIZES:
            raise CompilerError(
                f"Register {record.handle} has the unknown size type {signed}",
                enum_text("TEnumSizeType", signed),
            )
        number = (register.datapoint + 2**31) % 2**32 - 2**31
        if number in _REGISTER_PLACES:
            kind, address = _REGISTER_PLACES[number]
        elif _POOL_A[0] <= number <= _POOL_A[1]:
            kind, address = 0, pool_a
            pool_a += size
        elif _POOL_B[0] <= number <= _POOL_B[1]:
            kind, address = 0, pool_b
            pool_b += size
            if pool_b > _POOL_B_END:
                raise CompilerError(
                    "The display's RAM for line register values is full",
                    "Nicht genügend RAM für Zeilenregisterwerte!",
                )
        else:
            raise CompilerError(
                f"Register {record.handle} has the unknown register id {number}",
                f"Ungültiger Wert für Registerwert-Speicherart! Wert: {number}",
            )
        block.add(bytes((size, kind)) + (address & 0xFFFFFFFF).to_bytes(4, "little"))


def str_to_int(text: str) -> int | None:
    """The 32-bit integer of a decimal or ``$`` hexadecimal text with optional leading blanks
    and sign; None for anything else."""
    match = _INT.fullmatch(text)
    if match is None:
        return None
    sign, hexadecimal, decimal = match.groups()
    if hexadecimal:
        value = int(hexadecimal, 16)
        if value > 0xFFFFFFFF:
            return None
        value = -value if sign == "-" else value
        return (value + 2**31) % 2**32 - 2**31
    value = -int(decimal) if sign == "-" else int(decimal)
    return value if -(2**31) <= value < 2**31 else None


def str_to_float(text: str) -> float | None:
    """The number of a decimal text (point or comma, optional exponent and blanks); None for
    anything else, also for a number beyond the floating-point range."""
    if _FLOAT.fullmatch(text) is None:
        return None
    value = float(text.strip(" ").replace(",", "."))
    return value if math.isfinite(value) else None


def scan_unsigned(text: str) -> int | None:
    """The leading unsigned 32-bit number of a text (blanks and a sign before it allowed, a
    negative number wraps around); None without one."""
    match = _UNSIGNED.match(text)
    if match is None:
        return None
    value = int(match[2])
    return (-value if match[1] == "-" else value) & 0xFFFFFFFF


def enum_error(name: str, value: int) -> CompilerError:
    """The error for byte ``value`` of enumeration ``name``."""
    signed = value - 0x100 if value & 0x80 else value
    return CompilerError(f"{name} {signed} is not supported", enum_text(name, signed))


def choice[V](name: str, value: int, options: Sequence[V]) -> V:
    """The option the low byte of ``value`` selects."""
    index = value & 0xFF
    if index >= len(options):
        raise enum_error(name, index)
    return options[index]


def float_value(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]


def float_bits(value: float) -> int:
    """The bits of ``value`` as float32, infinite beyond its range."""
    try:
        return struct.unpack("<I", struct.pack("<f", value))[0]
    except OverflowError:
        return 0xFF800000 if value < 0 else 0x7F800000


def ftol(value: Fraction) -> int:
    """The value truncated toward zero, as the low double word; 0 where it does not fit 64
    bits."""
    result = math.trunc(value)
    return result & 0xFFFFFFFF if abs(result) < 2**63 else 0


def invalid_value(handle: int, name: str, value: str) -> CompilerError:
    return CompilerError(
        f"Record {handle}: {name} {value!r} is not a number",
        "Parameter enthält ungültige Zeichen!\r\n"
        f'Handle: {handle}\r\nParameter: {name}\r\nWert: "{value}"',
    )
