"""Docked "Operations" panel: running and waiting bus operations, and the ones that ended.

The Active tab lists the running operation and the queue behind it, each with a progress bar, its
current text and a cancel button. The History tab keeps ended operations until cleared. Every entry
has a collapsible status line whose details show the error, the connection and the start/end times.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import TYPE_CHECKING

from imgui_bundle import hello_imgui, imgui

from editor_gui.device_info import serial_text
from editor_gui.local_time import recent_text
from editor_gui.plugins.project.abb_ibus.strings import S as IBUS
from editor_gui.plugins.project.device_info_view import Toned
from editor_gui.plugins.project.program_queue import (
    OperationState,
    ProgramQueue,
    QueueItem,
)
from editor_gui.plugins.project.strings import S
from editor_gui.strings import S as APP
from editor_gui.theme import status_color
from editor_gui.widgets.spinner import busy_bar
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.text_util import human_size
from editor_gui.widgets.tree import label_offset, tree_node
from xknxeditor.download.scope import DownloadScope

if TYPE_CHECKING:
    from editor_gui.plugins.connection.service import ConnectionService

# The fill of the warning triangle.
_WARNING = imgui.ImVec4(0.95, 0.75, 0.2, 1.0)


class ProgramQueuePanel:
    def __init__(
        self,
        *,
        get_active: Callable[[], list[QueueItem]],
        get_history: Callable[[], list[QueueItem]],
        get_progress: Callable[[str], tuple[int, int] | None],
        on_cancel: Callable[[QueueItem], None],
        on_cancel_all: Callable[[], None],
        on_clear_history: Callable[[], None],
        get_bus_operation: Callable[[], tuple[str, str] | None] = lambda: None,
        is_connecting: Callable[[QueueItem], bool] = lambda _item: False,
        get_memory_progress: Callable[[], tuple[int, int] | None] = lambda: None,
    ) -> None:
        """``get_bus_operation`` is the running bus operation the queue has no entry for
        (kind and address, see ``bus_operation_text``): a restart, a scan …;
        ``is_connecting`` whether an operation still waits for the connection opened for it;
        ``get_memory_progress`` the octets the running load control wrote of its memory."""
        self._get_memory_progress = get_memory_progress
        self._get_bus_operation = get_bus_operation
        self._is_connecting = is_connecting
        self._get_active = get_active
        self._get_history = get_history
        self._get_progress = get_progress
        self._on_cancel = on_cancel
        self._on_cancel_all = on_cancel_all
        self._on_clear_history = on_clear_history
        self._select: bool | None = (
            None  # tab to bring to the front: True Active, False History
        )
        self._was_active = False

    def select_active(self) -> None:
        """Bring the Active tab to the front on the next frame."""
        self._select = True

    def render(self) -> None:
        # Active while operations run or wait, History once the last one has ended.
        active = bool(self._get_active()) or self._get_bus_operation() is not None
        if active != self._was_active:
            self._was_active = active
            self._select = active
        if not begin_tab_bar("##operations_tabs"):
            return
        select, self._select = self._select, None
        if imgui.begin_tab_item(
            f"{S.OPERATIONS_ACTIVE}###active", None, _tab_flags(select is True)
        )[0]:
            self._render_active()
            imgui.end_tab_item()
        if imgui.begin_tab_item(
            f"{S.OPERATIONS_HISTORY}###history", None, _tab_flags(select is False)
        )[0]:
            self._render_history()
            imgui.end_tab_item()
        imgui.end_tab_bar()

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
            for item in items:
                self._render_item(item, active=True)
        imgui.end_child()

    def _render_bus_operation(self, kind: str, address: str) -> None:
        """A running bus operation started elsewhere (a restart, a scan …): what it does and
        where, and how far it is."""
        imgui.text(bus_operation_text(kind, address))
        bar = imgui.ImVec2(-1.0, hello_imgui.em_size(1.0))
        self._render_bus_progress(self._get_progress(address), bar)
        imgui.separator()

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
            for item in items:
                self._render_item(item, active=False)
        imgui.end_child()

    def _render_item(self, item: QueueItem, *, active: bool) -> None:
        imgui.push_id(str(id(item)))
        right = imgui.get_cursor_pos_x() + imgui.get_content_region_avail().x
        if item.state is OperationState.FAILED:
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
        if active:
            self._render_cancel(item, right)
            if item.state is OperationState.RUNNING:
                self._render_progress(item)
            _render_full_download_question(item)
            _render_serial_number_question(item)
        if item.script is not None and item.script.text:
            imgui.text_wrapped(item.script.text)
        failed = item.state is OperationState.FAILED
        if failed:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
        state = state_text(item, self._is_connecting(item))
        # A bus operation is named in the line above already. The tree's row (its narrow arrow
        # margin); the details start where its text does.
        is_open = tree_node(
            f"{state if item.bus_operation is not None else f'{operation_text(item)}: {state}'}"
            "###status",
            imgui.TreeNodeFlags_.span_avail_width
            | imgui.TreeNodeFlags_.no_tree_push_on_open,
        )
        if failed:
            imgui.pop_style_color()
        if is_open:
            imgui.indent(label_offset())
            _render_details(item)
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

    def _render_progress(self, item: QueueItem) -> None:
        bar = imgui.ImVec2(-1.0, hello_imgui.em_size(1.0))
        run = item.script
        if run is not None:
            if run.progress is not None:
                frac = _script_progress_fraction(run.progress)
                imgui.progress_bar(frac, bar, "")
            else:
                busy_bar("##script_busy", bar)
            return
        # While it waits for its connection, the bus progress is not its own.
        progress = (
            None if self._is_connecting(item) else self._get_progress(item.address)
        )
        self._render_bus_progress(progress, bar)

    def _render_bus_progress(
        self, progress: tuple[int, int] | None, bar: imgui.ImVec2
    ) -> None:
        """The load controls done, moving on while the current one writes memory."""
        if progress is not None and progress[1] > 0:
            memory = self._get_memory_progress()
            imgui.progress_bar(
                download_progress_fraction(progress, memory),
                bar,
                download_progress_text(progress, memory),
            )
        else:
            busy_bar("##bus_busy", bar)


def _render_full_download_question(item: QueueItem) -> None:
    question = item.full_download_question
    if question is None or question.done():
        return
    imgui.text_wrapped(S.FULL_DOWNLOAD_DIFFERENT)
    imgui.text_wrapped(S.FULL_DOWNLOAD_QUESTION)
    if imgui.button(f"{S.BTN_YES}##full_download_yes"):
        question.set_result(True)
    imgui.same_line()
    if imgui.button(f"{S.BTN_NO}##full_download_no"):
        question.set_result(False)


def _render_serial_number_question(item: QueueItem) -> None:
    question = item.serial_number_question
    if question is None or question.done() or item.serial_number_asked is None:
        return
    found, stored = item.serial_number_asked
    imgui.text_wrapped(
        S.SERIAL_NUMBER_DIFFERENT.format(
            found=serial_text(found), stored=serial_text(stored)
        )
    )
    imgui.text_wrapped(S.SERIAL_NUMBER_QUESTION)
    if imgui.button(f"{S.BTN_YES}##serial_number_yes"):
        question.set_result(True)
    imgui.same_line()
    if imgui.button(f"{S.BTN_NO}##serial_number_no"):
        question.set_result(False)


def _render_details(item: QueueItem) -> None:
    if item.message:
        imgui.push_style_color(imgui.Col_.text, status_color("error"))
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
            if tone is None:
                imgui.text(value)
            else:
                # A value that matches the project, or one that differs from it.
                kind = "success" if tone == "ok" else "warning"
                imgui.text_colored(status_color(kind), value)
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


# The bus operations the queue has no entry for, by kind (see ConnectionService.begin_operation).
def _bus_operation_names() -> dict[str, str]:
    return {
        "test": S.BTN_EVAL_DEVICE,
        "restart": S.BTN_RESTART_DEVICE,
        "reset": S.RESET_POPUP_TITLE,
        "dali": S.EDITOR_TAB_DALI,
        "gira_dali": S.EDITOR_TAB_GIRA_DALI,
        "siemens_dali": S.EDITOR_TAB_SIEMENS_DALI,
        "abb_ibus": IBUS.TAB,
        "siemens_dca": S.PLUGIN_PARAMS_PROGRAM_DCA,
        "read_memory": S.MEMORY_READ,
        "read_plugin_memory": S.MEMORY_READ,
        "recover": S.OPERATION_RECOVER,
        "scan_progmode": S.OPERATION_PROGRAMMING_MODE,
    }


# Addresses that only name a step of an operation, not where it runs.
_STEPS = frozenset({"broadcast", "read-back", "verify"})


def _script_progress_fraction(percent: float) -> float:
    return min(max(percent / 100.0, 0.0), 1.0)


def download_progress_for(
    connection: ConnectionService, address: str
) -> tuple[int, int] | None:
    """Match the displayed target across bus hand-offs when its address is known."""
    return (
        connection.busy_progress_for(address) if address else connection.busy_progress
    )


def operation_status(queue: ProgramQueue, connection: ConnectionService) -> str:
    """Keep the running operation and the next waiting device visible outside the panel."""
    current = queue.current
    busy = connection.busy_operation
    text = ""
    if current is not None:
        connecting = connection.waiting_for_connection(current.future)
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
        if current.script is not None:
            progress_percent = current.script.progress
            if (
                not connecting
                and progress_percent is not None
                and math.isfinite(progress_percent)
            ):
                percent = math.floor(progress_percent)
                text += f" ({_script_progress_fraction(percent):.0%})"
        elif (
            not connecting
            and (progress := download_progress_for(connection, current.address))
            is not None
        ):
            text += f" ({download_progress_text(progress, connection.busy_memory_progress)})"
    elif busy is not None:
        kind, address = busy
        if kind == "program":
            text = APP.STATUS_PROGRAMMING.format(address=address)
            if (progress := download_progress_for(connection, address)) is not None:
                text += f" ({download_progress_text(progress, connection.busy_memory_progress)})"
        elif kind == "device_info":
            text = APP.STATUS_READING.format(address=address)
        else:
            text = bus_operation_text(kind, address)
    waiting = queue.next_waiting
    if waiting is not None:
        target = f"{waiting.origin or ''} {waiting.address or waiting.name}".strip()
        hint = f"{S.OPERATION_WAITING} ({queue.waiting_count}) {target}"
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


def bus_operation_text(kind: str, address: str) -> str:
    """A running bus operation as the Operations panel and the status bar name it: what it does
    and where ("Recover Project from Bus 1.0.1..1.0.20")."""
    name = _bus_operation_names().get(kind, kind)
    return f"{name} {address}".strip() if address not in _STEPS else name


def _tab_flags(selected: bool) -> int:
    return imgui.TabItemFlags_.set_selected if selected else imgui.TabItemFlags_.none


def operation_text(item: QueueItem) -> str:
    """What an operation of the queue does, as its entry names it ("Download (Parameters)")."""
    if item.bus_operation is not None:
        return bus_operation_text(*item.bus_operation)
    if item.script is not None:
        return S.SCRIPT_OPERATION
    if item.action is not None:
        return item.action.text
    if item.device_info is not None:
        return S.DEVICE_INFO_GROUPS if item.device_info else S.DEVICE_INFO
    if item.test:
        return f"{S.BTN_EVAL_DEVICE} ({scope_label(item.scope)})"
    if item.scope is DownloadScope.INDIVIDUAL_ADDRESS and item.serial_number:
        return f"{S.OPERATION_DOWNLOAD} ({S.SCOPE_INDIVIDUAL_ADDRESS_SERIAL})"
    return f"{S.OPERATION_DOWNLOAD} ({scope_label(item.scope)})"


def state_text(item: QueueItem, connecting: bool = False) -> str:
    """How far an operation of the queue is, as its entry shows it ("Waiting", "Downloading" …);
    ``connecting`` while it waits for the connection opened for it."""
    match item.state:
        case OperationState.WAITING:
            return S.OPERATION_WAITING
        case OperationState.RUNNING:
            if item.canceled_by_user:
                return S.SCRIPT_CANCELING
            if connecting:
                return S.OPERATION_CONNECTING
            if item.device_info is not None or item.test:
                return S.OPERATION_READING
            if item.action is not None:
                return S.OPERATION_RUNNING
            if item.script is None:
                if item.waiting_for_button:
                    return S.OPERATION_PRESS_PROGRAMMING_BUTTON
                if (
                    item.full_download_question is not None
                    or item.serial_number_question is not None
                ):
                    return S.OPERATION_CONFIRM
                return S.OPERATION_DOWNLOADING
            return S.SCRIPT_CANCELING if item.script.canceled else S.SCRIPT_RUNNING
        case OperationState.FINISHED:
            return S.OPERATION_FINISHED
        case OperationState.CANCELED:
            return S.OPERATION_CANCELED
        case OperationState.FAILED:
            return S.OPERATION_FAILED


def scope_label(scope: DownloadScope | None) -> str:
    """The scope as the operations list shows it, e.g. "Parameters"."""
    match scope:
        case DownloadScope.PARTIAL:
            return S.SCOPE_PARTIAL
        case DownloadScope.PARAMETERS:
            return S.SCOPE_PARAMETERS
        case DownloadScope.GROUP_COMMUNICATION:
            return S.SCOPE_GROUP_COMMUNICATION
        case DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION:
            return f"{S.SCOPE_PARAMETERS}, {S.SCOPE_GROUP_COMMUNICATION}"
        case DownloadScope.APPLICATION:
            return S.SCOPE_APPLICATION
        case DownloadScope.UNLOAD:
            return S.SCOPE_UNLOAD
        case DownloadScope.UNLOAD_ALL:
            return S.SCOPE_UNLOAD_ALL
        case DownloadScope.INDIVIDUAL_ADDRESS:
            return S.SCOPE_INDIVIDUAL_ADDRESS
        case DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS:
            return S.SCOPE_OVERWRITE_INDIVIDUAL_ADDRESS
        case _:
            return S.SCOPE_FULL
