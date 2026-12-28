"""The long lists can be read in parts (``offset`` and ``limit``): put together, the parts are the
whole list, and ``total`` tells how much there is."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from xknxeditor.app.plugins.project.service import ProjectService

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_LISTS = (
    "project_list_group_addresses",
    "project_history",
    "find_potential_com_objects",
    "project_list_links",
    "project_link_graph",
    "project_health",
    "project_list_com_objects",
    "project_list_parameters",
)
# Those of a single device.
_OF_A_DEVICE = (
    "find_potential_com_objects",
    "project_list_com_objects",
    "project_list_parameters",
)


@dataclass
class _Site:
    client: Client
    project: ProjectService
    nodes: list[int]
    # When the first of the edits after the group addresses was made.
    since: str


@asynccontextmanager
async def _site(tmp_path: Path) -> AsyncGenerator[_Site]:
    """Three devices, each with its first objects linked to the same group addresses, which are
    created out of order, and more group addresses without a link."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0][
            "product_ref_id"
        ]
        nodes = [
            (await _data(client, "project_add_device", product_ref_id=product))[
                "node_id"
            ]
            for _ in range(3)
        ]
        for number in (12, 3, 7, 1, 10, 2, 5):
            await _data(
                client,
                "project_create_group_address",
                address=f"1/{number % 2}/{number}",
                name=f"{'Light' if number > 4 else 'Blind'} {number}",
            )
        since = (await _data(client, "project_history"))["items"][2]["timestamp"]
        objects = (await _data(client, "project_list_com_objects", node_id=nodes[0]))[
            "items"
        ]
        linkable = [o["ref_id"] for o in objects if o["linkable"]]
        for node_id in reversed(nodes):
            for ref_id, address in zip(
                linkable, ("1/1/7", "1/0/12", "1/0/2", "1/1/1"), strict=False
            ):
                await _data(
                    client,
                    "project_link_com_object",
                    node_id=node_id,
                    com_object_ref_id=ref_id,
                    group_address=address,
                )
        yield _Site(client, project, nodes, since)


def _filters(site: _Site) -> list[tuple[str, dict[str, Any]]]:
    """Each list with and without its filters."""
    return [
        ("project_list_group_addresses", {}),
        ("project_list_group_addresses", {"name_contains": "light", "compact": True}),
        ("project_list_group_addresses", {"group_range": "1/1"}),
        ("project_list_group_addresses", {"without_link": True}),
        ("project_history", {}),
        ("project_history", {"since": site.since}),
        ("find_potential_com_objects", {"node_id": site.nodes[0]}),
        ("project_list_links", {}),
        ("project_list_links", {"node_id": site.nodes[1]}),
        ("project_list_links", {"group_address": "1/1/7"}),
        ("project_link_graph", {}),
        ("project_link_graph", {"with_group_objects": True}),
        ("project_link_graph", {"node_id": site.nodes[1]}),
        ("project_health", {}),
        ("project_health", {"category": "group-address"}),
        ("project_health", {"severities": ["warning"], "include_hidden": False}),
        ("project_list_com_objects", {"node_id": site.nodes[0]}),
        ("project_list_com_objects", {"node_id": site.nodes[1], "linked_only": True}),
        (
            "project_list_com_objects",
            {"node_id": site.nodes[2], "search": "input", "compact": True},
        ),
        ("project_list_parameters", {"node_id": site.nodes[0]}),
        (
            "project_list_parameters",
            {"node_id": site.nodes[1], "search": "function", "compact": True},
        ),
        # The visible ones first, then the hidden ones.
        ("project_list_parameters", {"node_id": site.nodes[0], "include_hidden": True}),
    ]


async def test_the_parts_put_together_are_the_whole_list(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        cases = _filters(site)
        assert {tool for tool, _ in cases} == set(_LISTS)
        for tool, filters in cases:
            whole = await _data(site.client, tool, **filters)
            items = whole["items"]
            assert len(items) > 1, (tool, filters)
            assert whole["count"] == whole["total"] == len(items)
            for size in (1, 3) if len(items) < 50 else (len(items) // 3,):
                read: list[Any] = []
                while len(read) < len(items):
                    part = await _data(
                        site.client, tool, **filters, offset=len(read), limit=size
                    )
                    assert part["total"] == len(items), (tool, filters)
                    assert part["count"] == len(part["items"])
                    assert 0 < part["count"] <= size
                    read += part["items"]
                assert read == items, (tool, filters)


async def test_the_first_part_of_a_project_just_opened(tmp_path: Path) -> None:
    """Nothing has evaluated the devices yet, which can change the flags of the links."""
    async with _site(tmp_path) as site:
        for tool in ("project_list_links", "project_link_graph", "project_health"):
            await _data(site.client, "project_open", path=str(tmp_path / "p.xknx"))
            part = await _data(site.client, tool, limit=2)
            whole = await _data(site.client, tool)
            assert part["items"] == whole["items"][:2], tool
            assert part["total"] == whole["total"] > 2


async def test_an_offset_alone_reads_the_rest(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        for tool in _LISTS:
            args = {"node_id": site.nodes[0]} if tool in _OF_A_DEVICE else {}
            items = (await _data(site.client, tool, **args))["items"]
            rest = await _data(site.client, tool, **args, offset=1)
            assert rest["items"] == items[1:], tool
            assert (rest["count"], rest["total"]) == (len(items) - 1, len(items))
            # Behind the end there is nothing, but it still tells how much there is.
            behind = await _data(site.client, tool, **args, offset=len(items), limit=5)
            assert (behind["items"], behind["count"]) == ([], 0), tool
            assert behind["total"] == len(items)


@pytest.mark.parametrize("wrong", [{"offset": -1}, {"limit": 0}, {"limit": -3}])
async def test_a_wrong_part_is_refused(tmp_path: Path, wrong: dict[str, int]) -> None:
    async with _site(tmp_path) as site:
        for tool in (*_LISTS, "project_log"):
            args = {"node_id": site.nodes[0]} if tool in _OF_A_DEVICE else {}
            with pytest.raises(
                Exception, match="offset must be 0 or more and limit 1 or more"
            ):
                await site.client.call_tool(tool, {**args, **wrong})


async def test_the_groups_of_health_count_all_findings(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        whole = await _data(site.client, "project_health")
        part = await _data(site.client, "project_health", offset=2, limit=1)
        assert part["count"] == 1
        assert part["groups"] == whole["groups"]
        assert sum(group["count"] for group in part["groups"]) == part["total"]
        assert part["hidden_checks"] == whole["hidden_checks"]


async def test_not_found_is_complete_in_every_part(tmp_path: Path) -> None:
    async with _site(tmp_path) as site:
        for offset in (0, 1, 5):
            part = await _data(
                site.client,
                "project_list_group_addresses",
                group_addresses=["1/1/7", "9/0/1", "1/0/2"],
                group_address_ids=[99999],
                offset=offset,
                limit=1,
            )
            assert part["not_found"] == [99999, "9/0/1"]
            assert part["total"] == 2
            assert part["count"] == (1 if offset < 2 else 0)


async def test_a_hundred_group_addresses_stay_short(tmp_path: Path) -> None:
    """An AI tool can take in a part of 100: with long names, and marked and secured by their
    group."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        source = tmp_path / "addresses.csv"
        source.write_text(
            "".join(
                f"Ground floor living room ceiling light {i} status;1/{i >> 8}/{i & 255}\n"
                for i in range(1, 301)
            ),
            encoding="utf-8",
        )
        assert project.import_group_addresses(source)[0] == 300
        await _data(
            client,
            "project_set_group_range_written_by_another_program",
            written=True,
            group_range="1",
        )
        result = await client.call_tool(
            "project_list_group_addresses", {"offset": 100, "limit": 100}
        )
        assert (result.data["count"], result.data["total"]) == (100, 300)
        assert result.data["items"][0]["written_by_another_program_from"]
        assert len(json.dumps(result.data)) < 50_000


async def test_the_descriptions_tell_of_the_parts(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        for name in _LISTS:
            text = " ".join((tools[name].description or "").split())
            assert "in parts with" in text, name
            assert "An edit between two parts" in text, name
            assert "{items, count, total" in text, name
