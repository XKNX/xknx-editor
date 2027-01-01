"""Numbers typed into and shown in the plug-in configurations."""

import re
import struct
from decimal import Decimal, InvalidOperation

_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?")
_INTEGER = re.compile(r"[+-]?[0-9]+")


def parse_decimal(text: str) -> Decimal:
    """The number in ``text``, with a point or a comma as its only separator."""
    text = text.strip()
    try:
        if _DECIMAL.fullmatch(text):
            return Decimal(text.replace(",", "."))
    except InvalidOperation:  # an exponent beyond every limit
        pass
    raise ValueError(f"{text!r} is not a number")


def parse_integer(text: str) -> int:
    text = text.strip()
    try:
        if _INTEGER.fullmatch(text):
            return int(text)
    except ValueError:  # more digits than Python converts
        pass
    raise ValueError(f"{text!r} is not a whole number")


def float32(value: float) -> float:
    try:
        return struct.unpack(">f", struct.pack(">f", value))[0]
    except (OverflowError, struct.error) as exc:
        raise ValueError("number exceeds float32 range") from exc


def float32_text(value: float) -> str:
    """The shortest decimal number that is the same 32-bit float as ``value``."""
    single = float32(value)
    for digits in range(1, 9):
        text = f"{single:.{digits}g}"
        try:
            if float32(float(text)) == single:
                break
        except ValueError:  # rounded up beyond the largest 32-bit float
            continue
    else:
        text = f"{single:.9g}"
    return format(Decimal(text), "f")


def in_float32_range(value: float, low: float, high: float) -> bool:
    """Whether ``value`` as a 32-bit float is from ``low`` to ``high``."""
    try:
        return float32(low) <= float32(value) <= float32(high)
    except ValueError:  # beyond every 32-bit float
        return False
