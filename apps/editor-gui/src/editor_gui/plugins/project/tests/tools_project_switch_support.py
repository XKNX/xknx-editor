from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import tools
from editor_gui.plugins.project.ui.device_compare import DeviceComparePanel
from editor_gui.plugins.project.ui.tools import ToolsPanel
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.project_diff import DiffJob
from xknxeditor.proj.core.addressing import GroupAddressStyle


class _Project:
    """The open project as the panel sees it: its generation, devices and their products."""

    def __init__(self) -> None:
        self.generation = 0
        self.open = True
        self.devices = [Device(1, "", None, "1.1.1"), Device(2, "", None, "1.1.2")]
        self.products = {1: "Binary Input", 2: "Glass Push Button"}
        self.shifted: list[tuple[list[int], int]] = []
        self.shift_result: tuple[int, list[str]] = (1, [])
        self.diffs: list[DiffJob] = []

    def switch(self, products: dict[int, str]) -> None:
        """Open another project whose devices have the same node ids."""
        self.generation += 1
        self.products = products

    def info(self, node_id: int) -> Any:
        return SimpleNamespace(
            product_name=self.products[node_id], order_number="", manufacturer_name=""
        )

    def shift(self, node_ids: list[int], offset: int) -> tuple[int, list[str]]:
        self.shifted.append((node_ids, offset))
        return self.shift_result

    def diff(self, _path: str, _password: str | None) -> DiffJob:
        self.diffs.append(DiffJob())
        return self.diffs[-1]


def _panel(project: _Project, compare: DeviceComparePanel | None = None) -> ToolsPanel:
    def unused(*_args: Any) -> Any:
        raise AssertionError("not called")

    return ToolsPanel(
        get_devices=lambda: project.devices,
        get_device_info=project.info,
        is_open=lambda: project.open,
        on_extended_copy=unused,
        on_shift_addresses=project.shift,
        on_navigate=unused,
        on_replace_device=unused,
        get_space_path=lambda _n: "",
        get_device_gas=lambda _d: [],
        get_group_addresses=list,
        get_group_address_style=lambda: GroupAddressStyle.THREE_LEVEL,
        on_shift_group_addresses=project.shift,
        on_diff_projects=project.diff,
        compare=compare,
        get_project_generation=lambda: project.generation,
    )


def _frame(panel: ToolsPanel, draw: Any = None) -> None:
    imgui.new_frame()
    imgui.begin("Tools")
    if draw is None:
        panel.render()
    else:
        draw()
    imgui.end()
    imgui.end_frame()


def _press(monkeypatch: pytest.MonkeyPatch, label: str) -> None:
    real = tools.imgui.button
    monkeypatch.setattr(
        tools.imgui,
        "button",
        lambda text, *args: text == label or real(text, *args),
    )
