"""Check a fixed parameter value against its port type and write it the way GPA does.

The engine on the X1 parses these strings when it loads a graph; a value it cannot parse stops graphs from loading.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal

BOOLEAN = {"BINARY", "BOOL"}
_INTEGERS = {
    "INTEGER": (-2**31, 2**31 - 1), "BYTE": (0, 255), "WORD": (0, 65535), "DWORD": (0, 2**32 - 1),
    "INT64": (-2**63, 2**63 - 1), "QWORD": (0, 2**64 - 1),
}
_DECIMALS = {"NUMBER", "FLOAT", "DOUBLE", "DEGREE", "PERCENT", "TEMPERATURE"}
_FREE = {"STRING", "ANY", ""}
_TIMESPAN = re.compile(r"(\d{1,7}\.)?([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d{1,7})?")
# types that are checked by their format alone; every other type is an enumeration of fixed words
STRUCTURED = BOOLEAN | set(_INTEGERS) | _DECIMALS | _FREE | {"TIMESPAN"}


def normalise(port_type: str | None, value, known: set[str] | None = None) -> str:
    """The string to store for ``value``; ValueError if the port type cannot take it.

    ``known``: the words the project already uses for an enumeration type.
    """
    t = (port_type or "").upper()
    if isinstance(value, (dict, list, tuple)):
        raise ValueError("a single value is needed")
    text = ("TRUE" if value else "FALSE") if isinstance(value, bool) else str(value)
    if t in BOOLEAN:
        if text.upper() in ("TRUE", "FALSE"):
            return text.upper()
        raise ValueError(f"{t} needs true or false, not {value!r}")
    if t in _INTEGERS or t in _DECIMALS:
        if isinstance(value, bool):
            raise ValueError(f"{t} needs a number, not {value!r}")
        s = text.strip()
        if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", s) or not math.isfinite(float(s)):
            raise ValueError(f"{t} needs a number, not {value!r}")
        number = Decimal(s)
        if t in _INTEGERS:
            low, high = _INTEGERS[t]
            if number != number.to_integral_value() or not low <= number <= high:
                raise ValueError(f"{t} needs a whole number from {low} to {high}, not {value!r}")
            return str(int(number))
        out = format(number, "f")  # never exponent notation
        return (out.rstrip("0").rstrip(".") if "." in out else out) or "0"
    if t == "TIMESPAN":
        if _TIMESPAN.fullmatch(text):
            return text
        raise ValueError(f"TIMESPAN needs [days.]hh:mm:ss, not {value!r}")
    if t in _FREE:
        return text
    matches = {k for k in known or () if k.lower() == text.lower()}
    if matches:
        return sorted(matches)[0]
    raise ValueError(f"{t} takes one of the values used in this project: {sorted(known or ())}; not {value!r}")
