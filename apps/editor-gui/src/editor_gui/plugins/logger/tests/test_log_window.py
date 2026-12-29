"""The Logs panel: what its rows show, the filter and the level, the copied log, clearing, and very
long and very many entries."""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.logger import ui
from editor_gui.plugins.logger.plugin import LoggerPlugin
from editor_gui.plugins.logger.strings import S
from editor_gui.plugins.logger.ui import LogPanel
from editor_gui.widgets.icon_button import ICON_CLEAR, ICON_COPY
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.plugins.logger.service import LogService

# pyright: reportPrivateUsage=false


class _Window:
    """The panel over a real log. ``rows`` are the messages the last frame drew, ``click`` an icon
    button to press in the next frame."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.log = LogService()
        self.log.clear()
        self.panel = LogPanel(
            self.log.get_records, self.log.records_version, self.log.clear
        )
        self.rows: list[str] = []
        self.tops: list[float] = []
        self.copied: list[str] = []
        self.tooltips: list[str] = []
        self.click: str | None = None
        row = self.panel._render_row
        text, disabled = imgui.text_unformatted, imgui.text_disabled

        def show(value: str) -> None:
            self.rows[-1] += value
            text(value)

        def show_disabled(value: str) -> None:
            if imgui.table_get_column_index() == 2:
                self.rows[-1] += value
            disabled(value)

        def render_row(record: Any) -> None:
            self.rows.append("")
            monkeypatch.setattr(imgui, "text_unformatted", show)
            monkeypatch.setattr(imgui, "text_disabled", show_disabled)
            row(record)
            monkeypatch.setattr(imgui, "text_unformatted", text)
            monkeypatch.setattr(imgui, "text_disabled", disabled)
            self.tops.append(imgui.get_item_rect_min().y)

        def button(icon: str, _id: str, _tip: str, *, enabled: bool = True) -> bool:
            pressed = enabled and self.click == icon
            if pressed:
                self.click = None
            return pressed

        monkeypatch.setattr(self.panel, "_render_row", render_row)
        monkeypatch.setattr(ui, "icon_button", button)
        monkeypatch.setattr(ui, "wrapped_tooltip", self.tooltips.append)
        # Never the clipboard of the computer the tests run on.
        monkeypatch.setattr(imgui, "set_clipboard_text", self.copied.append)

    def draw(self, frames: int = 2) -> list[str]:
        for _ in range(frames):
            self.rows.clear()
            self.tops.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(800, 400))
            imgui.begin("Logs")
            self.panel.render()
            imgui.end()
            imgui.end_frame()
        return self.rows


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 400)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    yield _Window(monkeypatch)
    imgui.destroy_context(ctx)


def test_rows_show_the_messages_from_info_on_in_their_order(window: _Window) -> None:
    window.log.debug("traced", "app")
    window.log.info("opened", "project", path="/a", devices=3)
    window.log.error("failed", "app")
    assert window.draw() == ["opened  path=/a  devices=3", "failed"]


@pytest.mark.parametrize(
    ("level", "shown"),
    [
        (0, ["d", "i", "w", "e", "c"]),
        (1, ["i", "w", "e", "c"]),
        (2, ["w", "e", "c"]),
        (3, ["e", "c"]),
    ],
)
def test_the_level_hides_what_is_below_it(
    window: _Window, monkeypatch: pytest.MonkeyPatch, level: int, shown: list[str]
) -> None:
    logger = logging.getLogger("xknxeditor.download")
    for name in ("debug", "info", "warning", "error", "critical"):
        getattr(logger, name)(name[0])
    monkeypatch.setattr(ui, "combo", lambda *_args: (True, level))
    assert window.draw() == shown


@pytest.mark.parametrize(
    "text",
    [
        "TIMEOUT",
        "error=time",
        "failed  device",
        "failed  device=1.1.4  error",
        "Project",
    ],
)
def test_the_filter_finds_what_a_row_shows(window: _Window, text: str) -> None:
    window.log.info("started", "app", device="1.1.5")
    window.log.warning("failed", "project", device="1.1.4", error="Timeout")
    window.panel._filter_text = text
    assert window.draw() == ["failed  device=1.1.4  error=Timeout"]


def test_the_filter_finds_a_text_across_a_line_break(window: _Window) -> None:
    window.log.info("first line\nsecond line", "app")
    window.panel._filter_text = "line second"
    assert window.draw() == ["first line second line"]


def test_the_filter_finds_what_a_row_has_no_room_for(window: _Window) -> None:
    window.log.info("read", "app", data="x" * 2_000 + "end")
    window.log.info("other", "app")
    window.panel._filter_text = "xend"
    assert len(window.draw()) == 1


def test_entries_that_arrive_are_filtered_too(window: _Window) -> None:
    window.panel._filter_text = "bus"
    window.log.info("bus 1", "app")
    assert window.draw() == ["bus 1"]
    window.log.info("other", "app")
    window.log.info("bus 2", "app")
    assert window.draw() == ["bus 1", "bus 2"]


def test_the_whole_log_is_copied_also_with_a_filter(window: _Window) -> None:
    """What the filter hides is copied too: a report needs the steps before an error."""
    window.log.debug("traced", "app")
    window.log.info("opened", "project", path="/a")
    window.log.error("failed", "app", error="two\nlines")
    window.panel._filter_text = "failed"
    window.click = ICON_COPY
    window.draw()
    records = window.log.get_records()
    times = [record.timestamp_str for record in records]
    assert window.copied == [
        f"{times[0]} DEBUG [app] traced\n"
        f"{times[1]} INFO [project] opened  path=/a\n"
        f"{times[2]} ERROR [app] failed  error=two\nlines"
    ]


def test_an_entry_is_copied_with_the_same_characters_it_is_shown_with(
    window: _Window,
) -> None:
    # No-break spaces (French numbers), an ideographic space and a joined emoji.
    text = "1\u202f234,5\u00a0°C\u3000温度 👩\u200d🔧 Größe"
    window.log.info(text, "app")
    window.click = ICON_COPY
    assert window.draw() == [text]
    assert window.copied[0].endswith(text)


def test_a_nul_does_not_hide_the_rest_of_an_entry(window: _Window) -> None:
    window.log.info("gateway", "app", name="IP\0\0\0", address="1.1.0")
    window.click = ICON_COPY
    assert window.draw() == ["gateway  name=IP  address=1.1.0"]
    assert window.copied[0].endswith("name=IP  address=1.1.0")


def test_a_file_name_that_is_no_unicode_does_not_break_the_window(
    window: _Window,
) -> None:
    # os.fsdecode() of a name in another encoding; Dear ImGui refuses such a text.
    window.log.info("exported", "app", path="/tmp/Gr\udcf6\udcdfe.csv")
    window.click = ICON_COPY
    assert window.draw() == ["exported  path=/tmp/Gre.csv"]
    assert window.copied[0].endswith("path=/tmp/Gre.csv")


def test_clearing_empties_the_log_and_new_entries_show_again(window: _Window) -> None:
    window.log.info("before", "app")
    window.click = ICON_CLEAR
    assert window.draw() == []
    assert window.log.get_records() == []
    window.log.info("after", "app")
    assert window.draw() == ["after"]


def test_all_rows_have_the_same_height(window: _Window) -> None:
    """The clipper works out from one row where the others are."""
    window.log.info("one line", "app")
    window.log.info("two\r\nlines", "app", error="a\n  b\n\nc")
    window.log.info("last", "app")
    assert window.draw() == ["one line", "two lines  error=a b c", "last"]
    first, second, third = window.tops
    assert third - second == second - first


def test_a_very_long_entry_is_cut_in_its_row_and_copied_whole(window: _Window) -> None:
    text = "x" * 1_000_000
    window.log.info(text, "app", error=text)
    window.click = ICON_COPY
    (row,) = window.draw()
    assert len(row) < 3_000
    assert row.count("…") == 2
    assert window.copied[0].endswith(f"{text}  error={text}")


@pytest.mark.parametrize(
    ("entry", "tooltip"), [("a\nb", ["a\nb"]), ("a b", [])], ids=["two lines", "one"]
)
def test_the_tooltip_has_an_entry_the_row_shows_shortened(
    window: _Window,
    monkeypatch: pytest.MonkeyPatch,
    entry: str,
    tooltip: list[str],
) -> None:
    window.log.info(entry, "app")
    window.draw()
    monkeypatch.setattr(
        imgui, "is_item_hovered", lambda *_: imgui.table_get_column_index() == 2
    )
    window.panel._render_toolbar = lambda: None
    window.draw(1)
    assert window.tooltips == tooltip


def test_an_entry_of_an_earlier_day_shows_its_date_whole_in_the_tooltip(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The column is as wide as a time alone."""
    old = datetime.datetime(2026, 1, 20, 9, 22, 3)
    window.log._store(ui.LogRecord(old.timestamp(), "info", "app", "old"))
    window.log.info("new", "app")
    window.draw()
    tooltips: list[str] = []
    monkeypatch.setattr(imgui, "set_tooltip", tooltips.append)
    monkeypatch.setattr(
        imgui, "is_item_hovered", lambda *_: imgui.table_get_column_index() == 1
    )
    window.panel._render_toolbar = lambda: None
    window.draw(1)
    assert tooltips == [date_time_text(old, seconds=True)]


def test_only_the_rows_in_view_are_drawn_and_the_newest_is_in_view(
    window: _Window,
) -> None:
    """100,000 entries: the log keeps the newest 10,000 of them."""
    for number in range(100_000):
        window.log._store(ui.LogRecord(0.0, "info", "app", f"entry {number}"))
    rows = window.draw(4)
    assert len(window.log.get_records()) == 10_000
    assert 5 < len(rows) < 60
    assert rows[-1] == "entry 99999"


def test_scrolled_up_the_view_stays_while_entries_arrive(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in range(200):
        window.log.info(f"entry {number}", "app")
    assert window.draw(4)[-1] == "entry 199"
    end_table = imgui.end_table

    def scroll_up() -> None:
        imgui.set_scroll_y(0.0)
        end_table()

    with monkeypatch.context() as patch:
        patch.setattr(imgui, "end_table", scroll_up)
        window.draw(1)
    # The clipper always draws the first row, so the second one tells where the view is.
    assert window.draw()[1] == "entry 1"
    window.log.info("new", "app")
    rows = window.draw(3)
    assert rows[1] == "entry 1"
    assert "new" not in rows


@pytest.mark.parametrize("number", [0, 57, 199])
def test_an_entry_jumped_to_is_in_view_and_highlighted(
    window: _Window, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    now = [100.0]
    monkeypatch.setattr(ui.time, "monotonic", lambda: now[0])
    marked: list[int] = []
    monkeypatch.setattr(
        imgui, "table_set_bg_color", lambda *_: marked.append(len(window.rows) - 1)
    )
    for entry in range(200):
        window.log.info(f"entry {entry}", "app")
    window.draw(4)
    window.panel.show(window.log.get_records()[number])
    window.draw(3)
    marked.clear()
    rows = window.draw(1)
    row = rows.index(f"entry {number}")
    assert 0 <= window.tops[row] < 400
    assert marked == [row]
    # The view stays there when entries arrive, and the highlight goes.
    if number != 199:
        window.log.info("new", "app")
        assert "new" not in window.draw(3)
    now[0] += 3.0
    window.draw(1)
    marked.clear()
    assert f"entry {number}" in window.draw(1)
    assert marked == []


def test_a_jump_takes_back_the_filter_and_the_level_that_hide_the_entry(
    window: _Window,
) -> None:
    window.log.warning("wanted", "app")
    window.log.info("other", "app")
    (wanted, _) = window.log.get_records()
    # What shows it stays.
    window.panel._filter_text = "want"
    window.panel._min_level_idx = 2
    window.panel.show(wanted)
    assert window.draw() == ["wanted"]
    window.panel._filter_text = "other"
    window.panel.show(wanted)
    assert window.panel._min_level_idx == 2
    assert window.draw() == ["wanted"]
    window.panel._min_level_idx = 3
    window.panel.show(wanted)
    assert window.draw() == ["wanted"]


def test_a_jump_to_an_entry_that_is_gone_is_dropped(window: _Window) -> None:
    window.log.warning("wanted", "app")
    window.panel.show(window.log.get_records()[0])
    window.log.clear()
    window.log.info("new", "app")
    assert window.draw() == ["new"]
    assert window.panel._target is None


def test_the_panel_is_asked_to_the_front_once() -> None:
    log = LogService()
    log.clear()
    log.warning("wanted", "app")
    plugin = LoggerPlugin(log)
    assert not plugin.take_focus_request()
    plugin.show_record(log.get_records()[0])
    assert plugin.take_focus_request()
    assert not plugin.take_focus_request()


def test_the_count_tells_how_many_are_shown(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    counts: list[str] = []
    monkeypatch.setattr(window.panel, "_render_table", lambda: None)
    monkeypatch.setattr(imgui, "text_disabled", counts.append)
    window.log.debug("a", "app")
    window.log.info("b", "app")
    window.draw(1)
    window.panel._min_level_idx = 0
    window.draw(1)
    assert counts == ["1/2", "2"]


def test_an_unknown_level_has_a_name_and_an_icon(window: _Window) -> None:
    assert ui._level_name("notice") == "notice"
    assert ui._level_name("critical") == S.LEVEL_ERROR
    window.log._store(ui.LogRecord(0.0, "notice", "app", "text"))
    assert window.draw() == ["text"]
