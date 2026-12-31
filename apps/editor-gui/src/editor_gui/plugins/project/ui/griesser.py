"""The Griesser tab of the device editor: draws the ``view`` of a ``GriesserSession`` and passes
what the user chooses to it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.theme import status_color
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.tables import (
    begin_data_table,
    columns_width,
    data_table_headers,
)
from xknxeditor.app.plugins.project.griesser.session import (
    GriesserSession,
    GriesserSessions,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.tab_blocks import (
        ActionView,
        CellView,
        ChoiceView,
        ColumnView,
        InputValue,
        InputView,
        TableView,
    )

# The weights of the stretched columns; the others are as wide as what they show.
_WEIGHTS = {"description": 1.0, "product": 2.0, "motor": 1.5}
_TABLE_FLAGS = (
    imgui.TableFlags_.borders_inner_h
    | imgui.TableFlags_.row_bg
    | imgui.TableFlags_.resizable
)


def _cell_width(cell: CellView) -> float:
    """What ``cell`` needs for its text uncut."""
    style = imgui.get_style()
    if cell.action is not None:
        return imgui.calc_text_size(cell.action.text).x + 2 * style.frame_padding.x
    width = imgui.calc_text_size(cell.text).x
    if cell.input is not None:
        # A drop-down's frame and its arrow.
        width += 2 * style.frame_padding.x + imgui.get_frame_height()
    return width


def _needed_width(table: TableView) -> float:
    """What the table needs for the texts of every row uncut, its stretched columns sharing
    their width by their weights: on a narrow screen it scrolls sideways instead."""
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
    share = max(needs[key] / weight for key, weight in _WEIGHTS.items())
    return columns_width(
        [
            first,
            *(
                share * _WEIGHTS[key] if key in _WEIGHTS else need
                for key, need in needs.items()
            ),
        ]
    )


class GriesserPanel:
    def __init__(self) -> None:
        self.sessions = GriesserSessions()

    def render(self, device: Device, project: ProjectService) -> None:
        session = self.sessions.of(project, device.node_id)
        view = session.view()
        imgui.push_id(f"griesser_{project.generation}_{device.node_id}")
        try:
            for notice in view.notices:
                if notice.kind == "hint":
                    imgui.text_wrapped(notice.text)
                    continue
                imgui.push_style_color(imgui.Col_.text, status_color(notice.kind))
                imgui.text_wrapped(notice.text)
                imgui.pop_style_color()
            for table in view.blocks:
                self._table(session, table)
        finally:
            imgui.pop_id()

    def _table(self, session: GriesserSession, table: TableView) -> None:
        if not begin_data_table(
            table.key,
            len(table.columns) + 1,
            _TABLE_FLAGS,
            scroll_when_narrow=True,
            needed_width=_needed_width(table),
        ):
            return
        fixed = imgui.TableColumnFlags_.width_fixed
        imgui.table_setup_column(table.row_title, fixed)
        for column in table.columns:
            name = column.text or f"##{column.key}"
            if (weight := _WEIGHTS.get(column.key)) is None:
                imgui.table_setup_column(name, fixed)
            else:
                stretch = imgui.TableColumnFlags_.width_stretch
                imgui.table_setup_column(name, stretch, weight)
        data_table_headers()
        for row in table.rows:
            imgui.push_id(row.key)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(row.text)
            for column, cell in zip(table.columns, row.cells, strict=True):
                imgui.table_next_column()
                if cell.action is not None:
                    if self._button(cell.action):
                        session.run(row.key, cell.action.key)
                elif cell.input is not None:
                    picked = self._combo(column, cell, cell.input)
                    if picked is not None:
                        session.choose(row.key, column.key, picked)
                else:
                    imgui.align_text_to_frame_padding()
                    imgui.text(cell.text)
            imgui.pop_id()
        imgui.end_table()

    @staticmethod
    def _button(action: ActionView) -> bool:
        imgui.begin_disabled(not action.enabled)
        pressed = imgui.button(action.text)
        imgui.end_disabled()
        note = action.note if action.enabled else action.reason
        if note and imgui.is_item_hovered(
            imgui.HoveredFlags_.for_tooltip | imgui.HoveredFlags_.allow_when_disabled
        ):
            imgui.set_tooltip(note)
        return pressed and action.enabled

    @staticmethod
    def _combo(
        column: ColumnView, cell: CellView, field: InputView
    ) -> InputValue | None:
        """The value of the choice picked in the drop-down; the current one again only where
        that does something."""
        picked: InputValue | None = None
        imgui.set_next_item_width(-1)
        if begin_combo(f"##{field.key}", cell.text):
            groups: dict[str, list[ChoiceView]] = {}
            for choice in (*column.choices, *field.choices):
                groups.setdefault(choice.group, []).append(choice)
            for group, choices in groups.items():
                if group:
                    imgui.separator_text(group)
                for choice in choices:
                    current = choice.value == field.value
                    if combo_entry(f"{choice.text}##{choice.value}", current) and (
                        field.again or not current
                    ):
                        picked = choice.value
            end_combo()
        elif cell.note:
            imgui.set_item_tooltip(cell.note)
        return picked
