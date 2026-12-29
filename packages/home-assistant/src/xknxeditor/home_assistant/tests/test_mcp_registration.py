"""The editor's MCP server inside Home Assistant."""

from pathlib import Path

from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.tool_checks import ToolChecks, check_busy_project
from fastmcp import Client

from xknxeditor.home_assistant.service import HomeAssistantService
from xknxeditor.home_assistant.wiring import register_tools

# The time server and the telegrams are Home Assistant's own, whatever project is open.
_WITHOUT_PROJECT = {
    "home_assistant_status",
    "home_assistant_load_telegrams",
    "home_assistant_time_server",
    "home_assistant_set_time_server",
}


class TestHomeAssistantTools(ToolChecks):
    previous_tool = "home_assistant_send_keys"

    def context(self, tmp_path: Path) -> McpContext:
        ctx = super().context(tmp_path)
        ctx.integrations = (
            HomeAssistantService(ctx.api.project, lambda: None, persist=False),
        )
        ctx.integration_tools = (register_tools,)
        return ctx

    async def test_annotations_and_revision(self, tmp_path: Path) -> None:
        async with Client(build_server(self.context(tmp_path))) as client:
            tools = {t.name: t for t in await client.list_tools()}
        hints = tools["home_assistant_load_telegrams"].annotations
        assert (
            hints.read_only_hint,
            hints.destructive_hint,
            hints.open_world_hint,
        ) == (False, True, True)
        schema = tools["home_assistant_add_spaces"].input_schema
        key = "expected_project_revision"
        assert "project_status" in schema["properties"][key]["description"]
        assert key not in schema.get("required", [])
        assert key not in tools["home_assistant_apply_areas"].input_schema["properties"]

    async def test_every_tool_without_a_project_and_with_a_busy_one(
        self, tmp_path: Path
    ) -> None:
        await check_busy_project(
            self.context(tmp_path),
            tmp_path,
            register_tools,
            {},
            frozenset(_WITHOUT_PROJECT),
        )
