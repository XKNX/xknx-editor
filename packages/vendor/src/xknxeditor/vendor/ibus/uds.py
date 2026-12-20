"""ABB Universal Dimming Actuators UD/S (Busch-Jaeger UD/S x.11).

Every request is a function property command on property 201 of object 7: 0, the command and
its parameters; the answer starts with the command and, for a channel, the channel. Channels
and outputs are numbered from 0 and shown as letters. Several physical outputs can be bundled
into one channel.
"""

from __future__ import annotations

import math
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

OBJECT, PROPERTY_ID = 7, 201

_DEVICE_CONFIGURATION, _CHANNEL_CONFIGURATION, _SERVICE = 1, 2, 3
_CHANNEL_STATUS, _OUTPUT_STATUS = 5, 8
_SWITCH, _SET_LEVEL, _LOAD_TEST, _ACKNOWLEDGE_FAULT = 1, 2, 6, 7
# Seconds to wait after a query; commands need no pause.
_QUERY_PAUSE = 0.001

ON, OFF = Label("On"), Label("Off")
ACTIVE, INACTIVE = Label("Active"), Label("Inactive")
LOAD_TYPES = (
    Label("Auto detect"),
    Label("LED (leading edge)"),
    Label("LED and RC load (falling edge)"),
    Label("Tungsten (falling edge)"),
    Label("Inductive load (leading edge)"),
    Label("Reserved"),
)
FAULTS = (
    Label("No error"),
    Label("Overtemperature"),
    Label("Short circuit"),
    Label("No load"),
    Label("Overvoltage"),
    Label("Hard fault"),
    Label("Mains fault"),
    Label("Load break"),
    Label("Net fault"),
    Label("Overload"),
    Label("Load type conflict"),
    Label("Internal communication failure"),
)
UNKNOWN_FAULT = Label("Unknown error")
NO_SEVERITY, WARNING, ERROR, UNKNOWN = (
    Label("None"),
    Label("Warning"),
    Label("Error"),
    Label("Unknown"),
)
DISABLED_NOTE = Label("The channel is not enabled in the parameters.")

_WARNINGS = frozenset({3, 7, 8, 10})
_ERRORS = frozenset({1, 2, 4, 5, 6, 9, 11})


def letter(number: int) -> str:
    return chr(ord("A") + number)


def fault(value: int) -> Label:
    return FAULTS[value] if value < len(FAULTS) else UNKNOWN_FAULT


def severity(value: int) -> Label:
    if value == 0:
        return NO_SEVERITY
    if value in _WARNINGS:
        return WARNING
    return ERROR if value in _ERRORS else UNKNOWN


def load_type(value: int) -> Value:
    return LOAD_TYPES[value] if value < len(LOAD_TYPES) else value


def percent(level: int) -> int:
    """The level in percent, rounded to the nearest."""
    return round(100 * level / 255)


def percent_rounded_up(level: int) -> int:
    """The level in percent, rounded up; 100 only for the full level."""
    return 100 if level == 255 else min(99, math.ceil(100 * level / 255))


@dataclass(frozen=True)
class Configuration:
    """The number of channels and the channel of each physical output (None: none)."""

    channels: int
    outputs: tuple[int | None, ...]

    def outputs_of(self, channel: int) -> tuple[int, ...]:
        return tuple(o for o, c in enumerate(self.outputs) if c == channel)


@dataclass(frozen=True)
class ChannelConfiguration:
    enabled: bool
    # The load type set in the parameters.
    load_type: int


@dataclass(frozen=True)
class ChannelStatus:
    load_type: int
    forced_operation: bool
    level: int
    fault: int


async def ask(bus: Bus, request: bytes, size: int) -> bytes:
    """The answer to a request, at least ``size`` octets, for its command and channel."""
    answer = await bus.function(OBJECT, PROPERTY_ID, request)
    await bus.sleep(_QUERY_PAUSE)
    if (
        len(answer) < size
        or answer[0] != request[1]
        or (len(request) > 2 and answer[1] != request[2])
    ):
        raise IbusError(
            f"The dimming actuator gave no valid answer to request {request[1]}"
        )
    return answer


async def read_configuration(bus: Bus, capacity: int) -> Configuration:
    """The configuration of a device with ``capacity`` channels and outputs."""
    answer = await ask(bus, bytes((0, _DEVICE_CONFIGURATION)), 3)
    channels, outputs = answer[1], answer[2]
    if channels > capacity or outputs > capacity:
        raise IbusError(
            f"The dimming actuator reports {channels} channels and {outputs} outputs, "
            f"the product has {capacity}"
        )
    masks = answer[3 : 3 + outputs].ljust(outputs, b"\x00")
    return Configuration(
        channels,
        tuple(
            next((c for c in range(channels) if mask >> c & 1), None) for mask in masks
        ),
    )


async def read_channel(bus: Bus, channel: int) -> ChannelConfiguration:
    answer = await ask(bus, bytes((0, _CHANNEL_CONFIGURATION, channel)), 6)
    return ChannelConfiguration(bool(answer[2] & 0x80), answer[3] & 0x0F)


async def read_status(bus: Bus, channel: int) -> ChannelStatus:
    answer = await ask(bus, bytes((0, _CHANNEL_STATUS, channel)), 5)
    return ChannelStatus(answer[2] & 0x07, bool(answer[2] & 0x08), answer[3], answer[4])


async def read_output_faults(bus: Bus) -> bytes:
    """The fault of each physical output."""
    answer = await ask(bus, bytes((0, _OUTPUT_STATUS)), 2)
    return answer[2 : 2 + answer[1]]


async def execute(bus: Bus, channel: int, operation: int, value: int) -> None:
    await bus.function(
        OBJECT, PROPERTY_ID, bytes((0, _SERVICE, channel, operation, value))
    )


def status_cells(
    configuration: ChannelConfiguration,
    status: ChannelStatus,
    brightness: Callable[[int], int],
) -> dict[str, Value]:
    return {
        "parameterized_load": load_type(configuration.load_type),
        "detected_load": load_type(status.load_type),
        "brightness": brightness(status.level),
        "level": status.level,
        "forced_operation": ACTIVE if status.forced_operation else INACTIVE,
        "fault": fault(status.fault),
        "severity": severity(status.fault),
    }


_STATUS_COLUMNS = (
    Column("parameterized_load", "Parameterized Load Type"),
    Column("detected_load", "Detected Load Type"),
    Column("brightness", "Brightness", "%"),
    Column("level", "Level"),
    Column("forced_operation", "Forced Operation"),
    Column("fault", "Fault"),
    Column("severity", "Severity"),
)

OVERVIEW_PAGE = Page(
    "overview",
    "Overview",
    (
        Table(
            "channels",
            "Channels",
            (*_STATUS_COLUMNS, Column("outputs", "Outputs")),
        ),
    ),
)
OUTPUTS_PAGE = Page(
    "outputs",
    "Output Statuses",
    (
        Table(
            "outputs",
            "Outputs",
            (
                Column("fault", "Fault"),
                Column("severity", "Severity"),
                Column("channel", "Channel"),
            ),
        ),
    ),
)
_DETAIL_BLOCK = Values(
    "status",
    "Status",
    (
        Field("state", "State"),
        *(Field(c.key, c.label, c.unit) for c in _STATUS_COLUMNS),
    ),
)
_DETAIL_ACTIONS = (
    Action("switch_on", "Switch On"),
    Action("switch_off", "Switch Off"),
    Action("set_level", "Set Level", (Param("level", "Level", maximum=255),)),
    Action("load_test", "Start Load Test"),
    Action("acknowledge_fault", "Acknowledge Fault"),
)


class DimmingActuator(Device):
    """A UD/S with ``channel_count`` channels."""

    def __init__(self, product: Product, version: int, channel_count: int) -> None:
        super().__init__(product, version)
        self.channel_count = channel_count
        self.detail_page = Page(
            "detail",
            "Detail",
            (_DETAIL_BLOCK,),
            _DETAIL_ACTIONS,
            item=Param(
                "channel",
                "Channel",
                "choice",
                choices=tuple(
                    Choice(n, f"Channel {letter(n)}") for n in range(channel_count)
                ),
            ),
        )

    def pages(self) -> tuple[Page, ...]:
        return (OVERVIEW_PAGE, self.detail_page, OUTPUTS_PAGE)

    async def _channel(self, bus: Bus, item: ParamValue | None) -> int:
        """The channel ``item`` of the product, among the channels the device reports."""
        if type(item) is not int or not 0 <= item < self.channel_count:
            raise ValueError("Unknown channel")
        reported = (await read_configuration(bus, self.channel_count)).channels
        if item >= reported:
            raise IbusError(
                f"The dimming actuator has no channel {letter(item)}: it reports "
                f"{reported} channels"
            )
        return item

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        if page == OVERVIEW_PAGE.key:
            return await self._overview(bus)
        if page == OUTPUTS_PAGE.key:
            return await self._outputs(bus)
        number = await self._channel(bus, item)
        configuration = await read_channel(bus, number)
        if not configuration.enabled:
            return PageState(notes=[DISABLED_NOTE])
        status = await read_status(bus, number)
        return PageState(
            values={
                "status": {
                    "state": ON if status.level else OFF,
                    **status_cells(configuration, status, percent),
                }
            }
        )

    async def _overview(self, bus: Bus) -> PageState:
        configuration = await read_configuration(bus, self.channel_count)
        rows: list[Row] = []
        for number in range(configuration.channels):
            channel = await read_channel(bus, number)
            if not channel.enabled:
                continue
            outputs = configuration.outputs_of(number)
            rows.append(
                Row(
                    str(number),
                    letter(number),
                    {
                        **status_cells(
                            channel, await read_status(bus, number), percent_rounded_up
                        ),
                        "outputs": ", ".join(letter(o) for o in outputs),
                    },
                )
            )
        return PageState(rows={"channels": rows})

    async def _outputs(self, bus: Bus) -> PageState:
        """One row per physical output; an output the answer leaves out has no state."""
        configuration = await read_configuration(bus, self.channel_count)
        faults = await read_output_faults(bus)
        rows: list[Row] = []
        for output, channel in enumerate(configuration.outputs):
            value = faults[output] if output < len(faults) else None
            rows.append(
                Row(
                    str(output),
                    letter(output),
                    {
                        "fault": None if value is None else fault(value),
                        "severity": None if value is None else severity(value),
                        "channel": None if channel is None else letter(channel),
                    },
                )
            )
        return PageState(rows={"outputs": rows})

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
        number = await self._channel(bus, item)
        if not (await read_channel(bus, number)).enabled:
            raise IbusError(
                f"Channel {letter(number)} is not enabled in the parameters"
            )
        if action in ("switch_on", "switch_off"):
            await execute(bus, number, _SWITCH, int(action == "switch_on"))
        elif action == "set_level":
            await execute(bus, number, _SET_LEVEL, int(checked["level"]))
        elif action == "load_test":
            await execute(bus, number, _LOAD_TEST, 1)
        else:
            if severity((await read_status(bus, number)).fault) is not ERROR:
                raise IbusError(f"Channel {letter(number)} has no error to acknowledge")
            await execute(bus, number, _ACKNOWLEDGE_FAULT, 1)
        return None


# Application number: ABB and Busch-Jaeger designations and the number of channels.
_PRODUCTS = {
    0x4A11: ("UD/S1.1260.2.1", "UD/S1.1260.2.11", 1),
    0x4A14: ("UD/S4.210.2.1", "UD/S4.210.2.11", 4),
    0x4A16: ("UD/S6.210.2.1", "UD/S6.210.2.11", 6),
    0x4A22: ("UD/S2.315.2.1", "UD/S2.315.2.11", 2),
    0x4A24: ("UD/S4.315.2.1", "UD/S4.315.2.11", 4),
    0x4A26: ("UD/S6.315.2.1", "UD/S6.315.2.11", 6),
}
# Vimar and Control4 sell the UD/S4.210.2.1.
_VIMAR = {0x4A14: "52-4.210.2.1"}
_CONTROL4 = {0x4A14: "UD/S4.210.2.41"}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The Basic UD/S of ABB and Busch-Jaeger in application versions 1.x; versions 2.x
    of the same numbers are PEI programs."""
    known = _PRODUCTS.get(number)
    if known is None or not 0x10 <= version < 0x20:
        return None
    abb, busch_jaeger, channels = known
    name = {
        ABB: abb,
        BUSCH_JAEGER: busch_jaeger,
        VIMAR: _VIMAR.get(number),
        CONTROL4: _CONTROL4.get(number),
    }.get(manufacturer)
    if name is None:
        return None
    return DimmingActuator(Product(name), version, channels)


def examples() -> tuple[Device, ...]:
    """A device of each product, for the labels and the tests."""
    return tuple(
        found
        for number in _PRODUCTS
        if (found := device(ABB, number, 0x13)) is not None
    )
