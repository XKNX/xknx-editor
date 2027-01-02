"""The Operations panel with a mouse and a real queue: what a click acts on while the list
changes, and which entries are drawn."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import Future
from typing import Any

import pytest
from imgui_bundle import imgui
from xknx.telegram import IndividualAddress

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.program_queue import ProgramQueuePanel
from editor_gui.widgets.menu_action import MenuAction
from editor_gui.widgets.tabs import forget_shown_tab_bars
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
    operation_progress,
)
from xknxeditor.download.errors import PartialDownloadError, ProgrammingModeLeftOn
from xknxeditor.download.scope import DownloadScope

Spot = tuple[float, float]


class _Window:
    """The panel of a queue whose operations end when the test says so."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started: list[QueueItem] = []
        self.futures: dict[QueueItem, Future[Any]] = {}
        self.stopped: list[Future[Any]] = []
        self.reported: list[QueueItem] = []
        self.queue = ProgramQueue(
            is_busy=lambda: False, start=self._start, cancel=self.stopped.append
        )
        connection = ConnectionService()
        self.panel = ProgramQueuePanel(
            get_active=lambda: self.queue.active,
            get_history=lambda: self.queue.history,
            get_progress=lambda op: operation_progress(connection, op),
            on_cancel=self.queue.cancel_item,
            on_cancel_all=self.queue.cancel_all,
            on_clear_history=self.queue.clear_history,
            on_report=self.reported.append,
            show_device=self._show_device,
            get_bus_operation=lambda: self.bus_operation,
        )
        self.bus_operation: tuple[str, str] | None = None
        # What the context menu was opened for, and what it showed.
        self.asked: list[QueueItem | None] = []
        self.shown: list[QueueItem | None] = []
        self.why_not = ""
        # What the last frame drew: the entries, and where each button and state line is.
        self.drawn: list[QueueItem] = []
        self.spots: dict[tuple[QueueItem | None, str], Spot] = {}
        self._drawing: QueueItem | None = None
        self.scroll_to: float | None = None
        self.scroll_max = 0.0
        self._watch(monkeypatch)

    def _watch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from editor_gui.plugins.project.ui import program_queue as ui

        button, tree_node = imgui.button, ui.tree_node
        menu_item = imgui.menu_item
        render_item, end_child = self.panel._render_item, imgui.end_child  # pyright: ignore[reportPrivateUsage]

        def note(label: str) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.spots[self._drawing, label] = (low.x + 5, (low.y + high.y) / 2)

        def noted_button(label: str, *args: Any) -> bool:
            pressed = button(label, *args)
            note(label)
            return pressed

        def noted_node(label: str, *args: Any) -> bool:
            is_open = tree_node(label, *args)
            note("status")
            return is_open

        def noted_menu_item(label: str, *args: Any) -> tuple[bool, bool]:
            result = menu_item(label, *args)
            note(label)
            return result

        def noted_item(item: QueueItem, *, active: bool) -> None:
            self.drawn.append(item)
            self._drawing = item
            render_item(item, active=active)
            self._drawing = None

        def scrolled_child() -> None:
            # Not a child window within an entry (the busy bar).
            if self._drawing is None:
                self.scroll_max = imgui.get_scroll_max_y()
                if self.scroll_to is not None:
                    imgui.set_scroll_y(self.scroll_to)
                    self.scroll_to = None
            end_child()

        monkeypatch.setattr(imgui, "button", noted_button)
        monkeypatch.setattr(imgui, "menu_item", noted_menu_item)
        monkeypatch.setattr(imgui, "end_child", scrolled_child)
        monkeypatch.setattr(ui, "tree_node", noted_node)
        monkeypatch.setattr(self.panel, "_render_item", noted_item)

    def _show_device(self, item: QueueItem | None) -> MenuAction:
        self.asked.append(item)
        return MenuAction(
            _SHOW,
            lambda: self.shown.append(item),
            enabled=not self.why_not,
            why_not=self.why_not,
        )

    def _start(self, item: QueueItem) -> Future[Any]:
        self.started.append(item)
        self.futures[item] = Future()
        return self.futures[item]

    def add(self, node_id: int) -> QueueItem:
        item = QueueItem(node_id, f"1.1.{node_id}", f"D{node_id}", DownloadScope.FULL)
        self.queue.enqueue(item)
        return item

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.drawn.clear()
            self.spots.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(600, 400))
            imgui.begin("Operations")
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    def _mouse(self, down: bool, button: int) -> None:
        imgui.get_io().add_mouse_button_event(button, down)
        self.frame()

    def press(self, item: QueueItem | None, label: str, button: int = 0) -> None:
        imgui.get_io().add_mouse_pos_event(*self.spots[item, label])
        self.frame(2)
        self._mouse(True, button)

    def release(self, button: int = 0) -> None:
        self._mouse(False, button)

    def click(self, item: QueueItem | None, label: str, button: int = 0) -> None:
        self.press(item, label, button)
        self.release(button)
        self.frame(2)


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    yield _Window(monkeypatch)
    imgui.destroy_context(ctx)
    forget_shown_tab_bars()


_CANCEL = "X##cancel"
_SHOW = "Show Device"
_RIGHT = 1


def test_the_cancel_button_of_a_waiting_operation_ends_that_one(
    window: _Window,
) -> None:
    first, second, third = (window.add(n) for n in (1, 2, 3))
    window.frame(3)
    window.click(second, _CANCEL)
    assert second.state is OperationState.CANCELED
    assert window.queue.active == [first, third]
    assert window.stopped == []
    window.futures[first].set_result(None)
    # The canceled one never starts.
    assert window.started == [first, third]


def test_the_cancel_button_of_the_running_operation_stops_it_once(
    window: _Window,
) -> None:
    first, second = window.add(1), window.add(2)
    window.frame(3)
    window.click(first, _CANCEL)
    window.click(first, _CANCEL)  # disabled while it stops
    assert window.stopped == [window.futures[first]]
    assert first.state is OperationState.RUNNING
    assert window.started == [first]
    window.futures[first].cancel()
    assert first.state is OperationState.CANCELED
    assert window.started == [first, second]


def test_a_click_on_a_list_that_moves_cancels_nothing(window: _Window) -> None:
    first, second, third = (window.add(n) for n in (1, 2, 3))
    window.frame(3)
    spot = window.spots[second, _CANCEL]
    window.press(second, _CANCEL)
    # The running one ends while the button is held: another entry is under the mouse now.
    window.futures[first].set_result(None)
    window.frame(2)
    assert window.spots[second, _CANCEL] != spot
    window.release()
    window.frame()
    assert not second.canceled_by_user and not third.canceled_by_user
    assert window.queue.active == [second, third]


def test_cancel_all_starts_none_of_the_waiting_ones(window: _Window) -> None:
    items = [window.add(n) for n in (1, 2, 3)]
    window.frame(3)
    window.click(None, S.OPERATIONS_CANCEL_ALL)
    window.futures[items[0]].cancel()
    assert window.started == items[:1]
    assert {i.state for i in items} == {OperationState.CANCELED}
    assert window.queue.active == []


@pytest.mark.parametrize("answer", [True, False])
@pytest.mark.parametrize("serial", [True, False])
def test_the_question_is_answered_by_its_buttons(
    window: _Window, serial: bool, answer: bool
) -> None:
    item = window.add(1)
    question: Future[bool] = Future()
    if serial:
        item.serial_number_asked = (b"123456", b"654321")
        item.serial_number_question = question
    else:
        item.full_download_question = question
    window.frame(3)
    name = "serial_number" if serial else "full_download"
    text, end = (S.BTN_YES, "yes") if answer else (S.BTN_NO, "no")
    window.click(item, f"{text}##{name}_{end}")
    assert question.result(timeout=0) is answer


def test_the_question_about_forgotten_lamps_says_how_many(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts: list[str] = []
    text_wrapped = imgui.text_wrapped
    monkeypatch.setattr(
        imgui, "text_wrapped", lambda text: texts.append(text) or text_wrapped(text)
    )
    item = window.add(1)
    item.full_download_question = Future()
    window.frame(3)
    assert S.FULL_DOWNLOAD_QUESTION in texts
    texts.clear()
    item.devices_to_forget = 4
    window.frame()
    assert M.download_forgets(4) in texts and M.DOWNLOAD_ANYWAY in texts
    assert S.FULL_DOWNLOAD_QUESTION not in texts
    texts.clear()
    item.devices_to_forget = None
    window.frame()
    assert M.download_forgets(None) in texts and M.DOWNLOAD_ANYWAY in texts
    texts.clear()
    item.devices_to_forget = 0
    item.shared_serial_number_owner = "1.1.8 Switch"
    window.frame()
    used = M.SERIAL_NUMBER_ALREADY_USED.format(device="1.1.8 Switch")
    assert used in texts and M.DOWNLOAD_ANYWAY in texts
    assert S.FULL_DOWNLOAD_QUESTION not in texts


@pytest.mark.parametrize("serial", [True, False])
def test_a_canceled_download_asks_nothing_any_more(
    window: _Window, serial: bool
) -> None:
    item = window.add(1)
    item.serial_number_asked = (b"123456", b"654321")
    if serial:
        item.serial_number_question = Future()
    else:
        item.full_download_question = Future()
    window.frame(3)

    def asks() -> bool:
        return any(label.startswith(f"{S.BTN_YES}##") for _, label in window.spots)

    assert asks()
    window.click(item, _CANCEL)
    assert item.state is OperationState.RUNNING
    assert not asks()


def test_a_failed_operation_shows_and_reports_its_own_reason(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts: list[str] = []
    text_wrapped = imgui.text_wrapped
    monkeypatch.setattr(
        imgui, "text_wrapped", lambda text: texts.append(text) or text_wrapped(text)
    )
    first, second = window.add(1), window.add(2)
    window.frame(2)
    window.futures[first].set_exception(RuntimeError("first reason"))
    window.futures[second].set_exception(RuntimeError("second reason"))
    window.frame(3)  # the last one has ended: the History tab comes to the front
    assert window.drawn == [second, first]
    window.click(first, "status")
    texts.clear()
    window.frame()
    assert texts == ["first reason"]
    window.click(first, f"{S.PROBLEM_REPORT}##report_problem")
    assert window.reported == [first]
    window.click(None, S.OPERATIONS_CLEAR_HISTORY)
    assert window.queue.history == [] and window.drawn == []


@pytest.mark.parametrize(
    ("error", "marked", "color"),
    [
        (PartialDownloadError("canceled after writing"), True, "warning"),
        (PartialDownloadError("canceled after writing", unload=True), True, "warning"),
        # Canceled before the first write: the device is as it was.
        (None, False, None),
        # What the user still has to do keeps its color.
        (ProgrammingModeLeftOn("left on", IndividualAddress("1.1.9")), False, "error"),
    ],
)
def test_a_canceled_download_is_marked_once_it_had_begun_to_write(
    window: _Window,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception | None,
    marked: bool,
    color: str | None,
) -> None:
    from editor_gui.plugins.project.ui import program_queue as ui

    icons: list[int] = []
    colors: list[str] = []
    status_color = ui.status_color
    monkeypatch.setattr(ui, "_warning_icon", lambda: icons.append(1))
    monkeypatch.setattr(
        ui, "status_color", lambda name: colors.append(name) or status_color(name)
    )
    item = window.add(1)
    window.frame(2)
    window.click(item, _CANCEL)
    if error is None:
        window.futures[item].cancel()
    else:
        window.futures[item].set_exception(error)
    window.frame(3)
    assert item.state is OperationState.CANCELED
    assert bool(icons) is marked
    assert set(colors) == ({color} if marked else set())
    colors.clear()
    window.click(item, "status")
    window.frame()
    assert set(colors) == ({color} if color else set())
    # Canceled, not failed: nothing to report.
    assert (item, f"{S.PROBLEM_REPORT}##report_problem") not in window.spots


@pytest.mark.parametrize("active", [True, False])
def test_a_long_list_draws_only_the_entries_in_view(
    window: _Window, active: bool
) -> None:
    items = [window.add(n) for n in range(500)]
    window.frame(3)
    if not active:
        window.queue.cancel_all()
        window.futures[items[0]].cancel()
        items = window.queue.history
    window.frame(3)
    assert window.drawn[0] is items[0]
    assert len(window.drawn) < 20
    bottom = window.scroll_max
    for part in (0.5, 1.0):
        window.scroll_to = bottom * part
        window.frame(3)
        start = items.index(window.drawn[0])
        # The entries follow each other without a gap, wherever the list is scrolled.
        assert window.drawn == items[start : start + len(window.drawn)]
        assert 5 < len(window.drawn) < 20
        assert start > 200
    assert window.drawn[-1] is items[-1]
    # The entries not drawn take as much room as they do when they are.
    assert window.scroll_max == pytest.approx(bottom, abs=2)


def test_an_open_entry_keeps_its_room_out_of_view(window: _Window) -> None:
    items = [window.add(n) for n in range(100)]
    window.frame(3)
    window.queue.cancel_all()
    window.futures[items[0]].cancel()
    window.frame(3)
    closed = window.scroll_max
    window.click(window.queue.history[0], "status")
    window.frame(2)
    opened = window.scroll_max
    assert opened > closed + 20
    window.scroll_to = opened
    window.frame(3)
    assert window.queue.history[0] not in window.drawn
    assert window.scroll_max == pytest.approx(opened, abs=2)


@pytest.mark.parametrize("ended", [True, False])
def test_the_menu_of_an_entry_shows_its_device(window: _Window, ended: bool) -> None:
    first, second = window.add(1), window.add(2)
    window.frame(3)
    if ended:
        window.queue.cancel_all()
        window.futures[first].cancel()
    window.frame(3)
    for item in (second, first):
        window.click(item, "status", _RIGHT)
        # Opening the menu neither opens the entry nor shows anything.
        assert (None, _SHOW) in window.spots and item not in window.shown
        window.click(None, _SHOW)
        assert window.shown[-1] is item
        assert (None, _SHOW) not in window.spots
    # Looked up once for each menu, not in every frame.
    assert window.asked == window.shown == [second, first]
    assert ended or window.queue.active == [first, second]


def test_the_menu_opens_on_the_buttons_and_the_open_details_too(
    window: _Window,
) -> None:
    item = window.add(1)
    window.frame(3)
    window.click(item, _CANCEL, _RIGHT)
    assert window.asked == [item] and not item.canceled_by_user
    window.futures[item].set_exception(RuntimeError("reason"))
    window.frame(3)
    # Another click elsewhere closes the menu first.
    window.click(item, "status")
    window.click(item, "status")
    window.frame(3)
    window.click(item, f"{S.PROBLEM_REPORT}##report_problem", _RIGHT)
    assert window.asked == [item, item] and window.reported == []


def test_the_menu_belongs_to_the_entry_pressed_on(window: _Window) -> None:
    first, second, third = (window.add(n) for n in (1, 2, 3))
    window.frame(3)
    window.press(second, "status", _RIGHT)
    # The list moves up before the button is let go, and again while the menu is open.
    window.futures[first].set_result(None)
    window.frame(2)
    window.release(_RIGHT)
    window.frame(2)
    window.futures[second].set_result(None)
    window.futures[third].set_result(None)
    window.frame(3)
    window.click(None, _SHOW)
    assert window.asked == window.shown == [second]


def test_a_gray_menu_item_does_nothing(window: _Window) -> None:
    item = window.add(1)
    window.why_not = "The device was deleted"
    window.frame(3)
    window.click(item, "status", _RIGHT)
    window.click(None, _SHOW)
    assert window.asked == [item] and window.shown == []


def test_a_bus_operation_without_an_entry_has_the_menu_too(window: _Window) -> None:
    window.bus_operation = ("recover", "1.0.1..1.0.20")
    window.frame(3)
    for y in range(40, 120, 10):
        imgui.get_io().add_mouse_pos_event(30, y)
        window.frame(2)
        window._mouse(True, _RIGHT)  # pyright: ignore[reportPrivateUsage]
        window.release(_RIGHT)
        window.frame(2)
        if window.asked:
            break
    assert window.asked == [None]


def test_a_right_click_below_the_entries_opens_no_menu(window: _Window) -> None:
    window.add(1)
    window.frame(3)
    imgui.get_io().add_mouse_pos_event(100, 380)
    window.frame(2)
    window._mouse(True, _RIGHT)  # pyright: ignore[reportPrivateUsage]
    window.release(_RIGHT)
    window.frame(2)
    assert window.asked == [] and (None, _SHOW) not in window.spots
