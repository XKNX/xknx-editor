"""Colour and date parameter fields with a picker popup.

A colour is stored as ``#RRGGBB``, a date as ``YYYY-MM-DD``. A date is shown in a date pattern
(``yyyy``/``yy`` year, ``MMMM`` month name, ``MMM`` abbreviated month name,
``MM``/``M`` month, ``dd``/``d`` day, quoted literals), without the year in a day-and-month pattern.
"""

from __future__ import annotations

import calendar
import datetime
import re
from collections.abc import Callable, Sequence
from functools import cache

from imgui_bundle import imgui

from editor_gui.widgets.dpi import px
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.strings import S
from editor_gui.widgets.tabs import begin_tab_bar
from xknxeditor.app.local_time import DATE_TOKEN, format_date, month_abbreviations
from xknxeditor.app.regional import RegionalFormat, regional_format

# Theme colours (top row of the palette) and the standard colours row.
_THEME_COLORS = (
    0xFFFFFF,
    0x000000,
    0xEEECE1,
    0x1F497D,
    0x4F81BD,
    0xC0504D,
    0x9BBB59,
    0x8064A2,
    0x4BACC6,
    0xF79646,
)
_STANDARD_COLORS = (
    0xC00000,
    0xFF0000,
    0xFFC000,
    0xFFFF00,
    0x92D050,
    0x00B050,
    0x00B0F0,
    0x0070C0,
    0x002060,
    0x7030A0,
)
# Shades below each theme colour: positive lightens towards white, negative darkens.
_SHADES = (0.8, 0.6, 0.4, -0.25, -0.5)
_WHITE_SHADES = (-0.05, -0.15, -0.25, -0.35, -0.5)
_BLACK_SHADES = (0.5, 0.35, 0.25, 0.15, 0.05)

_HEX = re.compile(r"#?([0-9A-Fa-f]{6})")
ISO_DATE = "yyyy-MM-dd"
# The year of a date pattern with the separator next to it.
_YEAR_PART = re.compile(r"[^dMy']?y{2,4}$|^y{2,4}[^dMy']?")


def parse_color(text: str) -> str | None:
    """``#RRGGBB`` for a hex colour entered with or without ``#``; None if invalid."""
    match = _HEX.fullmatch(text.strip())
    return f"#{match[1].upper()}" if match else None


def shade(rgb: int, amount: float) -> int:
    """``rgb`` lightened (positive ``amount``) or darkened (negative) by that fraction."""
    channels = ((rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF)
    if amount >= 0:
        shaded = [round(c + (255 - c) * amount) for c in channels]
    else:
        shaded = [round(c * (1 + amount)) for c in channels]
    return (shaded[0] << 16) | (shaded[1] << 8) | shaded[2]


def parse_date(
    text: str, year_shown: bool, stored: str, regional: RegionalFormat
) -> str | None:
    """``YYYY-MM-DD`` for an entered date; None if invalid.

    Accepts the short date pattern and ``YYYY-MM-DD``; without a shown year the day-and-month
    pattern or the short date pattern without its year. What the pattern does not show (the year,
    the century of an unchanged two-digit year) is kept from ``stored``."""
    if year_shown:
        patterns = (regional.short_date, ISO_DATE)
    else:
        patterns = (
            regional.day_month,
            _YEAR_PART.sub("", regional.short_date),
            _YEAR_PART.sub("", ISO_DATE),
        )
    text = text.strip()
    for pattern in patterns:
        match = _date_regex(pattern, regional.months).fullmatch(text)
        if match is None:
            continue
        if not any(match.groupdict().values()):
            continue  # a pattern that shows nothing of the date
        before = _date_of(stored)
        year, month, day = before.year, before.month, before.day
        if match["y"]:
            year = int(match["y"])
        elif match["yy"] and int(match["yy"]) != year % 100:
            # As the device stores it: 90 to 99 is 1990 to 1999.
            year = int(match["yy"])
            year += 1900 if year >= 90 else 2000
        if name := (match["name"] or match["abbr"] or "").casefold():
            both = zip(
                regional.months, month_abbreviations(regional.months), strict=True
            )
            matches = [
                i
                for i, names in enumerate(both, 1)
                if name in (names[0].casefold(), names[1].casefold())
            ]
            if len(matches) != 1:
                return None
            month = matches[0]
        elif match["m"]:
            month = int(match["m"])
        if match["d"]:
            day = int(match["d"])
        try:
            return datetime.date(year, month, day).isoformat()
        except ValueError:
            return None
    return None


@cache
def _date_regex(pattern: str, months: tuple[str, ...]) -> re.Pattern[str]:
    names = "|".join(re.escape(name) for name in months)
    abbreviations = "|".join(map(re.escape, month_abbreviations(months)))
    groups = {
        "yyyy": r"(?P<y>\d{4})",
        "yy": r"(?P<yy>\d{2})",
        "MMMM": rf"(?P<name>{names})",
        "MMM": rf"(?P<abbr>{abbreviations}|{names})",
        "MM": r"(?P<m>\d{1,2})",
        "M": r"(?P<m>\d{1,2})",
        "dd": r"(?P<d>\d{1,2})",
        "d": r"(?P<d>\d{1,2})",
    }
    parts: list[str] = []
    used: set[str] = set()
    position = 0
    for token in DATE_TOKEN.finditer(pattern):
        parts.append(re.escape(pattern[position : token.start()]))
        if token[0].startswith("'"):
            parts.append(re.escape(token[0][1:-1]))
        else:
            # Of a weekday no digit, which would be missing in the day after it.
            group = groups.get(token[0], r"[^\s\d]*")
            name = group[: group.find(">") + 1]
            # Of a part that is shown twice, the first counts.
            repeated = name and name in used
            parts.append(group.replace(name, "(?:") if repeated else group)
            used.add(name)
        position = token.end()
    parts.append(re.escape(pattern[position:]))
    regex = re.sub(r"\\?\s", lambda _: r"\s*", "".join(parts))
    for name in ("y", "yy", "name", "abbr", "m", "d"):
        if f"(?P<{name}>" not in regex:
            regex += f"(?P<{name}>)"
    return re.compile(regex, re.IGNORECASE)


def render_color_param(
    widget_id: str, value: str, on_change: Callable[[str], None], differs: bool
) -> None:
    """A hex colour entry filled with its colour, with an arrow that opens the colour picker."""
    width = imgui.calc_item_width()
    arrow = imgui.get_frame_height()
    color = None if differs else parse_color(value)
    rgb = int(color[1:], 16) if color else None
    imgui.set_next_item_width(max(px(40.0), width - arrow))
    if rgb is not None:
        imgui.push_style_color(imgui.Col_.frame_bg, _vec4(rgb))
        imgui.push_style_color(imgui.Col_.frame_bg_hovered, _vec4(rgb))
        imgui.push_style_color(imgui.Col_.frame_bg_active, _vec4(rgb))
        imgui.push_style_color(imgui.Col_.text, _vec4(_contrast(rgb)))
    if differs:
        _, text = imgui.input_text_with_hint(f"##{widget_id}", S.PARAM_DIFFERS, "")
    else:
        _, text = imgui.input_text(f"##{widget_id}", value)
    shown = "" if differs else value
    edited = finished_edit(shown, text)
    if rgb is not None:
        imgui.pop_style_color(4)
    if edited and text != shown:
        color = parse_color(text)
        if color is not None:
            on_change(color)
    imgui.same_line(0, 0)
    popup = f"##color_popup_{widget_id}"
    if imgui.arrow_button(f"##color_open_{widget_id}", imgui.Dir.down):
        _dragged_color.clear()
        imgui.open_popup(popup)
    if imgui.begin_popup(popup):
        picked = _render_color_popup(rgb)
        if picked is not None:
            on_change(f"#{picked:06X}")
        imgui.end_popup()


def _contrast(rgb: int) -> int:
    """Black or white, whichever is easier to read on ``rgb``."""
    r, g, b = (rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF
    return 0x000000 if 0.299 * r + 0.587 * g + 0.114 * b > 140 else 0xFFFFFF


# The color (red, green, blue from 0 to 1) while it is dragged in the open color picker, chosen
# when the mouse is released.
_dragged_color: list[float] = []


def _render_color_popup(current: int | None) -> int | None:
    """The color chosen in this frame, if any; ``current`` None: the devices differ."""
    picked: int | None = None
    if begin_tab_bar("##color_tabs"):
        if imgui.begin_tab_item(S.COLOR_STANDARD)[0]:
            imgui.text_disabled(S.COLOR_THEME_COLORS)
            for col, base in enumerate(_THEME_COLORS):
                if col:
                    imgui.same_line()
                if _swatch(base, current):
                    picked = base
            shades = {0xFFFFFF: _WHITE_SHADES, 0x000000: _BLACK_SHADES}
            for row in range(len(_SHADES)):
                for col, base in enumerate(_THEME_COLORS):
                    if col:
                        imgui.same_line()
                    amount = shades.get(base, _SHADES)[row]
                    rgb = shade(base, amount)
                    if _swatch(rgb, current):
                        picked = rgb
            imgui.text_disabled(S.COLOR_STANDARD_COLORS)
            for col, rgb in enumerate(_STANDARD_COLORS):
                if col:
                    imgui.same_line()
                if _swatch(rgb, current):
                    picked = rgb
            imgui.end_tab_item()
        if imgui.begin_tab_item(S.COLOR_ADVANCED)[0]:
            start = current if current is not None else 0xFFFFFF
            color = _dragged_color or [
                ((start >> s) & 0xFF) / 255.0 for s in (16, 8, 0)
            ]
            width = imgui.calc_item_width()
            # No options menu: its texts are untranslated. No text fields: the picker takes a
            # hex color over while it is typed.
            changed, color = imgui.color_picker3(
                "##color_picker",
                color,
                imgui.ColorEditFlags_.no_inputs | imgui.ColorEditFlags_.no_options,
            )
            if changed:
                _dragged_color[:] = color
            shows_none = current is None and not _dragged_color
            r, g, b = (round(c * 255) for c in color)
            rgb = (r << 16) | (g << 8) | b
            if imgui.is_item_deactivated() and _dragged_color:
                _dragged_color.clear()
                picked = rgb
            shown = "" if shows_none else f"#{rgb:06X}"
            imgui.set_next_item_width(width)
            _, text = imgui.input_text("##color_hex", shown)
            if finished_edit(shown, text) and text != shown:
                entered = parse_color(text)
                if entered is not None:
                    picked = int(entered[1:], 16)
            imgui.end_tab_item()
        imgui.end_tab_bar()
    if picked is not None:
        imgui.close_current_popup()
    return picked


def _swatch(rgb: int, current: int | None) -> bool:
    size = imgui.ImVec2(px(18.0), px(18.0))
    if rgb == current:
        imgui.push_style_var(imgui.StyleVar_.frame_border_size, px(2.0))
    clicked = imgui.color_button(
        f"#{rgb:06X}##swatch", _vec4(rgb), imgui.ColorEditFlags_.no_tooltip, size
    )
    if rgb == current:
        imgui.pop_style_var()
    if imgui.is_item_hovered():
        imgui.set_tooltip(f"#{rgb:06X}")
    return clicked


def _vec4(rgb: int) -> imgui.ImVec4:
    return imgui.ImVec4(
        ((rgb >> 16) & 0xFF) / 255.0,
        ((rgb >> 8) & 0xFF) / 255.0,
        (rgb & 0xFF) / 255.0,
        1.0,
    )


# Month shown by each open date popup, keyed by widget id.
_shown_month: dict[str, tuple[int, int]] = {}


def render_date_param(
    widget_id: str,
    value: str,
    year_shown: bool,
    on_change: Callable[[str], None],
    differs: bool,
) -> None:
    """A date entry with a button that opens a calendar."""
    regional = regional_format()
    width = imgui.calc_item_width()
    button = imgui.calc_text_size("…").x + 2 * imgui.get_style().frame_padding.x
    spacing = imgui.get_style().item_inner_spacing.x
    imgui.set_next_item_width(max(px(60.0), width - button - spacing))
    shown = "" if differs else format_date(value, year_shown, regional)
    if differs:
        _, text = imgui.input_text_with_hint(f"##{widget_id}", S.PARAM_DIFFERS, "")
    else:
        _, text = imgui.input_text(f"##{widget_id}", shown)
    if finished_edit(shown, text) and text != shown:
        date = parse_date(text, year_shown, value, regional)
        if date is not None:
            on_change(date)
    imgui.same_line(0, spacing)
    popup = f"##date_popup_{widget_id}"
    if imgui.button(f"…##date_{widget_id}"):
        current = _date_of(value)
        _shown_month[widget_id] = (current.year, current.month)
        imgui.open_popup(popup)
    if imgui.begin_popup(popup):
        picked = _render_calendar(widget_id, _date_of(value), regional.months)
        if picked is not None:
            on_change(picked.isoformat())
            imgui.close_current_popup()
        imgui.end_popup()


def _date_of(stored: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(stored)
    except ValueError:
        return datetime.date.today()


def _render_calendar(
    widget_id: str, selected: datetime.date, months: Sequence[str]
) -> datetime.date | None:
    year, month = _shown_month.get(widget_id, (selected.year, selected.month))
    if imgui.arrow_button("##prev_month", imgui.Dir.left) and (year, month) > (
        datetime.MINYEAR,
        1,
    ):
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    imgui.same_line()
    imgui.text(f"{months[month - 1]} {year}")
    imgui.same_line()
    if imgui.arrow_button("##next_month", imgui.Dir.right) and (year, month) < (
        datetime.MAXYEAR,
        12,
    ):
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    _shown_month[widget_id] = (year, month)

    picked: datetime.date | None = None
    flags = imgui.TableFlags_.sizing_fixed_same | imgui.TableFlags_.no_saved_settings
    if imgui.begin_table("##calendar", 7, flags):
        for name in S.CALENDAR_WEEKDAYS.split():
            imgui.table_next_column()
            imgui.text_disabled(name)
        # The last week of December 9999 extends beyond datetime.date.max.
        days = calendar.Calendar(firstweekday=0).itermonthdays3(year, month)
        for y, m, d in days:
            if y > datetime.MAXYEAR:
                break
            day = datetime.date(y, m, d)
            imgui.table_next_column()
            if day.month != month:
                imgui.push_style_color(
                    imgui.Col_.text,
                    imgui.get_style_color_vec4(imgui.Col_.text_disabled),
                )
            clicked = imgui.selectable(
                f"{day.day:2d}##{day.isoformat()}",
                day == selected,
                0,
                imgui.ImVec2(imgui.calc_text_size("00").x, 0),
            )[0]
            if day.month != month:
                imgui.pop_style_color()
            if clicked:
                picked = day
        imgui.end_table()
    return picked
