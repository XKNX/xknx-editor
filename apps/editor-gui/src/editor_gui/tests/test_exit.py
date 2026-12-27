"""Exit: File > Exit, Cmd+Q and closing the window (on the desktop only; the browser UI is stopped
from the tray icon or by the program that started it) end the app at once, or ask first while bus
operations run or wait. For the tasks beside the user interface: ``test_exit_tasks.py``."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import main, web
from editor_gui.main import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets import dialog
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem
from xknxeditor.app.programming_led import Led
from xknxeditor.download.scope import DownloadScope


@pytest.fixture
def runner_params(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    params = SimpleNamespace(app_shall_exit=False)
    monkeypatch.setattr("editor_gui.main.hello_imgui.get_runner_params", lambda: params)
    return params


@pytest.fixture(autouse=True)
def brought_to_front(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """How often the main window was brought to the front (there is none here)."""
    calls: list[bool] = []
    patch_app_global(monkeypatch, "bring_to_front", lambda: calls.append(True))
    return calls


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _App:
    """The parts of the app an exit looks at: an operations queue on a bus that never starts
    anything by itself, and the connection's operation slot."""

    def __init__(self) -> None:
        self.connection = ConnectionService()
        self.queue = ProgramQueue(is_busy=lambda: True, start=lambda _item: None)
        self.app = KnxGuiApp.__new__(KnxGuiApp)
        self.app._connection_service = self.connection  # pyright: ignore[reportPrivateUsage]
        self.app._operations = cast(Any, SimpleNamespace(program_queue=self.queue))  # pyright: ignore[reportPrivateUsage]
        self.app._exit_requested = False  # pyright: ignore[reportPrivateUsage]
        self.app._progress_cancel = None  # pyright: ignore[reportPrivateUsage]

    def exit_from_menu(self) -> None:
        self.app._exit()  # pyright: ignore[reportPrivateUsage]

    def wait_for_download(self) -> QueueItem:
        item = QueueItem(1, "1.1.1", "D1", DownloadScope.FULL)
        self.queue.enqueue(item)
        return item

    @property
    def asked(self) -> bool:
        return self.app._exit_requested  # pyright: ignore[reportPrivateUsage]


def _open_dialogs() -> list[str]:
    """The names of the open dialogs, the topmost last."""
    return [popup.window.name for popup in imgui.get_current_context().open_popup_stack]


def _frames(app: _App, count: int = 3, below: Callable[[], None] | None = None) -> None:
    for _ in range(count):
        imgui.new_frame()
        if below is not None:
            below()
        app.app.render_exit_modal()
        imgui.end_frame()


def _click(monkeypatch: pytest.MonkeyPatch, button: int | None) -> None:
    patch_app_global(monkeypatch, "dialog_buttons", lambda *_labels: button)


def test_exit_closes_at_once(
    runner_params: SimpleNamespace, brought_to_front: list[bool]
) -> None:
    app = _App()
    # Closing the window and Cmd+Q ask hello_imgui's callback, the menu exits by itself.
    assert app.app.confirm_exit()
    app.exit_from_menu()
    assert runner_params.app_shall_exit
    assert not app.asked
    assert brought_to_front == []


@pytest.mark.parametrize("running", [True, False])
def test_every_way_to_exit_asks_first_while_operations_are_left(
    runner_params: SimpleNamespace, brought_to_front: list[bool], running: bool
) -> None:
    for way in ("menu", "window"):
        app = _App()
        if running:
            assert app.connection.begin_operation("recover", "1.1.1")
        else:
            app.wait_for_download()
        if way == "menu":
            app.exit_from_menu()
        else:
            # Outside a frame, and without an imgui context here: it must not use imgui.
            assert not app.app.confirm_exit()
        assert app.asked
        assert not runner_params.app_shall_exit
    # A minimized window is restored, or the question would not be seen.
    assert brought_to_front == [True, True]


@pytest.mark.usefixtures("context")
def test_exit_anyway_exits_and_keep_working_does_not(
    runner_params: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _App()
    app.wait_for_download()
    for button, exits in ((1, False), (0, True)):
        app.exit_from_menu()
        _click(monkeypatch, None)
        _frames(app)
        (name,) = _open_dialogs()
        assert name.startswith(S.EXIT_PENDING_TITLE)
        # Asked for once more (Cmd+Q again), it stays the one question.
        assert not app.app.confirm_exit()
        _frames(app)
        assert _open_dialogs() == [name]
        _click(monkeypatch, button)
        _frames(app, 1)
        assert _open_dialogs() == []
        assert not app.asked
        assert runner_params.app_shall_exit is exits


@pytest.mark.usefixtures("context")
def test_the_question_goes_away_with_the_last_operation(
    runner_params: SimpleNamespace,
) -> None:
    app = _App()
    item = app.wait_for_download()
    app.exit_from_menu()
    _frames(app)
    assert len(_open_dialogs()) == 1
    app.queue.cancel_item(item)
    _frames(app, 1)
    assert _open_dialogs() == []
    assert not app.asked
    assert not runner_params.app_shall_exit


@pytest.mark.usefixtures("context", "runner_params")
def test_the_question_opens_on_top_of_an_open_dialog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _App()
    app.wait_for_download()
    monkeypatch.setattr(dialog, "nested_content", app.app.render_exit_modal)
    closing = [False]

    def settings() -> None:
        if imgui.get_frame_count() == 1:
            imgui.open_popup("Settings")
        if dialog.begin_dialog("Settings"):
            imgui.text("A setting")
            if closing[0]:
                imgui.close_current_popup()
            dialog.end_dialog()

    _frames(app, below=settings)
    app.exit_from_menu()
    _frames(app, below=settings)
    below, question = _open_dialogs()
    assert below == "Settings" and question.startswith(S.EXIT_PENDING_TITLE)
    # Answered: the dialog that was open below stays.
    with monkeypatch.context() as answer:
        _click(answer, 1)
        _frames(app, 1, below=settings)
    assert _open_dialogs() == ["Settings"]
    app.exit_from_menu()
    _frames(app, below=settings)
    assert len(_open_dialogs()) == 2
    # The dialog below closes by itself (its task has ended): the question is asked again.
    closing[0] = True
    _frames(app, below=settings)
    (name,) = _open_dialogs()
    assert name == question


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("enter", [imgui.Key.enter, imgui.Key.keypad_enter])
def test_the_enter_that_chose_exit_does_not_answer_the_question(
    runner_params: SimpleNamespace, enter: imgui.Key
) -> None:
    app = _App()
    app.wait_for_download()
    io = imgui.get_io()
    _frames(app)
    io.add_key_event(enter, True)
    # The menu acts on the key in the frame of the press, before the question is rendered.
    _frames(app, 1, below=app.exit_from_menu)
    _frames(app)  # still held
    io.add_key_event(enter, False)
    _frames(app)
    assert not runner_params.app_shall_exit
    assert len(_open_dialogs()) == 1
    io.add_key_event(enter, True)
    _frames(app, 1)
    assert runner_params.app_shall_exit


def test_the_mac_may_sleep_again_at_the_end() -> None:
    app = MagicMock()
    KnxGuiApp.shutdown(app)
    app._keep_awake.hold.assert_called_once_with(False)


def test_the_window_asks_the_app_before_it_closes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app, params, ran = MagicMock(), MagicMock(), list[Any]()
    monkeypatch.setattr("sys.argv", ["xknx-editor", "--new-instance"])
    patch_app_global(monkeypatch, "config_dir", lambda: tmp_path)
    patch_app_global(monkeypatch, "load_settings", lambda _name: {})
    monkeypatch.setattr(main, "KnxGuiApp", lambda _catalog: app)
    for name in (
        "save_settings",
        "set_locale",
        "set_product_language",
        "remove_old_product_cache",
        "install_bidi",
        "configure_app_window",
        "create_docking_splits",
        "create_dockable_windows",
        "_apply_new_layout_once",
    ):
        patch_app_global(monkeypatch, name, MagicMock())
    monkeypatch.setattr(main.hello_imgui, "RunnerParams", lambda: params)
    monkeypatch.setattr(main.hello_imgui, "set_assets_folder", MagicMock())
    monkeypatch.setattr(main.hello_imgui, "run", ran.append)
    monkeypatch.setattr(dialog, "nested_content", None)
    main._main()  # pyright: ignore[reportPrivateUsage]
    assert ran == [params]
    assert params.callbacks.confirm_exit is app.confirm_exit
    assert dialog.nested_content is app.render_exit_modal


def _led_on(app: _App, monkeypatch: pytest.MonkeyPatch, *, answers: bool) -> list[bool]:
    """The editor has a device's programming LED on, which goes off when the device ``answers``.
    Returns the attempts."""
    led = app.connection.programming_led
    led._led = Led(1, "Actuator", "1.1.9")  # pyright: ignore[reportPrivateUsage]
    attempts: list[bool] = []

    def stop() -> Led | None:
        attempts.append(answers)
        if answers:
            led.forget()
        else:
            led.give_up()
        return led.led

    monkeypatch.setattr(app.connection, "stop_programming_led", stop)
    return attempts


def test_exit_switches_the_programming_led_off_first(
    runner_params: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _App()
    attempts = _led_on(app, monkeypatch, answers=True)
    app.exit_from_menu()
    assert attempts == [True]
    assert runner_params.app_shall_exit and not app.asked


@pytest.mark.usefixtures("context")
def test_exit_asks_when_the_programming_led_may_stay_on(
    runner_params: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _App()
    _led_on(app, monkeypatch, answers=False)
    texts: list[str] = []
    for button, exits in ((1, False), (0, True)):
        assert not app.app.confirm_exit()
        with monkeypatch.context() as shown:
            _click(shown, None)
            shown.setattr(imgui, "text_wrapped", texts.append)
            _frames(app)
        assert set(texts) == {S.EXIT_PROGRAMMING_LED_ON.format(device="1.1.9 Actuator")}
        assert len(_open_dialogs()) == 1
        with monkeypatch.context() as answer:
            _click(answer, button)
            _frames(app, 1)
        assert _open_dialogs() == [] and not app.asked
        assert runner_params.app_shall_exit is exits


@pytest.mark.usefixtures("context")
def test_the_question_goes_away_once_the_programming_led_is_off(
    runner_params: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _App()
    _led_on(app, monkeypatch, answers=False)
    assert not app.app.confirm_exit()
    _frames(app)
    app.connection.programming_led.forget()
    _frames(app, 1)
    assert _open_dialogs() == []
    assert not app.asked and not runner_params.app_shall_exit


@pytest.mark.usefixtures("context")
def test_exit_anyway_during_an_operation_asks_about_the_programming_led_too(
    runner_params: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _App()
    app.wait_for_download()
    attempts = _led_on(app, monkeypatch, answers=False)
    assert not app.app.confirm_exit()
    # The operations come first: nothing is switched before the answer.
    assert attempts == []
    _click(monkeypatch, None)
    _frames(app)
    _click(monkeypatch, 0)
    _frames(app, 1)
    assert attempts == [False]
    assert not runner_params.app_shall_exit and len(_open_dialogs()) == 1
    _frames(app, 1)
    assert runner_params.app_shall_exit and _open_dialogs() == []


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("how", ["ask", "now"])
def test_stopping_the_browser_ui_asks_about_the_programming_led_too(
    how: str, runner_params: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = SimpleNamespace(exit_request="", pages=0)

    def show_page() -> None:
        hub.pages += 1

    hub.show_page = show_page
    monkeypatch.setattr(web, "active_hub", hub)
    app = _App()
    app.wait_for_download()
    attempts = _led_on(app, monkeypatch, answers=False)
    _click(monkeypatch, None)
    hub.exit_request = "ask"
    _frames(app)
    assert attempts == [] and hub.pages == 1
    hub.exit_request = how
    _frames(app)
    if how == "ask":
        # Stop once more answers the question about the operations, not the one about the LED.
        assert attempts == [False] and hub.pages == 2
        assert not runner_params.app_shall_exit
        hub.exit_request = "ask"
        _frames(app)
    # A signal does not wait for answers.
    assert runner_params.app_shall_exit
