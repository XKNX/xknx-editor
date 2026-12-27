"""The times below the Timeline's chart: round, in the regional format, and never on each other."""

from __future__ import annotations

from datetime import datetime

import pytest

from editor_gui.plugins.timeline.axis import TimeMark, time_marks
from xknxeditor.app import local_time
from xknxeditor.app.regional import RegionalFormat

_GERMAN = RegionalFormat(short_date="dd.MM.yyyy")
_US = RegionalFormat(
    short_date="M/d/yyyy", long_time="h:mm:ss tt", short_time="h:mm tt"
)


@pytest.fixture(autouse=True)
def _german(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_time, "regional_format", lambda: _GERMAN)


def _marks(
    left: datetime, right: datetime, width: float = 800.0, letter: float = 7.0
) -> list[TimeMark]:
    return time_marks(
        left.timestamp(), right.timestamp(), width, lambda t: len(t) * letter, 16.0
    )


def test_one_day_shows_round_times_without_the_date() -> None:
    marks = _marks(datetime(2026, 3, 4, 6, 12), datetime(2026, 3, 4, 16, 12))
    assert [mark.clock for mark in marks] == [f"{hour:02d}:00" for hour in range(7, 17)]
    assert {mark.date for mark in marks} == {""}
    # 7:00 is 48 of the 600 minutes in.
    assert marks[0].x == pytest.approx(48 / 600 * 800)


def test_a_short_time_shows_the_seconds() -> None:
    marks = _marks(datetime(2026, 3, 4, 6, 12, 3), datetime(2026, 3, 4, 6, 13, 3), 600)
    assert [mark.clock for mark in marks][:2] == ["06:12:10", "06:12:20"]


def test_the_date_is_told_where_a_day_begins() -> None:
    marks = _marks(datetime(2026, 3, 4, 20), datetime(2026, 3, 5, 4))
    dated = [(mark.clock, mark.date) for mark in marks if mark.date]
    assert dated == [("20:00", "04.03.2026"), ("00:00", "05.03.2026")]


def test_many_days_show_every_midnight_also_when_the_clocks_change() -> None:
    marks = _marks(datetime(2026, 3, 27, 12), datetime(2026, 4, 2, 12))
    assert [mark.clock for mark in marks] == ["00:00"] * 6
    assert [mark.date[:5] for mark in marks] == [
        "28.03", "29.03", "30.03", "31.03", "01.04", "02.04",
    ]  # fmt: skip


def test_the_region_sets_the_format(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_time, "regional_format", lambda: _US)
    marks = _marks(datetime(2026, 3, 4, 20), datetime(2026, 3, 5, 4), 1000)
    assert (marks[0].clock, marks[0].date) == ("8:00 PM", "3/4/2026")


@pytest.mark.parametrize("letter", [7.0, 10.5, 14.0])
@pytest.mark.parametrize("width", [40.0, 120.0, 300.0, 1500.0])
@pytest.mark.parametrize(
    "seconds", [0.0, 0.5, 45.0, 60.0, 300.0, 3000.0, 36_000.0, 4e5, 3e6, 9e7]
)
def test_the_times_never_overlap_and_stay_in_the_chart(
    seconds: float, width: float, letter: float
) -> None:
    left = datetime(2026, 3, 4, 22, 47, 13).timestamp()
    marks = time_marks(left, left + seconds, width, lambda t: len(t) * letter, 16.0)
    assert marks
    ends = [
        mark.text_x + letter * max(len(mark.clock), len(mark.date)) for mark in marks
    ]
    assert all(0 <= mark.x <= width and mark.text_x >= 0 for mark in marks)
    assert all(end <= mark.text_x for end, mark in zip(ends, marks[1:], strict=False))
    if max(len(marks[0].clock), len(marks[0].date)) * letter <= width:
        assert max(ends) <= width + 1e-6
