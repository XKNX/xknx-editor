"""Which tab of a tab bar comes to the front next, asked for from elsewhere (the command palette)."""

from __future__ import annotations

from typing import NamedTuple

from imgui_bundle import imgui


class Tab(NamedTuple):
    """A tab of a panel: its key and its label."""

    key: str
    label: str


class TabRequest:
    """The tab asked for, until its tab bar is drawn."""

    def __init__(self) -> None:
        self._key: str | None = None

    def ask(self, key: str) -> None:
        self._key = key

    def flags(self, key: str) -> int:
        """The flags for ``begin_tab_item`` of the tab ``key``: once, those that select it."""
        if self._key != key:
            return int(imgui.TabItemFlags_.none)
        self._key = None
        return int(imgui.TabItemFlags_.set_selected)
