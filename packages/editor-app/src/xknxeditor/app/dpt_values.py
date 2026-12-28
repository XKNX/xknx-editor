"""Values of the data point types that are a single number, text or option, encoded exactly as given.

Shared by the value input of the windows (:mod:`editor_gui.widgets.dpt_value`) and the MCP tools, so
both take and refuse the same values; :mod:`xknxeditor.app.dpt_fields` does it for the types of
several fields. It knows neither texts nor widgets: a refused value is a :class:`ValueRefused`, put
into words by whoever shows it.
"""

from __future__ import annotations

import enum
import math
import re
from decimal import Decimal
from typing import Any, cast

from xknx.dpt.dpt import DPTBase, DPTEnum, DPTNumeric
from xknx.dpt.dpt_9 import DPT2ByteFloat
from xknx.dpt.dpt_14 import DPT4ByteFloat
from xknx.dpt.dpt_16 import DPTString
from xknx.dpt.payload import DPTArray, DPTBinary
from xknx.exceptions import ConversionError


class ValueProblem(enum.Enum):
    """Why a value is refused."""

    NOT_A_NUMBER = enum.auto()
    NOT_WHOLE = enum.auto()
    OUT_OF_RANGE = enum.auto()
    BETWEEN_STEPS = enum.auto()
    TOO_LONG = enum.auto()
    # The type would send another text than the one given.
    OTHER_TEXT = enum.auto()
    NOT_AN_OPTION = enum.auto()
    # On and off for a type that is not a single bit.
    ON_OR_OFF = enum.auto()
    INVALID = enum.auto()


class ValueRefused(ValueError):
    """A value a type does not take. ``sent`` is the text the type would send instead."""

    def __init__(self, problem: ValueProblem, sent: str = "") -> None:
        super().__init__(problem.name)
        self.problem = problem
        self.sent = sent


_ON = ("on", "true", "yes")
_OFF = ("off", "false", "no")
# The words for a single bit. Another type takes none of them, also not as the name of an option.
SWITCH_WORDS = (*_ON, *_OFF)
_NUMBER = re.compile(r"[+-]?(\d+([.,]\d*)?|[.,]\d+)([eE][+-]?\d+)?")


def is_whole(transcoder: type[DPTNumeric]) -> bool:
    """Whether the type counts in steps, not a floating point number."""
    return not issubclass(transcoder, (DPT2ByteFloat, DPT4ByteFloat))


def number_step(transcoder: type[DPTNumeric]) -> int | float:
    """What one count of a type that counts stands for, e.g. 10 (ms) for 7.003."""
    return transcoder.resolution if is_whole(transcoder) else 1


def number_limits(transcoder: type[DPTNumeric]) -> tuple[float, float]:
    """The smallest and largest value; xknx has them in counts, not in the unit."""
    low, high, step = (
        transcoder.value_min,
        transcoder.value_max,
        number_step(transcoder),
    )
    if step == 1:
        return low, high
    return round(low * step, 6), round(high * step, 6)


def encode_number(
    transcoder: type[DPTNumeric], value: int | float
) -> DPTBinary | DPTArray:
    """``value`` as a payload; raises :class:`ValueRefused`."""
    if not math.isfinite(value):
        raise ValueRefused(ValueProblem.OUT_OF_RANGE)
    step = number_step(transcoder)
    if is_whole(transcoder) and step >= 1 and isinstance(value, float):
        if not value.is_integer():
            raise ValueRefused(ValueProblem.NOT_WHOLE)
        value = int(value)
    low, high = number_limits(transcoder)
    if not low <= value <= high:
        raise ValueRefused(ValueProblem.OUT_OF_RANGE)
    if step == 1:
        try:
            return transcoder.to_knx(value)
        except (ConversionError, OverflowError) as exc:
            raise ValueRefused(ValueProblem.INVALID) from exc
    # xknx cuts off to the count below: 15 ms would be sent as 10 ms, 1.39 % as 1.38 %.
    count = round(value / step)
    if not math.isclose(count * step, value, abs_tol=1e-9):
        raise ValueRefused(ValueProblem.BETWEEN_STEPS)
    octets = transcoder.payload_length
    return DPTArray((count % (1 << 8 * octets)).to_bytes(octets, "big"))


def encode_text(transcoder: type[DPTBase], text: str) -> DPTBinary | DPTArray:
    """``text`` as a payload, without changing a character; raises :class:`ValueRefused`."""
    if len(text) > transcoder.payload_length:
        raise ValueRefused(ValueProblem.TOO_LONG)
    try:
        payload = transcoder.to_knx(text)
        sent = str(transcoder.from_knx(payload))
    except ConversionError as exc:
        raise ValueRefused(ValueProblem.INVALID) from exc
    # xknx sends "?" for a character the type does not have.
    if sent != text:
        raise ValueRefused(ValueProblem.OTHER_TEXT, sent)
    return payload


def parse_number(text: str) -> int | float | None:
    """The number ``text`` stands for in any language: a comma and a point are both the decimal
    separator, and nothing groups. None when it is no number; infinite when it is too large."""
    text = text.strip()
    if not _NUMBER.fullmatch(text):
        return None
    text = text.replace(",", ".")
    try:
        return int(text)
    except ValueError:
        value = float(text)
    # A float has not every whole number above 2**53. Zero stays one, as it can have a sign.
    if value and math.isfinite(value):
        exact = Decimal(text)
        if exact == exact.to_integral_value():
            return int(exact)
    return value


def _encode_option(transcoder: type[DPTEnum[Any]], text: str) -> DPTBinary | DPTArray:
    text = text.strip()
    word = text.lower()
    value: str | int = text
    if word in SWITCH_WORDS:
        if transcoder.dpt_main_number != 1:
            raise ValueRefused(ValueProblem.ON_OR_OFF)
        value = int(word in _ON)
    elif re.fullmatch(r"[+-]?\d{1,9}", text):
        value = int(text)
    try:
        return transcoder.to_knx(value)
    except ConversionError as exc:
        raise ValueRefused(ValueProblem.NOT_AN_OPTION) from exc


def encode_value_text(
    transcoder: type[DPTBase], text: str
) -> DPTBinary | DPTArray | None:
    """``text`` as a payload of ``transcoder``: a text as it is, a number, or an option by its
    number or its name in xknx (on, true or yes and their opposites for 1.x). None for a type of
    another kind; raises :class:`ValueRefused`."""
    if issubclass(transcoder, DPTEnum):
        return _encode_option(cast("type[DPTEnum[Any]]", transcoder), text)
    if issubclass(transcoder, DPTString):
        return encode_text(transcoder, text)
    if not issubclass(transcoder, DPTNumeric):
        return None
    value = parse_number(text)
    if value is None:
        if text.strip().lower() in SWITCH_WORDS:
            raise ValueRefused(ValueProblem.ON_OR_OFF)
        raise ValueRefused(ValueProblem.NOT_A_NUMBER)
    return encode_number(transcoder, value)
