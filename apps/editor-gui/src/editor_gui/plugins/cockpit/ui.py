"""Commissioning cockpit: a site-wide device table with catalog/health status and jump-to-device."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from imgui_bundle import imgui

from editor_gui.plugins.cockpit.service import (
    CockpitRow,
    CockpitService,
    Column,
    sort_rows,
)
from editor_gui.plugins.cockpit.strings import S
from editor_gui.plugins.health.ui import SEVERITY_KIND
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.description import (
    description_icon,
    description_icon_width,
    is_secure_device,
    secure_icon,
    secure_icon_width,
    shows_description_icon,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import same_line_if_fits
from editor_gui.widgets.tables import (
    SORT_ARROW_SCALE,
    begin_data_table,
    columns_width,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.text_util import text_clipped_tooltip
from xknxeditor.app.local_time import stamp_text
from xknxeditor.app.word_search import Words, has_words, search_words


def _one_line(text: str) -> str:
    """``text`` without line breaks: every row of a clipped table is one line high."""
    return text.strip("\n").replace("\n", " ")


class CockpitPanel:
    def __init__(
        self,
        service: CockpitService,
        on_select: Callable[[int], None],
        is_open: Callable[[], bool],
        on_show_space: Callable[[int], None],
        on_select_devices: Callable[[int, list[int]], None] = lambda _primary, _ids: (
            None
        ),
        get_selected: Callable[[], tuple[int | None, frozenset[int]]] = lambda: (
            None,
            frozenset(),
        ),
    ) -> None:
        """``on_select`` opens a device and selects it alone; ``on_select_devices`` only selects:
        the one the editor shows, and all. ``get_selected``: those of the project."""
        self._service = service
        self._on_select = on_select
        self._is_open = is_open
        self._on_show_space = on_show_space
        self._on_select_devices = on_select_devices
        self._get_selected = get_selected
        # The device chosen last without Shift, where a range starts, and the selection then left:
        # another one was made elsewhere, and its range starts at the device shown.
        self._start: int | None = None
        self._left: frozenset[int] = frozenset()
        # What was selected when the menu of a row was opened, and where a range started.
        self._before_menu: tuple[frozenset[int], int | None] = (frozenset(), None)
        self._filter = ""
        self._attention_only = False
        self._sort: tuple[int, bool] = (0, False)
        self._sorted_source: list[CockpitRow] | None = None
        self._sorted: list[CockpitRow] = []
        # Of the frame being drawn: the rows the filter shows, in their order, and the devices
        # selected.
        self._shown: list[CockpitRow] = []
        self._selected: frozenset[int] = frozenset()

    def render(self) -> None:
        if not self._is_open():
            imgui.text_disabled(S.COCKPIT_EMPTY)
            return
        skipped = self._service.skipped_count()
        if skipped:
            imgui.text_colored(
                status_color("warning"),
                S.COCKPIT_SKIPPED(skipped).format(count=skipped),
            )
        _, self._attention_only = checkbox(
            S.COCKPIT_ATTENTION_ONLY, self._attention_only
        )
        count = len(self._get_selected()[1])
        if count > 1:
            text = S.COCKPIT_SELECTED(count).format(count=count)
            same_line_if_fits(imgui.calc_text_size(text).x)
            imgui.text_disabled(text)
        self._filter = filter_box("##cockpit_filter", S.COCKPIT_SEARCH, self._filter)

        self._render_table(search_words(self._filter))

    def _sorted_rows(self) -> list[CockpitRow]:
        specs = imgui.table_get_sort_specs()
        if specs is not None and specs.specs_dirty:
            if specs.specs_count:
                column = specs.get_specs(0)
                self._sort = (
                    column.column_index,
                    column.get_sort_direction() == imgui.SortDirection.descending,
                )
            specs.specs_dirty = False
            self._sorted_source = None
        rows = self._service.rows()
        if rows is not self._sorted_source:
            self._sorted = sort_rows(rows, *self._sort)
            self._sorted_source = rows
        return self._sorted

    def _matches(self, r: CockpitRow, words: Words) -> bool:
        if self._attention_only and not r.needs_attention:
            return False
        return not words or has_words(words, r.search_text)

    def _render_table(self, words: Words) -> None:
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.scroll_x
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.sortable
            | imgui.TableFlags_.reorderable
            | imgui.TableFlags_.hideable
        )
        # In the order of ``Column``: label, least width, share of the space left.
        columns = (
            (S.COCKPIT_COL_ADDRESS, 62.0, 0.0),
            (S.COCKPIT_COL_NAME, 160.0, 0.3),
            (S.COCKPIT_COL_ROOM, 110.0, 0.2),
            (S.COCKPIT_COL_PRODUCT, 150.0, 0.3),
            (S.COCKPIT_COL_LOADED, 104.0, 0.0),
            (S.COCKPIT_COL_LAST_DOWNLOAD, 130.0, 0.0),
            (S.COCKPIT_COL_SERIAL_NUMBER, 110.0, 0.0),
            (S.COCKPIT_COL_STATUS, 184.0, 0.2),
        )
        hidden_at_first = (Column.LAST_DOWNLOAD, Column.SERIAL_NUMBER)
        avail = imgui.get_content_region_avail()
        style = imgui.get_style()
        sort_arrow = imgui.get_font_size() * SORT_ARROW_SCALE + style.frame_padding.x
        widths = [
            max(px(minimum), imgui.calc_text_size(label).x + sort_arrow)
            for label, minimum, _share in columns
        ]
        shown = [w for i, w in enumerate(widths) if i not in hidden_at_first]
        extra = max(0.0, avail.x - columns_width(shown) - style.scrollbar_size)
        # The settings of the columns are stored by this ID and the position of the column: other
        # columns, or others in their place, need a new one.
        if not begin_data_table("##cockpit_rooms", len(columns), flags):
            return
        imgui.table_setup_scroll_freeze(0, 1)
        for i, ((label, _minimum, share), width) in enumerate(
            zip(columns, widths, strict=True)
        ):
            column_flags = imgui.TableColumnFlags_.width_fixed
            if i == Column.ADDRESS:
                # Always there: it takes the clicks of the whole row.
                column_flags |= imgui.TableColumnFlags_.default_sort
                column_flags |= imgui.TableColumnFlags_.no_hide
            elif i in hidden_at_first:
                column_flags |= imgui.TableColumnFlags_.default_hide
            imgui.table_setup_column(label, column_flags, width + extra * share)
        data_table_headers()
        rows = [r for r in self._sorted_rows() if self._matches(r, words)]
        self._shown = rows
        self._selected = self._get_selected()[1]
        # Only while the table has the keyboard, and not a field above it.
        if not imgui.get_io().want_text_input and imgui.shortcut(
            int(imgui.Key.mod_ctrl) | int(imgui.Key.a)
        ):
            self._select_all()
        clipper = imgui.ListClipper()
        clipper.begin(len(rows))
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                self._render_row(rows[i])
        imgui.end_table()

    def _render_row(self, r: CockpitRow) -> None:
        imgui.table_next_row()
        imgui.table_set_column_index(Column.ADDRESS)
        # Named by the device, not by its place: a click ends on the device it began on, also when
        # the rows changed under the mouse meanwhile.
        if row_selectable(
            f"{r.address_text or '-'}##cockpit{r.node_id}",
            r.node_id in self._selected,
            imgui.SelectableFlags_.span_all_columns,
        )[0]:
            self._choose(r)
        self._render_menu(r)
        # A cell that does not show is left out: a tooltip asked for in it would be the one of
        # the cell before.
        if imgui.table_set_column_index(Column.NAME):
            self._render_name(r)
        if imgui.table_set_column_index(Column.ROOM):
            text_clipped_tooltip(_one_line(r.room) or "-", disabled=True)
            if r.place is not None and imgui.is_item_hovered():
                imgui.set_tooltip(" / ".join(r.place.path))
        if imgui.table_set_column_index(Column.PRODUCT):
            text_clipped_tooltip(_one_line(r.product) or "-", disabled=True)
        if imgui.table_set_column_index(Column.LOADED):
            text_clipped_tooltip(r.commissioning or "-", disabled=True)
            if r.commissioning_tooltip and imgui.is_item_hovered():
                imgui.set_tooltip(r.commissioning_tooltip)
        if imgui.table_set_column_index(Column.LAST_DOWNLOAD):
            text_clipped_tooltip(stamp_text(r.last_download), disabled=True)
        if imgui.table_set_column_index(Column.SERIAL_NUMBER):
            text_clipped_tooltip(r.serial_number or "-", disabled=True)
        if imgui.table_set_column_index(Column.STATUS):
            self._render_status(r)

    def _choose(self, r: CockpitRow) -> None:
        """The row was clicked: alone it opens the device; with Ctrl it is added or taken out, with
        Shift the range up to it is selected (added with both)."""
        io = imgui.get_io()
        ctrl = io.key_ctrl or io.key_super
        node_id = r.node_id
        # One without product data cannot be selected, as in the Topology tree: opening it says
        # so.
        if r.product_data_missing or not (ctrl or io.key_shift):
            self._on_select(node_id)
            if not r.product_data_missing:
                self._remember(node_id)
            return
        primary, selected = self._get_selected()
        if io.key_shift:
            self._select_range(
                self._range_start(), node_id, selected if ctrl else frozenset()
            )
        elif node_id in selected:
            left = selected - {node_id}
            if primary is None or primary not in left:
                primary = min(left, default=node_id)
            self._select(primary, left, start=node_id)
        else:
            self._select(node_id, selected | {node_id}, start=node_id)

    def _select(self, primary: int, node_ids: Iterable[int], start: int | None) -> None:
        self._on_select_devices(primary, sorted(node_ids))
        self._remember(start)

    def _remember(self, start: int | None) -> None:
        self._start = start
        self._left = self._get_selected()[1]

    def _range_start(self) -> int | None:
        primary, selected = self._get_selected()
        return self._start if selected == self._left else primary

    def _select_range(
        self, start: int | None, node_id: int, more: frozenset[int]
    ) -> None:
        """Select the devices shown from ``start`` to ``node_id``, and ``more``. Without ``start``
        among them, only ``node_id``."""
        order = [r.node_id for r in self._shown]
        end = order.index(node_id)
        begin = order.index(start) if start in order else end
        low, high = sorted((begin, end))
        found = {
            r.node_id for r in self._shown[low : high + 1] if not r.product_data_missing
        }
        # The next range starts at the same device.
        self._select(node_id, found | more, start=order[begin])

    def _select_all(self) -> None:
        """Select what the filter shows."""
        found = [r.node_id for r in self._shown if not r.product_data_missing]
        if not found:
            return
        primary = self._get_selected()[0]
        if primary is None or primary not in found:
            primary = found[0]
        self._select(primary, found, start=primary)

    def _render_menu(self, r: CockpitRow) -> None:
        if r.product_data_missing and r.place is None:
            return  # nothing to offer
        if not imgui.begin_popup_context_item(f"##cockpit_menu{r.node_id}"):
            return
        if imgui.is_window_appearing() and not r.product_data_missing:
            selected = self._get_selected()[1]
            self._before_menu = selected, self._range_start()
            if r.node_id not in selected:
                self._select(r.node_id, (r.node_id,), start=r.node_id)
        several = not r.product_data_missing and len(self._get_selected()[1]) > 1
        if r.place is not None and not several:
            if imgui.menu_item(S.COCKPIT_SHOW_ROOM, "", False)[0]:
                self._on_show_space(r.place.space_id)
            if not r.product_data_missing:
                imgui.separator()
        if not r.product_data_missing:
            self._render_selection_items(r.node_id)
        imgui.end_popup()

    def _render_selection_items(self, node_id: int) -> None:
        """What Ctrl+click and Shift+click do, for touch, which has no keys. They go on from what
        was selected before the menu was opened, which selected this device alone."""
        before, start = self._before_menu
        if node_id not in before:
            if imgui.menu_item(S.COCKPIT_ADD_TO_SELECTION, "", False, bool(before))[0]:
                self._select(node_id, before | {node_id}, start=node_id)
        elif imgui.menu_item(
            S.COCKPIT_REMOVE_FROM_SELECTION, "", False, len(before) > 1
        )[0]:
            left = before - {node_id}
            primary = self._get_selected()[0]
            if primary is None or primary not in left:
                primary = min(left)
            self._select(primary, left, start=node_id)
        can_extend = start != node_id and any(r.node_id == start for r in self._shown)
        if imgui.menu_item(S.COCKPIT_SELECT_UP_TO_HERE, "", False, can_extend)[0]:
            self._select_range(start, node_id, frozenset())

    def _render_name(self, r: CockpitRow) -> None:
        secure = is_secure_device(r.node_id)
        name, description = _one_line(r.name), _one_line(r.description)
        long_description = shows_description_icon(r.description)
        if secure or long_description:
            # The KNX Data Secure shield and the description's icon at the end of the cell, the
            # name (and a short description) clipped before them.
            spacing = imgui.get_style().item_inner_spacing.x
            icons_w = (secure_icon_width() if secure else 0.0) + (
                description_icon_width() if long_description else 0.0
            )
            if secure and long_description:
                icons_w += spacing
            start = imgui.get_cursor_screen_pos().x
            end = start + imgui.get_content_region_avail().x
            icon_x = max(start, end - icons_w)
            room = max(0.0, icon_x - spacing - start)
            text_clipped_tooltip(name, width=room)
            used = imgui.calc_text_size(name).x + imgui.get_style().item_spacing.x
            if description and not long_description and used < room:
                # A short description inline after the name, dimmed.
                imgui.same_line()
                text_clipped_tooltip(description, disabled=True, width=room - used)
            if secure:
                secure_icon(x=icon_x)
                icon_x += secure_icon_width() + spacing
            if long_description:
                description_icon(r.description, x=icon_x)
        elif description:
            # A short description inline after the name.
            text_clipped_tooltip(name)
            imgui.same_line()
            imgui.text_disabled(description)
        else:
            text_clipped_tooltip(name)

    def _render_status(self, r: CockpitRow) -> None:
        if r.needs_attention:
            sev = r.top_severity
            kind = SEVERITY_KIND[sev] if sev is not None else "warning"
            imgui.push_style_color(imgui.Col_.text, status_color(kind))
            text_clipped_tooltip(_one_line(r.issue_summary))
            imgui.pop_style_color()
            if imgui.is_item_hovered():
                imgui.set_tooltip(r.issue_tooltip)
        else:
            imgui.text_colored(status_color("success"), S.COCKPIT_OK)
