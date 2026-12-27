"""An editor reading the firmware of a simulated MDT device: the project, the operations queue
and the connection are the real ones, over a real ``XKNX``. The device keeps every frame it gets,
so a test can tell that it was only read."""

from __future__ import annotations

from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import mdt_firmware
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.app.plugins.project.tests._mdt_firmware_bus import FirmwareEditor

OTHER_ADDRESS = "1.1.2"
# How long a test waits for something that always comes; never how long it takes.


class FirmwareWindow:
    """The firmware part of Plugin Config, drawn and clicked with the mouse."""

    def __init__(self, editor: FirmwareEditor, monkeypatch: pytest.MonkeyPatch) -> None:
        self.editor = editor
        self.panel = mdt_firmware.MdtFirmwarePanel(editor.operations.enqueue_action)
        self.node = editor.node
        self.texts: list[str] = []
        self._buttons: dict[str, tuple[float, float]] = {}
        self._mouse = (-1.0, -1.0)
        real_button, real_text = imgui.button, imgui.text_wrapped

        def button(label: str, *args: Any) -> bool:
            clicked = real_button(label, *args)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._buttons[label] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
            return clicked

        def text_wrapped(text: str) -> None:
            self.texts.append(text)
            real_text(text)

        monkeypatch.setattr(imgui, "button", button)
        monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
        self._context = imgui.create_context()
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(1000, 1000)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def draw(self) -> list[str]:
        """The texts shown for the device chosen, after a frame of the editor."""
        self.editor.frame()
        self.texts = []
        self._buttons = {}
        device = self.editor.project.find_device_by_node_id(self.node)
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(1000, 1000))
        imgui.begin("Plugin Config")
        if device is not None:
            self.panel.render(device, self.editor.project, default_open=True)
        imgui.end()
        imgui.end_frame()
        return self.texts

    def click(self, label: str) -> None:
        self.draw()
        io = imgui.get_io()
        io.add_mouse_pos_event(*self._buttons[label])
        self.draw()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.draw()

    def item(self) -> QueueItem | None:
        """The newest operation, running, waiting or ended."""
        queue = self.editor.operations.program_queue
        found = [*queue.queued, *([queue.current] if queue.current else [])]
        return (found or [*queue.history, None])[0]

    def close(self) -> None:
        imgui.destroy_context(self._context)
