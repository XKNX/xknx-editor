"""How the MCP tools find a main or middle group by its id or its printed number."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    with_tunnels,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle

_LIST = "project_list_group_addresses"
_MARK = "project_set_group_range_written_by_another_program"
_BUS_INTERFACE = "project_preview_bus_interface_group_addresses"


async def _refused(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


@pytest.mark.parametrize("empty", ["", " ", "/*"])
async def test_an_empty_number_picks_no_group_of_the_free_style(
    tmp_path: Path, empty: str
) -> None:
    """The groups of the Free style have no number, so an empty text fits every one of them."""
    mcp, project = _build(tmp_path)
    project.new(tmp_path / "p.xknx", group_address_style=GroupAddressStyle.FREE)
    group = project.create_free_group_range(None, "Light", 1, 100)
    project.create_group_address("50", "Lamp")
    cursor = project.cursor
    async with Client(mcp) as client:
        await _refused(client, _LIST, "group_range_id", group_range=empty)
        await _refused(client, _MARK, "group_range_id", group_range=empty, written=True)
        await _refused(
            client,
            "project_preview_function",
            "group_range_id",
            name="Lamp",
            space_id=project.get_space_tree()[0].id,
            group_range=empty,
            objects=[{"node_id": 1, "com_object_ref_id": "x"}],
        )
        assert project.cursor == cursor
        # Its id still names it.
        listed = await _data(client, _LIST, group_range_id=group)
        assert [g["name"] for g in listed["items"]] == ["Lamp"]
        marked = await _data(client, _MARK, group_range_id=group, written=True)
        assert (marked["id"], marked["written_by_another_program"]) == (group, True)


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_bus_interface_gets_no_group_for_an_empty_number(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    mcp, project = _build(tmp_path)
    project.new(tmp_path / "p.xknx", group_address_style=GroupAddressStyle.FREE)
    group = project.create_free_group_range(None, "Light", 1, 100)
    lamp = project.create_group_address("50", "Lamp")
    async with Client(mcp) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        (product, *_) = (await _data(client, "catalog_list_products"))["items"]
        device = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        tunnel = {
            "node_id": device["node_id"],
            "interface": "BI-1",
            "action": "add",
        }
        await _refused(
            client, _BUS_INTERFACE, "group_range_id", **tunnel, group_ranges=[""]
        )
        named = await _data(client, _BUS_INTERFACE, **tunnel, group_range_ids=[group])
        assert named["group_address_ids"] == [lamp]
        await _refused(
            client,
            _BUS_INTERFACE,
            "no group range with id 999",
            **tunnel,
            group_range_ids=[999],
        )
