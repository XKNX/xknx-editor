"""Display and input of float parameter values.

A value is shown with up to 15 significant digits and the regional decimal separator; the
parameter type's display format, factor and offset are not applied.
"""

from __future__ import annotations

import math
import re


def format_float(stored: str, *, decimal: str = ".") -> str:
    """The stored value as shown; text that is not a number is returned unchanged."""
    try:
        value = float(stored)
    except ValueError:
        return stored
    if not math.isfinite(value):
        return stored
    return general_float(value).replace(".", decimal)


def same_number(a: str, b: str) -> bool:
    """Whether two stored values are the same number, however it is written: ``21.5`` is
    ``2.150000000000000E+001``."""
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def parse_float(
    text: str,
    minimum: float | None = None,
    maximum: float | None = None,
    *,
    decimal: str = ".",
    group: str = ",",
) -> str | None:
    """The value to store for ``text`` as entered, clamped to the range; None if not a number.
    The separators are read as in :func:`plain_number`."""
    try:
        value = float(plain_number(text, decimal=decimal, group=group))
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return general_float(value)


def plain_number(text: str, *, decimal: str, group: str) -> str:
    """``text`` as entered, in the form ``float`` and ``int`` read; "" for one with an underscore,
    which they would skip, or with a point or comma that groups behind the decimal separator:
    ``1,000.5`` is no number where the comma is the decimal separator, and not 1.0005.

    With the decimal separator present, group separators before it are ignored; without it, a point
    or a comma is taken as the decimal separator. Spaces and apostrophes that group are ignored in
    any case."""
    if "_" in text:
        return ""
    cleaned = re.sub(r"\s", "", text)
    if group in ("'", "\u2019"):
        cleaned = cleaned.replace("'", "").replace("\u2019", "")
    if decimal in cleaned:
        whole, _, rest = cleaned.partition(decimal)
        # Spaces and apostrophes that group are gone by now.
        if group and group in rest:
            return ""
        return f"{whole.replace(group, '')}.{rest}"
    return cleaned.replace(",", ".")


def general_float(value: float) -> str:
    """``value`` with up to 15 significant digits, exponent form for very large or small ones."""
    text = format(value, ".15g").replace("e", "E")
    return "0" if text == "-0" else text
