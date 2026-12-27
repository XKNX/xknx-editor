"""Choosing the group address a group object sends on over MCP, by the tool and in a batch."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.group_address_forms_support import _device, _linkable
from editor_mcp.tests.server_support import _FIXTURE, _build, _data

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_TOOL = "project_set_com_object_sending"


async def _linked(client: Client[Any], tmp_path: Path) -> dict[str, Any]:
    """The device and object (as the tools take them), linked to 0/0/1 (sending) and 0/0/2."""
    node_id = await _device(client, tmp_path)
    ref = await _linkable(client, node_id)
    target = {"node_id": node_id, "com_object_ref_id": ref}
    for address in ("0/0/1", "0/0/2"):
        await _data(client, "project_create_group_address", address=address)
        await _data(client, "project_link_com_object", group_address=address, **target)
    return target


async def _senders(client: Client[Any], target: dict[str, Any]) -> list[int]:
    links = await _data(client, "project_get_com_object_links", **target)
    return [link["group_address_id"] for link in links["items"] if link["is_sending"]]


async def test_the_tool_chooses_the_sending_address(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        target = await _linked(client, tmp_path)
        one, two = (ga.id for ga in project.group_addresses)
        assert await _senders(client, target) == [one]
        cursor = project.cursor
        result = await _data(client, _TOOL, group_address="0/0/2", **target)
        link_id = result.pop("link_id")
        assert result == {
            **target,
            "group_address_id": two,
            "is_sending": True,
            "replaced_sending_group_address_ids": [one],
        }
        assert link_id in {a.id for a in project.get_assignments_for_ga(two)}
        assert project.cursor == cursor + 1
        assert await _senders(client, target) == [two]
        # It sends there already: the same answer, no undo step.
        again = await _data(client, _TOOL, group_address_id=two, **target)
        assert again["is_sending"] and "replaced_sending_group_address_ids" not in again
        assert project.cursor == cursor + 1
        await _data(client, "project_undo")
        assert await _senders(client, target) == [one]


async def test_the_tool_tells_a_type_that_differs(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        target = await _linked(client, tmp_path)
        await _data(
            client, "project_set_group_address_dpt", group_address="0/0/2", dpt="5.001"
        )
        result = await _data(client, _TOOL, group_address="0/0/2", **target)
        assert result["dpt_mismatch"] == {
            "com_object": "1.001",
            "group_address": "5.001",
        }


async def test_the_tool_refuses_with_the_reason(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        target = await _linked(client, tmp_path)
        before = await _senders(client, target)
        await _data(client, "project_create_group_address", address="0/0/3")
        cursor = project.cursor
        with pytest.raises(ToolError, match="is not linked to group address"):
            await _data(client, _TOOL, group_address="0/0/3", **target)
        unknown = {**target, "com_object_ref_id": "O-none"}
        with pytest.raises(ToolError, match="no com-object 'O-none'"):
            await _data(client, _TOOL, group_address="0/0/2", **unknown)
        project.set_programming_guard(lambda _node: "it is being programmed")
        with pytest.raises(ToolError, match="it is being programmed"):
            await _data(client, _TOOL, group_address="0/0/2", **target)
        assert project.cursor == cursor
        assert await _senders(client, target) == before


async def test_a_batch_chooses_the_sending_address(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        target = await _linked(client, tmp_path)
        one, two = (ga.id for ga in project.group_addresses)
        operation = {
            "op": "set_com_object_sending",
            "params": {**target, "group_address": "0/0/2"},
        }
        checked = await _data(
            client,
            "project_batch",
            operations=[operation, {"op": "set_com_object_sending", "params": {}}],
            dry_run=True,
        )
        assert [r["valid"] for r in checked["results"]] == [True, False]
        assert await _senders(client, target) == [one]
        result = await _data(client, "project_batch", operations=[operation])
        assert result["applied"]
        (answer,) = result["results"]
        assert answer["result"]["replaced_sending_group_address_ids"] == [one]
        assert await _senders(client, target) == [two]
