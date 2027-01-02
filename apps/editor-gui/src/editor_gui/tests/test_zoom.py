"""Zoom of the app: Ctrl/Cmd with +, - and 0 and the View menu change the font scale, or in the
browser UI the zoom of the controlling browser."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import theme, web, window_title, zoom
from editor_gui.app import menus
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from xknxeditor.app.settings import load_settings, save_settings

_CTRL, _SHIFT, _ALT = imgui.Key.mod_ctrl, imgui.Key.mod_shift, imgui.Key.mod_alt


@pytest.fixture(autouse=True)
def app_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    monkeypatch.setattr(web, "active_hub", None)


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Keyboard:
    """GLFW with a keyboard layout: the character on the key at each (US) position, and which
    positions are held."""

    def __init__(self, **names: str) -> None:
        self._names = {ord(position): name for position, name in names.items()}
        self.held: set[str] = set()

    def name(self, position: int) -> str:
        return self._names.get(position, chr(position).lower())

    def is_held(self, position: int) -> bool:
        return chr(position) in self.held


def _use(monkeypatch: pytest.MonkeyPatch, keyboard: _Keyboard) -> _Keyboard:
    monkeypatch.setattr(window_title, "key_name", keyboard.name)
    monkeypatch.setattr(window_title, "key_held", keyboard.is_held)
    return keyboard


@pytest.fixture(autouse=True)
def us_keyboard(monkeypatch: pytest.MonkeyPatch) -> _Keyboard:
    return _use(monkeypatch, _Keyboard())


def _app() -> Any:
    return SimpleNamespace(
        _project_service=SimpleNamespace(is_open=False, is_untitled=False),
        _open_palette=lambda: None,
        _progress_in_front=lambda: False,
    )


def _press(*keys: imgui.Key, frames: int = 1, text_field: bool = False) -> int:
    """The font scale in percent after ``keys`` were down for ``frames`` frames."""
    io = imgui.get_io()
    for down in (True, False):
        for key in keys:
            io.add_key_event(key, down)
        for _ in range(frames):
            io.delta_time = 0.5
            imgui.new_frame()
            io.want_text_input = text_field
            KnxGuiApp._handle_shortcuts(_app())
            imgui.end_frame()
    return round(imgui.get_style().font_scale_main * 100)


@pytest.mark.parametrize(
    ("keys", "percent"),
    [
        ((_CTRL, imgui.Key.equal), 110),
        ((_CTRL, _SHIFT, imgui.Key.equal), 110),
        ((_CTRL, imgui.Key.keypad_add), 110),
        ((_CTRL, imgui.Key.minus), 90),
        ((_CTRL, imgui.Key.keypad_subtract), 90),
        # Without Ctrl they are typed.
        ((imgui.Key.equal,), 100),
        ((imgui.Key.minus,), 100),
        # AltGr reports Ctrl+Alt on Windows: it types a character.
        ((_CTRL, _ALT, imgui.Key.equal), 100),
        ((_CTRL, _ALT, imgui.Key.minus), 100),
        ((_CTRL, _SHIFT, imgui.Key.minus), 100),
    ],
)
def test_the_keys_change_the_font_scale(
    keys: tuple[imgui.Key, ...], percent: int
) -> None:
    assert _press(*keys) == percent


@pytest.mark.parametrize("zero", [imgui.Key._0, imgui.Key.keypad0])
def test_ctrl_0_goes_back_to_100_percent(zero: imgui.Key) -> None:
    theme.set_font_scale(1.5)
    assert _press(_CTRL, _ALT, zero) == 150
    assert _press(_CTRL, _SHIFT, imgui.Key._0) == 150
    assert _press(zero) == 150
    assert _press(_CTRL, zero) == 100


def test_the_zoom_is_the_same_after_a_restart() -> None:
    save_settings("app", {"locale": "de"})
    _press(_CTRL, imgui.Key.equal)
    assert load_settings("app") == {"locale": "de", "font_scale": 1.1}


def test_zooming_works_in_a_text_field_and_once_per_press() -> None:
    assert _press(_CTRL, imgui.Key.equal, frames=5, text_field=True) == 110


def test_a_german_keyboard(monkeypatch: pytest.MonkeyPatch) -> None:
    """ImGui names the + key and the ß key by their US positions, ] and -, and the - key by its
    character."""
    assert _press(_CTRL, imgui.Key.right_bracket) == 100
    keyboard = _Keyboard(**{"]": "+", "/": "-", "-": "ß", "=": "^"})
    _use(monkeypatch, keyboard)
    assert _press(_CTRL, imgui.Key.right_bracket) == 110
    keyboard.held = {"-"}
    assert _press(_CTRL, imgui.Key.minus) == 110
    keyboard.held = {"/"}
    assert _press(_CTRL, imgui.Key.minus) == 100


def test_a_swedish_keyboard(monkeypatch: pytest.MonkeyPatch) -> None:
    """ImGui calls both the + key (at the US position of -) and the - key (at /) minus."""
    keyboard = _use(monkeypatch, _Keyboard(**{"-": "+", "/": "-"}))
    keyboard.held = {"-"}
    assert _press(_CTRL, imgui.Key.minus) == 110
    keyboard.held = {"/"}
    assert _press(_CTRL, imgui.Key.minus) == 100
    # Released before the frame: not to be told apart, so nothing rather than the wrong way.
    keyboard.held = set()
    assert _press(_CTRL, imgui.Key.minus) == 100


def test_a_czech_and_a_swiss_keyboard(monkeypatch: pytest.MonkeyPatch) -> None:
    """The 1 key has the +: on the Czech one as it is, on the Swiss one with Shift."""
    assert _press(_CTRL, _SHIFT, imgui.Key._1) == 100
    _use(monkeypatch, _Keyboard(**{"1": "+"}))
    assert _press(_CTRL, imgui.Key._1) == 110
    _use(monkeypatch, _Keyboard(**{"/": "-", "-": "'", "=": "^", "]": "¨"}))
    assert _press(_CTRL, imgui.Key._1) == 110
    assert _press(_CTRL, _SHIFT, imgui.Key._1) == 125


def test_the_steps_end_at_the_limits_of_the_font_scale() -> None:
    seen = [zoom.current()]
    for direction in (1, -1):
        while zoom.can_step(direction):
            zoom.step(direction)
            seen.append(zoom.current())
        before = zoom.current()
        zoom.step(direction)
        assert zoom.current() == before
    assert (min(seen), max(seen)) == pytest.approx(
        (theme.saved_font_scale(), theme.FontScaleSlider.MAX / 100)
    )
    assert min(seen) == theme.FontScaleSlider.MIN / 100


def test_a_font_scale_between_two_steps_goes_to_the_next_one() -> None:
    for direction, percent in ((1, 150), (-1, 125)):
        theme.set_font_scale(1.3)
        zoom.step(direction)
        assert round(zoom.current() * 100) == percent


def test_100_percent_has_nothing_to_reset() -> None:
    assert not zoom.can_step(0)
    zoom.step(1)
    assert zoom.can_step(0)


def test_in_the_browser_ui_the_browser_zooms(monkeypatch: pytest.MonkeyPatch) -> None:
    """The page handles the keys itself; the menu asks it to zoom."""
    asked: list[float] = []
    hub = SimpleNamespace(zoom=1.25, set_zoom=asked.append, stage_keyboard=False)
    monkeypatch.setattr(web, "active_hub", hub)
    assert zoom.current() == 1.25
    for direction in (1, -1, 0):
        zoom.step(direction)
    assert asked == [1.5, 1.1, 1.0]
    assert _press(_CTRL, imgui.Key.equal) == 100
    assert asked == [1.5, 1.1, 1.0]
    assert "font_scale" not in load_settings("app")


def test_the_command_palette_offers_what_the_menu_can_do(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    params = SimpleNamespace(
        imgui_window_params=SimpleNamespace(tweaked_theme=SimpleNamespace(theme=None))
    )
    monkeypatch.setattr(hello_imgui, "get_runner_params", lambda: params)

    def offered() -> dict[str, Any]:
        items = KnxGuiApp._palette_commands(MagicMock())
        return {item.label: item for item in items if "Zoom" in item.label}

    assert list(offered()) == [S.MENU_ZOOM_IN, S.MENU_ZOOM_OUT]
    offered()[S.MENU_ZOOM_OUT].action()
    assert zoom.current() == pytest.approx(0.9)
    offered()[S.MENU_ZOOM_RESET].action()
    offered()[S.MENU_ZOOM_IN].action()
    assert zoom.current() == pytest.approx(1.1)


@pytest.mark.parametrize("browser", [False, True])
def test_the_view_menu_zooms(monkeypatch: pytest.MonkeyPatch, browser: bool) -> None:
    if browser:
        hub = SimpleNamespace(zoom=1.0, client_mac=False)
        hub.set_zoom = lambda zoom: setattr(hub, "zoom", zoom)
        monkeypatch.setattr(web, "active_hub", hub)
    monkeypatch.setattr(hello_imgui, "get_runner_params", MagicMock())
    monkeypatch.setattr(imgui, "separator", lambda: None)
    monkeypatch.setattr(imgui, "begin_menu", lambda _label: False)

    def view_menu(click: str = "") -> dict[str, bool]:
        """The zoom items and whether they can be clicked, after a click on ``click``."""
        items: dict[str, bool] = {}

        def menu_item(
            label: str, _keys: str, selected: bool, enabled: bool = True
        ) -> tuple[bool, bool]:
            items[label] = enabled
            return enabled and bool(click) and label.startswith(click), selected

        monkeypatch.setattr(imgui, "menu_item", menu_item)
        KnxGuiApp._render_view_menu(MagicMock())
        return {label: on for label, on in items.items() if "Zoom" in label}

    assert view_menu() == {
        S.MENU_ZOOM_IN: True,
        S.MENU_ZOOM_OUT: True,
        f"{S.MENU_ZOOM_RESET} (100 %)": False,
    }
    for _ in range(5):
        view_menu(S.MENU_ZOOM_IN)
    assert view_menu() == {
        S.MENU_ZOOM_IN: False,
        S.MENU_ZOOM_OUT: True,
        f"{S.MENU_ZOOM_RESET} (200 %)": True,
    }
    view_menu(S.MENU_ZOOM_OUT)
    assert zoom.current() == 1.75
    view_menu(S.MENU_ZOOM_RESET)
    assert zoom.current() == 1.0


def test_the_menus_that_fit_again_return_to_the_menu_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown: list[int] = []
    fitting = menus.menus_shown

    def menus_shown(*args: Any) -> int:
        shown.append(fitting(*args))
        return shown[-1]

    monkeypatch.setattr(menus, "menus_shown", menus_shown)
    entries = [(f"Menu {n}", lambda: None) for n in range(8)]
    app: Any = SimpleNamespace(_menus=lambda: entries, _menu_widths={})

    def frame(width: float) -> int:
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(width, 200))
        imgui.begin("Main", flags=imgui.WindowFlags_.menu_bar)
        if imgui.begin_menu_bar():
            KnxGuiApp._render_menus(app)
            imgui.end_menu_bar()
        imgui.end()
        imgui.end_frame()
        return shown[-1]

    for width in range(300, 700, 10):
        app._menu_widths = {}
        fit = [frame(width) for _ in range(3)][-1]
        theme.set_font_scale(2.0)
        assert [frame(width) for _ in range(3)][-1] <= fit
        zoom.step(0)
        assert [frame(width) for _ in range(3)][-1] == fit
    assert min(shown) < len(entries) == max(shown)
