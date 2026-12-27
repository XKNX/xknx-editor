"""What the info icon says while a monitor lacks its oldest entries because of its limit."""

from __future__ import annotations

from imgui_bundle import imgui

from editor_gui.plugins.monitor.strings import S
from editor_gui.widgets.description import wrapped_tooltip
from xknxeditor.app.plugins.monitor.formatting import date_text, time_text
from xknxeditor.app.plugins.monitor.records import Missing


def missing_tooltip(missing: Missing) -> None:
    """The tooltip of the icon drawn last: how many entries are missing, and from when on there
    are all."""
    if missing.complete_from is None or not imgui.is_item_hovered():
        return
    start = missing.complete_from
    text = S.ENTRIES_MISSING(missing.entries)
    time = f"{date_text(start)} {time_text(start)}"
    wrapped_tooltip(text.format(count=missing.entries, time=time))
