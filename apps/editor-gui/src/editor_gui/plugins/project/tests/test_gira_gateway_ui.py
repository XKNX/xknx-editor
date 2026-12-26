"""Drive the Gira gateway panel with a real project and headless ImGui."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, Mock

import pytest
from imgui_bundle import imgui

from editor_gui.gira_gateway import configuration, export_xml
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import render
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import window as window
from editor_gui.plugins.project.tests.test_gira_gateway import add_device, ref
from editor_gui.plugins.project.tests.test_gira_gateway import project as project
from editor_gui.plugins.project.ui import gira_gateway as ui
from xknxeditor.dali.gira_gateway_model import GiraGatewayEcg, GiraGatewaySceneValue


def open_section(monkeypatch: pytest.MonkeyPatch, section: str) -> None:
    monkeypatch.setattr(
        ui,
        "collapsing_header",
        lambda label, **kw: label.endswith("###gira-gateway-" + section),
    )


def test_edit_and_unassign_ecg_with_undo(
    project: ProjectService, window: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    device = add_device(project)
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    open_section(monkeypatch, "offline")
    with monkeypatch.context() as controls:
        fields = {S.E64_DESCRIPTION: "Desk lamp", M.DALI_COL_GROUP: "1"}
        controls.setattr(
            imgui, "input_text", lambda label, value: (True, fields[label])
        )
        render(panel, device, controls, S.E64_APPLY)

    def lamp() -> GiraGatewayEcg:
        live = project.find_device_by_node_id(device.node_id)
        assert live is not None
        return ui.read_ecgs(configuration(live))[0]

    assert (lamp().name, lamp().groups) == ("Desk lamp", (1,))
    render(panel, device, monkeypatch, S.GIRA_DALI_UNASSIGN)
    assert S.GIRA_GATEWAY_DELETE_NAMES_CONFIRM in window
    render(panel, device, monkeypatch, S.BTN_NO)
    assert (lamp().name, lamp().groups) == ("Desk lamp", ())
    assert project.undo()
    assert (lamp().name, lamp().groups) == ("Desk lamp", (1,))


async def test_scan_requires_explicit_sync_and_can_be_undone(
    project: ProjectService, window: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    device = add_device(project)
    run = Mock()
    panel = ui.GiraGatewayPanel(run, project)
    open_section(monkeypatch, "bus")
    scan = ui.GiraGatewayBusState(
        7, b"123456", (GiraGatewayEcg(1, long_address=123, found_type=8),)
    )
    monkeypatch.setattr(ui.GiraGateway, "scan", AsyncMock(return_value=scan))
    before = configuration(device)
    render(panel, device, monkeypatch, M.SIEMENS_DALI_SCAN_BUS.removesuffix("…"))
    run.assert_called_once()
    target, execute, title, ended, write = run.call_args.args
    assert (target, title, write) == (device, M.GIRA_DALI_COMMISSIONING, False)
    await execute(Mock())
    ended()
    render(panel, device, monkeypatch)
    assert f"{S.GIRA_DALI_BUS_PROJECT_ID}: {scan.project_id.hex()}" in window
    assert configuration(device) == before
    render(panel, device, monkeypatch, S.GIRA_DALI_SYNC_TO_PROJECT)
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None
    assert ui.read_ecgs(configuration(live))[0].long_address == 123
    assert project.undo()
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None
    assert configuration(live) == before


async def test_search_requires_confirmation_and_reports_failure(
    project: ProjectService, window: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    device = add_device(project)
    run = Mock()
    panel = ui.GiraGatewayPanel(run, project)
    open_section(monkeypatch, "bus")
    search = AsyncMock(side_effect=OSError("Gateway offline"))
    monkeypatch.setattr(ui.GiraGateway, "search", search)
    button = M.GIRA_DALI_SEARCH_FULL.removesuffix("…")
    render(panel, device, monkeypatch, button)
    assert S.GIRA_DALI_CONFIRM_SEARCH_FULL in window
    render(panel, device, monkeypatch, S.DALI_CANCEL)
    render(panel, device, monkeypatch, S.DALI_CONTINUE)
    run.assert_not_called()
    render(panel, device, monkeypatch, button)
    render(panel, device, monkeypatch, S.DALI_CONTINUE)
    run.assert_called_once()
    _, execute, _, ended, write = run.call_args.args
    assert write
    with pytest.raises(OSError, match="Gateway offline"):
        await execute(Mock())
    ended()
    render(panel, device, monkeypatch)
    assert "Gateway offline" in window
    search.assert_awaited_once_with(compatibility=False, partial=False, progress=ANY)


@pytest.mark.parametrize(
    ("button", "method", "args"),
    [
        (M.DALI_SWITCH_OFF + "###test-switch0", "switch", (2, False)),
        (M.E64_BRIGHTNESS + "###test-brightness87", "brightness", (2, 87)),
        (M.E64_COLOR_TEMPERATURE + "###test-colour0", "colour_temperature", (2, 3900)),
        (M.DALI_SWITCH_ON + "###group_switch1", "switch_group", (4, True)),
        (M.E64_BRIGHTNESS + "###group_brightness87", "group_brightness", (4, 87)),
        (
            M.E64_COLOR_TEMPERATURE + "###group_colour0",
            "group_colour_temperature",
            (4, 3900),
        ),
    ],
)
async def test_live_command_uses_selected_address_and_level(
    project: ProjectService,
    window: list[str],
    monkeypatch: pytest.MonkeyPatch,
    button: str,
    method: str,
    args: tuple[int, int],
) -> None:
    device = add_device(project)
    run = Mock()
    panel = ui.GiraGatewayPanel(run, project)
    open_section(monkeypatch, "bus")
    settings = {
        M.E64_ECG: 2,
        M.DALI_CHANNEL: 4,
        M.E64_BRIGHTNESS: 87,
        M.E64_COLOR_TEMPERATURE: 3900,
    }
    monkeypatch.setattr(
        imgui,
        "slider_int",
        lambda label, value, low, high: (label in settings, settings.get(label, value)),
    )
    command = AsyncMock(return_value=None)
    monkeypatch.setattr(ui.GiraGateway, method, command)
    monkeypatch.setattr(ui.GiraGateway, "check_project", AsyncMock())
    render(panel, device, monkeypatch, button)
    run.assert_called_once()
    _, execute, _, ended, write = run.call_args.args
    assert write
    await execute(Mock())
    ended()
    command.assert_awaited_once_with(*args)


def test_xml_export_and_apply_restore_the_saved_name(
    project: ProjectService,
    window: list[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    device = add_device(project)
    panel = ui.GiraGatewayPanel(lambda *_: None, project)
    path = tmp_path / "saved.xml"
    save = SimpleNamespace(ready=lambda: True, result=lambda: str(path))
    load = SimpleNamespace(ready=lambda: True, result=lambda: [str(path)])
    monkeypatch.setattr(ui.file_dialogs, "save_file", lambda *_a, **_kw: save)
    monkeypatch.setattr(ui.file_dialogs, "open_file", lambda *_a, **_kw: load)
    render(panel, device, monkeypatch, M.GIRA_GATEWAY_EXPORT_XML)
    render(panel, device, monkeypatch)
    assert path.read_bytes() == export_xml(project, device)
    project.edit_params(device, [(ref(1101), "Kitchen")])
    render(panel, device, monkeypatch, S.GIRA_GATEWAY_IMPORT_XML)
    render(panel, device, monkeypatch)
    assert configuration(device)[1101] == "Kitchen"
    render(panel, device, monkeypatch, S.E64_APPLY + "###gira-gateway-import-apply")
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None
    assert configuration(live)[1101] == "Desk"
    assert project.undo()
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None
    assert configuration(live)[1101] == "Kitchen"


async def test_learned_scene_is_previewed_before_sync(
    project: ProjectService, window: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    device = add_device(project)
    ui.edit_configuration(project, device, action="scene", number=1)
    ui.edit_configuration(
        project,
        device,
        action="scene_member",
        number=1,
        target=1,
        brightness=80,
        kelvin=2700,
    )
    device = project.find_device_by_node_id(device.node_id)
    assert device is not None
    run = Mock()
    panel = ui.GiraGatewayPanel(run, project)
    open_section(monkeypatch, "bus")
    learned = GiraGatewaySceneValue(1, 100, 3500, False, False)
    read = AsyncMock(return_value=(learned,))
    monkeypatch.setattr(ui.GiraGateway, "read_scene", read)
    monkeypatch.setattr(ui.GiraGateway, "check_project", AsyncMock())
    render(panel, device, monkeypatch, M.GIRA_DALI_LEARN_SCENE)
    run.assert_called_once()
    _, execute, _, ended, _ = run.call_args.args
    await execute(Mock())
    ended()
    render(panel, device, monkeypatch)
    assert "1: 100, 3500 K" in window
    assert ui.read_scene(configuration(device), 1)[0].brightness == 80
    render(panel, device, monkeypatch, S.GIRA_DALI_SYNC_TO_PROJECT + "###sync-scene")
    live = project.find_device_by_node_id(device.node_id)
    assert live is not None
    assert ui.read_scene(configuration(live), 1)[0] == learned
