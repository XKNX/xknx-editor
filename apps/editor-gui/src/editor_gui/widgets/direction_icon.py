"""The arrow that shows whether a group object receives, sends or both, in the lists of group
objects."""

from __future__ import annotations

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.color import themed
from editor_gui.widgets.dpi import px
from editor_gui.widgets.icons import draw_direction_arrow
from editor_gui.widgets.strings import S
from xknxeditor.app.device import ObjectDirection

# Amber = the object sends, blue = it receives, teal = both, grey-blue = neither. Each as (on dark
# themes, on light themes).
_COLORS = {
    ObjectDirection.OUTPUT: (
        imgui.ImVec4(0.92, 0.74, 0.42, 1.0),
        imgui.ImVec4(0.62, 0.36, 0.0, 1.0),
    ),
    ObjectDirection.INPUT: (
        imgui.ImVec4(0.45, 0.7, 0.92, 1.0),
        imgui.ImVec4(0.1, 0.38, 0.7, 1.0),
    ),
    ObjectDirection.INPUT_OUTPUT: (
        imgui.ImVec4(0.45, 0.82, 0.72, 1.0),
        imgui.ImVec4(0.0, 0.5, 0.42, 1.0),
    ),
    ObjectDirection.NONE: (
        imgui.ImVec4(0.6, 0.6, 0.66, 1.0),
        imgui.ImVec4(0.4, 0.4, 0.46, 1.0),
    ),
}


def direction_color(direction: ObjectDirection) -> imgui.ImVec4:
    """The colour of the direction's arrow, and of the values an object with it has."""
    return themed(*_COLORS[direction])


def direction_text(direction: ObjectDirection) -> str:
    return {
        ObjectDirection.INPUT: S.GROUP_OBJECT_INPUT,
        ObjectDirection.OUTPUT: S.GROUP_OBJECT_OUTPUT,
        ObjectDirection.INPUT_OUTPUT: S.GROUP_OBJECT_INPUT_OUTPUT,
        ObjectDirection.NONE: S.GROUP_OBJECT_NO_DIRECTION,
    }[direction]


def direction_icon(direction: ObjectDirection) -> None:
    """The arrow of a group object before its name, which follows on the same line: down for an
    input, up for an output, both ways for both, a dash for neither. Its tooltip names it."""
    line = imgui.get_text_line_height()
    # Texts in a table row with fields start lower than its cells.
    lower = internal.get_current_window().dc.curr_line_text_base_offset
    side = round(px(11.0))
    pos = imgui.get_cursor_screen_pos()
    imgui.dummy(imgui.ImVec2(side, lower + line))
    if imgui.is_item_hovered():
        imgui.set_tooltip(direction_text(direction))
    draw_direction_arrow(
        imgui.ImVec2(pos.x, pos.y + lower + (line - side) / 2),
        side,
        imgui.get_color_u32(direction_color(direction)),
        up=direction in (ObjectDirection.OUTPUT, ObjectDirection.INPUT_OUTPUT),
        down=direction in (ObjectDirection.INPUT, ObjectDirection.INPUT_OUTPUT),
    )
    imgui.same_line(0.0, round(px(5.0)))
