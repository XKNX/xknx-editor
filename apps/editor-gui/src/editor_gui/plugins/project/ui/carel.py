"""The Carel tab of the device editor: the Modbus-KNX gateway's general settings, its datapoints
and its string tables, changed through the project service's ``carel_*`` operations."""

from __future__ import annotations

from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import structlog
from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs
from editor_gui.plugins.project.ui.refused_edit import refused
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import radio_button
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.dpt_select import dpt_combo
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.flow import button_width, same_line_if_fits, text_width
from editor_gui.widgets.number_field import (
    number_in_range,
    range_text,
    show_range,
)
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
    text_table_height,
)
from editor_gui.widgets.tabs import begin_tab_bar
from xknxeditor.app.plugins.project.carel.strings import S
from xknxeditor.app.plugins.project.service_mixins.carel import (
    CarelConfirmation,
    knx_type_token,
)
from xknxeditor.vendor.carel import gateway, rules
from xknxeditor.vendor.carel.files import CROSSTABLES, parse_2cf, read_variable_files

if TYPE_CHECKING:
    from editor_gui.file_dialogs import OpenFileDialog
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.service_mixins.carel import CarelState
    from xknxeditor.vendor.carel.blob import Variable
    from xknxeditor.vendor.carel.gateway import DataPoint

_log = structlog.get_logger(__name__)

# A change of the service, told whether the user confirmed it, and what follows its result.
Change = Callable[[bool], object]
After = Callable[[object], None]

_MAINS = frozenset(rules.main_type(t) for t in rules.KNX_TYPES)
# The type list without master data: the main types only.
_MAIN_NAMES = {f"DPT-{main}": "" for main in sorted(_MAINS)}
_LIST_ROWS = 10
_TABLE_FLAGS = (
    imgui.TableFlags_.borders_inner_h
    | imgui.TableFlags_.row_bg
    | imgui.TableFlags_.resizable
)


@dataclass
class _Question:
    question: CarelConfirmation
    change: Change
    after: After | None


@dataclass
class _State:
    selected: int | None = None  # the datapoint's object number
    # The number of datapoints and the selected one, as last seen: a change elsewhere can
    # move it to another object.
    seen: tuple[int, DataPoint] | None = None
    scroll: bool = False
    table: int = 0
    error: str = ""
    notice: str = ""
    # The text of a field while it is edited, by field.
    buffers: dict[str, str] = field(default_factory=dict[str, str])
    question: _Question | None = None
    open_question: bool = False
    # The project's revision the question was asked in: another change drops it.
    question_revision: int = 0
    # A variable file and its translations waiting for the crosstable.
    files: tuple[bytes, bytes | None] | None = None
    crosstable: int = 1
    open_crosstable: bool = False
    open_add: bool = False
    # The variable chosen in the Add dialog, with its index in the imported file.
    add_choice: tuple[int, Variable] | None = None
    # The Modbus slave address as typed, while it is refused, and the one stored meanwhile.
    refused_address: tuple[str, int] | None = None


def clamped(text: str, low: int, high: int) -> int | None:
    """A number as typed, kept within its limits; None for text that is no whole number."""
    try:
        value = int(text.strip())
    except ValueError:
        return None
    return min(max(value, low), high)


def _content(point: DataPoint) -> DataPoint:
    """``point`` without what changes when it moves to another object."""
    return replace(point, number=0, skip=0, next_object=0)


def _variable_of(point: DataPoint) -> tuple[object, ...]:
    """What the user cannot change in a datapoint."""
    p = point
    return p.varname, p.modbus, p.access, p.address_read, p.address_write, p.dimension


def _select(state: _State, points: Sequence[DataPoint], number: int | None) -> None:
    point = next((p for p in points if p.number == number), None)
    state.selected = None if point is None else number
    state.seen = None if point is None else (len(points), _content(point))
    state.buffers.clear()


def _follow_selected(state: _State, points: Sequence[DataPoint]) -> None:
    """Keep the selection on its datapoint when a change elsewhere (undo, another client)
    moved it to another object; none is selected when it is gone."""
    if state.seen is None:
        return
    count, seen = state.seen
    here = next((p for p in points if p.number == state.selected), None)
    # Another content on the same object is an edit only when the variable is still the same and
    # no datapoint came or went.
    edited = (
        here is not None
        and count == len(points)
        and _variable_of(here) == _variable_of(seen)
    )
    if here is None or not (edited or _content(here) == seen):
        moved = [p for p in points if _content(p) == seen]
        if not moved:
            _select(state, points, None)
            return
        selected = state.selected or 0
        here = min(moved, key=lambda p: abs(p.number - selected))
        state.selected = here.number
        state.scroll = True
    state.seen = (len(points), _content(here))


def _pick(texts: dict[int, str], index: int) -> str:
    return texts.get(index, str(index))


def _table_name(table: gateway.StringTable) -> str:
    return table.name.strip() or S.table(table.index + 1)


@contextmanager
def _form(str_id: str) -> Generator[bool]:
    """A table of labels and their fields; each row starts with :func:`_label`."""
    opened = imgui.begin_table(str_id, 2, imgui.TableFlags_.sizing_stretch_prop)
    if opened:
        imgui.table_setup_column("##label", imgui.TableColumnFlags_.width_stretch, 2.0)
        imgui.table_setup_column("##field", imgui.TableColumnFlags_.width_stretch, 3.0)
    try:
        yield opened
    finally:
        if opened:
            imgui.end_table()


def _label(text: str) -> None:
    imgui.table_next_row()
    imgui.table_next_column()
    imgui.align_text_to_frame_padding()
    imgui.text_wrapped(text)
    imgui.table_next_column()
    imgui.set_next_item_width(-1)


def _read_only(text: str) -> None:
    imgui.align_text_to_frame_padding()
    imgui.text_disabled(text)


def _choice(
    widget_id: str,
    current: int,
    items: list[tuple[int, str]],
    commit: Callable[[int], None],
) -> None:
    values = [value for value, _text in items]
    changed, index = combo(
        f"##{widget_id}",
        values.index(current) if current in values else -1,
        [text for _value, text in items],
    )
    if changed:
        commit(values[index])


class CarelPanel:
    def __init__(self) -> None:
        self._states: dict[int, _State] = {}
        self._generation: int | None = None
        self._open: OpenFileDialog | None = None
        # The project generation and device the file dialog is for.
        self._file_target: tuple[int, int] | None = None
        # The Add dialog's filter, kept between openings, and the device it is open for.
        self._add_filter = ""
        self._add_device: int | None = None
        # The project and device shown: the fields of another one are other fields, so what is
        # being typed does not go there.
        self._scope = ""

    def render(
        self, device: Device, project: ProjectService, dpt_names: Mapping[str, str]
    ) -> None:
        if self._generation != project.generation:
            self._states.clear()
            self._generation = project.generation
            self._add_device = None
        self._scope = f"{project.generation}_{device.node_id}"
        self._poll(project)
        state = self._states.setdefault(device.node_id, _State())
        try:
            carel = project.carel(device.node_id)
        except ValueError as exc:
            imgui.text_wrapped(str(exc))
            return
        _follow_selected(state, carel.datapoints)
        imgui.push_id("carel")
        try:
            if state.error:
                imgui.push_style_color(imgui.Col_.text, status_color("error"))
                imgui.text_wrapped(state.error)
                imgui.pop_style_color()
            elif state.notice:
                imgui.text_wrapped(state.notice)
            if begin_tab_bar("##carel_tabs"):
                if imgui.begin_tab_item(f"{S.TAB_GENERAL}###general")[0]:
                    imgui.push_id(self._scope)
                    self._general(state, device, project, carel)
                    imgui.pop_id()
                    imgui.end_tab_item()
                if imgui.begin_tab_item(f"{S.TAB_DATAPOINTS}###datapoints")[0]:
                    self._datapoints(state, device, project, carel, dpt_names)
                    imgui.end_tab_item()
                if imgui.begin_tab_item(f"{S.TAB_STRING_TABLES}###tables")[0]:
                    self._tables(state, device, project, carel)
                    imgui.end_tab_item()
                imgui.end_tab_bar()
            self._crosstable_dialog(state, device, project)
            self._add_dialog(state, device, project, carel)
            if state.open_question:
                state.question_revision = project.revision
            elif state.question and state.question_revision != project.revision:
                state.question = None
            self._question_dialog(state)
        finally:
            imgui.pop_id()

    # -- changes ---------------------------------------------------------------------------

    @staticmethod
    def _run(
        state: _State,
        change: Change,
        after: After | None = None,
        *,
        confirmed: bool = False,
    ) -> None:
        """Run a change; a question it asks is put to the user, and it runs again when the
        user agrees. Its refusal or failure is shown."""
        try:
            result = change(confirmed)
        except CarelConfirmation as question:
            state.question = _Question(question, change, after)
            state.open_question = True
            return
        except ValueError as exc:
            state.error = refused(str(exc))
            return
        except Exception as exc:
            _log.exception("carel_change_failed")
            state.error = refused(str(exc) or type(exc).__name__)
            return
        state.error = ""
        state.notice = ""
        if after is not None:
            after(result)

    def _text_field(
        self, state: _State, key: str, value: str, commit: Callable[[str], None]
    ) -> None:
        """A field that changes ``value`` when it is left (or on Enter) after an edit."""
        before = state.buffers.get(key, value)
        _, text = imgui.input_text(f"##{key}", before)
        state.buffers[key] = text
        if finished_edit(before, text) and text != value:
            commit(text)
        if not imgui.is_item_active():
            state.buffers.pop(key, None)

    def _int_field(
        self,
        state: _State,
        key: str,
        value: int,
        limits: tuple[int, int],
        commit: Callable[[int], None],
    ) -> None:
        low, high = limits

        def typed(text: str) -> None:
            number = clamped(text, low, high)
            if number is not None:
                commit(number)

        self._text_field(state, key, str(value), typed)

    def _slave_address(
        self, state: _State, value: int, commit: Callable[[int], None]
    ) -> None:
        """The address that chooses the controller: one out of range is not changed to another
        one, but stays as typed with the range beside it."""
        key = gateway.SLAVE_ADDRESS
        low, high = gateway.GENERAL_LIMITS[key]

        def typed(text: str) -> None:
            number = number_in_range(text, low, high)
            state.refused_address = (text, value) if number is None else None
            if number is not None and number != value:
                commit(number)

        if state.refused_address is not None and state.refused_address[1] != value:
            # Changed elsewhere since, e.g. by an undo.
            state.refused_address = None
        shown = (
            str(value) if state.refused_address is None else state.refused_address[0]
        )
        beside = state.refused_address is not None
        if beside:
            # Room for the range in the same line: a line more would move what is below, just
            # when it is clicked.
            width = (
                imgui.get_content_region_avail().x
                - imgui.get_style().item_spacing.x
                - text_width(range_text(low, high))
                - 1.0
            )
            if width >= imgui.get_font_size() * 3:
                imgui.set_next_item_width(width)
        self._text_field(state, key, shown, typed)
        if state.refused_address is not None:
            refused(range_text(low, high))
            if beside:
                show_range(low, high)

    # -- general settings ----------------------------------------------------------------

    def _general(
        self, state: _State, device: Device, project: ProjectService, carel: CarelState
    ) -> None:
        general = carel.general
        node_id = device.node_id

        def set_general(k: str, value: int) -> None:
            self._run(state, lambda _c: project.carel_set_general(node_id, k, value))

        def int_row(label: str, k: str, value: int) -> None:
            _label(label)
            self._int_field(
                state, k, value, gateway.GENERAL_LIMITS[k], partial(set_general, k)
            )

        imgui.separator_text(S.MODBUS_SETTINGS)
        with _form("modbus") as shown:
            if shown:
                _label(S.SLAVE_ADDRESS)
                self._slave_address(
                    state,
                    general.slave_address,
                    partial(set_general, gateway.SLAVE_ADDRESS),
                )
                _label(S.BAUD)
                _choice(
                    "baud",
                    general.baud,
                    [(rate, S.baud_rate(rate * 100)) for rate in gateway.BAUD_RATES],
                    partial(set_general, gateway.BAUD),
                )
                int_row(S.MAX_COILS, gateway.MAX_COILS, general.max_coils)
                int_row(S.MAX_REGISTERS, gateway.MAX_REGISTERS, general.max_registers)
                if 1 <= general.crosstable <= len(CROSSTABLES):
                    _label(S.CROSSTABLE)
                    imgui.text_wrapped(CROSSTABLES[general.crosstable - 1][3])
        imgui.separator_text(S.KNX_SETTINGS)
        with _form("knx") as shown:
            if shown:
                int_row(
                    S.TRANSMISSION_DELAY,
                    gateway.TRANSMISSION_DELAY,
                    general.transmission_delay,
                )
                int_row(
                    S.TELEGRAMS_PER_SECOND,
                    gateway.TELEGRAMS_PER_SECOND,
                    general.telegrams_per_second,
                )
        imgui.spacing()
        if imgui.button(S.IMPORT):
            self._file_target = (project.generation, node_id)
            self._open = file_dialogs.open_file(
                S.IMPORT,
                filters=[S.IMPORT_FILTER, "*.2cf *.2ct"],
                options=pfd.opt.multiselect,
            )

    def _poll(self, project: ProjectService) -> None:
        """Take the files chosen in the file dialog when they are there."""
        dialog = self._open
        if dialog is None or not dialog.ready():
            return
        paths = dialog.result()
        self._open = None
        target, self._file_target = self._file_target, None
        if not paths or target is None or target[0] != project.generation:
            return
        node_id = target[1]
        state = self._states.setdefault(node_id, _State())
        try:
            files = read_variable_files([Path(p) for p in paths])
            asks = parse_2cf(files[0]).asks_crosstable
        except (OSError, ValueError) as exc:
            state.error = S.FILE_UNREADABLE.format(error=exc)
            return
        if asks:
            state.files = files
            state.crosstable = 1
            state.open_crosstable = True
        else:
            self._import(state, project, node_id, files, None)

    def _import(
        self,
        state: _State,
        project: ProjectService,
        node_id: int,
        files: tuple[bytes, bytes | None],
        crosstable: int | None,
    ) -> None:
        data, translations = files

        def imported(count: object) -> None:
            _select(state, (), None)
            state.notice = S.imported(count if isinstance(count, int) else 0)

        self._run(
            state,
            lambda confirmed: project.carel_import(
                node_id, data, translations, crosstable, confirmed=confirmed
            ),
            imported,
        )

    def _crosstable_dialog(
        self, state: _State, device: Device, project: ProjectService
    ) -> None:
        title = f"{S.CROSSTABLE_TITLE}###carel_crosstable"
        if state.open_crosstable:
            state.open_crosstable = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=520):
            return
        files = state.files
        if files is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.CROSSTABLE_HINT)
        imgui.spacing()
        for number, (_first, _last, _offset, text) in enumerate(CROSSTABLES, 1):
            if radio_button(f"{text}##crosstable{number}", state.crosstable == number):
                state.crosstable = number
        clicked = dialog_buttons(S.OK, S.CANCEL)
        if clicked == 0:
            self._import(state, project, device.node_id, files, state.crosstable)
        if clicked is not None:
            state.files = None
            imgui.close_current_popup()
        end_dialog()

    # -- datapoints -------------------------------------------------------------------------

    def _datapoints(
        self,
        state: _State,
        device: Device,
        project: ProjectService,
        carel: CarelState,
        dpt_names: Mapping[str, str],
    ) -> None:
        points = carel.datapoints
        variables = carel.catalogue.variables
        if not points and not variables:
            imgui.text_wrapped(S.NO_IMPORT)
            return
        node_id = device.node_id
        full = len(points) >= carel.count
        imgui.begin_disabled(not variables or full)
        if imgui.button(S.ADD):
            state.open_add = True
            state.add_choice = None
            self._add_device = node_id
        imgui.end_disabled()
        same_line_if_fits(button_width(S.DELETE))
        selected = state.selected
        imgui.begin_disabled(selected is None)
        if imgui.button(S.DELETE) and selected is not None:
            self._run(
                state,
                lambda confirmed: project.carel_delete(
                    node_id, selected, confirmed=confirmed
                ),
                lambda _result: self._after_delete(state, project, node_id, selected),
            )
        imgui.end_disabled()
        if full:
            same_line_if_fits(imgui.calc_text_size(S.ALL_USED).x)
            _read_only(S.ALL_USED)
        if points:
            self._list(state, points)
        point = next((p for p in points if p.number == state.selected), None)
        if point is None:
            if points:
                imgui.text_disabled(S.SELECT_DATAPOINT)
            return
        imgui.push_id(f"{self._scope}_point")
        try:
            self._detail(state, project, node_id, point, carel, dpt_names)
        finally:
            imgui.pop_id()

    def _list(self, state: _State, points: list[DataPoint]) -> None:
        flags = _TABLE_FLAGS | imgui.TableFlags_.scroll_y
        height = text_table_height(min(len(points), _LIST_ROWS))
        if not begin_data_table("carel_points", 3, flags, imgui.ImVec2(0.0, height)):
            return
        imgui.table_setup_column(S.OBJECT_NUMBER, imgui.TableColumnFlags_.width_fixed)
        imgui.table_setup_column(S.VARIABLE, imgui.TableColumnFlags_.width_stretch)
        imgui.table_setup_column(S.DESCRIPTION, imgui.TableColumnFlags_.width_stretch)
        imgui.table_setup_scroll_freeze(0, 1)
        data_table_headers()
        for p in points:
            imgui.table_next_row()
            imgui.table_next_column()
            if row_selectable(f"{p.number}##row{p.number}", p.number == state.selected)[
                0
            ]:
                _select(state, points, p.number)
            if state.scroll and p.number == state.selected:
                imgui.set_scroll_here_y()
                state.scroll = False
            imgui.table_next_column()
            imgui.text(p.varname)
            imgui.table_next_column()
            imgui.text(p.description)
        # Up and Down move the selection while the list has the focus.
        if imgui.is_window_focused() and not imgui.get_io().want_text_input:
            step = int(imgui.is_key_pressed(imgui.Key.down_arrow)) - int(
                imgui.is_key_pressed(imgui.Key.up_arrow)
            )
            numbers = [p.number for p in points]
            if step and state.selected in numbers:
                index = numbers.index(state.selected) + step
                _select(state, points, numbers[min(max(index, 0), len(numbers) - 1)])
                state.scroll = True
        imgui.end_table()

    @staticmethod
    def _after_delete(
        state: _State, project: ProjectService, node_id: int, number: int
    ) -> None:
        """Keep the selection on the row it was on: the next datapoint moved there."""
        points = project.carel(node_id).datapoints
        numbers = [p.number for p in points]
        _select(
            state,
            points,
            number if number in numbers else (numbers[-1] if numbers else None),
        )

    def _detail(
        self,
        state: _State,
        project: ProjectService,
        node_id: int,
        p: DataPoint,
        carel: CarelState,
        dpt_names: Mapping[str, str],
    ) -> None:
        n = p.number

        def set_field(name: str, value: object) -> None:
            self._run(state, lambda _c: project.carel_set(node_id, n, name, str(value)))

        register = rules.is_register(p.modbus)
        imgui.separator_text(S.MODBUS_DATAPOINT)
        with _form("modbus") as shown:
            if shown:
                _label(S.NAME)
                self._text_field(state, "name", p.name, partial(set_field, "name"))
                _label(S.DESCRIPTION)
                self._text_field(
                    state,
                    "description",
                    p.description,
                    partial(set_field, "description"),
                )
                _label(S.TYPE)
                _read_only(_pick(S.MODBUS_TYPES, p.modbus))
                _label(S.ADDRESS_READ)
                _read_only(str(p.address_read))
                _label(S.ADDRESS_WRITE)
                _read_only(str(p.address_write))
                if register:
                    _label(S.REGISTERS)
                    _read_only(str(p.registers))
                if p.endianness_choices:
                    texts = (
                        S.ENDIANNESS_ONE_REGISTER
                        if p.registers == 1
                        else S.ENDIANNESS_TWO_REGISTERS
                    )
                    _label(S.ENDIANNESS)
                    _choice(
                        "endianness",
                        p.endianness,
                        [(v, texts.get(v, str(v))) for v in p.endianness_choices],
                        partial(set_field, "endianness"),
                    )
        imgui.separator_text(S.VALUE_CONVERSION)
        with _form("conversion") as shown:
            if shown:
                _label(S.VALUE)
                _read_only(_pick(S.VALUE_KINDS, p.value_kind))
                if register:
                    _label(S.BIT_POSITION)
                    self._int_field(
                        state,
                        "bit_position",
                        p.bit_position,
                        (0, rules.max_bit_position(p.registers, p.num_bits)),
                        partial(set_field, "bit_position"),
                    )
                    _label(S.BITS)
                    self._int_field(
                        state,
                        "num_bits",
                        p.num_bits,
                        (1, rules.max_bits(p.registers)),
                        partial(set_field, "num_bits"),
                    )
                if p.knx_type == 1:
                    _label(S.TRUTH_VALUE)
                    imgui.begin_disabled(not register)
                    self._int_field(
                        state,
                        "truth_value",
                        p.truth_value,
                        rules.truth_limits(p.value_kind, p.num_bits),
                        partial(set_field, "truth_value"),
                    )
                    imgui.end_disabled()
                    _label(S.INVERT)
                    _choice(
                        "invert",
                        int(p.invert),
                        [(0, S.NO), (1, S.YES)],
                        partial(set_field, "invert"),
                    )
                else:
                    _label(S.FACTOR)
                    self._text_field(
                        state, "factor", p.factor, partial(set_field, "factor")
                    )
                    _label(S.OFFSET)
                    self._text_field(
                        state, "offset", p.offset, partial(set_field, "offset")
                    )
                    _label(S.ROUNDING)
                    _choice(
                        "rounding",
                        p.rounding,
                        list(S.ROUNDINGS.items()),
                        partial(set_field, "rounding"),
                    )
        imgui.separator_text(S.KNX_DATAPOINT)
        with _form("knx") as shown:
            if shown:
                _label(S.KNX_TYPE)
                token = knx_type_token(p.knx_type, carel.datapoint_types.get(n))
                changed, chosen = dpt_combo(
                    "carel_type", token, dpt_names or _MAIN_NAMES, S.FILTER, _MAINS
                )
                if changed and chosen and chosen != token:
                    self._run(
                        state,
                        lambda confirmed: project.carel_set_knx_type(
                            node_id, n, chosen, confirmed=confirmed
                        ),
                    )
                if p.knx_type == 16:
                    _label(S.MAPPING_TABLE)
                    _choice(
                        "string_table",
                        p.string_table,
                        [(rules.NO_STRING_TABLE, S.NOT_USED)]
                        + [(t.index, _table_name(t)) for t in carel.tables],
                        partial(set_field, "string_table"),
                    )
                conditions = {
                    rules.NO_SEND: S.NO_SEND,
                    rules.ON_CHANGE: S.ON_CHANGE,
                    rules.ON_DIFFERENCE: S.ON_DIFFERENCE,
                }
                _label(S.SEND_CONDITION)
                _choice(
                    "send_condition",
                    p.send_condition,
                    [(c, conditions[c]) for c in rules.send_conditions(p.knx_type)],
                    partial(set_field, "send_condition"),
                )
                if p.send_condition == rules.ON_DIFFERENCE:
                    _label(S.DIFFERENCE)
                    self._text_field(
                        state,
                        "difference",
                        rules.difference_text(p.difference),
                        partial(set_field, "difference"),
                    )
                _label(S.CYCLIC)
                _choice(
                    "cyclic",
                    int(p.cyclic),
                    [(0, S.NO), (1, S.YES)],
                    partial(set_field, "cyclic"),
                )
                if p.cyclic:
                    _label(S.INTERVAL)
                    self._int_field(
                        state,
                        "interval",
                        p.interval,
                        (1, gateway.MAX_INTERVAL),
                        partial(set_field, "interval"),
                    )

    def _add_dialog(
        self, state: _State, device: Device, project: ProjectService, carel: CarelState
    ) -> None:
        title = f"{S.ADD_TITLE}###carel_add"
        if state.open_add:
            state.open_add = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=560):
            return
        if self._add_device != device.node_id:
            imgui.close_current_popup()
            end_dialog()
            return
        variables = carel.catalogue.variables or ()
        if state.add_choice is not None:
            index, variable = state.add_choice
            if index >= len(variables) or variables[index] != variable:
                state.add_choice = None  # another file was imported meanwhile
        descriptions = carel.descriptions
        self._add_filter = filter_box("##carel_add_filter", S.FILTER, self._add_filter)
        needle = self._add_filter.strip().casefold()
        rows = [
            i
            for i in carel.variables_by_name
            if not needle
            or needle in variables[i].mnemonic.casefold()
            or needle in descriptions[i].casefold()
        ]
        chosen: int | None = None
        flags = _TABLE_FLAGS | imgui.TableFlags_.scroll_y
        if begin_data_table(
            "carel_variables", 2, flags, imgui.ImVec2(0.0, px(320)), min_width=320
        ):
            imgui.table_setup_column(S.VARIABLE, imgui.TableColumnFlags_.width_stretch)
            imgui.table_setup_column(
                S.DESCRIPTION, imgui.TableColumnFlags_.width_stretch
            )
            imgui.table_setup_scroll_freeze(0, 1)
            data_table_headers()
            clipper = imgui.ListClipper()
            clipper.begin(len(rows))
            while clipper.step():
                for i in rows[clipper.display_start : clipper.display_end]:
                    imgui.table_next_row()
                    imgui.table_next_column()
                    if row_selectable(
                        f"{variables[i].mnemonic}##variable{i}",
                        state.add_choice == (i, variables[i]),
                        imgui.SelectableFlags_.allow_double_click,
                    )[0]:
                        state.add_choice = (i, variables[i])
                        if imgui.is_mouse_double_clicked(imgui.MouseButton_.left):
                            chosen = i
                    imgui.table_next_column()
                    imgui.text(descriptions[i])
            imgui.end_table()
        full = len(carel.datapoints) >= carel.count
        choice = state.add_choice[0] if state.add_choice is not None else None
        if choice not in rows:
            choice = None
        clicked = dialog_buttons(
            S.OK, S.CANCEL, enabled=[choice is not None and not full, True]
        )
        if clicked == 0:
            chosen = choice
        if chosen is not None and not full:
            added_variable = chosen

            def added(number: object) -> None:
                if isinstance(number, int):
                    _select(state, project.carel(device.node_id).datapoints, number)
                    state.scroll = True

            self._run(
                state,
                lambda _c: project.carel_add(device.node_id, added_variable),
                added,
            )
            clicked = 1
        if clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _question_dialog(self, state: _State) -> None:
        question = state.question
        title = f"{question.question.title if question else ''}###carel_question"
        if state.open_question:
            state.open_question = False
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if question is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(question.question.message)
        clicked = dialog_buttons(S.YES, S.NO)
        if clicked is not None:
            state.question = None
            imgui.close_current_popup()
        if clicked == 0:
            self._run(state, question.change, question.after, confirmed=True)
        end_dialog()

    # -- string tables ------------------------------------------------------------------------

    def _tables(
        self, state: _State, device: Device, project: ProjectService, carel: CarelState
    ) -> None:
        node_id = device.node_id
        shown = state.table

        def set_table(table: int, name: str | None, count: int | None) -> None:
            self._run(
                state,
                lambda _c: project.carel_set_table(
                    node_id, table, name=name, count=count
                ),
            )

        def set_entry(entry: int, value: int | None, text: str | None) -> None:
            self._run(
                state,
                lambda _c: project.carel_set_entry(
                    node_id, shown, entry, value=value, text=text
                ),
            )

        if begin_data_table("carel_tables", 3, _TABLE_FLAGS):
            imgui.table_setup_column(
                S.TABLE_NUMBER, imgui.TableColumnFlags_.width_fixed
            )
            imgui.table_setup_column(S.NAME, imgui.TableColumnFlags_.width_stretch, 3.0)
            imgui.table_setup_column(S.ENTRIES, imgui.TableColumnFlags_.width_stretch)
            data_table_headers()
            for table in carel.tables:
                t = table.index
                imgui.push_id(f"{self._scope}_table{t}")
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.align_text_to_frame_padding()
                if row_selectable(
                    f"{t + 1}", shown == t, imgui.SelectableFlags_.allow_overlap
                )[0]:
                    state.table = t
                imgui.table_next_column()
                imgui.set_next_item_width(-1)
                self._text_field(
                    state,
                    f"table{t}name",
                    table.name,
                    lambda name, t=t: set_table(t, name, None),
                )
                if imgui.is_item_activated():
                    state.table = t
                imgui.table_next_column()
                imgui.set_next_item_width(-1)
                _choice(
                    "count",
                    table.count,
                    [(c, str(c)) for c in range(rules.STRING_ENTRIES + 1)],
                    lambda count, t=t: set_table(t, None, count),
                )
                if imgui.is_item_activated():
                    state.table = t
                imgui.pop_id()
            imgui.end_table()
        # Still the table shown before a click above: a field of its entries that is left by
        # the click stores its text now.
        table = carel.tables[shown]
        imgui.separator_text(_table_name(table))
        if not table.count or not begin_data_table("carel_entries", 3, _TABLE_FLAGS):
            return
        imgui.table_setup_column(S.TABLE_NUMBER, imgui.TableColumnFlags_.width_fixed)
        imgui.table_setup_column(S.VALUE, imgui.TableColumnFlags_.width_stretch)
        imgui.table_setup_column(S.TEXT, imgui.TableColumnFlags_.width_stretch, 2.0)
        data_table_headers()
        for entry in range(table.count):
            imgui.push_id(f"{self._scope}_entry{shown}_{entry}")
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(str(entry + 1))
            imgui.table_next_column()
            imgui.set_next_item_width(-1)
            self._int_field(
                state,
                f"entry{shown}_{entry}value",
                table.values[entry],
                (0, 32767),
                lambda value, e=entry: set_entry(e, value, None),
            )
            imgui.table_next_column()
            imgui.set_next_item_width(-1)
            self._text_field(
                state,
                f"entry{shown}_{entry}text",
                table.texts[entry],
                lambda text, e=entry: set_entry(e, None, text),
            )
            imgui.pop_id()
        imgui.end_table()
