"""``search_options``: a parameter is also found by an option it offers but that is not chosen."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.lookup_filters_support import _project_with_device
from editor_mcp.tests.server_support import _FIXTURE, _build, _data

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


def _parameters(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        found
        for node in nodes
        for found in (
            [node]
            if node["kind"] == "parameter"
            else _parameters(node.get("children", []))
        )
    ]


_BLINDS = {
    "value": "2",
    "label": "Venetian blind / shutter / awning / roof window",
}


async def test_an_option_is_searched_only_when_asked_for(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _project_with_device(client, tmp_path)

        async def listed(**more: Any) -> list[dict[str, Any]]:
            return (
                await _data(
                    client,
                    "project_list_parameters",
                    node_id=node_id,
                    search="BLIND shutter",
                    **more,
                )
            )["items"]

        async def tree(**more: Any) -> list[dict[str, Any]]:
            found = await _data(
                client,
                "project_parameter_tree",
                node_id=node_id,
                search="BLIND shutter",
                **more,
            )
            return _parameters(found["items"])

        history = len(project.history())
        assert await listed() == []
        assert await tree() == []

        # The function of both channels.
        first, second = await listed(search_options=True)
        for item in (first, second):
            assert (item["label"], item["matched_option"]) == ("Function", _BLINDS)
        compact = await listed(search_options=True, compact=True)
        assert [p["matched_option"] for p in compact] == [_BLINDS, _BLINDS]
        in_tree = await tree(search_options=True)
        assert [(p["ref_id"], p["matched_option"]) for p in in_tree] == [
            (first["ref_id"], _BLINDS),
            (second["ref_id"], _BLINDS),
        ]
        # Searching changes nothing.
        assert len(project.history()) == history

        # Once chosen, it is found by its value.
        await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=second["ref_id"],
            value=second["matched_option"]["value"],
        )
        items = await listed(search_options=True)
        marked = {p["ref_id"]: "matched_option" in p for p in items}
        assert marked[second["ref_id"]] is False
        assert marked[first["ref_id"]] is True


@pytest.mark.parametrize("hidden", [False, True])
async def test_the_other_matches_come_first(tmp_path: Path, hidden: bool) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _project_with_device(client, tmp_path)

        async def search(**more: Any) -> list[dict[str, Any]]:
            return (
                await _data(
                    client,
                    "project_list_parameters",
                    node_id=node_id,
                    search="switch",
                    include_hidden=hidden,
                    **more,
                )
            )["items"]

        direct = await search()
        both = await search(search_options=True)
        assert both[: len(direct)] == direct
        by_option = both[len(direct) :]
        assert by_option
        assert all("matched_option" in p for p in by_option)
        if hidden:
            assert {p["visible"] for p in by_option} == {True, False}


async def test_without_a_search_nothing_is_marked(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _project_with_device(client, tmp_path)
        for tool in ("project_list_parameters", "project_parameter_tree"):
            assert await _data(
                client, tool, node_id=node_id, search_options=True
            ) == await _data(client, tool, node_id=node_id)
