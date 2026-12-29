from __future__ import annotations

import time
from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui.plugins.logger.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.combo import combo
from editor_gui.widgets.description import wrapped_tooltip
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import same_line_if_fits
from editor_gui.widgets.icon_button import (
    ICON_CLEAR,
    ICON_COPY,
    ICON_DEBUG,
    ICON_ERROR,
    ICON_INFO,
    ICON_WARNING,
    icon_button,
    icon_button_width,
)
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.text_util import text_clipped_tooltip
from xknxeditor.app.local_time import WIDEST, time_text
from xknxeditor.app.plugins.logger.service import LogRecord, log_text

# The status color (see ``status_color``) of the levels that report a problem.
_LEVEL_STATUS = {"warning": "warning", "error": "error", "critical": "error"}


def level_color(level: str) -> imgui.ImVec4:
    """The text color of a record of ``level``: a warning or error in its status color, a debug
    record dimmed, any other in the normal text color."""
    kind = _LEVEL_STATUS.get(level)
    if kind is not None:
        return status_color(kind)
    style = imgui.get_style()
    return style.color_(
        imgui.Col_.text_disabled if level == "debug" else imgui.Col_.text
    )


# Each level's icon (the ones Health shows its kinds with, and a bug for debug records) and the
# status colour it is drawn in (None: dimmed).
_LEVEL_ICON: dict[str, tuple[str, str | None]] = {
    "debug": (ICON_DEBUG, None),
    "info": (ICON_INFO, "info"),
    "warning": (ICON_WARNING, "warning"),
    "error": (ICON_ERROR, "error"),
    "critical": (ICON_ERROR, "error"),
}


def level_icon_width() -> float:
    """The width of the level column: the widest of the icons."""
    return max(imgui.calc_text_size(icon).x for icon, _ in _LEVEL_ICON.values())


def level_icon(level: str) -> None:
    """The icon of a record's ``level``, centred in its column, with the level's name as
    tooltip."""
    icon, kind = _LEVEL_ICON.get(level, _LEVEL_ICON["info"])
    x = imgui.get_cursor_pos_x()
    imgui.set_cursor_pos_x(x + (level_icon_width() - imgui.calc_text_size(icon).x) / 2)
    if kind is None:
        imgui.text_disabled(icon)
    else:
        imgui.text_colored(status_color(kind), icon)
    if imgui.is_item_hovered():
        imgui.set_tooltip(_level_name(level))


def _level_name(level: str) -> str:
    """The name of ``level`` as the level filter shows it."""
    return {
        "debug": S.LEVEL_DEBUG,
        "info": S.LEVEL_INFO,
        "warning": S.LEVEL_WARNING,
        "error": S.LEVEL_ERROR,
        "critical": S.LEVEL_ERROR,
    }.get(level, level)


# How much of an entry its tooltip shows; the copied log has all of it.
_TOOLTIP_LENGTH = 4_000

# How long the row of an entry that was jumped to is highlighted, in seconds.
_HIGHLIGHT_SECONDS = 2.0

_LEVEL_RANK = {"debug": 0, "info": 1, "warning": 2, "error": 3, "critical": 4}
# (label, minimum rank) options for the level filter dropdown. "Debug" (rank 0) is the lowest, so it
# shows every record incl. the package traces; the levels above it hide progressively more.
# The level filter: the shown name and the lowest level rank it shows.
_LEVEL_OPTIONS: list[tuple[Callable[[], str], int]] = [
    (lambda: S.LEVEL_DEBUG, 0),
    (lambda: S.LEVEL_INFO, 1),
    (lambda: S.LEVEL_WARNING, 2),
    (lambda: S.LEVEL_ERROR, 3),
]


class LogPanel:
    def __init__(
        self,
        get_records: Callable[[], list[LogRecord]],
        get_records_version: Callable[[], int],
        on_clear: Callable[[], None],
    ) -> None:
        self._get_records = get_records
        self._get_records_version = get_records_version
        self._on_clear = on_clear
        self._filter_text = ""
        self._prev_scroll_max = 0.0
        self._last_count = 0
        # Default to Info: the many DEBUG traces (programming/download/myknx/export) are captured but
        # hidden until the user selects "Debug", keeping normal operation readable.
        self._min_level_idx = 1  # index into _LEVEL_OPTIONS ("Info")
        # Filtered view cached so the per-frame render does not re-scan every record (substring match
        # across all payload values) while the always-visible log panel idles. Keyed by the service's
        # monotonic record version (get_records() returns a fresh list each call, so its id/length is
        # not a safe signal) plus the filter text and level.
        self._filtered_key: tuple[int, str, int] | None = None
        self._filtered_cache: list[LogRecord] = []
        # The entry jumped to: whether the table still has to scroll to it, and until when it is
        # highlighted (``time.monotonic``).
        self._target: LogRecord | None = None
        self._scroll_to_target = False
        self._highlight_until = 0.0

    def show(self, record: LogRecord) -> None:
        """Scroll to ``record`` and highlight it, once the table is drawn. A filter or a level
        that hides it is taken back."""
        if not self._compute_filtered([record]):
            self._filter_text = ""
        if not self._compute_filtered([record]):
            self._min_level_idx = _LEVEL_RANK.get(record.level, 1)
        self._target, self._scroll_to_target = record, True

    def render(self) -> None:
        self._render_toolbar()
        self._render_table()

    def _filtered_records(self) -> list[LogRecord]:
        key = (
            self._get_records_version(),
            self._filter_text.lower(),
            self._min_level_idx,
        )
        if self._filtered_key != key:
            self._filtered_cache = self._compute_filtered(self._get_records())
            self._filtered_key = key
        return self._filtered_cache

    def _compute_filtered(self, records: list[LogRecord]) -> list[LogRecord]:
        min_rank = _LEVEL_OPTIONS[self._min_level_idx][1]
        if min_rank:
            records = [r for r in records if _LEVEL_RANK.get(r.level, 1) >= min_rank]
        if not self._filter_text:
            return records
        fl = self._filter_text.lower()
        return [
            r
            for r in records
            if fl in r.full_text.lower()
            or fl in "".join(r.line_parts).lower()
            or fl in r.plugin.lower()
            or fl in r.level.lower()
        ]

    def _record_as_text(self, record: LogRecord) -> str:
        return record.as_text()

    def _render_toolbar(self) -> None:
        records = self._get_records()
        total = len(records)
        shown = len(self._filtered_records())
        # The count on the line of the fields after it: the entries shown and all of them while
        # the filter or the level hides some, else all of them.
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(f"{shown}/{total}" if shown != total else str(total))
        if imgui.is_item_hovered():
            tip = S.LOG_ENTRIES(total).format(count=total)
            if shown != total:
                tip += "\n" + S.LOG_ENTRIES_SHOWN(shown).format(count=shown)
            imgui.set_tooltip(tip)
        imgui.same_line()
        # The filter with its "x" that clears it, as the other filter fields; the field 200 px
        # wide where there is room.
        room = imgui.get_content_region_avail().x
        clear = imgui.get_frame_height() + px(4.0)
        self._filter_text = filter_box(
            "##logfilter",
            S.FILTER_PLACEHOLDER,
            self._filter_text,
            max(0.0, room - px(200) - clear),
        )
        # The row goes on in the next line where the panel is narrow.
        same_line_if_fits(px(100))
        imgui.set_next_item_width(px(100))
        _, self._min_level_idx = combo(
            "##loglevel", self._min_level_idx, [label() for label, _ in _LEVEL_OPTIONS]
        )
        imgui.set_item_tooltip(S.LEVEL_HINT)
        # The toolbar's actions as icons, as the monitors' toolbars have them.
        same_line_if_fits(icon_button_width(ICON_COPY))
        # Rows are plain text (not selectable), so offer an explicit copy-all-to-clipboard.
        # Copy the COMPLETE log (all records, ignoring the current filter) so nothing is lost.
        # Both off while there is nothing to copy or clear.
        if icon_button(ICON_COPY, "copy_log", S.COPY_LOG, enabled=bool(records)):
            imgui.set_clipboard_text(log_text(records))
        same_line_if_fits(icon_button_width(ICON_CLEAR))
        if icon_button(ICON_CLEAR, "clear_log", S.BTN_CLEAR, enabled=bool(records)):
            self._on_clear()
            self._last_count = 0

    def _render_table(self) -> None:
        records = self._filtered_records()

        avail = imgui.get_content_region_avail()
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.borders_inner_v
            | imgui.TableFlags_.reorderable
        )
        if not begin_data_table("##logs", 3, flags, imgui.ImVec2(avail.x, avail.y)):
            return

        imgui.table_setup_scroll_freeze(0, 1)
        # The level as an icon, as Health shows its kinds: a narrow column without a header
        # text (its name in the header menu).
        imgui.table_setup_column(
            S.COL_LEVEL,
            imgui.TableColumnFlags_.width_fixed
            | imgui.TableColumnFlags_.no_header_label
            | imgui.TableColumnFlags_.no_resize,
            level_icon_width(),
        )
        # As wide as the time in the regional format (with AM/PM it is wider).
        time_width = max(
            px(60),
            imgui.calc_text_size(time_text(WIDEST)).x
            + imgui.get_style().cell_padding.x * 2,
        )
        imgui.table_setup_column(
            S.COL_TIME, imgui.TableColumnFlags_.width_fixed, time_width
        )
        imgui.table_setup_column(S.COL_MESSAGE, imgui.TableColumnFlags_.width_stretch)
        data_table_headers()

        clipper = imgui.ListClipper()
        clipper.begin(len(records))
        jump = self._target_row(records)
        if jump is not None:
            clipper.include_item_by_index(jump)
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                self._render_row(records[i])

        # Stick to the newest row, but stop once the user scrolls up (resume at the bottom).
        # "Following" is measured against the previous frame's scroll max (before new rows grew it),
        # so a manual scroll-up is detected even while records stream in.
        current_count = len(records)
        following = imgui.get_scroll_y() >= self._prev_scroll_max - px(4.0)
        if current_count > self._last_count and following and jump is None:
            imgui.set_scroll_here_y(1.0)
        self._prev_scroll_max = imgui.get_scroll_max_y()
        self._last_count = current_count

        imgui.end_table()

    def _target_row(self, records: list[LogRecord]) -> int | None:
        """The row to scroll to in this frame; None for none, also when the entry is gone."""
        if not self._scroll_to_target:
            return None
        for i, record in enumerate(records):
            if record is self._target:
                self._highlight_until = time.monotonic() + _HIGHLIGHT_SECONDS
                return i
        self._target, self._scroll_to_target = None, False
        return None

    def _mark_target(self) -> None:
        """Highlight the row just begun, that of the entry jumped to, and scroll to it at
        first."""
        if self._scroll_to_target:
            self._scroll_to_target = False
            imgui.set_scroll_here_y()
        elif time.monotonic() >= self._highlight_until:
            self._target = None
            return
        imgui.table_set_bg_color(
            imgui.TableBgTarget_.row_bg1,
            imgui.get_color_u32(imgui.Col_.text_selected_bg),
        )

    def _render_row(self, record: LogRecord) -> None:
        color = level_color(record.level)
        imgui.table_next_row()
        if record is self._target:
            self._mark_target()

        imgui.table_set_column_index(0)
        level_icon(record.level)

        imgui.table_set_column_index(1)
        text_clipped_tooltip(record.timestamp_str, disabled=True)

        imgui.table_set_column_index(2)
        event, values = record.line_parts
        imgui.push_style_color(imgui.Col_.text, color)
        imgui.text_unformatted(event)
        imgui.pop_style_color()
        hovered = imgui.is_item_hovered()
        if values:
            imgui.same_line(0, 0)
            imgui.text_disabled(values)
            hovered = hovered or imgui.is_item_hovered()
        if hovered and record.shortened:
            wrapped_tooltip(record.full_text[:_TOOLTIP_LENGTH])
