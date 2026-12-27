"""Drive the Gira gateway panel with a real project and headless ImGui."""

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.gira_gateway_support import project as project
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import render
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import window as window
from editor_gui.plugins.project.ui import gira_gateway as ui
from editor_gui.plugins.project.ui.gira_gateway import S
from xknxeditor.app.gira_gateway import configuration
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_gateway_support import add_device


def test_selecting_another_group_cancels_pending_delete(
    project: ProjectService, window: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    device = add_device(project)
    ui.edit_configuration(project, device, action="channel", number=2)
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    before = configuration(device)

    def groups(label: str) -> bool:
        if label.endswith("###tree-groups"):
            imgui.tree_push(label)
            return True
        return False

    monkeypatch.setattr(ui, "tree_node", groups)
    monkeypatch.setattr(imgui, "is_window_focused", lambda: True)
    monkeypatch.setattr(imgui, "is_key_pressed", lambda key: key == imgui.Key.delete)
    render(panel, device, monkeypatch)
    assert S.GIRA_GATEWAY_DELETE_CONFIRM in window
    monkeypatch.setattr(imgui, "is_key_pressed", lambda key: False)
    monkeypatch.setattr(
        imgui,
        "selectable",
        lambda label, selected: (label.endswith("###channel-2-1-None"), selected),
    )
    window.clear()
    render(panel, device, monkeypatch, S.E64_APPLY + "###tree-apply")
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    assert configuration(device) == before
    assert S.GIRA_GATEWAY_DELETE_CONFIRM not in window
