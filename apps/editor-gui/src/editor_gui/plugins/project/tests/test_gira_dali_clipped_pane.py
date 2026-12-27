"""Gira DALI clipped pane tests."""

from __future__ import annotations

import pytest
from imgui_bundle import imgui

from xknxeditor.app.plugins.project.messages import S

from .gira_dali_window import GiraWindow
from .gira_dali_window import gira_window as gira_window


def test_clipped_assignments_still_render_ecg_controls(
    window: GiraWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    begin_child = imgui.begin_child

    def clipped(label: str, size: imgui.ImVec2) -> bool:
        # Even a child outside the viewport opens a window that needs closing.
        begin_child(label, size)
        return False

    monkeypatch.setattr(imgui, "begin_child", clipped)
    window.frame(S.DALI_SWITCH_ON)
    assert len(window.pending) == 1
