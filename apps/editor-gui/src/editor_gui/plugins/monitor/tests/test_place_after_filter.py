"""Which telegrams are in view after another filter: the one clicked last, else those that were.
Drawn with the real table, clicked and scrolled with a real mouse on a screen that is not shown."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.tests.telegram_table_support import CTRL
from editor_gui.plugins.monitor.tests.test_address_filters import (
    Filtered,
    device,
    group,
    sent,
)
from xknxeditor.app.plugins.connection.service import BusmonitorState
from xknxeditor.app.plugins.monitor.address_filter import AddressFilters
from xknxeditor.app.plugins.monitor.records import MonitorRecord
from xknxeditor.app.plugins.monitor.service import MonitorKind

COUNT = 6000
# Every 40th telegram is to the lamp (1/1/1), so 150 of them; the others to 1/1/2 and 1/1/3.
LAMP, OTHERS = "1/1/1", ("1/1/2", "1/1/3")


def nth(i: int) -> MonitorRecord:
    return sent("1.1.1", LAMP if i % 40 == 7 else OTHERS[i % 2], i)


class Recording(Filtered):
    """A recording of 6,000 telegrams."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        super().__init__(monkeypatch, kind)
        # The lower edge of the table on the screen.
        self.edge = 0.0
        row_selectable = table.row_selectable

        def note_edge(*args: Any) -> tuple[bool, bool]:
            self.edge = internal.get_current_window().inner_rect.max.y
            return row_selectable(*args)

        monkeypatch.setattr(table, "row_selectable", note_edge)
        self.records = [nth(i) for i in range(COUNT)]
        self.record(*self.records)
        self.settle()

    def settle(self) -> None:
        """Draw until the filter is through and the table is where it stays."""
        for _ in range(3):
            self.frame()
        while self.view.filtering:
            self.frame()
        for _ in range(3):
            self.frame()

    def filter(self, text: str) -> None:
        self.view.filter = text
        self.settle()

    def filter_addresses(self, *filters: table.AddressFilter) -> None:
        self.view.address_filters = AddressFilters(filters)
        self.settle()

    def wheel(self, up: float) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(400, 400)
        self.frame()
        io.add_mouse_wheel_event(0, up)
        self.frame()
        self.frame()

    def scroll_to(self, number: int) -> None:
        """Turn the wheel until the telegram ``number`` is in view."""
        for _ in range(3000):
            shown = self.in_view
            if number in shown:
                return
            self.wheel(3 if number < shown[0] else -3)
        raise AssertionError(number)

    def scroll_to_start(self) -> None:
        while self.view.view[0].number not in self.in_view:
            self.wheel(1000)

    @property
    def in_view(self) -> list[int]:
        """The telegrams drawn between the header and the lower edge, at least half of each."""
        top = self.headers[0][1]
        return sorted(n for n, (_, y) in self.rows.items() if top < y < self.edge)

    def height(self, record: MonitorRecord) -> float:
        """Where the row of ``record``, which has to be in view, is on the screen."""
        assert record.number in self.in_view
        return self.rows[record.number][1]


@pytest.fixture
def new_recording(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Callable[..., Recording]]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    io.config_mac_osx_behaviors = False
    yield lambda kind=MonitorKind.GROUP: Recording(monkeypatch, kind)
    imgui.destroy_context(context)


@pytest.fixture
def recording(new_recording: Callable[..., Recording]) -> Recording:
    return new_recording()


@pytest.fixture
def slow(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """From the call on each frame filters only 256 telegrams, as in a long recording."""
    return lambda: monkeypatch.setattr(table, "_FILTER_BUDGET", -1.0)


# --- a telegram that was clicked ------------------------------------------


@pytest.mark.parametrize("kind", list(MonitorKind))
@pytest.mark.parametrize("small_steps", [False, True])
def test_the_clicked_telegram_stays_when_the_filter_goes(
    new_recording: Callable[..., Recording],
    slow: Callable[[], None],
    kind: MonitorKind,
    small_steps: bool,
) -> None:
    recording = new_recording(kind)
    if small_steps:
        slow()
    recording.filter("lamp switch")
    assert len(recording.view.view) == 150
    clicked = recording.records[5207]
    recording.scroll_to(clicked.number)
    recording.click(clicked)
    height = recording.height(clicked)
    recording.filter("")
    assert len(recording.view.view) == COUNT
    assert abs(recording.height(clicked) - height) <= 2
    assert recording.marked == [clicked]
    # What came just before it is there too.
    assert clicked.number - 3 in recording.in_view
    # And back.
    recording.filter("lamp switch")
    assert abs(recording.height(clicked) - height) <= 2


def test_the_clicked_telegram_stays_when_the_filtered_list_is_short(
    recording: Recording,
) -> None:
    """All rows found fit, so its end is in view as well."""
    recording.records[3000].raw = sent("1.1.9", LAMP).raw
    recording.view.address_filters = AddressFilters((device("1.1.9"),))
    recording.settle()
    recording.click(recording.records[3000])
    recording.filter_addresses()
    assert 3001 in recording.in_view
    assert len(recording.view.view) == COUNT


@pytest.mark.parametrize("hide", [False, True])
def test_the_telegram_of_the_menu_stays(recording: Recording, hide: bool) -> None:
    """A right click marks nothing, and the row marked before is far away."""
    recording.click(recording.view.view[recording.in_view[-3] - 1])
    clicked = recording.records[3007]
    recording.scroll_to(clicked.number)
    recording.scroll_to(clicked.number + 8)
    height = recording.height(clicked)
    recording.choose(clicked, f"{'Hide' if hide else 'Only'} Group Address 1/1/1")
    recording.settle()
    assert recording.view.address_filters
    # Hidden itself, the next one is at its place. The buttons of the filters are above the table.
    shown = recording.records[3008] if hide else clicked
    assert abs(recording.height(shown) - height) <= 60
    recording.filter_addresses()
    assert abs(recording.height(clicked) - height) <= 2


def test_a_menu_of_a_log_that_is_gone_keeps_nothing(recording: Recording) -> None:
    clicked = recording.records[3007]
    recording.scroll_to(clicked.number)
    recording.right_click(clicked)
    recording.service.load(MonitorKind.GROUP, [nth(i) for i in range(4000)])
    recording.frame()
    position = recording.menu["Only Group Address 1/1/1"]
    for down in (False, True, False):
        recording._mouse(position, down)  # pyright: ignore[reportPrivateUsage]
    recording.settle()
    assert recording.view.address_filters
    assert recording.view._clicked is None  # pyright: ignore[reportPrivateUsage]


def test_the_nearest_one_is_in_view_when_the_filter_hides_the_clicked_one(
    recording: Recording,
) -> None:
    clicked = recording.records[3010]
    recording.scroll_to(clicked.number)
    recording.click(clicked)
    height = recording.height(clicked)
    recording.filter("lamp switch")
    # Telegram 3008 is nearer than 3048.
    assert abs(recording.height(recording.records[3007]) - height) <= 2
    recording.filter("")
    assert abs(recording.height(clicked) - height) <= 2


def test_a_marked_telegram_counts_wherever_the_table_is(recording: Recording) -> None:
    clicked = recording.records[3007]
    recording.scroll_to(clicked.number)
    recording.click(clicked)
    recording.scroll_to_start()
    recording.filter("lamp switch")
    assert clicked.number in recording.in_view


def test_a_click_from_long_ago_does_not_count(recording: Recording) -> None:
    """The telegram is neither marked any more nor in view."""
    clicked = recording.records[3007]
    recording.scroll_to(clicked.number)
    recording.click(clicked)
    recording.key(imgui.Key.escape)
    assert not recording.marked
    recording.scroll_to(1000)
    top = recording.in_view[0]
    recording.filter("lamp")
    recording.filter("")
    assert clicked.number not in recording.in_view
    assert recording.in_view[0] == top


def test_a_telegram_in_view_counts_also_when_it_is_not_marked(
    recording: Recording,
) -> None:
    clicked = recording.records[3007]
    recording.scroll_to(clicked.number)
    recording.scroll_to(clicked.number + 8)
    recording.click(clicked)
    recording.click(clicked, CTRL)
    assert not recording.marked
    height = recording.height(clicked)
    recording.filter("lamp switch")
    assert abs(recording.height(clicked) - height) <= 2


def test_the_last_click_and_the_last_place_count(recording: Recording) -> None:
    """What was clicked or scrolled to in the filtered rows, not what was before."""
    first, second = recording.records[3007], recording.records[3207]
    recording.scroll_to(first.number)
    recording.click(first)
    recording.filter("lamp switch")
    recording.scroll_to(second.number)
    recording.click(second)
    recording.filter("")
    assert second.number in recording.in_view
    recording.key(imgui.Key.escape)
    recording.scroll_to(1000)
    top = recording.in_view[0]
    recording.filter("1/1")
    assert recording.in_view[0] == top


# --- nothing clicked ------------------------------------------------------


def test_without_a_click_the_topmost_telegram_stays(recording: Recording) -> None:
    recording.scroll_to(3000)
    top = recording.in_view[0]
    recording.filter("lamp status")  # every second one, but for the lamp
    assert abs(recording.in_view[0] - top) <= 2
    recording.filter("")
    assert recording.in_view[0] == top


def test_the_topmost_of_a_filtered_list_stays_also_at_its_end(
    recording: Recording,
) -> None:
    """Nothing arrives, so there is no end to follow."""
    recording.filter("lamp switch")
    recording.wheel(100)
    recording.wheel(-100)
    assert recording.view.view[-1].number in recording.in_view
    top = recording.in_view[0]
    recording.filter("")
    assert recording.in_view[0] == top


@pytest.mark.parametrize("kind", list(MonitorKind))
def test_the_end_of_a_running_recording_is_still_followed(
    new_recording: Callable[..., Recording],
    monkeypatch: pytest.MonkeyPatch,
    slow: Callable[[], None],
    kind: MonitorKind,
) -> None:
    recording = new_recording(kind)
    if kind is MonitorKind.BUS:
        monkeypatch.setattr(
            type(recording.connection), "busmonitor_state", BusmonitorState.RUNNING
        )
    else:
        recording.service.channel(kind).session = True
    recording.settle()
    recording.wheel(-100)  # the bus monitor shows a note above the table now
    slow()
    arrived = COUNT
    for text in ("lamp switch", "nothing at all", "lamp", ""):
        recording.view.filter = text
        for _ in range(40):
            recording.record(nth(arrived))
            arrived += 1
            recording.frame()
        recording.settle()
        if text != "nothing at all":
            assert recording.view.view[-1].number in recording.in_view, text
    recording.record(nth(arrived))
    recording.settle()
    assert arrived + 1 in recording.in_view


# --- typing ---------------------------------------------------------------


@pytest.mark.parametrize("click", [False, True])
@pytest.mark.parametrize("small_steps", [False, True])
def test_the_place_survives_typing_a_word_and_deleting_it(
    recording: Recording, slow: Callable[[], None], click: bool, small_steps: bool
) -> None:
    """Every letter is another filter, also before the last one is through."""
    recording.scroll_to(3007)
    clicked = recording.records[3006]
    if click:
        recording.scroll_to(3015)
        recording.click(clicked)
    before = recording.in_view
    if small_steps:
        slow()
    word = "lamp switch x"  # finds nothing in the end
    typed = [word[:n] for n in range(1, len(word) + 1)]
    for text in (*typed, *reversed(typed), ""):
        recording.view.filter = text
        recording.frame()
        recording.frame()
    recording.settle()
    assert recording.in_view == before


def test_scrolling_while_it_is_filtered_wins(
    recording: Recording, slow: Callable[[], None]
) -> None:
    recording.scroll_to(3007)
    recording.click(recording.records[3006])
    slow()
    recording.view.filter = "1/1"
    for _ in range(5):
        recording.frame()
    assert recording.view.filtering
    recording.wheel(-3)
    recording.settle()
    assert max(recording.in_view) < 200


# --- what must not change -------------------------------------------------


def test_only_rows_of_the_new_filter_are_drawn(
    recording: Recording, slow: Callable[[], None]
) -> None:
    recording.scroll_to(3008)
    recording.click(recording.records[3007])
    slow()
    lamps = {r.number for r in recording.records if r.number % 40 == 8}
    recording.view.filter = "lamp switch"
    recording.frame()
    while recording.view.filtering:
        assert set(recording.rows) <= lamps
        recording.frame()
    assert set(recording.rows) <= lamps


@pytest.mark.parametrize("loaded", [False, True])
def test_another_log_starts_anew(recording: Recording, loaded: bool) -> None:
    recording.scroll_to(3007)
    recording.click(recording.records[3006])
    if loaded:
        recording.service.load(MonitorKind.GROUP, [nth(i) for i in range(5000)])
    else:
        recording.log.clear()
        recording.frame()
        recording.record(*[nth(i) for i in range(5000)])
    recording.settle()
    before = recording.in_view
    assert 3007 not in before
    recording.filter("1/1")
    assert recording.in_view == before


def test_a_clicked_telegram_that_dropped_out_leaves_the_oldest(
    recording: Recording,
) -> None:
    recording.scroll_to(1008)
    recording.click(recording.records[1007])
    recording.log.set_max_records(3000)
    recording.view.filter = "lamp switch"
    recording.settle()
    assert recording.view.view[0].number in recording.in_view


def test_hidden_groups_come_and_go_around_the_clicked_telegram(
    recording: Recording,
) -> None:
    clicked = recording.records[3006]
    recording.scroll_to(3007)
    recording.scroll_to(3015)
    recording.click(clicked)
    height = recording.height(clicked)
    for filters in ((group("1/1/2", True),), (group("1/1/3", True),), ()):
        recording.filter_addresses(*filters)
        assert min(abs(n - 3007) for n in recording.in_view) <= 1
    assert abs(recording.height(clicked) - height) <= 2
