"""Value timeline: plot decoded numeric group-value telegrams over time (custom draw-list chart).

Dependency-free (no ImPlot/numpy): pin group addresses on the left, and their numeric values
recorded by the Group Monitor are decoded with the project DPT and drawn as steps on the right."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.plugins.timeline.curves import Chart, Curves
from editor_gui.plugins.timeline.drawing import Shown, draw_chart, line_sample
from editor_gui.plugins.timeline.looks import Looks
from editor_gui.plugins.timeline.strings import S
from editor_gui.widgets.checkbox import checkbox, checkbox_row_height
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.dpi import px
from xknxeditor.app.plugins.monitor.records import LogPart, MonitorRecord

# (raw group-address value, display label, dpt string)
GaInfo = tuple[int, str, str]

# Width of the list of group addresses, and the least the chart beside it gets (at 100 % scaling);
# narrower, the list is above the chart, taking this share of the height.
_LIST_WIDTH = 240.0
_CHART_LEAST = 320.0
_STACKED_LIST_SHARE = 0.4


@dataclass(frozen=True)
class _Addresses:
    """The group addresses to choose from, with what the panel looks up by their raw value."""

    info: list[GaInfo]
    places: dict[int, int]
    labels: dict[int, str]
    dpts: dict[int, str]


def _addresses(info: list[GaInfo]) -> _Addresses:
    return _Addresses(
        info,
        {raw: i for i, (raw, _l, _d) in enumerate(info)},
        {raw: label for raw, label, _d in info},
        {raw: dpt for raw, _l, dpt in info},
    )


class TimelinePanel:
    def __init__(
        self,
        read_log: Callable[[MonitorRecord | None], LogPart],
        is_recording: Callable[[], bool],
        get_ga_info: Callable[[], list[GaInfo]],
        is_open: Callable[[], bool],
    ) -> None:
        """``read_log`` returns the Group Monitor's entries after the given one,
        ``is_recording`` whether it records now; ``get_ga_info`` returns the same list until the
        group addresses change."""
        self._is_recording = is_recording
        self._get_ga_info = get_ga_info
        self._is_open = is_open
        self._pinned: set[int] = set()
        self._filter = ""
        self._window_s = 0.0  # 0 = all
        # Kept from frame to frame, each made again only when what it is made from changes.
        self._addresses = _addresses([])
        self._rows: tuple[list[GaInfo], str, list[GaInfo]] | None = None
        self._curves = Curves(read_log)
        self._looks = Looks()

    def render(self) -> None:
        if not self._is_open():
            imgui.text_disabled(S.TIMELINE_EMPTY)
            return
        ga_info = self._get_ga_info()
        if ga_info is not self._addresses.info:
            self._addresses = _addresses(ga_info)
        avail = imgui.get_content_region_avail()
        # Narrow (a phone): the list above the chart, else beside it.
        stacked = avail.x < px(_LIST_WIDTH + _CHART_LEAST)
        size = (
            imgui.ImVec2(0.0, avail.y * _STACKED_LIST_SHARE)
            if stacked
            else imgui.ImVec2(px(_LIST_WIDTH), avail.y)
        )
        if imgui.begin_child("##tl_list", size, True):
            self._render_pin_list()
        imgui.end_child()
        if not stacked:
            imgui.same_line()
        if imgui.begin_child("##tl_chart", imgui.ImVec2(0.0, 0.0), True):
            self._render_chart()
        imgui.end_child()

    def _listed(self, needle: str) -> list[GaInfo]:
        """The group addresses whose label contains ``needle`` (lower case; all without one)."""
        info = self._addresses.info
        if not needle:
            return info
        if self._rows is None or self._rows[0] is not info or self._rows[1] != needle:
            rows = [entry for entry in info if needle in entry[1].lower()]
            self._rows = (info, needle, rows)
        return self._rows[2]

    def _render_pin_list(self) -> None:
        from editor_gui.widgets.filter_box import filter_box

        self._looks.update(self._pinned, self._addresses.labels)
        self._filter = filter_box("##tl_filter", S.TIMELINE_SEARCH, self._filter)
        rows = self._listed(self._filter.lower().strip())
        # Only the list scrolls; the filter stays above it.
        if imgui.begin_child("##tl_pins", imgui.ImVec2(0.0, 0.0)):
            clipper = imgui.ListClipper()
            clipper.begin(len(rows), checkbox_row_height())
            if rows:
                clipper.include_item_by_index(0)  # where Tab goes from the last one
            while clipper.step():
                for i in range(clipper.display_start, clipper.display_end):
                    raw, label, _dpt = rows[i]
                    changed, new = checkbox(f"##pin{raw}", raw in self._pinned)
                    if changed:
                        if new:
                            self._pinned.add(raw)
                        else:
                            self._pinned.discard(raw)
                    imgui.same_line()
                    look = self._looks.get(raw)
                    width = imgui.get_content_region_avail().x
                    if look is None:
                        imgui.text(label)
                    else:
                        if look.dashes:
                            line_sample(look)
                        imgui.text_colored(look.color, label)
                    if (
                        imgui.is_item_hovered()
                        and imgui.calc_text_size(label).x > width
                    ):
                        imgui.set_tooltip(label)
        imgui.end_child()

    def _render_chart(self) -> None:
        # Time window selector.
        labels = [S.TIMELINE_WINDOW_ALL, "60 s", "300 s"]
        values = [0.0, 60.0, 300.0]
        current = values.index(self._window_s) if self._window_s in values else 0
        imgui.set_next_item_width(px(120.0))
        if begin_combo(f"{S.TIMELINE_WINDOW}##tl_win", labels[current]):
            for i, lbl in enumerate(labels):
                if combo_entry(lbl, i == current):
                    self._window_s = values[i]
            end_combo()

        if not self._pinned:
            imgui.text_disabled(S.TIMELINE_NO_PINS)
            return
        self._looks.update(self._pinned, self._addresses.labels)
        chart = self._chart()
        if not chart.recorded:
            imgui.text_disabled(S.TIMELINE_NO_DATA)
        elif not chart.pieces:
            imgui.text_disabled(S.TIMELINE_NOT_IN_WINDOW)
        else:
            draw_chart(chart, self._addresses.dpts, self._shown(chart))

    def _shown(self, chart: Chart) -> list[Shown]:
        """The group addresses the chart has values of, in the order of the list."""
        labels, looks = self._addresses.labels, self._looks
        return [
            Shown(raw, labels[raw], look)
            for raw in sorted(chart.pieces, key=self._addresses.places.__getitem__)
            if (look := looks.get(raw)) is not None
        ]

    def _chart(self) -> Chart:
        """What the chart shows of the ticked group addresses now: its time window ends now and
        so moves on from frame to frame."""
        self._curves.update(
            {raw: self._addresses.dpts.get(raw) for raw in self._pinned}
        )
        # Asked after the log was read: a value holds up to now only while that is recorded.
        return self._curves.chart(self._window_s, time.time(), self._is_recording())
