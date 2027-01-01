"""A misspelled or misplaced parameter of project_batch and of the tools that link pairs is refused
with the allowed ones and changes nothing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _error
from editor_mcp.tests.server_support import _build, _build_ctx, _data
from editor_mcp.tools.batch import _operations

_DEVICE = ["node_id", "device_address"]
_GA = ["group_address_id", "group_address"]
_FAVOURITE = ["control_id", "name"]

# Every param the docstring of project_batch and the tools it refers to give an operation; for one
# with actions those of each action.
_DOCUMENTED: dict[str, list[str] | dict[str, list[str]]] = {
    "add_device": ["product_ref_id", "name", "space_id", "count"],
    "rename_device": [
        *_DEVICE,
        "name",
        "description",
        "expected_name",
        "expected_description",
    ],
    "move_device_to_segment": [*_DEVICE, "segment_id"],
    "remove_device": _DEVICE,
    "set_individual_address": [*_DEVICE, "address"],
    "setup_plugin": _DEVICE,
    "import_stored_plugin_config": _DEVICE,
    "import_plugin_config": [*_DEVICE, "config_json"],
    "set_plugin_parameter": [*_DEVICE, "ref_id", "value"],
    "edit_e64pro": [*_DEVICE, "revision", "edits", "channel"],
    "import_mdt_visucontrol": [*_DEVICE, "path"],
    "set_mdt_symbol": [*_DEVICE, "slot", "grayscale_hex"],
    "restore_mdt_symbol": [*_DEVICE, "slot"],
    "load_mdt_default_symbols": [*_DEVICE, "new_library"],
    "import_mdt_symbol_library": [*_DEVICE, "path", "invert"],
    "import_mdt_default_library": [*_DEVICE, "path"],
    "set_mdt_symbol_library": [*_DEVICE, "new_library"],
    "set_mdt_layout": [*_DEVICE, "page_number", "name", "orientation", "tiles"],
    "edit_rcp": [*_DEVICE, "edits"],
    "edit_gira_smartsensor": [*_DEVICE, "edits"],
    "edit_carel": {
        "add": ["variable", "confirm"],
        "delete": ["number", "confirm"],
        "set_knx_type": ["number", "datapoint_type", "confirm"],
        "set": ["number", "field", "value", "confirm"],
        "set_general": ["setting", "value", "confirm"],
        "set_table": ["table", "name", "count", "confirm"],
        "set_entry": ["table", "entry", "value", "text", "confirm"],
    },
    "set_griesser": [
        *_DEVICE,
        "channels",
        "library",
        "product",
        "motor",
        "from_channel",
    ],
    "edit_beg_dali": {
        "set_parameter": ["dali_device", "key", "value"],
        "set_group": ["dali_device", "group", "member", "channel"],
        "set_scene": ["dali_device", "scene", "level", "remove"],
        "set_device_number": ["dali_device", "device_number", "remove"],
        "set_location": ["dali_device", "location"],
        "set_gateway": ["name", "description"],
    },
    "edit_smarttouch": {
        "add": ["kind", "parent_id", "name", "function_code", "position"],
        "rename": ["item_id", "name"],
        "move": ["item_id", "index", "parent_id"],
        "move_control": ["control_id", "position"],
        "resize_control": ["control_id", "columns", "rows"],
        "delete": ["item_id"],
        "set_alarms_enabled": ["enabled"],
        "set_parameter": ["ref_id", "value"],
        "copy": ["item_id", "target_id", "position"],
        "cut": ["item_id", "target_id", "position"],
        "add_favourite": _FAVOURITE,
        "rename_favourite": ["index", "name"],
        "delete_favourite": ["index"],
        "place_favourite": ["index", "page_id", "position"],
        "set_mounting": ["vertical"],
        "repair": [],
    },
    "set_parameter": [
        *_DEVICE,
        "parameter_ref_id",
        "parameter_id",
        "label",
        "subtree_id",
        "tree_token",
        "value_label",
        "value",
        "confirm",
    ],
    "import_insta_dgwd": [*_DEVICE, "revision", "xml"],
    "edit_gira_gateway": [*_DEVICE, "action", "options"],
    "edit_gira_dali": [
        *_DEVICE,
        "action",
        "line",
        "short_address",
        "target_short_address",
        "group",
        "groups",
        "members",
        "device_no",
        "name",
        "allow_multiple_groups",
        "update_project_id",
    ],
    "edit_siemens_dali2": [
        *_DEVICE,
        "action",
        "short_address",
        "line",
        "channel",
        "random_address",
        "kind",
        "instance_number",
        "resolution",
    ],
    "set_com_object_flag": [*_DEVICE, "com_object_ref_id", "flag", "value"],
    "set_com_object_acknowledgement": [
        *_DEVICE,
        "com_object_ref_id",
        *_GA,
        "enabled",
    ],
    "create_group_address": ["address", "name", "dpt"],
    "rename_group_address": [*_GA, "name"],
    "set_group_address_central": [*_GA, "central"],
    "set_group_address_written_by_another_program": [*_GA, "written"],
    "rename_group_range": ["group_range_id", "name"],
    "rename_function": ["function_id", "name"],
    "set_group_address_dpt": [*_GA, "dpt"],
    "move_group_address": [*_GA, "group_range_id"],
    "remove_group_address": _GA,
    "link_com_object": [*_DEVICE, "com_object_ref_id", *_GA, "is_sending"],
    "set_com_object_sending": [*_DEVICE, "com_object_ref_id", *_GA],
    "unlink_com_object": ["assignment_id", *_DEVICE, "com_object_ref_id", *_GA],
    "change_bus_interface_group_addresses": [
        *_DEVICE,
        "interface",
        "action",
        "group_address_ids",
        "group_addresses",
        "group_range_ids",
        "group_ranges",
    ],
    "create_area": ["area_number", "name", "medium"],
    "create_line": ["area_id", "line_number", "name", "medium"],
    "create_space": ["space_type", "name", "parent_id", "usage", "count"],
    "rename_space": ["space_id", "name"],
    "move_space": ["space_id", "new_parent_id"],
    "set_device_space": [*_DEVICE, "space_id"],
    "park_device": _DEVICE,
    "unlink_device": _DEVICE,
    "create_function": ["space_id", "name", "function_type", "count"],
    "set_function_type": ["function_id", "function_type"],
    "add_function_group_address": ["function_id", *_GA, "role"],
    "set_function_group_address_role": ["link_id", "role"],
    "rename_area": ["area_id", "name"],
    "rename_line": ["line_id", "name"],
    "remove_group_range": ["group_range_id"],
    "set_comment": ["kind", "element_id", "field", "text", "paragraphs"],
    "set_description": ["kind", "element_id", "description"],
    "set_status": ["kind", "status", "element_id", *_DEVICE],
}


def _documented() -> list[tuple[str, dict[str, Any]]]:
    """Every operation, one with actions once per action, with all its documented params."""
    cases: list[tuple[str, dict[str, Any]]] = []
    for op, params in _DOCUMENTED.items():
        if isinstance(params, dict):
            cases += [
                (op, {**dict.fromkeys([*_DEVICE, *names], 1), "action": action})
                for action, names in params.items()
            ]
        else:
            cases.append((op, dict.fromkeys(params, 1)))
    return cases


async def _issues(
    client: Client, cases: list[tuple[str, dict[str, Any]]], *, dry_run: bool
) -> list[str]:
    done = await _data(
        client,
        "project_batch",
        operations=[{"op": op, "params": params} for op, params in cases],
        atomic=False,
        dry_run=dry_run,
    )
    return [r.get("issue") or r.get("error") or "" for r in done["results"]]


@pytest.mark.parametrize("dry_run", [True, False])
async def test_every_operation_takes_its_params_and_no_other(
    tmp_path: Path, dry_run: bool
) -> None:
    ctx = _build_ctx(tmp_path)
    assert set(_DOCUMENTED) == set(_operations(ctx, ctx.api.project, ctx.api.catalog))
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        cases = _documented()
        for (op, params), issue in zip(
            cases, await _issues(client, cases, dry_run=True), strict=True
        ):
            assert "unknown params" not in issue, (op, params)
        history = project.history()
        refused = await _issues(
            client,
            [(op, {**params, "mispelled": 1}) for op, params in cases],
            dry_run=dry_run,
        )
        for (op, params), issue in zip(cases, refused, strict=True):
            unknown, _, allowed = issue.partition("; allowed: ")
            assert unknown == "unknown params: mispelled", (op, params)
            assert set(allowed.split(", ")) == set(params), op
        assert project.history() == history


@pytest.mark.parametrize(
    ("operation", "issue"),
    [
        (
            {"op": "create_group_address", "address": "1/0/60", "name": "Light"},
            "unknown keys of the operation: address, name; allowed: op, params",
        ),
        (
            {
                "op": "create_group_address",
                "params": {"address": "1/0/60", "datapoint_type": "1.001"},
            },
            "unknown params: datapoint_type; allowed: address, name, dpt",
        ),
        (
            {
                "op": "link_com_object",
                "params": {
                    "node_id": 1,
                    "com_object_ref_id": "O-1",
                    "group_address": "1/0/1",
                    "sending": True,
                },
            },
            "unknown params: sending; allowed: com_object_ref_id, node_id, device_address, "
            "group_address_id, group_address, is_sending",
        ),
        # A param of another action.
        (
            {
                "op": "edit_carel",
                "params": {"node_id": 1, "action": "delete", "number": 1, "table": 2},
            },
            "unknown params: table; allowed: action, node_id, device_address, number, confirm",
        ),
        (
            {"op": "remove_group_address", "params": {"ga": "1/0/1"}},
            "unknown params: ga; allowed: group_address_id, group_address; 'ga' in the op list "
            "stands for that pair, it is not a param of its own",
        ),
        # A missing param is told as before.
        (
            {"op": "rename_space", "params": {"space": 1, "name": "Hall"}},
            "missing params: space_id",
        ),
    ],
)
async def test_the_refusal_names_the_allowed_ones(
    tmp_path: Path, operation: dict[str, Any], issue: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        before = {"op": "create_group_address", "params": {"address": "1/0/1"}}
        batch = {"operations": [before, operation]}
        preview = await _data(client, "project_batch", **batch, dry_run=True)
        assert [r.get("issue") for r in preview["results"]] == [None, issue]
        done = await _data(client, "project_batch", **batch)
        assert done["rolled_back"] and done["results"][1]["error"] == issue
        assert project.group_addresses == []


@pytest.mark.parametrize("action", ["paint", ["delete"], None])
async def test_an_unknown_action_is_told_by_its_operation(
    tmp_path: Path, action: object
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        (issue,) = await _issues(
            client,
            [("edit_carel", {"node_id": 1, "action": action, "x": 1})],
            dry_run=False,
        )
        assert issue and "unknown params" not in issue


@pytest.mark.parametrize(
    ("tool", "good", "misspelled", "allowed"),
    [
        (
            "project_link_com_objects",
            {
                "source_node_id": 1,
                "source_com_object_ref_id": "O-1",
                "target_device_address": "1.1.1",
                "target_com_object_ref_id": "O-1",
                "address": "1/0/1",
                "name": "Light",
            },
            "group_address",
            "source_node_id, source_device_address, source_com_object_ref_id, "
            "target_node_id, target_device_address, target_com_object_ref_id, address, name",
        ),
        (
            "project_link_group_addresses",
            {"com_object_ref_id": "O-1", "node_id": 1, "group_address": "1/0/1"},
            "is_sending",
            "com_object_ref_id, node_id, device_address, group_address_id, group_address",
        ),
    ],
)
async def test_the_link_tools_check_the_keys_of_all_pairs_first(
    tmp_path: Path, tool: str, good: dict[str, Any], misspelled: str, allowed: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        history = project.history()
        # The first pair names a device the project does not have: the keys come before that.
        await _error(
            client,
            tool,
            f"pair 1: unknown keys: {misspelled}; allowed: {allowed}",
            pairs=[good, {**good, misspelled: "1/0/2"}],
        )
        await _error(client, tool, "no device with", pairs=[good])
        assert project.history() == history
