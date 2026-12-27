"""Several group addresses are moved, removed and typed in one undo step, all of them or none, as
the selected ones in the Group Addresses tree are."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _server
from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.messages import S


async def _addresses(client: Client) -> dict[str, str]:
    items = (await _data(client, "project_list_group_addresses"))["items"]
    return {g["name"]: g["address"] for g in items}


async def _groups(client: Client) -> dict[str, int]:
    items = (await _data(client, "project_list_group_ranges"))["items"]
    return {r["address"]: r["id"] for r in items}


async def _create(client: Client, *addresses: str) -> list[int]:
    return [
        (
            await _data(
                client, "project_create_group_address", address=address, name=address
            )
        )["group_address_id"]
        for address in addresses
    ]


async def _refused(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


async def test_several_are_edited_in_one_undo_step(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        ids = await _create(client, "1/1/1", "1/1/2", "1/2/1", "2/1/1")
        before = await _addresses(client)
        groups = await _groups(client)

        moved = await _data(
            client,
            "project_move_group_addresses",
            group_range_id=groups["2/1"],
            group_address_ids=[ids[1], ids[0]],
            group_addresses=["1/2/1", "1/1/1"],
        )
        assert moved == {
            "group_addresses": [
                {"id": ids[1], "address": "2/1/2"},
                {"id": ids[0], "address": "2/1/0"},
                {"id": ids[2], "address": "2/1/3"},
            ]
        }
        await _data(client, "project_undo")
        assert await _addresses(client) == before

        typed = await _data(
            client,
            "project_set_group_addresses_dpt",
            dpt="1.001",
            group_addresses=["1/1/1", "2/1/1"],
        )
        assert typed == {
            "updated_group_address_ids": [ids[0], ids[3]],
            "datapoint_type": "DPST-1-1",
        }
        types = {g.id: g.datapoint_type for g in project.group_addresses}
        assert types == {
            ids[0]: "DPST-1-1",
            ids[1]: None,
            ids[2]: None,
            ids[3]: "DPST-1-1",
        }
        await _data(client, "project_undo")
        assert {g.datapoint_type for g in project.group_addresses} == {None}

        removed = await _data(
            client, "project_remove_group_addresses", group_address_ids=ids[:3]
        )
        assert removed == {"removed_group_address_ids": ids[:3], "removed_links": 0}
        assert await _addresses(client) == {"2/1/1": "2/1/1"}
        await _data(client, "project_undo")
        assert await _addresses(client) == before


async def test_a_wrong_argument_changes_none(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        ids = await _create(client, "1/1/1", "2/1/1")
        groups, history = await _groups(client), project.history()
        remove = "project_remove_group_addresses"
        await _refused(client, remove, "pass group_address_ids")
        await _refused(
            client, remove, "no group address", group_address_ids=[ids[0], 99]
        )
        move = "project_move_group_addresses"
        await _refused(
            client,
            move,
            "no group range with id 99",
            group_range_id=99,
            group_address_ids=ids,
        )
        await _refused(
            client,
            move,
            "1/1/1 1/1/1: this group holds no group addresses",
            group_range_id=groups["2"],
            group_address_ids=ids,
        )
        await _refused(
            client,
            "project_set_group_addresses_dpt",
            "light",
            dpt="light",
            group_address_ids=ids,
        )
        assert project.history() == history


async def test_the_links_removed_are_counted_and_a_secured_group_refuses_all(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        project.set_project_password("test")
        ids = await _create(client, "1/1/1", "1/1/2", "2/0/1")
        objects = await _data(client, "project_list_com_objects", node_id=node_id)
        await _data(
            client,
            "project_link_com_object",
            node_id=node_id,
            com_object_ref_id=next(
                co["ref_id"] for co in objects["items"] if co["linkable"]
            ),
            group_address="1/1/2",
        )
        groups = await _groups(client)
        await _data(
            client,
            "project_set_group_range_security",
            group_range_id=groups["2"],
            mode="On",
        )
        before, history = await _addresses(client), project.history()
        with pytest.raises(Exception) as error:
            await client.call_tool(
                "project_move_group_addresses",
                {"group_range_id": groups["2/0"], "group_address_ids": ids[:2]},
            )
        # Only the linked one is refused, but the other is not moved either.
        assert S.GA_NONE_MOVED(1).format(count=1) in str(error.value)
        assert S.GA_SECURE_LINK_REFUSED in str(error.value)
        assert "1/1/2 1/1/2: 1.1.10" in str(error.value)
        assert (await _addresses(client), project.history()) == (before, history)

        removed = await _data(
            client, "project_remove_group_addresses", group_address_ids=ids[:2]
        )
        assert removed["removed_links"] == 1


async def test_the_batch_moves_a_group_address(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        ids = await _create(client, "1/1/1", "2/1/1")
        groups, before = await _groups(client), await _addresses(client)

        def move(group: str) -> dict[str, Any]:
            return {
                "op": "move_group_address",
                "params": {"group_address": "1/1/1", "group_range_id": groups[group]},
            }

        done = await _data(client, "project_batch", operations=[move("2/1")])
        assert done["results"][0]["result"] == {"group_address_id": ids[0]}
        assert (await _addresses(client))["1/1/1"] == "2/1/0"
        await _data(client, "project_undo")
        # A main group holds none in this style: a refused move fails the batch.
        failed = await _data(client, "project_batch", operations=[move("2")])
        assert failed["rolled_back"]
        assert "holds no group addresses" in failed["results"][0]["error"]
        assert await _addresses(client) == before
        missing = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "move_group_address", "params": {"group_address": "1/1/1"}}
            ],
            dry_run=True,
        )
        assert missing["results"][0]["issue"] == "missing params: group_range_id"
