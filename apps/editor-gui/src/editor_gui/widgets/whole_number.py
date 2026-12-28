"""A field for a whole number that keeps what was typed, also when it is no number that can be
used: whoever reads it (:func:`whole_number`) refuses that instead of taking another number."""

from __future__ import annotations

from imgui_bundle import imgui

# What the buttons add or take away with Ctrl held, as in imgui's own number field.
_FAST_STEP = 100


def whole_number(text: str, highest: int) -> int | None:
    """The number typed in a field, None unless it is one from 0 to ``highest``."""
    text = text.strip()
    # Only plain digits: int() also takes "+1" and "1_0".
    if not (text.isascii() and text.isdigit()):
        return None
    # The length first, as int() refuses thousands of digits.
    digits = text.lstrip("0") or "0"
    if len(digits) > len(str(highest)) or int(digits) > highest:
        return None
    return int(digits)


def whole_number_field(label: str, text: str, low: int, high: int) -> str:
    """The field ``label`` with the buttons "-" and "+", as wide as the next item; returns its
    text. The buttons stay within ``low`` to ``high``, and lead to ``low`` from what is no
    number; what is typed is left as it is."""
    spacing = imgui.get_style().item_inner_spacing.x
    side = imgui.get_frame_height()
    width = max(1.0, imgui.calc_item_width() - 2 * (side + spacing))
    imgui.set_next_item_width(width)
    # A click selects the number, as in imgui's own number field: typing replaces it.
    flags = imgui.InputTextFlags_.chars_decimal | imgui.InputTextFlags_.auto_select_all
    _, text = imgui.input_text(label, text, flags)
    imgui.push_item_flag(imgui.ItemFlags_.button_repeat, True)
    for sign, name in ((-1, "-"), (1, "+")):
        imgui.same_line(0.0, spacing)
        if imgui.button(f"{name}{label}", imgui.ImVec2(side, side)):
            step = sign * (_FAST_STEP if imgui.get_io().key_ctrl else 1)
            try:
                value = int(text) + step
            except ValueError:
                value = low
            text = str(max(low, min(value, high)))
    imgui.pop_item_flag()
    return text
