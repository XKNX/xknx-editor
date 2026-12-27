"""A monitor keeps only so many entries, and says when its oldest ones are missing because of that:
how many, and from when on it has all of them."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.screen import Screen
from editor_gui.plugins.monitor.tests.telegram_view_support import Monitor, telegram
from editor_gui.theme import status_color
from editor_gui.widgets.icon_button import ICON_INFO
from xknxeditor.app.plugins.connection.service import LinkInfo
from xknxeditor.app.plugins.monitor.formatting import date_text, time_text
from xknxeditor.app.plugins.monitor.records import (
    TICKS_PER_SECOND,
    Missing,
    MonitorRecord,
    RecordKind,
    TelegramLog,
)
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.monitor.xmlio import export_xml

NOTHING = Missing(0, None)
_LINK = LinkInfo("Home Assistant", "", 0, "IpTunneling")


def _at(*ticks: int) -> list[MonitorRecord]:
    return [
        MonitorRecord(kind=RecordKind.TELEGRAM, ticks=tick, raw=bytes([0x29, tick]))
        for tick in ticks
    ]


def _record(log: TelegramLog, *ticks: int) -> None:
    for record in _at(*ticks):
        log.append(record)


def _ticks(log: TelegramLog) -> list[int]:
    return [record.ticks for record in log.snapshot()]


# --- the log ---------------------------------------------------------------


def test_what_is_dropped_while_recording_is_counted() -> None:
    log = TelegramLog(max_records=20)
    _record(log, *range(20))
    assert log.missing == NOTHING
    _record(log, 20)  # the oldest tenth goes
    assert log.missing == Missing(2, 2)
    _record(log, 21, 22)
    assert log.missing == Missing(4, 4)
    assert _ticks(log)[0] == 4


def test_a_lower_cap_drops_and_a_higher_one_brings_nothing_back() -> None:
    log = TelegramLog(max_records=20)
    _record(log, *range(15))
    log.set_max_records(10)
    assert log.missing == Missing(5, 5)
    log.set_max_records(0)
    assert log.missing == Missing(5, 5)


def test_a_cleared_log_misses_nothing() -> None:
    log = TelegramLog(max_records=10)
    _record(log, *range(12))
    log.clear()
    assert log.missing == NOTHING
    _record(log, 50)
    assert log.missing == NOTHING


def test_a_loaded_recording_starts_the_count_anew() -> None:
    log = TelegramLog(max_records=10)
    _record(log, *range(12))
    assert log.replace(_at(*range(13))).left_out == 3
    assert log.missing == Missing(3, 3)
    assert log.replace(_at(*range(10))).left_out == 0
    assert log.missing == NOTHING


@pytest.mark.parametrize("keep", ["unsaved", "all"])
def test_what_is_missing_of_telegrams_that_stay_is_still_missing(keep: str) -> None:
    """The telegrams saved with a project come before them: complete is only what follows."""
    log = TelegramLog(max_records=10)
    _record(log, *range(100, 111))
    assert log.missing == Missing(1, 101)
    log.set_max_records(0)
    log.replace(_at(1, 2), keep=keep)  # type: ignore[arg-type]
    assert _ticks(log) == [1, 2, *range(101, 111)]
    assert log.missing == Missing(1, 101)
    # Dropping the saved ones, too, leaves the later time.
    log.set_max_records(11)
    assert log.missing == Missing(2, 101)
    log.set_max_records(10)
    assert log.missing == Missing(3, 101)
    _record(log, 111)
    assert log.missing == Missing(4, 102)


def test_only_what_is_missing_of_the_telegrams_that_stay_counts() -> None:
    log = TelegramLog(max_records=10)
    log.replace(_at(*range(12)))  # two of the file do not fit
    _record(log, 50, 51)
    assert log.missing == Missing(4, 4)
    # The file's telegrams go, and nothing recorded since is missing.
    log.replace(_at(40), keep="unsaved")
    assert _ticks(log) == [40, 50, 51]
    assert log.missing == NOTHING


def test_telegrams_written_to_a_projects_file_are_not_missing_later() -> None:
    log = TelegramLog(max_records=10)
    _record(log, *range(11))
    log.mark_saved(log.state, in_project=True)
    _record(log, 50)
    log.replace([], keep="unsaved")
    assert _ticks(log) == [50]
    assert log.missing == NOTHING


# --- the window ------------------------------------------------------------


@pytest.fixture
def context() -> Iterator[None]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures.value
    io.set_ini_filename("")
    yield
    imgui.destroy_context(context)


@pytest.fixture(params=[MonitorKind.GROUP, MonitorKind.BUS, MonitorKind.ACTIVITY])
def monitor(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, context: None
) -> Monitor:
    monitor = Monitor(monkeypatch, request.param)
    monitor.log.set_max_records(10)
    return monitor


def _note(count: int, seconds: float) -> str:
    ticks = int(seconds * TICKS_PER_SECOND)
    return S.ENTRIES_MISSING(count).format(
        count=count, time=f"{date_text(ticks)} {time_text(ticks)}"
    )


def _notes(monitor: Monitor) -> list[str]:
    """What the icon in the toolbar says while the mouse is on it; [] without the icon."""
    screen = monitor.screen
    imgui.get_io().add_mouse_pos_event(-1, -1)
    screen.frame()
    screen.frame()
    # Without the mouse on it only the icon is there, and no text.
    assert _shown(screen) == []
    if not screen.shows(ICON_INFO):
        return []
    screen.hover(ICON_INFO)
    return _shown(screen)


def _shown(screen: Screen) -> list[str]:
    return [text for text in screen.texts if "(Settings > Monitor)" in text]


def _load(monitor: Monitor, path: Path, count: int) -> None:
    path.write_bytes(
        export_xml([telegram("1/2/3", seconds=second) for second in range(count)])
    )
    monitor.service.stop(monitor.kind)
    monitor.log.mark_saved()
    monitor.ask_import()
    monitor.screen.opening[-1].choose(path)
    monitor.screen.frame()


def test_the_icon_has_the_color_of_an_information(
    monitor: Monitor, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: dict[str, tuple[float, float, float]] = {}
    colored = imgui.text_colored

    def record(color: imgui.ImVec4, text: str) -> None:
        drawn[text] = (color.x, color.y, color.z)
        colored(color, text)

    monkeypatch.setattr(imgui, "text_colored", record)
    monitor.record(*(telegram("1/2/3", seconds=second) for second in range(11)))
    monitor.screen.frame()
    info = status_color("info")
    assert drawn[ICON_INFO] == (info.x, info.y, info.z)


def test_the_window_says_what_was_dropped_while_recording(monitor: Monitor) -> None:
    monitor.record(*(telegram("1/2/3", seconds=second) for second in range(10)))
    assert _notes(monitor) == []
    monitor.record(telegram("1/2/3", seconds=10))
    assert _notes(monitor) == [_note(1, 1)]
    monitor.record(telegram("1/2/3", seconds=11))
    assert _notes(monitor) == [_note(2, 2)]
    # A higher limit does not bring them back.
    monitor.service.set_max_records(monitor.kind, 100)
    assert _notes(monitor) == [_note(2, 2)]
    monitor.service.clear_log(monitor.kind)
    assert _notes(monitor) == []


def test_loading_names_what_is_in_the_window_and_what_was_left_out(
    monitor: Monitor, tmp_path: Path
) -> None:
    path = tmp_path / "log.xml"
    _load(monitor, path, 12)
    assert _notes(monitor) == [_note(2, 2)]
    assert len(monitor.log) == 10
    loaded = S.IMPORTED(10).format(count=10, path=path)
    assert monitor.screen.shows(f"{loaded}. {S.IMPORT_LEFT_OUT(2).format(count=2)}")
    # As the message says: with a higher limit, loading again brings them.
    monitor.service.set_max_records(monitor.kind, 12)
    _load(monitor, path, 12)
    assert _notes(monitor) == []
    assert monitor.screen.shows(S.IMPORTED(12).format(count=12, path=path))


@pytest.mark.parametrize(("frames", "kept"), [(9, 9), (10, 10), (13, 10)])
def test_home_assistants_history_counts_what_is_in_the_monitor(
    monkeypatch: pytest.MonkeyPatch, context: None, frames: int, kept: int
) -> None:
    monitor = Monitor(monkeypatch, MonitorKind.GROUP)
    monitor.log.set_max_records(10)
    start = datetime(2026, 11, 6, 10)
    history = [
        (telegram("1/2/3").raw, start + timedelta(seconds=second))
        for second in range(frames)
    ]
    assert monitor.service.load_foreign(history, _LINK) == kept
    assert sum(record.is_telegram for record in monitor.log.snapshot()) == kept
