"""The window for the Gira gateways with their own configuration and the MCP tools on the same
gateway: after a search over MCP the window uses its old scan no more."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from editor_mcp.tools import gira_dali as tools
from fastmcp import Client

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import render
from editor_gui.plugins.project.tests.gira_gateway_ui_helpers import window as window
from editor_gui.plugins.project.tests.gira_gateway_ui_support import open_section
from editor_gui.plugins.project.ui import gira_gateway as gateway_ui
from xknxeditor.app.device import Device
from xknxeditor.app.gira_gateway import configuration, edit_configuration
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_gateway_support import add_device
from xknxeditor.dali.gira_gateway_model import GiraGatewayEcg


async def _call(ctx: McpContext, tool: str, **options: Any) -> None:
    async with Client(build_server(ctx)) as client:
        await client.call_tool(tool, options)


def _configure_lamp(project: ProjectService, device: Device) -> None:
    edit_configuration(
        project,
        device,
        action="ecg",
        number=1,
        name="",
        groups=(1,),
        device_type=8,
        long_address=123,
    )


async def test_the_window_waits_for_a_scan_after_a_search_over_mcp(
    window: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    device = add_device(project)
    _configure_lamp(project, device)
    run = Mock()
    panel = gateway_ui.GiraGatewayPanel(run, project)
    open_section(monkeypatch, "bus")
    scan = gateway_ui.GiraGatewayBusState(
        7, b"123456", (GiraGatewayEcg(1, long_address=123, found_type=8),)
    )
    for name in ("scan", "search"):
        monkeypatch.setattr(gateway_ui.GiraGateway, name, AsyncMock(return_value=scan))

    async def scan_bus() -> None:
        button = M.SIEMENS_DALI_SCAN_BUS.removesuffix("…")
        render(panel, device, monkeypatch, button)
        _, execute, _, ended, _ = run.call_args.args
        await execute(Mock())
        ended()
        window.clear()
        render(panel, device, monkeypatch)

    found = f"{S.GIRA_DALI_BUS_PROJECT_ID}: {scan.project_id.hex()}"
    await scan_bus()
    assert found in window and M.DALI_SCAN_OUTDATED not in window

    operations: list[Any] = []

    def queued(*_: Any, execute: Any, **__: Any) -> Any:
        operations.append(execute)
        return scan

    monkeypatch.setattr(tools, "_run_bus_op", queued)
    await _call(
        ctx, "connection_gira_gateway_control", node_id=device.node_id, action="search"
    )
    await operations.pop()(Mock())
    before = configuration(device)
    window.clear()
    render(panel, device, monkeypatch, S.GIRA_DALI_SYNC_TO_PROJECT)
    assert M.DALI_SCAN_OUTDATED in window and found not in window
    assert configuration(device) == before
    # A question that was open programs nothing by the old numbers either.
    panel._state(device).pending = "program_groups"
    run.reset_mock()
    render(panel, device, monkeypatch, S.DALI_CONTINUE)
    run.assert_not_called()
    assert not panel._state(device).pending
    await scan_bus()
    assert found in window and M.DALI_SCAN_OUTDATED not in window
    # The same after a search in the window that did not finish.
    monkeypatch.setattr(
        gateway_ui.GiraGateway, "search", AsyncMock(side_effect=OSError("no answer"))
    )
    panel._bus(device, panel._state(device), "search")
    _, execute, _, ended, _ = run.call_args.args
    with pytest.raises(OSError, match="no answer"):
        await execute(Mock())
    ended()
    window.clear()
    render(panel, device, monkeypatch)
    assert M.DALI_SCAN_OUTDATED in window and found not in window


async def test_groups_queued_behind_a_search_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, window: list[str]
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    device = add_device(project)
    _configure_lamp(project, device)
    program = AsyncMock()
    monkeypatch.setattr(gateway_ui.GiraGateway, "program", program)
    run = Mock()
    panel = gateway_ui.GiraGatewayPanel(run, project)
    panel._bus(device, panel._state(device), "program_groups")
    operations = [run.call_args.args[1]]
    monkeypatch.setattr(
        tools, "_run_bus_op", lambda *_, execute, **__: operations.append(execute)
    )
    await _call(
        ctx,
        "connection_gira_gateway_control",
        node_id=device.node_id,
        action="program_groups",
    )
    project.dali_lamps.changed(device.node_id, 0)
    for operation in operations:
        with pytest.raises(ValueError, match="new addresses"):
            await operation(Mock())
    assert len(operations) == 2
    program.assert_not_awaited()
