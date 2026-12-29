"""A device whose product was deleted from the catalog: over MCP it can be edited as in the
window's trees, and everything else is refused with the reason."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _build, _data
from editor_mcp.tests.structure_support import _device, _error, _needs_fixture
from xknxeditor.app.plugins.project.messages import S

pytestmark = _needs_fixture

_ADDRESS = "1.1.1"
_REASON = "product data of this device is missing"


async def _lost_product(client: Client, project: Any, path: Path) -> dict[str, int]:
    """A project with the linked device 1.1.1 in a room, its product then deleted: the ids of the
    device, the room, a trade, the segment of a second line and the device's link."""
    await _data(client, "project_new", path=str(path / "p.xknx"))
    node = await _device(client)
    rooms = await _data(
        client,
        "project_create_space",
        space_type="Room",
        parent_id=project.get_space_tree()[0].id,
        name="Hall",
    )
    room = rooms["space_id"]
    assert project.set_device_space(node, room) is None
    trade = project.create_trade(None, "Light")
    area = next(a.id for a in project.get_areas() if a.area_number == 1)
    line = project.find_line(project.create_line(area, 2))
    objects = await _data(client, "project_list_com_objects", node_id=node)
    ref = next(o["ref_id"] for o in objects["items"] if o["linkable"])
    await _data(client, "project_create_group_address", address="1/2/3")
    link = await _data(
        client,
        "project_link_com_object",
        node_id=node,
        com_object_ref_id=ref,
        group_address="1/2/3",
    )
    product = (await _data(client, "catalog_list_products"))["items"][0]
    await _data(
        client, "catalog_delete_product", product_ref_id=product["product_ref_id"]
    )
    assert project.devices == []
    assert [d.individual_address for d in project.unloaded_devices] == [_ADDRESS]
    return {
        "node": node,
        "room": room,
        "trade": trade,
        "segment": line.main_segment_id,
        "link": link["link_id"],
    }


def _state(project: Any) -> tuple[Any, ...]:
    """Where the device is and what it is linked to."""
    return (
        project.unloaded_devices,
        project.device_segments(),
        [(n.device_id, n.group_address_id) for n in project.device_links()],
        project.get_space_tree(),
        project.get_trade_tree(),
    )


def _given(ids: dict[str, int], by: str) -> dict[str, Any]:
    return {"node_id": ids["node"]} if by == "id" else {"device_address": _ADDRESS}


async def _edit(
    client: Client, ids: dict[str, int], name: str, by: str, how: str
) -> Any:
    """What the tool, or the op of project_batch, ``name`` returns for the device."""
    more = {
        "move_device_to_segment": {"segment_id": ids["segment"]},
        "set_device_space": {"space_id": None},
        "set_trade_device": {"trade_id": ids["trade"]},
    }.get(name, {})
    params = {**_given(ids, by), **more}
    if how == "tool":
        return await _data(client, f"project_{name}", **params)
    operations = [{"op": name, "params": params}]
    tried = await _data(client, "project_batch", operations=operations, dry_run=True)
    assert [r["valid"] for r in tried["results"]] == [True], tried
    made = await _data(client, "project_batch", operations=operations, dry_run=False)
    assert [r["status"] for r in made["results"]] == ["ok"], made
    return made["results"][0]


def _address(project: Any) -> str | None:
    (device,) = project.unloaded_devices
    return device.individual_address or None


@pytest.mark.parametrize("by", ["id", "address"])
@pytest.mark.parametrize(
    ("name", "how"),
    [
        *itertools.product(
            (
                "remove_device",
                "move_device_to_segment",
                "park_device",
                "unlink_device",
                "set_device_space",
            ),
            ("tool", "batch"),
        ),
        # project_batch has no operations for trades.
        ("set_trade_device", "tool"),
    ],
)
async def test_what_the_trees_offer_is_one_undo_step(
    tmp_path: Path, name: str, how: str, by: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _lost_product(client, project, tmp_path)
        before, steps = _state(project), len(project.history())

        await _edit(client, ids, name, by, how)

        assert len(project.history()) == steps + 1
        node = ids["node"]
        if name == "remove_device":
            assert project.unloaded_devices == [] and project.device_links() == []
        elif name == "move_device_to_segment":
            assert project.device_segments()[node] == ids["segment"]
            assert _address(project) == "1.2.1"
        elif name == "park_device":
            assert project.device_segments() == before[1]
            assert _address(project) is None
        elif name == "unlink_device":
            assert node not in project.device_segments()
            assert _address(project) is None
        elif name == "set_device_space":
            assert project.find_space(ids["room"]).devices == []
        else:
            assert [d.device.id for d in project.find_trade(ids["trade"]).devices] == [
                node
            ]
        if name != "remove_device":
            assert _state(project)[2] == before[2]

        await _data(client, "project_undo")
        assert _state(project) == before


async def test_parking_and_unlinking_return_the_device(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _lost_product(client, project, tmp_path)
        (device,) = project.unloaded_devices
        place = {
            "node_id": ids["node"],
            "name": device.name,
            "individual_address": None,
            "description": "",
        }
        parked = await _data(client, "project_park_device", node_id=ids["node"])
        segment = project.device_segments()[ids["node"]]
        assert parked == {**place, "segment_id": segment, "line": "1.1"}
        unlinked = await _data(client, "project_unlink_device", node_id=ids["node"])
        assert unlinked == {**place, "segment_id": None}


async def test_a_device_with_its_product_is_parked_and_unlinked_in_a_batch(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        steps = len(project.history())
        for op, line in (("park_device", "1.1"), ("unlink_device", None)):
            made = await _data(
                client,
                "project_batch",
                operations=[{"op": op, "params": {"node_id": node}}],
                dry_run=False,
            )
            assert made["results"][0]["status"] == "ok", made
            assert project.device_lines().get(node) == line
        assert len(project.history()) == steps + 2
        assert not project.find_device_by_node_id(node).individual_address


async def test_its_link_is_removed_by_id(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _lost_product(client, project, tmp_path)
        before = _state(project)
        listed = await _data(
            client, "project_get_ga_assignments", group_address="1/2/3"
        )
        assert [link["id"] for link in listed["items"]] == [ids["link"]]
        for tool, args in (
            ("project_unlink_com_object", {"assignment_id": ids["link"]}),
            ("project_unlink_com_objects", {"assignment_ids": [ids["link"]]}),
        ):
            await _data(client, tool, **args)
            assert project.device_links() == []
            await _data(client, "project_undo")
            assert _state(project) == before


_OBJECT = {"com_object_ref_id": "O-1"}
_GROUP = {"group_address": "1/2/3"}
_FLAG = {"flag": "write", "value": True}


@pytest.mark.parametrize("by", ["id", "address"])
async def test_the_rest_is_refused_with_the_reason(tmp_path: Path, by: str) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _lost_product(client, project, tmp_path)
        before, steps = _state(project), len(project.history())
        given = _given(ids, by)
        several = {
            f"{k}s" if k == "node_id" else "device_addresses": [v]
            for k, v in given.items()
        }

        for name, args in {
            "set_parameter": {"parameter_ref_id": "P-1", "value": "1"},
            "set_com_object_flag": {**_OBJECT, **_FLAG},
            "set_com_objects_flag": {"com_object_ref_ids": ["O-1"], **_FLAG},
            "link_com_object": {**_OBJECT, **_GROUP},
            "set_com_object_sending": {**_OBJECT, **_GROUP},
            "unlink_com_object": {**_OBJECT, **_GROUP},
            "rename_device": {"name": "New"},
            "set_individual_address": {"address": "1.1.9"},
            "set_serial_number": {"serial_number": "0083:7AA2039C"},
            "set_secure_commissioning": {"activated": False},
            "assign_additional_addresses": {},
            "get_bus_interfaces": {},
            "list_parameters": {},
            "copy_device": {},
        }.items():
            await _error(client, f"project_{name}", _REASON, **given, **args)
        await _error(
            client, "project_shift_individual_addresses", _REASON, offset=1, **several
        )
        await _error(
            client, "connection_program_device", _REASON, scope="FULL", **given
        )

        for op, params in (
            ("set_parameter", {"parameter_ref_id": "P-1", "value": "1"}),
            ("set_com_object_flag", {**_OBJECT, **_FLAG}),
            ("link_com_object", {**_OBJECT, **_GROUP}),
            ("rename_device", {"name": "New"}),
            ("set_individual_address", {"address": "1.1.9"}),
        ):
            made = await _data(
                client,
                "project_batch",
                operations=[{"op": op, "params": {**given, **params}}],
                dry_run=False,
            )
            error = made["results"][0]["error"]
            assert error == f"device {ids['node']}: {S.DEVICE_PRODUCT_DATA_MISSING}"

        assert _state(project) == before and len(project.history()) == steps


async def test_a_device_that_does_not_exist_is_still_none(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _lost_product(client, project, tmp_path)
        for tool in ("project_remove_device", "project_park_device"):
            await _error(client, tool, "no device with node_id", node_id=9999)
            await _error(
                client, tool, "no device with individual", device_address="9.9.9"
            )
        # On no line it has no address any more.
        project.unlink_device(ids["node"])
        await _error(
            client,
            "project_remove_device",
            "no device with individual",
            device_address=_ADDRESS,
        )


async def test_a_device_being_programmed_is_refused(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _lost_product(client, project, tmp_path)
        before = _state(project)
        project.set_programming_guard(lambda _node: "busy")
        for name in ("remove_device", "park_device", "unlink_device"):
            await _error(client, f"project_{name}", "busy", node_id=ids["node"])
        assert _state(project) == before
