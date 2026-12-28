"""The master reset's dialog belongs to the device it was opened for: it resets that one, and once
another device is shown it closes without resetting anything."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.operation_text import reset_presets

from ._parameter_window import ParameterWindow, application, open_window


class Reset:
    """The Device panel with the first of two devices shown and its reset dialog open."""

    def __init__(self, window: ParameterWindow) -> None:
        self.window = window
        app = application()
        self.first = window.add("Device A", app)
        self.second = window.add("Device B", app)
        self.started: list[tuple[int, int]] = []
        panel: Any = window.panel
        panel._on_master_reset_device = lambda device, code: self.started.append(
            (device.node_id, code)
        )
        window.draw = panel.render_device
        window.select(self.first)
        window.click(S.BTN_RESET_DEVICE)
        window.frames(10)
        assert self.open

    @property
    def open(self) -> bool:
        return bool(imgui.get_current_context().open_popup_stack)

    def confirm(self) -> None:
        self.window.click(S.RESET_CONFIRM)

    def show(self, node_id: int) -> None:
        """Show another device from outside: the dialog takes every click."""
        self.window.project.set_multi_selection(node_id, [node_id])
        self.window.frames(3)


@pytest.fixture
def reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Reset]:
    with open_window(tmp_path, monkeypatch) as window:
        yield Reset(window)


def test_the_reset_needs_the_check_mark_and_resets_the_device_shown(
    reset: Reset,
) -> None:
    reset.window.click(S.RESET_EXECUTE)
    assert reset.started == []
    assert reset.open
    reset.confirm()
    reset.window.click(S.RESET_EXECUTE)
    assert reset.started == [(reset.first, reset_presets()[0][1])]
    assert not reset.open


def test_cancel_resets_nothing_and_the_check_mark_is_asked_for_again(
    reset: Reset,
) -> None:
    reset.confirm()
    reset.window.click(S.BTN_CANCEL)
    assert not reset.open
    reset.window.click(S.BTN_RESET_DEVICE)
    reset.window.frames(10)
    reset.window.click(S.RESET_EXECUTE)
    assert reset.open
    assert reset.started == []


def test_the_dialog_closes_when_another_device_is_shown(reset: Reset) -> None:
    reset.confirm()
    reset.show(reset.second)
    if reset.open:
        reset.window.click(S.RESET_EXECUTE)
    assert reset.started == []
    assert not reset.open


def test_the_dialog_closes_when_its_device_is_deleted(reset: Reset) -> None:
    reset.confirm()
    # As an MCP client does it; the panel then shows the first device left.
    reset.window.project.remove_device(reset.first)
    reset.window.project.set_multi_selection(None, [])
    reset.window.frames(3)
    if reset.open:
        reset.window.click(S.RESET_EXECUTE)
    assert reset.started == []
    assert not reset.open


def test_the_dialog_stays_while_its_device_changes(reset: Reset) -> None:
    reset.confirm()
    # The device is built again.
    reset.window.project.set_device_name(reset.first, "Device A", "Renamed")
    reset.window.frames(3)
    reset.window.click(S.RESET_EXECUTE)
    assert [node_id for node_id, _code in reset.started] == [reset.first]
