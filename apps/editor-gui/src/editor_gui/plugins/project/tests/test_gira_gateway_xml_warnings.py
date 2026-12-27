"""Drive the Gira gateway panel with a real project and headless ImGui."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from editor_gui.plugins.project.tests.gira_gateway_support import project as project
from editor_gui.plugins.project.tests.gira_gateway_support import ref
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import render
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import window as window
from editor_gui.plugins.project.ui import gira_gateway as ui
from editor_gui.plugins.project.ui.gira_gateway import S
from xknxeditor.app.gira_gateway import configuration, export_xml
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_gateway_support import add_device


def test_import_warns_without_manufacturer_messages(
    project: ProjectService,
    window: list[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    device = add_device(project)
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    path = tmp_path / "gateway.xml"
    project.edit_params(device, [(ref(65026), "1")])
    path.write_bytes(export_xml(project, device))
    project.edit_params(device, [(ref(65026), "0")])
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: [str(path)])
    monkeypatch.setattr(ui.file_dialogs, "open_file", lambda *_a, **_kw: dialog)
    render(panel, device, monkeypatch, S.GIRA_GATEWAY_IMPORT_XML)
    render(panel, device, monkeypatch, S.BTN_CANCEL + "###gira-gateway-import-cancel")
    assert S.GIRA_GATEWAY_IMPORT_CONFIRM in window
    assert S.GIRA_GATEWAY_IMPORT_EMERGENCY in window
    assert configuration(device)[65026] == "0"
