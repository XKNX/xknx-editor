"""The Statistics tab against numbers worked out by hand, and what it draws of a long list."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from imgui_bundle import imgui
from xknx import XKNX
from xknx.telegram import GroupAddress, IndividualAddress

from editor_gui.plugins.monitor import statistics_view
from editor_gui.plugins.monitor.statistics_view import StatisticsView
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.widgets.icon_button import ICON_INFO
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.monitor.formatting import (
    DeviceEntry,
    GroupAddressEntry,
    ProjectIndex,
)
from xknxeditor.app.plugins.monitor.records import (
    MonitorRecord,
    RecordKind,
    datetime_to_ticks,
)
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.plugins.monitor.xmlio import export_xml, import_xml

_START = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _telegram(
    seconds: float,
    source: str = "1.1.1",
    group: str = "1/2/3",
    start: datetime = _START,
) -> MonitorRecord:
    raw = (
        bytes.fromhex("2900BCE0")
        + IndividualAddress(source).to_knx()
        + GroupAddress(group).to_knx()
        + bytes.fromhex("010081")
    )
    ticks = datetime_to_ticks(start + timedelta(seconds=seconds))
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=ticks, raw=raw)


def _event(kind: RecordKind, seconds: float) -> MonitorRecord:
    ticks = datetime_to_ticks(_START + timedelta(seconds=seconds))
    return MonitorRecord(kind=kind, ticks=ticks)


class Tab:
    """The Statistics tab of a Group Monitor."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.connection = ConnectionService()
        self.service = MonitorService(self.connection)
        self.index = ProjectIndex(
            devices={
                IndividualAddress("1.1.1").raw: DeviceEntry(
                    name="Switch", description="Hallway"
                )
            },
            group_addresses={
                GroupAddress("1/2/3").raw: GroupAddressEntry(
                    address="1/2/3", name="Light", description="Ceiling"
                )
            },
        )
        view = StatisticsView(self.service)
        self.screen = Screen(monkeypatch, lambda: view.render(self.index))
        clipped = statistics_view.text_clipped_tooltip

        def text_clipped(text: str) -> None:
            # Once, however it is drawn.
            before = len(self.screen.texts)
            clipped(text)
            self.screen.texts[before:] = [text]

        monkeypatch.setattr(statistics_view, "text_clipped_tooltip", text_clipped)

    def load(self, *records: MonitorRecord) -> None:
        self.service.load(MonitorKind.GROUP, records)

    def texts(self) -> list[str]:
        self.screen.frame()
        self.screen.frame()
        return self.screen.texts

    def summary(self) -> list[str]:
        texts = self.texts()
        return texts[: texts.index(S.STATS_SOURCES)]

    def tables(self) -> tuple[list[list[str]], list[list[str]]]:
        """The rows of Top Sources and of Top Destinations."""
        texts = self.texts()
        sources = texts.index(S.STATS_SOURCES)
        destinations = texts.index(S.STATS_DESTINATIONS)

        def rows(cells: list[str]) -> list[list[str]]:
            return [cells[at : at + 4] for at in range(0, len(cells), 4)]

        return rows(texts[sources + 1 : destinations]), rows(texts[destinations + 1 :])


@pytest.fixture
def tab(monkeypatch: pytest.MonkeyPatch) -> Iterator[Tab]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Tab(monkeypatch)
    imgui.destroy_context(ctx)


def _summary(
    count: int, rate: str, peak: int, minute: datetime, span: str = ""
) -> list[str]:
    when = date_time_text(minute.astimezone().replace(tzinfo=None))
    texts = [
        S.STATS_TOTAL(count).format(count=count),
        S.STATS_RATE.format(rate=rate),
        S.STATS_PEAK.format(peak=peak, when=when),
        S.MONITOR_BUS_LOAD.format(rate="0.0"),
    ]
    return [*texts, S.STATS_SPAN.format(span=span)] if span else texts


def _seconds(value: int) -> str:
    return S.STATS_SPAN_S.format(seconds=value)


def test_no_telegram(tab: Tab) -> None:
    assert tab.texts() == [S.STATS_EMPTY]
    # Neither do the entries about the recording count.
    tab.load(_event(RecordKind.START, 0), _event(RecordKind.STOP, 60))
    assert tab.texts() == [S.STATS_EMPTY]


def test_one_telegram_has_no_rate_and_no_span(tab: Tab) -> None:
    tab.load(_telegram(5))
    assert tab.summary() == _summary(1, "0.0", 1, _START)
    assert tab.tables() == (
        [["1.1.1", "Switch", "Hallway", "1"]],
        [["1/2/3", "Light", "Ceiling", "1"]],
    )


def test_many_telegrams(tab: Tab) -> None:
    # Six within 90 s: 6 / 90 * 60 = 4 per minute. Two in the first minute, four in the second.
    tab.load(
        _telegram(0),
        _telegram(30, "1.1.10"),
        _telegram(60, "1.1.9", "1/2/10"),
        _telegram(70, "1.1.9", "1/2/9"),
        _telegram(80, "1.1.10", "1/2/9"),
        _telegram(90, "1.1.2", "1/2/10"),
    )
    span = S.STATS_SPAN_MS.format(minutes=1, seconds="30")
    minute = _START + timedelta(minutes=1)
    assert tab.summary() == _summary(6, "4.0", 4, minute, span)
    sources, destinations = tab.tables()
    # The same count: by address, 1.1.9 before 1.1.10.
    assert [(row[0], row[3]) for row in sources] == [
        ("1.1.9", "2"),
        ("1.1.10", "2"),
        ("1.1.1", "1"),
        ("1.1.2", "1"),
    ]
    assert [(row[0], row[3]) for row in destinations] == [
        ("1/2/3", "2"),
        ("1/2/9", "2"),
        ("1/2/10", "2"),
    ]
    assert sources[0][1:3] == ["", ""]  # not in the project


def test_a_recording_over_midnight(tab: Tab) -> None:
    # Local midnight, from 23:59:30 to 01:04:30: 65 minutes, 13 telegrams: 0.2 per minute.
    midnight = datetime(2026, 3, 2).astimezone()
    tab.load(
        _telegram(-30, start=midnight),
        *(_telegram(second, start=midnight) for second in range(11)),
        _telegram(64 * 60 + 30, start=midnight),
    )
    span = S.STATS_SPAN_HMS.format(hours=1, minutes="05")
    assert tab.summary() == _summary(13, "0.2", 11, midnight, span)


def test_an_imported_recording(tab: Tab) -> None:
    exported = export_xml([_telegram(0), _telegram(10), _telegram(20, "1.1.2")])
    tab.load(*import_xml(exported).records)
    # 3 / 20 * 60 = 9 per minute.
    assert tab.summary() == _summary(3, "9.0", 3, _START, _seconds(20))
    assert [row[0] for row in tab.tables()[0]] == ["1.1.1", "1.1.2"]


def test_a_recording_with_losses_of_the_connection(tab: Tab) -> None:
    # The time without a connection is part of the span: 4 / 120 * 60 = 2 per minute.
    tab.load(
        _event(RecordKind.START, -10),
        _telegram(0),
        _telegram(1),
        _event(RecordKind.CONNECTION_LOST, 2),
        _event(RecordKind.CONNECTION_ESTABLISHED, 100),
        _telegram(119),
        _event(RecordKind.CONNECTION_LOST, 119.5),
        _telegram(120),
        _event(RecordKind.STOP, 200),
    )
    span = S.STATS_SPAN_MS.format(minutes=2, seconds="00")
    assert tab.summary() == _summary(4, "2.0", 2, _START, span)


def test_a_clock_set_back_while_recording(tab: Tab) -> None:
    # From the earliest to the latest: 3 / 45 * 60 = 4 per minute.
    tab.load(_telegram(45), _telegram(0), _telegram(15))
    assert tab.summary() == _summary(3, "4.0", 3, _START, _seconds(45))


def test_new_telegrams_and_names_are_counted_at_once(tab: Tab) -> None:
    tab.connection.set_connection(XKNX(), None)
    tab.service.on_connected()
    tab.service.on_raw_cemi(_telegram(0).raw)
    assert tab.texts()[0] == S.STATS_TOTAL(1).format(count=1)
    assert S.MONITOR_BUS_LOAD.format(rate="0.3") in tab.summary()
    tab.service.on_raw_cemi(_telegram(0).raw)
    assert tab.texts()[0] == S.STATS_TOTAL(2).format(count=2)
    tab.index = ProjectIndex(revision=2)
    assert tab.tables()[0] == [["1.1.1", "", "", "2"]]
    tab.service.clear_log(MonitorKind.GROUP)
    assert tab.texts() == [S.STATS_EMPTY]


def test_a_long_list_draws_only_the_rows_in_view(tab: Tab) -> None:
    # Source 1.1.n sends n telegrams to a group address of its own.
    records = [
        _telegram(0, f"1.1.{n}", f"1/2/{n}") for n in range(1, 121) for _ in range(n)
    ]
    tab.load(*records)
    sources, destinations = tab.tables()
    height = 700 / imgui.get_text_line_height()
    for rows, prefix in ((sources, "1.1."), (destinations, "1/2/")):
        assert 3 < len(rows) < height
        # From the top, in order.
        assert [(row[0], row[3]) for row in rows] == [
            (f"{prefix}{n}", str(n)) for n in range(120, 120 - len(rows), -1)
        ]


@pytest.mark.parametrize("window", [700, 260, 120])
def test_both_tables_have_the_same_height(
    tab: Tab, monkeypatch: pytest.MonkeyPatch, window: int
) -> None:
    heights: list[float] = []
    scrolled: list[float] = []
    begin, view = statistics_view.begin_data_table, tab.screen.draw

    def begin_noted(*args: Any) -> bool:
        heights.append(args[3].y)
        return begin(*args)

    def draw() -> None:
        view()
        scrolled.append(imgui.get_scroll_max_y())

    monkeypatch.setattr(statistics_view, "begin_data_table", begin_noted)
    tab.screen.draw = draw
    tab.screen.size = (600, window)
    tab.load(*(_telegram(n, f"1.1.{n}", f"1/2/{n}") for n in range(1, 40)))
    # The third frame knows the height of the two before.
    rows = tab.tables()
    tab.screen.frame()
    sources, destinations = heights[-2:]
    assert sources == destinations
    # A header and at least two rows of each. A pane too low for that scrolls to the second.
    assert sources > 3 * imgui.get_text_line_height()
    low = window == 120
    assert (scrolled[-1] > 0) is low
    assert min(len(shown) for shown in rows[: 1 if low else 2]) >= 2


def test_the_icon_tells_that_older_telegrams_are_missing(tab: Tab) -> None:
    def notes() -> list[str]:
        return [text for text in tab.screen.texts if "(Settings > Monitor)" in text]

    tab.service.set_max_records(MonitorKind.GROUP, 10)
    tab.load(*(_telegram(second) for second in range(10)))
    assert ICON_INFO not in tab.texts()
    tab.load(*(_telegram(second) for second in range(13)))
    assert ICON_INFO in tab.summary()
    # What is missing is said with the mouse on the icon only.
    assert notes() == []
    tab.screen.hover(ICON_INFO)
    (note,) = notes()
    assert note.startswith("3 older entries are missing")
    # Another monitor's limit has nothing to do with the numbers here.
    tab.service.set_max_records(MonitorKind.GROUP, 0)
    tab.load(_telegram(0))
    tab.service.set_max_records(MonitorKind.ACTIVITY, 10)
    tab.service.load(MonitorKind.ACTIVITY, [_telegram(n) for n in range(13)])
    assert ICON_INFO not in tab.texts()
