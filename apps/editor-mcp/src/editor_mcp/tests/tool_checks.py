"""Checks for the MCP server with and without integration tools."""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.tools import function_tool
from fastmcp.tools.function_parsing import ParsedFunction

from editor_mcp.context import McpContext, RegisterTools
from editor_mcp.plugin import DISCOVERY_TOKENS
from editor_mcp.server import INSTRUCTIONS, PINNED_TOOLS, build_server
from editor_mcp.tests.server_support import _build_ctx, _data, _hold_project_lock


async def _tools(server: FastMCP) -> dict[str, Any]:
    return {
        tool.name: tool.model_dump(mode="json", exclude={"fn"})
        for tool in await server.list_tools(run_middleware=False)
    }


# The id argument and the address argument that may replace it.
_ALTERNATIVES = (
    ("node_ids", "device_addresses"),
    ("node_id", "device_address"),
    ("group_address_ids", "group_addresses"),
    ("group_address_id", "group_address"),
)


async def _found(client: Client, query: str) -> list[str]:
    result = await client.call_tool("search_tools", {"query": query})
    payload = result.structured_content or json.loads(result.content[0].text)  # type: ignore[union-attr]
    tools = payload.get("result", payload) if isinstance(payload, dict) else payload
    return [tool["name"] for tool in tools]


def _inventory_names(text: str) -> set[str]:
    return set(re.findall(r"^(\w+) \[[RWD](?:,O)?\] - ", text, re.MULTILINE))


async def registered_tools(register: RegisterTools, path: Path) -> list[Any]:
    path.mkdir(parents=True, exist_ok=True)
    mcp: FastMCP[Any] = FastMCP("tools")
    register(mcp, _build_ctx(path))
    async with Client(mcp) as client:
        return await client.list_tools()


def _arguments(schema: dict[str, Any]) -> dict[str, Any]:
    """Arguments of the right types for what a tool requires."""
    values = {"integer": 1, "string": "1", "boolean": True, "array": []}
    properties = schema.get("properties", {})
    return {
        name: properties[name]["enum"][0]
        if "enum" in properties[name]
        else values[properties[name]["type"]]
        for name in schema.get("required", ())
    }


async def check_busy_project(
    ctx: McpContext,
    tmp_path: Path,
    register: RegisterTools,
    arguments: dict[str, Callable[[], dict[str, Any]]],
    without_project: frozenset[str] = frozenset(),
) -> None:
    async with Client(build_server(ctx)) as client:
        tools = await registered_tools(register, tmp_path / "tools")
        assert tools
        calls = {
            t.name: arguments.get(t.name, lambda t=t: _arguments(t.input_schema))()
            for t in tools
        }
        for name, args in calls.items():
            if name not in without_project:
                with pytest.raises(Exception, match="no project is open"):
                    await client.call_tool(name, args)
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        before = ctx.api.project.history()
        with _hold_project_lock(ctx):
            for name, args in calls.items():
                with pytest.raises(Exception, match="project busy"):
                    await client.call_tool(name, args)
        assert ctx.api.project.history() == before
    ctx.api.project.close()


class ToolChecks:
    previous_tool = "recover_import_snapshot"

    def context(self, tmp_path: Path) -> McpContext:
        return _build_ctx(tmp_path)

    def discovery(self, tmp_path: Path, mode: str) -> FastMCP:
        ctx = self.context(tmp_path)
        ctx.tool_discovery = lambda: mode
        return build_server(ctx)

    @pytest.mark.parametrize("mode", list(DISCOVERY_TOKENS))
    async def test_the_settings_name_the_size_of_each_mode(
        self, tmp_path: Path, mode: str
    ) -> None:
        """The number shown beside the choice."""
        async with Client(self.discovery(tmp_path, mode)) as client:
            size = len(INSTRUCTIONS) + sum(
                len(tool.name)
                + len(tool.description or "")
                + len(json.dumps(tool.input_schema))
                for tool in await client.list_tools()
            )
        assert size / 4000 == pytest.approx(
            DISCOVERY_TOKENS[mode], rel=0.15, abs=0.7
        ), "correct DISCOVERY_TOKENS in editor_mcp/plugin.py"

    async def test_a_server_has_the_schemas_fastmcp_derives(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        build_server(self.context(tmp_path))
        server = build_server(self.context(tmp_path))
        with monkeypatch.context() as patch:
            patch.setattr(function_tool, "ParsedFunction", ParsedFunction)
            real = build_server(self.context(tmp_path))
        assert await _tools(server) == await _tools(real)

    async def test_every_server_has_schemas_of_its_own(self, tmp_path: Path) -> None:
        first = build_server(self.context(tmp_path))
        for tool in await first.list_tools(run_middleware=False):
            tool.parameters.clear()
        second = build_server(self.context(tmp_path))
        assert all(
            tool.parameters for tool in await second.list_tools(run_middleware=False)
        )

    async def test_every_id_argument_has_its_address_form(self, tmp_path: Path) -> None:
        async with Client(build_server(self.context(tmp_path))) as client:
            tools = await client.list_tools()
        missing: list[str] = []
        for t in tools:
            properties = set(t.input_schema.get("properties", {}))
            for name in properties:
                for id_suffix, address_suffix in _ALTERNATIVES:
                    if name.endswith(id_suffix):
                        wanted = name.removesuffix(id_suffix) + address_suffix
                        if wanted not in properties:
                            missing.append(f"{t.name}: {name} without {wanted}")
                        break
        assert missing == []

    async def test_every_tool_states_what_it_does(self, tmp_path: Path) -> None:
        async with Client(build_server(self.context(tmp_path))) as client:
            tools = {t.name: t for t in await client.list_tools()}
        assert len(tools) > 100
        for name, tool in tools.items():
            hints = tool.annotations
            assert hints is not None, name
            # All three hints are given; the protocol's defaults (destructive, open world) never
            # apply by omission.
            assert isinstance(hints.read_only_hint, bool), name
            assert isinstance(hints.destructive_hint, bool), name
            assert isinstance(hints.open_world_hint, bool), name
            assert not (hints.read_only_hint and hints.destructive_hint), name

    @pytest.mark.parametrize("mode", ["search", "catalog"])
    async def test_every_tool_is_found_by_its_exact_name(
        self, tmp_path: Path, mode: str
    ) -> None:
        """The hard bar for Tool Discovery: a search for a tool's exact name always returns it (BM25
        alone splits the name on underscores and misses some). The pinned tools are not searched for."""
        async with Client(build_server(self.context(tmp_path))) as listing:
            all_names = {tool.name for tool in await listing.list_tools()}
        searchable = sorted(n for n in all_names if n not in PINNED_TOOLS)
        assert len(searchable) > 100
        async with Client(self.discovery(tmp_path, mode)) as client:
            for name in searchable:
                assert name in await _found(client, name), name

    async def test_catalog_lists_every_real_tool(self, tmp_path: Path) -> None:
        async with Client(build_server(self.context(tmp_path))) as listing:
            all_tools = {tool.name: tool for tool in await listing.list_tools()}
        assert len(all_tools) > 100
        async with Client(self.discovery(tmp_path, "catalog")) as client:
            tools = {tool.name: tool for tool in await client.list_tools()}
            assert sorted(tools) == sorted(
                [*PINNED_TOOLS, "tools_catalog", "search_tools", "call_tool"]
            )
            catalog = tools["tools_catalog"]
            assert catalog.annotations.read_only_hint is True
            assert catalog.annotations.destructive_hint is False
            assert catalog.annotations.open_world_hint is False
            description = catalog.description
            output = (await client.call_tool("tools_catalog")).data
            assert isinstance(output, str)
            assert description == output
            assert _inventory_names(description) == set(all_tools)
            assert "connection_program_device [D,O] - " in output
            assert "project_get_device [R] - " in output
            assert "project_set_parameter [W] - " in output
            assert (
                "connection_master_reset_device [D,O] - "
                "reset the device over the bus with a Master Reset."
            ) in output
            assert "connection_dali_program_groups [D,O] - program the group" in output
            assert "CHANGES THE DALI BUS:" not in output
            assert "DESTRUCTIVE, not undoable:" not in output
            assert "\nproject:\n" in output and "\nconnection:\n" in output

            result = await client.call_tool(
                "search_tools", {"query": "project_get_device"}
            )
            definitions = result.structured_content["result"]
            assert definitions[0]["name"] == "project_get_device"
            assert (
                definitions[0]["description"]
                == all_tools["project_get_device"].description
            )
            assert (
                definitions[0]["inputSchema"]
                == all_tools["project_get_device"].input_schema
            )
            through = await client.call_tool(
                "call_tool", {"name": "project_list_devices", "arguments": {}}
            )
            direct = await client.call_tool("project_list_devices")
            assert not through.is_error and not direct.is_error
            assert through.content == direct.content

    async def test_integration_registers_its_own_tool(self, tmp_path: Path) -> None:
        from fastmcp import FastMCP

        from editor_mcp.context import McpContext, make_tool
        from xknxeditor.app.integrations import Integration, find_integration

        class Example(Integration):
            label = "Example"

        def register(mcp: FastMCP, ctx: McpContext) -> None:
            tool = make_tool(mcp, ctx)

            @tool("read")
            def example_label() -> str:
                """Return the example integration's label."""
                service = find_integration(ctx.integrations, Example)
                assert service is not None
                return service.label

        ctx = self.context(tmp_path)
        ctx.integrations += (Example(),)
        ctx.integration_tools += (register,)
        async with Client(build_server(ctx)) as client:
            names = [tool.name for tool in await client.list_tools()]
            index = names.index("example_label")
            assert names[index - 1] == self.previous_tool
            assert names[index + 1] == "home_assistant_project_model"
            assert await _data(client, "example_label") == "Example"
