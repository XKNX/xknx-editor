from __future__ import annotations

import base64
import binascii
import datetime
import math
import re
from typing import cast

from xknxeditor.namespaces.intermediate.parameter_type_t_type_color import (
    ParameterTypeTypeColor,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_date import (
    ParameterTypeTypeDate,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_float import (
    ParameterTypeTypeFloat,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress import (
    ParameterTypeTypeIpaddress,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_ipaddress_version import (
    ParameterTypeTypeIpaddressVersion,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_number import (
    ParameterTypeTypeNumber,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_raw_data import (
    ParameterTypeTypeRawData,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_restriction import (
    ParameterTypeTypeRestriction,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
    ParameterTypeTypeText,
)
from xknxeditor.namespaces.intermediate.parameter_type_t_type_time import (
    ParameterTypeTypeTime,
)

from ..parser_v2.ip_text import parse_ip_address
from ..text_pattern import is_match

JsValue = int | float | str | bool | None

_INTEGER_TYPES = (
    ParameterTypeTypeNumber,
    ParameterTypeTypeRestriction,
    ParameterTypeTypeTime,
)
_STRING_TYPES = (
    ParameterTypeTypeText,
    ParameterTypeTypeDate,
    ParameterTypeTypeIpaddress,
    ParameterTypeTypeColor,
    ParameterTypeTypeRawData,
)
_INT_LITERAL = re.compile(r"^\s*[+-]?\d+\s*$")
# What the two-digit year of DPT 11.001 stores: 90..99 is 1990..1999, 0..89 is 2000..2089.
_FIRST_DATE = datetime.date(1990, 1, 1)
_LAST_DATE = datetime.date(2089, 12, 31)
_COLOR = re.compile(r"^#?[0-9A-Fa-f]{6}$")
# A colour text a script sets: upper case hex digits only.
_SCRIPT_COLOR = re.compile(r"^#?[A-F0-9]{6}$")
# A text that converts to a 32-bit integer: digits with a sign, white space around them.
_INT32_TEXT = re.compile(r"^[\t-\r ]*([+-]?[0-9]+)[\t-\r ]*$")


def _color_to_js(value: str) -> JsValue:
    """A stored colour as scripts see it: its ARGB number with an opaque alpha, a 32-bit signed
    integer (``#D6D2D6`` is ``0xFFD6D2D6``, -2698538); a text that is no colour as it is."""
    if not _SCRIPT_COLOR.match(value.upper()):
        return value
    return int(value.removeprefix("#"), 16) - (1 << 24)


def _raw_data_to_js(value: str) -> list[int] | str:
    """Stored data as scripts see it: an array of its octets; a text that is no data as it is."""
    try:
        return list(base64.b64decode(value, validate=True))
    except (binascii.Error, ValueError):
        return value


def _to_int32(js: object) -> int | None:
    """``Convert.ToInt32`` of a script value: a number rounded half to even, a boolean as 0 or
    1, a text of an integer; None for any other value and for one outside 32 bits."""
    if isinstance(js, bool):
        return int(js)
    if isinstance(js, int):
        n = js
    elif isinstance(js, float):
        if not -2147483648.5 <= js < 2147483647.5:
            return None
        n = round(js)
    elif isinstance(js, str) and (m := _INT32_TEXT.match(js)):
        n = int(m.group(1))
    else:
        return None
    return n if -(1 << 31) <= n < (1 << 31) else None


def _color_from_script(js: object) -> str:
    """The colour a script sets: a number is an ARGB value whose red, green and blue are kept
    (``#RRGGBB``, upper case; the alpha is dropped), a text one of six upper case hex digits
    (with or without "#"), kept as it is."""
    from .texts import COLOR_TEXT_INVALID, COLOR_TYPE_NOT_SUPPORTED, VALUE_ERROR_NUMBER

    n = _to_int32(js)
    if n is not None:
        return f"#{n & 0xFFFFFF:06X}"
    if not isinstance(js, str):
        raise ScriptValueError(COLOR_TYPE_NOT_SUPPORTED, VALUE_ERROR_NUMBER)
    if not _SCRIPT_COLOR.match(js):
        raise ScriptValueError(COLOR_TEXT_INVALID, VALUE_ERROR_NUMBER)
    return js


def is_numeric(tc: object) -> bool:
    return isinstance(tc, (*_INTEGER_TYPES, ParameterTypeTypeFloat))


def has_value(tc: object) -> bool:
    return is_numeric(tc) or isinstance(tc, _STRING_TYPES)


def _parse_int(value: str) -> int:
    v = value.strip()
    if v[:2].lower() == "0x":
        return int(v, 16)
    return int(v)


def to_js(value: str | None, tc: object) -> JsValue | list[int]:
    """Stored value string to the JS value a script sees: integer and float parameters as
    numbers, a colour as its ARGB number (:func:`_color_to_js`), data as an array of octets,
    everything else as text."""
    if value is None or not has_value(tc):
        return None
    if isinstance(tc, ParameterTypeTypeColor):
        return _color_to_js(value)
    if isinstance(tc, ParameterTypeTypeRawData):
        return _raw_data_to_js(value)
    if isinstance(tc, _INTEGER_TYPES):
        try:
            return _parse_int(value)
        except ValueError:
            return value
    if isinstance(tc, ParameterTypeTypeFloat):
        try:
            f = float(value)
        except ValueError:
            return value
        return int(f) if f.is_integer() and abs(f) < 2**53 else f
    return value


def to_vbscript(value: str | None, tc: object) -> int | float | str | None:
    """Stored value string to the value a VBScript calculation sees: integer parameters as
    integers, float parameters as floats, everything else as text."""
    if value is None or not has_value(tc):
        return None
    if isinstance(tc, _INTEGER_TYPES):
        try:
            return _parse_int(value)
        except ValueError:
            return value
    if isinstance(tc, ParameterTypeTypeFloat):
        try:
            return float(value)
        except ValueError:
            return value
    return value


def dotnet_number_to_string(x: float) -> str:
    """Invariant ``Double.ToString()`` of .NET Framework (15 significant digits)."""
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    return format(x, ".15G")


def from_js(js: object, tc: object) -> str:
    """Coerce a value written by a script to the stored value string."""
    if not has_value(tc):
        raise ValueError("parameter has no value")
    if isinstance(tc, _INTEGER_TYPES):
        if isinstance(js, bool):
            return "1" if js else "0"
        if isinstance(js, int):
            return str(js)
        if isinstance(js, float):
            if not math.isfinite(js):
                raise ValueError(f"value {js!r} is not a number")
            return str(round(js))
        if isinstance(js, str) and _INT_LITERAL.match(js):
            return str(int(js))
        raise ValueError(f"value {js!r} is not an integer")
    if isinstance(tc, ParameterTypeTypeFloat):
        if isinstance(js, bool):
            return "1" if js else "0"
        if isinstance(js, (int, float)):
            f = float(js)
        elif isinstance(js, str):
            try:
                f = float(js)
            except ValueError as exc:
                raise ValueError(f"value {js!r} is not a number") from exc
        else:
            raise ValueError(f"value {js!r} is not a number")
        if not math.isfinite(f):
            raise ValueError(f"value {js!r} is not a number")
        return str(int(f)) if f.is_integer() else repr(f)
    if isinstance(tc, ParameterTypeTypeRawData) and isinstance(js, list):
        # Data as scripts read it from a device (online.readProperty): an array of octets.
        octets = cast("list[object]", js)
        if not all(isinstance(o, int) and 0 <= o <= 255 for o in octets):
            raise ValueError(f"value {js!r} is not valid data")
        return base64.b64encode(bytes(cast("list[int]", octets))).decode("ascii")
    if js is None:
        return ""
    if isinstance(js, bool):
        return "True" if js else "False"
    if isinstance(js, int):
        return str(js)
    if isinstance(js, float):
        return dotnet_number_to_string(js)
    return str(js)


class ScriptValueError(ValueError):
    """A value a script or calculation sets is rejected, with its message and error number."""

    def __init__(self, message: str, number: int) -> None:
        super().__init__(message)
        self.message = message
        self.number = number


def _format_error(locale: str | None) -> ScriptValueError:
    from .texts import COR_E_FORMAT, dotnet_text

    return ScriptValueError(dotnet_text("format", locale), COR_E_FORMAT)


def _range_error(lo: object, hi: object, value: object) -> ScriptValueError:
    from .texts import VALUE_ERROR_NUMBER, VALUE_OUT_OF_RANGE

    def text(v: object) -> str:
        return dotnet_number_to_string(v) if isinstance(v, float) else str(v)

    return ScriptValueError(
        VALUE_OUT_OF_RANGE.format(text(lo), text(hi), text(value)), VALUE_ERROR_NUMBER
    )


def _dotnet_double(text: str, locale: str | None) -> float:
    """``Convert.ToDouble(string)`` with the number format of ``locale``."""
    from .compat.runtime import number_separators

    decimal, group = number_separators(locale)
    t = text.strip().replace(group, "")
    if decimal != ".":
        if "." in t:
            raise ValueError(text)
        t = t.replace(decimal, ".")
    if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", t):
        raise ValueError(text)
    return float(t)


def coerce_script_value(
    js: object,
    tc: object,
    *,
    locale: str | None = None,
    text_encoding: str = "latin-1",
) -> str:
    """Convert and check a value a script or calculation sets, raising the errors scripts see."""
    from .texts import ENUM_VALUE_NOT_FOUND, TEXT_TOO_LONG, VALUE_ERROR_NUMBER

    if isinstance(tc, _INTEGER_TYPES):
        if isinstance(js, bool):
            n = int(js)
        elif isinstance(js, int):
            n = js
        elif isinstance(js, float):
            if not math.isfinite(js):
                raise _format_error(locale)
            n = round(js)
        elif isinstance(js, str) and _INT_LITERAL.match(js):
            n = int(js)
        else:
            raise _format_error(locale)
        if isinstance(tc, ParameterTypeTypeRestriction):
            if all(e.value != n for e in tc.enumeration):
                raise ScriptValueError(ENUM_VALUE_NOT_FOUND, VALUE_ERROR_NUMBER)
        elif not tc.min_inclusive <= n <= tc.max_inclusive:
            raise _range_error(tc.min_inclusive, tc.max_inclusive, n)
        return str(n)
    if isinstance(tc, ParameterTypeTypeFloat):
        if isinstance(js, (bool, int, float)):
            f = float(js)
        elif isinstance(js, str):
            try:
                f = _dotnet_double(js, locale)
            except ValueError:
                raise _format_error(locale) from None
        else:
            raise _format_error(locale)
        if not math.isfinite(f):
            raise _format_error(locale)
        if not tc.min_inclusive <= f <= tc.max_inclusive:
            raise _range_error(tc.min_inclusive, tc.max_inclusive, f)
        return str(int(f)) if f.is_integer() else repr(f)
    if isinstance(tc, ParameterTypeTypeColor):
        return _color_from_script(js)
    value = from_js(js, tc)
    if (
        isinstance(tc, ParameterTypeTypeText)
        and len(value.encode(text_encoding, errors="replace")) > tc.size_in_bit // 8
    ):
        raise ScriptValueError(TEXT_TOO_LONG, VALUE_ERROR_NUMBER)
    return check_value(value, tc, text_encoding=text_encoding)


def check_value(value: str, tc: object, *, text_encoding: str = "latin-1") -> str:
    """Strict validation of a value against its parameter type; returns the normalized value."""
    if isinstance(tc, ParameterTypeTypeNumber):
        n = _int_or_raise(value)
        _check_range(n, tc.min_inclusive, tc.max_inclusive, value)
        return str(n)
    if isinstance(tc, ParameterTypeTypeTime):
        n = _int_or_raise(value)
        _check_range(n, tc.min_inclusive, tc.max_inclusive, value)
        return str(n)
    if isinstance(tc, ParameterTypeTypeRestriction):
        n = _int_or_raise(value)
        if all(e.value != n for e in tc.enumeration):
            raise ValueError(f"value {value!r} is not a valid option")
        return str(n)
    if isinstance(tc, ParameterTypeTypeFloat):
        try:
            f = float(value)
        except ValueError as exc:
            raise ValueError(f"value {value!r} is not a number") from exc
        if not math.isfinite(f):
            raise ValueError(f"value {value!r} is not a number")
        if not tc.min_inclusive <= f <= tc.max_inclusive:
            raise ValueError(
                f"value {value!r} outside {tc.min_inclusive}..{tc.max_inclusive}"
            )
        return value
    if isinstance(tc, ParameterTypeTypeText):
        if tc.pattern and not is_match(tc.pattern, value):
            raise ValueError(f"value {value!r} does not match the required format")
        size = len(value.encode(text_encoding, errors="replace"))
        if size > tc.size_in_bit // 8:
            raise ValueError(f"text longer than {tc.size_in_bit // 8} characters")
        return value
    if isinstance(tc, ParameterTypeTypeDate):
        try:
            date = datetime.date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"value {value!r} is not a date") from exc
        # Without a shown year, the year is not stored.
        if tc.display_the_year is not False and not _FIRST_DATE <= date <= _LAST_DATE:
            raise ValueError(f"value {value!r} outside {_FIRST_DATE}..{_LAST_DATE}")
        return date.isoformat()
    if isinstance(tc, ParameterTypeTypeIpaddress):
        addr = parse_ip_address(value)
        if addr is None:
            raise ValueError(f"value {value!r} is not an IP address")
        want = 6 if tc.version == ParameterTypeTypeIpaddressVersion.IPV6 else 4
        if addr.version != want:
            raise ValueError(f"value {value!r} is not an IPv{want} address")
        return value
    if isinstance(tc, ParameterTypeTypeColor):
        if not _COLOR.match(value):
            raise ValueError(f"value {value!r} is not a color")
        return value
    if isinstance(tc, ParameterTypeTypeRawData):
        try:
            data = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"value {value!r} is not valid data") from exc
        if len(data) > tc.max_size:
            raise ValueError(f"data longer than {tc.max_size} bytes")
        return value
    raise ValueError("parameter has no value")


def _int_or_raise(value: str) -> int:
    try:
        return _parse_int(value)
    except ValueError as exc:
        raise ValueError(f"value {value!r} is not an integer") from exc


def _check_range(n: int, lo: int, hi: int, raw: str) -> None:
    if not lo <= n <= hi:
        raise ValueError(f"value {raw!r} outside {lo}..{hi}")
