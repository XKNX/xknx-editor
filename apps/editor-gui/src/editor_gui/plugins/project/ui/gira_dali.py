"""Bus scan, live control/test, offline project editing, and commissioning tab for Gira / Insta DALI gateways."""

from __future__ import annotations

import functools
import threading
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.gira_gateway import GiraGatewayPanel
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, radio_button
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.flow import button_width, same_line_if_fits, text_width
from editor_gui.widgets.number_field import (
    number_field,
    number_in_progress,
    range_text,
)
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.tree import collapsing_header, tree_node
from xknxeditor.app.canceled_operation import gira_lock_hint
from xknxeditor.app.device import Device
from xknxeditor.app.gira_dali import (
    GiraConfiguredGroup,
    GiraConfiguredSingleDevice,
    GiraGroupScope,
    GiraIdentification,
    GiraIdentified,
    GiraLineConfig,
    GiraProgrammed,
    assign_single_device_sa,
    device_type_label,
    ecg_colour_capabilities,
    edit_ecg_groups,
    edit_group_members,
    format_group_labels,
    gira_identifies,
    group_scope_label,
    instance_type_label,
    move_or_swap_project_ecg,
    parse_group_list,
    program_groups,
    read_ecg_names,
    read_line_config,
    read_project_line,
    read_sensor_names,
    remove_project_ecg,
    resolve_ecg_name_refs,
    resolve_sensor_name_refs,
    save_ecg_name,
    save_sensor_name,
    set_identifying,
    single_device_type_label,
    sync_bus_to_project,
)
from xknxeditor.app.identifying import IdentifyingOperation
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.dali.gira import (
    GiraChannelState,
    GiraChannelType,
    GiraColourType,
    GiraDaliBusLine,
    GiraDaliControlDevice,
    GiraDaliEcg,
    GiraDaliLineDiff,
    GiraDaliProjectLine,
    GiraDimmDirection,
    GiraEvgColour,
    GiraEvgColourTemp,
    GiraEvgLiveState,
    GiraSearchResult,
    activate_scene,
    compare_bus_with_project,
    delete_group_assignments,
    dimm_channel,
    generate_project_id,
    learn_scene,
    line_count,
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
)
from xknxeditor.dali.profiles import is_gira_gateway
from xknxeditor.download import DeviceProgrammer

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService

# Queues an operation; returns its entry in the queue, which tells how it ended.
GiraDaliRunner = Callable[
    [
        Device,
        Callable[[DeviceProgrammer], Awaitable[object]],
        str,
        Callable[[], None],
        bool,
    ],
    QueueItem | None,
]


@dataclass(frozen=True, slots=True)
class _CachedLineMeta:
    """Decoded project metadata for one line at a specific project revision."""

    project_line: GiraDaliProjectLine | None
    line_config: GiraLineConfig
    ecg_names: dict[int, str]
    sensor_names: dict[int, str]
    group_names: dict[int, str]
    has_ecg_name_params: bool
    has_sensor_name_params: bool
    error: str


@dataclass
class _DeviceUi:
    """Per-device panel state (keyed by ``(node_id, app_id, individual_address)``)."""

    line: int = 0
    scans: dict[int, GiraDaliBusLine] = field(
        default_factory=dict[int, GiraDaliBusLine]
    )
    # The version of the lamps' numbers (``LampNumbers``) each scan was made for, by line.
    scan_versions: dict[int, int] = field(default_factory=dict[int, int])
    # The version of the gateway's groups (``LampNumbers``) each scan was made for, by line.
    scan_tables: dict[int, int] = field(default_factory=dict[int, int])
    live_states: dict[tuple[int, int], GiraEvgLiveState] = field(
        default_factory=dict[tuple[int, int], GiraEvgLiveState]
    )
    colour_temps: dict[tuple[int, int], GiraEvgColourTemp] = field(
        default_factory=dict[tuple[int, int], GiraEvgColourTemp]
    )
    colours: dict[tuple[int, int], GiraEvgColour] = field(
        default_factory=dict[tuple[int, int], GiraEvgColour]
    )
    channel_states: dict[tuple[int, GiraChannelType, int], GiraChannelState] = field(
        default_factory=dict[tuple[int, GiraChannelType, int], GiraChannelState]
    )
    meta_cache: dict[int, tuple[tuple[int, int, int], _CachedLineMeta]] = field(
        default_factory=dict[int, tuple[tuple[int, int, int], _CachedLineMeta]]
    )
    busy: str = ""
    run: int = 0
    # The queue's entry of the last operation, until its outcome was taken over.
    operation: QueueItem | None = None
    error: str = ""
    # The line whose last search ended without the gateway telling how much it found.
    uncounted_search: int | None = None
    # The numbers that choose what an action reaches are None while what is typed is no number in
    # the range, which ``typed_numbers`` keeps then; no action starts.
    selected_sa: int | None = 0
    target_sa: int | None = 0
    name_input: str = ""
    groups_input: str = ""
    synced_groups: tuple[int, ...] = ()
    synced_name: str = ""
    synced_sa: tuple[int, int | None] | None = None
    brightness: int = 254
    kelvin: int = 3000
    rgbw: tuple[int, int, int, int] = (255, 255, 255, 0)
    colour_is_rgbw: bool = True
    scene: int | None = 1
    selected_group: int | None = 1
    selected_single: int | None = 1
    selected_sensor_sa: int | None = 0
    typed_numbers: dict[str, str] = field(default_factory=dict[str, str])
    sensor_name_input: str = ""
    synced_sensor_name: str = ""
    synced_sensor_sa: tuple[int, int | None] | None = None
    auto_blink: bool = False
    # Whether the number is being typed, so that nothing starts by itself for a part of it.
    typing_sa: bool = False
    blinking_sa: tuple[int, int] | None = None
    auto_identify_sensor: bool = False
    typing_sensor_sa: bool = False
    identifying_sensor_sa: tuple[int, int] | None = None
    compat_mode: bool = False
    adapt_brightness: bool = True
    allow_multi_groups: bool = False
    config_initialized_line: int | None = None
    pending_confirm: str = ""
    # A scan to save in the project, with its version and what was programmed before it.
    pending_auto_sync: tuple[GiraDaliBusLine, int, GiraProgrammed] | None = None
    # What was changed here in the project goes into the gateway with a download.
    needs_download: bool = False
    # The gateway tells other types than the project, as of this number of its downloads.
    types_differ: int | None = None


def _live_status_text(state: GiraEvgLiveState) -> tuple[str, str]:
    """Return ``(label, theme_tone)`` for an EVG's live flags."""
    if state.state_error:
        return M.LOAD_STATE_ERROR, "error"
    if not state.state_complete:
        return "-", "muted"
    faults: list[str] = []
    if state.missing_short_address:
        faults.append(S.GIRA_DALI_FAULT_MISSING)
    if state.gear_failure:
        faults.append(S.GIRA_DALI_FAULT_GEAR)
    if state.lamp_failure:
        faults.append(S.GIRA_DALI_FAULT_LAMP)
    if faults:
        return ", ".join(faults), "error"
    if state.lamp_on:
        return S.GIRA_DALI_LAMP_ON, "success"
    return S.E64_OFF, "muted"


def live_status_details(state: GiraEvgLiveState) -> str:
    """Return a concise summary of all 8 EVG status bits for tooltips and status lines."""
    if state.state_error:
        return M.LOAD_STATE_ERROR
    if not state.state_complete:
        return "-"
    flags: list[str] = []
    if state.missing_short_address:
        flags.append(S.GIRA_DALI_FAULT_MISSING)
    if state.gear_failure:
        flags.append(S.GIRA_DALI_FAULT_GEAR)
    if state.lamp_failure:
        flags.append(S.GIRA_DALI_FAULT_LAMP)
    if state.lamp_on:
        flags.append(S.GIRA_DALI_LAMP_ON)
    else:
        flags.append(S.E64_OFF)
    if state.limit_error:
        flags.append(S.GIRA_DALI_FLAG_LIMIT_ERROR)
    if state.fade_running:
        flags.append(S.GIRA_DALI_FLAG_FADE_RUNNING)
    if state.reset_state:
        flags.append(S.GIRA_DALI_FLAG_RESET_STATE)
    if state.power_cycle_seen:
        flags.append(S.GIRA_DALI_FLAG_POWER_CYCLE)
    return ", ".join(flags)


def _diff_status_label(status: str | None) -> tuple[str, str]:
    if status is None:
        return S.GIRA_DALI_STATUS_MATCH, "success"
    if status == "only_on_bus":
        return S.GIRA_DALI_STATUS_ONLY_BUS, "warning"
    if status == "only_in_project":
        return S.GIRA_DALI_STATUS_ONLY_PROJECT, "warning"
    if status == "changed":
        return S.GIRA_DALI_STATUS_CHANGED, "warning"
    return "-", "muted"


def _confirm_message(action: str) -> str:
    return {
        "search_new": S.GIRA_DALI_CONFIRM_SEARCH_NEW,
        "search_full": S.GIRA_DALI_CONFIRM_SEARCH_FULL,
        "program_groups": S.GIRA_DALI_CONFIRM_PROGRAM_GROUPS,
        "program_short_addresses": S.GIRA_DALI_CONFIRM_PROGRAM_ADDRESSES,
        "delete_groups": S.GIRA_DALI_CONFIRM_DELETE_GROUPS,
        "reset_evgs": S.GIRA_DALI_CONFIRM_RESET_EVGS,
        "search_sensors_full": S.GIRA_DALI_CONFIRM_SEARCH_SENSORS_FULL,
        "reset_sensors": S.GIRA_DALI_CONFIRM_RESET_SENSORS,
    }.get(action, "")


def _identifying(
    kind: GiraIdentification, line: int, short_address: int, start: bool
) -> IdentifyingOperation[DeviceProgrammer, None]:
    """What a button to start or stop an identification sends."""
    what: GiraIdentified = (kind, line, short_address)
    return IdentifyingOperation(
        lambda programmer: set_identifying(programmer, what, start),
        gira_identifies(start=(what,)) if start else gira_identifies(stop=(what,)),
    )


# Stands for a number that is not valid: no gateway has it, and what would use it is disabled.
_NO_NUMBER = -1


def _name_of(names: dict[int, str], number: int | None) -> str:
    return "" if number is None else names.get(number, "")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _single_device_scope(device_type: int) -> GiraGroupScope | None:
    if device_type == 6:
        return GiraGroupScope.TW
    if device_type == 7:
        return GiraGroupScope.RGB
    if device_type == 8:
        return GiraGroupScope.RGBW
    if device_type == 254:
        return None
    return GiraGroupScope.DIM


@dataclass
class GiraDaliPanel:
    """Stateful ``DALI (Gira)`` device-editor tab body."""

    _run: GiraDaliRunner
    _project: ProjectService
    _project_generation: int | None = None
    _ui: dict[tuple[int, str, str], _DeviceUi] = field(
        default_factory=dict[tuple[int, str, str], _DeviceUi]
    )
    _rendered_keys: set[tuple[int, str, str]] = field(
        default_factory=set[tuple[int, str, str]]
    )
    _lock: threading.RLock = field(default_factory=threading.RLock)
    _gira_gateway: GiraGatewayPanel | None = None

    def _forget_other_project(self) -> None:
        """Drop what belongs to a project that is not open any more."""
        generation = self._project.generation
        with self._lock:
            if generation != self._project_generation:
                if self._project_generation is not None:
                    self._ui.clear()
                    self._rendered_keys.clear()
                self._project_generation = generation

    @staticmethod
    def _device_key(device: Device) -> tuple[int, str, str]:
        return (
            device.node_id,
            device.app.id if device.app else "",
            device.individual_address,
        )

    def _key(self, device: Device) -> tuple[int, str, str]:
        self._forget_other_project()
        return self._device_key(device)

    def _state(self, device: Device) -> _DeviceUi:
        key = self._key(device)
        with self._lock:
            return self._ui.setdefault(key, _DeviceUi())

    def end_frame(self, *, connected: bool) -> None:
        """Stop auto-blink / auto-identify on devices whose Gira DALI tab did not render this frame."""
        # The same node id is another device in another project.
        self._forget_other_project()
        to_stop: list[
            tuple[Device, tuple[int, int] | None, tuple[int, int] | None]
        ] = []
        with self._lock:
            rendered = set(self._rendered_keys)
            self._rendered_keys.clear()
            for key, state in self._ui.items():
                if key in rendered:
                    continue
                state.auto_blink = False
                state.auto_identify_sensor = False
                blink = state.blinking_sa
                ident = state.identifying_sensor_sa
                if blink is None and ident is None:
                    continue
                dev = self._project.find_device_by_node_id(key[0])
                reachable = (
                    connected
                    and dev is not None
                    and bool(dev.individual_address)
                    # With another address the telegram would reach another device.
                    and self._device_key(dev) == key
                )
                if reachable and state.busy:
                    # Wait for the in-flight bus call to end; next frame will stop cleanly.
                    continue
                state.blinking_sa = None
                state.identifying_sensor_sa = None
                if reachable and dev is not None:
                    to_stop.append((dev, blink, ident))

        for dev, blink, ident in to_stop:
            stop: list[GiraIdentified] = []
            if blink is not None:
                stop.append(("ecg", *blink))
            if ident is not None:
                stop.append(("sensor", *ident))
            self._identify(dev, M.DALI_STOP, stop=stop)

    def _identify(
        self,
        device: Device,
        label: str,
        *,
        stop: Sequence[GiraIdentified] = (),
        start: GiraIdentified | None = None,
    ) -> None:
        """Stop the identifications ``stop``, then begin ``start``."""

        async def _op(programmer: DeviceProgrammer) -> None:
            for what in stop:
                await set_identifying(programmer, what, False)
            if start is not None:
                await set_identifying(programmer, start, True)

        identifies = gira_identifies(start=() if start is None else (start,), stop=stop)
        self._start(
            device,
            label,
            label,
            IdentifyingOperation(_op, identifies),
            writes=True,
        )

    def _start(
        self,
        device: Device,
        label: str,
        text: str,
        op: Callable[[DeviceProgrammer], Awaitable[object]],
        *,
        writes: bool = False,
        finish: Callable[[], None] | None = None,
    ) -> None:
        """Queue ``op``. ``finish`` is called on the GUI thread once it has ended."""
        state = self._state(device)
        with self._lock:
            if state.busy:
                return
            state.busy = label
            state.error = ""
            state.uncounted_search = None
            state.operation = None
            state.run += 1
            run = state.run
        wrapped = self._wrap(state, op)
        if isinstance(op, IdentifyingOperation):
            wrapped = IdentifyingOperation(wrapped, op.identifies)
        operation = self._run(
            device,
            wrapped,
            text,
            functools.partial(self._ended, state, run, finish),
            writes,
        )
        with self._lock:
            state.operation = operation

    def _ended(
        self, state: _DeviceUi, run: int, finish: Callable[[], None] | None = None
    ) -> None:
        with self._lock:
            if state.run == run:
                state.busy = ""
        if finish is not None:
            finish()

    def _take_outcome(self, state: _DeviceUi) -> None:
        """Show why the last operation did not finish, also when it never reached the gateway:
        refused, canceled while it waited, or no connection to the device."""
        with self._lock:
            operation = state.operation
            if operation is None or state.busy:
                return
            state.operation = None
            if operation.state is OperationState.CANCELED:
                # What the interrupted exchange raised is only the cancellation.
                state.error = operation.message or M.OPERATION_CANCELED
            elif operation.state is OperationState.FAILED and not state.error:
                state.error = operation.message or M.OPERATION_FAILED

    def _wrap(
        self,
        state: _DeviceUi,
        op: Callable[[DeviceProgrammer], Awaitable[object]],
    ) -> Callable[[DeviceProgrammer], Awaitable[object]]:
        async def _guarded(programmer: DeviceProgrammer) -> object:
            try:
                return await op(programmer)
            except Exception as exc:
                text = str(exc) or type(exc).__name__
                if hint := gira_lock_hint(exc):
                    text = f"{text} {hint}"
                with self._lock:
                    state.error = text
                raise

        return _guarded

    def _scan_bus(self, device: Device, line: int) -> None:
        app_id = device.app.id if device.app else None
        sensors = supports_dali2_sensors(app_id)
        state = self._state(device)
        lamps = self._project.dali_lamps

        async def _op(programmer: DeviceProgrammer) -> GiraDaliBusLine:
            version = lamps.version(device.node_id, line)
            tables = lamps.tables_version(device.node_id, line)
            scan = await scan_gira_dali(programmer, line=line, include_sensors=sensors)
            self._store_scan(state, line, scan, version, tables)
            return scan

        self._start(
            device,
            M.SIEMENS_DALI_SCAN_BUS,
            M.SIEMENS_DALI_SCAN_BUS,
            _op,
            writes=False,
        )

    def _outdated(self, device: Device, state: _DeviceUi, line: int) -> bool:
        """Whether the lamps may have other short addresses than the line's scan says: a search
        was started over MCP, or one did not finish."""
        return line in state.scans and state.scan_versions.get(
            line, 0
        ) != self._project.dali_lamps.version(device.node_id, line)

    def _other_groups(self, device: Device, state: _DeviceUi, line: int) -> bool:
        """Whether the gateway may have other groups than the line's scan says: they were
        programmed or deleted over MCP, or a download wrote them."""
        return line in state.scans and state.scan_tables.get(
            line, 0
        ) != self._project.dali_lamps.tables_version(device.node_id, line)

    def _store_scan(
        self,
        state: _DeviceUi,
        line: int,
        scan: GiraDaliBusLine,
        version: int,
        tables: int,
    ) -> None:
        with self._lock:
            state.scans[line] = scan
            state.scan_versions[line] = version
            state.scan_tables[line] = tables
            state.live_states = {
                key: val for key, val in state.live_states.items() if key[0] != line
            }
            state.colour_temps = {
                key: val for key, val in state.colour_temps.items() if key[0] != line
            }
            state.colours = {
                key: val for key, val in state.colours.items() if key[0] != line
            }
            state.channel_states = {
                key: val for key, val in state.channel_states.items() if key[0] != line
            }

    def _read_live_states(
        self,
        device: Device,
        line: int,
        short_addresses: tuple[int, ...],
    ) -> None:
        state = self._state(device)

        async def _op(programmer: DeviceProgrammer) -> list[GiraEvgLiveState]:
            results = await read_line_evg_live_states(
                programmer,
                line=line,
                short_addresses=short_addresses,
                include_brightness=True,
            )
            with self._lock:
                for row in results:
                    state.live_states[(line, row.short_address)] = row
            return results

        self._start(
            device,
            S.GIRA_DALI_READ_LIVE_STATE,
            S.GIRA_DALI_READ_LIVE_STATE,
            _op,
            writes=False,
        )

    def _read_single_live_state(
        self, device: Device, line: int, short_address: int
    ) -> None:
        state = self._state(device)

        async def _op(programmer: DeviceProgrammer) -> GiraEvgLiveState:
            res = await read_evg_live_state(
                programmer,
                line=line,
                short_address=short_address,
                include_brightness=True,
            )
            with self._lock:
                state.live_states[(line, res.short_address)] = res
            return res

        self._start(device, M.E64_STATUS, M.E64_STATUS, _op, writes=False)

    def _read_colour_temp(self, device: Device, line: int, short_address: int) -> None:
        state = self._state(device)

        async def _op(programmer: DeviceProgrammer) -> GiraEvgColourTemp:
            res = await read_evg_colour_temp(programmer, short_address, line=line)
            with self._lock:
                state.colour_temps[(line, short_address)] = res
            return res

        self._start(
            device,
            M.E64_COLOR_TEMPERATURE,
            M.E64_COLOR_TEMPERATURE,
            _op,
            writes=False,
        )

    def _set_colour_temp(
        self,
        device: Device,
        line: int,
        short_address: int,
        kelvin: int,
        brightness: int,
    ) -> None:
        async def _op(programmer: DeviceProgrammer) -> None:
            await set_evg_colour_temp(
                programmer, short_address, kelvin, brightness, line=line
            )

        self._start(
            device,
            M.E64_COLOR_TEMPERATURE,
            M.E64_COLOR_TEMPERATURE,
            _op,
            writes=True,
        )

    def _read_colour(
        self,
        device: Device,
        line: int,
        short_address: int,
        *,
        colour_type: GiraColourType = GiraColourType.RGBW,
    ) -> None:
        state = self._state(device)

        async def _op(programmer: DeviceProgrammer) -> GiraEvgColour:
            res = await read_evg_colour(
                programmer, short_address, colour_type=colour_type, line=line
            )
            with self._lock:
                state.colours[(line, short_address)] = res
            return res

        self._start(device, M.E64_COLOR, M.E64_COLOR, _op, writes=False)

    def _set_colour(
        self,
        device: Device,
        line: int,
        short_address: int,
        rgbw: tuple[int, int, int, int],
        brightness: int,
        *,
        colour_type: GiraColourType = GiraColourType.RGBW,
    ) -> None:
        red, green, blue, white = rgbw

        async def _op(programmer: DeviceProgrammer) -> None:
            await set_evg_colour(
                programmer,
                short_address,
                red,
                green,
                blue,
                white if colour_type == GiraColourType.RGBW else 0,
                brightness,
                colour_type=colour_type,
                line=line,
            )

        self._start(device, M.E64_COLOR, M.E64_COLOR, _op, writes=True)

    def _merge_channel_state(
        self,
        state: _DeviceUi,
        line: int,
        channel_type: GiraChannelType,
        channel_no: int,
        fresh: GiraChannelState,
    ) -> None:
        key = (line, channel_type, channel_no)
        with self._lock:
            prev = state.channel_states.get(key)
            if prev is None:
                state.channel_states[key] = fresh
            else:
                state.channel_states[key] = GiraChannelState(
                    line=line,
                    channel_type=channel_type,
                    channel_no=channel_no,
                    brightness=(
                        fresh.brightness
                        if fresh.brightness is not None
                        else prev.brightness
                    ),
                    kelvin=fresh.kelvin if fresh.kelvin is not None else prev.kelvin,
                    colour=fresh.colour if fresh.colour is not None else prev.colour,
                    colour_type=(
                        fresh.colour_type
                        if fresh.colour_type is not None
                        else prev.colour_type
                    ),
                    complete=fresh.complete,
                    error=fresh.error,
                )

    def _read_channel_brightness(
        self,
        device: Device,
        line: int,
        channel_type: GiraChannelType,
        channel_no: int,
    ) -> None:
        state = self._state(device)

        async def _op(programmer: DeviceProgrammer) -> GiraChannelState:
            res = await read_channel_brightness(
                programmer, channel_type, channel_no, line=line
            )
            self._merge_channel_state(state, line, channel_type, channel_no, res)
            return res

        self._start(device, M.E64_BRIGHTNESS, M.E64_BRIGHTNESS, _op, writes=False)

    def _read_channel_colour_temp(
        self,
        device: Device,
        line: int,
        channel_type: GiraChannelType,
        channel_no: int,
    ) -> None:
        state = self._state(device)

        async def _op(programmer: DeviceProgrammer) -> GiraChannelState:
            res = await read_channel_colour_temp(
                programmer, channel_type, channel_no, line=line
            )
            self._merge_channel_state(state, line, channel_type, channel_no, res)
            return res

        self._start(
            device,
            M.E64_COLOR_TEMPERATURE,
            M.E64_COLOR_TEMPERATURE,
            _op,
            writes=False,
        )

    def _read_channel_colour(
        self,
        device: Device,
        line: int,
        channel_type: GiraChannelType,
        channel_no: int,
        *,
        colour_type: GiraColourType = GiraColourType.RGBW,
    ) -> None:
        state = self._state(device)

        async def _op(programmer: DeviceProgrammer) -> GiraChannelState:
            res = await read_channel_colour(
                programmer,
                channel_type,
                channel_no,
                colour_type=colour_type,
                line=line,
            )
            self._merge_channel_state(state, line, channel_type, channel_no, res)
            return res

        self._start(device, M.E64_COLOR, M.E64_COLOR, _op, writes=False)

    def _sync_auto_blink(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        *,
        can_bus: bool,
        busy: bool,
    ) -> None:
        with self._lock:
            enabled = state.auto_blink
            current = state.blinking_sa
            selected = state.selected_sa
            typing = state.typing_sa
            # Something may have been started since the frame began.
            busy = busy or bool(state.busy)
        if not can_bus:
            # Not started again by itself once there is a connection.
            with self._lock:
                state.blinking_sa = None
                state.auto_blink = False
            return
        if busy:
            return
        if enabled and typing:
            return
        desired = (line, selected) if enabled and selected is not None else None
        if current == desired:
            return
        with self._lock:
            state.blinking_sa = desired

        self._identify(
            device,
            M.DALI_BLINK if desired is not None else M.DALI_STOP,
            stop=() if current is None else (("ecg", *current),),
            start=None if desired is None else ("ecg", *desired),
        )

    def _sync_auto_identify_sensor(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        *,
        can_bus: bool,
        busy: bool,
    ) -> None:
        with self._lock:
            enabled = state.auto_identify_sensor
            current = state.identifying_sensor_sa
            selected = state.selected_sensor_sa
            typing = state.typing_sensor_sa
            busy = busy or bool(state.busy)
        if not can_bus:
            # Not started again by itself once there is a connection.
            with self._lock:
                state.identifying_sensor_sa = None
                state.auto_identify_sensor = False
            return
        if busy:
            return
        if enabled and typing:
            return
        desired = (line, selected) if enabled and selected is not None else None
        if current == desired:
            return
        with self._lock:
            state.identifying_sensor_sa = desired

        self._identify(
            device,
            M.GIRA_DALI_IDENTIFY if desired is not None else M.DALI_STOP,
            stop=() if current is None else (("sensor", *current),),
            start=None if desired is None else ("sensor", *desired),
        )

    def _sync_line(
        self,
        device: Device,
        state: _DeviceUi,
        scan: GiraDaliBusLine,
        *,
        programmed: GiraProgrammed | None = None,
    ) -> None:
        changed, kept_types = sync_bus_to_project(
            self._project,
            device,
            scan,
            label=M.GIRA_DALI_SYNC_LABEL,
            programmed=programmed,
        )
        with self._lock:
            if changed:
                state.needs_download = True
            if kept_types:
                # The gateway gets the types of the ECGs with the download.
                state.types_differ = self._project.dali_lamps.downloads(device.node_id)

    def _run_project_edit(
        self,
        device: Device,
        edit: Callable[[], bool],
        *,
        on_success: Callable[[_DeviceUi], None] | None = None,
    ) -> None:
        state = self._state(device)
        try:
            changed = edit()
        except ValueError as exc:
            with self._lock:
                state.error = str(exc)
            return
        with self._lock:
            state.error = ""
            if on_success is not None:
                on_success(state)
            if changed:
                state.needs_download = True

    def _apply_ecg_name(
        self,
        device: Device,
        line: int,
        short_address: int,
        name: str,
    ) -> None:
        self._run_project_edit(
            device,
            lambda: bool(
                save_ecg_name(
                    self._project,
                    device,
                    line,
                    short_address,
                    name,
                    label=M.GIRA_DALI_EDIT_LABEL,
                )
            ),
            on_success=lambda st: setattr(st, "synced_sa", None),
        )

    def _apply_sensor_name(
        self,
        device: Device,
        line: int,
        short_address: int,
        name: str,
    ) -> None:
        self._run_project_edit(
            device,
            lambda: bool(
                save_sensor_name(
                    self._project,
                    device,
                    line,
                    short_address,
                    name,
                    label=M.GIRA_DALI_EDIT_LABEL,
                )
            ),
            on_success=lambda st: setattr(st, "synced_sensor_sa", None),
        )

    def _apply_ecg_groups(
        self,
        device: Device,
        project_line: GiraDaliProjectLine,
        short_address: int,
        groups_text: str,
    ) -> None:
        state = self._state(device)
        with self._lock:
            allow_multi = state.allow_multi_groups

        def _edit() -> bool:
            groups = parse_group_list(groups_text)
            updated = edit_ecg_groups(
                self._project,
                device,
                project_line.line,
                short_address,
                groups,
                allow_multiple_groups=allow_multi,
                label=M.GIRA_DALI_EDIT_LABEL,
            )
            return updated != project_line

        self._run_project_edit(
            device, _edit, on_success=lambda st: setattr(st, "synced_sa", None)
        )

    def _assign_ecg_to_group(
        self,
        device: Device,
        project_line: GiraDaliProjectLine,
        ecg: GiraDaliEcg,
        group_config: GiraConfiguredGroup,
        *,
        allow_multiple_groups: bool,
    ) -> None:
        current_members = project_line.groups.get(group_config.group_no, ())
        if ecg.short_address in current_members:
            with self._lock:
                self._state(device).error = ""
            return

        def _edit() -> bool:
            new_members = (*current_members, ecg.short_address)
            updated = edit_group_members(
                self._project,
                device,
                project_line.line,
                group_config.group_no,
                new_members,
                allow_multiple_groups=allow_multiple_groups,
                label=M.GIRA_DALI_EDIT_LABEL,
            )
            return updated != project_line

        self._run_project_edit(
            device, _edit, on_success=lambda st: setattr(st, "synced_sa", None)
        )

    def _unassign_ecg_from_group(
        self,
        device: Device,
        project_line: GiraDaliProjectLine,
        short_address: int,
        group_no: int,
    ) -> None:
        current_members = project_line.groups.get(group_no, ())
        if short_address not in current_members:
            return

        def _edit() -> bool:
            remaining = tuple(m for m in current_members if m != short_address)
            updated = edit_group_members(
                self._project,
                device,
                project_line.line,
                group_no,
                remaining,
                label=M.GIRA_DALI_EDIT_LABEL,
            )
            return updated != project_line

        self._run_project_edit(
            device, _edit, on_success=lambda st: setattr(st, "synced_sa", None)
        )

    def _assign_ecg_to_single_device(
        self,
        device: Device,
        line: int,
        ecg: GiraDaliEcg,
        single_config: GiraConfiguredSingleDevice,
    ) -> None:
        self._run_project_edit(
            device,
            lambda: bool(
                assign_single_device_sa(
                    self._project,
                    device,
                    line,
                    single_config.device_no,
                    ecg.short_address,
                    label=M.GIRA_DALI_EDIT_LABEL,
                )
            ),
        )

    def _move_or_swap_project_ecg(
        self,
        device: Device,
        project_line: GiraDaliProjectLine,
        source_sa: int,
        target_sa: int,
    ) -> None:
        def _edit() -> bool:
            move_or_swap_project_ecg(
                self._project,
                device,
                project_line.line,
                source_sa,
                target_sa,
                label=M.GIRA_DALI_EDIT_LABEL,
            )
            return source_sa != target_sa

        def _done(st: _DeviceUi) -> None:
            st.selected_sa = target_sa
            st.synced_sa = None

        self._run_project_edit(device, _edit, on_success=_done)

    def _remove_project_ecg(
        self,
        device: Device,
        project_line: GiraDaliProjectLine,
        short_address: int,
    ) -> None:
        def _edit() -> bool:
            updated = remove_project_ecg(
                self._project,
                device,
                project_line.line,
                short_address,
                label=M.GIRA_DALI_EDIT_LABEL,
            )
            return updated != project_line

        def _done(st: _DeviceUi) -> None:
            st.groups_input = ""
            st.synced_sa = None

        self._run_project_edit(device, _edit, on_success=_done)

    def _start_commissioning_scan(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        label: str,
        action_op: Callable[
            [DeviceProgrammer], Awaitable[GiraDaliBusLine | GiraSearchResult | None]
        ],
        *,
        include_sensors: bool,
        programs: GiraProgrammed | None = None,
        renumbers: bool = False,
    ) -> None:
        """Queue ``action_op`` and a scan after it, which is saved in the project when it
        ``programs`` the gateway. ``renumbers``: it may give the lamps or sensors other short
        addresses, so the scans made before it no longer count."""
        clean_label = label.removesuffix("…")
        lamps = self._project.dali_lamps

        async def _op(programmer: DeviceProgrammer) -> GiraDaliBusLine:
            version = (
                lamps.changed(device.node_id, line)
                if renumbers
                else lamps.version(device.node_id, line)
            )
            result = await action_op(programmer)
            # Nothing else writes the groups while this runs.
            tables = lamps.tables_version(device.node_id, line)
            scan = (
                result
                if isinstance(result, GiraDaliBusLine)
                else await scan_gira_dali(
                    programmer, line=line, include_sensors=include_sensors
                )
            )
            self._store_scan(state, line, scan, version, tables)
            if isinstance(result, GiraSearchResult) and result.total_found is None:
                with self._lock:
                    state.uncounted_search = line
            if programs is not None:
                with self._lock:
                    state.pending_auto_sync = scan, version, programs
            return scan

        self._start(
            device,
            clean_label,
            clean_label,
            _op,
            writes=True,
            finish=functools.partial(
                self._save_programmed,
                self._key(device),
                self._project.generation,
                state,
            ),
        )

    def _run_commissioning_action(
        self,
        device: Device,
        line: int,
        action: str,
        project_line: GiraDaliProjectLine | None,
    ) -> None:
        app_id = device.app.id if device.app else None
        sensors = supports_dali2_sensors(app_id)
        state = self._state(device)
        with self._lock:
            compat = state.compat_mode
            adapt = state.adapt_brightness
        lamps = self._project.dali_lamps

        async def _void(coro: Awaitable[object]) -> None:
            await coro

        if action == "search_new":
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_SEARCH_NEW,
                lambda p: search_evgs(
                    p,
                    line=line,
                    partial=True,
                    compatibility=compat,
                    adapt_brightness=adapt,
                ),
                include_sensors=sensors,
                renumbers=True,
            )
            return

        if action == "search_full":
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_SEARCH_FULL,
                lambda p: search_evgs(
                    p,
                    line=line,
                    partial=False,
                    compatibility=compat,
                    adapt_brightness=adapt,
                ),
                include_sensors=sensors,
                renumbers=True,
            )
            return

        if action == "program_groups" and self._outdated(device, state, line):
            return  # a search ran while the question was open; the window asks for a scan

        if action == "program_groups" and project_line is not None:
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.DALI_PROGRAM_GROUPS,
                # The groups are written by short address.
                lamps.expecting(
                    device.node_id,
                    line,
                    lamps.version(device.node_id, line),
                    lambda p: program_groups(
                        p,
                        project_line,
                        project_id=generate_project_id(),
                        include_sensors=sensors,
                        on_write=functools.partial(
                            lamps.tables_written, device.node_id, line
                        ),
                    ),
                ),
                include_sensors=sensors,
                programs=GiraProgrammed(project_line),
            )
            return

        if action == "program_short_addresses" and project_line is not None:
            addrs_raw = project_line.long_addresses_raw
            groups_raw = project_line.groups_raw
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES,
                lambda p: program_short_addresses(
                    p,
                    addrs_raw,
                    line=line,
                    groups_raw=groups_raw,
                    project_id=generate_project_id(),
                    compatibility=compat,
                    include_sensors=sensors,
                ),
                include_sensors=sensors,
                renumbers=True,
                programs=GiraProgrammed(project_line, addresses=True),
            )
            return

        if action == "delete_groups":
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_DELETE_GROUPS,
                lamps.writing_tables(
                    device.node_id,
                    line,
                    lambda p: _void(delete_group_assignments(p, line=line)),
                ),
                include_sensors=sensors,
            )
            return

        if action == "reset_evgs":
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_RESET_EVGS,
                lambda p: _void(reset_evgs(p, line=line)),
                include_sensors=sensors,
                renumbers=True,
            )
            return

        if action == "search_sensors_new":
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_SEARCH_SENSORS_NEW,
                lambda p: search_control_devices(p, line=line, partial=True),
                include_sensors=True,
                renumbers=True,
            )
            return

        if action == "search_sensors_full":
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_SEARCH_SENSORS_FULL,
                lambda p: search_control_devices(p, line=line, partial=False),
                include_sensors=True,
                renumbers=True,
            )
            return

        if action == "reset_sensors":
            self._start_commissioning_scan(
                device,
                state,
                line,
                M.GIRA_DALI_RESET_SENSORS,
                lambda p: _void(reset_control_devices(p, line=line)),
                include_sensors=True,
                renumbers=True,
            )

    def _save_programmed(
        self, key: tuple[int, str, str], generation: int, state: _DeviceUi
    ) -> None:
        """Save what programming read back, also while the tab is not shown, but only in the
        gateway ``key`` of the project it was programmed for."""
        with self._lock:
            pending_sync = state.pending_auto_sync
            state.pending_auto_sync = None
        if pending_sync is None or self._project.generation != generation:
            return
        device = self._project.find_device_by_node_id(key[0])
        if device is None or self._device_key(device) != key:
            return
        scan, version, programmed = pending_sync
        if version == self._project.dali_lamps.version(device.node_id, scan.line):
            self._sync_line(device, state, scan, programmed=programmed)

    def _download_needed(self, device: Device, state: _DeviceUi) -> bool:
        """Whether the gateway gets something of this tab with the next download."""
        with self._lock:
            changed, types = state.needs_download, state.types_differ
        if types == self._project.dali_lamps.downloads(device.node_id):
            return True
        # Not after an undo or a download.
        return changed and "parameters" in self._project.pending_downloads().get(
            device.node_id, ()
        )

    def _load_line_meta(
        self, device: Device, state: _DeviceUi, line: int
    ) -> _CachedLineMeta:
        cache_key = (self._project.generation, self._project.revision, id(device))
        with self._lock:
            cached = state.meta_cache.get(line)
            if cached is not None and cached[0] == cache_key:
                return cached[1]

        proj: GiraDaliProjectLine | None = None
        err = ""
        if device.app is not None:
            try:
                proj = read_project_line(device, line)
            except Exception as exc:
                err = str(exc) or type(exc).__name__
        cfg = (
            read_line_config(device, line)
            if device.app is not None
            else GiraLineConfig(line=line)
        )
        e_names = read_ecg_names(device, line) if device.app is not None else {}
        s_names = read_sensor_names(device, line) if device.app is not None else {}
        g_names = {g.group_no: g.name for g in cfg.groups if g.name}
        has_names = (
            bool(resolve_ecg_name_refs(device, line))
            if device.app is not None
            else False
        )
        has_s_names = (
            bool(resolve_sensor_name_refs(device, line))
            if device.app is not None
            else False
        )
        meta = _CachedLineMeta(
            project_line=proj,
            line_config=cfg,
            ecg_names=e_names,
            sensor_names=s_names,
            group_names=g_names,
            has_ecg_name_params=has_names,
            has_sensor_name_params=has_s_names,
            error=err,
        )
        with self._lock:
            state.meta_cache[line] = (cache_key, meta)
        return meta

    def render(self, device: Device, *, connected: bool) -> None:
        app_id = device.app.id if device.app else None
        if is_gira_gateway(app_id):
            if self._gira_gateway is None:
                self._gira_gateway = GiraGatewayPanel(self._run, self._project)
            self._gira_gateway.render(device, connected=connected)
            return
        lines = line_count(app_id)
        if not lines:
            return

        key = self._key(device)
        state = self._state(device)
        with self._lock:
            self._rendered_keys.add(key)
        self._take_outcome(state)

        with self._lock:
            if state.line >= lines:
                state.line = 0
            line = state.line
            outdated = self._outdated(device, state, line)
            bus_scan = None if outdated else state.scans.get(line)
            live_states = dict(state.live_states)
            colour_temps = dict(state.colour_temps)
            colours = dict(state.colours)
            channel_states = dict(state.channel_states)
            busy = state.busy
            state_error = state.error
            uncounted_search = state.uncounted_search

        needs_download = self._download_needed(device, state)
        meta = self._load_line_meta(device, state, line)
        project_line = meta.project_line
        line_config = meta.line_config
        ecg_names = meta.ecg_names
        sensor_names = meta.sensor_names
        group_names = meta.group_names
        has_ecg_name_params = meta.has_ecg_name_params
        has_sensor_name_params = meta.has_sensor_name_params
        error = state_error or meta.error

        with self._lock:
            if state.config_initialized_line != line:
                state.compat_mode = line_config.compatibility_mode
                state.adapt_brightness = line_config.adapt_brightness
                state.allow_multi_groups = line_config.allow_multiple_groups
                if line_config.groups and not any(
                    g.group_no == state.selected_group for g in line_config.groups
                ):
                    state.selected_group = line_config.groups[0].group_no
                if line_config.single_devices and not any(
                    sd.device_no == state.selected_single
                    for sd in line_config.single_devices
                ):
                    state.selected_single = line_config.single_devices[0].device_no
                state.config_initialized_line = line

        diff: GiraDaliLineDiff | None = None
        if bus_scan is not None and project_line is not None:
            diff = compare_bus_with_project(bus_scan, project_line)

        display_ecgs = _merged_ecgs(bus_scan, project_line)
        target_sas = tuple(ecg.short_address for ecg in display_ecgs)
        central_mode = bool(
            line_config.addressing_mode is not None
            and line_config.addressing_mode.is_central
        )
        project_id_mismatch = diff is not None and not diff.project_id_matches

        open_confirm = False
        imgui.push_id(f"gira_dali_{self._project_generation}_{device.node_id}")
        try:
            imgui.begin_disabled(bool(busy))
            if lines > 1:
                line_labels = [
                    M.DALI_CHANNEL_N.format(n=idx + 1) for idx in range(lines)
                ]
                changed, chosen = combo(
                    f"{M.DALI_CHANNEL}##gira_line",
                    line,
                    line_labels,
                )
                if changed:
                    with self._lock:
                        state.line = chosen
                        state.synced_sa = None
                        state.synced_sensor_sa = None
                        state.config_initialized_line = None
                        line = chosen
                    outdated = self._outdated(device, state, line)
                    bus_scan = None if outdated else state.scans.get(line)
                    meta = self._load_line_meta(device, state, line)
                    project_line = meta.project_line
                    line_config = meta.line_config
                    ecg_names = meta.ecg_names
                    sensor_names = meta.sensor_names
                    group_names = meta.group_names
                    has_ecg_name_params = meta.has_ecg_name_params
                    has_sensor_name_params = meta.has_sensor_name_params
                    error = state_error or meta.error
                    with self._lock:
                        state.compat_mode = line_config.compatibility_mode
                        state.adapt_brightness = line_config.adapt_brightness
                        state.allow_multi_groups = line_config.allow_multiple_groups
                        if line_config.groups:
                            state.selected_group = line_config.groups[0].group_no
                        if line_config.single_devices:
                            state.selected_single = line_config.single_devices[
                                0
                            ].device_no
                        state.config_initialized_line = line
                    diff = (
                        compare_bus_with_project(bus_scan, project_line)
                        if bus_scan is not None and project_line is not None
                        else None
                    )
                    display_ecgs = _merged_ecgs(bus_scan, project_line)
                    target_sas = tuple(ecg.short_address for ecg in display_ecgs)
                    central_mode = bool(
                        line_config.addressing_mode is not None
                        and line_config.addressing_mode.is_central
                    )
                    project_id_mismatch = (
                        diff is not None and not diff.project_id_matches
                    )
                same_line_if_fits(button_width(M.SIEMENS_DALI_SCAN_BUS))

            with self._lock:
                other_groups = self._other_groups(device, state, line)
            if other_groups:
                # What the scan says of them may be no difference any more, or a new one. A search
                # still asks when the project id differed.
                diff = None

            with self._lock:
                groups = next(
                    (
                        e.groups
                        for e in display_ecgs
                        if e.short_address == state.selected_sa
                    ),
                    (),
                )
                selection_changed = state.synced_sa != (line, state.selected_sa)
                name = _name_of(ecg_names, state.selected_sa)
                if selection_changed or state.synced_name != name:
                    state.name_input = name
                    state.synced_name = name
                    state.synced_sa = (line, state.selected_sa)
                if selection_changed or state.synced_groups != groups:
                    state.groups_input = ", ".join(str(g) for g in groups)
                    state.synced_groups = groups

            can_bus = connected and bool(device.individual_address)
            imgui.begin_disabled(not can_bus)
            if imgui.button(M.SIEMENS_DALI_SCAN_BUS):
                self._scan_bus(device, line)
            same_line_if_fits(button_width(S.GIRA_DALI_READ_LIVE_STATE))
            imgui.begin_disabled(not target_sas)
            if imgui.button(S.GIRA_DALI_READ_LIVE_STATE):
                self._read_live_states(device, line, target_sas)
            imgui.end_disabled()

            same_line_if_fits(button_width(M.DALI_ALL_ON))
            if imgui.button(f"{M.DALI_ALL_ON}##toolbar_all_on"):
                self._start(
                    device,
                    M.DALI_ALL_ON,
                    M.DALI_ALL_ON,
                    lambda prog: switch_evg(prog, None, True, line=line),
                    writes=True,
                )
            same_line_if_fits(button_width(M.DALI_ALL_OFF))
            if imgui.button(f"{M.DALI_ALL_OFF}##toolbar_all_off"):
                self._start(
                    device,
                    M.DALI_ALL_OFF,
                    M.DALI_ALL_OFF,
                    lambda prog: switch_evg(prog, None, False, line=line),
                    writes=True,
                )
            imgui.end_disabled()

            same_line_if_fits(button_width(S.GIRA_DALI_SYNC_TO_PROJECT))
            can_sync = (
                bus_scan is not None
                and not other_groups
                and (diff is None or not diff.in_sync)
            )
            imgui.begin_disabled(not can_sync)
            if imgui.button(S.GIRA_DALI_SYNC_TO_PROJECT) and bus_scan is not None:
                self._sync_line(device, state, bus_scan)
            imgui.end_disabled()
            imgui.end_disabled()

            if busy:
                imgui.text_disabled(busy)
            elif not connected or not device.individual_address:
                imgui.text_disabled(S.GIRA_DALI_CONNECT_FIRST)

            if error:
                imgui.push_style_color(imgui.Col_.text, status_color("error"))
                imgui.text_wrapped(error)
                imgui.pop_style_color()
            if outdated and not busy:
                imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                imgui.text_wrapped(M.DALI_SCAN_OUTDATED)
                imgui.pop_style_color()
            elif other_groups and not busy:
                imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                imgui.text_wrapped(S.GIRA_DALI_GROUPS_OUTDATED)
                imgui.pop_style_color()
            if uncounted_search == line:
                imgui.text_wrapped(S.GIRA_DALI_SEARCH_WITHOUT_NUMBERS)

            self._render_summary(
                line,
                bus_scan,
                project_line,
                diff,
                display_ecgs,
                line_config=line_config,
                needs_download=needs_download,
            )

            has_assignment_pane = not central_mode and (
                bool(line_config.groups) or bool(line_config.single_devices)
            )
            if has_assignment_pane:
                self._render_split_assignment_and_ecgs(
                    device,
                    state,
                    line,
                    project_line,
                    line_config,
                    display_ecgs,
                    diff,
                    live_states,
                    bus_scan,
                    ecg_names=ecg_names,
                    group_names=group_names,
                    busy=bool(busy),
                    can_bus=can_bus,
                )
            else:
                self._render_auto_blink_checkbox(
                    state, busy=bool(busy), can_bus=can_bus
                )
                self._render_ecgs_table(
                    state,
                    line,
                    display_ecgs,
                    diff,
                    live_states,
                    bus_scan,
                    ecg_names=ecg_names,
                    group_names=group_names,
                )

            self._sync_auto_blink(device, state, line, can_bus=can_bus, busy=bool(busy))

            self._render_test_section(
                device,
                state,
                line,
                line_config=line_config,
                display_ecgs=display_ecgs,
                ecg_names=ecg_names,
                busy=bool(busy),
                can_bus=can_bus,
                live_states=live_states,
                colour_temps=colour_temps,
                colours=colours,
                channel_states=channel_states,
            )
            self._render_project_edit_section(
                device,
                state,
                line,
                project_line,
                busy=bool(busy),
                has_ecg_name_params=has_ecg_name_params,
                central_mode=central_mode,
            )
            pending_action = self._render_commissioning_section(
                device,
                state,
                line,
                project_line,
                busy=bool(busy),
                can_bus=can_bus,
                project_id_mismatch=project_id_mismatch,
            )
            if pending_action:
                with self._lock:
                    state.pending_confirm = pending_action
                open_confirm = True

            if supports_dali2_sensors(app_id):
                sensors = (
                    bus_scan.control_devices
                    if bus_scan is not None
                    else (
                        project_line.control_devices if project_line is not None else ()
                    )
                )
                with self._lock:
                    sensor_name = _name_of(sensor_names, state.selected_sensor_sa)
                    if (
                        state.synced_sensor_sa != (line, state.selected_sensor_sa)
                        or state.synced_sensor_name != sensor_name
                    ):
                        state.sensor_name_input = sensor_name
                        state.synced_sensor_name = sensor_name
                        state.synced_sensor_sa = (line, state.selected_sensor_sa)
                sensor_action = self._render_sensors_section(
                    device,
                    state,
                    line,
                    sensors,
                    sensor_names=sensor_names,
                    has_sensor_name_params=has_sensor_name_params,
                    busy=bool(busy),
                    can_bus=can_bus,
                )
                self._sync_auto_identify_sensor(
                    device, state, line, can_bus=can_bus, busy=bool(busy)
                )
                if sensor_action:
                    with self._lock:
                        state.pending_confirm = sensor_action
                    open_confirm = True

            with self._lock:
                pending = state.pending_confirm
            if pending:
                if open_confirm:
                    imgui.open_popup(S.DALI_CONFIRM_TITLE)
                if begin_dialog(S.DALI_CONFIRM_TITLE, width=QUESTION_WIDTH):
                    if project_id_mismatch and pending != "search_new":
                        imgui.push_style_color(imgui.Col_.text, status_color("warning"))
                        imgui.text_wrapped(S.GIRA_DALI_PROJECT_ID_MISMATCH)
                        imgui.pop_style_color()
                        imgui.spacing()
                    imgui.text_wrapped(_confirm_message(pending))
                    # The connection can end while the dialog is open.
                    choice = dialog_buttons(
                        S.DALI_CONTINUE,
                        S.DALI_CANCEL,
                        enabled=(can_bus and not busy, True),
                    )
                    if choice is not None:
                        with self._lock:
                            state.pending_confirm = ""
                        imgui.close_current_popup()
                        if choice == 0:
                            self._run_commissioning_action(
                                device, line, pending, project_line
                            )
                    end_dialog()
        finally:
            imgui.pop_id()

    @staticmethod
    def _render_summary(
        line: int,
        bus_scan: GiraDaliBusLine | None,
        project_line: GiraDaliProjectLine | None,
        diff: GiraDaliLineDiff | None,
        display_ecgs: tuple[GiraDaliEcg, ...],
        *,
        line_config: GiraLineConfig | None = None,
        needs_download: bool = False,
    ) -> None:
        if (
            line_config is not None
            and line_config.addressing_mode is not None
            and line_config.addressing_mode.is_central
        ):
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(M.GIRA_DALI_CENTRAL_MODE)
            imgui.pop_style_color()

        if bus_scan is not None and not bus_scan.commissioning.is_idle:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.GIRA_DALI_GATEWAY_BUSY)
            imgui.pop_style_color()

        if diff is not None and not diff.project_id_matches:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.GIRA_DALI_PROJECT_ID_MISMATCH)
            imgui.pop_style_color()

        if needs_download:
            imgui.text_disabled(S.GIRA_DALI_DOWNLOAD_NEEDED)

        if diff is not None:
            tone = "success" if diff.in_sync else "warning"
            text = S.GIRA_DALI_IN_SYNC if diff.in_sync else S.GIRA_DALI_DIFFERS
            imgui.text_colored(status_color(tone), text)
        elif bus_scan is None:
            imgui.text_disabled(S.GIRA_DALI_NO_BUS_SCAN)

        if bus_scan is not None:
            pid_text = bus_scan.project_id.timestamp_text or "-"
            imgui.text(f"{S.GIRA_DALI_BUS_PROJECT_ID}: {pid_text}")
        if project_line is not None:
            proj_pid = project_line.project_id.timestamp_text or "-"
            proj_text = f"{S.GIRA_DALI_SAVED_PROJECT_ID}: {proj_pid}"
            if bus_scan is not None:
                same_line_if_fits(text_width(proj_text))
            imgui.text(proj_text)

        imgui.text(
            S.SIEMENS_DALI_PRESENT_COUNT(len(display_ecgs)).format(
                count=len(display_ecgs), line=line + 1
            )
        )

    def _render_auto_blink_checkbox(
        self,
        state: _DeviceUi,
        *,
        busy: bool,
        can_bus: bool,
    ) -> None:
        with self._lock:
            auto_blink = state.auto_blink
        imgui.begin_disabled(busy or not can_bus)
        changed, new_val = checkbox(S.GIRA_DALI_AUTO_BLINK, auto_blink)
        imgui.end_disabled()
        if changed:
            with self._lock:
                state.auto_blink = new_val

    def _render_split_assignment_and_ecgs(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        project_line: GiraDaliProjectLine | None,
        line_config: GiraLineConfig,
        display_ecgs: tuple[GiraDaliEcg, ...],
        diff: GiraDaliLineDiff | None,
        live_states: dict[tuple[int, int], GiraEvgLiveState],
        bus_scan: GiraDaliBusLine | None,
        *,
        ecg_names: dict[int, str],
        group_names: dict[int, str],
        busy: bool,
        can_bus: bool,
    ) -> None:
        flags = (
            imgui.TableFlags_.resizable
            | imgui.TableFlags_.borders_inner_v
            | imgui.TableFlags_.sizing_stretch_prop
        )
        if not imgui.begin_table("##gira_split_layout", 2, flags):
            return
        try:
            imgui.table_setup_column(
                "##assignments_col",
                imgui.TableColumnFlags_.width_stretch,
                0.38,
            )
            imgui.table_setup_column(
                "##ecgs_col",
                imgui.TableColumnFlags_.width_stretch,
                0.62,
            )
            imgui.table_next_row()
            imgui.table_next_column()
            self._render_assignments_pane(
                device,
                state,
                line,
                project_line,
                line_config,
                ecg_names=ecg_names,
                busy=busy,
            )
            imgui.table_next_column()
            self._render_auto_blink_checkbox(state, busy=busy, can_bus=can_bus)
            self._render_ecgs_table(
                state,
                line,
                display_ecgs,
                diff,
                live_states,
                bus_scan,
                ecg_names=ecg_names,
                group_names=group_names,
            )
        finally:
            imgui.end_table()

    def _render_assignments_pane(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        project_line: GiraDaliProjectLine | None,
        line_config: GiraLineConfig,
        *,
        ecg_names: dict[int, str],
        busy: bool,
    ) -> None:
        with self._lock:
            selected_sa = state.selected_sa
            allow_multi = state.allow_multi_groups
        selected_ecg = (
            project_line.ecg_by_short_address(selected_sa)
            if project_line is not None and selected_sa is not None
            else None
        )
        row_h = imgui.get_text_line_height_with_spacing()
        pane_h = max(row_h * 8, imgui.get_content_region_avail().y * 0.45)

        imgui.begin_disabled(busy)
        try:
            if line_config.groups:
                changed_m, new_m = checkbox(S.GIRA_DALI_ALLOW_MULTI_GROUP, allow_multi)
                if changed_m:
                    allow_multi = new_m
                    with self._lock:
                        state.allow_multi_groups = new_m

            visible = imgui.begin_child(
                "##gira_assign_scroll", imgui.ImVec2(0.0, pane_h)
            )
            try:
                if visible:
                    if line_config.groups:
                        imgui.separator_text(S.E64_GROUPS)
                        for grp in line_config.groups:
                            members = (
                                project_line.groups.get(grp.group_no, ())
                                if project_line is not None
                                else ()
                            )
                            scope_lbl = group_scope_label(grp.scope)
                            title = (
                                f"{grp.group_no}: {grp.name} [{scope_lbl}] ({len(members)})"
                                if grp.name
                                else f"{S.E64_GROUP} {grp.group_no} [{scope_lbl}] ({len(members)})"
                            )
                            imgui.push_id(f"grp_{grp.group_no}")
                            try:
                                opened = tree_node(title)
                                can_assign = (
                                    project_line is not None
                                    and selected_ecg is not None
                                    and selected_sa not in members
                                )
                                same_line_if_fits(button_width(S.GIRA_DALI_ASSIGN))
                                imgui.begin_disabled(not can_assign)
                                if (
                                    imgui.button(S.GIRA_DALI_ASSIGN)
                                    and project_line is not None
                                    and selected_ecg is not None
                                ):
                                    self._assign_ecg_to_group(
                                        device,
                                        project_line,
                                        selected_ecg,
                                        grp,
                                        allow_multiple_groups=allow_multi,
                                    )
                                imgui.end_disabled()
                                if opened:
                                    if not members:
                                        imgui.text_disabled(S.E64_UNASSIGNED)
                                    for sa in members:
                                        sa_lbl = S.GIRA_DALI_SHORT_ADDRESS.format(sa=sa)
                                        name = ecg_names.get(sa, "")
                                        lbl = f"{sa_lbl} ({name})" if name else sa_lbl
                                        imgui.text_unformatted(lbl)
                                        same_line_if_fits(
                                            button_width(S.GIRA_DALI_UNASSIGN)
                                        )
                                        if (
                                            imgui.button(
                                                f"{S.GIRA_DALI_UNASSIGN}##u_{sa}"
                                            )
                                            and project_line is not None
                                        ):
                                            self._unassign_ecg_from_group(
                                                device, project_line, sa, grp.group_no
                                            )
                                    imgui.tree_pop()
                            finally:
                                imgui.pop_id()

                    if line_config.single_devices:
                        imgui.separator_text(S.E64_SINGLE_ECG)
                        imgui.text_wrapped(M.GIRA_DALI_SINGLE_DEVICE_KEEPS_ADDRESS)
                        for sd in line_config.single_devices:
                            type_lbl = single_device_type_label(sd.device_type)
                            if sd.short_address is not None:
                                sa_lbl = S.GIRA_DALI_SHORT_ADDRESS.format(
                                    sa=sd.short_address
                                )
                                e_name = ecg_names.get(sd.short_address, "")
                                assigned_lbl = (
                                    f"{sa_lbl} ({e_name})" if e_name else sa_lbl
                                )
                                if not sd.assigned:
                                    assigned_lbl = f"{S.E64_UNASSIGNED} ({sa_lbl})"
                            else:
                                assigned_lbl = S.E64_UNASSIGNED
                            head = (
                                f"{sd.device_no}: {sd.name} [{type_lbl}] -> {assigned_lbl}"
                                if sd.name
                                else f"{S.E64_SINGLE_ECG} {sd.device_no} [{type_lbl}] -> {assigned_lbl}"
                            )
                            imgui.push_id(f"sd_{sd.device_no}")
                            try:
                                imgui.text_unformatted(head)
                                can_assign = selected_ecg is not None and (
                                    sd.short_address != selected_sa or not sd.assigned
                                )
                                imgui.begin_disabled(not can_assign)
                                if (
                                    imgui.button(S.GIRA_DALI_ASSIGN)
                                    and selected_ecg is not None
                                ):
                                    self._assign_ecg_to_single_device(
                                        device, line, selected_ecg, sd
                                    )
                                imgui.end_disabled()
                            finally:
                                imgui.pop_id()
            finally:
                imgui.end_child()
        finally:
            imgui.end_disabled()

    def _render_ecgs_table(
        self,
        state: _DeviceUi,
        line: int,
        ecgs: tuple[GiraDaliEcg, ...],
        diff: GiraDaliLineDiff | None,
        live_states: dict[tuple[int, int], GiraEvgLiveState],
        bus_scan: GiraDaliBusLine | None,
        *,
        ecg_names: dict[int, str],
        group_names: dict[int, str],
    ) -> None:
        if not ecgs:
            imgui.text_disabled(M.E64_NO_ENTRIES)
            return

        diff_by_sa = {d.short_address: d for d in diff.ecg_diffs} if diff else {}
        headers = [
            S.SIEMENS_DALI_COL_SHORT_ADDRESS,
            M.CONFIGURE_NAME,
            S.DALI_COL_LONG_ADDRESS,
            S.SIEMENS_DALI_COL_TYPE,
            S.E64_GROUPS,
            M.E64_BRIGHTNESS,
            M.E64_STATUS,
            S.PLUGIN_PARAMS_COL_DETAILS,
        ]
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        row_h = imgui.get_text_line_height_with_spacing()
        height = min(
            row_h * (len(ecgs) + 2),
            max(row_h * 6, imgui.get_content_region_avail().y * 0.45),
        )
        if not begin_data_table(
            "##gira_dali_ecgs", len(headers), flags, imgui.ImVec2(0.0, height)
        ):
            return
        try:
            for header in headers:
                imgui.table_setup_column(header)
            data_table_headers()
            with self._lock:
                selected_sa = state.selected_sa
            for ecg in ecgs:
                imgui.table_next_row()
                imgui.table_next_column()
                if row_selectable(
                    f"{ecg.short_address}##ecg_row_{ecg.short_address}",
                    selected_sa == ecg.short_address,
                )[0]:
                    with self._lock:
                        state.selected_sa = ecg.short_address
                        state.name_input = ecg_names.get(ecg.short_address, "")
                        state.synced_name = state.name_input
                        state.groups_input = ", ".join(str(g) for g in ecg.groups)
                        state.synced_groups = ecg.groups
                        state.synced_sa = (line, ecg.short_address)
                    selected_sa = ecg.short_address
                imgui.table_next_column()
                ecg_name = ecg_names.get(ecg.short_address, "")
                if ecg_name:
                    imgui.text_unformatted(ecg_name)
                else:
                    imgui.text_disabled("-")
                imgui.table_next_column()
                imgui.text_unformatted(
                    f"0x{ecg.long_address_hex}" if ecg.present else "-"
                )
                imgui.table_next_column()
                imgui.text_unformatted(
                    device_type_label(ecg.device_types, ecg.device_subinfo)
                )
                imgui.table_next_column()
                imgui.text_unformatted(format_group_labels(ecg.groups, group_names))
                live = live_states.get((line, ecg.short_address))
                imgui.table_next_column()
                imgui.text_unformatted(
                    str(live.brightness)
                    if live is not None and live.brightness is not None
                    else "-"
                )
                imgui.table_next_column()
                if live is not None:
                    live_label, live_tone = _live_status_text(live)
                    if live_tone == "muted":
                        imgui.text_disabled(live_label)
                    else:
                        imgui.text_colored(status_color(live_tone), live_label)
                    if imgui.is_item_hovered():
                        imgui.set_tooltip(live_status_details(live))
                else:
                    imgui.text_disabled("-")
                imgui.table_next_column()
                if diff is None:
                    imgui.text_disabled("-")
                else:
                    row_diff = diff_by_sa.get(ecg.short_address)
                    sync_label, sync_tone = _diff_status_label(
                        row_diff.status if row_diff else None
                    )
                    imgui.text_colored(status_color(sync_tone), sync_label)
        finally:
            imgui.end_table()

    def _render_test_section(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        *,
        line_config: GiraLineConfig,
        display_ecgs: tuple[GiraDaliEcg, ...],
        ecg_names: dict[int, str],
        busy: bool,
        can_bus: bool,
        live_states: dict[tuple[int, int], GiraEvgLiveState],
        colour_temps: dict[tuple[int, int], GiraEvgColourTemp],
        colours: dict[tuple[int, int], GiraEvgColour],
        channel_states: dict[tuple[int, GiraChannelType, int], GiraChannelState],
    ) -> None:
        with self._lock:
            # Until the field is drawn, which another tab does not.
            state.typing_sa = False
        imgui.separator_text(S.E64_TEST)
        imgui.begin_disabled(busy or not can_bus)
        try:
            if not begin_tab_bar("##gira_test_tabs"):
                return
            try:
                if imgui.begin_tab_item(f"{M.E64_ECG}###gira_test_ecg")[0]:
                    try:
                        self._render_ecg_test_tab(
                            device,
                            state,
                            line,
                            display_ecgs=display_ecgs,
                            ecg_names=ecg_names,
                            live_states=live_states,
                            colour_temps=colour_temps,
                            colours=colours,
                        )
                    finally:
                        imgui.end_tab_item()

                if imgui.begin_tab_item(f"{S.E64_GROUPS}###gira_test_groups")[0]:
                    try:
                        self._render_group_test_tab(
                            device,
                            state,
                            line,
                            line_config=line_config,
                            channel_states=channel_states,
                        )
                    finally:
                        imgui.end_tab_item()

                show_singles = bool(line_config.single_devices) or (
                    line_config.addressing_mode is None
                    or line_config.addressing_mode.allows_single_devices
                )
                if (
                    show_singles
                    and (
                        imgui.begin_tab_item(f"{S.E64_SINGLE_ECG}###gira_test_single")[
                            0
                        ]
                    )
                ):
                    try:
                        self._render_single_test_tab(
                            device,
                            state,
                            line,
                            line_config=line_config,
                            channel_states=channel_states,
                        )
                    finally:
                        imgui.end_tab_item()

                if imgui.begin_tab_item(f"{S.E64_SCENES}###gira_test_scenes")[0]:
                    try:
                        self._render_scenes_test_tab(
                            device, state, line, line_config=line_config
                        )
                    finally:
                        imgui.end_tab_item()
            finally:
                imgui.end_tab_bar()
        finally:
            imgui.end_disabled()

    def _render_ecg_test_tab(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        *,
        display_ecgs: tuple[GiraDaliEcg, ...],
        ecg_names: dict[int, str],
        live_states: dict[tuple[int, int], GiraEvgLiveState],
        colour_temps: dict[tuple[int, int], GiraEvgColourTemp],
        colours: dict[tuple[int, int], GiraEvgColour],
    ) -> None:
        with self._lock:
            chosen_sa = state.selected_sa
            brightness_val = state.brightness
            kelvin_val = state.kelvin
            rgbw_val = state.rgbw
            is_rgbw = state.colour_is_rgbw

        new_sa = number_field(
            f"{M.E64_SHORT_ADDRESS} (0..63)",
            chosen_sa,
            0,
            63,
            state.typed_numbers,
            "short_address",
        )
        typing = new_sa is not None and number_in_progress()
        with self._lock:
            state.typing_sa = typing
            if new_sa != chosen_sa:
                state.selected_sa = new_sa
        sa_val = _NO_NUMBER if new_sa is None else new_sa
        imgui.begin_disabled(new_sa is None)

        selected_ecg = next(
            (e for e in display_ecgs if e.short_address == sa_val), None
        )
        selected_name = ecg_names.get(sa_val, "")
        if selected_ecg is not None or selected_name:
            dt_lbl = (
                device_type_label(
                    selected_ecg.device_types, selected_ecg.device_subinfo
                )
                if selected_ecg is not None
                else ""
            )
            hint = " — ".join(p for p in (selected_name, dt_lbl) if p and p != "-")
            if hint:
                imgui.text_disabled(hint)

        test_buttons: tuple[
            tuple[str, Callable[[DeviceProgrammer], Awaitable[object]]], ...
        ] = (
            (
                M.DALI_BLINK,
                _identifying("ecg", line, sa_val, True),
            ),
            (
                M.DALI_STOP,
                _identifying("ecg", line, sa_val, False),
            ),
            (
                M.DALI_SWITCH_ON,
                lambda prog: switch_evg(prog, sa_val, True, line=line),
            ),
            (
                M.DALI_SWITCH_OFF,
                lambda prog: switch_evg(prog, sa_val, False, line=line),
            ),
            (
                S.GIRA_DALI_EMERGENCY_IDENT,
                _identifying("emergency", line, sa_val, True),
            ),
            (
                f"{M.DALI_STOP}##em_stop",
                _identifying("emergency", line, sa_val, False),
            ),
        )
        for idx, (label, op) in enumerate(test_buttons):
            visible = label.split("##", 1)[0]
            if idx:
                same_line_if_fits(button_width(visible))
            if imgui.button(label):
                self._start(device, visible, visible, op, writes=True)

        changed_b, new_b = imgui.input_int(
            f"{M.E64_BRIGHTNESS} (0..254)", brightness_val
        )
        if changed_b:
            brightness_val = _clamp(new_b, 0, 254)
            with self._lock:
                state.brightness = brightness_val
        same_line_if_fits(button_width(S.E64_APPLY))
        if imgui.button(f"{S.E64_APPLY}##brightness"):
            self._start(
                device,
                M.E64_BRIGHTNESS,
                M.E64_BRIGHTNESS,
                lambda prog: set_evg_brightness(
                    prog, sa_val, brightness_val, line=line
                ),
                writes=True,
            )
        same_line_if_fits(button_width(M.E64_STATUS))
        if imgui.button(M.E64_STATUS):
            self._read_single_live_state(device, line, sa_val)

        live = live_states.get((line, sa_val))
        if live is not None:
            bright_str = str(live.brightness) if live.brightness is not None else "-"
            imgui.text_disabled(
                f"{M.E64_STATUS}: {live_status_details(live)} | {M.E64_BRIGHTNESS}: {bright_str}"
            )

        if selected_ecg is not None and selected_ecg.device_types:
            supports_tw, supports_rgb, supports_rgbw = ecg_colour_capabilities(
                selected_ecg
            )
        else:
            supports_tw, supports_rgb, supports_rgbw = True, True, True

        if supports_tw or supports_rgb or supports_rgbw:
            imgui.separator_text(M.E64_COLOR)

        if supports_tw:
            imgui.push_id("ct")
            try:
                changed_k, new_k = imgui.input_int(
                    f"{M.E64_COLOR_TEMPERATURE} (K)", kelvin_val
                )
                if changed_k:
                    kelvin_val = _clamp(new_k, 1000, 20000)
                    with self._lock:
                        state.kelvin = kelvin_val
                if imgui.button(M.E64_BUS_ACTIONS["read"]):
                    self._read_colour_temp(device, line, sa_val)
                same_line_if_fits(button_width(S.E64_TEST))
                if imgui.button(S.E64_TEST):
                    self._set_colour_temp(
                        device, line, sa_val, kelvin_val, brightness_val
                    )
                last_ct = colour_temps.get((line, sa_val))
                if last_ct is not None:
                    same_line_if_fits(80.0)
                    ct_val = str(last_ct.kelvin) if last_ct.kelvin is not None else "?"
                    imgui.text_unformatted(f"{M.E64_STATUS}: {ct_val} K")
            finally:
                imgui.pop_id()

        if supports_rgb or supports_rgbw:
            imgui.push_id("rgbw")
            try:
                # An ECG without a white channel gets no RGBW command.
                is_rgbw = is_rgbw and supports_rgbw
                if supports_rgbw:
                    if radio_button("RGB", not is_rgbw):
                        is_rgbw = False
                        with self._lock:
                            state.colour_is_rgbw = False
                    imgui.same_line()
                    if radio_button("RGBW", is_rgbw):
                        is_rgbw = True
                        with self._lock:
                            state.colour_is_rgbw = True
                col_type = GiraColourType.RGBW if is_rgbw else GiraColourType.RGB
                if is_rgbw:
                    changed_col, new_rgbw = imgui.input_int4(
                        "RGBW (0..255)", list(rgbw_val)
                    )
                    if changed_col:
                        rgbw_val = (
                            _clamp(new_rgbw[0], 0, 255),
                            _clamp(new_rgbw[1], 0, 255),
                            _clamp(new_rgbw[2], 0, 255),
                            _clamp(new_rgbw[3], 0, 255),
                        )
                        with self._lock:
                            state.rgbw = rgbw_val
                else:
                    changed_col, new_rgb = imgui.input_int3(
                        "RGB (0..255)", list(rgbw_val[:3])
                    )
                    if changed_col:
                        rgbw_val = (
                            _clamp(new_rgb[0], 0, 255),
                            _clamp(new_rgb[1], 0, 255),
                            _clamp(new_rgb[2], 0, 255),
                            rgbw_val[3],
                        )
                        with self._lock:
                            state.rgbw = rgbw_val
                if imgui.button(M.E64_BUS_ACTIONS["read"]):
                    self._read_colour(device, line, sa_val, colour_type=col_type)
                same_line_if_fits(button_width(S.E64_TEST))
                if imgui.button(S.E64_TEST):
                    self._set_colour(
                        device,
                        line,
                        sa_val,
                        rgbw_val,
                        brightness_val,
                        colour_type=col_type,
                    )
                last_col = colours.get((line, sa_val))
                if last_col is not None:
                    same_line_if_fits(120.0)
                    col_text = (
                        f"{last_col.red}, {last_col.green}, {last_col.blue}, {last_col.white}"
                        if last_col.colour_type == GiraColourType.RGBW
                        else f"{last_col.red}, {last_col.green}, {last_col.blue}"
                    )
                    imgui.text_unformatted(f"{M.E64_STATUS}: {col_text}")
            finally:
                imgui.pop_id()
        imgui.end_disabled()

    def _render_group_test_tab(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        *,
        line_config: GiraLineConfig,
        channel_states: dict[tuple[int, GiraChannelType, int], GiraChannelState],
    ) -> None:
        with self._lock:
            grp_no = state.selected_group
        scope: GiraGroupScope | None = None
        if line_config.groups:
            labels = [
                (
                    f"{g.group_no}: {g.name} [{group_scope_label(g.scope)}]"
                    if g.name
                    else f"{S.E64_GROUP} {g.group_no} [{group_scope_label(g.scope)}]"
                )
                for g in line_config.groups
            ]
            current_idx = next(
                (i for i, g in enumerate(line_config.groups) if g.group_no == grp_no),
                0,
            )
            changed, chosen = combo(f"{S.E64_GROUP}##test_grp", current_idx, labels)
            if changed:
                current_idx = chosen
            selected_cfg = line_config.groups[current_idx]
            grp_no = selected_cfg.group_no
            scope = selected_cfg.scope
            with self._lock:
                state.selected_group = grp_no
        else:
            grp_no = number_field(
                f"{S.E64_GROUP} (1..32)", grp_no, 1, 32, state.typed_numbers, "group"
            )
            with self._lock:
                state.selected_group = grp_no

        self._render_channel_test_controls(
            device,
            state,
            line,
            GiraChannelType.GROUP,
            grp_no,
            scope=scope,
            channel_states=channel_states,
        )

    def _render_single_test_tab(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        *,
        line_config: GiraLineConfig,
        channel_states: dict[tuple[int, GiraChannelType, int], GiraChannelState],
    ) -> None:
        with self._lock:
            dev_no = state.selected_single
        scope: GiraGroupScope | None = None
        if line_config.single_devices:
            labels = [
                (
                    f"{sd.device_no}: {sd.name} [{single_device_type_label(sd.device_type)}]"
                    if sd.name
                    else f"{S.E64_SINGLE_ECG} {sd.device_no} [{single_device_type_label(sd.device_type)}]"
                )
                for sd in line_config.single_devices
            ]
            current_idx = next(
                (
                    i
                    for i, sd in enumerate(line_config.single_devices)
                    if sd.device_no == dev_no
                ),
                0,
            )
            changed, chosen = combo(f"{S.E64_SINGLE_ECG}##test_sd", current_idx, labels)
            if changed:
                current_idx = chosen
            selected_cfg = line_config.single_devices[current_idx]
            dev_no = selected_cfg.device_no
            scope = _single_device_scope(selected_cfg.device_type)
            with self._lock:
                state.selected_single = dev_no
        else:
            dev_no = number_field(
                f"{S.E64_SINGLE_ECG} (1..64)",
                dev_no,
                1,
                64,
                state.typed_numbers,
                "single",
            )
            with self._lock:
                state.selected_single = dev_no

        self._render_channel_test_controls(
            device,
            state,
            line,
            GiraChannelType.SINGLE_DEVICE,
            dev_no,
            scope=scope,
            channel_states=channel_states,
        )

    def _render_channel_test_controls(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        channel_type: GiraChannelType,
        chosen_no: int | None,
        *,
        scope: GiraGroupScope | None,
        channel_states: dict[tuple[int, GiraChannelType, int], GiraChannelState],
    ) -> None:
        with self._lock:
            brightness_val = state.brightness
            kelvin_val = state.kelvin
            rgbw_val = state.rgbw
            is_rgbw = state.colour_is_rgbw

        if scope == GiraGroupScope.RGB:
            is_rgbw = False
        elif scope == GiraGroupScope.RGBW:
            is_rgbw = True

        channel_no = _NO_NUMBER if chosen_no is None else chosen_no
        ch_tag = "grp" if channel_type == GiraChannelType.GROUP else "sd"
        imgui.push_id(f"ch_{ch_tag}")
        imgui.begin_disabled(chosen_no is None)
        try:
            action_buttons: tuple[
                tuple[str, Callable[[DeviceProgrammer], Awaitable[object]]], ...
            ] = (
                (
                    M.DALI_SWITCH_ON,
                    lambda prog: switch_channel(
                        prog, channel_type, channel_no, True, line=line
                    ),
                ),
                (
                    M.DALI_SWITCH_OFF,
                    lambda prog: switch_channel(
                        prog, channel_type, channel_no, False, line=line
                    ),
                ),
                (
                    M.GIRA_DALI_DIM_UP,
                    lambda prog: dimm_channel(
                        prog,
                        channel_type,
                        channel_no,
                        GiraDimmDirection.UP,
                        True,
                        line=line,
                    ),
                ),
                (
                    M.GIRA_DALI_DIM_DOWN,
                    lambda prog: dimm_channel(
                        prog,
                        channel_type,
                        channel_no,
                        GiraDimmDirection.DOWN,
                        True,
                        line=line,
                    ),
                ),
                (
                    M.DALI_STOP,
                    lambda prog: dimm_channel(
                        prog,
                        channel_type,
                        channel_no,
                        GiraDimmDirection.UP,
                        False,
                        line=line,
                    ),
                ),
            )
            for idx, (label, op) in enumerate(action_buttons):
                if idx:
                    same_line_if_fits(button_width(label))
                if imgui.button(label):
                    self._start(device, label, label, op, writes=True)

            changed_b, new_b = imgui.input_int(
                f"{M.E64_BRIGHTNESS} (0..254)", brightness_val
            )
            if changed_b:
                brightness_val = _clamp(new_b, 0, 254)
                with self._lock:
                    state.brightness = brightness_val
            same_line_if_fits(button_width(M.E64_BUS_ACTIONS["read"]))
            if imgui.button(f"{M.E64_BUS_ACTIONS['read']}##ch_b_read"):
                self._read_channel_brightness(device, line, channel_type, channel_no)
            same_line_if_fits(button_width(S.E64_APPLY))
            if imgui.button(f"{S.E64_APPLY}##ch_b_set"):
                self._start(
                    device,
                    M.E64_BRIGHTNESS,
                    M.E64_BRIGHTNESS,
                    lambda prog: set_channel_brightness(
                        prog, channel_type, channel_no, brightness_val, line=line
                    ),
                    writes=True,
                )

            last_ch = channel_states.get((line, channel_type, channel_no))
            if last_ch is not None and last_ch.brightness is not None:
                same_line_if_fits(80.0)
                imgui.text_unformatted(f"{M.E64_STATUS}: {last_ch.brightness}")

            allow_tw = scope in (None, GiraGroupScope.TW)
            allow_colour = scope in (None, GiraGroupScope.RGB, GiraGroupScope.RGBW)
            if allow_tw:
                imgui.push_id("ch_ct")
                try:
                    changed_k, new_k = imgui.input_int(
                        f"{M.E64_COLOR_TEMPERATURE} (K)", kelvin_val
                    )
                    if changed_k:
                        kelvin_val = _clamp(new_k, 1000, 20000)
                        with self._lock:
                            state.kelvin = kelvin_val
                    if imgui.button(M.E64_BUS_ACTIONS["read"]):
                        self._read_channel_colour_temp(
                            device, line, channel_type, channel_no
                        )
                    same_line_if_fits(button_width(S.E64_TEST))
                    if imgui.button(S.E64_TEST):
                        self._start(
                            device,
                            M.E64_COLOR_TEMPERATURE,
                            M.E64_COLOR_TEMPERATURE,
                            lambda prog: set_channel_colour_temp(
                                prog, channel_type, channel_no, kelvin_val, line=line
                            ),
                            writes=True,
                        )
                    if last_ch is not None and last_ch.kelvin is not None:
                        same_line_if_fits(80.0)
                        imgui.text_unformatted(f"{M.E64_STATUS}: {last_ch.kelvin} K")
                finally:
                    imgui.pop_id()

            if allow_colour:
                imgui.push_id("ch_col")
                try:
                    if scope is None:
                        if radio_button("RGB", not is_rgbw):
                            is_rgbw = False
                            with self._lock:
                                state.colour_is_rgbw = False
                        imgui.same_line()
                        if radio_button("RGBW", is_rgbw):
                            is_rgbw = True
                            with self._lock:
                                state.colour_is_rgbw = True
                    col_type = GiraColourType.RGBW if is_rgbw else GiraColourType.RGB
                    if is_rgbw:
                        changed_col, new_rgbw = imgui.input_int4(
                            "RGBW (0..255)", list(rgbw_val)
                        )
                        if changed_col:
                            rgbw_val = (
                                _clamp(new_rgbw[0], 0, 255),
                                _clamp(new_rgbw[1], 0, 255),
                                _clamp(new_rgbw[2], 0, 255),
                                _clamp(new_rgbw[3], 0, 255),
                            )
                            with self._lock:
                                state.rgbw = rgbw_val
                    else:
                        changed_col, new_rgb = imgui.input_int3(
                            "RGB (0..255)", list(rgbw_val[:3])
                        )
                        if changed_col:
                            rgbw_val = (
                                _clamp(new_rgb[0], 0, 255),
                                _clamp(new_rgb[1], 0, 255),
                                _clamp(new_rgb[2], 0, 255),
                                rgbw_val[3],
                            )
                            with self._lock:
                                state.rgbw = rgbw_val
                    if imgui.button(M.E64_BUS_ACTIONS["read"]):
                        self._read_channel_colour(
                            device,
                            line,
                            channel_type,
                            channel_no,
                            colour_type=col_type,
                        )
                    same_line_if_fits(button_width(S.E64_TEST))
                    if imgui.button(S.E64_TEST):
                        r, g, b, w = rgbw_val
                        self._start(
                            device,
                            M.E64_COLOR,
                            M.E64_COLOR,
                            lambda prog: set_channel_colour(
                                prog,
                                channel_type,
                                channel_no,
                                r,
                                g,
                                b,
                                w if col_type == GiraColourType.RGBW else 0,
                                colour_type=col_type,
                                line=line,
                            ),
                            writes=True,
                        )
                    if last_ch is not None and last_ch.colour is not None:
                        same_line_if_fits(120.0)
                        c = last_ch.colour
                        c_txt = (
                            f"{c[0]}, {c[1]}, {c[2]}, {c[3]}"
                            if last_ch.colour_type == GiraColourType.RGBW
                            else f"{c[0]}, {c[1]}, {c[2]}"
                        )
                        imgui.text_unformatted(f"{M.E64_STATUS}: {c_txt}")
                finally:
                    imgui.pop_id()
        finally:
            imgui.end_disabled()
            imgui.pop_id()

    def _render_scenes_test_tab(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        *,
        line_config: GiraLineConfig,
    ) -> None:
        with self._lock:
            scene_val = state.scene

        if line_config.scenes:
            labels = [
                (
                    f"{sc.name} ({S.DALI_SCENE} {sc.scene_no})"
                    if sc.name
                    else f"{S.DALI_SCENE} {sc.scene_no}"
                )
                for sc in line_config.scenes
            ]
            current_idx = next(
                (
                    i
                    for i, sc in enumerate(line_config.scenes)
                    if sc.scene_no == scene_val
                ),
                -1,
            )
            changed, chosen = combo(
                f"{S.E64_SCENES}##configured_scene",
                current_idx,
                labels,
            )
            if changed:
                scene_val = line_config.scenes[chosen].scene_no
                with self._lock:
                    state.scene = scene_val

        new_scene = number_field(
            f"{S.DALI_SCENE} (1..64)", scene_val, 1, 64, state.typed_numbers, "scene"
        )
        if new_scene != scene_val:
            with self._lock:
                state.scene = new_scene
        scene_no = _NO_NUMBER if new_scene is None else new_scene
        same_line_if_fits(button_width(M.E64_CALL_SCENE))
        imgui.begin_disabled(new_scene is None)
        if imgui.button(M.E64_CALL_SCENE):
            self._start(
                device,
                M.E64_CALL_SCENE,
                M.E64_CALL_SCENE,
                lambda prog: activate_scene(prog, scene_no, line=line),
                writes=True,
            )
        same_line_if_fits(button_width(M.GIRA_DALI_LEARN_SCENE))
        if imgui.button(M.GIRA_DALI_LEARN_SCENE):
            self._start(
                device,
                M.GIRA_DALI_LEARN_SCENE,
                M.GIRA_DALI_LEARN_SCENE,
                lambda prog: learn_scene(prog, scene_no, line=line),
                writes=True,
            )
        imgui.end_disabled()

    def _render_project_edit_section(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        project_line: GiraDaliProjectLine | None,
        *,
        busy: bool,
        has_ecg_name_params: bool = False,
        central_mode: bool = False,
    ) -> None:
        imgui.separator_text(S.GIRA_DALI_PROJECT_EDIT)
        imgui.begin_disabled(busy or project_line is None)
        try:
            with self._lock:
                chosen_sa = state.selected_sa
                name_val = state.name_input
                groups_val = state.groups_input
                chosen_target = state.target_sa
            sa_val = _NO_NUMBER if chosen_sa is None else chosen_sa

            if has_ecg_name_params:
                changed_name, new_name = imgui.input_text(
                    f"{M.CONFIGURE_NAME}##edit_name", name_val
                )
                if changed_name:
                    name_val = new_name
                    with self._lock:
                        state.name_input = new_name
                same_line_if_fits(button_width(S.E64_APPLY))
                imgui.begin_disabled(chosen_sa is None)
                if imgui.button(f"{S.E64_APPLY}##edit_name"):
                    self._apply_ecg_name(device, line, sa_val, name_val)
                imgui.end_disabled()

            imgui.begin_disabled(central_mode)
            changed_grp, new_grp = imgui.input_text(
                f"{S.E64_GROUPS} (1..32)", groups_val
            )
            if changed_grp:
                groups_val = new_grp
                with self._lock:
                    state.groups_input = new_grp
            same_line_if_fits(button_width(S.E64_APPLY))
            imgui.begin_disabled(chosen_sa is None)
            if imgui.button(f"{S.E64_APPLY}##edit_groups") and project_line is not None:
                self._apply_ecg_groups(device, project_line, sa_val, groups_val)
            imgui.end_disabled()
            imgui.end_disabled()

            new_target = number_field(
                f"{S.GIRA_DALI_TARGET_SA} (0..63)",
                chosen_target,
                0,
                63,
                state.typed_numbers,
                "target",
            )
            if new_target != chosen_target:
                with self._lock:
                    state.target_sa = new_target
            same_line_if_fits(button_width(S.GIRA_DALI_MOVE_OR_SWAP))
            imgui.begin_disabled(chosen_sa is None or new_target is None)
            if (
                imgui.button(S.GIRA_DALI_MOVE_OR_SWAP)
                and project_line is not None
                and new_target is not None
            ):
                self._move_or_swap_project_ecg(device, project_line, sa_val, new_target)
            imgui.end_disabled()
            same_line_if_fits(button_width(S.E64_REMOVE))
            imgui.begin_disabled(chosen_sa is None)
            if imgui.button(f"{S.E64_REMOVE}##remove_ecg") and project_line is not None:
                self._remove_project_ecg(device, project_line, sa_val)
            imgui.end_disabled()
            if chosen_sa is None:
                # The field may be in a tab that is not shown.
                reason = f"{M.E64_SHORT_ADDRESS}: {range_text(0, 63)}"
                same_line_if_fits(text_width(reason))
                imgui.push_style_color(imgui.Col_.text, status_color("error"))
                imgui.text_wrapped(reason)
                imgui.pop_style_color()
        finally:
            imgui.end_disabled()

    def _render_commissioning_section(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        project_line: GiraDaliProjectLine | None,
        *,
        busy: bool,
        can_bus: bool,
        project_id_mismatch: bool = False,
    ) -> str:
        imgui.separator_text(M.GIRA_DALI_COMMISSIONING)
        pending = ""
        imgui.begin_disabled(busy or not can_bus)
        try:
            with self._lock:
                compat = state.compat_mode
                adapt = state.adapt_brightness
            changed_c, new_c = checkbox(S.GIRA_DALI_COMPAT_MODE, compat)
            if changed_c:
                with self._lock:
                    state.compat_mode = new_c
            same_line_if_fits(text_width(S.GIRA_DALI_ADAPT_BRIGHTNESS) + 32.0)
            changed_a, new_a = checkbox(S.GIRA_DALI_ADAPT_BRIGHTNESS, adapt)
            if changed_a:
                with self._lock:
                    state.adapt_brightness = new_a

            if imgui.button(M.GIRA_DALI_SEARCH_NEW):
                if project_id_mismatch:
                    pending = "search_new"
                else:
                    self._run_commissioning_action(
                        device, line, "search_new", project_line
                    )
            same_line_if_fits(button_width(M.GIRA_DALI_SEARCH_FULL))
            if imgui.button(M.GIRA_DALI_SEARCH_FULL):
                pending = "search_full"

            same_line_if_fits(button_width(M.DALI_PROGRAM_GROUPS))
            imgui.begin_disabled(project_line is None)
            imgui.begin_disabled(self._outdated(device, state, line))
            if imgui.button(M.DALI_PROGRAM_GROUPS):
                pending = "program_groups"
            imgui.end_disabled()
            same_line_if_fits(button_width(M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES))
            if imgui.button(M.GIRA_DALI_PROGRAM_SHORT_ADDRESSES):
                pending = "program_short_addresses"
            imgui.end_disabled()

            same_line_if_fits(button_width(M.GIRA_DALI_DELETE_GROUPS))
            if imgui.button(M.GIRA_DALI_DELETE_GROUPS):
                pending = "delete_groups"
            same_line_if_fits(button_width(M.GIRA_DALI_RESET_EVGS))
            if imgui.button(M.GIRA_DALI_RESET_EVGS):
                pending = "reset_evgs"
        finally:
            imgui.end_disabled()
        return pending

    def _render_sensors_section(
        self,
        device: Device,
        state: _DeviceUi,
        line: int,
        sensors: tuple[GiraDaliControlDevice, ...],
        *,
        sensor_names: dict[int, str],
        has_sensor_name_params: bool = False,
        busy: bool,
        can_bus: bool,
    ) -> str:
        with self._lock:
            state.typing_sensor_sa = False
        if not collapsing_header(f"{S.GIRA_DALI_CONTROL_DEVICES} ({len(sensors)})"):
            return ""
        imgui.push_id("sensors")
        try:
            pending = ""
            if sensors:
                self._render_sensors_table(
                    state, line, sensors, sensor_names=sensor_names
                )
            with self._lock:
                chosen_sensor = state.selected_sensor_sa
                sensor_name_val = state.sensor_name_input
                auto_ident = state.auto_identify_sensor

            if has_sensor_name_params:
                imgui.begin_disabled(busy)
                changed_sn, new_sn = imgui.input_text(
                    f"{M.CONFIGURE_NAME}##edit_sensor_name", sensor_name_val
                )
                if changed_sn:
                    sensor_name_val = new_sn
                    with self._lock:
                        state.sensor_name_input = new_sn
                same_line_if_fits(button_width(S.E64_APPLY))
                imgui.begin_disabled(chosen_sensor is None)
                if (
                    imgui.button(f"{S.E64_APPLY}##edit_sensor_name")
                    and chosen_sensor is not None
                ):
                    self._apply_sensor_name(
                        device, line, chosen_sensor, sensor_name_val
                    )
                imgui.end_disabled()
                imgui.end_disabled()

            imgui.begin_disabled(busy or not can_bus)
            try:
                changed_ai, new_ai = checkbox(S.GIRA_DALI_AUTO_IDENTIFY, auto_ident)
                if changed_ai:
                    with self._lock:
                        state.auto_identify_sensor = new_ai

                new_sensor = number_field(
                    f"{S.GIRA_DALI_CONTROL_DEVICES} (0..63)##sensor_sa",
                    chosen_sensor,
                    0,
                    63,
                    state.typed_numbers,
                    "sensor",
                )
                typing = new_sensor is not None and number_in_progress()
                with self._lock:
                    state.typing_sensor_sa = typing
                    if new_sensor != chosen_sensor:
                        state.selected_sensor_sa = new_sensor
                        state.sensor_name_input = _name_of(sensor_names, new_sensor)
                        state.synced_sensor_name = state.sensor_name_input
                        state.synced_sensor_sa = (line, new_sensor)
                sensor_sa = _NO_NUMBER if new_sensor is None else new_sensor

                imgui.begin_disabled(new_sensor is None)
                if imgui.button(f"{M.GIRA_DALI_IDENTIFY}##sensor_ident"):
                    self._start(
                        device,
                        M.GIRA_DALI_IDENTIFY,
                        M.GIRA_DALI_IDENTIFY,
                        _identifying("sensor", line, sensor_sa, True),
                        writes=True,
                    )
                same_line_if_fits(button_width(M.DALI_STOP))
                if imgui.button(f"{M.DALI_STOP}##sensor_stop"):
                    self._start(
                        device,
                        M.DALI_STOP,
                        M.DALI_STOP,
                        _identifying("sensor", line, sensor_sa, False),
                        writes=True,
                    )
                imgui.end_disabled()
                same_line_if_fits(button_width(M.GIRA_DALI_SEARCH_SENSORS_NEW))
                if imgui.button(M.GIRA_DALI_SEARCH_SENSORS_NEW):
                    self._run_commissioning_action(
                        device, line, "search_sensors_new", None
                    )
                same_line_if_fits(button_width(M.GIRA_DALI_SEARCH_SENSORS_FULL))
                if imgui.button(M.GIRA_DALI_SEARCH_SENSORS_FULL):
                    pending = "search_sensors_full"
                same_line_if_fits(button_width(M.GIRA_DALI_RESET_SENSORS))
                if imgui.button(M.GIRA_DALI_RESET_SENSORS):
                    pending = "reset_sensors"
            finally:
                imgui.end_disabled()
            return pending
        finally:
            imgui.pop_id()

    def _render_sensors_table(
        self,
        state: _DeviceUi,
        line: int,
        sensors: tuple[GiraDaliControlDevice, ...],
        *,
        sensor_names: dict[int, str],
    ) -> None:
        headers = [
            S.SIEMENS_DALI_COL_SHORT_ADDRESS,
            M.CONFIGURE_NAME,
            S.DALI_COL_LONG_ADDRESS,
            S.E64_INSTANCE,
        ]
        flags = (
            imgui.TableFlags_.borders
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
        )
        if not begin_data_table("##gira_dali_sensors", len(headers), flags):
            return
        try:
            for header in headers:
                imgui.table_setup_column(header)
            data_table_headers()
            with self._lock:
                selected_sensor_sa = state.selected_sensor_sa
            for sensor in sensors:
                imgui.table_next_row()
                imgui.table_next_column()
                if row_selectable(
                    f"{sensor.short_address}##sensor_row_{sensor.short_address}",
                    selected_sensor_sa == sensor.short_address,
                )[0]:
                    with self._lock:
                        state.selected_sensor_sa = sensor.short_address
                        state.sensor_name_input = sensor_names.get(
                            sensor.short_address, ""
                        )
                        state.synced_sensor_name = state.sensor_name_input
                        state.synced_sensor_sa = (line, sensor.short_address)
                    selected_sensor_sa = sensor.short_address
                imgui.table_next_column()
                sensor_name = sensor_names.get(sensor.short_address, "")
                if sensor_name:
                    imgui.text_unformatted(sensor_name)
                else:
                    imgui.text_disabled("-")
                imgui.table_next_column()
                imgui.text_unformatted(f"0x{sensor.long_address_hex}")
                imgui.table_next_column()
                inst_text = ", ".join(
                    f"{i.instance}: {instance_type_label(i.instance_type)}"
                    for i in sensor.instances
                )
                imgui.text_unformatted(inst_text or "-")
        finally:
            imgui.end_table()


def _merged_ecgs(
    bus_scan: GiraDaliBusLine | None,
    project_line: GiraDaliProjectLine | None,
) -> tuple[GiraDaliEcg, ...]:
    """Return project ECGs plus any ECGs present only on the bus, sorted by short address."""
    if bus_scan is None:
        return project_line.ecgs if project_line is not None else ()
    if project_line is None:
        return bus_scan.ecgs
    by_sa: dict[int, GiraDaliEcg] = {e.short_address: e for e in project_line.ecgs}
    for ecg in bus_scan.ecgs:
        by_sa.setdefault(ecg.short_address, ecg)
    return tuple(by_sa[sa] for sa in sorted(by_sa))


__all__ = [
    "GiraDaliPanel",
    "GiraDaliRunner",
]
