"""What MCP tells about parameters matches what the project holds: the saved value of a parameter
in a channel that is switched off, and the device after an edit of all channels."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from editor_mcp.tools import project as project_tools

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_APP = "M-0008_A-7072-21-5CC3-O000A"
_CHANNEL_1 = f"{_APP}_MD-1_M-100_MI-1"
_CHANNEL_2 = f"{_APP}_MD-1_M-200_MI-1"
_NAME = f"{_CHANNEL_2}_P-1_R-1"
_FUNCTION_1 = f"{_CHANNEL_1}_P-2_R-2"
_FUNCTION = f"{_CHANNEL_2}_P-2_R-2"
_DEBOUNCE = f"{_CHANNEL_2}_UP-35_R-137"
# Whether there is a channel 2.
_ENABLE = f"{_APP}_P-170_R-182"


@pytest.fixture(autouse=True)
def _time_to_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy computer can take longer for a plan than the window may wait."""
    monkeypatch.setattr(project_tools, "_PLANNING_LIMIT", 300.0)


async def _device(client: Client, tmp_path: Path) -> int:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0]
    return (
        await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
    )["node_id"]


async def _set(
    client: Client, node_id: int, ref_id: str, value: str, **more: Any
) -> dict[str, Any]:
    return await _data(
        client,
        "project_set_parameter",
        node_id=node_id,
        parameter_ref_id=ref_id,
        value=value,
        **more,
    )


async def _values(client: Client, node_id: int, **more: Any) -> dict[str, str]:
    items = (
        await _data(
            client,
            "project_list_parameters",
            node_id=node_id,
            include_hidden=True,
            compact=True,
            **more,
        )
    )["items"]
    return {item["ref_id"]: item["value"] for item in items}


async def _switched_off(client: Client, tmp_path: Path) -> tuple[int, dict[str, str]]:
    """A device whose channel 2 got a name and a function and was switched off then, with the
    values of the channel's parameters while it was on."""
    node_id = await _device(client, tmp_path)
    await _set(client, node_id, _NAME, "My Name")
    await _set(client, node_id, _FUNCTION, "3")
    values = await _values(client, node_id)
    await _set(client, node_id, _ENABLE, "0")
    return node_id, {ref: v for ref, v in values.items() if _CHANNEL_2 in ref}


async def test_a_channel_switched_off_reads_with_its_saved_values(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id, before = await _switched_off(client, tmp_path)
        assert before[_NAME] == "My Name"
        history = len(project.history())

        for _ in range(2):
            values = await _values(client, node_id)
            assert {ref: values[ref] for ref in before} == before
            for ref_id, value, default in (
                (_NAME, "My Name", ""),
                (_FUNCTION, "3", "0"),
                (_DEBOUNCE, "10", "10"),  # never set
            ):
                row = await _data(
                    client,
                    "project_get_parameter",
                    node_id=node_id,
                    parameter_ref_id=ref_id,
                )
                assert (row["visible"], row["value"], row["default_value"]) == (
                    False,
                    value,
                    default,
                )
            # The same after opening the project again.
            await _data(client, "project_open", path=str(tmp_path / "p.xknx"))

        assert len(project.history()) == history
        await _set(client, node_id, _ENABLE, "1")
        shown = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        assert {i["ref_id"]: i["value"] for i in shown}[_NAME] == "My Name"


async def test_the_saved_value_of_a_channel_switched_off_is_found(
    tmp_path: Path,
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id, _before = await _switched_off(client, tmp_path)
        assert await _values(client, node_id, search="my name") == {_NAME: "My Name"}
        modified = await _values(client, node_id, modified_only=True)
        assert modified[_NAME] == "My Name"
        assert modified[_FUNCTION] == "3"
        assert _DEBOUNCE not in modified


async def test_a_plan_names_the_saved_value_of_a_channel_switched_off(
    tmp_path: Path,
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id, _before = await _switched_off(client, tmp_path)
        plan = await _data(
            client,
            "project_plan_parameter",
            node_id=node_id,
            targets=[
                {"parameter_ref_id": _NAME, "value": "Other"},
                {"parameter_ref_id": _DEBOUNCE, "value": "20"},
            ],
        )
        current = {s["parameter_ref_id"]: s["current_value"] for s in plan["steps"]}
        assert current == {_ENABLE: "0", _NAME: "My Name", _DEBOUNCE: "10"}


async def _state(client: Client, node_id: int) -> tuple[str, set[str], set[str]]:
    tree = await _data(client, "project_parameter_tree", node_id=node_id, outline=True)
    parameters = await _data(client, "project_list_parameters", node_id=node_id)
    objects = await _data(client, "project_list_com_objects", node_id=node_id)
    return (
        tree["tree_token"],
        {item["ref_id"] for item in parameters["items"]},
        {item["ref_id"] for item in objects["items"]},
    )


@pytest.mark.parametrize("first_has_it", [False, True])
async def test_all_channels_describes_the_device_after_the_last_channel(
    tmp_path: Path, first_has_it: bool
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        if first_has_it:
            await _set(client, node_id, _FUNCTION_1, "2")
        _, parameters, objects = await _state(client, node_id)

        result = await _set(client, node_id, _FUNCTION_1, "2", all_channels=True)
        token, parameters_now, objects_now = await _state(client, node_id)
        assert result["channels"] == [_FUNCTION]
        assert (result["value"], result["active"]) == ("2", True)
        assert result["tree_token"] == token

        def refs(key: str) -> set[str]:
            return {item["ref_id"] for item in result.get(key, [])}

        assert refs("shown_parameters") == parameters_now - parameters
        assert set(result["hidden_parameters"]) == parameters - parameters_now
        assert refs("shown_com_objects") == objects_now - objects
        assert set(result["hidden_com_objects"]) == objects - objects_now
        assert any(_CHANNEL_2 in ref for ref in refs("shown_parameters"))


async def test_a_batch_returns_the_tree_token_after_each_edit(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id = await _device(client, tmp_path)
        edits = [(_NAME, "My Name"), (_FUNCTION_1, "2"), (_FUNCTION, "2")]
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "set_parameter",
                    "params": {
                        "node_id": node_id,
                        "parameter_ref_id": ref_id,
                        "value": value,
                    },
                }
                for ref_id, value in edits
            ],
        )
        tokens = [row["result"]["tree_token"] for row in batch["results"]]
        assert len(set(tokens)) == 3
        assert tokens[-1] == (await _state(client, node_id))[0]


async def test_calculated_values_are_those_after_the_last_channel(
    tmp_path: Path,
) -> None:
    """Two channels can calculate the same parameter: the first one's value is outdated then."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        node_id, _before = await _switched_off(client, tmp_path)
        device = project.find_device_by_node_id(node_id)
        changes = {_ENABLE: ("1", "5"), _NAME: ("", "Old"), "unknown": ("1", "2")}
        assert project_tools.changes_now(device, changes) == {
            _ENABLE: ("1", "0"),
            _NAME: ("", "My Name"),
            "unknown": ("1", "2"),
        }
