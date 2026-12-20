"""ABB HVAC controllers: fan coil controllers FCC/S, heating/cooling circuit controllers HCC/S
and valve drive controllers VC/S.

Every request is a function property command to object 7. Property 204 gives the parameters,
nine bytes per part, which are read part by part as a page needs them. Property 201 reads states
and overrides outputs and inputs with ``[0, access << 4 | function, instance, channel, task,
payload...]``; its answers start with a byte that is not part of the state. Numbers are
little-endian, temperatures in hundredths.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping
from dataclasses import dataclass

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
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

_OBJECT = 7
_STATE = 201
_PARAMETERS = 204
_PART_SIZE = 9
# The pause after each command, in seconds.
_PAUSE = 0.1

_SET, _RESET, _READ = 0, 1, 4
_VALVE, _INPUT, _FAN, _CONTROLLER, _MONITORING, _RELAY, _PUMP = 5, 6, 7, 8, 9, 11, 12
# Tasks of the controller.
_SETPOINT, _OPERATING_MODE = 0, 1
_P_HEATING, _I_HEATING, _P_COOLING, _I_COOLING = 2, 3, 4, 5
_ACTUATING_VALUES, _TEMPERATURE_MODE, _COMPONENTS = 7, 8, 9
_HEATING_SETPOINTS, _COOLING_SETPOINTS, _OVERWRITTEN = 10, 11, 12
# Tasks of a fan and a valve.
_FAN_STAGE, _FAN_SPEED, _FAN_STATUS = 0, 2, 5
_VALVE_VALUE, _VALVE_STATUS, _VALVE_PURGE, _VALVE_RESET_FAULT = 0, 1, 2, 3

_UNAVAILABLE = 0x7FFF
_COOLING, _HEATING, _UNKNOWN_MODE = 0, 1, 255
_COMFORT, _STANDBY, _ECONOMY = 1, 2, 3
_FULL_ACCESS = 2
_INACTIVE_PWM_VALVE = 3
# Fan mode of a fan overridden by the tool.
_FAN_OVERRIDDEN = 1

# Input types (the index into INPUT_TYPES).
_RCU, _WINDOW, _DEW_POINT, _LEVEL = 1, 2, 3, 4
_TEMPERATURE, _SWITCH_SENSOR, _BINARY_INPUT, _EXTERNAL_TEMPERATURE = 5, 6, 7, 8
# Reactions of a switch sensor to an edge.
_REACT_ON, _REACT_OFF = 1, 2

_FCCS, _VCS, _HCCS = "FCC/S", "VC/S", "HCC/S"
_NO_FAN, _STAGES, _CONTINUOUS = 0, 1, 2
_CHANNELS = {_FCCS: (), _VCS: ("A", "B", "C", "D"), _HCCS: ("A", "B")}
_INPUTS_PER_CHANNEL = {_FCCS: 4, _VCS: 3, _HCCS: 5}
_DEVICE_SIZES = {_FCCS: 32, _VCS: 24, _HCCS: 32}
_FAN_SIZES = {_NO_FAN: 0, _STAGES: 28, _CONTINUOUS: 20}
# The byte of the device parameters with the monitoring flags.
_MONITORING_FLAGS = {_FCCS: 7, _VCS: 3}
# The inputs the inputs page shows with their state and can switch, per family.
_SWITCHED_INPUTS = {
    _FCCS: frozenset({_WINDOW, _DEW_POINT, _LEVEL, _SWITCH_SENSOR}),
    _VCS: frozenset({_WINDOW, _DEW_POINT, _LEVEL, _SWITCH_SENSOR}),
    _HCCS: frozenset({_BINARY_INPUT, _SWITCH_SENSOR}),
}
# The inputs the inputs page shows with their temperature, per family.
_TEMPERATURE_INPUTS = {
    _FCCS: frozenset({_TEMPERATURE}),
    _VCS: frozenset({_TEMPERATURE}),
    _HCCS: frozenset({_TEMPERATURE, _EXTERNAL_TEMPERATURE}),
}
_GENERAL_SIZE = 8
_INPUT_SIZE = 44

UNKNOWN, DISABLED = Label("Unknown"), Label("Disabled")
ON, OFF = Label("On"), Label("Off")
RUNNING, ALARM, NO_ALARM = Label("Running"), Label("Alarm"), Label("No alarm")
OPENED, CLOSED = Label("Opened"), Label("Closed")
NOT_AVAILABLE = Label("Not available")
TEMPERATURE_ERROR = Label("Temperature input error")
FULL_RANGE = Label("Full")
NO_ALERTS = Label("No alerts monitored")
NO_MONITORING = Label("There are no monitored subjects")
FUNCTIONS = (Label("Controller channel"), Label("Actuator channel"))
TOOL_ACCESS = (DISABLED, Label("Read only"), Label("Full"))
HEATING_COOLING_MODES = {_COOLING: Label("Cooling"), _HEATING: Label("Heating")}
SYSTEMS = (Label("2-pipe"), Label("4-pipe"))
STAGE_OUTPUTS = {1: Label("Output A"), 2: Label("Output B"), 3: Label("Group object")}
OPERATING_MODES = (
    Label("Auto"),
    Label("Comfort"),
    Label("Standby"),
    Label("Economy"),
    Label("Protection"),
)
DEFINITIONS = (Label("Absolute"), Label("Relative"))
PWM_VALVES = (
    Label("Thermoelectric valve"),
    Label("Motor-driven (3-point)"),
    Label("Open/close signal"),
    DISABLED,
)
ANALOGUE_VALVES = (Label("Analogue valve"), Label("Analogue 6-way valve"))
STAGE_FAN, CONTINUOUS_FAN = Label("3-stage fan"), Label("Continuous fan")
FAN_MODES = (Label("Changeover"), Label("Step switch"))
VOLTAGE = Label("Voltage")
RELAY_TYPES = (Label("Normally closed"), Label("Normally opened"))
INPUT_TYPES = (
    DISABLED,
    Label("RCU"),
    Label("Window contact"),
    Label("Dew point"),
    Label("Level sensor"),
    Label("Temperature"),
    Label("Switch sensor"),
    Label("Binary input"),
    Label("Temperature from external source"),
)
SENSOR_TYPES = (
    Label("PT100"),
    Label("PT1000"),
    Label("NTC"),
    Label("KTY"),
    Label("NI 1000-01"),
    Label("NI 1000-02"),
)
ACTIVE_WHEN = (Label("Contact opened"), Label("Contact closed"))
REACTIONS = (
    Label("No edge evaluation"),
    ON,
    OFF,
    Label("Toggle"),
    Label("Terminate"),
)
RCU_FAN_STAGES = (
    Label("No fan"),
    Label("Auto"),
    OFF,
    Label("Stage 1"),
    Label("Stage 2"),
    Label("Stage 3"),
)
# The state of a binary input that is on and off, per input type.
INPUT_STATES = {
    _WINDOW: (OPENED, CLOSED),
    _DEW_POINT: (Label("Dew point reached"), Label("Dew point not reached")),
    _LEVEL: (Label("Level reached"), Label("Level not reached")),
    _BINARY_INPUT: (OPENED, CLOSED),
}
NO_CONTROLLER = Label("The channel is an actuator channel: it has no controller")
READ_ONLY = Label("The parameters give the tool no write access: changes are refused")
MERGED = Label("The channels are merged for a double pump: channel A shows both pumps")

# Off and stages 1 to 3 that each fan limitation of the parameters leaves enabled.
_LIMITATION_MASKS = (
    (True, True, True, True),
    (True, False, False, False),
    (True, True, False, False),
    (True, True, True, False),
    (True, True, True, True),
    (False, True, False, False),
    (False, True, True, False),
    (False, True, True, True),
    (False, False, True, False),
    (False, False, True, True),
    (False, False, False, True),
)


@dataclass(frozen=True)
class Variant:
    """What one application has besides its family's channels and inputs."""

    family: str
    valves: int = 1
    analogue: bool = False
    fan: int = _NO_FAN
    # The size of the relay's parameters: 0 for none, 2 for one the device does not use.
    relay: int = 0
    application_size: int = 10
    manual: bool = False


@dataclass(frozen=True)
class Layout:
    """Where the parameters of one channel start (also those it does not have)."""

    application: int
    device: int
    fan: int
    valves: int
    purges: int
    pump: int
    relay: int
    inputs: int
    controller: int
    setpoints: int


def layouts(variant: Variant) -> tuple[tuple[Layout, ...], int]:
    """The parameters of each channel and the size of all parameters."""
    hccs, vcs = variant.family == _HCCS, variant.family == _VCS
    manual = (8 if hccs else 4) if variant.manual else 0
    offset = _GENERAL_SIZE + manual + (4 if hccs else 0)
    stride = 8 if variant.analogue else 12
    found: list[Layout] = []
    for _ in _CHANNELS[variant.family] or ("",):
        device = offset + variant.application_size
        fan = device + _DEVICE_SIZES[variant.family]
        valves = fan + _FAN_SIZES[variant.fan]
        purges = valves + variant.valves * stride
        pump = purges + variant.valves * 8 + (16 if variant.analogue else 8)
        relay = pump + (12 if hccs else 0)
        inputs = relay + variant.relay + (2 if vcs else 0)
        controller = inputs + _INPUTS_PER_CHANNEL[variant.family] * _INPUT_SIZE
        setpoints = controller + (56 if hccs else 124)
        found.append(
            Layout(
                offset,
                device,
                fan,
                valves,
                purges,
                pump,
                relay,
                inputs,
                controller,
                setpoints,
            )
        )
        offset = setpoints + (28 if vcs else 0)
    return tuple(found), offset


class _Session:
    """The requests of one operation; the parameters are read once, part by part."""

    def __init__(self, bus: Bus, size: int) -> None:
        self._bus = bus
        self._size = size
        self._parts: dict[int, bytes] = {}

    async def parameters(self, offset: int, size: int = 1) -> bytes:
        first, last = offset // _PART_SIZE, (offset + size - 1) // _PART_SIZE
        for part in range(first, last + 1):
            if part in self._parts:
                continue
            answer = await self._bus.function(_OBJECT, _PARAMETERS, bytes((part,)))
            await self._bus.sleep(_PAUSE)
            # The model's last part may be shorter; the device may have more after it.
            needed = min(_PART_SIZE, self._size - part * _PART_SIZE)
            if not needed <= len(answer) <= _PART_SIZE:
                raise IbusError(
                    f"The device sent part {part + 1} of its parameters with "
                    f"{len(answer)} bytes"
                )
            self._parts[part] = answer
        data = b"".join(self._parts[part] for part in range(first, last + 1))
        start = offset - first * _PART_SIZE
        return data[start : start + size]

    async def byte(self, offset: int) -> int:
        return (await self.parameters(offset))[0]

    async def state(
        self,
        access: int,
        function: int,
        channel: int,
        task: int,
        *,
        instance: int = 0,
        payload: bytes = b"",
        size: int = 0,
        exact: bool = False,
    ) -> bytes:
        """The answer to a request, ``size`` bytes long (at least, unless ``exact``)."""
        data = bytes((0, access << 4 | function, instance, channel, task)) + payload
        answer = await self._bus.function(_OBJECT, _STATE, data)
        await self._bus.sleep(_PAUSE)
        if len(answer) < size or (exact and len(answer) != size):
            raise IbusError(
                f"The device answered request {data[1:5].hex(' ')} with {len(answer)} bytes"
            )
        return answer


@dataclass(frozen=True)
class _Application:
    function: int
    two_pipe: bool = False
    heating_output: int = 0
    cooling_output: int = 0
    additional_heating_output: int = 0
    additional_cooling_output: int = 0
    window: bool = False
    dew_point: bool = False
    level: bool = False

    @property
    def controller(self) -> bool:
        return self.function == 0


@dataclass(frozen=True)
class _Monitoring:
    cyclic: bool
    control_value: bool = False
    heating_cooling: bool = False
    window: bool = False
    dew_point: bool = False
    level: bool = False


@dataclass(frozen=True)
class _Valve:
    kind: Label
    enabled: bool


@dataclass(frozen=True)
class _Input:
    kind: int
    # Byte 4: the sensor of a temperature input, when a window contact, dew point or level
    # sensor is active.
    detail: int
    # Byte 5: the reactions of a switch sensor to a 0 and a 1.
    reactions: int

    @property
    def reaction_0(self) -> int:
        return self.reactions & 7

    @property
    def reaction_1(self) -> int:
        return self.reactions >> 3 & 7

    def on_value(self) -> int:
        """The input value that switches on: for a switch sensor the edge reacting with
        on."""
        if self.kind == _SWITCH_SENSOR:
            return 0 if self.reaction_0 == _REACT_ON else 1
        return 1

    def off_value(self) -> int:
        if self.kind == _SWITCH_SENSOR:
            if self.reaction_0 == _REACT_OFF:
                return 0
            return 1 if self.reaction_1 == _REACT_OFF else 0
        return 0

    def can_switch(self, on: bool) -> bool:
        if self.kind != _SWITCH_SENSOR:
            return True
        return (_REACT_ON if on else _REACT_OFF) in (self.reaction_0, self.reaction_1)

    @property
    def state_known(self) -> bool:
        """A switch sensor's state means something only when both edges switch."""
        return self.kind != _SWITCH_SENSOR or {self.reaction_0, self.reaction_1} <= {
            _REACT_ON,
            _REACT_OFF,
        }


@dataclass(frozen=True)
class _Rtc:
    """Room temperature and setpoint in °C (None when not available), operating mode and
    heating/cooling mode."""

    room: float | None
    setpoint: float | None
    operating_mode: int
    heating_cooling: int

    @property
    def cooling(self) -> bool:
        return self.heating_cooling == _COOLING


@dataclass(frozen=True)
class _FanStatus:
    stage: int
    speed: int
    mode: int
    limits: tuple[bool, bool, bool]
    fault: bool
    automatic: bool

    @property
    def limitation(self) -> int | None:
        """The active limitation (0 to 2), None for none."""
        return next((i for i, on in enumerate(self.limits) if on), None)


def _label(labels: tuple[Label, ...], value: int) -> Label:
    return labels[value] if value < len(labels) else UNKNOWN


def _available(value: float | None) -> float | Label:
    return NOT_AVAILABLE if value is None else value


def _percent(value: int) -> int:
    return math.floor(100 * value / 255 + 0.5)


def _mode(heating_cooling: int) -> Label:
    return HEATING_COOLING_MODES.get(heating_cooling, UNKNOWN)


def _int16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<h", data, offset)[0]


def _uint16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _hundredths(value: float) -> bytes:
    """Hundredths cut toward zero, without the error of the float product."""
    return struct.pack("<h", int(round(value * 100, 6)))


def _index(row: str | None, count: int) -> int:
    """The index of a row, whose key is the index as the table shows it."""
    for index in range(count):
        if row == str(index):
            return index
    raise ValueError(f"Unknown row {row}")


def _enabled_stages(config: bytes, limitation: int | None) -> tuple[int, ...] | None:
    """The fan stages (0 is off) the active limitation leaves enabled; None when the
    parameters give it an unknown value. ``config`` holds the fan parameters from byte 8."""
    value = 0 if limitation is None else config[12 + limitation]
    if value >= len(_LIMITATION_MASKS):
        return None
    stages = config[0] & 3
    return tuple(
        stage
        for stage, enabled in enumerate(_LIMITATION_MASKS[value])
        if enabled and (stage < 2 or stages > 1) and (stage < 3 or stages > 2)
    )


_OVERWRITTEN_FIELD = Field("overwritten", "Value Overwritten")
_ROOM_TEMPERATURE = Field("room_temperature", "Current Room Temperature", "°C")
_FUNCTION = Field("function", "Channel Function")
_TOOL_ACCESS = Field("tool_access", "Tool Access")
_PURGE = Field("valve_purge", "Valve Purge Active")
_FORCED = Field("forced_operation", "Forced Operation Active")
_MODE = Field("mode", "Active Heating/Cooling Mode")
_INFO = Field("info", "Status")

HEATING_COOLING = Values(
    "heating_cooling",
    "Heating/Cooling",
    (
        _MODE,
        Field("system", "Heating/Cooling Type"),
        Field("basic_stage_heating", "Basic Stage Heating", "%"),
        Field("additional_stage_heating", "Additional Stage Heating", "%"),
        Field("additional_heating_output", "Additional Heating Output"),
        Field("basic_stage_cooling", "Basic Stage Cooling", "%"),
        Field("additional_stage_cooling", "Additional Stage Cooling", "%"),
        Field("additional_cooling_output", "Additional Cooling Output"),
    ),
)

STATUS_PAGE = Page(
    "status",
    "Status",
    (
        Values(
            "status",
            "Status",
            (
                _FUNCTION,
                _TOOL_ACCESS,
                _ROOM_TEMPERATURE,
                Field("fan_automatic", "Fan Automatic Active"),
                Field("window_open", "Window Open"),
                _FORCED,
                _PURGE,
            ),
        ),
        HEATING_COOLING,
        Values(
            "alerts",
            "Alerts",
            (
                Field("dew_point", "Dew Point Alert"),
                Field("level_sensor", "Level Sensor Alert"),
                _INFO,
            ),
        ),
        Values(
            "cyclical_monitoring",
            "Cyclical Monitoring",
            (Field("activated", "Activated"),),
        ),
        Values(
            "exceeded_cycle_time",
            "Exceeded Cycle Time",
            (
                Field("control_value", "Control Value"),
                Field("heating_cooling", "Heating/Cooling"),
                Field("window_contact", "Window Contact"),
                Field("dew_point", "Dew Point"),
                Field("level_sensor", "Level Sensor"),
                _INFO,
            ),
        ),
    ),
)


def _component_fields(i_unit: str) -> tuple[Field, ...]:
    return (
        Field("p_component", "P-Component", "K"),
        Field("p_overwritten", "P-Component Overwritten"),
        Field("i_component", "I-Component", i_unit),
        Field("i_overwritten", "I-Component Overwritten"),
    )


def _setpoint_actions(minimum: int, maximum: int) -> tuple[Action, ...]:
    return (
        Action(
            "set_setpoint",
            "Set Setpoint",
            (
                Param(
                    "value",
                    "Setpoint",
                    "float",
                    minimum=minimum,
                    maximum=maximum,
                    default=21.0,
                    unit="°C",
                ),
            ),
        ),
        Action("reset_setpoint", "Reset Setpoint"),
    )


def _component_actions(i_unit: str) -> tuple[Action, ...]:
    return (
        Action(
            "set_p_component",
            "Set P-Component",
            (Param("value", "P-Component", "float", minimum=1, maximum=10, unit="K"),),
        ),
        Action("reset_p_component", "Reset P-Component"),
        Action(
            "set_i_component",
            "Set I-Component",
            (Param("value", "I-Component", minimum=0, maximum=100, unit=i_unit),),
        ),
        Action("reset_i_component", "Reset I-Component"),
    )


CONTROLLER_PAGE = Page(
    "controller",
    "Controller",
    (
        Values(
            "controller",
            "Controller and Operating Mode",
            (
                _ROOM_TEMPERATURE,
                Field("operating_mode", "Current Operating Mode"),
                Field("operating_mode_overwritten", "Operating Mode Overwritten"),
                Field("setpoint", "Setpoint", "°C"),
                Field("setpoint_overwritten", "Setpoint Overwritten"),
            ),
        ),
        Values("control_values", "Control Values", _component_fields("min")),
        Values(
            "setpoints",
            "Parametrized Setpoints",
            (
                Field("definition", "Setpoint Definition and Adjustment"),
                Field("comfort", "Comfort", "°C"),
                Field("standby", "Standby", "°C"),
                Field("standby_offset", "Standby Offset", "K"),
                Field("economy", "Economy", "°C"),
                Field("economy_offset", "Economy Offset", "K"),
                Field("protection", "Protection", "°C"),
            ),
        ),
        HEATING_COOLING,
    ),
    (
        *_setpoint_actions(-100, 100),
        Action(
            "set_operating_mode",
            "Set Operating Mode",
            (
                Param(
                    "mode",
                    "Operating Mode",
                    "choice",
                    choices=(
                        Choice(1, "Comfort"),
                        Choice(2, "Standby"),
                        Choice(3, "Economy"),
                        Choice(4, "Protection"),
                    ),
                ),
            ),
        ),
        Action("reset_operating_mode", "Reset Operating Mode"),
        *_component_actions("min"),
    ),
)

VALVES = Table(
    "valves",
    "Valves",
    (
        Column("type", "Type"),
        Column("mode", "Heating/Cooling"),
        Column("value", "Actuating Value", "%"),
        Column("overwritten", "Value Overwritten"),
        Column("purge", "Valve Purge Active"),
        Column("fault", "Output Fault"),
        Column("forced", "Forced Operation Active"),
    ),
    actions=(
        Action(
            "set_valve",
            "Set Actuating Value",
            (Param("value", "Actuating Value", minimum=0, maximum=100, unit="%"),),
        ),
        Action("reset_valve", "Reset Actuating Value"),
        Action("purge_valve", "Purge"),
        Action("reset_valve_fault", "Reset Fault"),
    ),
)

FAN = Values(
    "fan",
    "Fan",
    (
        Field("type", "Fan Type"),
        Field("operating_mode", "Fan Operating Mode"),
        Field("stage", "Fan Stage"),
        Field("speed", "Fan Speed", "%"),
        _OVERWRITTEN_FIELD,
        Field("fault", "Fault"),
        Field("limitation", "Limitation"),
        Field("active_limitation", "Active Limitation"),
        Field("enabled_stages", "Enabled Fan Stages"),
        Field("enabled_range", "Enabled Fan Range"),
    ),
)

RELAY = Values(
    "relay",
    "Relay",
    (
        Field("output", "Output"),
        Field("type", "Relay Type"),
        Field("state", "State"),
        _OVERWRITTEN_FIELD,
    ),
)


def outputs_page(fan: int, relay: bool) -> Page:
    blocks: list[Values | Table] = [VALVES]
    actions: list[Action] = []
    if fan == _STAGES:
        actions.append(
            Action(
                "set_fan_stage",
                "Set Fan Stage",
                (Param("stage", "Fan Stage", minimum=0, maximum=3),),
            )
        )
    elif fan == _CONTINUOUS:
        actions.append(
            Action(
                "set_fan_speed",
                "Set Fan Speed",
                (Param("speed", "Fan Speed", minimum=0, maximum=100, unit="%"),),
            )
        )
    if fan != _NO_FAN:
        blocks.append(FAN)
        actions.append(Action("reset_fan", "Reset Fan"))
    if relay:
        blocks.append(RELAY)
        actions += [
            Action("relay_on", "Relay On"),
            Action("relay_off", "Relay Off"),
            Action("relay_reset", "Reset Relay"),
        ]
    return Page("outputs", "Outputs", tuple(blocks), tuple(actions))


INPUTS_PAGE = Page(
    "inputs",
    "Inputs",
    (
        Table(
            "inputs",
            "Inputs",
            (
                Column("type", "Type"),
                Column("state", "State"),
                Column("temperature", "Temperature", "°C"),
                Column("sensor", "Sensor"),
                Column("overwritten", "Value Overwritten"),
                Column("active_when", "Active When"),
                Column("reaction_0", "Reaction on 0"),
                Column("reaction_1", "Reaction on 1"),
                Column("fan_stage", "Selected Fan Stage"),
                Column("adjustment", "Setpoint Adjustment", "K"),
                Column("increased", "Setpoint Increased"),
            ),
            actions=(
                Action("input_on", "On"),
                Action("input_off", "Off"),
                Action("input_reset", "Reset"),
            ),
        ),
    ),
)

CHANNEL_PAGE = Page(
    "channel",
    "Channel",
    (
        Values(
            "status",
            "Device Status",
            (
                _FUNCTION,
                _TOOL_ACCESS,
                _MODE,
                _ROOM_TEMPERATURE,
                Field("cyclical_monitoring", "Cyclical Monitoring"),
                _PURGE,
                _FORCED,
            ),
        ),
        Values(
            "temperatures",
            "Temperatures",
            (
                Field("flow", "Flow Temperature", "°C"),
                Field("return_flow", "Return Flow Temperature", "°C"),
            ),
        ),
        Values(
            "actuator",
            "Actuating Value",
            (Field("value", "Actuating Value", "%"), _OVERWRITTEN_FIELD),
        ),
        Values(
            "setpoint",
            "Setpoint",
            (
                Field("setpoint", "Setpoint", "°C"),
                _OVERWRITTEN_FIELD,
                Field("lower_limit", "Lower Limit", "°C"),
                Field("upper_limit", "Upper Limit", "°C"),
            ),
        ),
        Values("control_values", "Control Values", _component_fields("s")),
        Table(
            "pumps",
            "Pumps",
            (
                Column("state", "State"),
                Column("overwritten", "Value Overwritten"),
                Column("status_input", "Status Input"),
                Column("failure_input", "Failure Input"),
                Column("repair_input", "Repair Switch Input"),
            ),
            actions=(
                Action("pump_on", "On"),
                Action("pump_off", "Off"),
                Action("pump_reset", "Reset"),
            ),
        ),
    ),
    (
        Action(
            "set_actuating_value",
            "Set Actuating Value",
            (Param("value", "Actuating Value", minimum=0, maximum=100, unit="%"),),
        ),
        Action("reset_actuating_value", "Reset Actuating Value"),
        Action("purge_valve", "Purge"),
        # The band limits of the parameters are bytes.
        *_setpoint_actions(0, 255),
        *_component_actions("s"),
    ),
)

_CONTROLLER_ACTIONS = frozenset(
    {
        "set_setpoint",
        "reset_setpoint",
        "set_operating_mode",
        "reset_operating_mode",
        "set_p_component",
        "reset_p_component",
        "set_i_component",
        "reset_i_component",
    }
)
# The binary inputs of a pump: its status, its failure and its repair switch.
_PUMP_INPUTS = (
    (2, "status_input", (RUNNING, OFF)),
    (3, "failure_input", (ALARM, NO_ALARM)),
    (4, "repair_input", (ON, OFF)),
)


class _HvacDevice(Device):
    """What the three families share: parameters, controller and inputs."""

    def __init__(self, product: Product, version: int, variant: Variant) -> None:
        super().__init__(product, version)
        self.variant = variant
        self.layouts, self.size = layouts(variant)
        self._gated = variant.family != _VCS

    def _session(self, bus: Bus) -> _Session:
        return _Session(bus, self.size)

    def _letter(self, channel: int, index: int) -> str:
        return chr(
            ord("a") + channel * _INPUTS_PER_CHANNEL[self.variant.family] + index
        )

    async def _notes(self, session: _Session) -> list[Label]:
        if self._gated and await session.byte(5) != _FULL_ACCESS:
            return [READ_ONLY]
        return []

    async def _check_access(self, session: _Session) -> None:
        if self._gated and await session.byte(5) != _FULL_ACCESS:
            raise IbusError(READ_ONLY.text)

    async def _general(
        self, session: _Session, application: _Application
    ) -> dict[str, Value]:
        values: dict[str, Value] = {"function": _label(FUNCTIONS, application.function)}
        if self._gated:
            values["tool_access"] = _label(TOOL_ACCESS, await session.byte(5))
        return values

    async def _application(self, session: _Session, channel: int) -> _Application:
        offset = self.layouts[channel].application
        if self.variant.family == _HCCS:
            data = await session.parameters(offset, 4)
            return _Application(data[0], heating_output=data[2], cooling_output=data[3])
        data = await session.parameters(offset, 6)
        return _Application(
            data[0],
            two_pipe=not data[2] & 0x40,
            heating_output=data[3] & 3,
            cooling_output=data[3] >> 2 & 3,
            additional_heating_output=data[3] >> 4 & 3,
            additional_cooling_output=data[3] >> 6,
            window=bool(data[4] & 3),
            dew_point=bool(data[4] >> 3 & 3),
            level=bool(data[5] & 3),
        )

    async def _inputs(self, session: _Session, channel: int) -> list[_Input]:
        offset = self.layouts[channel].inputs
        found: list[_Input] = []
        for index in range(_INPUTS_PER_CHANNEL[self.variant.family]):
            data = await session.parameters(offset + index * _INPUT_SIZE, 6)
            found.append(_Input(data[0], data[4], data[5]))
        return found

    async def _temperature_mode(
        self, session: _Session, channel: int, instance: int = 0
    ) -> _Rtc:
        answer = await session.state(
            _READ, _CONTROLLER, channel, _TEMPERATURE_MODE, instance=instance, size=7
        )
        room, setpoint = struct.unpack_from("<hh", answer, 1)
        return _Rtc(
            None if room == _UNAVAILABLE else round(room * 0.01, 2),
            None if setpoint == _UNAVAILABLE else round(setpoint * 0.01, 2),
            answer[5],
            answer[6],
        )

    async def _input_state(
        self, session: _Session, channel: int, index: int, *, exact: bool = False
    ) -> bytes:
        """The state of an input: its value first, whether it is overridden last."""
        answer = await session.state(
            _READ, _INPUT, channel, 0, instance=index, size=3, exact=exact
        )
        return answer[1:]

    async def _temperature(
        self, session: _Session, channel: int, index: int, config: _Input
    ) -> float | Label | None:
        """The temperature of a temperature input in °C, None for another input."""
        if config.kind == _EXTERNAL_TEMPERATURE:
            rtc = await self._temperature_mode(session, channel, index)
            return _available(rtc.room)
        if config.kind != _TEMPERATURE:
            return None
        raw = await self._input_state(session, channel, index)
        if _uint16(raw, 0) in (0, 0xFFFF):
            return TEMPERATURE_ERROR
        return round(_int16(raw, 0) * 0.01, 2)

    async def _input_cells(
        self, session: _Session, channel: int, index: int, config: _Input
    ) -> dict[str, Value]:
        kind = config.kind
        family = self.variant.family
        cells: dict[str, Value] = {"type": _label(INPUT_TYPES, kind)}
        if kind in _TEMPERATURE_INPUTS[family]:
            if kind == _TEMPERATURE:
                cells["sensor"] = _label(SENSOR_TYPES, config.detail % 7)
            temperature = await self._temperature(session, channel, index, config)
            cells["temperature"] = temperature
        elif kind == _RCU and family != _HCCS:
            answer = await session.state(
                _READ, _INPUT, channel, 0, instance=index, size=5
            )
            if self.variant.fan != _NO_FAN:
                cells["fan_stage"] = _label(RCU_FAN_STAGES, answer[1])
            cells["increased"] = answer[3] != 0
            cells["adjustment"] = answer[4]
        elif kind in _SWITCHED_INPUTS[family]:
            raw = await self._input_state(session, channel, index)
            if kind == _SWITCH_SENSOR:
                cells["reaction_0"] = _label(REACTIONS, config.reaction_0)
                cells["reaction_1"] = _label(REACTIONS, config.reaction_1)
                if config.state_known:
                    cells["state"] = CLOSED if raw[0] == config.on_value() else OPENED
            else:
                on, off = INPUT_STATES[kind]
                cells["state"] = on if raw[0] == 1 else off
                if kind != _BINARY_INPUT:
                    cells["active_when"] = _label(ACTIVE_WHEN, config.detail)
            cells["overwritten"] = raw[-1] != 0
        return cells

    async def _read_inputs(self, session: _Session, channel: int) -> PageState:
        rows: list[Row] = []
        for index, config in enumerate(await self._inputs(session, channel)):
            cells = await self._input_cells(session, channel, index, config)
            rows.append(Row(str(index), self._letter(channel, index), cells))
        return PageState(rows={"inputs": rows}, notes=await self._notes(session))

    async def _run_input(
        self, session: _Session, channel: int, action: str, index: int
    ) -> None:
        config = (await self._inputs(session, channel))[index]
        name = self._letter(channel, index)
        if config.kind not in _SWITCHED_INPUTS[self.variant.family]:
            raise ValueError(f"Input {name} cannot be switched")
        if action == "input_reset":
            await session.state(_RESET, _INPUT, channel, 0, instance=index)
            return
        on = action == "input_on"
        if not config.can_switch(on):
            raise ValueError(
                f"No edge of input {name} switches " + ("on" if on else "off")
            )
        value = config.on_value() if on else config.off_value()
        await session.state(
            _SET, _INPUT, channel, 0, instance=index, payload=bytes((0, 0, 0, value))
        )

    async def _control_values(
        self, session: _Session, channel: int, rtc: _Rtc, overwritten: int
    ) -> dict[str, Value]:
        """P and I of the active mode: cooling when the controller cools, else heating."""
        answer = await session.state(_READ, _CONTROLLER, channel, _COMPONENTS, size=9)
        p, i = (5, 7) if rtc.cooling else (1, 3)
        p_bit, i_bit = (0x10, 0x20) if rtc.cooling else (4, 8)
        return {
            "p_component": round(_int16(answer, p) * 0.01, 2),
            "p_overwritten": bool(overwritten & p_bit),
            "i_component": _uint16(answer, i),
            "i_overwritten": bool(overwritten & i_bit),
        }

    async def _overwritten(self, session: _Session, channel: int) -> int:
        return (await session.state(_READ, _CONTROLLER, channel, _OVERWRITTEN, size=2))[
            1
        ]

    async def _run_controller(
        self,
        session: _Session,
        channel: int,
        action: str,
        values: Mapping[str, ParamValue],
    ) -> None:
        if not (await self._application(session, channel)).controller:
            raise IbusError(NO_CONTROLLER.text)
        layout = self.layouts[channel]
        family = self.variant.family
        if action == "set_setpoint":
            value = float(values["value"])
            if family == _HCCS:
                low, high = await session.parameters(layout.controller + 22, 2)
                if not low <= value <= high:
                    raise ValueError(f"value must be between {low} and {high}")
            elif (
                await self._temperature_mode(session, channel)
            ).operating_mode != _COMFORT:
                raise IbusError("The setpoint can be set in comfort mode only")
            await session.state(
                _SET, _CONTROLLER, channel, _SETPOINT, payload=_hundredths(value)
            )
        elif action == "reset_setpoint":
            await session.state(_RESET, _CONTROLLER, channel, _SETPOINT)
        elif action == "set_operating_mode":
            mode = int(values["mode"])
            if family == _VCS:
                enabled = await session.byte(layout.setpoints + 17) & 3
                if (mode == _ECONOMY and enabled in (1, 2)) or (
                    mode == _STANDBY and enabled == 2
                ):
                    raise ValueError(
                        f"The parameters do not enable operating mode {mode} of channel "
                        f"{self.channels[channel]}"
                    )
            await session.state(
                _SET, _CONTROLLER, channel, _OPERATING_MODE, payload=bytes((mode,))
            )
        elif action == "reset_operating_mode":
            await session.state(_RESET, _CONTROLLER, channel, _OPERATING_MODE)
        else:
            mode = (await self._temperature_mode(session, channel)).heating_cooling
            if mode not in (_COOLING, _HEATING, _UNKNOWN_MODE):
                raise IbusError(
                    f"The device sent the unknown heating/cooling mode {mode}"
                )
            cooling = mode == _COOLING
            if action.endswith("p_component"):
                task = _P_COOLING if cooling else _P_HEATING
            else:
                task = _I_COOLING if cooling else _I_HEATING
            if action.startswith("reset_"):
                await session.state(_RESET, _CONTROLLER, channel, task)
            elif task in (_P_COOLING, _P_HEATING):
                payload = _hundredths(float(values["value"]))
                await session.state(_SET, _CONTROLLER, channel, task, payload=payload)
            else:
                payload = struct.pack("<h", int(values["value"]))
                await session.state(_SET, _CONTROLLER, channel, task, payload=payload)


class RoomController(_HvacDevice):
    """An FCC/S or a VC/S: room temperature control with valves, fan and relay."""

    def __init__(self, product: Product, version: int, variant: Variant) -> None:
        super().__init__(product, version, variant)
        self._pages = (
            STATUS_PAGE,
            CONTROLLER_PAGE,
            outputs_page(variant.fan, variant.relay == 8),
            INPUTS_PAGE,
        )

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    async def _monitoring(self, session: _Session, channel: int) -> _Monitoring:
        offset = self.layouts[channel].device + _MONITORING_FLAGS[self.variant.family]
        flags = await session.byte(offset)
        return _Monitoring(
            bool(flags & 4),
            bool(flags & 8),
            bool(flags & 0x10),
            bool(flags & 0x20),
            bool(flags & 0x40),
            bool(flags & 0x80),
        )

    async def _valves(self, session: _Session, channel: int) -> list[_Valve]:
        offset = self.layouts[channel].valves
        found: list[_Valve] = []
        for index in range(self.variant.valves):
            if self.variant.analogue:
                data = await session.parameters(offset + 8 * index, 2)
                found.append(_Valve(_label(ANALOGUE_VALVES, data[1] & 1), data[0] == 0))
            else:
                kind = await session.byte(offset + 12 * index)
                found.append(
                    _Valve(_label(PWM_VALVES, kind), kind != _INACTIVE_PWM_VALVE)
                )
        return found

    async def _actuating_values(self, session: _Session, channel: int) -> bytes:
        return await session.state(
            _READ, _CONTROLLER, channel, _ACTUATING_VALUES, size=6
        )

    async def _fan_status(self, session: _Session, channel: int) -> _FanStatus:
        answer = await session.state(_READ, _FAN, channel, _FAN_STATUS, size=8)
        raw = answer[1:]
        return _FanStatus(
            raw[0],
            raw[1],
            raw[2],
            (raw[3] != 0, raw[4] != 0, raw[5] != 0),
            bool(raw[6] & 2),
            bool(raw[6] & 0x40),
        )

    async def _valve_status(self, session: _Session, channel: int, index: int) -> bytes:
        answer = await session.state(
            _READ, _VALVE, channel, _VALVE_STATUS, instance=index, size=4
        )
        return answer[1:]

    def _heating_cooling(
        self, application: _Application, rtc: _Rtc, actuating: bytes
    ) -> dict[str, Value]:
        values: dict[str, Value] = {
            "mode": _mode(rtc.heating_cooling),
            "system": SYSTEMS[0 if application.two_pipe else 1],
        }
        for mode, name, basic, additional, output in (
            (_HEATING, "heating", 1, 3, application.additional_heating_output),
            (_COOLING, "cooling", 2, 4, application.additional_cooling_output),
        ):
            if rtc.heating_cooling != mode:
                continue
            values[f"basic_stage_{name}"] = _percent(actuating[basic])
            if application.controller:
                values[f"additional_stage_{name}"] = _percent(actuating[additional])
                if application.two_pipe:
                    values[f"additional_{name}_output"] = STAGE_OUTPUTS.get(
                        output, UNKNOWN
                    )
        return values

    async def _read_status(self, session: _Session, channel: int) -> PageState:
        application = await self._application(session, channel)
        monitoring = await self._monitoring(session, channel)
        status = await self._general(session, application)
        rtc = await self._temperature_mode(session, channel)
        if application.controller:
            status["room_temperature"] = _available(rtc.room)
        actuating = await self._actuating_values(session, channel)
        if self.variant.fan != _NO_FAN:
            status["fan_automatic"] = (
                await self._fan_status(session, channel)
            ).automatic
        if application.window:
            status["window_open"] = bool(actuating[5] & 1)
        forced = purge = False
        for index, valve in enumerate(await self._valves(session, channel)):
            if valve.enabled:
                flags = (await self._valve_status(session, channel, index))[1]
                forced |= bool(flags & 4)
                purge |= bool(flags & 8)
        status["forced_operation"] = forced
        status["valve_purge"] = purge
        alerts: dict[str, Value] = {}
        if application.dew_point:
            alerts["dew_point"] = bool(actuating[5] & 2)
        if application.level:
            alerts["level_sensor"] = bool(actuating[5] & 4)
        cycle_bits = {
            "control_value": (monitoring.control_value, 1),
            "heating_cooling": (monitoring.heating_cooling, 2),
            "window_contact": (application.controller and monitoring.window, 4),
            "dew_point": (application.controller and monitoring.dew_point, 8),
            "level_sensor": (application.controller and monitoring.level, 0x10),
        }
        exceeded: dict[str, Value] = {}
        if any(shown for shown, _ in cycle_bits.values()):
            bits = (await session.state(_READ, _MONITORING, channel, 0, size=2))[1]
            for key, (shown, bit) in cycle_bits.items():
                if shown:
                    exceeded[key] = bool(bits & bit)
        return PageState(
            values={
                "status": status,
                "heating_cooling": self._heating_cooling(application, rtc, actuating),
                "alerts": alerts or {"info": NO_ALERTS},
                "cyclical_monitoring": {"activated": monitoring.cyclic},
                "exceeded_cycle_time": exceeded or {"info": NO_MONITORING},
            },
            notes=await self._notes(session),
        )

    async def _read_controller(self, session: _Session, channel: int) -> PageState:
        notes = await self._notes(session)
        application = await self._application(session, channel)
        if not application.controller:
            return PageState(notes=[*notes, NO_CONTROLLER])
        rtc = await self._temperature_mode(session, channel)
        overwritten = await self._overwritten(session, channel)
        task = _COOLING_SETPOINTS if rtc.cooling else _HEATING_SETPOINTS
        answer = await session.state(_READ, _CONTROLLER, channel, task, size=9)
        comfort, standby, economy, protection = struct.unpack_from("<hhhh", answer, 1)
        setpoints: dict[str, Value] = {
            "comfort": round(comfort * 0.01, 2),
            "protection": round(protection * 0.01, 2),
        }
        if self.variant.family == _VCS:
            data = await session.parameters(self.layouts[channel].setpoints, 18)
            relative = bool(data[17] & 0x20)
            setpoints["definition"] = DEFINITIONS[1 if relative else 0]
            if relative:
                setpoints["standby_offset"] = data[4] if rtc.cooling else data[2]
                setpoints["economy_offset"] = data[5] if rtc.cooling else data[3]
            else:
                setpoints["standby"] = data[8] if rtc.cooling else data[6]
                setpoints["economy"] = data[9] if rtc.cooling else data[7]
        else:
            setpoints["standby"] = round(standby * 0.01, 2)
            setpoints["economy"] = round(economy * 0.01, 2)
        actuating = await self._actuating_values(session, channel)
        return PageState(
            values={
                "controller": {
                    "room_temperature": _available(rtc.room),
                    "operating_mode": _label(OPERATING_MODES, rtc.operating_mode),
                    "operating_mode_overwritten": bool(overwritten & 2),
                    "setpoint": _available(rtc.setpoint),
                    "setpoint_overwritten": bool(overwritten & 1),
                },
                "control_values": await self._control_values(
                    session, channel, rtc, overwritten
                ),
                "setpoints": setpoints,
                "heating_cooling": self._heating_cooling(application, rtc, actuating),
            },
            notes=notes,
        )

    def _valve_mode(
        self, application: _Application, index: int, rtc: _Rtc, actuating: bytes
    ) -> int:
        """Heating or cooling of a valve: of an actuator channel the channel's mode, else
        the stage the parameters give the output, in a 2-pipe system also the additional
        stage while it is active."""
        if not application.controller:
            return rtc.heating_cooling
        output = index + 1
        if application.two_pipe:
            if (
                application.additional_cooling_output == output
                and rtc.cooling
                and actuating[4]
            ):
                return _COOLING
            if (
                application.additional_heating_output == output
                and rtc.heating_cooling == _HEATING
                and actuating[3]
            ):
                return _HEATING
        if application.heating_output == output:
            return _HEATING
        if application.cooling_output == output:
            return _COOLING
        return 0xFF

    def _relay_output(self) -> str:
        return "D" if self.variant.fan == _CONTINUOUS else "F"

    async def _read_fan(self, session: _Session, channel: int) -> dict[str, Value]:
        offset = self.layouts[channel].fan
        status = await self._fan_status(session, channel)
        limitation = status.limitation
        values: dict[str, Value] = {
            "speed": _percent(status.speed),
            "overwritten": status.mode == _FAN_OVERRIDDEN,
            "fault": status.fault,
            "limitation": limitation is not None,
        }
        if limitation is not None:
            values["active_limitation"] = limitation + 1
        if self.variant.fan == _STAGES:
            config = await session.parameters(offset + 8, 15)
            enabled = _enabled_stages(config, limitation)
            values.update(
                type=STAGE_FAN,
                operating_mode=FAN_MODES[config[0] >> 2 & 1],
                stage=status.stage,
                enabled_stages=UNKNOWN
                if enabled is None
                else ",".join(str(stage) for stage in enabled),
            )
        else:
            values.update(type=CONTINUOUS_FAN, operating_mode=VOLTAGE)
            if limitation is None:
                values["enabled_range"] = FULL_RANGE
            else:
                low, high = await session.parameters(offset + 10 + 2 * limitation, 2)
                values["enabled_range"] = f"{low}% - {high}%"
        return values

    async def _read_outputs(self, session: _Session, channel: int) -> PageState:
        application = await self._application(session, channel)
        rows: list[Row] = []
        rtc: _Rtc | None = None
        actuating = b""
        for index, valve in enumerate(await self._valves(session, channel)):
            cells: dict[str, Value] = {"type": valve.kind}
            if valve.enabled:
                raw = await self._valve_status(session, channel, index)
                if rtc is None:
                    rtc = await self._temperature_mode(session, channel)
                    actuating = await self._actuating_values(session, channel)
                mode = self._valve_mode(application, index, rtc, actuating)
                cells.update(
                    mode=_mode(mode),
                    value=_percent(raw[0]),
                    overwritten=raw[2] != 0,
                    purge=bool(raw[1] & 8),
                    fault=bool(raw[1] & 2),
                    forced=bool(raw[1] & 4),
                )
            rows.append(Row(str(index), "ABCD"[index + channel], cells))
        values: dict[str, dict[str, Value]] = {}
        if self.variant.fan != _NO_FAN:
            values["fan"] = await self._read_fan(session, channel)
        if self.variant.relay == 8:
            values["relay"] = await self._read_relay(session, channel)
        return PageState(
            values=values, rows={"valves": rows}, notes=await self._notes(session)
        )

    async def _read_relay(self, session: _Session, channel: int) -> dict[str, Value]:
        config = await session.parameters(self.layouts[channel].relay, 2)
        values: dict[str, Value] = {"output": self._relay_output()}
        if config[0] != 1:
            values["type"] = DISABLED
            return values
        answer = await session.state(_READ, _RELAY, channel, 0, size=3, exact=True)
        values.update(
            type=_label(RELAY_TYPES, config[1]),
            state=ON if answer[1] == 1 else OFF,
            overwritten=answer[2] != 0,
        )
        return values

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        session = self._session(bus)
        if page == STATUS_PAGE.key:
            return await self._read_status(session, channel)
        if page == CONTROLLER_PAGE.key:
            return await self._read_controller(session, channel)
        if page == INPUTS_PAGE.key:
            return await self._read_inputs(session, channel)
        return await self._read_outputs(session, channel)

    async def _run_valve(
        self, session: _Session, channel: int, action: str, index: int, value: int
    ) -> None:
        letter = "ABCD"[index + channel]
        if not (await self._valves(session, channel))[index].enabled:
            raise ValueError(f"Output {letter} is not in use")
        if action == "set_valve":
            await session.state(
                _SET,
                _VALVE,
                channel,
                _VALVE_VALUE,
                instance=index,
                payload=bytes((255 * value // 100,)),
            )
        elif action == "reset_valve":
            await session.state(_RESET, _VALVE, channel, _VALVE_VALUE, instance=index)
        elif action == "purge_valve":
            if not await session.byte(self.layouts[channel].purges + 8 * index):
                raise ValueError(
                    f"The parameters do not enable the purge of output {letter}"
                )
            await session.state(_SET, _VALVE, channel, _VALVE_PURGE, instance=index)
        else:
            await session.state(
                _SET, _VALVE, channel, _VALVE_RESET_FAULT, instance=index
            )

    async def _run_fan(
        self,
        session: _Session,
        channel: int,
        action: str,
        values: Mapping[str, ParamValue],
    ) -> None:
        stages = self.variant.fan == _STAGES
        if action == "reset_fan":
            task = _FAN_STAGE if stages else _FAN_SPEED
            await session.state(_RESET, _FAN, channel, task)
        elif action == "set_fan_speed":
            speed = (int(values["speed"]) * 255 + 50) // 100
            await session.state(
                _SET, _FAN, channel, _FAN_SPEED, payload=bytes((speed,))
            )
        else:
            stage = int(values["stage"])
            config = await session.parameters(self.layouts[channel].fan + 8, 15)
            limitation = (await self._fan_status(session, channel)).limitation
            enabled = _enabled_stages(config, limitation)
            if enabled is None:
                raise IbusError(
                    "The parameters give the active fan limitation an unknown value"
                )
            if stage not in enabled:
                raise ValueError(f"Fan stage {stage} is not enabled")
            await session.state(
                _SET, _FAN, channel, _FAN_STAGE, payload=bytes((stage,))
            )

    async def _run_relay(self, session: _Session, channel: int, action: str) -> None:
        if await session.byte(self.layouts[channel].relay) != 1:
            raise ValueError(f"Output {self._relay_output()} is not in use")
        if action == "relay_reset":
            await session.state(_RESET, _RELAY, channel, 0)
        else:
            on = 1 if action == "relay_on" else 0
            await session.state(_SET, _RELAY, channel, 0, payload=bytes((on,)))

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
        target, table = self.page(page).action(action)
        self.check_channel(channel)
        values = target.check(args)
        index = 0
        if table is VALVES:
            index = _index(row, self.variant.valves)
        elif table is not None:
            index = _index(row, _INPUTS_PER_CHANNEL[self.variant.family])
        session = self._session(bus)
        await self._check_access(session)
        if action in _CONTROLLER_ACTIONS:
            await self._run_controller(session, channel, action, values)
        elif table is VALVES:
            value = int(values.get("value", 0))
            await self._run_valve(session, channel, action, index, value)
        elif table is not None:
            await self._run_input(session, channel, action, index)
        elif action.startswith("relay_"):
            await self._run_relay(session, channel, action)
        else:
            await self._run_fan(session, channel, action, values)
        return None


class CircuitController(_HvacDevice):
    """An HCC/S: two heating or cooling circuits with a valve and a pump each."""

    def pages(self) -> tuple[Page, ...]:
        return (CHANNEL_PAGE, INPUTS_PAGE)

    async def _merged(self, session: _Session) -> bool:
        """Whether both channels drive one double pump; channel A then shows both."""
        offset = self.layouts[0].application - 4
        return bool(await session.byte(offset + 1) & 1)

    async def _read_channel(self, session: _Session, channel: int) -> PageState:
        notes = await self._notes(session)
        merged = await self._merged(session)
        if merged and channel == 1:
            return PageState(notes=[*notes, MERGED])
        application = await self._application(session, channel)
        layout = self.layouts[channel]
        status = await self._general(session, application)
        rtc = await self._temperature_mode(session, channel)
        status["mode"] = _mode(rtc.heating_cooling)
        if application.controller:
            status["room_temperature"] = _available(rtc.room)
        status["cyclical_monitoring"] = bool(await session.byte(layout.device + 22) & 2)
        answer = await session.state(_READ, _VALVE, channel, _VALVE_STATUS, size=4)
        raw = answer[1:]
        status["valve_purge"] = bool(raw[1] & 8)
        status["forced_operation"] = bool(raw[1] & 4)
        values: dict[str, dict[str, Value]] = {
            "status": status,
            "actuator": {"value": _percent(raw[0]), "overwritten": raw[2] != 0},
        }
        inputs = await self._inputs(session, channel)
        temperatures: dict[str, Value] = {}
        for index, key in ((0, "flow"), (1, "return_flow")):
            temperature = await self._temperature(
                session, channel, index, inputs[index]
            )
            if temperature is not None:
                temperatures[key] = temperature
        values["temperatures"] = temperatures
        if application.controller:
            low, high = await session.parameters(layout.controller + 22, 2)
            overwritten = await self._overwritten(session, channel)
            values["setpoint"] = {
                "setpoint": _available(rtc.setpoint),
                "overwritten": bool(overwritten & 1),
                "lower_limit": low,
                "upper_limit": high,
            }
            values["control_values"] = await self._control_values(
                session, channel, rtc, overwritten
            )
        rows: list[Row] = []
        for key, pump in enumerate((0, 1) if merged else (channel,)):
            answer = await session.state(_READ, _PUMP, pump, 0, size=3, exact=True)
            cells: dict[str, Value] = {
                "state": ON if answer[1] else OFF,
                "overwritten": answer[2] != 0,
            }
            pump_inputs = (
                inputs if pump == channel else await self._inputs(session, pump)
            )
            for index, column, (active, inactive) in _PUMP_INPUTS:
                if pump_inputs[index].kind == _BINARY_INPUT:
                    raw = await self._input_state(session, pump, index, exact=True)
                    on = raw[0] != 0
                    cells[column] = active if on else inactive
            rows.append(Row(str(key), "AB"[pump], cells))
        return PageState(values=values, rows={"pumps": rows}, notes=notes)

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        session = self._session(bus)
        if page == INPUTS_PAGE.key:
            return await self._read_inputs(session, channel)
        return await self._read_channel(session, channel)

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
        target, table = self.page(page).action(action)
        self.check_channel(channel)
        values = target.check(args)
        index = 0
        if page == INPUTS_PAGE.key:
            index = _index(row, _INPUTS_PER_CHANNEL[_HCCS])
        elif table is not None:
            index = _index(row, 2)
            if channel == 1 and index == 1:
                raise ValueError("Channel B has one pump: unknown row 1")
        session = self._session(bus)
        await self._check_access(session)
        if page == INPUTS_PAGE.key:
            await self._run_input(session, channel, action, index)
            return None
        merged = await self._merged(session)
        if merged and channel == 1:
            raise IbusError(MERGED.text)
        if table is not None:
            if not merged and index == 1:
                raise ValueError("Unknown row 1")
            pump = index if merged else channel
            if action == "pump_reset":
                await session.state(_RESET, _PUMP, pump, 0)
            else:
                on = 1 if action == "pump_on" else 0
                await session.state(_SET, _PUMP, pump, 0, payload=bytes((on,)))
        elif action in _CONTROLLER_ACTIONS:
            await self._run_controller(session, channel, action, values)
        elif action == "set_actuating_value":
            value = 255 * int(values["value"]) // 100
            await session.state(
                _SET, _VALVE, channel, _VALVE_VALUE, payload=bytes((value,))
            )
        elif action == "reset_actuating_value":
            await session.state(_RESET, _VALVE, channel, _VALVE_VALUE)
        else:
            await session.state(_SET, _VALVE, channel, _VALVE_PURGE)
        return None


_PRODUCTS: dict[int, tuple[str, Variant]] = {
    0xA0B0: ("FCC/S 1.1.1.1", Variant(_FCCS, 2, False, _STAGES, 8, 12)),
    0xA0B1: ("FCC/S 1.1.2.1", Variant(_FCCS, 2, False, _STAGES, 8, 12, True)),
    0xA0B2: ("FCC/S 1.2.1.1", Variant(_FCCS, 2, True, _STAGES, 8, 12)),
    0xA0B3: ("FCC/S 1.2.2.1", Variant(_FCCS, 2, True, _STAGES, 8, 12, True)),
    0xA0B4: ("FCC/S 1.3.1.1", Variant(_FCCS, 2, True, _CONTINUOUS, 8, 12)),
    0xA0B5: ("FCC/S 1.3.2.1", Variant(_FCCS, 2, True, _CONTINUOUS, 8, 12, True)),
    0xA0B6: ("FCC/S 1.4.1.1", Variant(_FCCS, 1, False, _STAGES, 2, 10)),
    0xA0C4: ("FCC/S 1.5.1.1", Variant(_FCCS, 2, False, _CONTINUOUS, 8, 12)),
    0xA0C5: ("FCC/S 1.5.2.1", Variant(_FCCS, 2, False, _CONTINUOUS, 8, 12, True)),
    0xA0B7: ("HCC/S 2.1.1.1", Variant(_HCCS, analogue=True, application_size=4)),
    0xA0B8: (
        "HCC/S 2.1.2.1",
        Variant(_HCCS, analogue=True, application_size=4, manual=True),
    ),
    0xA0B9: ("HCC/S 2.2.1.1", Variant(_HCCS, application_size=4)),
    0xA0BA: ("HCC/S 2.2.2.1", Variant(_HCCS, application_size=4, manual=True)),
    0xA0BB: ("VC/S 4.1.1", Variant(_VCS)),
    0xA0BC: ("VC/S 4.2.1", Variant(_VCS, manual=True)),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The FCC/S, HCC/S and VC/S of ABB and Busch-Jaeger, every version."""
    known = _PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    name, variant = known
    product = Product(name, _CHANNELS[variant.family])
    if variant.family == _HCCS:
        return CircuitController(product, version, variant)
    return RoomController(product, version, variant)


def examples() -> tuple[Device, ...]:
    """Every product, for the labels and the tests."""
    found = (device(ABB, number, 0x10) for number in _PRODUCTS)
    return tuple(d for d in found if d is not None)
