"""Integration discovery and the classic interface's optional windows."""

from importlib.metadata import EntryPoint
from pathlib import Path
from typing import Never
from unittest.mock import patch

import pytest
from editor_mcp import McpServerPlugin
from editor_mcp.context import McpContext, make_tool
from editor_mcp.server import build_server
from editor_mcp.settings import McpSettings
from fastmcp import Client, FastMCP

from editor_gui.app.integrations import WINDOWS
from editor_gui.classic import KnxGuiApp
from xknxeditor.app import settings
from xknxeditor.app.integrations import Integration, discovery
from xknxeditor.app.integrations.discovery import Registration, installed
from xknxeditor.app.messages import S
from xknxeditor.app.plugins.base import PluginAPI
from xknxeditor.app.plugins.monitor.service import MonitorService
from xknxeditor.app.runtime import RuntimeHooks, RuntimeOptions, build_runtime
from xknxeditor.config_app_host import wiring
from xknxeditor.home_assistant.wiring import HomeAssistantHost
from xknxeditor.prod import MasterData


def test_installed_integrations() -> None:
    with patch.object(wiring, "binary", return_value=None):
        assert [i.name for i in installed()] == ["gira_x1"]
    with patch.object(wiring, "binary", return_value=Path("host")):
        assert [i.name for i in installed()] == ["gira_x1", "config_app_host"]
        assert [i.name for i in installed(HomeAssistantHost(lambda: None))] == [
            "home_assistant",
            "gira_x1",
        ]


def _entry(name: str, attr: str) -> EntryPoint:
    return EntryPoint(name, f"{__name__}:{attr}", "xknx_editor.integrations")


def test_stale_metadata(caplog: pytest.LogCaptureFixture) -> None:
    with patch.object(
        discovery, "entry_points", return_value=[_entry("home_assistant", "missing")]
    ):
        chosen = installed(HomeAssistantHost(lambda: None), bundled=WINDOWS)
    assert [i.name for i in chosen] == ["home_assistant", "gira_x1"]
    assert "Ignoring integration home_assistant" in caplog.text
    with (
        patch.object(discovery, "entry_points", side_effect=ValueError),
        patch.object(wiring, "binary", return_value=Path("host")),
    ):
        assert [i.name for i in installed(bundled=WINDOWS)] == [
            "gira_x1",
            "config_app_host",
        ]


class Example(Integration):
    name = "example"
    label = "Example"


def example(_host: object) -> Registration:
    def register(mcp: FastMCP, ctx: McpContext) -> None:
        tool = make_tool(mcp, ctx)

        @tool("read")
        def example_name() -> str:
            """Return the example service's name."""
            return next(i.name for i in ctx.integrations if isinstance(i, Example))

    return Registration(Example.name, lambda *_: Example(), register)


async def test_windowless_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    entries = [
        *discovery.entry_points(group="xknx_editor.integrations"),
        _entry("wrong", "example"),
        _entry("example", "example"),
        _entry("example", "example"),
    ]
    with (
        patch.object(discovery, "entry_points", return_value=entries),
        patch.object(wiring, "binary", return_value=Path("host")),
        patch.object(wiring, "register_tools", wraps=wiring.register_tools) as register,
        patch("xknxeditor.app.runtime.load_master", side_effect=OSError),
    ):
        app = KnxGuiApp(tmp_path / "c.xknxcatalog")
    try:
        assert "Ignoring integration wrong" in caplog.text
        assert "Ignoring integration example" in caplog.text
        assert [i.name for i in app._integrations] == ["gira_x1", "config_app_host"]
        assert [i.name for i in app._runtime.integrations] == [
            "example",
            "gira_x1",
            "config_app_host",
        ]
        ctx = app._mcp._context()
        assert len(ctx.integration_tools) == 3
        async with Client(build_server(ctx)) as client:
            result = await client.call_tool("example_name")
            assert result.data == "example"
            register.assert_called_once()
    finally:
        app._runtime.close()


def test_failed_build_leaves_no_project_listener(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_args: object) -> Never:
        raise RuntimeError("unavailable")

    def build(api: PluginAPI, monitor: MonitorService) -> Never:
        api.project.subscribe("closing", fail)
        monitor.elsewhere_available = fail
        fail()

    warnings: list[str] = []
    broken = Registration("broken", build, fail)
    rt = build_runtime(
        tmp_path / "c.xknxcatalog",
        RuntimeHooks(warn=warnings.append),
        options=RuntimeOptions(integrations=(broken,)),
        master=MasterData(None),
    )
    try:
        rt.project.new(tmp_path / "test.xknx")
        rt.project.close()
        assert not rt.monitor.can_send()
        assert not rt.registrations
        assert warnings == [S.INTEGRATION_UNAVAILABLE.format(name="broken")]
        assert "Traceback" in caplog.text and "RuntimeError: unavailable" in caplog.text
    finally:
        rt.close()


async def test_interface_tools_follow_discovered_tools(tmp_path: Path) -> None:
    def interface_tools(mcp: FastMCP, ctx: McpContext) -> None:
        tool = make_tool(mcp, ctx)

        @tool("read")
        def interface_name() -> str:
            """Return the running interface's name."""
            return "Test"

    with patch.object(
        discovery, "entry_points", return_value=[_entry("example", "example")]
    ):
        chosen = installed()
    rt = build_runtime(
        tmp_path / "c.xknxcatalog",
        RuntimeHooks(),
        options=RuntimeOptions(integrations=chosen),
        master=MasterData(None),
    )
    try:
        server = McpServerPlugin.attach(
            rt, McpSettings(), integration_tools=(interface_tools,)
        )
        ctx = server._context()
        assert ctx.integration_tools == (chosen[0].register_tools, interface_tools)
        async with Client(build_server(ctx)) as client:
            assert (await client.call_tool("example_name")).data == "example"
            assert (await client.call_tool("interface_name")).data == "Test"
    finally:
        rt.close()
