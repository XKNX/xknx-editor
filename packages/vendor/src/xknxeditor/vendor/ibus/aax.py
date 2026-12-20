"""ABB analog actuators AA/A 2.1.2 and AA/S 4.1.2.

The requests are those of the analog sensors (see :mod:`xknxeditor.vendor.ibus.analog`) on
object 5. An output value travels as 0 to 10000 (0 to 100 % of the output's range); the input
object of an output has its own data type, and an output keeps up to 16 scenes.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.analog import (
    CHANNEL_DATA,
    DEVICE_CONFIG,
    DIRECT,
    DPT9,
    EXCLUSIVE,
    FLOAT32,
    INPUT_CONFIG,
    NOT_USED,
    OBJECT,
    PERCENT,
    READ_DATA,
    RESET,
    S8,
    S16,
    SIGNALS,
    STATE_DATA,
    THRESHOLD_CONFIG,
    U8,
    U16,
    ask,
    check_range,
    configuration,
    decode,
    encode,
    read_device_data,
    read_exact,
    set_value,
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

SCENE_CONFIG = THRESHOLD_CONFIG
# What property 202 sets on an output: its input object, its output value, a scene.
SET_INPUT, SET_OUTPUT, STORE_SCENE = 10, 11, 35
# Property 201 reads (0) or recalls (1) the scene of an assignment of an output.
SCENE_DATA, _READ_SCENE, _RECALL_SCENE = 16, 0, 1
_SCENE_NUMBERS = frozenset(str(number) for number in range(1, 65))

# Object data types of the input objects and how their values travel.
DATA_TYPES = (
    ("DPT 5.005", U8, (0.0, 255.0)),
    ("DPT 5.001", PERCENT, (0.0, 100.0)),
    ("DPT 6.010", S8, (-128.0, 127.0)),
    ("DPT 7.001", U16, (0.0, 65535.0)),
    ("DPT 8.001", S16, (-32768.0, 32767.0)),
    ("DPT 9.0xx", DPT9, (-1000.0, 1000.0)),
    ("DPT 14.0xx", FLOAT32, (-1000.0, 1000.0)),
)
# The physical range of an output type and its unit.
_RANGES = {
    1: (0.0, 1.0, "V"),
    2: (0.0, 5.0, "V"),
    3: (0.0, 10.0, "V"),
    4: (1.0, 10.0, "V"),
    5: (0.0, 20.0, "mA"),
    6: (4.0, 20.0, "mA"),
}

NO_FAILURE = Label("No failure")
SHORT_CIRCUIT = Label("Short circuit")
OPEN_CIRCUIT = Label("Open circuit")

OUTPUT_CHOICES = (
    Choice(0, "Output A"),
    Choice(1, "Output B"),
    Choice(2, "Output C"),
    Choice(3, "Output D"),
)
_OUTPUT_FIELDS = (
    Field("type", "Output Type"),
    Field("failure", "Failure"),
    Field("forced", "Forced Operation"),
    Field("monitoring", "Cyclic Monitoring"),
)
_SUPPLY = Values("device", "Device", (Field("supply_failure", "Power Supply Failure"),))
_SCENE_CONFIRM = (
    "The output stores its current value as the value of the scene, while the parameters "
    "of the project keep the old one. Store the scene?"
)


def overview_page(supply: bool) -> Page:
    return Page(
        "overview",
        "Overview",
        (
            *((_SUPPLY,) if supply else ()),
            Table(
                "outputs",
                "Outputs",
                (
                    Column("type", "Output Type"),
                    Column("output", "Output Value", "%"),
                    Column("failure", "Failure"),
                    Column("forced", "Forced Operation"),
                    Column("monitoring", "Cyclic Monitoring"),
                ),
            ),
        ),
    )


def output_item(outputs: int) -> Param:
    return Param("output", "Output", "choice", choices=OUTPUT_CHOICES[:outputs])


def output_page(item: Param, supply: bool) -> Page:
    return Page(
        "output",
        "Output",
        (
            *((_SUPPLY,) if supply else ()),
            Values(
                "output",
                "Output",
                (
                    *_OUTPUT_FIELDS,
                    Field("input_type", "Input Object Type"),
                    Field("output_overwritten", "Output Value Overwritten"),
                    Field("input_overwritten", "Input Value Overwritten"),
                    Field("scenes", "Scenes in Use"),
                ),
            ),
            Values(
                "values",
                "Values",
                (
                    Field("input", "Input Value"),
                    Field("output", "Output Value", "%"),
                    Field("voltage", "Physical Value", "V"),
                    Field("current", "Physical Value", "mA"),
                ),
            ),
            Table(
                "scenes",
                "Scenes",
                (Column("assignment", "Assignment"), Column("value", "Value", "%")),
                actions=(
                    Action("recall_scene", "Recall Scene"),
                    Action("store_scene", "Store Scene", confirm=_SCENE_CONFIRM),
                ),
            ),
        ),
        (
            Action(
                "override_output",
                "Override Output Value",
                (Param("value", "Output Value", "float", 0, 100, unit="%"),),
            ),
            Action("restore_output", "Restore Output Value"),
            Action(
                "override_input",
                "Override Input Value",
                (Param("value", "Input Value", "float", -32768, 65535),),
            ),
            Action("restore_input", "Restore Input Value"),
        ),
        item,
    )


@dataclass(frozen=True)
class Configuration:
    """The device configuration: output types and scenes in use per output."""

    count: int
    types: tuple[int, int, int, int]
    scenes: tuple[bool, bool, bool, bool]


async def read_configuration(bus: Bus) -> Configuration:
    data = await read_exact(bus, OBJECT, DEVICE_CONFIG, 6)
    return Configuration(
        data[0] & 0x0F,
        (data[1] & 7, data[1] >> 4 & 7, data[2] & 7, data[2] >> 4 & 7),
        (
            bool(data[5] & 2),
            bool(data[5] & 8),
            bool(data[5] & 0x20),
            bool(data[5] & 0x80),
        ),
    )


@dataclass(frozen=True)
class OutputConfig:
    used: bool
    data_type: int
    type_name: str
    input_range: tuple[float, float]
    forced_configured: bool


async def read_output_config(bus: Bus, output: int) -> OutputConfig:
    data = await configuration(bus, OBJECT, output, INPUT_CONFIG, 3)
    code = data[1] >> 3 & 7
    if code >= len(DATA_TYPES):
        raise IbusError(
            f"Output {output_name(output)} has an unknown input object type"
        )
    name, data_type, limits = DATA_TYPES[code]
    return OutputConfig(bool(data[1] & 7), data_type, name, limits, bool(data[2] & 8))


@dataclass(frozen=True)
class OutputState:
    output_overwritten: bool
    input_overwritten: bool
    failure: Label
    forced: bool
    monitoring: bool | None

    @property
    def blocked(self) -> bool:
        return self.forced or self.failure != NO_FAILURE


async def read_state(bus: Bus, output: int) -> OutputState:
    data = await ask(bus, OBJECT, bytes((STATE_DATA, output)), 8, echo=bytes((output,)))
    bits = data[2]
    failure = SHORT_CIRCUIT if bits & 4 else OPEN_CIRCUIT if bits & 8 else NO_FAILURE
    return OutputState(
        bool(bits & 1),
        bool(bits & 2),
        failure,
        bool(bits & 0x10),
        bool(bits & 0x40) if bits & 0x20 else None,
    )


async def read_values(bus: Bus, output: int) -> tuple[bytes, int]:
    """The value of the input object (four bytes) and the output value (0 to 10000)."""
    data = await ask(
        bus, OBJECT, bytes((CHANNEL_DATA, output)), 8, echo=bytes((output,))
    )
    return data[2:6], struct.unpack("<H", data[6:8])[0]


async def scene_numbers(bus: Bus, output: int) -> bytes:
    """The scene number of each of the 16 assignments of an output, 0 for none."""
    return (await configuration(bus, OBJECT, output, SCENE_CONFIG, 18, mask=0x1F))[2:]


async def scene_value(bus: Bus, output: int, assignment: int, scene: int) -> int:
    """The value (percent) of ``scene``, which the device must confirm at ``assignment``."""
    target = output | assignment << 4
    data = await ask(
        bus,
        OBJECT,
        bytes((SCENE_DATA, target, _READ_SCENE)),
        5,
        echo=bytes((target, scene)),
    )
    return data[3]


def output_name(output: int) -> str:
    return "ABCD"[output]


def physical(output_type: int, value: float) -> dict[str, Value]:
    """The physical value of an output value in percent."""
    known = _RANGES.get(output_type)
    if known is None:
        return {}
    low, high, unit = known
    return {
        "voltage" if unit == "V" else "current": round(
            low + value / 100 * (high - low), 3
        )
    }


class AnalogActuator(Device):
    """An AA/A 2.1.2 or AA/S 4.1.2; the AA/S monitors its power supply."""

    object_index = OBJECT

    def __init__(
        self, product: Product, version: int, *, outputs: int, supply: bool
    ) -> None:
        super().__init__(product, version)
        self.outputs = outputs
        self.supply = supply
        self.item = output_item(outputs)
        self._pages = (overview_page(supply), output_page(self.item, supply))

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    def _output_of(self, item: ParamValue | None) -> int:
        return int(self.item.check(self.item.default if item is None else item))

    async def _supply(self, bus: Bus) -> dict[str, dict[str, Value]]:
        if not self.supply:
            return {}
        return {"device": {"supply_failure": bool(await read_device_data(bus) & 1)}}

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        if page == "overview":
            return await self.read_overview(bus)
        return await self.read_output(bus, self._output_of(item))

    async def read_overview(self, bus: Bus) -> PageState:
        config = await read_configuration(bus)
        rows: list[Row] = []
        for output in range(min(config.count, self.outputs)):
            output_type = config.types[output]
            cells: dict[str, Value] = {
                "type": SIGNALS.get(output_type, output_type)
                if output_type
                else NOT_USED
            }
            if (await read_output_config(bus, output)).used:
                state = await read_state(bus, output)
                _, value = await read_values(bus, output)
                cells |= {
                    "output": value / 100,
                    "failure": state.failure,
                    "forced": state.forced,
                    "monitoring": state.monitoring,
                }
            rows.append(Row(str(output), output_name(output), cells))
        return PageState(values=await self._supply(bus), rows={"outputs": rows})

    async def read_output(self, bus: Bus, output: int) -> PageState:
        config = await read_configuration(bus)
        if output >= config.count:
            return PageState(notes=[OUTPUT_MISSING])
        setup = await read_output_config(bus, output)
        output_type = config.types[output]
        values: dict[str, Value] = {
            "type": SIGNALS.get(output_type, output_type) if output_type else NOT_USED,
            "input_type": setup.type_name,
            "scenes": config.scenes[output],
        }
        state = PageState(values={**await self._supply(bus), "output": values})
        if not setup.used:
            state.notes.append(OUTPUT_NOT_USED)
            return state
        found = await read_state(bus, output)
        values |= {
            "failure": found.failure,
            "output_overwritten": found.output_overwritten,
            "input_overwritten": found.input_overwritten,
        }
        if setup.forced_configured:
            values["forced"] = found.forced
        if found.monitoring is not None:
            values["monitoring"] = found.monitoring
        raw, output_value = await read_values(bus, output)
        percent = output_value / 100
        state.values["values"] = {
            "input": decode(raw, setup.data_type),
            "output": percent,
            **physical(output_type, percent),
        }
        scenes: list[Row] = []
        if config.scenes[output]:
            numbers = await scene_numbers(bus, output)
            # A scene acts on its first assignment.
            for scene in dict.fromkeys(numbers):
                if scene:
                    assignment = numbers.index(scene)
                    value = await scene_value(bus, output, assignment, scene)
                    scenes.append(
                        Row(
                            str(scene),
                            scene,
                            {"assignment": assignment + 1, "value": value},
                        )
                    )
        state.rows["scenes"] = scenes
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
        output = self._output_of(item)
        name = output_name(output)
        scene = 0
        if action in ("recall_scene", "store_scene"):
            if row not in _SCENE_NUMBERS:
                raise ValueError("Unknown scene")
            scene = int(row)
        config = await read_configuration(bus)
        if output >= config.count:
            raise IbusError(f"The actuator has no output {name}")
        setup = await read_output_config(bus, output)
        if not setup.used:
            raise IbusError(f"Output {name} is not used")
        state = await read_state(bus, output)
        if state.blocked:
            raise IbusError(f"Output {name} is in forced operation or has a failure")
        if action in ("override_output", "restore_output"):
            if state.input_overwritten:
                raise IbusError(f"The input value of output {name} is overridden")
            if action == "restore_output":
                await set_value(bus, OBJECT, SET_OUTPUT, output, RESET, bytes(4))
            else:
                percent = check_range(float(args["value"]), (0, 100), "The value")
                # Whole hundredths of a percent, cut off.
                value = int(Decimal(repr(percent)) * 100)
                await set_value(
                    bus,
                    OBJECT,
                    SET_OUTPUT,
                    output,
                    EXCLUSIVE,
                    struct.pack("<HH", value, 0),
                )
        elif action in ("override_input", "restore_input"):
            if state.output_overwritten:
                raise IbusError(f"The output value of output {name} is overridden")
            if action == "restore_input":
                await set_value(bus, OBJECT, SET_INPUT, output, RESET, bytes(4))
            else:
                value = check_range(
                    float(args["value"]), setup.input_range, "The value"
                )
                await set_value(
                    bus,
                    OBJECT,
                    SET_INPUT,
                    output,
                    EXCLUSIVE,
                    encode(value, setup.data_type),
                )
        else:
            if not config.scenes[output]:
                raise IbusError(f"Output {name} does not use scenes")
            numbers = await scene_numbers(bus, output)
            if scene not in numbers:
                raise IbusError(f"Scene {scene} is not assigned to output {name}")
            assignment = numbers.index(scene)
            await scene_value(bus, output, assignment, scene)
            target = output | assignment << 4
            if action == "store_scene":
                await set_value(bus, OBJECT, STORE_SCENE, target, DIRECT)
            elif state.output_overwritten or state.input_overwritten:
                raise IbusError(f"A value of output {name} is overridden")
            else:
                await bus.write(
                    OBJECT, READ_DATA, bytes((SCENE_DATA, target, _RECALL_SCENE))
                )
        return await self.read_output(bus, output)


OUTPUT_MISSING = Label("The actuator does not report this output")
OUTPUT_NOT_USED = Label("The output is not used")

_PRODUCTS = {
    0xA0A5: (Product("AA/A 2.1.2"), 2, False),
    0xA0A6: (Product("AA/S 4.1.2"), 4, True),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The AA/A 2.1.2 and AA/S 4.1.2 of ABB and Busch-Jaeger."""
    known = _PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    product, outputs, supply = known
    return AnalogActuator(product, version, outputs=outputs, supply=supply)


def examples() -> tuple[Device, ...]:
    """A device of each kind, for the labels and the tests."""
    return tuple(
        found
        for number in _PRODUCTS
        if (found := device(ABB, number, 0x10)) is not None
    )
