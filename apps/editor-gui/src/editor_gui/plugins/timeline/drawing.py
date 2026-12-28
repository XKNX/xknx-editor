"""Draws the Timeline's chart: the scales above each other, the times below them, the legend."""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

from imgui_bundle import imgui

from editor_gui.plugins.timeline.axis import time_marks
from editor_gui.plugins.timeline.curves import Chart, Piece
from editor_gui.plugins.timeline.looks import Look
from editor_gui.plugins.timeline.scales import Scale, heights, scales
from editor_gui.widgets.dpi import px
from editor_gui.widgets.text_util import fit_text

# How long the piece of line before a name is, and the room after it and after the name.
_SAMPLE_WIDTH = 22.0
_SAMPLE_GAP = 4.0
_NAME_GAP = 16.0
# The numbers stand left of the chart, unless they took more than this share of the width.
_NUMBERS_SHARE = 0.4


class Shown(NamedTuple):
    """A group address in the chart."""

    raw: int
    label: str
    look: Look


def draw_chart(chart: Chart, dpts: Mapping[int, str], shown: list[Shown]) -> None:
    origin = imgui.get_cursor_screen_pos()
    avail = imgui.get_content_region_avail()
    line_height = imgui.get_text_line_height()
    pad, gap = px(8.0), px(6.0)
    parts = scales(chart.ranges, [entry.raw for entry in shown], dpts)

    x0, y0 = origin.x + pad, origin.y + pad
    w = avail.x - 2 * pad
    numbers = gap + max(
        imgui.calc_text_size(text).x for part in parts for text in _texts(part)
    )
    # Narrow (a phone): the numbers stand in the chart, whose curves need the width.
    beside = numbers <= w * _NUMBERS_SHARE
    if beside:
        x0 += numbers
        w -= numbers
    w = max(w, px(32.0))

    marks = time_marks(
        chart.left, chart.right, w, lambda t: imgui.calc_text_size(t).x, px(16.0)
    )
    # Below the chart: the times, the dates when there are any, and the legend.
    axis = px(4.0) + line_height * (2 if any(m.date for m in marks) else 1)
    legend = _legend_rows(shown, avail.x)
    legend_height = len(legend) * (imgui.get_style().item_spacing.y + line_height)
    room = max(avail.y - pad - axis - legend_height, px(60.0))
    high = heights(parts, room, line_height, gap)
    h = sum(high) + gap * (len(parts) - 1)

    dl = imgui.get_window_draw_list()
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

    looks = {entry.raw: entry.look for entry in shown}
    top = y0
    for part, height in zip(parts, high, strict=True):
        plot = _Plot(dl, chart, part, x0, top, w, height)
        plot.draw_frame()
        for raw in part.addresses:
            plot.draw(chart.pieces[raw], looks[raw])
        for text_top, number in _numbers(part, top, height, line_height):
            width = imgui.calc_text_size(number).x
            left = x0 - gap - width if beside else x0 + gap
            dl.add_text(imgui.ImVec2(left, text_top), text, number)
        top += height + gap

    # Reserve the chart area, then the legend below it.
    imgui.dummy(imgui.ImVec2(max(avail.x - pad, 1.0), pad + h + axis))
    for row in legend:
        for i, (entry, name) in enumerate(row):
            if i:
                imgui.same_line(0.0, px(_NAME_GAP))
            line_sample(entry.look)
            imgui.text_colored(entry.look.color, name)
            if name != entry.label and imgui.is_item_hovered():
                imgui.set_tooltip(entry.label)


def _texts(part: Scale) -> list[str]:
    """The numbers of a scale from top to bottom; one when they are the same."""
    if part.low_text == part.high_text:
        return [part.low_text]
    if part.switched:
        return [f"{part.low_text} … {part.high_text}"]
    return [part.high_text, part.low_text]


def _numbers(
    part: Scale, top: float, height: float, line_height: float
) -> list[tuple[float, str]]:
    """Where the numbers of a scale stand: at its top and its bottom, a single one between."""
    texts = _texts(part)
    if len(texts) == 1:
        return [(top + (height - line_height) / 2, texts[0])]
    return [(top, texts[0]), (top + height - line_height, texts[1])]


def _legend_rows(shown: list[Shown], width: float) -> list[list[tuple[Shown, str]]]:
    """The names in as many rows as they need in ``width``, one that is wider shortened."""
    before = px(_SAMPLE_WIDTH + _SAMPLE_GAP)
    rows: list[list[tuple[Shown, str]]] = []
    right = 0.0
    for entry in shown:
        name = fit_text(entry.label, width - before)
        size = before + imgui.calc_text_size(name).x
        if rows and right + px(_NAME_GAP) + size <= width:
            right += px(_NAME_GAP) + size
            rows[-1].append((entry, name))
        else:
            right = size
            rows.append([(entry, name)])
    return rows


class _Plot:
    """One scale of the chart, in the rectangle it is drawn in."""

    def __init__(
        self,
        dl: imgui.ImDrawList,
        chart: Chart,
        scale: Scale,
        x: float,
        y: float,
        width: float,
        height: float,
    ) -> None:
        self._dl = dl
        self._chart = chart
        self._scale = scale
        self._x, self._y = x, y
        self._width, self._height = width, height
        self._seconds = max(chart.right - chart.left, 1e-6)
        self._half = px(0.9)
        # How far a telegram's mark reaches above and below the line, and half its width. The
        # highest and the lowest line are that far from the frame.
        self._mark, self._mark_half = px(3.5), px(0.5)
        margin = self._mark + px(1.0)
        span = scale.highest - scale.lowest
        self._bottom = y + height - margin
        self._per_value = (height - 2 * margin) / span if span > 0 else 0.0
        if not self._per_value:
            # A value that never changes is drawn in the middle: at the bottom it looks like 0.
            self._bottom = y + height / 2

    def draw_frame(self) -> None:
        self._dl.add_rect(
            imgui.ImVec2(self._x, self._y),
            imgui.ImVec2(self._x + self._width, self._y + self._height),
            imgui.get_color_u32(imgui.ImVec4(0.4, 0.4, 0.45, 1.0)),
        )

    def _at(self, time: float) -> float:
        return self._x + (time - self._chart.left) / self._seconds * self._width

    def _level(self, value: float) -> float:
        return self._bottom - (value - self._scale.lowest) * self._per_value

    def _line(self, xa: float, xb: float, ya: float, yb: float, color: int) -> None:
        """A level line, or an upright one from ``ya`` up to ``yb``, with square ends."""
        half = self._half
        self._dl.add_rect_filled(
            imgui.ImVec2(xa - half, yb - half),
            imgui.ImVec2(xb + half, ya + half),
            color,
        )

    def draw(self, pieces: list[Piece], look: Look) -> None:
        """The curve of a group address, a mark for each telegram and a dot for the last one."""
        color = look.color
        line = imgui.get_color_u32(color)
        quiet = imgui.get_color_u32(imgui.ImVec4(color.x, color.y, color.z, 0.55))
        tint = imgui.get_color_u32(imgui.ImVec4(color.x, color.y, color.z, 0.2))
        for piece in pieces:
            self._draw_piece(piece, look, line, quiet, tint)
        last_time, last_value = pieces[-1].last
        if last_time >= self._chart.left:
            point = imgui.ImVec2(self._at(last_time), self._level(last_value))
            self._dl.add_circle_filled(point, px(3.0), line)

    def _draw_piece(
        self, piece: Piece, look: Look, line: int, quiet: int, tint: int
    ) -> None:
        left = self._chart.left
        bottom = self._y + self._height
        scaling = px(1.0)

        def hold(xa: float, xb: float, value: float) -> None:
            y = self._level(value)
            if self._scale.switched and value:
                self._dl.add_rect_filled(
                    imgui.ImVec2(xa, y), imgui.ImVec2(xb, bottom), tint
                )
            if not look.dashes:
                self._line(xa, xb, y, y, line)
                return
            for start, end in look.parts(xa, xb, scaling):
                self._line(start, end, y, y, line)

        value: float | None = None
        x = y_value = 0.0  # where ``value`` began, and its height
        for step in piece.steps(self._seconds / self._width):
            x_step = self._at(max(step.time, left))
            low, high = step.lowest, step.highest
            y_low = y_high = y_value
            if value is None or not low == high == value:
                if value is not None:
                    hold(x, x_step, value)
                    low, high = min(low, value), max(high, value)
                y_low, y_high = self._level(low), self._level(high)
                self._line(x_step, x_step, y_low, y_high, line)
                x, value = x_step, step.value
                y_value = self._level(value)
            # An upright line longer than the mark shows the telegram as well. One from before
            # the chart did not come in where it begins.
            if y_low - y_high < 2 * self._mark and step.last >= left:
                y = (y_low + y_high) / 2
                self._dl.add_rect_filled(
                    imgui.ImVec2(x_step - self._mark_half, y - self._mark),
                    imgui.ImVec2(x_step + self._mark_half, y + self._mark),
                    quiet,
                )
        if value is not None:
            hold(x, self._at(piece.end), value)


def line_sample(look: Look) -> None:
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
    imgui.same_line(0.0, px(_SAMPLE_GAP))
