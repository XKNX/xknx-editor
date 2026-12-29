"""A click belongs to the telegram it began on, also when the table moves under the mouse: the bar
above it gets higher or lower, or telegrams arrive. The whole panel in a narrow window, clicked
with a real mouse on a screen that is not shown."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal
from xknx.dpt import DPTArray, DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress

from editor_gui.plugins.monitor.tests.telegram_table_support import (
    CTRL,
    SHIFT,
    Filtered,
)
from editor_gui.plugins.monitor.tests.telegram_view_support import NotedPlaces
from editor_gui.plugins.monitor.ui import MonitorPanel
from xknxeditor.app.plugins.monitor.formatting import (
    DeviceEntry,
    GroupAddressEntry,
    ProjectIndex,
)
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind

SWITCH, TEMPERATURE = "1/2/3", "1/2/4"
# The bar of a temperature needs a line more than the empty one at this width.
NARROW = (560.0, 500.0)
LEFT, RIGHT = 0, 1


def sent(number: int) -> MonitorRecord:
    """Switching (1.001) by 1.1.1 and a temperature (9.001) by 1.1.2, in turn."""
    warm = number % 2 == 0
    value = DPTArray((0x0C, 0x1A)) if warm else DPTBinary(1)
    data = (
        bytes((3, 0, 0x80, *value.value))
        if isinstance(value, DPTArray)
        else b"\x01\x00\x81"
    )
    raw = (
        b"\x29\x00\xbc\xe0"
        + IndividualAddress("1.1.2" if warm else "1.1.1").raw.to_bytes(2, "big")
        + GroupAddress(TEMPERATURE if warm else SWITCH).raw.to_bytes(2, "big")
        + data
    )
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=number, raw=raw)


class Clicked(Filtered):
    """The monitor panel with one of its tabs open."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        super().__init__(monkeypatch, kind)
        self.index = ProjectIndex(
            group_addresses={
                GroupAddress(SWITCH).raw: GroupAddressEntry(SWITCH, "Lamp", "DPST-1-1"),
                GroupAddress(TEMPERATURE).raw: GroupAddressEntry(
                    TEMPERATURE, "Room", "DPST-9-1"
                ),
            },
            devices={IndividualAddress("1.1.1").raw: DeviceEntry("Button")},
        )
        self.places = NotedPlaces()
        self.panel = MonitorPanel(
            self.service,
            self.connection,
            lambda: [],
            lambda: self.index,
            places=self.places,
        )
        self.view = self.panel._views[kind]  # pyright: ignore[reportPrivateUsage]
        # Lines above the table that come and go, in the tabs without a bar too.
        self.lines = 0
        # Such a place of any height.
        self.gap = 0.0
        self.toggled = 0
        self.panel.set_layout_toggler(self._toggle)
        self.screen.size = NARROW
        self.screen.draw = self._draw
        self.panel.open_tab(kind.value)
        self.records: list[MonitorRecord] = []
        self.settle()

    @property
    def jumps(self) -> list[int]:
        """The devices shown."""
        return [address.raw for address in self.places.shown]

    def _toggle(self) -> None:
        self.toggled += 1

    def _draw(self) -> None:
        if self.gap:
            imgui.dummy(imgui.ImVec2(1, self.gap))
        for _ in range(self.lines):
            imgui.text("A note")
        self.panel.render()

    def settle(self) -> None:
        for _ in range(4):
            self.frame()

    def arrive(self, count: int) -> None:
        new = [sent(len(self.records) + i + 1) for i in range(count)]
        self.records += new
        self.record(*new)

    def button(self, button: int, down: bool) -> None:
        imgui.get_io().add_mouse_button_event(button, down)
        self.frame()

    def point_at(self, record: MonitorRecord) -> None:
        """Move the mouse there; the next click is none of those before."""
        self.wait()
        imgui.get_io().add_mouse_pos_event(*self.rows[record.number])
        self.frame()

    def wait(self) -> None:
        """Until no click counts together with one of before."""
        io = imgui.get_io()
        for _ in range(int(io.mouse_double_click_time / io.delta_time) + 2):
            self.frame()

    def double_click(self, meanwhile: Callable[[], None]) -> None:
        """Two clicks where the mouse is, ``meanwhile`` between them."""
        self.button(LEFT, True)
        self.button(LEFT, False)
        meanwhile()
        self.settle()
        self.button(LEFT, True)
        self.button(LEFT, False)
        self.settle()

    def under_mouse(self) -> int | None:
        """The telegram drawn under the mouse in the last frame."""
        y = imgui.get_io().mouse_pos.y
        half = self.view._row_height / 2  # pyright: ignore[reportPrivateUsage]
        return next((n for n in self.in_view if abs(self.rows[n][1] - y) < half), None)

    @property
    def in_view(self) -> list[int]:
        """The telegrams drawn below the header; imgui also asks for some that are not in view."""
        return sorted(n for n, (_, y) in self.rows.items() if y > self.headers[0][1])

    @property
    def last(self) -> MonitorRecord:
        return self.view.view[-1]

    @property
    def follows(self) -> bool:
        """Whether the newest telegram is in view, after another one arrived."""
        self.arrive(1)
        self.settle()
        return self.at_end

    @property
    def at_end(self) -> bool:
        return self.view._place is not None and self.view._place.at_end  # pyright: ignore[reportPrivateUsage]

    def bar(self) -> str:
        """The address in the bar."""
        return self.panel._cmd_address  # pyright: ignore[reportPrivateUsage]

    def is_about(self, record: MonitorRecord) -> None:
        """All of the window is about ``record``: what is marked, and what the bar shows."""
        self.settle()
        assert self.marked == [record]
        assert self.view.focused is record
        if self.kind is MonitorKind.GROUP:
            assert self.bar() == (SWITCH if record.number % 2 else TEMPERATURE)


@pytest.fixture
def new_panel(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Clicked]]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    io.config_mac_osx_behaviors = False

    def new(kind: MonitorKind = MonitorKind.GROUP, count: int = 60) -> Clicked:
        panel = Clicked(monkeypatch, kind)
        panel.arrive(count)
        panel.settle()
        return panel

    yield new
    imgui.destroy_context(context)


def menu_of(record: MonitorRecord) -> list[str]:
    address, device = (SWITCH, "1.1.1") if record.number % 2 else (TEMPERATURE, "1.1.2")
    return [
        f"{action} {what}"
        for action in ("Show", "Only", "Hide")
        for what in (f"Group Address {address}", f"Device {device}")
    ]


def device_of(record: MonitorRecord) -> int:
    return IndividualAddress("1.1.1" if record.number % 2 else "1.1.2").raw


# --- the bar of the Group Monitor ------------------------------------------


def test_the_bar_moves_the_table(new_panel: Callable[..., Clicked]) -> None:
    """What the tests below stand on: the first click moves another row under the mouse."""
    panel = new_panel(count=6)
    panel.point_at(panel.records[3])
    assert panel.under_mouse() == 4
    panel.button(LEFT, True)
    panel.settle()
    assert panel.under_mouse() != 4


@pytest.mark.parametrize("count", [6, 60])
def test_a_right_click_opens_the_menu_of_its_telegram(
    new_panel: Callable[..., Clicked], count: int
) -> None:
    panel = new_panel(count=count)
    clicked = panel.records[-3]
    assert clicked.number % 2 == 0
    panel.point_at(clicked)
    panel.button(RIGHT, True)
    panel.settle()
    panel.button(RIGHT, False)
    panel.settle()
    assert list(panel.menu) == menu_of(clicked)
    panel.is_about(clicked)


@pytest.mark.parametrize("back", [False, True])
@pytest.mark.parametrize("count", [6, 60])
def test_a_double_click_goes_to_the_device_of_its_telegram(
    new_panel: Callable[..., Clicked], count: int, back: bool
) -> None:
    """``back``: the bar gets lower, as it was higher before."""
    panel = new_panel(count=count)
    if back:
        panel.point_at(panel.records[-3])
        panel.button(LEFT, True)
        panel.button(LEFT, False)
        panel.settle()
    clicked = panel.records[-2 if back else -3]
    panel.point_at(clicked)
    for down in (True, False, True, False):
        panel.button(LEFT, down)
        panel.settle()
    assert panel.jumps == [device_of(clicked)]
    panel.is_about(clicked)


def test_the_first_row_and_what_the_bar_moves_there(
    new_panel: Callable[..., Clicked],
) -> None:
    """Its place is the header's after the first click, whose own menu is not meant."""
    panel = new_panel(count=6)
    clicked = panel.records[1]
    # The first of the rows is a temperature.
    panel.view.filter = "room"
    panel.settle()
    panel.point_at(clicked)
    panel.button(RIGHT, True)
    panel.settle()
    assert panel.under_mouse() is None
    panel.button(RIGHT, False)
    panel.settle()
    assert list(panel.menu) == menu_of(clicked)
    assert len(imgui.get_current_context().open_popup_stack) == 1


def test_the_second_click_presses_no_button_that_came_under_the_mouse(
    new_panel: Callable[..., Clicked], monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = new_panel()

    def button(label: str, *_size: object) -> bool:
        """The screen's own takes no click of the mouse."""
        pressed = internal.button_ex(label)
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        panel.drawn[label] = (low.x, low.y, high.x)
        return pressed

    monkeypatch.setattr(imgui, "button", button)
    clicked = panel.records[-3]
    label = next(b for b in panel.drawn if b.endswith("mon_extend_toggle"))
    left, _, right = panel.drawn[label]
    y = panel.rows[clicked.number][1]
    imgui.get_io().add_mouse_pos_event((left + right) / 2, y)
    panel.frame()
    panel.button(LEFT, True)
    panel.button(LEFT, False)
    top = panel.drawn[label][1]
    panel.gap = y - top - 10
    panel.settle()
    assert top + panel.gap < y < top + panel.gap + 20
    panel.button(LEFT, True)
    panel.button(LEFT, False)
    assert panel.jumps == [device_of(clicked)]
    assert not panel.toggled
    # A click of its own does press it.
    panel.wait()
    panel.button(LEFT, True)
    panel.button(LEFT, False)
    assert panel.toggled == 1


# --- every monitor ----------------------------------------------------------


@pytest.mark.parametrize("kind", list(MonitorKind))
@pytest.mark.parametrize("lines", [(0, 1), (1, 0), (0, 4), (4, 0)])
@pytest.mark.parametrize("button", [LEFT, RIGHT])
def test_lines_above_the_table_come_and_go(
    new_panel: Callable[..., Clicked],
    kind: MonitorKind,
    lines: tuple[int, int],
    button: int,
) -> None:
    panel = new_panel(kind)
    panel.lines = lines[0]
    panel.settle()
    clicked = panel.records[-7]
    panel.point_at(clicked)
    panel.button(button, True)
    panel.lines = lines[1]
    panel.settle()
    panel.button(button, False)
    if button == RIGHT:
        panel.settle()
        assert list(panel.menu) == menu_of(clicked)
    else:
        panel.button(LEFT, True)
        panel.button(LEFT, False)
        assert panel.jumps == [device_of(clicked)]
    panel.is_about(clicked)


@pytest.mark.parametrize("kind", list(MonitorKind))
def test_telegrams_arrive_during_a_double_click(
    new_panel: Callable[..., Clicked], kind: MonitorKind
) -> None:
    panel = new_panel(kind)
    clicked = panel.records[-2]
    panel.point_at(clicked)
    for down in (True, False, True, False):
        panel.button(LEFT, down)
        panel.arrive(3)
        panel.settle()
    assert panel.under_mouse() != clicked.number
    assert panel.jumps == [device_of(clicked)]
    panel.is_about(clicked)


def test_a_range_starts_from_the_telegram_of_the_double_click(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    clicked, end = panel.records[-2], panel.records[-1]
    panel.point_at(clicked)
    panel.double_click(lambda: setattr(panel, "lines", 4))
    panel.click(end, SHIFT)
    assert panel.marked == [clicked, end]


def test_a_double_click_with_ctrl_leaves_the_others_marked(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    other, clicked = panel.records[-8], panel.records[-2]
    panel.click(other)
    panel.settle()
    panel.point_at(clicked)
    imgui.get_io().add_key_event(CTRL, True)
    panel.frame()
    panel.double_click(lambda: panel.arrive(3))
    assert panel.under_mouse() != clicked.number
    assert panel.marked == [other, clicked]
    assert panel.jumps == [device_of(clicked)]


def test_a_double_click_whose_first_click_closes_a_menu(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    clicked = panel.records[-12]
    assert panel.right_click(panel.records[-2])
    panel.point_at(clicked)
    panel.double_click(lambda: panel.arrive(3))
    assert not panel.menu
    assert panel.jumps == [device_of(clicked)]
    panel.is_about(clicked)


@pytest.mark.parametrize("button", [LEFT, RIGHT])
def test_the_first_row_is_covered_by_what_is_above_the_table(
    new_panel: Callable[..., Clicked], button: int
) -> None:
    panel = new_panel()
    clicked = panel.records[panel.in_view[1] - 1]
    panel.point_at(clicked)
    panel.button(button, True)
    panel.lines = 5
    panel.settle()
    assert imgui.get_io().mouse_pos.y < panel.headers[0][1] - 20
    panel.button(button, False)
    panel.settle()
    if button == RIGHT:
        assert list(panel.menu) == menu_of(clicked)
    else:
        panel.button(LEFT, True)
        assert panel.jumps == [device_of(clicked)]
    panel.is_about(clicked)


@pytest.mark.parametrize("ctrl", [False, True])
def test_a_click_on_one_of_several_marked_while_telegrams_arrive(
    new_panel: Callable[..., Clicked], ctrl: bool
) -> None:
    """imgui waits with it until the button is let go."""
    panel = new_panel()
    first, second = panel.records[-2], panel.records[-4]
    panel.click(first)
    panel.settle()
    panel.click(second, CTRL)
    panel.settle()
    assert panel.marked == [second, first]
    panel.point_at(first)
    if ctrl:
        imgui.get_io().add_key_event(CTRL, True)
        panel.frame()
    panel.button(LEFT, True)
    panel.arrive(3)
    panel.settle()
    panel.button(LEFT, False)
    panel.settle()
    assert panel.marked == ([second] if ctrl else [first])
    assert panel.view.focused is first


def test_the_menu_of_one_of_several_marked_is_what_the_bar_shows(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    switch, warm = panel.records[-2], panel.records[-3]
    panel.click(switch)
    panel.settle()
    panel.click(warm, CTRL)
    panel.settle()
    assert panel.bar() == TEMPERATURE
    assert panel.right_click(switch) == menu_of(switch)
    assert panel.bar() == SWITCH
    assert panel.marked == [warm, switch]


# --- what is no click on a telegram ------------------------------------------


def test_a_second_click_elsewhere_is_a_click_of_its_own(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    first, second = panel.records[-2], panel.records[-5]
    for record in (first, second):
        panel.point_at(record)
        panel.button(LEFT, True)
        panel.button(LEFT, False)
    panel.is_about(second)
    assert not panel.jumps


def test_a_first_click_beside_the_rows_makes_no_double_click(
    new_panel: Callable[..., Clicked],
) -> None:
    """It was on what is above the table, which got higher since."""
    panel = new_panel()
    panel.lines = 4
    panel.settle()
    x, y = panel.rows[panel.in_view[0]]
    imgui.get_io().add_mouse_pos_event(x, y - 45)
    panel.settle()
    panel.double_click(lambda: setattr(panel, "lines", 0))
    assert not panel.jumps
    assert len(panel.marked) == 1


def test_a_click_of_before_the_tab_was_left_does_not_go_on(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    clicked = panel.records[-2]
    panel.click(clicked)
    panel.panel.open_tab("statistics")
    for _ in range(3):
        panel.screen.frame()
    imgui.get_io().add_mouse_pos_event(1, 1)
    panel.screen.frame()
    # The first click of two is made while the tab is not shown.
    imgui.get_io().add_mouse_pos_event(100, 300)
    panel.screen.frame()
    panel.button(LEFT, True)
    panel.panel.open_tab(MonitorKind.GROUP.value)
    panel.button(LEFT, False)
    panel.settle()
    panel.button(LEFT, True)
    panel.button(LEFT, False)
    assert not panel.jumps
    assert panel.marked != [clicked]


def test_the_log_is_replaced_between_the_clicks(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    panel.point_at(panel.records[-3])
    panel.button(LEFT, True)
    panel.button(LEFT, False)
    new = [sent(i + 1) for i in range(60)]
    panel.service.load(MonitorKind.GROUP, new)
    panel.settle()
    panel.button(LEFT, True)
    panel.button(LEFT, False)
    panel.settle()
    assert not panel.jumps
    assert len(panel.marked) == 1 and panel.marked[0] in new


def test_a_right_drag_out_of_the_table_opens_no_menu(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    panel.point_at(panel.records[-3])
    panel.button(RIGHT, True)
    imgui.get_io().add_mouse_pos_event(300, 5)
    panel.settle()
    panel.button(RIGHT, False)
    panel.settle()
    assert not panel.menu


@pytest.mark.parametrize("from_marked", [False, True])
def test_a_drag_is_no_click(
    new_panel: Callable[..., Clicked], from_marked: bool
) -> None:
    """It marks several; imgui leaves the marks when it begins on a marked one."""
    panel = new_panel()
    first, second = panel.records[-2], panel.records[-3]
    if from_marked:
        panel.click(first)
        panel.settle()
        panel.click(second, CTRL)
        panel.settle()
    panel.point_at(first)
    panel.button(LEFT, True)
    x, start = panel.rows[first.number]
    end = panel.rows[panel.records[-6].number][1]
    for step in range(1, 6):
        imgui.get_io().add_mouse_pos_event(x, start + (end - start) * step / 5)
        panel.frame()
    panel.button(LEFT, False)
    panel.settle()
    if from_marked:
        assert panel.marked == [second, first]
    else:
        assert len(panel.marked) > 2


# --- the end of the list ------------------------------------------------------


@pytest.mark.parametrize("button", [LEFT, RIGHT])
@pytest.mark.parametrize("arriving", [0, 1])
def test_the_list_goes_on_following_after_a_click(
    new_panel: Callable[..., Clicked], button: int, arriving: int
) -> None:
    """``arriving``: a telegram comes in the frame in which the bar gets higher."""
    panel = new_panel()
    assert panel.at_end
    clicked = panel.records[-3]
    panel.point_at(clicked)
    panel.button(button, True)
    panel.arrive(arriving)
    panel.button(button, False)
    panel.settle()
    assert panel.at_end
    assert panel.last.number in panel.rows
    assert panel.follows
    # And with a lower bar.
    panel.click(panel.records[-2])
    assert panel.follows


@pytest.mark.parametrize("kind", list(MonitorKind))
def test_a_list_that_was_scrolled_up_stays(
    new_panel: Callable[..., Clicked], kind: MonitorKind
) -> None:
    panel = new_panel(kind)
    imgui.get_io().add_mouse_pos_event(300, 350)
    panel.frame()
    imgui.get_io().add_mouse_wheel_event(0, 3)
    panel.settle()
    assert not panel.at_end
    top = panel.view._place  # pyright: ignore[reportPrivateUsage]
    panel.click(panel.records[panel.in_view[4]])
    for lines in (2, 0):
        panel.lines = lines
        assert not panel.follows
        assert panel.view._place == top  # pyright: ignore[reportPrivateUsage]


def test_scrolling_up_as_the_bar_gets_higher_stops_following(
    new_panel: Callable[..., Clicked],
) -> None:
    panel = new_panel()
    imgui.get_io().add_mouse_pos_event(300, 350)
    panel.frame()
    imgui.get_io().add_mouse_wheel_event(0, 3)
    panel.lines = 1
    panel.settle()
    assert not panel.follows
