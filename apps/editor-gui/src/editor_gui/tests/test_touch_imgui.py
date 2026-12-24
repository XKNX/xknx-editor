"""Each gesture of a finger (see :mod:`editor_gui.web.touch`) on a real imgui window: what it
scrolls, clicks, opens, moves and drops."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.web.touch import ImGuiTouchUi, TouchGestures, TouchLook
from editor_gui.widgets.tabs import begin_tab_bar, forget_shown_tab_bars

Point = tuple[float, float]
_TABS = ("First", "Second", "Third", "Fourth", "Fifth", "Sixth")


class Screen:
    """A window with a list, a tab bar, a slider, a text and a splitter, used with a finger."""

    def __init__(self) -> None:
        self.gestures = TouchGestures(ImGuiTouchUi(imgui.get_io()))
        self.time = 0.0
        self.spots: dict[str, Point] = {}
        self.clicked: list[str] = []
        self.double_clicked: list[str] = []
        self.menu = ""
        self.dropped: list[str] = []
        self.slider = 0.0
        self.text = "some text"
        self.upper = 10.0
        # The scroll position of the list and of the panel around it.
        self.list = self.panel = 0.0
        self.scroll_bar: Point = (0.0, 0.0)
        self.panel_pos: Point = (0.0, 0.0)

    def _item(self, name: str) -> None:
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        self.spots[name] = ((low.x + high.x) / 2, (low.y + high.y) / 2)

    def _draw_list(self) -> None:
        imgui.begin_child("list", imgui.ImVec2(300, 150))
        for i in range(40):
            if imgui.selectable(f"row {i}", False)[0]:
                self.clicked.append(f"row {i}")
            if imgui.is_item_hovered() and imgui.is_mouse_double_clicked(0):
                self.double_clicked.append(f"row {i}")
            self._item(f"row {i}")
            if imgui.begin_drag_drop_source():
                imgui.set_drag_drop_payload_py_id("row", i)
                imgui.text("dragged")
                imgui.end_drag_drop_source()
            if imgui.begin_popup_context_item():
                self.menu = f"row {i}"
                imgui.end_popup()
        window = imgui.internal.get_current_window()
        self.list = window.scroll.y
        right = window.pos.x + window.size.x
        self.scroll_bar = (right - 5, window.pos.y + 5)
        imgui.end_child()

    def _draw(self) -> None:
        imgui.set_next_window_pos(imgui.ImVec2(0, 0), imgui.Cond_.once)
        imgui.set_next_window_size(imgui.ImVec2(360, 400))
        imgui.begin("Panel")
        pos = imgui.get_window_pos()
        self.panel_pos = (pos.x, pos.y)
        self._draw_list()
        imgui.button("target")
        self._item("target")
        if imgui.begin_drag_drop_target():
            payload = imgui.accept_drag_drop_payload_py_id("row")
            if payload is not None:  # pyright: ignore[reportUnnecessaryComparison]
                self.dropped.append(f"row {payload.data_id}")
            imgui.end_drag_drop_target()
        _, self.slider = imgui.slider_float("slider", self.slider, 0.0, 100.0)
        self._item("slider")
        _, self.text = imgui.input_text("text", self.text)
        self._item("text")
        # A splitter between an upper and a lower part.
        imgui.dummy(imgui.ImVec2(100, self.upper))
        imgui.invisible_button("splitter", imgui.ImVec2(200, 8))
        self._item("splitter")
        if imgui.is_item_hovered() or imgui.is_item_active():
            imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ns)
        if imgui.is_item_active():
            self.upper += imgui.get_io().mouse_delta.y
        imgui.begin_child("tabs", imgui.ImVec2(160, 60))
        if begin_tab_bar("##tabs"):
            for name in _TABS:
                if imgui.begin_tab_item(name)[0]:
                    self._item("tab")
                    imgui.end_tab_item()
            imgui.end_tab_bar()
        imgui.end_child()
        imgui.dummy(imgui.ImVec2(10, 300))  # the panel scrolls too
        self.panel = imgui.get_scroll_y()
        imgui.end()

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.time += 1 / 60
            imgui.get_io().delta_time = 1 / 60
            self.gestures.step(self.time)
            imgui.new_frame()
            self._draw()
            imgui.end_frame()
            imgui.render()

    # The finger

    def send(self, phase: str, at: Point = (0.0, 0.0)) -> None:
        self.gestures.handle(
            {"t": "touch", "p": phase, "x": at[0], "y": at[1]}, self.time
        )
        self.frames(2)

    def tap(self, at: Point) -> None:
        self.send("down", at)
        self.send("up", at)
        self.frames(6)

    def move(self, start: Point, dx: float, dy: float, *, hold: bool = False) -> Point:
        """Put the finger down and move it; it stays down."""
        self.send("down", start)
        if hold:
            self.send("hold", start)
        end = start
        for step in range(1, 11):
            end = (start[0] + dx * step / 10, start[1] + dy * step / 10)
            self.send("move", end)
        return end

    def swipe(self, start: Point, dx: float, dy: float) -> None:
        end = self.move(start, dx, dy)
        self.frames(20)  # at rest: no momentum
        self.send("up", end)
        self.frames(4)


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch) -> Iterator[Screen]:
    monkeypatch.setattr(web, "touch_used", lambda: True)
    forget_shown_tab_bars()
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(375, 667)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = Screen()
    made.frames(3)
    yield made
    pressed = any(io.mouse_down)
    imgui.destroy_context(context)
    assert not pressed, "a button is still pressed"


def test_a_tap_clicks_what_is_under_it(screen: Screen) -> None:
    screen.tap(screen.spots["row 2"])
    assert screen.clicked == ["row 2"]
    assert (screen.menu, screen.list) == ("", 0.0)


def test_two_taps_are_a_double_click(screen: Screen) -> None:
    at = screen.spots["row 2"]
    for near in (at, (at[0] + 3, at[1] - 2)):
        screen.send("down", near)
        screen.send("up", near)
    screen.frames(4)
    assert screen.double_clicked == ["row 2"]


def test_a_swipe_scrolls_by_what_the_finger_moved(screen: Screen) -> None:
    screen.swipe(screen.spots["row 5"], 3, -60)
    assert screen.list == 60.0
    screen.swipe(screen.spots["row 5"], 0, 25)
    assert screen.list == 35.0
    assert screen.clicked == [] and screen.panel == 0.0


@pytest.mark.parametrize("step", [-0.3, 0.3])
def test_a_slow_finger_takes_the_list_along(screen: Screen, step: float) -> None:
    """Less than a pixel from frame to frame."""
    at = (150.0, 100.0)
    screen.swipe(at, 0, -60)
    end = screen.move(at, 0, 10 if step > 0 else -10)
    before = screen.list
    for i in range(1, 101):
        screen.send("move", (end[0], end[1] + step * i))
    assert screen.list == pytest.approx(before - step * 100, abs=1)
    screen.send("cancel")


def test_a_fast_swipe_moves_on_until_a_finger_stops_it(screen: Screen) -> None:
    end = screen.move(screen.spots["row 6"], 0, -80)
    screen.send("up", end)
    after = screen.list
    assert after > 80.0
    screen.frames(5)
    moving = screen.list
    assert moving > after
    screen.send("down", (150.0, 100.0))
    stopped = screen.list
    screen.frames(20)
    assert screen.list == stopped
    screen.send("cancel")


def test_at_the_end_of_a_list_a_swipe_moves_the_panel_around_it(screen: Screen) -> None:
    """The rest of a panel that is taller than a phone's screen is reached so: the list may fill
    all of the panel that can be seen."""
    at = (150.0, 120.0)
    for _ in range(12):
        screen.swipe(at, 0, -90)
        if screen.panel:
            break
    end = screen.list
    assert end > 0.0 and screen.panel == 90.0
    # Back: the list first, then the panel.
    screen.swipe((150.0, 60.0), 0, 60)
    assert (screen.list, screen.panel) == (end - 60.0, 90.0)


def test_a_list_at_its_end_drags_nothing_when_the_panel_ends_too(
    screen: Screen,
) -> None:
    end = screen.move(screen.spots["row 1"], 0, 60)
    assert not imgui.get_io().mouse_down[0]
    assert not imgui.internal.is_drag_drop_active()
    screen.send("up", end)
    assert (screen.list, screen.panel) == (0.0, 0.0)
    assert screen.clicked == []


def test_the_scroll_bar_follows_the_finger(screen: Screen) -> None:
    screen.swipe(screen.scroll_bar, 0, 60)
    # Further than the finger, and downwards.
    assert screen.list > 100.0


def test_a_slider_is_dragged_sideways_and_swiped_over(screen: Screen) -> None:
    screen.swipe(screen.spots["slider"], 0, -50)
    assert (screen.slider, screen.panel) == (0.0, 50.0)
    screen.swipe(screen.spots["slider"], 40, 0)
    assert 50.0 < screen.slider < 100.0


def test_a_splitter_is_dragged_where_a_swipe_scrolls(screen: Screen) -> None:
    screen.swipe(screen.spots["splitter"], 0, 50)
    # Its button goes down where the finger is after its first step.
    assert screen.upper == pytest.approx(60.0, abs=6)
    assert screen.panel == 0.0
    screen.swipe(screen.spots["splitter"], 0, -30)
    assert screen.upper == pytest.approx(30.0, abs=10)
    assert screen.panel == 0.0


def test_the_title_moves_the_window(screen: Screen) -> None:
    screen.swipe((200.0, 8.0), 5, 60)
    assert screen.panel_pos[1] == pytest.approx(60.0, abs=1)
    assert (screen.list, screen.panel) == (0.0, 0.0)


def test_a_swipe_on_the_tabs_moves_them_and_a_tap_chooses_one(screen: Screen) -> None:
    before = screen.spots["tab"]
    screen.swipe((before[0] + 60, before[1]), -40, 0)
    assert screen.spots["tab"][0] == before[0] - 40
    screen.tap((before[0] + 60, before[1]))
    assert screen.spots["tab"][0] > before[0]


def test_holding_opens_the_context_menu(screen: Screen) -> None:
    at = screen.spots["row 3"]
    screen.send("down", at)
    screen.send("hold", at)
    assert screen.menu == ""  # not before the finger lifts
    screen.send("up", at)
    screen.frames(3)
    assert screen.menu == "row 3"
    assert screen.clicked == []


def test_holding_and_moving_drags_a_row_onto_a_target(screen: Screen) -> None:
    start, target = screen.spots["row 1"], screen.spots["target"]
    end = screen.move(start, target[0] - start[0], target[1] - start[1], hold=True)
    assert screen.dropped == []
    screen.send("up", end)
    screen.frames(3)
    assert screen.dropped == ["row 1"]
    assert (screen.menu, screen.list) == ("", 0.0)


@pytest.mark.parametrize("lost", ["cancel", "down"])
def test_a_drag_that_is_canceled_drops_nothing(screen: Screen, lost: str) -> None:
    """A second finger (zoom), or an end that never came, over what would take the row."""
    start, target = screen.spots["row 1"], screen.spots["target"]
    screen.move(start, target[0] - start[0], target[1] - start[1], hold=True)
    screen.send(lost, target)
    screen.frames(3)
    screen.send("cancel")
    screen.frames(3)
    assert screen.dropped == [] and screen.clicked == []
    assert not imgui.internal.is_drag_drop_active()
    # The next finger works as usual.
    screen.tap(screen.spots["row 2"])
    assert screen.clicked == ["row 2"]


def test_a_finger_selects_text_only_where_text_is_typed(screen: Screen) -> None:
    at = screen.spots["text"]
    start = (at[0] - 100, at[1])
    screen.tap(start)
    assert imgui.get_io().want_text_input
    # Also downwards, where the panel would scroll.
    screen.swipe(start, 60, 80)
    assert screen.panel == 0.0
    assert imgui.internal.get_input_text_state(
        imgui.internal.get_active_id()
    ).has_selection()


def test_the_larger_scroll_bars_go_with_the_finger(screen: Screen) -> None:
    style = imgui.get_style()
    usual = (style.scrollbar_size, style.grab_min_size)
    look = TouchLook()
    look.apply(True)
    look.apply(True)
    large = (style.scrollbar_size, style.grab_min_size)
    assert large == (round(usual[0] * 1.6), round(usual[1] * 1.5))
    # Another theme meanwhile.
    style.scrollbar_size = 20.0
    look.apply(True)
    assert style.scrollbar_size == 32.0
    look.apply(False)
    assert (style.scrollbar_size, style.grab_min_size) == (20.0, usual[1])
