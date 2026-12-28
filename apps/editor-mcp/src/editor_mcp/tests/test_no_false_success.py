"""A writing tool either makes the change or says that and why it did not (#1031): an element that
does not exist, a project that is not open or a value that is refused is no success, called by
itself or through project_batch. A value that is set already is one."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.configured_connections_support import _ctx
from editor_mcp.tests.server_support import _FIXTURE, _build, _build_ctx, _data

_NONE = 987654


async def _error(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


async def _op(client: Client, op: str, **params: Any) -> dict[str, Any]:
    result = await _data(
        client, "project_batch", operations=[{"op": op, "params": params}]
    )
    return result["results"][0]


async def _new(client: Client, tmp_path: Path) -> None:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))


async def _device(client: Client) -> int:
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    products = (await _data(client, "catalog_list_products"))["items"]
    ref = products[0]["product_ref_id"]
    return (await _data(client, "project_add_device", product_ref_id=ref))["node_id"]


@pytest.mark.parametrize("kind", ["area", "line"])
async def test_an_area_and_a_line_take_an_empty_name(tmp_path: Path, kind: str) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        area = (await _data(client, "project_create_area", area_number=7))["area_id"]
        element = (
            area
            if kind == "area"
            else (await _data(client, "project_create_line", area_id=area))["line_id"]
        )

        async def rename(name: str) -> None:
            args = {f"{kind}_id": element, "name": name}
            assert await _data(client, f"project_rename_{kind}", **args) == args
            found = project.find_topology(kind, element)
            assert found is not None and found.name == name

        await rename("Garden")
        await rename("")
        # Set already: a success without an undo step.
        cursor = project.cursor
        await rename("")
        assert project.cursor == cursor
        await _data(client, "project_undo")
        found = project.find_topology(kind, element)
        assert found is not None and found.name == "Garden"


@pytest.mark.parametrize(
    ("tool", "args", "what"),
    [
        ("project_rename_area", {"area_id": _NONE, "name": "x"}, "area"),
        ("project_remove_area", {"area_id": _NONE}, "area"),
        ("project_rename_line", {"line_id": _NONE, "name": "x"}, "line"),
        ("project_remove_line", {"line_id": _NONE}, "line"),
        ("project_rename_space", {"space_id": _NONE, "name": "x"}, "space"),
        ("project_remove_space", {"space_id": _NONE}, "space"),
        ("project_unlink_com_object", {"assignment_id": _NONE}, "link"),
        ("project_jump_to", {"event_id": _NONE}, "history entry"),
    ],
)
async def test_an_element_that_does_not_exist_is_told(
    tmp_path: Path, tool: str, args: dict[str, Any], what: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _error(client, tool, "no project is open", **args)
        await _new(client, tmp_path)
        cursor = project.cursor
        await _error(client, tool, f"no {what} with id {_NONE}", **args)
        # Nor is there a step in the history that did nothing.
        assert project.cursor == cursor


@pytest.mark.parametrize(
    ("op", "params", "what"),
    [
        ("rename_group_range", {"group_range_id": _NONE, "name": "x"}, "group range"),
        ("rename_function", {"function_id": _NONE, "name": "x"}, "function"),
        ("unlink_com_object", {"assignment_id": _NONE}, "link"),
    ],
)
async def test_a_batch_tells_an_element_that_does_not_exist(
    tmp_path: Path, op: str, params: dict[str, Any], what: str
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        cursor = project.cursor
        result = await _op(client, op, **params)
        assert result["status"] == "error"
        assert f"no {what} with id {_NONE}" in result["error"]
        assert project.cursor == cursor


async def test_a_batch_renames_a_group_and_a_function(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        group = (await _data(client, "project_create_group_range"))["group_range_id"]
        space = project.get_space_tree()[0].id
        function = (await _data(client, "project_create_function", space_id=space))[
            "function_id"
        ]
        for op, key, element in (
            ("rename_group_range", "group_range_id", group),
            ("rename_function", "function_id", function),
        ):
            for _again in range(2):
                result = await _op(client, op, **{key: element}, name=" New ")
                assert result["status"] == "ok" and result["result"] == {key: element}
        details = project.element_details("group_range", group)
        assert details is not None and details.name == "New"
        found = project.find_function(function)
        assert found is not None and found.name == "New"


async def test_the_history_is_left_at_its_start_and_at_an_entry(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        await _data(client, "project_create_area", area_number=7)
        entry = (await _data(client, "project_history"))["items"][0]["id"]
        for event_id, there in ((0, False), (entry, True), (entry, True)):
            result = await _data(client, "project_jump_to", event_id=event_id)
            # Only the way back leaves later steps behind.
            assert (result.pop("later_steps_backup") is None) is there
            assert result == {
                "status": "jumped",
                "event_id": str(event_id),
                "project_revision": project.project_revision,
            }
            assert any(a.area_number == 7 for a in project.get_areas()) is there


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_batch_tells_a_flag_it_cannot_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        node_id = await _device(client)
        flag = {"node_id": node_id, "flag": "update", "value": True}
        result = await _op(client, "set_com_object_flag", com_object_ref_id="x", **flag)
        assert result["status"] == "error"
        assert f"no com-object 'x' on device {node_id}" in result["error"]
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        linkable, missing = device.com_objects[:2]
        monkeypatch.setattr(missing, "db_id", None)
        result = await _op(
            client, "set_com_object_flag", com_object_ref_id=missing.id, **flag
        )
        assert result["status"] == "error" and "not instantiated" in result["error"]
        for _again in range(2):
            result = await _op(
                client, "set_com_object_flag", com_object_ref_id=linkable.id, **flag
            )
            assert result["status"] == "ok"
        stored = project.find_device_by_node_id(node_id)
        assert stored is not None
        found = stored.find_com_object(linkable.id)
        assert found is not None and found.flags.update


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_a_shift_moves_none_when_one_does_not_exist(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _new(client, tmp_path)
        node_id = await _device(client)
        ga = (await _data(client, "project_create_group_address", address="1/1/1"))[
            "group_address_id"
        ]
        cursor = project.cursor
        await _error(
            client,
            "project_shift_individual_addresses",
            f"no device with node_id {_NONE}",
            node_ids=[node_id, _NONE],
            offset=1,
        )
        await _error(
            client,
            "project_shift_group_addresses",
            f"no group address with id {_NONE}",
            group_address_ids=[ga, _NONE],
            offset=1,
        )
        assert project.cursor == cursor


@pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
async def test_ip_secure_needs_a_setting_and_an_interface_of_the_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    changed: list[Any] = []
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        node_id = await _device(client)
        monkeypatch.setattr(
            project,
            "ip_secure_settings",
            lambda _device: SimpleNamespace(
                interfaces=[SimpleNamespace(ref_id="BI-1")]
            ),
        )
        monkeypatch.setattr(
            project,
            "set_ip_secure_settings",
            lambda _device, **settings: changed.append(settings["interface_password"]),
        )
        tool = "project_set_ip_secure"
        await _error(client, tool, "at least one setting", node_id=node_id)
        await _error(
            client,
            tool,
            "no interface 'BI-9'",
            node_id=node_id,
            interface_ref_id="BI-9",
            interface_password="secret",
        )
        assert changed == []
        result = await _data(
            client,
            tool,
            node_id=node_id,
            interface_ref_id="BI-1",
            interface_password="secret",
        )
        assert result["status"] == "changed" and changed == [("BI-1", "secret")]


async def test_a_project_without_a_backbone_keeps_no_connection(tmp_path: Path) -> None:
    ctx, _saves = _ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _new(client, tmp_path)
        await _data(client, "connection_add_configured", host="192.0.2.1", name="Home")
        backbone = next(a for a in project.get_areas() if a.area_number == 0)
        await _data(client, "project_remove_area", area_id=backbone.id)
        await _error(
            client, "connection_set_project_connection", "no backbone", name="Home"
        )
