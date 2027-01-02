"""Commissioning of Gira / Insta DALI gateways, as the DALI (Gira) tab and the MCP tools do it."""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from xknxeditor.app.gira_dali import (
    GiraProgrammed,
    program_groups,
    read_line_config,
    sync_bus_to_project,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.dali.gira import (
    GiraDaliBusLine,
    GiraDaliProjectLine,
    GiraSearchResult,
    delete_group_assignments,
    generate_project_id,
    line_count,
    program_short_addresses,
    reset_control_devices,
    reset_evgs,
    scan_gira_dali,
    search_control_devices,
    search_evgs,
    supports_dali2_sensors,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.identifying import Identifies
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.download import DeviceProgrammer

Action = Literal[
    "scan",
    "search_new",
    "search_full",
    "search_sensors_new",
    "search_sensors_full",
    "program_groups",
    "program_short_addresses",
    "delete_groups",
    "reset_evgs",
    "reset_sensors",
]
# Project generation, node id, application id and individual address.
Target = tuple[int, int, str, str]

_SENSOR_ACTIONS = ("search_sensors_new", "search_sensors_full", "reset_sensors")
# These leave the lamps and sensors their short addresses.
_KEEP_ADDRESSES = ("scan", "program_groups", "delete_groups")


def target_of(project: ProjectService, device: Device) -> Target:
    """What an operation on ``device`` is bound to."""
    return (
        project.generation,
        device.node_id,
        device.app.id if device.app else "",
        device.individual_address,
    )


@dataclass(frozen=True)
class GuardedOperation[T]:
    """An operation bound to its project and device while the connection is set up."""

    project: ProjectService
    target: Target
    execute: Callable[[DeviceProgrammer], Awaitable[T]]
    identifies: Identifies | None = None

    def device(self) -> Device | None:
        """The device as it is now. None when it was changed, or when another project is open,
        where its node id stands for another device."""
        device = self.project.find_device_by_node_id(self.target[1])
        if device is None or target_of(self.project, device) != self.target:
            return None
        return device

    def validate_device(self, device: Device) -> None:
        if self.device() is None or target_of(self.project, device) != self.target:
            raise ValueError(S.DEVICE_CHANGED)

    async def __call__(self, programmer: DeviceProgrammer) -> T:
        return await self.execute(programmer)


@dataclass(frozen=True)
class Result:
    """The scan after an operation, and the versions in ``LampNumbers`` it is good for."""

    scan: GiraDaliBusLine
    # Of the short addresses.
    version: int
    # Of the groups.
    tables: int
    # What a search found. Its numbers are None when the gateway did not tell them.
    search: GiraSearchResult | None


@dataclass(frozen=True, kw_only=True)
class Operation(GuardedOperation[Result]):
    """One step of the commissioning of a DALI line, its arguments checked."""

    action: Action
    line: int
    # What of the project the gateway gets, None when nothing.
    programmed: GiraProgrammed | None

    @property
    def writes(self) -> bool:
        return self.action != "scan"

    @property
    def text(self) -> str:
        """What the user started."""
        return {
            "scan": S.SIEMENS_DALI_SCAN_BUS,
            "search_new": S.GIRA_DALI_SEARCH_NEW,
            "search_full": S.GIRA_DALI_SEARCH_FULL,
            "search_sensors_new": S.GIRA_DALI_SEARCH_SENSORS_NEW,
            "search_sensors_full": S.GIRA_DALI_SEARCH_SENSORS_FULL,
            "program_groups": S.DALI_PROGRAM_GROUPS,
            "program_short_addresses": S.GIRA_DALI_PROGRAM_SHORT_ADDRESSES,
            "delete_groups": S.GIRA_DALI_DELETE_GROUPS,
            "reset_evgs": S.GIRA_DALI_RESET_EVGS,
            "reset_sensors": S.GIRA_DALI_RESET_SENSORS,
        }[self.action].removesuffix("…")


def check_line(device: Device, line: int) -> None:
    """Raise ValueError when ``device`` is no gateway with the DALI line ``line``."""
    total = line_count(device.app.id if device.app else None)
    if total == 0:
        raise ValueError(
            f"Device {device.individual_address or device.node_id} is not a supported Gira/Insta DALI gateway"
        )
    if line < 0 or line >= total:
        raise ValueError(f"Gira DALI line must be in 0..{total - 1}, got {line}")


def check_gateway(device: Device, line: int, *, require_sensors: bool = False) -> bool:
    """Raise ValueError when the DALI line of ``device`` cannot be reached, or has no sensors
    when they are required. Returns whether the gateway supports sensors."""
    if not device.individual_address:
        raise ValueError("Device has no individual address")
    check_line(device, line)
    sensors_supported = supports_dali2_sensors(device.app.id if device.app else None)
    if require_sensors and not sensors_supported:
        raise ValueError("Device application does not support DALI-2 control devices")
    return sensors_supported


def prepare_operation(
    project: ProjectService,
    device: Device,
    action: Action,
    *,
    line: int,
    project_line: GiraDaliProjectLine | None = None,
    groups: bool = True,
    short_address: int | None = None,
    update_project_id: bool = True,
    compatibility: bool | None = None,
    adapt_brightness: bool | None = None,
    include_sensors: bool = True,
    timeout: float | None = None,
) -> Operation:
    """Check ``action`` on the DALI line ``line`` of ``device`` before queuing or connecting.

    Programming writes ``project_line``: the groups, only of the ECG at ``short_address`` when
    given, or the short addresses, with the ``groups`` or without. ``compatibility`` and
    ``adapt_brightness`` are for the ECGs found or given short addresses, None as set for the
    line in the project. ``timeout``: how long the gateway may take for the command, None for
    the usual time."""
    sensors = (
        check_gateway(device, line, require_sensors=action in _SENSOR_ACTIONS)
        and include_sensors
    )
    config = read_line_config(device, line)
    compatible = config.compatibility_mode if compatibility is None else compatibility
    adapt = config.adapt_brightness if adapt_brightness is None else adapt_brightness
    lamps = project.dali_lamps
    node_id = device.node_id
    project_id = generate_project_id() if update_project_id else None
    programmed: GiraProgrammed | None = None
    if action in ("program_groups", "program_short_addresses"):
        if project_line is None:
            raise ValueError(S.GIRA_DALI_ERR_NO_IBN_PARAMS)
        programmed = GiraProgrammed(
            project_line,
            addresses=action == "program_short_addresses",
            groups=groups,
            short_address=short_address,
        )
    if timeout is None:
        timeout = (
            180.0
            if action.startswith("search")
            else 60.0
            if action in ("program_groups", "delete_groups")
            else 120.0
        )

    async def command(
        programmer: DeviceProgrammer,
    ) -> GiraDaliBusLine | GiraSearchResult | None:
        match action:
            case "scan":
                pass
            case "search_new" | "search_full":
                return await search_evgs(
                    programmer,
                    line=line,
                    partial=action == "search_new",
                    compatibility=compatible,
                    adapt_brightness=adapt,
                    timeout=timeout,
                )
            case "search_sensors_new" | "search_sensors_full":
                return await search_control_devices(
                    programmer,
                    line=line,
                    partial=action == "search_sensors_new",
                    timeout=timeout,
                )
            case "program_groups":
                assert programmed is not None
                return await program_groups(
                    programmer,
                    programmed.line,
                    project_id=project_id,
                    short_address=short_address,
                    include_sensors=sensors,
                    timeout=timeout,
                    on_write=functools.partial(lamps.tables_written, node_id, line),
                )
            case "program_short_addresses":
                assert programmed is not None
                return await program_short_addresses(
                    programmer,
                    programmed.line.long_addresses_raw,
                    line=line,
                    groups_raw=programmed.line.groups_raw if groups else None,
                    project_id=project_id,
                    compatibility=compatible,
                    include_sensors=sensors,
                    timeout=timeout,
                )
            case "delete_groups":
                await delete_group_assignments(programmer, line=line, timeout=timeout)
            case "reset_evgs":
                await reset_evgs(programmer, line=line, timeout=timeout)
            case "reset_sensors":
                await reset_control_devices(programmer, line=line, timeout=timeout)
        return None

    run: Callable[
        [DeviceProgrammer], Awaitable[GiraDaliBusLine | GiraSearchResult | None]
    ] = command
    if action == "program_groups":
        # The groups are written by short address.
        run = lamps.expecting(node_id, line, lamps.version(node_id, line), command)
    elif action == "delete_groups":
        run = lamps.writing_tables(node_id, line, command)

    async def execute(programmer: DeviceProgrammer) -> Result:
        version = (
            lamps.version(node_id, line)
            if action in _KEEP_ADDRESSES
            else lamps.changed(node_id, line)
        )
        done = await run(programmer)
        # Nothing else writes the groups while this runs.
        tables = lamps.tables_version(node_id, line)
        return Result(
            scan=done
            if isinstance(done, GiraDaliBusLine)
            else await scan_gira_dali(programmer, line=line, include_sensors=sensors),
            version=version,
            tables=tables,
            search=done if isinstance(done, GiraSearchResult) else None,
        )

    return Operation(
        project,
        target_of(project, device),
        execute,
        action=action,
        line=line,
        programmed=programmed,
    )


def save_programmed(
    operation: Operation, result: Result
) -> tuple[int, tuple[int, ...]] | None:
    """Save what programming read back, as :func:`~xknxeditor.app.gira_dali.sync_bus_to_project`
    does and returns. None, with nothing saved, when the device was changed or another project
    opened since, or when the lamps may have other short addresses by now."""
    device = operation.device()
    lamps = operation.project.dali_lamps
    if (
        device is None
        or lamps.version(device.node_id, operation.line) != result.version
    ):
        return None
    return sync_bus_to_project(
        operation.project,
        device,
        result.scan,
        label=S.GIRA_DALI_SYNC_LABEL,
        programmed=operation.programmed,
    )
