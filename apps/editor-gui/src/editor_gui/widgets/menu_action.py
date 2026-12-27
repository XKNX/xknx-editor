"""What a menu of the menu bar offers, as the menu shows it and the command palette lists it."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import NamedTuple

from imgui_bundle import imgui


class MenuAction(NamedTuple):
    """An item of a menu."""

    label: str
    run: Callable[[], object]
    enabled: bool = True
    # The tooltip, and the one of a disabled item in its place that tells why it is disabled.
    hint: str = ""
    why_not: str = ""
    # Where it is inside the menu, for the command palette.
    section: str = ""


def render_menu_actions(actions: Iterable[MenuAction]) -> None:
    """The items of the open menu; a chosen one runs."""
    for action in actions:
        if imgui.menu_item(action.label, "", False, action.enabled)[0]:
            action.run()
        why_not = "" if action.enabled else action.why_not
        tooltip = why_not or action.hint
        if tooltip and imgui.is_item_hovered(
            imgui.HoveredFlags_.for_tooltip | imgui.HoveredFlags_.allow_when_disabled
        ):
            imgui.set_tooltip(tooltip)
