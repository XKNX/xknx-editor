"""The coupler filter-table dialog: the group addresses a coupler routes, with export.

Mirrors ETS's "Preview Filter Table": the computed routing set (which group addresses cross the
coupler), read-only, for inspection and export. The table itself is programmed into the coupler by
a download; this only shows and exports it."""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    begin_dialog,
    dialog_buttons,
    dialog_room,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.dpt_value import dpt_label
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.text_util import text_clipped_tooltip
from xknxeditor.proj.core.whole_file import write_whole_text

if TYPE_CHECKING:
    from editor_gui.plugins.project.service import CouplerFilterTable

# The dialog's width and the table's height, at 100 % scaling.
DIALOG_WIDTH = 640.0
TABLE_HEIGHT = 320.0


class FilterTableDialog:
    """A modal listing a coupler's routed group addresses, with "Export…" to CSV.

    ``get_table`` computes the table for a device node id (None for a device that is no coupler)."""

    def __init__(self, get_table: Callable[[int], CouplerFilterTable | None]) -> None:
        self._get_table = get_table
        self._pending: int | None = None
        self._table: CouplerFilterTable | None = None
        self._save: file_dialogs.SaveFileDialog | None = None
        self._error = ""

    def open(self, node_id: int) -> None:
        """Open the dialog for the coupler ``node_id`` (ignored when it is no coupler)."""
        table = self._get_table(node_id)
        if table is None:
            return
        self._table = table
        self._pending = node_id
        self._error = ""

    def render(self) -> None:
        """Draw the dialog; call once per frame in the window that opens it."""
        self._poll_save()
        if self._pending is not None:
            imgui.open_popup(S.FILTER_TABLE_TITLE)
            self._pending = None
        table = self._table
        if table is None:
            return
        # A fixed width: fitted to its content, the dialog took the width of the rows in view and
        # changed it while the table scrolled. The table fills it; long texts are clipped.
        if not begin_dialog(S.FILTER_TABLE_TITLE, width=DIALOG_WIDTH):
            return
        heading = f"{table.device_address}  {table.device_name}".strip()
        text_clipped_tooltip(heading)
        imgui.spacing()
        if not table.entries:
            imgui.text_disabled(S.FILTER_TABLE_EMPTY)
        else:
            imgui.text_disabled(
                f"{S.FILTER_TABLE_GROUP_ADDRESSES} ({len(table.entries)})"
            )
            self._render_table(table)
        if self._error:
            imgui.spacing()
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._error)
            imgui.pop_text_wrap_pos()
        clicked = dialog_buttons(S.FILTER_TABLE_EXPORT, S.BTN_CLOSE)
        if clicked == 0:
            self._save = file_dialogs.save_file(
                S.FILTER_TABLE_EXPORT,
                default_path=f"filter-table-{table.device_address}.csv",
                filters=["CSV", "*.csv"],
            )
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _render_table(self, table: CouplerFilterTable) -> None:
        flags = (
            imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.scroll_y
        )
        # As high as the screen leaves room for, below the buttons too (a phone).
        height = min(px(TABLE_HEIGHT), dialog_room(120.0))
        if not begin_data_table("filter_table", 3, flags, imgui.ImVec2(0.0, height)):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        imgui.table_setup_column(S.GA_WRITE_ADDRESS, stretch, 0.2)
        imgui.table_setup_column(S.FILTER_TABLE_NAME, stretch, 0.55)
        imgui.table_setup_column(S.GA_WRITE_DPT, stretch, 0.25)
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(table.entries))
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                entry = table.entries[i]
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                imgui.text_unformatted(entry.address)
                imgui.table_set_column_index(1)
                text_clipped_tooltip(entry.name)
                imgui.table_set_column_index(2)
                text_clipped_tooltip(dpt_label(entry.datapoint_type))
        imgui.end_table()

    def _poll_save(self) -> None:
        if self._save is None or not self._save.ready():
            return
        path = self._save.result()
        self._save = None
        if path and self._table is not None:
            try:
                write_whole_text(path, _csv(self._table), newline="")
                self._error = ""
            except OSError as exc:
                self._error = str(exc)


def _safe_cell(text: str) -> str:
    """A CSV cell that a spreadsheet will not run as a formula: a leading =, +, -, @, tab,
    carriage return or newline (through which formula injection works) is prefixed with an
    apostrophe."""
    if text[:1] in ("=", "+", "-", "@", "\t", "\r", "\n"):
        return "'" + text
    return text


def _csv(table: CouplerFilterTable) -> str:
    """The filter table as CSV: a header row, then one row per routed group address."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([S.GA_WRITE_ADDRESS, S.FILTER_TABLE_NAME, S.GA_WRITE_DPT])
    for entry in table.entries:
        writer.writerow(
            [
                _safe_cell(entry.address),
                _safe_cell(entry.name),
                _safe_cell(dpt_label(entry.datapoint_type)),
            ]
        )
    return buffer.getvalue()
