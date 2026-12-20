"""ABB Switch Actuator with Energy Metering SE/S 3.16.1 and Energy Meter EM/S 3.16.1.

Values are four-byte elements of property 206, the element being the start index: on object 5
for the device and the total meter, on objects 7, 8 and 9 for the outputs A, B and C. They are
big endian, a two-byte value in the first two bytes; a boolean is 1 or 0 in the first byte.
Property 220 of object 5 holds the configuration of the total meter and of the meters A to C.
"""

from __future__ import annotations

import contextlib
import math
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
    ParamValue,
    Product,
    Row,
    Table,
    Value,
    Values,
)

PROPERTY_ID = 206
CONFIGURATION_ID = 220
DEVICE_OBJECT = 5

_ON, _OFF = bytes((1, 0, 0, 0)), bytes(4)

OUTPUTS = ("a", "b", "c")
METERS = ("total", *OUTPUTS)
_OUTPUT_OBJECTS = {"a": 7, "b": 8, "c": 9}
# Object, meter value, intermediate value, its state, start and stop parameter.
_METER_ELEMENTS = {
    "total": (DEVICE_OBJECT, 32, 33, 34, 35, 36),
    **{key: (obj, 15, 16, 17, 18, 19) for key, obj in _OUTPUT_OBJECTS.items()},
}
_SWITCH, _SWITCH_STATE, _OUTPUT_STATUS = 1, 2, 3
_ACTIVE_POWER_TOTAL, _FREQUENCY = 38, 45
_MICROCONTROLLER, _FREQUENCY_ERROR = 10, 52
_ENABLE_RESET, _RESET = 12, 13
# Element and decimals of the measured values of an output.
_OUTPUT_VALUES = {
    "active_power": (23, 0),
    "current": (30, 3),
    "voltage": (37, 3),
    "apparent_power": (44, 0),
    "power_factor": (46, 3),
    "crest_factor": (47, 3),
}
_STATUS_BITS = {
    "safety_priority_1": 0x01,
    "safety_priority_2": 0x02,
    "safety_priority_3": 0x04,
    "forced_operation": 0x08,
    "function_time": 0x10,
    "active_power_negative": 0x20,
}

ONE_BIT, TIME, LIMIT, DURATION = 1, 2, 3, 4

METER_NAMES = {
    "total": Label("Total"),
    "a": Label("Output A"),
    "b": Label("Output B"),
    "c": Label("Output C"),
}
START_TYPES = {ONE_BIT: Label("1-bit object"), TIME: Label("Time")}
STOP_TYPES = {
    ONE_BIT: Label("1-bit object"),
    TIME: Label("Time"),
    LIMIT: Label("Limit"),
    DURATION: Label("Duration"),
}
DAYS = (
    "Every day",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
DAY_LABELS = tuple(Label(day) for day in DAYS)


@dataclass(frozen=True)
class MeterConfiguration:
    intermediate: bool
    start: int
    stop: int


def parse_configuration(answer: bytes) -> dict[str, MeterConfiguration]:
    """The configuration of each meter from the four ten-byte records of property 220."""
    if len(answer) != 40:
        raise IbusError("The energy meter did not answer with its meter configuration")
    return {
        meter: MeterConfiguration(
            bool(answer[10 * n] & 1), answer[10 * n + 1] & 0xF, answer[10 * n + 1] >> 4
        )
        for n, meter in enumerate(METERS)
    }


def _decimal(answer: bytes, decimals: int) -> float | int | None:
    if len(answer) != 4:
        return None
    value = struct.unpack(">f", answer)[0]
    if not math.isfinite(value):
        return None
    return round(value) if decimals == 0 else round(value, decimals)


def _kwh(answer: bytes) -> float:
    return int.from_bytes(answer[:4], signed=True) / 1000


def _flag(answer: bytes) -> bool | None:
    return int.from_bytes(answer, "little") == 1 if len(answer) == 4 else None


def _switched_on(answer: bytes) -> bool | None:
    return answer[0] == 1 if len(answer) == 4 else None


class EnergyMeter(Device):
    """An SE/S (meters and switch outputs) or an EM/S (meters)."""

    def __init__(
        self, product: Product, version: int, *, switches: bool, minimum: int
    ) -> None:
        super().__init__(product, version)
        self.switches = switches
        self.minimum = minimum
        shared: tuple[Table, ...] = (_SWITCHES,) if switches else ()
        status = _SES_STATUS if switches else _EMS_STATUS
        self._pages = (
            Page("metering", "Metering", (_METERS, *shared), (_RESET_METERS,)),
            Page(
                "values", "Values", (_DEVICE_VALUES, _VALUES, *shared), (_RESET_METERS,)
            ),
            Page(
                "status", "Status", (_DEVICE_STATUS, status, *shared), (_RESET_METERS,)
            ),
        )

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    def _check_version(self) -> None:
        if self.version < self.minimum:
            raise IbusError(
                f"Application version {self.version >> 4}.{self.version & 0xF} is not "
                f"supported; version {self.minimum >> 4}.{self.minimum & 0xF} or higher "
                "is needed"
            )

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        self._check_version()
        state = PageState()
        if page == "metering":
            state.rows["meters"] = await self._meters(bus)
        elif page == "values":
            state.values["device"] = {
                "active_power_total": _decimal(
                    await _read(bus, DEVICE_OBJECT, _ACTIVE_POWER_TOTAL), 3
                ),
                "frequency": _decimal(await _read(bus, DEVICE_OBJECT, _FREQUENCY), 2),
            }
            state.rows["outputs"] = [
                Row(
                    output,
                    METER_NAMES[output],
                    {
                        key: _decimal(
                            await _read(bus, _OUTPUT_OBJECTS[output], element), decimals
                        )
                        for key, (element, decimals) in _OUTPUT_VALUES.items()
                    },
                )
                for output in OUTPUTS
            ]
        else:
            state.values["device"] = {
                "microcontroller_active": _flag(
                    await _read(bus, DEVICE_OBJECT, _MICROCONTROLLER)
                ),
                "frequency_error": _flag(
                    await _read(bus, DEVICE_OBJECT, _FREQUENCY_ERROR)
                ),
            }
            state.rows["status_bytes"] = [
                Row(
                    output,
                    METER_NAMES[output],
                    self._status_cells(await _read(bus, obj, _OUTPUT_STATUS)),
                )
                for output, obj in _OUTPUT_OBJECTS.items()
            ]
        if self.switches:
            state.rows["switches"] = [
                Row(
                    output,
                    METER_NAMES[output],
                    {"on": _switched_on(await _read(bus, obj, _SWITCH_STATE))},
                )
                for output, obj in _OUTPUT_OBJECTS.items()
            ]
        return state

    def _status_cells(self, answer: bytes) -> dict[str, Value]:
        if not answer:
            return {}
        if not self.switches:
            return {"active_power_negative": answer[0] != 0}
        return {key: bool(answer[0] & bit) for key, bit in _STATUS_BITS.items()}

    async def _meters(self, bus: Bus) -> list[Row]:
        configuration = await read_configuration(bus)
        rows: list[Row] = []
        for meter in METERS:
            obj, value, intermediate, started, start, stop = _METER_ELEMENTS[meter]
            config = configuration[meter]
            answer = await _read(bus, obj, value)
            cells: dict[str, Value] = {
                "meter": _kwh(answer) if len(answer) == 4 else None
            }
            if config.intermediate:
                answer = await _read(bus, obj, intermediate) + await _read(
                    bus, obj, started
                )
                if len(answer) == 8:
                    cells["intermediate"] = _kwh(answer)
                    cells["started"] = answer[4] == 1
                cells["start"] = START_TYPES.get(config.start)
                cells["stop"] = STOP_TYPES.get(config.stop)
                if config.start == TIME:
                    cells |= _time_cells("start", await _read(bus, obj, start))
                cells |= _stop_cells(config.stop, await _read(bus, obj, stop))
            rows.append(Row(meter, METER_NAMES[meter], cells))
        return rows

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
        self.check_channel(channel)
        if action == "reset_meters":
            self._check_version()
            await reset_meters(bus)
        elif action in ("switch_on", "switch_off"):
            if row not in OUTPUTS:
                raise ValueError("Unknown output")
            self._check_version()
            await write_element(
                bus,
                _OUTPUT_OBJECTS[row],
                _SWITCH,
                _ON if action == "switch_on" else _OFF,
            )
        else:
            if row not in METERS:
                raise ValueError("Unknown meter")
            self._check_version()
            await _meter_action(bus, row, starts=action == "start_metering")
        return None


async def _meter_action(bus: Bus, meter: str, *, starts: bool) -> None:
    """Start or stop an intermediate meter that starts or stops by its 1-bit object."""
    obj, _, _, _, start, stop = _METER_ELEMENTS[meter]
    config = (await read_configuration(bus))[meter]
    if not config.intermediate:
        raise IbusError("The intermediate meter is not enabled in the parameters")
    if (config.start if starts else config.stop) != ONE_BIT:
        raise IbusError(
            f"The intermediate meter does not {'start' if starts else 'stop'} by "
            "1-bit object"
        )
    await write_element(bus, obj, start if starts else stop, _ON)


def _time_cells(prefix: str, answer: bytes) -> dict[str, Value]:
    if len(answer) != 4:
        return {}
    return {
        f"{prefix}_day": DAY_LABELS[answer[0] >> 5],
        f"{prefix}_time": f"{answer[0] & 0x1F:02d}:{answer[1] & 0x3F:02d}",
    }


def _stop_cells(stop: int, answer: bytes) -> dict[str, Value]:
    if stop == TIME:
        return _time_cells("stop", answer)
    if len(answer) != 4:
        return {}
    if stop == LIMIT:
        return {"limit": _kwh(answer)}
    if stop == DURATION:
        return {"duration": int.from_bytes(answer[:2])}
    return {}


async def _read(bus: Bus, object_index: int, element: int) -> bytes:
    return await bus.read(object_index, PROPERTY_ID, start=element)


async def read_configuration(bus: Bus) -> dict[str, MeterConfiguration]:
    return parse_configuration(await bus.read(DEVICE_OBJECT, CONFIGURATION_ID, count=4))


async def write_element(bus: Bus, object_index: int, element: int, data: bytes) -> None:
    """Write one four-byte element."""
    await bus.write(object_index, PROPERTY_ID, data, start=element, count=1)


async def reset_meters(bus: Bus) -> None:
    """Enable the reset, reset every meter of the device and disable the reset again."""
    try:
        await write_element(bus, DEVICE_OBJECT, _ENABLE_RESET, _ON)
        await write_element(bus, DEVICE_OBJECT, _RESET, _ON)
    except BaseException:
        with contextlib.suppress(Exception):
            await write_element(bus, DEVICE_OBJECT, _ENABLE_RESET, _OFF)
        raise
    await write_element(bus, DEVICE_OBJECT, _ENABLE_RESET, _OFF)


_METERS = Table(
    "meters",
    "Meters",
    (
        Column("meter", "Meter", "kWh"),
        Column("intermediate", "Intermediate Meter", "kWh"),
        Column("started", "Metering Started"),
        Column("start", "Start"),
        Column("start_day", "Start Day"),
        Column("start_time", "Start Time"),
        Column("stop", "Stop"),
        Column("stop_day", "Stop Day"),
        Column("stop_time", "Stop Time"),
        Column("limit", "Stop Limit", "kWh"),
        Column("duration", "Stop Duration", "min"),
    ),
    actions=(
        Action("start_metering", "Start"),
        Action("stop_metering", "Stop"),
    ),
)
_DEVICE_VALUES = Values(
    "device",
    "Device",
    (
        Field("active_power_total", "Active Power Total", "W"),
        Field("frequency", "Frequency", "Hz"),
    ),
)
_VALUES = Table(
    "outputs",
    "Outputs",
    (
        Column("active_power", "Active Power", "W"),
        Column("current", "Current", "A"),
        Column("voltage", "Voltage", "V"),
        Column("apparent_power", "Apparent Power", "VA"),
        Column("power_factor", "Power Factor"),
        Column("crest_factor", "Crest Factor"),
    ),
)
_DEVICE_STATUS = Values(
    "device",
    "Status",
    (
        Field("microcontroller_active", "Microcontroller Active"),
        Field("frequency_error", "Frequency Error"),
    ),
)
_SES_STATUS = Table(
    "status_bytes",
    "Status Bytes",
    (
        Column("safety_priority_1", "Safety Priority 1"),
        Column("safety_priority_2", "Safety Priority 2"),
        Column("safety_priority_3", "Safety Priority 3"),
        Column("forced_operation", "Forced Operation Active"),
        Column("function_time", "Function Time Active"),
        Column("active_power_negative", "Active Power Negative"),
    ),
)
_EMS_STATUS = Table(
    "status_bytes",
    "Status Bytes",
    (Column("active_power_negative", "Active Power Negative"),),
)
_SWITCHES = Table(
    "switches",
    "Switch Outputs",
    (Column("on", "On"),),
    actions=(Action("switch_on", "Switch On"), Action("switch_off", "Switch Off")),
)
_RESET_METERS = Action(
    "reset_meters",
    "Reset Meters",
    confirm="Reset every meter of the device? The meter values are lost.",
)

_PRODUCTS = {
    0xA072: (Product("SE/S 3.16.1"), True, 0x12),
    0xA07E: (Product("EM/S 3.16.1"), False, 0x10),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The SE/S and EM/S of ABB and Busch-Jaeger (6194/19, 6198/19)."""
    known = _PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    product, switches, minimum = known
    return EnergyMeter(product, version, switches=switches, minimum=minimum)


def examples() -> tuple[Device, ...]:
    """Both devices, for the labels and the tests."""
    return tuple(
        found
        for number in _PRODUCTS
        if (found := device(ABB, number, 0x12)) is not None
    )
