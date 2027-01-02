"""Draws the blocks of ``xknxeditor.app.plugins.project.tab_blocks``, which the tabs of
manufacturers' tools are made of. What the user did goes back to the tab through the callbacks of a
:class:`BlockDrawer`, with the keys of the blocks."""

from __future__ import annotations

import math
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, checkbox_text_indent
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.number_field import number_field
from editor_gui.widgets.tables import (
    begin_data_table,
    columns_width,
    data_table_headers,
)
from xknxeditor.app.plugins.project.tab_blocks import (
    ActionView,
    CellView,
    ChoiceView,
    ColumnView,
    InputValue,
    InputView,
    Notice,
    RowView,
    TableView,
    ValuesView,
)

# The table that is all a tab has, and one among the other blocks of a page.
_ALONE = (
    imgui.TableFlags_.borders_inner_h
    | imgui.TableFlags_.row_bg
    | imgui.TableFlags_.resizable
)
_AMONG_OTHERS = (
    imgui.TableFlags_.borders
    | imgui.TableFlags_.row_bg
    | imgui.TableFlags_.resizable
    | imgui.TableFlags_.scroll_y
)


def colored(text: str, color: imgui.ImVec4) -> None:
    imgui.push_style_color(imgui.Col_.text, color)
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def hint(text: str) -> None:
    colored(text, imgui.get_style_color_vec4(imgui.Col_.text_disabled))


def draw_notices(notices: Iterable[Notice], *, dim_hints: bool = True) -> None:
    """``dim_hints``: hints in the color of secondary text instead of the one of normal text."""
    for notice in notices:
        if notice.kind != "hint":
            colored(notice.text, status_color(notice.kind))
        elif dim_hints:
            hint(notice.text)
        else:
            imgui.text_wrapped(notice.text)


def _tooltip(text: str) -> None:
    """``text`` as the tooltip of the item drawn last, also when that is disabled. A drop-down
    just clicked is still hovered when its list opens: no tooltip over that."""
    if (
        text
        and not imgui.is_popup_open("", imgui.PopupFlags_.any_popup)
        and imgui.is_item_hovered(
            imgui.HoveredFlags_.for_tooltip | imgui.HoveredFlags_.allow_when_disabled
        )
    ):
        imgui.set_tooltip(text)


def draw_input(
    field: InputView,
    typed: dict[Hashable, str],
    typed_key: Hashable,
    *,
    cell: CellView | None = None,
    column: ColumnView | None = None,
) -> tuple[bool, InputValue | None]:
    """The input ``field``; returns whether the user changed it, and its value: None for a whole
    number that is not in the range, which ``typed`` keeps under ``typed_key``.

    In the ``cell`` of a table it is as wide as the cell, a checkbox has no text, and the
    ``column`` may have choices for it."""
    value = field.value
    if field.kind == "bool":
        text = "##value" if cell is not None else field.text
        return checkbox(text, bool(value), centred=cell is None)
    imgui.set_next_item_width(imgui.get_font_size() * 9 if cell is None else -1)
    if field.kind == "choice":
        choices = field.choices if column is None else (*column.choices, *field.choices)
        return _choice(field, choices, "" if cell is None else cell.text)
    label = f"##{field.key}"
    entered: InputValue | None = value
    if field.kind == "int":
        entered = number_field(
            label,
            None if value is None else int(value),
            int(field.minimum),
            int(field.maximum),
            typed,
            typed_key,
        )
    else:
        changed, number = imgui.input_double(
            label, math.nan if value is None else float(value)
        )
        if changed:
            entered = float(min(max(number, field.minimum), field.maximum))
    return entered != value, entered


def _choice(
    field: InputView, choices: tuple[ChoiceView, ...], text: str
) -> tuple[bool, InputValue | None]:
    """A drop-down with the choices under the headings of their groups; it shows ``text``, if
    there is one, for the choice it has."""
    if not text:
        text = next((c.text for c in choices if c.value == field.value), "")
    changed, value = False, field.value
    if begin_combo(f"##{field.key}", text):
        groups: dict[str, list[ChoiceView]] = {}
        for choice in choices:
            groups.setdefault(choice.group, []).append(choice)
        for group, members in groups.items():
            if group:
                imgui.separator_text(group)
            for choice in members:
                current = choice.value == field.value
                if combo_entry(f"{choice.text}##{choice.value}", current) and (
                    field.again or not current
                ):
                    changed, value = True, choice.value
        end_combo()
    return changed, value


def _input_width(field: InputView) -> float:
    """The width of an input with its text."""
    text = imgui.calc_text_size(field.text).x
    if field.kind == "bool":
        return checkbox_text_indent() + text
    return imgui.get_font_size() * 9 + imgui.get_style().item_spacing.x + text


def _cell_width(cell: CellView) -> float:
    """What ``cell`` needs for its text uncut."""
    style = imgui.get_style()
    if cell.action is not None:
        return button_width(cell.action.text)
    width = imgui.calc_text_size(cell.text).x
    if cell.input is not None:
        # A drop-down's frame and its arrow.
        width += 2 * style.frame_padding.x + imgui.get_frame_height()
    return width


def _needed_width(table: TableView, weights: Mapping[str, float]) -> float:
    """What the table needs for the texts of every row uncut, its stretched columns sharing
    their width by their ``weights``: on a narrow screen it scrolls sideways instead."""
    texts = (table.row_title, *(row.text for row in table.rows))
    first = max(imgui.calc_text_size(text).x for text in texts)
    needs = {
        column.key: max(
            (
                imgui.calc_text_size(column.text).x,
                *(
                    _cell_width(cell)
                    for row in table.rows
                    for cell in row.cells
                    if cell.column == column.key
                ),
            )
        )
        for column in table.columns
    }
    share = max(needs[key] / weight for key, weight in weights.items())
    return columns_width(
        [
            first,
            *(
                share * weights[key] if key in weights else need
                for key, need in needs.items()
            ),
        ]
    )


def _begin_table(table: TableView, weights: Mapping[str, float]) -> bool:
    count = len(table.columns) + 1
    needed = _needed_width(table, weights) if weights else 0.0
    if not table.title:
        return begin_data_table(
            table.key, count, _ALONE, scroll_when_narrow=True, needed_width=needed
        )
    line = imgui.get_frame_height_with_spacing()
    height = min(
        line * (len(table.rows) + 2),
        max(line * 4, imgui.get_content_region_avail().y * 0.55),
    )
    return begin_data_table(
        "rows", count, _AMONG_OTHERS, imgui.ImVec2(0, height), needed_width=needed
    )


def _set_up_columns(table: TableView, weights: Mapping[str, float]) -> None:
    if not weights:
        imgui.table_setup_column(table.row_title)
        for column in table.columns:
            imgui.table_setup_column(column.text or f"##{column.key}")
        return
    fixed = imgui.TableColumnFlags_.width_fixed
    stretch = imgui.TableColumnFlags_.width_stretch
    imgui.table_setup_column(table.row_title, fixed)
    for column in table.columns:
        name = column.text or f"##{column.key}"
        if (weight := weights.get(column.key)) is None:
            imgui.table_setup_column(name, fixed)
        else:
            imgui.table_setup_column(name, stretch, weight)


@dataclass(frozen=True)
class Discard:
    """The button beside ``TableView.apply`` that takes the changes back: its text, and what it
    does with the key of the table."""

    text: str
    run: Callable[[str], None]


@dataclass(frozen=True)
class BlockDrawer:
    """Draws the blocks of one page. Each callback gets the keys of what was used:

    - ``run(action, row)``: a button; the row it is in or the one selected, else None
    - ``edit(table, row, column, value)``: a cell's input; None for a number that is not valid
    - ``enter(action, input, value)``: an input beside a button, likewise; only a page whose
      buttons have none leaves it out
    - ``select(table, row)``: a row; without it rows cannot be selected

    ``typed`` keeps what is typed into number fields and no valid number, and belongs to the
    window. ``page`` is what the actions belong to, and ``rows_of`` what the rows do besides (a
    channel): what was typed for others is not shown."""

    run: Callable[[str, str | None], None]
    edit: Callable[[str, str, str, InputValue | None], None]
    typed: dict[Hashable, str]
    page: Hashable
    rows_of: Hashable = None
    enter: Callable[[str, str, InputValue | None], None] | None = None
    select: Callable[[str, str], None] | None = None
    discard: Discard | None = None

    def values(self, block: ValuesView) -> None:
        if block.title:
            imgui.separator_text(block.title)
        flags = imgui.TableFlags_.borders | imgui.TableFlags_.row_bg
        if not begin_data_table(block.key, 2, flags):
            return
        for name, value in block.lines:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.text(name)
            imgui.table_next_column()
            imgui.text(value)
        imgui.end_table()

    def table(
        self, table: TableView, weights: Mapping[str, float] | None = None
    ) -> None:
        """One with a title is a block among others: it scrolls and leaves room for them.

        ``weights``, by the keys of the columns: how the ones named share the width, the others
        being as wide as what they show. Without it all are equally wide."""
        weights = weights or {}
        # The widths the user gave the columns are stored by these ids: keep them as they are.
        if table.title:
            imgui.separator_text(table.title)
            imgui.push_id(table.key)
            self._rows(table, weights)
            imgui.pop_id()
        else:
            self._rows(table, weights)
        imgui.push_id(table.key)
        if table.selection:
            if table.selected is None:
                hint(table.selection)
            else:
                imgui.text(table.selection)
        for action in table.actions:
            self.action(action, table.selected)
        if table.apply is not None:
            self.action(table.apply)
            if self.discard is not None:
                same_line_if_fits(button_width(self.discard.text))
                imgui.begin_disabled(not table.can_discard)
                if imgui.button(self.discard.text):
                    self.discard.run(table.key)
                imgui.end_disabled()
        imgui.pop_id()

    def action(self, action: ActionView, row: str | None = None) -> None:
        """A button with its inputs; its tooltip says what it does, or why it is off."""
        imgui.push_id(action.key)
        for index, field in enumerate(action.inputs):
            if index:
                same_line_if_fits(_input_width(field))
            imgui.push_id(field.key)
            key = ("input", self.page, action.key, field.key)
            changed, value = draw_input(field, self.typed, key)
            imgui.pop_id()
            if changed and self.enter is not None:
                self.enter(action.key, field.key, value)
            if field.kind != "bool":
                same_line_if_fits(imgui.calc_text_size(field.text).x)
                imgui.text(field.text)
        if action.inputs:
            same_line_if_fits(button_width(action.text))
        imgui.begin_disabled(not action.enabled)
        if imgui.button(action.text) and action.enabled:
            self.run(action.key, row)
        imgui.end_disabled()
        _tooltip(action.note if action.enabled else action.reason)
        imgui.pop_id()

    def _rows(self, table: TableView, weights: Mapping[str, float]) -> None:
        if not _begin_table(table, weights):
            return
        _set_up_columns(table, weights)
        data_table_headers()
        for row in table.rows:
            self._row(table, row)
        imgui.end_table()

    def _row(self, table: TableView, row: RowView) -> None:
        imgui.push_id(row.key)
        imgui.table_next_row()
        imgui.table_next_column()
        if self.select is None:
            self._text(row.text)
        elif imgui.selectable(row.text, row.selected)[0]:
            self.select(table.key, row.key)
        for column, cell in zip(table.columns, row.cells, strict=True):
            imgui.table_next_column()
            if cell.action is not None:
                self.action(cell.action, row.key)
            elif cell.input is not None:
                self._input_cell(table, row, column, cell, cell.input)
            else:
                self._text(cell.text)
                _tooltip(cell.note)
        imgui.pop_id()

    def _text(self, text: str) -> None:
        """In line with the inputs of its row, or with the row's name that can be selected."""
        if self.select is None:
            imgui.align_text_to_frame_padding()
        imgui.text(text)

    def _input_cell(
        self,
        table: TableView,
        row: RowView,
        column: ColumnView,
        cell: CellView,
        field: InputView,
    ) -> None:
        key = ("cell", self.page, self.rows_of, table.key, row.key, column.key)
        imgui.push_id(column.key)
        imgui.begin_disabled(not cell.editable)
        changed, value = draw_input(field, self.typed, key, cell=cell, column=column)
        imgui.end_disabled()
        _tooltip(cell.note)
        imgui.pop_id()
        if changed:
            self.edit(table.key, row.key, column.key, value)
