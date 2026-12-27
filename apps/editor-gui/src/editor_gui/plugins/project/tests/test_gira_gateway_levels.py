"""Drive the Gira gateway panel with a real project and headless ImGui."""

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.gira_gateway_support import project as project
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import render
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import window as window
from editor_gui.plugins.project.ui import gira_gateway as ui
from xknxeditor.app.gira_gateway import configuration
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_gateway_support import (
    synthetic_application,
)
from xknxeditor.dali.gira_gateway_model import (
    GiraGatewayEffectStep,
    GiraGatewayEffectValue,
    set_effects,
)


@pytest.mark.parametrize("editor", ["scenes", "effects"])
def test_live_levels_do_not_overwrite_scene_inputs(
    project: ProjectService,
    window: list[str],
    monkeypatch: pytest.MonkeyPatch,
    editor: str,
) -> None:
    step = GiraGatewayEffectStep((GiraGatewayEffectValue(1, 100, 3000),))
    app = synthetic_application(set_effects({}, {1: (step,)}))
    node_id = project.add_device("P-1", "HP-1", "TW", app)
    assert node_id is not None
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    if editor == "scenes":
        ui.edit_configuration(project, device, action="scene", number=1)
        device = project.find_device_by_node_id(node_id)
    assert device is not None
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    section = editor
    monkeypatch.setattr(
        ui,
        "collapsing_header",
        lambda label, **kw: label.endswith("###gira-gateway-" + section),
    )

    def slider(label: str, value: int, *_: object) -> tuple[bool, int]:
        if label == M.E64_BRIGHTNESS:
            return True, 78 if section == editor else 140
        if label == M.E64_COLOR_TEMPERATURE:
            return True, 3100 if section == editor else 4200
        return False, value

    with monkeypatch.context() as controls:
        controls.setattr(imgui, "slider_int", slider)
        render(panel, device, controls)
        section = "bus"
        render(panel, device, controls)
    section = editor
    render(panel, device, monkeypatch, S.GIRA_DALI_ASSIGN)
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    values = configuration(device)
    if editor == "scenes":
        (entry,) = ui.read_scene(values, 1)
    else:
        (entry,) = ui.read_effect(values, 1)[0].values
    assert (entry.brightness, entry.kelvin) == (78, 3100)
