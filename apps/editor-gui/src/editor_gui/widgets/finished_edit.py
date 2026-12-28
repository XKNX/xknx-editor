"""Whether a text field was left with another text than it was entered with."""

from __future__ import annotations

from imgui_bundle import imgui

# The text each field that has the keyboard had when it took it, by its item. The field entered
# next already has the keyboard when the one left reports it.
_entered: dict[int, str] = {}


def finished_edit(before: str, after: str) -> bool:
    """Called right after a text field was drawn with the text ``before`` and returned ``after``:
    whether it was just left with a text to store. imgui also reports a field as edited whose
    text is back to what it was (Escape, undo). That is nothing to store: the element may have
    another value by now, which the old text would replace."""
    item = imgui.get_item_id()
    if imgui.is_item_activated():
        _entered[item] = before
    edited = imgui.is_item_deactivated_after_edit()
    if not edited and not imgui.is_item_deactivated():
        return False
    return after != _entered.pop(item, None) and edited
