"""Using the DALI (Gira) tab of a gateway without a user interface: what was read from the
gateway, what is chosen and entered, the question before an action, and the lamps and sensors
that are identified by themselves. A user interface shows the state and calls the methods, all
on the main thread. Only what comes from the gateway is written on the bus thread."""

from __future__ import annotations

import functools
import itertools
import threading
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

from xknxeditor.app.canceled_operation import gira_lock_hint
from xknxeditor.app.device import Device
from xknxeditor.app.gira_dali import (
    GiraGroupScope,
    GiraIdentification,
    GiraIdentified,
    GiraLineConfig,
    assign_single_device_sa,
    ecg_colour_capabilities,
    edit_ecg_groups,
    edit_group_members,
    gira_identifies,
    move_or_swap_project_ecg,
    parse_group_list,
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
    sync_bus_to_project,
)
from xknxeditor.app.plugins.project.gira_dali import texts
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.programming_gira_dali import (
    Action,
    GuardedOperation,
    Operation,
    Result,
    prepare_operation,
    save_programmed,
    target_of,
)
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
    activate_scene,
    compare_bus_with_project,
    dimm_channel,
    learn_scene,
    line_count,
    read_channel_brightness,
    read_channel_colour,
    read_channel_colour_temp,
    read_evg_colour,
    read_evg_colour_temp,
    read_evg_live_state,
    read_line_evg_live_states,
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
from xknxeditor.download import DeviceProgrammer

if TYPE_CHECKING:
    from xknxeditor.app.identifying import Identifies
    from xknxeditor.app.plugins.project.service import ProjectService

# Device, operation, its name, called once it has ended, whether it writes. Returns its entry in
# the queue, which tells how it ended, None when the device is gone.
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

# A number that chooses what an action reaches.
Number = Literal["lamp", "target", "group", "single", "sensor", "scene"]
RANGES: Mapping[Number, tuple[int, int]] = {
    "lamp": (0, 63),
    "target": (0, 63),
    "group": (1, 32),
    "single": (1, 64),
    "sensor": (0, 63),
    "scene": (1, 64),
}
# What is switched, dimmed and coloured: the chosen lamp, group or single device.
Light = Literal["lamp", "group", "single"]
# What is identified by itself: the chosen lamp, the chosen sensor.
Automatic = Literal["ecg", "sensor"]
_AUTOMATIC: tuple[Automatic, ...] = ("ecg", "sensor")
# The field whose number is being typed.
Typing = Automatic | None

_CHANNELS = {"group": GiraChannelType.GROUP, "single": GiraChannelType.SINGLE_DEVICE}
# What a single device of this type takes, None for one that takes everything. Others only dim.
_SCOPES = {
    6: GiraGroupScope.TW,
    7: GiraGroupScope.RGB,
    8: GiraGroupScope.RGBW,
    254: None,
}
_PROGRAM: tuple[Action, ...] = ("program_groups", "program_short_addresses")
_SENSOR_ACTIONS: tuple[Action, ...] = (
    "search_sensors_new",
    "search_sensors_full",
    "reset_sensors",
)
_NOT_ASKED: tuple[Action, ...] = ("scan", "search_sensors_new")


@dataclass(frozen=True)
class Question:
    """What the user is asked before ``action`` runs, for exactly what was chosen then. The
    answer names it by its ``number``."""

    number: int
    action: Action
    line: int
    compatibility: bool
    adapt_brightness: bool
    # What the gateway is to get, None when nothing of the project.
    project_line: GiraDaliProjectLine | None
    # What to tell besides, "" for nothing.
    warning: str

    @property
    def text(self) -> str:
        return texts.question(self.action)


@dataclass(frozen=True, slots=True)
class Saved:
    """What the project holds of a DALI line."""

    line: GiraDaliProjectLine | None
    config: GiraLineConfig
    ecg_names: Mapping[int, str]
    sensor_names: Mapping[int, str]
    group_names: Mapping[int, str]
    has_ecg_names: bool
    has_sensor_names: bool
    error: str


@dataclass
class _Values:
    """What was read of the lights of a line, by the short address, or the kind and number of the
    channel."""

    live: dict[int, GiraEvgLiveState] = field(
        default_factory=dict[int, GiraEvgLiveState]
    )
    kelvins: dict[int, GiraEvgColourTemp] = field(
        default_factory=dict[int, GiraEvgColourTemp]
    )
    colours: dict[int, GiraEvgColour] = field(default_factory=dict[int, GiraEvgColour])
    channels: dict[tuple[Light, int], GiraChannelState] = field(
        default_factory=dict[tuple[Light, int], GiraChannelState]
    )


@dataclass(frozen=True, slots=True)
class LightColours:
    """The colours a light takes."""

    kelvin: bool = False
    rgb: bool = False
    rgbw: bool = False


@dataclass(frozen=True, slots=True)
class LineState:
    """The chosen line at one moment, not mixed with what an operation ending meanwhile changes."""

    line: int
    busy: str
    error: str
    # Whether there is, or can be, a connection to the gateway.
    reachable: bool
    saved: Saved
    # None before the first scan, and when the lamps may have other addresses since.
    scan: GiraDaliBusLine | None
    outdated: bool
    # The gateway may have other groups than the scan says.
    other_groups: bool
    # None when there is nothing to compare, or the groups may be others now.
    diff: GiraDaliLineDiff | None
    other_project_id: bool
    # Those of the project, and the others on the bus.
    ecgs: tuple[GiraDaliEcg, ...]
    sensors: tuple[GiraDaliControlDevice, ...]
    # What was read, by the short address, or the kind and number of the channel.
    live: Mapping[int, GiraEvgLiveState]
    kelvins: Mapping[int, GiraEvgColourTemp]
    colours: Mapping[int, GiraEvgColour]
    channels: Mapping[tuple[Light, int], GiraChannelState]
    # The last search ended without the gateway telling how much it found.
    uncounted_search: bool
    needs_download: bool

    @property
    def central(self) -> bool:
        mode = self.saved.config.addressing_mode
        return mode is not None and mode.is_central

    @property
    def can_send(self) -> bool:
        return self.reachable and not self.busy

    @property
    def can_edit(self) -> bool:
        return self.saved.line is not None and not self.busy

    @property
    def can_sync(self) -> bool:
        """Whether the scan can be saved in the project and would change something there."""
        return (
            self.scan is not None
            and not self.busy
            and not self.other_groups
            and (self.diff is None or not self.diff.in_sync)
        )

    def ecg(self, short_address: int | None) -> GiraDaliEcg | None:
        return next((e for e in self.ecgs if e.short_address == short_address), None)


def _ecgs(
    scan: GiraDaliBusLine | None, saved: GiraDaliProjectLine | None
) -> tuple[GiraDaliEcg, ...]:
    """The ECGs of the project and those only the scan has, by short address."""
    found = {e.short_address: e for e in (scan.ecgs if scan is not None else ())}
    found |= {e.short_address: e for e in (saved.ecgs if saved is not None else ())}
    return tuple(found[sa] for sa in sorted(found))


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


class GiraDaliSession:
    """One user's work on one gateway, for its application and address.

    A command reaches what has the chosen numbers when it is called. They may have been given to
    other lamps since the state shown, such as over MCP: a user interface that does not draw and
    take the input in one step has to call ``update`` and compare first."""

    def __init__(self, sessions: GiraDaliSessions, device: Device) -> None:
        self._sessions = sessions
        self._project = sessions.project
        # Held to read or write what comes from the gateway, never while an operation is queued
        # or the project is edited: both may call back.
        self._lock = threading.Lock()
        # The queue's entry of the last operation, until how it ended was looked at.
        self._operation: QueueItem | None = None
        # Only this device of this project gets what the session sends.
        self.target = target_of(self._project, device)
        self.device = device
        self.lines = line_count(device.app.id if device.app else None)
        self.has_sensors = supports_dali2_sensors(device.app.id if device.app else None)
        self.busy = ""
        self.error = ""
        self.question: Question | None = None

        self.line = 0
        # None while what is entered is no number in its range: no action that uses it starts.
        self.numbers: dict[Number, int | None] = {
            number: low for number, (low, _) in RANGES.items()
        }
        self.name = ""
        self.groups = ""
        self.sensor_name = ""
        self.brightness = 254
        self.kelvin = 3000
        self.rgbw: tuple[int, int, int, int] = (255, 255, 255, 0)
        self.with_white = True
        self.compatibility = False
        self.adapt_brightness = True
        self.allow_multiple_groups = False
        # The line the three options were taken over for.
        self._options_line: int | None = None
        # What of the project the name and the groups were filled with last, and for which number.
        self._filled: dict[str, object] = {}

        # What was read, by line.
        self._scans: dict[int, Result] = {}
        self._values: defaultdict[int, _Values] = defaultdict(_Values)
        self._uncounted_search: int | None = None
        # The project's revision and device each line was read from, and what it was.
        self._saved: dict[int, tuple[tuple[int, int], Saved]] = {}
        # What was changed here in the project goes into the gateway with a download.
        self._changed = False
        # The gateway tells other types than the project, as of this number of its downloads.
        self._types_differ: int | None = None

        # What is identified by itself, and for which lamp or sensor that was asked last. It was
        # asked also when that failed, so that it is not tried again and again.
        self.automatic: set[Automatic] = set()
        self._asked: dict[Automatic, GiraIdentified] = {}

    # --- the state ----------------------------------------------------------

    def update(self) -> LineState:
        """Take over how the last operation ended and what has changed in the project, and give
        the state to show."""
        self.device = self._device() or self.device
        self._take_outcome()
        state = self._state()
        self._follow_project(state)
        return state

    def _device(self) -> Device | None:
        """The gateway as it is in the project now, None when it is another one or gone: with
        another address, what is sent would reach another device."""
        device = self._project.find_device_by_node_id(self.device.node_id)
        if device is None or target_of(self._project, device) != self.target:
            return None
        return device

    def _reachable(self, *, connected: bool) -> bool:
        device = self._device()
        return connected and device is not None and bool(device.individual_address)

    def _take_outcome(self) -> None:
        """Say why the last operation did not finish, also when it never reached the gateway:
        refused, canceled while it waited, or no connection to the device."""
        operation = self._operation
        if operation is None or self.busy:
            return
        self._operation = None
        with self._lock:
            if operation.state is OperationState.CANCELED:
                # What the interrupted exchange raised is only the cancellation.
                self.error = operation.message or S.OPERATION_CANCELED
            elif operation.state is OperationState.FAILED and not self.error:
                self.error = operation.message or S.OPERATION_FAILED

    def _state(self) -> LineState:
        line = self.line
        saved = self._read_saved(line)
        lamps, node_id = self._project.dali_lamps, self.device.node_id
        with self._lock:
            result = self._scans.get(line)
            busy, error = self.busy, self.error
            uncounted = self._uncounted_search == line
            read = self._values[line]
            live, kelvins = dict(read.live), dict(read.kelvins)
            colours, channels = dict(read.colours), dict(read.channels)
        # A search was started elsewhere, or one did not finish.
        outdated = result is not None and result.version != lamps.version(node_id, line)
        # Groups were programmed or deleted elsewhere, or a download wrote them.
        other_groups = result is not None and result.tables != lamps.tables_version(
            node_id, line
        )
        scan = None if result is None or outdated else result.scan
        diff = (
            compare_bus_with_project(scan, saved.line)
            if scan is not None and saved.line is not None
            else None
        )
        listed = scan or saved.line
        return LineState(
            line=line,
            busy=busy,
            error=error or saved.error,
            reachable=self._reachable(connected=self._sessions.can_reach_bus()),
            saved=saved,
            scan=scan,
            outdated=outdated,
            other_groups=other_groups,
            # What the scan says of them may be no difference any more, or a new one.
            diff=None if other_groups else diff,
            other_project_id=diff is not None and not diff.project_id_matches,
            ecgs=_ecgs(scan, saved.line),
            sensors=listed.control_devices if listed is not None else (),
            live=live,
            kelvins=kelvins,
            colours=colours,
            channels=channels,
            uncounted_search=uncounted,
            needs_download=self._needs_download(),
        )

    def _needs_download(self) -> bool:
        """Whether the gateway gets something of this tab with the next download."""
        node_id = self.device.node_id
        if self._types_differ == self._project.dali_lamps.downloads(node_id):
            return True
        # Not after an undo or a download.
        return self._changed and "parameters" in self._project.pending_downloads().get(
            node_id, ()
        )

    def _read_saved(self, line: int) -> Saved:
        device = self.device
        key = (self._project.revision, id(device))
        cached = self._saved.get(line)
        if cached is not None and cached[0] == key:
            return cached[1]
        project_line, error = None, ""
        try:
            project_line = read_project_line(device, line)
        except Exception as exc:
            # Whatever damaged data raises.
            error = str(exc) or type(exc).__name__
        config = read_line_config(device, line)
        saved = Saved(
            line=project_line,
            config=config,
            ecg_names=read_ecg_names(device, line),
            sensor_names=read_sensor_names(device, line),
            group_names={g.group_no: g.name for g in config.groups if g.name},
            has_ecg_names=bool(resolve_ecg_name_refs(device, line)),
            has_sensor_names=bool(resolve_sensor_name_refs(device, line)),
            error=error,
        )
        self._saved[line] = (key, saved)
        return saved

    def _follow_project(self, state: LineState) -> None:
        """Fill what is entered from the project: the options of a line chosen anew, and the name
        and the groups whenever another lamp or sensor is chosen or the project has others, as
        after an undo."""
        config = state.saved.config
        if self._options_line != state.line:
            self._options_line = state.line
            self.compatibility = config.compatibility_mode
            self.adapt_brightness = config.adapt_brightness
            self.allow_multiple_groups = config.allow_multiple_groups
        # Only what is configured can be chosen, where something is.
        configured: dict[Number, list[int]] = {
            "group": [g.group_no for g in config.groups],
            "single": [d.device_no for d in config.single_devices],
        }
        for number, choices in configured.items():
            if choices and self.numbers[number] not in choices:
                self.numbers[number] = choices[0]
        lamp, sensor = self.numbers["lamp"], self.numbers["sensor"]
        ecg = state.ecg(lamp)
        name = "" if lamp is None else state.saved.ecg_names.get(lamp, "")
        groups = () if ecg is None else ecg.groups
        sensor_name = "" if sensor is None else state.saved.sensor_names.get(sensor, "")
        if self._is_new("name", (state.line, lamp, name)):
            self.name = name
        if self._is_new("groups", (state.line, lamp, groups)):
            self.groups = ", ".join(map(str, groups))
        if self._is_new("sensor_name", (state.line, sensor, sensor_name)):
            self.sensor_name = sensor_name

    def _is_new(self, entry: str, source: object) -> bool:
        known = self._filled.get(entry)
        self._filled[entry] = source
        return known != source

    # --- what the user chooses and enters -----------------------------------

    def choose_line(self, line: int) -> None:
        if self.busy or not 0 <= line < self.lines or line == self.line:
            return
        self.line = line
        self.question = None
        config = self._read_saved(line).config
        if config.groups:
            self.numbers["group"] = config.groups[0].group_no
        if config.single_devices:
            self.numbers["single"] = config.single_devices[0].device_no
        self.update()

    def choose(self, number: Number, value: int | None) -> None:
        """Choose the lamp, sensor, …; none when ``value`` is not in its range."""
        low, high = RANGES[number]
        self.numbers[number] = (
            value if value is not None and low <= value <= high else None
        )
        # What was typed but not saved goes, also when the same one is chosen again.
        if number == "lamp":
            self._fill_again("name", "groups")
        elif number == "sensor":
            self._fill_again("sensor_name")
        else:
            self.update()

    def enter_brightness(self, value: int) -> None:
        self.brightness = _clamp(value, 0, 254)

    def enter_kelvin(self, value: int) -> None:
        self.kelvin = _clamp(value, 1000, 20000)

    def enter_colour(self, colour: Sequence[int]) -> None:
        """Enter red, green, blue and, if given, white."""
        red, green, blue, white = (*colour, self.rgbw[3])[:4]
        self.rgbw = (
            _clamp(red, 0, 255),
            _clamp(green, 0, 255),
            _clamp(blue, 0, 255),
            _clamp(white, 0, 255),
        )

    def identify_by_itself(self, what: Automatic, on: bool) -> None:
        """Identify the chosen lamp or sensor from now on, and each one chosen later."""
        if not on:
            self.automatic.discard(what)
        elif self._reachable(connected=self._sessions.can_reach_bus()) and (
            what == "ecg" or self.has_sensors
        ):
            self.automatic.add(what)

    def light_colours(self, state: LineState, light: Light) -> LightColours:
        number = self.numbers[light]
        config = state.saved.config
        scope: GiraGroupScope | None = None
        if light == "lamp":
            ecg = state.ecg(number)
            if ecg is not None and ecg.device_types:
                return LightColours(*ecg_colour_capabilities(ecg))
        elif light == "group":
            group = next((g for g in config.groups if g.group_no == number), None)
            scope = None if group is None else group.scope
        else:
            single = next(
                (d for d in config.single_devices if d.device_no == number), None
            )
            if single is not None:
                scope = _SCOPES.get(single.device_type, GiraGroupScope.DIM)
        match scope:
            case None:
                return LightColours(kelvin=True, rgb=True, rgbw=True)
            case GiraGroupScope.TW:
                return LightColours(kelvin=True)
            case GiraGroupScope.RGB:
                return LightColours(rgb=True)
            case GiraGroupScope.RGBW:
                return LightColours(rgbw=True)
            case GiraGroupScope.DIM:
                return LightColours()

    def uses_white(self, colours: LightColours) -> bool:
        """Whether a light gets white besides red, green and blue: never one without it."""
        return colours.rgbw and (self.with_white or not colours.rgb)

    # --- the gateway --------------------------------------------------------

    def switch_all(self, on: bool) -> None:
        line = self.update().line
        self._send(
            S.DALI_ALL_ON if on else S.DALI_ALL_OFF,
            lambda programmer: switch_evg(programmer, None, on, line=line),
        )

    def read_live_states(self) -> None:
        """Read the state of every lamp in the list."""
        state = self.update()
        lamps = [ecg.short_address for ecg in state.ecgs]
        if not lamps:
            return

        def keep(found: list[GiraEvgLiveState]) -> None:
            read = self._values[state.line]
            read.live |= {lamp.short_address: lamp for lamp in found}

        self._read(
            S.GIRA_DALI_READ_LIVE_STATE,
            lambda programmer: read_line_evg_live_states(
                programmer, line=state.line, short_addresses=lamps
            ),
            keep,
        )

    def identify(self, kind: GiraIdentification, on: bool) -> None:
        """Start or stop identifying the chosen lamp, also by its emergency light, or sensor."""
        line = self.update().line
        number = self.numbers["sensor" if kind == "sensor" else "lamp"]
        if (
            number is None
            or not self._can_send()
            or (kind == "sensor" and not self.has_sensors)
        ):
            return
        what: GiraIdentified = (kind, line, number)
        if on:
            self._identify(
                {
                    "ecg": S.DALI_BLINK,
                    "sensor": S.GIRA_DALI_IDENTIFY,
                    "emergency": S.GIRA_DALI_EMERGENCY_IDENT,
                }[kind],
                start=what,
            )
        else:
            self._identify(S.DALI_STOP, stop=(what,))

    def switch(self, light: Light, on: bool) -> None:
        line, number = self.update().line, self.numbers[light]
        if number is None:
            return
        self._send(
            S.DALI_SWITCH_ON if on else S.DALI_SWITCH_OFF,
            (lambda programmer: switch_evg(programmer, number, on, line=line))
            if light == "lamp"
            else lambda programmer: switch_channel(
                programmer, _CHANNELS[light], number, on, line=line
            ),
        )

    def dim(
        self, light: Literal["group", "single"], way: Literal["up", "down", "stop"]
    ) -> None:
        line, number = self.update().line, self.numbers[light]
        if number is None:
            return
        direction = GiraDimmDirection.DOWN if way == "down" else GiraDimmDirection.UP
        self._send(
            {
                "up": S.GIRA_DALI_DIM_UP,
                "down": S.GIRA_DALI_DIM_DOWN,
                "stop": S.DALI_STOP,
            }[way],
            lambda programmer: dimm_channel(
                programmer,
                _CHANNELS[light],
                number,
                direction,
                way != "stop",
                line=line,
            ),
        )

    def set_brightness(self, light: Light) -> None:
        line, number, value = self.update().line, self.numbers[light], self.brightness
        if number is None:
            return
        self._send(
            S.E64_BRIGHTNESS,
            (
                lambda programmer: set_evg_brightness(
                    programmer, number, value, line=line
                )
            )
            if light == "lamp"
            else lambda programmer: set_channel_brightness(
                programmer, _CHANNELS[light], number, value, line=line
            ),
        )

    def read_brightness(self, light: Light) -> None:
        """Read the brightness, of a lamp its whole state."""
        line, number = self.update().line, self.numbers[light]
        if number is None:
            return
        if light == "lamp":

            def keep(found: GiraEvgLiveState) -> None:
                self._values[line].live[found.short_address] = found

            self._read(
                S.E64_STATUS,
                lambda programmer: read_evg_live_state(
                    programmer, line=line, short_address=number, include_brightness=True
                ),
                keep,
            )
        else:
            self._read(
                S.E64_BRIGHTNESS,
                lambda programmer: read_channel_brightness(
                    programmer, _CHANNELS[light], number, line=line
                ),
                functools.partial(self._keep_channel, line, light, number),
            )

    def set_kelvin(self, light: Light) -> None:
        state, number = self.update(), self.numbers[light]
        if number is None or not self.light_colours(state, light).kelvin:
            return
        line, kelvin, brightness = state.line, self.kelvin, self.brightness
        self._send(
            S.E64_COLOR_TEMPERATURE,
            (
                lambda programmer: set_evg_colour_temp(
                    programmer, number, kelvin, brightness, line=line
                )
            )
            if light == "lamp"
            else lambda programmer: set_channel_colour_temp(
                programmer, _CHANNELS[light], number, kelvin, line=line
            ),
        )

    def read_kelvin(self, light: Light) -> None:
        state, number = self.update(), self.numbers[light]
        if number is None or not self.light_colours(state, light).kelvin:
            return
        line = state.line
        if light == "lamp":

            def keep(found: GiraEvgColourTemp) -> None:
                self._values[line].kelvins[number] = found

            self._read(
                S.E64_COLOR_TEMPERATURE,
                lambda programmer: read_evg_colour_temp(programmer, number, line=line),
                keep,
            )
        else:
            self._read(
                S.E64_COLOR_TEMPERATURE,
                lambda programmer: read_channel_colour_temp(
                    programmer, _CHANNELS[light], number, line=line
                ),
                functools.partial(self._keep_channel, line, light, number),
            )

    def _colour_type(self, state: LineState, light: Light) -> GiraColourType | None:
        """The kind of colour the light gets, None when it takes none."""
        colours = self.light_colours(state, light)
        if not (colours.rgb or colours.rgbw):
            return None
        return GiraColourType.RGBW if self.uses_white(colours) else GiraColourType.RGB

    def set_colour(self, light: Light) -> None:
        state, number = self.update(), self.numbers[light]
        kind = self._colour_type(state, light)
        if number is None or kind is None:
            return
        line, brightness = state.line, self.brightness
        red, green, blue, white = self.rgbw
        if kind is GiraColourType.RGB:
            white = 0
        self._send(
            S.E64_COLOR,
            (
                lambda programmer: set_evg_colour(
                    programmer,
                    number,
                    red,
                    green,
                    blue,
                    white,
                    brightness,
                    colour_type=kind,
                    line=line,
                )
            )
            if light == "lamp"
            else lambda programmer: set_channel_colour(
                programmer,
                _CHANNELS[light],
                number,
                red,
                green,
                blue,
                white,
                colour_type=kind,
                line=line,
            ),
        )

    def read_colour(self, light: Light) -> None:
        state, number = self.update(), self.numbers[light]
        kind = self._colour_type(state, light)
        if number is None or kind is None:
            return
        line = state.line
        if light == "lamp":

            def keep(found: GiraEvgColour) -> None:
                self._values[line].colours[number] = found

            self._read(
                S.E64_COLOR,
                lambda programmer: read_evg_colour(
                    programmer, number, colour_type=kind, line=line
                ),
                keep,
            )
        else:
            self._read(
                S.E64_COLOR,
                lambda programmer: read_channel_colour(
                    programmer, _CHANNELS[light], number, colour_type=kind, line=line
                ),
                functools.partial(self._keep_channel, line, light, number),
            )

    def _keep_channel(
        self, line: int, light: Light, number: int, found: GiraChannelState
    ) -> None:
        """Keep what was read, and of what was read before the rest."""
        channels = self._values[line].channels
        before = channels.get((light, number))
        if before is not None:
            found = replace(
                found,
                brightness=before.brightness
                if found.brightness is None
                else found.brightness,
                kelvin=before.kelvin if found.kelvin is None else found.kelvin,
                colour=before.colour if found.colour is None else found.colour,
                colour_type=before.colour_type
                if found.colour_type is None
                else found.colour_type,
            )
        channels[light, number] = found

    def call_scene(self) -> None:
        line, number = self.update().line, self.numbers["scene"]
        if number is not None:
            self._send(
                S.E64_CALL_SCENE,
                lambda programmer: activate_scene(programmer, number, line=line),
            )

    def learn_scene(self) -> None:
        line, number = self.update().line, self.numbers["scene"]
        if number is not None:
            self._send(
                S.GIRA_DALI_LEARN_SCENE,
                lambda programmer: learn_scene(programmer, number, line=line),
            )

    def can_commission(self, state: LineState, action: Action) -> bool:
        return (
            state.can_send
            and (action not in _PROGRAM or state.saved.line is not None)
            and (action != "program_groups" or not state.outdated)
            and (action not in _SENSOR_ACTIONS or self.has_sensors)
        )

    def commission(self, action: Action) -> None:
        """Scan, search, program or reset the line, or ask first (``question``)."""
        state = self.update()
        if not self.can_commission(state, action):
            return
        chosen = Question(
            self._sessions.number(),
            action,
            state.line,
            self.compatibility,
            self.adapt_brightness,
            state.saved.line if action in _PROGRAM else None,
            # The question before a search for new ones says it itself.
            S.GIRA_DALI_PROJECT_ID_MISMATCH
            if state.other_project_id and action != "search_new"
            else "",
        )
        if action in _NOT_ASKED or (
            action == "search_new" and not state.other_project_id
        ):
            self._commission(chosen)
        else:
            self.question = chosen

    def answer(self, number: int, yes: bool) -> None:
        """Answer the question ``number``: run its action, or drop it. Nothing happens when it is
        no longer the current ``question``, and it stays open while nothing can be sent."""
        state = self.update()
        asked = self.question
        if asked is None or asked.number != number or (yes and not state.can_send):
            return
        self.question = None
        if not yes or (asked.action == "program_groups" and state.outdated):
            # A search ran while the question was open; the state asks for a scan.
            return
        if asked.project_line is not None and asked.project_line != state.saved.line:
            self.error = S.TAKEOVER_DEVICE_CHANGED
            return
        self._commission(asked)

    def _commission(self, chosen: Question) -> None:
        operation = prepare_operation(
            self._project,
            self.device,
            chosen.action,
            line=chosen.line,
            project_line=chosen.project_line,
            compatibility=chosen.compatibility,
            adapt_brightness=chosen.adapt_brightness,
        )
        results: list[Result] = []

        async def execute(programmer: DeviceProgrammer) -> GiraDaliBusLine:
            result = await operation(programmer)
            self._keep_scan(operation.line, result)
            results.append(result)
            return result.scan

        self._start(
            operation.text,
            execute,
            writes=operation.writes,
            finish=functools.partial(self._save_programmed, operation, results),
        )

    def _keep_scan(self, line: int, result: Result) -> None:
        """Keep the scan, and drop what was read from the line before it."""
        with self._lock:
            self._scans[line] = result
            if result.search is not None and result.search.total_found is None:
                self._uncounted_search = line
            self._values.pop(line, None)

    def _save_programmed(self, operation: Operation, results: list[Result]) -> None:
        """Save what programming read back, also while the gateway is not shown."""
        if operation.programmed is None or not results:
            return
        saved = save_programmed(operation, results[0])
        if saved is not None:
            self._synced(saved)

    def _can_send(self) -> bool:
        return not self.busy and self._reachable(
            connected=self._sessions.can_reach_bus()
        )

    def _send(
        self, text: str, op: Callable[[DeviceProgrammer], Awaitable[object]]
    ) -> None:
        if self._can_send():
            self._start(text, op, writes=True)

    def _read[T](
        self,
        text: str,
        op: Callable[[DeviceProgrammer], Awaitable[T]],
        keep: Callable[[T], None],
    ) -> None:
        async def execute(programmer: DeviceProgrammer) -> T:
            found = await op(programmer)
            with self._lock:
                keep(found)
            return found

        if self._can_send():
            self._start(text, execute, writes=False)

    def _identify(
        self,
        text: str,
        *,
        stop: Sequence[GiraIdentified] = (),
        start: GiraIdentified | None = None,
    ) -> None:
        """Stop the identifications ``stop``, then begin ``start``."""

        async def execute(programmer: DeviceProgrammer) -> None:
            for what in stop:
                await set_identifying(programmer, what, False)
            if start is not None:
                await set_identifying(programmer, start, True)

        self._start(
            text,
            execute,
            writes=True,
            identifies=gira_identifies(
                start=() if start is None else (start,), stop=stop
            ),
        )

    def _start(
        self,
        text: str,
        op: Callable[[DeviceProgrammer], Awaitable[object]],
        *,
        writes: bool,
        identifies: Identifies | None = None,
        finish: Callable[[], None] = lambda: None,
    ) -> None:
        """Queue ``op``; the caller has checked that nothing runs. ``finish`` is called on the
        main thread once it has ended."""
        with self._lock:
            self.busy = text
            self.error = ""
            self._uncounted_search = None
            self._operation = None

        async def execute(programmer: DeviceProgrammer) -> object:
            try:
                return await op(programmer)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                if hint := gira_lock_hint(exc):
                    error = f"{error} {hint}"
                with self._lock:
                    self.error = error
                raise

        def ended() -> None:
            self.busy = ""
            finish()

        try:
            self._operation = self._sessions.run(
                self.device,
                GuardedOperation(self._project, self.target, execute, identifies),
                text,
                ended,
                writes,
            )
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            self.busy = ""

    # --- identifying by itself ----------------------------------------------

    def follow(self, *, connected: bool, typing: Typing) -> None:
        """Identify the lamp and the sensor chosen now, and no longer those before. Each needs
        the gateway for itself: the other one waits for the next call."""
        if not self._reachable(connected=connected):
            # Not started again by itself once there is a connection.
            self.automatic.clear()
            self._asked.clear()
            return
        for kind in _AUTOMATIC:
            if self.busy:
                return
            on = kind in self.automatic
            if on and typing == kind:
                # Nothing starts for a part of a number.
                continue
            number = self.numbers["lamp" if kind == "ecg" else "sensor"]
            start: GiraIdentified | None = (
                (kind, self.line, number) if on and number is not None else None
            )
            before = self._asked.get(kind)
            if start == before:
                continue
            if start is None:
                del self._asked[kind]
                text = S.DALI_STOP
            else:
                self._asked[kind] = start
                text = S.DALI_BLINK if kind == "ecg" else S.GIRA_DALI_IDENTIFY
            self._identify(text, stop=() if before is None else (before,), start=start)

    def leave(self, *, connected: bool) -> None:
        """Stop what was started by itself, as the gateway is not shown any more."""
        self.question = None
        self.automatic.clear()
        reachable = self._reachable(connected=connected)
        if not self._asked or (reachable and self.busy):
            return  # what runs is waited for
        stop = [self._asked[kind] for kind in _AUTOMATIC if kind in self._asked]
        self._asked.clear()
        if reachable:
            self._identify(S.DALI_STOP, stop=stop)

    # --- the project --------------------------------------------------------

    def sync_to_project(self) -> None:
        """Save the scan in the project."""
        state = self.update()
        if state.scan is None or not state.can_sync:
            return
        scan = state.scan
        synced = self._change_project(
            lambda: sync_bus_to_project(
                self._project, self.device, scan, label=S.GIRA_DALI_SYNC_LABEL
            )
        )
        if synced is not None:
            self._synced(synced)

    def _synced(self, synced: tuple[int, tuple[int, ...]]) -> None:
        """Keep what ``sync_bus_to_project`` returned."""
        changed, kept_types = synced
        if changed:
            self._changed = True
        if kept_types:
            # The gateway gets the types of the ECGs with the download.
            self._types_differ = self._project.dali_lamps.downloads(self.device.node_id)

    def _change_project[T](self, change: Callable[[], T]) -> T | None:
        """Returns None, with the reason in ``error``, when the change was refused."""
        try:
            if self._device() is None:
                raise ValueError(S.TAKEOVER_DEVICE_CHANGED)
            changed = change()
        except ValueError as exc:
            self.error = str(exc)
            return None
        self.error = ""
        return changed

    def _edit(self, edit: Callable[[], bool]) -> bool:
        """Change the project with ``edit``, which returns whether anything changed. Returns
        False when it was refused."""
        changed = self._change_project(edit)
        if changed is None:
            return False
        self._changed = self._changed or changed
        return True

    def _fill_again(self, *entries: str) -> None:
        """Enter what the project has now, instead of what was typed."""
        for entry in entries:
            self._filled.pop(entry, None)
        self.update()

    def rename_lamp(self) -> None:
        """Save the entered name of the chosen lamp."""
        state, lamp = self.update(), self.numbers["lamp"]
        if (
            lamp is not None
            and state.can_edit
            and self._edit(
                lambda: bool(
                    save_ecg_name(
                        self._project,
                        self.device,
                        state.line,
                        lamp,
                        self.name,
                        label=S.GIRA_DALI_EDIT_LABEL,
                    )
                )
            )
        ):
            self._fill_again("name", "groups")

    def rename_sensor(self) -> None:
        """Save the entered name of the chosen sensor."""
        state, sensor = self.update(), self.numbers["sensor"]
        if (
            sensor is not None
            and not state.busy
            and self._edit(
                lambda: bool(
                    save_sensor_name(
                        self._project,
                        self.device,
                        state.line,
                        sensor,
                        self.sensor_name,
                        label=S.GIRA_DALI_EDIT_LABEL,
                    )
                )
            )
        ):
            self._fill_again("sensor_name")

    def save_groups(self) -> None:
        """Put the chosen lamp in the entered groups, and in no others."""
        state, lamp = self.update(), self.numbers["lamp"]
        if (
            lamp is not None
            and state.can_edit
            and self._edit(
                lambda: (
                    edit_ecg_groups(
                        self._project,
                        self.device,
                        state.line,
                        lamp,
                        parse_group_list(self.groups),
                        allow_multiple_groups=self.allow_multiple_groups,
                        label=S.GIRA_DALI_EDIT_LABEL,
                    )
                    != state.saved.line
                )
            )
        ):
            self._fill_again("name", "groups")

    def move_or_swap(self) -> None:
        """Give the chosen lamp the target's short address, which a lamp there swaps with it."""
        state = self.update()
        lamp, target = self.numbers["lamp"], self.numbers["target"]
        if lamp is None or target is None or not state.can_edit:
            return

        def edit() -> bool:
            move_or_swap_project_ecg(
                self._project,
                self.device,
                state.line,
                lamp,
                target,
                label=S.GIRA_DALI_EDIT_LABEL,
            )
            return lamp != target

        if self._edit(edit):
            self.numbers["lamp"] = target
            self._fill_again("name", "groups")

    def remove_lamp(self) -> None:
        """Take the chosen lamp out of the project."""
        state, lamp = self.update(), self.numbers["lamp"]
        if (
            lamp is not None
            and state.can_edit
            and self._edit(
                lambda: (
                    remove_project_ecg(
                        self._project,
                        self.device,
                        state.line,
                        lamp,
                        label=S.GIRA_DALI_EDIT_LABEL,
                    )
                    != state.saved.line
                )
            )
        ):
            self._fill_again("name", "groups")

    def can_join(self, state: LineState, group: int) -> bool:
        """Whether the chosen lamp is one of the project that is not in the group."""
        lamp = self.numbers["lamp"]
        return (
            lamp is not None
            and state.saved.line is not None
            and state.saved.line.ecg_by_short_address(lamp) is not None
            and lamp not in state.saved.line.groups.get(group, ())
        )

    def add_to_group(self, group: int) -> None:
        """Put the chosen lamp in the group."""
        state, lamp = self.update(), self.numbers["lamp"]
        if lamp is None or not state.can_edit or not self.can_join(state, group):
            return
        assert state.saved.line is not None
        members = (*state.saved.line.groups.get(group, ()), lamp)
        self._set_members(
            state, group, members, allow_multiple_groups=self.allow_multiple_groups
        )

    def take_out_of_group(self, group: int, short_address: int) -> None:
        state = self.update()
        if state.saved.line is None or not state.can_edit:
            return
        before = state.saved.line.groups.get(group, ())
        if short_address in before:
            self._set_members(
                state, group, tuple(sa for sa in before if sa != short_address)
            )

    def _set_members(
        self,
        state: LineState,
        group: int,
        members: tuple[int, ...],
        *,
        allow_multiple_groups: bool | None = None,
    ) -> None:
        if self._edit(
            lambda: (
                edit_group_members(
                    self._project,
                    self.device,
                    state.line,
                    group,
                    members,
                    allow_multiple_groups=allow_multiple_groups,
                    label=S.GIRA_DALI_EDIT_LABEL,
                )
                != state.saved.line
            )
        ):
            self._fill_again("name", "groups")

    def can_become_single(self, state: LineState, single: int) -> bool:
        """Whether the chosen lamp is one of the project that the single device does not have."""
        lamp = self.numbers["lamp"]
        return (
            lamp is not None
            and state.saved.line is not None
            and state.saved.line.ecg_by_short_address(lamp) is not None
            and any(
                d.device_no == single and (d.short_address != lamp or not d.assigned)
                for d in state.saved.config.single_devices
            )
        )

    def assign_to_single(self, single: int) -> None:
        """Give the single device the chosen lamp."""
        state, lamp = self.update(), self.numbers["lamp"]
        if state.can_edit and self.can_become_single(state, single):
            self._edit(
                lambda: bool(
                    assign_single_device_sa(
                        self._project,
                        self.device,
                        state.line,
                        single,
                        lamp,
                        label=S.GIRA_DALI_EDIT_LABEL,
                    )
                )
            )


@dataclass
class GiraDaliSessions:
    """The sessions of one user interface, one per gateway, until another project opens."""

    run: GiraDaliRunner
    project: ProjectService
    can_reach_bus: Callable[[], bool]
    _for: int | None = None
    _sessions: dict[int, GiraDaliSession] = field(
        default_factory=dict[int, GiraDaliSession]
    )
    _numbers: Iterator[int] = field(default_factory=lambda: itertools.count(1))

    def number(self) -> int:
        """A number that no question had before."""
        return next(self._numbers)

    def _forget_other_project(self) -> None:
        """Its device with the same node id is another one."""
        if self.project.generation != self._for:
            self._sessions.clear()
            self._for = self.project.generation

    def of(self, device: Device) -> GiraDaliSession:
        """The session of a gateway; a new one after its application or address changed. What
        still runs for the old one is not shown in the new one."""
        self._forget_other_project()
        session = self._sessions.get(device.node_id)
        if session is None or session.target != target_of(self.project, device):
            session = self._sessions[device.node_id] = GiraDaliSession(self, device)
        session.device = device
        return session

    def identify_shown(
        self, shown: Mapping[GiraDaliSession, Typing], *, connected: bool
    ) -> None:
        """Start, move and stop what is identified by itself. Called regularly on the main
        thread, with the sessions ``shown`` now and the field in each whose number is being
        typed: what has to wait is done by a later call."""
        with self.project.reading() as held:
            if not held:
                return  # whether a gateway is still there is not known now
            self._forget_other_project()
            for session in list(self._sessions.values()):
                if session in shown:
                    session.follow(connected=connected, typing=shown[session])
                else:
                    session.leave(connected=connected)
