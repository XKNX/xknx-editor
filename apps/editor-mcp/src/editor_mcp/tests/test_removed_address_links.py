"""Removing group addresses names the links that went with them, and they can be linked again from
that."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _server
from editor_mcp.tests.server_support import _FIXTURE, SendingIntegration, _data
from xknxeditor.app.plugins.project.service import ProjectService

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_ADDRESSES = ("1/1/1", "1/1/2", "1/1/3", "1/1/4")


@dataclass
class _Site:
    client: Client
    project: ProjectService
    nodes: list[int]
    # The group objects that are linked, the same of both devices.
    objects: list[str]
    ids: dict[str, int]

    def links(self) -> set[tuple[int, str, str, bool]]:
        """Every link of the project: device, object, address and whether it is the sending one."""
        found: set[tuple[int, str, str, bool]] = set()
        for device in self.project.devices:
            for co in device.com_objects:
                assert co.db_id is not None
                for link in self.project.get_links_for_com_object(co.db_id):
                    group = self.project.get_group_address(link.group_address_id)
                    assert group is not None
                    found.add((device.node_id, co.id, group.address, link.is_sending))
        return found

    async def link_again(self, lost: Iterable[dict[str, Any]]) -> None:
        """What a client does with ``lost_links``: the group addresses, then the links."""
        lost = list(lost)
        for address in dict.fromkeys(link["address"] for link in lost):
            await _data(self.client, "project_create_group_address", address=address)
        for link in lost:
            await _data(
                self.client,
                "project_link_com_object",
                node_id=link["node_id"],
                com_object_ref_id=link["com_object_ref_id"],
                group_address=link["address"],
                is_sending=link["is_sending"],
            )


@asynccontextmanager
async def _site(tmp_path: Path) -> AsyncGenerator[_Site]:
    """Two devices: the first object of each is on 1/1/1 and 1/1/2, the second one of the first
    device on 1/1/2 and 1/1/3. They send on the one given last. Nothing is linked to 1/1/4."""
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        nodes = [await _device(client), await _device(client)]
        listed = await _data(client, "project_list_com_objects", node_id=nodes[0])
        objects = [co["ref_id"] for co in listed["items"]][:2]
        ids: dict[str, int] = {}
        for address in _ADDRESSES:
            made = await _data(client, "project_create_group_address", address=address)
            ids[address] = made["group_address_id"]
        for node, ref_id, address in (
            (nodes[0], objects[0], "1/1/1"),
            (nodes[0], objects[0], "1/1/2"),
            (nodes[1], objects[0], "1/1/1"),
            (nodes[1], objects[0], "1/1/2"),
            (nodes[0], objects[1], "1/1/2"),
            (nodes[0], objects[1], "1/1/3"),
        ):
            await _data(
                client,
                "project_link_com_object",
                node_id=node,
                com_object_ref_id=ref_id,
                group_address=address,
                is_sending=True,
            )
        yield _Site(client, project, nodes, objects, ids)


def _named(
    links: Iterable[tuple[int, str, str, bool]], ids: dict[str, int]
) -> list[dict[str, Any]]:
    return [
        {
            "node_id": node,
            "com_object_ref_id": ref_id,
            "group_address_id": ids[address],
            "address": address,
            "is_sending": sending,
        }
        for node, ref_id, address, sending in links
    ]


def _batch(*addresses: str) -> list[dict[str, Any]]:
    return [
        {"op": "remove_group_address", "params": {"group_address": address}}
        for address in addresses
    ]


async def test_one_address_is_linked_again_from_the_result(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        (one, two), (first, second) = site.nodes, site.objects
        before = site.links()
        result = await _data(
            site.client, "project_remove_group_address", group_address="1/1/2"
        )
        assert result == {
            "status": "removed",
            "group_address_id": str(site.ids["1/1/2"]),
            "lost_links": _named(
                [
                    (one, first, "1/1/2", True),
                    (two, first, "1/1/2", True),
                    (one, second, "1/1/2", False),
                ],
                site.ids,
            ),
        }
        # The first object sends on the address it has left meanwhile.
        assert (one, first, "1/1/1", True) in site.links()

        await site.link_again(result["lost_links"])
        assert site.links() == before


async def test_several_addresses_are_linked_again_from_the_result(
    tmp_path: Path,
) -> None:
    async with _site(tmp_path) as site:
        before = site.links()
        # Whatever the order they are given in: the links come in the order they were made.
        result = await _data(
            site.client,
            "project_remove_group_addresses",
            group_addresses=["1/1/4", "1/1/3", "1/1/2", "1/1/1"],
        )
        assert result["removed_links"] == len(result["lost_links"]) == 6
        assert not site.links()
        (one, two), (first, second) = site.nodes, site.objects
        assert result["lost_links"] == _named(
            [
                (one, first, "1/1/1", False),
                (one, first, "1/1/2", True),
                (two, first, "1/1/1", False),
                (two, first, "1/1/2", True),
                (one, second, "1/1/2", False),
                (one, second, "1/1/3", True),
            ],
            site.ids,
        )
        await site.link_again(result["lost_links"])
        assert site.links() == before


async def test_an_address_without_links_is_removed_as_before(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        ga_id = site.ids["1/1/4"]
        for tool, args, expected in (
            (
                "project_remove_group_address",
                {"group_address_id": ga_id},
                {"status": "removed", "group_address_id": str(ga_id)},
            ),
            (
                "project_remove_group_addresses",
                {"group_address_ids": [ga_id]},
                {"removed_group_address_ids": [ga_id], "removed_links": 0},
            ),
        ):
            assert await _data(site.client, tool, **args) == expected
            await _data(site.client, "project_undo")
        done = await _data(site.client, "project_batch", operations=_batch("1/1/4"))
        assert done["results"][0]["result"] == {"group_address_id": ga_id}


async def test_the_preview_of_a_batch_names_the_same_links(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        before = site.links()
        # The second address loses a link the batch itself made.
        operations = [
            {
                "op": "link_com_object",
                "params": {
                    "node_id": site.nodes[1],
                    "com_object_ref_id": site.objects[1],
                    "group_address": "1/1/3",
                },
            },
            *_batch("1/1/2", "1/1/3", "1/1/4"),
        ]
        preview = await _data(
            site.client, "project_batch", operations=operations, dry_run=True
        )
        assert preview["valid"] and site.links() == before
        done = await _data(site.client, "project_batch", operations=operations)
        assert done["applied"]
        told = [row.get("lost_links") for row in preview["results"]]
        assert told == [row["result"].get("lost_links") for row in done["results"]]
        assert [len(links) if links else links for links in told] == [None, 3, 2, None]

        await site.link_again(link for links in told if links for link in links)
        await _data(
            site.client,
            "project_unlink_com_object",
            node_id=site.nodes[1],
            com_object_ref_id=site.objects[1],
            group_address="1/1/3",
        )
        assert site.links() == before


async def test_a_refused_removal_names_no_links(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        before, busy = site.links(), site.nodes[1]
        site.project.set_programming_guard(
            lambda node: "it is being programmed" if node in (None, busy) else None
        )
        for tool, args in (
            ("project_remove_group_address", {"group_address": "1/1/2"}),
            ("project_remove_group_addresses", {"group_addresses": ["1/1/2"]}),
        ):
            with pytest.raises(Exception, match="it is being programmed"):
                await site.client.call_tool(tool, args)
        assert site.links() == before


async def test_links_of_hidden_objects_are_named(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        before = site.links()
        for device in site.project.devices:
            device._cached_visible_cos = []  # pyright: ignore[reportPrivateUsage]
            assert not device.get_visible_com_objects()
        result = await _data(
            site.client, "project_remove_group_address", group_address="1/1/1"
        )
        assert {
            (link["node_id"], link["com_object_ref_id"])
            for link in result["lost_links"]
        } == {(node, site.objects[0]) for node in site.nodes}
        await site.link_again(result["lost_links"])
        assert site.links() == before


async def test_the_acknowledging_object_of_powerline_is_told(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        project = site.project
        pid = project._pid  # pyright: ignore[reportPrivateUsage]
        svc = project._svc  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        row = next(r for r in svc.devices(pid) if r.id == site.nodes[0])
        assert row.segment is not None
        medium = {"medium_type": "MT-1", "domain_address": 0x12}
        svc.set_fields(pid, [("segment", row.segment.id, medium)])
        pair = {
            "node_id": site.nodes[0],
            "com_object_ref_id": site.objects[0],
            "group_address": "1/1/1",
        }
        for enabled in (True, False):
            await _data(
                site.client,
                "project_set_com_object_acknowledgement",
                **pair,
                enabled=enabled,
            )
            result = await _data(
                site.client, "project_remove_group_address", group_address="1/1/1"
            )
            told = {
                link["node_id"]: link["acknowledges"] for link in result["lost_links"]
            }
            assert told[site.nodes[0]] is enabled
            await _data(site.client, "project_undo")


async def _group_id(client: Client, address: str) -> int:
    ranges = (await _data(client, "project_list_group_ranges"))["items"]
    return next(row["id"] for row in ranges if row["address"] == address)


async def test_a_group_tells_what_goes_with_it(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        # The groups below count too, and what a building function uses.
        await _data(
            site.client, "project_create_group_address", address="1/2/1", name="Used"
        )
        house = await _data(
            site.client, "project_create_space", space_type="Building", name="House"
        )
        function = await _data(
            site.client, "project_create_function", space_id=house["space_id"]
        )
        await _data(
            site.client,
            "project_add_function_group_address",
            function_id=function["function_id"],
            group_address="1/2/1",
        )
        # Home Assistant uses another one, which the preview on a copy has to know too.
        raw = next(
            ga.raw for ga in site.project.group_addresses if ga.address == "1/1/4"
        )
        site.project.integrations = (SendingIntegration(raw),)
        before, group = site.links(), await _group_id(site.client, "1")
        several = await _data(
            site.client,
            "project_remove_group_addresses",
            group_addresses=list(_ADDRESSES),
        )
        await _data(site.client, "project_undo")

        numbers = {
            "group_range_id": group,
            "removed_groups": 2,
            "removed_group_addresses": 5,
            "removed_links": 6,
            "used_elsewhere": 2,
            "lost_links": several["lost_links"],
        }
        operations = [{"op": "remove_group_range", "params": {"group_range_id": group}}]
        preview = await _data(
            site.client, "project_batch", operations=operations, dry_run=True
        )
        assert preview["valid"] and site.links() == before
        told = preview["results"][0]
        assert {key: told[key] for key in numbers if key != "group_range_id"} == {
            key: value for key, value in numbers.items() if key != "group_range_id"
        }
        done = await _data(site.client, "project_batch", operations=operations)
        assert done["results"][0]["result"] == numbers
        assert not site.links()
        await _data(site.client, "project_undo")
        assert site.links() == before

        result = await _data(
            site.client, "project_remove_group_range", group_range_id=group
        )
        assert result == {"status": "removed", **numbers}
        await site.link_again(result["lost_links"])
        assert site.links() == before


async def test_an_empty_group_loses_nothing(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        made = await _data(site.client, "project_create_group_range", name="Empty")
        group = made["group_range_id"]
        expected = {
            "group_range_id": group,
            "removed_groups": 0,
            "removed_group_addresses": 0,
            "removed_links": 0,
            "used_elsewhere": 0,
        }
        operations = [{"op": "remove_group_range", "params": {"group_range_id": group}}]
        done = await _data(site.client, "project_batch", operations=operations)
        assert done["results"][0]["result"] == expected
        again = await _data(site.client, "project_batch", operations=operations)
        assert not again["applied"]
        assert again["results"][0]["error"] == f"no group range with id {group}"


async def test_a_group_with_a_device_being_programmed_stays(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        before, busy = site.links(), site.nodes[1]
        group = await _group_id(site.client, "1")
        site.project.set_programming_guard(
            lambda node: "it is being programmed" if node in (None, busy) else None
        )
        with pytest.raises(Exception, match="it is being programmed"):
            await site.client.call_tool(
                "project_remove_group_range", {"group_range_id": group}
            )
        operations = [{"op": "remove_group_range", "params": {"group_range_id": group}}]
        done = await _data(site.client, "project_batch", operations=operations)
        assert not done["applied"]
        assert "it is being programmed" in done["results"][0]["error"]
        assert site.links() == before
