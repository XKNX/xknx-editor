"""The times written below the Timeline's chart."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from xknxeditor.app.local_time import WIDEST, date_text, time_text

_DAY = 86_400
# Seconds from one time to the next; longer ones are whole days.
_STEPS = (
    1, 2, 5, 10, 15, 30,
    60, 120, 300, 600, 900, 1800,
    3600, 7200, 10_800, 21_600, 43_200,
)  # fmt: skip
_DAY_STEPS = (1, 2, 7, 14)


@dataclass(frozen=True)
class TimeMark:
    """A time below the chart: where it is and where its text begins, from the chart's left."""

    x: float
    text_x: float
    clock: str
    # The date below the time, where another day begins; "" when the chart shows one day only.
    date: str


def time_marks(
    left: float,
    right: float,
    width: float,
    text_width: Callable[[str], float],
    gap: float,
) -> list[TimeMark]:
    """The times to write below a chart of ``width`` that shows ``left`` to ``right`` (epoch
    seconds): round ones in local time, as many as fit with ``gap`` between their texts, and at
    least one."""
    dated = _local(left).date() != _local(right).date()
    needed = text_width(time_text(WIDEST))
    if dated:
        needed = max(needed, text_width(date_text(WIDEST)))
    seconds_least = (right - left) * (needed + gap) / width
    step = _step(seconds_least)
    marks: list[TimeMark] = []
    free_from = 0.0
    day_shown: date | None = None

    def add(moment: float, *, seconds: bool) -> None:
        nonlocal free_from, day_shown
        local = _local(moment)
        clock = time_text(local, seconds=seconds)
        day = date_text(local) if dated and local.date() != day_shown else ""
        x = (moment - left) / max(right - left, 1e-6) * width
        size = max(text_width(clock), text_width(day) if day else 0.0)
        # Centred below its time, but not beyond the ends of the chart.
        text_x = max(min(x - size / 2, width - size), 0.0)
        if marks and text_x < free_from:
            return
        marks.append(TimeMark(x, text_x, clock, day))
        free_from = text_x + size + gap / 2
        day_shown = local.date()

    for moment in _moments(left, right, step):
        add(moment, seconds=step % 60 != 0)
    if not marks:
        add(left, seconds=True)
    return marks


def _local(moment: float) -> datetime:
    return datetime.fromtimestamp(moment)


def _step(least: float) -> int:
    """The shortest round step of at least ``least`` seconds."""
    for step in (*_STEPS, *(days * _DAY for days in _DAY_STEPS)):
        if step >= least:
            return step
    days = 28
    while days * _DAY < least:
        days *= 2
    return days * _DAY


def _moments(left: float, right: float, step: int) -> Iterator[float]:
    """The multiples of ``step`` in local time from ``left`` to ``right``."""
    if step >= _DAY:
        # From midnight to midnight, also over a change of the clocks.
        days = step // _DAY
        day = _local(left).date()
        day += timedelta(days=-day.toordinal() % days)
        while (moment := datetime.combine(day, time()).timestamp()) <= right:
            if moment >= left:
                yield moment
            day += timedelta(days=days)
        return
    offset = (_local(left).astimezone().utcoffset() or timedelta()).total_seconds()
    moment = math.ceil((left + offset) / step) * step - offset
    while moment <= right:
        yield moment
        moment += step
