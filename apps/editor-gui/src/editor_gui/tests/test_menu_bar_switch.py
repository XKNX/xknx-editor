"""Switching between menus in the menu bar: clicking or tapping another menu while one is open
switches to it and leaves it open; the next click or tap closes it."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.app import menus
from editor_gui.app.menus import _ICON_MENU, _bar_menu  # pyright: ignore[reportPrivateUsage]
from editor_gui.classic import KnxGuiApp
from editor_gui.web.touch import ImGuiTouchUi, TouchGestures

Point = tuple[float, float]


def _item_center() -> Point:
    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
    return ((low.x + high.x) / 2, (low.y + high.y) / 2)


class MenuBarScreen:
    """A real imgui menu bar using the production ``_bar_menu``, driven by mouse or finger."""

    def __init__(self, width: float = 800.0, *, use_render_menus: bool = False) -> None:
        self.width = width
        self.use_render_menus = use_render_menus
        self.gestures = TouchGestures(ImGuiTouchUi(imgui.get_io()))
        self.time = 0.0
        self.spots: dict[str, Point] = {}
        self.opened: list[str] = []
        self.triggered: list[str] = []
        self._app: Any = SimpleNamespace(
            _menus=self._overflow_entries,
            _menu_widths={},
            _settings_window=SimpleNamespace(
                open=lambda: self.triggered.append("Settings")
            ),
        )

    def _draw_menu_contents(self, name: str) -> None:
        self.opened.append(name)
        item = f"{name} Item"
        if imgui.menu_item(item, "", False)[0]:
            self.triggered.append(item)
        self.spots[item] = _item_center()
        sub = f"{name} Sub"
        sub_open = imgui.begin_menu(sub)
        if not sub_open:
            self.spots[sub] = _item_center()
        if sub_open:
            self.opened.append(sub)
            sub_item = f"{name} Sub Item"
            if imgui.menu_item(sub_item, "", False)[0]:
                self.triggered.append(sub_item)
            self.spots[sub_item] = _item_center()
            imgui.end_menu()

    def _overflow_entries(self) -> list[tuple[str, Callable[[], None]]]:
        names = ("File", "Edit", "View", "Connection", "Tools", "Keyring", "Help")
        return [
            (name, lambda label=name: self._draw_menu_contents(label)) for name in names
        ]

    def _draw(self) -> None:
        self.opened = []
        if imgui.begin_main_menu_bar():
            if self.use_render_menus:
                KnxGuiApp._render_menus(self._app)  # pyright: ignore[reportPrivateUsage]
                self.spots["Settings"] = _item_center()
            else:
                for name in ("File", "Edit", "View"):
                    is_open = _bar_menu(name)
                    if not is_open:
                        self.spots[name] = _item_center()
                    if is_open:
                        self._draw_menu_contents(name)
                        imgui.end_menu()
            imgui.end_main_menu_bar()
        imgui.set_next_window_pos(imgui.ImVec2(0, 40))
        imgui.set_next_window_size(imgui.ImVec2(self.width, 400))
        imgui.begin("Panel", flags=imgui.WindowFlags_.no_title_bar)
        imgui.text("Workspace")
        imgui.end()

    def frames(self, count: int = 1) -> None:
        io = imgui.get_io()
        for _ in range(count):
            self.time += 1 / 60
            io.delta_time = 1 / 60
            self.gestures.step(self.time)
            imgui.new_frame()
            self._draw()
            imgui.end_frame()
            imgui.render()

    def mouse_move(self, at: Point, wait_frames: int = 1) -> None:
        imgui.get_io().add_mouse_pos_event(at[0], at[1])
        self.frames(wait_frames)

    def mouse_click(self, at: Point, hover_frames: int = 1) -> None:
        io = imgui.get_io()
        io.add_mouse_pos_event(at[0], at[1])
        if hover_frames:
            self.frames(hover_frames)
        io.add_mouse_button_event(0, True)
        self.frames(1)
        io.add_mouse_button_event(0, False)
        self.frames(2)

    def touch_tap(self, at: Point, hold_frames: int = 2) -> None:
        self.gestures.handle(
            {"t": "touch", "p": "down", "x": at[0], "y": at[1]}, self.time
        )
        self.frames(hold_frames)
        self.gestures.handle(
            {"t": "touch", "p": "up", "x": at[0], "y": at[1]}, self.time
        )
        self.frames(6)

    def press_escape(self) -> None:
        io = imgui.get_io()
        io.add_key_event(imgui.Key.escape, True)
        self.frames(1)
        io.add_key_event(imgui.Key.escape, False)
        self.frames(1)


def _make_screen(
    width: float = 800.0,
    *,
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> Iterator[MenuBarScreen]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(width, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    screen = MenuBarScreen(width=width, use_render_menus=monkeypatch is not None)
    if monkeypatch is not None:
        real_bar_menu = menus._bar_menu  # pyright: ignore[reportPrivateUsage]

        def spy_bar_menu(label: str) -> bool:
            is_open = real_bar_menu(label)
            if not is_open:
                screen.spots[label] = _item_center()
            elif label == f"{_ICON_MENU}##all_menus":
                screen.opened.append(label)
            return is_open

        monkeypatch.setattr(menus, "_bar_menu", spy_bar_menu)
    screen.frames(3)
    yield screen
    pressed = any(io.mouse_down)
    imgui.destroy_context(ctx)
    assert not pressed, "a button is still pressed"


@pytest.fixture
def screen() -> Iterator[MenuBarScreen]:
    yield from _make_screen()


@pytest.fixture
def narrow_screen(monkeypatch: pytest.MonkeyPatch) -> Iterator[MenuBarScreen]:
    yield from _make_screen(width=180.0, monkeypatch=monkeypatch)


@pytest.mark.parametrize("pair", [("File", "Edit"), ("Edit", "File")])
@pytest.mark.parametrize("gap", [0, 1, 2, 4, 8, 20])
def test_mouse_switch_keeps_clicked_menu_open_then_second_click_closes(
    screen: MenuBarScreen, pair: tuple[str, str], gap: int
) -> None:
    first, second = pair
    screen.mouse_click(screen.spots[first])
    assert screen.opened == [first]

    screen.mouse_click(screen.spots[second], hover_frames=gap)
    assert screen.opened == [second]

    screen.mouse_click(screen.spots[second], hover_frames=1)
    assert screen.opened == []


@pytest.mark.parametrize("pair", [("File", "Edit"), ("Edit", "File")])
@pytest.mark.parametrize("gap", [1, 2, 4, 8, 20])
def test_touch_switch_keeps_tapped_menu_open_then_second_tap_closes(
    screen: MenuBarScreen, pair: tuple[str, str], gap: int
) -> None:
    first, second = pair
    screen.touch_tap(screen.spots[first])
    assert screen.opened == [first]

    screen.touch_tap(screen.spots[second], hold_frames=gap)
    assert screen.opened == [second]

    screen.touch_tap(screen.spots[second], hold_frames=gap)
    assert screen.opened == []


@pytest.mark.parametrize("kind", ["mouse", "touch"])
def test_closed_bar_open_and_close_stays_unchanged(
    screen: MenuBarScreen, kind: str
) -> None:
    act = screen.mouse_click if kind == "mouse" else screen.touch_tap
    assert screen.opened == []
    act(screen.spots["File"])
    assert screen.opened == ["File"]
    act(screen.spots["File"])
    assert screen.opened == []


def test_hover_alone_switches_menus(screen: MenuBarScreen) -> None:
    screen.mouse_click(screen.spots["File"])
    assert screen.opened == ["File"]
    for name in ("Edit", "View", "File"):
        screen.mouse_move(screen.spots[name], wait_frames=2)
        assert screen.opened == [name]


@pytest.mark.parametrize("kind", ["mouse", "touch"])
def test_chain_a_b_a_keeps_each_first_click_open(
    screen: MenuBarScreen, kind: str
) -> None:
    def act(at: Point) -> None:
        if kind == "mouse":
            screen.mouse_click(at, hover_frames=4)
        else:
            screen.touch_tap(at, hold_frames=4)

    act(screen.spots["File"])
    assert screen.opened == ["File"]
    act(screen.spots["Edit"])
    assert screen.opened == ["Edit"]
    act(screen.spots["File"])
    assert screen.opened == ["File"]
    act(screen.spots["File"])
    assert screen.opened == []


def test_hover_a_b_a_then_first_click_on_a_keeps_a_open(
    screen: MenuBarScreen,
) -> None:
    screen.mouse_click(screen.spots["File"])
    assert screen.opened == ["File"]
    screen.mouse_move(screen.spots["Edit"], wait_frames=2)
    assert screen.opened == ["Edit"]
    screen.mouse_move(screen.spots["File"], wait_frames=2)
    assert screen.opened == ["File"]
    screen.mouse_click(screen.spots["File"], hover_frames=2)
    assert screen.opened == ["File"]
    screen.mouse_click(screen.spots["File"], hover_frames=1)
    assert screen.opened == []


@pytest.mark.parametrize("pair", [("File", "Edit"), ("Edit", "File"), ("Edit", "View")])
def test_click_back_at_once_after_one_frame_hover_closes_on_next_click(
    screen: MenuBarScreen, pair: tuple[str, str]
) -> None:
    first, second = pair
    screen.mouse_click(screen.spots[first])
    assert screen.opened == [first]
    screen.mouse_move(screen.spots[second], wait_frames=1)
    screen.mouse_click(screen.spots[first], hover_frames=0)
    assert screen.opened == [first]
    screen.mouse_click(screen.spots[first], hover_frames=1)
    assert screen.opened == []


@pytest.mark.parametrize("kind", ["mouse", "touch"])
@pytest.mark.parametrize("gap", [2, 8])
def test_overflow_icon_menu_switch_keeps_menu_open(
    narrow_screen: MenuBarScreen, kind: str, gap: int
) -> None:
    icon = f"{_ICON_MENU}##all_menus"
    assert "File" in narrow_screen.spots and icon in narrow_screen.spots

    def act(at: Point) -> None:
        if kind == "mouse":
            narrow_screen.mouse_click(at, hover_frames=gap)
        else:
            narrow_screen.touch_tap(at, hold_frames=gap)

    # File -> overflow icon menu -> close
    act(narrow_screen.spots["File"])
    assert narrow_screen.opened == ["File"]
    act(narrow_screen.spots[icon])
    assert narrow_screen.opened == [icon]
    act(narrow_screen.spots[icon])
    assert narrow_screen.opened == []

    # overflow icon menu -> File -> close
    act(narrow_screen.spots[icon])
    assert narrow_screen.opened == [icon]
    act(narrow_screen.spots["File"])
    assert narrow_screen.opened == ["File"]
    act(narrow_screen.spots["File"])
    assert narrow_screen.opened == []


def test_settings_button_still_works_while_menu_is_hover_opened(
    narrow_screen: MenuBarScreen,
) -> None:
    icon = f"{_ICON_MENU}##all_menus"
    narrow_screen.mouse_click(narrow_screen.spots["File"])
    narrow_screen.mouse_move(narrow_screen.spots[icon], wait_frames=3)
    assert narrow_screen.opened == [icon]
    narrow_screen.mouse_click(narrow_screen.spots["Settings"])
    assert narrow_screen.triggered == ["Settings"]


@pytest.mark.parametrize("kind", ["mouse", "touch"])
def test_clicking_entry_after_switch_triggers_it_and_closes(
    screen: MenuBarScreen, kind: str
) -> None:
    if kind == "mouse":
        screen.mouse_click(screen.spots["File"])
        screen.mouse_move(screen.spots["Edit"], wait_frames=3)
        assert screen.opened == ["Edit"]
        screen.mouse_click(screen.spots["Edit Item"])
    else:
        screen.touch_tap(screen.spots["File"])
        screen.touch_tap(screen.spots["Edit"], hold_frames=4)
        assert screen.opened == ["Edit"]
        screen.touch_tap(screen.spots["Edit Item"])
    assert screen.triggered == ["Edit Item"]
    assert screen.opened == []


def test_submenu_after_hover_switch_behaves_as_before(
    screen: MenuBarScreen,
) -> None:
    screen.mouse_click(screen.spots["File"])
    screen.mouse_move(screen.spots["Edit"], wait_frames=3)
    assert screen.opened == ["Edit"]
    screen.mouse_move(screen.spots["Edit Sub"], wait_frames=3)
    assert screen.opened == ["Edit", "Edit Sub"]
    screen.mouse_click(screen.spots["Edit Sub Item"])
    assert screen.triggered == ["Edit Sub Item"]
    assert screen.opened == []


def test_escape_and_click_outside_close_hover_opened_menu(
    screen: MenuBarScreen,
) -> None:
    # Escape closes a hover-opened menu; reopening by click works normally afterwards.
    screen.mouse_click(screen.spots["File"])
    screen.mouse_move(screen.spots["Edit"], wait_frames=3)
    assert screen.opened == ["Edit"]
    screen.press_escape()
    assert screen.opened == []
    screen.mouse_click(screen.spots["Edit"])
    assert screen.opened == ["Edit"]
    screen.mouse_click(screen.spots["Edit"])
    assert screen.opened == []

    # Click outside closes a hover-opened menu; reopening by click works normally afterwards.
    screen.mouse_click(screen.spots["File"])
    screen.mouse_move(screen.spots["Edit"], wait_frames=3)
    assert screen.opened == ["Edit"]
    screen.mouse_click((400.0, 200.0))
    assert screen.opened == []
    screen.mouse_click(screen.spots["Edit"])
    assert screen.opened == ["Edit"]
    screen.mouse_click(screen.spots["Edit"])
    assert screen.opened == []
