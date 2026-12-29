"""Flags, priority and links of several group objects are changed in one undo step, all of them or
none, as those of the checked ones in the Group Objects tab are."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _error, _server
from editor_mcp.tests.server_support import _FIXTURE, _data

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def _objects(client: Client, node_id: int) -> list[dict[str, Any]]:
    result = await _data(client, "project_list_com_objects", node_id=node_id)
    return [item for item in result["items"] if item["linkable"]]


def _links(project: Any) -> list[int]:
    return [
        link.id
        for co in project.devices[0].com_objects
        if co.db_id is not None
        for link in project.get_links_for_com_object(co.db_id)
    ]


async def test_flags_and_priority(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        before = await _objects(client, node)
        refs = [co["ref_id"] for co in before]
        steps = len(project.history())
        flagged = await _data(
            client,
            "project_set_com_objects_flag",
            node_id=node,
            com_object_ref_ids=refs,
            flag="read",
            value=True,
        )
        changed = sum(not co["flags"]["read"] for co in before)
        assert flagged == {"node_id": node, "changed": changed, "locked": 0}
        assert all(co["flags"]["read"] for co in await _objects(client, node))
        for priority, shown in (("High", "High"), ("", "Low")):
            result = await _data(
                client,
                "project_set_com_objects_priority",
                node_id=node,
                com_object_ref_ids=refs,
                priority=priority,
            )
            assert result == {"node_id": node, "changed": len(refs)}
            objects = await _objects(client, node)
            assert {co["priority"] for co in objects} == {shown}
        assert len(project.history()) == steps + 3
        for _ in range(3):
            assert (await _data(client, "project_undo"))["undone"]
        assert await _objects(client, node) == before


async def test_links_by_their_objects_or_ids(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        refs = [co["ref_id"] for co in await _objects(client, node)][:3]
        for ref, address in (
            (refs[0], "1/1/1"),
            (refs[0], "1/1/2"),
            (refs[2], "1/1/2"),
        ):
            if not project.group_address_ids(address):
                await _data(client, "project_create_group_address", address=address)
            await _data(
                client,
                "project_link_com_object",
                node_id=node,
                com_object_ref_id=ref,
                group_address=address,
            )
        links = _links(project)
        assert len(links) == 3
        steps = len(project.history())
        tool = "project_unlink_com_objects"
        by_object = {"com_object_ref_ids": refs[:2], "node_id": node}
        removed = (await _data(client, tool, **by_object))["removed_assignment_ids"]
        assert len(removed) == 2
        assert _links(project) == [link for link in links if link not in removed]
        assert (await _data(client, "project_undo"))["undone"]
        await _data(client, tool, assignment_ids=[*links, links[0]])
        assert not project.device_links()
        assert len(project.history()) == steps + 1
        # Without links there is nothing to do.
        assert await _data(client, tool, **by_object) == {"removed_assignment_ids": []}
        assert len(project.history()) == steps + 1


async def test_what_cannot_be_done_is_told_and_changes_nothing(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        refs = [co["ref_id"] for co in await _objects(client, node)]
        flag, priority = (
            "project_set_com_objects_flag",
            "project_set_com_objects_priority",
        )
        unlink = "project_unlink_com_objects"
        on: dict[str, Any] = {"node_id": node, "flag": "read", "value": True}
        history = project.history()
        await _error(client, flag, "nope", com_object_ref_ids=[refs[0], "nope"], **on)
        await _error(client, flag, "com_object_ref_ids", com_object_ref_ids=[], **on)
        await _error(client, unlink, "pass assignment_ids", assignment_ids=[])
        await _error(client, unlink, "pass assignment_ids, or")
        await _error(
            client, unlink, "pass assignment_ids, or", assignment_ids=[1], node_id=node
        )
        await _error(client, unlink, "no link with id", assignment_ids=[9999])
        project.set_programming_guard(lambda _node: "busy", lambda _reason: None)
        await _error(client, flag, "^busy$", com_object_ref_ids=refs, **on)
        await _error(
            client,
            priority,
            "^busy$",
            node_id=node,
            com_object_ref_ids=refs,
            priority="High",
        )
        assert project.history() == history


async def test_locked_flag_is_refused(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node = await _device(client)
        device = project.find_device_by_node_id(node)
        assert device is not None
        co = next(c for c in device.com_objects if c.db_id is not None)
        ref = co.id
        present_read = co.flags.read
        present_write = co.flags.write
        co.flags.read_locked = True
        steps = len(project.history())

        await _error(
            client,
            "project_set_com_object_flag",
            f"flag 'read' of com-object {ref!r} is locked by the product",
            node_id=node,
            com_object_ref_id=ref,
            flag="read",
            value=not present_read,
        )
        device = project.find_device_by_node_id(node)
        assert device is not None
        live_co = device.find_com_object(ref)
        assert live_co is not None and live_co.flags.read is present_read
        assert len(project.history()) == steps

        same = await _data(
            client,
            "project_set_com_object_flag",
            node_id=node,
            com_object_ref_id=ref,
            flag="read",
            value=present_read,
        )
        assert same["flags"]["read"] is present_read

        steps = len(project.history())
        changed = await _data(
            client,
            "project_set_com_object_flag",
            node_id=node,
            com_object_ref_id=ref,
            flag="write",
            value=not present_write,
        )
        assert changed["flags"]["write"] is (not present_write)
        assert len(project.history()) == steps + 1

        device = project.find_device_by_node_id(node)
        assert device is not None
        live_co = device.find_com_object(ref)
        assert live_co is not None
        live_co.flags.read_locked = True
        steps = len(project.history())

        batch_err = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_com_object_flag",
                    "params": {
                        "node_id": node,
                        "com_object_ref_id": ref,
                        "flag": "read",
                        "value": not present_read,
                    },
                }
            ],
        )
        assert batch_err["results"][0]["status"] == "error"
        assert (
            f"flag 'read' of com-object {ref!r} is locked by the product"
            in batch_err["results"][0]["error"]
        )
        device = project.find_device_by_node_id(node)
        assert device is not None
        live_co = device.find_com_object(ref)
        assert live_co is not None and live_co.flags.read is present_read
        assert len(project.history()) == steps

        batch_same = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_com_object_flag",
                    "params": {
                        "node_id": node,
                        "com_object_ref_id": ref,
                        "flag": "read",
                        "value": present_read,
                    },
                }
            ],
        )
        assert batch_same["results"][0]["status"] == "ok"

        batch_other = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_com_object_flag",
                    "params": {
                        "node_id": node,
                        "com_object_ref_id": ref,
                        "flag": "write",
                        "value": present_write,
                    },
                }
            ],
        )
        assert batch_other["results"][0]["status"] == "ok"
        device = project.find_device_by_node_id(node)
        assert device is not None
        live_co = device.find_com_object(ref)
        assert live_co is not None and live_co.flags.write is present_write
        assert len(project.history()) == steps + 1
