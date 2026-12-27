"""Checkboxes and radio buttons about the size of the text, the same size everywhere in the app."""

from __future__ import annotations

from imgui_bundle import imgui

from editor_gui.widgets.choice import choice_colors


def checkbox(label: str, value: bool, *, centred: bool = False) -> tuple[bool, bool]:
    """A checkbox about the size of the text. ``centred`` lines it up with full-height fields
    (buttons, inputs) on the same row; otherwise it lines up with plain text."""
    padding = imgui.get_style().frame_padding
    small = padding.y / 4
    if centred:
        imgui.set_cursor_pos_y(imgui.get_cursor_pos_y() + padding.y - small)
    imgui.push_style_var(imgui.StyleVar_.frame_padding, imgui.ImVec2(padding.x, small))
    result = imgui.checkbox(label, value)
    imgui.pop_style_var()
    return result


def checkbox_row_height() -> float:
    """How far apart rows of a :func:`checkbox` and text beside it are, for ``ListClipper.begin``:
    in whole pixels, as imgui places them on the screen. Measured by the clipper, a height with a
    fraction (at 125 % scaling) grows once the first row is above the screen, and the list jumps."""
    style = imgui.get_style()
    height = imgui.get_text_line_height() + style.frame_padding.y / 2
    return float(int(height + style.item_spacing.y))


def wrapped_checkbox(label: str, value: bool) -> tuple[bool, bool]:
    """A checkbox whose text wraps at the window's edge instead of making it wider (a long text
    on a phone); a click on the text toggles it too. ``label`` may end with an ``##id``."""
    text, _, key = label.partition("##")
    changed, value = checkbox(f"##{key or text}", value)
    imgui.same_line(0.0, imgui.get_style().item_inner_spacing.x)
    imgui.push_text_wrap_pos(0.0)
    imgui.text(text)
    imgui.pop_text_wrap_pos()
    if imgui.is_item_clicked():
        changed, value = True, not value
    return changed, value


def checkbox_text_indent() -> float:
    """How far right of a :func:`checkbox` (or :func:`wrapped_checkbox`) its text starts: the
    indent that lines up what belongs to it below (fields, hints) with its text."""
    padding = imgui.get_style().frame_padding
    box = imgui.get_font_size() + 2 * (padding.y / 4)
    return box + imgui.get_style().item_inner_spacing.x


def radio_button(label: str, active: bool, *, centred: bool = False) -> bool:
    """A radio button about the size of the text; whether it was clicked. ``centred`` lines it
    up with full-height fields (buttons, inputs) on the same row; otherwise it lines up with
    plain text."""
    padding = imgui.get_style().frame_padding
    small = padding.y / 4
    if centred:
        imgui.set_cursor_pos_y(imgui.get_cursor_pos_y() + padding.y - small)
    imgui.push_style_var(imgui.StyleVar_.frame_padding, imgui.ImVec2(padding.x, small))
    # The dot in the theme's choice color where it has one (the light theme's blue).
    choice = choice_colors()
    if choice is not None:
        imgui.push_style_color(imgui.Col_.check_mark, choice.fill)
    pressed = imgui.radio_button(label, active)
    if choice is not None:
        imgui.pop_style_color()
    imgui.pop_style_var()
    return pressed


def wrapped_radio_button(label: str, active: bool) -> bool:
    """A :func:`radio_button` whose text wraps at the window's edge instead of being cut off there;
    a click on the text chooses it too. ``label`` may end with an ``##id``."""
    text, _, key = label.partition("##")
    pressed = radio_button(f"##{key or text}", active)
    imgui.same_line(0.0, imgui.get_style().item_inner_spacing.x)
    imgui.push_text_wrap_pos(0.0)
    imgui.text(text)
    imgui.pop_text_wrap_pos()
    return pressed or imgui.is_item_clicked()


def radio_button_width(text: str) -> float:
    """How wide a :func:`radio_button` with ``text`` (no ``##id``) is: its circle, and its text
    after the inner spacing."""
    if not text:
        return checkbox_text_indent() - imgui.get_style().item_inner_spacing.x
    return checkbox_text_indent() + imgui.calc_text_size(text).x


def radio_beside_field(label: str, active: bool) -> bool:
    """A radio button followed on its row by a full-height field (an input, a drop-down): both
    centred on the row, the field drawn next. Whether it was clicked."""
    # In a group, so that the row starts at its top, not where the lowered radio button does.
    imgui.begin_group()
    pressed = radio_button(label, active, centred=True)
    imgui.end_group()
    imgui.same_line()
    return pressed
