"""The SmartTouch MCP tools and batch op run the project service's operations: one undo step
each, addressed by node_id or individual address."""

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.tests.smarttouch_support import synthetic_app

_TOOLS = {
    "project_smarttouch": (True, False),
    "project_smarttouch_add": (False, False),
    "project_smarttouch_rename": (False, False),
    "project_smarttouch_move": (False, False),
    "project_smarttouch_move_control": (False, False),
    "project_smarttouch_resize_control": (False, False),
    "project_smarttouch_set_mounting": (False, True),
    "project_smarttouch_set_alarms_enabled": (False, False),
    "project_smarttouch_delete": (False, True),
    "project_smarttouch_parameters": (True, False),
    "project_smarttouch_set_parameter": (False, False),
    "project_smarttouch_export_project": (False, True),
    "project_smarttouch_import_project": (False, True),
    "project_smarttouch_export_pid": (False, True),
    "project_smarttouch_clear_all": (False, True),
    "project_smarttouch_repair": (False, False),
    "project_smarttouch_copy": (False, False),
    "project_smarttouch_cut": (False, True),
    "project_smarttouch_add_favourite": (False, False),
    "project_smarttouch_rename_favourite": (False, False),
    "project_smarttouch_delete_favourite": (False, True),
    "project_smarttouch_place_favourite": (False, False),
    "project_smarttouch_import_building": (False, False),
}


@pytest.fixture
def panel_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    app = synthetic_app()
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "SmartTouch", app)
    assert node_id is not None
    yield build_server(ctx), project, node_id
    project.close()


async def _error(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


async def test_tools_state_what_they_do(panel_server) -> None:
    server, _project, _node_id = panel_server
    async with Client(server) as client:
        tools = {t.name: t for t in await client.list_tools()}
    for name, (read_only, destructive) in _TOOLS.items():
        hints = tools[name].annotations
        assert hints is not None, name
        assert (hints.read_only_hint, hints.destructive_hint) == (
            read_only,
            destructive,
        )
        assert hints.open_world_hint is False, name
        properties = set(tools[name].input_schema["properties"])
        assert {"node_id", "device_address"} <= properties, name


async def test_every_operation_through_the_tools(panel_server) -> None:
    server, project, node_id = panel_server
    address = project.find_device_by_node_id(node_id).individual_address
    async with Client(server) as client:
        read = await _data(client, "project_smarttouch", device_address=address)
        assert read == await _data(client, "project_smarttouch", node_id=node_id)
        assert read["has_main_homepage"] is False

        async def step(tool: str, **args: Any) -> dict[str, Any]:
            before = project.cursor
            result = await _data(client, tool, device_address=address, **args)
            assert project.cursor == before + 1, tool
            assert result["panel"] == project.smarttouch(node_id), tool
            return result

        assert (await step("project_smarttouch_add", kind="main_homepage"))[
            "id"
        ] == 1000
        assert (await step("project_smarttouch_add", kind="page"))["id"] == 10100
        floor = (await step("project_smarttouch_add", kind="floor", name="EG"))["id"]
        room = await step("project_smarttouch_add", kind="room", parent_id=floor)
        assert room["id"] == 10000
        assert room["panel"]["floors"][0]["rooms"][0]["pages"][0]["id"] == 10200
        await _error(
            client,
            "project_smarttouch_add",
            "a control needs function_code and position",
            node_id=node_id,
            kind="control",
        )
        control = await step(
            "project_smarttouch_add",
            kind="control",
            parent_id=1000,
            function_code=1,
            position=0,
            name="Licht",
        )
        assert control["id"] == 1011
        renamed = await step("project_smarttouch_rename", item_id=10000, name="Küche")
        assert renamed["id"] == 10000
        assert renamed["panel"]["floors"][0]["rooms"][0]["name"] == "Küche"
        moved = await step(
            "project_smarttouch_move", item_id=10000, index=0, parent_id=1000
        )
        assert [r["id"] for r in moved["panel"]["rooms"]] == [10000]
        placed = await step(
            "project_smarttouch_move_control", control_id=1011, position=5
        )
        assert placed["panel"]["homepages"][0]["controls"][0]["position"] == 5
        wide = await step(
            "project_smarttouch_resize_control", control_id=1011, columns=2
        )
        assert wide["panel"]["homepages"][0]["controls"][0]["columns"] == 2
        await _error(
            client,
            "project_smarttouch_add",
            "not enabled",
            device_address=address,
            kind="alarm",
        )
        enabled = await step("project_smarttouch_set_alarms_enabled", enabled=True)
        assert enabled["id"] is None and enabled["panel"]["alarms_enabled"]
        assert (await step("project_smarttouch_add", kind="alarm"))["id"] == 5201
        assert (await step("project_smarttouch_add", kind="logic_function"))[
            "id"
        ] == 5100
        deleted = await step("project_smarttouch_delete", item_id=10000)
        assert deleted["id"] == 10000 and deleted["panel"]["rooms"] == []
        await _error(
            client,
            "project_smarttouch_delete",
            "cannot be deleted",
            node_id=node_id,
            item_id=1000,
        )
        # A SmartTouch 7 has no time programs or RTCs of its own and no mounting position.
        await _error(
            client,
            "project_smarttouch_add",
            "no time programs",
            node_id=node_id,
            kind="time_program",
        )
        await _error(
            client,
            "project_smarttouch_set_mounting",
            "no mounting position",
            node_id=node_id,
            vertical=True,
        )


async def test_batch_edits_roll_back_together(panel_server) -> None:
    server, project, node_id = panel_server
    async with Client(server) as client:
        start = project.cursor
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_smarttouch",
                    "params": {"node_id": node_id, "action": "add", "kind": kind},
                }
                for kind in ("main_homepage", "floor")
            ]
            + [
                {
                    "op": "edit_smarttouch",
                    "params": {
                        "node_id": node_id,
                        "action": "add",
                        "kind": "control",
                        "function_code": 4,
                        "position": position,
                    },
                }
                for position in (0, 8)
            ]
            + [
                {
                    "op": "edit_smarttouch",
                    "params": {
                        "node_id": node_id,
                        "action": "rename",
                        "item_id": 3001,
                        "name": "Ground",
                    },
                }
            ],
        )
        assert result["applied"] and result["failed"] == 0
        assert [r["result"]["id"] for r in result["results"]] == [
            1000,
            3001,
            1011,
            1012,
            3001,
        ]
        assert project.cursor == start + 5
        panel = project.smarttouch(node_id)
        assert panel["floors"][0]["name"] == "Ground"
        assert [c["position"] for c in panel["homepages"][0]["controls"]] == [0, 8]

        before = project.cursor
        failed = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_smarttouch",
                    "params": {"node_id": node_id, "action": "delete", "item_id": 1011},
                },
                {
                    "op": "edit_smarttouch",
                    "params": {"node_id": node_id, "action": "move", "item_id": 3001},
                },
            ],
        )
        assert failed["rolled_back"] and "missing params: index" in str(failed)
        assert project.cursor == before
        assert len(project.smarttouch(node_id)["homepages"][0]["controls"]) == 2
        unknown = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_smarttouch",
                    "params": {"node_id": node_id, "action": "add", "kind": "sofa"},
                }
            ],
        )
        assert "kind must be one of" in str(unknown)


async def test_item_parameters_read_and_set(panel_server) -> None:
    server, project, node_id = panel_server
    address = project.find_device_by_node_id(node_id).individual_address
    project.smarttouch_add_main_homepage(node_id)
    project.smarttouch_add_control(node_id, 1000, 1, 0)
    project.smarttouch_add_control(node_id, 1000, 1, 1)
    instance = project.smarttouch(node_id)["homepages"][0]["controls"][0]["instance"]
    async with Client(server) as client:
        read = await _data(
            client, "project_smarttouch_parameters", item_id=1011, node_id=node_id
        )
        assert read == await _data(
            client,
            "project_smarttouch_parameters",
            item_id=1011,
            device_address=address,
        )
        rows = {r["ref_id"]: r for r in read["parameters"]}
        assert rows and all(ref.startswith(f"{instance}_") for ref in rows)
        name = rows[f"{instance}_P-5_R-5"]
        assert (name["value"], name["writable"], name["widget"]["type"]) == (
            "Switch",
            True,
            "text",
        )
        page = await _data(
            client, "project_smarttouch_parameters", item_id=1000, node_id=node_id
        )
        application = next(r for r in page["parameters"] if r["label"] == "Application")
        assert not application["writable"] and application["widget"]["type"] == "enum"
        assert not any(r["ref_id"].startswith(instance) for r in page["parameters"])
        settings = await _data(
            client, "project_smarttouch_parameters", channel=4400, node_id=node_id
        )
        assert settings["channel"] == 4400 and settings["parameters"]
        for args, match in (
            ({}, "pass item_id or channel"),
            ({"item_id": 1011, "channel": 4400}, "pass item_id or channel"),
            ({"item_id": 4711}, "No page, room"),
            ({"channel": 3000}, "no settings 3000"),
        ):
            await _error(
                client, "project_smarttouch_parameters", match, node_id=node_id, **args
            )

        before = project.cursor
        result = await _data(
            client,
            "project_smarttouch_set_parameter",
            device_address=address,
            ref_id=f"{instance}_P-5_R-5",
            value="Lamp",
        )
        assert project.cursor == before + 1
        assert result["value"] == "Lamp"
        assert result["panel"]["homepages"][0]["controls"][0]["name"] == "Lamp"
        # Two columns would overlap the control beside it.
        await _error(
            client,
            "project_smarttouch_set_parameter",
            "overlaps",
            node_id=node_id,
            ref_id=f"{instance}_P-8_R-8",
            value="1",
        )
        await _error(
            client,
            "project_smarttouch_set_parameter",
            "kept by the configuration",
            node_id=node_id,
            ref_id=application["ref_id"],
            value="0",
        )
        assert project.cursor == before + 1
        batch = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_smarttouch",
                    "params": {
                        "node_id": node_id,
                        "action": "set_parameter",
                        "ref_id": f"{instance}_P-5_R-5",
                        "value": "Ceiling",
                    },
                }
            ],
        )
        assert batch["applied"] and batch["results"][0]["result"]["id"] is None
    assert project.smarttouch(node_id)["homepages"][0]["controls"][0]["name"] == (
        "Ceiling"
    )


async def test_other_devices_are_refused(tmp_path: Path) -> None:
    from editor_mcp.tests.server_support import _FIXTURE

    if not _FIXTURE.exists():
        pytest.skip("knxprod fixture missing")
    ctx = _build_ctx(tmp_path)
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        products = (await _data(client, "catalog_list_products"))["items"]
        node_id = (
            await _data(
                client,
                "project_add_device",
                product_ref_id=products[0]["product_ref_id"],
            )
        )["node_id"]
        await _error(
            client,
            "project_smarttouch",
            "not a touch panel",
            node_id=node_id,
        )
        await _error(
            client,
            "project_smarttouch_add",
            "not a touch panel",
            node_id=node_id,
            kind="main_homepage",
        )
    ctx.api.project.close()


async def test_toolbar_through_the_tools(panel_server, tmp_path: Path) -> None:
    server, project, node_id = panel_server
    address = project.find_device_by_node_id(node_id).individual_address
    project.smarttouch_add_main_homepage(node_id)
    project.smarttouch_add_control(node_id, 1000, 1, 0, "Light")
    building = project.create_space(None, "Building", "House")
    floor = project.create_space(building, "Floor", "Ground")
    project.create_space(floor, "Room", "Kitchen")
    async with Client(server) as client:

        async def step(tool: str, **args: Any) -> dict[str, Any]:
            before = len(project.history())
            result = await _data(client, tool, device_address=address, **args)
            assert len(project.history()) == before + 1, tool
            assert result["panel"] == project.smarttouch(node_id), tool
            return result

        copy = await step(
            "project_smarttouch_copy", item_id=1011, target_id=1000, position=2
        )
        assert copy["id"] == 1012
        assert [c["name"] for c in copy["panel"]["homepages"][0]["controls"]] == [
            "Light",
            "Light",
        ]
        cut = await step(
            "project_smarttouch_cut", item_id=1012, target_id=1000, position=8
        )
        assert cut["panel"]["homepages"][0]["controls"][1]["position"] == 8
        favourite = await step(
            "project_smarttouch_add_favourite", control_id=1011, name="Mine"
        )
        assert favourite["id"] == 1
        assert favourite["panel"]["favourites"][0]["name"] == "Mine"
        await step("project_smarttouch_rename_favourite", index=1, name="Ours")
        placed = await step(
            "project_smarttouch_place_favourite", index=1, page_id=1000, position=12
        )
        assert placed["panel"]["homepages"][0]["controls"][2]["name"] == "Ours"
        await step("project_smarttouch_delete_favourite", index=1)
        structure = await _data(client, "project_smarttouch_building_structure")
        assert [e["floor"]["name"] for e in structure["structure"]] == ["Ground"]
        imported = await step("project_smarttouch_import_building")
        assert imported["floors"] == [3001] and imported["skipped"] == []
        assert imported["panel"]["floors"][0]["rooms"][0]["name"] == "Kitchen"

        target = tmp_path / "panel.stpl"
        exported = await _data(
            client,
            "project_smarttouch_export_project",
            node_id=node_id,
            path=str(target),
        )
        assert exported["bytes"] == target.stat().st_size
        cleared = await step("project_smarttouch_clear_all")
        assert cleared["panel"]["floors"] == []
        repaired = await _data(client, "project_smarttouch_repair", node_id=node_id)
        assert repaired["changed"] is False
        restored = await step(
            "project_smarttouch_import_project", path=str(target), assignments=True
        )
        assert restored["linked"] == 0
        assert restored["panel"]["floors"][0]["rooms"][0]["name"] == "Kitchen"
        image = await _data(
            client, "project_smarttouch_export_pid", node_id=node_id, path=str(tmp_path)
        )
        assert image["file_name"] == "010101.pid"
        assert Path(image["path"]) == tmp_path / "010101.pid"
        assert (tmp_path / "010101.pid").stat().st_size == image["bytes"]
        await _error(
            client,
            "project_smarttouch_cut",
            "cannot be cut",
            node_id=node_id,
            item_id=3001,
            target_id=1000,
        )


async def test_batch_copies_and_places(panel_server) -> None:
    server, project, node_id = panel_server
    project.smarttouch_add_main_homepage(node_id)
    project.smarttouch_add_control(node_id, 1000, 1, 0, "Light")

    def edit(action: str, **params: Any) -> dict[str, Any]:
        return {
            "op": "edit_smarttouch",
            "params": {"node_id": node_id, "action": action, **params},
        }

    async with Client(server) as client:
        result = await _data(
            client,
            "project_batch",
            operations=[
                edit("copy", item_id=1011, target_id=1000, position=4),
                edit("add_favourite", control_id=1011),
                edit("place_favourite", index=1, page_id=1000, position=8),
                edit("rename_favourite", index=1, name="Wide"),
                edit("cut", item_id=1012, target_id=1000, position=12),
                edit("delete_favourite", index=1),
                edit("repair"),
            ],
        )
        assert result["applied"] and result["failed"] == 0
        assert [r["result"]["id"] for r in result["results"]] == [
            1012,
            1,
            1013,
            1,
            1012,
            1,
            None,
        ]
        panel = project.smarttouch(node_id)
        assert [
            (c["name"], c["position"]) for c in panel["homepages"][0]["controls"]
        ] == [
            ("Light", 0),
            ("Light", 12),
            ("Light Template 1", 8),
        ]
        assert panel["favourites"] == []


@pytest.fixture
def family_server(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from xknxeditor.app.plugins.project.tests.smarttouch_families_support import (
        _application,
    )

    app = _application(request.param)
    if app is None:
        pytest.skip(f"Local application unavailable: {request.param}")
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "project.xknx")
    monkeypatch.setattr(project, "_second_application_source", lambda _: None)
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "Panel", app)
    assert node_id is not None
    yield build_server(ctx), project, node_id
    project.close()


@pytest.mark.parametrize(
    "family_server", ["M-0007_A-4110-11-BE56-O0225"], indirect=True
)
async def test_roomtouch_mounting_through_the_tools(family_server) -> None:
    server, project, node_id = family_server
    async with Client(server) as client:
        read = await _data(client, "project_smarttouch", node_id=node_id)
        assert read["family"] == "roomtouch" and read["can_rotate"]
        before = project.cursor
        mounted = await _data(
            client, "project_smarttouch_set_mounting", node_id=node_id, vertical=True
        )
        assert project.cursor == before + 1
        assert mounted["panel"]["vertical"] and mounted["panel"]["has_main_homepage"]
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_smarttouch",
                    "params": {
                        "node_id": node_id,
                        "action": "set_mounting",
                        "vertical": False,
                    },
                }
            ],
        )
        assert result["ok"], result
        assert not project.smarttouch(node_id)["vertical"]


@pytest.mark.parametrize("family_server", ["M-0007_A-6136-70-758A"], indirect=True)
async def test_smarttouch_10_rtc_through_the_tools(family_server) -> None:
    server, _project, node_id = family_server
    async with Client(server) as client:
        await _data(
            client, "project_smarttouch_add", node_id=node_id, kind="main_homepage"
        )
        added = await _data(
            client, "project_smarttouch_add", node_id=node_id, kind="rtc_internal"
        )
        assert added["id"] == 5020
        renamed = await _data(
            client,
            "project_smarttouch_rename",
            node_id=node_id,
            item_id=5020,
            name="Living",
        )
        assert [f["name"] for f in renamed["panel"]["rtc_internals"]] == ["Living"]
        control = await _data(
            client,
            "project_smarttouch_add",
            node_id=node_id,
            kind="control",
            parent_id=1000,
            function_code=1,
            position=0,
        )
        resized = await _data(
            client,
            "project_smarttouch_resize_control",
            node_id=node_id,
            control_id=control["id"],
            columns=2,
            rows=2,
        )
        (item,) = resized["panel"]["homepages"][0]["controls"]
        assert (item["columns"], item["rows"]) == (2, 2)


async def test_an_empty_name_an_item_does_not_take_is_told(
    panel_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An RTC keeps its name when it is renamed to an empty one: that is no success (#1031)."""
    server, project, node_id = panel_server
    read = {"homepages": [{"id": 1000, "name": ""}], "rtc_internals": []}
    read["rtc_internals"] = [{"id": 5000, "name": "RTC 1"}]
    monkeypatch.setattr(project, "smarttouch_rename", lambda *_args: None)
    monkeypatch.setattr(project, "smarttouch", lambda _node_id: read)
    async with Client(server) as client:
        tool = "project_smarttouch_rename"
        rtc = {"node_id": node_id, "item_id": 5000, "name": ""}
        await _error(client, tool, "item 5000 needs a name", **rtc)
        page = {**rtc, "item_id": 1000}
        assert (await _data(client, tool, **page))["id"] == 1000
        for params, status in ((rtc, "error"), (page, "ok")):
            result = await _data(
                client,
                "project_batch",
                operations=[
                    {"op": "edit_smarttouch", "params": {"action": "rename", **params}}
                ],
            )
            assert result["results"][0]["status"] == status


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("value", ["false", "true", 0, None])
@pytest.mark.parametrize(
    ("action", "param"),
    [("set_alarms_enabled", "enabled"), ("set_mounting", "vertical")],
)
async def test_batch_takes_only_true_or_false_for_a_switch(
    panel_server, action: str, param: str, value: object, dry_run: bool
) -> None:
    """The text "false" must not switch it on."""
    server, project, node_id = panel_server
    async with Client(server) as client:
        before, panel = project.cursor, project.smarttouch(node_id)
        result = await _data(
            client,
            "project_batch",
            operations=[
                {
                    "op": "edit_smarttouch",
                    "params": {"node_id": node_id, "action": action, param: value},
                }
            ],
            dry_run=dry_run,
        )
        assert f"{param} must be true or false (without quotes), not {value!r}" in [
            entry.get("issue") or entry.get("error") for entry in result["results"]
        ]
        assert (project.cursor, project.smarttouch(node_id)) == (before, panel)


async def test_batch_switches_the_alarms(panel_server) -> None:
    server, project, node_id = panel_server
    async with Client(server) as client:
        for enabled in (True, False):
            result = await _data(
                client,
                "project_batch",
                operations=[
                    {
                        "op": "edit_smarttouch",
                        "params": {
                            "node_id": node_id,
                            "action": "set_alarms_enabled",
                            "enabled": enabled,
                        },
                    }
                ],
            )
            assert result["failed"] == 0, result
            assert project.smarttouch(node_id)["alarms_enabled"] is enabled
