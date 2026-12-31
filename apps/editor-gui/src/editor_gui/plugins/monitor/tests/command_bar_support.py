"""The command bars of the Monitor with their drop-down of the types."""

from __future__ import annotations

from typing import Any

import pytest
from imgui_bundle import imgui
from xknx.telegram import GroupAddress

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.panel_support import _WRITE, Panel
from editor_gui.widgets import type_choice
from xknxeditor.app.plugins.monitor.formatting import GroupAddressEntry

# pyright: reportPrivateUsage=false

_NAMES = {
    "DPT-1": "1-bit",
    "DPST-1-1": "switch",
    "DPT-5": "8-bit unsigned value",
    "DPST-5-1": "percentage (0..100%)",
    "DPST-9-1": "temperature (°C)",
}
_UNKNOWN = "9/1/30"
_UNTYPED = "1/2/4"


class Bar:
    """A command bar whose drop-down of the types is used by :meth:`choose`."""

    def __init__(
        self, panel: Panel, monkeypatch: pytest.MonkeyPatch, objects: bool
    ) -> None:
        self.panel, self.monkeypatch, self.objects = panel, monkeypatch, objects
        panel.objects = objects
        panel.index.type_names = _NAMES
        self.write = S.MONITOR_WRITE if objects else _WRITE
        self.value = panel.panel._write_value if objects else panel.panel._cmd_value
        self.set_type(_UNTYPED, None)
        # The type the drop-down showed in the last frame; None without a drop-down.
        self.shown: str | None = None
        self.tooltips: list[str] = []
        self._pick: str | None = None
        real, tooltip = type_choice.dpt_combo, imgui.set_item_tooltip

        def combo(widget_id: str, token: str, *args: Any) -> tuple[bool, str]:
            self.shown = token
            real(widget_id, token, *args)
            pick, self._pick = self._pick, None
            return (False, token) if pick is None else (True, pick)

        def noted(text: str) -> None:
            self.tooltips.append(text)
            tooltip(text)

        monkeypatch.setattr(type_choice, "dpt_combo", combo)
        monkeypatch.setattr(imgui, "set_item_tooltip", noted)

    def set_type(self, address: str, token: str | None) -> None:
        """Give ``address`` this type in the project."""
        raw = GroupAddress(address).raw
        self.panel.index.group_addresses[raw] = GroupAddressEntry(address, "", token)
        for ga in self.panel.group_addresses:
            if ga.address == address:
                ga.datapoint_type = token

    def frame(self) -> None:
        self.shown = None
        self.tooltips.clear()
        self.panel.screen.frame()

    def go_to(self, address: str) -> None:
        if self.objects:
            self.panel.panel._selected = address
        else:
            self.panel.panel._cmd_address = address
        self.frame()

    def choose(self, token: str) -> None:
        self._pick = token
        self.frame()
        assert self._pick is None, "no drop-down"
        self.frame()

    @property
    def can_write(self) -> bool:
        return self.panel.screen.buttons[self.write]
