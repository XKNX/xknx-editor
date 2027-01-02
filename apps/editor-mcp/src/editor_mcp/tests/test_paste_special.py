"""project_paste_special: copies as a drop with Ctrl held makes them, with the options of the
Paste Special dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data

_needs_fixture = pytest.mark.skipif(
    not _FIXTURE.exists(), reason="knxprod fixture missing"
)


async def _error(client: Client, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool("project_paste_special", args)


@_needs_fixture
async def test_devices_are_copied_by_their_address(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node_id = (
            await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                name="Switch",
            )
        )["node_id"]
        address = (await _data(client, "project_get_device", node_id=node_id))[
            "individual_address"
        ]
        segment = project.device_segments()[node_id]

        pasted = await _data(
            client,
            "project_paste_special",
            kind="device",
            device_addresses=[address],
            target_kind="segment",
            target_id=segment,
            copies=2,
            links="keep",
        )

        assert len(pasted["created"]) == 2
        assert pasted["label"].startswith("Copied 'Switch' to ")
        assert len(project.devices) == 3
        await _data(client, "project_undo")
        assert len(project.devices) == 1
        await _error(
            client,
            "copies must be",
            kind="device",
            ids=[node_id],
            target_kind="segment",
            target_id=segment,
            copies=0,
        )
        await _error(
            client,
            "no group for the new group addresses",
            kind="device",
            ids=[node_id],
            target_kind="segment",
            target_id=segment,
            links="create_new",
        )


async def test_group_addresses_are_copied_by_their_printed_address(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(
            client, "project_create_group_address", address="1/1/1", name="Light"
        )
        group = project.get_group_range_tree()[0].children[0]

        pasted = await _data(
            client,
            "project_paste_special",
            kind="group_address",
            group_addresses=["1/1/1"],
            target_kind="group_range",
            target_id=group.id,
            allocation="start_with",
            start_with=20,
        )

        (copy,) = pasted["created"]
        info = project.get_group_address(copy)
        assert info is not None
        assert (info.address, info.name) == ("1/1/20", "Light")
        await _error(
            client,
            "pass ids",
            kind="group_address",
            target_kind="group_range",
            target_id=group.id,
        )
        # A main group holds none in three levels, as project_move_group_address says too.
        steps = len(project.history())
        await _error(
            client,
            "this group holds no group addresses",
            kind="group_address",
            group_addresses=["1/1/1"],
            target_kind="group_range",
            target_id=project.get_group_range_tree()[0].id,
        )
        assert len(project.history()) == steps


@pytest.mark.parametrize(
    ("kind", "target_kind", "place"),
    [
        ("function", "space", "space"),
        ("group_address", "group_range", "group range"),
        ("line", "area", "area"),
        ("segment", "line", "line"),
    ],
)
async def test_a_missing_target_is_named(
    tmp_path: Path, kind: str, target_kind: str, place: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        # Something of each kind with the id 1.
        await _data(client, "project_create_group_address", address="1/0/1")
        building = project.get_space_tree()[0].id
        room = await _data(
            client,
            "project_create_space",
            space_type="Room",
            name="Hall",
            parent_id=building,
        )
        await _data(
            client, "project_create_function", space_id=room["space_id"], name="Light"
        )
        steps = len(project.history())

        await _error(
            client,
            f"no {place} to paste into: pass its id",
            kind=kind,
            ids=[1],
            target_kind=target_kind,
        )

        assert len(project.history()) == steps


@_needs_fixture
async def test_pasting_a_device_into_a_line_is_refused_without_changing_anything(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node_id = (
            await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                name="Switch",
            )
        )["node_id"]
        area_id = project.get_areas()[0].id
        line_id = project.get_lines(area_id)[0].id
        steps = len(project.history())
        devices_before = len(project.devices)
        ranges_before = project.get_group_range_tree()

        await _error(
            client,
            r"segment.*space.*trade",
            kind="device",
            ids=[node_id],
            target_kind="line",
            target_id=line_id,
            links="create_new",
            new_group="9/1",
        )

        assert len(project.history()) == steps
        assert len(project.devices) == devices_before
        assert project.get_group_range_tree() == ranges_before


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("function", "pass target_kind space"),
        ("line", "pass target_kind area"),
    ],
)
async def test_pasting_function_or_line_into_a_line_is_refused(
    tmp_path: Path, kind: str, expected: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        building = project.get_space_tree()[0].id
        room = await _data(
            client,
            "project_create_space",
            space_type="Room",
            name="Hall",
            parent_id=building,
        )
        fn = await _data(
            client, "project_create_function", space_id=room["space_id"], name="Light"
        )
        area_2 = project.create_area(2, "Area 2")
        assert area_2 is not None
        area_1 = project.get_areas()[0].id
        line_id = project.create_line(area_1, 5, "Line 5")
        assert line_id is not None  # id 2 (also a space and an area id)
        source_id = fn["function_id"] if kind == "function" else line_id
        steps = len(project.history())
        ranges_before = project.get_group_range_tree()
        spaces_before = project.get_space_tree()
        lines_before = [
            (a.id, [ln.id for ln in project.get_lines(a.id)])
            for a in project.get_areas()
        ]

        await _error(
            client,
            expected,
            kind=kind,
            ids=[source_id],
            target_kind="line",
            target_id=line_id,
            links="create_new",
            new_group="9/1",
        )

        assert len(project.history()) == steps
        assert project.get_group_range_tree() == ranges_before
        assert project.get_space_tree() == spaces_before
        assert [
            (a.id, [ln.id for ln in project.get_lines(a.id)])
            for a in project.get_areas()
        ] == lines_before


@_needs_fixture
@pytest.mark.parametrize("target_kind", ["segment", "space", "trade"])
async def test_a_device_without_a_target_is_refused_and_changes_nothing(
    tmp_path: Path, target_kind: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        node_id = (
            await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                name="Switch",
            )
        )["node_id"]
        history = project.history()
        ranges = project.get_group_range_tree()

        for links in ({}, {"links": "create_new", "new_group": "9/1"}):
            await _error(
                client,
                f"no {target_kind} to paste into: pass its id",
                kind="device",
                ids=[node_id],
                target_kind=target_kind,
                **links,
            )

        assert project.history() == history
        assert [d.node_id for d in project.devices] == [node_id]
        assert project.get_group_range_tree() == ranges


async def test_a_copied_group_keeps_its_first_group_address(tmp_path: Path) -> None:
    """0/0/0 is no group address: the copy gets the next free number, not 0."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        for address in ("1/0/0", "1/0/1", *(f"0/{n}/1" for n in range(1, 7))):
            await _data(client, "project_create_group_address", address=address)
        zero, one = project.get_group_range_tree()
        source = one.children[0].id
        steps = len(project.history())

        done = await _data(
            client,
            "project_paste_special",
            kind="group_range",
            ids=[source],
            target_kind="group_range",
            target_id=zero.id,
        )

        assert done["not_copied"] == []
        assert len(project.history()) == steps + 1
        addresses = {ga.address for ga in project.group_addresses}
        assert {"0/7/0", "0/7/1"} < addresses

        # Now only 0/0 is free.
        await _error(
            client,
            "Group address 1/0/0 would become 0/0/0",
            kind="group_range",
            ids=[source],
            target_kind="group_range",
            target_id=zero.id,
        )
        assert len(project.history()) == steps + 1
        assert {ga.address for ga in project.group_addresses} == addresses
