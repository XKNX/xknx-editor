"""A field for a number that chooses what an action reaches: a lamp, a group, a scene.

``imgui.input_int`` keeps the number that was valid last when the field is emptied, and takes a
very large number for another one (4294967301 for 5), so what was typed cannot be told from it.
"""

from __future__ import annotations

import re

from imgui_bundle import imgui

# The module, not status_color: the theme module imports the widgets package itself.
from editor_gui import theme
from editor_gui.widgets.flow import same_line_if_fits, text_width
from editor_gui.widgets.strings import S

_WHOLE_NUMBER = re.compile(r"\s*[+-]?[0-9]+\s*")
# No range needs more digits, and int() refuses thousands of them.
_MAX_LENGTH = 100
# What a click on plus or minus adds with Ctrl held, as in imgui's own field.
_FAST_STEP = 100


def _parsed(text: str) -> int | None:
    if len(text) > _MAX_LENGTH or not _WHOLE_NUMBER.fullmatch(text):
        return None
    return int(text)


def number_in_range(text: str, minimum: int, maximum: int) -> int | None:
    """The whole number typed, None for one out of range or for text that is none."""
    number = _parsed(text)
    return number if number is not None and minimum <= number <= maximum else None


def range_text(minimum: int, maximum: int) -> str:
    return S.DPT_VALUE_RANGE.format(minimum=minimum, maximum=maximum)


def show_range(minimum: int, maximum: int) -> None:
    """Name the range beside the field drawn last, or below it where the window or the table
    cell is too narrow."""
    text = range_text(minimum, maximum)
    right = imgui.get_cursor_screen_pos().x + imgui.get_content_region_avail().x
    same_line_if_fits(text_width(text), right=right)
    imgui.push_style_color(imgui.Col_.text, theme.status_color("error"))
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def _stepped(text: str, minimum: int, maximum: int) -> int | None:
    """Minus and plus beside the field; the number one of them was clicked for."""
    number = _parsed(text)
    style = imgui.get_style()
    side = imgui.get_frame_height()
    step = _FAST_STEP if imgui.get_io().key_ctrl else 1
    chosen: int | None = None
    imgui.push_style_var(
        imgui.StyleVar_.frame_padding,
        imgui.ImVec2(style.frame_padding.y, style.frame_padding.y),
    )
    imgui.push_item_flag(imgui.ItemFlags_.button_repeat, True)
    for sign, delta in (("-", -step), ("+", step)):
        imgui.same_line(0.0, style.item_inner_spacing.x)
        possible = number is not None and (
            number > minimum if delta < 0 else number < maximum
        )
        imgui.begin_disabled(not possible)
        if imgui.button(sign, imgui.ImVec2(side, side)) and number is not None:
            chosen = min(max(number + delta, minimum), maximum)
        imgui.end_disabled()
    imgui.pop_item_flag()
    imgui.pop_style_var()
    return chosen


def number_in_progress() -> bool:
    """Whether the number the :func:`number_field` just drawn returned may still change, as the
    field is typed into or its plus or minus is held: 1 on the way to 12. What starts by itself
    waits until then. Not to be asked after a number that was refused."""
    return imgui.is_item_active()


def number_field[K](
    label: str,
    value: int | None,
    minimum: int,
    maximum: int,
    texts: dict[K, str],
    key: K,
) -> int | None:
    """A field like ``imgui.input_int`` for a number from ``minimum`` to ``maximum``; the number
    in it, None while that is no number in this range. Then no action may start.

    What was typed stays, with the range beside it: ``texts``, which the caller keeps, holds it
    under ``key``. A ``value`` the caller sets is shown instead of it."""
    kept = texts.get(key)
    typed = None if kept is None else number_in_range(kept, minimum, maximum)
    if value is None:
        # Another range may take what was refused.
        value = typed
    replaced = kept is not None and typed != value
    if kept is not None and not replaced:
        shown = kept
    else:
        shown = "" if value is None else str(value)

    style = imgui.get_style()
    buttons = 2 * (imgui.get_frame_height() + style.item_inner_spacing.x)
    width = max(1.0, imgui.calc_item_width() - buttons)
    imgui.begin_group()
    imgui.push_id(label)
    imgui.set_next_item_width(width)
    changed, text = imgui.input_text(
        "##number",
        shown,
        imgui.InputTextFlags_.chars_decimal | imgui.InputTextFlags_.auto_select_all,
    )
    active = imgui.is_item_active()
    if changed and (active or not replaced):
        value = number_in_range(text, minimum, maximum)
    else:
        # A field just left gives its text once more, also when the caller has set another number.
        text = shown
    stepped = _stepped(text, minimum, maximum)
    if stepped is not None:
        value, text = stepped, str(stepped)
        active = False
    imgui.pop_id()
    visible = label.split("##", 1)[0]
    if visible:
        imgui.same_line(0.0, style.item_inner_spacing.x)
        imgui.text_unformatted(visible)
    imgui.end_group()

    if active or value is None:
        texts[key] = text
    else:
        texts.pop(key, None)
    if value is None:
        show_range(minimum, maximum)
    return value
