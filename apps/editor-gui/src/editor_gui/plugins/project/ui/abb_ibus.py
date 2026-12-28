"""The ABB i-bus tab: the pages of a device the i-bus Tool knows, read from the device, and
its actions."""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Awaitable, Callable, Hashable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, checkbox_text_indent
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.number_field import number_field
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tabs import begin_tab_bar
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.abb_ibus.strings import S, label
from xknxeditor.app.plugins.project.messages import S as PROJECT
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.programming_abb_ibus import (
    GuardedOperation,
    format_value,
    ibus_device,
    keep_descriptions,
    prepare_operation,
    report_text,
    with_lamp_numbers,
)
from xknxeditor.app.settings import config_dir
from xknxeditor.proj.core.whole_file import write_whole_text
from xknxeditor.vendor.ibus import missing_descriptions, read_descriptions
from xknxeditor.vendor.ibus.bus import Programmer
from xknxeditor.vendor.ibus.model import (
    Action,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Report,
    Row,
    Table,
    Value,
    Values,
)
from xknxeditor.vendor.ibus.model import Device as IbusDevice

# Device, operation, its name, called once it has ended, whether it writes, whether it is a
# periodic refresh. Returns its entry in the queue, which tells how it ended, None when the
# device is gone.
Runner = Callable[
    [
        Device,
        Callable[[Programmer], Awaitable[object]],
        str,
        Callable[[], None],
        bool,
        bool,
    ],
    QueueItem | None,
]

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService

_REFRESH_SECONDS = 5.0
# Page, channel and item a state was read for.
_Key = tuple[str, int, ParamValue | None]
# The values of fields by their keys, None for a number that is not valid: no action that uses it
# starts.
_Entered = dict[str, ParamValue | None]
# A table of such a page.
_TableKey = tuple[str, int, ParamValue | None, str]


@dataclass
class _Pending:
    page: str
    action: Action
    row: str | None = None


@dataclass
class _Saving:
    """Saving a report: the file dialog, and what came of it."""

    dialog: file_dialogs.SaveFileDialog | None = None
    text: str = ""
    message: str = ""
    failed: bool = False


@dataclass
class _State:
    channel: int = 0
    page: str = ""
    busy: bool = False
    error: str = ""
    run: int = 0
    # The queue's entry of the last operation, until how it ended was looked at.
    operation: QueueItem | None = None
    allow_changes: bool = False
    asking_changes: bool = False
    auto_refresh: bool = False
    finished: float = 0.0
    pending: _Pending | None = None
    pages: dict[_Key, PageState] = field(default_factory=dict[_Key, PageState])
    # Changed cells not written yet, per table: row -> column -> value.
    edits: dict[_TableKey, dict[str, _Entered]] = field(
        default_factory=dict[_TableKey, dict[str, _Entered]]
    )
    # The inputs of the actions and items, per page and action.
    inputs: dict[tuple[str, str], _Entered] = field(
        default_factory=dict[tuple[str, str], _Entered]
    )
    items: _Entered = field(default_factory=dict[str, ParamValue | None])
    # What is typed into the number fields that hold no number in their range.
    typed_numbers: dict[Hashable, str] = field(default_factory=dict[Hashable, str])
    selected: dict[_TableKey, str] = field(default_factory=dict[_TableKey, str])
    # Per channel, which addresses of the DALI devices (LampNumbers) what is kept is for.
    versions: dict[int, int] = field(default_factory=dict[int, int])
    # Channels whose rows were dropped as the devices may have other addresses now.
    outdated: set[int] = field(default_factory=set[int])
    # The device lacked device descriptions when it was shown last.
    lacking: bool = False
    # A report read from the device, not offered for saving yet.
    report: Report | None = None
    saving: _Saving = field(default_factory=_Saving)


@dataclass
class _Loading:
    """Loading device descriptions: the file dialog, then the file read in a thread."""

    dialog: file_dialogs.OpenFileDialog | None = None
    reading: Future[dict[str, bytes]] | None = None
    message: str = ""
    failed: bool = False


def _in_thread[T](work: Callable[[], T]) -> Future[T]:
    future: Future[T] = Future()

    def run() -> None:
        try:
            future.set_result(work())
        except BaseException as exc:
            future.set_exception(exc)

    threading.Thread(target=run, name="ibus-descriptions", daemon=True).start()
    return future


def _not_done(operation: QueueItem, error: str) -> str:
    """Why an ended operation did not do what was asked, "" when it did. ``error`` is what the
    device answered; one refused before (Block Bus Writes, no connection) has only the queue's
    reason."""
    if operation.state is OperationState.CANCELED:
        return operation.message or PROJECT.OPERATION_CANCELED
    if operation.state is OperationState.FAILED:
        return error or operation.message or PROJECT.OPERATION_FAILED
    return error


def _wrapped(text: str, color: imgui.ImVec4) -> None:
    imgui.push_style_color(imgui.Col_.text, color)
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def _hint(text: str) -> None:
    _wrapped(text, imgui.get_style_color_vec4(imgui.Col_.text_disabled))


def value_text(value: Value, unit: str = "") -> str:
    """A value as the tab shows it."""
    return format_value(value, label, unit)


def _valid(entered: Mapping[str, ParamValue | None]) -> dict[str, ParamValue] | None:
    """``entered``, None when one of its numbers is not valid."""
    values = {key: value for key, value in entered.items() if value is not None}
    return values if len(values) == len(entered) else None


def param_widget(
    param: Param,
    value: ParamValue | None,
    widget_id: str,
    typed: dict[Hashable, str],
    typed_key: Hashable,
    *,
    width: float | None = None,
) -> ParamValue | None:
    """The input of ``param`` showing ``value``; returns the value entered, None for a whole
    number that is not in the range, which ``typed`` keeps under ``typed_key``. In a table cell
    (``width`` -1) a checkbox has no text."""
    imgui.push_id(widget_id)
    try:
        if param.kind == "bool":
            text = "##value" if width is not None else label(param.label)
            changed, checked = checkbox(text, bool(value), centred=width is None)
            return checked if changed else value
        imgui.set_next_item_width(imgui.get_font_size() * 9 if width is None else width)
        if param.kind == "int":
            return number_field(
                f"##{param.key}",
                None if value is None else int(value),
                int(param.minimum),
                int(param.maximum),
                typed,
                typed_key,
            )
        assert value is not None  # only a whole number can be refused
        if param.kind == "choice":
            values: list[ParamValue] = [c.value for c in param.choices]
            texts = [label(c.label) for c in param.choices]
            if value not in values:
                # A value the device reported that is not a choice stays as it is.
                values.append(value)
                texts.append(value_text(value))
            changed, index = combo(f"##{param.key}", values.index(value), texts)
            return values[index] if changed else value
        changed, number = imgui.input_double(f"##{param.key}", float(value))
        if not changed:
            return value
        return float(min(max(number, param.minimum), param.maximum))
    finally:
        imgui.pop_id()


def param_text(param: Param) -> str:
    """The text beside an input, with its unit."""
    text = label(param.label)
    return f"{text} ({param.unit})" if param.unit else text


def action_text(action: Action) -> str:
    """An action's button: one that asks first ends with "…"."""
    text = label(action.label)
    return f"{text}…" if action.confirm and not text.endswith("…") else text


def _param_width(param: Param) -> float:
    """The width of an input with its text."""
    text = imgui.calc_text_size(param_text(param)).x
    if param.kind == "bool":
        return checkbox_text_indent() + text
    return imgui.get_font_size() * 9 + imgui.get_style().item_spacing.x + text


@dataclass
class AbbIbusPanel:
    """One panel per project; each device keeps what was read and the changes not written."""

    _run: Runner
    _generation: Callable[[], int] = lambda: 0
    _project: ProjectService | None = None
    _clock: Callable[[], float] = time.monotonic
    _connection_open: Callable[[], bool] = lambda: True
    _project_generation: int | None = None
    _states: dict[tuple[int, str, str], _State] = field(
        default_factory=dict[tuple[int, str, str], _State]
    )
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _loading: _Loading = field(default_factory=_Loading)
    _folder: Callable[[], Path] = config_dir
    _own_lamps: LampNumbers = field(default_factory=LampNumbers)

    @property
    def _lamps(self) -> LampNumbers:
        return self._own_lamps if self._project is None else self._project.dali_lamps

    def _state(self, device: Device) -> _State:
        generation = self._generation()
        if generation != self._project_generation:
            self._states.clear()
            self._project_generation = generation
        return self._states.setdefault(
            (
                device.node_id,
                device.app.id if device.app else "",
                device.individual_address,
            ),
            _State(),
        )

    def _drop_outdated(self, device: Device, state: _State, channel: int) -> None:
        """Drop what was read, changed, selected and asked on ``channel`` when its DALI
        devices may have got other addresses since, also through MCP."""
        version = self._lamps.version(device.node_id, channel)
        if state.versions.setdefault(channel, version) == version:
            return
        state.versions[channel] = version
        pages = [k for k in state.pages if k[1] == channel]
        if (
            pages
            or any(k[1] == channel for k in (*state.edits, *state.selected))
            or (state.pending is not None and state.channel == channel)
        ):
            state.outdated.add(channel)
        for key in pages:
            del state.pages[key]
        self._forget_channel(state, channel)
        if state.channel == channel:
            state.pending = None

    def _ended(self, state: _State, run: int) -> None:
        with self._lock:
            if state.run == run:
                state.busy = False
                state.finished = self._clock()

    def start(
        self,
        device: Device,
        page: str,
        text: str,
        *,
        action: str | None = None,
        args: Mapping[str, ParamValue] | None = None,
        row: str | None = None,
        background: bool = False,
    ) -> None:
        """Read ``page`` or run one of its actions on the bus; ``background`` for a periodic
        refresh."""
        app_id = device.app.id if device.app else None
        with self._lock:
            state = self._state(device)
            if state.busy:
                return
            channel = state.channel
            applied = ""
            page_action = renumbers = resets = False
            edits: dict[str, dict[str, ParamValue]] = {}
            try:
                found = ibus_device(app_id)
                if found is None:
                    raise ValueError("Not a device of the ABB i-bus Tool")
                definition = found.page(page)
                item = (
                    None
                    if definition.item is None
                    else state.items.get(page, definition.item.default)
                )
                if definition.item is not None and item is None:
                    return
                if action is not None:
                    chosen, table = definition.action(action)
                    page_action = table is None
                    renumbers = chosen.renumbers
                    # What every page of the channel shows may change, e.g. meters reset.
                    resets = page_action and chosen.changes
                    if (
                        table is not None
                        and table.apply is not None
                        and action == table.apply.key
                    ):
                        applied = table.key
                        cells = state.edits.get((page, channel, item, applied), {})
                        for key, entered in cells.items():
                            values = _valid(entered)
                            if values is None:
                                return
                            edits[key] = values
                operation = prepare_operation(
                    app_id,
                    page,
                    channel=channel,
                    action=action,
                    args=args,
                    row=row,
                    edits=edits,
                    item=item,
                )
            except ValueError as exc:
                state.error = str(exc)
                return
            # What the user acts on was shown for these addresses.
            lamps = self._lamps
            version = state.versions.setdefault(
                channel, lamps.version(device.node_id, channel)
            )
            numbered = with_lamp_numbers(lamps, device.node_id, operation, version)
            state.busy = True
            state.error = ""
            state.operation = None
            state.run += 1
            run = state.run
            target = (
                self._generation(),
                device.node_id,
                app_id or "",
                device.individual_address,
            )
        view: _Key = (page, channel, operation.item)

        def stale() -> None:
            self._drop_outdated(device, state, channel)
            # Also when the action failed: it may have run in part.
            if renumbers:
                self._forget_channel(state, channel)
            if renumbers or resets:
                for key in [k for k in state.pages if k[1] == channel]:
                    del state.pages[key]
            if applied:
                # Some of the cells may be written, so what was read may be old.
                state.pages.pop(view, None)

        async def execute(programmer: Programmer) -> PageState | Report | None:
            try:
                result = await numbered(programmer)
            except BaseException as exc:
                with self._lock:
                    state.error = str(exc) or type(exc).__name__
                    stale()
                raise
            with self._lock:
                stale()
                if applied:
                    state.edits.pop((*view, applied), None)
                if isinstance(result, Report):
                    state.report = result
                elif result is not None:
                    if page_action:
                        # The device may now report other things under the same rows.
                        self._forget(state, view)
                    state.pages[view] = result
                    state.outdated.discard(channel)
                    self._drop_edits(state, view, result)
            return result

        try:
            state.operation = self._run(
                device,
                GuardedOperation(self._project, target, execute)
                if self._project
                else execute,
                text,
                functools.partial(self._ended, state, run),
                operation.writes,
                background,
            )
        except Exception as exc:
            with self._lock:
                state.error = str(exc)
                state.busy = False

    @staticmethod
    def _forget(state: _State, view: _Key) -> None:
        """Drop the changes not written and the selected rows of a page."""
        for store in (state.edits, state.selected):
            for key in [k for k in store if k[:3] == view]:
                del store[key]

    @staticmethod
    def _forget_channel(state: _State, channel: int) -> None:
        """Drop the changes not written and the selected rows of every page of ``channel``."""
        for store in (state.edits, state.selected):
            for key in [k for k in store if k[1] == channel]:
                del store[key]

    @staticmethod
    def _drop_edits(state: _State, view: _Key, result: PageState) -> None:
        """Changes of rows gone are not kept."""
        for key, edits in list(state.edits.items()):
            if key[:3] != view:
                continue
            rows = {row.key for row in result.rows.get(key[3], [])}
            for row in [r for r in edits if r not in rows]:
                del edits[row]
            if not edits:
                del state.edits[key]

    def render(self, device: Device, connected: bool) -> None:
        found = ibus_device(device.app.id if device.app else None)
        if found is None:
            return
        with self._lock:
            state = self._state(device)
            busy = state.busy
            if not busy and state.operation is not None:
                state.error = _not_done(state.operation, state.error)
                state.operation = None
        imgui.push_id(f"abb_ibus_{self._project_generation}_{device.node_id}")
        try:
            _hint(f"{found.product.name}: {S.NOT_VERIFIED}")
            lacking = self._descriptions(found)
            if state.lacking and not lacking:
                # What was read without the descriptions is stale now.
                with self._lock:
                    state.pages.clear()
            state.lacking = lacking
            imgui.begin_disabled(busy)
            if len(found.channels) > 1:
                _, state.channel = combo(
                    S.CHANNEL,
                    min(state.channel, len(found.channels) - 1),
                    list(found.channels),
                )
            changed, allow = checkbox(S.ALLOW_CHANGES_OPTION, state.allow_changes)
            if changed:
                if allow:
                    state.asking_changes = True
                else:
                    state.allow_changes = False
            imgui.end_disabled()
            with self._lock:
                self._drop_outdated(device, state, state.channel)
                error = state.error
                outdated = state.channel in state.outdated
            if not device.individual_address:
                _hint(S.NO_ADDRESS)
                connected = False
            elif not connected:
                _hint(S.CONNECT_FIRST)
            if error:
                _wrapped(error, status_color("error"))
            if outdated and not busy and error != S.ADDRESSES_CHANGED:
                _wrapped(S.ADDRESSES_CHANGED, status_color("warning"))
            self._save_report(device, state)
            self._ask_changes(state)
            self._confirm(device, state)
            pages = found.pages()
            if len(pages) == 1:
                state.page = pages[0].key
                self._page(device, pages[0], state, busy, connected)
            elif begin_tab_bar("##abb_ibus_pages"):
                for page in pages:
                    if imgui.begin_tab_item(f"{label(page.title)}###{page.key}")[0]:
                        state.page = page.key
                        self._page(device, page, state, busy, connected)
                        imgui.end_tab_item()
                imgui.end_tab_bar()
            self._refresh(device, state, busy, connected)
        finally:
            imgui.pop_id()

    def _descriptions(self, found: IbusDevice) -> bool:
        """Offer to load the device descriptions the device lacks; whether it lacks any."""
        self._take_descriptions()
        missing = missing_descriptions(found)
        if missing is None:
            return False
        loading = self._loading
        _wrapped(label(missing.text), status_color("warning"))
        _hint(S.DESCRIPTIONS_HINT)
        imgui.begin_disabled(loading.dialog is not None or loading.reading is not None)
        if imgui.button(S.LOAD_DESCRIPTIONS):
            loading.message = ""
            loading.dialog = file_dialogs.open_file(
                S.LOAD_DESCRIPTIONS, filters=[S.DESCRIPTION_FILES, "*.msi *.dll"]
            )
        imgui.end_disabled()
        if loading.reading is not None:
            _hint(S.READING_DESCRIPTIONS)
        elif loading.message:
            _wrapped(
                loading.message, status_color("error" if loading.failed else "info")
            )
        return True

    def _take_descriptions(self) -> None:
        """Start reading the chosen file, and load what was read."""
        loading = self._loading
        if loading.dialog is not None and loading.dialog.ready(0):
            chosen = loading.dialog.result()
            loading.dialog = None
            if chosen:
                loading.reading = _in_thread(
                    functools.partial(read_descriptions, chosen[0])
                )
        if loading.reading is None or not loading.reading.done():
            return
        reading, loading.reading = loading.reading, None
        try:
            families = keep_descriptions(reading.result(), self._folder())
        except Exception as exc:
            # Whatever a damaged file raises.
            loading.message = S.DESCRIPTIONS_FAILED.format(error=exc)
            loading.failed = True
            return
        loading.message = S.DESCRIPTIONS_NOT_FOR_DEVICE.format(
            families=", ".join(families)
        )
        loading.failed = False

    def _save_report(self, device: Device, state: _State) -> None:
        """Ask where to save a report read, and save it as text."""
        saving = state.saving
        with self._lock:
            report = state.report if saving.dialog is None else None
            if report is not None:
                state.report = None
        if report is not None:
            saving.text = report_text(
                report, label, device.name, device.individual_address
            )
            saving.message = ""
            saving.dialog = file_dialogs.save_file(
                S.SAVE_REPORT, f"{report.name}.txt", [S.TEXT_FILES, "*.txt"]
            )
        if saving.dialog is not None and saving.dialog.ready(0):
            path = saving.dialog.result()
            saving.dialog = None
            if path:
                path = file_dialogs.with_extension(path, ".txt")
                try:
                    write_whole_text(path, saving.text)
                except OSError as exc:
                    saving.message = S.REPORT_FAILED.format(error=exc)
                    saving.failed = True
                else:
                    file_dialogs.saved(path)
                    saving.message = S.REPORT_SAVED.format(path=path)
                    saving.failed = False
            saving.text = ""
        if saving.message:
            _wrapped(saving.message, status_color("error" if saving.failed else "info"))

    def _refresh(
        self, device: Device, state: _State, busy: bool, connected: bool
    ) -> None:
        # A refresh locks the fields, so what is typed then would be lost: 1 instead of 12.
        if ("item", state.page) in state.typed_numbers or (
            state.typed_numbers and imgui.is_any_item_active()
        ):
            with self._lock:
                state.finished = self._clock()
            return
        if (
            state.auto_refresh
            and state.page
            and connected
            and not busy
            and state.pending is None
            and self._clock() - state.finished >= _REFRESH_SECONDS
            # A refresh never asks for a connection to be opened.
            and self._connection_open()
        ):
            self.start(device, state.page, S.READ, background=True)

    def _ask_changes(self, state: _State) -> None:
        title = f"{S.ALLOW_CHANGES}###abb_ibus_allow"
        if state.asking_changes:
            imgui.open_popup(title)
            state.asking_changes = False
        if begin_dialog(title, width=QUESTION_WIDTH):
            imgui.text_wrapped(S.ALLOW_CHANGES_WARNING)
            clicked = dialog_buttons(S.CONTINUE, S.CANCEL)
            if clicked is not None:
                state.allow_changes = clicked == 0
                imgui.close_current_popup()
            end_dialog()

    def _confirm(self, device: Device, state: _State) -> None:
        title = f"{S.CONFIRM_TITLE}###abb_ibus_confirm"
        if closed_by_error(title):
            state.pending = None
        pending = state.pending
        if pending is not None:
            imgui.open_popup(title)
        if begin_dialog(title, width=QUESTION_WIDTH):
            if pending is None:
                # What was asked about is out of date.
                imgui.close_current_popup()
                end_dialog()
                return
            imgui.text_wrapped(label(pending.action.confirm))
            clicked = dialog_buttons(S.CONTINUE, S.CANCEL)
            if clicked is not None:
                state.pending = None
                if clicked == 0:
                    self._run_action(
                        device, state, pending.page, pending.action, pending.row
                    )
                imgui.close_current_popup()
            end_dialog()

    def _inputs(self, state: _State, page: str, action: Action) -> _Entered:
        return state.inputs.setdefault(
            (page, action.key), {p.key: p.default for p in action.params}
        )

    def _run_action(
        self, device: Device, state: _State, page: str, action: Action, row: str | None
    ) -> None:
        args = _valid(self._inputs(state, page, action))
        if args is None:
            return
        self.start(
            device, page, label(action.label), action=action.key, args=args, row=row
        )

    def _action_button(
        self,
        device: Device,
        state: _State,
        page: str,
        action: Action,
        row: str | None,
        enabled: bool,
    ) -> None:
        imgui.push_id(action.key)
        inputs = self._inputs(state, page, action)
        for index, param in enumerate(action.params):
            if index:
                same_line_if_fits(_param_width(param))
            inputs[param.key] = param_widget(
                param,
                inputs[param.key],
                param.key,
                state.typed_numbers,
                ("input", page, action.key, param.key),
            )
            if param.kind != "bool":
                text = param_text(param)
                same_line_if_fits(imgui.calc_text_size(text).x)
                imgui.text(text)
        text = action_text(action)
        if action.params:
            same_line_if_fits(button_width(text))
        allowed = (
            enabled
            and (state.allow_changes or not action.changes)
            and _valid(inputs) is not None
        )
        imgui.begin_disabled(not allowed)
        if imgui.button(text) and allowed:
            if action.confirm:
                state.pending = _Pending(page, action, row)
            else:
                self._run_action(device, state, page, action, row)
        imgui.end_disabled()
        imgui.pop_id()

    @staticmethod
    def _item_refused(page: Page, state: _State) -> bool:
        return page.item is not None and state.items.get(page.key, 0) is None

    def _page(
        self,
        device: Device,
        page: Page,
        state: _State,
        busy: bool,
        connected: bool,
    ) -> None:
        imgui.push_id(page.key)
        imgui.begin_disabled(busy or not connected)
        if page.item is not None:
            value = state.items.get(page.key, page.item.default)
            state.items[page.key] = param_widget(
                page.item, value, "item", state.typed_numbers, ("item", page.key)
            )
            imgui.same_line()
            imgui.text(label(page.item.label))
        imgui.begin_disabled(self._item_refused(page, state))
        if imgui.button(S.READ):
            self.start(device, page.key, S.READ)
        imgui.end_disabled()
        same_line_if_fits(button_width(S.AUTO_REFRESH) + imgui.get_frame_height())
        _, state.auto_refresh = checkbox(
            S.AUTO_REFRESH, state.auto_refresh, centred=True
        )
        imgui.end_disabled()
        if self._item_refused(page, state):
            # Nothing is shown for it, and nothing can be done with it.
            imgui.pop_id()
            return
        with self._lock:
            item = state.items.get(page.key, page.item.default) if page.item else None
            view: _Key = (page.key, state.channel, item)
            current = state.pages.get(view)
        if current is None:
            _hint(S.READ_FIRST)
        else:
            for note in current.notes:
                _wrapped(label(note.text), status_color("warning"))
            for block in page.blocks:
                imgui.separator_text(label(block.title))
                if isinstance(block, Values):
                    self._values(block, current)
                else:
                    self._table(device, view, block, current, state, busy, connected)
        if page.actions:
            imgui.separator()
            for action in page.actions:
                self._action_button(
                    device, state, page.key, action, None, not busy and connected
                )
        imgui.pop_id()

    def _values(self, block: Values, current: PageState) -> None:
        values = current.values.get(block.key, {})
        flags = imgui.TableFlags_.borders | imgui.TableFlags_.row_bg
        if not begin_data_table(block.key, 2, flags):
            return
        for item in block.fields:
            if item.key not in values:
                continue
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(label(item.label))
            imgui.table_next_column()
            imgui.text(value_text(values[item.key], item.unit))
        imgui.end_table()

    def _table(
        self,
        device: Device,
        view: _Key,
        table: Table,
        current: PageState,
        state: _State,
        busy: bool,
        connected: bool,
    ) -> None:
        rows = current.rows.get(table.key, [])
        page = view[0]
        key: _TableKey = (*view, table.key)
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        line = imgui.get_frame_height_with_spacing()
        height = min(
            line * (len(rows) + 2),
            max(line * 4, imgui.get_content_region_avail().y * 0.55),
        )
        imgui.push_id(table.key)
        if begin_data_table(
            "rows", len(table.columns) + 1, flags, imgui.ImVec2(0, height)
        ):
            imgui.table_setup_column("#")
            for column in table.columns:
                imgui.table_setup_column(
                    label(column.label) + (f" ({column.unit})" if column.unit else "")
                )
            data_table_headers()
            with self._lock:
                edits = state.edits.setdefault(key, {})
            for row in rows:
                self._row(table, row, edits, state, key, busy)
            with self._lock:
                if not edits:
                    state.edits.pop(key, None)
            imgui.end_table()
        selected = state.selected.get(key)
        enabled = not busy and connected
        if table.actions:
            row = next((r for r in rows if r.key == selected), None)
            if row is None:
                _hint(S.SELECT_ROW)
            else:
                imgui.text(S.SELECTED_ROW.format(row=value_text(row.label)))
            for action in table.actions:
                self._action_button(
                    device,
                    state,
                    page,
                    action,
                    selected,
                    enabled and row is not None,
                )
        if table.apply is not None:
            with self._lock:
                edited = state.edits.get(key, {})
                changed = bool(edited)
                valid = all(_valid(cells) is not None for cells in edited.values())
            self._action_button(
                device, state, page, table.apply, None, enabled and changed and valid
            )
            same_line_if_fits(button_width(S.DISCARD_CHANGES))
            imgui.begin_disabled(not changed or busy)
            if imgui.button(S.DISCARD_CHANGES):
                with self._lock:
                    state.edits.pop(key, None)
            imgui.end_disabled()
        imgui.pop_id()

    def _row(
        self,
        table: Table,
        row: Row,
        edits: dict[str, _Entered],
        state: _State,
        key: _TableKey,
        busy: bool,
    ) -> None:
        imgui.push_id(row.key)
        imgui.table_next_row()
        imgui.table_next_column()
        if imgui.selectable(value_text(row.label), state.selected.get(key) == row.key)[
            0
        ]:
            state.selected[key] = row.key
        for column in table.columns:
            imgui.table_next_column()
            value = row.cells.get(column.key)
            if column.edit is None or value is None or isinstance(value, str | Label):
                imgui.text(value_text(value))
                continue
            with self._lock:
                shown = edits.get(row.key, {}).get(column.key, value)
            imgui.begin_disabled(busy or not state.allow_changes)
            entered = param_widget(
                column.edit,
                shown,
                column.key,
                state.typed_numbers,
                ("cell", *key, row.key, column.key),
                width=-1,
            )
            imgui.end_disabled()
            if entered != shown:
                with self._lock:
                    cells = edits.setdefault(row.key, {})
                    if entered == value:
                        cells.pop(column.key, None)
                        if not cells:
                            edits.pop(row.key, None)
                    else:
                        cells[column.key] = entered
        imgui.pop_id()
