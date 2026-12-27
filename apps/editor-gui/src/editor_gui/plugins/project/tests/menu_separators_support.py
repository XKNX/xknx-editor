from __future__ import annotations

from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

_SEPARATOR = "---"


class _Menu:
    """Records what the open context menu shows, in order (``---`` for a separator)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.shown: list[str] = []
        real_separator = imgui.separator
        real_menu_item = imgui.menu_item
        real_begin_menu = imgui.begin_menu

        def in_popup() -> bool:
            return bool(internal.get_current_window().flags & imgui.WindowFlags_.popup)

        def separator() -> None:
            if in_popup():
                self.shown.append(_SEPARATOR)
            real_separator()

        def menu_item(label: str, *args: Any) -> Any:
            if in_popup():
                self.shown.append(label)
            return real_menu_item(label, *args)

        def begin_menu(label: str, *args: Any) -> bool:
            if in_popup():
                self.shown.append(label)
            return real_begin_menu(label, *args)

        monkeypatch.setattr(imgui, "separator", separator)
        monkeypatch.setattr(imgui, "menu_item", menu_item)
        monkeypatch.setattr(imgui, "begin_menu", begin_menu)
