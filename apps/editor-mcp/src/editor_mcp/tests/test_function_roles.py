"""An MCP client reads and changes what a group address of a building function is for."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data


async def _light(client: Client, tmp_path: Path) -> list[int]:
    """A light with the group address of its state linked before the one that switches it; the
    ids of the two links."""
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    building = (await _data(client, "project_spaces"))["items"][0]["id"]
    made = await _data(client, "project_create_function", space_id=building)
    links: list[int] = []
    for address in ("1/1/1", "1/1/2"):
        await _data(
            client, "project_create_group_address", address=address, dpt="1.001"
        )
        added = await _data(
            client,
            "project_add_function_group_address",
            function_id=made["function_id"],
            group_address=address,
        )
        links.append(added["link_id"])
    return links


async def _roles(client: Client) -> list[tuple[str, str, str]]:
    (building,) = (await _data(client, "project_spaces"))["items"]
    (function,) = building["functions"]
    return [
        (ref["text"], ref["role"], ref["effective_role"])
        for ref in function["group_addresses"]
    ]


async def test_the_role_of_a_link_is_chosen_and_taken_away(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        state, _switch = await _light(client, tmp_path)
        derived = [("1/1/1", "", "SwitchOnOff"), ("1/1/2", "", "InfoOnOff")]
        assert await _roles(client) == derived
        tool = "project_set_function_group_address_role"
        done = await _data(client, tool, link_id=state, role="InfoOnOff")
        assert (done["role"], done["effective_role"]) == ("InfoOnOff", "InfoOnOff")
        assert await _roles(client) == [
            ("1/1/1", "InfoOnOff", "InfoOnOff"),
            ("1/1/2", "", "SwitchOnOff"),
        ]
        done = await _data(client, tool, link_id=state)
        assert (done["role"], done["effective_role"]) == ("", "SwitchOnOff")
        with pytest.raises(ToolError, match="is no role of a function of the type"):
            await client.call_tool(tool, {"link_id": state, "role": "WindAlarm"})
        with pytest.raises(ToolError, match="no function group address with id"):
            await client.call_tool(tool, {"link_id": 987654})
        assert await _roles(client) == derived
        project.close()


async def test_a_batch_sets_the_roles_in_one_undo_step(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        links = await _light(client, tmp_path)
        operations: list[dict[str, Any]] = [
            {
                "op": "set_function_group_address_role",
                "params": {"link_id": link, "role": role},
            }
            for link, role in zip(links, ("InfoOnOff", "SwitchOnOff"), strict=True)
        ]
        planned = await _data(
            client, "project_batch", operations=operations, dry_run=True
        )
        assert planned["valid"]
        # The changes keep the names the project has.
        (changed,) = planned["changes"]["functions"]
        assert {row["after"] for row in changed["group_addresses"]} == {
            "1/1/1 (InfoOnOff)",
            "1/1/2 (SwitchOnOff)",
        }
        done = await _data(
            client, "project_batch", operations=operations, one_undo_step=True
        )
        assert done["applied"]
        chosen = [
            ("1/1/1", "InfoOnOff", "InfoOnOff"),
            ("1/1/2", "SwitchOnOff", "SwitchOnOff"),
        ]
        assert await _roles(client) == chosen
        await _data(client, "project_undo")
        assert [role for _text, role, _counts in await _roles(client)] == ["", ""]
        project.close()


async def test_a_role_not_known_stays_when_set_again(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        state, _switch = await _light(client, tmp_path)
        # As an import leaves it.
        project.set_function_group_address_role(state, "Special")
        steps = project.cursor
        done = await _data(
            client,
            "project_set_function_group_address_role",
            link_id=state,
            role="Special",
        )
        assert (done["role"], done["effective_role"]) == ("Special", "SwitchOnOff")
        assert project.cursor == steps
        project.close()
