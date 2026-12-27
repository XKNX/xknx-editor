"""Devices in a project whose areas or lines were all deleted: they go on no line."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def _product(client: Client, tmp_path: Path) -> str:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    return (await _data(client, "catalog_list_products"))["items"][0]["product_ref_id"]


async def _remove(client: Client, project: Any, kind: str) -> None:
    """Every area, or every line of the areas."""
    areas = project.get_areas()
    ids = (
        [area.id for area in areas]
        if kind == "area"
        else [line.id for area in areas for line in project.get_lines(area.id)]
    )
    for ident in ids:
        await _data(client, f"project_remove_{kind}", **{f"{kind}_id": ident})
    assert project.segment_choices() == []


@pytest.mark.parametrize("kind", ["area", "line"])
async def test_a_device_is_added_on_no_line(tmp_path: Path, kind: str) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        product = await _product(client, tmp_path)
        await _remove(client, project, kind)
        steps = len(project.history())

        added = await _data(client, "project_add_device", product_ref_id=product)

        node_id = added["node_id"]
        assert not added["individual_address"]
        assert node_id not in project.device_segments()
        assert len(project.history()) == steps + 1
        await _data(client, "project_undo")
        assert project.find_device_by_node_id(node_id) is None


async def test_a_device_is_added_to_a_room_and_in_a_batch(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        product = await _product(client, tmp_path)
        await _remove(client, project, "area")
        building = project.get_space_tree()[0].id
        room = (
            await _data(
                client,
                "project_create_space",
                space_type="Room",
                name="Hall",
                parent_id=building,
            )
        )["space_id"]

        in_room = await _data(
            client, "project_add_device", product_ref_id=product, space_id=room
        )
        batch = await _data(
            client,
            "project_batch",
            operations=[{"op": "add_device", "params": {"product_ref_id": product}}],
        )

        assert not in_room["individual_address"]
        assert not batch.get("rolled_back")
        assert len(project.devices) == 2
        assert project.device_segments() == {}


async def test_a_device_is_copied_on_no_line(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        product = await _product(client, tmp_path)
        await _remove(client, project, "area")
        source = (await _data(client, "project_add_device", product_ref_id=product))[
            "node_id"
        ]

        await _data(client, "project_copy_device", node_id=source)

        assert len(project.devices) == 2
        assert project.device_segments() == {}
