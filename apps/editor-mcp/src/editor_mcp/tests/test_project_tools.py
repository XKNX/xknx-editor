"""MCP tools for the Tools window, bulk group addresses, the Mass Linker and plugin parameters."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.project_tools_support import _device, _error, _server
from editor_mcp.tests.server_support import _FIXTURE, _data
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.project.generic_plugin_views import GenericPluginViews
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.tests.object_meaning_support import (
    SENDS_F,
    SWITCH,
    add_in_mode,
    link,
)
from xknxeditor.proj.models import Device as DeviceRow

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def test_extended_copy_replace_and_shift(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        await _data(client, "project_rename_device", node_id=node_id, name="Hall")
        copy = await _data(
            client,
            "project_extended_copy",
            node_ids=[node_id],
            count=2,
            devices={
                "rename": {"renaming": "replace", "find": "Hall", "replace": "Kitchen"}
            },
            associations="create",
        )
        assert copy["copied"] == 2
        assert len(copy["node_ids"]) == 2
        assert copy["errors"] == []
        names = [project.find_device_by_node_id(n).name for n in copy["node_ids"]]
        # Named as the device with the swap, no "(copy)"; the device links no group address,
        # so the copies get none.
        assert names == ["Kitchen", "Kitchen"]
        assert project.group_addresses == []
        await _error(
            client,
            "project_extended_copy",
            "count must be",
            node_ids=[node_id],
            count=0,
        )

        template = await _device(client, "1.1.20")
        replaced = await _data(
            client,
            "project_replace_device",
            node_id=node_id,
            template_node_id=template,
        )
        assert replaced == {
            "replaced": True,
            "mapped": 0,
            "errors": [],
            "differing_links": [],
            "devices_with_loaded_key": [],
        }
        assert project.find_device_by_node_id(node_id) is None
        await _error(
            client,
            "project_replace_device",
            "cannot replace itself",
            node_id=template,
            template_node_id=template,
        )

        shifted = await _data(
            client, "project_shift_individual_addresses", node_ids=[template], offset=5
        )
        assert shifted == {"changed": 1, "errors": []}
        assert project.find_device_by_node_id(template).individual_address == "1.1.25"
        clash = await _data(
            client,
            "project_shift_individual_addresses",
            node_ids=[template],
            offset=300,
        )
        assert clash["changed"] == 0
        assert clash["errors"]


async def test_replace_says_why_nothing_was_changed(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        template = await _device(client, "1.1.20")
        device = project.find_device_by_node_id(node_id)
        obj = next(c for c in device.get_visible_com_objects() if c.db_id is not None)
        ga = project.create_group_address("1/1/1", "Light")
        assert project.link_com_object_to_ga(obj.db_id, ga)
        project.set_project_password("test")
        project.set_secure_commissioning(device, True)
        project.set_group_address_security(ga, "On")
        before = project.history()
        result = await _data(
            client,
            "project_replace_device",
            node_id=node_id,
            template_node_id=template,
        )
        assert (result["replaced"], result["mapped"]) == (False, 0)
        (error,) = result["errors"]
        assert error.startswith(f"#{obj.number} {obj.name}")
        assert error.endswith(f", 1/1/1: {S.GA_SECURE_LINK_REFUSED}")
        assert project.history() == before


async def test_the_newest_device_can_be_replaced(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        template = await _device(client, "1.1.20")
        newest = await _device(client, "1.1.10")
        result = await _data(
            client,
            "project_replace_device",
            node_id=newest,
            template_node_id=template,
        )
        assert result == {
            "replaced": True,
            "mapped": 0,
            "errors": [],
            "differing_links": [],
            "devices_with_loaded_key": [],
        }
        assert project.find_device_by_node_id(newest) is None
        assert {d.individual_address for d in project.devices} == {"1.1.10", "1.1.20"}


async def test_change_application_returns_what_was_removed(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        # Another program of the device's hardware, with the same application.
        current = project.get_device_info(node_id).hardware2program_ref_id
        other = f"{current.split('_HP-')[0]}_HP-copy"
        with sqlite3.connect(tmp_path / "catalog.xknxcatalog") as con:
            con.execute(
                "INSERT INTO hardware_programs"
                " (id, hardware_id, application_id, knxprod_path, registration_status)"
                " SELECT ?, hardware_id, application_id, '', 'Registered'"
                " FROM hardware_programs WHERE id = ?",
                (other, current),
            )
        project._catalog.refresh()
        device = project.find_device_by_node_id(node_id)
        obj = next(c for c in device.get_visible_com_objects() if c.db_id is not None)
        ga = project.create_group_address("1/1/1", "Light")
        assert project.link_com_object_to_ga(obj.db_id, ga)
        steps = len(project.history())

        lost = {
            "parameters": 0,
            "links": 1,
            "group_objects": 0,
            "channels": 0,
            "plugin_config": False,
        }
        programs = await _data(
            client, "project_list_application_programs", node_id=node_id
        )
        assert [p["hardware2program_ref_id"] for p in programs["items"]] == [other]
        assert programs["would_remove"] == lost
        assert len(project.get_assignments_for_ga(ga)) == 1

        # Made at once: no question an MCP client could not answer.
        changed = await _data(
            client,
            "project_change_application",
            node_id=node_id,
            hardware2program_ref_id=other,
        )
        assert changed["removed"] == lost
        assert project.get_assignments_for_ga(ga) == []
        assert len(project.history()) == steps + 1
        await _data(client, "project_undo")
        assert len(project.get_assignments_for_ga(ga)) == 1


async def test_extended_copy_gives_each_copy_its_name(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        await _data(client, "project_rename_device", node_id=node_id, name="Room 01 A")
        house = project.create_space(None, "Building", "House")
        room = project.create_space(house, "Room", "Room 01")
        pantry = project.create_space(house, "Room", "Pantry")
        assert room is not None and pantry is not None
        assert project.set_device_space(node_id, room) is None
        given: dict[str, Any] = {
            "space_ids": [room],
            "target_space_id": house,
            "copy_names": ["Kitchen", "Bath", "Hall"],
            "copy_names_find": "Room 01",
        }
        steps = len(project.history())
        # Without a count there are as many copies as names.
        shown = await _data(client, "project_extended_copy", preview=True, **given)
        assert "building_parts_without_text" not in shown["preview"]
        assert [r["name"] for r in shown["preview"]["building_parts"]] == [
            "Kitchen",
            "Bath",
            "Hall",
        ]
        assert len(project.history()) == steps
        copy = await _data(client, "project_extended_copy", **given)
        assert (copy["copied"], copy["errors"]) == (3, [])
        assert [project.find_device_by_node_id(n).name for n in copy["node_ids"]] == [
            "Kitchen A",
            "Bath A",
            "Hall A",
        ]
        assert len(project.history()) == steps + 1
        await _data(client, "project_undo")
        assert len(project.devices) == 1

        with_pantry = {**given, "space_ids": [room, pantry]}
        shown = await _data(
            client, "project_extended_copy", preview=True, **with_pantry
        )
        assert shown["preview"]["building_parts_without_text"] == ["Pantry"]

        for preview in (True, False):
            for text, changed in (
                ("3 names, 2 copies", {"count": 2}),
                ("name for each copy", {"copy_names": ["Kitchen", ""]}),
                ("name for each copy", {"copy_names": []}),
                ("names of the copies replace", {"copy_names_find": ""}),
            ):
                await _error(
                    client,
                    "project_extended_copy",
                    text,
                    preview=preview,
                    **{**given, **changed},
                )
        options = await _data(client, "project_get_extended_copy_options")
        assert not {"copy_names", "copy_names_find"} & set(options)
        # Without names and a count there is one copy, as before.
        copy = await _data(client, "project_extended_copy", node_ids=[node_id])
        assert copy["copied"] == 1


async def test_extended_copy_with_new_group_addresses(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        source = await _device(client, "1.1.10")
        objects = [
            co["ref_id"]
            for co in (await _data(client, "project_list_com_objects", node_id=source))[
                "items"
            ]
            if co["linkable"]
        ]
        await _data(
            client,
            "project_create_group_addresses_for_com_objects",
            node_id=source,
            com_object_ref_ids=objects[:1],
            start_address="1/1/10",
            name_template="Switch",
        )
        pages = {
            "main_groups": {"general": "create", "address": "offset", "value": 1},
            "middle_groups": {"general": "create"},
            "group_addresses": {
                "rename": {"extension": "suffix", "automatic": True, "start_value": "1"}
            },
        }
        preview = await _data(
            client,
            "project_extended_copy",
            device_addresses=["1.1.10"],
            count=2,
            associations="create",
            preview=True,
            **pages,
        )
        assert [
            (g["address"], g["name"]) for g in preview["preview"]["group_addresses"]
        ] == [("2/1/10", "Switch1"), ("3/1/10", "Switch1")]
        # Per copy its main group, then its middle group.
        assert [r["address"] for r in preview["preview"]["group_ranges"]] == [
            "2",
            "2/1",
            "3",
            "3/1",
        ]
        assert len(project.group_addresses) == 1  # the preview changes nothing

        copy = await _data(
            client,
            "project_extended_copy",
            device_addresses=["1.1.10"],
            count=2,
            associations="create",
            **pages,
        )
        assert copy["copied"] == 2 and copy["errors"] == []
        assert sorted(g.address for g in project.group_addresses) == [
            "1/1/10",
            "2/1/10",
            "3/1/10",
        ]
        await _data(client, "project_undo")
        assert len(project.group_addresses) == 1

        await _error(
            client,
            "project_extended_copy",
            "Fixed is not offered",
            node_ids=[source],
            group_addresses={"address": "fixed"},
        )
        await _error(
            client,
            "project_extended_copy",
            "unknown option",
            node_ids=[source],
            devices={"colour": "red"},
        )
        await _error(client, "project_extended_copy", "sources of one kind")
        await _error(
            client,
            "project_extended_copy",
            "sources of one kind",
            node_ids=[source],
            area_ids=[1],
        )
        options = await _data(client, "project_get_extended_copy_options")
        assert options["associations"] in ("keep", "create", "lose")
        assert {
            "areas",
            "lines",
            "segments",
            "devices",
            "associations",
            "keep_central",
            "main_groups",
            "middle_groups",
            "group_addresses",
            "building_parts",
            "trades",
            "pages",
        } <= set(options)
        assert options["pages"][:4] == ["areas", "lines", "segments", "devices"]


async def test_extended_copy_of_building_parts_lines_and_group_addresses(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        building = project.create_space(None, "Building", "House")
        room = project.create_space(building, "Room", "Kitchen")
        assert project.set_device_space(node_id, room) is None
        ga = project.create_group_address("1/1/10", "Light")
        function = project.create_function(room, "SwitchableLight", "Ceiling")
        project.add_function_group_address(function, ga, "SwitchOnOff")

        preview = await _data(
            client,
            "project_extended_copy",
            space_ids=[building],
            count=2,
            building_parts={"rename": {"extension": "suffix", "text": " B"}},
            preview=True,
        )
        assert [r["name"] for r in preview["preview"]["building_parts"]] == [
            "House B",
            "Kitchen B",
            "House B",
            "Kitchen B",
        ]
        assert [r["name"] for r in preview["preview"]["functions"]] == ["Ceiling"] * 2
        assert preview["preview"]["kept_group_addresses"] == ["1/1/10"]
        copy = await _data(
            client, "project_extended_copy", space_ids=[building], count=2
        )
        assert copy["copied"] == 2 and copy["errors"] == []
        assert copy["kept_group_addresses"] == ["1/1/10"]
        assert len(copy["ids"]) == 2 and len(copy["node_ids"]) == 2
        # The copies follow the building part they are in.
        spaces = {s.id for s in project._installation().spaces}  # pyright: ignore[reportPrivateUsage]
        assert set(copy["ids"]) <= spaces

        lines = await _data(
            client,
            "project_extended_copy",
            line_addresses=["1.1"],
            lines={"address": "start_with", "value": 7},
        )
        assert lines["errors"] == []
        # The device links no group address.
        assert lines["kept_group_addresses"] == []
        assert any(d.individual_address == "1.7.10" for d in project.devices), (
            "the line copy keeps the device number"
        )

        gas = await _data(
            client,
            "project_extended_copy",
            source_group_addresses=["1/1/10"],
            group_addresses={"address": "start_with", "value": 50},
        )
        assert gas["copied"] == 1
        assert "1/1/50" in {g.address for g in project.group_addresses}

        await _error(
            client,
            "project_extended_copy",
            "does not fit",
            space_ids=[building],
            target_line_id=1,
        )
        await _error(client, "project_extended_copy", "no line", line_addresses=["9.9"])
        options = await _data(
            client, "project_get_extended_copy_options", source="building_parts"
        )
        assert "functions" in options["pages"]
        await _error(
            client, "project_get_extended_copy_options", "unknown source", source="x"
        )


async def test_group_addresses_shift_create_and_mass_link(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        ga = (await _data(client, "project_create_group_address", address="1/1/1"))[
            "group_address_id"
        ]
        shifted = await _data(
            client, "project_shift_group_addresses", group_address_ids=[ga], offset=4
        )
        assert shifted == {"changed": 1, "errors": []}
        assert project.get_group_address(ga).address == "1/1/5"

        source = await _device(client, "1.1.30")
        target = await _device(client, "1.1.31")
        objects = [
            co["ref_id"]
            for co in (await _data(client, "project_list_com_objects", node_id=source))[
                "items"
            ]
            if co["linkable"]
        ]
        created = await _data(
            client,
            "project_create_group_addresses_for_com_objects",
            node_id=source,
            com_object_ref_ids=objects[:2],
            start_address="2/0/1",
            name_template="Light {n}",
        )
        assert created["created"] == 2
        names = {
            project.get_group_address(g).name for g in created["group_address_ids"]
        }
        assert names == {"Light 1", "Light 2"}
        await _error(
            client,
            "project_create_group_addresses_for_com_objects",
            "no visible group objects",
            node_id=source,
            com_object_ref_ids=["nope"],
        )

        linked = await _data(
            client,
            "project_link_com_objects",
            pairs=[
                {
                    "source_node_id": source,
                    "source_com_object_ref_id": objects[2],
                    "target_node_id": target,
                    "target_com_object_ref_id": objects[2],
                    "address": "3/0/1",
                    "name": "Pair",
                }
            ],
        )
        assert linked == {"linked": 1, "errors": [], "already_linked": []}
        links = (await _data(client, "project_list_links"))["items"]
        pair = {
            link["node_id"]
            for link in links
            if project.get_group_address(link["group_address_id"]).address == "3/0/1"
        }
        assert pair == {source, target}
        await _error(
            client,
            "project_link_com_objects",
            "needs source_node_id",
            pairs=[{"source_node_id": source}],
        )


async def test_mass_link_reports_pairs_linked_already(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        nodes = [await _device(client) for _ in range(3)]
        ref = next(
            co["ref_id"]
            for co in (
                await _data(client, "project_list_com_objects", node_id=nodes[0])
            )["items"]
            if co["linkable"]
        )

        def pair(source: int, target: int) -> dict[str, object]:
            return {
                "source_node_id": nodes[source],
                "source_com_object_ref_id": ref,
                "target_node_id": nodes[target],
                "target_com_object_ref_id": ref,
            }

        first = await _data(client, "project_link_com_objects", pairs=[pair(0, 1)])
        assert first == {"linked": 1, "errors": [], "already_linked": []}
        shared = [ga.id for ga in project.group_addresses]
        # Linked all the same, the other way round too; a new pair is not reported.
        again = await _data(
            client, "project_link_com_objects", pairs=[pair(0, 2), pair(1, 0)]
        )
        assert again == {
            "linked": 2,
            "errors": [],
            "already_linked": [{"index": 1, "group_address_ids": shared}],
        }
        assert len(project.group_addresses) == 3


async def test_mass_link_rolls_back_on_locked_target(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        source = await _device(client)
        first = await _device(client)
        locked = await _device(client)
        ref = next(
            co["ref_id"]
            for co in (await _data(client, "project_list_com_objects", node_id=source))[
                "items"
            ]
            if co["linkable"]
        )
        await _data(client, "project_create_group_address", address="1/1/1")
        await _data(client, "project_undo")
        project.set_programming_guard(lambda n: "busy" if n in (None, locked) else None)
        history = project.history()
        await _error(
            client,
            "project_link_com_objects",
            "busy",
            pairs=[
                dict(
                    source_node_id=source,
                    source_com_object_ref_id=ref,
                    target_node_id=node,
                    target_com_object_ref_id=ref,
                    name=name,
                )
                for node, name in [(first, "First"), (locked, "Locked")]
            ],
        )
        assert not (await _data(client, "project_list_links"))["items"]
        assert not project.group_addresses
        assert project.history() == history
        await _data(client, "project_redo")
        assert [ga.address for ga in project.group_addresses] == ["1/1/1"]


async def test_history_keeps_edit_origins(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    path = str(tmp_path / "p.xknx")
    async with Client(mcp) as client:
        await _data(client, "project_new", path=path)
        await _data(client, "project_create_group_address", address="1/1/1")
        project.create_group_address("1/1/2", "Light")
        steps = (await _data(client, "project_history"))["items"]
        assert [(step["origin"], step["reverted"]) for step in steps] == [
            ("user", False),
            ("mcp", False),
        ]
        await _data(client, "project_undo")
        await _data(client, "project_close")
        await _data(client, "project_open", path=path)
        expected = [{**steps[0], "reverted": True}, steps[1]]
        assert (await _data(client, "project_history"))["items"] == expected


async def test_history_steps_carry_their_time(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _device(client, "1.1.40")
        steps = (await _data(client, "project_history"))["items"]
        assert steps
        for step in steps:
            assert step["timestamp"].endswith("Z")
            moment = datetime.fromisoformat(step["timestamp"])
            assert abs(datetime.now(UTC) - moment) < timedelta(minutes=5)
        newest = steps[0]["timestamp"]
        since = await _data(client, "project_history", since=newest)
        assert since["count"] >= 1
        assert all(s["timestamp"] >= newest for s in since["items"])
        later = (datetime.now(UTC) + timedelta(hours=1)).replace(tzinfo=None)
        none = await _data(client, "project_history", since=later.isoformat())
        assert none["count"] == 0
        await _error(client, "project_history", "no ISO 8601", since="yesterday")


async def test_history_steps_name_what_the_editor_shows(tmp_path: Path) -> None:
    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.40")
        await _data(client, "project_create_group_address", address="1/0/1")
        shown = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        seconds = next(p for p in shown if p["label"].strip() == "Seconds")
        await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=seconds["ref_id"],
            value="9",
        )
        parameter, address = (await _data(client, "project_history"))["items"][:2]
        assert parameter["label"].endswith(": General > Seconds = '9'")
        assert "_R-" not in parameter["label"]
        assert "1/0/1" in address["label"]


async def test_compare_projects_lists_what_changed_in_a_device(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "old.xknx"))
        node_id = await _device(client, "1.1.40")
        params = (await _data(client, "project_list_parameters", node_id=node_id))[
            "items"
        ]
        enum = next(
            p
            for p in params
            if p["widget"].get("type") == "enum"
            and p["widget"].get("choice_count", 0) > 1
            and p.get("access") == "READ_WRITE"
        )
        full = await _data(
            client,
            "project_get_parameter",
            node_id=node_id,
            parameter_ref_id=enum["ref_id"],
        )
        value = next(
            str(c["value"])
            for c in full["widget"]["choices"]
            if str(c["value"]) != str(enum["value"])
        )
        # Continue in a copy, so the old file keeps the device as it was.
        assert project.save_as(tmp_path / "new.xknx") is not None
        await _data(
            client,
            "project_set_parameter",
            node_id=node_id,
            parameter_ref_id=enum["ref_id"],
            value=value,
        )
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.41"
        )
        result = await _data(
            client, "project_compare_projects", path=str(tmp_path / "old.xknx")
        )
    # One device: the same one with another address, not one removed and one added.
    (device,) = result["devices"]
    assert (device["key"], device["kind"]) == ("1.1.41", "changed")
    assert "address '1.1.41' -> '1.1.40'" in device["detail"]
    labels = [p["label"] for p in device["parameters"] if p["kind"] == "changed"]
    assert any(enum["label"] in label for label in labels)


async def test_compare_projects(tmp_path: Path) -> None:
    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _device(client, "1.1.40")
        other = tmp_path / "other.xknx"
        missing = await _data(client, "project_compare_projects", path=str(other))
        assert missing["error"]
        assert missing["needs_password"] is False
        same = await _data(
            client, "project_compare_projects", path=str(tmp_path / "p.xknx")
        )
        assert not any(same.values())
        assert {"devices", "group_addresses"} < same.keys()


async def test_compare_projects_only_reads_a_file_of_an_older_editor(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    other = tmp_path / "old.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(other))
        await _device(client, "1.1.40")
        assert project.save_as(tmp_path / "new.xknx") is not None
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("ALTER TABLE group_addresses DROP COLUMN unfiltered")
            db.execute("PRAGMA user_version = 5")
        before = other.read_bytes()
        same = await _data(client, "project_compare_projects", path=str(other))
    assert "devices" in same and not any(same.values())
    assert other.read_bytes() == before


async def test_generic_plugin_parameters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.vendor.siemens_generic import (
        GenericView,
        MemoryCheck,
        Page,
        Row,
    )

    def row(ref_id: str, memory: MemoryCheck, **kw: Any) -> Row:
        fields: dict[str, Any] = {
            "ref_id": ref_id,
            "parameter": f"Demo{ref_id}",
            "label": f"Demo {ref_id}",
            "value": "dm_Yes",
            "value_text": "Yes",
            "default_value": "dm_No",
            "stored": True,
            "assigned": False,
            "memory": memory,
            "address": 0x4000,
        } | kw
        return Row(**fields)

    view = GenericView(
        application_id="id-DEMO",
        application_matches=True,
        stored_application_id="id-DEMO",
        pages=[
            Page(
                id="b1",
                title="Channel 1",
                channel=1,
                rows=[
                    row("a", MemoryCheck.MATCH),
                    row("s", MemoryCheck.NOT_IN_MEMORY, label="Timing", separator=True),
                    row(
                        "b",
                        MemoryCheck.MISMATCH,
                        value="600",
                        value_text="600",
                        memory_value="300",
                        memory_value_text="300",
                    ),
                ],
            ),
            Page(
                id="b2", title="General", channel=0, rows=[row("c", MemoryCheck.MATCH)]
            ),
        ],
        has_image=True,
        image_layout_known=True,
        modified="",
        last_download="2025-01-02T03:04:05",
    )
    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.20")
        await _error(
            client,
            "project_generic_plugin_parameters",
            "no Generic Plug-in settings",
            node_id=node_id,
        )

        monkeypatch.setattr(
            GenericPluginViews,
            "view",
            lambda _self, _device, **_kw: view,
        )
        listed = await _data(
            client, "project_generic_plugin_parameters", device_address="1.1.20"
        )
        assert listed["counts"] == {
            "match": 2,
            "mismatch": 1,
            "not_in_memory": 0,
            "unchecked": 0,
        }
        assert listed["last_download"] == "2025-01-02T03:04:05"
        first = listed["pages"][0]
        assert (first["title"], first["channel"]) == ("Channel 1", 1)
        assert first["parameters"][1] == {"separator": True, "label": "Timing"}
        mismatch = first["parameters"][2]
        assert (mismatch["memory"], mismatch["memory_value"]) == ("mismatch", "300")
        assert first["parameters"][0]["address"] == 0x4000
        assert "memory_value" not in first["parameters"][0]

        only = await _data(
            client,
            "project_generic_plugin_parameters",
            node_id=node_id,
            only_mismatches=True,
        )
        assert [p["ref_id"] for page in only["pages"] for p in page["parameters"]] == [
            "b"
        ]
        found = await _data(
            client,
            "project_generic_plugin_parameters",
            node_id=node_id,
            search="demo c",
        )
        assert [page["title"] for page in found["pages"]] == ["General"]
        titled = await _data(
            client,
            "project_generic_plugin_parameters",
            node_id=node_id,
            search="channel",
        )
        assert len(titled["pages"][0]["parameters"]) == 3
        assert listed["unfitted_count"] == 0
        assert first["fitted"] is True
        assert first["parameters"][0]["fitted"] is True
        assert first["parameters"][0]["scaled"] is False
        assert first["parameters"][0]["clock"] is False


async def test_generic_plugin_compare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.vendor.siemens_generic import (
        GenericView,
        MemoryCheck,
        Page,
        Row,
    )

    def row(ref_id: str, value: str, **kw: Any) -> Row:
        fields: dict[str, Any] = {
            "ref_id": ref_id,
            "parameter": f"Demo{ref_id}",
            "label": f"Demo {ref_id}",
            "value": value,
            "value_text": value,
            "default_value": "0",
            "stored": True,
            "assigned": False,
            "memory": MemoryCheck.MATCH,
        } | kw
        return Row(**fields)

    def view(fb: str, extra: bool = False) -> GenericView:
        rows = [row("fb", fb), row("lvl", "102", value_text="40 %", scaled=True)]
        if extra:
            rows.append(row("m2", "1"))
        return GenericView(
            application_id="id-DEMO",
            application_matches=True,
            stored_application_id="id-DEMO",
            pages=[Page(id="b1", title="Output 1", channel=1, rows=rows)],
            has_image=True,
            image_layout_known=True,
            modified="",
            last_download="",
        )

    views = {"1.1.20": view("dm_Yes"), "1.1.21": view("dm_No", extra=True)}
    flags: list[bool] = []
    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        first = await _device(client, "1.1.20")
        await _device(client, "1.1.21")
        await _error(
            client,
            "project_generic_plugin_compare",
            "no Generic Plug-in settings",
            node_id=first,
            compare_device_address="1.1.21",
        )

        def fake(_self: Any, device: Any, show_unfitted: bool = False) -> GenericView:
            flags.append(show_unfitted)
            return views[device.individual_address]

        monkeypatch.setattr(GenericPluginViews, "view", fake)
        await _error(
            client,
            "project_generic_plugin_compare",
            "compare_node_id or compare_device_address",
            node_id=first,
        )
        await _error(
            client,
            "project_generic_plugin_compare",
            "same device",
            node_id=first,
            compare_device_address="1.1.20",
        )
        result = await _data(
            client,
            "project_generic_plugin_compare",
            device_address="1.1.20",
            compare_device_address="1.1.21",
            show_unfitted=True,
        )
        assert flags[-1] is True
        assert (result["first"], result["second"]) == ("1.1.20", "1.1.21")
        assert (result["differences"], result["compared"]) == (2, 3)
        params = result["pages"][0]["parameters"]
        assert [p["ref_id"] for p in params] == ["fb", "m2"]
        assert params[0]["first"]["value"] == "dm_Yes"
        assert params[0]["second"]["value"] == "dm_No"
        assert params[1]["first"] is None
        everything = await _data(
            client,
            "project_generic_plugin_compare",
            device_address="1.1.20",
            compare_device_address="1.1.21",
            only_differences=False,
        )
        level = everything["pages"][0]["parameters"][1]
        assert level["differs"] is False
        assert level["first"] == {
            "value": "102",
            "value_text": "40 %",
            "scaled": True,
            "clock": False,
            "stored": True,
            "memory": "match",
        }
        views["1.1.21"].application_id = "id-OTHER"
        await _error(
            client,
            "project_generic_plugin_compare",
            "different applications",
            device_address="1.1.20",
            compare_device_address="1.1.21",
        )


async def test_plugin_parameters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import plugin_params

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        await _error(
            client,
            "project_plugin_parameters",
            "no plugin parameters",
            node_id=node_id,
        )

        # The fixture's application has no plugin; any mapping groups its parameters.
        mapping = plugin_params.mapping_for("M-0008_A-C030-21-AA50-O000A")
        monkeypatch.setattr(plugin_params, "mapping_for", lambda app_id: mapping)
        project._bump(structural=False)
        listed = await _data(client, "project_plugin_parameters", node_id=node_id)
        assert listed["title"] == mapping.title
        parameter = next(
            p
            for s in listed["sections"]
            for p in s["parameters"]
            if p["label"].startswith("Delay after bus voltage return")
        )
        assert parameter["writable"]
        other = "5"
        result = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=node_id,
            ref_id=parameter["ref_id"],
            value=other,
        )
        assert result == {
            "ref_id": parameter["ref_id"],
            "value": other,
            "changed": True,
        }
        assert project.find_device_by_node_id(node_id) is not None
        await _error(
            client,
            "project_set_plugin_parameter",
            "no plugin parameter",
            node_id=node_id,
            ref_id="nope",
            value="1",
        )
        section = listed["sections"][0]["section"]
        await _error(
            client,
            "project_add_plugin_item",
            "is not a list",
            node_id=node_id,
            section=section,
        )
        await _error(
            client,
            "project_remove_plugin_item",
            "no plugin parameter section",
            node_id=node_id,
            section="nope",
            item_id="1",
        )


async def test_plugin_parameter_item_name_is_exposed_and_searchable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A BLOB row's item name lives in ``group`` (the label is just the field). The tool must
    # expose ``group`` and search it, so a client can still find a row by the item's name.
    from xknxeditor.app import plugin_params

    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        mapping = plugin_params.mapping_for("M-0008_A-C030-21-AA50-O000A")
        monkeypatch.setattr(plugin_params, "mapping_for", lambda app_id: mapping)
        section = plugin_params.PluginSectionView(
            section="DALI Groups",
            parameters=[
                plugin_params.PluginParameter(
                    ref_id="dali_backup:b:groups:2:description",
                    name="x",
                    label="Name",
                    value="Sauna",
                    default_value="",
                    section="",
                    display_order=0,
                    writable=True,
                    group="[2] Group 'Sauna'",
                    group_key="groups:2",
                )
            ],
        )
        monkeypatch.setattr(
            plugin_params, "collect_from_device", lambda device, m: [section]
        )
        listed = await _data(client, "project_plugin_parameters", node_id=node_id)
        row = listed["sections"][0]["parameters"][0]
        assert row["group"] == "[2] Group 'Sauna'"
        # Searching the item name keeps the row even though its label is only "Name".
        found = await _data(
            client, "project_plugin_parameters", node_id=node_id, search="sauna"
        )
        assert found["sections"] and found["sections"][0]["parameters"]


async def test_triton_display_setup_edit_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The triton LCD display config is seeded by project_setup_triton_display, then readable/
    # editable through the generic plugin-parameter tools. The fixture device is not a real triton,
    # so force the type and make the triton mapping apply to it.
    from xknxeditor.app import plugin_params
    from xknxeditor.vendor.triton import DeviceType, from_json_bytes

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        triton = plugin_params._load_mapping(
            str(plugin_params._MAPPINGS_DIR / "busch_jaeger_triton.json")
        )
        monkeypatch.setattr(plugin_params, "mapping_for", lambda app_id: triton)

        setup = await _data(
            client,
            "project_setup_triton_display",
            node_id=node_id,
            device_type="triton-6325",
        )
        assert setup["ready"] and setup["device_type"] == "triton-6325"
        assert setup["lines"] == 5
        assert project.history()[0].display_text == "Set up LCD display"

        # The seeded config is stored in the project and is a 5-line triton display.
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        cfg = from_json_bytes(project.device_binary_data(device, "TritonLcd-Config"))
        assert cfg.device_type is DeviceType.TRITON_6325 and len(cfg.lines) == 5

        # Setup is a no-op the second time (no duplicate undo churn).
        revision = project.revision
        again = await _data(
            client,
            "project_setup_triton_display",
            node_id=node_id,
            device_type="6136UP",
        )
        assert again == setup
        assert project.revision == revision

        # The lines are now readable and a field is editable through the generic tools.
        listed = await _data(client, "project_plugin_parameters", node_id=node_id)
        data_type_ref = next(
            p["ref_id"]
            for s in listed["sections"]
            for p in s["parameters"]
            if p["ref_id"].endswith(":line:1:data_type")
        )
        out = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=node_id,
            ref_id=data_type_ref,
            value="eis1-switch",
        )
        assert out["changed"]
        revision = project.revision
        await _error(
            client,
            "project_set_plugin_parameter",
            "invalid",
            node_id=node_id,
            ref_id="triton_lcd:TritonLcd-Config:line:1:text_off",
            value="x" * 17,
        )
        assert project.revision == revision


async def test_import_triton_prj_matches_devices_by_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A real LVS 2 ".prj" is imported onto the project device whose individual address matches a
    # display's physical address; displays without a device are skipped.
    import shutil

    import xknxeditor.vendor as vendor
    from xknxeditor.app import plugin_params

    fixture = (
        Path(vendor.__file__).resolve().parents[3]
        / "tests"
        / "fixtures"
        / "sample_triton.prj"
    )
    prj = tmp_path / "copy.prj"
    shutil.copy(fixture, prj)

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        # Make line 15.15 exist so the fixture's display address can be assigned.
        project.find_or_create_segment_for_address("15.15.255")
        node_id = await _device(client, "15.15.255")
        triton = plugin_params._load_mapping(
            str(plugin_params._MAPPINGS_DIR / "busch_jaeger_triton.json")
        )
        monkeypatch.setattr(plugin_params, "mapping_for", lambda app_id: triton)

        history_before = len(project.history())
        result = await _data(client, "project_import_triton_prj", path=str(prj))
        assert result["imported"] == ["15.15.255"]
        assert project.history()[0].display_text == "Import LCD display"
        assert len(project.history()) == history_before + 1
        revision = project.revision
        again = await _data(client, "project_import_triton_prj", path=str(prj))
        assert again["imported"] == []
        assert project.revision == revision
        # The fixture's 1.1.21/1.1.23 displays have no device at their address.
        assert any(
            entry["address"] in {"1.1.21", "1.1.23"} for entry in result["skipped"]
        )

        # The imported config is now exposed as LCD lines (a group per line).
        listed = await _data(client, "project_plugin_parameters", node_id=node_id)
        line_groups = {
            p.get("group")
            for s in listed["sections"]
            for p in s["parameters"]
            if ":line:" in p["ref_id"] and p.get("group")
        }
        assert len(line_groups) == 5
        edited = await _data(
            client,
            "project_set_plugin_parameter",
            node_id=node_id,
            ref_id="triton_lcd:TritonLcd-Config:device:name",
            value="Imported",
        )
        assert edited["changed"] and edited["value"] == "Imported"
        assert project.undo()
        assert project.undo()
        device = project.find_device_by_node_id(node_id)
        assert project.device_binary_data(device, "TritonLcd-Config") is None
        assert project.redo()
        device = project.find_device_by_node_id(node_id)
        assert project.device_binary_data(device, "TritonLcd-Config") is not None


async def test_apply_triton_prj_to_device_targets_that_device(
    tmp_path: Path,
) -> None:
    # The device setup area imports one display onto the device being viewed (not a project-wide
    # address match): the display at the device's address, else the sole display in the file.
    import xknxeditor.vendor as vendor
    from xknxeditor.vendor.triton import PrjError

    fixtures = Path(vendor.__file__).resolve().parents[3] / "tests" / "fixtures"
    multi = (fixtures / "sample_triton.prj").read_bytes()
    single = (fixtures / "sample_triton_map.prj").read_bytes()

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        project.find_or_create_segment_for_address("15.15.255")
        project.find_or_create_segment_for_address("2.2.2")
        node_id = await _device(client, "15.15.255")
        other = await _device(client, "2.2.2")
        device = project.find_device_by_node_id(node_id)
        history_before = len(project.history())
        # Address match: the fixture's 15.15.255 display lands on this device.
        assert project.apply_triton_prj_to_device(device, multi) == "15.15.255"
        assert len(project.history()) == history_before + 1
        device = project.find_device_by_node_id(node_id)
        assert project.device_binary_data(device, "TritonLcd-Config") is not None
        # Re-applying the same file is a no-op (byte-identical, no undo step).
        revision = project.revision
        assert project.apply_triton_prj_to_device(device, multi) is None
        assert project.revision == revision

        # Several displays and none matches this device's address -> a clear error, not silence.
        other_device = project.find_device_by_node_id(other)
        with pytest.raises(PrjError, match="none matches"):
            project.apply_triton_prj_to_device(other_device, multi)
        assert project.device_binary_data(other_device, "TritonLcd-Config") is None

        # A single-display file applies to the viewed device even when its address differs; the
        # stored config carries the target device's address.
        applied = project.apply_triton_prj_to_device(other_device, single)
        assert applied == "2.2.2"
        other_device = project.find_device_by_node_id(other)
        stored = project.device_binary_data(other_device, "TritonLcd-Config")
        assert stored is not None
        from xknxeditor.vendor.triton import from_json_bytes

        assert from_json_bytes(stored).physical_address == "2.2.2"


async def test_apply_triton_prj_rejects_mismatched_display_type(tmp_path: Path) -> None:
    # A ".prj" display whose type contradicts the target device's detected type is refused
    # (device-targeted) or skipped (bulk), so a triton is never configured as a 6136UP.
    from xknxeditor.vendor.triton import (
        DeviceType,
        DisplayDevice,
        PrjError,
        blank_prj,
    )

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        project.find_or_create_segment_for_address("1.1.9")
        node_id = await _device(client, "1.1.9")
        await _data(
            client, "project_rename_device", node_id=node_id, name="triton 6325 LCD"
        )
        device = project.find_device_by_node_id(node_id)
        detected = project.triton_device_type(device)
        assert detected is not None and detected.value == "triton-6325"

        up = blank_prj(
            [
                DisplayDevice(
                    device_type=DeviceType.INTERFACE_6136UP, physical_address="1.1.9"
                )
            ]
        )
        with pytest.raises(PrjError, match="6136UP"):
            project.apply_triton_prj_to_device(device, up)
        assert project.device_binary_data(device, "TritonLcd-Config") is None

        summary = project.import_triton_prj(up)
        assert summary["imported"] == []
        assert summary["skipped"] == [
            {"address": "1.1.9", "reason": "display type does not match the device"}
        ]


async def test_export_triton_prj_round_trips_the_stored_config(
    tmp_path: Path,
) -> None:
    # A configured display exports to a ".prj" that re-reads to the same display; exporting a
    # device with no triton config is an error.
    import xknxeditor.vendor as vendor
    from xknxeditor.vendor.triton import read_prj

    fixtures = Path(vendor.__file__).resolve().parents[3] / "tests" / "fixtures"
    single = (fixtures / "sample_triton_map.prj").read_bytes()
    source = read_prj(single)[0]

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        project.find_or_create_segment_for_address("1.1.1")
        node_id = await _device(client, "1.1.1")

        out = tmp_path / "exported.prj"
        await _error(
            client,
            "project_export_triton_prj",
            "no triton LCD configuration",
            node_id=node_id,
            path=str(out),
        )

        device = project.find_device_by_node_id(node_id)
        project.apply_triton_prj_to_device(device, single)
        result = await _data(
            client, "project_export_triton_prj", node_id=node_id, path=str(out)
        )
        assert result["path"] == str(out)
        assert result["bytes"] > 0
        reread = read_prj(out.read_bytes())
        assert len(reread) == 1
        got = reread[0]
        # The exported file carries this device's address and the source display's line content.
        assert got.physical_address == "1.1.1"
        assert got.device_type == source.device_type
        n = source.device_type.max_lines
        assert [(ln.data_type, ln.text_off, ln.text_on) for ln in got.lines[:n]] == [
            (ln.data_type, ln.text_off, ln.text_on) for ln in source.lines[:n]
        ]


async def test_setup_triton_display_rejects_unknown_type(tmp_path: Path) -> None:
    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        await _error(
            client,
            "project_setup_triton_display",
            "unknown device_type",
            node_id=node_id,
            device_type="nonsense",
        )


async def test_add_plugin_item_checks_device_without_the_project_plugin(
    tmp_path: Path,
) -> None:
    mcp, _project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _error(
            client,
            "project_add_plugin_item",
            "pass exactly one of node_id",
            section="Scenes",
        )


async def test_triton_setup_without_mapping_does_not_persist(tmp_path: Path) -> None:
    from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        revision = project.revision
        await _error(
            client,
            "project_setup_triton_display",
            "no plugin parameters",
            node_id=node_id,
            device_type="triton-6325",
        )
        assert project.revision == revision
        assert (
            project.device_binary_data(
                project.find_device_by_node_id(node_id), BLOB_NAME
            )
            is None
        )


async def test_triton_import_errors_do_not_persist(tmp_path: Path) -> None:
    import xknxeditor.vendor as vendor
    from xknxeditor.vendor.triton import read_prj, write_prj

    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _device(client, "1.1.21")
        revision = project.revision
        await _error(
            client,
            "project_import_triton_prj",
            "cannot read",
            path=str(tmp_path / "missing.prj"),
        )
        bad = tmp_path / "bad.prj"
        bad.write_bytes(b"bad")
        await _error(client, "project_import_triton_prj", "not a valid", path=str(bad))
        fixture = (
            Path(vendor.__file__).resolve().parents[3]
            / "tests/fixtures/sample_triton.prj"
        )
        original = fixture.read_bytes()
        displays = read_prj(original)
        displays[-1].lines[0].text_off = "x" * 17
        bad.write_bytes(write_prj(displays, original))
        await _error(client, "project_import_triton_prj", "not a valid", path=str(bad))
        assert project.revision == revision


async def test_triton_map_import_is_editable_and_retains_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import xknxeditor.vendor as vendor
    from xknxeditor.app import plugin_params
    from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
    from xknxeditor.vendor.triton import from_json_bytes, read_prj

    fixture = (
        Path(vendor.__file__).resolve().parents[3]
        / "tests/fixtures/sample_triton_map.prj"
    )
    mapping = plugin_params._load_mapping(
        str(plugin_params._MAPPINGS_DIR / "busch_jaeger_triton.json")
    )
    monkeypatch.setattr(plugin_params, "mapping_for", lambda app_id: mapping)
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.1")
        result = await _data(client, "project_import_triton_prj", path=str(fixture))
        assert result == {"imported": ["1.1.1"], "skipped": []}
        expected = read_prj(fixture.read_bytes())[0]
        expected.lines = expected.lines[:5]
        actual = project.device_binary_data(
            project.find_device_by_node_id(node_id), BLOB_NAME
        )
        assert from_json_bytes(actual) == expected
        result = await _data(
            client,
            "project_set_plugin_parameter",
            device_address="1.1.1",
            ref_id=f"triton_lcd:{BLOB_NAME}:line:1:text_off",
            value="Value",
        )
        assert result["changed"] and result["value"] == "Value"


async def test_triton_export_follows_the_address_of_the_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import plugin_params
    from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
    from xknxeditor.vendor.triton import read_prj

    mapping = plugin_params._load_mapping(
        str(plugin_params._MAPPINGS_DIR / "busch_jaeger_triton.json")
    )
    monkeypatch.setattr(plugin_params, "mapping_for", lambda app_id: mapping)
    mcp, project = _server(tmp_path)
    out = tmp_path / "display.prj"
    ref = f"triton_lcd:{BLOB_NAME}:device:physical_address"

    async with Client(mcp) as client:

        async def address_row() -> tuple[str, bool]:
            read = await _data(client, "project_plugin_parameters", node_id=node_id)
            row = next(
                p
                for section in read["sections"]
                for p in section["parameters"]
                if p["ref_id"] == ref
            )
            return row["value"], row["writable"]

        async def exported() -> str:
            await _data(
                client, "project_export_triton_prj", node_id=node_id, path=str(out)
            )
            (display,) = read_prj(out.read_bytes())
            return display.physical_address

        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.1")
        await _data(
            client,
            "project_setup_triton_display",
            node_id=node_id,
            device_type="triton-6325",
        )
        await _data(
            client,
            "project_set_individual_address",
            node_id=node_id,
            address="1.1.7",
        )
        # Another display has the address of then.
        other = await _device(client, "1.1.1")

        # Plugin Config shows what the export writes, and does not let it be changed.
        assert await address_row() == ("1.1.7", False)
        await _error(
            client,
            "project_set_plugin_parameter",
            "cannot be changed",
            node_id=node_id,
            ref_id=ref,
            value="1.1.1",
        )
        assert await exported() == "1.1.7"
        result = await _data(client, "project_import_triton_prj", path=str(out))
        assert result == {"imported": ["1.1.7"], "skipped": []}
        other_device = project.find_device_by_node_id(other)
        assert project.device_binary_data(other_device, BLOB_NAME) is None

        # Without an address of its own the device keeps the stored one, which can be set.
        project.park_device(node_id)
        assert await address_row() == ("1.1.7", True)
        assert await exported() == "1.1.7"
        await _data(
            client,
            "project_set_plugin_parameter",
            node_id=node_id,
            ref_id=ref,
            value="1.1.9",
        )
        assert await exported() == "1.1.9"


async def test_triton_setup_rejects_invalid_existing_blob(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app import plugin_params
    from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME

    mapping = plugin_params._load_mapping(
        str(plugin_params._MAPPINGS_DIR / "busch_jaeger_triton.json")
    )
    monkeypatch.setattr(plugin_params, "mapping_for", lambda app_id: mapping)
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        device = project.find_device_by_node_id(node_id)
        project.persist_device_blob(device, BLOB_NAME, b"null")
        revision = project.revision
        await _error(
            client,
            "project_setup_triton_display",
            "not a triton LCD config",
            node_id=node_id,
        )
        assert project.revision == revision
        device = project.find_device_by_node_id(node_id)
        assert project.device_binary_data(device, BLOB_NAME) == b"null"


async def test_triton_import_skips_ambiguous_project_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    import xknxeditor.vendor as vendor

    fixture = (
        Path(vendor.__file__).resolve().parents[3]
        / "tests/fixtures/sample_triton_map.prj"
    )
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        revision = project.revision
        devices = [
            SimpleNamespace(individual_address="1.1.1"),
            SimpleNamespace(individual_address="1.1.1"),
        ]
        monkeypatch.setattr(type(project), "devices", property(lambda _self: devices))
        result = await _data(client, "project_import_triton_prj", path=str(fixture))
        assert result == {
            "imported": [],
            "skipped": [{"address": "1.1.1", "reason": "ambiguous device address"}],
        }
        assert project.revision == revision


async def test_shift_refuses_the_whole_selection_while_programming(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        first = await _device(client, "1.1.10")
        second = await _device(client, "1.1.11")
        before = project.cursor
        project.set_programming_guard(lambda n: "busy" if n in (None, first) else None)
        result = await _data(
            client,
            "project_shift_individual_addresses",
            node_ids=[first, second],
            offset=1,
        )
        assert result == {"changed": 0, "errors": ["busy"]}
        assert project.cursor == before


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("field", ["name", "description"])
async def test_stale_device_edit(tmp_path: Path, field: str, batch: bool) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        original = await _data(client, "project_get_device", node_id=node_id)
        await _data(
            client, "project_rename_device", node_id=node_id, **{field: "Office"}
        )
        cursor = project.cursor
        params = dict(
            node_id=node_id,
            name="Kitchen",
            description="New",
            expected_name=original["name"],
            expected_description=original["description"],
        )
        warning = (
            S.DEVICE_NAME_CHANGED if field == "name" else S.DEVICE_DESCRIPTION_CHANGED
        )
        if batch:
            result = await _data(
                client,
                "project_batch",
                operations=[
                    {"op": "create_group_address", "params": {"address": "1/1/1"}},
                    {"op": "rename_device", "params": params},
                ],
            )
            assert result["rolled_back"] and result["ok"] == 1
            assert result["results"][1]["error"] == warning
            assert not project.group_addresses
        else:
            await _error(client, "project_rename_device", warning, **params)
        current = await _data(client, "project_get_device", node_id=node_id)
        assert current[field] == "Office"
        other = "description" if field == "name" else "name"
        assert current[other] == original[other]
        assert project.cursor == cursor

        params[f"expected_{field}"] = current[field]
        updated = await _data(client, "project_rename_device", **params)
        assert (updated["name"], updated["description"]) == ("Kitchen", "New")


async def test_device_edit_expectations(tmp_path: Path) -> None:
    mcp, _ = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        for field, other in (("name", "description"), ("description", "name")):
            params = {"node_id": node_id, f"expected_{field}": "", other: "New"}
            error = f"expected_{field} requires {field}"
            await _error(client, "project_rename_device", error, **params)
            result = await _data(
                client,
                "project_batch",
                operations=[{"op": "rename_device", "params": params}],
            )
            assert result["results"][0]["error"] == error

        params = dict(
            node_id=node_id,
            name="Hall",
            description="Old",
            expected_name=None,
            expected_description=None,
        )
        await _data(client, "project_rename_device", **params)
        params.update(name="Office", description="New")
        result = await _data(
            client,
            "project_batch",
            operations=[{"op": "rename_device", "params": params}],
        )
        assert result["ok"] == 1
        device = await _data(client, "project_get_device", node_id=node_id)
        assert (device["name"], device["description"]) == ("Office", "New")


async def test_matching_device_edit_is_a_noop(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        params = dict(
            node_id=node_id,
            name="Office",
            description="Desk",
            expected_name="",
            expected_description="",
        )
        await _data(client, "project_rename_device", **params)
        cursor = project.cursor
        await _data(client, "project_rename_device", **params)
        assert project.cursor == cursor
        result = await _data(
            client,
            "project_batch",
            operations=[{"op": "rename_device", "params": params}],
        )
        assert result["ok"] == 1
        assert project.cursor == cursor

        params.update(description="Window", expected_description="Desk")
        updated = await _data(client, "project_rename_device", **params)
        assert updated["description"] == "Window"
        assert project.cursor == cursor + 1


async def test_a_replacement_and_copies_keep_the_object_settings(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client, "1.1.10")
        template = await _device(client, "1.1.20")

        def priority(node: int) -> str:
            device = project.find_device_by_node_id(node)
            return device.get_visible_com_objects()[0].priority

        device = project.find_device_by_node_id(node_id)
        obj = device.get_visible_com_objects()[0]
        project.set_com_object_priority(device, obj.id, "High")
        project.set_device_description(node_id, "", "In the hall")
        ga = project.create_group_address("1/1/1", "Light")
        assert project.link_com_object_to_ga(obj.db_id, ga, is_sending=True)
        before = priority(template)
        assert before != "High"

        for include in (False, True):
            (copy,) = (
                await _data(
                    client,
                    "project_copy_device",
                    node_id=node_id,
                    include_object_settings=include,
                )
            )["node_ids"]
            assert priority(copy) == ("High" if include else before)
            assert project.get_device_info(copy).description == "In the hall"
            # As the tool says: with an individual address of its own.
            assert project.get_device_info(copy).individual_address
            await _data(client, "project_undo")
            assert len(project.devices) == 2

        def reads(node: int) -> bool:
            device = project.find_device_by_node_id(node)
            return device.get_visible_com_objects()[0].flags.read

        device = project.find_device_by_node_id(node_id)
        read = not reads(template)
        project.set_flag(device, obj.id, "read", read)
        for include in (False, True):
            pasted = await _data(
                client,
                "project_copy_device_configuration",
                source_node_id=node_id,
                target_node_ids=[template],
                include_links=False,
                include_object_flags=include,
            )
            assert pasted["items"][0]["flags_refused"] == []
            assert reads(template) is (read if include else not read)
            # Only the flags: the priority stays as it is on the target.
            assert priority(template) == before
        await _data(client, "project_undo")
        assert reads(template) is not read

        # The new device has no channel names of its own.
        row = project._svc.row(project._pid, DeviceRow, node_id)
        row.extra_subtrees = {
            "ChannelInstances": '<ChannelInstances><ChannelInstance Name="Door" /></ChannelInstances>'
        }
        result = await _data(
            client,
            "project_replace_device",
            node_id=node_id,
            template_node_id=template,
        )
        assert result == {
            "replaced": True,
            "mapped": 1,
            "errors": [S.TOOLS_REPLACE_CHANNEL_NAMES],
            "differing_links": [],
            "devices_with_loaded_key": [],
        }
        (new,) = (d.node_id for d in project.devices if d.node_id != template)
        assert priority(new) == "High"
        assert project.get_device_info(new).description == "In the hall"
        await _data(client, "project_undo")
        assert priority(node_id) == "High"
        assert {d.node_id for d in project.devices} == {node_id, template}


async def test_replace_device_lists_links_to_an_object_that_differs(
    tmp_path: Path,
) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        old, template = add_in_mode(project, SWITCH), add_in_mode(project, SENDS_F)
        link(project, old, "1/1/1")
        result = await _data(
            client, "project_replace_device", node_id=old, template_node_id=template
        )
        assert (result["replaced"], result["mapped"], result["errors"]) == (True, 1, [])
        assert result["differing_links"] == [
            {
                "old_object": "#1 Channel A  ·  Switch",
                "new_object": "#1 Channel F  ·  Status",
                "group_addresses": ["1/1/1"],
                "differences": ["datapoint_type", "direction", "channel"],
            }
        ]


async def test_mass_link_reports_hidden_and_mismatched_pairs(tmp_path: Path) -> None:
    mcp, project = _server(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        source, target = await _device(client), await _device(client)
        device = project.find_device_by_node_id(target)
        objects = [
            co for co in device.get_visible_com_objects() if co.db_id and co.dpt.token
        ]
        first, hidden = objects[:2]
        other = objects[2]
        other.dpt = dpt_from_token("5.001")
        # An instantiated object hidden by the current parameters.
        device._cached_visible_cos = [
            co for co in device.get_visible_com_objects() if co.id != hidden.id
        ]
        result = await _data(
            client,
            "project_link_com_objects",
            pairs=[
                dict(
                    source_node_id=source,
                    source_com_object_ref_id=src.id,
                    target_node_id=target,
                    target_com_object_ref_id=dst.id,
                )
                for src, dst in [(hidden, hidden), (first, other), (first, first)]
            ],
        )
        assert result["linked"] == 3
        assert result["warnings"] == [
            {"index": 0, "hidden": True, "hidden_sides": ["target"]},
            {
                "index": 1,
                "dpt_mismatch": {
                    "com_object": other.dpt.code,
                    "group_address": first.dpt.code,
                },
            },
        ]
