"""Which of the Timeline's group addresses share a scale, its numbers, and how high each is."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from xknxeditor.app.dpt import dpt_from_token, transcoder_for
from xknxeditor.app.plugins.monitor.formatting import format_number, with_unit
from xknxeditor.app.regional import regional_format

# Digits behind the decimal separator, as in the Group Monitor; other types have all they need.
_DIGITS = {9: 2, 14: 3}
# What xknx gives as the unit of plain counters: no quantity that makes two types comparable.
_NO_UNITS = {"pulses", "counter pulses"}

# The least heights, in lines of text: a scale has its highest and its lowest number above each
# other and some room between them, a strip has one line.
_LEAST_SCALE = 3.0
_STRIP = 1.5


@dataclass(frozen=True)
class Scale:
    """Values drawn on one scale: those of one switched (1-bit) address, or of all measured ones
    with the same unit."""

    addresses: list[int]
    switched: bool
    # What is at the bottom and at the top.
    lowest: float
    highest: float
    # The lowest and the highest value, as text with the unit.
    low_text: str
    high_text: str


def scales(
    ranges: Mapping[int, tuple[float, float]],
    shown: Iterable[int],
    dpts: Mapping[int, str],
) -> list[Scale]:
    """The scales of the ``shown`` addresses: the measured ones, then a strip for each switched
    one. A value without a unit shares one only with others of its main type."""
    measured: dict[str | int, list[int]] = {}
    strips: list[Scale] = []
    for raw in shown:
        main = dpt_from_token(dpts[raw]).major
        if main == 1:
            low, high = ranges[raw]
            texts = _number(low, main, ""), _number(high, main, "")
            # Always from off to on: a light that stays on is not in the middle.
            strips.append(Scale([raw], True, 0.0, 1.0, *texts))
        else:
            measured.setdefault(_unit(dpts[raw]) or main, []).append(raw)
    return [_measured(raws, ranges, dpts) for raws in measured.values()] + strips


def _measured(
    raws: list[int], ranges: Mapping[int, tuple[float, float]], dpts: Mapping[int, str]
) -> Scale:
    lowest = min(raws, key=lambda raw: ranges[raw][0])
    highest = max(raws, key=lambda raw: ranges[raw][1])
    low, high = ranges[lowest][0], ranges[highest][1]
    return Scale(
        raws,
        False,
        low,
        high,
        _number(low, dpt_from_token(dpts[lowest]).major, _unit(dpts[lowest])),
        _number(high, dpt_from_token(dpts[highest]).major, _unit(dpts[highest])),
    )


def _unit(dpt: str) -> str:
    unit = getattr(transcoder_for(dpt), "unit", None) or ""
    return "" if unit in _NO_UNITS else unit


def _number(value: float, main: int, unit: str) -> str:
    digits = _DIGITS.get(main, 0 if value.is_integer() else None)
    return with_unit(format_number(value, digits, regional_format().decimal), unit)


def heights(parts: list[Scale], room: float, line: float, gap: float) -> list[float]:
    """How high each scale is in ``room``, with ``gap`` between them and lines of text ``line``
    high. A strip is narrow beside measured values, which share the rest. Together they are
    higher than ``room`` when that is not enough to read them."""
    strips = sum(part.switched for part in parts)
    measured = len(parts) - strips
    room -= gap * (len(parts) - 1)
    strip = _STRIP * line
    if not measured:
        return [max(strip, room / strips)] * strips
    scale = max(_LEAST_SCALE * line, (room - strips * strip) / measured)
    return [strip if part.switched else scale for part in parts]
