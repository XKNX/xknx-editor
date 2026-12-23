"""Headless Gira DALI panel with scripted controls and a simulated gateway."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import gira_dali as ui
from editor_gui.plugins.project.ui.gira_dali import GiraDaliPanel

from .test_gira_dali import _configured_device, _PanelFakeProgrammer, _project_svc


class GiraWindow:
    """Render the panel with scripted input and execute queued operations on a gateway."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.device, self.values = _configured_device()
        service, self.edits = _project_svc(self.device, self.values)
        self.gateway = _PanelFakeProgrammer()
        self.pending: list[tuple[Any, Callable[[], None], bool]] = []
        self.panel = GiraDaliPanel(self.queue, service)
        self.tab = "ecg"
        self.click = ""
        self.inputs: dict[str, Any] = {}
        self.messages: list[str] = []
        monkeypatch.setattr(ui, "begin_tab_bar", lambda *_: True)
        monkeypatch.setattr(
            imgui,
            "begin_tab_item",
            lambda label: (label.endswith("###gira_test_" + self.tab), False),
        )
        monkeypatch.setattr(imgui, "end_tab_item", lambda: None)
        monkeypatch.setattr(imgui, "end_tab_bar", lambda: None)
        monkeypatch.setattr(imgui, "button", self.button)
        monkeypatch.setattr(imgui, "input_int", self.input)
        monkeypatch.setattr(imgui, "input_text", self.input)
        monkeypatch.setattr(ui, "combo", self.input)
        monkeypatch.setattr(imgui, "text_disabled", self.messages.append)
        monkeypatch.setattr(imgui, "text_wrapped", self.messages.append)
        monkeypatch.setattr(
            imgui, "text_colored", lambda _, text: self.messages.append(text)
        )

    def input(self, label: str, current: Any, *_: Any) -> tuple[bool, Any]:
        new = self.inputs.pop(label, current)
        return new != current, new

    def button(self, label: str) -> bool:
        if (
            label != self.click
            or imgui.get_current_context().current_item_flags
            & imgui.ItemFlags_.disabled
        ):
            return False
        self.click = ""
        return True

    def queue(
        self, device: Any, op: Any, text: str, ended: Callable[[], None], writes: bool
    ) -> None:
        assert device is self.device
        self.pending.append((op, ended, writes))

    async def execute(self, *, writes: bool) -> None:
        ((op, ended, actual),) = self.pending
        self.pending.clear()
        assert actual == writes
        try:
            await op(self.gateway)
        finally:
            ended()

    def frame(self, click: str = "", *, connected: bool = True) -> None:
        self.click = click
        self.messages.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(1300, 1700))
        imgui.begin("DALI")
        self.panel.render(self.device, connected=connected)
        imgui.end()
        imgui.end_frame()
        self.panel.end_frame(connected=connected)


@pytest.fixture(name="window")
def gira_window(monkeypatch: pytest.MonkeyPatch) -> Iterator[GiraWindow]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(1400, 1800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        yield GiraWindow(monkeypatch)
    finally:
        imgui.destroy_context(ctx)
