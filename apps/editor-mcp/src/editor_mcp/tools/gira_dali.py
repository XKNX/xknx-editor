# pyright: reportUnusedFunction=false
"""Gira / Insta DALI project editing, live bus scan, test/identify, and commissioning tools."""

from __future__ import annotations

import functools
from collections.abc import Callable, Coroutine, Mapping
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any, Literal, cast

from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext, make_tool, no_connection
from editor_mcp.tools.connection import (
    GIRA_UNWIND_TIMEOUT,
    await_operation,
    not_started,
    run_queued_action,
)
from editor_mcp.tools.project import require_device
from xknxeditor.app.canceled_operation import gira_lock_hint
from xknxeditor.app.gira_dali import (
    MAX_ECGS_HIGH_GROUP,
    GiraConfiguredSingleDevice,
    GiraIdentification,
    GiraIdentified,
    GiraLineConfig,
    GiraProgrammed,
    assign_single_device_sa,
    device_type_label,
    edit_ecg_groups,
    edit_group_members,
    gira_identifies,
    group_scope_label,
    instance_type_label,
    move_or_swap_project_ecg,
    program_groups,
    read_ecg_names,
    read_group_names,
    read_line_config,
    read_project_line,
    read_sensor_names,
    remove_project_ecg,
    save_ecg_name,
    save_sensor_name,
    scan_for_project,
    single_device_type_label,
    sync_bus_to_project,
)
from xknxeditor.app.identifying import Identifies, IdentifyingOperation
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.dali.gira import (
    MAX_ECG_PER_LINE,
    MAX_GROUPS_PER_LINE,
    GiraBlinkState,
    GiraChannelState,
    GiraChannelType,
    GiraColourType,
    GiraDaliBusLine,
    GiraDaliLineData,
    GiraDaliLineDiff,
    GiraDaliProjectLine,
    GiraDimmDirection,
    GiraEvgColour,
    GiraEvgColourTemp,
    GiraEvgLiveState,
    GiraSearchResult,
    activate_scene,
    blink_selected_evgs,
    compare_bus_with_project,
    delete_group_assignments,
    dimm_channel,
    emergency_ident_selected_evgs,
    generate_project_id,
    identify_control_devices,
    learn_scene,
    line_count,
    object_index_for_line,
    program_short_addresses,
    read_channel_brightness,
    read_channel_colour,
    read_channel_colour_temp,
    read_evg_colour,
    read_evg_colour_temp,
    read_evg_live_state,
    read_line_evg_live_states,
    reset_control_devices,
    reset_evgs,
    scan_gira_dali,
    search_control_devices,
    search_evgs,
    set_channel_brightness,
    set_channel_colour,
    set_channel_colour_temp,
    set_evg_brightness,
    set_evg_colour,
    set_evg_colour_temp,
    supports_dali2_sensors,
    switch_channel,
    switch_evg,
    switch_selected_evgs,
)

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.program_queue import QueueItem
    from xknxeditor.app.plugins.project.service import ProjectService


def _read_line_names(
    device: Device, line: int
) -> tuple[dict[int, str], dict[int, str], dict[int, str]]:
    return (
        read_ecg_names(device, line),
        read_group_names(device, line),
        read_sensor_names(device, line),
    )


def _single_devices_list(
    single_devices: tuple[GiraConfiguredSingleDevice, ...],
) -> list[dict[str, Any]]:
    return [
        {
            "device_no": sd.device_no,
            "name": sd.name,
            "device_type": sd.device_type,
            "device_type_label": single_device_type_label(sd.device_type),
            "short_address": sd.short_address,
            "assigned": sd.assigned,
        }
        for sd in single_devices
    ]


def _line_config_dict(
    node_id: int,
    address: str,
    cfg: GiraLineConfig,
) -> dict[str, Any]:
    mode = cfg.addressing_mode
    return {
        "node_id": node_id,
        "individual_address": address,
        "line": cfg.line,
        "addressing_mode": mode.name.lower() if mode is not None else None,
        "addressing_mode_code": int(mode) if mode is not None else None,
        "central_mode": mode.is_central if mode is not None else False,
        "allows_groups": mode.allows_groups if mode is not None else True,
        "allows_single_devices": (
            mode.allows_single_devices if mode is not None else bool(cfg.single_devices)
        ),
        "compatibility_mode": cfg.compatibility_mode,
        "adapt_brightness": cfg.adapt_brightness,
        "allow_multiple_groups": cfg.allow_multiple_groups,
        "groups": [
            {
                "group_no": grp.group_no,
                "name": grp.name,
                "scope": group_scope_label(grp.scope),
                "scope_code": int(grp.scope),
                "max_ecgs": (
                    MAX_ECGS_HIGH_GROUP if grp.group_no >= 17 else MAX_ECG_PER_LINE
                ),
            }
            for grp in cfg.groups
        ],
        "single_devices": _single_devices_list(cfg.single_devices),
        "scenes": [
            {
                "slot": scene.slot,
                "scene_no": scene.scene_no,
                "name": scene.name,
            }
            for scene in cfg.scenes
        ],
    }


def _line_data_dict(
    node_id: int,
    address: str,
    data: GiraDaliLineData,
    *,
    ecg_names: Mapping[int, str] | None = None,
    group_names: Mapping[int, str] | None = None,
    sensor_names: Mapping[int, str] | None = None,
    single_devices: tuple[GiraConfiguredSingleDevice, ...] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "node_id": node_id,
        "individual_address": address,
        "line": data.line,
        "project_id": data.project_id.timestamp_text,
        "project_id_hex": data.project_id.raw.hex(),
        "ecg_count": len(data.ecgs),
        "ecgs": [
            {
                "short_address": ecg.short_address,
                "name": ecg_names.get(ecg.short_address, "") if ecg_names else "",
                "long_address": ecg.long_address,
                "long_address_hex": ecg.long_address_hex,
                "device_types": list(ecg.device_types),
                "device_type_label": device_type_label(
                    ecg.device_types, ecg.device_subinfo
                ),
                "device_subinfo": list(ecg.device_subinfo),
                "groups": list(ecg.groups),
            }
            for ecg in data.ecgs
        ],
        "groups": {str(group): list(members) for group, members in data.groups.items()},
        "group_names": (
            {str(group): name for group, name in sorted(group_names.items())}
            if group_names
            else {}
        ),
        "control_device_count": len(data.control_devices),
        "control_devices": [
            {
                "short_address": dev.short_address,
                "name": sensor_names.get(dev.short_address, "") if sensor_names else "",
                "long_address": dev.long_address,
                "long_address_hex": dev.long_address_hex,
                "instances": [
                    {
                        "instance": inst.instance,
                        "instance_type": inst.instance_type,
                        "instance_type_label": instance_type_label(inst.instance_type),
                        "subinfo": inst.subinfo,
                    }
                    for inst in dev.instances
                ],
            }
            for dev in data.control_devices
        ],
    }
    if single_devices is not None:
        result["single_devices"] = _single_devices_list(single_devices)
    return result


def _diff_dict(diff: GiraDaliLineDiff) -> dict[str, Any]:
    return {
        "in_sync": diff.in_sync,
        "project_id_matches": diff.project_id_matches,
        "sensors_differ": diff.sensors_differ,
        "ecg_diffs": [
            {
                "short_address": d.short_address,
                "status": d.status,
                "changed_fields": list(d.changed_fields),
                "bus_long_address": d.bus_long_address,
                "project_long_address": d.project_long_address,
                "bus_device_types": list(d.bus_device_types),
                "project_device_types": list(d.project_device_types),
                "bus_groups": list(d.bus_groups),
                "project_groups": list(d.project_groups),
            }
            for d in diff.ecg_diffs
        ],
        "group_diffs": [
            {
                "group": g.group,
                "only_on_bus": list(g.only_on_bus),
                "only_in_project": list(g.only_in_project),
            }
            for g in diff.group_diffs
        ],
    }


def _live_state_dict(state: GiraEvgLiveState) -> dict[str, Any]:
    return {
        "short_address": state.short_address,
        "status_flags": state.status_flags,
        "state_complete": state.state_complete,
        "state_error": state.state_error,
        "lamp_on": state.lamp_on,
        "lamp_failure": state.lamp_failure,
        "gear_failure": state.gear_failure,
        "limit_error": state.limit_error,
        "fade_running": state.fade_running,
        "reset_state": state.reset_state,
        "missing_short_address": state.missing_short_address,
        "power_cycle_seen": state.power_cycle_seen,
        "brightness": state.brightness,
        "brightness_complete": state.brightness_complete,
        "brightness_error": state.brightness_error,
    }


def _validate_gira_line(device: Device, line: int) -> int:
    app_id = device.app.id if device.app else None
    total = line_count(app_id)
    if total == 0:
        raise ValueError(
            f"Device {device.individual_address or device.node_id} is not a supported Gira/Insta DALI gateway"
        )
    if line < 0 or line >= total:
        raise ValueError(f"Gira DALI line must be in 0..{total - 1}, got {line}")
    return object_index_for_line(line, total_lines=total)


def _prepare_bus_device(
    ctx: McpContext,
    node_id: int | None,
    device_address: str | None,
    line: int,
    *,
    require_sensors: bool = False,
) -> tuple[Device, bool]:
    device = require_device(ctx.api.project, node_id, device_address)
    if not device.individual_address:
        raise ValueError("Device has no individual address")
    _validate_gira_line(device, line)
    sensors_supported = supports_dali2_sensors(device.app.id if device.app else None)
    if require_sensors and not sensors_supported:
        raise ValueError("Device application does not support DALI-2 control devices")
    return device, sensors_supported


def _gateway_of(ctx: McpContext, device: Device) -> Callable[[], Device]:
    """Finds ``device`` again before it is programmed with what was prepared, and to save what was
    read from it. Raises when another project is open by then, where its node id stands for
    another device, or when it was changed."""
    project = ctx.api.project
    generation = project.generation
    app_id = device.app.id if device.app else None
    address = device.individual_address

    def current() -> Device:
        found = project.find_device_by_node_id(device.node_id)
        if (
            found is None
            or project.generation != generation
            or found.individual_address != address
            or (found.app.id if found.app else None) != app_id
        ):
            raise ToolError(f"Device {device.node_id} disappeared or changed meanwhile")
        return found

    return current


def _run_bus_op[T](
    ctx: McpContext,
    device: Device,
    *,
    text: str,
    timeout: float,
    writes: bool,
    execute: Callable[[Any], Coroutine[Any, Any, T]],
    check: Callable[[], object] = lambda: None,
) -> T:
    service = ctx.api.connection
    if not service.can_reach_bus():
        raise no_connection(service, "No KNX connection")
    ended = run_queued_action(
        ctx,
        device.node_id,
        "gira_dali",
        timeout,
        check=check,
        op=execute,
        text=text,
        writes=writes,
    )
    if ended is not None:
        return cast(T, ended.result)

    def start() -> Future[T] | None:
        check()
        return service.run_gira_dali(device, execute, writes=writes)

    future = ctx.run_locked(start)
    if future is None:
        raise not_started(service, text)
    try:
        return cast(
            T,
            await_operation(service, future, timeout, text, unwind=GIRA_UNWIND_TIMEOUT),
        )
    except ToolError:
        raise
    except Exception as exc:
        if hint := gira_lock_hint(exc):
            raise ToolError(f"{str(exc) or type(exc).__name__} {hint}") from exc
        raise


def _resolve_target(
    short_address: int | None,
    channel_type: Literal["group", "single"] | None,
    channel_no: int | None,
) -> tuple[int | None, GiraChannelType | None, int | None]:
    if short_address is not None:
        if channel_type is not None or channel_no is not None:
            raise ValueError(
                "Specify either short_address or channel_type/channel_no, not both"
            )
        if not 0 <= short_address < MAX_ECG_PER_LINE:
            raise ValueError(
                f"short_address must be in 0..{MAX_ECG_PER_LINE - 1}, got {short_address}"
            )
        return short_address, None, None
    if channel_type is None or channel_no is None:
        raise ValueError(
            "Specify either short_address or both channel_type and channel_no"
        )
    ct = (
        GiraChannelType.GROUP
        if channel_type == "group"
        else GiraChannelType.SINGLE_DEVICE
    )
    max_ch = MAX_GROUPS_PER_LINE if ct == GiraChannelType.GROUP else MAX_ECG_PER_LINE
    if not 1 <= channel_no <= max_ch:
        raise ValueError(
            f"channel_no for {channel_type} must be in 1..{max_ch}, got {channel_no}"
        )
    return None, ct, channel_no


def apply_gira_dali_edit(
    project: ProjectService,
    device: Device,
    *,
    action: str,
    line: int = 0,
    short_address: int | None = None,
    target_short_address: int | None = None,
    group: int | None = None,
    groups: list[int] | None = None,
    members: list[int] | None = None,
    device_no: int | None = None,
    name: str | None = None,
    allow_multiple_groups: bool | None = None,
    update_project_id: bool = False,
) -> dict[str, Any]:
    """Validate and apply one offline Gira/Insta DALI edit on ``device`` as one undo step."""
    _validate_gira_line(device, line)
    updated: GiraDaliProjectLine
    if action == "set_ecg_groups":
        if short_address is None or groups is None:
            raise ValueError("set_ecg_groups requires short_address and groups")
        updated = edit_ecg_groups(
            project,
            device,
            line,
            short_address,
            groups,
            allow_multiple_groups=allow_multiple_groups,
            update_project_id=update_project_id,
            label=S.GIRA_DALI_EDIT_LABEL,
        )
    elif action == "set_group_members":
        if group is None or members is None:
            raise ValueError("set_group_members requires group and members")
        updated = edit_group_members(
            project,
            device,
            line,
            group,
            members,
            allow_multiple_groups=allow_multiple_groups,
            update_project_id=update_project_id,
            label=S.GIRA_DALI_EDIT_LABEL,
        )
    elif action == "move_or_swap_ecg":
        if short_address is None or target_short_address is None:
            raise ValueError(
                "move_or_swap_ecg requires short_address and target_short_address"
            )
        updated = move_or_swap_project_ecg(
            project,
            device,
            line,
            short_address,
            target_short_address,
            update_project_id=update_project_id,
            label=S.GIRA_DALI_EDIT_LABEL,
        )
    elif action == "remove_ecg":
        if short_address is None:
            raise ValueError("remove_ecg requires short_address")
        updated = remove_project_ecg(
            project,
            device,
            line,
            short_address,
            update_project_id=update_project_id,
            label=S.GIRA_DALI_EDIT_LABEL,
        )
    elif action == "assign_single_device":
        if device_no is None:
            raise ValueError("assign_single_device requires device_no")
        assign_single_device_sa(
            project,
            device,
            line,
            device_no,
            short_address,
            label=S.GIRA_DALI_EDIT_LABEL,
        )
        current_after = project.find_device_by_node_id(device.node_id) or device
        read_after = read_project_line(current_after, line)
        if read_after is None:
            raise ValueError(S.GIRA_DALI_ERR_NO_IBN_PARAMS)
        updated = read_after
    elif action == "rename_ecg":
        if short_address is None or name is None:
            raise ValueError("rename_ecg requires short_address and name")
        save_ecg_name(
            project,
            device,
            line,
            short_address,
            name,
            label=S.GIRA_DALI_EDIT_LABEL,
        )
        current_after = project.find_device_by_node_id(device.node_id) or device
        read_after = read_project_line(current_after, line)
        if read_after is None:
            raise ValueError(S.GIRA_DALI_ERR_NO_IBN_PARAMS)
        updated = read_after
    elif action == "rename_sensor":
        if short_address is None or name is None:
            raise ValueError("rename_sensor requires short_address and name")
        save_sensor_name(
            project,
            device,
            line,
            short_address,
            name,
            label=S.GIRA_DALI_EDIT_LABEL,
        )
        current_after = project.find_device_by_node_id(device.node_id) or device
        read_after = read_project_line(current_after, line)
        if read_after is None:
            raise ValueError(S.GIRA_DALI_ERR_NO_IBN_PARAMS)
        updated = read_after
    else:
        raise ValueError(f"Unsupported edit action: {action!r}")

    current = project.find_device_by_node_id(device.node_id) or device
    ecg_names, group_names, sensor_names = _read_line_names(current, line)
    line_cfg = read_line_config(current, line)
    return _line_data_dict(
        current.node_id,
        current.individual_address or "",
        updated,
        ecg_names=ecg_names,
        group_names=group_names,
        sensor_names=sensor_names,
        single_devices=line_cfg.single_devices,
    )


def apply_gira_gateway_edit(
    project: Any, device: Device, action: str, options: dict[str, Any]
) -> dict[str, Any]:
    """Apply the shared offline operation for tools and batch requests."""
    from xknxeditor.app.native_pages import confirmed_native_changes

    options = dict(options)
    with confirmed_native_changes(options.pop("confirm", False)):
        return _apply_gira_gateway_edit(project, device, action, options)


def _apply_gira_gateway_edit(
    project: Any, device: Device, action: str, options: dict[str, Any]
) -> dict[str, Any]:
    from xknxeditor.app.gira_gateway import (
        device_profile,
        edit_configuration,
        import_xml,
        name_decisions,
        set_name_decision,
        tree_action,
    )
    from xknxeditor.dali.gira_gateway_model import (
        GiraGatewayEffectStep,
        GiraGatewayEffectValue,
    )

    allowed: dict[str, set[str]] = {
        "parameters": {"parameters"},
        "clear_names": set(),
        "name_decision": {"key", "answer"},
        "channel": {"number", "enabled", "name"},
        "copy_channel": {"number", "target"},
        "ecg": {
            "number",
            "name",
            "groups",
            "single",
            "device_type",
            "long_address",
            "found_type",
            "enabled",
            "delete_names",
        },
        "exchange": {"number", "target"},
        "renumber_ecg": {"number", "target"},
        "scene": {"number", "enabled", "name"},
        "scene_member": {
            "number",
            "target",
            "enabled",
            "brightness",
            "kelvin",
            "save_brightness",
            "save_colour",
        },
        "effect": {"number", "enabled", "name", "steps"},
        "import_xml": {"xml", "remove_individual_emergency", "include_associations"},
        "tree": {"action", "kind", "number", "step", "name", "group"},
    }
    if action not in allowed:
        raise ValueError(f"Unknown Gira action: {action}")
    if unsupported := options.keys() - allowed[action]:
        raise ValueError(
            f"Unsupported options for action '{action}': {', '.join(sorted(unsupported))}"
        )
    if action == "name_decision":
        set_name_decision(project, options["key"], options.get("answer"))
        return {"node_id": device.node_id, "name_decisions": name_decisions(project)}
    if action == "tree":
        return {
            "node_id": device.node_id,
            "changed_parameters": tree_action(project, device, **options),
        }
    if action == "import_xml":
        result = import_xml(
            project,
            device,
            options["xml"].encode("utf-8"),
            remove_individual_emergency=options.get(
                "remove_individual_emergency", False
            ),
            include_associations=options.get("include_associations", True),
        )
        return {
            "node_id": device.node_id,
            "changed_parameters": result.changed_parameters,
            "rejected_associations": list(result.rejected_associations),
            "message": result.message,
        }
    fields = dict(options)
    if "parameters" in fields:
        fields["parameters"] = {
            int(n): value for n, value in fields["parameters"].items()
        }
    if "steps" in fields:
        steps: list[GiraGatewayEffectStep] = []
        for raw in fields["steps"]:
            step = dict(raw)
            if not device_profile(device).tunable_white:
                if step.get("colour_delay", 0):
                    raise ValueError(
                        "This gateway does not support effect hours "
                        "(option 'steps.colour_delay')"
                    )
                if any("kelvin" in v for v in step.get("values", [])):
                    raise ValueError(
                        "This gateway does not support colour temperature "
                        "(option 'steps.values.kelvin')"
                    )
            step["values"] = tuple(
                GiraGatewayEffectValue(**v) for v in step.get("values", [])
            )
            step["scenes"] = tuple(step.get("scenes", []))
            steps.append(GiraGatewayEffectStep(**step))
        fields["steps"] = steps
    return {
        "node_id": device.node_id,
        "changed_parameters": edit_configuration(
            project, device, action=action, **fields
        ),
    }


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    @tool("read")
    def project_gira_dali_read(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
    ) -> dict[str, Any]:
        """Read saved ``IBN.*`` Gira/Insta DALI commissioning data from the open project.
        Select by node_id OR device_address; line is zero-based (0 or 1 for a gateway with two lines).
        Decodes ProjectID, EVG long addresses, per-ECG/group/sensor names, group memberships,
        single-device assignments, device types/subinfo, and DALI-2 sensor tables without
        accessing the KNX bus.
        """

        def read_it() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            _validate_gira_line(device, line)
            project_line = read_project_line(device, line)
            if project_line is None:
                raise ToolError(S.GIRA_DALI_ERR_NO_IBN_PARAMS)
            ecg_names, group_names, sensor_names = _read_line_names(device, line)
            line_cfg = read_line_config(device, line)
            return _line_data_dict(
                device.node_id,
                device.individual_address or "",
                project_line,
                ecg_names=ecg_names,
                group_names=group_names,
                sensor_names=sensor_names,
                single_devices=line_cfg.single_devices,
            )

        return ctx.run_locked(read_it)

    @tool("read")
    def project_gira_dali_config(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
    ) -> dict[str, Any]:
        """Read project-parameter configuration for one Gira/Insta DALI line.
        Select by node_id OR device_address; line is zero-based (0 or 1 for a gateway with two lines).
        Returns the addressing mode, active groups (with DT8 scopes and ECG limits),
        configured single-device channels (with assigned short addresses), scenes, and
        commissioning defaults (compatibility mode, adapt brightness, multi-group).
        """

        def read_cfg() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            _validate_gira_line(device, line)
            return _line_config_dict(
                device.node_id,
                device.individual_address or "",
                read_line_config(device, line),
            )

        return ctx.run_locked(read_cfg)

    @tool("write", edits_project=True)
    def project_gira_dali_edit(
        action: Literal[
            "set_ecg_groups",
            "set_group_members",
            "move_or_swap_ecg",
            "remove_ecg",
            "assign_single_device",
            "rename_ecg",
            "rename_sensor",
        ],
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        short_address: int | None = None,
        target_short_address: int | None = None,
        group: int | None = None,
        groups: list[int] | None = None,
        members: list[int] | None = None,
        device_no: int | None = None,
        name: str | None = None,
        allow_multiple_groups: bool | None = None,
        update_project_id: bool = False,
    ) -> dict[str, Any]:
        """Edit saved ``IBN.*`` and single-device Gira/Insta DALI project data offline as one undo step.
        Select by node_id OR device_address; line is zero-based (0 or 1 for a gateway with two lines).
        Actions: ``set_ecg_groups`` (short_address + groups), ``set_group_members``
        (group 1..32 + members), ``move_or_swap_ecg`` (short_address + target_short_address),
        ``remove_ecg`` (short_address), ``assign_single_device`` (device_no 1..64 +
        short_address 0..63), ``rename_ecg`` (short_address + name), or
        ``rename_sensor`` (short_address + name). A single device always has a short address:
        it cannot be cleared, ``remove_ecg`` leaves it, and assigning one that another single
        device has swaps the two (see ``single_devices`` in the result: ``assigned`` false means
        the gateway does not control the ECG yet, assign it). Enforces addressing
        mode, DT8 scope/type, multi-group, single-device exclusion, and group 17..32 limits.
        Never touches the KNX bus.
        """

        def apply_edit() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            return apply_gira_dali_edit(
                ctx.api.project,
                device,
                action=action,
                line=line,
                short_address=short_address,
                target_short_address=target_short_address,
                group=group,
                groups=groups,
                members=members,
                device_no=device_no,
                name=name,
                allow_multiple_groups=allow_multiple_groups,
                update_project_id=update_project_id,
            )

        return ctx.run_locked(apply_edit)

    @tool("read", open_world=True, queued=True)
    def connection_gira_dali_scan(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        include_sensors: bool = True,
        include_live_state: bool = False,
        compare_with_project: bool = True,
        timeout: float = 60,
    ) -> dict[str, Any]:
        """Read-only bus scan of a live Gira/Insta DALI gateway: Gira, Jung, Steinel and Feller
        C030/C031 and Hager E80A/E809, each v2.1 and v2.2, Elsner 10CB/10CA v1.0 and v1.1, Insta
        and Stiliger C030/C031 v2.A, Blumotix C030 v2.2, and Casambi C030/C031 v2.2.
        Select by node_id OR device_address; line is zero-based (0 -> obj 11, 1 -> obj 12).
        Reads only gateway property tables via A_PropertyValue_Read; never writes to PID 209 or
        alters DALI state. Optionally queries non-destructive PID 213 EVG state/brightness
        (include_live_state=True) and compares against saved project IBN.* parameters.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        device, sensors_supported = ctx.run_locked(
            lambda: _prepare_bus_device(ctx, node_id, device_address, line)
        )
        sensors_enabled = include_sensors and sensors_supported

        async def _execute(
            programmer: Any,
        ) -> tuple[GiraDaliBusLine, list[GiraEvgLiveState]]:
            scan = await scan_gira_dali(
                programmer, line=line, include_sensors=sensors_enabled
            )
            live_states: list[GiraEvgLiveState] = []
            if include_live_state and scan.ecgs:
                live_states = await read_line_evg_live_states(
                    programmer,
                    line=line,
                    short_addresses=[e.short_address for e in scan.ecgs],
                    include_brightness=True,
                )
            return scan, live_states

        scan, live_states = _run_bus_op(
            ctx,
            device,
            text=S.SIEMENS_DALI_SCAN_BUS,
            timeout=timeout,
            writes=False,
            execute=_execute,
        )

        def _project_context() -> tuple[
            dict[int, str],
            dict[int, str],
            dict[int, str],
            dict[str, Any] | None,
        ]:
            current = ctx.api.project.find_device_by_node_id(device.node_id)
            if current is None:
                return {}, {}, {}, None
            e_names, g_names, s_names = _read_line_names(current, line)
            diff_payload: dict[str, Any] | None = None
            if compare_with_project:
                project_line = read_project_line(current, line)
                if project_line is not None:
                    diff_payload = _diff_dict(
                        compare_bus_with_project(scan, project_line)
                    )
            return e_names, g_names, s_names, diff_payload

        ecg_names, group_names, sensor_names, diff = ctx.run_locked(_project_context)
        payload = _line_data_dict(
            device.node_id,
            device.individual_address or "",
            scan,
            ecg_names=ecg_names,
            group_names=group_names,
            sensor_names=sensor_names,
        )
        payload["object_index"] = scan.object_index
        payload["commissioning"] = {
            "command": scan.commissioning.command,
            "arg1": scan.commissioning.arg1,
            "arg2": scan.commissioning.arg2,
            "state": scan.commissioning.state,
            "is_idle": scan.commissioning.is_idle,
        }
        if include_live_state:
            payload["live_states"] = [_live_state_dict(s) for s in live_states]
        if diff is not None:
            payload["diff"] = diff
        return payload

    @tool("write", open_world=True, queued=True, edits_project=True)
    def connection_gira_dali_sync(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        include_sensors: bool = True,
        timeout: float = 60,
    ) -> dict[str, Any]:
        """Scan a live Gira/Insta DALI gateway read-only and sync its ``IBN.*`` parameters
        into the open project as a single undo step. Never writes to the physical KNX bus;
        only updates saved project parameters when they differ from the bus scan. ECGs whose
        types the gateway mixed up when their short addresses were programmed keep those of the
        project; ``download_for_types`` lists their short addresses until the parameters are
        downloaded (connection_program_device).
        Select by node_id OR device_address; line is zero-based (0 -> obj 11, 1 -> obj 12).
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        def prepare() -> tuple[Device, bool, Callable[[], Device]]:
            dev, sensors_sup = _prepare_bus_device(ctx, node_id, device_address, line)
            return dev, sensors_sup, _gateway_of(ctx, dev)

        device, sensors_supported, gateway = ctx.run_locked(prepare)
        sensors_enabled = include_sensors and sensors_supported

        async def _execute(programmer: Any) -> GiraDaliBusLine:
            return await scan_gira_dali(
                programmer, line=line, include_sensors=sensors_enabled
            )

        scan = _run_bus_op(
            ctx,
            device,
            text=S.SIEMENS_DALI_SCAN_BUS,
            check=gateway,
            timeout=timeout,
            writes=False,
            execute=_execute,
        )

        def _sync() -> tuple[
            int,
            tuple[int, ...],
            dict[int, str],
            dict[int, str],
            dict[int, str],
        ]:
            current = gateway()
            count, kept = sync_bus_to_project(
                ctx.api.project,
                current,
                scan,
                label=S.GIRA_DALI_SYNC_LABEL,
            )
            e_names, g_names, s_names = _read_line_names(current, line)
            return count, kept, e_names, g_names, s_names

        updated, kept_types, ecg_names, group_names, sensor_names = ctx.run_locked(
            _sync
        )
        payload = _line_data_dict(
            device.node_id,
            device.individual_address or "",
            scan,
            ecg_names=ecg_names,
            group_names=group_names,
            sensor_names=sensor_names,
        )
        payload["updated_parameters"] = updated
        if kept_types:
            payload["download_for_types"] = list(kept_types)
        return payload

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_identify(
        action: Literal[
            "blink",
            "stop",
            "on",
            "off",
            "emergency_ident",
            "emergency_ident_stop",
        ] = "blink",
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        sensors: bool = False,
        short_address: int | None = None,
        short_addresses: list[int] | None = None,
        all_ecgs: bool = False,
        timeout: float = 15,
    ) -> dict[str, Any]:
        """Identify or switch ECGs or DALI-2 control devices on a Gira/Insta DALI gateway.
        Select by node_id OR device_address; target via short_address, short_addresses, or
        all_ecgs=True (for action='on'/'off'). When sensors=True, only 'blink' and 'stop' are
        supported. Sends live PID 213 test commands on the bus.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if short_address is not None and short_addresses is not None:
            raise ValueError(
                "Specify either short_address or short_addresses, not both"
            )
        if all_ecgs:
            if sensors:
                raise ValueError("all_ecgs=True cannot be combined with sensors=True")
            if short_address is not None or short_addresses is not None:
                raise ValueError(
                    "all_ecgs=True cannot be combined with short_address/short_addresses"
                )
            if action not in ("on", "off"):
                raise ValueError("all_ecgs=True only supports action 'on' or 'off'")
            targets: list[int] = []
        else:
            if short_address is not None:
                targets = [short_address]
            elif short_addresses is not None:
                targets = list(short_addresses)
            else:
                raise ValueError(
                    "Specify short_address, short_addresses, or all_ecgs=True"
                )
            for sa in targets:
                if not 0 <= sa < MAX_ECG_PER_LINE:
                    raise ValueError(
                        f"short_address must be in 0..{MAX_ECG_PER_LINE - 1}, got {sa}"
                    )
            if sensors and action not in ("blink", "stop"):
                raise ValueError("sensors=True only supports action 'blink' or 'stop'")

        device, _ = ctx.run_locked(
            lambda: _prepare_bus_device(
                ctx,
                node_id,
                device_address,
                line,
                require_sensors=sensors,
            )
        )

        async def _execute(programmer: Any) -> GiraBlinkState | None:
            if sensors:
                return await identify_control_devices(
                    programmer, targets, action == "blink", line=line
                )
            if all_ecgs:
                await switch_evg(programmer, None, action == "on", line=line)
                return None
            if action in ("blink", "stop"):
                return await blink_selected_evgs(
                    programmer, targets, action == "blink", line=line
                )
            if action in ("on", "off"):
                if len(targets) == 1:
                    await switch_evg(programmer, targets[0], action == "on", line=line)
                else:
                    await switch_selected_evgs(
                        programmer, targets, action == "on", line=line
                    )
                return None
            await emergency_ident_selected_evgs(
                programmer, targets, action == "emergency_ident", line=line
            )
            return None

        identifies: Identifies | None = None
        if action not in ("on", "off"):
            kind: GiraIdentification = (
                "sensor"
                if sensors
                else "ecg"
                if action in ("blink", "stop")
                else "emergency"
            )
            what: list[GiraIdentified] = [(kind, line, sa) for sa in targets]
            identifies = (
                gira_identifies(start=what)
                if action in ("blink", "emergency_ident")
                else gira_identifies(stop=what)
            )

        res = _run_bus_op(
            ctx,
            device,
            text=S.GIRA_DALI_IDENTIFY,
            timeout=timeout,
            writes=True,
            execute=IdentifyingOperation(_execute, identifies),
        )
        payload: dict[str, Any] = {
            "node_id": device.node_id,
            "individual_address": device.individual_address or "",
            "line": line,
            "action": action,
            "sensors": sensors,
            "all_ecgs": all_ecgs,
            "short_addresses": targets if res is None else list(res.short_addresses),
        }
        if res is not None:
            payload["active"] = res.active
        return payload

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_brightness(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        short_address: int | None = None,
        channel_type: Literal["group", "single"] | None = None,
        channel_no: int | None = None,
        brightness: int | None = None,
        timeout: float = 15,
    ) -> dict[str, Any]:
        """Read or test brightness (0..254) on an ECG or DALI channel via PID 213.
        Select by node_id OR device_address, and target either ``short_address`` (0..63)
        OR ``channel_type`` ('group'/'single') + ``channel_no``. Omit ``brightness`` to read
        only, or supply ``brightness`` (0..254) to write and read back live state.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if brightness is not None and not 0 <= brightness <= 254:
            raise ValueError(f"brightness must be in 0..254, got {brightness}")
        sa, ct, ch_no = _resolve_target(short_address, channel_type, channel_no)

        device, _ = ctx.run_locked(
            lambda: _prepare_bus_device(ctx, node_id, device_address, line)
        )

        async def _execute(
            programmer: Any,
        ) -> GiraEvgLiveState | GiraChannelState:
            if sa is not None:
                if brightness is not None:
                    await set_evg_brightness(programmer, sa, brightness, line=line)
                return await read_evg_live_state(
                    programmer, line=line, short_address=sa, include_brightness=True
                )
            assert ct is not None and ch_no is not None
            if brightness is not None:
                await set_channel_brightness(
                    programmer, ct, ch_no, brightness, line=line
                )
            return await read_channel_brightness(programmer, ct, ch_no, line=line)

        result = _run_bus_op(
            ctx,
            device,
            text=S.E64_BRIGHTNESS,
            timeout=timeout,
            writes=brightness is not None,
            execute=_execute,
        )
        payload: dict[str, Any] = {
            "node_id": device.node_id,
            "individual_address": device.individual_address or "",
            "line": line,
            "written": brightness is not None,
        }
        if isinstance(result, GiraEvgLiveState):
            payload["short_address"] = result.short_address
            payload["live_state"] = _live_state_dict(result)
        else:
            payload["channel_type"] = channel_type
            payload["channel_no"] = result.channel_no
            payload["brightness"] = result.brightness
            payload["complete"] = result.complete
            payload["error"] = result.error
        return payload

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_color_temperature(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        short_address: int | None = None,
        channel_type: Literal["group", "single"] | None = None,
        channel_no: int | None = None,
        kelvin: int | None = None,
        brightness: int = 254,
        timeout: float = 15,
    ) -> dict[str, Any]:
        """Read or test colour temperature (1000..20000 K) on an ECG or DALI channel via PID 213.
        Select by node_id OR device_address, and target either ``short_address`` (0..63)
        OR ``channel_type`` + ``channel_no``. Omit ``kelvin`` to read, or supply ``kelvin``
        (and optional EVG ``brightness``) to write and read back.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if kelvin is not None and not 1000 <= kelvin <= 20000:
            raise ValueError(f"kelvin must be in 1000..20000, got {kelvin}")
        if not 0 <= brightness <= 254:
            raise ValueError(f"brightness must be in 0..254, got {brightness}")
        sa, ct, ch_no = _resolve_target(short_address, channel_type, channel_no)

        device, _ = ctx.run_locked(
            lambda: _prepare_bus_device(ctx, node_id, device_address, line)
        )

        async def _execute(
            programmer: Any,
        ) -> GiraEvgColourTemp | GiraChannelState:
            if sa is not None:
                if kelvin is not None:
                    await set_evg_colour_temp(
                        programmer, sa, kelvin, brightness, line=line
                    )
                return await read_evg_colour_temp(programmer, sa, line=line)
            assert ct is not None and ch_no is not None
            if kelvin is not None:
                await set_channel_colour_temp(programmer, ct, ch_no, kelvin, line=line)
            return await read_channel_colour_temp(programmer, ct, ch_no, line=line)

        result = _run_bus_op(
            ctx,
            device,
            text=S.E64_COLOR_TEMPERATURE,
            timeout=timeout,
            writes=kelvin is not None,
            execute=_execute,
        )
        payload: dict[str, Any] = {
            "node_id": device.node_id,
            "individual_address": device.individual_address or "",
            "line": line,
            "written": kelvin is not None,
            "kelvin": result.kelvin,
            "complete": result.complete,
            "error": result.error,
        }
        if isinstance(result, GiraEvgColourTemp):
            payload["short_address"] = result.short_address
        else:
            payload["channel_type"] = channel_type
            payload["channel_no"] = result.channel_no
        return payload

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_rgbw(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        short_address: int | None = None,
        channel_type: Literal["group", "single"] | None = None,
        channel_no: int | None = None,
        channels: tuple[int, int, int, int] | None = None,
        brightness: int = 254,
        colour_type: Literal["rgb", "rgbw"] = "rgbw",
        timeout: float = 15,
    ) -> dict[str, Any]:
        """Read or test RGB/RGBW colour on an ECG or DALI channel via PID 213.
        Select by node_id OR device_address, and target either ``short_address`` (0..63)
        OR ``channel_type`` + ``channel_no``. Omit ``channels`` to read, or pass ``(R, G, B, W)``
        values in ``0..255`` to write and read back. With ``colour_type='rgb'`` W is not used:
        0 is sent for it, as in the window.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if not 0 <= brightness <= 254:
            raise ValueError(f"brightness must be in 0..254, got {brightness}")
        if channels is not None:
            for ch in channels:
                if not 0 <= ch <= 255:
                    raise ValueError(
                        f"colour channel values must be in 0..255, got {channels}"
                    )
        sa, ct, ch_no = _resolve_target(short_address, channel_type, channel_no)
        col_t = GiraColourType.RGB if colour_type == "rgb" else GiraColourType.RGBW

        device, _ = ctx.run_locked(
            lambda: _prepare_bus_device(ctx, node_id, device_address, line)
        )

        async def _execute(programmer: Any) -> GiraEvgColour | GiraChannelState:
            if sa is not None:
                if channels is not None:
                    await set_evg_colour(
                        programmer,
                        sa,
                        channels[0],
                        channels[1],
                        channels[2],
                        channels[3],
                        brightness,
                        colour_type=col_t,
                        line=line,
                    )
                return await read_evg_colour(
                    programmer, sa, colour_type=col_t, line=line
                )
            assert ct is not None and ch_no is not None
            if channels is not None:
                await set_channel_colour(
                    programmer,
                    ct,
                    ch_no,
                    channels[0],
                    channels[1],
                    channels[2],
                    channels[3],
                    colour_type=col_t,
                    line=line,
                )
            return await read_channel_colour(
                programmer, ct, ch_no, colour_type=col_t, line=line
            )

        result = _run_bus_op(
            ctx,
            device,
            text=S.E64_COLOR,
            timeout=timeout,
            writes=channels is not None,
            execute=_execute,
        )
        payload: dict[str, Any] = {
            "node_id": device.node_id,
            "individual_address": device.individual_address or "",
            "line": line,
            "written": channels is not None,
            "complete": result.complete,
            "error": result.error,
        }
        if isinstance(result, GiraEvgColour):
            payload["short_address"] = result.short_address
            payload["colour_type"] = (
                "rgb" if result.colour_type == GiraColourType.RGB else "rgbw"
            )
            payload["channels"] = [result.red, result.green, result.blue, result.white]
        else:
            payload["channel_type"] = channel_type
            payload["channel_no"] = result.channel_no
            payload["colour_type"] = (
                "rgb" if result.colour_type == GiraColourType.RGB else "rgbw"
            )
            payload["channels"] = (
                list(result.colour) if result.colour is not None else None
            )
        return payload

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_channel(
        action: Literal["on", "off", "brighter", "darker", "stop"],
        channel_type: Literal["group", "single"],
        channel_no: int,
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        timeout: float = 15,
    ) -> dict[str, Any]:
        """Switch or dim a DALI group or single device on a Gira/Insta DALI gateway via PID 213.
        Select by node_id OR device_address; line is zero-based (0 or 1). ``channel_type='group'``
        takes ``channel_no`` 1..32, ``channel_type='single'`` a single device 1..64 (its
        ``device_no`` in project_gira_dali_config, not its short address).
        Actions: 'on' and 'off' switch; 'brighter' and 'darker' start dimming, 'stop' ends it.
        Returns the channel and the action sent; connection_gira_dali_brightness reads the
        brightness. ECGs by short address: connection_gira_dali_identify.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        _, ct, _ = _resolve_target(None, channel_type, channel_no)
        assert ct is not None

        device, _ = ctx.run_locked(
            lambda: _prepare_bus_device(ctx, node_id, device_address, line)
        )

        async def _execute(programmer: Any) -> None:
            if action in ("on", "off"):
                await switch_channel(
                    programmer, ct, channel_no, action == "on", line=line
                )
                return
            await dimm_channel(
                programmer,
                ct,
                channel_no,
                # Stop goes with the direction up, as in the window.
                GiraDimmDirection.DOWN if action == "darker" else GiraDimmDirection.UP,
                action != "stop",
                line=line,
            )

        _run_bus_op(
            ctx,
            device,
            text={
                "on": S.DALI_SWITCH_ON,
                "off": S.DALI_SWITCH_OFF,
                "brighter": S.GIRA_DALI_DIM_UP,
                "darker": S.GIRA_DALI_DIM_DOWN,
                "stop": S.DALI_STOP,
            }[action],
            timeout=timeout,
            writes=True,
            execute=_execute,
        )
        return {
            "node_id": device.node_id,
            "individual_address": device.individual_address or "",
            "line": line,
            "channel_type": channel_type,
            "channel_no": channel_no,
            "action": action,
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_scene(
        scene: int,
        action: Literal["activate", "learn"] = "activate",
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        timeout: float = 15,
    ) -> dict[str, Any]:
        """Activate or learn a KNX scene (1..64) on a Gira/Insta DALI line via PID 213.
        Select by node_id OR device_address; line is zero-based (0 or 1).
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if not 1 <= scene <= 64:
            raise ValueError(f"scene must be in 1..64, got {scene}")

        device, _ = ctx.run_locked(
            lambda: _prepare_bus_device(ctx, node_id, device_address, line)
        )

        async def _execute(programmer: Any) -> None:
            if action == "activate":
                await activate_scene(programmer, scene, line=line)
            else:
                await learn_scene(programmer, scene, line=line)

        label = S.E64_CALL_SCENE if action == "activate" else S.GIRA_DALI_LEARN_SCENE
        _run_bus_op(
            ctx,
            device,
            text=label,
            timeout=timeout,
            writes=True,
            execute=_execute,
        )
        return {
            "node_id": device.node_id,
            "individual_address": device.individual_address or "",
            "line": line,
            "scene": scene,
            "action": action,
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_search(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        sensors: bool = False,
        partial: bool = True,
        compatibility: bool | None = None,
        adapt_brightness: bool | None = None,
        sync_to_project: bool = False,
        timeout: float = 180,
    ) -> dict[str, Any]:
        """Discover DALI ECGs (or DALI-2 control devices when sensors=True) on a live gateway.
        Triggers PID 209 search (partial=True for new devices only, partial=False for full
        re-discovery), rescans the line, and optionally syncs ``IBN.*`` back to the project.
        ``compatibility`` (compatibility mode) and ``adapt_brightness`` apply to the search for
        ECGs: omitted, each is taken from the settings of the line in the project
        (``compatibility_mode`` and ``adapt_brightness`` of project_gira_dali_config); true or
        false overrides it for this search only.
        Returns the scanned line and search: {sensors, partial, total_found, new_found, state}.
        total_found, new_found and state are null when the gateway did not tell them: the search
        has ended all the same, and the scan (ecgs, control_devices) shows what is there.
        Select by node_id OR device_address; line is zero-based (0 or 1).
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        def prepare() -> tuple[Device, bool, Callable[[], Device], bool, bool]:
            dev, sensors_sup = _prepare_bus_device(
                ctx, node_id, device_address, line, require_sensors=sensors
            )
            saved = read_line_config(dev, line)
            return (
                dev,
                sensors_sup,
                _gateway_of(ctx, dev),
                saved.compatibility_mode if compatibility is None else compatibility,
                saved.adapt_brightness
                if adapt_brightness is None
                else adapt_brightness,
            )

        device, sensors_supported, gateway, compatible, adapt = ctx.run_locked(prepare)

        async def _execute(
            programmer: Any,
        ) -> tuple[GiraSearchResult, GiraDaliBusLine]:
            if sensors:
                search_res = await search_control_devices(
                    programmer, line=line, partial=partial, timeout=timeout
                )
            else:
                search_res = await search_evgs(
                    programmer,
                    line=line,
                    partial=partial,
                    compatibility=compatible,
                    adapt_brightness=adapt,
                    timeout=timeout,
                )
            scan = await scan_gira_dali(
                programmer, line=line, include_sensors=sensors_supported
            )
            return search_res, scan

        text = (
            S.GIRA_DALI_SEARCH_SENSORS_NEW
            if sensors and partial
            else S.GIRA_DALI_SEARCH_SENSORS_FULL.removesuffix("…")
            if sensors
            else S.GIRA_DALI_SEARCH_NEW
            if partial
            else S.GIRA_DALI_SEARCH_FULL.removesuffix("…")
        )
        search_res, scan = _run_bus_op(
            ctx,
            device,
            text=text,
            check=gateway,
            timeout=timeout,
            writes=True,
            execute=ctx.api.project.dali_lamps.renumbering(
                device.node_id, line, _execute
            ),
        )

        def _after_search() -> tuple[
            int | None,
            tuple[int, ...],
            dict[int, str],
            dict[int, str],
            dict[int, str],
        ]:
            try:
                current = gateway()
            except ToolError:
                if sync_to_project:
                    raise
                return None, (), {}, {}, {}
            updated_params: int | None = None
            kept: tuple[int, ...] = ()
            if sync_to_project:
                updated_params, kept = sync_bus_to_project(
                    ctx.api.project,
                    current,
                    scan,
                    label=S.GIRA_DALI_SYNC_LABEL,
                )
            e_names, g_names, s_names = _read_line_names(current, line)
            return updated_params, kept, e_names, g_names, s_names

        updated_params, kept_types, ecg_names, group_names, sensor_names = (
            ctx.run_locked(_after_search)
        )
        payload = _line_data_dict(
            device.node_id,
            device.individual_address or "",
            scan,
            ecg_names=ecg_names,
            group_names=group_names,
            sensor_names=sensor_names,
        )
        payload["search"] = {
            "sensors": sensors,
            "partial": partial,
            "total_found": search_res.total_found,
            "new_found": search_res.new_found,
            "state": None if search_res.state is None else int(search_res.state),
        }
        if updated_params is not None:
            payload["updated_parameters"] = updated_params
        if kept_types:
            payload["download_for_types"] = list(kept_types)
        return payload

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_program(
        mode: Literal["groups", "short_addresses", "all"] = "groups",
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        short_address: int | None = None,
        compatibility: bool | None = None,
        update_project_id: bool = True,
        sync_to_project: bool = True,
        timeout: float = 120,
    ) -> dict[str, Any]:
        """Write saved project DALI assignments to a live Gira/Insta gateway via PID 209.
        ``mode='groups'`` writes group assignments, with ``short_address`` those of this ECG
        only. It writes nothing when the gateway has other ECGs at the short addresses than the
        project: then use ``mode='all'``, or ``connection_gira_dali_sync`` when it does not
        know an ECG at all. ``mode='short_addresses'`` writes EVG
        short addresses; ``mode='all'`` writes both. Optionally stamps ``PID 212`` ProjectID
        and syncs the post-programming scan back into the project, which keeps groups not written
        or changed there meanwhile: ``diff`` tells what differs then. The gateway does not move the
        types of the ECGs along with their short addresses: the project keeps them, and
        ``download_for_types`` lists the short addresses at which the gateway has other ones
        until the parameters are downloaded (connection_program_device).
        ``compatibility`` (compatibility mode) applies to writing short addresses: omitted, it is
        taken from the settings of the line in the project (``compatibility_mode`` of
        project_gira_dali_config); true or false overrides it for this call only.
        Select by node_id OR device_address; line is zero-based (0 or 1).
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if short_address is not None:
            if not 0 <= short_address < MAX_ECG_PER_LINE:
                raise ValueError(
                    f"short_address must be in 0..{MAX_ECG_PER_LINE - 1}, got {short_address}"
                )
            if mode != "groups":
                raise ValueError(
                    "short_address filter is only supported when mode='groups'"
                )

        def prepare() -> tuple[
            Device, bool, GiraDaliProjectLine, Callable[[], Device], bool
        ]:
            dev, sensors_sup = _prepare_bus_device(ctx, node_id, device_address, line)
            proj_line = read_project_line(dev, line)
            if proj_line is None:
                raise ToolError(
                    "Device application has no readable Gira IBN parameters"
                )
            compatible = (
                read_line_config(dev, line).compatibility_mode
                if compatibility is None
                else compatibility
            )
            return dev, sensors_sup, proj_line, _gateway_of(ctx, dev), compatible

        device, sensors_supported, project_line, gateway, compatible = ctx.run_locked(
            prepare
        )
        project_id = generate_project_id() if update_project_id else None
        lamps = ctx.api.project.dali_lamps
        planned = lamps.version(device.node_id, line)

        async def _execute(programmer: Any) -> GiraDaliBusLine:
            if mode == "groups":
                return await program_groups(
                    programmer,
                    project_line,
                    project_id=project_id,
                    short_address=short_address,
                    include_sensors=sensors_supported,
                    timeout=timeout,
                    on_write=functools.partial(
                        lamps.tables_written, device.node_id, line
                    ),
                )
            groups_raw = project_line.groups_raw if mode == "all" else None
            return await program_short_addresses(
                programmer,
                project_line.long_addresses_raw,
                line=line,
                groups_raw=groups_raw,
                project_id=project_id,
                compatibility=compatible,
                include_sensors=sensors_supported,
                timeout=timeout,
            )

        programmed = GiraProgrammed(
            project_line,
            addresses=mode != "groups",
            groups=mode != "short_addresses",
            short_address=short_address,
        )
        text = (
            S.DALI_PROGRAM_GROUPS.removesuffix("\u2026")
            if mode == "groups"
            else S.GIRA_DALI_PROGRAM_SHORT_ADDRESSES.removesuffix("\u2026")
        )
        scan = _run_bus_op(
            ctx,
            device,
            text=text,
            check=gateway,
            timeout=timeout,
            writes=True,
            # The groups are written by short address.
            execute=lamps.expecting(device.node_id, line, planned, _execute)
            if mode == "groups"
            else lamps.renumbering(device.node_id, line, _execute),
        )

        def _after_program() -> tuple[
            int | None,
            tuple[int, ...],
            dict[str, Any] | None,
            dict[int, str],
            dict[int, str],
            dict[int, str],
        ]:
            current = gateway()
            updated_params: int | None = None
            if sync_to_project:
                updated_params, kept_types = sync_bus_to_project(
                    ctx.api.project,
                    current,
                    scan,
                    label=S.GIRA_DALI_SYNC_LABEL,
                    programmed=programmed,
                )
            else:
                _, kept_types = scan_for_project(
                    ctx.api.project, current, scan, programmed=programmed
                )
            cur_line = read_project_line(current, line)
            diff = (
                _diff_dict(compare_bus_with_project(scan, cur_line))
                if cur_line is not None
                else None
            )
            e_names, g_names, s_names = _read_line_names(current, line)
            return updated_params, kept_types, diff, e_names, g_names, s_names

        updated_params, kept_types, diff, ecg_names, group_names, sensor_names = (
            ctx.run_locked(_after_program)
        )
        payload = _line_data_dict(
            device.node_id,
            device.individual_address or "",
            scan,
            ecg_names=ecg_names,
            group_names=group_names,
            sensor_names=sensor_names,
        )
        payload["mode"] = mode
        if updated_params is not None:
            payload["updated_parameters"] = updated_params
        if kept_types:
            payload["download_for_types"] = list(kept_types)
        if diff is not None:
            payload["diff"] = diff
        return payload

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_dali_reset(
        target: Literal["groups", "evgs", "control_devices"],
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        timeout: float = 120,
    ) -> dict[str, Any]:
        """Reset DALI groups, EVGs, or DALI-2 control devices on a live gateway via PID 209.
        ``target='groups'`` clears all group assignments; ``target='evgs'`` factory-resets
        all ECGs; ``target='control_devices'`` resets DALI-2 control devices. Rescans afterwards.
        Select by node_id OR device_address; line is zero-based (0 or 1).
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        def prepare() -> tuple[Device, bool, Callable[[], Device]]:
            dev, sensors_sup = _prepare_bus_device(
                ctx,
                node_id,
                device_address,
                line,
                require_sensors=target == "control_devices",
            )
            return dev, sensors_sup, _gateway_of(ctx, dev)

        device, sensors_supported, gateway = ctx.run_locked(prepare)

        async def _execute(programmer: Any) -> GiraDaliBusLine:
            if target == "groups":
                await delete_group_assignments(programmer, line=line, timeout=timeout)
            elif target == "evgs":
                await reset_evgs(programmer, line=line, timeout=timeout)
            else:
                await reset_control_devices(programmer, line=line, timeout=timeout)
            return await scan_gira_dali(
                programmer, line=line, include_sensors=sensors_supported
            )

        text = {
            "groups": S.GIRA_DALI_DELETE_GROUPS.removesuffix("\u2026"),
            "evgs": S.GIRA_DALI_RESET_EVGS.removesuffix("\u2026"),
            "control_devices": S.GIRA_DALI_RESET_SENSORS.removesuffix("\u2026"),
        }[target]
        lamps = ctx.api.project.dali_lamps
        scan = _run_bus_op(
            ctx,
            device,
            text=text,
            check=gateway,
            timeout=timeout,
            writes=True,
            execute=lamps.writing_tables(device.node_id, line, _execute)
            if target == "groups"
            else lamps.renumbering(device.node_id, line, _execute),
        )

        def _names() -> tuple[dict[int, str], dict[int, str], dict[int, str]]:
            current = ctx.api.project.find_device_by_node_id(device.node_id)
            if current is None:
                return {}, {}, {}
            return _read_line_names(current, line)

        ecg_names, group_names, sensor_names = ctx.run_locked(_names)
        payload = _line_data_dict(
            device.node_id,
            device.individual_address or "",
            scan,
            ecg_names=ecg_names,
            group_names=group_names,
            sensor_names=sensor_names,
        )
        payload["target"] = target
        return payload

    @tool("read")
    def project_gira_gateway_read(
        node_id: int | None = None,
        device_address: str | None = None,
        parameter_numbers: list[int] | None = None,
        tree_kind: str | None = None,
        tree_number: int = 1,
        tree_step: int = 1,
        tree_group: int | None = None,
    ) -> dict[str, Any]:
        """Read offline configuration of Gira 1060/2180/2108 (C00C-13/14/C00D-11..1A/C020-11..1A).
        Also the same gateways of Jung, Berker, Hager, Feller, Eelectron and Johnson Controls
        (C00C, C00D and C020), which work as those of Gira do.

        Address by node_id OR device_address. ECGs are 1..64, channels 1..32 are
        groups and 33..96 are single devices, scene/effect slots are 1..16.
        Classic C00C has only the 32 groups and 16 scenes, without effects or device
        types. classic, channel_count and scene_brightness_range describe its limits.
        The tunable_white result flag describes colour support. R3 results omit colour
        fields and effect hours; these options and partial commissioning are TW-only.
        Returns ECG names, long addresses, configured/found device types, assignment
        flags and groups; active scenes and their membership/save masks; effects
        with ordered steps and values; scene_channels lists configured channels
        eligible for scenes/effects, including the emergency-lighting constraints.
        parameter_numbers optionally includes raw
        parameter values keyed by numeric P identifiers, including hidden values.
        General and channel parameter forms are also available through project_list_parameters
        and project_parameter_tree; project_get_parameter reads one parameter.
        tree_kind optionally selects groups/singles/scenes/effects (folders), members
        (tree_number=group), channel/ecg/scene/effect/step (tree_number=item,
        tree_step=effect step, tree_group=ECG's parent group). tree_actions lists
        available actions; clipboard describes the copied or pending cut item.
        discovery_counts is [found, new] from the current/last search, or null before
        any search. Use connection_operations / connection_cancel_operations for
        operation state and cancellation.
        """
        from dataclasses import asdict

        from xknxeditor.app.gira_gateway import (
            clipboard,
            configuration,
            device_profile,
            discovery_counts,
            name_decisions,
            selection_test,
            tree_actions,
        )
        from xknxeditor.dali.gira_gateway_model import (
            ADDRESSING_MODE,
            CHANNEL_ENABLED,
            EFFECT_ENABLED_BASE,
            SCENE_ENABLED,
            SCENE_NAME,
            channel_parameter,
            read_ecgs,
            read_effect,
            read_scene,
            scene_channel_allowed,
        )

        def read() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            values = configuration(device)
            session = selection_test(ctx.api.project, device)
            item = clipboard(ctx.api.project)
            selected = parameter_numbers or []
            if any(n not in values for n in selected):
                raise ValueError("Unknown parameter number")
            profile = device_profile(device)

            def level(entry: Any) -> dict[str, Any]:
                fields = asdict(entry)
                if not profile.tunable_white:
                    fields.pop("kelvin", None)
                    fields.pop("save_colour", None)
                return fields

            def effect_step(entry: Any) -> dict[str, Any]:
                fields = asdict(entry)
                fields["values"] = [level(v) for v in entry.values]
                if not profile.tunable_white:
                    fields.pop("colour_delay", None)
                return fields

            return {
                "node_id": device.node_id,
                "tunable_white": profile.tunable_white,
                "classic": profile.classic,
                "discovery_counts": discovery_counts(ctx.api.project, device),
                "channel_count": profile.channel_count,
                "scene_brightness_range": [0, profile.scene_brightness_maximum],
                "name_decisions": name_decisions(ctx.api.project),
                "tree_actions": list(
                    tree_actions(
                        ctx.api.project,
                        device,
                        kind=tree_kind,
                        number=tree_number,
                        step=tree_step,
                        group=tree_group,
                    )
                )
                if tree_kind
                else [],
                "clipboard": None
                if item is None
                else {
                    "kind": item.kind,
                    "number": item.number,
                    "step": item.step,
                    "node_id": item.node_id,
                    "cut": item.cut,
                    "group": item.group,
                },
                "test_session": None
                if session is None
                else {
                    "active": session.active,
                    "finished": session.finished,
                    "numbers": list(session.numbers),
                    "function": session.function,
                    "data": session.data,
                    "effects": session.effect_status,
                    "error": session.error,
                },
                "addressing_mode": int(
                    values.get(ADDRESSING_MODE, "2" if profile.classic else "1")
                ),
                "scene_channels": [
                    n
                    for n in range(1, 97)
                    if values.get(channel_parameter(n, CHANNEL_ENABLED)) == "1"
                    and scene_channel_allowed(values, n)
                ],
                "ecgs": [asdict(e) for e in read_ecgs(values, profile=profile)],
                "scenes": {
                    str(n): {
                        "name": values.get(n * 1000 + SCENE_NAME, ""),
                        "values": [level(v) for v in read_scene(values, n)],
                    }
                    for n in range(1, 17)
                    if values.get(n * 1000 + SCENE_ENABLED) == "1"
                },
                "effects": {
                    str(n): [
                        effect_step(s)
                        for s in read_effect(values, n, profile=device_profile(device))
                    ]
                    for n in range(1, 17)
                    if values.get(EFFECT_ENABLED_BASE + n) == "1"
                },
                "parameters": {str(n): values[n] for n in selected},
            }

        return ctx.run_locked(read)

    @tool("destructive", open_world=True)
    def connection_gira_gateway_test_session(
        action: Literal["start", "select", "stop"],
        numbers: list[int] | None = None,
        function: int = 1,
        data: int = 0,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Start, update or stop a Gira C00C-13/14/C00D-11..1A/C020-11..1A or Hager C020-11..13 multi-ECG test session.

        Address by node_id OR device_address. select requires distinct ECG
        numbers 1..64; start may omit numbers for group/scene/effect tests.
        function 1 switches (data 0/1), 2 blinks (data 0 continuous,
        1..255 cycles), 3 identifies emergency gear (data 0/1; unavailable on C00C-13/14).
        Returns immediately;
        read test_session in project_gira_gateway_read for active/finished/error state.
        start also returns operation_id, the session's entry in connection_operations (left out
        when nothing was queued).
        The session keeps its watchdog alive and occupies the bus operation queue
        until stop, cancellation or disconnect. connection_gira_gateway_control sends
        commands through the running session. Effects are polled every second.
        Exit stops started effects/dimmers and switches affected gear off.
        """
        from xknxeditor.app.gira_gateway import selection_test, start_selection_test
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP

        def change() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            session = selection_test(ctx.api.project, device)
            queued: QueueItem | None = None
            if action == "start":
                if not ctx.api.connection.can_reach_bus():
                    raise no_connection(ctx.api.connection, "No KNX connection")
                session, operation = start_selection_test(
                    ctx.api.project, device, numbers or [], function=function, data=data
                )
                try:
                    if ctx.api.queue_action is not None:
                        queued = ctx.api.queue_action(
                            device.node_id,
                            "gira_dali",
                            origin=ORIGIN_MCP,
                            op=operation,
                            text=S.GIRA_DALI_COMMISSIONING,
                            writes=True,
                        )
                        if queued is None:
                            raise ValueError("The test session could not be queued")
                    elif (
                        ctx.api.connection.run_gira_dali(device, operation, writes=True)
                        is None
                    ):
                        raise not_started(ctx.api.connection, S.GIRA_DALI_COMMISSIONING)
                except BaseException:
                    session.stop()
                    session.finished = True
                    raise
            elif session is None or session.finished:
                raise ValueError("No test session is running")
            elif action == "select":
                session.select(numbers or [], function=function, data=data)
            else:
                session.stop()
            return {
                "node_id": device.node_id,
                "active": session.active,
                "finished": session.finished,
                **({} if queued is None else {"operation_id": queued.operation_id}),
            }

        return ctx.run_locked(change)

    @tool("read")
    def project_gira_gateway_help(
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Locate the help file of an imported Gira C00C-13/14/C00D-11..1A/C020-11..1A or Hager C020-11..13 gateway.

        Address by node_id OR device_address. Uses the UI language (English/German/French,
        with fallback). Returns available, the cached server path and language,
        or an error if the imported product archive or help baggage is missing.
        Does not open the file. In the GUI, Help opens it locally, after asking once per
        file (it comes from the product data and is not checked), or offers it as a
        download in the browser UI.
        """
        from xknxeditor.app.gira_gateway import help_file

        def read_help() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            result = help_file(ctx.api.project, device)
            return {
                "node_id": device.node_id,
                "available": result.path is not None,
                "path": str(result.path) if result.path is not None else None,
                "language": result.language,
                "error": result.error,
            }

        return ctx.run_locked(read_help)

    @tool("read")
    def project_gira_gateway_report(
        node_id: int | None = None,
        device_address: str | None = None,
        overview: bool = False,
    ) -> dict[str, Any]:
        """Return a printable HTML configuration report for a Gira C00C-13/14/C00D-11..1A/C020-11..1A or Hager C020-11..13 gateway.

        Address by node_id OR device_address. Returns node_id and html, a standalone
        UTF-8 document with parameter pages, ECGs, scenes, effects and object links.
        overview=True returns only the groups/single devices with assigned gear names
        and short addresses; False includes the complete configuration.
        """
        from xknxeditor.app.gira_gateway import export_report

        def report() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            return {
                "node_id": device.node_id,
                "html": export_report(ctx.api.project, device, overview=overview),
            }

        return ctx.run_locked(report)

    @tool("read")
    def project_gira_gateway_export_xml(
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Export a Gira C00C-13/14/C00D-11..1A/C020-11..1A or Hager C020-11..13 device as manufacturer XML, with parameters and object links.

        Address by node_id OR device_address. Returns node_id and xml (UTF-8 text).
        The first address of an Object is its sending address. Import through
        project_gira_gateway_edit(action="import_xml", options={"xml": ...}); that edit
        replaces the configuration and object associations in one undo step.
        """
        from xknxeditor.app.gira_gateway import export_xml

        def export() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            return {
                "node_id": device.node_id,
                "xml": export_xml(ctx.api.project, device).decode("utf-8"),
            }

        return ctx.run_locked(export)

    @tool("write", edits_project=True)
    def project_gira_gateway_edit(
        action: str,
        options: dict[str, Any] | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Edit Gira C00C-13/14, C00D-11..1A or C020-11..1A or Hager C020-11..13 configuration as one undo step.

        Address by node_id OR device_address. C00C-13/14 (1060 00) has groups 1..32,
        ECGs 1..64 and scenes 1..16. It has no single channels, effects, device types,
        colour, address swapping or replacement action. C00D-11..1A and C020-11..1A retain
        all options below. Actions and options:
        Every action accepts confirm=true to approve a previously reported removal
        of group-address associations; without it the rejected edit changes nothing.
        parameters: parameters={"65014":"4", ...}, numeric P identifiers and string values.
        clear_names: no options; restore all configured and discovered ECG names to defaults.
        name_decision: key=all/removed, answer=true/false to remember whether to delete
          names for this project session; answer=null forgets the choice. Read it in
          project_gira_gateway_read.name_decisions. No device parameter or undo step is created.
        import_xml: xml=manufacturer XML text, including ordered object associations.
          Replaces configuration and links. Classic accepts C00C files up to its own version (19, or 20 for C00C-14),
          preserving object numbers. R3 accepts Gira C00D/C00C files;
          TW also accepts C020/C017 files. Hager accepts only its own C020 files.
          Returns rejected_associations and the product message for links that failed,
          while retaining imported parameters and successful links in the same undo step.
          include_associations=false removes current links without importing file links.
          remove_individual_emergency=true explicitly accepts removing unsupported
          individual-battery emergency lighting and its object associations.
        channel: number=1..96 (groups 1..32, single devices 33..96), enabled=true, name.
        copy_channel: number=source channel, target=existing destination channel.
        tree: action=copy/cut/paste/new/delete/rename/create_all/reset_all,
          kind=channel/ecg/scene/effect/step, number, step=1, name for rename.
          Folder kinds groups/singles/scenes/effects create or paste into the next free slot.
          members with number=group creates or pastes an ECG into that group.
          Copy and cut use a shared project clipboard. ECG cut uses group=parent group,
          changes nothing until paste into members, and removes only that membership.
          New step inserts before the selected step; the stop step cannot be deleted.
          reset_all restores defaults and removes object associations atomically.
        ecg: number=1..64, name, groups=[1..32], single=false, device_type,
          long_address=24-bit integer, found_type, enabled=true (assigned flag).
          When enabled=false, delete_names=true/false overrides the remembered removed
          choice, otherwise names are retained unless deletion was remembered.
        exchange: number=old slot, target=unassigned discovered replacement slot;
          retains old name/groups and changes its long address and found type.
        renumber_ecg: number=source slot, target=destination, both 1..64. Swaps
          logical configuration, scene/effect references and clears assignment flags;
          discovered gear stays in its physical slots until commissioning.
        scene: number=1..16, enabled=true, name.
        scene_member: number=scene, target=channel, enabled=true, brightness=0..173
          for C00C-13/14 and C00D-11..1A, or 0..254 for C020-11..1A,
          kelvin=900..10000 (900 retains the colour), save_brightness=false, save_colour=false.
        effect: C00D-11..1A and C020-11..1A only; brightness=0..254 for both applications.
          number=1..16, enabled=true, name, steps=[{values:[{channel,brightness,kelvin}],
          scenes:[1..16], behaviour:0..15, minutes:0..59, seconds:0..59,
          milliseconds:0..9 (tenths), colour_delay:0..23}]. The last step is the stop step.
        kelvin, save_colour and effect colour_delay (hours) are TW-only options.
        Omitted ECG fields retain current values. Effect steps replace that effect's steps;
        the shared 1000-value tables are repacked, preserving other effects.
        Returns node_id and the number of changed parameters. Classic addresses gear
        through search; other bus assignments need
        connection_gira_gateway_control and a subsequent normal application download.
        """

        def edit() -> dict[str, Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            return apply_gira_gateway_edit(
                ctx.api.project, device, action, options or {}
            )

        return ctx.run_locked(edit)

    @tool("read", open_world=True, queued=True)
    def connection_gira_gateway_scan(
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Read Gira C00C-13/14/C00D-11..1A/C020-11..1A or Hager C020-11..13 gateway properties without starting discovery or changing the project.

        Address by node_id OR device_address. Returns object_index, six-byte project_id
        as hex and 64 ECG records with one-based numbers, long addresses, device types
        and group membership. C00C-13/14 has no device-type table and reports type 255
        (unknown). Uses the existing exclusive management connection.
        """
        return run_gateway_bus("scan", node_id, device_address)

    @tool("destructive", open_world=True, queued=True)
    def connection_gira_gateway_control(
        action: str,
        node_id: int | None = None,
        device_address: str | None = None,
        number: int = 1,
        value: int = 0,
        kelvin: int = 2700,
        numbers: list[int] | None = None,
        compatibility: bool | None = None,
        partial: bool | None = None,
        save_inventory: bool = False,
        save_scene: bool = False,
        delete_names: bool | None = None,
    ) -> dict[str, Any]:
        """Commission or test Gira C00C-13/14/C00D-11..1A/C020-11..1A or Hager C020-11..13 gateways over KNX.

        clear_groups/reset update the project inventory on success. delete_names
        controls name removal; omitted uses the remembered all choice or retains names.

        Address by node_id OR device_address. Actions: search (addresses discovered gear),
        program_addresses, program_groups (numbers selects project ECGs, default assigned),
        identify/emergency_identify (numbers or number; value=1..60 seconds, always stopped),
        switch (number=ECG 1..64 or 255 for all, value=0/1), brightness (value=0..254),
        colour (kelvin=1000..10000), status, read_colour; group_switch/group_brightness/
        group_colour/group_read_brightness/group_read_colour use number=1..32;
        group_dim uses number=1..32 and value=9 (up), 1 (down), 8 (stop up), 0 (stop down).
        effect_start/effect_stop/effect_status use number=1..16; effect_status returns
        the physical step (16 is the stop step) and the pass count. effect_step selects
        the logical step value=1..configured count; effect_speed sets acceleration 1..10.
        effect_start and starting group_dim require connection_gira_gateway_test_session(start)
        so the watchdog and stop commands stay on the same management connection.
        scene recalls the internal scene slot number=1..16, independently of its KNX number;
        scene_write writes that slot's configured channel brightness and color temperatures;
        scene_read reads its channels' current levels (save_scene=True stores them in one
        undo step if the project is unchanged). Scene writes have no bus rollback.
        clear_groups deletes all bus group assignments;
        reset restores all DALI gear and erases addresses. No real-bus undo is possible.
        C00C-13/14 supports search, program_groups, identify, switch, brightness, status,
        group switch/brightness/read/dim, scene/read/write and clear_groups. It has no
        program_addresses, reset, emergency_identify, effect or compatibility mode.
        Colour commands and partial commissioning are available only for TW.
        compatibility/partial override the saved discovery/programming settings when
        supplied; omitted values use the project settings. save_inventory only applies
        to search: stores discovered addresses/types, preserving names/groups, as one undo
        step if the project is unchanged. Otherwise scan/search results are returned only.
        Project programming remains a separate normal download after commissioning.
        Returns result (or ECG inventory), plus changed_parameters for a saved inventory.
        """
        if save_inventory and action != "search":
            raise ValueError("save_inventory only applies to search")
        if save_scene and action != "scene_read":
            raise ValueError("save_scene only applies to scene_read")
        return run_gateway_bus(
            action,
            node_id,
            device_address,
            number=number,
            value=value,
            kelvin=kelvin,
            numbers=numbers,
            compatibility=compatibility,
            partial=partial,
            save_inventory=save_inventory,
            save_scene=save_scene,
            delete_names=delete_names,
        )

    def run_gateway_bus(
        action: str,
        node_id: int | None,
        device_address: str | None,
        *,
        save_inventory: bool = False,
        save_scene: bool = False,
        delete_names: bool | None = None,
        **options: Any,
    ) -> dict[str, Any]:
        from dataclasses import asdict

        from xknxeditor.app.gira_gateway import (
            RENUMBERING,
            configuration,
            discovery_callback,
            finish_commissioning,
            name_decisions,
            prepare_bus_operation,
            selection_test,
            sync_inventory,
            sync_scene,
        )
        from xknxeditor.dali.gira_gateway import GiraGatewayBusState
        from xknxeditor.dali.gira_gateway_model import GiraGatewaySceneValue

        lamps = ctx.api.project.dali_lamps

        def prepare() -> tuple[Device, int, dict[int, str], Any]:
            device = require_device(ctx.api.project, node_id, device_address)
            return (
                device,
                ctx.api.project.generation,
                configuration(device),
                prepare_bus_operation(
                    device,
                    action=action,
                    progress=discovery_callback(ctx.api.project, device)
                    if action == "search"
                    else None,
                    **options,
                ),
            )

        device, generation, expected, operation = ctx.run_locked(prepare)
        remove_names = (
            delete_names
            if delete_names is not None
            else ctx.run_locked(
                lambda: name_decisions(ctx.api.project).get("all", False)
            )
        )

        execute = operation
        if action in RENUMBERING:
            execute = lamps.renumbering(device.node_id, 0, operation)
        elif action == "program_groups":  # they are written by ECG number
            execute = lamps.expecting(
                device.node_id, 0, lamps.version(device.node_id, 0), operation
            )

        session = ctx.run_locked(lambda: selection_test(ctx.api.project, device))
        if session is not None and not session.finished:
            if action in (
                "scan",
                "search",
                "program_addresses",
                "program_groups",
                "clear_groups",
                "reset",
            ):
                raise ValueError("Stop the test session before commissioning")
            pending = session.submit(operation.execute)
            try:
                result = pending.result(timeout=90)
            except TimeoutError:
                pending.cancel()
                session.stop()
                raise
        else:
            if operation.requires_session:
                raise ValueError("Start the test session first")
            result = _run_bus_op(
                ctx,
                device,
                text=S.GIRA_DALI_COMMISSIONING,
                timeout=660,
                writes=action != "scan",
                execute=IdentifyingOperation(execute, operation.identifies),
            )
        if isinstance(result, GiraGatewayBusState):
            changes = 0
            if save_inventory:

                def save() -> int:
                    current = ctx.api.project.find_device_by_node_id(device.node_id)
                    if (
                        generation != ctx.api.project.generation
                        or current is None
                        or configuration(current) != expected
                    ):
                        raise ValueError(
                            "Project configuration changed while discovery ran"
                        )
                    return sync_inventory(ctx.api.project, current, result)

                changes = ctx.run_locked(save)
            return {
                "node_id": device.node_id,
                "object_index": result.object_index,
                "project_id": result.project_id.hex(),
                "ecgs": [asdict(e) for e in result.ecgs],
                "changed_parameters": changes,
            }
        if action == "scene_read":
            entries = cast(tuple[GiraGatewaySceneValue, ...], result)

            def save_readback() -> int:
                if generation != ctx.api.project.generation:
                    raise ValueError("Project changed while the scene was read")
                return sync_scene(
                    ctx.api.project,
                    device,
                    options["number"],
                    entries,
                    expected=expected,
                )

            changes = ctx.run_locked(save_readback) if save_scene else 0
            return {
                "node_id": device.node_id,
                "values": [
                    {
                        key: value
                        for key, value in asdict(entry).items()
                        if operation.profile.tunable_white
                        or key not in ("kelvin", "save_colour")
                    }
                    for entry in entries
                ],
                "changed_parameters": changes,
            }
        changes = 0
        if action in ("program_addresses", "program_groups", "clear_groups", "reset"):

            def finish() -> int:
                if generation != ctx.api.project.generation:
                    raise ValueError("Project changed during commissioning")
                return finish_commissioning(
                    ctx.api.project,
                    device,
                    expected=expected,
                    action=action,
                    delete_names=remove_names,
                )

            changes = ctx.run_locked(finish)
        return {
            "node_id": device.node_id,
            "result": result,
            "changed_parameters": changes,
        }
