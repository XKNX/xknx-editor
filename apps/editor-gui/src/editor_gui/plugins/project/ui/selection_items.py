"""The items that select several rows of a list or tree from the context menu of one."""

from __future__ import annotations

from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S


def render_selection_items(
    *,
    selected: bool,
    can_remove: bool = True,
    can_extend: bool,
    toggle: Callable[[], None],
    extend: Callable[[], None],
) -> None:
    """What Ctrl+click (``toggle``) and Shift+click (``extend``) on the row do, for touch, which
    has no keys. ``selected``: whether the row is, and ``can_remove`` whether it can be taken out;
    ``can_extend``: whether a range has a row to start at."""
    if not selected:
        if imgui.menu_item(S.GA_ADD_TO_SELECTION, "", False)[0]:
            toggle()
    elif imgui.menu_item(S.GA_REMOVE_FROM_SELECTION, "", False, can_remove)[0]:
        toggle()
    if imgui.menu_item(S.GA_SELECT_UP_TO_HERE, "", False, can_extend)[0]:
        extend()
