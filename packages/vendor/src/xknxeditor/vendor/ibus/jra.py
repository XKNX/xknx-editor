"""ABB Blind/Roller Shutter Actuators JRA/S.

Every request is written into property 201 of object 5 from element 1, a scene command from
element 2. A read request is answered in the same property: a return code (2 when done, 1 when
busy, higher for an error), the output, a zero and the data. A command makes an output act as
if a telegram had been received on one of its communication objects: request 10 (11 for forced
operation and block), the object number little endian and 30 higher per output, then the value
little endian. Request 11 with an alarm code instead of the object sets a weather alarm, which
is common to all outputs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, CONTROL4, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Action,
    Choice,
    Column,
    Device,
    Edits,
    Field,
    IbusError,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Product,
    Row,
    Table,
    Value,
    Values,
)

OBJECT_INDEX = 5
PROPERTY_ID = 201
SCENE_COUNT = 64

_OBJECTS_PER_OUTPUT = 30
_SIMULATE, _SAFETY = 10, 11
_STATUS, _AUTOMATIC, _TIMES, _SCENES = 80, 81, 82, 83
_BUSY, _DONE = 1, 2
_SCENE_START = 2

# Communication objects of the first output.
_MOVE, _STEP, _LIMITED_RANGE, _HEIGHT, _SLAT = 10, 11, 12, 13, 14
_CALL_POSITION, _SET_POSITION = (15, 16), (17, 18)
_REFERENCE, _SCENE = 19, 20
_HEIGHT_FOR_SUN, _SLAT_FOR_SUN, _ROOM_TEMPERATURE = 23, 24, 28
# Object and bit in the automatic status of each simulated input.
_INPUTS = {
    "automatic": (21, 0x01),
    "sun": (22, 0x02),
    "presence": (25, 0x04),
    "heating": (26, 0x08),
    "cooling": (27, 0x10),
}
_HEATING_COOLING_INPUTS = frozenset({"presence", "heating", "cooling"})
_AUTOMATIC_DISABLED = 0x20
# Object and bit in the alarm byte of the status.
_SAFETY_OBJECTS = {"forced_operation": (32, 0x40), "block": (31, 0x20)}
# Alarm code and bit in the alarm byte of the status.
_WEATHER_ALARMS = {
    "wind_alarm_1": (4, 0x01),
    "wind_alarm_2": (5, 0x02),
    "wind_alarm_3": (6, 0x04),
    "rain_alarm": (7, 0x08),
    "frost_alarm": (8, 0x10),
}

BLINDS, SHUTTER, FLAP = 0, 1, 2
_FORCED_ONE_BIT = 2

OPERATING_MODES = (
    Label("Control with slat adjustment (blinds)"),
    Label("Control without slat adjustment (roller shutter)"),
    Label("Ventilation flaps, switching mode"),
    Label("Unused"),
)
NOT_A_DRIVE = Label("The output is not in blind or roller shutter mode")
REFERENCE_MOVEMENT = Label(
    "Travel detection is off in the parameters, so the output makes a reference "
    "movement instead"
)


@dataclass(frozen=True)
class ChannelStatus:
    """The answer to request 80."""

    mode: int
    automatic_enabled: bool
    heating_cooling_enabled: bool
    forced_mode: int
    scenes_enabled: bool
    block_enabled: bool
    manual_operation: bool
    heating_cooling_active: bool
    sun_protection: bool
    motor_error: bool
    motor_in_motion: bool
    height_valid: bool
    slat_valid: bool
    limited_range_active: bool
    direct_operation_enabled: bool
    alarms: int
    height: int
    slat: int
    travel_detection: bool
    positions_enabled: bool
    inverted: bool
    limit_mode: int

    @property
    def drives(self) -> bool:
        """The output drives a blind or a roller shutter."""
        return self.mode in (BLINDS, SHUTTER)

    @property
    def flap_open(self) -> bool:
        return self.height != 0 if self.inverted else self.height == 0


def parse_status(answer: bytes) -> ChannelStatus:
    # The last byte only comes with a ten-byte answer.
    b3, b4, b5, b6, height, slat = answer[3:9]
    b9 = answer[9] if len(answer) > 9 else 0
    return ChannelStatus(
        mode=b3 & 0x03,
        automatic_enabled=bool(b3 & 0x04),
        heating_cooling_enabled=bool(b3 & 0x08),
        forced_mode=(b3 & 0x30) >> 4,
        scenes_enabled=bool(b3 & 0x40),
        block_enabled=bool(b3 & 0x80),
        manual_operation=bool(b4 & 0x01),
        heating_cooling_active=bool(b4 & 0x40),
        sun_protection=bool(b4 & 0x80),
        motor_error=bool(b5 & 0x01),
        motor_in_motion=bool(b5 & 0x02),
        height_valid=bool(b5 & 0x04),
        slat_valid=bool(b5 & 0x08),
        limited_range_active=bool(b5 & 0x20),
        direct_operation_enabled=bool(b5 & 0x40),
        alarms=b6,
        height=height,
        slat=slat,
        travel_detection=bool(b9 & 0x01),
        positions_enabled=bool(b9 & 0x02),
        inverted=bool(b9 & 0x10),
        limit_mode=(b9 & 0x60) >> 5,
    )


@dataclass(frozen=True)
class AutomaticStatus:
    """The answer to request 81."""

    flags: int
    height: int
    slat: int
    room_temperature: float


def parse_automatic(answer: bytes) -> AutomaticStatus:
    word = int.from_bytes(answer[6:8], "little")
    return AutomaticStatus(answer[3], answer[4], answer[5], round(dpt9_value(word), 2))


@dataclass(frozen=True)
class Times:
    """The answer to request 82: travel times in seconds, the slat turn time in ms."""

    up: float
    down: float
    slat_turn: int
    slat_steps: int


def parse_times(answer: bytes) -> Times:
    return Times(
        int.from_bytes(answer[3:5], "little") / 10,
        int.from_bytes(answer[5:7], "little") / 10,
        int.from_bytes(answer[7:9], "little"),
        answer[9],
    )


def dpt9_word(value: float) -> int:
    """A two-byte float: the smallest exponent the mantissa fits with."""
    for exponent in range(16):
        mantissa = round(value * 100 / (1 << exponent))
        if -2048 <= mantissa <= 2047:
            return (mantissa & 0x800) << 4 | exponent << 11 | mantissa & 0x7FF
    raise ValueError("Value out of range")


def dpt9_value(word: int) -> float:
    mantissa = word & 0x7FF
    if word & 0x8000:
        mantissa -= 2048
    return 0.01 * mantissa * (1 << (word >> 11 & 0xF))


def _percent(raw: int) -> int:
    return round(100 * raw / 255)


def _raw(percent: int) -> int:
    return percent * 255 // 100


def _object(output: int, number: int) -> bytes:
    return (number + _OBJECTS_PER_OUTPUT * output).to_bytes(2, "little")


def command(
    output: int, number: int, value: bytes, *, request: int = _SIMULATE
) -> bytes:
    """Simulate a telegram with ``value`` (up to four bytes, little endian) on object
    ``number`` of ``output``."""
    return bytes((request,)) + _object(output, number) + value.ljust(4, b"\0")


def scene_command(output: int, scene: int, *, store: bool) -> bytes:
    return command(output, _SCENE, bytes(((scene - 1) | (0x80 if store else 0),)))


async def _ask(bus: Bus, request: bytes, size: int, output: int) -> bytes:
    await bus.write(OBJECT_INDEX, PROPERTY_ID, request)
    answer = await bus.read(OBJECT_INDEX, PROPERTY_ID, count=len(request))
    name = f"request {request[0]} for output {output + 1}"
    if len(answer) < size:
        raise IbusError(f"The blind actuator did not answer {name}")
    if answer[0] == _BUSY:
        raise IbusError(f"The blind actuator is busy and did not answer {name}")
    if answer[0] != _DONE:
        raise IbusError(f"The blind actuator refused {name} with code {answer[0]}")
    if answer[1] != output:
        raise IbusError(
            f"The blind actuator answered {name} with the data of output {answer[1] + 1}"
        )
    return answer


async def read_status(bus: Bus, output: int) -> ChannelStatus:
    return parse_status(await _ask(bus, bytes((_STATUS, output)) + bytes(8), 9, output))


async def read_automatic(bus: Bus, output: int) -> AutomaticStatus:
    return parse_automatic(
        await _ask(bus, bytes((_AUTOMATIC, output)) + bytes(6), 8, output)
    )


async def read_times(bus: Bus, output: int) -> Times:
    return parse_times(await _ask(bus, bytes((_TIMES, output)) + bytes(8), 10, output))


async def read_scenes(bus: Bus, output: int) -> tuple[int, ...]:
    """The scenes enabled for the output, from 1."""
    mask = b""
    for half in (0, 1):
        answer = await _ask(
            bus, bytes((_SCENES, output, 0, half)) + bytes(4), 8, output
        )
        mask += answer[4:8]
    return tuple(n + 1 for n in range(SCENE_COUNT) if mask[n // 8] >> (n % 8) & 1)


async def set_weather_alarm(bus: Bus, code: int, active: bool) -> None:
    """Set a weather alarm of all outputs; the answer read back carries nothing."""
    request = bytes((_SAFETY, code, 0, int(active), 0, 0, 0))
    await bus.write(OBJECT_INDEX, PROPERTY_ID, request)
    await bus.read(OBJECT_INDEX, PROPERTY_ID, count=len(request))


def status_values(
    status: ChannelStatus, *, manual: bool, motor: bool
) -> dict[str, Value]:
    values: dict[str, Value] = {
        "operating_mode": OPERATING_MODES[status.mode],
        "weather_safety_alarm": bool(status.alarms & 0x7F),
    }
    if manual:
        values["manual_operation"] = status.manual_operation
    if status.mode == FLAP:
        values["output_inverted"] = status.inverted
        values["flap_open"] = status.flap_open
        return values
    values["automatic_sun_protection"] = status.sun_protection
    values["heating_cooling_active"] = status.heating_cooling_active
    values["motor_in_motion"] = status.motor_in_motion
    if motor:
        values["motor_error"] = status.motor_error
    return values


def alarm_values(status: ChannelStatus) -> dict[str, Value]:
    return {
        key: bool(status.alarms & bit)
        for key, (_, bit) in (*_WEATHER_ALARMS.items(), *_SAFETY_OBJECTS.items())
    }


def position_values(status: ChannelStatus, times: Times) -> dict[str, Value]:
    values: dict[str, Value] = {
        "height": _percent(status.height),
        "height_valid": status.height_valid,
        "upper_end_position": status.height == 0,
        "lower_end_position": status.height == 255,
        "limited_travel_range": status.limited_range_active,
        "travel_time_up": times.up,
        "travel_time_down": times.down,
    }
    if status.mode == BLINDS:
        values |= {
            "slat": _percent(status.slat),
            "slat_valid": status.slat_valid,
            "slat_turn_time": times.slat_turn,
            "slat_steps": times.slat_steps,
        }
    return values


def automatic_values(
    status: ChannelStatus, automatic: AutomaticStatus
) -> dict[str, Value]:
    values: dict[str, Value] = {
        "automatic_enabled": status.automatic_enabled,
        "automatic_control_disabled": bool(automatic.flags & _AUTOMATIC_DISABLED),
        "direct_control_blocked": not status.direct_operation_enabled,
        "height_for_sun": _percent(automatic.height),
        "heating_cooling_enabled": status.heating_cooling_enabled,
        "room_temperature": automatic.room_temperature,
    }
    if status.mode == BLINDS:
        values["slat_for_sun"] = _percent(automatic.slat)
    return values


def input_values(automatic: AutomaticStatus) -> dict[str, Value]:
    return {key: bool(automatic.flags & bit) for key, (_, bit) in _INPUTS.items()}


_ACTIVE = (Column("active", "Active"),)
_HEIGHT_PARAM = Param("height", "Height", maximum=255)
_SLAT_PARAM = Param("slat", "Slat", maximum=255)
_SUN_HEIGHT_PARAM = Param("height", "Height", maximum=100, unit="%")
_SUN_SLAT_PARAM = Param("slat", "Slat", maximum=100, unit="%")
_POSITION_PARAM = Param(
    "position",
    "Position",
    "choice",
    choices=(
        Choice(1, "Position 1"),
        Choice(2, "Position 2"),
        Choice(3, "Position 3"),
        Choice(4, "Position 4"),
    ),
)

_POSITION_FIELDS = (
    Field("height", "Current Position Height", "%"),
    Field("height_valid", "Position Valid"),
    Field("slat", "Current Position Slat", "%"),
    Field("slat_valid", "Slat Valid"),
    Field("upper_end_position", "Upper End Position"),
    Field("lower_end_position", "Lower End Position"),
    Field("limited_travel_range", "Limited Travel Range"),
)
_TIME_FIELDS = (
    Field("travel_time_up", "Total Travel Time Up", "s"),
    Field("travel_time_down", "Total Travel Time Down", "s"),
    Field("slat_turn_time", "Total Duration for Turning Slats", "ms"),
    Field("slat_steps", "Number of Steps to Turn Slats"),
)
_ALARM_FIELDS = (
    Field("wind_alarm_1", "Wind Alarm 1"),
    Field("wind_alarm_2", "Wind Alarm 2"),
    Field("wind_alarm_3", "Wind Alarm 3"),
    Field("rain_alarm", "Rain Alarm"),
    Field("frost_alarm", "Frost Alarm"),
    Field("forced_operation", "Forced Operation"),
    Field("block", "Block"),
)
_AUTOMATIC_FIELDS = (
    Field("automatic_enabled", "Automatic Enabled"),
    Field("automatic_control_disabled", "Automatic Control Disabled"),
    Field("direct_control_blocked", "Direct Control Blocked"),
    Field("height_for_sun", "Current Position Height for Sun", "%"),
    Field("slat_for_sun", "Current Position Slat for Sun", "%"),
    Field("heating_cooling_enabled", "Heating/Cooling Enabled"),
    Field("room_temperature", "Current Room Temperature", "°C"),
)
_INPUT_FIELDS = (
    Field("automatic", "Automatic Control"),
    Field("sun", "Sun"),
    Field("presence", "Presence"),
    Field("heating", "Heating"),
    Field("cooling", "Cooling"),
)
INPUT_NAMES = {f.key: Label(f.label) for f in _INPUT_FIELDS}
ALARM_NAMES = {f.key: Label(f.label) for f in _ALARM_FIELDS}

_CONTROL_ACTIONS = (
    Action("move_up", "Move Up"),
    Action("move_down", "Move Down"),
    Action("step_up", "Step Up"),
    Action("stop", "Stop"),
    Action("step_down", "Step Down"),
    Action("move_to_height", "Move to Height", (_HEIGHT_PARAM,)),
    Action("move_to_slat", "Move to Slat", (_SLAT_PARAM,)),
)
_LIMITED_RANGE_ACTIONS = (
    Action("activate_limited_travel_range", "Activate Limited Travel Range"),
    Action("deactivate_limited_travel_range", "Deactivate Limited Travel Range"),
)
_ALARMS_PAGE = Page(
    "alarms",
    "Weather/Safety Alarms",
    (
        Table(
            "safety",
            "Weather/Safety Alarms",
            _ACTIVE,
            actions=(
                Action("activate_safety", "Activate"),
                Action("deactivate_safety", "Deactivate"),
            ),
        ),
        Table(
            "weather",
            "General Weather Alarms for All Channels",
            _ACTIVE,
            actions=(
                Action("activate_weather", "Activate"),
                Action("deactivate_weather", "Deactivate"),
            ),
        ),
    ),
)
_AUTOMATIC_PAGE = Page(
    "automatic",
    "Automatic Control",
    (
        Values("automatic", "Automatic Control", _AUTOMATIC_FIELDS),
        Table(
            "inputs",
            "Inputs",
            _ACTIVE,
            actions=(
                Action("activate_input", "Activate"),
                Action("deactivate_input", "Deactivate"),
            ),
        ),
    ),
    (
        Action(
            "change_height_for_sun",
            "Change Position Height for Sun",
            (_SUN_HEIGHT_PARAM,),
        ),
        Action(
            "change_slat_for_sun", "Change Position Slat for Sun", (_SUN_SLAT_PARAM,)
        ),
        Action(
            "simulate_room_temperature",
            "Simulate Room Temperature",
            (Param("temperature", "Temperature", maximum=40, default=20, unit="°C"),),
        ),
    ),
)


def _columns(fields: tuple[Field, ...]) -> tuple[Column, ...]:
    return tuple(Column(f.key, f.label, f.unit) for f in fields)


@dataclass(frozen=True)
class Variant:
    """What the status of an application shows."""

    travel_detection: bool
    manual_status: bool
    motor_status: bool


class BlindActuator(Device):
    """A JRA/S; scenes come with application version 1.2."""

    def __init__(self, product: Product, version: int, variant: Variant) -> None:
        super().__init__(product, version)
        self.variant = variant
        self.scenes = version >= 0x12
        status_fields = (
            Field("operating_mode", "Operating Mode"),
            Field("weather_safety_alarm", "Weather/Safety Alarm"),
            *(
                (Field("manual_operation", "Manual Operation"),)
                if variant.manual_status
                else ()
            ),
            Field("automatic_sun_protection", "Automatic Sun Protection"),
            Field("heating_cooling_active", "Heating/Cooling Automatic"),
            Field("motor_in_motion", "Motor in Motion"),
            *((Field("motor_error", "Motor Error"),) if variant.motor_status else ()),
            Field("output_inverted", "Output Inverted"),
            Field("flap_open", "Flap Open/Output On"),
        )
        reference = Action(
            "reference",
            "Trigger Travel Detection"
            if variant.travel_detection
            else "Trigger Reference Movement",
        )
        self._pages = (
            Page(
                "status",
                "Status of Output",
                (Values("output", "Status of Output", status_fields),),
                (
                    Action("switch_on", "Switch Output On"),
                    Action("switch_off", "Switch Output Off"),
                ),
            ),
            Page(
                "control",
                "Control",
                (
                    Values("position", "Current Position", _POSITION_FIELDS),
                    Values("times", "Travel Times", _TIME_FIELDS),
                ),
                (*_CONTROL_ACTIONS, reference, *_LIMITED_RANGE_ACTIONS),
            ),
            Page(
                "positions",
                "Positions 1..4 / Scene",
                (
                    Values(
                        "positions",
                        "Positions 1..4 / Scene",
                        (
                            Field("positions_enabled", "Positions Enabled"),
                            *(
                                (Field("scenes_enabled", "Scenes Enabled"),)
                                if self.scenes
                                else ()
                            ),
                        ),
                    ),
                    *(
                        (
                            Table(
                                "scenes",
                                "Scenes",
                                (),
                                actions=(
                                    Action("recall_scene", "Recall"),
                                    Action(
                                        "store_scene",
                                        "Store",
                                        confirm=(
                                            "Store the current position of the output "
                                            "in the scene?"
                                        ),
                                    ),
                                ),
                            ),
                        )
                        if self.scenes
                        else ()
                    ),
                ),
                (
                    Action("move_to_position", "Move to Position", (_POSITION_PARAM,)),
                    Action(
                        "set_position",
                        "Set Position",
                        (_POSITION_PARAM,),
                        confirm=(
                            "Store the current position of the output as the selected "
                            "position?"
                        ),
                    ),
                ),
            ),
            _AUTOMATIC_PAGE,
            _ALARMS_PAGE,
            Page(
                "all",
                "All",
                (
                    Table("status", "Status of Output", _columns(status_fields)),
                    Table("alarms", "Weather/Safety Alarms", _columns(_ALARM_FIELDS)),
                    Table(
                        "control",
                        "Position / Control Blinds / Roller Shutter",
                        _columns(_POSITION_FIELDS + _TIME_FIELDS),
                    ),
                    Table(
                        "automatic",
                        "Automatic Control",
                        _columns(_AUTOMATIC_FIELDS + _INPUT_FIELDS),
                    ),
                ),
            ),
        )

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    def _status_values(self, status: ChannelStatus) -> dict[str, Value]:
        return status_values(
            status, manual=self.variant.manual_status, motor=self.variant.motor_status
        )

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        output = self.check_channel(channel)
        if page == "all":
            return await self._overview(bus)
        status = await read_status(bus, output)
        state = PageState()
        if page == "status":
            state.values["output"] = self._status_values(status)
        elif page == "alarms":
            active = alarm_values(status)
            state.rows["safety"] = [
                Row(key, ALARM_NAMES[key], {"active": active[key]})
                for key, shown in (
                    ("forced_operation", status.forced_mode != 0),
                    ("block", status.block_enabled),
                )
                if shown
            ]
            state.rows["weather"] = [
                Row(key, ALARM_NAMES[key], {"active": active[key]})
                for key in _WEATHER_ALARMS
            ]
        elif not status.drives:
            state.notes.append(NOT_A_DRIVE)
        elif page == "control":
            values = position_values(status, await read_times(bus, output))
            state.values["position"] = {
                f.key: values[f.key] for f in _POSITION_FIELDS if f.key in values
            }
            state.values["times"] = {
                f.key: values[f.key] for f in _TIME_FIELDS if f.key in values
            }
            if self.variant.travel_detection and not status.travel_detection:
                state.notes.append(REFERENCE_MOVEMENT)
        elif page == "positions":
            state.values["positions"] = {"positions_enabled": status.positions_enabled}
            if self.scenes:
                state.values["positions"]["scenes_enabled"] = status.scenes_enabled
                scenes = await read_scenes(bus, output) if status.scenes_enabled else ()
                state.rows["scenes"] = [Row(str(n), n) for n in scenes]
        else:
            automatic = await read_automatic(bus, output)
            state.values["automatic"] = automatic_values(status, automatic)
            state.rows["inputs"] = [
                Row(key, INPUT_NAMES[key], {"active": active})
                for key, active in input_values(automatic).items()
            ]
        return state

    async def _overview(self, bus: Bus) -> PageState:
        state = PageState(
            rows={"status": [], "alarms": [], "control": [], "automatic": []}
        )
        for output, name in enumerate(self.channels):
            status = await read_status(bus, output)
            times = await read_times(bus, output)
            automatic = await read_automatic(bus, output)
            drives = status.drives
            cells = {
                "status": self._status_values(status),
                "alarms": alarm_values(status),
                "control": position_values(status, times) if drives else {},
                "automatic": automatic_values(status, automatic)
                | input_values(automatic)
                if drives
                else {},
            }
            for table, values in cells.items():
                state.rows[table].append(Row(str(output), name, values))
        return state

    async def run(
        self,
        bus: Bus,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        *,
        row: str | None = None,
        edits: Edits | None = None,
        item: ParamValue | None = None,
    ) -> PageState | None:
        self.page(page).action(action)
        output = self.check_channel(channel)
        if action in ("activate_weather", "deactivate_weather"):
            if row is None or row not in _WEATHER_ALARMS:
                raise ValueError("Unknown weather alarm")
            await set_weather_alarm(
                bus, _WEATHER_ALARMS[row][0], action == "activate_weather"
            )
            return None
        request, gates, scene = _request(output, action, args, row)
        status = await read_status(bus, output)
        for gate in gates:
            condition, message = _GATES[gate]
            if not condition(status):
                raise IbusError(message)
        if scene is not None and scene not in await read_scenes(bus, output):
            raise IbusError(f"Scene {scene} is not enabled for output {output + 1}")
        start = 1 if scene is None else _SCENE_START
        await bus.write(OBJECT_INDEX, PROPERTY_ID, request, start=start)
        return None


def _scene_of(row: str | None) -> int:
    if row is None or not row.isdigit() or str(int(row)) != row:
        raise ValueError("Unknown scene")
    scene = int(row)
    if not 1 <= scene <= SCENE_COUNT:
        raise ValueError("Unknown scene")
    return scene


_DRIVE = ("drive",)
_AUTOMATIC_GATES = ("drive", "automatic")
_HEATING_COOLING_GATES = ("drive", "automatic", "heating_cooling")
# Action: object, value and the conditions of the status it needs.
_FIXED = {
    "move_up": (_MOVE, 0, _DRIVE),
    "move_down": (_MOVE, 1, _DRIVE),
    "step_up": (_STEP, 0, _DRIVE),
    "stop": (_STEP, 0, _DRIVE),
    "step_down": (_STEP, 1, _DRIVE),
    "reference": (_REFERENCE, 1, _DRIVE),
    "activate_limited_travel_range": (_LIMITED_RANGE, 1, ("drive", "limited_range")),
    "deactivate_limited_travel_range": (_LIMITED_RANGE, 0, ("drive", "limited_range")),
    "switch_on": (_MOVE, 1, ("flap",)),
    "switch_off": (_MOVE, 0, ("flap",)),
}
_RAW = {
    "move_to_height": (_HEIGHT, "height", _DRIVE),
    "move_to_slat": (_SLAT, "slat", ("drive", "slats")),
}
_PERCENT = {
    "change_height_for_sun": (_HEIGHT_FOR_SUN, "height", _AUTOMATIC_GATES),
    "change_slat_for_sun": (_SLAT_FOR_SUN, "slat", (*_AUTOMATIC_GATES, "slats")),
}
_GATES: dict[str, tuple[Callable[[ChannelStatus], bool], str]] = {
    "drive": (
        lambda s: s.drives,
        "The output is not in blind or roller shutter mode",
    ),
    "slats": (
        lambda s: s.mode == BLINDS,
        "The output has no slats (not in blind mode)",
    ),
    "limited_range": (
        lambda s: s.limit_mode != 0,
        "The limited travel range is disabled in the parameters of the output",
    ),
    "flap": (lambda s: s.mode == FLAP, "The output is not a ventilation flap"),
    "positions": (
        lambda s: s.positions_enabled,
        "Positions are disabled in the parameters of the output",
    ),
    "scenes": (
        lambda s: s.scenes_enabled,
        "Scenes are disabled in the parameters of the output",
    ),
    "automatic": (
        lambda s: s.automatic_enabled,
        "Automatic control is disabled in the parameters of the output",
    ),
    "heating_cooling": (
        lambda s: s.heating_cooling_enabled,
        "Heating/cooling is disabled in the parameters of the output",
    ),
    "forced_operation": (
        lambda s: s.forced_mode == _FORCED_ONE_BIT,
        "Forced operation of the output is not a 1-bit object",
    ),
    "block": (
        lambda s: s.block_enabled,
        "The block is disabled in the parameters of the output",
    ),
}


def _request(
    output: int, action: str, args: Mapping[str, ParamValue], row: str | None
) -> tuple[bytes, tuple[str, ...], int | None]:
    """The request of an action, the conditions it needs and the scene it addresses."""
    if action in _FIXED:
        number, value, gates = _FIXED[action]
        return command(output, number, bytes((value,))), gates, None
    if action in _RAW:
        number, key, gates = _RAW[action]
        return command(output, number, bytes((int(args[key]),))), gates, None
    if action in _PERCENT:
        number, key, gates = _PERCENT[action]
        return command(output, number, bytes((_raw(int(args[key])),))), gates, None
    if action == "simulate_room_temperature":
        word = dpt9_word(int(args["temperature"]))
        return (
            command(output, _ROOM_TEMPERATURE, word.to_bytes(2, "little")),
            _HEATING_COOLING_GATES,
            None,
        )
    if action in ("move_to_position", "set_position"):
        position = int(args["position"]) - 1
        objects = _CALL_POSITION if action == "move_to_position" else _SET_POSITION
        return (
            command(output, objects[position // 2], bytes((position % 2,))),
            ("drive", "positions"),
            None,
        )
    if action in ("activate_input", "deactivate_input"):
        if row is None or row not in _INPUTS:
            raise ValueError("Unknown input")
        gates = (
            _HEATING_COOLING_GATES
            if row in _HEATING_COOLING_INPUTS
            else _AUTOMATIC_GATES
        )
        value = bytes((int(action == "activate_input"),))
        return command(output, _INPUTS[row][0], value), gates, None
    if action in ("activate_safety", "deactivate_safety"):
        if row is None or row not in _SAFETY_OBJECTS:
            raise ValueError("Unknown alarm")
        value = bytes((int(action == "activate_safety"),))
        number = _SAFETY_OBJECTS[row][0]
        return command(output, number, value, request=_SAFETY), (row,), None
    scene = _scene_of(row)
    request = scene_command(output, scene, store=action == "store_scene")
    return request, ("drive", "scenes"), scene


_FULL = Variant(travel_detection=True, manual_status=True, motor_status=True)
_MANUAL = Variant(travel_detection=False, manual_status=True, motor_status=False)
_SIMPLE = Variant(travel_detection=False, manual_status=False, motor_status=False)
_PRODUCTS = {
    0xA060: ("JRA/S 2.230.5.1", 2, _FULL),
    0xA061: ("JRA/S 4.230.5.1", 4, _FULL),
    0xA062: ("JRA/S 8.230.5.1", 8, _FULL),
    0xA064: ("JRA/S 4.24.5.1", 4, _FULL),
    0xA065: ("JRA/S 2.230.2.1", 2, _SIMPLE),
    0xA066: ("JRA/S 4.230.2.1", 4, _MANUAL),
    0xA067: ("JRA/S 8.230.2.1", 8, _MANUAL),
    0xA077: ("JRA/S 2.230.1.1", 2, _SIMPLE),
    0xA078: ("JRA/S 4.230.1.1", 4, _SIMPLE),
    0xA079: ("JRA/S 8.230.1.1", 8, _SIMPLE),
}
# Vimar and Control4 sell the 4- and 8-fold actuators of the first generation.
_OEM = frozenset({0xA078, 0xA079})


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The JRA/S of ABB and Busch-Jaeger (6196/...), the JRA/S x.230.1.1 also of Vimar
    and Control4."""
    known = _PRODUCTS.get(number)
    allowed = (
        (ABB, BUSCH_JAEGER, VIMAR, CONTROL4) if number in _OEM else (ABB, BUSCH_JAEGER)
    )
    if known is None or manufacturer not in allowed:
        return None
    name, outputs, variant = known
    product = Product(name, tuple(str(n) for n in range(1, outputs + 1)))
    return BlindActuator(product, version, variant)


def examples() -> tuple[Device, ...]:
    """Every actuator before and from version 1.2, for the labels and the tests."""
    return tuple(
        found
        for number in _PRODUCTS
        for version in (0x11, 0x12)
        if (found := device(ABB, number, version)) is not None
    )
