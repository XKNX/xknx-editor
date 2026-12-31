"""The Gira X1 tools of the editor's MCP server."""

from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _data
from editor_mcp.tests.tool_checks import ToolChecks, registered_tools
from fastmcp import Client
from fastmcp.exceptions import ToolError

from xknxeditor.gira_x1.mcp_tools import PREFIX, ours, three_level
from xknxeditor.gira_x1.service import GiraX1Service, schemas, tools
from xknxeditor.gira_x1.tests.gpa_support import LIGHT_ADDRESS, write_gpa
from xknxeditor.gira_x1.wiring import register_tools

# Tools that change the data points and tiles of the loaded project.
_EDITS = {
    "gira_update_datapoint",
    "gira_take_names_from_project",
    "gira_update_tile",
    "gira_link_tile_datapoint",
    "gira_create_tile",
}
# Tools of this integration that gira-gpa-mcp does not have.
_OWN = {
    "gira_status",
    "gira_project_group_addresses",
    "gira_list_datapoints",
    "gira_datapoint_references",
    "gira_list_tiles",
    "gira_get_tile",
    "gira_list_places",
    "gira_check_project",
    "gira_change_log",
    "gira_compare_names",
    "gira_read_records",
    *_EDITS,
    "gira_delete_tile",
}
_RENAME = [{"op": "rename_page", "page": "Drafts", "name": "Ideas"}]
# Arguments named as the editor's tools name them.
_RENAMED = {"ga": {"group_address", "group_address_id"}}


class TestGiraX1Tools(ToolChecks):
    previous_tool = "gira_save_project"

    def context(self, tmp_path: Path) -> McpContext:
        ctx = super().context(tmp_path)
        ctx.integrations = (GiraX1Service(),)
        ctx.integration_tools = (register_tools,)
        return ctx

    async def test_every_tool_of_gira_gpa_mcp_with_its_arguments(
        self, tmp_path: Path
    ) -> None:
        offered = {t.name: t for t in await registered_tools(register_tools, tmp_path)}
        assert set(offered) == {PREFIX + name for name in tools()} | _OWN
        for name in tools():
            properties = schemas()[name]["inputSchema"].get("properties", {})
            wanted = set[str]().union(*(_RENAMED.get(p, {p}) for p in properties))
            assert set(offered[PREFIX + name].input_schema["properties"]) == wanted, (
                name
            )
            description = offered[PREFIX + name].description or ""
            assert description.startswith(ours(schemas()[name]["description"]))

    async def test_what_each_tool_does(self, tmp_path: Path) -> None:
        tools = {t.name: t for t in await registered_tools(register_tools, tmp_path)}
        for name, tool in tools.items():
            hints = tool.annotations
            assert hints is not None
            # Edits of the project beside the logic have no undo either; saving writes a file,
            # and loading may discard the edits not saved.
            destructive = name in _EDITS or name in (
                "gira_edit_logic",
                "gira_save_project",
                "gira_delete_tile",
                "gira_load_project",
            )
            assert hints.read_only_hint is not destructive, name
            assert hints.destructive_hint is destructive, name
            live = name.startswith("gira_x1_") or name == "gira_load_project"
            assert hints.open_world_hint is live, name

    async def test_load_read_edit_and_save(self, tmp_path: Path) -> None:
        ctx = self.context(tmp_path)
        async with Client(build_server(ctx)) as client:
            assert await _data(client, "gira_status") == {"loaded": False}
            with pytest.raises(ToolError, match="Call gira_load_project first"):
                await client.call_tool("gira_list_logic_pages", {})
            path = write_gpa(tmp_path)
            text = await _data(client, "gira_load_project", source=str(path))
            assert "2 logic pages" in text
            status = await _data(client, "gira_status")
            assert status["loaded"] and status["project_name"] == "Home"
            assert (status["pages"], status["nodes"], status["connections"]) == (
                2,
                4,
                2,
            )
            assert "Kitchen" in await _data(client, "gira_list_logic_pages")
            trace = await _data(
                client, "gira_trace_group_address", group_address="1/2/1"
            )
            assert "writes 'Kitchen Light' to GA 1/2/3" in trace
            await _data(
                client,
                "gira_edit_logic",
                operations=[{"op": "rename_page", "page": "Drafts", "name": "Ideas"}],
            )
            assert (await _data(client, "gira_status"))["unsaved_edits"] == 1
            with pytest.raises(ToolError, match="Call gira_save_project first"):
                await client.call_tool("gira_load_project", {"source": str(path)})
            saved = await _data(
                client, "gira_save_project", path=str(tmp_path / "edited.gpa")
            )
            assert "Saved 1 edit(s)" in saved
            assert (tmp_path / "edited.gpa").is_file()

    async def test_no_edit_while_clients_may_only_read(self, tmp_path: Path) -> None:
        ctx = self.context(tmp_path)
        ctx.read_only = lambda: True
        service = ctx.integrations[0]
        assert isinstance(service, GiraX1Service)
        path = write_gpa(tmp_path)
        service.load(str(path))
        service.call("edit_logic", {"operations": _RENAME})
        async with Client(build_server(ctx)) as client:
            with pytest.raises(ToolError, match="read only"):
                await client.call_tool("gira_edit_logic", {"operations": _RENAME})
            with pytest.raises(ToolError, match="read only"):
                await client.call_tool(
                    "gira_load_project", {"source": str(path), "discard_changes": True}
                )
        project = service.project
        assert project is not None and project.unsaved_edits == 1

    async def test_the_group_addresses_of_the_project(self, tmp_path: Path) -> None:
        ctx = self.context(tmp_path)
        async with Client(build_server(ctx)) as client:
            await _data(client, "gira_load_project", source=str(write_gpa(tmp_path)))
            with pytest.raises(ToolError, match="no project is open"):
                await client.call_tool("gira_project_group_addresses", {})
            await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
            created = await _data(
                client, "project_create_group_address", address="1/2/3", name="Light"
            )
            result: dict[str, Any] = await _data(client, "gira_project_group_addresses")
            assert (result["count"], result["missing"]) == (2, 1)
            switch, light = result["items"]
            assert switch["group_address"] == "1/2/1" and not switch["in_project"]
            assert switch["triggers"] == [{"page": "Kitchen", "node": "Switch"}]
            assert switch["project"] == []
            assert light["in_project"]
            assert light["project"] == [
                {
                    "group_address_id": created["group_address_id"],
                    "group_address": "1/2/3",
                    "name": "Light",
                }
            ]
            assert light["sends"] == [{"page": "Kitchen", "node": "Light"}]
            trace = await _data(
                client,
                "gira_trace_group_address",
                group_address_id=created["group_address_id"],
                direction="to",
            )
            assert "Logic sends on 1/2/3" in trace
            with pytest.raises(ToolError, match="no group address with id"):
                await client.call_tool(
                    "gira_trace_group_address", {"group_address_id": 999999}
                )
        ctx.api.project.close()

    async def test_an_address_as_the_project_prints_it(self, tmp_path: Path) -> None:
        ctx = self.context(tmp_path)
        async with Client(build_server(ctx)) as client:
            await _data(client, "gira_load_project", source=str(write_gpa(tmp_path)))
            await _data(
                client,
                "project_new",
                path=str(tmp_path / "p.xknx"),
                group_address_style="TwoLevel",
            )
            for written in ("1/513", "1/2/1"):
                trace = await _data(
                    client, "gira_trace_group_address", group_address=written
                )
                assert "writes 'Kitchen Light' to GA 1/2/3" in trace, written
            with pytest.raises(ToolError, match="is not a group address"):
                await client.call_tool(
                    "gira_trace_group_address", {"group_address": "kitchen"}
                )
        ctx.api.project.close()


def test_three_level() -> None:
    assert three_level(LIGHT_ADDRESS) == "1/2/3"


def test_tool_names_are_renamed_in_texts_only() -> None:
    assert ours("Call save_project first.") == "Call gira_save_project first."
    assert ours("(see describe_logic_page)") == "(see gira_describe_logic_page)"
    for kept in (
        "save_project.gpa",
        "/tmp/edit_logic/x.gpa",
        "my_save_project",
        "a-edit_logic",
    ):
        assert ours(kept) == kept
