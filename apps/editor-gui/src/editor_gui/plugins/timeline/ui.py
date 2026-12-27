"""Value timeline: plot decoded numeric group-value telegrams over time (custom draw-list chart).

Dependency-free (no ImPlot/numpy): pin group addresses on the left, and their numeric values
recorded by the Group Monitor are decoded with the project DPT and drawn as steps on the right."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from imgui_bundle import imgui

from editor_gui.plugins.timeline.axis import time_marks
from editor_gui.plugins.timeline.curves import Chart, Curves
from editor_gui.plugins.timeline.looks import Look, Looks
from editor_gui.plugins.timeline.strings import S
from editor_gui.widgets.checkbox import checkbox, checkbox_row_height
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dpi import px
from xknxeditor.app.plugins.monitor.records import LogPart, MonitorRecord

# (raw group-address value, display label, dpt string)
GaInfo = tuple[int, str, str]

# Width of the list of group addresses, and the least the chart beside it gets (at 100 % scaling);
# narrower, the list is above the chart, taking this share of the height.
_LIST_WIDTH = 240.0
_CHART_LEAST = 320.0
_STACKED_LIST_SHARE = 0.4
# How long the piece of line before a name is.
_SAMPLE_WIDTH = 22.0


@dataclass(frozen=True)
class _Addresses:
    """The group addresses to choose from, with what the panel looks up by their raw value."""

    info: list[GaInfo]
    labels: dict[int, str]
    dpts: dict[int, str]


def _addresses(info: list[GaInfo]) -> _Addresses:
    return _Addresses(
        info,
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
                    if look is None:
                        imgui.text(label)
                    else:
                        if look.dashes:
                            _line_sample(look)
                        imgui.text_colored(look.color, label)
        imgui.end_child()

    def _render_chart(self) -> None:
        # Time window selector.
        labels = [S.TIMELINE_WINDOW_ALL, "60 s", "300 s"]
        values = [0.0, 60.0, 300.0]
        current = values.index(self._window_s) if self._window_s in values else 0
        imgui.set_next_item_width(px(120.0))
        if begin_combo(f"{S.TIMELINE_WINDOW}##tl_win", labels[current]):
            for i, lbl in enumerate(labels):
                if imgui.selectable(lbl, i == current)[0]:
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
            self._draw_chart(chart)

    def _chart(self) -> Chart:
        """What the chart shows of the ticked group addresses now: its time window ends now and
        so moves on from frame to frame."""
        self._curves.update(
            {raw: self._addresses.dpts.get(raw) for raw in self._pinned}
        )
        # Asked after the log was read: a value holds up to now only while that is recorded.
        return self._curves.chart(self._window_s, time.time(), self._is_recording())

    def _draw_chart(self, chart: Chart) -> None:
        origin = imgui.get_cursor_screen_pos()
        avail = imgui.get_content_region_avail()
        line_height = imgui.get_text_line_height()
        pad = px(8.0)
        x0, y0 = origin.x + pad, origin.y + pad
        w = max(avail.x - 2 * pad, px(32.0))
        marks = time_marks(
            chart.left, chart.right, w, lambda t: imgui.calc_text_size(t).x, px(16.0)
        )
        # Below the chart: the times, the dates when there are any, and the legend.
        axis = px(4.0) + line_height * (2 if any(m.date for m in marks) else 1)
        legend = imgui.get_style().item_spacing.y + line_height
        h = max(avail.y - pad - axis - legend, px(60.0))
        dl = imgui.get_window_draw_list()
        frame = imgui.get_color_u32(imgui.ImVec4(0.4, 0.4, 0.45, 1.0))
        grid = imgui.get_color_u32(imgui.ImVec4(0.4, 0.4, 0.45, 0.35))
        text = imgui.get_color_u32(imgui.Col_.text_disabled)
        for mark in marks:
            x = x0 + mark.x
            dl.add_line(imgui.ImVec2(x, y0), imgui.ImVec2(x, y0 + h), grid)
            y = y0 + h + px(4.0)
            dl.add_text(imgui.ImVec2(x0 + mark.text_x, y), text, mark.clock)
            if mark.date:
                dl.add_text(
                    imgui.ImVec2(x0 + mark.text_x, y + line_height), text, mark.date
                )
        dl.add_rect(imgui.ImVec2(x0, y0), imgui.ImVec2(x0 + w, y0 + h), frame)

        t_span = max(chart.right - chart.left, 1e-6)
        v_span = chart.highest - chart.lowest
        half = px(0.9)

        def sx(t: float) -> float:
            return x0 + (t - chart.left) / t_span * w

        def sy(v: float) -> float:
            # A value that never changes is drawn in the middle: at the bottom it looks like 0.
            share = (v - chart.lowest) / v_span if v_span > 0 else 0.5
            return y0 + h - share * h

        def bar(xa: float, xb: float, ya: float, yb: float, color: int) -> None:
            """A level or upright line from one point to the other, with square ends."""
            dl.add_rect_filled(
                imgui.ImVec2(xa - half, min(ya, yb) - half),
                imgui.ImVec2(xb + half, max(ya, yb) + half),
                color,
            )

        labels = self._addresses.labels
        shown = [
            (raw, look)
            for raw in chart.pieces
            if (look := self._looks.get(raw)) is not None
        ]
        scale = px(1.0)
        for raw, look in shown:
            col = imgui.get_color_u32(look.color)

            def level_bar(
                xa: float, xb: float, y: float, look: Look = look, col: int = col
            ) -> None:
                for start, end in look.parts(xa, xb, scale):
                    bar(start, end, y, y, col)

            for piece in chart.pieces[raw]:
                level: float | None = None
                x = 0.0
                for step in piece.steps(t_span / w):
                    x_step = sx(max(step.time, chart.left))
                    low, high = step.lowest, step.highest
                    if level is not None:
                        level_bar(x, x_step, sy(level))
                        low, high = min(low, level), max(high, level)
                    bar(x_step, x_step, sy(low), sy(high), col)
                    x, level = x_step, step.value
                if level is not None:
                    level_bar(x, sx(piece.end), sy(level))
            # Where the last telegram came in.
            last_time, last_value = chart.pieces[raw][-1].last
            if last_time >= chart.left:
                point = imgui.ImVec2(sx(last_time), sy(last_value))
                dl.add_circle_filled(point, px(3.0), col)

        # Reserve the chart area, then a compact legend + min/max readout below it.
        imgui.dummy(imgui.ImVec2(w, pad + h + axis))
        imgui.text_disabled(f"[{chart.lowest:g} .. {chart.highest:g}]")
        for raw, look in shown:
            imgui.same_line(0.0, px(16.0))
            _line_sample(look)
            imgui.text_colored(look.color, labels[raw])


def _line_sample(look: Look) -> None:
    """A short piece of the line, before the name of a group address on the same row."""
    width, half = px(_SAMPLE_WIDTH), px(0.9)
    at = imgui.get_cursor_screen_pos()
    y = at.y + imgui.get_text_line_height() / 2
    color = imgui.get_color_u32(look.color)
    dl = imgui.get_window_draw_list()
    for start, end in look.parts(0.0, width, px(1.0)):
        dl.add_rect_filled(
            imgui.ImVec2(at.x + start, y - half),
            imgui.ImVec2(at.x + end, y + half),
            color,
        )
    imgui.dummy(imgui.ImVec2(width, imgui.get_text_line_height()))
    imgui.same_line(0.0, px(4.0))
