"""How project_batch finds the group address of an operation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _build, _data
from xknxeditor.app.plugins.project.tests.duplicate_group_addresses_support import (
    make_duplicate,
    make_group_address,
)


async def _errors(client: Client, *params: dict[str, Any]) -> list[str]:
    """The error of a rename per ``params``, "" for one that works."""
    result = await _data(
        client,
        "project_batch",
        operations=[
            {"op": "rename_group_address", "params": {**p, "name": "New"}}
            for p in params
        ],
        atomic=False,
    )
    return [r.get("error", "") for r in result["results"]]


@pytest.mark.parametrize("by", ["id", "address"])
async def test_an_operation_reads_only_its_own_group_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, by: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        ids = [project.create_group_address(f"0/0/{n}", f"GA {n}") for n in (1, 2, 3)]
        reads: list[str] = []
        # Both work out the security of the whole project.
        for name in ("group_addresses", "group_address"):
            read = getattr(project._svc, name)

            def counted(*args: Any, _read: Any = read, _name: str = name) -> Any:
                reads.append(_name)
                return _read(*args)

            monkeypatch.setattr(project._svc, name, counted)
        errors = await _errors(
            client,
            *(
                {"group_address_id": ids[n - 1]}
                if by == "id"
                else {"group_address": f"0/0/{n}"}
                for n in (1, 3)
            ),
        )
        assert errors == ["", ""]
        assert reads == []
        monkeypatch.undo()
        assert [g.name for g in project.group_addresses] == ["New", "GA 2", "New"]


@pytest.mark.parametrize(
    ("style", "existing", "unknown"),
    [
        (
            "ThreeLevel",
            "1/0/1",
            # "1/8/1" and "0/8/1" have the bits of another address.
            ["1/0/2", "1/8/1", "0/8/1", "01/0/1", "1/1", "2049", "x", ""],
        ),
        ("TwoLevel", "1/1", ["1/2", "0/2049", "1/0/1", "2049", "-1/1"]),
        ("Free", "2049", ["2050", "2049/1", "1/0/1", "-1", "9" * 30]),
    ],
)
async def test_only_the_printed_address_is_found(
    tmp_path: Path, style: str, existing: str, unknown: list[str]
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "p.xknx"),
            group_address_style=style,
        )
        project.create_group_address(existing, "Hall")
        assert await _errors(client, {"group_address": existing}) == [""]
        # Spaces around it are allowed, as when it is created.
        assert await _errors(client, {"group_address": f" {existing} "}) == [""]
        for address in unknown:
            (error,) = await _errors(client, {"group_address": address})
            assert f"no group address {address!r}" in error


async def test_unknown_and_ambiguous_group_addresses_are_refused(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        first = project.create_group_address("0/0/1", "A")
        second = project.create_group_address("0/0/2", "B")
        assert first is not None and second is not None
        make_duplicate(project, second, first)
        unknown, ambiguous, number, by_id = await _errors(
            client,
            {"group_address_id": 999},
            {"group_address": "0/0/1"},
            {"group_address": 1},
            {"group_address_id": second},
        )
        assert "no group address with id 999" in unknown
        assert (
            f"group_address '0/0/1' is ambiguous (ids: {[first, second]})" in ambiguous
        )
        assert "no group address 1" in number
        assert by_id == ""
        assert [g.name for g in project.group_addresses] == ["A", "New"]


@pytest.mark.parametrize(
    ("style", "addresses"),
    [
        ("ThreeLevel", {65537: "32/0/1", -2047: "-1/0/1"}),
        ("TwoLevel", {65541: "32/5", -2043: "-1/5"}),
        ("Free", {65536: "65536", -1: "-1"}),
    ],
)
async def test_an_address_beyond_the_knx_range_is_found(
    tmp_path: Path, style: str, addresses: dict[int, str]
) -> None:
    # An existing project can contain such an address and shows it, so an operation has to reach it.
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "p.xknx"),
            group_address_style=style,
        )
        for raw in addresses:
            make_group_address(project, raw, "Old")
        shown = list(addresses.values())
        assert await _errors(client, *({"group_address": a} for a in shown)) == ["", ""]
        assert {g.address: g.name for g in project.group_addresses} == dict.fromkeys(
            shown, "New"
        )


async def test_created_addresses_keep_their_ids_and_types_after_one_undo(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        result = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "create_group_address", "params": {"name": name, "dpt": "1.001"}}
                for name in ("Kitchen", "Hall")
            ],
            one_undo_step=True,
        )
        ids = [r["result"]["group_address_id"] for r in result["results"]]
        assert project.undo()
        assert not project.group_addresses
        assert project.redo()
        assert [g.id for g in project.group_addresses] == ids
        assert [g.datapoint_type for g in project.group_addresses] == ["DPST-1-1"] * 2


@pytest.mark.parametrize("atomic", [False, True])
async def test_duplicate_in_grouped_creation_keeps_batch_error_handling(
    tmp_path: Path, atomic: bool
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        result = await _data(
            client,
            "project_batch",
            operations=[
                {"op": "create_group_address", "params": {"address": address}}
                for address in ("1/1/1", "1/1/1", "1/1/2")
            ],
            one_undo_step=True,
            atomic=atomic,
        )
        assert [r["status"] for r in result["results"]] == [
            "ok",
            "error",
            "skipped" if atomic else "ok",
        ]
        if not atomic:
            assert len(project.group_addresses) == 2
            assert project.undo()
        assert not project.group_addresses
