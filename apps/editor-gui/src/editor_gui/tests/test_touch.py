"""Finger gestures of the browser UI and its layouts by screen size."""

from __future__ import annotations

import random
from typing import Any

import pytest
from imgui_bundle import hello_imgui

from editor_gui import classic as main
from editor_gui.classic import (
    _apply_new_layout_once,  # pyright: ignore[reportPrivateUsage]
    _restore_wide_layout,  # pyright: ignore[reportPrivateUsage]
    compact_docking_splits,
    compact_section,
    form_factor,
)
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.web.touch import SLOP, TouchGestures


class FakeUi:
    """Records what the gestures do; ``target`` is what a swipe scrolls."""

    def __init__(self, target: str | None = "list") -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.target = target
        self.frames = 0
        self.scrolled = [0.0, 0.0]
        self.room = True
        # The window under the pointer.
        self.window = 1

    def frame(self) -> int:
        return self.frames

    def move(self, x: float, y: float) -> None:
        self.calls.append(("move", x, y))

    def button(self, button: int, down: bool) -> None:
        self.calls.append(("button", button, down))

    def leave(self) -> None:
        self.calls.append(("leave",))

    def scroll_target(self, vertical: bool, moved: float = 0.0) -> str | None:
        self.calls.append(("target", vertical))
        return self.target

    def cancel_press(self) -> None:
        self.calls.append(("cancel",))

    def scroll(self, target: str, dx: float, dy: float) -> bool:
        self.scrolled[0] += dx
        self.scrolled[1] += dy
        return self.room

    def pointer_window(self) -> int:
        return self.window

    def buttons(self) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == "button"]


def finger(
    gestures: TouchGestures,
    ui: FakeUi,
    phase: str,
    x: float = 0,
    y: float = 0,
    ms: float = 0,
) -> None:
    event = {"t": "touch", "p": phase, "x": x, "y": y}
    if gestures.needs_frame(event):
        ui.frames += 1  # the frame after the touch
    gestures.handle(event, ms / 1000.0)


def _frames(g: TouchGestures, ui: FakeUi, count: int) -> None:
    for _ in range(count):
        ui.frames += 1
        g.step(0.0)


def test_tap_clicks_at_the_release() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 10, 20)
    assert ui.calls == [("move", 10, 20)]
    finger(g, ui, "move", 12, 21)
    finger(g, ui, "up", 12, 21)
    # The release waits until the frame after the press shows what it opened.
    assert ui.buttons() == [("button", 0, True)]
    assert g.active
    _frames(g, ui, 2)
    assert ui.buttons() == [("button", 0, True), ("button", 0, False)]
    assert ui.calls[-2:] == [("button", 0, False), ("leave",)]
    assert not g.active


def test_tap_does_not_click_what_its_press_opened_under_the_finger() -> None:
    """A submenu at the screen's edge opens over the finger: the release does not click the
    item of it under the finger (it would open the Customize Theme window)."""
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 10, 20)
    finger(g, ui, "up", 10, 20)
    ui.window = 2  # the submenu the press opened
    _frames(g, ui, 2)
    assert ui.calls[-3:] == [("leave",), ("button", 0, False), ("leave",)]


def test_tap_does_not_click_what_opened_under_the_resting_finger() -> None:
    """A submenu opens as soon as the finger is on it: on a phone right over it, where the tap
    clicked "Show All" in View > Panels."""
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 10, 20)
    _frames(g, ui, 2)
    ui.window = 2
    _frames(g, ui, 2)
    finger(g, ui, "up", 10, 20)
    _frames(g, ui, 3)
    assert ui.buttons() == []
    assert ui.calls[-1] == ("leave",)
    assert not g.active
    # The next tap clicks in it.
    finger(g, ui, "down", 10, 20)
    _frames(g, ui, 2)
    finger(g, ui, "up", 10, 20)
    _frames(g, ui, 2)
    assert ui.buttons() == [("button", 0, True), ("button", 0, False)]


def test_a_quick_tap_waits_for_the_frame_after_the_touch() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 10, 20)
    assert g.needs_frame({"t": "touch", "p": "up", "x": 10, "y": 20})
    ui.frames += 1
    assert not g.needs_frame({"t": "touch", "p": "up", "x": 10, "y": 20})


def test_next_finger_releases_a_waiting_tap() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 10, 20)
    finger(g, ui, "up", 10, 20)
    finger(g, ui, "down", 30, 40)
    assert ui.buttons() == [("button", 0, True), ("button", 0, False)]
    assert ui.calls[-1] == ("move", 30, 40)


def test_swipe_scrolls_and_never_presses() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 100, 300)
    finger(g, ui, "move", 100, 250, ms=16)
    finger(g, ui, "move", 100, 200, ms=32)
    g.step(0.0)
    assert ui.buttons() == []
    assert ("target", True) in ui.calls
    # The content follows the finger from where it touched.
    assert ui.scrolled == [0.0, -100.0]


def test_swipe_keeps_to_its_direction() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 100, 300)
    finger(g, ui, "move", 110, 250, ms=16)
    finger(g, ui, "move", 125, 200, ms=32)
    g.step(0.0)
    assert ui.scrolled == [0.0, -100.0]


def test_swipe_waits_for_the_frame_after_the_touch() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 0, 0)
    move = {"t": "touch", "p": "move", "x": 0, "y": SLOP + 5}
    assert g.needs_frame(move)
    ui.frames += 1
    assert not g.needs_frame(move)
    # Small moves are no swipe yet and need no frame.
    assert not g.needs_frame({"t": "touch", "p": "move", "x": 0, "y": SLOP - 1})


def test_fast_swipe_moves_on_and_slows_down() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 0, 500)
    for i in range(1, 6):
        finger(g, ui, "move", 0, 500 - 40 * i, ms=16 * i)
    finger(g, ui, "up", 0, 300, ms=90)
    g.step(0.0)
    assert g.active
    before = ui.scrolled[1]
    g.step(1.0)  # first step of the momentum
    g.step(1.016)
    first = ui.scrolled[1] - before
    assert first < 0
    for i in range(2, 200):
        g.step(1.0 + 0.016 * i)
    assert not g.active
    later = ui.scrolled[1]
    g.step(10.0)
    assert ui.scrolled[1] == later


def test_slow_release_has_no_momentum() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 0, 500)
    finger(g, ui, "move", 0, 400, ms=16)
    # The finger rests before it lifts.
    finger(g, ui, "up", 0, 400, ms=500)
    g.step(0.0)
    assert not g.active


def test_no_scroll_target_drags_like_the_mouse() -> None:
    ui = FakeUi(target=None)
    g = TouchGestures(ui)
    finger(g, ui, "down", 50, 50)
    finger(g, ui, "move", 80, 50)
    finger(g, ui, "move", 90, 50)
    finger(g, ui, "up", 90, 50)
    assert ui.calls == [
        ("move", 50, 50),
        ("target", False),
        ("button", 0, True),
        ("move", 80, 50),
        ("move", 90, 50),
        ("move", 90, 50),
        ("button", 0, False),
        ("leave",),
    ]


def test_hold_and_release_is_a_right_click() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 5, 5)
    finger(g, ui, "hold")
    finger(g, ui, "up", 5, 5)
    assert ui.buttons() == [("button", 1, True), ("button", 1, False)]


def test_hold_and_move_drags_even_where_a_swipe_scrolls() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 5, 5)
    finger(g, ui, "hold")
    finger(g, ui, "move", 5, 60)
    finger(g, ui, "up", 5, 60)
    assert ui.buttons() == [("button", 0, True), ("button", 0, False)]
    assert ("target", True) not in ui.calls
    assert ui.scrolled == [0.0, 0.0]


def test_second_finger_cancels_a_drag() -> None:
    ui = FakeUi(target=None)
    g = TouchGestures(ui)
    finger(g, ui, "down", 0, 0)
    finger(g, ui, "move", 30, 0)
    finger(g, ui, "cancel")
    assert ui.calls[-3:] == [("cancel",), ("button", 0, False), ("leave",)]
    assert not g.active


def test_a_finger_whose_end_was_lost_leaves_nothing_pressed() -> None:
    """The next finger comes while the last one still drags: its button goes up, without a
    click, before the new finger does anything."""
    ui = FakeUi(target=None)
    g = TouchGestures(ui)
    finger(g, ui, "down", 0, 0)
    finger(g, ui, "move", 30, 0)
    ui.target = "list"
    finger(g, ui, "down", 200, 200)
    assert ui.calls[-4:] == [
        ("cancel",),
        ("button", 0, False),
        ("leave",),
        ("move", 200, 200),
    ]
    # It swipes: it would never have released the button of the one before.
    finger(g, ui, "move", 200, 100)
    finger(g, ui, "up", 200, 100)
    assert ui.buttons() == [("button", 0, True), ("button", 0, False)]


def test_events_without_a_finger_do_nothing() -> None:
    for phase in ("move", "hold", "up", "cancel", "", None):
        ui = FakeUi(target=None)
        g = TouchGestures(ui)
        g.handle({"t": "touch", "p": phase, "x": 90, "y": 90}, 0.0)
        g.step(0.0)
        assert ui.calls == []
        assert not g.active


def test_a_hold_that_comes_late_changes_nothing() -> None:
    """The page's timer ran out just as the finger began to move."""
    for target, buttons in (("list", []), (None, [("button", 0, True)])):
        ui = FakeUi(target=target)
        g = TouchGestures(ui)
        finger(g, ui, "down", 0, 0)
        finger(g, ui, "move", 0, 40, ms=16)
        finger(g, ui, "hold", 0, 40)
        finger(g, ui, "move", 0, 80, ms=32)
        assert ui.buttons() == buttons


@pytest.mark.parametrize("seed", range(40))
def test_no_order_of_events_leaves_a_button_pressed(seed: int) -> None:
    """Events in any order, also lost ones: a button never goes down twice, and none is down
    once the last finger lifted or was canceled."""
    choose = random.Random(seed)
    ui = FakeUi()
    g = TouchGestures(ui)
    for step in range(200):
        ui.target = choose.choice(["list", None])
        ui.window = choose.choice([1, 2])
        phase = choose.choice(["down", "move", "move", "hold", "up", "cancel"])
        x, y = choose.randrange(100), choose.randrange(100)
        finger(g, ui, phase, x, y, ms=16 * step)
        if choose.random() < 0.5:
            _frames(g, ui, 1)
        down = 0
        for _, _button, pressed in ui.buttons():
            down += 1 if pressed else -1
            assert down in (0, 1)
        if phase in ("up", "cancel"):
            _frames(g, ui, 3)
            assert sum(1 if c[2] else -1 for c in ui.buttons()) == 0


def test_cancel_before_anything_presses_nothing() -> None:
    ui = FakeUi()
    g = TouchGestures(ui)
    finger(g, ui, "down", 0, 0)
    finger(g, ui, "cancel")
    assert ui.buttons() == []


def test_form_factor() -> None:
    assert form_factor(1920, 1080) == "wide"
    assert form_factor(1280, 800) == "wide"  # a landscape tablet
    assert form_factor(800, 1280) == "rows3"  # the same tablet upright
    assert form_factor(412, 915) == "rows"  # a phone upright
    assert form_factor(915, 412) == "columns"  # a phone on its side


def test_form_factor_does_not_flip_at_the_limit() -> None:
    assert form_factor(990, 700, "wide") == "wide"
    assert form_factor(1010, 700, "columns") == "columns"
    assert form_factor(1050, 700, "columns") == "wide"
    assert form_factor(950, 700, "wide") == "columns"


def test_compact_sections() -> None:
    assert compact_section("LeftSpace", "rows") == "LeftSpace"
    assert compact_section("DeviceSpace", "rows") == "MainDockSpace"
    assert compact_section("BottomSpace", "rows") == "MainDockSpace"
    assert compact_section("BottomSpace", "rows3") == "BottomSpace"
    assert compact_section("RightSpace", "columns") == "MainDockSpace"
    for form in ("rows", "rows3", "columns"):
        made = {split.new_dock for split in compact_docking_splits(form)}
        wanted = {
            compact_section(s, form)
            for s in ("LeftSpace", "DeviceSpace", "RightSpace", "BottomSpace")
        } - {"MainDockSpace"}
        assert made == wanted


def test_usual_layout_restored_before_imgui_runs() -> None:
    """At the start (no imgui yet) after ending with a smaller layout: no crash, the windows go
    back to their usual sections."""
    params = hello_imgui.DockingParams()
    window = hello_imgui.DockableWindow()
    window.label = "Device###device"
    window.dock_space_name = "MainDockSpace"
    params.dockable_windows = [window]
    _restore_wide_layout(
        params,
        {"docks": {"device": "DeviceSpace"}, "ratios": {}, "expanded": False},
    )
    assert params.dockable_windows[0].dock_space_name == "DeviceSpace"
    assert {s.new_dock for s in params.docking_splits} >= {"DeviceSpace", "BottomSpace"}


def test_new_layout_forgets_the_remembered_usual_layout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new default layout also drops the usual layout a smaller one remembered: its panel names
    are those of the older version (the Topology tree would take the Bus Diagram's place)."""
    stored: dict[str, Any] = {
        "layout_version": main._LAYOUT_VERSION - 1,  # pyright: ignore[reportPrivateUsage]
        "wide_layout": {"docks": {"topology": "MainDockSpace"}},
        "locale": "de",
    }
    saved: list[dict[str, Any]] = []
    patch_app_global(monkeypatch, "load_settings", lambda _name: dict(stored))
    patch_app_global(
        monkeypatch, "save_settings", lambda _name, data: saved.append(data)
    )
    params = hello_imgui.DockingParams()
    _apply_new_layout_once(params)
    # The version is saved at the end of the app, with the new layout.
    assert saved == [
        {"layout_version": main._LAYOUT_VERSION - 1, "locale": "de"}  # pyright: ignore[reportPrivateUsage]
    ]
    assert (
        params.layout_condition == hello_imgui.DockingLayoutCondition.application_start
    )
