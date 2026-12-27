"""Numbers, names and types KNX does not allow are refused by the tools and by project_batch
(#1052), and change nothing; what the window accepts and what is in a project stay."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.project_tools_support import _device, _error, _server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from xknxeditor.app.dpt import DPT

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_LONGEST = "x" * 255
_TOO_LONG = "x" * 256


async def _new(client: Client, tmp_path: Path) -> None:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))


async def _refused_op(client: Client, op: str, match: str, **params: Any) -> None:
    """The op is refused, by the dry run too, and an op before it is rolled back."""
    operations = [
        {"op": "create_area", "params": {"area_number": 14}},
        {"op": op, "params": params},
    ]
    checks = await _data(client, "project_batch", operations=operations, dry_run=True)
    assert [r["valid"] for r in checks["results"]] == [True, False], params
    assert match in checks["results"][1]["issue"]
    applied = await _data(client, "project_batch", operations=operations)
    assert applied["rolled_back"]
    assert [r["status"] for r in applied["results"]] == ["ok", "error"]
    assert match in applied["results"][1]["error"]


async def _op(client: Client, op: str, **params: Any) -> dict[str, Any]:
    result = await _data(
        client, "project_batch", operations=[{"op": op, "params": params}]
    )
    return result["results"][0]


@pytest.mark.parametrize("number", [16, 99, -1])
async def test_an_area_or_a_line_number_out_of_range(
    tmp_path: Path, number: int
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        area_id = (await _data(client, "project_create_area", area_number=3))["area_id"]
        before = project.cursor
        for kind, more in (("area", {}), ("line", {"area_id": area_id})):
            reason = f"{kind} number {number} is not a number from 0 to 15"
            args: dict[str, Any] = {f"{kind}_number": number, **more}
            await _error(client, f"project_create_{kind}", reason, **args)
            await _refused_op(client, f"create_{kind}", reason, **args)
        assert project.cursor == before
        assert 14 not in {a.area_number for a in project.get_areas()}
        for area, line in ((number, 0), (3, number)):
            media = await _data(
                client, "project_line_media", area_number=area, line_number=line
            )
            assert media == {"media": []}


@pytest.mark.parametrize("number", ["5", 5.5, True, None])
async def test_a_batch_takes_only_a_whole_number(tmp_path: Path, number: Any) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        area_id = project.get_areas()[0].id
        before = project.cursor
        reason = "is not a number from 0 to 15"
        await _refused_op(client, "create_area", reason, area_number=number)
        await _refused_op(
            client, "create_line", reason, area_id=area_id, line_number=number
        )
        assert project.cursor == before


async def test_the_first_and_the_last_number_are_taken(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        area = await _op(client, "create_area", area_number=15)
        area_id = area["result"]["area_id"]
        for number in (0, 15):
            line = await _op(client, "create_line", area_id=area_id, line_number=number)
            assert line["status"] == "ok"
        assert [n.line_number for n in project.get_lines(area_id)] == [0, 15]
        missing = await _op(client, "create_line", area_id=9999, line_number=1)
        assert missing["error"] == "no area with id 9999"


async def _named(client: Client) -> dict[str, dict[str, Any]]:
    """Per tool that takes a name (a role, a number that is a text), its other arguments."""

    async def made(tool: str, key: str, **args: Any) -> int:
        return (await _data(client, tool, **args))[key]

    node = {"node_id": await _device(client)}
    area = await made("project_create_area", "area_id", area_number=3)
    line = await made("project_create_line", "line_id", area_id=area, line_number=1)
    segment = await made("project_add_segment", "id", line_id=line)
    ga = await made("project_create_group_address", "group_address_id", address="1/1/1")
    groups = (await _data(client, "project_list_group_ranges"))["items"]
    middle = next(g["id"] for g in groups if g["depth"] == 1)
    building = await made(
        "project_create_space", "space_id", space_type="Building", name="B"
    )
    room = await made(
        "project_create_space",
        "space_id",
        space_type="Room",
        name="R",
        parent_id=building,
    )
    function = await made(
        "project_create_function",
        "function_id",
        space_id=room,
        name="F",
        function_type="FT-0",
    )
    trade = await made("project_create_trade", "id", name="T")
    return {
        "project_rename_device": node,
        "project_set_additional_address": {**node, "index": 1, "address": None},
        "project_create_area": {"area_number": 5},
        "project_rename_area": {"area_id": area},
        "project_create_line": {"area_id": area, "line_number": 5},
        "project_rename_line": {"line_id": line},
        "project_add_segment": {"line_id": line},
        "project_rename_segment": {"segment_id": segment},
        "project_create_group_address": {"address": "1/1/5"},
        "project_rename_group_address": {"group_address_id": ga},
        "project_create_group_range": {},
        "project_rename_group_range": {"group_range_id": middle},
        "project_add_group_addresses": {"group_range_id": middle},
        "project_create_space": {"space_type": "Building"},
        "project_rename_space": {"space_id": building},
        "project_create_function": {"space_id": room, "function_type": "FT-1"},
        "project_rename_function": {"function_id": function},
        "project_create_trade": {},
        "project_set_trade": {"trade_id": trade},
        # Not "name", see below.
        "project_add_function_group_address": {
            "function_id": function,
            "group_address_id": ga,
        },
        "project_set_number": {"kind": "space", "element_id": building},
    }


_OTHER_PARAM = {
    "project_add_function_group_address": "role",
    "project_set_number": "number",
}


async def test_a_name_has_at_most_255_characters(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        tools = await _named(client)
        product = (await _data(client, "catalog_list_products"))["items"][0]
        tools["project_add_device"] = {"product_ref_id": product["product_ref_id"]}
        for tool, args in tools.items():
            param = _OTHER_PARAM.get(tool, "name")
            before = project.cursor
            await _error(client, tool, "at most 255", **args, **{param: _TOO_LONG})
            assert project.cursor == before, tool
            await _data(client, tool, **args, **{param: _LONGEST})
            assert project.cursor != before, tool

        # The project's own is shorter.
        await _error(client, "project_set_name", "at most 50", name="x" * 51)
        assert (await _data(client, "project_set_name", name="x" * 50))["name"]


async def test_a_name_in_a_batch(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        tools = await _named(client)
        product = (await _data(client, "catalog_list_products"))["items"][0]
        ops = {
            op: tools[f"project_{op}"]
            for op in (
                "rename_device",
                "create_area",
                "create_line",
                "create_group_address",
                "rename_group_address",
                "rename_group_range",
                "rename_function",
            )
        }
        ops["add_device"] = {"product_ref_id": product["product_ref_id"]}
        for op, args in ops.items():
            before = project.cursor
            await _refused_op(client, op, "at most 255", **args, name=_TOO_LONG)
            await _refused_op(client, op, "name must be a text", **args, name=5)
            assert project.cursor == before, op
            assert (await _op(client, op, **args, name=_LONGEST))["status"] == "ok", op
        for op in ("rename_group_address", "rename_group_range", "rename_function"):
            await _refused_op(client, op, "name must be a text", **ops[op], name=None)
        for op, args in (
            ("rename_device", ops["rename_device"]),
            ("set_description", {"kind": "area", "element_id": 1}),
        ):
            await _refused_op(
                client, op, "description must be a text", **args, description=5
            )


async def test_names_of_group_addresses_made_for_group_objects(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        node = await _device(client)
        listed = await _data(client, "project_list_com_objects", node_id=node)
        refs = [co["ref_id"] for co in listed["items"] if co["linkable"]][:2]
        create = "project_create_group_addresses_for_com_objects"
        args = {"node_id": node, "com_object_ref_ids": refs[:1]}
        await _error(client, create, "at most 255", **args, name_template=_TOO_LONG)
        # What the placeholders make longer is cut, as Extended Copy does.
        await _data(client, create, **args, name_template="x" * 248 + "{n:010}")
        assert [g.name for g in project.group_addresses] == ["x" * 248 + "0" * 7]

        pair = {
            "source_node_id": node,
            "source_com_object_ref_id": refs[0],
            "target_node_id": node,
            "target_com_object_ref_id": refs[1],
        }
        link = "project_link_com_objects"
        await _error(client, link, "at most 255", pairs=[{**pair, "name": _TOO_LONG}])
        assert len(project.group_addresses) == 1
        done = await _data(client, link, pairs=[{**pair, "name": _LONGEST}])
        assert done["linked"] == 1


async def test_an_export_lists_the_names_that_are_too_long(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        area = project.get_areas()[0]
        dest = str(tmp_path / "out.knxproj")
        exported = await _data(client, "project_export_knxproj", dest=dest)
        assert "long_names" not in exported
        # As an import stores it.
        project.rename_area(area.id, area.name, _TOO_LONG)
        exported = await _data(client, "project_export_knxproj", dest=dest)
        assert exported["status"] == "exported"
        assert exported["long_names"] == [
            {
                "kind": "area name",
                "element_id": area.id,
                "name": _TOO_LONG,
                "length": 256,
                "limit": 255,
            }
        ]
        assert "long_names are longer" in exported["warning"]


async def test_the_project_itself_still_takes_a_longer_name(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        area = project.get_areas()[0]
        project.rename_area(area.id, area.name, _TOO_LONG)
        assert project.get_areas()[0].name == _TOO_LONG


async def test_a_batch_takes_only_true_or_false(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _new(client, tmp_path)
        node = await _device(client)
        listed = await _data(client, "project_list_com_objects", node_id=node)
        ref = next(co["ref_id"] for co in listed["items"] if co["linkable"])
        ga = project.create_group_address("1/1/1", "A")
        co = {"node_id": node, "com_object_ref_id": ref}
        before = project.cursor
        for op, param, args in (
            ("set_com_object_flag", "value", {**co, "flag": "update"}),
            ("set_group_address_central", "central", {"group_address_id": ga}),
            (
                "set_group_address_written_by_another_program",
                "written",
                {"group_address_id": ga},
            ),
            ("link_com_object", "is_sending", {**co, "group_address_id": ga}),
            ("set_parameter", "confirm", {"node_id": node, "label": "x", "value": "1"}),
        ):
            # "false" was taken as true.
            for value in ("false", 7):
                await _refused_op(
                    client,
                    op,
                    f"{param} must be true or false",
                    **args,
                    **{param: value},
                )
        assert project.cursor == before
        linked = await _op(
            client, "link_com_object", **co, group_address_id=ga, is_sending=None
        )
        assert linked["status"] == "ok"


def _master() -> Any:
    """Master data with the types 1.* and 1.001."""
    subtype = SimpleNamespace(id="DPST-1-1", text="switch")
    main = SimpleNamespace(
        number=1,
        text="1-bit",
        datapoint_subtypes=SimpleNamespace(datapoint_subtype=[subtype]),
    )
    return SimpleNamespace(
        raw=SimpleNamespace(datapoint_types=SimpleNamespace(datapoint_type=[main]))
    )


async def test_a_datapoint_type_the_master_data_does_not_have(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.connection.master = _master()
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _new(client, tmp_path)
        node = await _device(client)
        listed = await _data(client, "project_list_com_objects", node_id=node)
        ref = next(co["ref_id"] for co in listed["items"] if co["linkable"])
        co = {"node_id": node, "com_object_ref_id": ref}
        ga = project.create_group_address("1/1/1", "A")
        properties = "project_set_com_object_properties"
        before = project.cursor
        for dpt in ("0", "1.999", "DPST-99999-1"):
            reason = f"no datapoint type '{dpt}' in the KNX master data"
            await _error(
                client, "project_create_group_address", reason, address="1/1/2", dpt=dpt
            )
            await _error(
                client,
                "project_set_group_address_dpt",
                reason,
                group_address_id=ga,
                dpt=dpt,
            )
            await _error(
                client,
                properties,
                reason,
                **co,
                description="Not stored either",
                datapoint_type=dpt,
            )
            for op, args in (
                ("create_group_address", {"address": "1/1/2"}),
                ("set_group_address_dpt", {"group_address_id": ga}),
            ):
                assert (await _op(client, op, **args, dpt=dpt))["error"] == reason
        await _refused_op(
            client,
            "set_group_address_dpt",
            "dpt must be a text",
            group_address_id=ga,
            dpt=5,
        )
        assert project.cursor == before

        for dpt in ("1.001", "DPT-1", None):
            done = await _op(
                client, "set_group_address_dpt", group_address_id=ga, dpt=dpt
            )
            assert done["status"] == "ok"
        await _data(client, properties, **co, datapoint_type="1.001")
        await _data(client, properties, **co, datapoint_type="")
        # One the application offers for the object, as the window's list does.
        device = project.find_device_by_node_id(node)
        assert device is not None
        found = device.find_com_object(ref)
        assert found is not None
        found.supported_dpts.append(DPT(7, 1, "", ""))
        await _data(client, properties, **co, datapoint_type="7.001")
