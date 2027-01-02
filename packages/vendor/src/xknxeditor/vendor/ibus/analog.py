"""ABB analog sensors: AE/S 4.1.1.3 analog input, WS/S 4.1.1.2 weather station and WZ/S
1.3.1.2 weather unit, and the requests the analog actuators and fan coil actuators share.

Live data is asked for by writing a request into property 201 and reading the answer back from
there; a configuration by writing its index into property 204 and reading it from one of the
properties 205 to 210. Values are written into property 202. Numbers are little-endian; inputs,
thresholds, calculations and logic gates are numbered from 0 in requests and from 1 (or a) on
the pages.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable, Mapping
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

OBJECT = 5
READ_DATA, WRITE_DATA, DEVICE_CONFIG, SELECT = 201, 202, 203, 204
INPUT_CONFIG, THRESHOLD_CONFIG, CALCULATION_CONFIG, LOGIC_CONFIG = 205, 206, 207, 208
CLOCK_CONFIG, LOGGER_CONFIG = 209, 210

# Requests written into property 201.
DEVICE_DATA, CHANNEL_DATA, PRIORITIES, STATE_DATA = 11, 15, 16, 17
THRESHOLD_DATA, CALCULATION_DATA = 20, 25
DATE_TIME, POSITION, LOGGER_DATA = 35, 36, 37
# A value written into property 202: [SET_VALUE, what, target, access, value...].
SET_VALUE = 50
SET_INPUT, SET_OBJECT, LOWER_LIMIT, UPPER_LIMIT = 10, 11, 20, 21
RESET, DIRECT, EXCLUSIVE = 0, 1, 2

# Object data types.
BIT1, U8, S8, U16, S16, DPT9, FLOAT32, PERCENT = 0, 1, 2, 3, 4, 5, 6, 254
FLOATS = frozenset({DPT9, FLOAT32})
INTEGERS = frozenset({U8, S8, U16, S16})
_INTEGER_FORMATS = {
    BIT1: ("<B", 0, 1),
    U8: ("<B", 0, 255),
    S8: ("<b", -128, 127),
    U16: ("<H", 0, 0xFFFF),
    S16: ("<h", -0x8000, 0x7FFF),
    PERCENT: ("<B", 0, 100),
}
_DPT9_LIMIT = 670760.0
_FLOAT32_LIMIT = 3.4028234663852886e38

_ELEMENTS = 10
_ANY = (-1e9, 1e9)


def pack(channel: int, threshold: int = 0) -> int:
    """A channel and one of its thresholds in one byte."""
    return (channel & 0x0F) | ((threshold << 4) & 0xF0)


async def read_exact(
    bus: Bus, object_index: int, property_id: int, count: int
) -> bytes:
    """``count`` elements of a byte array property, read ten at a time."""
    data = b""
    for start in range(1, count + 1, _ELEMENTS):
        size = min(_ELEMENTS, count + 1 - start)
        part = await bus.read(object_index, property_id, count=size, start=start)
        if len(part) != size:
            raise IbusError(
                f"The device did not answer property {property_id} of object "
                f"{object_index}"
            )
        data += part
    return data


def foreign(object_index: int, property_id: int) -> IbusError:
    return IbusError(
        f"The device answered property {property_id} of object {object_index} for "
        "another channel or item"
    )


async def ask(
    bus: Bus, object_index: int, request: bytes, count: int, *, echo: bytes
) -> bytes:
    """Write ``request`` into property 201 and read the answer of ``count`` elements, whose
    bytes from byte 1 on must repeat ``echo`` (the channel or item asked for)."""
    await bus.write(object_index, READ_DATA, request)
    data = await read_exact(bus, object_index, READ_DATA, count)
    if data[1 : 1 + len(echo)] != echo:
        raise foreign(object_index, READ_DATA)
    return data


async def configuration(
    bus: Bus,
    object_index: int,
    index: int,
    property_id: int,
    count: int,
    *,
    mask: int = 0x0F,
) -> bytes:
    """The configuration ``index`` (an input, threshold, calculation...) of a property; its
    byte 0 holds the index in the bits of ``mask``."""
    await bus.write(object_index, SELECT, bytes((index,)))
    data = await read_exact(bus, object_index, property_id, count)
    if data[0] & mask != index & mask:
        raise foreign(object_index, property_id)
    return data


async def set_value(
    bus: Bus,
    object_index: int,
    what: int,
    target: int,
    access: int,
    value: bytes = b"",
) -> None:
    await bus.write(
        object_index, WRITE_DATA, bytes((SET_VALUE, what, target, access)) + value
    )


def _dpt9(high: int, low: int) -> float:
    mantissa = ((high & 0x07) << 8 | low) - (0x800 if high & 0x80 else 0)
    return round((1 << ((high >> 3) & 0x0F)) * mantissa * 0.01, 2)


def decode(data: bytes, data_type: int) -> int | float | None:
    """A value of four bytes in an object data type; None for a type the device does not
    describe."""
    if data_type == BIT1:
        return data[0] & 1
    if data_type == PERCENT:
        # Rounded: ``encode`` cuts off, so 50 % is 7Fh, which is 49.8 %.
        return round(data[0] / 255 * 100)
    if data_type == DPT9:
        # Stored low byte first.
        return _dpt9(data[1], data[0])
    if data_type == FLOAT32:
        number: float = struct.unpack("<f", data[:4])[0]
        return number
    if data_type in INTEGERS:
        fmt = _INTEGER_FORMATS[data_type][0]
        value: int = struct.unpack(fmt, data[: struct.calcsize(fmt)])[0]
        return value
    return None


def encode(value: float, data_type: int) -> bytes:
    """Four bytes of ``value`` in an object data type; whole-number types round it."""
    if not math.isfinite(value):
        raise ValueError("The value must be a number")
    if data_type == FLOAT32:
        if abs(value) > _FLOAT32_LIMIT:
            raise ValueError("The value is out of range")
        return struct.pack("<f", value)
    if data_type == DPT9:
        number = struct.unpack("<f", struct.pack("<f", value))[0]
        if abs(number) > _DPT9_LIMIT:
            raise ValueError("The value is out of range")
        mantissa, exponent = number * 100, 0
        while not -2048 <= round(mantissa) <= 2047:
            exponent += 1
            mantissa /= 2
        signed = round(mantissa)
        if signed == 0:
            return bytes(4)
        bits = signed & 0x7FF
        high = exponent << 3 | bits >> 8 | (0x80 if signed < 0 else 0)
        return bytes((bits & 0xFF, high, 0, 0))
    known = _INTEGER_FORMATS.get(data_type)
    if known is None:
        raise ValueError(f"The object data type {data_type} is not supported")
    fmt, low, high = known
    number = round(value)
    if not low <= number <= high:
        raise ValueError(f"The value must be between {low} and {high}")
    if data_type == PERCENT:
        number = int(number / 100 * 255)
    return struct.pack(fmt, number).ljust(4, b"\0")


@dataclass(frozen=True)
class ChannelConfig:
    """The configuration of an input (byte 0 channel, 1 in use, 2 object data type, 3 signal
    type; the 24-byte layout adds the measuring range)."""

    data: bytes

    @property
    def in_use(self) -> bool:
        return bool(self.data[1] & 1)

    @property
    def data_type(self) -> int:
        return self.data[2]

    @property
    def signal(self) -> int:
        return self.data[3]

    @property
    def lower_percent(self) -> int:
        return self.data[13]

    @property
    def upper_percent(self) -> int:
        return self.data[14]

    @property
    def outputs(self) -> tuple[int, int]:
        """The values sent at the lower and the upper measuring limit."""
        lower, upper = struct.unpack("<ii", self.data[15:23])
        return lower, upper

    @property
    def scale(self) -> float:
        return 10.0 ** (self.data[23] - 6)


@dataclass(frozen=True)
class ChannelData:
    input_overwritten: bool
    object_overwritten: bool
    out_of_range: bool
    value: bytes


async def read_channel_data(bus: Bus, object_index: int, channel: int) -> ChannelData:
    data = await ask(
        bus, object_index, bytes((CHANNEL_DATA, channel)), 9, echo=bytes((channel,))
    )
    return ChannelData(
        bool(data[2] & 1), bool(data[2] & 2), bool(data[2] & 4), data[5:9]
    )


@dataclass(frozen=True)
class ThresholdState:
    in_use: bool
    lower: bytes
    upper: bytes
    # The state of the threshold object: above the upper limit, else below the lower one.
    above: bool


async def read_threshold(
    bus: Bus, object_index: int, channel: int, threshold: int
) -> ThresholdState:
    target = pack(channel, threshold)
    config = await configuration(
        bus, object_index, target, THRESHOLD_CONFIG, 32, mask=0xFF
    )
    data = await ask(
        bus, object_index, bytes((THRESHOLD_DATA, target)), 12, echo=bytes((target,))
    )
    return ThresholdState(
        bool(config[1] & 1), data[3:7], data[7:11], bool(data[11] & 1)
    )


async def read_device_data(bus: Bus, object_index: int = OBJECT) -> int:
    """The state bits of the device: 0 mains failure, 1 calibration running, 2 sensor
    communication failure."""
    return (await ask(bus, object_index, bytes((DEVICE_DATA, 0)), 2, echo=b""))[1]


# Signal types of an input.
MEASURES = frozenset(range(1, 8))
CONTACT_LEVEL = 8
TEMPERATURES = frozenset({9, 12, 13, 16, 17})
_DECLARED_TEMPERATURES = frozenset({9, 12, 16, 17})
_THREE_WIRE = frozenset({16, 17})
SIGNALS = {
    1: Label("0-1 V"),
    2: Label("0-5 V"),
    3: Label("0-10 V"),
    4: Label("1-10 V"),
    5: Label("0-20 mA"),
    6: Label("4-20 mA"),
    7: Label("0-1000 ohm"),
    8: Label("Contact (level detection)"),
    9: Label("PT100 2-wire"),
    11: Label("Contact"),
    12: Label("PT1000 2-wire"),
    13: Label("KT/KTY"),
    16: Label("PT100 3-wire"),
    17: Label("PT1000 3-wire"),
}
RAIN_GAUGE = Label("Rain gauge")
RAIN_SENSOR = Label("Rain sensor")
INPUT_NOT_USED = Label("The input is not used")


def signal_label(signal: int) -> Value:
    return SIGNALS.get(signal, signal)


def _sorted(limits: tuple[float, float]) -> tuple[float, float]:
    return min(limits), max(limits)


def output_range(config: ChannelConfig) -> tuple[float, float]:
    lower, upper = config.outputs
    if config.data_type in FLOATS:
        return lower * config.scale, upper * config.scale
    return float(lower), float(upper)


def _resistance_channel(config: ChannelConfig, channel: int) -> bool:
    """A 3-wire sensor's second channel (b, d) measures the line resistance."""
    return config.signal in _THREE_WIRE and channel in (1, 3)


def value_range(config: ChannelConfig) -> tuple[float, float]:
    if config.signal == CONTACT_LEVEL:
        return 0.0, 1.0
    if config.signal in TEMPERATURES:
        return -100.0, 220.0
    if config.data_type in INTEGERS | FLOATS:
        return _sorted(output_range(config))
    return -1000.0, 1000.0


def declared_range(config: ChannelConfig, channel: int) -> tuple[float, float]:
    """The values an input can be overridden with."""
    if _resistance_channel(config, channel):
        return 0.0, 10.0
    if config.signal in _DECLARED_TEMPERATURES:
        return -50.0, 150.0
    return value_range(config)


def threshold_range(config: ChannelConfig, channel: int) -> tuple[float, float]:
    if _resistance_channel(config, channel):
        return 0.0, 10.0
    if config.signal in MEASURES:
        return _sorted(output_range(config))
    if config.signal == CONTACT_LEVEL:
        return 0.0, 1.0
    if config.signal in TEMPERATURES:
        return -50.0, 150.0
    return -1000.0, 1000.0


def check_range(value: float, limits: tuple[float, float], what: str) -> float:
    low, high = limits
    if not low <= value <= high:
        raise ValueError(f"{what} must be between {low:g} and {high:g}")
    return value


@dataclass(frozen=True)
class Kind:
    """How an input page shows an input."""

    sensor: Value
    # The field of the value: "value", "temperature" or "resistance".
    field: str = "value"
    override: bool = True
    thresholds: bool = True
    measuring_range: bool = False


def temperature_kind(config: ChannelConfig, channel: int) -> Kind:
    return Kind(
        signal_label(config.signal),
        "resistance" if _resistance_channel(config, channel) else "temperature",
    )


# Texts of the input pages.
OUT_OF_RANGE = "Out of Range"
SENSOR_MALFUNCTION = "Sensor Malfunction"
THRESHOLD_CONFIRM = (
    "The device stores the new limits, while the parameters of the project keep the old "
    "ones. The device takes them only when its parameters allow changing the limits via "
    "the bus. Write the limits?"
)
THRESHOLD_COUNT = 2
RESTORE = Action("restore", "Restore Measured Value")


def input_block(
    *fields: Field, fault: str = OUT_OF_RANGE, title: str = "Input"
) -> Values:
    """The value fields of an input and its flags."""
    return Values(
        "input",
        title,
        (
            *fields,
            Field("input_overwritten", "Input Signal Overwritten"),
            Field("object_overwritten", "Object Value Overwritten"),
            Field("out_of_range", fault),
        ),
    )


def threshold_table(unit: str = "", limits: tuple[float, float] = _ANY) -> Table:
    low, high = limits
    return Table(
        "thresholds",
        "Thresholds",
        (
            Column("in_use", "In Use"),
            Column(
                "lower",
                "Lower Limit",
                unit,
                edit=Param("lower", "Lower Limit", "float", low, high, unit=unit),
            ),
            Column(
                "upper",
                "Upper Limit",
                unit,
                edit=Param("upper", "Upper Limit", "float", low, high, unit=unit),
            ),
            Column("below", "Lower Limit Undershot"),
            Column("above", "Upper Limit Exceeded"),
        ),
        apply=Action("write_thresholds", "Write Thresholds", confirm=THRESHOLD_CONFIRM),
    )


def value_actions(
    unit: str = "", limits: tuple[float, float] = _ANY
) -> tuple[Action, ...]:
    """Override the value of an input, and restore the measured one."""
    low, high = limits
    return (
        Action(
            "override",
            "Override Value",
            (Param("value", "Value", "float", low, high, unit=unit),),
        ),
        RESTORE,
    )


SENSOR_FIELDS = (
    Field("sensor", "Sensor"),
    Field("value", "Value"),
    Field("temperature", "Temperature", "°C"),
    Field("resistance", "Resistance", "Ω"),
)
RANGE_BLOCK = Values(
    "range",
    "Measuring Range",
    (
        Field("lower_limit", "Lower Measuring Limit", "%"),
        Field("upper_limit", "Upper Measuring Limit", "%"),
        Field("lower_output", "Output Value at Lower Limit"),
        Field("upper_output", "Output Value at Upper Limit"),
    ),
)


def input_page(
    key: str,
    title: str,
    *,
    unit: str = "",
    fault: str = OUT_OF_RANGE,
    thresholds: bool = True,
    value_limits: tuple[float, float] = _ANY,
    threshold_limits: tuple[float, float] = _ANY,
    item: Param | None = None,
) -> Page:
    """A page about one input of a fixed kind: its value and flags, its thresholds, and the
    override of its value."""
    blocks: list[Values | Table] = [
        input_block(Field("value", "Value", unit), fault=fault)
    ]
    if thresholds:
        blocks.append(threshold_table(unit, threshold_limits))
    return Page(key, title, tuple(blocks), value_actions(unit, value_limits), item)


async def read_input(
    bus: Bus, object_index: int, channel: int, data_type: int, kind: Kind
) -> PageState:
    """The value, flags and thresholds of an input as an input page shows them."""
    data = await read_channel_data(bus, object_index, channel)
    state = PageState(
        values={
            "input": {
                kind.field: decode(data.value, data_type),
                "input_overwritten": data.input_overwritten,
                "object_overwritten": data.object_overwritten,
                "out_of_range": data.out_of_range,
            }
        }
    )
    if kind.thresholds:
        rows: list[Row] = []
        for threshold in range(THRESHOLD_COUNT):
            found = await read_threshold(bus, object_index, channel, threshold)
            rows.append(
                Row(
                    str(threshold + 1),
                    threshold + 1,
                    {
                        "in_use": found.in_use,
                        "lower": decode(found.lower, data_type),
                        "upper": decode(found.upper, data_type),
                        "below": not found.above,
                        "above": found.above,
                    },
                )
            )
        state.rows["thresholds"] = rows
    return state


def _threshold_of(row: str) -> int:
    if row not in {str(n + 1) for n in range(THRESHOLD_COUNT)}:
        raise ValueError("Unknown threshold")
    return int(row) - 1


_LIMITS = {"lower": LOWER_LIMIT, "upper": UPPER_LIMIT}


def threshold_edits(
    table: Table | None, edits: Edits | None
) -> list[tuple[int, int, float]]:
    """The changed limits of a threshold table as (limit, threshold, value), checked against
    the table alone, before the device is asked anything."""
    columns = {c.key: c.edit for c in table.columns if c.edit} if table else {}
    changes: list[tuple[int, int, float]] = []
    for row, cells in (edits or {}).items():
        threshold = _threshold_of(row)
        for column, value in cells.items():
            edit = columns.get(column)
            if edit is None:
                raise ValueError(f"Unknown column {column}")
            changes.append((_LIMITS[column], threshold, float(edit.check(value))))
    if not changes:
        raise ValueError("No limit given")
    return changes


def threshold_writes(
    changes: list[tuple[int, int, float]],
    data_type: int,
    limits: tuple[float, float],
    *,
    decimals: int | None = None,
) -> list[tuple[int, int, bytes]]:
    """The limits as the device takes them: whole numbers (halves to even, after rounding
    to ``decimals``), within ``limits``, in the object data type of the input."""
    writes: list[tuple[int, int, bytes]] = []
    for limit, threshold, value in changes:
        number = round(value if decimals is None else round(value, decimals))
        check_range(number, limits, "The limit")
        writes.append((limit, threshold, encode(number, data_type)))
    return writes


async def write_thresholds(
    bus: Bus, object_index: int, channel: int, writes: list[tuple[int, int, bytes]]
) -> None:
    for limit, threshold, value in writes:
        await set_value(
            bus, object_index, limit, pack(channel, threshold), DIRECT, value
        )


async def override_input(
    bus: Bus, object_index: int, channel: int, value: float | None
) -> None:
    """Override the value of an input (as a 32-bit float), or restore the measured one."""
    if value is None:
        await set_value(bus, object_index, SET_OBJECT, channel, RESET, bytes(4))
    else:
        await set_value(
            bus, object_index, SET_OBJECT, channel, EXCLUSIVE, struct.pack("<f", value)
        )


# Calculator and logic pages.
CALCULATION_COUNT = LOGIC_COUNT = 4
ARITHMETIC = Label("Arithmetic")
COMPARISON = Label("Comparison")
_ARITHMETIC_OPERATIONS = {1: "I1 + I2", 2: "I1 - I2", 3: "(I1 + I2) / 2"}
_COMPARE_OPERATIONS = {1: "I1 < I2", 2: "I1 > I2", 3: "I1 = I2"}

CALCULATOR_PAGE = Page(
    "calculator",
    "Calculator",
    (
        Table(
            "calculations",
            "Calculations",
            (
                Column("in_use", "In Use"),
                Column("function", "Function"),
                Column("operation", "Operation"),
                Column("input_1", "Input 1"),
                Column("input_2", "Input 2"),
                Column("result", "Result"),
                Column("send_true", "Send When True"),
                Column("send_false", "Send When False"),
                Column("condition", "Send Condition"),
                Column("interval", "Cyclic Sending Interval"),
                Column("delta", "Send on Change By"),
                Column("hysteresis", "Hysteresis"),
            ),
        ),
    ),
)
SEND_CONDITIONS = (
    Label("On request"),
    Label("On change"),
    Label("Cyclic"),
    Label("On change and cyclic"),
    Label("On reset"),
)
# Cyclic sending intervals by their code.
INTERVALS = {
    2251: Label("5 s"),
    4501: Label("10 s"),
    13501: Label("30 s"),
    27001: Label("1 min"),
    81002: Label("30 min"),
    1620003: Label("1 h"),
    9720011: Label("6 h"),
    19440020: Label("12 h"),
    38880040: Label("24 h"),
}


def label_of(labels: tuple[Label, ...], code: int) -> Value:
    return labels[code] if code < len(labels) else code


def _letter(number: int) -> str:
    return chr(ord("a") + number) if number < 26 else str(number)


async def read_calculations(bus: Bus, object_index: int = OBJECT) -> PageState:
    rows: list[Row] = []
    for index in range(CALCULATION_COUNT):
        config = await configuration(bus, object_index, index, CALCULATION_CONFIG, 16)
        cells: dict[str, Value] = {"in_use": bool(config[1] & 1)}
        if config[1] & 1:
            arithmetic = bool(config[14] & 1)
            operations = _ARITHMETIC_OPERATIONS if arithmetic else _COMPARE_OPERATIONS
            data = await ask(
                bus,
                object_index,
                bytes((CALCULATION_DATA, index)),
                7,
                echo=bytes((index,)),
            )
            interval: int = struct.unpack("<i", config[9:13])[0]
            cells |= {
                "function": ARITHMETIC if arithmetic else COMPARISON,
                "operation": operations.get(config[4], str(config[4])),
                "input_1": _letter(config[2]),
                "input_2": _letter(config[3]),
                "result": decode(data[2:6], config[7])
                if arithmetic
                else bool(data[6] & 1),
                "send_true": config[5],
                "send_false": config[6],
                "condition": label_of(SEND_CONDITIONS, config[8]),
                "interval": INTERVALS.get(interval, interval),
                "delta": config[13],
                "hysteresis": config[15],
            }
        rows.append(Row(str(index + 1), index + 1, cells))
    return PageState(rows={"calculations": rows})


AND, OR = Label("AND"), Label("OR")
_LOGIC_FUNCTIONS = {1: AND, 2: OR}
NOT_USED = Label("Not used")
FALLS_BELOW = Label("Falls below")
EXCEEDED = Label("Exceeded")
FULFILLED = Label("Fulfilled")
NOT_FULFILLED = Label("Not fulfilled")
NORMAL = Label("Normal")
INVERTED = Label("Inverted")
OBJECT_INPUTS = (Label("Object input 1"), Label("Object input 2"))

LOGIC_PAGE = Page(
    "logic",
    "Logic",
    (
        Table(
            "gates",
            "Gates",
            (
                Column("in_use", "In Use"),
                Column("function", "Function"),
                Column("inverted", "Output Inverted"),
                Column("result", "Result"),
            ),
        ),
        Table(
            "inputs",
            "Inputs",
            (
                Column("gate", "Gate"),
                Column("input", "Input"),
                Column("source", "Source"),
                Column("threshold", "Threshold"),
                Column("condition", "Condition"),
            ),
        ),
    ),
)

# What feeds an input of a logic gate: source, threshold and condition.
Source = tuple[Value, int | None, Label | None]


def threshold_source(channels: tuple[Label, ...], code: int) -> Source:
    """Inputs 1 and up: below/above threshold 1 then threshold 2 of each channel."""
    offset = (code - 1) % 4
    return (
        channels[(code - 1) // 4],
        1 if offset <= 1 else 2,
        EXCEEDED if offset % 2 else FALLS_BELOW,
    )


async def read_logic(
    bus: Bus, source: Callable[[int], Source], object_index: int = OBJECT
) -> PageState:
    gates: list[Row] = []
    inputs: list[Row] = []
    for index in range(LOGIC_COUNT):
        config = await configuration(bus, object_index, index, LOGIC_CONFIG, 13)
        cells: dict[str, Value] = {"in_use": bool(config[1] & 1)}
        if config[1] & 1:
            # The logic request is the gate's index alone.
            data = await ask(
                bus, object_index, bytes((index,)), 3, echo=bytes((index,))
            )
            cells |= {
                "function": _LOGIC_FUNCTIONS.get(config[2], config[2]),
                "inverted": config[7] == 1,
                "result": data[2] == 1,
            }
            for number, code in enumerate(config[3:7], 1):
                origin, threshold, condition = (
                    (NOT_USED, None, None) if code == 0 else source(code)
                )
                inputs.append(
                    Row(
                        f"{index + 1}.{number}",
                        f"{index + 1}.{number}",
                        {
                            "gate": index + 1,
                            "input": number,
                            "source": origin,
                            "threshold": threshold,
                            "condition": condition,
                        },
                    )
                )
        gates.append(Row(str(index + 1), index + 1, cells))
    return PageState(rows={"gates": gates, "inputs": inputs})


# AE/S 4.1.1.3 and WS/S 4.1.1.2.
INPUT_CHOICES = (
    Choice(0, "Input a"),
    Choice(1, "Input b"),
    Choice(2, "Input c"),
    Choice(3, "Input d"),
)
INPUT_ITEM = Param("input", "Input", "choice", choices=INPUT_CHOICES)
INPUTS = tuple(Label(choice.label) for choice in INPUT_CHOICES)
INPUT_PAGE = Page(
    "input",
    "Input",
    (input_block(*SENSOR_FIELDS), RANGE_BLOCK, threshold_table()),
    value_actions(),
    INPUT_ITEM,
)
GENERAL_PAGE = Page(
    "general",
    "General",
    (
        Values(
            "device",
            "Device",
            (
                Field("calibration", "Calibration in Progress"),
                Field("mains_failure", "Mains Failure"),
                Field("sensor_failure", "Sensor Communication Failure"),
            ),
        ),
    ),
)
# WS/S: byte 1 of an input's configuration marks rain and other sensors.
_RAIN_AMOUNT, _RAIN_ON_OFF, _OTHER_SENSOR = 23, 24, 29


CALCULATIONS = (
    Label("Calculation 1"),
    Label("Calculation 2"),
    Label("Calculation 3"),
    Label("Calculation 4"),
)


def wss_source(code: int) -> Source:
    if code <= 16:
        return threshold_source(INPUTS, code)
    if code <= 24:
        offset = code - 17
        return (
            CALCULATIONS[offset // 2],
            None,
            NOT_FULFILLED if offset % 2 else FULFILLED,
        )
    if code <= 28:
        return OBJECT_INPUTS[(code - 25) // 2], None, NORMAL if code % 2 else INVERTED
    return code, None, None


class AnalogInputs(Device):
    """The four inputs of an AE/S 4.1.1.3 or a WS/S 4.1.1.2, with their thresholds, the
    calculations and (WS/S) the logic gates."""

    object_index = OBJECT

    def __init__(self, product: Product, version: int, *, weather: bool) -> None:
        super().__init__(product, version)
        self.weather = weather

    def pages(self) -> tuple[Page, ...]:
        if self.weather:
            return (INPUT_PAGE, CALCULATOR_PAGE, LOGIC_PAGE)
        return (GENERAL_PAGE, INPUT_PAGE, CALCULATOR_PAGE)

    def _rain(self, config: ChannelConfig) -> int:
        return config.data[1] if self.weather else 0

    def kind(self, config: ChannelConfig, channel: int) -> Kind | None:
        """How the input page shows an input; None for an input not in use."""
        rain = self._rain(config)
        signal = config.signal
        in_use = (
            config.in_use
            or rain in (_RAIN_AMOUNT, _RAIN_ON_OFF, _OTHER_SENSOR)
            or (self.weather and signal == CONTACT_LEVEL)
        )
        if not in_use:
            return None
        if rain == _RAIN_AMOUNT:
            return Kind(RAIN_GAUGE)
        if rain == _RAIN_ON_OFF:
            return Kind(RAIN_SENSOR, thresholds=False)
        if signal in TEMPERATURES:
            return temperature_kind(config, channel)
        if signal == CONTACT_LEVEL:
            return Kind(signal_label(signal), override=False, thresholds=False)
        if self.weather or signal in MEASURES:
            return Kind(signal_label(signal), measuring_range=True)
        return None

    def declared_range(
        self, config: ChannelConfig, channel: int
    ) -> tuple[float, float]:
        if self._rain(config) == _RAIN_AMOUNT:
            return 0.0, 10.0
        return declared_range(config, channel)

    def threshold_range(
        self, config: ChannelConfig, channel: int
    ) -> tuple[float, float]:
        limits = threshold_range(config, channel)
        if self._rain(config) == _RAIN_AMOUNT:
            return 0.0, limits[1] * config.scale
        return limits

    async def input_config(self, bus: Bus, channel: int) -> ChannelConfig:
        return ChannelConfig(
            await configuration(bus, self.object_index, channel, INPUT_CONFIG, 24)
        )

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        if page == "general":
            bits = await read_device_data(bus, self.object_index)
            return PageState(
                values={
                    "device": {
                        "mains_failure": bool(bits & 1),
                        "calibration": bool(bits & 2),
                        "sensor_failure": bool(bits & 4),
                    }
                }
            )
        if page == "calculator":
            return await read_calculations(bus, self.object_index)
        if page == "logic":
            return await read_logic(bus, wss_source, self.object_index)
        return await self.read_input(bus, self._input_of(item))

    async def read_input(self, bus: Bus, channel: int) -> PageState:
        config = await self.input_config(bus, channel)
        kind = self.kind(config, channel)
        if kind is None:
            return PageState(notes=[INPUT_NOT_USED])
        return await self.read_kind(bus, channel, config, kind)

    async def read_kind(
        self, bus: Bus, channel: int, config: ChannelConfig, kind: Kind
    ) -> PageState:
        state = await read_input(
            bus, self.object_index, channel, config.data_type, kind
        )
        state.values["input"]["sensor"] = kind.sensor
        if kind.measuring_range:
            lower, upper = output_range(config)
            state.values["range"] = {
                "lower_limit": config.lower_percent,
                "upper_limit": config.upper_percent,
                "lower_output": int(lower),
                "upper_output": int(upper),
            }
        return state

    @staticmethod
    def _input_of(item: ParamValue | None) -> int:
        return int(INPUT_ITEM.check(INPUT_ITEM.default if item is None else item))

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
        _, table = self.page(page).action(action)
        number = self._input_of(item)
        changes = threshold_edits(table, edits) if action == "write_thresholds" else []
        config = await self.input_config(bus, number)
        kind = self.kind(config, number)
        if kind is None:
            raise ValueError("The input is not used")
        if action == "write_thresholds":
            if not kind.thresholds:
                raise ValueError("The input has no thresholds")
            writes = threshold_writes(
                changes, config.data_type, self.threshold_range(config, number)
            )
            await write_thresholds(bus, self.object_index, number, writes)
        elif not kind.override:
            raise ValueError("The value of the input cannot be overridden")
        elif action == "override":
            value = check_range(
                float(args["value"]), self.declared_range(config, number), "The value"
            )
            await override_input(bus, self.object_index, number, value)
        else:
            await override_input(bus, self.object_index, number, None)
        return await self.read_kind(bus, number, config, kind)


# WZ/S 1.3.1.2: nine channels of the WES/A weather sensor.
BOOTLOADER_OBJECT = 6
WZS_SOURCES = (
    Label("Brightness right"),
    Label("Brightness center"),
    Label("Brightness left"),
    Label("Twilight"),
    Label("Day/night"),
    Label("Temperature"),
    Label("Rain"),
    Label("Wind speed"),
    Label("PT1000"),
)
_WIND_CHANNEL = 7
_WESA_31 = 2
SENSOR_TYPES = ("WES/A 11", "WES/A 21", "WES/A 31")
BRIGHTNESS_ITEM = Param(
    "sensor",
    "Sensor",
    "choice",
    choices=(Choice(0, "Right"), Choice(1, "Center"), Choice(2, "Left")),
)


@dataclass(frozen=True)
class WzsInput:
    """A WZ/S page about one channel (the brightness page about the one chosen)."""

    key: str
    title: str
    channel: int | None
    unit: str
    fault: str
    value_limits: tuple[float, float]
    thresholds: tuple[float, float] | None


WZS_INPUTS = (
    WzsInput(
        "brightness",
        "Brightness",
        None,
        "lx",
        SENSOR_MALFUNCTION,
        (0, 100000),
        (0, 100000),
    ),
    WzsInput("twilight", "Twilight", 3, "lx", SENSOR_MALFUNCTION, (0, 1000), (0, 998)),
    WzsInput("day_night", "Day/Night", 4, "", SENSOR_MALFUNCTION, (0, 1), None),
    WzsInput(
        "temperature", "Temperature", 5, "°C", SENSOR_MALFUNCTION, (-80, 150), (-30, 50)
    ),
    WzsInput("rain", "Rain", 6, "", SENSOR_MALFUNCTION, (0, 1), None),
    WzsInput("wind", "Wind Speed", 7, "m/s", SENSOR_MALFUNCTION, (0, 50), (2.5, 24)),
    WzsInput("pt1000", "PT1000", 8, "°C", OUT_OF_RANGE, (-90, 190), (-50, 150)),
)
_WZS_INPUTS = {spec.key: spec for spec in WZS_INPUTS}
_WZS_INPUT_PAGES = tuple(
    input_page(
        spec.key,
        spec.title,
        unit=spec.unit,
        fault=spec.fault,
        thresholds=spec.thresholds is not None,
        value_limits=spec.value_limits,
        threshold_limits=spec.thresholds or _ANY,
        item=BRIGHTNESS_ITEM if spec.channel is None else None,
    )
    for spec in WZS_INPUTS
)

GPS_QUALITIES = (
    Label("Invalid"),
    Label("Approximate"),
    Label("2D fix"),
    Label("3D fix"),
)
_GPS_3D = 3
WZS_GENERAL_PAGE = Page(
    "general",
    "General",
    (
        Values(
            "date_time",
            "Date and Time",
            (
                Field("date", "Date"),
                Field("time", "Time"),
                Field("time_signal", "Time Signal"),
                Field("synchronized", "Time Synchronized"),
                Field("time_valid", "Time Valid"),
                Field("time_zone", "Time Zone"),
                Field("daylight_saving", "Daylight Saving Time"),
            ),
        ),
        Values(
            "position",
            "Position",
            (
                Field("signal", "DCF/GPS Signal"),
                Field("quality", "GPS Data Quality"),
                Field("detected_sensor", "Detected Sensor"),
                Field("longitude", "Longitude"),
                Field("latitude", "Latitude"),
                Field("height", "Height Above Sea Level", "m"),
            ),
        ),
        Values(
            "sensor",
            "Sensor",
            (
                Field("sensor_type", "Sensor Type"),
                Field("sensor_failure", "Sensor Communication Failure"),
            ),
        ),
    ),
)

MEMORY_COUNT, MEMORY_ITEMS = 4, 24
MEMORY_TYPES = (
    Label("Current value"),
    Label("Minimum value"),
    Label("Maximum value"),
    Label("Average value"),
)
EXTERNAL_TRIGGER = Label("External trigger")
WEEKDAYS = (
    Label("Monday"),
    Label("Tuesday"),
    Label("Wednesday"),
    Label("Thursday"),
    Label("Friday"),
    Label("Saturday"),
    Label("Sunday"),
)
# Unit and scale of the stored values per source channel.
_MEMORY_SOURCES = {0: ("lx", 1000), 1: ("lx", 1000), 2: ("lx", 1000), 3: ("lx", 1)}
_MEMORY_TENTHS = {5: "°C", 7: "m/s", 8: "°C"}
STORE_CYCLES = {
    1: Label("1 hour"),
    10: Label("10 minutes"),
    30: Label("30 minutes"),
    60: Label("60 minutes"),
}
CHANNEL_NOT_USED = Label("The channel is not used")
MEMORY_ITEM = Param("memory", "Memory", minimum=1, maximum=MEMORY_COUNT, default=1)
MEMORY_PAGE = Page(
    "memory",
    "Memory Values",
    (
        Values(
            "memory",
            "Memory",
            (
                Field("in_use", "In Use"),
                Field("source", "Source"),
                Field("type", "Memory Type"),
                Field("cycle", "Memory Cycle"),
                Field("count", "Number of Values"),
                Field("unit", "Unit"),
            ),
        ),
        Table(
            "values",
            "Values",
            (Column("day", "Day"), Column("time", "Time"), Column("value", "Value")),
        ),
    ),
    item=MEMORY_ITEM,
)

BOOTLOADER, APPLICATION = Label("Bootloader"), Label("Application")
FIRMWARE_PAGE = Page(
    "firmware",
    "Firmware Overview",
    (
        Values(
            "firmware",
            "Sensor",
            (
                Field("firmware", "Firmware Version"),
                Field("bootloader", "Bootloader Version"),
                Field("hardware", "Hardware Version"),
                Field("state", "Sensor State"),
                Field("year", "Production Year"),
                Field("week", "Production Week"),
                Field("serial", "Serial Number"),
            ),
        ),
    ),
)


def wzs_source(code: int) -> Source:
    if 1 <= code <= 36:
        return threshold_source(WZS_SOURCES, code)
    if 37 <= code <= 40:
        return OBJECT_INPUTS[(code - 37) // 2], None, NORMAL if code % 2 else INVERTED
    return code, None, None


def _coordinate(raw: int, positive: str, negative: str) -> str:
    degrees = raw * 0.01
    minutes = int(60 * (degrees - int(degrees)))
    return (
        f"{abs(int(degrees))}° {abs(minutes):02d}' {negative if raw < 0 else positive}"
    )


def _time_zone(hours: int, minutes: int) -> str:
    sign = "-" if hours < 0 or (hours == 0 and minutes < 0) else "+"
    return f"UTC{sign}{abs(hours):02d}:{abs(minutes):02d}"


def _sensor_type(code: int) -> Value:
    return SENSOR_TYPES[code] if code < len(SENSOR_TYPES) else code


def _memory_value(source: int, raw: int) -> tuple[int | float, str]:
    if source in _MEMORY_SOURCES:
        unit, factor = _MEMORY_SOURCES[source]
        return raw * factor, unit
    if source in _MEMORY_TENTHS:
        return raw / 10, _MEMORY_TENTHS[source]
    return raw, ""


class WeatherUnit(Device):
    """A WZ/S 1.3.1.2 with its WES/A weather sensor."""

    object_index = OBJECT

    def pages(self) -> tuple[Page, ...]:
        return (
            WZS_GENERAL_PAGE,
            *_WZS_INPUT_PAGES,
            MEMORY_PAGE,
            LOGIC_PAGE,
            FIRMWARE_PAGE,
        )

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        if page == "general":
            return await self.read_general(bus)
        if page == "memory":
            return await self.read_memory(
                bus,
                int(MEMORY_ITEM.check(MEMORY_ITEM.default if item is None else item)),
            )
        if page == "logic":
            return await read_logic(bus, wzs_source, self.object_index)
        if page == "firmware":
            return await self.read_firmware(bus)
        spec = _WZS_INPUTS[page]
        number = self._channel(spec, item)
        return await self.read_input(
            bus, spec, number, await self.channel_config(bus, number)
        )

    @staticmethod
    def _channel(spec: WzsInput, item: ParamValue | None) -> int:
        if spec.channel is not None:
            return spec.channel
        return int(
            BRIGHTNESS_ITEM.check(BRIGHTNESS_ITEM.default if item is None else item)
        )

    async def channel_config(self, bus: Bus, channel: int) -> ChannelConfig:
        return ChannelConfig(
            await configuration(bus, self.object_index, channel, INPUT_CONFIG, 12)
        )

    async def read_input(
        self, bus: Bus, spec: WzsInput, channel: int, config: ChannelConfig
    ) -> PageState:
        if not config.in_use:
            return PageState(notes=[CHANNEL_NOT_USED])
        kind = Kind(None, thresholds=spec.thresholds is not None)
        return await read_input(bus, self.object_index, channel, config.data_type, kind)

    async def clock_config(self, bus: Bus) -> bytes:
        return await read_exact(bus, self.object_index, CLOCK_CONFIG, 7)

    async def read_general(self, bus: Bus) -> PageState:
        clock = await ask(bus, self.object_index, bytes((DATE_TIME, 0)), 9, echo=b"\0")
        position = await ask(
            bus, self.object_index, bytes((POSITION, 0)), 9, echo=b"\0"
        )
        bits = await read_device_data(bus, self.object_index)
        config = await self.clock_config(bus)
        flags = clock[8]
        hours = struct.unpack("<b", config[3:4])[0]
        minutes = config[4] * 15 - 45 if config[4] <= 6 else 0
        quality = position[2] & 0x0F
        place: dict[str, Value] = {
            "signal": quality != 0,
            "quality": GPS_QUALITIES[quality]
            if quality < len(GPS_QUALITIES)
            else quality,
        }
        if quality != 0:
            longitude, latitude, height = struct.unpack("<hhH", position[3:9])
            place |= {
                "detected_sensor": _sensor_type(position[2] >> 4),
                "longitude": _coordinate(longitude, "E", "W"),
                "latitude": _coordinate(latitude, "N", "S"),
            }
            if quality == _GPS_3D:
                place["height"] = height
        return PageState(
            values={
                "date_time": {
                    "date": f"{clock[2] & 0x1F:02d}.{clock[3] & 0x0F:02d}.{2000 + clock[4]}",
                    "time": f"{clock[5] & 0x1F:02d}:{clock[6] & 0x3F:02d}:"
                    f"{clock[7] & 0x3F:02d}",
                    "time_signal": not flags & 1,
                    "time_valid": not flags & 2,
                    "synchronized": not flags & 4,
                    "time_zone": _time_zone(hours, minutes),
                    "daylight_saving": config[2] == 2,
                },
                "position": place,
                "sensor": {
                    "sensor_type": _sensor_type(config[1]),
                    "sensor_failure": bool(bits & 4),
                },
            }
        )

    async def read_memory(self, bus: Bus, memory: int) -> PageState:
        config = await configuration(
            bus, self.object_index, memory - 1, LOGGER_CONFIG, 5
        )
        source = config[2]
        in_use = config[1] == 1
        cycle = config[4]
        values: dict[str, Value] = {
            "in_use": in_use,
            "source": WZS_SOURCES[source]
            if source < len(WZS_SOURCES) and source not in (4, 6)
            else source,
            "type": MEMORY_TYPES[config[3]]
            if config[3] < len(MEMORY_TYPES)
            else config[3],
            "cycle": EXTERNAL_TRIGGER if cycle == 0 else STORE_CYCLES.get(cycle, cycle),
        }
        rows: list[Row] = []
        unit = ""
        if in_use:
            for index in range(MEMORY_ITEMS):
                data = await ask(
                    bus,
                    self.object_index,
                    bytes((LOGGER_DATA, memory - 1, index)),
                    7,
                    echo=bytes((memory - 1, index)),
                )
                if not data[3] & 1:
                    continue
                weekday = (data[3] >> 1) & 7
                seconds = data[3] >> 4 | (data[4] & 3) << 4
                raw = data[5] >> 5 | data[6] << 3
                value, unit = _memory_value(source, raw - 0x800 if raw & 0x400 else raw)
                rows.append(
                    Row(
                        str(index + 1),
                        index + 1,
                        {
                            "day": WEEKDAYS[weekday - 1]
                            if 1 <= weekday <= 7
                            else weekday,
                            "time": f"{data[5] & 0x1F:02d}:{data[4] >> 2:02d}:{seconds:02d}",
                            "value": value,
                        },
                    )
                )
        values |= {"count": len(rows), "unit": unit}
        return PageState(values={"memory": values}, rows={"values": rows})

    async def read_firmware(self, bus: Bus) -> PageState:
        info = await read_exact(bus, BOOTLOADER_OBJECT, 204, 7)
        serial = await read_exact(bus, BOOTLOADER_OBJECT, 205, 9)
        states = (BOOTLOADER, APPLICATION)
        return PageState(
            values={
                "firmware": {
                    "firmware": f"{info[0]}.{info[1]}",
                    "bootloader": f"{info[2]}.{info[3]}",
                    "hardware": f"{info[4]}.{info[5]}",
                    "state": states[info[6]] if info[6] < len(states) else info[6],
                    "year": 2000 + serial[0] * 10 + serial[1],
                    "week": serial[2] * 10 + serial[3],
                    "serial": "".join(str(digit) for digit in serial[4:9]),
                }
            }
        )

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
        _, table = self.page(page).action(action)
        spec = _WZS_INPUTS[page]
        number = self._channel(spec, item)
        changes = threshold_edits(table, edits) if action == "write_thresholds" else []
        config = await self.channel_config(bus, number)
        if not config.in_use:
            raise ValueError("The channel is not used")
        if action == "write_thresholds":
            writes = threshold_writes(
                changes, config.data_type, spec.thresholds or _ANY, decimals=2
            )
            await write_thresholds(bus, self.object_index, number, writes)
        elif action == "override":
            limits = spec.value_limits
            if number == _WIND_CHANNEL:
                sensor = (await self.clock_config(bus))[1]
                limits = (0.0, 50.0 if sensor == _WESA_31 else 24.0)
            value = check_range(float(args["value"]), limits, "The value")
            await override_input(bus, self.object_index, number, value)
        else:
            await override_input(bus, self.object_index, number, None)
        return await self.read_input(bus, spec, number, config)


_PRODUCTS = {
    0xA09B: Product("AE/S 4.1.1.3"),
    0xA09C: Product("WS/S 4.1.1.2"),
    0xA09A: Product("WZ/S 1.3.1.2"),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The AE/S 4.1.1.3, WS/S 4.1.1.2 and WZ/S 1.3.1.2 of ABB and Busch-Jaeger."""
    product = _PRODUCTS.get(number)
    if product is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    if number == 0xA09A:
        return WeatherUnit(product, version)
    return AnalogInputs(product, version, weather=number == 0xA09C)


def examples() -> tuple[Device, ...]:
    """A device of each kind, for the labels and the tests."""
    return tuple(
        found
        for number in _PRODUCTS
        if (found := device(ABB, number, 0x10)) is not None
    )
