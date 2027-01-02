"""The MCP tools for the data points, tiles, rooms and timers beside the Gira logic."""

import base64
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError

from xknxeditor.gira_x1.service import GiraX1Service
from xknxeditor.gira_x1.tests.gpa_support import (
    HALL_LIGHT,
    LIGHT,
    LOCKED_GPA,
    SWITCH,
    write_gpa,
    write_gpa_with_secrets,
)
from xknxeditor.gira_x1.wiring import register_tools


def _context(tmp_path: Path) -> McpContext:
    ctx = _build_ctx(tmp_path)
    ctx.integrations = (GiraX1Service(),)
    ctx.integration_tools = (register_tools,)
    return ctx


async def _loaded(client: Client, tmp_path: Path) -> None:
    await _data(client, "gira_load_project", source=str(write_gpa(tmp_path)))


async def test_nothing_is_read_before_a_project_is_loaded(tmp_path: Path) -> None:
    async with Client(build_server(_context(tmp_path))) as client:
        for name in ("gira_list_datapoints", "gira_list_tiles", "gira_check_project"):
            with pytest.raises(ToolError, match="call gira_load_project first"):
                await client.call_tool(name, {})
        with pytest.raises(ToolError, match="call gira_load_project first"):
            await client.call_tool("gira_delete_tile", {"tile": "Kitchen"})


async def test_the_data_points_and_what_uses_them(tmp_path: Path) -> None:
    async with Client(build_server(_context(tmp_path))) as client:
        await _loaded(client, tmp_path)
        status = await _data(client, "gira_status")
        assert (status["datapoints"], status["tiles"], status["timers"]) == (4, 1, 1)
        assert status["password_protected"] is False
        every = await _data(client, "gira_list_datapoints")
        assert every["count"] == 4
        light = next(i for i in every["items"] if i["id"] == LIGHT)
        assert light["write_group_address"] == "1/2/3"
        assert light["read_group_address"] is None
        assert (light["tiles"], light["logic"]) == (1, 1)
        hall = await _data(client, "gira_list_datapoints", group_address="1/2/5")
        assert {i["name"] for i in hall["items"]} == {"Hall Light", "Hall Brightness"}
        unused = await _data(client, "gira_list_datapoints", unused_only=True, limit=1)
        assert (unused["count"], len(unused["items"])) == (2, 1)
        refs: dict[str, Any] = await _data(
            client, "gira_datapoint_references", datapoint="kitchen light"
        )
        assert [(u["tile"], u["slot"]) for u in refs["tile_uses"]] == [
            ("Kitchen Light", "OnOff")
        ]
        assert refs["tile_uses"][0]["rooms"] == ["Ground floor / Kitchen"]
        assert {u["page"] for u in refs["logic_uses"]} == {"Kitchen"}
        switch = await _data(client, "gira_datapoint_references", datapoint=SWITCH)
        assert switch["timer_uses"] == ["Morning"]
        with pytest.raises(ToolError, match="2 KNX data points match 'hall'"):
            await client.call_tool("gira_datapoint_references", {"datapoint": "hall"})


async def test_tiles_rooms_checks_and_records(tmp_path: Path) -> None:
    async with Client(build_server(_context(tmp_path))) as client:
        await _loaded(client, tmp_path)
        tiles = await _data(client, "gira_list_tiles", room="Kitchen")
        assert [t["name"] for t in tiles["items"]] == ["Kitchen Light"]
        assert (await _data(client, "gira_list_tiles", room="Hall"))["count"] == 0
        tile: dict[str, Any] = await _data(client, "gira_get_tile", tile="Kitchen")
        assert [s["datapoints"] for s in tile["slots"]] == [["Kitchen Light"], []]
        assert tile["users"] == ["Owner"]
        assert {p["name"] for p in tile["parameters"]} == {"Description", "ShowStatus"}
        places = await _data(client, "gira_list_places")
        assert {p["path"] for p in places["places"]} >= {"Ground floor / Kitchen"}
        assert places["users"] == ["Owner"]
        assert places["timers"][0]["datapoints"] == ["Kitchen Switch"]
        assert places["timers"][0]["schedules"][0]["time"] == "08:00:00"
        assert [s["internal_datapoints"] for s in tile["slots"]] == [[], []]
        check = await _data(client, "gira_check_project")
        assert check["type_clashes"] == [
            {"group_address": "1/2/5", "datapoints": ["Hall Light", "Hall Brightness"]}
        ]
        assert check["empty_slots"] == [{"tile": "Kitchen Light", "slot": "Status"}]
        log = await _data(client, "gira_change_log")
        assert log["items"][0]["author"] == "Installer"
        users = await _data(client, "gira_read_records", pattern=r"/users/\$[^/]+$")
        assert users["count"] == 2
        assert all("not-to-be-read" not in r["xml"] for r in users["records"])
        with pytest.raises(ToolError, match="is not a regular expression"):
            await client.call_tool("gira_read_records", {"pattern": "("})


async def test_names_taken_from_the_knx_project(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    async with Client(build_server(ctx)) as client:
        await _loaded(client, tmp_path)
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        for address, name in (("1/2/1", "Kitchen Switch"), ("1/2/3", "Ceiling Light")):
            await _data(
                client, "project_create_group_address", address=address, name=name
            )
        compared = await _data(client, "gira_compare_names")
        rows = {r["name"]: r for r in compared["items"]}
        assert rows["Kitchen Switch"]["status"] == "same"
        assert rows["Kitchen Light"]["new_name"] == "Ceiling Light"
        assert compared["counts"]["not_in_project"] == 2
        only = await _data(client, "gira_compare_names", status="different")
        assert [r["name"] for r in only["items"]] == ["Kitchen Light"]
        preview = await _data(client, "gira_take_names_from_project", dry_run=True)
        assert preview["changes"] == [
            "Renamed data point 'Kitchen Light' to 'Ceiling Light'"
        ]
        assert (await _data(client, "gira_status"))["unsaved_edits"] == 0
        done = await _data(
            client, "gira_take_names_from_project", datapoint_ids=[LIGHT]
        )
        assert (done["written"], done["unsaved_edits"]) == (1, 1)
        with pytest.raises(ToolError, match="no KNX data point with id nope"):
            await client.call_tool(
                "gira_take_names_from_project", {"datapoint_ids": ["nope"]}
            )
        moved = await _data(
            client,
            "gira_update_datapoint",
            datapoint="Hall Light",
            name="Hall Ceiling",
            write_group_address="1/2/3",
            read_group_address="0",
        )
        assert len(moved["changes"]) == 2
        hall = await _data(client, "gira_list_datapoints", search="hall ceiling")
        assert hall["items"][0]["write_group_address"] == "1/2/3"
        with pytest.raises(ToolError, match="not both"):
            await client.call_tool(
                "gira_update_datapoint",
                {
                    "datapoint": "Hall Ceiling",
                    "write_group_address": "1/2/3",
                    "write_group_address_id": 1,
                },
            )
    ctx.api.project.close()


async def test_tiles_changed_linked_copied_and_deleted(tmp_path: Path) -> None:
    async with Client(build_server(_context(tmp_path))) as client:
        await _loaded(client, tmp_path)
        await _data(
            client,
            "gira_update_tile",
            tile="Kitchen Light",
            name="Kitchen Ceiling",
            parameters={"ShowStatus": False},
        )
        tile = await _data(client, "gira_get_tile", tile="Kitchen Ceiling")
        assert {p["name"]: p["value"] for p in tile["parameters"]}["ShowStatus"] == (
            "False"
        )
        with pytest.raises(ToolError, match="is linked"):
            await client.call_tool(
                "gira_link_tile_datapoint",
                {"tile": "Kitchen Ceiling", "slot": "OnOff", "datapoint": HALL_LIGHT},
            )
        await _data(
            client,
            "gira_link_tile_datapoint",
            tile="Kitchen Ceiling",
            slot="Status",
            datapoint="Kitchen Light",
        )
        # Two slots of one tile; found by its words in any order.
        light = await _data(client, "gira_list_datapoints", search="light kitchen")
        assert [(i["name"], i["tiles"]) for i in light["items"]] == [
            ("Kitchen Light", 1)
        ]
        refs = await _data(
            client, "gira_datapoint_references", datapoint="Kitchen Light"
        )
        assert [u["slot"] for u in refs["tile_uses"]] == ["OnOff", "Status"]
        created = await _data(
            client,
            "gira_create_tile",
            like="Kitchen Ceiling",
            name="Hall Light",
            datapoints={"OnOff": HALL_LIGHT},
            room="Hall",
        )
        new_id = created["created"]["tile"]
        listed = await _data(client, "gira_list_tiles", room="Hall")
        assert [t["id"] for t in listed["items"]] == [new_id]
        preview = await _data(client, "gira_delete_tile", tile=new_id, dry_run=True)
        assert preview["removed"] > 0
        assert (await _data(client, "gira_list_tiles"))["count"] == 2
        await _data(client, "gira_delete_tile", tile=new_id)
        assert (await _data(client, "gira_list_tiles"))["count"] == 1
        with pytest.raises(ToolError, match="no tile matches 'Garage'"):
            await client.call_tool("gira_delete_tile", {"tile": "Garage"})
        saved = await _data(
            client, "gira_save_project", path=str(tmp_path / "edited.gpa")
        )
        assert "edited.gpa" in saved


async def test_edits_while_clients_may_only_read(tmp_path: Path) -> None:
    ctx = _context(tmp_path)
    ctx.read_only = lambda: True
    service = ctx.integrations[0]
    assert isinstance(service, GiraX1Service)
    service.load(str(write_gpa(tmp_path)))
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match="read only"):
            await client.call_tool("gira_load_project", {"source": "x1"})
        arguments = {"datapoint": "Kitchen Light", "name": "Ceiling"}
        with pytest.raises(ToolError, match="read only"):
            await client.call_tool("gira_update_datapoint", arguments)
        preview = await _data(
            client, "gira_update_datapoint", **arguments, dry_run=True
        )
        assert preview["dry_run"] and preview["changes"]
        assert (await _data(client, "gira_status"))["unsaved_edits"] == 0


async def test_a_file_with_a_password_is_opened_in_the_device_editor(
    tmp_path: Path,
) -> None:
    locked = tmp_path / "locked.gpa"
    locked.write_bytes(base64.b64decode(LOCKED_GPA))
    async with Client(build_server(_context(tmp_path))) as client:
        with pytest.raises(ToolError, match="Gira X1 tab of the device editor"):
            await client.call_tool("gira_load_project", {"source": str(locked)})


async def test_records_of_logic_nodes_show_no_secret(tmp_path: Path) -> None:
    async with Client(build_server(_context(tmp_path))) as client:
        source = str(write_gpa_with_secrets(tmp_path))
        await _data(client, "gira_load_project", source=source)
        found = await _data(client, "gira_read_records", pattern="logicnodes")
        shown = "".join(record["xml"] for record in found["records"])
        assert "sample" not in shown
        assert 'Value="http://***@cam/?token=***"' in shown
        assert 'Value="42"' in shown
