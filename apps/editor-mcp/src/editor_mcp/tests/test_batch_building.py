"""Building parts, functions and names of areas and lines in project_batch: a house takes a few
calls, each operation tells and refuses what its own tool does, and a refused one takes back what
came before it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.tests.server_support import _build, _data
from editor_mcp.tests.structure_support import _device, _needs_fixture

_NONE = 987654
_TOO_LONG = "x" * 256


async def _batch(client: Client, *operations: tuple[str, dict[str, Any]], **args: Any):
    return await _data(
        client,
        "project_batch",
        operations=[{"op": op, "params": params} for op, params in operations],
        **args,
    )


async def _results(
    client: Client, *operations: tuple[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """The results of a batch that is applied completely."""
    done = await _batch(client, *operations)
    assert done["applied"] and not done["failed"], done
    return [r["result"] for r in done["results"]]


async def _error(client: Client, op: str, params: dict[str, Any]) -> str:
    done = await _batch(client, (op, params))
    assert done["rolled_back"], done
    return done["results"][0]["error"]


async def _house(client: Client, tmp_path: Path) -> dict[str, int]:
    """A project with a building, a floor, a room and a function; the ids of each."""
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))

    async def space(space_type: str, parent: int | None) -> int:
        made = await _data(
            client,
            "project_create_space",
            space_type=space_type,
            name=space_type,
            parent_id=parent,
        )
        return made["space_id"]

    building = await space("Building", None)
    floor = await space("Floor", building)
    room = await space("Room", floor)
    function = await _data(
        client, "project_create_function", space_id=room, name="Light"
    )
    return {
        "building": building,
        "floor": floor,
        "room": room,
        "function": function["function_id"],
    }


async def test_a_house_takes_at_most_six_calls(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        calls = 0

        async def step(
            *operations: tuple[str, dict[str, Any]],
        ) -> list[dict[str, Any]]:
            nonlocal calls
            calls += 1
            return await _results(client, *operations)

        (house,) = await step(
            ("create_space", {"space_type": "Building", "name": "House"})
        )
        floors = await step(
            *(
                (
                    "create_space",
                    {
                        "space_type": "Floor",
                        "name": f"Floor {n}",
                        "parent_id": house["space_id"],
                    },
                )
                for n in range(2)
            )
        )
        rooms = await step(
            *(
                (
                    "create_space",
                    {
                        "space_type": "Room",
                        "name": f"Room {n}",
                        "parent_id": floors[n % 2]["space_id"],
                    },
                )
                for n in range(10)
            )
        )
        made = await step(
            *(
                (
                    "create_function",
                    {"space_id": rooms[n % 10]["space_id"], "name": f"Light {n}"},
                )
                for n in range(20)
            ),
            *(
                ("create_group_address", {"address": f"1/{m}/{n}", "dpt": "1.001"})
                for n in range(1, 21)
                for m in (1, 2)
            ),
        )
        roles = ("SwitchOnOff", "InfoOnOff")
        await step(
            *(
                (
                    "add_function_group_address",
                    {
                        "function_id": made[n]["function_id"],
                        "group_address": f"1/{m}/{n + 1}",
                        "role": role,
                    },
                )
                for n in range(20)
                for m, role in enumerate(roles, 1)
            )
        )
        assert calls <= 6

        found = project.find_space(house["space_id"])
        assert found is not None
        assert [f.name for f in found.children] == ["Floor 0", "Floor 1"]
        assert [len(f.children) for f in found.children] == [5, 5]
        functions = [
            function
            for floor in found.children
            for room in floor.children
            for function in room.functions
        ]
        assert len(functions) == 20
        for function in functions:
            n = int(function.name.removeprefix("Light "))
            assert [(ref.text, ref.role) for ref in function.group_addresses] == [
                (f"1/{m}/{n + 1}", role) for m, role in enumerate(roles, 1)
            ]


@_needs_fixture
async def test_each_operation_does_what_its_tool_does(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _house(client, tmp_path)
        node = await _device(client)
        address = project.find_device_by_node_id(node).individual_address
        area = project.get_areas()[0]
        line = project.get_lines(area.id)[0]
        ga = project.create_group_address("1/1/1", "Dim")
        results = await _results(
            client,
            ("create_space", {"space_type": "Room", "parent_id": ids["floor"]}),
            (
                "create_space",
                {
                    "space_type": "Corridor",
                    "name": "Hall",
                    "parent_id": ids["floor"],
                    "count": 2,
                },
            ),
            ("rename_space", {"space_id": ids["room"], "name": "Kitchen"}),
            (
                "move_space",
                {"space_id": ids["room"], "new_parent_id": ids["building"]},
            ),
            ("set_device_space", {"device_address": address, "space_id": ids["room"]}),
            ("create_function", {"space_id": ids["room"], "function_type": "FT-10"}),
            (
                "set_function_type",
                {"function_id": ids["function"], "function_type": "FT-6"},
            ),
            # A role that only the new type has.
            (
                "add_function_group_address",
                {
                    "function_id": ids["function"],
                    "group_address_id": ga,
                    "role": "DimmingValue",
                },
            ),
            ("rename_area", {"area_id": area.id, "name": "House"}),
            ("rename_line", {"line_id": line.id, "name": "Down"}),
        )
        assert results[0]["name"] == "New room"
        assert len(results[1]["space_ids"]) == 2
        assert results[4] == {"node_id": node, "space_id": ids["room"]}
        assert results[5]["function_type"] == "FT-10"

        building = project.find_space(ids["building"])
        assert ids["room"] in [s.id for s in building.children]
        kitchen = project.find_space(ids["room"])
        assert kitchen.name == "Kitchen"
        assert [d.id for d in kitchen.devices] == [node]
        light = project.find_function(ids["function"])
        assert light.function_type == "FT-6"
        assert [r.role for r in light.group_addresses] == ["DimmingValue"]
        assert project.find_topology("area", area.id).name == "House"
        assert project.find_topology("line", line.id).name == "Down"

        # Out of its room, by a space_id of null and by none.
        for params in ({"node_id": node, "space_id": None}, {"node_id": node}):
            await _results(
                client,
                ("set_device_space", {"node_id": node, "space_id": ids["room"]}),
                ("set_device_space", params),
            )
            assert not project.find_space(ids["room"]).devices


@_needs_fixture
async def test_several_devices_go_into_a_room_in_one_undo_step(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        room = (await _house(client, tmp_path))["room"]
        nodes = [await _device(client) for _ in range(3)]
        done = await _batch(
            client,
            *(
                ("set_device_space", {"node_id": node, "space_id": room})
                for node in nodes
            ),
            one_undo_step=True,
        )
        assert done["applied"], done
        assert {d.id for d in project.find_space(room).devices} == set(nodes)
        project.undo()
        assert not project.find_space(room).devices
        assert {d.id for d in project.get_unassigned_devices()} == set(nodes)


@_needs_fixture
async def test_an_operation_refuses_with_the_words_of_its_tool(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _house(client, tmp_path)
        node = await _device(client)
        ga = project.create_group_address("1/1/1", "A")
        floor, room, function = ids["floor"], ids["room"], ids["function"]
        link = project.add_function_group_address(function, ga)
        refused: list[tuple[str, dict[str, Any]]] = [
            ("create_space", {"space_type": "Room", "name": "R"}),
            ("create_space", {"space_type": "Garden"}),
            ("create_space", {"space_type": "Building", "parent_id": _NONE}),
            ("create_space", {"space_type": "Building", "usage": "SU-1"}),
            ("create_space", {"space_type": "Building", "count": 101}),
            ("rename_space", {"space_id": _NONE, "name": "R"}),
            ("move_space", {"space_id": room}),
            ("move_space", {"space_id": floor, "new_parent_id": floor}),
            ("move_space", {"space_id": room, "new_parent_id": _NONE}),
            ("set_device_space", {"node_id": node, "space_id": floor}),
            ("set_device_space", {"node_id": node, "space_id": _NONE}),
            ("set_device_space", {"node_id": _NONE, "space_id": room}),
            ("set_device_space", {"space_id": room}),
            ("create_function", {"space_id": _NONE}),
            ("create_function", {"space_id": room, "count": 0}),
            ("set_function_type", {"function_id": _NONE, "function_type": "FT-1"}),
            (
                "add_function_group_address",
                {"function_id": function, "group_address_id": ga, "role": "MoveUpDown"},
            ),
            (
                "add_function_group_address",
                {"function_id": function, "group_address": "9/1/1"},
            ),
            ("add_function_group_address", {"function_id": function}),
            ("set_function_group_address_role", {"link_id": _NONE}),
            (
                "set_function_group_address_role",
                {"link_id": link, "role": "MoveUpDown"},
            ),
            (
                "add_function_group_address",
                {"function_id": _NONE, "group_address_id": ga},
            ),
            ("rename_area", {"area_id": _NONE, "name": "A"}),
            ("rename_line", {"line_id": _NONE, "name": "L"}),
        ]
        before = project.cursor
        for op, params in refused:
            with pytest.raises(ToolError) as told:
                await client.call_tool(f"project_{op}", params)
            assert await _error(client, op, params) == str(told.value), (op, params)
        assert project.cursor == before


async def test_the_dry_run_checks_types_names_and_params(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _house(client, tmp_path)
        room, function = ids["room"], ids["function"]
        area = project.get_areas()[0].id
        before = project.cursor
        for op, params, issue in (
            ("create_space", {"space_type": "Garden"}, "unknown space_type 'Garden'"),
            ("create_space", {}, "missing params: space_type"),
            ("create_space", {"space_type": 5}, "space_type must be a text"),
            (
                "create_space",
                {"space_type": "Building", "name": _TOO_LONG},
                "name must have at most 255 characters",
            ),
            ("create_space", {"space_type": "Room", "count": 0}, "count must be 1"),
            (
                "create_space",
                {"space_type": "Room", "parent": 1},
                "unknown params: parent; allowed: space_type, name, parent_id",
            ),
            ("rename_space", {"space_id": room, "name": _TOO_LONG}, "at most 255"),
            ("rename_space", {"space_id": room, "name": None}, "name must be a text"),
            ("rename_space", {"space_id": "x", "name": "R"}, "space_id: "),
            ("move_space", {"space_id": room, "parent_id": 1}, "unknown params"),
            (
                "set_device_space",
                {"device": "1.1.1", "space_id": room},
                "'device' in the op list stands for that pair",
            ),
            (
                "create_function",
                {"space_id": room, "function_type": "FT-2"},
                "function_type: Input should be 'FT-0'",
            ),
            ("create_function", {"space_id": room, "count": 101}, "count must be 1"),
            (
                "create_function",
                {"space_id": room, "name": _TOO_LONG},
                "name must have at most 255 characters",
            ),
            (
                "set_function_type",
                {"function_id": function, "function_type": "Light"},
                "function_type: Input should be",
            ),
            (
                "add_function_group_address",
                {"function_id": function, "ga": "1/1/1"},
                "'ga' in the op list stands for that pair",
            ),
            (
                "add_function_group_address",
                {
                    "function_id": function,
                    "group_address": "1/1/1",
                    "role": _TOO_LONG,
                },
                "role must have at most 255 characters",
            ),
            ("rename_area", {"area_id": area, "name": _TOO_LONG}, "at most 255"),
            ("rename_line", {"line_id": 1, "name": _TOO_LONG}, "at most 255"),
            ("create_area", {"area_number": 9, "medium": "WiFi"}, "one of: TP, PL"),
            (
                "create_line",
                {"area_id": area, "line_number": 9, "medium": ["TP"]},
                "medium must be one of: TP, PL, RF, IP, IoT",
            ),
        ):
            checked = await _batch(client, (op, params), dry_run=True)
            assert not checked["valid"], (op, params)
            assert issue in checked["results"][0]["issue"], (op, params)
            # The batch itself refuses it with the same words.
            assert await _error(client, op, params) == checked["results"][0]["issue"], (
                op
            )
        good = await _batch(
            client, ("create_space", {"space_type": "Building"}), dry_run=True
        )
        assert good["valid"]
        assert project.cursor == before


@_needs_fixture
@pytest.mark.parametrize(
    "refused",
    [
        ("create_space", {"space_type": "Room"}),
        ("set_device_space", {"node_id": _NONE}),
        ("create_function", {"space_id": _NONE}),
        ("rename_line", {"line_id": _NONE, "name": "L"}),
    ],
)
async def test_a_refused_operation_takes_back_the_building(
    tmp_path: Path, refused: tuple[str, dict[str, Any]]
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        ids = await _house(client, tmp_path)
        node = await _device(client)
        ga = project.create_group_address("1/1/1", "A")
        area = project.get_areas()[0].id
        # A step to redo, which the batch must not cost.
        await _data(client, "project_rename_space", space_id=ids["room"], name="Bath")
        await _data(client, "project_undo")

        async def state() -> tuple[Any, ...]:
            return (
                await _data(client, "project_spaces"),
                await _data(client, "project_topology"),
                project.cursor,
                project.can_undo,
                project.can_redo,
                [step.display_text for step in project.history()],
            )

        before = await state()
        assert project.can_redo
        function = {"function_id": ids["function"]}
        done = await _batch(
            client,
            (
                "create_space",
                {"space_type": "Room", "parent_id": ids["floor"], "count": 3},
            ),
            ("rename_space", {"space_id": ids["room"], "name": "Kitchen"}),
            ("move_space", {"space_id": ids["room"], "new_parent_id": ids["building"]}),
            ("set_device_space", {"node_id": node, "space_id": ids["room"]}),
            ("create_function", {"space_id": ids["room"], "count": 2}),
            ("set_function_type", {**function, "function_type": "FT-6"}),
            ("add_function_group_address", {**function, "group_address_id": ga}),
            ("rename_area", {"area_id": area, "name": "House"}),
            refused,
            ("rename_space", {"space_id": ids["floor"], "name": "Never"}),
        )
        assert [r["status"] for r in done["results"]] == [
            *["ok"] * 8,
            "error",
            "skipped",
        ]
        assert done["rolled_back"] and not done["applied"]
        assert await state() == before
        await _data(client, "project_redo")
        assert project.find_space(ids["room"]).name == "Bath"


async def test_the_medium_of_a_new_area_and_line(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        area = next(a.id for a in project.get_areas() if a.area_number == 1)
        # The main line of a new project is IP, which a line takes over by default.
        tp, default, none = await _results(
            client,
            ("create_line", {"area_id": area, "line_number": 2, "medium": "TP"}),
            ("create_line", {"area_id": area, "line_number": 3}),
            ("create_line", {"area_id": area, "line_number": 4, "medium": None}),
        )
        assert [r["medium"] for r in (tp, default, none)] == ["TP", "IP", "IP"]
        assert project.find_line(tp["line_id"]).medium_type == "MT-0"
        made = await _data(
            client, "project_create_line", area_id=area, line_number=5, medium="RF"
        )
        assert made["medium"] == "RF"
        made = await _data(client, "project_create_line", area_id=area)
        assert made["medium"] == "IP"

        pl, bare = await _results(
            client,
            ("create_area", {"area_number": 5, "medium": "PL"}),
            ("create_area", {"area_number": 6}),
        )
        assert (pl["medium"], bare["medium"]) == ("PL", None)
        (main,) = project.get_lines(pl["area_id"])
        assert (main.line_number, main.medium_type) == (0, "MT-1")
        assert project.get_lines(bare["area_id"]) == []
        made = await _data(client, "project_create_area", area_number=7)
        assert made["medium"] == "TP"

        # What the rules of the topology refuse is refused with the reason of the tool.
        before = project.cursor
        for op, params in (
            ("create_area", {"area_number": 8, "medium": "RF"}),
            (
                "create_line",
                {"area_id": pl["area_id"], "line_number": 1, "medium": "TP"},
            ),
        ):
            with pytest.raises(ToolError) as told:
                await client.call_tool(f"project_{op}", params)
            assert await _error(client, op, params) == str(told.value)
        assert project.cursor == before
