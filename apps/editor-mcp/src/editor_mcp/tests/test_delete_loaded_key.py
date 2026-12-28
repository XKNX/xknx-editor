"""The MCP tools that delete devices name those whose KNX Secure key went with them, never the
key."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from editor_mcp.tests.structure_support import _device
from xknxeditor.app.plugins.project.service import ProjectService

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def _secured(client: Client, project: ProjectService, tmp_path: Path) -> Any:
    """Three devices on a line: the first downloaded securely, the second only set to secure
    commissioning, the third in the clear. The first one as a result names it, and its key."""
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    first = await _device(client)
    copies = await _data(client, "project_copy_device", node_id=first, count=2)
    project.set_project_password("test")
    for node_id in (first, copies["node_ids"][0]):
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        assert project.set_secure_commissioning(device, True)
    device = project.find_device_by_node_id(first)
    assert device is not None
    stored = project.device_keys(device)
    assert stored is not None and stored.tool_key is not None
    project.set_tool_key_loaded(device, stored.tool_key)
    keys = project.device_keys(device)
    assert keys is not None and keys.loaded_tool_key is not None
    named = {
        "node_id": first,
        "name": device.name,
        "individual_address": device.individual_address,
    }
    return named, [first, *copies["node_ids"]], keys.loaded_tool_key


async def test_each_tool_names_the_devices_that_held_a_key(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        named, nodes, key = await _secured(client, project, tmp_path)
        first, second, third = nodes
        home = project.device_segments()[first]
        area, line = next(
            (area, line)
            for area in project.get_areas()
            for line in project.get_lines(area.id)
            if line.main_segment_id == home
        )
        segment = project.add_segment(line.id, "Annex", "MT-0")
        assert segment is not None

        async def removed(tool: str, **args: Any) -> list[dict[str, Any]]:
            """What the tool names; its edit is undone, and the key is back."""
            result = await _data(client, tool, **args)
            assert key.hex() not in json.dumps(result)
            assert project.find_device_by_node_id(args.get("node_id", first)) is None
            project.undo()
            assert project.loaded_key_ids() == {first}
            return result["devices_with_loaded_key"]

        assert await removed("project_remove_device", node_id=first) == [named]
        assert await removed("project_remove_device", node_id=second) == []
        assert await removed("project_remove_device", node_id=third) == []
        assert await removed("project_remove_line", line_id=line.id) == [named]
        assert await removed("project_remove_area", area_id=area.id) == [named]
        replace = "project_replace_device"
        assert await removed(replace, node_id=first, template_node_id=third) == [named]
        assert await removed(replace, node_id=third, template_node_id=first) == []

        batch = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "remove_device", "params": {"node_id": node}}
                for node in (first, second)
            ],
        )
        assert [r["result"]["devices_with_loaded_key"] for r in batch["results"]] == [
            [named],
            [],
        ]
        project.undo()  # an undo step for each operation
        project.undo()

        project.move_device_to_segment(first, segment)
        moved = project.find_device_by_node_id(first)
        assert moved is not None
        named["individual_address"] = moved.individual_address
        remove = "project_remove_segment"
        assert await removed(remove, segment_id=segment) == [named]


async def test_a_device_that_stays_is_not_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        _named, (first, *_), _key = await _secured(client, project, tmp_path)
        # Refused, e.g. while the device is programmed.
        monkeypatch.setattr(project, "_address_change_blocked", lambda _node: True)
        result = await _data(client, "project_remove_device", node_id=first)
        assert result["devices_with_loaded_key"] == []
        assert project.find_device_by_node_id(first) is not None


@pytest.mark.parametrize(
    "tool",
    [
        "project_remove_device",
        "project_remove_line",
        "project_remove_area",
        "project_remove_segment",
        "project_replace_device",
        "project_batch",
    ],
)
async def test_the_description_tells_of_the_keys(tmp_path: Path, tool: str) -> None:
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        (described,) = [t for t in await client.list_tools() if t.name == tool]
        assert "devices_with_loaded_key" in (described.description or "")


async def test_a_preview_names_them_too(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    async with Client(build_server(ctx)) as client:
        named, _nodes, key = await _secured(client, ctx.api.project, tmp_path)
        params = {"node_id": named["node_id"]}
        operations = [{"op": "remove_device", "params": params}]
        previewed, applied = [
            await _data(client, "project_batch", operations=operations, dry_run=dry_run)
            for dry_run in (True, False)
        ]
        told = previewed["results"][0]["devices_with_loaded_key"]
        assert told == applied["results"][0]["result"]["devices_with_loaded_key"]
        assert told == [named]
        assert str(key) not in json.dumps(previewed)
