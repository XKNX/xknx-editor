"""Toasts: a confirmation for a moment, a refusal in an orange box for longer, each for its full
time, and a click on one closes it at once; a right click copies it or shows it in the log, which
has every warning once; refusals reach the app through ``PluginAPI.tell_refused``, warnings and errors
of the log as toasts unless the user sees them elsewhere."""

from __future__ import annotations

import asyncio
import functools
import threading
from collections.abc import Iterator
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import IndividualAddress

from editor_gui.classic import KnxGuiApp
from editor_gui.widgets import toasts as toasts_module
from editor_gui.widgets.strings import S
from editor_gui.widgets.toasts import Toasts, log_toast
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.base.api import PluginAPI
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogRecord, LogService, log_text
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    PartialDownloadError,
    ProgrammingModeLeftOn,
    RestartNotTaken,
)


def test_what_an_edit_tells_comes_before_its_warnings_in_the_log() -> None:
    """Of many toasts the oldest show first: pasted links that were left out must be among them."""
    log = LogService()
    app: Any = SimpleNamespace(_log_service=log, _toasts=Toasts(log=log))
    for number in range(6):
        log.warning(f"other datapoint type {number}", plugin="project")
    KnxGuiApp._warn_toast(app, "2 group objects were left out")
    # The frame adds the warnings, and what was told not a second time.
    app._toasts.add_records(log.take_new())
    texts = [toast.text for toast in app._toasts.items]
    assert len(texts) == 7
    assert texts[0] == "2 group objects were left out"


def test_warnings_and_errors_of_the_log_get_a_toast() -> None:
    assert log_toast("error", "connection", "Restart failed", {"error": "timeout"}) == (
        "[connection] Restart failed: timeout"
    )
    assert log_toast("warning", "project", "Nothing to do", {}) == (
        "[project] Nothing to do"
    )
    assert log_toast("info", "project", "Programming complete", {}) is None
    # Shown in a dialog, or in the operations history: no toast.
    assert log_toast("error", "app", "export failed", {"shown": "dialog"}) is None
    assert log_toast("error", "connection", "x", {"shown": "operations"}) is None


def _failed(error: BaseException) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_exception(error)
    return future


def test_a_failed_operation_raises_no_toast() -> None:
    """Programming, its test, a device info readout, a restart, a master reset and a DALI run
    end in the operations history, which shows the failure; their log records raise no
    toast."""
    logs = LogService()
    service = cast(
        Any,
        SimpleNamespace(
            _log=Logger(logs, "connection"),
            _clear_busy=lambda: None,
            _set_program_notice=lambda ok: None,
        ),
    )
    service._log_connection_lost = functools.partial(
        ConnectionService._log_connection_lost,  # pyright: ignore[reportPrivateUsage]
        service,
    )
    timeout = ManagementConnectionTimeout("No ACK received for repeated telegram.")
    partial = PartialDownloadError("failed after writing")
    partial.__cause__ = timeout
    for error in (timeout, partial):
        ConnectionService._log_program_result(service, _failed(error))  # pyright: ignore[reportPrivateUsage]
    ConnectionService._log_evaluate_result(service, _failed(timeout), "1.1.1")  # pyright: ignore[reportPrivateUsage]
    ConnectionService._end_device_info(service, _failed(timeout), "1.1.1")  # pyright: ignore[reportPrivateUsage]
    ConnectionService._log_restart_result(service, _failed(timeout), "1.1.1")  # pyright: ignore[reportPrivateUsage]
    ConnectionService._log_reset_result(service, _failed(timeout), "1.1.1")  # pyright: ignore[reportPrivateUsage]
    ConnectionService._log_dali_result(service, _failed(timeout), "1.1.1")  # pyright: ignore[reportPrivateUsage]
    records = [r for r in logs.get_records() if r.plugin == "connection"]
    assert len(records) == 11
    assert all(r.level == "error" for r in records)
    assert [log_toast(r.level, r.plugin, r.event, r.payload) for r in records] == [
        None
    ] * 11


@pytest.mark.parametrize(
    "canceled",
    [
        PartialDownloadError("canceled after writing"),
        ProgrammingModeLeftOn("Canceled", IndividualAddress("1.1.9")),
    ],
)
def test_a_download_canceled_while_writing_is_logged_as_canceled(
    canceled: Exception,
) -> None:
    logs = LogService()
    notices: list[bool] = []
    service = cast(
        Any,
        SimpleNamespace(
            _log=Logger(logs, "connection"),
            _clear_busy=lambda: None,
            _set_program_notice=notices.append,
        ),
    )
    canceled.__cause__ = asyncio.CancelledError()
    ConnectionService._log_program_result(service, _failed(canceled))  # pyright: ignore[reportPrivateUsage]
    (record,) = [r for r in logs.get_records() if r.plugin == "connection"]
    assert record.level == "warning"
    assert record.event.startswith("Programming canceled")
    # The operations history shows it: no toast, and no "programming failed" notice.
    assert log_toast(record.level, record.plugin, record.event, record.payload) is None
    assert notices == []


@pytest.mark.parametrize(
    ("result", "warning"),
    [
        (
            DownloadResult(reset_unconfirmed=True),
            "Master reset sent, but not confirmed by the device",
        ),
        (
            DownloadResult(restart_doubt=RestartNotTaken(IndividualAddress("1.1.5"))),
            "Programming complete, but the device may still need a restart",
        ),
        (DownloadResult(), None),
    ],
)
def test_what_the_device_did_not_confirm_is_not_logged_as_complete(
    result: DownloadResult, warning: str | None
) -> None:
    logs = LogService()
    notices: list[bool | None] = []
    service = cast(
        Any,
        SimpleNamespace(
            _log=Logger(logs, "connection"),
            _clear_busy=lambda: None,
            _set_program_notice=notices.append,
        ),
    )
    future: Future[Any] = Future()
    future.set_result(result)
    ConnectionService._log_program_result(service, future)  # pyright: ignore[reportPrivateUsage]
    (record,) = [r for r in logs.get_records() if r.plugin == "connection"]
    if warning is not None:
        assert (record.level, record.event) == ("warning", warning)
        # The operations history shows it: no toast, and no "programming complete" notice,
        # neither its own nor that of the device before.
        assert (
            log_toast(record.level, record.plugin, record.event, record.payload) is None
        )
        assert notices == [None]
    else:
        assert (record.level, record.event) == ("info", "Programming complete")
        assert notices == [True]


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _frame(toasts: Toasts) -> None:
    imgui.new_frame()
    toasts.render()
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_toasts_expire_and_a_click_closes_one(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    toasts = Toasts(clock=lambda: now[0])
    toasts.add("Copied", "success", 2.0)
    toasts.add("The limit to add was reached.", "warning", 8.0)
    _frame(toasts)
    assert [t.text for t in toasts.items] == [
        "Copied",
        "The limit to add was reached.",
    ]
    # The confirmation is gone after its two seconds, the refusal still shows.
    now[0] = 103.0
    _frame(toasts)
    assert [t.level for t in toasts.items] == ["warning"]
    # A click on it closes it before its time.
    monkeypatch.setattr(imgui, "is_item_clicked", lambda *_a: True)
    _frame(toasts)
    assert toasts.items == []


class _Screen:
    """Toasts over a clock and a mouse of their own. ``drawn`` has the texts of the last frame."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 100.0
        self.log = LogService()
        self.log.clear()
        self.jumped: list[LogRecord] = []
        self.toasts = Toasts(lambda: self.now, self.log, self.jumped.append)
        self.drawn: list[str] = []
        # Where each toast was drawn last, and each menu item with whether it can be chosen.
        self.at: dict[str, tuple[float, float]] = {}
        self.menu: dict[str, bool] = {}
        self.choose: str | None = None
        self.copied: list[str] = []
        draw = self.toasts._render_one  # pyright: ignore[reportPrivateUsage]

        def render_one(toast: Any, wrap: float) -> bool:
            self.drawn.append(toast.text)
            clicked = draw(toast, wrap)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.at[toast.text] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
            return clicked

        def menu_item(
            label: str, _shortcut: str, _selected: bool, enabled: bool = True
        ) -> tuple[bool, bool]:
            self.menu[label] = enabled
            return enabled and label == self.choose, False

        monkeypatch.setattr(self.toasts, "_render_one", render_one)
        monkeypatch.setattr(imgui, "menu_item", menu_item)
        # Never the clipboard of the computer the tests run on.
        monkeypatch.setattr(imgui, "set_clipboard_text", self.copied.append)

    def frame(self, seconds: float = 0.0) -> list[str]:
        self.now += seconds
        self.drawn.clear()
        self.menu.clear()
        _frame(self.toasts)
        return list(self.drawn)

    def mouse(self, text: str | None) -> None:
        """Move the mouse over the toast ``text``, or away from all of them."""
        x, y = (10.0, 10.0) if text is None else self.at[text]
        imgui.get_io().add_mouse_pos_event(x, y)

    def click(self, text: str, button: int = 0) -> None:
        # The window gets its size, and with it its place, in the second frame.
        self.frame()
        self.mouse(text)
        self.frame()
        for down in (True, False):
            imgui.get_io().add_mouse_button_event(button, down)
            self.frame()
        self.frame()


@pytest.fixture
def screen(monkeypatch: pytest.MonkeyPatch, context: None) -> _Screen:
    return _Screen(monkeypatch)


def test_eight_warnings_at_once_are_all_shown_for_their_full_time(
    screen: _Screen,
) -> None:
    texts = [f"warning {number}" for number in range(8)]
    for text in texts:
        screen.toasts.add(text, "warning", 8.0)
    shown = dict.fromkeys(texts, 0.0)
    for _ in range(40):
        for text in screen.frame(0.5):
            shown[text] += 0.5
    assert shown == dict.fromkeys(texts, 8.0)
    assert screen.toasts.items == []


def test_the_time_starts_with_the_first_frame_that_shows_it(screen: _Screen) -> None:
    screen.toasts.add("told while nothing was drawn", "warning", 8.0)
    assert screen.frame(60.0) == ["told while nothing was drawn"]
    assert screen.frame(7.9) == ["told while nothing was drawn"]
    assert screen.frame(0.2) == []


def test_errors_and_warnings_come_before_confirmations(screen: _Screen) -> None:
    for number in range(5):
        screen.toasts.add(f"done {number}", "success", 2.0)
    screen.frame()
    screen.toasts.add("failed", "error", 8.0)
    screen.toasts.add("refused", "warning", 8.0)
    assert screen.frame(1.0) == ["done 0", "done 1", "done 2", "failed", "refused"]
    # The two that made room go on with the second they had left.
    assert screen.frame(1.0) == ["done 3", "done 4", "failed", "refused"]
    assert screen.frame(0.9) == ["done 3", "done 4", "failed", "refused"]
    assert screen.frame(0.2) == ["failed", "refused"]


def test_what_the_app_is_doing_shows_while_others_wait(screen: _Screen) -> None:
    for number in range(9):
        screen.toasts.add(f"warning {number}", "warning", 8.0)
    screen.frame()
    working = screen.toasts.add("Pasting…", "working", 60.0)
    for _ in range(3):
        assert "Pasting…" in screen.frame(8.0)
    screen.toasts.remove(working)
    assert screen.frame() == []


def test_long_messages_wait_until_there_is_room_for_them(screen: _Screen) -> None:
    long = [f"{name}\n" * 25 for name in ("first", "second", "third")]
    for text in long:
        screen.toasts.add(text, "warning", 8.0)
    screen.toasts.add("x\n" * 100, "warning", 8.0)
    assert screen.frame() == long[:1]
    assert screen.frame(8.0) == long[1:2]
    assert screen.frame(8.0) == long[2:]
    # One that is higher than the screen is shown all the same.
    assert screen.frame(8.0) == ["x\n" * 100]


def test_the_time_stands_still_while_the_mouse_is_over_the_messages(
    screen: _Screen,
) -> None:
    screen.toasts.add("above", "warning", 8.0)
    screen.toasts.add("below", "warning", 8.0)
    screen.frame()
    screen.frame(4.0)
    screen.mouse("below")
    screen.frame()
    for _ in range(3):
        assert screen.frame(60.0) == ["above", "below"]
    screen.mouse(None)
    screen.frame()
    assert screen.frame(3.9) == ["above", "below"]
    assert screen.frame(0.2) == []


def test_a_repeated_message_is_shown_once_and_starts_again(screen: _Screen) -> None:
    first = screen.toasts.add("Not possible", "warning", 8.0).key
    screen.frame()
    screen.frame(7.0)
    # Somebody who asks for what was told since (Ctrl+S) finds it.
    assert screen.toasts.add("Not possible", "warning", 8.0).key != first
    assert screen.frame(7.0) == ["Not possible"]
    assert len(screen.log.get_records()) == 2


def test_a_click_closes_and_a_right_click_opens_the_menu(screen: _Screen) -> None:
    screen.toasts.add("Refused", "warning", 8.0)
    screen.toasts.add("Copied", "success", 8.0)
    screen.frame()
    screen.click("Refused", button=1)
    assert screen.menu == {S.COPY: True, S.TOAST_SHOW_IN_LOG: True}
    # Reading the menu takes no time from the messages either.
    screen.mouse(None)
    screen.frame()
    assert screen.frame(60.0) == ["Refused", "Copied"]
    screen.choose = S.COPY
    screen.frame()
    screen.choose = S.TOAST_SHOW_IN_LOG
    screen.frame()
    assert screen.copied == ["Refused"]
    assert screen.jumped == screen.log.get_records()
    # The entry is gone with the others.
    screen.log.clear()
    screen.frame()
    assert screen.menu == {S.COPY: True, S.TOAST_SHOW_IN_LOG: False}


def test_a_confirmation_can_only_be_copied(screen: _Screen) -> None:
    screen.toasts.add("Copied", "success", 8.0)
    screen.frame()
    screen.click("Copied", button=1)
    assert screen.menu == {S.COPY: True}
    assert screen.log.get_records() == []


def test_a_click_closes_only_the_message_clicked(screen: _Screen) -> None:
    screen.toasts.add("one", "warning", 8.0)
    screen.toasts.add("two", "warning", 8.0)
    screen.frame()
    screen.click("one")
    assert [toast.text for toast in screen.toasts.items] == ["two"]


def test_a_refusal_is_in_the_log_once_and_told_once(screen: _Screen) -> None:
    app: Any = SimpleNamespace(_toasts=screen.toasts)
    KnxGuiApp._warn_toast(app, "2 links were left out\n1/1/1 Light")  # pyright: ignore[reportPrivateUsage]
    # As the frame does.
    screen.toasts.add_records(screen.log.take_new())
    (toast,) = screen.toasts.items
    (record,) = screen.log.get_records()
    assert (record.level, record.event) == ("warning", toast.text)
    assert toast.record is record


def test_a_message_logged_in_other_words_gets_no_second_entry(screen: _Screen) -> None:
    screen.log.error("save as failed", "app", path="/a", told="Could not save /a")
    screen.toasts.add("Could not save /a", "error", 15.0)
    screen.toasts.add_records(screen.log.take_new())
    (toast,) = screen.toasts.items
    (record,) = screen.log.get_records()
    assert toast.text == "Could not save /a"
    assert toast.record is record
    assert record.full_text == "save as failed  path=/a  shown=toast"
    # Told again without a new entry, it is one of its own.
    screen.toasts.add("Could not save /a", "error", 15.0)
    assert [r.event for r in screen.log.get_records()] == [
        "save as failed",
        "Could not save /a",
    ]


def test_an_entry_gets_its_message_after_it_was_logged(screen: _Screen) -> None:
    screen.log.error("project not restored", "backups", shown=True)
    screen.log.told_as("project not restored", "Restore failed: damaged")
    screen.toasts.add("Restore failed: damaged", "warning", 8.0)
    (toast,) = screen.toasts.items
    assert [toast.record] == screen.log.get_records()


def test_an_entry_without_a_message_of_its_own_gets_a_toast(screen: _Screen) -> None:
    """An export that failed for no known reason has nothing else to tell."""
    screen.log.error("export failed", "app", error="OSError: x", told=None)
    screen.toasts.add_records(screen.log.take_new())
    assert [t.text for t in screen.toasts.items] == ["[app] export failed: OSError: x"]


def test_an_entry_of_the_log_is_shown_with_its_toast(screen: _Screen) -> None:
    screen.log.warning("Restart failed", "connection", error="timeout")
    screen.toasts.add_records(screen.log.take_new())
    (toast,) = screen.toasts.items
    assert toast.text == "[connection] Restart failed: timeout"
    assert [toast.record] == screen.log.get_records()


def test_a_message_brings_no_key_or_password_into_the_log(screen: _Screen) -> None:
    screen.toasts.add(
        "https://user:S3cret@example.org refused <AuthorizeRequest key=19088743 />",
        "error",
        8.0,
    )
    text = log_text(screen.log.get_records())
    assert "example.org refused" in text
    assert "S3cret" not in text and "19088743" not in text


def test_a_message_is_not_lost_while_another_thread_tells_it(screen: _Screen) -> None:
    def tell(start: int) -> None:
        for number in range(start, start + 200):
            screen.toasts.add(f"done {number}", "success", 1e9)

    workers = [threading.Thread(target=tell, args=(n * 200,)) for n in range(4)]
    for worker in workers:
        worker.start()
    while any(worker.is_alive() for worker in workers):
        screen.frame()
    assert len(screen.toasts.items) == 800


def test_refusals_and_failures_stand_out() -> None:
    assert toasts_module._boxed("success") is None  # pyright: ignore[reportPrivateUsage]
    warning = toasts_module._boxed("warning")  # pyright: ignore[reportPrivateUsage]
    error = toasts_module._boxed("error")  # pyright: ignore[reportPrivateUsage]
    assert warning is not None and error is not None and warning != error


def _api(**kwargs: Any) -> PluginAPI:
    none = cast(Any, None)
    return PluginAPI(1, none, none, none, none, **kwargs)


def test_tell_refused_uses_warn_else_notify() -> None:
    warned: list[str] = []
    notified: list[str] = []
    _api(notify=notified.append, warn=warned.append).tell_refused("No room")
    assert warned == ["No room"] and notified == []
    _api(notify=notified.append).tell_refused("No room")
    assert notified == ["No room"]
    # Nothing refused: nothing told.
    _api(warn=warned.append).tell_refused(None)
    _api(warn=warned.append).tell_refused("")
    assert warned == ["No room"]
