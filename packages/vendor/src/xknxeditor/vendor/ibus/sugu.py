"""ABB Split Unit Gateway SUG/U 1.1 (Busch-Jaeger 6186/40).

Every request is a function property command on property 201 of object 7 with a service, a
function and its parameters; the answer is the data asked for. The state of the split unit is
seven octets: power, operating mode, setpoint, vertical swing, horizontal swing, fan speed and
silent mode. In a state written to the gateway, 0xF0 leaves an octet unchanged.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, CONTROL4, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Action,
    Choice,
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
    Value,
    Values,
)

APPLICATION = 0xA0C1
OBJECT, PROPERTY_ID = 7, 201
APPLICATION_OBJECT, LOAD_STATE = 4, 5

# Services and their functions.
_FUNCTION, _DEVICE, _DATABASE = 1, 2, 3
_READ_STATUS, _WRITE_STATUS, _RECALL_SCENE, _SAVE_SCENE = 0, 1, 3, 4
_SETPOINT_LIMIT, _SETPOINT_LIMIT_STATE = 0, 1
_SILENT_ENABLED, _SWING_ENABLED, _SCENES_ENABLED = 2, 3, 4
_FORCED_ENABLED, _FORCED_STATE = 5, 6
_WINDOW_ENABLED, _WINDOW_STATE = 9, 10
_PRESENCE_ENABLED, _PRESENCE_STATE = 13, 14
_DELAY_ENABLED, _DELAY_VALUE = 17, 18
_ACCESS = 24
_MODES, _FAN_SPEEDS, _SWING, _SETPOINT_MIN, _SETPOINT_MAX, _SILENT = 2, 3, 4, 5, 6, 7
_MANUFACTURER_NAME = (10, 11, 12)
_REMOTE_NAME = (13, 14, 15)

_READ_WRITE = 2
_UNCHANGED = 0xF0
_STATUS_SIZE = 7
(
    _POWER,
    _MODE,
    _SETPOINT,
    _VERTICAL_SWING,
    _HORIZONTAL_SWING,
    _FAN_SPEED,
    _SILENT_MODE,
) = range(_STATUS_SIZE)
# Mask and shift of each fan speed (automatic, min, med, max) in the database.
_FAN_FIELDS = ((0x0001, 0), (0x000E, 1), (0x00F0, 4), (0xFF00, 8))

# Seconds to wait after a request: the states and the parts of the names are read often,
# the configuration once, and a write takes the split unit a while.
_STATE_PAUSE = 0.05
_CONFIGURATION_PAUSE = 0.1
_WRITE_PAUSE = 1.5
_STATES = frozenset(
    {
        (_FUNCTION, _READ_STATUS),
        (_DEVICE, _SETPOINT_LIMIT_STATE),
        (_DEVICE, _FORCED_STATE),
        (_DEVICE, _WINDOW_STATE),
        (_DEVICE, _PRESENCE_STATE),
        (_DEVICE, _DELAY_VALUE),
        *((_DATABASE, f) for f in (*_MANUFACTURER_NAME, *_REMOTE_NAME)),
    }
)
_TEST_INTERVAL = 4.0
_TEST_TELEGRAMS = 30
_TEST_SETPOINTS = (22, 21)
_SCENE_COUNT = 64

ON, OFF = Label("On"), Label("Off")
ACTIVE, INACTIVE = Label("Active"), Label("Inactive")
SUPPORTED, NOT_SUPPORTED = Label("Supported"), Label("Not supported")
ACCESS_MODES = {1: Label("Read only"), _READ_WRITE: Label("Read and write")}
MODES = (
    Label("Automatic"),
    Label("Heating"),
    Label("Cooling"),
    Label("Fan"),
    Label("Dry"),
)
FAN_SPEEDS = (Label("Automatic"), Label("Min"), Label("Med"), Label("Max"))
READ_ONLY_NOTE = Label(
    "The parameters of the gateway allow the i-bus Tool to read only."
)
LOCKED_NOTE = Label(
    "Forced operation or the window contact is active and locks the functions with a "
    "lower priority."
)

_MODE_KEYS = ("automatic", "heating", "cooling", "fan", "dry")
_SPEED_KEYS = ("automatic", "min", "med", "max")


def _state(on: bool) -> Label:
    return ON if on else OFF


def _activity(active: bool) -> Label:
    return ACTIVE if active else INACTIVE


def _support(supported: bool) -> Label:
    return SUPPORTED if supported else NOT_SUPPORTED


async def ask(bus: Bus, service: int, function: int, size: int = 1) -> bytes:
    """The answer to a read request, at least ``size`` octets."""
    answer = await bus.function(OBJECT, PROPERTY_ID, bytes((service, function)))
    await bus.sleep(
        _STATE_PAUSE if (service, function) in _STATES else _CONFIGURATION_PAUSE
    )
    if len(answer) < size:
        raise IbusError(
            f"The split unit gateway gave no answer to request {service}.{function}"
        )
    return answer


async def enabled(bus: Bus, function: int) -> bool:
    """A flag of the gateway's parameters, or a state that is on when not 0."""
    return (await ask(bus, _DEVICE, function))[0] != 0


async def read_name(bus: Bus, functions: tuple[int, ...]) -> str:
    """A name of the remote control database, read in parts: its length, then its text."""
    data = b"".join([await ask(bus, _DATABASE, f, 0) for f in functions])
    if not data:
        raise IbusError("The split unit gateway gave no name")
    return data[1 : 1 + data[0]].decode("ascii", "replace")


async def read_load_state(bus: Bus) -> None:
    """Read the load state of the application, which fails while the device is being
    downloaded; the value is not used."""
    await bus.read(APPLICATION_OBJECT, LOAD_STATE)


def fan_speed(fan_speeds: int, stage: int) -> int:
    """The speed of the split unit a fan stage uses, 0 for a stage it does not have (for
    automatic: 1 when it has it)."""
    mask, shift = _FAN_FIELDS[stage]
    return (fan_speeds & mask) >> shift


def fan_speed_values(fan_speeds: int) -> dict[str, Value]:
    """Whether the split unit has automatic fan speed, and its speed of each fan stage."""
    automatic, *stages = [fan_speed(fan_speeds, s) for s in range(len(_SPEED_KEYS))]
    return {
        "automatic": _support(bool(automatic)),
        **{
            key: speed or NOT_SUPPORTED
            for key, speed in zip(_SPEED_KEYS[1:], stages, strict=True)
        },
    }


@dataclass(frozen=True)
class SplitUnit:
    """What the remote control database of the gateway says about the split unit."""

    modes: int
    setpoint_min: int
    setpoint_max: int
    fan_speeds: int
    swing: int
    silent: bool

    def has_mode(self, mode: int) -> bool:
        return mode < len(MODES) and bool(self.modes >> mode & 1)

    def has_fan_speed(self, stage: int) -> bool:
        return stage < len(FAN_SPEEDS) and fan_speed(self.fan_speeds, stage) != 0

    @property
    def horizontal_swing(self) -> bool:
        return self.swing & 0x0F == 0x0F

    @property
    def vertical_swing(self) -> bool:
        return self.swing & 0xF0 == 0xF0


async def read_fan_speeds(bus: Bus) -> int:
    answer = await ask(bus, _DATABASE, _FAN_SPEEDS, 2)
    if len(answer) != 2:
        raise IbusError("The split unit gateway gave no valid fan speeds")
    return int.from_bytes(answer, "little")


async def read_split_unit(bus: Bus) -> SplitUnit:
    modes = (await ask(bus, _DATABASE, _MODES))[0]
    minimum = (await ask(bus, _DATABASE, _SETPOINT_MIN))[0]
    maximum = (await ask(bus, _DATABASE, _SETPOINT_MAX))[0]
    fan = await read_fan_speeds(bus)
    swing = (await ask(bus, _DATABASE, _SWING))[0]
    silent = (await ask(bus, _DATABASE, _SILENT))[0] != 0
    return SplitUnit(modes, minimum, maximum, fan, swing, silent)


async def setpoint_range(bus: Bus) -> tuple[int, int]:
    """The setpoints the gateway takes: its parameterized limit while that is active, else
    the range of the split unit."""
    limit = await ask(bus, _DEVICE, _SETPOINT_LIMIT, 3)
    if limit[0] and (await ask(bus, _DEVICE, _SETPOINT_LIMIT_STATE))[0] == 0:
        return limit[1], limit[2]
    minimum = (await ask(bus, _DATABASE, _SETPOINT_MIN))[0]
    return minimum, (await ask(bus, _DATABASE, _SETPOINT_MAX))[0]


async def write_status(bus: Bus, index: int, value: int) -> None:
    """Change one octet of the state of the split unit."""
    state = bytearray([_UNCHANGED] * _STATUS_SIZE)
    state[index] = value
    await bus.function(
        OBJECT, PROPERTY_ID, bytes((_FUNCTION, _WRITE_STATUS)) + bytes(state)
    )
    await bus.sleep(_WRITE_PAUSE)


def _block_values(
    keys: tuple[str, ...], present: tuple[bool, ...], values: tuple[Value, ...]
) -> dict[str, Value]:
    return {k: v for k, p, v in zip(keys, present, values, strict=True) if p}


async def read_overview(bus: Bus) -> PageState:
    await read_load_state(bus)
    unit = await read_split_unit(bus)
    access = (await ask(bus, _DEVICE, _ACCESS))[0]
    remote = await read_name(bus, _REMOTE_NAME)
    manufacturer = await read_name(bus, _MANUFACTURER_NAME)
    return PageState(
        values={
            "remote_control": {"manufacturer": manufacturer, "remote": remote},
            "split_unit": {
                "setpoint_min": unit.setpoint_min,
                "setpoint_max": unit.setpoint_max,
                "horizontal_swing": _support(unit.horizontal_swing),
                "vertical_swing": _support(unit.vertical_swing),
                "silent_mode": _support(unit.silent),
            },
            "modes": {
                key: _support(unit.has_mode(mode))
                for mode, key in enumerate(_MODE_KEYS)
            },
            "fan_speeds": fan_speed_values(unit.fan_speeds),
            "gateway": {"access": ACCESS_MODES.get(access, access)},
        }
    )


async def read_operation(bus: Bus) -> PageState:
    """The state of the split unit, showing only what it supports and the parameters
    enable."""
    await read_load_state(bus)
    unit = await read_split_unit(bus)
    swing = await enabled(bus, _SWING_ENABLED)
    silent = await enabled(bus, _SILENT_ENABLED) and unit.silent
    limit = await ask(bus, _DEVICE, _SETPOINT_LIMIT, 3)
    shown = tuple(
        [
            await enabled(bus, function)
            for function in (
                _FORCED_ENABLED,
                _WINDOW_ENABLED,
                _PRESENCE_ENABLED,
                _DELAY_ENABLED,
            )
        ]
    )
    access = (await ask(bus, _DEVICE, _ACCESS))[0]
    status = await ask(bus, _FUNCTION, _READ_STATUS, _STATUS_SIZE)
    if len(status) != _STATUS_SIZE:
        raise IbusError("The split unit gateway gave no valid state")
    forced = await enabled(bus, _FORCED_STATE)
    window = await enabled(bus, _WINDOW_STATE)
    presence = await enabled(bus, _PRESENCE_STATE)
    delay = (await ask(bus, _DEVICE, _DELAY_VALUE))[0]
    limit_active = (await ask(bus, _DEVICE, _SETPOINT_LIMIT_STATE))[0] == 0
    mode, speed = status[_MODE], status[_FAN_SPEED]

    def switched(index: int, shown: bool) -> Label | None:
        return _state(status[index] == 1) if shown else None

    notes: list[Label] = []
    if access != _READ_WRITE:
        notes.append(READ_ONLY_NOTE)
    if forced or window:
        notes.append(LOCKED_NOTE)
    return PageState(
        values={
            "status": {
                "power": _state(status[_POWER] != 0),
                "mode": MODES[mode] if unit.has_mode(mode) else None,
                "setpoint": None
                if status[_SETPOINT] == _UNCHANGED
                else status[_SETPOINT],
                "fan_speed": FAN_SPEEDS[speed] if unit.has_fan_speed(speed) else None,
                "vertical_swing": switched(
                    _VERTICAL_SWING, swing and unit.vertical_swing
                ),
                "horizontal_swing": switched(
                    _HORIZONTAL_SWING, swing and unit.horizontal_swing
                ),
                "silent_mode": switched(_SILENT_MODE, silent),
            },
            "setpoint_limit": {
                "minimum": limit[1],
                "maximum": limit[2],
                "state": _activity(limit_active),
            }
            if limit[0]
            else {},
            "priorities": _block_values(
                ("forced_operation", "window_contact", "presence", "delay_switch_off"),
                shown,
                (
                    _activity(forced),
                    _activity(window),
                    _activity(presence),
                    _activity(delay == 0),
                ),
            ),
        },
        notes=notes,
    )


async def check_changes_allowed(bus: Bus) -> None:
    """Refuse a change the parameters of the gateway do not allow or a priority locks."""
    if (await ask(bus, _DEVICE, _ACCESS))[0] != _READ_WRITE:
        raise IbusError(
            "The parameters of the gateway do not allow changes from the i-bus Tool"
        )
    if await enabled(bus, _FORCED_STATE) or await enabled(bus, _WINDOW_STATE):
        raise IbusError(
            "Forced operation or the window contact is active and locks this function"
        )


_clock = time.monotonic


async def send_test_setpoints(bus: Bus, telegrams: int) -> None:
    """Send the setpoints 22 and 21 °C alternately, one every 4 seconds, which the split
    unit confirms with a beep each where the transmitter is placed right. Stops with an
    error as soon as changes are no longer allowed."""
    start = _clock()
    for count in range(telegrams):
        if count:
            await bus.sleep(start + count * _TEST_INTERVAL - _clock())
            await check_changes_allowed(bus)
        await write_status(bus, _SETPOINT, _TEST_SETPOINTS[count % 2])


_STATE_PARAM = Param(
    "state", "State", "choice", choices=(Choice(1, "On"), Choice(0, "Off")), default=1
)
_SCENE_PARAM = Param("scene", "Scene", minimum=1, maximum=_SCENE_COUNT, default=1)

OVERVIEW_PAGE = Page(
    "overview",
    "Overview",
    (
        Values(
            "remote_control",
            "Remote Control",
            (Field("manufacturer", "Manufacturer"), Field("remote", "Remote Type")),
        ),
        Values(
            "split_unit",
            "Split Unit",
            (
                Field("setpoint_min", "Minimum Setpoint Temperature", "°C"),
                Field("setpoint_max", "Maximum Setpoint Temperature", "°C"),
                Field("horizontal_swing", "Horizontal Swing"),
                Field("vertical_swing", "Vertical Swing"),
                Field("silent_mode", "Silent Mode"),
            ),
        ),
        Values(
            "modes",
            "Operating Modes",
            tuple(
                Field(key, label.text)
                for key, label in zip(_MODE_KEYS, MODES, strict=True)
            ),
        ),
        Values(
            "fan_speeds",
            "Fan Speeds",
            tuple(
                Field(key, label.text)
                for key, label in zip(_SPEED_KEYS, FAN_SPEEDS, strict=True)
            ),
        ),
        Values("gateway", "Gateway", (Field("access", "Access with the i-bus Tool"),)),
    ),
)

OPERATION_PAGE = Page(
    "operation",
    "Operation",
    (
        Values(
            "status",
            "Status",
            (
                Field("power", "Power"),
                Field("mode", "Operating Mode"),
                Field("setpoint", "Setpoint Temperature", "°C"),
                Field("fan_speed", "Fan Speed"),
                Field("vertical_swing", "Vertical Swing"),
                Field("horizontal_swing", "Horizontal Swing"),
                Field("silent_mode", "Silent Mode"),
            ),
        ),
        Values(
            "setpoint_limit",
            "Setpoint Limit",
            (
                Field("minimum", "Minimum", "°C"),
                Field("maximum", "Maximum", "°C"),
                Field("state", "State"),
            ),
        ),
        Values(
            "priorities",
            "Priorities",
            (
                Field("forced_operation", "Forced Operation"),
                Field("window_contact", "Window Contact"),
                Field("presence", "Presence"),
                Field("delay_switch_off", "Delay Switch-off"),
            ),
        ),
    ),
    (
        Action("switch_on", "Switch On"),
        Action("switch_off", "Switch Off"),
        Action(
            "set_mode",
            "Set Operating Mode",
            (
                Param(
                    "mode",
                    "Operating Mode",
                    "choice",
                    choices=tuple(Choice(n, m.text) for n, m in enumerate(MODES)),
                ),
            ),
        ),
        Action(
            "set_setpoint",
            "Set Setpoint Temperature",
            (
                Param(
                    "setpoint",
                    "Setpoint Temperature",
                    maximum=40,
                    default=21,
                    unit="°C",
                ),
            ),
        ),
        Action(
            "set_fan_speed",
            "Set Fan Speed",
            (
                Param(
                    "speed",
                    "Fan Speed",
                    "choice",
                    choices=tuple(Choice(n, s.text) for n, s in enumerate(FAN_SPEEDS)),
                ),
            ),
        ),
        Action("set_vertical_swing", "Set Vertical Swing", (_STATE_PARAM,)),
        Action("set_horizontal_swing", "Set Horizontal Swing", (_STATE_PARAM,)),
        Action("set_silent_mode", "Set Silent Mode", (_STATE_PARAM,)),
        Action("recall_scene", "Recall Scene", (_SCENE_PARAM,)),
        Action(
            "save_scene",
            "Save Scene",
            (_SCENE_PARAM,),
            confirm="Save the current state of the split unit as the scene?",
        ),
        Action(
            "test_transmitter",
            "Test Transmitter Position",
            (
                Param(
                    "telegrams",
                    "Telegrams",
                    minimum=1,
                    maximum=_TEST_TELEGRAMS,
                    default=_TEST_TELEGRAMS,
                ),
            ),
            confirm=(
                "The gateway sends the setpoints 22 °C and 21 °C alternately every 4 "
                "seconds, and the split unit confirms each with a beep where the "
                "transmitter is placed right. Continue?"
            ),
        ),
    ),
)

# The status octet of each on/off action, and what else has to allow it: a flag of the
# parameters and what the split unit supports.
_TOGGLES = {
    "set_vertical_swing": (_VERTICAL_SWING, _SWING_ENABLED, "vertical swing"),
    "set_horizontal_swing": (_HORIZONTAL_SWING, _SWING_ENABLED, "horizontal swing"),
    "set_silent_mode": (_SILENT_MODE, _SILENT_ENABLED, "silent mode"),
}


async def _toggle(bus: Bus, action: str, on: bool) -> None:
    index, flag, name = _TOGGLES[action]
    if action == "set_silent_mode":
        supported = (await ask(bus, _DATABASE, _SILENT))[0] != 0
    else:
        swing = (await ask(bus, _DATABASE, _SWING))[0]
        nibble = 0xF0 if index == _VERTICAL_SWING else 0x0F
        supported = swing & nibble == nibble
    if not supported or not await enabled(bus, flag):
        raise IbusError(
            f"The {name} is not enabled in the parameters or not supported by the "
            "split unit"
        )
    await write_status(bus, index, int(on))


class SplitUnitGateway(Device):
    def pages(self) -> tuple[Page, ...]:
        return (OVERVIEW_PAGE, OPERATION_PAGE)

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        if page == OVERVIEW_PAGE.key:
            return await read_overview(bus)
        return await read_operation(bus)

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
        target, _ = self.page(page).action(action)
        self.check_channel(channel)
        checked = target.check(args)
        await check_changes_allowed(bus)
        if action in ("switch_on", "switch_off"):
            await write_status(bus, _POWER, int(action == "switch_on"))
        elif action == "set_mode":
            mode = int(checked["mode"])
            if not (await ask(bus, _DATABASE, _MODES))[0] >> mode & 1:
                raise ValueError("The split unit does not support this operating mode")
            await write_status(bus, _MODE, mode)
        elif action == "set_setpoint":
            setpoint = int(checked["setpoint"])
            minimum, maximum = await setpoint_range(bus)
            if not minimum <= setpoint <= maximum:
                raise ValueError(
                    f"The setpoint temperature must be between {minimum} and "
                    f"{maximum} °C"
                )
            await write_status(bus, _SETPOINT, setpoint)
        elif action == "set_fan_speed":
            stage = int(checked["speed"])
            if not fan_speed(await read_fan_speeds(bus), stage):
                raise ValueError("The split unit does not have this fan speed")
            await write_status(bus, _FAN_SPEED, stage)
        elif action in _TOGGLES:
            await _toggle(bus, action, bool(checked["state"]))
        elif action in ("recall_scene", "save_scene"):
            if not await enabled(bus, _SCENES_ENABLED):
                raise IbusError("Scenes are not enabled in the parameters")
            function = _RECALL_SCENE if action == "recall_scene" else _SAVE_SCENE
            await bus.function(
                OBJECT,
                PROPERTY_ID,
                bytes((_FUNCTION, function, int(checked["scene"]) - 1)),
            )
            await bus.sleep(_WRITE_PAUSE)
        else:
            await send_test_setpoints(bus, int(checked["telegrams"]))
        return None


_NAMES = {
    ABB: "SUG/U 1.1",
    BUSCH_JAEGER: "6186/40",
    VIMAR: "SUG/U 1.1",
    CONTROL4: "SUG/U 1.41",
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The SUG/U 1.1 of ABB (also sold by Vimar), the 6186/40 of Busch-Jaeger and the
    SUG/U 1.41 of Control4, from application version 1.0."""
    name = _NAMES.get(manufacturer)
    if name is None or number != APPLICATION or version < 0x10:
        return None
    return SplitUnitGateway(Product(name), version)


def examples() -> tuple[Device, ...]:
    """A device of each kind, for the labels and the tests."""
    return tuple(
        found
        for manufacturer, version in ((ABB, 0x13), (BUSCH_JAEGER, 0x11))
        if (found := device(manufacturer, APPLICATION, version)) is not None
    )
