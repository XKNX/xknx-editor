"""Value timeline: plot decoded numeric group-value telegrams over time (custom draw-list chart).

Dependency-free (no ImPlot/numpy): pin group addresses on the left, and their numeric values
recorded by the Group Monitor are decoded with the project DPT and drawn as lines on the right."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from imgui_bundle import imgui
from xknx.dpt.dpt import DPTEnumData

from editor_gui.dpt import transcoder_for
from editor_gui.plugins.monitor.service import TelegramRecord
from editor_gui.plugins.timeline.strings import S
from editor_gui.widgets.checkbox import checkbox, checkbox_row_height
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dpi import px

# (raw group-address value, display label, dpt string)
GaInfo = tuple[int, str, str]
# The (epoch seconds, value) points of each pinned group address, by its raw value.
Series = dict[int, list[tuple[float, float]]]

_PALETTE = [
    imgui.ImVec4(0.36, 0.71, 1.0, 1.0),
    imgui.ImVec4(0.45, 0.8, 0.5, 1.0),
    imgui.ImVec4(1.0, 0.75, 0.3, 1.0),
    imgui.ImVec4(0.9, 0.5, 0.9, 1.0),
    imgui.ImVec4(0.9, 0.45, 0.45, 1.0),
    imgui.ImVec4(0.5, 0.85, 0.85, 1.0),
]


# Width of the list of group addresses, and the least the chart beside it gets (at 100 % scaling);
# narrower, the list is above the chart, taking this share of the height.
_LIST_WIDTH = 240.0
_CHART_LEAST = 320.0
_STACKED_LIST_SHARE = 0.4


@dataclass(frozen=True)
class _Addresses:
    """The group addresses to choose from, with what the panel looks up by their raw value."""

    info: list[GaInfo]
    colors: dict[int, imgui.ImVec4]
    labels: dict[int, str]
    dpts: dict[int, str]


def _addresses(info: list[GaInfo]) -> _Addresses:
    return _Addresses(
        info,
        {raw: _PALETTE[i % len(_PALETTE)] for i, (raw, _l, _d) in enumerate(info)},
        {raw: label for raw, label, _d in info},
        {raw: dpt for raw, _l, dpt in info},
    )


class TimelinePanel:
    def __init__(
        self,
        get_telegrams: Callable[[], list[TelegramRecord]],
        get_log_state: Callable[[], object],
        get_ga_info: Callable[[], list[GaInfo]],
        is_open: Callable[[], bool],
    ) -> None:
        """``get_log_state`` differs whenever ``get_telegrams`` may return other telegrams;
        ``get_ga_info`` returns the same list until the group addresses change."""
        self._get_telegrams = get_telegrams
        self._get_log_state = get_log_state
        self._get_ga_info = get_ga_info
        self._is_open = is_open
        self._pinned: set[int] = set()
        self._filter = ""
        self._window_s = 0.0  # 0 = all
        # Kept from frame to frame, each made again only when what it is made from changes.
        self._addresses = _addresses([])
        self._rows: tuple[list[GaInfo], str, list[GaInfo]] | None = None
        self._series: tuple[tuple[object, dict[int, str | None]], Series] | None = None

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
                    imgui.text_colored(self._addresses.colors[raw], label)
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
        series = self._shown_series()
        if not any(series.values()):
            imgui.text_disabled(S.TIMELINE_NO_DATA)
            return
        self._draw_series(series)

    def _shown_series(self) -> Series:
        """The points of the pinned group addresses in the time window, which ends now and so
        moves on from frame to frame."""
        # Read before the telegrams: one that arrives in between is then read again.
        state = self._get_log_state()
        key = (state, {raw: self._addresses.dpts.get(raw) for raw in self._pinned})
        if self._series is None or self._series[0] != key:
            self._series = (key, self._collect_series())
        series = self._series[1]
        if not self._window_s:
            return series
        cutoff = time.time() - self._window_s
        return {raw: [p for p in s if p[0] >= cutoff] for raw, s in series.items()}

    def _collect_series(self) -> Series:
        """Every point of the pinned group addresses, whatever the time window."""
        series: Series = {r: [] for r in self._pinned}
        for t in self._get_telegrams()[-4000:]:
            raw = t.destination_raw
            if raw not in self._pinned:
                continue
            value = _decode_numeric(t.payload, self._addresses.dpts.get(raw))
            if value is not None:
                series[raw].append((t.timestamp.timestamp(), value))
        return series

    def _draw_series(self, series: Series) -> None:
        pts = [p for s in series.values() for p in s]
        t_min = min(p[0] for p in pts)
        t_max = max(p[0] for p in pts)
        v_min = min(p[1] for p in pts)
        v_max = max(p[1] for p in pts)
        t_span = max(t_max - t_min, 1e-6)
        v_span = max(v_max - v_min, 1e-6)

        origin = imgui.get_cursor_screen_pos()
        avail = imgui.get_content_region_avail()
        pad = px(8.0)
        x0, y0 = origin.x + pad, origin.y + pad
        w = max(avail.x - 2 * pad, px(32.0))
        h = max(
            avail.y - 2 * pad - px(60.0), px(60.0)
        )  # leave room for the legend below
        dl = imgui.get_window_draw_list()
        frame = imgui.get_color_u32(imgui.ImVec4(0.4, 0.4, 0.45, 1.0))
        dl.add_rect(imgui.ImVec2(x0, y0), imgui.ImVec2(x0 + w, y0 + h), frame)

        def sx(t: float) -> float:
            return x0 + (t - t_min) / t_span * w

        def sy(v: float) -> float:
            return y0 + h - (v - v_min) / v_span * h

        colors, labels = self._addresses.colors, self._addresses.labels
        for raw, s in series.items():
            if not s:
                continue
            col = imgui.get_color_u32(colors[raw])
            for a, b in pairwise(s):
                dl.add_line(
                    imgui.ImVec2(sx(a[0]), sy(a[1])),
                    imgui.ImVec2(sx(b[0]), sy(b[1])),
                    col,
                    px(1.8),
                )
            last = s[-1]
            dl.add_circle_filled(imgui.ImVec2(sx(last[0]), sy(last[1])), px(3.0), col)

        # Reserve the chart area, then a compact legend + min/max readout below it.
        imgui.dummy(imgui.ImVec2(w, h + px(4.0)))
        imgui.text_disabled(f"[{v_min:g} .. {v_max:g}]")
        for raw in series:
            if series[raw]:
                imgui.same_line()
                imgui.text_colored(colors[raw], f"  {labels.get(raw, raw)}")


def _decode_numeric(payload: Any, dpt: str | None) -> float | None:
    """``payload`` is the DPTArray/DPTBinary of a write or response (``None`` for a read)."""
    transcoder = transcoder_for(dpt)
    if transcoder is None or payload is None:
        return None
    try:
        value = transcoder.from_knx(payload)
    except Exception:
        return None
    # xknx decodes a 1-bit value to an enum (Switch.ON) over a bool. The numbers of the other
    # enums (HVAC modes) only name a choice, so they are not drawn.
    if isinstance(value, DPTEnumData) and isinstance(value.value, bool):
        value = value.value
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    return None
