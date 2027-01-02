"""Wrapped text with its lines as far apart as in Windows dialogs, and vertical room between items.

The font's own line height leaves less room between lines than the text of Windows dialogs has,
and ImGui's wrapped text has no line spacing, so the text is broken into lines here (where a WPF
TextBlock breaks it, see ``text_layout``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.widgets import text_layout
from editor_gui.widgets.dpi import px

if TYPE_CHECKING:
    from editor_gui.widgets.text_selection import TextSelection

# Gap at 100 % scaling between the lines of a wrapped text, beyond the font's line height.
LINE_GAP = 2.0


def wrap_lines(text: str, width: float) -> list[str]:
    """``text`` broken into lines at most ``width`` wide, in the current font, where a WPF
    TextBlock breaks it (see ``text_layout.wrap``). The spaces a line starts with stay (an
    indent)."""
    return text_layout.wrap(text, width)


def text_height(lines: int) -> float:
    """Height of ``lines`` lines of wrapped text in the current font, with the gaps between."""
    return lines * imgui.get_text_line_height() + (lines - 1) * px(LINE_GAP)


def wrapped_text(
    text: str,
    width: float,
    selection: TextSelection | None = None,
    prefix: str = "",
) -> None:
    """``text`` wrapped at ``width`` from the cursor, as one item; with ``selection`` its lines
    can be selected (a block of the text it holds, ``prefix`` what a copy of it begins with)."""
    spacing = imgui.get_style().item_spacing
    imgui.push_style_var(
        imgui.StyleVar_.item_spacing, imgui.ImVec2(spacing.x, px(LINE_GAP))
    )
    imgui.begin_group()
    for n, (joiner, line) in enumerate(text_layout.wrap_with_joiners(text, width)):
        if selection is not None:
            selection.line(line, "\n" if n == 0 else joiner, "" if n else prefix)
        text_layout.draw_text(line)
    imgui.end_group()
    imgui.pop_style_var()


def colored_text(text: str, color: imgui.ImVec4) -> None:
    """``text`` in ``color``, wrapped at the right edge (``imgui.text_colored`` does not wrap)."""
    imgui.push_style_color(imgui.Col_.text, color)
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def status_text(text: str, kind: str) -> None:
    """``text`` wrapped in the theme's color for ``kind`` (see ``theme.status_color``)."""
    # Imported here, as the theme module imports widgets that use this one.
    from editor_gui.theme import status_color

    colored_text(text, status_color(kind))


def dimmed_text(text: str) -> None:
    """``text`` in the gray of ``imgui.text_disabled``, which does not wrap, but wrapped."""
    colored_text(text, imgui.get_style_color_vec4(imgui.Col_.text_disabled))


def vertical_space(height: float) -> None:
    """``height`` more room below the item above than the usual spacing."""
    spacing = imgui.get_style().item_spacing
    imgui.push_style_var(imgui.StyleVar_.item_spacing, imgui.ImVec2(spacing.x, 0.0))
    imgui.dummy(imgui.ImVec2(0.0, height))
    imgui.pop_style_var()
