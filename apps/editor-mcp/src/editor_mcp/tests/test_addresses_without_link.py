"""The group addresses without a link with what else uses them, and removing several links in one
undo step, as the Group Addresses tree does."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _server
from editor_mcp.tests.server_support import _data
from xknxeditor.app.integrations.home_assistant.service import (
    GroupAddressUsage,
    HomeAssistantService,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService

_ADDRESSES = ("1/1/1", "1/1/2", "1/1/3")


@dataclass
class _Project:
    client: Client
    project: ProjectService
    node_ids: list[int]
    ids: dict[str, int]

    async def items(self, tool: str, **args: Any) -> list[dict[str, Any]]:
        return (await _data(self.client, tool, **args))["items"]

    async def links(self, address: str) -> list[dict[str, Any]]:
        return await self.items("project_get_ga_assignments", group_address=address)


@pytest.fixture
async def made(tmp_path: Path) -> AsyncIterator[_Project]:
    """Two devices, an object of each linked with 1/1/1."""
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        nodes = [await _device(client, address) for address in ("1.1.10", "1.1.11")]
        ids = {
            address: (
                await _data(
                    client,
                    "project_create_group_address",
                    address=address,
                    name=f"GA {address}",
                )
            )["group_address_id"]
            for address in _ADDRESSES
        }
        for node in nodes:
            device = project.find_device_by_node_id(node)
            assert device is not None
            object_id = device.com_objects[0].db_id
            assert object_id is not None
            assert project.link_com_object_to_ga(object_id, ids["1/1/1"])
        yield _Project(client, project, nodes, ids)


async def test_the_addresses_without_a_link_and_what_uses_them(made: _Project) -> None:
    building = made.project.get_space_tree()[0].id
    light = made.project.create_function(building, "FT-1", "Light")
    assert light is not None
    made.project.add_function_group_address(light, made.ids["1/1/2"])
    raw = {ga.address: ga.raw for ga in made.project.group_addresses}
    ha = HomeAssistantService(made.project, lambda: None, persist=False)
    ha.usage = {raw["1/1/2"]: GroupAddressUsage(sends=True)}
    made.project.integrations = (ha,)
    found = await made.items("project_list_group_addresses", without_link=True)
    assert [g["address"] for g in found] == ["1/1/2", "1/1/3"]
    kinds = [use["kind"] for use in found[0]["used_by"]]
    assert kinds == ["home_assistant", "function"]
    assert found[0]["used_by"][0]["name"] == ""
    assert found[0]["used_by"][1]["name"].endswith("Light")
    assert found[1]["used_by"] == []
    # With the other filters, and short.
    (short,) = await made.items(
        "project_list_group_addresses",
        without_link=True,
        compact=True,
        name_contains="1/1/3",
    )
    assert short == {
        "id": made.ids["1/1/3"],
        "address": "1/1/3",
        "name": "GA 1/1/3",
        "datapoint_type": None,
        "used_by": [],
    }
    every = await made.items("project_list_group_addresses")
    assert len(every) == 3 and all("used_by" not in g for g in every)


async def test_the_links_name_the_number_of_the_object(made: _Project) -> None:
    device = made.project.find_device_by_node_id(made.node_ids[0])
    assert device is not None
    first = (await made.links("1/1/1"))[0]
    assert first["com_object_number"] == device.com_objects[0].number


async def test_several_links_are_removed_in_one_undo_step(made: _Project) -> None:
    ids = [link["id"] for link in await made.links("1/1/1")]
    assert len(ids) == 2
    steps = len(made.project.history())
    removed = await _data(
        made.client, "project_unlink_com_objects", assignment_ids=[*ids, ids[0]]
    )
    assert removed == {"removed_assignment_ids": ids}
    assert await made.links("1/1/1") == []
    assert len(made.project.history()) == steps + 1
    await _data(made.client, "project_undo")
    assert [link["id"] for link in await made.links("1/1/1")] == ids


async def test_none_is_removed_when_one_cannot_be(made: _Project) -> None:
    ids = [link["id"] for link in await made.links("1/1/1")]
    history = made.project.history()

    async def refused(match: str, *link_ids: int) -> None:
        with pytest.raises(Exception, match=match):
            await made.client.call_tool(
                "project_unlink_com_objects", {"assignment_ids": list(link_ids)}
            )
        assert [link["id"] for link in await made.links("1/1/1")] == ids
        assert made.project.history() == history

    await refused("pass assignment_ids")
    await refused(r"no link with id \[999\]", ids[0], 999)
    busy = made.node_ids[1]
    made.project.set_programming_guard(
        lambda node: "being programmed" if node in (None, busy) else None
    )
    await refused(S.GA_NONE_REMOVED(1).format(count=1), *ids)
