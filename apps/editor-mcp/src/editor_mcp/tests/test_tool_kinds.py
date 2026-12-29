"""Every MCP tool tells the client what it does (MCP tool annotations): it only reads, writes
what is easily set back, or is destructive; and whether it reaches the bus or the network."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from editor_mcp import tools as tools_package
from editor_mcp.context import make_tool, tool_annotations
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _all_tools_ctx, _build_ctx

# A few tools of each kind, as the client sees them: (read only, destructive, open world).
_EXPECTED = {
    "status": (True, False, False),
    "feedback_links": (True, False, False),
    "project_list_parameters": (True, False, False),
    "connection_evaluate_device": (True, False, True),
    "monitor_read_value": (True, False, True),
    "catalog_online_items": (True, False, True),
    "project_set_parameter": (False, False, False),
    "project_link_com_object": (False, False, False),
    "project_set_com_object_sending": (False, False, False),
    "catalog_import_product": (False, False, False),
    "connection_connect": (False, False, True),
    "project_remove_device": (False, True, False),
    "project_unlink_com_object": (False, True, False),
    "project_unlink_com_objects": (False, True, False),
    "project_copy_device_configuration": (False, True, False),
    "project_reset_parameters": (False, True, False),
    "project_export_knxproj": (False, True, False),
    "project_export_via_ets": (False, True, True),
    "project_batch": (False, True, False),
    "connection_program_device": (False, True, True),
    "project_press_button": (False, True, True),
    "monitor_send_write": (False, True, True),
    "gira_smartsensor_charset_import": (False, True, False),
    "project_gira_smartsensor_compile": (False, True, False),
    "backup_export": (False, True, False),
    "connection_dali_program_configuration": (False, True, True),
    "connection_dali_workspace": (False, True, True),
    "connection_gira_gateway_test_session": (False, True, True),
    "home_assistant_project_model": (True, False, False),
    "home_assistant_load_telegrams": (False, True, True),
}


def _tools_writing_a_file() -> set[str]:
    """The tools whose function calls ``write_file``, by their source."""
    found: set[str] = set()
    for path in Path(tools_package.__file__).parent.glob("*.py"):
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.FunctionDef):
                continue
            is_tool = any(
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Name)
                and decorator.func.id == "tool"
                for decorator in function.decorator_list
            )
            if is_tool and any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "write_file"
                for call in ast.walk(function)
            ):
                found.add(function.name)
    return found


async def _tools(tmp_path: Path) -> dict[str, Any]:
    mcp = build_server(_all_tools_ctx(tmp_path))
    async with Client(mcp) as client:
        return {t.name: t for t in await client.list_tools()}


async def test_every_tool_states_what_it_does(tmp_path: Path) -> None:
    tools = await _tools(tmp_path)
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


def _hints(annotations: Any) -> tuple[bool, bool, bool]:
    return (
        annotations.read_only_hint,
        annotations.destructive_hint,
        annotations.open_world_hint,
    )


async def test_tools_are_classified_by_what_they_do(tmp_path: Path) -> None:
    tools = await _tools(tmp_path)
    for name, expected in _EXPECTED.items():
        assert _hints(tools[name].annotations) == expected, name


async def test_a_tool_writing_a_file_the_client_names_is_destructive(
    tmp_path: Path,
) -> None:
    writing = _tools_writing_a_file()
    assert "project_rcp_export" in writing and len(writing) >= 11
    tools = await _tools(tmp_path)
    kinds = {name: tools[name].annotations.destructive_hint for name in writing}
    assert [name for name, destructive in kinds.items() if not destructive] == []


def test_the_annotations_of_each_kind() -> None:
    assert _hints(tool_annotations("read")) == (True, False, False)
    assert _hints(tool_annotations("write", open_world=True)) == (False, False, True)
    assert _hints(tool_annotations("destructive")) == (False, True, False)


def test_a_tool_without_a_kind_is_refused(tmp_path: Path) -> None:
    tool = make_tool(FastMCP("test"), _build_ctx(tmp_path))

    def unclassified() -> None:
        """A tool that forgot its kind."""

    with pytest.raises(TypeError, match="tool kind"):
        tool(unclassified)  # type: ignore[arg-type]


def test_revision_argument_is_reserved_for_registration(tmp_path: Path) -> None:
    tool = make_tool(FastMCP("test"), _build_ctx(tmp_path))

    def edit(expected_project_revision: str | None = None) -> None:
        """A tool declaring its own revision parameter."""

    with pytest.raises(AssertionError, match="expected_project_revision"):
        tool("write", edits_project=True)(edit)


async def test_guarded_tool_reads_its_own_edit(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "p.xknx")
    mcp = FastMCP("test")
    tool = make_tool(mcp, ctx)

    @tool("write", edits_project=True)
    def edit_and_read() -> str:
        """Rename the project and return its revision."""
        ctx.run_locked(lambda: project.set_project_name("Renamed"))
        return ctx.run_locked(lambda: project.project_revision)

    async with Client(mcp) as client:
        before = project.project_revision
        result = await client.call_tool(
            edit_and_read.__name__, {"expected_project_revision": before}
        )
        assert result.data == project.project_revision != before
