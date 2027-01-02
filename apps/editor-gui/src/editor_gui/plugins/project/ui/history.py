"""The History panel: the project's steps, newest first, and the way back to any of them.

A step is selected with a click (or a tap); Restore above the list (a double click, or Restore in
the step's context menu) brings the project back to it. The current state is marked with an
arrow in its own column; undone steps after it are grey until a new change drops them. A text
the row cuts off shows whole in a tooltip and at the top of the step's context menu.
"""

import datetime
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from itertools import accumulate

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.imgui_context import current_context
from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import close_dialogs_here
from editor_gui.widgets.project_session import (
    GetSession,
    SessionWatch,
    one_session,
)
from editor_gui.widgets.tables import row_selectable
from editor_gui.widgets.tree import header_arrow, header_title_offset
from xknxeditor.app.local_time import recent_text
from xknxeditor.app.plugins.project.history import HistoryEntry as HistoryEntry

# Where the step's text in its context menu wraps, in font heights.
_MENU_TEXT_EMS = 25
# What the places of the steps depend on besides the steps: see HistoryPanel._laid_out.
_LayoutKey = tuple[float, float, float, float, datetime.date]


def history_time_text(
    moment: datetime.datetime | None, now: datetime.datetime | None = None
) -> str:
    """When a history step was made, in local time in the regional formats: the time of day for
    a step of today, else the date too; "" when unknown."""
    return "" if moment is None else recent_text(moment, now)


def _row_height(text: str) -> float:
    """How high the row of a step with ``text`` is: as a section header, more with several
    lines."""
    height = imgui.get_frame_height()
    if "\n" not in text:
        return height
    style = imgui.get_style()
    lines = imgui.calc_text_size(text).y
    return max(height, style.frame_padding.y + lines + style.cell_padding.y)


class _Layout:
    """Where the steps are in the list, worked out once for each list of them."""

    def __init__(
        self,
        entries: list[HistoryEntry],
        key: _LayoutKey,
        time_text: Callable[[datetime.datetime | None], str],
    ) -> None:
        self.entries = entries
        self.key = key
        # The place of each step in the list, by its id.
        self.index = {entry.id: i for i, entry in enumerate(entries)}
        # The top of each row below the top of the first one, then the bottom of the last.
        self.tops = list(
            accumulate((_row_height(e.display_text) for e in entries), initial=0.0)
        )
        # The width of the widest time.
        self.time_width = max(
            imgui.calc_text_size(text).x
            for text in {time_text(entry.timestamp) for entry in entries}
        )

    def rows(self, top: float, bottom: float) -> range:
        """The rows between ``top`` and ``bottom`` (as in ``tops``), and one more on each side:
        the arrow keys move to it."""
        first = bisect_right(self.tops, top) - 2
        last = bisect_left(self.tops, bottom) + 1
        return range(max(first, 0), min(last, len(self.entries)))


class HistoryPanel:
    def __init__(
        self,
        get_entries: Callable[[], list[HistoryEntry]],
        get_cursor: Callable[[], int],
        on_jump_to: Callable[[int], None],
        get_session: GetSession = one_session,
    ) -> None:
        self._session = SessionWatch(get_session)
        self._get_entries = get_entries
        self._get_cursor = get_cursor
        self._on_jump_to = on_jump_to
        # The step selected in the list (None: none).
        self.selected: int | None = None
        # The shown time of each step, made once per day (the panel renders every frame).
        self._times: dict[datetime.datetime, str] = {}
        self._times_day: datetime.date | None = None
        self._layout: _Layout | None = None
        # The steps the keyboard is on and whose context menu is open: drawn also out of view.
        self._focused: int | None = None
        self._menu: int | None = None

    def _time_text(self, moment: datetime.datetime | None) -> str:
        if moment is None:
            return ""
        today = datetime.date.today()
        if today != self._times_day:
            self._times, self._times_day = {}, today
        text = self._times.get(moment)
        if text is None:
            text = self._times[moment] = history_time_text(moment)
        return text

    def restorable(self, cursor: int) -> bool:
        """Whether Restore can bring the project to the selected step (not the current one)."""
        return self.selected is not None and self.selected != cursor

    def restore(self, entry_id: int) -> None:
        """Bring the project back (or forward) to the step ``entry_id``."""
        self._on_jump_to(entry_id)
        self.selected = None

    def render(self) -> None:
        if self._session.switched():
            # The steps are numbered from 1 in every project.
            close_dialogs_here()
            self.selected = self._focused = self._menu = None
        entries = self._get_entries()
        cursor = self._get_cursor()

        if not entries:
            imgui.text_disabled(S.HISTORY_NO_HISTORY)
            return
        layout = self._laid_out(entries)
        if self.selected not in layout.index:
            self.selected = None

        self._render_toolbar(cursor)
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.sizing_fixed_fit
            | imgui.TableFlags_.no_saved_settings
        )
        content_x = imgui.get_cursor_screen_pos().x
        if not imgui.begin_table("##history", 2, flags, imgui.ImVec2(0.0, 0.0)):
            return
        # As wide as with every row drawn: the texts stay in place while the list scrolls.
        imgui.table_setup_column(
            "",
            imgui.TableColumnFlags_.width_fixed,
            header_title_offset() + layout.time_width,
        )
        imgui.table_setup_column("", imgui.TableColumnFlags_.width_stretch)
        end = 0
        for i in self._rows_to_draw(layout):
            self._skip_rows(layout, end, i)
            self._render_row(entries[i], entries[i].id == cursor, content_x)
            end = i + 1
        self._skip_rows(layout, end, len(entries))
        imgui.end_table()

    def _laid_out(self, entries: list[HistoryEntry]) -> _Layout:
        """Where ``entries`` are: worked out anew for another list (the service returns the same
        one until something changes), font size or day."""
        style = imgui.get_style()
        key = (
            imgui.get_font_size(),
            imgui.get_frame_height(),
            style.frame_padding.y,
            style.cell_padding.y,
            datetime.date.today(),
        )
        layout = self._layout
        if layout is None or layout.entries is not entries or layout.key != key:
            layout = self._layout = _Layout(entries, key, self._time_text)
        return layout

    def _rows_to_draw(self, layout: _Layout) -> list[int]:
        """The rows in view, and those needed wherever the list is scrolled: the one the keyboard
        is on, the one whose context menu is open (it closes when its row is not drawn) and,
        while a pressed key looks for the row to move to, those around its target and both ends
        of the list (Home, End, Tab). ``imgui.ListClipper`` does the same, but only for rows of
        one height."""
        window = internal.get_current_window()
        start = imgui.get_cursor_screen_pos().y
        clip = window.clip_rect
        rows = set(layout.rows(clip.min.y - start, clip.max.y - start))
        for entry_id in (self._focused, self._menu):
            if entry_id in layout.index:
                rows.add(layout.index[entry_id])
        context = current_context()
        focused = context.nav_window
        if (
            context.nav_move_scoring_items
            and focused is not None  # pyright: ignore[reportUnnecessaryComparison]
            and focused.id_ == window.id_
        ):
            target = context.nav_scoring_rect
            rows.update(layout.rows(target.min.y - start, target.max.y - start))
            rows.update((0, len(layout.entries) - 1))
        return sorted(rows)

    @staticmethod
    def _skip_rows(layout: _Layout, first: int, end: int) -> None:
        """Leave the room of the rows from ``first`` to before ``end`` empty."""
        if first >= end:
            return
        imgui.table_next_row(0, layout.tops[end] - layout.tops[first])
        # The row after them keeps its background of the alternating ones.
        internal.get_current_table().row_bg_color_counter += end - first - 1

    def _render_toolbar(self, cursor: int) -> None:
        enabled = self.restorable(cursor)
        imgui.begin_disabled(not enabled)
        clicked = imgui.button(S.HISTORY_REVERT)
        imgui.end_disabled()
        if not enabled and imgui.is_item_hovered(
            imgui.HoveredFlags_.allow_when_disabled
        ):
            imgui.set_tooltip(S.HISTORY_RESTORE_HINT)
        if clicked and enabled and self.selected is not None:
            self.restore(self.selected)

    def _render_row(
        self, entry: HistoryEntry, is_current: bool, content_x: float
    ) -> None:
        """A step as a row as high as a section header; the current one with the header's
        arrow, in the header's place, and the texts where a header's title starts."""
        style = imgui.get_style()
        height = imgui.get_frame_height()
        imgui.table_next_row(0, height)
        imgui.table_set_column_index(0)
        top = imgui.get_cursor_screen_pos().y - style.cell_padding.y
        flags = (
            imgui.SelectableFlags_.span_all_columns
            | imgui.SelectableFlags_.allow_double_click
        )
        if row_selectable(
            f"##history_{entry.id}",
            self.selected == entry.id,
            flags,
            imgui.ImVec2(0.0, height - 2 * style.cell_padding.y),
        )[0]:
            self.selected = entry.id
            if (
                imgui.is_mouse_double_clicked(imgui.MouseButton_.left)
                and not is_current
            ):
                self.restore(entry.id)
        if imgui.is_item_focused():
            self._focused = entry.id
        elif self._focused == entry.id:
            self._focused = None
        text = entry.display_text
        if entry.origin == "mcp":
            text = S.HISTORY_MCP.format(label=text)
        if imgui.begin_popup_context_item(f"##history_menu_{entry.id}"):
            self.selected = self._menu = entry.id
            # The whole text, also where the row cuts it off (touch screens have no tooltip).
            imgui.push_text_wrap_pos(imgui.get_font_size() * _MENU_TEXT_EMS)
            imgui.text_disabled(text)
            imgui.pop_text_wrap_pos()
            imgui.separator()
            if imgui.menu_item(S.HISTORY_REVERT, "", False, not is_current)[0]:
                self.restore(entry.id)
            imgui.end_popup()
        elif self._menu == entry.id:
            self._menu = None
        text_x = content_x + header_title_offset()
        if is_current:
            header_arrow(content_x, top, imgui.get_color_u32(status_color("success")))
            if imgui.is_mouse_hovering_rect(
                imgui.ImVec2(content_x, top), imgui.ImVec2(text_x, top + height)
            ):
                imgui.set_tooltip(S.HISTORY_CURRENT)
        if entry.reverted:
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
            )
        # The texts in the middle of the row, as a header's title.
        text_y = top + style.frame_padding.y
        imgui.set_cursor_screen_pos(imgui.ImVec2(text_x, text_y))
        imgui.text_disabled(self._time_text(entry.timestamp))
        imgui.table_set_column_index(1)
        imgui.set_cursor_screen_pos(
            imgui.ImVec2(imgui.get_cursor_screen_pos().x, text_y)
        )
        cut_off = imgui.calc_text_size(text).x > imgui.get_content_region_avail().x
        imgui.text(text)
        if cut_off and imgui.is_item_hovered():
            imgui.set_tooltip(text)
        if entry.reverted:
            imgui.pop_style_color()
