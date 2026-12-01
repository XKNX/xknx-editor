# pyright: reportUnusedFunction=false
"""Gira / Insta DALI project editing, live bus scan, test/identify, and commissioning tools."""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Mapping
from typing import TYPE_CHECKING, Any, Literal, cast

from fastmcp.exceptions import ToolError

from editor_gui.gira_dali import (
    MAX_ECGS_HIGH_GROUP,
    GiraConfiguredSingleDevice,
    GiraLineConfig,
    assign_single_device_sa,
    device_type_label,
    edit_ecg_groups,
    edit_group_members,
    group_scope_label,
    instance_type_label,
    move_or_swap_project_ecg,
    read_ecg_names,
    read_group_names,
    read_line_config,
    read_project_line,
    read_sensor_names,
    remove_project_ecg,
    save_ecg_name,
    save_sensor_name,
    single_device_type_label,
    sync_bus_to_project,
)
from editor_gui.plugins.mcp.context import McpContext, make_tool
from editor_gui.plugins.mcp.tools.connection import (
    await_operation,
    not_started,
    run_queued_action,
)
from editor_gui.plugins.mcp.tools.project import require_device
from editor_gui.plugins.project.strings import S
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
    GiraEvgColour,
    GiraEvgColourTemp,
    GiraEvgLiveState,
    GiraSearchResult,
    activate_scene,
    blink_selected_evgs,
    compare_bus_with_project,
    delete_group_assignments,
    emergency_ident_selected_evgs,
    generate_project_id,
    identify_control_devices,
    learn_scene,
    line_count,
    object_index_for_line,
    program_group_assignments,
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
    switch_evg,
    switch_selected_evgs,
)

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from editor_gui.device import Device
    from editor_gui.plugins.project.service import ProjectService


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


def _run_bus_op[T](
    ctx: McpContext,
    device: Device,
    *,
    text: str,
    timeout: float,
    writes: bool,
    execute: Callable[[Any], Coroutine[Any, Any, T]],
) -> T:
    service = ctx.api.connection
    if not service.can_reach_bus():
        raise ToolError("No KNX connection")
    ended = run_queued_action(
        ctx,
        device.node_id,
        "gira_dali",
        timeout,
        op=execute,
        text=text,
        writes=writes,
    )
    if ended is not None:
        return cast(T, ended.result)
    future = ctx.run_locked(
        lambda: service.run_gira_dali(device, execute, writes=writes)
    )
    if future is None:
        raise not_started(service, text)
    return cast(T, await_operation(service, future, timeout, text))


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


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    @tool("read")
    def project_gira_dali_read(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
    ) -> dict[str, Any]:
        """Read saved ``IBN.*`` Gira/Insta DALI commissioning data from the open project.
        Select by node_id OR device_address; line is zero-based (0 or 1 for 2-fold C030).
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
        Select by node_id OR device_address; line is zero-based (0 or 1 for 2-fold C030).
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

    @tool("write")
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
        Select by node_id OR device_address; line is zero-based (0 or 1 for 2-fold C030).
        Actions: ``set_ecg_groups`` (short_address + groups), ``set_group_members``
        (group 1..32 + members), ``move_or_swap_ecg`` (short_address + target_short_address),
        ``remove_ecg`` (short_address), ``assign_single_device`` (device_no 1..64 + optional
        short_address 0..63 or null to clear), ``rename_ecg`` (short_address + name), or
        ``rename_sensor`` (short_address + name). Enforces addressing mode, DT8 scope/type,
        multi-group, single-device exclusion, and group 17..32 limits. Never touches the KNX bus.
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

    @tool("read", open_world=True)
    def connection_gira_dali_scan(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        include_sensors: bool = True,
        include_live_state: bool = False,
        compare_with_project: bool = True,
        timeout: float = 60,
    ) -> dict[str, Any]:
        """Read-only bus scan of a live Gira/Insta DALI gateway (C030/C031 v2.1/v2.2).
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

    @tool("write", open_world=True)
    def connection_gira_dali_sync(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        include_sensors: bool = True,
        timeout: float = 60,
    ) -> dict[str, Any]:
        """Scan a live Gira/Insta DALI gateway read-only and sync its ``IBN.*`` parameters
        into the open project as a single undo step. Never writes to the physical KNX bus;
        only updates saved project parameters when they differ from the bus scan.
        Select by node_id OR device_address; line is zero-based (0 -> obj 11, 1 -> obj 12).
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        device, sensors_supported = ctx.run_locked(
            lambda: _prepare_bus_device(ctx, node_id, device_address, line)
        )
        sensors_enabled = include_sensors and sensors_supported

        async def _execute(programmer: Any) -> GiraDaliBusLine:
            return await scan_gira_dali(
                programmer, line=line, include_sensors=sensors_enabled
            )

        scan = _run_bus_op(
            ctx,
            device,
            text=S.SIEMENS_DALI_SCAN_BUS,
            timeout=timeout,
            writes=False,
            execute=_execute,
        )

        def _sync() -> tuple[int, dict[int, str], dict[int, str], dict[int, str]]:
            current = ctx.api.project.find_device_by_node_id(device.node_id)
            if current is None:
                raise ToolError(f"Device {device.node_id} disappeared")
            count = sync_bus_to_project(
                ctx.api.project,
                current,
                scan,
                label=S.GIRA_DALI_SYNC_LABEL,
            )
            e_names, g_names, s_names = _read_line_names(current, line)
            return count, e_names, g_names, s_names

        updated, ecg_names, group_names, sensor_names = ctx.run_locked(_sync)
        payload = _line_data_dict(
            device.node_id,
            device.individual_address or "",
            scan,
            ecg_names=ecg_names,
            group_names=group_names,
            sensor_names=sensor_names,
        )
        payload["updated_parameters"] = updated
        return payload

    @tool("destructive", open_world=True)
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

        res = _run_bus_op(
            ctx,
            device,
            text=S.GIRA_DALI_IDENTIFY,
            timeout=timeout,
            writes=True,
            execute=_execute,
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

    @tool("destructive", open_world=True)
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

    @tool("destructive", open_world=True)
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

    @tool("destructive", open_world=True)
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
        values in ``0..255`` to write and read back.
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

    @tool("destructive", open_world=True)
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

    @tool("destructive", open_world=True)
    def connection_gira_dali_search(
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        sensors: bool = False,
        partial: bool = True,
        compatibility: bool = False,
        adapt_brightness: bool = False,
        sync_to_project: bool = False,
        timeout: float = 180,
    ) -> dict[str, Any]:
        """Discover DALI ECGs (or DALI-2 control devices when sensors=True) on a live gateway.
        Triggers PID 209 search (partial=True for new devices only, partial=False for full
        re-discovery), rescans the line, and optionally syncs ``IBN.*`` back to the project.
        Select by node_id OR device_address; line is zero-based (0 or 1).
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")

        device, sensors_supported = ctx.run_locked(
            lambda: _prepare_bus_device(
                ctx,
                node_id,
                device_address,
                line,
                require_sensors=sensors,
            )
        )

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
                    compatibility=compatibility,
                    adapt_brightness=adapt_brightness,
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
            timeout=timeout,
            writes=True,
            execute=_execute,
        )

        def _after_search() -> tuple[
            int | None, dict[int, str], dict[int, str], dict[int, str]
        ]:
            current = ctx.api.project.find_device_by_node_id(device.node_id)
            if current is None:
                if sync_to_project:
                    raise ToolError(f"Device {device.node_id} disappeared")
                return None, {}, {}, {}
            updated_params: int | None = None
            if sync_to_project:
                updated_params = sync_bus_to_project(
                    ctx.api.project,
                    current,
                    scan,
                    label=S.GIRA_DALI_SYNC_LABEL,
                )
            e_names, g_names, s_names = _read_line_names(current, line)
            return updated_params, e_names, g_names, s_names

        updated_params, ecg_names, group_names, sensor_names = ctx.run_locked(
            _after_search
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
            "state": int(search_res.state),
        }
        if updated_params is not None:
            payload["updated_parameters"] = updated_params
        return payload

    @tool("destructive", open_world=True)
    def connection_gira_dali_program(
        mode: Literal["groups", "short_addresses", "all"] = "groups",
        node_id: int | None = None,
        device_address: str | None = None,
        line: int = 0,
        short_address: int | None = None,
        compatibility: bool = False,
        update_project_id: bool = True,
        sync_to_project: bool = True,
        timeout: float = 120,
    ) -> dict[str, Any]:
        """Write saved project DALI assignments to a live Gira/Insta gateway via PID 209.
        ``mode='groups'`` writes group assignments; ``mode='short_addresses'`` writes EVG
        short addresses; ``mode='all'`` writes both. Optionally stamps ``PID 212`` ProjectID
        and syncs the post-programming scan back into the project.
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

        def prepare() -> tuple[Device, bool, GiraDaliProjectLine]:
            dev, sensors_sup = _prepare_bus_device(ctx, node_id, device_address, line)
            proj_line = read_project_line(dev, line)
            if proj_line is None:
                raise ToolError(
                    "Device application has no readable Gira IBN parameters"
                )
            return dev, sensors_sup, proj_line

        device, sensors_supported, project_line = ctx.run_locked(prepare)
        project_id = generate_project_id() if update_project_id else None

        async def _execute(programmer: Any) -> GiraDaliBusLine:
            if mode == "groups":
                return await program_group_assignments(
                    programmer,
                    project_line.groups_raw,
                    line=line,
                    project_id=project_id,
                    short_address=short_address,
                    include_sensors=sensors_supported,
                    timeout=timeout,
                )
            groups_raw = project_line.groups_raw if mode == "all" else None
            return await program_short_addresses(
                programmer,
                project_line.long_addresses_raw,
                line=line,
                groups_raw=groups_raw,
                project_id=project_id,
                compatibility=compatibility,
                include_sensors=sensors_supported,
                timeout=timeout,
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
            timeout=timeout,
            writes=True,
            execute=_execute,
        )

        def _after_program() -> tuple[
            int | None,
            dict[str, Any] | None,
            dict[int, str],
            dict[int, str],
            dict[int, str],
        ]:
            current = ctx.api.project.find_device_by_node_id(device.node_id)
            if current is None:
                raise ToolError(f"Device {device.node_id} disappeared")
            updated_params: int | None = None
            if sync_to_project:
                updated_params = sync_bus_to_project(
                    ctx.api.project,
                    current,
                    scan,
                    label=S.GIRA_DALI_SYNC_LABEL,
                )
            cur_line = read_project_line(current, line)
            diff = (
                _diff_dict(compare_bus_with_project(scan, cur_line))
                if cur_line is not None
                else None
            )
            e_names, g_names, s_names = _read_line_names(current, line)
            return updated_params, diff, e_names, g_names, s_names

        updated_params, diff, ecg_names, group_names, sensor_names = ctx.run_locked(
            _after_program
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
        if diff is not None:
            payload["diff"] = diff
        return payload

    @tool("destructive", open_world=True)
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

        device, sensors_supported = ctx.run_locked(
            lambda: _prepare_bus_device(
                ctx,
                node_id,
                device_address,
                line,
                require_sensors=target == "control_devices",
            )
        )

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
        scan = _run_bus_op(
            ctx,
            device,
            text=text,
            timeout=timeout,
            writes=True,
            execute=_execute,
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
