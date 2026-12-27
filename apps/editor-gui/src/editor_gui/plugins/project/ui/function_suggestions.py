""" "Suggest Functions…" of the Buildings view: the lights and blinds the project controls without
a building function, in a list. Each can be left out, and the selected ones get another name, type
or room below the list, several at once. Nothing is created before "Apply"."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import web
from editor_gui.plugins.project.strings import S
from editor_gui.shortcuts import modifier_key
from editor_gui.strings import get_locale
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    dialog_room,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import checkbox_width, same_line_if_fits, text_width
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.spinner import loading
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.text_util import text_clipped_tooltip
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.space_text import (
    default_function_name,
    function_type_label,
    function_type_presets,
    space_label,
)
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.function_search import FunctionSearcher
    from xknxeditor.proj.core.service import (
        CandidateRoom,
        FunctionCandidate,
        SpaceInfo,
    )

# At 100 % scaling: the dialog's width, the height of its list (at least that much on a small
# screen) and the width of the fields below it.
_DIALOG_WIDTH = 940.0
_LIST_HEIGHT = 380.0
_MIN_LIST_HEIGHT = 120.0
_FIELD_WIDTH = 240.0
# The lines the group addresses of the selected suggestion get; more of them scroll.
_DETAIL_LINES = 2

# The device and channel of a suggestion: the same as long as it is suggested.
type _Key = tuple[int, str]


@dataclass
class _Choice:
    """What the user chose for a suggestion; None and "" leave what is suggested."""

    name: str = ""
    function_type: str | None = None
    space_id: int | None = None
    left_out: bool = False


@dataclass(frozen=True)
class _Row:
    key: _Key
    # As suggested, and with what the user chose.
    suggested: FunctionCandidate
    chosen: FunctionCandidate
    # The actuator, as the device lists show it.
    device: str
    room: str
    addresses: str
    # Whether Apply creates it.
    create: bool

    @property
    def cells(self) -> tuple[str, str, str, str]:
        return (
            self.room,
            self.chosen.name,
            function_type_label(self.chosen.function_type),
            self.addresses,
        )


def _natural(text: str) -> list[tuple[int, int, str]]:
    """Orders "Light 2" before "Light 10"."""
    return [
        (0, int(part), "") if part.isdecimal() else (1, 0, part)
        for part in re.split(r"(\d+)", text.casefold())
        if part
    ]


def _paths(spaces: Sequence[tuple[SpaceInfo, int]]) -> dict[int, str]:
    """The building parts by id, each with those it is in: "House / Ground / Kitchen"."""
    above: list[str] = []
    paths: dict[int, str] = {}
    for space, depth in spaces:
        above[depth:] = [space_label(space)]
        paths[space.id] = " / ".join(above)
    return paths


class FunctionSuggestions:
    """The dialog; call :meth:`render` once per frame in the window that opens it."""

    def __init__(
        self,
        searcher: FunctionSearcher,
        create: Callable[[Sequence[FunctionCandidate]], object],
        device_text: Callable[[int], str],
    ) -> None:
        self._searcher = searcher
        self._create = create
        self._device_text = device_text
        self._open = False
        self._filter = ""
        self._choices: dict[_Key, _Choice] = {}
        self._selected: set[_Key] = set()
        # The row clicked last without Shift, where a range starts.
        self._range_start: _Key | None = None
        # The building parts as last read, with their depth, and their names and paths by id:
        # shown while the project is busy.
        self._spaces: list[tuple[SpaceInfo, int]] = []
        self._names: dict[int, str] = {}
        self._paths: dict[int, str] = {}
        # The rows in the order of the list, and what they were made from.
        self._rows: list[_Row] = []
        self._made_from: tuple[object, ...] = ()
        self._changes = 0
        self._sort: tuple[int, bool] | None = None
        self._order: list[_Key] = []
        # What the part between the list and the buttons took in the last frame.
        self._height_below = 0.0

    def open(self) -> None:
        self._forget_choices()
        self._open = True

    def forget_project(self) -> None:
        """Another project is open."""
        self._open = False
        self._forget_choices()
        self._searcher.forget()

    def _forget_choices(self) -> None:
        self._filter = ""
        self._choices = {}
        self._selected = set()
        self._range_start = None
        self._order = []
        self._changes += 1

    def _close(self) -> None:
        self._open = False
        self._forget_choices()
        self._searcher.stop()

    # -- the rows ----------------------------------------------------------

    def _choice(self, key: _Key) -> _Choice:
        self._changes += 1
        return self._choices.setdefault(key, _Choice())

    def _update_rows(self) -> None:
        """Make the rows again when the suggestions, the building or a choice changed."""
        found = self._searcher.found or []
        made_from = (found, self._spaces, self._changes, get_locale())
        if len(self._made_from) == len(made_from) and all(
            a is b or (isinstance(a, int | str) and a == b)
            for a, b in zip(self._made_from, made_from, strict=True)
        ):
            return
        if not self._made_from or self._made_from[0] is not found:
            self._order = []
        self._made_from = made_from
        rows = {row.key: row for row in map(self._row, found)}
        if not self._order:
            self._order = self._sorted(list(rows.values()))
        self._rows = [rows[key] for key in self._order]

    def _sorted(self, rows: list[_Row]) -> list[_Key]:
        """In the order the list was sorted by. A row stays where it is when it is changed."""
        if self._sort is not None:
            column, descending = self._sort
            if column == 0:
                rows.sort(key=lambda row: not row.create, reverse=descending)
            else:
                rows.sort(
                    key=lambda row: _natural(row.cells[column - 1]), reverse=descending
                )
        return [row.key for row in rows]

    def _row(self, found: FunctionCandidate) -> _Row:
        key = (found.device_id, found.channel_id)
        choice = self._choices.get(key, _Choice())
        function_type = choice.function_type or found.function_type
        # A room deleted meanwhile has to be chosen again.
        space_id = next(
            (i for i in (choice.space_id, found.space_id) if i in self._paths), None
        )
        possible = [room for room in found.rooms if room.id in self._paths]
        chosen = replace(
            found,
            name=choice.name.strip()
            or found.name
            or default_function_name(function_type),
            function_type=function_type,
            space_id=space_id,
        )
        if space_id is not None:
            room = self._room_name(space_id)
        elif possible:
            names = ", ".join(self._room_name(room.id) for room in possible)
            room = S.SUGGEST_FUNCTIONS_CHOOSE_ROOM_OF.format(rooms=names)
        else:
            room = S.SUGGEST_FUNCTIONS_CHOOSE_ROOM
        return _Row(
            key,
            found,
            chosen,
            self._device_text(found.device_id) or found.device_name,
            room,
            ", ".join(found.group_address_texts),
            space_id is not None and not choice.left_out,
        )

    def _room_name(self, space_id: int) -> str:
        """The room's name, with the building parts it is in when another has the same name."""
        name = self._names[space_id]
        alike = sum(other == name for other in self._names.values())
        return self._paths[space_id] if alike > 1 else name

    def _shown(self) -> list[_Row]:
        needle = self._filter.strip().lower()
        return [
            row
            for row in self._rows
            if any(needle in text.lower() for text in (*row.cells, row.device))
        ]

    # -- the dialog --------------------------------------------------------

    def render(self, spaces: list[tuple[SpaceInfo, int]], is_real: bool) -> None:
        """``spaces``: the building parts with their depth, in tree order; not ``is_real``: a
        placeholder, as another thread holds the project."""
        if not self._open:
            return
        if is_real and spaces != self._spaces:
            self._spaces = spaces
            self._names = {space.id: space_label(space) for space, _depth in spaces}
            self._paths = _paths(spaces)
        current = self._searcher.update() and is_real
        # The id stays when the language changes.
        popup = f"{S.SUGGEST_FUNCTIONS_TITLE}###suggest_functions"
        if closed_by_error(popup):
            self._close()
            return
        # Also again when the panel was not drawn for a while, which closes it in imgui.
        if not imgui.is_popup_open(popup):
            imgui.open_popup(popup)
        if not begin_dialog(popup, width=_DIALOG_WIDTH):
            return
        # Enter ends the typing in a field. It must not press Apply in the same frame.
        entered = imgui.is_any_item_active() and (
            imgui.is_key_pressed(imgui.Key.enter)
            or imgui.is_key_pressed(imgui.Key.keypad_enter)
        )
        self._update_rows()
        imgui.text_wrapped(S.SUGGEST_FUNCTIONS_INTRO)
        imgui.spacing()
        if self._rows:
            self._render_suggestions()
        elif current:
            imgui.text_wrapped(S.SUGGEST_FUNCTIONS_NONE)
        # Of the fields drawn above.
        self._update_rows()
        chosen = [row.chosen for row in self._rows if row.create]
        if self._searcher.error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(
                S.SUGGEST_FUNCTIONS_FAILED.format(error=self._searcher.error)
            )
            imgui.pop_style_color()
        elif not current:
            loading("##suggest_functions_searching", M.SUGGEST_FUNCTIONS_SEARCHING)
        clicked = dialog_buttons(
            S.TUNNEL_GAS_APPLY,
            S.BTN_CANCEL,
            enabled=[current and bool(chosen), True],
        )
        if clicked == 0 and not entered:
            self._create(chosen)
        if clicked == 1 or (clicked == 0 and not entered):
            self._close()
            imgui.close_current_popup()
        end_dialog()

    def _render_suggestions(self) -> None:
        self._filter = filter_box(
            "##suggest_functions_filter", S.SUGGEST_FUNCTIONS_FILTER_HINT, self._filter
        )
        shown = self._shown()
        height = min(px(_LIST_HEIGHT), dialog_room() - self._height_below)
        self._render_list(shown, max(height, px(_MIN_LIST_HEIGHT)))
        start = imgui.get_cursor_pos_y()
        self._render_counts()
        selected = [row for row in shown if row.key in self._selected]
        imgui.separator_text(f"{S.SUGGEST_FUNCTIONS_SELECTED} ({len(selected)})")
        self._render_select_buttons(shown, selected)
        imgui.begin_disabled(not selected)
        self._render_fields(selected)
        imgui.end_disabled()
        self._render_details(selected)
        # With the room for the line that tells that the project is searched.
        self._height_below = (
            imgui.get_cursor_pos_y() - start + imgui.get_frame_height_with_spacing()
        )

    def _render_list(self, shown: list[_Row], height: float) -> None:
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.sortable
            | imgui.TableFlags_.sort_tristate
        )
        if not begin_data_table(
            "##suggest_functions", 5, flags, imgui.ImVec2(0.0, height)
        ):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        imgui.table_setup_column(
            S.SUGGEST_FUNCTIONS_CREATE, imgui.TableColumnFlags_.width_fixed
        )
        imgui.table_setup_column(M.SPACES_TYPE_ROOM, stretch, 0.22)
        imgui.table_setup_column(S.FILTER_TABLE_NAME, stretch, 0.26)
        imgui.table_setup_column(S.SPACES_FN_TYPE, stretch, 0.18)
        imgui.table_setup_column(S.FILTER_TABLE_GROUP_ADDRESSES, stretch, 0.34)
        data_table_headers()
        self._follow_sorting()
        clipper = imgui.ListClipper()
        clipper.begin(len(shown))
        while clipper.step():
            for row in shown[clipper.display_start : clipper.display_end]:
                imgui.push_id(f"{row.key[0]}:{row.key[1]}")
                self._render_row(row, shown)
                imgui.pop_id()
        imgui.end_table()

    def _follow_sorting(self) -> None:
        specs = imgui.table_get_sort_specs()
        if not specs.specs_dirty:
            return
        specs.specs_dirty = False
        self._sort = None
        if specs.specs_count:
            spec = specs.get_specs(0)
            descending = spec.get_sort_direction() == imgui.SortDirection.descending
            self._sort = (spec.column_index, descending)
        # From the next frame on.
        self._order = []
        self._changes += 1

    def _render_row(self, row: _Row, shown: list[_Row]) -> None:
        imgui.table_next_row()
        imgui.table_next_column()
        # Before the row it is on, so that a click on it does not reach the row. (A row that
        # lets items on top of it take the click would need the mouse on it first, which a tap
        # does not give.)
        imgui.begin_disabled(row.chosen.space_id is None)
        changed, create = checkbox("##create", row.create, centred=True)
        imgui.end_disabled()
        if changed:
            self._choice(row.key).left_out = not create
        imgui.table_next_column()
        if row_selectable(
            f"##suggestion{row.key[0]}:{row.key[1]}",
            row.key in self._selected,
            size=imgui.ImVec2(0.0, imgui.get_frame_height()),
        )[0]:
            self._click(row.key, [r.key for r in shown])
        imgui.same_line(0.0, 0.0)
        for index, text in enumerate(row.cells):
            if index:
                imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            open_room = index == 0 and row.chosen.space_id is None
            if open_room:
                imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            text_clipped_tooltip(text)
            if open_room:
                imgui.pop_style_color()

    def _click(self, key: _Key, shown: list[_Key]) -> None:
        """A click selects only this row, with Ctrl (or by touch, which has no keys) it adds or
        removes it, with Shift it selects the rows from the one clicked last."""
        io = imgui.get_io()
        toggle = io.key_ctrl or io.key_super or web.touch_used()
        if io.key_shift and self._range_start in shown:
            low, high = sorted((shown.index(self._range_start), shown.index(key)))
            rows = set(shown[low : high + 1])
            self._selected = self._selected | rows if toggle else rows
            return
        self._selected = self._selected ^ {key} if toggle else {key}
        self._range_start = key

    # -- changing the selected ones ----------------------------------------

    def _render_select_buttons(self, shown: list[_Row], selected: list[_Row]) -> None:
        imgui.begin_disabled(len(selected) == len(shown))
        if imgui.button(f"{S.TOOLS_SELECT_ALL}##suggest_functions_all"):
            self._selected = {row.key for row in shown}
        imgui.end_disabled()
        imgui.same_line()
        imgui.begin_disabled(not self._selected)
        if imgui.button(f"{S.TOOLS_SELECT_NONE}##suggest_functions_none"):
            self._selected = set()
        imgui.end_disabled()

    def _render_fields(self, selected: list[_Row]) -> None:
        """The fields for all of ``selected``: what is chosen in one goes to each of them."""
        same_line_if_fits(checkbox_width(S.SUGGEST_FUNCTIONS_CREATE), px(24.0))
        self._render_create(selected)
        width = min(px(_FIELD_WIDTH), imgui.get_content_region_avail().x)
        self._begin_field(S.FILTER_TABLE_NAME, width)
        self._render_name(selected)
        imgui.end_group()
        same_line_if_fits(width)
        self._begin_field(S.SPACES_FN_TYPE, width)
        self._render_type(selected)
        imgui.end_group()
        same_line_if_fits(width)
        self._begin_field(M.SPACES_TYPE_ROOM, width)
        self._render_room(selected)
        imgui.end_group()

    @staticmethod
    def _begin_field(label: str, width: float) -> None:
        imgui.begin_group()
        # The labels of all fields on a line at the same height.
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(label)
        imgui.set_next_item_width(width)

    def _render_create(self, selected: list[_Row]) -> None:
        with_room = [row for row in selected if row.chosen.space_id is not None]
        count = sum(row.create for row in with_room)
        everything = bool(with_room) and count == len(with_room)
        mixed = bool(count) and not everything
        if mixed:
            imgui.push_item_flag(imgui.ItemFlags_.mixed_value, True)
        imgui.begin_disabled(not with_room)
        # In a group, so that the next row starts below the buttons, not the lowered checkbox.
        imgui.begin_group()
        changed, _ = checkbox(
            f"{S.SUGGEST_FUNCTIONS_CREATE}##selected", everything, centred=True
        )
        imgui.end_group()
        imgui.end_disabled()
        if mixed:
            imgui.pop_item_flag()
        if changed:
            for row in with_room:
                self._choice(row.key).left_out = everything

    def _render_name(self, selected: list[_Row]) -> None:
        """The name, of one suggestion only: functions of the same name help nobody."""
        if len(selected) != 1:
            imgui.begin_disabled()
            hint = S.SUGGEST_FUNCTIONS_DIFFERENT if selected else ""
            imgui.input_text_with_hint("##name_none", hint, "")
            imgui.end_disabled()
            return
        row = selected[0]
        choice = self._choices.get(row.key)
        suggested = row.suggested.name or default_function_name(
            row.chosen.function_type
        )
        # Of its own for each row: imgui keeps a text being typed by the field's id.
        changed, name = limited_input(
            f"##name{row.key[0]}:{row.key[1]}",
            choice.name if choice is not None and choice.name else suggested,
            MAX_NAME,
            suggested,
        )
        if changed:
            self._choice(row.key).name = name

    def _render_type(self, selected: list[_Row]) -> None:
        types = {row.chosen.function_type for row in selected}
        only = next(iter(types)) if len(types) == 1 else None
        if only is not None:
            preview = function_type_label(only)
        else:
            preview = S.SUGGEST_FUNCTIONS_DIFFERENT if types else ""
        if not begin_combo("##type", preview):
            return
        for label, code in function_type_presets():
            if imgui.selectable(f"{label}##type{code}", code == only)[0]:
                for row in selected:
                    self._choice(row.key).function_type = code
        end_combo()

    def _render_room(self, selected: list[_Row]) -> None:
        rooms = {row.chosen.space_id for row in selected}
        only = next(iter(rooms)) if len(rooms) == 1 else None
        if only is not None:
            preview = self._room_name(only)
        elif rooms == {None}:
            preview = S.SUGGEST_FUNCTIONS_CHOOSE_ROOM
        else:
            preview = S.SUGGEST_FUNCTIONS_DIFFERENT if rooms else ""
        if not begin_combo("##room", preview, imgui.ComboFlags_.height_large):
            return
        # Those suggested first, then the whole building.
        possible: dict[int, CandidateRoom] = {
            room.id: room
            for row in selected
            for room in row.suggested.rooms
            if room.id in self._paths
        }
        chosen: int | None = None
        if possible:
            imgui.text_disabled(S.SUGGEST_FUNCTIONS_POSSIBLE_ROOMS)
            for room_id in possible:
                label = f"{self._room_name(room_id)}##possible{room_id}"
                if imgui.selectable(label, room_id == only)[0]:
                    chosen = room_id
            imgui.separator()
            imgui.text_disabled(S.SUGGEST_FUNCTIONS_WHOLE_BUILDING)
        for space, depth in self._spaces:
            label = f"{'  ' * depth}{space_label(space)}##room{space.id}"
            if imgui.selectable(label, space.id == only)[0]:
                chosen = space.id
        end_combo()
        if chosen is not None:
            for row in selected:
                self._choice(row.key).space_id = chosen

    def _render_details(self, selected: list[_Row]) -> None:
        """The actuator and all group addresses of the one selected suggestion, as a list cuts
        them off; else how to select. Always as high, so that the list keeps its place."""
        height = _DETAIL_LINES * imgui.get_text_line_height_with_spacing()
        imgui.push_style_color(imgui.Col_.child_bg, imgui.ImVec4(0.0, 0.0, 0.0, 0.0))
        if imgui.begin_child("##details", imgui.ImVec2(0.0, height)):
            if len(selected) == 1:
                found = selected[0].suggested
                addresses = [
                    f"{text} [{role}]" if role else text
                    for text, role in zip(
                        found.group_address_texts, found.roles, strict=True
                    )
                ]
                imgui.text_wrapped(f"{selected[0].device}: {', '.join(addresses)}")
            elif not selected:
                imgui.push_style_color(
                    imgui.Col_.text,
                    imgui.get_style_color_vec4(imgui.Col_.text_disabled),
                )
                imgui.text_wrapped(
                    S.SUGGEST_FUNCTIONS_SELECT_HINT_TOUCH
                    if web.touch_used()
                    else S.SUGGEST_FUNCTIONS_SELECT_HINT.format(key=modifier_key())
                )
                imgui.pop_style_color()
        imgui.end_child()
        imgui.pop_style_color()

    def _render_counts(self) -> None:
        count = sum(row.create for row in self._rows)
        imgui.text(S.SUGGEST_FUNCTIONS_COUNT.format(count=count, total=len(self._rows)))
        if missing := sum(row.chosen.space_id is None for row in self._rows):
            text = S.SUGGEST_FUNCTIONS_WITHOUT_ROOM.format(count=missing)
            same_line_if_fits(text_width(text), px(24.0))
            imgui.text_colored(status_color("warning"), text)
