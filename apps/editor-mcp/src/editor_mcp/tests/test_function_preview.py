"""The MCP tool that shows what a switchable light made from chosen group objects would be."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.function_suggestions_support import _button, _listen_only, _ref
from editor_mcp.tests.server_support import _FIXTURE, _build, _data
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._light import (
    BRIGHTNESS,
    DIM_STEPS,
    DIM_SWITCHING,
    STOP,
    UP_DOWN,
    make_blind,
    make_dimming,
)
from xknxeditor.app.plugins.project.tests.device_config_copy_paste_support import (
    _com_object,
)
from xknxeditor.proj.core.function_preview import FunctionRequest

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_PREVIEW = "project_preview_function"
_APPLY = "project_apply_function_preview"


async def _error(client: Client, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(_PREVIEW, args)


class _Light:
    """A push button and an actuator, both made from the button interface: the actuator's flags
    are set so that its objects 0 and 1 are the command and the state of a lamp. The lamp has the
    group addresses 1/0/3 and 1/0/4, the push button sends on 1/0/1."""

    def __init__(self, client: Client, project: ProjectService) -> None:
        self.client = client
        self.project = project

    async def build(self, path: Path) -> None:
        client = self.client
        await _data(client, "project_new", path=str(path / "p.xknx"))
        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        hall = self.project.create_space(building, "Room", "Hall")
        assert hall is not None
        self.hall = hall
        self.button = await _button(client)
        self.actuator = await _button(client)
        await _listen_only(client, self.actuator, _ref(1, 0))
        for flag, value in (("transmit", True), ("read", True), ("write", False)):
            await _data(
                client,
                "project_set_com_object_flag",
                flag=flag,
                value=value,
                **self.state,
            )
        self.gas = [
            (
                await _data(
                    client,
                    "project_create_group_address",
                    address=f"1/0/{number}",
                    name=name,
                )
            )["group_address_id"]
            for number, name in ((1, "Button"), (3, "Hall Light"), (4, "Hall State"))
        ]
        for ga_id, linked in zip(
            self.gas,
            (
                {**self.output, "com_object_ref_id": _ref(1, 0)},
                self.command,
                self.state,
            ),
            strict=True,
        ):
            await _data(
                client, "project_link_com_object", group_address_id=ga_id, **linked
            )

    @property
    def command(self) -> dict[str, Any]:
        return {"node_id": self.actuator, "com_object_ref_id": _ref(1, 0)}

    @property
    def state(self) -> dict[str, Any]:
        return {"node_id": self.actuator, "com_object_ref_id": _ref(1, 1)}

    @property
    def output(self) -> dict[str, Any]:
        """The push button's second channel, not linked."""
        return {"node_id": self.button, "com_object_ref_id": _ref(2, 0)}

    @property
    def shown(self) -> dict[str, Any]:
        return {"node_id": self.button, "com_object_ref_id": _ref(2, 1)}

    async def preview(self, *objects: dict[str, Any], **changed: Any) -> dict[str, Any]:
        args = {
            "name": "Hall Lamp",
            "space_id": self.hall,
            "group_range": "1/0",
            "objects": list(objects),
        }
        return await _data(self.client, _PREVIEW, **{**args, **changed})


async def test_a_push_button_for_a_lamp_with_addresses(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        address = (await _data(client, "project_get_device", node_id=house.actuator))[
            "individual_address"
        ]
        before = (project.revision, project.state_key(), len(project.history()))
        result = await house.preview(
            {"device_address": address, "com_object_ref_id": _ref(1, 0)},
            house.state,
            {**house.output, "role": "SwitchOnOff"},
            {**house.shown, "role": "InfoOnOff"},
        )
        assert before == (
            project.revision,
            project.state_key(),
            len(project.history()),
        )
        assert {k: result[k] for k in ("function_type", "name", "space_id")} == {
            "function_type": "FT-1",
            "name": "Hall Lamp",
            "space_id": house.hall,
        }
        assert result["space_name"] == "Hall"
        assert result["can_apply"] is True
        switching, state = result["group_addresses"]
        assert switching == {
            "role": "SwitchOnOff",
            "origin": "reused",
            "group_address_id": house.gas[1],
            "address": "1/0/3",
            "name": "Hall Light",
            "datapoint_type": "DPST-1-1",
            "sets_datapoint_type": False,
        }
        assert (state["role"], state["address"]) == ("InfoOnOff", "1/0/4")
        assert result["links"] == [
            {
                "node_id": house.actuator,
                "com_object_ref_id": _ref(1, 0),
                "role": "SwitchOnOff",
                "group_address_id": house.gas[1],
                "group_address": "1/0/3",
                "action": "keep",
                "is_sending": True,
            },
            {
                "node_id": house.button,
                "com_object_ref_id": _ref(2, 0),
                "role": "SwitchOnOff",
                "group_address_id": house.gas[1],
                "group_address": "1/0/3",
                "action": "add",
                "is_sending": True,
            },
            {
                "node_id": house.actuator,
                "com_object_ref_id": _ref(1, 1),
                "role": "InfoOnOff",
                "group_address_id": house.gas[2],
                "group_address": "1/0/4",
                "action": "keep",
                "is_sending": True,
            },
            {
                "node_id": house.button,
                "com_object_ref_id": _ref(2, 1),
                "role": "InfoOnOff",
                "group_address_id": house.gas[2],
                "group_address": "1/0/4",
                "action": "add",
                "is_sending": True,
            },
        ]
        command = result["objects"][0]
        assert command["role"] == "SwitchOnOff"
        assert "only listens" in command["reason"]
        assert command["name"] == "K 1 (...) - Output  ·  Switching"


async def test_new_addresses_and_an_unclear_push_button(tmp_path: Path) -> None:
    """The output of this push button can be read, as the state of an actuator can."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        result = await house.preview(house.output)
        assert result["can_apply"] is False
        assert result["group_addresses"] == result["links"] == []
        assert result["objects"][0]["role"] is None
        (point,) = result["points"]
        assert (point["code"], point["blocking"]) == ("unclear_role", True)
        assert point["objects"] == [house.output]

        group = next(
            r["id"]
            for r in (await _data(client, "project_list_group_ranges"))["items"]
            if r["address"] == "1/0"
        )
        await _data(
            client,
            "project_create_group_address",
            address="1/0/9",
            name="Hall Lamp",
        )
        args = {**house.output, "role": "SwitchOnOff"}
        result = await house.preview(
            args,
            {**house.shown, "role": "InfoOnOff"},
            group_range=None,
            group_range_id=group,
            state_name="Hall Lamp On",
        )
        assert result["group_range_id"] == group
        assert [
            (a["origin"], a["group_address_id"], a["address"], a["name"])
            for a in result["group_addresses"]
        ] == [
            ("new", None, "1/0/0", "Hall Lamp"),
            ("new", None, "1/0/2", "Hall Lamp On"),
        ]
        points = {p["code"]: p for p in result["points"]}
        assert set(points) == {"name_in_use", "nothing_switched", "state_not_sent"}
        assert points["name_in_use"]["group_addresses"][0]["address"] == "1/0/9"


async def test_a_group_of_its_own_for_the_state(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        await _data(
            client, "project_create_group_address", address="1/1/2", name="Used"
        )
        states = next(
            r["id"]
            for r in (await _data(client, "project_list_group_ranges"))["items"]
            if r["address"] == "1/1"
        )
        chosen = (
            {**house.output, "role": "SwitchOnOff"},
            {**house.shown, "role": "InfoOnOff"},
        )
        assert "state_group_range_id" not in await house.preview(*chosen)
        for group in ({"state_group_range": "1/1"}, {"state_group_range_id": states}):
            result = await house.preview(*chosen, **group)
            assert result["state_group_range_id"] == states
            assert result["group_range_id"] != states
            assert [a["address"] for a in result["group_addresses"]] == [
                "1/0/0",
                "1/1/0",
            ]
        for number in range(256):
            if number != 2:
                project.create_group_address(f"1/1/{number}", "")
        result = await house.preview(*chosen, state_group_range="1/1")
        (point,) = [p for p in result["points"] if p["code"] == "no_free_address"]
        (full,) = point["group_ranges"]
        assert (full["group_range_id"], full["address"]) == (states, "1/1")
        assert all("group_ranges" not in p for p in result["points"] if p != point)

        args: dict[str, Any] = {
            "name": "Lamp",
            "space_id": house.hall,
            "group_range": "1/0",
            "objects": [house.command],
        }
        await _error(client, "no group range", **args, state_group_range="9/9")
        await _error(client, "middle group", **args, state_group_range="1")
        await _error(
            client,
            "only one",
            **args,
            state_group_range="1/1",
            state_group_range_id=states,
        )


async def test_what_the_push_button_sends_on_now(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        await _data(
            client,
            "project_set_group_address_central",
            group_address_id=house.gas[0],
            central=True,
        )
        sends = {"node_id": house.button, "com_object_ref_id": _ref(1, 0)}
        result = await house.preview(house.command, {**sends, "role": "SwitchOnOff"})
        link = result["links"][1]
        assert (link["action"], link["is_sending"]) == ("add", True)
        assert link["replaces_sending_group_address_id"] == house.gas[0]
        assert {p["code"] for p in result["points"] if p["blocking"]} == {
            "sends_elsewhere"
        }


async def test_several_addresses_that_fit(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        await _data(
            client,
            "project_link_com_object",
            group_address="1/0/1",
            **house.command,
        )
        (address,) = (await house.preview({**house.command, "role": "SwitchOnOff"}))[
            "group_addresses"
        ]
        assert (address["origin"], address["address"]) == ("open", None)
        assert [c["address"] for c in address["candidates"]] == ["1/0/3", "1/0/1"]


async def test_what_is_refused(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        args: dict[str, Any] = {
            "name": "Lamp",
            "space_id": 1,
            "group_range": "1/0",
            "objects": [{"node_id": 1, "com_object_ref_id": "x"}],
        }
        await _error(client, "no project", **args)
        house = _Light(client, project)
        await house.build(tmp_path)
        args = {**args, "space_id": house.hall, "objects": [house.command]}
        await _error(client, "no space", **{**args, "space_id": 999})
        await _error(client, "exactly one", **{**args, "group_range_id": 1})
        await _error(client, "exactly one", **{**args, "group_range": None})
        await _error(client, "no group range", **{**args, "group_range": "9/9"})
        await _error(client, "middle group", **{**args, "group_range": "1"})
        await _error(client, "needs a name", **{**args, "name": " "})
        await _error(client, "at least one", **{**args, "objects": []})
        await _error(
            client, "more than once", **{**args, "objects": [house.command] * 2}
        )
        unknown = {**house.command, "com_object_ref_id": "x"}
        await _error(client, "no com-object", **{**args, "objects": [unknown]})
        await _error(
            client, "no device", **{**args, "objects": [{**unknown, "node_id": 99}]}
        )
        await _error(client, "role", **{**args, "objects": [{**unknown, "role": "x"}]})


async def test_an_object_the_parameters_hide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.device import Device

    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        output = {**house.output, "role": "SwitchOnOff"}
        assert "hidden" not in (await house.preview(output))["objects"][0]
        monkeypatch.setattr(Device, "get_visible_com_objects", lambda _self: [])
        assert (await house.preview(output))["objects"][0]["hidden"] is True


async def test_a_previewed_light_is_made(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        chosen = (
            house.command,
            house.state,
            {**house.output, "role": "SwitchOnOff"},
            {**house.shown, "role": "InfoOnOff"},
        )
        steps = len(project.history())
        preview = await house.preview(*chosen)
        made = await _data(client, _APPLY, preview_id=preview["preview_id"])
        assert made == {
            "function_id": made["function_id"],
            "name": "Hall Lamp",
            "space_id": house.hall,
            "group_addresses": [
                {
                    "role": "SwitchOnOff",
                    "group_address_id": house.gas[1],
                    "address": "1/0/3",
                    "name": "Hall Light",
                },
                {
                    "role": "InfoOnOff",
                    "group_address_id": house.gas[2],
                    "address": "1/0/4",
                    "name": "Hall State",
                },
            ],
            "links_added": 2,
        }
        function = project.find_function(made["function_id"])
        assert function is not None
        assert [g.role for g in function.group_addresses] == [
            "SwitchOnOff",
            "InfoOnOff",
        ]
        links = await _data(
            client, "project_list_links", node_id=house.button, group_address="1/0/3"
        )
        assert links["count"] == 1
        assert len(project.history()) == steps + 1
        # It is used up; and its group addresses are in a function now.
        await _refused(client, "no preview", preview["preview_id"])
        again = await house.preview(*chosen)
        assert again["can_apply"] is False
        assert "preview_id" not in again

        await _data(client, "project_undo")
        assert project.find_function(made["function_id"]) is None


async def test_only_what_was_shown_is_made(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        chosen = {**house.output, "role": "SwitchOnOff"}
        preview = await house.preview(chosen)
        assert preview["group_addresses"][0]["address"] == "1/0/0"
        await _data(client, "project_create_group_address", address="1/0/0")
        steps = len(project.history())
        await _refused(client, "changed", preview["preview_id"])
        assert len(project.history()) == steps
        preview = await house.preview(chosen)
        assert preview["group_addresses"][0]["address"] == "1/0/2"

        # A preview is of the project it was made in.
        await _data(client, "project_new", path=str(tmp_path / "other.xknx"))
        await _refused(client, "no preview", preview["preview_id"])


async def test_the_address_to_take_where_several_fit(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        chosen = (
            house.command,
            house.state,
            {
                "node_id": house.button,
                "com_object_ref_id": _ref(1, 0),
                "role": "SwitchOnOff",
            },
        )
        preview = await house.preview(*chosen)
        assert preview["group_addresses"][0]["origin"] == "open"
        for address in (
            {"switching_group_address": "1/0/3"},
            {"switching_group_address_id": house.gas[1]},
        ):
            preview = await house.preview(*chosen, **address)
            assert preview["can_apply"] is True
            assert preview["group_addresses"][0]["address"] == "1/0/3"
        await _data(client, _APPLY, preview_id=preview["preview_id"])
        links = await _data(client, "project_list_links", node_id=house.button)
        assert {
            link["group_address_id"]: link["is_sending"] for link in links["items"]
        } == {
            house.gas[0]: False,
            house.gas[1]: True,
        }
        with pytest.raises(Exception, match="does not fit"):
            await house.preview(*chosen, state_group_address="1/0/1")


async def _refused(client: Client, match: str, preview_id: str) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(_APPLY, {"preview_id": preview_id})


def test_without_a_project(tmp_path: Path) -> None:
    _mcp, project = _build(tmp_path)
    assert project.preview_function(FunctionRequest("FT-1", "Lamp", (), 1, 1)) is None


class _Dimmable(_Light):
    """The same devices as a dimmer and a push button that dims, with nothing linked."""

    async def build(self, path: Path) -> None:
        await super().build(path)
        make_dimming(self.project, self.actuator, actuator=True)
        make_dimming(self.project, self.button)

    def part(self, node_id: int, suffix: str, **more: Any) -> dict[str, Any]:
        found = _com_object(self.project, node_id, suffix)
        return {"node_id": node_id, "com_object_ref_id": found.id, **more}

    @property
    def objects(self) -> list[dict[str, Any]]:
        return [
            *(
                self.part(node_id, suffix)
                for node_id in (self.actuator, self.button)
                for suffix in (DIM_SWITCHING, DIM_STEPS)
            ),
            self.part(self.actuator, BRIGHTNESS, role="InfoDimmingValue"),
        ]


async def test_a_dimmable_light(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Dimmable(client, project)
        await house.build(tmp_path)
        steps = len(project.history())
        project.create_group_address("1/1/0", "Used")
        result = await house.preview(
            *house.objects,
            function_type="FT-6",
            addresses=[
                {"role": "DimmingControl", "group_range": "1/1"},
                {"role": "InfoDimmingValue", "name": "How Bright"},
            ],
        )
        assert result["function_type"] == "FT-6"
        assert [o["role"] for o in result["objects"]] == [
            *("SwitchOnOff", "DimmingControl") * 2,
            "InfoDimmingValue",
        ]
        shown = [(a["role"], a["address"], a["name"], a["datapoint_type"]) for a in result["group_addresses"]]  # fmt: skip
        assert shown == [
            ("SwitchOnOff", "1/0/0", "Hall Lamp", "DPST-1-1"),
            ("DimmingControl", "1/1/1", "Hall Lamp Dimming", "DPST-3-7"),
            ("InfoDimmingValue", "1/0/2", "How Bright", "DPST-5-1"),
        ]
        ranges = [a.get("group_range_id") for a in result["group_addresses"]]
        assert ranges[0] is ranges[2] is None and ranges[1] is not None
        assert "state_group_range_id" not in result
        (missing,) = [p for p in result["points"] if p["code"] == "no_state"]
        assert missing["roles"] == ["InfoOnOff"]

        made = await _data(client, _APPLY, preview_id=result["preview_id"])
        assert [(a["role"], a["address"]) for a in made["group_addresses"]] == [
            (role, address) for role, address, _name, _dpt in shown
        ]
        assert made["links_added"] == 5
        assert len(project.history()) == steps + 2
        await _data(client, "project_undo")
        assert project.find_function(made["function_id"]) is None


async def test_a_brightness_that_is_not_clear(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Dimmable(client, project)
        await house.build(tmp_path)
        *others, shown = house.objects
        del shown["role"]
        result = await house.preview(*others, shown, function_type="FT-6")
        assert result["can_apply"] is False
        assert result["objects"][-1]["role"] is None
        assert "5.001" in result["objects"][-1]["reason"]


async def test_what_is_refused_for_a_role(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Dimmable(client, project)
        await house.build(tmp_path)
        args: dict[str, Any] = {
            "name": "Lamp",
            "space_id": house.hall,
            "group_range": "1/0",
            "objects": house.objects,
            "function_type": "FT-6",
        }
        dims = {"role": "DimmingControl"}
        for match, more in (
            ("more than once", {"addresses": [{**dims, "name": "A"}, {**dims, "name": "B"}]}),
            ("more than once", {"state_name": "A", "addresses": [{"role": "InfoOnOff", "name": "B"}]}),
            ("only one of group_range_id", {"addresses": [{**dims, "group_range": "1/0", "group_range_id": 1}]}),
            ("no group range", {"addresses": [{**dims, "group_range": "9/9"}]}),
            ("pass name", {"addresses": [{"role": "SwitchOnOff", "name": "A"}]}),
            ("does not fit DimmingControl", {"addresses": [{**dims, "group_address": "1/0/3"}]}),
        ):  # fmt: skip
            await _error(client, match, **args, **more)
        await _error(
            client,
            "no role",
            **{**args, "function_type": "FT-1", "addresses": [{**dims, "name": "A"}]},
        )


async def test_a_blind(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Dimmable(client, project)
        await house.build(tmp_path)
        make_blind(project, house.actuator, actuator=True)
        make_blind(project, house.button)
        moving = [
            house.part(node_id, suffix)
            for node_id in (house.actuator, house.button)
            for suffix in (UP_DOWN, STOP)
        ]
        position = house.part(house.actuator, BRIGHTNESS)
        result = await house.preview(*moving, position, function_type="FT-7")
        assert result["can_apply"] is False
        assert [o["role"] for o in result["objects"]] == [
            *("MoveUpDown", "StopStepUpDown") * 2,
            None,
        ]
        target = "TargetPositionBlindsPercentage"
        result = await house.preview(
            *moving,
            {**position, "role": target},
            function_type="FT-7",
            addresses=[{"role": target, "name": "Go To", "group_range": "1/0"}],
        )
        *inside, outside = result["group_addresses"]
        assert all("in_function" not in a for a in inside)
        assert (outside["role"], outside["name"], outside["in_function"]) == (
            target,
            "Go To",
            False,
        )
        (point,) = [p for p in result["points"] if p["code"] == "not_in_function"]
        assert (point["roles"], point["blocking"]) == ([target], False)

        made = await _data(client, _APPLY, preview_id=result["preview_id"])
        assert [a["role"] for a in made["group_addresses"]] == [
            "MoveUpDown",
            "StopStepUpDown",
        ]
        (left_out,) = made["not_in_function"]
        assert (left_out["role"], left_out["address"], left_out["name"]) == (
            target,
            outside["address"],
            "Go To",
        )
        assert made["links_added"] == 5

        args: dict[str, Any] = {
            "name": "Blind",
            "space_id": house.hall,
            "group_range": "1/0",
            "objects": moving,
            "function_type": "FT-7",
        }
        await _error(client, "no role", **args, state_name="A")
        await _error(
            client, "pass name", **args, addresses=[{"role": "MoveUpDown", "name": "A"}]
        )


async def test_a_socket(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _Light(client, project)
        await house.build(tmp_path)
        result = await house.preview(house.command, house.state, function_type="FT-10")
        made = await _data(client, _APPLY, preview_id=result["preview_id"])
        assert "not_in_function" not in made
        function = project.find_function(made["function_id"])
        assert function is not None and function.function_type == "FT-10"
