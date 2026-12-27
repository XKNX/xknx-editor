"""Group and individual addresses that do not exist are refused by every tool that takes one, also
in project_batch and its dry run; Health's findings on what is in a project all the same."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _error, _server
from editor_mcp.tests.server_support import _FIXTURE, _data
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.tests.duplicate_group_addresses_support import (
    make_duplicate,
    make_group_address,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_NO_GROUP_ADDRESS = ["32/0/1", "-1/0/1", "0/0/0", "1/0/300", "1/8/1"]
_NO_INDIVIDUAL_ADDRESS = ["1.1.300", "1.1.256", "1.1.-5", "16.1.1", "1.1"]


async def _objects(client: Client, node_id: int) -> list[str]:
    listed = await _data(client, "project_list_com_objects", node_id=node_id)
    return [co["ref_id"] for co in listed["items"] if co["linkable"]]


async def test_no_tool_creates_an_invalid_group_address(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.5")
        objects = await _objects(client, node_id)
        for address in _NO_GROUP_ADDRESS:
            refusal = f"'{address}' is not a group address"
            await _error(
                client,
                "project_create_group_address",
                f"could not create group address '{address}'",
                address=address,
            )
            await _error(
                client,
                "project_create_group_addresses_for_com_objects",
                refusal,
                node_id=node_id,
                com_object_ref_ids=objects[:2],
                start_address=address,
            )
            pair = {
                "source_node_id": node_id,
                "source_com_object_ref_id": objects[0],
                "target_node_id": node_id,
                "target_com_object_ref_id": objects[1],
                "address": address,
            }
            await _error(client, "project_link_com_objects", refusal, pairs=[pair])
            operations = [
                {"op": "create_group_address", "params": {"address": address}}
            ]
            dry_run = await _data(
                client, "project_batch", operations=operations, dry_run=True
            )
            assert not dry_run["valid"]
            assert refusal in dry_run["results"][0]["issue"]
            applied = await _data(client, "project_batch", operations=operations)
            assert applied["rolled_back"] and applied["failed"] == 1
            assert refusal in applied["results"][0]["error"]
        assert project.group_addresses == []


@pytest.mark.parametrize(
    ("style", "valid", "invalid"),
    [
        (GroupAddressStyle.THREE_LEVEL, ["1/1/1", "31/7/255"], ["1/1", "4609"]),
        (GroupAddressStyle.TWO_LEVEL, ["1/1", "31/2047"], ["1/2048", "1/1/1"]),
        (GroupAddressStyle.FREE, ["1", "65535"], ["65536", "0", "1/1/1"]),
    ],
)
async def test_group_addresses_of_every_style(
    tmp_path: Path, style: GroupAddressStyle, valid: list[str], invalid: list[str]
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "p.xknx"),
            group_address_style=style.value,
        )
        operations = [
            {"op": "create_group_address", "params": {"address": address}}
            for address in (*valid, *invalid)
        ]
        # An address is a text.
        operations.append({"op": "create_group_address", "params": {"address": 4609}})
        # Without one, the next free one is taken.
        operations.append({"op": "create_group_address", "params": {}})
        dry_run = await _data(
            client, "project_batch", operations=operations, dry_run=True
        )
        expected = [True] * len(valid) + [False] * (len(invalid) + 1) + [True]
        assert [r["valid"] for r in dry_run["results"]] == expected
        applied = await _data(
            client, "project_batch", operations=operations, atomic=False
        )
        assert [r["status"] == "ok" for r in applied["results"]] == expected
        assert set(valid) < {ga.address for ga in project.group_addresses}


async def test_no_tool_sets_an_invalid_individual_address(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.7")

        def _operations(address: str) -> list[dict[str, Any]]:
            params = {"node_id": node_id, "address": address}
            return [{"op": "set_individual_address", "params": params}]

        def _address() -> str:
            return project.find_device_by_node_id(node_id).individual_address

        for address in _NO_INDIVIDUAL_ADDRESS:
            dry_run = await _data(
                client, "project_batch", operations=_operations(address), dry_run=True
            )
            assert not dry_run["valid"]
            issue = dry_run["results"][0]["issue"]
            assert f"'{address}' is not an individual address" in issue
            applied = await _data(
                client, "project_batch", operations=_operations(address), atomic=False
            )
            assert applied["results"][0]["error"] == issue
            assert _address() == "1.1.7"
            await _error(
                client,
                "project_set_individual_address",
                f"'{address}' is not an individual address",
                node_id=node_id,
                address=address,
            )
            assert _address() == "1.1.7"
        dry_run = await _data(
            client, "project_batch", operations=_operations("1.1.255"), dry_run=True
        )
        assert dry_run["valid"]
        await _data(client, "project_batch", operations=_operations("1.1.255"))
        assert _address() == "1.1.255"


async def test_a_refused_individual_address_gives_the_reason(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.7")
        other = await _device(client, "1.1.8")
        await _data(client, "project_rename_device", node_id=other, name="Dimmer")
        for address, reason in (
            ("1.1.8", "1.1.8  Dimmer is already in use"),
            ("1.7.3", "no line 1.7"),
        ):
            await _error(
                client,
                "project_set_individual_address",
                reason,
                node_id=node_id,
                address=address,
            )
        device = project.find_device_by_node_id(node_id)
        assert device is not None and device.individual_address == "1.1.7"


async def test_an_individual_address_is_stored_in_its_normal_form(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.7")
        # The last two are the address the device has by then.
        for typed, stored in (
            ("1.1.05", "1.1.5"),
            (" 1.1.6", "1.1.6"),
            ("1.1.06", "1.1.6"),
            ("1.1.6", "1.1.6"),
        ):
            before = project.cursor
            result = await _data(
                client, "project_set_individual_address", node_id=node_id, address=typed
            )
            assert result["individual_address"] == stored
            assert project.find_device_by_node_id(node_id).individual_address == stored
            if project.cursor != before:
                await _data(client, "project_undo")
            params = {"node_id": node_id, "address": typed}
            applied = await _data(
                client,
                "project_batch",
                operations=[{"op": "set_individual_address", "params": params}],
            )
            assert applied["results"][0]["result"] == {
                "node_id": node_id,
                "address": stored,
            }
            assert project.find_device_by_node_id(node_id).individual_address == stored


async def test_a_shift_onto_an_additional_address_changes_nothing(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        first = await _device(client, "1.1.10")
        second = await _device(client, "1.1.11")
        interface = await _device(client, "1.1.50")
        await _data(
            client,
            "project_set_additional_address",
            node_id=interface,
            index=1,
            address="1.1.20",
        )
        before = project.history()
        # The second device is moved first, then the first one is refused.
        result = await _data(
            client,
            "project_shift_individual_addresses",
            node_ids=[first, second],
            offset=10,
        )
        reason = S.TOPOLOGY_ADDRESS_IN_USE.format(address="1.1.20")
        assert result == {"changed": 0, "errors": [reason]}
        assert project.history() == before
        addresses = [
            project.find_device_by_node_id(n).individual_address
            for n in (first, second)
        ]
        assert addresses == ["1.1.10", "1.1.11"]


async def test_objects_after_the_last_group_address_are_named(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.5")
        objects = await _objects(client, node_id)
        created = await _data(
            client,
            "project_create_group_addresses_for_com_objects",
            node_id=node_id,
            com_object_ref_ids=objects[:3],
            start_address="31/7/254",
        )
        assert created["created"] == len(created["group_address_ids"]) == 2
        (refused,) = created["refused"]
        assert refused["com_object_ref_id"] in objects[:3]
        assert refused["reason"] == S.GA_CREATE_NONE_FREE
        assert {ga.address for ga in project.group_addresses} == {
            "31/7/254",
            "31/7/255",
        }


async def test_health_names_duplicates_invalid_addresses_and_wrong_sizes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.5")
        listed = await _data(client, "project_list_com_objects", node_id=node_id)
        one_bit = next(
            co
            for co in listed["items"]
            if co["linkable"] and co["object_size"] == "1 Bit"
        )
        ids: dict[str, int] = {}
        for name, address, dpt in (
            ("Switch", "1/1/1", "1.001"),
            ("Dim", "1/1/2", "3.007"),
            ("First", "1/1/3", "1.001"),
            ("Second", "1/1/4", "1.001"),
        ):
            created = await _data(
                client,
                "project_create_group_address",
                address=address,
                name=name,
                dpt=dpt,
            )
            ids[name] = created["group_address_id"]
        # What an earlier version of the editor, or another program, may have written.
        ids["Beyond"] = make_group_address(project, 65537, "Beyond")
        make_duplicate(project, ids["Second"], ids["First"])
        for name in ("Switch", "Dim"):
            await _data(
                client,
                "project_link_com_object",
                node_id=node_id,
                com_object_ref_id=one_bit["ref_id"],
                group_address_id=ids[name],
            )

        async def _items(check: str) -> list[dict[str, Any]]:
            return (await _data(client, "project_health", checks=[check]))["items"]

        (size,) = await _items("size_mismatch")
        assert size["severity"] == "error"
        assert (size["device_node_id"], size["ga_id"]) == (node_id, ids["Dim"])
        duplicates = await _items("duplicate_group_address")
        assert {i["ga_id"] for i in duplicates} == {ids["First"], ids["Second"]}
        (invalid,) = await _items("invalid_group_address")
        assert invalid["ga_id"] == ids["Beyond"]
        assert await _items("invalid_address") == []


async def test_objects_that_cannot_be_linked_are_named_with_the_reason(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.5")
        listed = await _data(client, "project_list_com_objects", node_id=node_id)
        objects = [co for co in listed["items"] if co["linkable"]][:3]

        async def create() -> dict[str, Any]:
            return await _data(
                client,
                "project_create_group_addresses_for_com_objects",
                node_id=node_id,
                com_object_ref_ids=[co["ref_id"] for co in objects],
                start_address="1/1/1",
            )

        def refused(*left_out: dict[str, Any], reason: str) -> list[dict[str, Any]]:
            return [
                {
                    "com_object_ref_id": co["ref_id"],
                    "number": co["number"],
                    "name": co["name"],
                    "reason": reason,
                }
                for co in left_out
            ]

        cursor = project.cursor
        # All are refused: nothing changed, and there is nothing to undo.
        project.set_programming_guard(lambda _node: "busy")
        assert await create() == {
            "created": 0,
            "group_address_ids": [],
            "refused": refused(*objects, reason="busy"),
        }
        assert (project.cursor, project.group_addresses) == (cursor, [])

        project.set_programming_guard(lambda _node: None)
        project.com_object_requires_security = lambda db_id: db_id == first["db_id"]
        first = objects[0]
        created = await create()
        assert created["created"] == 2
        assert created["refused"] == refused(first, reason=S.GA_SECURE_REQUIRED)
        assert [ga.address for ga in project.group_addresses] == ["1/1/1", "1/1/2"]
        assert project.undo()
        assert (project.cursor, project.group_addresses) == (cursor, [])
