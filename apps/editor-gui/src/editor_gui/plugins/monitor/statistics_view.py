"""Statistics tab for the Group Monitor."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.monitor.address_menu import (
    Address,
    ProjectPlaces,
    RowMenu,
)
from editor_gui.plugins.monitor.missing_note import missing_tooltip
from editor_gui.plugins.monitor.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dpi import px
from editor_gui.widgets.flow import same_line_if_fits, text_width
from editor_gui.widgets.icon_button import ICON_INFO
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.text_util import text_clipped_tooltip
from xknxeditor.app.local_time import date_time_text
from xknxeditor.app.plugins.monitor.address_filter import AddressKind
from xknxeditor.app.plugins.monitor.formatting import ProjectIndex
from xknxeditor.app.plugins.monitor.records import TICKS_PER_SECOND
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.monitor.statistics import AddressCount, Statistics, compute

if TYPE_CHECKING:
    from xknxeditor.app.plugins.monitor.service import MonitorService

# The least height of a table: its header and two rows.
_MIN_TABLE_HEIGHT = 72.0


def _span_text(seconds: float) -> str:
    """A short h/m/s span like ``1h 05m`` or ``42s``."""
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return S.STATS_SPAN_HMS.format(hours=hours, minutes=f"{minutes:02d}")
    if minutes:
        return S.STATS_SPAN_MS.format(minutes=minutes, seconds=f"{secs:02d}")
    return S.STATS_SPAN_S.format(seconds=secs)


def _table_height() -> float:
    """The height of each of the two tables: they share what is left of the tab evenly. In a tab
    too low for that both show a few rows, and the tab scrolls."""
    spacing = imgui.get_style().item_spacing.y
    titles = 2 * imgui.get_text_line_height_with_spacing()
    half = (imgui.get_content_region_avail().y - titles - spacing) / 2
    return max(half, px(_MIN_TABLE_HEIGHT))


class StatisticsView:
    """The Statistics tab: a summary line and the Top Sources / Top Destinations tables.

    The aggregation is cached by the log's (generation, length) and the project index, so it is
    recomputed only when the telegrams or the names change, not every frame."""

    def __init__(
        self, service: MonitorService, places: ProjectPlaces | None = None
    ) -> None:
        self._service = service
        self._cache_key: object = None
        self._stats = Statistics()
        self._row_menu = RowMenu(places, "##stats_menu")

    def _current(self, index: ProjectIndex) -> Statistics:
        log = self._service.channels[MonitorKind.GROUP].log
        key = (log.generation, len(log), index.revision)
        if key != self._cache_key:
            self._stats = compute(log.snapshot(), index)
            self._cache_key = key
        return self._stats

    def render(self, index: ProjectIndex) -> None:
        stats = self._current(index)
        if stats.total == 0:
            imgui.text_disabled(S.STATS_EMPTY)
            return
        imgui.text_disabled(S.STATS_TOTAL(stats.total).format(count=stats.total))
        imgui.same_line()
        imgui.text_disabled(S.STATS_RATE.format(rate=f"{stats.per_minute:.1f}"))
        if stats.peak_per_minute:
            imgui.same_line()
            moment = datetime.fromtimestamp(stats.peak_ticks // TICKS_PER_SECOND)
            when = date_time_text(moment)
            imgui.text_disabled(
                S.STATS_PEAK.format(peak=stats.peak_per_minute, when=when)
            )
        imgui.same_line()
        imgui.text_disabled(
            S.MONITOR_BUS_LOAD.format(rate=f"{self._service.bus_load():.1f}")
        )
        if stats.span_seconds > 0:
            imgui.same_line()
            imgui.text_disabled(
                S.STATS_SPAN.format(span=_span_text(stats.span_seconds))
            )
        # The numbers lack what the Group Monitor no longer has.
        missing = self._service.missing(MonitorKind.GROUP)
        if missing.complete_from is not None:
            same_line_if_fits(text_width(ICON_INFO))
            imgui.text_colored(status_color("info"), ICON_INFO)
            missing_tooltip(missing)
        imgui.separator()
        height = _table_height()
        imgui.text(S.STATS_SOURCES)
        self._render_counts(
            "##stats_sources", AddressKind.DEVICE, stats.sources, height
        )
        imgui.text(S.STATS_DESTINATIONS)
        self._render_counts(
            "##stats_destinations",
            AddressKind.GROUP_ADDRESS,
            stats.destinations,
            height,
        )
        self._row_menu.render(index)

    def _render_counts(
        self, table_id: str, kind: AddressKind, rows: list[AddressCount], height: float
    ) -> None:
        flags = (
            imgui.TableFlags_.borders_inner
            | imgui.TableFlags_.sizing_stretch_prop
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.reorderable
        )
        if not begin_data_table(table_id, 4, flags, imgui.ImVec2(0.0, height)):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        imgui.table_setup_column(S.STATS_ADDRESS, stretch, 0.2)
        imgui.table_setup_column(S.STATS_NAME, stretch, 0.4)
        imgui.table_setup_column(S.STATS_DESCRIPTION, stretch, 0.25)
        imgui.table_setup_column(S.STATS_COUNT, stretch, 0.15)
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(rows))
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                row = rows[i]
                imgui.table_next_row()
                imgui.table_set_column_index(0)
                row_selectable(f"##{row.raw}")
                self._row_menu.note_row(Address(kind, row.raw))
                imgui.same_line(0.0, 0.0)
                imgui.text(row.address)
                imgui.table_set_column_index(1)
                text_clipped_tooltip(row.name)
                imgui.table_set_column_index(2)
                text_clipped_tooltip(row.description)
                imgui.table_set_column_index(3)
                imgui.text(str(row.count))
        imgui.end_table()
