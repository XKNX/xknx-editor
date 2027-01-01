# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""MCP tools for removing and copying devices, building functions and group ranges: the edits of
the device tree's context menu, the Buildings view and the group address folders."""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict

from editor_mcp.context import McpContext, make_tool, require_project
from editor_mcp.full_tables import outgrown_tables
from editor_mcp.loaded_keys import removed_loaded_keys
from editor_mcp.tools.project import (
    Name,
    NumberAllocation,
    check_datapoint_type,
    com_object_hidden,
    lost_with_group_addresses,
    require_device,
    require_group_address_id,
    require_space,
    unsecured_ids,
)
from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.plugins.backups.store import BackupError
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.project.paste import (
    PasteError,
    PasteKind,
    PasteTarget,
    TargetKind,
    paste_error_text,
)
from xknxeditor.app.plugins.project.service_mixins.functions import (
    FunctionPreviewOutdated,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import (
    OnLost,
    told_per_copy,
)
from xknxeditor.app.plugins.project.service_mixins.security import SecurityTablesFull
from xknxeditor.app.plugins.project.space_text import default_function_name
from xknxeditor.proj.core.function_preview import (
    ChosenObject,
    FunctionRequest,
    preview_points,
)
from xknxeditor.proj.core.function_roles import FUNCTION_POINTS
from xknxeditor.proj.core.medium import MediumError
from xknxeditor.proj.core.paste import (
    AddressPool,
    Allocation,
    GroupAddressCopy,
    PasteOptions,
    group_base,
    place_range,
)

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.project.function_search import FunctionSearch
    from xknxeditor.app.plugins.project.service import (
        MissingLinks,
        ParameterReset,
        ProjectService,
        RemovedLink,
    )
    from xknxeditor.proj.core.function_preview import FunctionPreview
    from xknxeditor.proj.core.service import (
        FunctionCandidate,
        FunctionGroupAddressInfo,
        FunctionInfo,
        GroupRangeInfo,
    )

# The function types the Buildings view offers (KNX FunctionType codes): custom, switchable light,
# dimmable light, sun protection, heating (switching), heating (continuous), socket.
FunctionType = Literal["FT-0", "FT-1", "FT-6", "FT-7", "FT-8", "FT-9", "FT-10"]

# The roles of the function types project_preview_function takes.
PreviewedRole = Literal[
    "SwitchOnOff",
    "DimmingControl",
    "DimmingValue",
    "InfoOnOff",
    "InfoDimmingValue",
    "MoveUpDown",
    "StopStepUpDown",
    "TargetPositionBlindsPercentage",
    "TargetPositionSlatPercentage",
    "CurrentAbsolutePositionBlindsPercentage",
    "CurrentAbsolutePositionSlatPercentage",
]

_MAX_COPIES = 100
# How often the functions to suggest are searched while the project changes, before giving up.
_SEARCHES = 3
# How many previewed functions are kept to be applied.
_KEPT_PREVIEWS = 20


class AcceptedSuggestion(BaseModel):
    """A suggested building function to create, with what is to be other than suggested."""

    model_config = ConfigDict(extra="forbid")

    suggestion_id: str
    name: str | None = None
    function_type: FunctionType | None = None
    space_id: int | None = None


class FunctionObject(BaseModel):
    """A group object for a building function, and what it is for when the user says it."""

    model_config = ConfigDict(extra="forbid")

    com_object_ref_id: str
    node_id: int | None = None
    device_address: str | None = None
    role: PreviewedRole | None = None


class FunctionAddress(BaseModel):
    """What the group address of a role is to be: one of its candidates, or for a new one its
    group and name."""

    model_config = ConfigDict(extra="forbid")

    role: PreviewedRole
    group_address_id: int | None = None
    group_address: str | None = None
    group_range_id: int | None = None
    group_range: str | None = None
    name: Name = ""


def _suggestion_id(candidate: FunctionCandidate) -> str:
    """The device and channel of a suggested function: the same as long as it is suggested."""
    return f"{candidate.device_id}:{candidate.channel_id}"


@dataclass(frozen=True)
class _FoundGroup:
    """A group of the group address tree and the id of the main group it is in (None: it is
    a main group)."""

    node: GroupRangeInfo
    parent_id: int | None


def _group_range(project: ProjectService, range_id: int | str) -> _FoundGroup | None:
    """The group with the id or the printed address ``range_id`` in the group address tree
    (nested at any depth), None for none."""
    stack: list[tuple[GroupRangeInfo, int | None]] = [
        (node, None) for node in project.get_group_range_tree()
    ]
    while stack:
        node, parent_id = stack.pop()
        if range_id in (node.id, node.address):
            return _FoundGroup(node, parent_id)
        stack.extend((child, node.id) for child in node.children)
    return None


def _used_addresses(project: ProjectService) -> set[int]:
    """Every group address of the project, as numbers."""
    used: set[int] = set()
    stack = list(project.get_group_range_tree())
    while stack:
        node = stack.pop()
        used.update(ga.address for ga in node.group_addresses)
        stack.extend(node.children)
    return used


def _role_type(function_type: str, role: str) -> str | None:
    """The datapoint type of ``role`` in a building function of this type, None without a role
    and for a type without roles of its own (custom), where it is free text. Raises a ToolError
    for one the type does not have."""
    points = dict(FUNCTION_POINTS.get(function_type, ()))
    if not role or not points:
        return None
    if role not in points:
        raise ToolError(
            f"{role!r} is no role of a function of the type {function_type}; its roles are "
            f"{', '.join(points)}"
        )
    return points[role]


def _functions(project: ProjectService) -> dict[int, Any]:
    """Every building function by id."""
    found: dict[int, Any] = {}

    def walk(spaces: list[Any]) -> None:
        for space in spaces:
            for function in space.functions:
                found[function.id] = function
            walk(space.children)

    walk(project.get_space_tree())
    return found


def require_function(project: ProjectService, function_id: int) -> FunctionInfo:
    function = project.find_function(function_id)
    if function is None:
        raise ToolError(
            f"no function with id {function_id}; project_spaces lists the functions"
        )
    return function


def check_new_functions(count: int) -> None:
    """Raise a ToolError for a number of new functions one call does not add."""
    if not 1 <= count <= _MAX_COPIES:
        raise ToolError(f"count must be 1 to {_MAX_COPIES}")


def create_function(
    project: ProjectService, space_id: int, name: str, function_type: str, count: int
) -> dict[str, Any]:
    """project_create_function, also as an operation of project_batch."""
    check_new_functions(count)
    title = name.strip() or default_function_name(function_type)
    require_space(project, space_id)
    label = (
        PROJECT_S.HISTORY_EV_ADDED_FUNCTIONS(count).format(
            count=count,
            target=project.paste_target_name(PasteTarget("space", space_id)),
        )
        if count > 1
        else None
    )
    ids: list[int] = []
    with project.one_undo_step(label, atomic=True):
        for _ in range(count):
            function_id = project.create_function(space_id, function_type, title)
            if function_id is None:
                raise ToolError("the function could not be created")
            ids.append(function_id)
    return {
        "function_id": ids[0],
        "function_ids": ids,
        "space_id": space_id,
        "name": title,
        "function_type": function_type,
    }


def set_function_type(
    project: ProjectService, function_id: int, function_type: str
) -> dict[str, Any]:
    """project_set_function_type, also as an operation of project_batch."""
    if require_function(project, function_id).function_type != function_type:
        project.set_function_type(function_id, function_type)
    return {"function_id": function_id, "function_type": function_type}


def add_function_group_address(
    project: ProjectService,
    function_id: int,
    group_address_id: int | None,
    group_address: str | None,
    role: str,
) -> dict[str, Any]:
    """project_add_function_group_address, also as an operation of project_batch."""
    _role_type(require_function(project, function_id).function_type, role)
    ga_id = require_group_address_id(project, group_address_id, group_address)
    link_id = project.add_function_group_address(function_id, ga_id, role)
    if link_id is None:
        raise ToolError("the group address could not be added")
    return {
        "link_id": link_id,
        "function_id": function_id,
        "group_address_id": ga_id,
        "role": role,
    }


def set_function_group_address_role(
    project: ProjectService, link_id: int, role: str
) -> dict[str, Any]:
    """project_set_function_group_address_role, also as an operation of project_batch."""

    def find() -> tuple[FunctionInfo, FunctionGroupAddressInfo]:
        for function in _functions(project).values():
            for ref in function.group_addresses:
                if ref.id == link_id:
                    return function, ref
        raise ToolError(f"no function group address with id {link_id}")

    function, ref = find()
    if role != ref.role:
        _role_type(function.function_type, role)
        project.set_function_group_address_role(link_id, role)
        function, ref = find()
    return {
        "link_id": link_id,
        "function_id": function.id,
        "group_address_id": ref.group_address_id,
        "role": ref.role,
        "effective_role": ref.effective_role,
    }


def remove_group_range(project: ProjectService, group_range_id: int) -> dict[str, Any]:
    """Remove a group with everything in it, telling what went with it."""
    contents = project.group_range_contents(group_range_id)
    if contents is None:
        raise ToolError(f"no group range with id {group_range_id}")
    lost = lost_with_group_addresses(project, contents.group_address_ids)
    project.remove_group_range(group_range_id)
    return {
        "group_range_id": group_range_id,
        "removed_groups": contents.groups,
        "removed_group_addresses": len(contents.group_address_ids),
        "removed_links": contents.links,
        "used_elsewhere": contents.used,
        **lost,
    }


def _preview_dict(project: ProjectService, found: FunctionPreview) -> dict[str, Any]:
    """A previewed function as project_preview_function returns it."""
    objects = {
        co.db_id: (device, co)
        for device in project.devices
        for co in device.com_objects
        if co.db_id is not None
    }
    # What names each object in the result, by its id.
    refs: dict[int, dict[str, Any]] = {}
    shown: dict[int, dict[str, Any]] = {}
    for planned in found.objects:
        device, co = objects[planned.com_object_id]
        refs[planned.com_object_id] = {
            "node_id": device.node_id,
            "com_object_ref_id": co.id,
        }
        # This reads the device's parameters, which the name may depend on.
        hidden = {"hidden": True} if com_object_hidden(device, co.id) else {}
        shown[planned.com_object_id] = {"name": com_object_display_name(co), **hidden}

    def address_ref(ga_id: int) -> dict[str, Any]:
        ga = project.get_group_address(ga_id)
        return {
            "group_address_id": ga_id,
            "address": ga.address if ga else None,
            "name": ga.name if ga else None,
        }

    def group_ref(range_id: int) -> dict[str, Any]:
        group = _group_range(project, range_id)
        return {
            "group_range_id": range_id,
            "address": group.node.address if group else None,
            "name": group.node.name if group else None,
        }

    by_role = {a.role: a for a in found.addresses}
    groups = dict(found.request.group_range_ids)
    return {
        "function_type": found.request.function_type,
        "name": found.request.name.strip(),
        "space_id": found.request.space_id,
        "space_name": found.space_name,
        "group_range_id": found.request.group_range_id,
        **(
            {"state_group_range_id": groups["InfoOnOff"]}
            if "InfoOnOff" in groups
            else {}
        ),
        "can_apply": found.can_apply,
        "objects": [
            {
                **refs[o.com_object_id],
                **shown[o.com_object_id],
                "role": o.role,
                "reason": o.reason,
            }
            for o in found.objects
        ],
        "group_addresses": [
            {
                "role": a.role,
                "origin": a.origin,
                "group_address_id": a.group_address_id,
                "address": a.text or None,
                "name": a.name,
                "datapoint_type": a.datapoint_type,
                "sets_datapoint_type": a.sets_datapoint_type,
                **(
                    {"group_range_id": groups[a.role]}
                    if a.origin == "new"
                    and a.role in groups
                    and found.request.function_type != "FT-1"
                    else {}
                ),
                **({} if a.in_function else {"in_function": False}),
                **(
                    {"candidates": [address_ref(i) for i in a.candidates]}
                    if a.candidates
                    else {}
                ),
            }
            for a in found.addresses
        ],
        "links": [
            {
                **refs[link.com_object_id],
                "role": link.role,
                "group_address_id": by_role[link.role].group_address_id,
                "group_address": by_role[link.role].text,
                "action": link.action,
                "is_sending": link.is_sending,
                **(
                    {
                        "replaces_sending_group_address_id": link.replaces_sending_group_address_id
                    }
                    if link.replaces_sending_group_address_id is not None
                    else {}
                ),
            }
            for link in found.links
        ],
        "points": [
            {
                "code": p.code,
                "message": p.message,
                "blocking": p.blocking,
                **({"roles": list(p.roles)} if p.roles else {}),
                "objects": [refs[i] for i in p.com_object_ids],
                "group_addresses": [address_ref(i) for i in p.group_address_ids],
                **(
                    {"group_ranges": [group_ref(i) for i in p.group_range_ids]}
                    if p.group_range_ids
                    else {}
                ),
            }
            for p in found.points
        ],
    }


def _lost() -> tuple[list[dict[str, Any]], OnLost]:
    """A list of what copies do not get, and what fills it. ``copies`` counts those concerned when
    there are several."""
    lost: list[dict[str, Any]] = []

    def on_lost(device: str, what: str) -> None:
        for entry in lost:
            if (entry["device"], entry["what"]) == (device, what):
                if told_per_copy(what):
                    entry["copies"] = entry.get("copies", 1) + 1
                return
        lost.append({"device": device, "what": what})

    return lost, on_lost


def new_ip_addresses(project: ProjectService, before: set[int]) -> list[dict[str, Any]]:
    """The fixed IP addresses of the copies made since the devices ``before``."""
    return [
        {"node_id": node_id, "ip_address": address}
        for node_id, address in project.new_ip_addresses(before).items()
    ]


def _parameter_reset(node_id: int, reset: ParameterReset) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "parameters": reset.parameters,
        "texts": reset.texts,
        "removed_links": [asdict(link) for link in reset.links],
    }


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    # --- devices --------------------------------------------------------------

    @tool("destructive", edits_project=True)
    def project_remove_device(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Delete (remove) a device from the project, with its group objects and their links, as
        "Delete" in the device's menu does, also one whose product data is missing. Identify
        it by ``node_id`` OR ``device_address`` (an individual address like "1.0.30"); pass
        exactly one. Undoable with project_undo; the device on the bus is unchanged. Returns
        {status: "removed", node_id, devices_with_loaded_key}. devices_with_loaded_key is
        [{node_id, name, individual_address}] of the device when it was downloaded with KNX
        Secure, else []: its key was deleted with it, and without the key it can only be used
        again after a reset by hand. Tell the user, who can undo this, keep a copy of the project,
        or unload or reset the device first. security_tables_too_small is there only when a group address is secured from now on, because
        its last device in the clear has gone, and a device has no room for that in its KNX Secure
        tables, so that its next download is refused: [{node_id, name, individual_address,
        group_keys_needed, group_key_places, senders_needed, sender_places}] (places null: any
        number). Tell the user."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            nid = require_device(
                project, node_id, device_address, include_unloaded=True
            ).node_id
            with project.noticing_outgrown() as outgrown:
                keys = removed_loaded_keys(project, lambda: project.remove_device(nid))
            return {
                "status": "removed",
                "node_id": nid,
                "devices_with_loaded_key": keys,
                **outgrown_tables(outgrown),
            }

        return ctx.run_locked(_remove)

    @tool("write", edits_project=True)
    def project_copy_device(
        node_id: int | None = None,
        device_address: str | None = None,
        count: int = 1,
        include_parameters: bool = True,
        include_links: bool = False,
        include_object_settings: bool = True,
    ) -> dict[str, Any]:
        """Add ``count`` copies (1-100) of a device, with the same product and application (or
        none, such as a power supply). Refused when its product data is missing.
        A copy of a coupler gets x.y.0 on a line's main segment when that is free.
        Identify the device by ``node_id`` OR ``device_address`` (an individual address like
        "1.0.30"); pass exactly one. ``include_parameters`` carries the parameter values and the
        data of configuration plug-ins (Plugin Config, DALI) over,
        ``include_links`` the group address links, ``include_object_settings`` the flags,
        priorities, datapoint types and texts set on the group objects (the flags and datapoint
        types of a Carel gateway belong to its datapoints and come with
        ``include_parameters``). A copy has the device's
        description, comment, installation hints and completion status, its channel names, the
        names and descriptions of its additional individual addresses (the addresses are the
        copy's own), and its name with " (copy)". It has its IP settings too, without the MAC
        address and an address the network assigned; in place of a fixed IP address it gets the
        next one of the same network that no device of the project has, named in
        ``new_ip_addresses`` ({node_id, ip_address}): check that it is free in the network, which
        the editor does not know. KNX Secure keys and passwords are
        never copied. The copy is in no building part and no trade (project_paste_special copies
        into one). The copies go on the line project_add_device takes without a space or segment
        (the first TP line below a main line), or beside the device when its hardware may not
        go there (e.g. an RF device), with the next free individual addresses. Refused, with
        nothing changed, when a KNX Secure table of a device would outgrow what its application
        allows (the error names the device). Undoable with project_undo (one step). Returns
        {node_ids, new_ip_addresses, not_copied}: node_ids of the copies, not_copied names what they do not have,
        each with the ``device`` copied and ``what``: e.g. the names and group addresses of the
        tunnels of an IP interface, a fixed IP address when its network has no other free one,
        the DALI devices found on the gateway's line, or data its plug-in does not allow to copy.
        A copy without ``include_links`` has no group addresses in its
        plug-in data either."""
        require_project(ctx)
        if not 1 <= count <= _MAX_COPIES:
            raise ToolError(f"count must be 1 to {_MAX_COPIES}")

        def _copy() -> dict[str, Any]:
            nid = require_device(
                project, node_id, device_address, include_unloaded=True
            ).node_id
            lost, on_lost = _lost()
            before = {d.node_id for d in project.devices}
            try:
                new_ids = project.clone_device(
                    nid,
                    count,
                    include_params=include_parameters,
                    include_links=include_links,
                    include_objects=include_object_settings,
                    on_lost=on_lost,
                )
            except MediumError as error:
                raise ToolError(str(error)) from error
            if not new_ids:
                raise ToolError(f"device {nid} cannot be copied")
            return {
                "node_ids": new_ids,
                "new_ip_addresses": new_ip_addresses(project, before),
                "not_copied": lost,
            }

        return ctx.run_locked(_copy)

    @tool("destructive", edits_project=True)
    def project_copy_device_configuration(
        source_node_id: int | None = None,
        source_device_address: str | None = None,
        target_node_ids: list[int] | None = None,
        target_device_addresses: list[str] | None = None,
        include_parameters: bool = True,
        include_links: bool = True,
        include_object_flags: bool = True,
    ) -> dict[str, Any]:
        """Copy a device's configuration onto other devices with the same application: its
        parameter values and the data of configuration plug-ins (``include_parameters``), group
        address links (``include_links``) and the flags of its group objects
        (``include_object_flags``; a flag the source leaves to the application is reset on the
        target unless a plug-in configures the device), like Copy and Paste Configuration in the
        device tree. The names, descriptions, priorities and datapoint types of the target's
        group objects stay as they are, except those a plug-in's data gives them and the datapoint
        types of a Carel gateway, whose datapoints become those of the source. Identify the
        source by ``source_node_id`` OR ``source_device_address`` (an individual address like
        "1.0.30"), the targets by ``target_node_ids`` and/or ``target_device_addresses``. All
        targets are one undo step; when one refuses it (e.g. a device being programmed, or a KNX
        Secure table of a device that would outgrow what its application allows), none is
        changed. Returns {items, count}; each item has {node_id, ok, parameters_changed,
        links_mapped, flags_refused, not_copied, removed_links, missing_links}, ok false for a
        target with another application; flags_refused names the group objects that do not take all their flags (e.g. because a
        plug-in decides on them), which does not keep the rest back; the plug-in data of the
        source replaces that of the target (entries only the target has are removed, unless the
        source has none at all), and not_copied names what the target did not get
        ({device, what}): a DALI gateway that has such data keeps its own, which names the DALI
        devices on its line, and so does an RCP panel without ``include_links``. A Gira / Insta
        DALI gateway keeps its own per DALI line that has lamps or sensors: the project ID, long
        addresses, device types, group assignments, names and the short addresses of all single
        devices. An MDT DALI gateway (and others with the same data) keeps the names, groups and
        types of its lamps per DALI channel that has lamps. removed_links
        names the group address links the target lost ({group_object, group_address}), e.g.
        because the parameters hide the group object; links replaced by those of the source are
        not among them. missing_links names the group addresses that were deleted after the
        configuration was copied and are not linked, per group object ({group_object,
        group_addresses, kept, sends_on}): kept true when none was left and the object keeps its
        links, sends_on the group address it sends on now when the one it was to send on is
        missing (else ""). With unsecured_group_address_ids when links put group addresses in the clear that were
        secured automatically."""
        require_project(ctx)
        if not target_node_ids and not target_device_addresses:
            raise ToolError("pass at least one target node id or device address")

        def _paste() -> dict[str, Any]:
            if (source_node_id is None) == (source_device_address is None):
                raise ToolError(
                    "pass exactly one of source_node_id or source_device_address"
                )
            source = require_device(project, source_node_id, source_device_address)
            clip = project.copy_device_config(source.node_id)
            if clip is None:
                raise ToolError(
                    f"device {source.node_id} has no configuration to copy (no application)"
                )
            targets = [
                *(require_device(project, n).node_id for n in target_node_ids or ()),
                *(
                    require_device(project, device_address=a).node_id
                    for a in target_device_addresses or ()
                ),
            ]
            results: list[dict[str, Any]] = []
            # A target can be given by its id and by its address.
            targets = list(dict.fromkeys(targets))
            with (
                project.noticing_unsecured() as unsecured,
                project.one_undo_step(
                    PROJECT_S.HISTORY_EV_PASTED_CONFIG, atomic=True, structural=False
                ),
            ):
                for target in targets:
                    refused: list[str] = []
                    removed: list[RemovedLink] = []
                    missing: list[MissingLinks] = []
                    lost, on_lost = _lost()
                    ok, params, links = project.paste_device_config(
                        target,
                        clip,
                        include_params=include_parameters,
                        include_links=include_links,
                        include_objects=include_object_flags,
                        refused=refused,
                        on_lost=on_lost,
                        removed=removed,
                        missing=missing,
                    )
                    results.append(
                        {
                            "node_id": target,
                            "ok": ok,
                            "parameters_changed": params,
                            "links_mapped": links,
                            "flags_refused": refused,
                            "not_copied": lost,
                            "removed_links": [asdict(link) for link in removed],
                            "missing_links": [asdict(entry) for entry in missing],
                        }
                    )
            return {
                "items": results,
                "count": len(results),
                **unsecured_ids(unsecured),
            }

        return ctx.run_locked(_paste)

    @tool("read")
    def project_preview_reset_parameters(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """What project_reset_parameters would change on a device, changing nothing: read it
        before, as the reset asks no question. Identify the device by ``node_id`` OR
        ``device_address`` (an individual address like "1.0.30"); pass exactly one.

        Returns {node_id, parameters, texts, removed_links}: ``parameters`` is how many parameters
        get another value, hidden and calculated ones too, and those saved of modules that are
        switched off; ``texts`` how many of these are texts a user can enter; ``removed_links``
        the group address links that go with their group objects ({group_object,
        group_address}). An error with the reason when the device cannot be reset, see
        project_reset_parameters."""
        require_project(ctx)

        def _preview() -> dict[str, Any]:
            nid = require_device(
                project, node_id, device_address, include_unloaded=True
            ).node_id
            reset = project.parameter_reset(nid)
            if reset.refusal is not None:
                raise ToolError(reset.refusal.text)
            return _parameter_reset(nid, reset)

        return ctx.run_locked(_preview)

    @tool("destructive", edits_project=True)
    def project_reset_parameters(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Set all parameters of a device back to their defaults, like Reset All Parameters in
        the device tree: each gets the value it has in a device added new from the same product,
        also hidden and calculated ones and those of modules. The change is made at once, without
        a question: read what it would change with project_preview_reset_parameters before.
        Identify the device by ``node_id`` OR ``device_address`` (an individual address like
        "1.0.30"); pass exactly one.

        Group objects that are still there keep their links, flags, texts and datapoint types;
        the links of those the defaults do not have are removed. Address, name, room, serial
        number, keys and IP settings stay. One undo step (project_undo brings back the links
        too). Program the device afterwards to apply it on the bus.

        Refused with the reason, with nothing changed, when all parameters have their defaults
        already, while the device is being programmed, without its product data, and for a device
        that is set up in pages of its own or with a manufacturer's tool (such as DALI gateways,
        SMARTtouch, MDT symbols) or has saved data of one, which a reset would not change.

        Returns {node_id, parameters, texts, removed_links}, as project_preview_reset_parameters
        does."""
        require_project(ctx)

        def _reset() -> dict[str, Any]:
            nid = require_device(
                project, node_id, device_address, include_unloaded=True
            ).node_id
            reset = project.reset_parameters(nid)
            if reset is None:
                raise ToolError(f"the parameters of device {nid} cannot be reset now")
            return _parameter_reset(nid, reset)

        return ctx.run_locked(_reset)

    @tool("write", edits_project=True)
    def project_paste_special(
        kind: PasteKind,
        target_kind: TargetKind,
        target_id: int | None = None,
        ids: list[int] | None = None,
        device_addresses: list[str] | None = None,
        group_addresses: list[str] | None = None,
        copies: int = 1,
        links: Literal["dont_copy", "keep", "create_new"] = "dont_copy",
        new_group: str = "",
        new_group_range_id: int | None = None,
        allocation: Literal["fill_up", "append", "start_with", "offset"] = "fill_up",
        start_with: int = 1,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Copy elements as dropping them with Ctrl held does in a tree (the Paste Special
        dialog): ``copies`` (1-100) copies of each, one undo step (project_undo).

        What: ``kind`` with ``ids`` (device node ids, building part, trade, building function,
        group address, group range, line or segment ids from project_list_devices,
        project_spaces, project_trades, project_list_group_ranges and project_topology);
        devices also by ``device_addresses`` ("1.0.30"), group addresses by ``group_addresses``
        (printed, e.g. "1/2/3").

        Where (``target_kind`` and ``target_id``): devices into a "segment" (a line's main
        segment for the line itself), a "space" (it has to hold devices) or a "trade"; building
        parts into a "space" (``target_id`` none: the top, for buildings); trades into a
        "trade" (none: the top); functions into a "space"; group addresses into a
        "group_range" that holds them; middle groups into a main "group_range", main groups to
        the top ("group_range", none); lines into an "area"; segments onto a "line". Where no
        top is named, a missing ``target_id`` is refused, with nothing changed.

        A copy keeps its source's name and texts. Device copies keep their device number in
        the target's line when it is free there, else get the lowest free one; the devices of a
        copied building part go to the Current Line of their own room (its own, else that of the
        nearest part above it within the copy, else the target's), numbered from its lowest free
        one; a coupler gets the number 0 on a line's main segment when that is free;
        devices copied where there is no line (a trade, a building part without Current Line)
        get no individual address, nor does one on a line without a free one. A line copy has its source's medium (TP, RF, PL, IP), whatever
        the area's main line has; when the area allows no line of it, the paste is refused with
        nothing changed. A device whose hardware does not suit the medium of its new line is
        copied onto no line. A device whose product data is missing is not copied.
        ``links`` says what copies of devices, building parts,
        trades, functions, lines and segments link: nothing ("dont_copy"), the same group
        addresses ("keep") or new ones ("create_new": one per group address the sources link,
        per copy, in the middle group ``new_group`` like "1/2" (three-level style) or main group
        "1" (two-level), made when it is missing (an undo step of its own); in free style the range
        ``new_group_range_id``). ``allocation`` places new group addresses, and copied group
        addresses and groups, in their group: "fill_up" the lowest free, "append" after the
        highest used, "start_with" the first free from ``start_with`` on, "offset" at the
        source's own place plus ``offset``. A group whose first group address would become 0/0/0
        does not get the number 0; when no other is free, the paste is refused.

        Device copies have the data of configuration plug-ins (Plugin Config, DALI) too, with
        the group addresses the copy links, and the IP settings (with a new address for a fixed
        one), channel names and texts of additional addresses, as project_copy_device does.

        Refused, with nothing changed, when a KNX Secure table of a device would outgrow what its
        application allows (the error names the device).

        Returns {created: ids of the copies, label: the history entry, new_ip_addresses and
        not_copied: the fixed IP addresses of device copies and what they do not have, as project_copy_device tells it}.
        ``not_copied`` also names, with the reason in ``what``, each device that was not copied as
        its product data is missing and each whose copy has no line or no individual address
        (outside of trades, where no copy has one); ``copies`` counts the copies concerned when
        there are several. ``created`` is empty and ``label`` "" when nothing could be copied."""
        require_project(ctx)
        if not 1 <= copies <= _MAX_COPIES:
            raise ToolError(f"copies must be 1 to {_MAX_COPIES}")
        if start_with < 1 or offset < 0:
            raise ToolError("start_with must be at least 1, offset at least 0")
        options = PasteOptions(
            count=copies,
            group_addresses=GroupAddressCopy(links),
            target_range=new_group,
            target_range_id=new_group_range_id,
            allocation=Allocation(allocation),
            start_with=start_with,
            offset=offset,
        )

        def _paste() -> dict[str, Any]:
            sources = [
                *(ids or ()),
                *(
                    require_device(project, device_address=a).node_id
                    for a in device_addresses or ()
                ),
                *(
                    require_group_address_id(project, group_address=a)
                    for a in group_addresses or ()
                ),
            ]
            # An element can be given by its id and by its address.
            sources = list(dict.fromkeys(sources))
            if not sources:
                raise ToolError("pass ids, device_addresses or group_addresses")
            lost, on_lost = _lost()
            before = {d.node_id for d in project.devices}
            try:
                created = project.paste(
                    kind,
                    sources,
                    PasteTarget(target_kind, target_id),
                    options,
                    on_lost=on_lost,
                )
            except PasteError as exc:
                raise ToolError(paste_error_text(exc)) from exc
            except SecurityTablesFull as exc:
                raise ToolError(str(exc)) from exc
            except KeyError as exc:
                raise ToolError(f"no such element: {exc}") from exc
            return {
                "created": created,
                "label": project.history()[0].display_text if created else "",
                "new_ip_addresses": new_ip_addresses(project, before),
                "not_copied": lost,
            }

        return ctx.run_locked(_paste)

    # --- building functions ---------------------------------------------------

    @tool("write", edits_project=True)
    def project_create_function(
        space_id: int,
        name: Name = "",
        function_type: FunctionType = "FT-1",
        count: int = 1,
    ) -> dict[str, Any]:
        """Add a building function to a space (id from project_spaces), or ``count`` of them (1
        to 100, one undo step) as the Add dialog does. function_type: FT-0 custom, FT-1
        switchable light (default), FT-6 dimmable light, FT-7 sun protection, FT-8 heating
        (switching), FT-9 heating (continuous), FT-10 socket. Without a ``name`` a function is
        named after its type ("New function" for a custom one), in the editor's language.
        project_add_function_group_address gives it its group addresses, with the role of each.
        Undoable with project_undo. Returns {function_id, function_ids, space_id, name,
        function_type}: function_id is the first one; the functions show in project_spaces."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: create_function(project, space_id, name, function_type, count)
        )

    @tool("destructive", edits_project=True)
    def project_remove_function(function_id: int) -> dict[str, Any]:
        """Remove a building function (id from project_spaces). Undoable with project_undo.
        Returns {status: "removed", function_id}."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            require_function(project, function_id)
            project.remove_function(function_id)
            return {"status": "removed", "function_id": function_id}

        return ctx.run_locked(_remove)

    @tool("write", edits_project=True)
    def project_move_function(function_id: int, space_id: int) -> dict[str, Any]:
        """Move a building function (id from project_spaces) into another space (a space's
        ``id``), as its "Move to" does; it comes after the space's functions and keeps its group
        addresses. Undoable with project_undo. Returns {function_id, space_id}."""
        require_project(ctx)

        def _move() -> dict[str, Any]:
            require_function(project, function_id)
            if project.find_space(space_id) is None:
                raise ToolError(f"no space with id {space_id}")
            project.move_function(function_id, space_id)
            return {"function_id": function_id, "space_id": space_id}

        return ctx.run_locked(_move)

    @tool("write", edits_project=True)
    def project_set_function_type(
        function_id: int, function_type: FunctionType
    ) -> dict[str, Any]:
        """Change the type of a building function (id from project_spaces); the types as for
        project_create_function. Undoable with project_undo. Returns {function_id,
        function_type}."""
        require_project(ctx)

        return ctx.run_locked(
            lambda: set_function_type(project, function_id, function_type)
        )

    @tool("write", edits_project=True)
    def project_add_function_group_address(
        function_id: int,
        group_address_id: int | None = None,
        group_address: str | None = None,
        role: Name = "",
    ) -> dict[str, Any]:
        """Add a group address to a building function (id from project_spaces), with its
        ``role`` in the function, which tells ETS and Home Assistant what it is for. FT-1 and
        FT-10: SwitchOnOff, InfoOnOff (the status). FT-6: also DimmingControl, DimmingValue,
        InfoDimmingValue. FT-7: MoveUpDown, StopStepUpDown, WindAlarm, RainAlarm,
        CurrentAbsolutePositionBlindsPercentage, CurrentAbsolutePositionSlatPercentage. FT-8 and
        FT-9: TempRoom, TempRoomSetpoint, HVACMode, WindowStatus and ValveSwitch (FT-8) or
        ValvePosition (FT-9). Another role is refused; FT-0 (custom) takes any text. Without a
        role none is stored: an export and Home Assistant then go by the datapoint type of the
        group address and the order they were added in. Identify the group address by ``group_address_id`` (id from
        project_list_group_addresses) OR ``group_address`` (a printed address like "10/1/2" in the
        project's style); pass exactly one. Undoable with project_undo. Returns {link_id,
        function_id, group_address_id, role}; pass link_id to
        project_set_function_group_address_role or project_remove_function_group_address."""
        require_project(ctx)

        return ctx.run_locked(
            lambda: add_function_group_address(
                project, function_id, group_address_id, group_address, role
            )
        )

    @tool("write", edits_project=True)
    def project_set_function_group_address_role(
        link_id: int, role: Name = ""
    ) -> dict[str, Any]:
        """Set what a group address is for in its building function, as "Used For" in its menu in
        the Buildings view does; it keeps its place in the function. link_id is the ``id`` of the
        entry in the function's group_addresses (project_spaces) or a returned link_id. ``role``
        as for project_add_function_group_address; several group addresses can have the same one.
        Without a role a chosen one is taken away, and it is derived again. Undoable with
        project_undo. Returns {link_id, function_id, group_address_id, role, effective_role}:
        role is the chosen one ("" for none), effective_role the one an export writes, chosen or
        derived ("" when none is left)."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: set_function_group_address_role(project, link_id, role)
        )

    @tool("destructive", edits_project=True)
    def project_remove_function_group_address(link_id: int) -> dict[str, Any]:
        """Remove a group address from a building function: link_id is the ``id`` of the entry
        in the function's group_addresses (project_spaces) or a returned link_id. Undoable with
        project_undo. Returns {status: "removed", link_id}."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            known = {
                ref.id
                for function in _functions(project).values()
                for ref in function.group_addresses
            }
            if link_id not in known:
                raise ToolError(f"no function group address with id {link_id}")
            project.remove_function_group_address(link_id)
            return {"status": "removed", "link_id": link_id}

        return ctx.run_locked(_remove)

    def _with_suggestions[T](use: Callable[[list[FunctionCandidate]], T]) -> T:
        """What ``use`` gives, on the UI thread, for the functions to suggest. They are searched
        in a copy of the project on this thread, so that the window goes on meanwhile."""

        def capture() -> FunctionSearch:
            search = project.capture_function_search()
            if search is None:
                raise ToolError("the project is still loading or has closed")
            return search

        # An edit during the search makes its result stale: it searches again then.
        for _attempt in range(_SEARCHES):
            search = ctx.run_locked(capture)
            try:
                found = search.find(threading.Event())
            except BackupError as exc:
                raise ToolError(f"the project could not be copied: {exc}") from exc

            def take(
                search: FunctionSearch = search,
                found: list[FunctionCandidate] = found,
            ) -> tuple[T] | None:
                if not project.take_function_candidates(search, found):
                    return None
                return (use(found),)

            if (answer := ctx.run_locked(take)) is not None:
                return answer[0]
        raise ToolError("the project changed while it was searched; retry shortly")

    @tool("read")
    def project_suggest_functions() -> dict[str, Any]:
        """Suggest building functions for the lights and blinds of the project that are in none
        yet, from the group addresses linked to the channels of its actuators. Changes nothing;
        project_accept_suggested_functions creates those wanted. Only what is clear from the
        flags and datapoint types is suggested: push buttons, window contacts, heating and
        devices without channels are not, nor is a light that has only a central address.

        The room is that of the device sending the commands, a push button mostly, not that of an
        actuator in a cabinet. ``space_id`` is null when that is not clear: ``possible_spaces``
        then lists the rooms it could be in (none when nothing tells), and the user has to choose
        one. A socket switched by an actuator looks like a light: check the names, and change
        ``function_type`` when accepting it.

        Returns {items, count, without_space (how many have no clear room)}; each item has
        {suggestion_id, name, function_type (FT-1 switchable light, FT-6 dimmable light, FT-7 sun
        protection), space_id, space_name, possible_spaces [{id, name}], node_id, device_address,
        device_name (the actuator), channel_id, group_addresses [{group_address_id, text,
        role}]}."""
        require_project(ctx)

        def _suggest(candidates: list[FunctionCandidate]) -> dict[str, Any]:
            devices = {
                d.node_id: d for d in (*project.devices, *project.unloaded_devices)
            }
            items: list[dict[str, Any]] = []
            for found in candidates:
                device = devices.get(found.device_id)
                items.append(
                    {
                        "suggestion_id": _suggestion_id(found),
                        "name": found.name
                        or default_function_name(found.function_type),
                        "function_type": found.function_type,
                        "space_id": found.space_id,
                        "space_name": found.space_name,
                        "possible_spaces": [
                            {"id": room.id, "name": room.name} for room in found.rooms
                        ],
                        "node_id": found.device_id,
                        "device_address": device.individual_address if device else "",
                        "device_name": device.display_name
                        if device
                        else found.device_name,
                        "channel_id": found.channel_id,
                        "group_addresses": [
                            {"group_address_id": ga_id, "text": text, "role": role}
                            for ga_id, text, role in zip(
                                found.group_address_ids,
                                found.group_address_texts,
                                found.roles,
                                strict=True,
                            )
                        ],
                    }
                )
            return {
                "items": items,
                "count": len(items),
                "without_space": sum(item["space_id"] is None for item in items),
            }

        return _with_suggestions(_suggest)

    @tool("write", edits_project=True)
    def project_accept_suggested_functions(
        suggestions: list[AcceptedSuggestion],
    ) -> dict[str, Any]:
        """Create building functions suggested by project_suggest_functions, with their group
        addresses and roles, all in one undo step (project_undo). Each entry of ``suggestions``
        has the ``suggestion_id`` and, to change what is suggested, ``name``, ``function_type``
        (as for project_create_function) and ``space_id`` (id from project_spaces); a suggestion
        whose space_id is null needs one. When one entry cannot be created (no longer suggested,
        no room, unknown space), none is. Returns {items, count}; each item has {function_id,
        suggestion_id, name, function_type, space_id}."""
        require_project(ctx)
        if not suggestions:
            raise ToolError("pass at least one suggestion")
        twice = [
            key
            for key, count in Counter(s.suggestion_id for s in suggestions).items()
            if count > 1
        ]
        if twice:
            raise ToolError(f"suggestion passed more than once: {', '.join(twice)}")

        def _accept(candidates: list[FunctionCandidate]) -> dict[str, Any]:
            found = {_suggestion_id(c): c for c in candidates}
            accepted: list[FunctionCandidate] = []
            for wanted in suggestions:
                candidate = found.get(wanted.suggestion_id)
                if candidate is None:
                    raise ToolError(
                        f"no suggestion {wanted.suggestion_id}; "
                        "project_suggest_functions lists them"
                    )
                space_id = (
                    candidate.space_id if wanted.space_id is None else wanted.space_id
                )
                if space_id is None:
                    raise ToolError(
                        f"the room of {wanted.suggestion_id} is not clear; pass a space_id"
                    )
                if project.find_space(space_id) is None:
                    raise ToolError(f"no space with id {space_id}")
                function_type = wanted.function_type or candidate.function_type
                accepted.append(
                    replace(
                        candidate,
                        name=(wanted.name or "").strip()
                        or candidate.name
                        or default_function_name(function_type),
                        function_type=function_type,
                        space_id=space_id,
                    )
                )
            ids = project.accept_function_candidates(accepted)
            return {
                "items": [
                    {
                        "function_id": function_id,
                        "suggestion_id": _suggestion_id(candidate),
                        "name": candidate.name,
                        "function_type": candidate.function_type,
                        "space_id": candidate.space_id,
                    }
                    for function_id, candidate in zip(ids, accepted, strict=True)
                ],
                "count": len(ids),
            }

        return _with_suggestions(_accept)

    # The previews that can be applied, by the id given to the client, with the project they are
    # of. Only the last ones: a client applies what it has just shown.
    previews: dict[str, tuple[int, FunctionPreview]] = {}

    def _group_address_choice(found: FunctionPreview, chosen: dict[str, int]) -> None:
        """Refuse a group address chosen for a role it does not fit."""
        used = {a.role: a.group_address_id for a in found.addresses}
        for role, ga_id in chosen.items():
            if used.get(role) != ga_id:
                raise ToolError(
                    f"the group address {ga_id} does not fit {role}; candidates lists those "
                    "that do when there are several"
                )

    @tool("read")
    def project_preview_function(
        name: Name,
        space_id: int,
        objects: list[FunctionObject],
        group_range_id: int | None = None,
        group_range: str | None = None,
        state_group_range_id: int | None = None,
        state_group_range: str | None = None,
        state_name: Name = "",
        switching_group_address_id: int | None = None,
        switching_group_address: str | None = None,
        state_group_address_id: int | None = None,
        state_group_address: str | None = None,
        function_type: Literal["FT-1", "FT-6", "FT-7", "FT-10"] = "FT-1",
        addresses: list[FunctionAddress] | None = None,
    ) -> dict[str, Any]:
        """Show what a function made from chosen group objects would be, a switchable light (FT-1),
        a dimmable one (FT-6), a socket (FT-10) or a blind (FT-7): its group addresses, new or
        reused, the links and what stands in the way. Changes nothing and reserves no address. Show
        it to the user, then project_apply_function_preview makes it.

        ``space_id`` is the room (id from project_spaces), ``name`` that of the function and of its
        new switching (blind: up/down) address, ``state_name`` that of a new state address (without it "<name>
        Status"). New addresses get the first free numbers of the middle group ``group_range_id``
        (from project_list_group_ranges) OR ``group_range`` (printed, like "1/2"; the main group in
        a two-level project). A new state address can go into a group of its own,
        ``state_group_range_id`` OR ``state_group_range`` (printed). Only when that is another group
        and both addresses are new, both get the same number where one is free in both groups, like
        1/1/3 and 1/2/3 (in the Free style counted from the start of the group range); otherwise
        each gets the first free one of its group. ``objects`` are those of the actuator and the
        push buttons, each with ``com_object_ref_id`` (from project_list_com_objects) and
        ``node_id`` OR ``device_address``.
        Flags, datapoint type and channel tell whether an object is for the command (SwitchOnOff)
        or the state (InfoOnOff). Where they fit both (push buttons that can be read or also
        listen, objects without a datapoint type), its role is null: ask the user and pass ``role``
        with it. The state is optional. A role reuses the group address its objects are linked
        with. Where several fit, let the user choose one of ``candidates`` and pass it as
        ``switching_group_address_id`` OR ``switching_group_address`` (printed), for the state as
        ``state_group_address_id`` OR ``state_group_address``.

        A dimmable light also has the roles DimmingControl (dimming step by step, 3.007),
        DimmingValue (setting the brightness, 5.001) and InfoDimmingValue (telling the brightness,
        5.001), each optional, but one of the first two has to be there. A brightness fits a
        command and a state, so its role is more often null. ``addresses`` says for any role what
        the parameters above say for switching and the state: {role, group_address_id OR
        group_address (one of its candidates), group_range_id OR group_range (the group for a new
        address), name (of a new address; not for the first role, whose new address has the ``name``
        of the function)}. New addresses without a name are called "<name>
        Dimming", "<name> Brightness" and "<name> Brightness Status". They get the same number
        only when each new address has a group of its own. What is said for a role that no object
        has is not used.

        A blind has the roles MoveUpDown (up/down, 1.008), StopStepUpDown (stop or one step,
        1.007), CurrentAbsolutePositionBlindsPercentage and CurrentAbsolutePositionSlatPercentage
        (telling the height and the slats, 5.001); only the first one has to be there. The function
        type has no role for the position to move to: pass TargetPositionBlindsPercentage or
        TargetPositionSlatPercentage for it. Its group address and links are made too, but it is not
        in the function (``in_function: false``, point not_in_function). Nothing tells height from
        slats, so the role of a position is always null: ask the user. ``addresses`` is used as
        above, also for up/down; the parameters ``switching_*`` and ``state_*`` are not for a
        blind. New ones are called "<name> Stop", "<name> Target Position",
        "<name> Target Slat Position", "<name> Position Status" and "<name> Slat Position Status".
        Wind and rain alarms are not part of it.

        Returns {function_type, name, space_id, space_name, group_range_id, can_apply, objects,
        group_addresses, links, points}, plus ``state_group_range_id`` when you passed a group for
        the state, and ``preview_id`` when it can be applied:
        objects: {node_id, com_object_ref_id, name, role, reason (why it has the role or none)},
        plus ``hidden: true`` when the parameters of the device hide it now.
        group_addresses: {role, origin, group_address_id (null for a new one), address, name,
        datapoint_type, sets_datapoint_type (a reused one has none yet)}, plus ``candidates`` when
        several fit; origin is new, reused or open (several fit and none is chosen: there are no
        links for it). Not for FT-1: a new one has the ``group_range_id`` passed for it, and one
        that is not in the function ``in_function: false``.
        links: {node_id, com_object_ref_id, role, group_address_id, group_address, action,
        is_sending}; action is keep (there already), add or make_sending (there, but not the one
        the object sends on), plus ``replaces_sending_group_address_id``, the group address the
        object would no longer send on.
        points: {code, message, blocking, objects, group_addresses}, plus ``roles`` it is about
        (dimmable light, blind) and ``group_ranges`` for no_free_address: the full group as
        {group_range_id, address, name}. can_apply is false when one is blocking: unclear_role,
        wrong_type (not one bit, or not what the role carries), no_direction, no_switching (only to
        know for a dimmable light), no_dimming (nothing dims it: it is a switchable light),
        no_moving (blind without up/down),
        several_addresses, several_states, same_address, sends_elsewhere (only to know when you
        chose the address), in_function, no_free_address, state_not_sent (for a new address). To
        know only: central_address, other_type, linked_elsewhere, shared_state (check that the
        reused address is one for a state), different_types, name_in_use, nothing_switched (for a
        dimmable light and a blind not_received), no_command_sent, no_state, no_stop,
        not_in_function. KNX Secure is not checked."""
        require_project(ctx)

        def _preview() -> dict[str, Any]:
            if (group_range_id is None) == (group_range is None):
                raise ToolError(
                    "pass exactly one of group_range_id or group_range (e.g. '1/2')"
                )
            if state_group_range_id is not None and state_group_range is not None:
                raise ToolError(
                    "pass only one of state_group_range_id or state_group_range"
                )
            if project.find_space(space_id) is None:
                raise ToolError(f"no space with id {space_id}")

            def group_id(range_id: int | None, printed: str | None) -> int:
                wanted = (
                    range_id if printed is None else printed.strip().removesuffix("/*")
                )
                group = _group_range(project, wanted) if wanted else None
                if group is None:
                    raise ToolError(
                        f"no group range {wanted!r}; call project_list_group_ranges for the "
                        "project's groups"
                    )
                return group.node.id

            new_in = group_id(group_range_id, group_range)
            use = {
                role: require_group_address_id(project, ga_id, address)
                for role, ga_id, address in (
                    (
                        "SwitchOnOff",
                        switching_group_address_id,
                        switching_group_address,
                    ),
                    ("InfoOnOff", state_group_address_id, state_group_address),
                )
                if ga_id is not None or address is not None
            }
            ranges: dict[str, int] = {}
            if state_group_range_id is not None or state_group_range is not None:
                ranges["InfoOnOff"] = group_id(state_group_range_id, state_group_range)
            names = {"InfoOnOff": state_name} if state_name.strip() else {}
            roles = [role for role, _dpt in preview_points(function_type)]
            for role in (*use, *ranges, *names, *(a.role for a in addresses or ())):
                if role not in roles:
                    raise ToolError(
                        f"{role!r} is no role of a function of the type {function_type}; its "
                        f"roles are {', '.join(roles)}"
                    )
            for wanted in addresses or ():
                role = wanted.role
                if role in {*use, *ranges, *names}:
                    raise ToolError(
                        f"what the address of {role} is to be is said more than once"
                    )
                ga_id, address = wanted.group_address_id, wanted.group_address
                if ga_id is not None or address is not None:
                    use[role] = require_group_address_id(project, ga_id, address)
                range_id, printed = wanted.group_range_id, wanted.group_range
                if range_id is not None and printed is not None:
                    raise ToolError(
                        f"pass only one of group_range_id or group_range for {role}"
                    )
                if range_id is not None or printed is not None:
                    ranges[role] = group_id(range_id, printed)
                if wanted.name.strip():
                    if role == roles[0]:
                        raise ToolError(
                            f"the address of {role} has the name of the function: pass name"
                        )
                    names[role] = wanted.name
            chosen: list[ChosenObject] = []
            for item in objects:
                device = require_device(project, item.node_id, item.device_address)
                co = device.find_com_object(item.com_object_ref_id)
                if co is None or co.db_id is None:
                    raise ToolError(
                        f"no com-object {item.com_object_ref_id!r} that can be linked on device "
                        f"{device.node_id}; call project_list_com_objects for valid ref_ids"
                    )
                chosen.append(ChosenObject(co.db_id, item.role))
            found = project.preview_function(
                FunctionRequest(
                    function_type,
                    name,
                    tuple(chosen),
                    space_id,
                    new_in,
                    names.pop("InfoOnOff", ""),
                    tuple(use.items()),
                    tuple(ranges.items()),
                    tuple(names.items()),
                )
            )
            if found is None:
                raise ToolError("the project is still loading or has closed")
            _group_address_choice(found, use)
            result = _preview_dict(project, found)
            if found.can_apply:
                preview_id = uuid4().hex[:12]
                previews[preview_id] = (project.download_generation, found)
                while len(previews) > _KEPT_PREVIEWS:
                    del previews[next(iter(previews))]
                result["preview_id"] = preview_id
            return result

        return ctx.run_locked(_preview)

    @tool("write", edits_project=True)
    def project_apply_function_preview(preview_id: str) -> dict[str, Any]:
        """Make the building function exactly as project_preview_function showed it: its new group
        addresses, the links and the function, all in one undo step (project_undo) or nothing.
        ``preview_id`` is the one that preview returned. When the project has changed since so
        that the preview would show something else, nothing is made: preview it again and show the
        user the new one. Refused as well when KNX Secure does not allow a link or a device on it
        is being programmed. Returns {function_id, name, space_id, group_addresses [{role,
        group_address_id, address, name}], links_added}, plus ``not_in_function`` (as
        group_addresses) for those of a blind's target positions, unsecured_group_address_ids as for
        project_link_com_object and security_tables_too_small as for project_remove_device. Program
        the devices to apply the links on the bus."""
        require_project(ctx)

        def _apply() -> dict[str, Any]:
            generation, preview = previews.get(preview_id, (None, None))
            if preview is None or generation != project.download_generation:
                raise ToolError(
                    f"no preview {preview_id!r} of this project; call project_preview_function"
                )
            with (
                project.noticing_unsecured() as unsecured,
                project.noticing_outgrown() as outgrown,
            ):
                try:
                    function_id = project.apply_function_preview(preview)
                except FunctionPreviewOutdated as exc:
                    raise ToolError(
                        "the project has changed since the preview was made; call "
                        "project_preview_function again and show the user the new preview"
                    ) from exc
            del previews[preview_id]
            function = project.find_function(function_id)
            assert function is not None
            # Those that are not in the function, by the address shown for them.
            outside = {a.text: a.role for a in preview.addresses if not a.in_function}
            return {
                "function_id": function_id,
                "name": function.name,
                "space_id": preview.request.space_id,
                "group_addresses": [
                    {
                        "role": ref.role,
                        "group_address_id": ref.group_address_id,
                        "address": ref.text,
                        "name": ref.name,
                    }
                    for ref in function.group_addresses
                ],
                **(
                    {
                        "not_in_function": [
                            {
                                "role": outside[ga.address],
                                "group_address_id": ga.id,
                                "address": ga.address,
                                "name": ga.name,
                            }
                            for ga in project.group_addresses
                            if ga.address in outside
                        ]
                    }
                    if outside
                    else {}
                ),
                "links_added": sum(link.action == "add" for link in preview.links),
                **unsecured_ids(unsecured),
                **outgrown_tables(outgrown),
            }

        return ctx.run_locked(_apply)

    # --- group ranges ---------------------------------------------------------

    @tool("write", edits_project=True)
    def project_create_group_range(
        name: Name = "",
        parent_id: int | None = None,
        number: int | None = None,
        count: int = 1,
        allocation: NumberAllocation = "fill_up",
        start_with: int = 0,
        capacity: int | None = None,
    ) -> dict[str, Any]:
        """Add a group address folder: a main group (0-31, at most 32), or a middle group (0-7,
        at most 8) in the main group ``parent_id`` (a group range id, see project_get_element),
        or ``count`` of them (1 to 100, one undo step) as the Add dialog does. Without a
        ``name`` it is called "New main group" / "New middle group" (in the editor's language).
        ``number`` asks for that number (count 1 only); without it the numbers are given as
        "Generate Addresses" does: ``allocation`` "fill_up" takes the lowest free one, "append"
        the one after the highest (then the lowest free), "start_with" the first free from
        ``start_with`` on (then the lowest free). In the Free style a group range spans ``capacity`` addresses (1 to
        65535; 1024 at the top, a quarter of ``parent_id`` in one), is called "New group range"
        without a name, and is placed where it fits beside the others: the lowest place, right
        after the highest one, or the first place from the address ``start_with`` on. Undoable
        with project_undo. Returns {group_range_id, group_range_ids, type, address, name} of the
        first one; in the Free style ``address`` is its span ("5000-5099") and ``spans`` lists
        all."""
        require_project(ctx)
        if not 1 <= count <= _MAX_COPIES:
            raise ToolError(f"count must be 1 to {_MAX_COPIES}")
        if number is not None and count != 1:
            raise ToolError("pass a number only with count 1")

        def _create() -> dict[str, Any]:
            from xknxeditor.proj.core.addressing import GroupAddressStyle

            if project.group_address_style is GroupAddressStyle.FREE:
                return _create_free()
            if capacity is not None:
                raise ToolError("capacity is for group ranges of the Free style only")
            if parent_id is None:
                used = {
                    node.range_start >> 11 for node in project.get_group_range_tree()
                }
                highest, default = 31, PROJECT_S.GA_DEFAULT_MAIN_GROUP
                several = PROJECT_S.HISTORY_EV_ADDED_MAIN_GROUPS
                target = PROJECT_S.PANEL_GROUP_ADDRESSES
            else:
                parent = next(
                    (n for n in project.get_group_range_tree() if n.id == parent_id),
                    None,
                )
                if parent is None:
                    raise ToolError(
                        f"no group range with id {parent_id} (a main group)"
                    )
                used = {(child.range_start >> 8) & 7 for child in parent.children}
                highest, default = 7, PROJECT_S.GA_DEFAULT_MIDDLE_GROUP
                several = PROJECT_S.HISTORY_EV_ADDED_MIDDLE_GROUPS
                target = f"{parent.address} {parent.name}".strip()
            pool = AddressPool(
                0,
                highest,
                used,
                Allocation(allocation),
                start_with=start_with,
                skip_zero=False,
            )
            title = name.strip() or default
            ids: list[int] = []
            label = (
                several(count).format(count=count, target=target) if count > 1 else None
            )
            with project.one_undo_step(label, atomic=True):
                for _ in range(count):
                    wanted = number if number is not None else pool.take()
                    range_id = (
                        project.create_group_range(parent_id, title, wanted)
                        if wanted is not None
                        else None
                    )
                    if range_id is None:
                        raise ToolError(
                            "no folder can be added there (the group address style has "
                            "none, or the number is used or all numbers are)"
                        )
                    ids.append(range_id)
            details = project.element_details("group_range", ids[0])
            return {
                "group_range_id": ids[0],
                "group_range_ids": ids,
                "type": details.title_kind if details is not None else "",
                "address": (
                    f"{details.prefix}{details.address}" if details is not None else ""
                ),
                "name": title,
            }

        def _create_free() -> dict[str, Any]:
            """Free style: ranges of ``capacity`` addresses, placed where they fit."""
            parent = None
            low, high = 1, 0xFFFF
            siblings = project.get_group_range_tree()
            if parent_id is not None:
                found = _group_range(project, parent_id)
                if found is None:
                    raise ToolError(f"no group range with id {parent_id}")
                parent = found.node
                low, high = parent.range_start, parent.range_end
                siblings = parent.children
            if number is not None:
                raise ToolError("Free style ranges have no number; pass start_with")
            size = capacity
            if size is None:
                size = (
                    1024
                    if parent is None
                    else max(1, (parent.range_end - parent.range_start) // 4)
                )
            if not 1 <= size <= 0xFFFF:
                raise ToolError("capacity must be 1 to 65535")
            taken = [(n.range_start, n.range_end) for n in siblings]
            title = name.strip() or PROJECT_S.GA_DEFAULT_GROUP_RANGE
            target = PROJECT_S.PANEL_GROUP_ADDRESSES if parent is None else parent.name
            label = (
                PROJECT_S.HISTORY_EV_ADDED_GROUP_RANGES(count).format(
                    count=count, target=target
                )
                if count > 1
                else None
            )
            ids: list[int] = []
            spans: list[str] = []
            with project.one_undo_step(label, atomic=True):
                for _ in range(count):
                    start = place_range(
                        low, high, taken, size, Allocation(allocation), start_with
                    )
                    if start is None:
                        raise ToolError(PROJECT_S.ADD_LIMIT_REACHED)
                    end = start + size - 1
                    try:
                        range_id = project.create_free_group_range(
                            parent_id, title, start, end
                        )
                    except ValueError as error:
                        raise ToolError(str(error)) from error
                    assert range_id is not None
                    taken.append((start, end))
                    ids.append(range_id)
                    spans.append(f"{start}-{end}")
            return {
                "group_range_id": ids[0],
                "group_range_ids": ids,
                "type": "group_range",
                "address": spans[0],
                "spans": spans,
                "name": title,
            }

        return ctx.run_locked(_create)

    @tool("write", edits_project=True)
    def project_add_group_addresses(
        group_range_id: int,
        count: int = 1,
        name: Name = "",
        allocation: NumberAllocation = "fill_up",
        start_with: int = 0,
        function_id: int | None = None,
        role: Name = "",
        dpt: str | None = None,
    ) -> dict[str, Any]:
        """Add ``count`` group addresses (1 to 100, one undo step) to a middle group (a main
        group in two-level style, any group range in the Free style; ``group_range_id`` from
        project_get_element or the group tree), as its "Add Group Addresses" dialog does.
        Without a ``name`` they are called "New group address" (in the editor's language).
        ``allocation`` "fill_up" takes the lowest free address of the group, "append" the one
        after the highest, "start_with" the first free from ``start_with`` on (both then the
        lowest free), counted within the group (10 in 1/2 is 1/2/10; in the Free style the address itself); the address
        0/0/0 is never given. With ``function_id`` (a building function, from project_spaces)
        each new group address is linked with that function, with ``role`` (as for
        project_add_function_group_address), in the same undo step, as the function's "Add Group
        Addresses…" does. ``dpt`` sets their datapoint type, as in project_create_group_address;
        without it they get that of the ``role``, or none. Undoable with project_undo.
        Returns {group_address_ids, addresses}: the printed addresses."""
        require_project(ctx)
        if not 1 <= count <= _MAX_COPIES:
            raise ToolError(f"count must be 1 to {_MAX_COPIES}")

        def _add() -> dict[str, Any]:
            from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga

            style = project.group_address_style
            free = style is GroupAddressStyle.FREE
            group = _group_range(project, group_range_id)
            if group is None or (
                style is GroupAddressStyle.THREE_LEVEL and group.parent_id is None
            ):
                raise ToolError(
                    f"no group with id {group_range_id} that holds group addresses"
                )
            node = group.node
            role_type = None
            if function_id is not None:
                function = _functions(project).get(function_id)
                if function is None:
                    raise ToolError(f"no function with id {function_id}")
                role_type = _role_type(function.function_type, role)
            datapoint_type = dpt or role_type
            try:
                check_datapoint_type(ctx, datapoint_type)
            except ValueError as error:
                raise ToolError(str(error)) from error
            pool = AddressPool(
                node.range_start,
                node.range_end,
                _used_addresses(project),
                Allocation(allocation),
                start_with=start_with,
                base=0 if free else group_base(node.range_start, style),
            )
            title = name.strip() or PROJECT_S.GA_DEFAULT_GROUP_ADDRESS
            target = f"{node.address} {node.name}".strip()
            label = (
                PROJECT_S.HISTORY_EV_ADDED_GROUP_ADDRESSES(count).format(
                    count=count, target=target
                )
                if count > 1
                else None
            )
            ids: list[int] = []
            addresses: list[str] = []
            with project.one_undo_step(label, atomic=True):
                for _ in range(count):
                    address = pool.take()
                    if address is None:
                        raise ToolError(PROJECT_S.ADD_LIMIT_REACHED)
                    text = format_ga(address, style)
                    try:
                        ga_id = project.create_group_address_in(node.id, address, title)
                    except ValueError as error:
                        raise ToolError(str(error)) from error
                    if ga_id is None:
                        raise ToolError(f"could not create group address {text}")
                    if datapoint_type:
                        project.set_group_address_dpt(ga_id, datapoint_type)
                    if function_id is not None:
                        project.add_function_group_address(function_id, ga_id, role)
                    ids.append(ga_id)
                    addresses.append(text)
            return {"group_address_ids": ids, "addresses": addresses}

        return ctx.run_locked(_add)

    @tool("destructive", edits_project=True)
    def project_remove_group_range(group_range_id: int) -> dict[str, Any]:
        """Remove a group address folder (main or middle group) with everything in it: its middle
        groups, their group addresses and the links of those. Undoable with project_undo.
        Returns {status: "removed", group_range_id, removed_groups, removed_group_addresses,
        removed_links, used_elsewhere, lost_links?}: how many groups below it, group addresses and
        links with group objects went with it, and how many of these group addresses something
        else used (Home Assistant, a tunnel, a building function; project_list_group_addresses
        with without_link tells what uses an address). lost_links names the links as
        project_remove_group_address does. security_tables_too_small as for project_remove_device."""
        require_project(ctx)

        def _remove() -> dict[str, Any]:
            with project.noticing_outgrown() as outgrown:
                removed = remove_group_range(project, group_range_id)
            return {"status": "removed", **removed, **outgrown_tables(outgrown)}

        return ctx.run_locked(_remove)
