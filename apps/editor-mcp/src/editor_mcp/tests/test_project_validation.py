"""Client-visible validation and addressing of project edits."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _error, _server
from editor_mcp.tests.server_support import _FIXTURE, _data


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[Client]:
    mcp, _ = _server(tmp_path)
    async with Client(mcp) as session:
        await _data(session, "project_new", path=str(tmp_path / "p.xknx"))
        yield session


@pytest.fixture
async def node(client: Client) -> int:
    if not _FIXTURE.exists():
        pytest.skip("knxprod fixture missing")
    return await _device(client, "1.1.10")


@pytest.mark.parametrize("atomic", [True, False])
async def test_batch_resolves_addresses_after_each_edit(
    client: Client, node: int, atomic: bool
) -> None:
    before = await _data(client, "project_list_devices")
    batch = await _data(
        client,
        "project_batch",
        atomic=atomic,
        operations=[
            {
                "op": "set_individual_address",
                "params": {"node_id": node, "address": "1.1.20"},
            },
            {
                "op": "rename_device",
                "params": {"device_address": "1.1.20", "name": "Hall"},
            },
            {"op": "remove_device", "params": {"device_address": "1.1.10"}},
            {
                "op": "rename_device",
                "params": {"node_id": node, "description": "Light"},
            },
        ],
    )
    results = batch["results"]
    assert [r["status"] for r in results] == [
        "ok",
        "ok",
        "error",
        "skipped" if atomic else "ok",
    ]
    assert results[1]["result"]["node_id"] == node
    assert results[2]["error"] == "no device with individual_address '1.1.10'"
    assert batch["rolled_back"] is atomic
    after = await _data(client, "project_list_devices")
    if atomic:
        assert after == before
    else:
        (device,) = after["items"]
        assert device["node_id"] == node
        assert device["individual_address"] == "1.1.20"
        assert device["name"] == "Hall"
        assert device["description"] == "Light"


async def test_batch_rejects_ambiguous_or_missing_device_selectors(
    client: Client, node: int
) -> None:
    before = await _data(client, "project_list_devices")
    batch = await _data(
        client,
        "project_batch",
        atomic=False,
        operations=[
            {"op": "remove_device", "params": params}
            for params in (
                {"node_id": node, "device_address": "1.1.10"},
                {"device": node},
                {"node_id": 9999},
            )
        ],
    )
    assert batch["failed"] == 3
    both, placeholder, missing = [r["error"] for r in batch["results"]]
    assert "exactly one of node_id" in both and "device_address" in both
    assert "'device' in the op list stands for that pair" in placeholder
    assert missing == "no device with node_id 9999"
    assert await _data(client, "project_list_devices") == before


async def test_extended_copy_checks_source_and_destination(client: Client) -> None:
    topology = await _data(client, "project_topology")
    area = topology["items"][0]["id"]
    copy = "project_extended_copy"
    await _error(client, copy, "is no line address", line_addresses=["1.1.1"])
    await _error(
        client, copy, "no line 15.15.*project_topology", line_addresses=["15.15"]
    )
    await _error(
        client, copy, "sources of one kind", area_ids=[area], line_addresses=["1.1"]
    )
    await _error(
        client,
        copy,
        "pass one target",
        line_addresses=["1.1"],
        target_area_id=area,
        target_line_address="1.1",
    )
    await _error(
        client,
        copy,
        "target does not fit lines",
        line_addresses=["1.1"],
        target_line_address="1.1",
    )
    (line,) = [
        entry["id"]
        for listed in topology["items"]
        for entry in listed["lines"]
        if listed["area_number"] == 1 and entry["line_number"] == 1
    ]
    for preview in (True, False):
        await _error(
            client,
            copy,
            "pass target_line_id or target_line_address, not both",
            segment_ids=[1],
            target_line_id=line + 1000,
            target_line_address="1.1",
            preview=preview,
        )
    assert await _data(client, "project_topology") == topology


async def test_link_pairs_are_all_checked_before_creating_addresses(
    client: Client, node: int
) -> None:
    await _device(client, "1.1.11")
    objects = await _data(client, "project_list_com_objects", node_id=node)
    ref = next(co["ref_id"] for co in objects["items"] if co["linkable"])
    pair = {
        "source_node_id": node,
        "source_com_object_ref_id": ref,
        "target_device_address": "1.1.11",
        "target_com_object_ref_id": ref,
        "address": "1/1/1",
    }
    for invalid, message in [
        ({"target_com_object_ref_id": "missing"}, "no group object 'missing'"),
        ({"name": "x" * 256}, "a name has at most 255 characters"),
    ]:
        await _error(
            client,
            "project_link_com_objects",
            message,
            pairs=[pair, {**pair, "address": "1/1/2", **invalid}],
        )
        assert (await _data(client, "project_list_group_addresses"))["items"] == []


async def test_bulk_creation_rejects_out_of_range_counts(client: Client) -> None:
    history = await _data(client, "project_history")
    area = (await _data(client, "project_topology"))["items"][0]
    for tool, params in [
        ("project_create_area", {}),
        ("project_create_line", {"area_id": area["id"]}),
        ("project_add_segment", {"line_id": area["lines"][0]["id"]}),
        ("project_create_space", {"space_type": "Building"}),
        ("project_create_trade", {}),
    ]:
        for count in (0, 101):
            await _error(client, tool, "count must be 1 to 100", count=count, **params)
    await _error(
        client,
        "project_create_area",
        "start_with must be 1 to 15",
        allocation="start_with",
        start_with=16,
    )
    assert await _data(client, "project_history") == history


async def test_stale_references_in_tools_and_batch(client: Client, node: int) -> None:
    await _data(client, "project_create_group_address", address="1/1/1")
    obj = {"device_address": "1.1.10", "com_object_ref_id": "missing"}
    missing = f"no com-object 'missing' on device {node}"
    for read in ("project_get_com_object", "project_get_com_object_links"):
        await _error(client, read, missing + ".*project_list_com_objects", **obj)
    cases = [
        ("link_com_object", {**obj, "group_address": "1/1/1"}, missing),
        ("set_com_object_flag", {**obj, "flag": "read", "value": True}, missing),
        ("create_line", {"area_id": 999, "line_number": 2}, "no area with id 999"),
        (
            "rename_group_range",
            {"group_range_id": 999, "name": "Lights"},
            "no group range with id 999",
        ),
        (
            "rename_function",
            {"function_id": 999, "name": "Lights"},
            "no function with id 999",
        ),
    ]
    for op, params, message in cases:
        await _error(client, f"project_{op}", message, **params)
    batch = await _data(
        client,
        "project_batch",
        atomic=False,
        operations=[{"op": op, "params": params} for op, params, _ in cases],
    )
    assert batch["failed"] == len(cases)
    for result, (op, _, message) in zip(batch["results"], cases, strict=True):
        assert result["op"] == op
        assert message in result["error"]


async def test_batch_reports_invalid_fields_per_operation(client: Client) -> None:
    batch = await _data(
        client,
        "project_batch",
        atomic=False,
        operations=[
            {"op": "set_comment", "params": {"kind": "room", "text": "note"}},
            {
                "op": "set_comment",
                "params": {"kind": "project", "field": "notes", "text": "note"},
            },
            {"op": "set_status", "params": {"kind": "room", "status": "Editing"}},
            {"op": "set_status", "params": {"kind": "project", "status": "Done"}},
            {"op": "unlink_com_object", "params": {"device_address": "1.1.10"}},
        ],
    )
    assert batch["failed"] == 5
    errors = [r["error"] for r in batch["results"]]
    assert "kind must be one of" in errors[0] and "space" in errors[0]
    assert errors[1] == "field must be comment or installation_hints"
    assert "kind must be one of" in errors[2] and "space" in errors[2]
    assert "status must be one of" in errors[3] and "Accepted" in errors[3]
    assert "assignment_id, or com_object_ref_id" in errors[4]


async def test_device_without_a_plugin_refuses_configuration(
    client: Client, node: int
) -> None:
    history = await _data(client, "project_history")
    message = "Device has no native configuration provider"
    edits = [
        {"op": "setup_plugin", "params": {"node_id": node}},
        {"op": "import_stored_plugin_config", "params": {"device_address": "1.1.10"}},
        {
            "op": "import_plugin_config",
            "params": {"node_id": node, "config_json": "{}"},
        },
    ]
    for read in ("project_plugin_capabilities", "project_export_plugin_config"):
        await _error(client, read, message, device_address="1.1.10")
    await _error(
        client, "project_preview_plugin", "no native image provider", node_id=node
    )
    for edit in edits:
        await _error(client, f"project_{edit['op']}", message, **edit["params"])
    batch = await _data(client, "project_batch", atomic=False, operations=edits)
    assert [r["error"] for r in batch["results"]] == [message] * len(edits)
    assert await _data(client, "project_history") == history


async def test_mdt_tools_and_batch_report_the_same_refusals(
    client: Client, node: int, tmp_path: Path
) -> None:
    history = await _data(client, "project_history")
    archive = tmp_path / "symbols.zip"
    archive.write_bytes(b"invalid archive")
    symbols = "Device has no MDT symbol configuration"
    layout = "Device has no MDT layout configuration"
    visu = "Invalid configuration part length or count"
    edits = [
        ("set_mdt_symbol", {"slot": 3}, symbols),
        (
            "set_mdt_symbol_library",
            {"new_library": True},
            "Device has no selectable MDT symbol library",
        ),
        ("load_mdt_default_symbols", {}, symbols),
        ("import_mdt_default_library", {"path": str(archive)}, symbols),
        ("import_mdt_symbol_library", {"path": str(archive)}, symbols),
        (
            "restore_mdt_symbol",
            {"slot": 3},
            "The default symbol library is not available in this project",
        ),
        (
            "set_mdt_layout",
            {"page_number": 1, "name": "Hall", "orientation": "H", "tiles": []},
            layout,
        ),
        ("import_mdt_visucontrol", {"path": str(archive)}, visu),
    ]
    for op, params, message in edits:
        await _error(client, f"project_{op}", message, node_id=node, **params)
    batch = await _data(
        client,
        "project_batch",
        atomic=False,
        operations=[
            {"op": op, "params": {"device_address": "1.1.10", **params}}
            for op, params, _ in edits
        ],
    )
    assert [r["error"] for r in batch["results"]] == [
        message for _, _, message in edits
    ]
    assert await _data(client, "project_history") == history


async def test_unsupported_mdt_exports_leave_existing_files_intact(
    client: Client, node: int, tmp_path: Path
) -> None:
    path = tmp_path / "saved"
    path.write_bytes(b"previous export")
    for tool, params, message in [
        ("project_export_mdt_symbol", {"slot": 3}, "no MDT symbol configuration"),
        ("project_export_mdt_symbol_library", {}, "no MDT symbol configuration"),
        ("project_export_mdt_visucontrol", {}, "no MDT VisuControl configuration"),
    ]:
        await _error(client, tool, message, node_id=node, path=str(path), **params)
        assert path.read_bytes() == b"previous export"


async def test_next_free_address_is_a_suggestion_until_used(client: Client) -> None:
    tool = "project_next_free_group_address"
    suggestion = await _data(client, tool)
    assert await _data(client, tool) == suggestion
    await _data(client, "project_create_group_address", address=suggestion["address"])
    assert await _data(client, tool) != suggestion
    await _data(client, "project_undo")
    assert await _data(client, tool) == suggestion


async def test_next_free_addresses_in_a_row(client: Client) -> None:
    tool = "project_next_free_group_address"
    for address in ("0/0/2", "1/1/2", "1/1/5"):
        await _data(client, "project_create_group_address", address=address)
    history = await _data(client, "project_history")
    assert await _data(client, tool) == {"address": "0/0/1"}
    assert await _data(client, tool, start_address="1/1/2") == {"address": "1/1/3"}
    assert await _data(client, tool, count=2) == {
        "address": "0/0/3",
        "last_address": "0/0/4",
    }
    for start, count, first, last in [
        ("1/1/1", 1, "1/1/1", "1/1/1"),
        ("1/1/1", 2, "1/1/3", "1/1/4"),
        ("1/1/1", 3, "1/1/6", "1/1/8"),
        ("1/1/254", 3, "1/2/0", "1/2/2"),
        ("1/1/1", 256, "1/2/0", "1/2/255"),
    ]:
        assert await _data(client, tool, start_address=start, count=count) == {
            "address": first,
            "last_address": last,
        }
    for message, args in [
        (
            "no 2 free group addresses in a row",
            {"start_address": "31/7/255", "count": 2},
        ),
        ("257 group addresses in a row are not possible .1 to 256", {"count": 257}),
        ("0 group addresses in a row are not possible", {"count": 0}),
        ("'0/0/0' is not a group address", {"start_address": "0/0/0"}),
        ("'1/1' is not a group address", {"start_address": "1/1"}),
    ]:
        await _error(client, tool, message, **args)
    assert await _data(client, "project_history") == history


@pytest.mark.parametrize(
    ("style", "start", "count", "first", "last"),
    [
        ("TwoLevel", "1/2046", 3, "2/0", "2/2"),
        ("Free", "2046", 3, "2046", "2048"),
    ],
)
async def test_free_addresses_in_a_row_in_the_other_styles(
    client: Client,
    tmp_path: Path,
    style: str,
    start: str,
    count: int,
    first: str,
    last: str,
) -> None:
    path = str(tmp_path / "styled.xknx")
    await _data(client, "project_new", path=path, group_address_style=style)
    assert await _data(
        client, "project_next_free_group_address", start_address=start, count=count
    ) == {"address": first, "last_address": last}


async def test_batch_preview_and_apply_agree_on_invalid_operations(
    client: Client,
) -> None:
    operations = [
        {"op": "set_flag"},
        {
            "op": "set_com_object_flag",
            "params": {
                "flag": "send",
                "value": True,
                "com_object_ref_id": "obj",
                "node_id": 1,
            },
        },
    ]
    preview = await _data(client, "project_batch", operations=operations, dry_run=True)
    assert not preview["valid"]
    unknown, invalid = [r["issue"] for r in preview["results"]]
    assert "unknown op 'set_flag'" in unknown and "set_com_object_flag" in unknown
    assert "flag must be one of" in invalid and "transmit" in invalid
    applied = await _data(client, "project_batch", operations=operations, atomic=False)
    assert [r["error"] for r in applied["results"]] == [unknown, invalid]
