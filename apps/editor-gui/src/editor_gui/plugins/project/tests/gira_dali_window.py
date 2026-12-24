"""Headless Gira DALI panel with scripted controls and a simulated gateway."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.program_queue import OperationState, QueueItem
from editor_gui.plugins.project.ui import gira_dali as ui
from editor_gui.plugins.project.ui.gira_dali import GiraDaliPanel

from .test_gira_dali import _configured_device, _PanelFakeProgrammer, _project_svc


def _disabled() -> bool:
    return bool(
        imgui.get_current_context().current_item_flags & imgui.ItemFlags_.disabled
    )


class Gateway(_PanelFakeProgrammer):
    """The simulated gateway with both DALI lines, which notes the line of what it gets."""

    def __init__(self) -> None:
        super().__init__()
        for (_, pid), table in list(self._tables.items()):
            self._tables[(12, pid)] = table
        # (object index, telegram): 11 is the first DALI line, 12 the second.
        self.sent: list[tuple[int, bytes]] = []

    async def function_property_raw(
        self, object_index: int, property_id: int, data: bytes, *, command: bool
    ) -> bytes:
        if command:
            self.sent.append((object_index, data))
        elif self._last_func in (13, 14, 16, 18):
            # The answer names the ECG that was asked.
            answer = bytearray(
                await super().function_property_raw(
                    object_index, property_id, data, command=False
                )
            )
            answer[1] = self._last_cmd[1]
            return bytes(answer)
        elif self._last_func in (23, 26, 28):
            channel = self._last_cmd[1:3]
            value = {
                23: bytes([150]),
                26: (3500).to_bytes(2, "big"),
                28: self._last_cmd[3:4] + bytes([1, 2, 3, 4]),
            }[self._last_func]
            return bytes([self._last_func]) + channel + value + bytes([1])
        return await super().function_property_raw(
            object_index, property_id, data, command=command
        )


class GiraWindow:
    """Render the panel with scripted input and execute queued operations on a gateway."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        project: Any = None,
        runner: Any = None,
    ) -> None:
        self.device, self.values = _configured_device()
        service, self.edits = _project_svc(self.device, self.values)
        self.project = project or service
        self.gateway = Gateway()
        self.pending: list[tuple[Any, Callable[[], None], bool]] = []
        # What was queued: the device and its entry in the queue.
        self.queued: list[tuple[Any, QueueItem]] = []
        self.panel = GiraDaliPanel(runner or self.queue, self.project)
        self.tab = "ecg"
        self.click = ""
        self.skip = 0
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
        monkeypatch.setattr(imgui, "input_int3", self.input)
        monkeypatch.setattr(imgui, "input_int4", self.input)
        monkeypatch.setattr(imgui, "input_text", self.input)
        monkeypatch.setattr(ui, "combo", self.input)
        monkeypatch.setattr(ui, "checkbox", self.checkbox)
        monkeypatch.setattr(ui, "radio_button", lambda label, _: self.button(label))
        monkeypatch.setattr(
            ui, "row_selectable", lambda label, _: (self.button(label), False)
        )
        monkeypatch.setattr(imgui, "text_disabled", self.messages.append)
        monkeypatch.setattr(imgui, "text_wrapped", self.messages.append)
        monkeypatch.setattr(imgui, "text_unformatted", self.messages.append)
        monkeypatch.setattr(
            imgui, "text_colored", lambda _, text: self.messages.append(text)
        )

    def input(self, label: str, current: Any, *_: Any) -> tuple[bool, Any]:
        if _disabled():
            return False, current
        new = self.inputs.pop(label, current)
        return new != current, new

    def checkbox(self, label: str, value: bool) -> tuple[bool, bool]:
        clicked = self.button(label)
        return clicked, value != clicked

    def button(self, label: str, *_: Any) -> bool:
        # An item in its place, as a dialog lays its buttons out by position.
        imgui.dummy(imgui.ImVec2(0.0, 0.0))
        if label != self.click or _disabled():
            return False
        if self.skip:
            self.skip -= 1
            return False
        self.click = ""
        return True

    def queue(
        self, device: Any, op: Any, text: str, ended: Callable[[], None], writes: bool
    ) -> QueueItem:
        self.pending.append((op, ended, writes))
        item = QueueItem(device.node_id, device.individual_address, device.name, None)
        self.queued.append((device, item))
        return item

    def end(self, state: OperationState, message: str | None = None) -> None:
        """End the queued operation as the queue does, without running it."""
        ((_, ended, _),) = self.pending
        self.pending.clear()
        item = self.queued[-1][1]
        item.message = message
        ended()
        item.state = state

    async def execute(self, *, writes: bool) -> None:
        ((op, ended, actual),) = self.pending
        self.pending.clear()
        assert actual == writes
        item = self.queued[-1][1]
        state = OperationState.FAILED
        try:
            await op(self.gateway)
            state = OperationState.FINISHED
        except asyncio.CancelledError:
            state = OperationState.CANCELED
            raise
        except Exception as exc:
            item.message = str(exc)
            raise
        finally:
            ended()
            item.state = state

    def frame(
        self,
        click: str = "",
        *,
        connected: bool = True,
        skip: int = 0,
        shown: bool = True,
    ) -> None:
        """Draw one frame. ``click`` is the label of what is clicked, after ``skip`` others with
        the same label; ``shown`` whether the tab is open."""
        self.click = click
        self.skip = skip
        self.messages.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(1300, 1700))
        imgui.begin("DALI")
        if shown:
            self.panel.render(self.device, connected=connected)
        imgui.end()
        imgui.end_frame()
        self.panel.end_frame(connected=connected)

    @property
    def clicked(self) -> bool:
        """Whether what the last frame was to click was there and enabled."""
        return not self.click


@contextmanager
def imgui_screen() -> Iterator[None]:
    """An imgui context to draw in without a screen."""
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(1400, 1800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        yield
    finally:
        imgui.destroy_context(ctx)


@pytest.fixture(name="window")
def gira_window(monkeypatch: pytest.MonkeyPatch) -> Iterator[GiraWindow]:
    with imgui_screen():
        yield GiraWindow(monkeypatch)
