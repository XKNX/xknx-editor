"""ABB light controllers: LR/S 2.16.1 and LR/S 4.16.1 (1-10 V) and the light controller part
of DLR/S 8.16.1M and DLR/A 4.8.1.1 (their DALI part is :class:`~.dali.DlrxDevice`).

Every request is a property of an output: element output + 1 of the output object (switch,
dimming, brightness, sensors, function), of the object of the output's function (staircase,
slave, light control: on or off) and of the light control object (calibration, setpoints).
Levels are shown and entered in percent.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.dali import (
    GROUP_COUNT,
    DlrxDevice,
    from_percent,
    number_of,
    to_percent,
)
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
    Report,
    Row,
    Table,
    Value,
    Values,
)

OUTPUT_OBJECT = 6
STAIRCASE_OBJECT = 7
SLAVE_OBJECT = 8
CONTROL_OBJECT = 9

_ENABLE = 20
_SWITCH = 212
_RELATIVE_DIMMING = 213
_BRIGHTNESS = 214
_SENSOR = 216
_FUNCTION = 217
_CURRENT_SETPOINT = 220
_SETPOINT = 221
_CALCULATED_SETPOINT = 222
_DAYLIGHT_FACTOR = 225
_ARTIFICIAL_LIGHT_CALIBRATION = 226
_DAYLIGHT_CALIBRATION = 227
_CALIBRATION = 228
# Setpoints are two bytes per element: the value and a second byte.
_SETPOINT_SIZE = 2

JUST_DIMMER, LIGHT_CONTROLLER, SLAVE, STAIRCASE = range(4)
FUNCTION_OBJECTS = {
    LIGHT_CONTROLLER: CONTROL_OBJECT,
    SLAVE: SLAVE_OBJECT,
    STAIRCASE: STAIRCASE_OBJECT,
}
_CALIBRATION_ENABLED = 1
_NOT_AVAILABLE = 255

FUNCTIONS = {
    JUST_DIMMER: Label("Switch/dim actuator"),
    LIGHT_CONTROLLER: Label("Light controller"),
    SLAVE: Label("Slave mode"),
    STAIRCASE: Label("Staircase lighting"),
}
ACTIVE, INACTIVE = Label("Active"), Label("Inactive")
ON, OFF = Label("On"), Label("Off")
ENABLED, DISABLED, NOT_AVAILABLE = (
    Label("Enabled"),
    Label("Disabled"),
    Label("Not available"),
)

_DIMMING_STEPS = (
    Choice(9, "Up 100 %"),
    Choice(10, "Up 50 %"),
    Choice(11, "Up 25 %"),
    Choice(12, "Up 12 %"),
    Choice(13, "Up 6 %"),
    Choice(14, "Up 3 %"),
    Choice(15, "Up 1 %"),
    Choice(8, "Stop up"),
    Choice(0, "Stop down"),
    Choice(7, "Down 1 %"),
    Choice(6, "Down 3 %"),
    Choice(5, "Down 6 %"),
    Choice(4, "Down 12 %"),
    Choice(3, "Down 25 %"),
    Choice(2, "Down 50 %"),
    Choice(1, "Down 100 %"),
)
_OUTPUT_LETTERS = ("A", "B", "C", "D")
_OUTPUT_CHOICES = (
    Choice(0, "Output A"),
    Choice(1, "Output B"),
    Choice(2, "Output C"),
    Choice(3, "Output D"),
)
_GROUP_CHOICES = tuple(Choice(n, f"Group {n + 1}") for n in range(GROUP_COUNT))


def _percent_param(key: str, label: str, default: int = 0) -> Param:
    return Param(key, label, maximum=100, default=default, unit="%")


_SWITCH_ON = Action("switch_on", "Switch On")
_SWITCH_OFF = Action("switch_off", "Switch Off")
_ACTIVATE = Action("activate_function", "Activate Function")
_DEACTIVATE = Action("deactivate_function", "Deactivate Function")
_BRIGHTNESS_EDIT = _percent_param("brightness", "Brightness")
_OUTPUT_ACTIONS = (
    _SWITCH_ON,
    _SWITCH_OFF,
    Action(
        "set_brightness",
        "Set Brightness",
        (_percent_param("brightness", "Brightness", 50),),
    ),
    Action(
        "dim",
        "Start Dimming",
        (
            Param(
                "step", "Relative Dimming", "choice", choices=_DIMMING_STEPS, default=9
            ),
        ),
    ),
    _ACTIVATE,
    _DEACTIVATE,
    Action("enable_calibration", "Enable Calibration"),
    Action("disable_calibration", "Disable Calibration"),
    Action(
        "artificial_light_calibration",
        "Start Artificial Light Calibration",
        confirm=(
            "The output is calibrated for artificial light, which replaces the stored "
            "calibration. Continue?"
        ),
    ),
    Action(
        "daylight_calibration",
        "Start Daylight Calibration",
        confirm=(
            "The output is calibrated for daylight, which replaces the stored "
            "calibration. Continue?"
        ),
    ),
    Action(
        "write_setpoint", "Write Setpoint", (_percent_param("setpoint", "Setpoint"),)
    ),
    Action(
        "write_daylight_factor",
        "Write Daylight Compensation Factor",
        (_percent_param("factor", "Daylight Compensation Factor"),),
    ),
)
_OUTPUT_BLOCKS = (
    Values("switching", "Switching", (Field("status", "Status"),)),
    Values("brightness", "Brightness", (Field("level", "Current Level", "%"),)),
    Values(
        "function",
        "Additional Function",
        (Field("function", "Function"), Field("status", "Status")),
    ),
    Values(
        "calibration",
        "Calibration of Light Control",
        (Field("calibration", "Calibration"),),
    ),
    Values(
        "controller",
        "Light Controller Parameters",
        (
            Field("setpoint", "Setpoint", "%"),
            Field("calculated_setpoint", "Calculated Setpoint", "%"),
            Field("current_level", "Current Level", "%"),
            Field("daylight_factor", "Daylight Compensation Factor", "%"),
        ),
    ),
    Table("sensors", "Sensors", (Column("value", "Value", "%"),)),
)

OutputNames = Callable[[], Awaitable[Mapping[int, str]]]


@dataclass(frozen=True)
class Profile:
    """The outputs and light sensors of a light controller and what its overview shows."""

    outputs: int
    sensors: int
    # The overview shows the state of each output's function and can switch it.
    function_status: bool
    toggle_function: bool
    # The overview shows the state of the staircase function of every output.
    staircase: bool
    # The outputs are DALI groups.
    groups: bool


async def _read(
    bus: Bus,
    object_index: int,
    property_id: int,
    *,
    count: int = 1,
    start: int = 1,
    size: int = 1,
) -> bytes | None:
    """``count`` elements of ``size`` bytes from ``start``; None for a property the device
    does not have."""
    data = await bus.read(object_index, property_id, count=count, start=start)
    if not data:
        return None
    if len(data) != count * size:
        raise IbusError(
            f"Object {object_index}, property {property_id}: the device answered "
            f"{len(data)} bytes instead of {count * size}"
        )
    return data


def _level(data: bytes | None, index: int = 0) -> int | None:
    return None if data is None or index >= len(data) else to_percent(data[index])


def _staircase_state(value: int) -> Label | None:
    return {0: INACTIVE, 1: ACTIVE}.get(value)


def _calibration_state(data: bytes | None) -> Label | None:
    if data is None:
        return None
    if data[0] == _NOT_AVAILABLE:
        return NOT_AVAILABLE
    return ENABLED if data[0] == _CALIBRATION_ENABLED else DISABLED


class Controller:
    """The light controller pages of a device: an overview of all outputs and one output at
    a time."""

    def __init__(self, profile: Profile) -> None:
        self.profile = profile
        p = profile
        choices = _GROUP_CHOICES if p.groups else _OUTPUT_CHOICES
        self.item = Param("output", "Output", "choice", choices=choices[: p.outputs])
        columns = [Column("function", "Function")]
        if p.function_status:
            columns.append(Column("status", "Status"))
        if p.staircase:
            columns.append(Column("staircase", "Staircase"))
        columns += [
            Column("brightness", "Brightness", "%", edit=_BRIGHTNESS_EDIT),
            Column("switch", "Switch"),
            Column("sensor", "Sensor", "%"),
        ]
        actions = [_SWITCH_ON, _SWITCH_OFF]
        if p.toggle_function:
            actions += [_ACTIVATE, _DEACTIVATE]
        overview = Page(
            "all",
            "All Outputs",
            (
                Table(
                    "outputs",
                    "Outputs",
                    tuple(columns),
                    tuple(actions),
                    Action("set_brightness", "Write Brightness"),
                ),
            ),
        )
        self.pages = (
            overview,
            Page("output", "Output", _OUTPUT_BLOCKS, _OUTPUT_ACTIONS, self.item),
        )

    def owns(self, page: str) -> bool:
        return any(found.key == page for found in self.pages)

    def _page(self, key: str) -> Page:
        for page in self.pages:
            if page.key == key:
                return page
        raise ValueError(f"Unknown page {key}")

    def _output(self, page: Page, item: ParamValue | None) -> int | None:
        """The output of the page about one output; None for the overview."""
        if page.item is None:
            if item is not None:
                raise ValueError(f"{page.key} is not about one output")
            return None
        return int(self.item.check(self.item.default if item is None else item))

    # Reading.

    async def functions(self, bus: Bus) -> bytes:
        """The function of every output."""
        data = await _read(bus, OUTPUT_OBJECT, _FUNCTION, count=self.profile.outputs)
        if data is None:
            raise IbusError("The device reports no functions of its outputs")
        return data

    async def function_status(
        self, bus: Bus, output: int, function: int
    ) -> Label | None:
        """Whether the function of ``output`` is on; None for an output without one."""
        target = FUNCTION_OBJECTS.get(function)
        if target is None:
            return None
        data = await _read(bus, target, _ENABLE, start=output + 1)
        if data is None:
            return None
        return ACTIVE if data[0] else INACTIVE

    async def read(
        self, bus: Bus, page: str, item: ParamValue | None, names: OutputNames
    ) -> PageState:
        output = self._output(self._page(page), item)
        if output is None:
            return await self.read_all(bus, names)
        return await self.read_output(bus, output)

    async def read_all(self, bus: Bus, names: OutputNames) -> PageState:
        p = self.profile
        functions = await self.functions(bus)
        brightness = await _read(bus, OUTPUT_OBJECT, _BRIGHTNESS, count=p.outputs)
        sensors = await _read(bus, OUTPUT_OBJECT, _SENSOR, count=p.sensors)
        staircase = (
            await _read(bus, STAIRCASE_OBJECT, _ENABLE, count=p.outputs)
            if p.staircase
            else None
        )
        named = await names()
        rows: list[Row] = []
        for output, function in enumerate(functions):
            cells: dict[str, Value] = {"function": FUNCTIONS.get(function)}
            if p.function_status:
                cells["status"] = await self.function_status(bus, output, function)
            if p.staircase:
                cells["staircase"] = (
                    None if staircase is None else _staircase_state(staircase[output])
                )
            level = None if brightness is None else brightness[output]
            cells["brightness"] = None if level is None else to_percent(level)
            # The switch state follows the brightness.
            cells["switch"] = None if level is None else (ON if level else OFF)
            cells["sensor"] = _level(sensors, output)
            rows.append(Row(str(output), named.get(output) or self.name(output), cells))
        return PageState(rows={"outputs": rows})

    def name(self, output: int) -> str:
        return f"G{output + 1}" if self.profile.groups else _OUTPUT_LETTERS[output]

    async def read_output(self, bus: Bus, output: int) -> PageState:
        p = self.profile
        function = (await self.functions(bus))[output]
        switch = await _read(bus, OUTPUT_OBJECT, _SWITCH, count=p.outputs)
        brightness = await _read(bus, OUTPUT_OBJECT, _BRIGHTNESS, count=p.outputs)
        sensors = await _read(bus, OUTPUT_OBJECT, _SENSOR, count=p.sensors)
        status = await self.function_status(bus, output, function)
        start = output + 1
        setpoint = await _read(
            bus, CONTROL_OBJECT, _SETPOINT, start=start, size=_SETPOINT_SIZE
        )
        current = await _read(
            bus, CONTROL_OBJECT, _CURRENT_SETPOINT, start=start, size=_SETPOINT_SIZE
        )
        calculated = await _read(bus, CONTROL_OBJECT, _CALCULATED_SETPOINT, start=start)
        factor = await _read(bus, CONTROL_OBJECT, _DAYLIGHT_FACTOR, start=start)
        calibration = await _read(bus, CONTROL_OBJECT, _CALIBRATION, start=start)
        return PageState(
            values={
                "switching": {
                    "status": None
                    if switch is None
                    else (ON if switch[output] else OFF)
                },
                "brightness": {"level": _level(brightness, output)},
                "function": {"function": FUNCTIONS.get(function), "status": status},
                "calibration": {"calibration": _calibration_state(calibration)},
                "controller": {
                    "setpoint": _level(setpoint),
                    "calculated_setpoint": _level(calculated),
                    "current_level": _level(current),
                    "daylight_factor": _level(factor),
                },
            },
            rows={
                "sensors": [
                    Row(str(sensor), sensor + 1, {"value": _level(sensors, sensor)})
                    for sensor in range(p.sensors)
                ]
            },
        )

    # Actions.

    async def run(
        self,
        bus: Bus,
        page: str,
        action: str,
        args: Mapping[str, ParamValue],
        *,
        row: str | None,
        edits: Edits,
        item: ParamValue | None,
    ) -> None:
        found = self._page(page)
        target, table = found.action(action)
        checked = target.check(args)
        output = self._output(found, item)
        applies = table is not None and target is table.apply
        if row is not None and (table is None or applies):
            raise ValueError(f"{action} does not run on a row")
        if edits and not applies:
            raise ValueError(f"{action} does not write changed cells")
        if applies:
            await self._write_brightness(bus, self._brightness_edits(edits))
            return
        if output is None:
            output = number_of(row, self.profile.outputs, "output")
        await self._run(bus, action, output, checked)

    def _brightness_edits(self, edits: Edits) -> dict[int, int]:
        levels: dict[int, int] = {}
        for key, cells in edits.items():
            output = number_of(key, self.profile.outputs, "output")
            for column, value in cells.items():
                if column != "brightness":
                    raise ValueError(f"{column} of outputs cannot be changed")
                levels[output] = int(_BRIGHTNESS_EDIT.check(value))
        if not levels:
            raise ValueError("No brightness given")
        return dict(sorted(levels.items()))

    async def _write_brightness(self, bus: Bus, levels: Mapping[int, int]) -> None:
        for output, percent in levels.items():
            await _write(bus, OUTPUT_OBJECT, _BRIGHTNESS, output, from_percent(percent))

    async def _run(
        self, bus: Bus, action: str, output: int, args: Mapping[str, ParamValue]
    ) -> None:
        if action in ("switch_on", "switch_off"):
            await _write(
                bus, OUTPUT_OBJECT, _SWITCH, output, int(action == "switch_on")
            )
        elif action == "set_brightness":
            await self._write_brightness(bus, {output: int(args["brightness"])})
        elif action == "dim":
            await _write(
                bus, OUTPUT_OBJECT, _RELATIVE_DIMMING, output, int(args["step"])
            )
        elif action in ("activate_function", "deactivate_function"):
            target = await self._function_object(bus, output)
            await _write(
                bus, target, _ENABLE, output, int(action == "activate_function")
            )
        elif action in ("enable_calibration", "disable_calibration"):
            enable = action == "enable_calibration"
            if await self._calibration_enabled(bus, output) is enable:
                raise IbusError(
                    "The calibration is enabled already"
                    if enable
                    else "The calibration is not enabled"
                )
            await _write(bus, CONTROL_OBJECT, _CALIBRATION, output, int(enable))
        elif action in ("artificial_light_calibration", "daylight_calibration"):
            if not await self._calibration_enabled(bus, output):
                raise IbusError("Enable the calibration first")
            await _write(
                bus,
                CONTROL_OBJECT,
                _ARTIFICIAL_LIGHT_CALIBRATION
                if action == "artificial_light_calibration"
                else _DAYLIGHT_CALIBRATION,
                output,
                1,
            )
        elif action == "write_setpoint":
            await self._refuse_without_controller(bus, output)
            await bus.write(
                CONTROL_OBJECT,
                _SETPOINT,
                bytes((from_percent(int(args["setpoint"])), 0)),
                start=output + 1,
                count=1,
            )
        elif action == "write_daylight_factor":
            await self._refuse_without_controller(bus, output)
            await _write(
                bus,
                CONTROL_OBJECT,
                _DAYLIGHT_FACTOR,
                output,
                from_percent(int(args["factor"])),
            )
        else:
            raise ValueError(f"Unknown action {action}")

    async def _function_object(self, bus: Bus, output: int) -> int:
        function = (await self.functions(bus))[output]
        if function == JUST_DIMMER:
            raise IbusError("The output has no function to switch")
        target = FUNCTION_OBJECTS.get(function)
        if target is None:
            raise IbusError(f"The device reports the unknown function {function}")
        return target

    async def _refuse_without_controller(self, bus: Bus, output: int) -> None:
        if (await self.functions(bus))[output] != LIGHT_CONTROLLER:
            raise IbusError("The output does not work as a light controller")

    async def _calibration_enabled(self, bus: Bus, output: int) -> bool:
        data = await _read(bus, CONTROL_OBJECT, _CALIBRATION, start=output + 1)
        if data is None:
            raise IbusError("The device reports no calibration state")
        if data[0] == _NOT_AVAILABLE:
            raise IbusError("The output has no light calibration")
        return data[0] == _CALIBRATION_ENABLED


async def _write(
    bus: Bus, object_index: int, property_id: int, output: int, value: int
) -> None:
    await bus.write(object_index, property_id, bytes((value,)), start=output + 1)


async def _no_names() -> Mapping[int, str]:
    return {}


class LightController(Device):
    """An LR/S 1-10 V light controller."""

    def __init__(self, product: Product, version: int, profile: Profile) -> None:
        super().__init__(product, version)
        self.controller = Controller(profile)

    def pages(self) -> tuple[Page, ...]:
        return self.controller.pages

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.check_channel(channel)
        return await self.controller.read(bus, page, item, _no_names)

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
        self.check_channel(channel)
        await self.controller.run(
            bus, page, action, args, row=row, edits=edits or {}, item=item
        )
        return None


class DaliLightController(DlrxDevice):
    """A DLR/S 8.16.1M or DLR/A 4.8.1.1: the DALI pages and one light controller output per
    DALI group, named as the group."""

    def __init__(self, product: Product, version: int, profile: Profile) -> None:
        self.controller = Controller(profile)
        super().__init__(product, version, groups=profile.outputs)

    def pages(self) -> tuple[Page, ...]:
        return (*super().pages(), *self.controller.pages)

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        if not self.controller.owns(page):
            return await super().read(bus, page, channel, item=item)
        gateway = self.gateway(bus, channel)

        async def names() -> Mapping[int, str]:
            return await self.group_names(gateway, range(self.features.groups))

        return await self.controller.read(bus, page, item, names)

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
    ) -> PageState | Report | None:
        if not self.controller.owns(page):
            return await super().run(
                bus, page, action, channel, args, row=row, edits=edits, item=item
            )
        self.check_channel(channel)
        await self.controller.run(
            bus, page, action, args, row=row, edits=edits or {}, item=item
        )
        return None


_LRS = {
    0xA049: (Product("LR/S 2.16.1"), 2),
    0xA050: (Product("LR/S 4.16.1"), 4),
}
_DLRX = {
    0xA058: (Product("DLR/S 8.16.1M"), 16, 8, False),
    0xA071: (Product("DLR/A 4.8.1.1"), 8, 4, True),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The light controllers of ABB and Busch-Jaeger."""
    if manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    if number in _LRS:
        product, outputs = _LRS[number]
        return LightController(
            product,
            version,
            Profile(
                outputs=outputs,
                sensors=outputs,
                function_status=True,
                toggle_function=True,
                staircase=False,
                groups=False,
            ),
        )
    if number in _DLRX:
        product, outputs, sensors, function_status = _DLRX[number]
        return DaliLightController(
            product,
            version,
            Profile(
                outputs=outputs,
                sensors=sensors,
                function_status=function_status,
                toggle_function=False,
                staircase=True,
                groups=True,
            ),
        )
    return None


def examples() -> tuple[Device, ...]:
    """A device of each product, for the labels and the tests."""
    versions = {0xA049: 0x12, 0xA050: 0x12, 0xA058: 0x14, 0xA071: 0x14}
    return tuple(
        found
        for number, version in versions.items()
        if (found := device(ABB, number, version)) is not None
    )
