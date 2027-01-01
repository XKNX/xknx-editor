"""connection_program_linked_devices queues the downloads of the devices linked with group
addresses, as "Program Linked Devices" in the window does. Nothing reaches a bus."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from editor_mcp.tests.operations_support import _devices
from editor_mcp.tests.server_support import _FIXTURE, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.tests.mcp.operations_support import _setup
from xknxeditor.download.scope import DownloadScope

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_TOOL = "connection_program_linked_devices"


async def _linked(client: Client, tmp_path: Path) -> tuple[list[int], list[int]]:
    """The devices 1.1.20, 1.1.5 and 1.1.7, and the group addresses 0/0/1 (the first two) and
    0/0/2 (the second twice, and the third)."""
    nodes = await _devices(client, tmp_path, "1.1.20", "1.1.5", "1.1.7")
    groups = [
        (await _data(client, "project_create_group_address", address=address))[
            "group_address_id"
        ]
        for address in ("0/0/1", "0/0/2")
    ]

    async def link(node: int, group: int, *objects: int) -> None:
        listed = await _data(client, "project_list_com_objects", node_id=node)
        refs = [co["ref_id"] for co in listed["items"] if co["linkable"]]
        for index in objects:
            await _data(
                client,
                "project_link_com_object",
                node_id=node,
                com_object_ref_id=refs[index],
                group_address_id=group,
            )

    await link(nodes[0], groups[0], 0)
    await link(nodes[1], groups[0], 0)
    await link(nodes[1], groups[1], 0, 1)
    await link(nodes[2], groups[1], 0)
    return nodes, groups


def _reachable(ctx: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)


@pytest.mark.parametrize("by", ["id", "address", "ids", "addresses", "both"])
async def test_each_linked_device_is_queued_once_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    ctx, mcp, _plugin, started = _setup(tmp_path)
    _reachable(ctx, monkeypatch)
    async with Client(mcp) as client:
        nodes, groups = await _linked(client, tmp_path)
        arguments: dict[str, Any] = {
            "id": {"group_address_id": groups[0]},
            "address": {"group_address": "0/0/1"},
            "ids": {"group_address_ids": groups},
            "addresses": {"group_addresses": ["0/0/1", "0/0/2"]},
            "both": {"group_address_ids": groups[:1], "group_addresses": ["0/0/2"]},
        }[by]
        result = await _data(client, _TOOL, **arguments, scope="FULL")
        order = [nodes[1], nodes[0]]
        if by not in ("id", "address"):
            order = [nodes[1], nodes[2], nodes[0]]
        entries = result["operations"]
        assert [e["node_id"] for e in entries] == order
        assert {e["scope"] for e in entries} == {"FULL"}
        assert [e["state"] for e in entries] == ["running"] + ["waiting"] * (
            len(order) - 1
        )
        assert result["left_out"] == []
        # It returned without waiting for them.
        assert list(started) == order[:1]
        listed = (await _data(client, "connection_operations"))["active"]
        assert [e["operation_id"] for e in listed] == [
            e["operation_id"] for e in entries
        ]
        assert {e["origin"] for e in listed} == {"MCP"}


async def test_only_what_is_pending_and_what_each_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, mcp, plugin, _started = _setup(tmp_path)
    _reachable(ctx, monkeypatch)
    async with Client(mcp) as client:
        nodes, _groups = await _linked(client, tmp_path)
        ctx.api.project.record_download(nodes[1], "full")
        result = await _data(client, _TOOL, group_address="0/0/1", pending_only=True)
        assert [e["node_id"] for e in result["operations"]] == [nodes[0]]
        # Never programmed: a partial download becomes a full one.
        assert (result["scope"], result["operations"][0]["scope"]) == (
            "PARTIAL",
            "FULL",
        )
        # The one that waits or runs is not queued a second time.
        again = await _data(client, _TOOL, group_address="0/0/1")
        states = {e["node_id"]: e["state"] for e in again["operations"]}
        assert states == {nodes[1]: "waiting", nodes[0]: "failed"}
        assert all(e["message"] for e in again["operations"] if e["state"] == "failed")
        assert len(plugin.program_queue.active) == 2


async def test_a_device_that_cannot_be_programmed_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, mcp, _plugin, _started = _setup(tmp_path)
    _reachable(ctx, monkeypatch)
    async with Client(mcp) as client:
        nodes, _groups = await _linked(client, tmp_path)
        ctx.api.project.unlink_device(nodes[0])
        result = await _data(client, _TOOL, group_address="0/0/1")
        assert [e["node_id"] for e in result["operations"]] == [nodes[1]]
        (left_out,) = result["left_out"]
        assert (left_out["node_id"], left_out["device_address"]) == (nodes[0], None)
        assert left_out["reason"] == "no_address"


async def test_nothing_is_queued_when_it_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, mcp, plugin, _started = _setup(tmp_path)
    async with Client(mcp) as client:
        _nodes, groups = await _linked(client, tmp_path)

        async def refused(match: str, **arguments: Any) -> None:
            with pytest.raises(ToolError, match=match):
                await client.call_tool(_TOOL, arguments)

        await refused("no KNX connection", group_address="0/0/1")
        _reachable(ctx, monkeypatch)
        await refused("pass group_address_ids or group_addresses")
        await refused("exactly one", group_address="0/0/1", group_address_id=groups[0])
        await refused("not both", group_address="0/0/1", group_addresses=["0/0/2"])
        await refused("no group address", group_address="0/0/99")
        await refused("no group address", group_address_ids=[999])
        ctx.api.connection.block_bus_writes = True
        await refused("Block Bus Writes", group_address="0/0/1")
        assert plugin.program_queue.active == plugin.program_queue.history == []


async def test_without_the_operations_queue_it_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, mcp, _plugin, _started = _setup(tmp_path)
    _reachable(ctx, monkeypatch)
    ctx.api.queue_program = None
    async with Client(mcp) as client:
        await _linked(client, tmp_path)
        with pytest.raises(ToolError, match="Operations panel"):
            await client.call_tool(_TOOL, {"group_address": "0/0/1"})


async def test_a_device_that_takes_only_a_full_download_is_left_out_of_a_partial_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, mcp, _plugin, _started = _setup(tmp_path)
    _reachable(ctx, monkeypatch)
    async with Client(mcp) as client:
        nodes, _groups = await _linked(client, tmp_path)
        only_full = SimpleNamespace(download_scopes=(DownloadScope.FULL,))
        monkeypatch.setattr(
            ctx.api.project,
            "plugin_capabilities",
            lambda device: only_full if device.node_id == nodes[0] else None,
        )
        ctx.api.project.record_download(nodes[0], "full")
        result = await _data(client, _TOOL, group_address="0/0/1")
        assert [e["node_id"] for e in result["operations"]] == [nodes[1]]
        (left_out,) = result["left_out"]
        assert (left_out["node_id"], left_out["reason"]) == (
            nodes[0],
            "only_full_download",
        )
        result = await _data(client, _TOOL, group_address="0/0/1", scope="FULL")
        assert result["left_out"] == []
        assert nodes[0] in [e["node_id"] for e in result["operations"]]
