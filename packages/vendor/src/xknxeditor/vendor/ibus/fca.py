"""ABB fan coil actuators FCA/S 1.1.1.2, 1.1.2.2 (PWM valves) and FCA/S 1.2.1.2, 1.2.2.2
(0-10 V valves).

Each kind of channel has its own interface object: switch outputs 6, fans 7, analog inputs 8,
binary inputs 9 and valves 10. Outputs and fans are chosen by writing their number into
property 200 and read from 203 (configuration) or 202 (state) and commanded through property
200; valves and inputs use the requests of the analog sensors (see
:mod:`xknxeditor.vendor.ibus.analog`).
"""

from __future__ import annotations

import struct
from collections.abc import Mapping

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.analog import (
    CHANNEL_DATA,
    CONTACT_LEVEL,
    DEVICE_CONFIG,
    EXCLUSIVE,
    INPUT_CONFIG,
    PRIORITIES,
    RESET,
    SET_INPUT,
    SET_OBJECT,
    SIGNALS,
    TEMPERATURES,
    WEEKDAYS,
    ChannelConfig,
    Kind,
    ask,
    check_range,
    configuration,
    foreign,
    input_block,
    label_of,
    override_input,
    pack,
    read_exact,
    read_input,
    set_value,
    temperature_kind,
    threshold_edits,
    threshold_table,
    threshold_writes,
    value_actions,
    write_thresholds,
)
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

OUTPUTS, FANS, ANALOG_INPUTS, BINARY_INPUTS, VALVES = 6, 7, 8, 9, 10
# Property 200 chooses an output or fan (one byte) or commands it: [number, 1, value]
# sets it, [number, 2, 1] takes it over and [number, 2, 0] releases it.
COMMAND, STATE = 200, 202
_SET, _TAKE_OVER = 1, 2
VALVE_COUNT = 4
_PWM, _THREE_POINT, _ZERO_TEN = 3, frozenset({7, 15}), 19
_VALVE_TYPES = frozenset({_PWM, *_THREE_POINT, _ZERO_TEN})
_PLACEHOLDER = b"\xff"
_TEMPERATURE_RANGE = (-50.0, 150.0)

# Valves.
THERMOELECTRIC = Label("Thermoelectric (PWM)")
MOTOR_DRIVEN = Label("Motor-driven (3-point)")
ANALOG = Label("Analog (0-10 V)")
PRIORITY_TYPES = (Label("Locked"), Label("Forced value"))
HEATING_OR_COOLING = (Label("Heating valve"), Label("Cooling valve"))
CONTROL_TYPES = (Label("Continuous"), Label("Open/close"))
USED_AS = (Label("Byte"), Label("Bit"))
VALVE_NOT_USED = Label("The valve is not used")
VALVE_UNKNOWN = Label("The valve type is unknown")
VALVE_PAIRED = Label("The channel drives the 3-point valve of the previous channel")
_REVERSING_DELAY_SCALE = 6.665999889373779

VALVE_CHOICES = (
    Choice(0, "Valve A"),
    Choice(1, "Valve B"),
    Choice(2, "Valve C"),
    Choice(3, "Valve D"),
)


def valve_page(item: Param) -> Page:
    return Page(
        "valves",
        "Valves",
        (
            Values(
                "valve",
                "Valve",
                (
                    Field("type", "Valve Type"),
                    Field("control_value", "Control Value", "%"),
                    Field("overwritten", "Control Value Overwritten"),
                    Field("heating_cooling", "Heating or Cooling"),
                    Field("monitoring", "Control Value Monitoring"),
                    Field("purge", "Purge"),
                    Field("curve", "Characteristic Correction"),
                    Field("security", "Safety"),
                    Field("calibration", "Automatic Adjustment"),
                    Field("switch_on_time", "Switch-On Time", "%"),
                    Field("reversing_delay", "Reversing Delay", "ms"),
                    Field("control_type", "Control Value Type"),
                    Field("used_as", "Control Value Received As"),
                ),
            ),
            Table(
                "priorities",
                "Safety Priorities",
                (
                    Column("type", "Type"),
                    Column("object_value", "Object Value"),
                    Column("active", "Active"),
                ),
            ),
        ),
        (
            Action(
                "override_valve",
                "Override Control Value",
                (Param("value", "Control Value", minimum=0, maximum=100, unit="%"),),
            ),
            Action("restore_valve", "Restore Control Value"),
        ),
        item,
    )


# Switch outputs and fans.
OPEN, CLOSED = Label("Open"), Label("Closed")
REACTIONS = (Label("Normally closed"), Label("Normally open"))
FAN_TYPES = (Label("One level"), Label("Multi level"), Label("Continuous"))
FAN_MODES = (Label("Changeover"), Label("Step"))
OUTPUT_NOT_USED = Label("The output is not used")
_SWITCH, _FAN = 1, 2
OUTPUT_ITEM = Param(
    "output",
    "Output",
    "choice",
    choices=(
        Choice(0, "Output E"),
        Choice(1, "Output F"),
        Choice(2, "Output G"),
        Choice(3, "Output H"),
    ),
)
OUTPUTS_PAGE = Page(
    "outputs",
    "Outputs",
    (
        Values(
            "output",
            "Switch Output",
            (
                Field("contact", "Contact"),
                Field("reaction", "Reaction"),
                Field("overwritten", "Output Value Overwritten"),
                Field("staircase", "Staircase Lighting"),
                Field("staircase_running", "Staircase Lighting Running"),
                Field("time_locked", "Time Function Locked"),
            ),
        ),
        Values(
            "fan",
            "Fan",
            (
                Field("type", "Fan Type"),
                Field("mode", "Operating Mode"),
                Field("maximum", "Number of Speeds"),
                Field("direct", "Direct Operation"),
                Field("automatic", "Automatic Operation"),
                Field("run_on", "Run-On Behavior"),
                Field("start_up", "Start-Up Behavior"),
                Field("control_value", "Control Value"),
                Field("speed", "Current Speed"),
                Field("required", "Required Speed"),
                Field("minimum_limit", "Minimum Speed"),
                Field("maximum_limit", "Maximum Speed"),
                Field("automatic_active", "Automatic Operation Active"),
                Field("forced", "Forced Operation"),
                Field("locked", "Fan Locked"),
                Field("limit_1", "Limitation 1 Active"),
                Field("limit_2", "Limitation 2 Active"),
                Field("limit_3", "Limitation 3 Active"),
                Field("limit_4", "Limitation 4 Active"),
            ),
        ),
    ),
    (
        Action(
            "set_contact",
            "Set Contact",
            (
                Param(
                    "contact",
                    "Contact",
                    "choice",
                    choices=(Choice(0, "Open"), Choice(1, "Closed")),
                ),
            ),
        ),
        Action("release_output", "Release Output"),
        Action("set_speed", "Set Fan Speed", (Param("speed", "Speed", maximum=7),)),
        Action("release_fan", "Release Fan"),
    ),
    OUTPUT_ITEM,
)

# Inputs.
SWITCH_SENSOR, DIM_SENSOR = Label("Switch sensor"), Label("Dim sensor")
SHUTTER_SENSOR, VALUE_FORCED = Label("Shutter sensor"), Label("Value/forced operation")
_BINARY_FUNCTIONS = {
    1: SWITCH_SENSOR,
    2: DIM_SENSOR,
    3: SHUTTER_SENSOR,
    4: VALUE_FORCED,
}
_SETTABLE = frozenset({1, 4})
INPUT_NOT_USED = Label("The input is not used")
_NO_WIRING = 255
INPUT_ITEM = Param(
    "input",
    "Input",
    "choice",
    choices=(Choice(0, "Input a"), Choice(1, "Input b"), Choice(2, "Input c")),
)
INPUTS_PAGE = Page(
    "inputs",
    "Inputs",
    (
        Values(
            "binary",
            "Binary Input",
            (
                Field("function", "Function"),
                Field("contact", "Contact"),
                Field("value", "Value"),
                Field("input_overwritten", "Input Value Overwritten"),
                Field("value_1", "Value 1"),
                Field("day_1", "Weekday of Value 1"),
                Field("value_2", "Value 2"),
                Field("day_2", "Weekday of Value 2"),
                Field("switch_1", "Switch 1 Object Enabled"),
                Field("switch_2", "Switch 2 Object Enabled"),
                Field("switch_3", "Switch 3 Object Enabled"),
                Field("wiring_1", "Internal Connection of Switch 1"),
                Field("wiring_2", "Internal Connection of Switch 2"),
                Field("wiring_3", "Internal Connection of Switch 3"),
                Field("cyclic", "Cyclic Sending"),
            ),
        ),
        input_block(
            Field("sensor", "Sensor"),
            Field("value", "Value"),
            Field("temperature", "Temperature", "°C"),
            Field("resistance", "Resistance", "Ω"),
            title="Analog Input",
        ),
        threshold_table(limits=_TEMPERATURE_RANGE),
    ),
    (
        *value_actions(limits=_TEMPERATURE_RANGE),
        Action("set_input", "Set Input Value", (Param("value", "Value", maximum=1),)),
        Action("restore_input", "Restore Input Value"),
    ),
    INPUT_ITEM,
)


def from_percent(percent: int) -> int:
    return int(255 * (percent / 100))


def to_percent(value: int) -> int:
    if value == 255:
        return 100
    return min(99, -(-100 * value // 255))


_TIME_OF_DAY = 14
_BINARY_FORMATS = {7: "<b", 10: "<h", 11: "<H", 12: "<f", 13: "<f", 15: "<i", 16: "<I"}


def binary_value(data: bytes, value_type: int) -> Value:
    """A value (four bytes) of a binary input's configuration in its value type; the bytes
    themselves for a type without a meaning."""
    if value_type in (4, 6, 8, 9):
        return data[0]
    if value_type == _TIME_OF_DAY:
        return f"{data[0] & 0x1F:02d}:{data[1]:02d}:{data[2]:02d}"
    fmt = _BINARY_FORMATS.get(value_type)
    if fmt is None:
        return ",".join(f"0x{byte:02X}" for byte in data)
    value: int | float = struct.unpack(fmt, data[: struct.calcsize(fmt)])[0]
    return value


def binary_weekday(data: bytes, value_type: int) -> Value:
    """The weekday of a time of day value, None for none."""
    day = data[0] >> 5
    return WEEKDAYS[day - 1] if value_type == _TIME_OF_DAY and day else None


def _wiring(code: int) -> Value:
    return None if code == _NO_WIRING else "EFGH"[code] if code < 4 else code


class FanCoilActuator(Device):
    """An FCA/S; the 0-10 V variants drive valves A and C only."""

    def __init__(self, product: Product, version: int, *, zero_ten: bool) -> None:
        super().__init__(product, version)
        self.zero_ten = zero_ten
        self.valve_item = Param(
            "valve",
            "Valve",
            "choice",
            choices=VALVE_CHOICES[::2] if zero_ten else VALVE_CHOICES,
        )
        self._pages = (valve_page(self.valve_item), OUTPUTS_PAGE, INPUTS_PAGE)

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    @staticmethod
    def _item(param: Param, item: ParamValue | None) -> int:
        return int(param.check(param.default if item is None else item))

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        if page == "valves":
            return await self.read_valve(bus, self._item(self.valve_item, item))
        if page == "outputs":
            return await self.read_output(bus, self._item(OUTPUT_ITEM, item))
        return await self.read_inputs(bus, self._item(INPUT_ITEM, item))

    async def valve_config(self, bus: Bus, valve: int) -> bytes:
        return await configuration(bus, VALVES, valve, INPUT_CONFIG, 53)

    def valve_type(self, kind: int) -> Value:
        if kind in _THREE_POINT:
            return MOTOR_DRIVEN
        if kind == _ZERO_TEN or (kind == _PWM and self.zero_ten):
            return ANALOG
        if kind == _PWM:
            return THERMOELECTRIC
        return kind

    async def read_valve(self, bus: Bus, valve: int) -> PageState:
        config = await self.valve_config(bus, valve)
        kind = config[1]
        if kind == 0:
            return PageState(notes=[VALVE_NOT_USED])
        if kind in _THREE_POINT and valve % 2:
            return PageState(notes=[VALVE_PAIRED])
        echo = bytes((valve,))
        data = await ask(bus, VALVES, bytes((CHANNEL_DATA, valve)), 4, echo=echo)
        active = (await ask(bus, VALVES, bytes((PRIORITIES, valve)), 3, echo=echo))[2]
        values: dict[str, Value] = {
            "type": self.valve_type(kind),
            "control_value": to_percent(data[3]),
            "heating_cooling": HEATING_OR_COOLING[config[48] >> 1 & 1],
            "monitoring": bool(config[47] & 1),
            "purge": bool(config[40] & 1),
            "curve": bool(config[31] & 1),
            "security": bool(config[8] & 2),
        }
        if self.version >= 0x11:
            values["overwritten"] = bool(data[2] & 1)
        if kind in _THREE_POINT:
            delay = struct.unpack("<H", config[28:30])[0]
            values |= {
                "calibration": bool(config[23] & 2),
                "switch_on_time": struct.unpack("<H", config[24:26])[0],
                "reversing_delay": int(
                    round(delay * _REVERSING_DELAY_SCALE / 100) * 100
                ),
            }
        elif self.valve_type(kind) == THERMOELECTRIC:
            values |= {
                "control_type": CONTROL_TYPES[config[47] >> 6 & 1],
                "used_as": USED_AS[config[47] >> 5 & 1],
            }
        priorities: list[Row] = []
        if config[8] & 2:
            for number, offset in enumerate((9, 13, 17)):
                kind_of = config[offset] & 3
                if kind_of:
                    priorities.append(
                        Row(
                            str(number + 1),
                            number + 1,
                            {
                                "type": label_of(PRIORITY_TYPES, kind_of - 1),
                                "object_value": bool(config[offset] & 4),
                                "active": bool(active >> number & 1),
                            },
                        )
                    )
        notes = [] if kind in _VALVE_TYPES else [VALVE_UNKNOWN]
        return PageState(
            values={"valve": values}, rows={"priorities": priorities}, notes=notes
        )

    async def output_config(self, bus: Bus, output: int) -> bytes:
        """The configuration of a switch output; all bytes 255 for an output that switches
        a speed of a fan."""
        await bus.write(OUTPUTS, COMMAND, bytes((output,)))
        config = await read_exact(bus, OUTPUTS, DEVICE_CONFIG, 10)
        if config[0] != output and config != _PLACEHOLDER * 10:
            raise foreign(OUTPUTS, DEVICE_CONFIG)
        return config

    async def fan_config(self, bus: Bus, output: int) -> bytes | None:
        """The configuration of the fan on ``output``, None when the output drives none
        (all bytes 255)."""
        await bus.write(FANS, COMMAND, bytes((output,)))
        config = await read_exact(bus, FANS, DEVICE_CONFIG, 28)
        if config == _PLACEHOLDER * 28:
            return None
        if config[0] != output:
            raise foreign(FANS, DEVICE_CONFIG)
        return config

    @staticmethod
    async def state(bus: Bus, object_index: int, number: int, count: int) -> bytes:
        """The state of an output or fan, whose byte 0 must be ``number``."""
        await bus.write(object_index, COMMAND, bytes((number,)))
        data = await read_exact(bus, object_index, STATE, count)
        if data[0] != number:
            raise foreign(object_index, STATE)
        return data

    async def output_kind(self, bus: Bus, output: int) -> tuple[bytes, bytes | None]:
        """The output's configuration and, for an output driving a fan, the fan's."""
        config = await self.output_config(bus, output)
        if config[1] in (0, _SWITCH):
            return config, None
        return config, await self.fan_config(bus, output)

    async def read_output(self, bus: Bus, output: int) -> PageState:
        config, fan = await self.output_kind(bus, output)
        if config[1] == _SWITCH:
            data = await self.state(bus, OUTPUTS, output, 3)
            return PageState(
                values={
                    "output": {
                        "contact": OPEN if data[2] & 0x80 else CLOSED,
                        "reaction": REACTIONS[config[2] >> 1 & 1],
                        "overwritten": bool(data[1] & 8),
                        "staircase": bool(config[5] & 1),
                        "staircase_running": bool(data[1] & 1),
                        "time_locked": bool(data[1] & 2),
                    }
                }
            )
        if fan is None:
            return PageState(notes=[OUTPUT_NOT_USED])
        data = await self.state(bus, FANS, fan[0], 6)
        partner = (await self.valve_config(bus, 0))[49]
        values: dict[str, Value] = {
            "type": label_of(FAN_TYPES, fan[2] & 1),
            "mode": FAN_MODES[fan[2] >> 1 & 1],
            "maximum": fan[3] >> 3 & 7,
            "direct": bool(fan[27] & 0x20),
            "automatic": bool(fan[27] & 0x10),
            "run_on": bool(fan[2] & 4),
            "start_up": bool(fan[2] & 8),
            "control_value": "B" if data[1] & 1 else "AC" if partner == 2 else "A",
            "speed": data[3],
            "required": data[4],
            "minimum_limit": data[5] & 7,
            "maximum_limit": data[5] >> 3 & 7,
            "automatic_active": bool(data[1] & 2),
            "forced": bool(data[1] & 0x80),
            "locked": bool(data[2] & 4),
        }
        for number in range(4):
            values[f"limit_{number + 1}"] = bool(data[1] >> (6 - number) & 1)
        return PageState(values={"fan": values})

    async def read_inputs(self, bus: Bus, number: int) -> PageState:
        overview = await read_exact(bus, BINARY_INPUTS, DEVICE_CONFIG, 4)
        entry = overview[1 + number]
        if entry & 1:
            return await self.read_binary(bus, number, entry >> 1 & 0x0F)
        config = await self.analog_config(bus, number)
        kind = self.analog_kind(config, number)
        if kind is None:
            return PageState(notes=[INPUT_NOT_USED])
        return await self.read_analog(bus, number, config.data_type, kind)

    @staticmethod
    async def analog_config(bus: Bus, number: int) -> ChannelConfig:
        return ChannelConfig(
            await configuration(bus, ANALOG_INPUTS, pack(number), INPUT_CONFIG, 12)
        )

    @staticmethod
    def analog_kind(config: ChannelConfig, number: int) -> Kind | None:
        """A temperature (a resistance on input b of a 3-wire sensor), a contact, or None
        for an input not used."""
        if config.signal in TEMPERATURES:
            return temperature_kind(config, number)
        if config.signal == CONTACT_LEVEL:
            return Kind(SIGNALS[config.signal], thresholds=False)
        return None

    async def read_analog(
        self, bus: Bus, number: int, data_type: int, kind: Kind
    ) -> PageState:
        state = await read_input(bus, ANALOG_INPUTS, number, data_type, kind)
        state.values["input"]["sensor"] = kind.sensor
        return state

    async def read_binary(self, bus: Bus, number: int, function: int) -> PageState:
        if function not in _BINARY_FUNCTIONS:
            return PageState(notes=[INPUT_NOT_USED])
        values: dict[str, Value] = {"function": _BINARY_FUNCTIONS[function]}
        if function in _SETTABLE:
            config = await configuration(
                bus, BINARY_INPUTS, number, INPUT_CONFIG, 23, mask=0x1F
            )
            data = await ask(
                bus,
                BINARY_INPUTS,
                bytes((CHANNEL_DATA, number)),
                4,
                echo=bytes((number,)),
            )
            closed = data[3] >> data[1] & 1
            values["input_overwritten"] = bool(data[2] & 1)
            if function == 1:
                values |= {
                    "contact": CLOSED if closed else OPEN,
                    "cyclic": bool(config[8] & 2),
                }
                for switch in range(3):
                    values[f"switch_{switch + 1}"] = bool(config[15 + switch] & 8)
                    values[f"wiring_{switch + 1}"] = _wiring(config[18 + switch])
            else:
                values["value"] = closed
                for value in (1, 2):
                    raw = config[11 + 4 * value : 15 + 4 * value]
                    value_type = config[12 + value]
                    values[f"value_{value}"] = binary_value(raw, value_type)
                    values[f"day_{value}"] = binary_weekday(raw, value_type)
        return PageState(values={"binary": values})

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
        if page == "valves":
            valve = self._item(self.valve_item, item)
            await self.run_valve(bus, valve, action, args)
            return await self.read_valve(bus, valve)
        if page == "outputs":
            output = self._item(OUTPUT_ITEM, item)
            await self.run_output(bus, output, action, args)
            return await self.read_output(bus, output)
        number = self._item(INPUT_ITEM, item)
        await self.run_input(bus, number, action, args, edits)
        return await self.read_inputs(bus, number)

    async def run_valve(
        self, bus: Bus, valve: int, action: str, args: Mapping[str, ParamValue]
    ) -> None:
        config = await self.valve_config(bus, valve)
        kind = config[1]
        if kind not in _VALVE_TYPES or (kind in _THREE_POINT and valve % 2):
            raise IbusError(f"Valve {'ABCD'[valve]} cannot be overridden")
        target = pack(valve)
        if action == "restore_valve":
            await set_value(bus, VALVES, SET_OBJECT, target, RESET)
            return
        value = int(args["value"])
        if self.valve_type(kind) == THERMOELECTRIC and config[47] & 0x20 and value > 1:
            raise ValueError("The control value of the valve is a bit: 0 or 1")
        await set_value(
            bus, VALVES, SET_OBJECT, target, EXCLUSIVE, bytes((from_percent(value),))
        )

    async def run_output(
        self, bus: Bus, output: int, action: str, args: Mapping[str, ParamValue]
    ) -> None:
        name = "EFGH"[output]
        config, fan = await self.output_kind(bus, output)
        if action in ("set_contact", "release_output"):
            if config[1] != _SWITCH:
                raise IbusError(f"Output {name} is not a switch output")
            if action == "release_output":
                await bus.write(OUTPUTS, COMMAND, bytes((output, _TAKE_OVER, 0)))
                return
            await bus.write(OUTPUTS, COMMAND, bytes((output,)))
            await bus.write(OUTPUTS, COMMAND, bytes((output, _TAKE_OVER, 1)))
            await bus.write(
                OUTPUTS, COMMAND, bytes((output, _SET, int(args["contact"])))
            )
            return
        if fan is None:
            raise IbusError(f"Output {name} drives no fan")
        number = fan[0]
        if action == "release_fan":
            await bus.write(FANS, COMMAND, bytes((number, _TAKE_OVER, 0)))
            return
        top = 1 if fan[2] & 1 == 0 else fan[3] >> 3 & 7
        speed = int(check_range(int(args["speed"]), (0, top), "The speed"))
        await bus.write(FANS, COMMAND, bytes((number, _TAKE_OVER, 1)))
        await bus.write(FANS, COMMAND, bytes((number, _SET, speed)))

    async def run_input(
        self,
        bus: Bus,
        number: int,
        action: str,
        args: Mapping[str, ParamValue],
        edits: Edits | None,
    ) -> None:
        changes = (
            threshold_edits(INPUTS_PAGE.action(action)[1], edits)
            if action == "write_thresholds"
            else []
        )
        overview = await read_exact(bus, BINARY_INPUTS, DEVICE_CONFIG, 4)
        entry = overview[1 + number]
        name = "abc"[number]
        if action in ("set_input", "restore_input"):
            if not entry & 1 or entry >> 1 & 0x0F not in _SETTABLE:
                raise IbusError(f"Input {name} takes no binary value")
            if action == "restore_input":
                await set_value(bus, BINARY_INPUTS, SET_INPUT, number, RESET)
            else:
                value = bytes((int(args["value"]),))
                await set_value(bus, BINARY_INPUTS, SET_INPUT, number, EXCLUSIVE, value)
            return
        if entry & 1:
            raise IbusError(f"Input {name} is not an analog input")
        config = await self.analog_config(bus, number)
        kind = self.analog_kind(config, number)
        if kind is None:
            raise IbusError(f"Input {name} is not an analog input")
        if action == "write_thresholds":
            if not kind.thresholds:
                raise IbusError(f"Input {name} has no thresholds")
            writes = threshold_writes(changes, config.data_type, _TEMPERATURE_RANGE)
            await write_thresholds(bus, ANALOG_INPUTS, number, writes)
        elif action == "override":
            value = check_range(
                float(args["value"]), self.override_range(kind), "The value"
            )
            await override_input(bus, ANALOG_INPUTS, number, value)
        else:
            await override_input(bus, ANALOG_INPUTS, number, None)

    @staticmethod
    def override_range(kind: Kind) -> tuple[float, float]:
        return _TEMPERATURE_RANGE if kind.thresholds else (0.0, 1.0)


_PRODUCTS = {
    0xA09F: (Product("FCA/S1.1.1.2"), False),
    0xA0A0: (Product("FCA/S1.1.2.2"), False),
    0xA0A1: (Product("FCA/S1.2.1.2"), True),
    0xA0A2: (Product("FCA/S1.2.2.2"), True),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The FCA/S fan coil actuators of ABB and Busch-Jaeger."""
    known = _PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    product, zero_ten = known
    return FanCoilActuator(product, version, zero_ten=zero_ten)


def examples() -> tuple[Device, ...]:
    """A device of each kind and of each version branch, for the labels and the tests."""
    return tuple(
        found
        for number in _PRODUCTS
        for version in (0x10, 0x11)
        if (found := device(ABB, number, version)) is not None
    )
