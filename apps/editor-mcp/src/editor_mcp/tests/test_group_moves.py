"""Group addresses and middle groups move as their "Move to" does."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _build, _data


async def test_group_address_and_middle_group_move(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        for address, name in (("1/1/5", "Light"), ("2/1/5", "Other")):
            await _data(
                client, "project_create_group_address", address=address, name=name
            )
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        by_address = {r["address"]: r["id"] for r in ranges}
        moved = await _data(
            client,
            "project_move_group_address",
            group_address="1/1/5",
            group_range_id=by_address["2/1"],
        )
        assert moved["address"] == "2/1/0"
        group = await _data(
            client,
            "project_move_group_range",
            group_range_id=by_address["1/1"],
            parent_id=by_address["2"],
        )
        assert group["address"] == "2/0"
        # A main group holds no group addresses in the three-level style.
        with pytest.raises(Exception, match="holds no group addresses"):
            await client.call_tool(
                "project_move_group_address",
                {"group_address": "2/1/0", "group_range_id": by_address["2"]},
            )
        await _data(client, "project_undo")
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        assert "1/1" in [r["address"] for r in ranges]


async def test_group_0_moves_and_is_renumbered_with_its_group_addresses(
    tmp_path: Path,
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        for address in ("0/0/1", "0/1/1", "5/3/0"):
            await _data(
                client, "project_create_group_address", address=address, name=address
            )

        async def addresses() -> dict[str, str]:
            items = (await _data(client, "project_list_group_addresses"))["items"]
            return {g["name"]: g["address"] for g in items}

        async def group(address: str) -> int:
            items = (await _data(client, "project_list_group_ranges"))["items"]
            return next(r["id"] for r in items if r["address"] == address)

        async def renumber(element_id: int, number: str) -> None:
            await _data(
                client,
                "project_set_number",
                kind="group_range",
                element_id=element_id,
                number=number,
            )

        before = await addresses()
        main = await group("0")
        await renumber(main, "7")
        assert await addresses() == {
            "0/0/1": "7/0/1",
            "0/1/1": "7/1/1",
            "5/3/0": "5/3/0",
        }
        await _data(client, "project_undo")
        assert await addresses() == before
        await _data(
            client,
            "project_move_group_range",
            group_range_id=await group("0/0"),
            parent_id=await group("5"),
        )
        assert (await addresses())["0/0/1"] == "5/0/1"
        await _data(client, "project_undo")
        moved = await _data(
            client,
            "project_move_group_address",
            group_address="0/0/1",
            group_range_id=await group("5/3"),
        )
        assert moved["address"] == "5/3/1"
        await _data(client, "project_undo")
        assert await addresses() == before
        # 5/3/0 cannot become 0/0/0: refused with what to do.
        await renumber(await group("5/3"), "0")
        await renumber(main, "7")
        with pytest.raises(Exception, match="5/0/0 would become 0/0/0"):
            await renumber(await group("5"), "0")
        assert (await addresses())["5/3/0"] == "5/0/0"


async def test_a_new_number_says_which_address_is_in_the_way(tmp_path: Path) -> None:
    """A group address can lie directly in a main group, beside its middle groups."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        for address in ("1/1/1", "1/2/1"):
            await _data(client, "project_create_group_address", address=address)
        main = project.get_group_range_tree()[0]
        first, second = main.children
        pid = project._pid  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        project._svc.set_fields(  # pyright: ignore[reportPrivateUsage]
            pid,
            [
                ["group_address", ga.id, {"group_range_id": main.id}]
                for ga in first.group_addresses
            ],
        )
        project._svc.remove_group_range(pid, first.id)  # pyright: ignore[reportPrivateUsage]
        with pytest.raises(Exception, match="group address of the range is already in"):
            await _data(
                client,
                "project_set_number",
                kind="group_range",
                element_id=second.id,
                number="1",
            )
