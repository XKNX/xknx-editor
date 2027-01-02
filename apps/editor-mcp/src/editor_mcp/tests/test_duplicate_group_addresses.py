"""No tool creates a group address that is in use a second time: the message names the group address
that has it, with its id, and nothing is changed. The dry run of project_batch says so before."""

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
)

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


def _create(address: str | None = None, name: str = "New") -> dict[str, Any]:
    params: dict[str, Any] = {"name": name}
    if address is not None:
        params["address"] = address
    return {"op": "create_group_address", "params": params}


def _remove(**params: Any) -> dict[str, Any]:
    return {"op": "remove_group_address", "params": params}


async def test_every_tool_names_the_group_address_that_has_the_address(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.5")
        listed = await _data(client, "project_list_com_objects", node_id=node_id)
        objects = [co["ref_id"] for co in listed["items"] if co["linkable"]]
        light = project.create_group_address("1/1/3", "Light")
        project.create_group_address("5/5/5", "Redo me")
        assert project.undo()
        cursor = project.cursor
        in_use = f"group address 1/1/3 is already in use by 'Light' (id {light})"
        pattern = in_use.replace("(", r"\(").replace(")", r"\)")
        for dpt in (None, "1.001"):
            await _error(
                client,
                "project_create_group_address",
                pattern,
                address="1/1/3",
                name="Blind",
                dpt=dpt,
            )
        # 1/1/1 and 1/1/2 are free, the third is not: none is created.
        await _error(
            client,
            "project_create_group_addresses_for_com_objects",
            pattern,
            node_id=node_id,
            com_object_ref_ids=objects[:3],
            start_address="1/1/1",
        )
        pair = {
            "source_node_id": node_id,
            "source_com_object_ref_id": objects[0],
            "target_node_id": node_id,
            "target_com_object_ref_id": objects[1],
            "address": "1/1/3",
            "name": "Pair",
        }
        linked = await _data(client, "project_link_com_objects", pairs=[pair])
        assert linked == {
            "linked": 0,
            "errors": [
                "Pair: " + S.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/3 Light")
            ],
            "already_linked": [],
            "address_in_use": [
                {"index": 0, "group_address_ids": [project.group_addresses[0].id]}
            ],
        }
        # In a batch, also after an operation that worked.
        batch = await _data(
            client, "project_batch", operations=[_create("1/1/1"), _create("1/1/3")]
        )
        assert batch["rolled_back"]
        assert [r["status"] for r in batch["results"]] == ["ok", "error"]
        assert batch["results"][1]["error"] == in_use
        # Nothing was changed, and what was undone can still be done again.
        assert project.cursor == cursor
        assert [ga.name for ga in project.group_addresses] == ["Light"]
        assert project.device_links() == []
        assert project.redo()


async def test_a_batch_that_goes_on_leaves_the_refused_one_out(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        batch = await _data(
            client,
            "project_batch",
            operations=[_create("1/1/1"), _create("1/1/1"), _create("1/1/2")],
            atomic=False,
        )
        assert [r["status"] for r in batch["results"]] == ["ok", "error", "ok"]
        assert {ga.address for ga in project.group_addresses} == {"1/1/1", "1/1/2"}


async def _dry_and_applied(client: Client, operations: list[Any]) -> list[bool]:
    """Which operations the dry run calls valid; applying them must come to the same."""
    dry = await _data(client, "project_batch", operations=operations, dry_run=True)
    valid = [r["valid"] for r in dry["results"]]
    assert dry["valid"] is all(valid)
    applied = await _data(client, "project_batch", operations=operations, atomic=False)
    assert [r["status"] == "ok" for r in applied["results"]] == valid
    return valid


async def test_the_dry_run_follows_the_operations_before(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        light = project.create_group_address("1/1/1", "Light")
        blind = project.create_group_address("1/1/2", "Blind")
        dry = await _data(
            client,
            "project_batch",
            operations=[_create("1/1/1"), _create("1/1/3"), _create("1/1/3")],
            dry_run=True,
        )
        assert [r.get("issue") for r in dry["results"]] == [
            f"group address 1/1/1 is already in use by 'Light' (id {light})",
            None,
            "group address 1/1/3 is already created by operation 1",
        ]
        assert len(project.group_addresses) == 2
        assert await _dry_and_applied(
            client,
            [
                _remove(group_address_id=light),
                _create("1/1/1"),
                _create("1/1/1"),
                _remove(group_address="1/1/2"),
                _create("1/1/2"),
                _create("1/1/4"),
                _remove(group_address="1/1/4"),
                _create("1/1/4"),
            ],
        ) == [True, True, False, True, True, True, True, True]
        assert blind not in {ga.id for ga in project.group_addresses}


async def test_removing_one_of_two_duplicates_does_not_free_the_address(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        first = project.create_group_address("1/1/1", "First")
        second = project.create_group_address("1/1/2", "Second")
        make_duplicate(project, second, first)
        assert await _dry_and_applied(
            client,
            [
                _remove(group_address_id=first),
                _create("1/1/1"),
                _remove(group_address_id=second),
                _create("1/1/1"),
            ],
        ) == [True, False, True, True]


async def test_the_dry_run_frees_only_what_a_removal_removes(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        light = project.create_group_address("1/1/1", "Light")
        for params in (
            {"group_address_id": light, "group_address": "1/1/1"},
            {"group_address": "1/1"},
            {"group_address_id": 999},
            {"group_address_id": "x"},
            {},
        ):
            operations = [_remove(**params), _create("1/1/1")]
            dry = await _data(
                client, "project_batch", operations=operations, dry_run=True
            )
            applied = await _data(
                client, "project_batch", operations=operations, atomic=False
            )
            assert not dry["results"][1]["valid"], params
            assert applied["results"][1]["status"] == "error", params
        # The id as a text is taken, as when the operation is applied.
        assert await _dry_and_applied(
            client, [_remove(group_address_id=str(light)), _create("1/1/1")]
        ) == [True, True]
        # Spaces around the address do not matter.
        assert await _dry_and_applied(
            client, [_remove(group_address=" 1/1/1"), _create("1/1/1")]
        ) == [True, True]


async def test_two_pairs_with_one_address_name_the_group_address(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.5")
        listed = await _data(client, "project_list_com_objects", node_id=node_id)
        objects = [co["ref_id"] for co in listed["items"] if co["linkable"]]
        linked = await _data(
            client,
            "project_link_com_objects",
            pairs=[
                {
                    "source_node_id": node_id,
                    "source_com_object_ref_id": objects[n],
                    "target_node_id": node_id,
                    "target_com_object_ref_id": objects[n + 1],
                    "address": "1/1/3",
                    "name": name,
                }
                for n, name in ((0, "A"), (2, "B"))
            ],
        )
        (made,) = project.group_addresses
        assert linked == {
            "linked": 1,
            "errors": ["B: " + S.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/3 A")],
            "already_linked": [],
            "address_in_use": [{"index": 1, "group_address_ids": [made.id]}],
        }


async def test_an_address_a_later_pair_gets_is_not_why_one_was_refused(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.5")
        listed = await _data(client, "project_list_com_objects", node_id=node_id)
        objects = [co["ref_id"] for co in listed["items"] if co["linkable"]]
        linked = await _data(
            client,
            "project_link_com_objects",
            pairs=[
                {
                    "source_node_id": node_id,
                    "source_com_object_ref_id": objects[0],
                    "target_node_id": node_id,
                    "target_com_object_ref_id": target,
                    "address": "1/1/3",
                }
                # An object cannot be linked to itself.
                for target in objects[:2]
            ],
        )
        assert linked["linked"] == len(linked["errors"]) == 1
        assert [ga.address for ga in project.group_addresses] == ["1/1/3"]
        assert "address_in_use" not in linked


async def test_shifting_group_addresses_beside_a_duplicate_works(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        ids = [
            (
                await _data(
                    client,
                    "project_create_group_address",
                    address=address,
                    name=name,
                )
            )["group_address_id"]
            for address, name in (
                ("1/1/1", "First"),
                ("1/1/2", "Second"),
                ("1/1/3", "Third"),
            )
        ]
        first, second, third = ids
        make_duplicate(project, second, first)
        shifted = await _data(
            client,
            "project_shift_group_addresses",
            group_address_ids=[third],
            offset=1,
        )
        assert shifted == {"changed": 1, "errors": []}
        assert (
            project.get_group_address(first).address
            == project.get_group_address(second).address
            == "1/1/1"
        )
        assert project.get_group_address(third).address == "1/1/4"


async def test_shifting_devices_beside_a_duplicate_works(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        first = await _device(client, "1.1.10")
        second = await _device(client, "1.1.20")
        third = await _device(client, "1.1.30")
        core: Any = project._svc  # pyright: ignore[reportPrivateUsage]
        pid = project._pid  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        core.set_fields(pid, [["device", second, {"address": 10}]])
        project._bump()  # pyright: ignore[reportPrivateUsage]
        shifted = await _data(
            client,
            "project_shift_individual_addresses",
            node_ids=[third],
            offset=5,
        )
        assert shifted == {"changed": 1, "errors": []}
        addresses = {d.node_id: d.individual_address for d in project.devices}
        assert addresses[first] == addresses[second] == "1.1.10"
        assert addresses[third] == "1.1.35"
