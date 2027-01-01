"""The configuration B.E.G.'s DALI app keeps for a B.E.G. DALI KNX gateway, as its B.E.G. DALI
tab shows it, and its changes."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal

from pydantic import StrictBool, StrictInt

from editor_mcp.context import McpContext, make_tool, require_project
from editor_mcp.tools.project import require_device

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.project.service import ProjectService

Action = Literal[
    "set_parameter",
    "set_group",
    "set_scene",
    "set_device_number",
    "set_location",
    "set_gateway",
]


def _whole(p: Mapping[str, Any], name: str) -> int:
    value = p.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} is a whole number, not {value!r}")
    return value


def _optional(p: Mapping[str, Any], name: str) -> int | None:
    return None if p.get(name) is None else _whole(p, name)


def _or_remove(p: Mapping[str, Any], name: str) -> int | None:
    """The whole number ``name``, or None with ``remove``: a missing one must not remove."""
    remove = p.get("remove")
    if remove is not None and not isinstance(remove, bool):
        raise ValueError(f"remove is true or false, not {remove!r}")
    if (p.get(name) is not None) == bool(remove):
        raise ValueError(f"{p.get('action')} needs either {name} or remove=true")
    return _optional(p, name)


def _text(p: Mapping[str, Any], name: str) -> str:
    value = p.get(name)
    if not isinstance(value, str):
        raise ValueError(f"{name} is a text, not {value!r}")
    return value


# What each action of edit takes besides the device.
ACTION_PARAMS: dict[str, tuple[str, ...]] = {
    "set_parameter": ("dali_device", "key", "value"),
    "set_group": ("dali_device", "group", "member", "channel"),
    "set_scene": ("dali_device", "scene", "level", "remove"),
    "set_device_number": ("dali_device", "device_number", "remove"),
    "set_location": ("dali_device", "location"),
    "set_gateway": ("name", "description"),
}


def edit(project: ProjectService, node_id: int, p: Mapping[str, Any]) -> None:
    """The change of project_beg_dali_edit (and the batch op edit_beg_dali) with its
    arguments."""
    action = p.get("action")
    if action == "set_gateway":
        name, description = p.get("name"), p.get("description")
        if name is None and description is None:
            raise ValueError("set_gateway needs a name or a description")
        project.beg_dali_set_gateway(
            node_id,
            name=None if name is None else _text(p, "name"),
            description=None if description is None else _text(p, "description"),
        )
        return
    device = _whole(p, "dali_device")
    if action == "set_parameter":
        project.beg_dali_set_parameter(
            node_id, device, _text(p, "key"), _whole(p, "value")
        )
    elif action == "set_group":
        member = p.get("member")
        if not isinstance(member, bool):
            raise ValueError(f"member is true or false, not {member!r}")
        project.beg_dali_set_group(
            node_id, device, _whole(p, "group"), member, _optional(p, "channel")
        )
    elif action == "set_scene":
        project.beg_dali_set_scene(
            node_id, device, _whole(p, "scene"), _or_remove(p, "level")
        )
    elif action == "set_device_number":
        project.beg_dali_set_device_number(
            node_id, device, _or_remove(p, "device_number")
        )
    elif action == "set_location":
        project.beg_dali_set_location(node_id, device, _text(p, "location"))
    else:
        raise ValueError(
            "action is set_parameter, set_group, set_scene, set_device_number, "
            "set_location or set_gateway"
        )


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    @tool("read")
    def project_beg_dali(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """The configuration of a B.E.G. DALI KNX gateway (93302: application 7401, 93338:
        7405) that B.E.G.'s DALI app keeps in the device's binary data, as its B.E.G. DALI tab
        shows it; address the device by node_id OR device_address. Texts are in the editor's
        language (English where the app has none). Returns {stored (false: the app has stored
        none yet, the first change starts one), error (why a stored one cannot be read),
        model, hardware_version, name, description, scene_names [16], devices [device],
        binding_checked (the application's "Device" and "Device Type" parameters are known),
        mismatches (the device numbers 0..63 whose application parameters do not match the
        binding: set "Device n" to 1 for a bound device number, else 0, and "Device Type n"
        to 0 standard, 1 emergency, 2 colour, 3 sensor, with project_set_parameter)}. A
        device: {id (dali_device in a change), name, type_name, device_type (DALI device
        type), role ("lamp": in any number of groups and scenes; "push_button": each channel
        sends to one group; "control": sends to one group), short_address (null: none),
        location, device_number (0..63 of the bound "Device n" parameters, null: unbound),
        highest_device_number (63, or 15 for a control device on hardware 2.0), channels, virtual (added in the app, not found on the bus), groups [0..15], scenes
        [16 levels 0..100 of a lamp, null: not in the scene; empty for other devices],
        parameters [{key, section, name, value (stored), shown_value (the value the app
        shows and selects: channel 1 of a sensor stores its operating mode while it is on
        and shows 0, on), text (the value as the app shows it, with its unit), enabled
        (false: cannot be changed now, the operating mode while channel 1 is off), kind
        ("choice": one of choices; "switch": 0 or 1; "level": 0..100, 101 not set;
        "number": minimum..maximum), minimum, maximum, unit, choices [{value, text}]}]}.
        A configuration stored under the name of older versions of the app
        (BegDaliKnxGateway_<the gateway's own individual address>) is read too; the first
        change stores it under today's name."""
        require_project(ctx)

        def read() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            return dataclasses.asdict(project.beg_dali(device.node_id))

        return ctx.run_locked(read)

    @tool("write", edits_project=True)
    def project_beg_dali_edit(
        action: Action,
        dali_device: StrictInt | None = None,
        key: str | None = None,
        value: StrictInt | None = None,
        group: StrictInt | None = None,
        member: StrictBool | None = None,
        channel: StrictInt | None = None,
        scene: StrictInt | None = None,
        level: StrictInt | None = None,
        device_number: StrictInt | None = None,
        remove: StrictBool | None = None,
        location: str | None = None,
        name: str | None = None,
        description: str | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Change the configuration of a B.E.G. DALI KNX gateway (see project_beg_dali) as its
        B.E.G. DALI tab does, in one undo step; address the device by node_id OR
        device_address, a DALI device by its id (dali_device). action "set_parameter"
        (dali_device, key, value: a parameter's key and value; the groups and scenes that
        follow from it change with it; setting channel 1 or the operating mode sets the
        other one too, and the value shown changes nothing), "set_group" (dali_device, group 0..15, member: a
        lamp joins or leaves the group; a control device sends to it, or to all again when
        it leaves; a push-button coupler needs the channel, from 1), "set_scene"
        (dali_device, scene 0..15, level 0..100, or remove=true to take the lamp out of the
        scene; lamps only; a colour lamp's scenes keep within its colour temperatures),
        "set_device_number" (dali_device, device_number 0..highest_device_number, free on the
        device's line, or remove=true to release it; the application's "Device" parameters
        stay as they are), "set_location" (dali_device, location) or "set_gateway" (name
        and/or description of the gateway). A value the app would not take is refused with the
        reason and nothing changes. Edits the project only: B.E.G.'s app programs the
        configuration into the gateway and its DALI devices, and the application's "Device"
        parameters have to match the binding (see mismatches). Returns the configuration as
        project_beg_dali does."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            edit(
                project,
                device.node_id,
                {
                    "action": action,
                    "dali_device": dali_device,
                    "key": key,
                    "value": value,
                    "group": group,
                    "member": member,
                    "channel": channel,
                    "scene": scene,
                    "level": level,
                    "device_number": device_number,
                    "remove": remove,
                    "location": location,
                    "name": name,
                    "description": description,
                },
            )
            return dataclasses.asdict(project.beg_dali(device.node_id))

        return ctx.run_locked(apply)
