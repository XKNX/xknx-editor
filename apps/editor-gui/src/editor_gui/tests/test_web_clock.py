"""ImGui's clock in the browser view follows the real time, also when the frames come slowly: double
clicks, held buttons and animations depend on it. The time is simulated: drawing a frame and
waiting for the next one move it on."""

from __future__ import annotations

import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import web
from editor_gui.web.server import WebHub
from editor_gui.widgets import dialog
from editor_gui.widgets.animation import animation_time


class _App:
    """The web mode's frame loop around one window, with a browser connected."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.frame_seconds = 0.003
        self.params = hello_imgui.RunnerParams()
        self.params.fps_idling.fps_idle = 6.0
        self.hub: WebHub
        # What the browser sends: when, and the events.
        self.input: list[tuple[float, list[dict[str, Any]]]] = []
        self.double_clicks = 0
        self.steps = 0
        # The signal handlers, and each time the app's own question was drawn in a dialog.
        self.handlers: dict[int, Callable[[int, object], None]] = {}
        self.nested: list[bool] = []

    def pass_time(self, seconds: float) -> None:
        self.now += seconds
        while self.input and self.input[0][0] <= self.now:
            at, events = self.input.pop(0)
            for event in events:
                self.hub._input.append(event)  # pyright: ignore[reportPrivateUsage]
            self.hub.last_input = at
            self.hub.wake.set()

    def click(self, at: float) -> None:
        self.input += [
            (at, [{"t": "move", "x": 50, "y": 30}, {"t": "button", "b": 0, "d": True}]),
            (at + 0.05, [{"t": "button", "b": 0, "d": False}]),
        ]

    def tap(self, at: float) -> None:
        for after, phase in ((0.0, "down"), (0.07, "up")):
            event = {"t": "touch", "p": phase, "id": 1, "x": 50, "y": 30}
            self.input.append((at + after, [event | {"ms": (at + after) * 1000.0}]))

    def run(self, seconds: float, draw: Callable[[], None] = lambda: None) -> None:
        end = self.now + seconds
        while self.now < end:
            before = self.params.callbacks.pre_new_frame
            after = self.params.callbacks.after_swap
            assert before is not None and after is not None
            before()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(300, 200))
            imgui.begin("Window", None, imgui.WindowFlags_.no_decoration)
            imgui.set_cursor_pos(imgui.ImVec2(20, 20))
            imgui.push_item_flag(imgui.ItemFlags_.button_repeat, True)
            self.steps += imgui.button("+", imgui.ImVec2(100, 20))
            imgui.pop_item_flag()
            self.double_clicks += imgui.is_mouse_double_clicked(0)
            draw()
            imgui.end()
            imgui.render()
            after()
            self.pass_time(self.frame_seconds)


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[_App]:
    app = _App()

    class Wake(threading.Event):
        """Waiting moves the simulated time on, up to the next input."""

        def wait(self, timeout: float | None = None) -> bool:
            assert timeout is not None
            end = app.now + timeout
            while not self.is_set() and app.input and app.input[0][0] <= end:
                app.pass_time(max(app.input[0][0] - app.now, 0.0))
            if not self.is_set():
                app.pass_time(end - app.now)
            return self.is_set()

    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(web, "page_url", "")
    monkeypatch.setattr(signal, "signal", app.handlers.__setitem__)
    # What the app shows in every dialog, as main() sets it before.
    monkeypatch.setattr(dialog, "nested_content", lambda: app.nested.append(True))
    monkeypatch.setattr(WebHub, "start", lambda *_, **__: None)
    monkeypatch.setattr(WebHub, "connected", True)
    monkeypatch.setattr(
        web, "server_socket", lambda _: SimpleNamespace(getsockname=lambda: ("", 1))
    )
    monkeypatch.setattr(hello_imgui, "get_runner_params", lambda: app.params)
    monkeypatch.setattr(
        web,
        "time",
        SimpleNamespace(monotonic=lambda: app.now, sleep=app.pass_time, time=time.time),
    )
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(300, 200)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    app.hub = web.enable_web_mode(
        app.params,
        web.WebOptions(files=str(tmp_path), open_browser=False, tray=False),
    )
    app.hub.wake = Wake()
    assert app.params.callbacks.post_init is not None
    app.params.callbacks.post_init()
    app.run(1.0)
    yield app
    imgui.destroy_context(context)


@pytest.mark.parametrize("frame_seconds", [0.003, 0.06, 0.15])
def test_two_slow_clicks_are_no_double_click(app: _App, frame_seconds: float) -> None:
    app.frame_seconds = frame_seconds
    app.click(app.now + 0.1)
    app.click(app.now + 1.1)
    app.run(2.0)
    assert app.double_clicks == 0


@pytest.mark.parametrize("frame_seconds", [0.003, 0.06, 0.08, 0.1, 0.12, 0.15, 0.25])
@pytest.mark.parametrize("phase", [0.1, 0.13, 0.17])
def test_a_double_click_is_one_on_a_slow_server_too(
    app: _App, frame_seconds: float, phase: float
) -> None:
    app.frame_seconds = frame_seconds
    app.click(app.now + phase)
    app.click(app.now + phase + 0.25)
    app.run(2.0)
    assert app.double_clicks == 1


@pytest.mark.parametrize("frame_seconds", [0.003, 0.06, 0.08, 0.1, 0.12, 0.15, 0.25])
def test_a_double_tap_is_a_double_click_on_a_slow_server_too(
    app: _App, frame_seconds: float
) -> None:
    app.frame_seconds = frame_seconds
    app.tap(app.now + 0.1)
    app.tap(app.now + 0.33)
    app.run(3.0)
    assert app.double_clicks == 1


def test_a_held_button_repeats_about_as_often_at_60_ms_per_frame(app: _App) -> None:
    def steps_held(frame_seconds: float) -> int:
        app.frame_seconds = frame_seconds
        app.steps = 0
        app.click(app.now + 0.1)
        # Held for two seconds.
        app.input[-1] = (app.now + 2.1, app.input[-1][1])
        app.run(4.0)
        return app.steps

    assert steps_held(0.06) >= 0.8 * steps_held(0.003)


@pytest.mark.parametrize("fps", [2.0, 6.0])
def test_animations_move_twice_a_second_without_input(app: _App, fps: float) -> None:
    app.params.fps_idling.fps_idle = fps
    times: list[float] = []

    def draw() -> None:
        times.append(animation_time())
        imgui.text(str(times[-1]))

    app.run(10.0, draw)
    assert 19 <= len(set(times)) <= 22


def test_the_first_key_after_a_pause_scrolls_a_text_as_far_as_the_next(
    app: _App,
) -> None:
    """ImGui scrolls a text without items by the time the frame took: the pause before the key is
    none of it."""
    imgui.get_io().config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    scrolled: list[float] = []

    def draw() -> None:
        imgui.begin_child("Text", imgui.ImVec2(200, 100))
        for line in range(200):
            imgui.text(str(line))
        scrolled.append(imgui.get_scroll_y())
        imgui.end_child()

    def press_down() -> float:
        before = scrolled[-1]
        key = {"t": "key", "code": "ArrowDown"}
        app.input += [
            (app.now + 0.7, [key | {"d": True}]),
            (app.now + 0.78, [key | {"d": False}]),
        ]
        app.run(1.0, draw)
        return scrolled[-1] - before

    app.input += [
        (app.now + 0.01, [{"t": "move", "x": 60, "y": 80}]),
        (app.now + 0.05, [{"t": "button", "b": 0, "d": True}]),
        (app.now + 0.1, [{"t": "button", "b": 0, "d": False}]),
    ]
    app.run(0.5, draw)
    press_down()
    soon = press_down()
    app.run(6.0, draw)
    assert 0 < press_down() <= 2 * soon


def test_a_dialog_shows_the_apps_own_question_too(app: _App) -> None:
    assert dialog.nested_content is not None
    app.nested.clear()
    imgui.new_frame()
    dialog.nested_content()
    imgui.end_frame()
    assert app.nested == [True]


def test_a_signal_lets_the_app_end_its_tasks_first(app: _App) -> None:
    stop = app.handlers[signal.SIGTERM]
    app.params.app_shall_exit = False
    stop(signal.SIGTERM, None)
    assert app.hub.exit_request == "now"
    assert app.hub.wake.is_set()
    assert not app.params.app_shall_exit
    # The app did not take it: it draws no frames any more.
    stop(signal.SIGTERM, None)
    assert app.params.app_shall_exit


@pytest.mark.parametrize(
    ("platform", "frozen", "registered"),
    [("win32", True, 1), ("win32", False, 0), ("linux", True, 0)],
)
def test_ctrl_c_in_the_terminal_of_the_windows_app_ends_it(
    monkeypatch: pytest.MonkeyPatch,
    app: _App,
    tmp_path: Path,
    platform: str,
    frozen: bool,
    registered: int,
) -> None:
    stops: list[Callable[[], None]] = []
    console = SimpleNamespace(on_console_stop=stops.append)
    monkeypatch.setitem(sys.modules, "editor_gui.web.windows_console", console)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    hub = web.enable_web_mode(
        app.params, web.WebOptions(files=str(tmp_path), open_browser=False, tray=False)
    )
    assert len(stops) == registered
    if stops:
        stops[0]()
        assert hub.exit_request == "now"
        assert hub.wake.is_set()


def test_stop_in_the_tray_asks_the_app(
    monkeypatch: pytest.MonkeyPatch, app: _App, tmp_path: Path
) -> None:
    stops: list[Callable[[], None]] = []

    def start_tray(_url: str, stop: Callable[[], None]) -> list[Any]:
        stops.append(stop)
        return []

    monkeypatch.setattr(web, "_start_tray", start_tray)
    app.params.app_shall_exit = False
    hub = web.enable_web_mode(
        app.params, web.WebOptions(files=str(tmp_path), open_browser=False, tray=True)
    )
    stops[0]()
    stops[0]()  # a double click on it is no answer to the question
    assert hub.exit_request == "ask"
    assert not app.params.app_shall_exit
