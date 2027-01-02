"""Docked "Operations" panel: running and waiting bus operations, and the ones that ended.

The Active tab lists the running operation and the queue behind it, each with a progress bar, its
current text and a cancel button. The History tab keeps ended operations until cleared. Every entry
has a collapsible status line whose details show the error, the connection and the start/end times;
a failed one can be reported from there. One that could not start shows them at once: only the panel
tells why. The context menu of an entry leads to its device in the project.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from imgui_bundle import hello_imgui, imgui

from editor_gui.plugins.project.strings import S
from editor_gui.strings import S as APP
from editor_gui.theme import status_color
from editor_gui.widgets.menu_action import MenuAction, render_menu_actions
from editor_gui.widgets.row_press import RowPress
from editor_gui.widgets.spinner import busy_bar
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.text_util import human_size
from editor_gui.widgets.tree import label_offset, row_height, tree_node
from xknxeditor.app.device_info import serial_text
from xknxeditor.app.local_time import recent_text
from xknxeditor.app.plugins.project.device_info_view import Toned
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operation_text import (
    bus_operation_text,
    operation_text,
    state_text,
)
from xknxeditor.app.plugins.project.program_queue import (
    OperationProgress,
    OperationState,
    ProgramQueue,
    QueueItem,
    answer_question,
    operation_progress,
)

if TYPE_CHECKING:
    from xknxeditor.app.plugins.connection.service import ConnectionService

# The fill of the warning triangle.
_WARNING = imgui.ImVec4(0.95, 0.75, 0.2, 1.0)

_MENU = "##operation_menu"


class ProgramQueuePanel:
    def __init__(
        self,
        *,
        get_active: Callable[[], list[QueueItem]],
        get_history: Callable[[], list[QueueItem]],
        get_progress: Callable[[QueueItem | str], OperationProgress],
        on_cancel: Callable[[QueueItem], None],
        on_cancel_all: Callable[[], None],
        on_clear_history: Callable[[], None],
        get_bus_operation: Callable[[], tuple[str, str] | None] = lambda: None,
        on_report: Callable[[QueueItem], None] = lambda _item: None,
        show_device: Callable[[QueueItem | None], MenuAction] | None = None,
    ) -> None:
        """``get_bus_operation`` is the running bus operation the queue has no entry for
        (kind and address, see ``bus_operation_text``): a restart, a scan …;
        ``get_progress`` the current progress of a queue entry or bus address; ``on_report``
        reports the problem of a failed one; ``show_device`` gives the context menu's item for
        the device of an entry (None: the bus operation without one)."""
        self._show_device = show_device
        # The entry a right click is on: in a tuple, as the bus operation is None.
        self._press = RowPress[tuple[QueueItem | None]]()
        # The item of the open context menu, looked up when it opened.
        self._menu: MenuAction | None = None
        self._on_report = on_report
        self._get_bus_operation = get_bus_operation
        self._get_active = get_active
        self._get_history = get_history
        self._get_progress = get_progress
        self._on_cancel = on_cancel
        self._on_cancel_all = on_cancel_all
        self._on_clear_history = on_clear_history
        self._select: bool | None = (
            None  # tab to bring to the front: True Active, False History
        )
        # Scroll the History tab to its newest entry.
        self._show_newest = False
        self._was_active = False
        # The user is in the History tab, which then stays where they scrolled to.
        self._in_history = False
        # The newest entry when nothing ran or waited last.
        self._newest_seen: QueueItem | None = None
        # How high each entry was when last drawn, for the ones scrolled out of view: in the
        # Active tab (True), where it has a cancel button, and in the History tab.
        self._heights: dict[bool, WeakKeyDictionary[QueueItem, float]] = {
            True: WeakKeyDictionary(),
            False: WeakKeyDictionary(),
        }
        self._heights_font_size = 0.0

    def select_active(self) -> None:
        """Bring the Active tab to the front on the next frame, or the History tab when nothing
        runs or waits by then: an operation that could not start has ended already."""
        self._select = True

    def render(self) -> None:
        self._render_tabs()
        self._render_menu()

    def _render_menu(self) -> None:
        clicked = self._press.clicked()
        if clicked is not None and self._show_device is not None:
            self._menu = self._show_device(clicked[0])
            imgui.open_popup(_MENU)
        if self._menu is None or not imgui.begin_popup(_MENU):
            self._menu = None
            return
        render_menu_actions([self._menu])
        imgui.end_popup()

    def _note_press(self, item: QueueItem | None, top: float) -> None:
        """Call after an entry was drawn from ``top`` (on the screen) to the cursor."""
        if not self._press.starts():
            return
        left = imgui.get_window_pos().x
        # As imgui's own context menus: also with a menu open.
        if imgui.is_window_hovered(
            imgui.HoveredFlags_.child_windows
            | imgui.HoveredFlags_.allow_when_blocked_by_popup
        ) and imgui.is_mouse_hovering_rect(
            imgui.ImVec2(left, top),
            imgui.ImVec2(
                left + imgui.get_window_width(), imgui.get_cursor_screen_pos().y
            ),
        ):
            self._press.hit((item,))

    def _render_tabs(self) -> None:
        # Active while operations run or wait, History once the last one has ended.
        active = bool(self._get_active()) or self._get_bus_operation() is not None
        if active != self._was_active:
            self._was_active = active
            self._select = active
            if not active and not self._in_history and self._refused_meanwhile():
                self._show_newest = True
        if self._select and not active:
            self._select = False
            self._show_newest = True
        if not active:
            self._newest_seen = next(iter(self._get_history()), None)
        if not begin_tab_bar("##operations_tabs"):
            return
        select, self._select = self._select, None
        if imgui.begin_tab_item(
            f"{S.OPERATIONS_ACTIVE}###active", None, _tab_flags(select is True)
        )[0]:
            self._in_history = False
            self._render_active()
            imgui.end_tab_item()
        if imgui.begin_tab_item(
            f"{S.OPERATIONS_HISTORY}###history", None, _tab_flags(select is False)
        )[0]:
            # On its way to the front, the other tab is drawn one frame later.
            self._in_history = select is not True
            self._render_history()
            imgui.end_tab_item()
        imgui.end_tab_bar()

    def _refused_meanwhile(self) -> bool:
        """Whether one of the operations that just ended could not start, but for those of a page
        that refreshes itself."""
        for item in self._get_history():
            if item is self._newest_seen:
                return False
            if item.not_started and not item.background:
                return True
        return False

    def _render_active(self) -> None:
        items = self._get_active()
        bus_operation = self._get_bus_operation()
        imgui.begin_disabled(not items)
        if imgui.button(S.OPERATIONS_CANCEL_ALL):
            self._on_cancel_all()
        imgui.end_disabled()
        imgui.separator()
        if not items and bus_operation is None:
            imgui.text_disabled(S.OPERATIONS_NONE)
            return
        if imgui.begin_child("##active_list"):
            if bus_operation is not None:
                self._render_bus_operation(*bus_operation)
            self._render_items(items, active=True)
        imgui.end_child()

    def _render_bus_operation(self, kind: str, address: str) -> None:
        """A running bus operation started elsewhere (a restart, a scan …): what it does and
        where, and how far it is."""
        top = imgui.get_cursor_screen_pos().y
        imgui.text(bus_operation_text(kind, address))
        self._render_progress(self._get_progress(address))
        imgui.separator()
        self._note_press(None, top)

    def _render_history(self) -> None:
        items = self._get_history()
        imgui.begin_disabled(not items)
        if imgui.button(S.OPERATIONS_CLEAR_HISTORY):
            self._on_clear_history()
        imgui.end_disabled()
        imgui.separator()
        if not items:
            imgui.text_disabled(S.OPERATIONS_NONE)
            return
        if imgui.begin_child("##history_list"):
            if self._show_newest:
                self._show_newest = False
                imgui.set_scroll_y(0.0)
            self._render_items(items, active=False)
        imgui.end_child()

    def _render_items(self, items: list[QueueItem], *, active: bool) -> None:
        """Draw the entries in view, and one more on each side for the arrow keys to move to.
        The others only take their room: the height they had when last drawn (an open entry is
        higher), or that of a closed one."""
        font_size = imgui.get_font_size()
        if font_size != self._heights_font_size:
            for known in self._heights.values():
                known.clear()
            self._heights_font_size = font_size
        heights = self._heights[active]
        closed = _closed_entry_height(active)
        top = imgui.get_scroll_y() - closed
        bottom = imgui.get_scroll_y() + imgui.get_window_height() + closed
        y = imgui.get_cursor_pos_y()
        drawn_to = y
        for item in items:
            height = heights.get(item, closed)
            if y + height < top or y > bottom:
                y += height
                continue
            if y != drawn_to:
                imgui.set_cursor_pos_y(y)
            top_on_screen = imgui.get_cursor_screen_pos().y
            self._render_item(item, active=active)
            self._note_press(item, top_on_screen)
            drawn_to = imgui.get_cursor_pos_y()
            heights[item] = drawn_to - y
            y = drawn_to
        if y != drawn_to:
            # Only an item makes the list as long as all entries.
            imgui.set_cursor_pos_y(y - imgui.get_style().item_spacing.y)
            imgui.dummy(imgui.ImVec2(0.0, 0.0))

    def _render_item(self, item: QueueItem, *, active: bool) -> None:
        imgui.push_id(str(item.operation_id))
        right = imgui.get_cursor_pos_x() + imgui.get_content_region_avail().x
        marked = item.state is OperationState.FAILED or _in_doubt(item)
        if marked:
            _warning_icon()
            imgui.same_line()
        imgui.text(
            bus_operation_text(*item.bus_operation)
            if item.bus_operation is not None
            else f"{item.address} {item.name}".strip()
        )
        if item.origin is not None:
            imgui.same_line()
            imgui.text_disabled(item.origin)
            if imgui.is_item_hovered():
                imgui.set_tooltip(S.OPERATION_STARTED_BY_MCP)
        connecting = False
        if active:
            self._render_cancel(item, right)
            if item.state is OperationState.RUNNING:
                progress = self._get_progress(item)
                connecting = progress.connecting
                self._render_progress(progress)
            _render_full_download_question(item)
            _render_serial_number_question(item)
        if item.script is not None and item.script.text:
            imgui.text_wrapped(item.script.text)
        if marked:
            imgui.push_style_color(imgui.Col_.text, _message_color(item))
        state = state_text(item, connecting)
        if item.not_started and not item.background:
            imgui.set_next_item_open(True, imgui.Cond_.once)
        # A bus operation is named in the line above already. The tree's row (its narrow arrow
        # margin); the details start where its text does.
        is_open = tree_node(
            f"{state if item.bus_operation is not None else f'{operation_text(item)}: {state}'}"
            "###status",
            imgui.TreeNodeFlags_.span_avail_width
            | imgui.TreeNodeFlags_.no_tree_push_on_open,
        )
        if marked:
            imgui.pop_style_color()
        if is_open:
            imgui.indent(label_offset())
            _render_details(item)
            if item.state is OperationState.FAILED and imgui.button(
                f"{S.PROBLEM_REPORT}##report_problem"
            ):
                self._on_report(item)
            imgui.unindent(label_offset())
        imgui.separator()
        imgui.pop_id()

    def _render_cancel(self, item: QueueItem, right: float) -> None:
        size = imgui.get_frame_height()
        imgui.same_line(max(right - size, 0.0))
        imgui.begin_disabled(item.cancel_requested)
        if imgui.button("X##cancel", imgui.ImVec2(size, size)):
            self._on_cancel(item)
        imgui.end_disabled()
        if item.can_force_stop and imgui.button(f"{S.SCRIPT_FORCE_STOP}##force_stop"):
            item.force_stop()

    def _render_progress(self, value: OperationProgress) -> None:
        bar = imgui.ImVec2(-1.0, hello_imgui.em_size(1.0))
        if value.script_percent is not None:
            imgui.progress_bar(value.script_percent / 100.0, bar, "")
        elif value.download is not None:
            progress, memory = value.download
            imgui.progress_bar(
                download_progress_fraction(progress, memory),
                bar,
                download_progress_text(progress, memory),
            )
        else:
            busy_bar("##bus_busy", bar)


def _closed_entry_height(active: bool) -> float:
    """The height of an entry with its details closed: its name (beside the cancel button when
    ``active``), its state and the separator."""
    name = (
        imgui.get_frame_height_with_spacing()
        if active
        else imgui.get_text_line_height_with_spacing()
    )
    separator = 1.0 + imgui.get_style().item_spacing.y
    return name + row_height() + separator


def _render_full_download_question(item: QueueItem) -> None:
    question = item.open_overwrite_question
    if question is None:
        return
    if item.devices_to_forget != 0:
        imgui.text_wrapped(M.download_forgets(item.devices_to_forget))
        imgui.text_wrapped(M.DOWNLOAD_ANYWAY)
    elif item.shared_serial_number_owner is not None:
        imgui.text_wrapped(
            M.SERIAL_NUMBER_ALREADY_USED.format(device=item.shared_serial_number_owner)
        )
        imgui.text_wrapped(M.DOWNLOAD_ANYWAY)
    else:
        imgui.text_wrapped(S.FULL_DOWNLOAD_DIFFERENT)
        imgui.text_wrapped(S.FULL_DOWNLOAD_QUESTION)
    if imgui.button(f"{S.BTN_YES}##full_download_yes"):
        answer_question(question, True)
    imgui.same_line()
    if imgui.button(f"{S.BTN_NO}##full_download_no"):
        answer_question(question, False)


def _render_serial_number_question(item: QueueItem) -> None:
    question = item.open_serial_number_question
    if question is None or item.serial_number_asked is None:
        return
    found, stored = item.serial_number_asked
    at_address = item.serial_number_at_address
    different = (
        S.SERIAL_NUMBER_DIFFERENT_AT_ADDRESS
        if at_address
        else S.SERIAL_NUMBER_DIFFERENT
    )
    imgui.text_wrapped(
        different.format(
            address=item.address, found=serial_text(found), stored=serial_text(stored)
        )
    )
    if item.serial_number_owner is not None:
        imgui.push_style_color(imgui.Col_.text, status_color("warning"))
        imgui.text_wrapped(
            M.SERIAL_NUMBER_ALREADY_USED.format(device=item.serial_number_owner)
        )
        imgui.pop_style_color()
    imgui.text_wrapped(
        S.SERIAL_NUMBER_QUESTION_AT_ADDRESS if at_address else S.SERIAL_NUMBER_QUESTION
    )
    if imgui.button(f"{S.BTN_YES}##serial_number_yes"):
        answer_question(question, True)
    imgui.same_line()
    if imgui.button(f"{S.BTN_NO}##serial_number_no"):
        answer_question(question, False)


def _in_doubt(item: QueueItem) -> bool:
    """It did not fail, but the device may not be as the operation should have left it."""
    return item.unconfirmed or item.canceled_while_writing


def _message_color(item: QueueItem) -> imgui.ImVec4:
    # A cancel without a hint, in the language it was ended in.
    if item.message == M.OPERATION_CANCELED_BY_USER:
        return imgui.get_style_color_vec4(imgui.Col_.text)
    return status_color("warning" if _in_doubt(item) else "error")


def _render_details(item: QueueItem) -> None:
    if item.message:
        imgui.push_style_color(imgui.Col_.text, _message_color(item))
        imgui.text_wrapped(item.message)
        imgui.pop_style_color()
    elif item.details:
        _render_result(item.details)
    else:
        imgui.text_disabled(S.OPERATION_NO_DETAILS)
    if item.origin is not None:
        imgui.text(S.OPERATION_STARTED_BY_MCP)
    if item.connection:
        imgui.text(S.OPERATION_CONNECTION.format(connection=item.connection))
    if item.started_at is not None:
        imgui.text(S.OPERATION_START.format(time=recent_text(item.started_at)))
    if item.ended_at is not None:
        imgui.text(S.OPERATION_END.format(time=recent_text(item.ended_at)))


def _render_result(sections: list[tuple[str, list[tuple[str, str]]]]) -> None:
    """Result sections, each a heading over ``- label: value`` rows."""
    flags = imgui.TableFlags_.sizing_fixed_fit | imgui.TableFlags_.no_saved_settings
    if not imgui.begin_table("##result", 2, flags):
        return
    imgui.table_setup_column("##label")
    # The rest of the width, where long values wrap.
    imgui.table_setup_column("##value", imgui.TableColumnFlags_.width_stretch)
    for title, rows in sections:
        imgui.table_next_row()
        imgui.table_next_column()
        imgui.text(title)
        for label, value in rows:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(f"- {label}:")
            imgui.table_next_column()
            tone = value.tone if isinstance(value, Toned) else None
            imgui.push_text_wrap_pos(0.0)
            if tone is None:
                imgui.text(value)
            else:
                # A value that matches the project, or one that differs from it.
                kind = "success" if tone == "ok" else "warning"
                imgui.text_colored(status_color(kind), value)
            imgui.pop_text_wrap_pos()
    imgui.end_table()
    imgui.spacing()


def _warning_icon() -> None:
    size = imgui.get_text_line_height()
    pos = imgui.get_cursor_screen_pos()
    draw = imgui.get_window_draw_list()
    color = imgui.get_color_u32(_WARNING)
    draw.add_triangle_filled(
        imgui.ImVec2(pos.x + size * 0.5, pos.y),
        imgui.ImVec2(pos.x + size, pos.y + size),
        imgui.ImVec2(pos.x, pos.y + size),
        color,
    )
    mark = imgui.calc_text_size("!")
    draw.add_text(
        imgui.ImVec2(pos.x + (size - mark.x) * 0.5, pos.y + size * 0.15),
        imgui.get_color_u32(imgui.ImVec4(0.0, 0.0, 0.0, 1.0)),
        "!",
    )
    imgui.dummy(imgui.ImVec2(size, size))


def _progress_suffix(progress: OperationProgress) -> str:
    if progress.script_percent is not None:
        return f" ({math.floor(progress.script_percent)}%)"
    if progress.download is not None:
        return f" ({download_progress_text(*progress.download)})"
    return ""


def operation_status(queue: ProgramQueue, connection: ConnectionService) -> str:
    """Keep the running operation and the next waiting device visible outside the panel."""
    current = queue.current
    busy = connection.busy_operation
    text = ""
    if current is not None:
        progress = operation_progress(connection, current)
        connecting = progress.connecting
        target = f"{current.origin or ''} {current.address or current.name}".strip()
        # Keep the state ahead of a long operation name when the status bar is clipped.
        if (
            current.cancel_requested
            or connecting
            or current.waiting_for_button
            or current.full_download_question is not None
            or current.serial_number_question is not None
        ):
            target = f"{target} {state_text(current, connecting)} —"
        text = f"{target} {operation_text(current)}".strip()
        text += _progress_suffix(progress)
    elif busy is not None:
        kind, address = busy
        if kind == "program":
            text = APP.STATUS_PROGRAMMING.format(address=address)
            text += _progress_suffix(operation_progress(connection, address))
        elif kind == "device_info":
            text = APP.STATUS_READING.format(address=address)
        else:
            text = bus_operation_text(kind, address)
    waiting = queue.next_waiting
    if waiting is not None:
        target = f"{waiting.origin or ''} {waiting.address or waiting.name}".strip()
        hint = f"{M.OPERATION_WAITING} ({queue.waiting_count}) {target}"
        return f"{text} | {hint}" if text else hint
    return text


def download_progress_text(
    progress: tuple[int, int], memory: tuple[int, int] | None
) -> str:
    """``progress`` (load controls done, total), with the octets the current control wrote of
    its memory when it writes some: "17/28, 6.2 KB/14.6 KB"."""
    text = f"{progress[0]}/{progress[1]}"
    if memory is not None and memory[1] > 0:
        text += f", {human_size(memory[0])}/{human_size(memory[1])}"
    return text


def download_progress_fraction(
    progress: tuple[int, int], memory: tuple[int, int] | None
) -> float:
    """How far a download is, 0..1: the controls done plus the written part of the current one."""
    done = float(progress[0])
    if memory is not None and memory[1] > 0:
        done += min(memory[0] / memory[1], 1.0)
    return min(done / progress[1], 1.0) if progress[1] > 0 else 0.0


def _tab_flags(selected: bool) -> int:
    return imgui.TabItemFlags_.set_selected if selected else imgui.TabItemFlags_.none
