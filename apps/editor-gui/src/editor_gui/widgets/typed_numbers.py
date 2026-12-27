"""Numbers typed into imgui's own fields: input_float, input_double, drag_float, slider_float."""

import locale

from imgui_bundle import imgui


def use_system_decimal_separator() -> None:
    """Have the fields of the current imgui context take decimals where the system writes them with
    a comma. imgui reads a typed text with the C library, which follows the system's number format,
    but otherwise makes every separator typed a point: "0,5" and "0.5" were read as 0.

    Either separator can be typed. The number format itself stays: the column widths imgui has
    stored are written in it."""
    separator = str(locale.localeconv()["decimal_point"])
    if len(separator) == 1:
        imgui.get_platform_io().platform_locale_decimal_point = ord(separator)
