"""The setting Read Only: a client can look at everything and preview changes, but change nothing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.settings import McpSettings
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.settings import load_settings, save_settings, settings_file

# Those that only change something when they are not called for a preview.
_PREVIEWS = {"project_batch", "project_compact"}


@pytest.fixture(autouse=True)
def _own_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The settings in a folder of its own: they are kept from one test to the next."""
    for name in ("XDG_DATA_HOME", "WIN_PD_OVERRIDE_LOCAL_APPDATA"):
        monkeypatch.setenv(name, str(tmp_path_factory.mktemp("settings")))


def _server(
    tmp_path: Path, read_only: list[bool], mode: str = "all"
) -> tuple[FastMCP, ProjectService]:
    ctx = _build_ctx(tmp_path)
    ctx.read_only = lambda: read_only[0]
    ctx.tool_discovery = lambda: mode
    return build_server(ctx), ctx.api.project


async def _project(client: Client, tmp_path: Path) -> None:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "project_create_group_address", address="1/1/1", name="Light")


async def test_off_by_default(tmp_path: Path) -> None:
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        assert (await _data(client, "status"))["read_only"] is False
        await _project(client, tmp_path)


async def test_every_tool_that_changes_something_refuses(tmp_path: Path) -> None:
    """Also when the client still knows it from before, without looking at the arguments' sense."""
    read_only = [False]
    mcp, project = _server(tmp_path, read_only)
    async with Client(mcp) as client:
        await _project(client, tmp_path)
        tools = await client.list_tools()
        read_only[0] = True
        revision = project.project_revision
        files = {path: path.stat().st_mtime_ns for path in tmp_path.rglob("*")}
        changing = [t for t in tools if not (t.annotations or _none()).read_only_hint]
        assert len(changing) > 200
        for tool in changing:
            arguments = _arguments(tool.input_schema)
            if tool.name in _PREVIEWS:
                arguments["dry_run"] = False
            with pytest.raises(ToolError, match="read only: the user has set"):
                await client.call_tool(tool.name, arguments)
        assert project.project_revision == revision
        assert {path: path.stat().st_mtime_ns for path in tmp_path.rglob("*")} == files


def _none() -> Any:
    raise AssertionError("a tool without annotations")


def _arguments(schema: dict[str, Any]) -> dict[str, Any]:
    """Arguments of the right types for the ones a tool requires."""
    examples: dict[str, Any] = {
        "string": "x",
        "integer": 1,
        "number": 1,
        "boolean": True,
        "array": [],
        "object": {},
    }

    def example(part: dict[str, Any]) -> Any:
        if "$ref" in part:
            return example(schema["$defs"][part["$ref"].rsplit("/", 1)[-1]])
        if "enum" in part:
            return part["enum"][0]
        if "const" in part:
            return part["const"]
        if "anyOf" in part:
            return example(part["anyOf"][0])
        if part.get("type") == "array" and part.get("minItems"):
            return [example(part.get("items", {}))] * part["minItems"]
        if part.get("type") == "object" and part.get("required"):
            return {key: example(part["properties"][key]) for key in part["required"]}
        if part.get("type") == "integer":
            return part.get("minimum", 1)
        return examples[part.get("type", "string")]

    return {
        key: example(schema["properties"][key]) for key in schema.get("required", [])
    }


async def test_only_what_reads_is_listed(tmp_path: Path) -> None:
    read_only = [True]
    mcp, _project_service = _server(tmp_path, read_only)
    async with Client(mcp) as client:
        listed = {tool.name: tool for tool in await client.list_tools()}
        changing = {
            name
            for name, tool in listed.items()
            if not (tool.annotations or _none()).read_only_hint
        }
        assert changing == _PREVIEWS
        assert {"status", "project_list_devices", "monitor_read_value"} <= set(listed)
        assert (await _data(client, "status"))["read_only"] is True
        # Off again: all of them are back, without a restart.
        read_only[0] = False
        assert "project_add_device" in {t.name for t in await client.list_tools()}


@pytest.mark.parametrize("mode", ["search", "catalog"])
async def test_a_search_finds_only_what_reads(tmp_path: Path, mode: str) -> None:
    mcp, _project_service = _server(tmp_path, [True], mode)
    async with Client(mcp) as client:
        for query in ("project_rename_device", "rename device", "program device"):
            result = await client.call_tool("search_tools", {"query": query})
            found = json.dumps(result.structured_content)
            assert "project_rename_device" not in found
            assert "connection_program_device" not in found
        # Called all the same, it says why it does nothing.
        with pytest.raises(ToolError, match="Only they can allow it"):
            await client.call_tool(
                "call_tool",
                {
                    "name": "project_rename_device",
                    "arguments": {"node_id": 1, "name": "Hall"},
                },
            )
        if mode == "catalog":
            inventory = (await client.call_tool("tools_catalog")).data
            listed = next(
                t for t in await client.list_tools() if t.name == "tools_catalog"
            )
            for text in (inventory, listed.description or ""):
                assert "project_list_devices [R]" in text
                assert "project_batch [D]" in text
                assert "project_rename_device" not in text


async def test_a_preview_is_possible(tmp_path: Path) -> None:
    read_only = [False]
    mcp, project = _server(tmp_path, read_only)
    async with Client(mcp) as client:
        await _project(client, tmp_path)
        read_only[0] = True
        revision = project.project_revision
        operations = [
            {
                "op": "create_group_address",
                "params": {"address": "1/1/2", "name": "Blind"},
            }
        ]
        preview = await _data(
            client, "project_batch", operations=operations, dry_run=True
        )
        assert preview["valid"] is True
        assert [e["key"] for e in preview["changes"]["group_addresses"]] == ["1/1/2"]
        # A preview by default.
        assert (await _data(client, "project_compact"))["status"] == "analysed"
        # Applying is what the default of project_batch does.
        for arguments in ({}, {"dry_run": False}):
            with pytest.raises(ToolError, match="A preview is possible, with dry_run"):
                await client.call_tool(
                    "project_batch", {"operations": operations, **arguments}
                )
        assert project.project_revision == revision


async def test_a_client_can_restrict_itself_but_not_lift_it(tmp_path: Path) -> None:
    from xknxeditor.app.settings_model import Setting, SettingsModel, SettingsPage

    config = McpSettings()
    ctx = _build_ctx(tmp_path)
    ctx.read_only = lambda: config.read_only
    setting = Setting(
        "mcp_read_only",
        lambda: "Read Only",
        "bool",
        get=lambda: config.read_only,
        set=config.set_read_only,
        mcp_may_set=bool,
    )
    ctx.settings = SettingsModel(
        lambda: [SettingsPage("mcp", lambda: "MCP", [setting])]
    )
    async with Client(build_server(ctx)) as client:
        await _data(client, "settings_set", key="mcp_read_only", value=True)
        assert config.read_only is True
        with pytest.raises(ToolError, match="read only"):
            await client.call_tool(
                "settings_set", {"key": "mcp_read_only", "value": False}
            )
        assert config.read_only is True


def test_it_is_stored_beside_the_tool_discovery() -> None:
    assert McpSettings().read_only is False
    first, second = McpSettings(), McpSettings(managed_endpoint=("127.0.0.1", 41000))
    first.set_read_only(True)
    # Another editor, or window, that still has the old value of the first one.
    second.set_discovery("search")
    assert load_settings("mcp_tools") == {"read_only": True, "discovery": "search"}
    # Also where the program that started the editor sets up the server.
    again = McpSettings(managed_endpoint=("127.0.0.1", 41000))
    assert (again.read_only, again.discovery) == (True, "search")
    again.set_read_only(False)
    assert McpSettings().read_only is False


def test_a_damaged_value_allows_nothing() -> None:
    save_settings("mcp_tools", {"read_only": "ture"})
    assert McpSettings().read_only is True


def test_a_damaged_file_allows_nothing() -> None:
    save_settings("mcp_tools", {"read_only": True})
    settings_file("mcp_tools").write_text('{"read_only": tr', encoding="utf-8")
    config = McpSettings()
    assert config.read_only is True
    # Changing the other setting writes the file anew, with this one in it.
    config.set_discovery("search")
    assert McpSettings().read_only is True
    config.set_read_only(False)
    assert McpSettings().read_only is False


async def test_the_search_for_devices_to_recover_refuses(tmp_path: Path) -> None:
    """It replaces the last scan and adds missing products to the catalog, and the read-back can
    add devices to the project."""
    mcp, _project_service = _server(tmp_path, [True])
    async with Client(mcp) as client:
        for name, arguments in (
            ("recover_scan", {"start": "1.1.1", "end": "1.1.9"}),
            ("recover_read_back", {}),
        ):
            with pytest.raises(ToolError, match="read only"):
                await client.call_tool(name, arguments)
