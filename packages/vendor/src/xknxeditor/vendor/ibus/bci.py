"""ABB Boiler/Chiller Interface BCI/S1.1.1.

Every request is a function property command to object 7. Property 204 gives the parameters,
nine bytes per part. Property 201 reads states and overrides outputs and inputs with
``[0, access << 4 | function, instance, channel, task, payload...]``; its answers start with a
byte that is not part of the state. Numbers are little-endian, temperatures in hundredths.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Action,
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

NUMBER = 0xA0BD
INPUT_COUNT = 7

_OBJECT = 7
_STATE = 201
_PARAMETERS = 204
_PART_SIZE = 9
_PARTS = 44
# The pause after each command, in seconds.
_PAUSE = 0.1
# Bytes of the parameters up to the end of the generator's.
_USED_SIZE = 372

_SET, _RESET, _READ = 0, 1, 4
_INPUT, _CONTROLLER, _RELAY, _PUMP, _GENERATOR = 6, 8, 11, 12, 14
_EXCITATION, _FLAGS, _SETPOINT, _ROOM_TEMPERATURE = 0, 1, 2, 8

_INVALID_EXCITATION = 0x7FFFFFFF
_UNAVAILABLE_TEMPERATURE = 0x7FFF

# Input types (the index into INPUT_TYPES).
DISABLED, WINDOW_CONTACT = 0, 2
TEMPERATURE, SWITCH_SENSOR, BINARY_INPUT, EXTERNAL_TEMPERATURE = 5, 6, 7, 8
# Reactions of a switch sensor to an edge.
_REACT_ON, _REACT_OFF = 1, 2

# Inputs with a meaning of their own on the channel page.
_INPUT_A, _INPUT_B, _INPUT_C, _INPUT_D, _INPUT_E, _INPUT_F, _INPUT_G = range(7)

ON, OFF = Label("On"), Label("Off")
RUNNING, ALARM, NO_ALARM = Label("Running"), Label("Alarm"), Label("No alarm")
OPENED, CLOSED = Label("Opened"), Label("Closed")
SENSOR_ERROR, NOT_AVAILABLE = Label("Sensor error"), Label("Not available")
GENERATOR_TYPES = (
    Label("Absolute temperature"),
    Label("Temperature offset"),
    Label("Power output"),
)
# The setpoint field of each generator type, which has its unit.
_SETPOINT_FIELDS = ("setpoint_temperature", "setpoint_offset", "setpoint_power")
INPUT_TYPES = (
    Label("Disabled"),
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
REACTIONS = (
    Label("No edge evaluation"),
    ON,
    OFF,
    Label("Toggle"),
    Label("Terminate"),
)


def input_name(index: int) -> str:
    return "abcdefg"[index]


def request(access: int, function: int, instance: int, task: int) -> bytes:
    """A request to property 201 of the one channel."""
    return bytes((0, access << 4 | function, instance, 0, task))


@dataclass(frozen=True)
class InputConfiguration:
    kind: int
    # Temperature: the sensor; switch sensor: the reactions to a 0 and a 1.
    sensor: int = 0
    reaction_0: int = 0
    reaction_1: int = 0

    @property
    def temperature(self) -> bool:
        return self.kind in (TEMPERATURE, EXTERNAL_TEMPERATURE)

    @property
    def switchable(self) -> bool:
        return self.kind in (BINARY_INPUT, SWITCH_SENSOR)

    def on_value(self) -> int:
        """The input value that switches on: for a switch sensor the edge reacting with
        on."""
        if self.kind == SWITCH_SENSOR:
            return 0 if self.reaction_0 == _REACT_ON else 1
        return 1

    def off_value(self) -> int:
        if self.kind == SWITCH_SENSOR:
            if self.reaction_0 == _REACT_OFF:
                return 0
            return 1 if self.reaction_1 == _REACT_OFF else 0
        return 0

    def can_switch(self, on: bool) -> bool:
        """Whether the input can be switched on (off): a switch sensor needs an edge
        reacting so."""
        if self.kind != SWITCH_SENSOR:
            return True
        return (_REACT_ON if on else _REACT_OFF) in (self.reaction_0, self.reaction_1)

    @property
    def state_known(self) -> bool:
        """A switch sensor's state means something only when both edges switch."""
        return self.kind != SWITCH_SENSOR or {self.reaction_0, self.reaction_1} <= {
            _REACT_ON,
            _REACT_OFF,
        }


@dataclass(frozen=True)
class Configuration:
    """What the parameters say about the generator, the monitoring and the inputs."""

    cyclical_monitoring: bool
    inputs: tuple[InputConfiguration, ...]
    generator_type: int
    # The generator reports its status on input f and its failure on input g.
    status_input: bool
    failure_input: bool


def parse_configuration(data: bytes) -> Configuration:
    if len(data) < _USED_SIZE:
        raise IbusError(f"The BCI/S sent {len(data)} bytes of parameters")
    inputs: list[InputConfiguration] = []
    for index in range(INPUT_COUNT):
        offset = 48 + 44 * index
        kind = data[offset]
        properties = data[offset + 4 : offset + 6]
        if kind == TEMPERATURE:
            inputs.append(InputConfiguration(kind, sensor=properties[0] % 7))
        elif kind == SWITCH_SENSOR:
            inputs.append(
                InputConfiguration(
                    kind,
                    reaction_0=properties[1] & 7,
                    reaction_1=properties[1] >> 3 & 7,
                )
            )
        else:
            inputs.append(InputConfiguration(kind))
    return Configuration(
        cyclical_monitoring=bool(data[26] & 2),
        inputs=tuple(inputs),
        generator_type=data[364],
        status_input=bool(data[366] & 2),
        failure_input=bool(data[366] & 4),
    )


async def read_configuration(bus: Bus) -> Configuration:
    parts: list[bytes] = []
    for part in range(_PARTS):
        answer = await bus.function(_OBJECT, _PARAMETERS, bytes((part,)))
        await bus.sleep(_PAUSE)
        if len(answer) > _PART_SIZE or (len(answer) < _PART_SIZE and part < _PARTS - 1):
            raise IbusError(
                f"The BCI/S sent part {part + 1} of its parameters with {len(answer)} bytes"
            )
        parts.append(answer)
    return parse_configuration(b"".join(parts))


async def state(bus: Bus, data: bytes, *, size: int, exact: bool = False) -> bytes:
    """The answer to a request for a state, ``size`` bytes long (at least, unless
    ``exact``)."""
    answer = await bus.function(_OBJECT, _STATE, data)
    await bus.sleep(_PAUSE)
    if len(answer) < size or (exact and len(answer) != size):
        raise IbusError(
            f"The BCI/S answered request {data[1:5].hex(' ')} with {len(answer)} bytes"
        )
    return answer


async def command(bus: Bus, data: bytes) -> None:
    await bus.function(_OBJECT, _STATE, data)
    await bus.sleep(_PAUSE)


def _int16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<h", data, offset)[0]


async def read_temperature(bus: Bus, index: int, kind: int) -> float | Label:
    """The temperature of an input in °C: measured, or one received from the bus."""
    if kind == EXTERNAL_TEMPERATURE:
        answer = await state(
            bus, request(_READ, _CONTROLLER, index, _ROOM_TEMPERATURE), size=7
        )
        value = _int16(answer, 1)
        if value == _UNAVAILABLE_TEMPERATURE:
            return NOT_AVAILABLE
        return round(value * 0.01, 2)
    raw = await read_input(bus, index, size=2)
    if int.from_bytes(raw[:2], "little") in (0, 0xFFFF):
        return SENSOR_ERROR
    return round(_int16(raw, 0) * 0.01, 2)


async def read_input(bus: Bus, index: int, *, size: int, exact: bool = False) -> bytes:
    """The state of an input, ``size`` bytes (at least, unless ``exact``): its value
    first, whether it is overridden last."""
    data = request(_READ, _INPUT, index, 0)
    return (await state(bus, data, size=1 + size, exact=exact))[1:]


async def read_output(bus: Bus, function: int) -> tuple[bool, bool]:
    """Whether the relay or the pump is on, and whether it is overridden."""
    answer = await state(bus, request(_READ, function, 0, 0), size=3, exact=True)
    return (answer[1] == 1 if function == _RELAY else answer[1] != 0), answer[2] != 0


def _on_off(value: bool) -> Label:
    return ON if value else OFF


async def read_channel(bus: Bus, configuration: Configuration) -> PageState:
    excitation = await state(bus, request(_READ, _GENERATOR, 0, _EXCITATION), size=9)
    flags = (await state(bus, request(_READ, _GENERATOR, 0, _FLAGS), size=2))[1]
    setpoint, voltage = struct.unpack_from("<ii", excitation, 1)
    generator: dict[str, Value] = {
        "type": _label(GENERATOR_TYPES, configuration.generator_type),
        "control_value": int(voltage * 0.01),
        "overwritten": bool(flags & 2),
    }
    if configuration.generator_type < len(_SETPOINT_FIELDS):
        generator[_SETPOINT_FIELDS[configuration.generator_type]] = (
            NOT_AVAILABLE
            if setpoint == _INVALID_EXCITATION
            else round(setpoint * 0.01, 2)
        )
    pump_on, pump_overwritten = await read_output(bus, _PUMP)
    pump: dict[str, Value] = {
        "state": _on_off(pump_on),
        "overwritten": pump_overwritten,
    }
    inputs = configuration.inputs
    for index, key, (active, inactive) in (
        (_INPUT_C, "input_c", (RUNNING, OFF)),
        (_INPUT_D, "input_d", (ALARM, NO_ALARM)),
        (_INPUT_E, "input_e", (ON, OFF)),
    ):
        if inputs[index].kind == BINARY_INPUT:
            on = (await read_input(bus, index, size=2, exact=True))[0] != 0
            pump[key] = active if on else inactive
    boiler: dict[str, Value] = {}
    for index, key in ((_INPUT_A, "input_a"), (_INPUT_B, "input_b")):
        if inputs[index].temperature:
            boiler[key] = await read_temperature(bus, index, inputs[index].kind)
    if configuration.status_input:
        running = (await read_input(bus, _INPUT_F, size=2))[0] == 1
        boiler["input_f"] = RUNNING if running else OFF
    if configuration.failure_input:
        alarm = (await read_input(bus, _INPUT_G, size=2))[0] == 1
        boiler["input_g"] = ALARM if alarm else NO_ALARM
    switch_on, switch_overwritten = await read_output(bus, _RELAY)
    boiler["switch"] = _on_off(switch_on)
    boiler["overwritten"] = switch_overwritten
    return PageState(
        values={
            "status": {
                "cyclical_monitoring": configuration.cyclical_monitoring,
                "generator_failure": bool(flags & 1),
                "forced_operation": bool(flags & 4),
            },
            "generator": generator,
            "boiler": boiler,
            "pump": pump,
        }
    )


def _label(labels: tuple[Label, ...], value: int) -> Label | None:
    return labels[value] if value < len(labels) else None


async def read_inputs(bus: Bus, configuration: Configuration) -> PageState:
    rows: list[Row] = []
    for index, config in enumerate(configuration.inputs):
        cells: dict[str, Value] = {"type": _label(INPUT_TYPES, config.kind)}
        if config.kind == TEMPERATURE:
            cells["sensor"] = _label(SENSOR_TYPES, config.sensor)
        if config.temperature:
            cells["temperature"] = await read_temperature(bus, index, config.kind)
        elif config.switchable:
            raw = await read_input(bus, index, size=1)
            if config.kind == SWITCH_SENSOR:
                cells["reaction_0"] = _label(REACTIONS, config.reaction_0)
                cells["reaction_1"] = _label(REACTIONS, config.reaction_1)
                if config.state_known:
                    cells["state"] = CLOSED if raw[0] == config.on_value() else OPENED
            else:
                cells["state"] = OPENED if raw[0] == 1 else CLOSED
            cells["overwritten"] = len(raw) >= 2 and raw[-1] != 0
        rows.append(Row(str(index), input_name(index), cells))
    return PageState(rows={"inputs": rows})


_OVERWRITTEN = Field("overwritten", "Value Overwritten")

CHANNEL_PAGE = Page(
    "channel",
    "Channel",
    (
        Values(
            "status",
            "Device Status",
            (
                Field("cyclical_monitoring", "Cyclical Monitoring"),
                Field("generator_failure", "Generator Failure"),
                Field("forced_operation", "Forced Operation Active"),
            ),
        ),
        Values(
            "generator",
            "Generator",
            (
                Field("type", "Generator Type"),
                Field("setpoint_temperature", "Setpoint", "°C"),
                Field("setpoint_offset", "Setpoint", "K"),
                Field("setpoint_power", "Setpoint", "%"),
                Field("control_value", "Generator Control Value", "mV"),
                _OVERWRITTEN,
            ),
        ),
        Values(
            "boiler",
            "Boiler/Chiller Control",
            (
                Field("switch", "Boiler/Chiller Switch"),
                _OVERWRITTEN,
                Field("input_a", "Input a", "°C"),
                Field("input_b", "Input b", "°C"),
                Field("input_f", "Input f: Status"),
                Field("input_g", "Input g: Failure"),
            ),
        ),
        Values(
            "pump",
            "Pump A",
            (
                Field("state", "State"),
                _OVERWRITTEN,
                Field("input_c", "Input c: Status"),
                Field("input_d", "Input d: Failure"),
                Field("input_e", "Input e: Repair Switch"),
            ),
        ),
    ),
    (
        Action(
            "set_setpoint",
            "Set Setpoint",
            (Param("value", "Setpoint", "float", minimum=-300, maximum=300),),
        ),
        Action("reset_setpoint", "Reset Setpoint"),
        Action("boiler_on", "Boiler/Chiller On"),
        Action("boiler_off", "Boiler/Chiller Off"),
        Action("boiler_reset", "Reset Boiler/Chiller"),
        Action("pump_on", "Pump A On"),
        Action("pump_off", "Pump A Off"),
        Action("pump_reset", "Reset Pump A"),
    ),
)

INPUTS_PAGE = Page(
    "inputs",
    "Inputs",
    (
        Table(
            "inputs",
            "Inputs",
            (
                Column("type", "Type"),
                Column("sensor", "Sensor"),
                Column("temperature", "Temperature", "°C"),
                Column("state", "State"),
                Column("overwritten", "Value Overwritten"),
                Column("reaction_0", "Reaction on 0"),
                Column("reaction_1", "Reaction on 1"),
            ),
            actions=(
                Action("input_on", "On"),
                Action("input_off", "Off"),
                Action("input_reset", "Reset"),
            ),
        ),
    ),
)

# The output and its value of the actions on the relay and the pump; None resets.
_OUTPUT_ACTIONS: dict[str, tuple[int, int | None]] = {
    "boiler_on": (_RELAY, 1),
    "boiler_off": (_RELAY, 0),
    "boiler_reset": (_RELAY, None),
    "pump_on": (_PUMP, 1),
    "pump_off": (_PUMP, 0),
    "pump_reset": (_PUMP, None),
}


_INPUT_ROWS = {str(index): index for index in range(INPUT_COUNT)}


def _input_of(row: str | None) -> int:
    if row not in _INPUT_ROWS:
        raise ValueError("Unknown input")
    return _INPUT_ROWS[row]


class BoilerChillerInterface(Device):
    def pages(self) -> tuple[Page, ...]:
        return (CHANNEL_PAGE, INPUTS_PAGE)

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        configuration = await read_configuration(bus)
        if page == CHANNEL_PAGE.key:
            return await read_channel(bus, configuration)
        return await read_inputs(bus, configuration)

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
        if action == "set_setpoint":
            # Hundredths, cut toward zero.
            hundredths = int(round(float(target.check(args)["value"]) * 100, 6))
            data = request(_SET, _GENERATOR, 0, _SETPOINT)
            await command(bus, data + struct.pack("<i", hundredths))
        elif action == "reset_setpoint":
            await command(bus, request(_RESET, _GENERATOR, 0, _SETPOINT))
        elif action in _OUTPUT_ACTIONS:
            function, value = _OUTPUT_ACTIONS[action]
            if value is None:
                await command(bus, request(_RESET, function, 0, 0))
            else:
                await command(bus, request(_SET, function, 0, 0) + bytes((value,)))
        else:
            index = _input_of(row)
            config = (await read_configuration(bus)).inputs[index]
            if not config.switchable:
                raise ValueError(
                    f"Input {input_name(index)} is not a binary input or switch sensor"
                )
            if action == "input_reset":
                await command(bus, request(_RESET, _INPUT, index, 0))
            else:
                on = action == "input_on"
                if not config.can_switch(on):
                    raise ValueError(
                        f"No edge of input {input_name(index)} switches "
                        + ("on" if on else "off")
                    )
                value = config.on_value() if on else config.off_value()
                await command(
                    bus, request(_SET, _INPUT, index, 0) + bytes((0, 0, 0, value))
                )
        return None


PRODUCT = Product("BCI/S1.1.1")


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The BCI/S1.1.1 of ABB and Busch-Jaeger, every version."""
    if number != NUMBER or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    return BoilerChillerInterface(PRODUCT, version)


def examples() -> tuple[Device, ...]:
    found = device(ABB, NUMBER, 0x10)
    return (found,) if found is not None else ()
