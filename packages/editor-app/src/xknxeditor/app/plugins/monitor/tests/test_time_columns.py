"""The monitors' Time and Date columns, the last value's time and the log's time: local time in
the regional formats."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from xknx.dpt import DPTBinary

from xknxeditor.app import local_time
from xknxeditor.app.plugins.logger.service import LogRecord, log_text
from xknxeditor.app.plugins.monitor.formatting import date_text, sample_text, time_text
from xknxeditor.app.plugins.monitor.records import TICKS_PER_SECOND
from xknxeditor.app.plugins.monitor.service import LiveValue, MonitorService
from xknxeditor.app.regional import RegionalFormat

US = RegionalFormat(short_date="M/d/yyyy", long_time="h:mm:ss tt", short_time="h:mm tt")
GERMAN = RegionalFormat(short_date="dd.MM.yyyy")
MOMENT = datetime.datetime(2026, 10, 12, 19, 41, 18, 824_000)


@pytest.fixture(autouse=True)
def _us(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_time, "regional_format", lambda: US)


def _clock(monkeypatch: pytest.MonkeyPatch, now: datetime.datetime) -> list[float]:
    """Make it ``now``; the time in the list can be changed."""
    clock = [now.timestamp()]
    monkeypatch.setattr(local_time, "time", SimpleNamespace(time=lambda: clock[0]))
    return clock


def _ticks(moment: datetime.datetime) -> int:
    whole = moment.replace(microsecond=0).timestamp()
    return int(whole) * TICKS_PER_SECOND + moment.microsecond * 10


def test_the_time_and_date_of_a_record() -> None:
    ticks = _ticks(MOMENT)
    assert time_text(ticks) == "7:41:18.824 PM"
    assert date_text(ticks) == "10/12/2026"


def test_the_time_and_date_columns_fit_their_widest_text() -> None:
    assert sample_text("time") == "10:58:58.888 PM"
    assert sample_text("date") == "12/28/2026"
    assert sample_text("service") is None


def _last_value() -> Callable[[], str]:
    """The time of the last value as the tooltips and the Group Objects tab get it."""
    connection = MagicMock()
    connection.master = None
    service = MonitorService(connection)
    service._values["3/0/32"] = LiveValue(DPTBinary(1), MOMENT, "Write")  # pyright: ignore[reportPrivateUsage]

    def shown() -> str:
        latest = service.latest_text("3/0/32", "DPST-1-1")
        assert latest is not None
        # The time to sort by stays the same on every day.
        assert latest[2] == MOMENT.timestamp()
        return latest[1]

    return shown


def _log_entry() -> Callable[[], str]:
    record = LogRecord(MOMENT.timestamp(), "info", "app", "opened")

    def shown() -> str:
        time = record.timestamp_str
        assert log_text([record]) == f"{time} INFO [app] opened"
        return time

    return shown


@pytest.mark.parametrize("make", [_last_value, _log_entry])
@pytest.mark.parametrize(
    ("regional", "time", "date_and_time"),
    [
        (US, "7:41:18 PM", "10/12/2026 7:41:18 PM"),
        (GERMAN, "19:41:18", "12.10.2026 19:41:18"),
    ],
    ids=["en", "de"],
)
def test_a_time_gets_its_date_at_midnight(
    monkeypatch: pytest.MonkeyPatch,
    make: Callable[[], Callable[[], str]],
    regional: RegionalFormat,
    time: str,
    date_and_time: str,
) -> None:
    monkeypatch.setattr(local_time, "regional_format", lambda: regional)
    now = _clock(monkeypatch, MOMENT)
    shown = make()
    assert shown() == time
    midnight = datetime.datetime(2026, 10, 13).timestamp()
    now[0] = midnight - 0.001
    assert shown() == time
    now[0] = midnight
    assert shown() == date_and_time
    now[0] += 30 * 86_400
    assert shown() == date_and_time
    # The computer's clock is set back.
    now[0] = MOMENT.timestamp()
    assert shown() == time


def test_a_value_of_an_earlier_day_has_its_date_from_the_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Home Assistant hands over the last telegrams with their own time, in UTC."""
    _clock(monkeypatch, MOMENT + datetime.timedelta(days=9))
    value = LiveValue(None, MOMENT.astimezone(datetime.UTC), "Write")
    assert value.time_str == "10/12/2026 7:41:18 PM"


def test_drawing_many_rows_converts_no_time_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _clock(monkeypatch, MOMENT)
    made: list[datetime.datetime] = []
    make = local_time.recent_text

    def count(moment: datetime.datetime, now: datetime.datetime | None = None) -> str:
        made.append(moment)
        return make(moment, now)

    monkeypatch.setattr(local_time, "recent_text", count)
    days = local_time._day_at  # pyright: ignore[reportPrivateUsage]
    days.cache_clear()
    values = [LiveValue(None, MOMENT, "Write") for _ in range(50)]
    for _frame in range(60):
        now[0] += 0.001
        for value in values:
            assert value.time_str == "7:41:18 PM"
    assert len(made) == len(values)
    assert days.cache_info().misses == 1
