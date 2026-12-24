"""ABB's SA/S switch actuators, SAH/S switch/shutter actuators and SA/S x.16.6.2 energy
actuators: device status, logic, the outputs and the energy measurement.

The pages need the device descriptions of ABB's i-bus Tool (``Extension.Sahs.dll``), which
:func:`xknxeditor.vendor.ibus._epos.load_descriptions` reads.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus._epos import (
    DISABLED,
    NONE,
    OFF,
    ON,
    Epos,
    EposDevice,
    Logic,
    bit,
    compressed_energy,
    float32,
    from_percent,
    logic_page,
    packed_date,
    percent,
    row_number,
    thresholds,
    uint,
)
from xknxeditor.vendor.ibus._epos import LABELS as LABELS
from xknxeditor.vendor.ibus.model import (
    STORE_SCENE_CONFIRM,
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

FAMILY = "Extension.Sahs"
DESCRIPTIONS_NEEDED = Label(
    "The device descriptions from Extension.Sahs.dll of ABB's i-bus Tool are needed"
)

_SWITCH, _SHUTTER, _ENERGY, _GROUP = 0xE001, 0xE005, 0xE017, 0xE019
_DEVICE = 1
_LOGIC_COUNT = 24
_GROUP_COUNT = 4
_FIRST_GROUP = 3
_FULL = 1020

SWITCH_OUTPUT = Label("Switch actuator")
SHUTTER_OUTPUT = Label("Shutter actuator")
DEACTIVATED = Label("Deactivated")
ACTIVE, WARNING, INACTIVE = Label("Active"), Label("Warning"), Label("Inactive")
NOT_SWITCH = Label("The output is no switch output")
NOT_SHUTTER = Label("The output is no shutter output")
NO_ENERGY = Label("The output measures no energy")
NO_GROUP = Label("The group monitors no energy")
TIME_FUNCTIONS = {
    0: NONE,
    1: Label("Staircase lighting"),
    2: Label("Switching delay"),
    3: Label("Flashing"),
}
CONTACTS = {0: Label("Normally closed"), 1: Label("Normally open")}
OPERATING_MODES = {
    0: Label("With slat adjustment"),
    1: Label("Without slat adjustment"),
}
LONG_PERIOD = Label("More than 45 days")
THRESHOLD_NAMES = (
    Label("Overload"),
    Label("In operation"),
    Label("Underload"),
    Label("Standby"),
)


@dataclass(frozen=True)
class Range:
    """Where a product range keeps its channels (outputs ``first_output + step * k``)."""

    key: str
    security: int
    logic: int
    switch_template: int
    shutter_template: int
    energy_template: int
    first_output: int
    step: int

    @property
    def shutters(self) -> bool:
        return self.shutter_template != 0

    @property
    def energy(self) -> bool:
        return self.energy_template != 0

    def output(self, index: int) -> int:
        return self.first_output + self.step * index


RANGES = {
    "S": Range("S", 2, 3, 27, 0, 0, 28, 1),
    "H": Range("H", 3, 4, 28, 29, 0, 30, 1),
    "P": Range("P", 2, 7, 31, 0, 32, 33, 2),
}


def _products() -> dict[int, tuple[str, int, str]]:
    products: dict[int, tuple[str, int, str]] = {}
    names = [
        (f"SAH/S {outputs}.{current}.7.1", outputs, "H")
        for current in (6, 10, 16)
        for outputs in (8, 16, 24)
    ]
    names += [
        (f"SA/S {outputs}.{current}.2.2", outputs, "S")
        for current in (6, 10, 16)
        for outputs in (2, 4, 8, 12)
    ]
    names += [(f"SA/S {outputs}.16.5.2", outputs, "S") for outputs in (2, 4, 8, 12)]
    names += [(f"SA/S {outputs}.16.6.2", outputs, "P") for outputs in (2, 4, 8, 12)]
    for number, product in enumerate(names, 0xA0C9):
        products[number] = product
    return products


PRODUCTS = _products()
_MINIMUM_VERSION = 0x12


class _Alarm(NamedTuple):
    label: Label
    handle: str
    state: int
    parameter: str


_SAFETY_ALARMS = {
    "safety_1": _Alarm(
        Label("Safety priority 1"), "SECURITY_1", 3, "SECURITY_ACTIVATED_1"
    ),
    "safety_2": _Alarm(
        Label("Safety priority 2"), "SECURITY_2", 4, "SECURITY_ACTIVATED_2"
    ),
    "safety_3": _Alarm(
        Label("Safety priority 3"), "SECURITY_3", 5, "SECURITY_ACTIVATED_3"
    ),
}
_WEATHER_ALARMS = {
    "wind_1": _Alarm(Label("Wind alarm 1"), "WINDALARM_1", 6, "WIND_ACTIVATED_1"),
    "wind_2": _Alarm(Label("Wind alarm 2"), "WINDALARM_2", 7, "WIND_ACTIVATED_2"),
    "wind_3": _Alarm(Label("Wind alarm 3"), "WINDALARM_3", 8, "WIND_ACTIVATED_3"),
    "rain": _Alarm(Label("Rain alarm"), "RAINALARM", 9, "RAIN_ACTIVATED"),
    "frost": _Alarm(Label("Frost alarm"), "FROSTALARM", 10, "FROST_ACTIVATED"),
}
_SECURITY_IN, _SECURITY = "AL_SAHSECURITY_", "PID_SAHSECURITY_"

# The bits of the switch priorities set by the bus and by the tool.
_SWITCH_PRIORITIES = {
    "blocked": (14, 9),
    "forced": (17, 12),
    "safety_1": (18, 13),
    "safety_2": (16, 11),
    "safety_3": (15, 10),
}
# The bits of forced operation and block in the masks of a shutter, by priority order.
_SHUTTER_PRIORITIES = {0: (2, 1), 1: (1, 2), 2: (2, 0), 3: (1, 0), 4: (0, 2), 5: (0, 1)}

_SW_IN, _SW = "AL_SAHSWITCH_CHANNEL_", "PID_SAHSWITCH_CHANNEL_"
_SH_IN, _SH = "AL_SAHSHUTTER_CHANNEL_", "PID_SAHSHUTTER_CHANNEL_"
_EM_IN, _EM = "AL_ENERGY_MEASUREMENT_", "PID_ENERGY_MEASUREMENT_"
_GM_IN, _GM = "AL_GROUP_MONITORING_", "PID_GROUP_MONITORING_"
_DEVICE_IN = "AL_SAHDEVICE_"

_SWITCH_SETTINGS = {
    "OUTPUT_BEHAVIOUR": "USE_TEMPLATE",
    "TIME_FUNCTION": "",
    "LOGIC_IF_ACTIV": "",
    "SECURITY_ACTIVE": "",
    "SCENES_ACTIVATED": "",
    "LOAD_SHEDDING": "",
    "ENABLE_FORCED_OPERATION": "USE_TEMPLATE_1",
    "ACTION_BLOCKING": "USE_TEMPLATE_1",
    "CHANGE_STAIRCASE_TIME_IBUS": "USE_TEMPLATE_3",
    "DISABLE_STAIRCASE_FUNCTION": "USE_TEMPLATE_3",
    "BLINKING_ACTIV": "USE_TEMPLATE_4",
    "CHANGE_VIA_IBUS": "USE_TEMPLATE_LS",
}
_SHUTTER_SETTINGS = {
    "OPERATION_MODE": "",
    "WEATHER_ALARM_ACTIVE": "",
    "SUN_PROTECTION_ACTIVE": "",
    "SCENES_ACTIVATED": "",
    "LOGIC_IF_ACTIV": "",
    "PRIO_ORDER": "USE_TEMPLATE_3",
    "ENABLE_FORCED_OP": "USE_TEMPLATE_3",
    "POS_BLOCKING": "USE_TEMPLATE_3",
    "ENABLE_WIND_1": "USE_TEMPLATE_3",
    "ENABLE_WIND_2": "USE_TEMPLATE_3",
    "ENABLE_WIND_3": "USE_TEMPLATE_3",
}
_ENERGY_SETTINGS = {
    "ENERGY_CONSUMPTION": "",
    "INTERMEDIATE_METERS": "USE_TEMPLATE_2",
    "MONITOR_LOAD_STATUS": "USE_TEMPLATE_3",
    "MONITORING_OPTION": "USE_TEMPLATE_3",
    "MEASUREMENT_UNIT_1": "USE_TEMPLATE_3",
    "CHANGE_VIA_IBUS": "USE_TEMPLATE_3",
    "CHANGE_VIA_IBUS_1": "USE_TEMPLATE_3",
    "CONTACT_SUPERVISON": "USE_TEMPLATE_4",
}
_GROUP_SETTINGS = (
    "ENABLE_ENERGY_CONSUMPTION",
    "MONITOR_LOAD_STATUS",
    "MONITORING_OPTION",
    "MEASUREMENT_UNIT_1",
    "CHANGE_VIA_IBUS",
)
_SCENES = 16


def _scene_settings(flag: str) -> dict[str, str]:
    return {
        f"{kind}_{n}": flag
        for n in range(1, _SCENES + 1)
        for kind in ("ASSIGN_SCENE_NO", "SCENE_DELAY")
    }


_MISSING = {_SWITCH: NOT_SWITCH, _SHUTTER: NOT_SHUTTER, _ENERGY: NO_ENERGY}
_POWER = 1
_UNITS = {0: "mA", 1: "W"}
# The range of a threshold of an output and of a group, in mA or W.
_THRESHOLD_RANGES = {
    (False, 0): (20, 20000),
    (False, 1): (10, 4600),
    (True, 0): (20, 240000),
    (True, 1): (10, 55200),
}
_THRESHOLD_INPUTS = ("MAXIMUM", "OVERLOAD", "IN_OPERATION", "STAND_BY")
# The thresholds each monitoring option uses.
_MONITORED = {1: (1, 2, 3, 4), 2: (1,), 3: (2, 3), 4: (4,)}


def alarm_status(value: int) -> Label:
    """A safety or weather alarm: active, set by the tool (warning) or inactive."""
    if bit(value, 0):
        return ACTIVE
    return WARNING if bit(value, 4) else INACTIVE


def switch_priority(field: int) -> Label:
    """The summary of the priority bit field of a switch output."""
    if any(bit(field, n) for n in range(14, 20)):
        return ACTIVE
    lower = range(6, 14) if bit(field, 5) else range(1, 5)
    return WARNING if any(bit(field, n) for n in lower) else INACTIVE


def _status_of(knx: bool, tool: bool) -> Label:
    return ACTIVE if knx else WARNING if tool else INACTIVE


def shutter_priorities(knx: int, tool: int, order: int) -> tuple[Label, Label]:
    """Forced operation and block of a shutter from its two masks."""
    forced, block = _SHUTTER_PRIORITIES.get(order, (2, 1))
    return (
        _status_of(bit(knx, forced), bit(tool, forced)),
        _status_of(bit(knx, block), bit(tool, block)),
    )


def history(values: Sequence[bytes]) -> list[float]:
    """The energy of the last seven days in kWh, newest first, from the seven day values
    and the index of the newest."""
    index = values[7][0]
    if index > 6:
        return []
    return [compressed_energy(uint(values[(index - k) % 7])) for k in range(7)]


def periods(values: Sequence[bytes]) -> list[dict[str, Value]]:
    """The three periods of the intermediate meter, newest first."""
    index = values[9][0]
    if index > 2:
        return []
    found: list[dict[str, Value]] = []
    for k in range(3):
        n = (index - k) % 3
        energy, minutes, start = values[3 * n : 3 * n + 3]
        if not any(energy + minutes + start):
            continue
        found.append(
            {
                "energy": compressed_energy(uint(energy)),
                "duration": LONG_PERIOD if uint(minutes) == 0xFFFF else uint(minutes),
                "start": packed_date(start),
            }
        )
    return found


@dataclass(frozen=True)
class _Output:
    index: int
    channel: int
    function: int
    name: str


def _on(data: bytes) -> Label:
    return ON if data[-1] == 1 else OFF


_SCENE = Param("scene", "Scene", minimum=1, maximum=64, default=1)
_PERCENT = Param("position", "Position", "float", maximum=100, unit="%")
_STAGE = Param("stage", "Stage", maximum=15)
_REVOKE = Action("revoke", "Revoke Changes", confirm="Do you want to revoke changes?")
_RESET = Action(
    "reset_total_meter",
    "Reset Total Meter",
    confirm="Are you sure you want to reset total meter?",
)


def _scene_actions() -> tuple[Action, ...]:
    return (
        Action("recall_scene", "Recall Scene", (_SCENE,)),
        Action("store_scene", "Store Scene", (_SCENE,), confirm=STORE_SCENE_CONFIRM),
    )


def _alarm_table(key: str, title: str) -> Table:
    return Table(
        key,
        title,
        (Column("status", "Status"),),
        (
            Action("activate_alarm", "Activate"),
            Action("deactivate_alarm", "Deactivate"),
        ),
    )


def _status_page(shutters: bool) -> Page:
    columns = [
        Column("application", "Application"),
        Column("switching", "Switching Status"),
    ]
    actions = [Action("switch_on", "Switch On"), Action("switch_off", "Switch Off")]
    central = [
        Action("all_on", "Switch All On"),
        Action("all_off", "Switch All Off"),
        Action("set_load_shedding", "Set Load Shedding Stage", (_STAGE,)),
        *_scene_actions(),
    ]
    if shutters:
        columns += [
            Column("height", "Height", "%"),
            Column("slat", "Slat", "%"),
            Column("moving", "Moving"),
        ]
        actions += [Action("move_up", "Move Up"), Action("move_down", "Move Down")]
        central += [
            Action("all_up", "Move All Up"),
            Action("all_down", "Move All Down"),
            Action("stop_all", "Stop All"),
            Action("move_all_height", "Move All to Height", (_PERCENT,)),
            Action("move_all_slat", "Move All Slats to Position", (_PERCENT,)),
        ]
    columns.append(Column("priority", "Priority"))
    return Page(
        "status",
        "Device Status",
        (
            Table("outputs", "Outputs", tuple(columns), tuple(actions)),
            Values(
                "central", "Central", (Field("load_shedding", "Load Shedding Stage"),)
            ),
            _alarm_table("alarms", "Safety and Weather Alarms"),
        ),
        (*central, _REVOKE),
    )


_PRIORITY_COLUMNS = (
    Column("blocked", "Block"),
    Column("forced", "Forced Operation"),
    *(Column(f"safety_{n}", f"Safety Priority {n}") for n in (1, 2, 3)),
)


_SAFETY_FIELDS = tuple(Field(f"safety_{n}", f"Safety Priority {n}") for n in (1, 2, 3))
_WEATHER_FIELDS = (
    *(Field(f"wind_{n}", f"Wind Alarm {n}") for n in (1, 2, 3)),
    Field("rain", "Rain Alarm"),
    Field("frost", "Frost Alarm"),
)


def _details_page(shutters: bool) -> Page:
    columns = [
        Column("application", "Application"),
        Column("switching", "Switching Status"),
        Column("manual", "Manual Operation"),
        Column("time_function_blocked", "Time Function Blocked"),
        Column("load_shedding", "Load Shedding Stage"),
        *_PRIORITY_COLUMNS,
    ]
    fields = list(_SAFETY_FIELDS)
    if shutters:
        columns += [
            Column("height", "Height", "%"),
            Column("slat", "Slat", "%"),
            Column("automatic", "Automatic Sun Protection"),
            Column("sun", "Sun"),
            Column("automatic_blocked", "Automatic Control Blocked"),
            Column("direct_blocked", "Direct Control Blocked"),
        ]
        fields += _WEATHER_FIELDS
    fields.append(Field("load_shedding", "Central Load Shedding Stage"))
    return Page(
        "details",
        "Device Status Details",
        (
            Table("outputs", "Outputs", tuple(columns)),
            Values("device", "Device", tuple(fields)),
        ),
    )


def _scene_table(shutter: bool) -> Table:
    columns = [Column("number", "Scene Number")]
    if shutter:
        columns += [Column("height", "Height", "%"), Column("slat", "Slat", "%")]
    else:
        columns.append(Column("value", "Assigned Value"))
    columns.append(Column("delay", "Delay", "s"))
    return Table("scenes", "Scenes", tuple(columns))


_SWITCH_PAGE = Page(
    "switch",
    "Switch Actuator",
    (
        Values(
            "status",
            "Status",
            (
                Field("switching", "Switching Status"),
                Field("contact", "Contact Type"),
                Field("logic", "Logic Channel"),
                Field("manual", "Manual Operation"),
                Field("time_function", "Time Function"),
                Field("time_function_blocked", "Time Function Blocked"),
                Field("staircase_running", "Staircase Lighting Running"),
                Field("staircase_permanently_on", "Staircase Lighting Permanently On"),
                Field("staircase_time", "Staircase Time", "s"),
                Field("flashing", "Flashing"),
                Field("load_shedding", "Load Shedding Stage"),
                Field("central_load_shedding", "Central Load Shedding Stage"),
            ),
        ),
        Values(
            "priorities",
            "Priorities",
            tuple(Field(c.key, c.label) for c in _PRIORITY_COLUMNS),
        ),
        _scene_table(False),
    ),
    (
        Action("switch_on", "Switch On"),
        Action("switch_off", "Switch Off"),
        Action("block", "Block"),
        Action("unblock", "Unblock"),
        Action("activate_forced", "Activate Forced Operation"),
        Action("deactivate_forced", "Deactivate Forced Operation"),
        Action("forced_on", "Forced Operation On"),
        Action("forced_off", "Forced Operation Off"),
        Action("forced_release", "Release Forced Operation"),
        Action("block_time_function", "Block Time Function"),
        Action("release_time_function", "Release Time Function"),
        Action("block_staircase", "Block Staircase Lighting"),
        Action("release_staircase", "Release Staircase Lighting"),
        Action("staircase_permanently_on", "Staircase Lighting Permanently On"),
        Action("staircase_permanently_off", "End Staircase Lighting Permanently On"),
        Action(
            "set_staircase_time",
            "Set Staircase Time",
            (
                Param(
                    "seconds",
                    "Staircase Time",
                    minimum=1,
                    maximum=65535,
                    default=60,
                    unit="s",
                ),
            ),
        ),
        Action("start_flashing", "Start Flashing"),
        Action("stop_flashing", "Stop Flashing"),
        Action(
            "set_load_shedding_stage",
            "Set Load Shedding Stage",
            (Param("stage", "Stage", minimum=1, maximum=15, default=1),),
        ),
        *_scene_actions(),
    ),
)

_SHUTTER_PAGE = Page(
    "shutter",
    "Shutter Actuator",
    (
        Values(
            "status",
            "Status",
            (
                Field("mode", "Operating Mode"),
                Field("moving", "Moving"),
                Field("manual", "Manual Operation"),
                Field("height", "Height", "%"),
                Field("slat", "Slat", "%"),
                Field("upper_end", "Upper End Position"),
                Field("lower_end", "Lower End Position"),
                Field("position_valid", "Position Valid"),
                Field("slat_valid", "Slat Position Valid"),
                Field("limited", "Limited Travel Range"),
                Field("logic", "Logic Channel"),
            ),
        ),
        Values(
            "sun",
            "Automatic Sun Protection",
            (
                Field("automatic", "Automatic Sun Protection"),
                Field("automatic_blocked", "Automatic Control Blocked"),
                Field("direct_blocked", "Direct Control Blocked"),
                Field("sun", "Sun"),
                Field("sun_height", "Height for Sun", "%"),
                Field("sun_slat", "Slat for Sun", "%"),
            ),
        ),
        _alarm_table("weather", "Weather Alarms"),
        Values(
            "priorities",
            "Forced Operation and Block",
            (Field("forced", "Forced Operation"), Field("blocked", "Block")),
        ),
        _scene_table(True),
    ),
    (
        Action("move_up", "Move Up"),
        Action("move_down", "Move Down"),
        Action("step_up", "Step Up"),
        Action("step_down", "Step Down"),
        Action("stop", "Stop"),
        Action("move_to_height", "Move to Height", (_PERCENT,)),
        Action("move_to_slat", "Move to Slat Position", (_PERCENT,)),
        Action("reference_travel", "Reference Travel"),
        Action("limit_travel_on", "Activate Limited Travel Range"),
        Action("limit_travel_off", "Deactivate Limited Travel Range"),
        Action("activate_automatic", "Activate Automatic Sun Protection"),
        Action("deactivate_automatic", "Deactivate Automatic Sun Protection"),
        Action("block_automatic", "Block Automatic Control"),
        Action("release_automatic", "Release Automatic Control"),
        Action("block_direct", "Block Direct Control"),
        Action("release_direct", "Release Direct Control"),
        Action("sun_on", "Sun On"),
        Action("sun_off", "Sun Off"),
        Action("set_sun_height", "Set Height for Sun", (_PERCENT,)),
        Action("set_sun_slat", "Set Slat for Sun", (_PERCENT,)),
        Action("block", "Block"),
        Action("unblock", "Unblock"),
        Action("activate_forced", "Activate Forced Operation"),
        Action("deactivate_forced", "Deactivate Forced Operation"),
        Action("forced_on", "Forced Operation On"),
        Action("forced_off", "Forced Operation Off"),
        Action("forced_release", "Release Forced Operation"),
        *_scene_actions(),
    ),
)

_THRESHOLD_VALUE = Param("value", "Value", "float", maximum=240000)


def _energy_tables() -> tuple[Table, Table]:
    return (
        Table(
            "history",
            "Last Seven Days",
            (Column("energy", "Energy", "kWh"),),
        ),
        Table(
            "thresholds",
            "Load Monitoring",
            (
                Column("value", "Threshold", edit=_THRESHOLD_VALUE),
                Column("unit", "Unit"),
            ),
            apply=Action("set_thresholds", "Set Thresholds"),
        ),
    )


_METER_FIELDS = (
    Field("current", "Current", "mA"),
    Field("power", "Power", "W"),
    Field("today", "Energy Today", "kWh"),
    Field("total", "Total Energy", "kWh"),
    Field("since", "Total Energy Since"),
)

_ENERGY_PAGE = Page(
    "energy",
    "Energy Function",
    (
        Values(
            "meter",
            "Energy Meter",
            (
                *_METER_FIELDS,
                Field("voltage", "Voltage", "V"),
                Field("power_factor", "Power Factor"),
                Field("intermediate", "Intermediate Meter", "kWh"),
                Field("contact_open", "Contact Open and Current Flows"),
                Field("contact_closed", "Contact Closed and No Current Flows"),
            ),
        ),
        _energy_tables()[0],
        Table(
            "periods",
            "Intermediate Meter Periods",
            (
                Column("energy", "Energy", "kWh"),
                Column("duration", "Duration", "min"),
                Column("start", "Start"),
            ),
        ),
        _energy_tables()[1],
    ),
    (
        Action("switch_on", "Switch On"),
        Action("switch_off", "Switch Off"),
        Action("start_intermediate_meter", "Start Intermediate Meter"),
        Action("stop_intermediate_meter", "Stop Intermediate Meter"),
        _RESET,
        Action(
            "set_voltage",
            "Set Voltage",
            (
                Param(
                    "voltage",
                    "Voltage",
                    "float",
                    minimum=10,
                    maximum=264,
                    default=230,
                    unit="V",
                ),
            ),
        ),
        Action(
            "set_power_factor",
            "Set Power Factor",
            (
                Param(
                    "power_factor",
                    "Power Factor",
                    "float",
                    minimum=0.05,
                    maximum=1,
                    default=1,
                ),
            ),
        ),
        Action("acknowledge_contact", "Acknowledge Contact Supervision"),
    ),
)

_GROUPS_PAGE = Page(
    "groups",
    "Energy Groups",
    (
        Values("group", "Group", (Field("outputs", "Outputs"), *_METER_FIELDS)),
        *_energy_tables(),
    ),
    (_RESET,),
    item=Param("group", "Group", minimum=1, maximum=_GROUP_COUNT, default=1),
)

_ENERGY_OVERVIEW_PAGE = Page(
    "energy_overview",
    "Energy Overview",
    tuple(
        Table(
            key,
            title,
            (Column("total", "Total Energy", "kWh"), Column("power", "Power", "W")),
        )
        for key, title in (("outputs", "Outputs"), ("groups", "Groups"))
    ),
)


def _pages(layout: Range) -> tuple[Page, ...]:
    pages = [
        _status_page(layout.shutters),
        _details_page(layout.shutters),
        logic_page(_LOGIC_COUNT),
        _SWITCH_PAGE,
    ]
    if layout.shutters:
        pages.append(_SHUTTER_PAGE)
    if layout.energy:
        pages += [_ENERGY_OVERVIEW_PAGE, _ENERGY_PAGE, _GROUPS_PAGE]
    return tuple(pages)


class SahsDevice(EposDevice):
    """An SA/S or SAH/S actuator; the channels are its outputs."""

    family = FAMILY
    needed = DESCRIPTIONS_NEEDED

    def __init__(self, product: Product, version: int, layout: Range) -> None:
        super().__init__(product, version, f"{layout.key}_{len(product.channels)}_1_0")
        self.layout = layout
        self._pages = _pages(layout)
        self.logic = Logic(
            "SAHLOGIC", layout.logic, _LOGIC_COUNT, thresholds(wind=False)
        )

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    async def show(
        self, epos: Epos, page: str, channel: int, item: ParamValue | None
    ) -> PageState:
        if page == "logic":
            return await self.logic.read(epos, item)
        if page == "status":
            return await self._status(epos)
        if page == "details":
            return await self._details(epos)
        if page == "switch":
            return await self._switch(epos, self.layout.output(channel))
        if page == "shutter":
            return await self._shutter(epos, self.layout.output(channel))
        if page == "energy":
            return await self._energy(epos, self.layout.output(channel) + 1)
        if page == "groups":
            return await self._group(epos, _FIRST_GROUP + int(item or 1) - 1)
        return await self._energy_overview(epos)

    async def act(
        self,
        epos: Epos,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        row: str | None,
        edits: Edits,
        item: ParamValue | None,
    ) -> PageState | None:
        if page == "logic":
            await self.logic.run(epos, action, item, args)
        elif page == "status":
            await self._status_action(epos, action, args, row)
        elif page == "switch":
            await self._switch_action(epos, self.layout.output(channel), action, args)
        elif page == "shutter":
            await self._shutter_action(
                epos, self.layout.output(channel), action, args, row
            )
        elif page == "energy":
            return await self._energy_action(
                epos, self.layout.output(channel), action, args, edits
            )
        else:
            channel = _FIRST_GROUP + int(item or 1) - 1
            return await self._group_action(epos, channel, action, edits)
        return None

    async def _outputs(self, epos: Epos) -> list[_Output]:
        """The outputs; a shutter takes its output and the next one."""
        outputs: list[_Output] = []
        names = self.channels
        k = 0
        while k < len(names):
            channel = self.layout.output(k)
            function = await epos.function_id(channel)
            name = names[k]
            if function == _SHUTTER and k + 1 < len(names):
                name = f"{name}/{names[k + 1]}"
            outputs.append(_Output(k, channel, function, name))
            k += 2 if function == _SHUTTER else 1
        return outputs

    async def _alarms(self, epos: Epos) -> dict[str, _Alarm]:
        """The safety and weather alarms the parameters activate."""
        alarms = dict(_SAFETY_ALARMS)
        if self.layout.shutters:
            alarms |= _WEATHER_ALARMS
        active = await epos.parameters(
            self.layout.security, [_SECURITY + a.parameter for a in alarms.values()]
        )
        return {
            key: alarm
            for key, alarm in alarms.items()
            if active.get(_SECURITY + alarm.parameter) == 1
        }

    async def _security_states(self, epos: Epos) -> list[int]:
        """States 3 to 10 (or 5) of the security channel."""
        count = 8 if self.layout.shutters else 3
        return [
            uint(v) for v in await epos.states(self.layout.security, 3, [1] * count)
        ]

    async def _shutter_settings(self, epos: Epos, channel: int) -> dict[str, int]:
        return await epos.settings(
            channel, self.layout.shutter_template, _SH, _SHUTTER_SETTINGS
        )

    async def _shutter_rows(
        self, epos: Epos, channels: Sequence[int]
    ) -> dict[int, dict[str, Value]]:
        if not channels:
            return {}
        heights = await epos.channel_states(channels, 3, 2)
        slats = await epos.channel_states(channels, 4, 2)
        operation = await epos.channel_states(channels, 2)
        knx = await epos.channel_states(channels, 44)
        tool = await epos.channel_states(channels, 45)
        weather = [alarm_status(v) for v in (await self._security_states(epos))[3:]]
        rows: dict[int, dict[str, Value]] = {}
        for channel in channels:
            settings = await self._shutter_settings(epos, channel)
            forced, blocked = shutter_priorities(
                uint(knx[channel]), uint(tool[channel]), settings.get("PRIO_ORDER", 0)
            )
            if ACTIVE in weather:
                priority = ACTIVE
            elif settings.get("WEATHER_ALARM_ACTIVE") != 1:
                priority = INACTIVE
            elif ACTIVE in (forced, blocked):
                priority = ACTIVE
            elif WARNING in (*weather, forced, blocked):
                priority = WARNING
            else:
                priority = INACTIVE
            slat = uint(slats[channel])
            rows[channel] = {
                "height": percent(uint(heights[channel]), _FULL),
                "slat": percent(slat, _FULL)
                if settings.get("OPERATION_MODE") == 0
                else None,
                "moving": bool(operation[channel][0] & 0x03),
                "priority": priority,
                "manual": bit(operation[channel][0], 4),
                "forced": forced,
                "blocked": blocked,
            }
        return rows

    async def _status(self, epos: Epos) -> PageState:
        outputs = await self._outputs(epos)
        switches = [o.channel for o in outputs if o.function == _SWITCH]
        switching = await epos.channel_states(switches, 3)
        priorities = await epos.channel_states(switches, 12, 4)
        shutters = await self._shutter_rows(
            epos, [o.channel for o in outputs if o.function == _SHUTTER]
        )
        rows: list[Row] = []
        for output in outputs:
            cells: dict[str, Value] = {"application": DEACTIVATED}
            if output.function == _SWITCH:
                cells = {
                    "application": SWITCH_OUTPUT,
                    "switching": _on(switching[output.channel]),
                    "priority": switch_priority(uint(priorities[output.channel])),
                }
            elif output.function == _SHUTTER:
                shutter = shutters[output.channel]
                cells = {"application": SHUTTER_OUTPUT} | {
                    key: shutter[key]
                    for key in ("height", "slat", "moving", "priority")
                }
            rows.append(Row(str(output.index), output.name, cells))
        alarms = await self._alarms(epos)
        states = await self._security_states(epos)
        central = uint(await epos.state(_DEVICE, 2))
        return PageState(
            values={"central": {"load_shedding": central}},
            rows={
                "outputs": rows,
                "alarms": [
                    Row(
                        key,
                        alarm.label,
                        {"status": alarm_status(states[alarm.state - 3])},
                    )
                    for key, alarm in alarms.items()
                ],
            },
        )

    async def _details(self, epos: Epos) -> PageState:
        outputs = await self._outputs(epos)
        switches = [o.channel for o in outputs if o.function == _SWITCH]
        shutter_channels = [o.channel for o in outputs if o.function == _SHUTTER]
        switch_states = {
            index: await epos.channel_states(switches, index, size)
            for index, size in ((1, 1), (3, 1), (7, 1), (8, 1), (12, 4))
        }
        shutters = await self._shutter_rows(epos, shutter_channels)
        suns = await epos.channel_states(shutter_channels, 5)
        automatic = await epos.channel_states(shutter_channels, 2)
        rows: list[Row] = []
        for output in outputs:
            channel = output.channel
            cells: dict[str, Value] = {"application": DEACTIVATED}
            if output.function == _SWITCH:
                field = uint(switch_states[12][channel])
                cells = {
                    "application": SWITCH_OUTPUT,
                    "switching": _on(switch_states[3][channel]),
                    "manual": bit(switch_states[1][channel][0], 4),
                    "time_function_blocked": switch_states[7][channel][0] == 1,
                    "load_shedding": switch_states[8][channel][0] >> 4,
                }
                for key, (knx, tool) in _SWITCH_PRIORITIES.items():
                    cells[key] = _status_of(bit(field, knx), bit(field, tool))
            elif output.function == _SHUTTER:
                shutter = shutters[channel]
                sun = suns[channel][0]
                cells = {"application": SHUTTER_OUTPUT} | {
                    key: shutter[key]
                    for key in ("height", "slat", "manual", "forced", "blocked")
                }
                cells |= {
                    "automatic": bit(automatic[channel][0], 3),
                    "automatic_blocked": bit(sun, 1),
                    "sun": bit(sun, 2),
                    "direct_blocked": bit(sun, 4),
                }
            rows.append(Row(str(output.index), output.name, cells))
        pattern = uint(await epos.state(self.layout.security, 1))
        states = await self._security_states(epos)
        device: dict[str, Value] = {
            f"safety_{n}": ACTIVE if bit(pattern, n - 1) else INACTIVE
            for n in (1, 2, 3)
        }
        if self.layout.shutters:
            device |= {
                key: alarm_status(states[alarm.state - 3])
                for key, alarm in _WEATHER_ALARMS.items()
            }
        device["load_shedding"] = uint(await epos.state(_DEVICE, 2))
        return PageState(values={"device": device}, rows={"outputs": rows})

    async def _switch(self, epos: Epos, channel: int) -> PageState:
        if await epos.function_id(channel) != _SWITCH:
            return PageState(notes=[NOT_SWITCH])
        settings = await epos.settings(
            channel, self.layout.switch_template, _SW, _SWITCH_SETTINGS
        )
        operation, timing, switching, staircase = await epos.states(
            channel, 1, [1, 1, 1, 2]
        )
        blocked, stage = await epos.states(channel, 7, [1, 1])
        field = uint(await epos.state(channel, 12, 4))
        function = settings.get("TIME_FUNCTION", 0)
        status: dict[str, Value] = {
            "switching": _on(switching),
            "contact": CONTACTS.get(settings.get("OUTPUT_BEHAVIOUR", 1)),
            "logic": settings.get("LOGIC_IF_ACTIV") or None,
            "manual": bit(operation[0], 4),
            "time_function": TIME_FUNCTIONS.get(function, NONE),
        }
        if function:
            status["time_function_blocked"] = blocked[0] == 1
        if function == 1:
            status["staircase_running"] = timing[0] >> 4 > 1
            status["staircase_permanently_on"] = bit(operation[0], 5)
            status["staircase_time"] = uint(staircase)
        if function == 3:
            status["flashing"] = bool(timing[0] & 0x0F)
        if settings.get("LOAD_SHEDDING") == 1:
            status["load_shedding"] = stage[0] >> 4
            status["central_load_shedding"] = uint(await epos.state(_DEVICE, 2))
        priorities: dict[str, Value] = {}
        if settings.get("SECURITY_ACTIVE") == 1:
            if settings.get("ACTION_BLOCKING"):
                priorities["blocked"] = _status_of(bit(field, 14), bit(field, 9))
            if settings.get("ENABLE_FORCED_OPERATION"):
                priorities["forced"] = _status_of(bit(field, 17), bit(field, 12))
            for key in await self._alarms(epos):
                if key in _SWITCH_PRIORITIES:
                    knx, tool = _SWITCH_PRIORITIES[key]
                    priorities[key] = _status_of(bit(field, knx), bit(field, tool))
        rows: list[Row] = []
        if settings.get("SCENES_ACTIVATED") == 1:
            scenes = await epos.settings(
                channel,
                self.layout.switch_template,
                _SW,
                _scene_settings("USE_TEMPLATE_5"),
            )
            mask = uint(await epos.state(channel, 5, 2))
            for n in range(1, _SCENES + 1):
                number = scenes.get(f"ASSIGN_SCENE_NO_{n}", 0)
                rows.append(
                    Row(
                        str(n),
                        n,
                        {
                            "number": number or None,
                            "value": (ON if bit(mask, n - 1) else OFF)
                            if number
                            else None,
                            "delay": scenes.get(f"SCENE_DELAY_{n}"),
                        },
                    )
                )
        return PageState(
            values={"status": status, "priorities": priorities}, rows={"scenes": rows}
        )

    async def _shutter(self, epos: Epos, channel: int) -> PageState:
        if await epos.function_id(channel) != _SHUTTER:
            return PageState(notes=[NOT_SHUTTER])
        settings = await self._shutter_settings(epos, channel)
        internals, operation, height, slat, sun, sun_height, sun_slat = (
            uint(v) for v in await epos.states(channel, 1, [1, 1, 2, 2, 1, 1, 1])
        )
        slats = settings.get("OPERATION_MODE") == 0
        status: dict[str, Value] = {
            "mode": OPERATING_MODES.get(settings.get("OPERATION_MODE", 0)),
            "moving": bool(operation & 0x03),
            "manual": bit(operation, 4),
            "height": percent(height, _FULL),
            "slat": percent(slat, _FULL) if slats else None,
            "upper_end": height == 0,
            "lower_end": height == _FULL,
            "position_valid": bit(internals, 1),
            "slat_valid": bit(internals, 0),
            "limited": bit(internals, 5),
            "logic": settings.get("LOGIC_IF_ACTIV") or None,
        }
        values: dict[str, dict[str, Value]] = {"status": status}
        if settings.get("SUN_PROTECTION_ACTIVE") == 1:
            values["sun"] = {
                "automatic": bit(operation, 3),
                "automatic_blocked": bit(sun, 1),
                "direct_blocked": bit(sun, 4),
                "sun": bit(sun, 2),
                "sun_height": percent(sun_height, 255),
                "sun_slat": percent(sun_slat, 255) if slats else None,
            }
        rows: dict[str, list[Row]] = {"weather": [], "scenes": []}
        if settings.get("WEATHER_ALARM_ACTIVE") == 1:
            states = await self._security_states(epos)
            for key in await self._weather(epos, settings):
                alarm = _WEATHER_ALARMS[key]
                status_of = alarm_status(states[alarm.state - 3])
                rows["weather"].append(Row(key, alarm.label, {"status": status_of}))
            knx, tool = (uint(v) for v in await epos.states(channel, 44, [1, 1]))
            forced, blocked = shutter_priorities(
                knx, tool, settings.get("PRIO_ORDER", 0)
            )
            priorities: dict[str, Value] = {}
            if settings.get("ENABLE_FORCED_OP"):
                priorities["forced"] = forced
            if settings.get("POS_BLOCKING"):
                priorities["blocked"] = blocked
            values["priorities"] = priorities
        if settings.get("SCENES_ACTIVATED") == 1:
            scenes = await epos.settings(
                channel,
                self.layout.shutter_template,
                _SH,
                _scene_settings("USE_TEMPLATE_6"),
            )
            positions = [uint(v) for v in await epos.states(channel, 12, [1] * 32)]
            for n in range(1, _SCENES + 1):
                number = scenes.get(f"ASSIGN_SCENE_NO_{n}", 0)
                cells: dict[str, Value] = {
                    "number": number or None,
                    "delay": scenes.get(f"SCENE_DELAY_{n}"),
                }
                if number:
                    cells["height"] = percent(positions[2 * n - 2], 255)
                    if slats:
                        cells["slat"] = percent(positions[2 * n - 1], 255)
                rows["scenes"].append(Row(str(n), n, cells))
        return PageState(values=values, rows=rows)

    async def _weather(self, epos: Epos, settings: Mapping[str, int]) -> list[str]:
        """The weather alarms of a shutter."""
        active = await self._alarms(epos)
        return [
            key
            for key in _WEATHER_ALARMS
            if key in active
            and (
                not key.startswith("wind") or settings.get(f"ENABLE_{key.upper()}") == 1
            )
        ]

    async def _thresholds(
        self, epos: Epos, channel: int, first: int, unit: int, option: int
    ) -> list[Row]:
        """The thresholds the monitoring option uses."""
        used = _MONITORED.get(option, ())
        if not used:
            return []
        values = await epos.states(channel, first, [4] * 4)
        return [
            Row(
                str(n),
                THRESHOLD_NAMES[n - 1],
                {
                    "value": uint(values[n - 1]) / 1000
                    if unit == _POWER
                    else uint(values[n - 1]),
                    "unit": _UNITS.get(unit, ""),
                },
            )
            for n in used
        ]

    async def _meter(
        self, epos: Epos, channel: int, group: bool, consumption: bool
    ) -> dict[str, Value]:
        """Current and power; with ``consumption`` also energy today, total energy and
        its start."""
        sizes = [4, 4, 4, 4, 4, 1] if consumption else [4, 4]
        if group:
            current, power, *rest = await epos.states(channel, 10, sizes)
        else:
            current, power, *rest = await epos.states(channel, 20, sizes[:3])
            if consumption:
                rest += await epos.states(channel, 29, sizes[3:])
        meter: dict[str, Value] = {
            "current": uint(current),
            "power": uint(power) / 1000,
        }
        if consumption:
            today, total, start, valid = rest
            meter |= {
                "today": uint(today) / 1000,
                "total": uint(total) / 1000,
                "since": packed_date(start) if valid[0] == 1 else None,
            }
        return meter

    async def _energy(self, epos: Epos, channel: int) -> PageState:
        if await epos.function_id(channel) != _ENERGY:
            return PageState(notes=[NO_ENERGY])
        settings = await self._energy_settings(epos, channel)
        consumption = settings.get("ENERGY_CONSUMPTION") == 1
        meter = await self._meter(epos, channel, False, consumption)
        power_factor, voltage = await epos.states(channel, 27, [4, 4])
        meter |= {
            "power_factor": uint(power_factor) / 1000,
            "voltage": uint(voltage) // 1000,
        }
        rows: dict[str, list[Row]] = {"history": [], "periods": [], "thresholds": []}
        if settings.get("CONTACT_SUPERVISON") == 1:
            contact = uint(await epos.state(channel, 32))
            meter |= {
                "contact_open": bit(contact, 3),
                "contact_closed": bit(contact, 4),
            }
        if consumption:
            if settings.get("INTERMEDIATE_METERS"):
                meter["intermediate"] = uint(await epos.state(channel, 33, 4)) / 1000
                found = periods(await epos.states(channel, 10, [2, 2, 4] * 3 + [1]))
                rows["periods"] = [Row(str(n), n, p) for n, p in enumerate(found, 1)]
            rows["history"] = await self._history(epos, channel)
        if settings.get("MONITOR_LOAD_STATUS") == 1:
            rows["thresholds"] = await self._thresholds(
                epos,
                channel,
                23,
                settings.get("MEASUREMENT_UNIT_1", 0),
                settings.get("MONITORING_OPTION", 0),
            )
        return PageState(values={"meter": meter}, rows=rows)

    async def _energy_settings(self, epos: Epos, channel: int) -> dict[str, int]:
        return await epos.settings(
            channel, self.layout.energy_template, _EM, _ENERGY_SETTINGS
        )

    async def _history(self, epos: Epos, channel: int) -> list[Row]:
        days = history(await epos.states(channel, 2, [2] * 7 + [1]))
        return [Row(str(n), n, {"energy": e}) for n, e in enumerate(days, 1)]

    async def _energy_channels(self, epos: Epos) -> dict[int, int]:
        """The energy channels of the outputs that measure energy, by output."""
        found: dict[int, int] = {}
        for k in range(len(self.channels)):
            channel = self.layout.output(k) + 1
            if await epos.function_id(channel) == _ENERGY:
                found[k] = channel
        return found

    async def _group(self, epos: Epos, channel: int) -> PageState:
        if await epos.function_id(channel) != _GROUP:
            return PageState(notes=[NO_GROUP])
        group = channel - _FIRST_GROUP + 1
        energy = await self._energy_channels(epos)
        members = await epos.channel_parameters(
            list(energy.values()), f"{_EM}GROUP_ASSIGN_{group}"
        )
        names = [self.channels[k] for k, c in energy.items() if members.get(c) == 1]
        settings = await self._group_settings(epos, channel)
        consumption = settings.get("ENABLE_ENERGY_CONSUMPTION") == 1
        values: dict[str, Value] = {"outputs": ", ".join(names)}
        values |= await self._meter(epos, channel, True, consumption)
        rows: dict[str, list[Row]] = {"history": [], "thresholds": []}
        if consumption:
            rows["history"] = await self._history(epos, channel)
        if settings.get("MONITOR_LOAD_STATUS") == 1:
            rows["thresholds"] = await self._thresholds(
                epos,
                channel,
                16,
                settings.get("MEASUREMENT_UNIT_1", 0),
                settings.get("MONITORING_OPTION", 0),
            )
        return PageState(values={"group": values}, rows=rows)

    async def _group_settings(self, epos: Epos, channel: int) -> dict[str, int]:
        found = await epos.parameters(channel, [_GM + n for n in _GROUP_SETTINGS])
        return {n: found[_GM + n] for n in _GROUP_SETTINGS if _GM + n in found}

    async def _energy_overview(self, epos: Epos) -> PageState:
        energy = await self._energy_channels(epos)
        totals = await epos.channel_states(list(energy.values()), 29, 4)
        powers = await epos.channel_states(list(energy.values()), 21, 4)
        outputs = [
            Row(
                str(k),
                self.channels[k],
                {"total": uint(totals[c]) / 1000, "power": uint(powers[c]) / 1000},
            )
            for k, c in energy.items()
        ]
        groups: list[int] = []
        for n in range(_GROUP_COUNT):
            if await epos.function_id(_FIRST_GROUP + n) == _GROUP:
                groups.append(_FIRST_GROUP + n)
        group_totals = await epos.channel_states(groups, 13, 4)
        group_powers = await epos.channel_states(groups, 11, 4)
        return PageState(
            rows={
                "outputs": outputs,
                "groups": [
                    Row(
                        str(c - _FIRST_GROUP + 1),
                        c - _FIRST_GROUP + 1,
                        {
                            "total": uint(group_totals[c]) / 1000,
                            "power": uint(group_powers[c]) / 1000,
                        },
                    )
                    for c in groups
                ],
            }
        )

    async def _required(self, epos: Epos, channel: int, function: int) -> None:
        if await epos.function_id(channel) != function:
            raise IbusError(str(_MISSING[function]))

    async def _security(self, epos: Epos, alarm: _Alarm, action: str) -> None:
        if (
            alarm_status(uint(await epos.state(self.layout.security, alarm.state)))
            == ACTIVE
        ):
            raise IbusError("The alarm is active via the bus")
        await epos.send(
            self.layout.security,
            _SECURITY_IN + alarm.handle,
            int(action == "activate_alarm"),
        )

    async def _status_action(
        self,
        epos: Epos,
        action: str,
        args: Mapping[str, ParamValue],
        row: str | None,
    ) -> None:
        if action in ("activate_alarm", "deactivate_alarm"):
            alarms = _SAFETY_ALARMS | (_WEATHER_ALARMS if self.layout.shutters else {})
            if row not in alarms:
                raise ValueError("Unknown alarm")
            await epos.start(write=True)
            if row not in await self._alarms(epos):
                raise IbusError(DISABLED)
            await self._security(epos, alarms[row], action)
            return
        if action == "revoke":
            await epos.revoke()
            return
        if action in ("switch_on", "switch_off", "move_up", "move_down"):
            channel = self.layout.output(
                row_number(row, 0, len(self.channels) - 1, "output")
            )
            switch = action.startswith("switch")
            await epos.start(write=True)
            await self._required(epos, channel, _SWITCH if switch else _SHUTTER)
            value = int(action in ("switch_on", "move_down"))
            handle = f"{_SW_IN}SWITCHING" if switch else f"{_SH_IN}TRAVEL_UP_DOWN"
            await epos.send(channel, handle, value)
            return
        central = {
            "all_on": ("COMMON_SWITCHING", 1),
            "all_off": ("COMMON_SWITCHING", 0),
            "all_up": ("COMMON_TRAVEL_UP_DOWN", 0),
            "all_down": ("COMMON_TRAVEL_UP_DOWN", 1),
            "stop_all": ("COMMON_TRAVEL_STOP", 1),
        }
        if action in central:
            handle, value = central[action]
        elif action == "set_load_shedding":
            handle, value = "LOAD_SHEDDING_STAGE", int(args["stage"])
        elif action in ("move_all_height", "move_all_slat"):
            handle = (
                "COMMON_HEIGHT"
                if action == "move_all_height"
                else "COMMON_SLATPOSITION"
            )
            value = from_percent(float(args["position"]))
        else:
            handle, value = "COMMON_SCENE_8_BIT", _scene(action, args)
        await epos.start(write=True)
        await epos.send(_DEVICE, _DEVICE_IN + handle, value)

    async def _switch_action(
        self, epos: Epos, channel: int, action: str, args: Mapping[str, ParamValue]
    ) -> None:
        await epos.start(write=True)
        await self._required(epos, channel, _SWITCH)
        settings = await epos.settings(
            channel, self.layout.switch_template, _SW, _SWITCH_SETTINGS
        )
        function = settings.get("TIME_FUNCTION", 0)
        safety = settings.get("SECURITY_ACTIVE") == 1
        blocking = safety and bool(settings.get("ACTION_BLOCKING"))
        forced = settings.get("ENABLE_FORCED_OPERATION", 0) if safety else 0
        size = 1
        simple = {
            "switch_on": ("SWITCHING", 1, True),
            "switch_off": ("SWITCHING", 0, True),
            "block": ("BLOCKING", 1, blocking),
            "unblock": ("BLOCKING", 0, blocking),
            "forced_on": ("FORCE_OPERATION_1", 3, forced == 3),
            "forced_off": ("FORCE_OPERATION_1", 2, forced == 3),
            "forced_release": ("FORCE_OPERATION_1", 0, forced == 3),
            "block_time_function": ("DISABLE_TIME_FUNCTION", 1, function == 2),
            "release_time_function": ("DISABLE_TIME_FUNCTION", 0, function == 2),
            "block_staircase": (
                "STAIRCASE_DISABLE",
                1,
                function == 1 and settings.get("DISABLE_STAIRCASE_FUNCTION") == 1,
            ),
            "release_staircase": (
                "STAIRCASE_DISABLE",
                0,
                function == 1 and settings.get("DISABLE_STAIRCASE_FUNCTION") == 1,
            ),
            "staircase_permanently_on": ("STAIRCASE_ON", 1, function == 1),
            "staircase_permanently_off": ("STAIRCASE_ON", 0, function == 1),
        }
        if action in simple:
            handle, value, allowed = simple[action]
        elif action in ("activate_forced", "deactivate_forced"):
            handle, allowed = "FORCE_OPERATION", forced in (1, 2)
            value = int((action == "activate_forced") == (forced == 2))
        elif action in ("start_flashing", "stop_flashing"):
            handle, allowed = "BLINKING", function == 3
            value = int(
                (action == "start_flashing") != (settings.get("BLINKING_ACTIV") == 2)
            )
        elif action == "set_staircase_time":
            handle, value, size = "STAIRCASE_DURATION", int(args["seconds"]), 2
            allowed = function == 1 and settings.get("CHANGE_STAIRCASE_TIME_IBUS") == 1
        elif action == "set_load_shedding_stage":
            handle, value = "LOAD_SHEDDING_STAGE", int(args["stage"])
            allowed = (
                settings.get("LOAD_SHEDDING") == 1
                and settings.get("CHANGE_VIA_IBUS") == 1
            )
        else:
            handle, value = "SCENE_8_BIT", _scene(action, args)
            allowed = settings.get("SCENES_ACTIVATED") == 1
        if not allowed:
            raise IbusError(DISABLED)
        if handle in ("BLOCKING", "FORCE_OPERATION", "FORCE_OPERATION_1"):
            field = uint(await epos.state(channel, 12, 4))
            if bit(field, 14 if handle == "BLOCKING" else 17):
                raise IbusError("The priority is active via the bus")
        # Staircase time and load shedding stage follow their i-bus settings only.
        gated = handle not in ("STAIRCASE_DURATION", "LOAD_SHEDDING_STAGE")
        await epos.send(channel, _SW_IN + handle, value, size, gated=gated)

    async def _shutter_action(
        self,
        epos: Epos,
        channel: int,
        action: str,
        args: Mapping[str, ParamValue],
        row: str | None,
    ) -> None:
        alarm = action in ("activate_alarm", "deactivate_alarm")
        if alarm and row not in _WEATHER_ALARMS:
            raise ValueError("Unknown alarm")
        await epos.start(write=True)
        await self._required(epos, channel, _SHUTTER)
        settings = await self._shutter_settings(epos, channel)
        if alarm:
            if settings.get(
                "WEATHER_ALARM_ACTIVE"
            ) != 1 or row not in await self._weather(epos, settings):
                raise IbusError(DISABLED)
            await self._security(epos, _WEATHER_ALARMS[row], action)
            return
        slats = settings.get("OPERATION_MODE") == 0
        sun = settings.get("SUN_PROTECTION_ACTIVE") == 1
        forced = settings.get("ENABLE_FORCED_OP", 0)
        alarms = settings.get("WEATHER_ALARM_ACTIVE") == 1
        stop = "STOP_TRAVEL_1" if slats else "STOP_TRAVEL"
        simple = {
            "move_up": ("TRAVEL_UP_DOWN", 0, True),
            "move_down": ("TRAVEL_UP_DOWN", 1, True),
            "step_up": (stop, 0, True),
            "step_down": (stop, 1, True),
            "stop": (stop, 1, True),
            "reference_travel": ("REFERENCE_TRAVEL", 1, True),
            "limit_travel_on": ("LIMIT_TRAVEL", 1, True),
            "limit_travel_off": ("LIMIT_TRAVEL", 0, True),
            "activate_automatic": ("ACTIVATION_AUTOMATIC", 1, sun),
            "deactivate_automatic": ("ACTIVATION_AUTOMATIC", 0, sun),
            "block_automatic": ("AUTOMATIC_DISABLE", 1, sun),
            "release_automatic": ("AUTOMATIC_DISABLE", 0, sun),
            "block_direct": ("DIRECT_MODE_DISABLE", 1, sun),
            "release_direct": ("DIRECT_MODE_DISABLE", 0, sun),
            "sun_on": ("SUN", 1, sun),
            "sun_off": ("SUN", 0, sun),
            "block": ("BLOCKING", 1, alarms and bool(settings.get("POS_BLOCKING"))),
            "unblock": ("BLOCKING", 0, alarms and bool(settings.get("POS_BLOCKING"))),
            "forced_on": ("FORCE_OPERATION_1", 3, alarms and forced == 3),
            "forced_off": ("FORCE_OPERATION_1", 2, alarms and forced == 3),
            "forced_release": ("FORCE_OPERATION_1", 0, alarms and forced == 3),
        }
        if action in simple:
            handle, value, allowed = simple[action]
        elif action in ("activate_forced", "deactivate_forced"):
            handle, allowed = "FORCE_OPERATION", alarms and forced in (1, 2)
            value = int((action == "activate_forced") == (forced == 2))
        elif action in (
            "move_to_height",
            "move_to_slat",
            "set_sun_height",
            "set_sun_slat",
        ):
            handle = {
                "move_to_height": "HEIGH",
                "move_to_slat": "SLATPOSTION",
                "set_sun_height": "SUN_HEIGHT",
                "set_sun_slat": "SUN_SLAT",
            }[action]
            value = from_percent(float(args["position"]))
            allowed = (slats or not action.endswith("slat")) and (
                sun or not action.startswith("set_sun")
            )
        else:
            handle, value = "SCENE_8_BIT", _scene(action, args)
            allowed = settings.get("SCENES_ACTIVATED") == 1
        if not allowed:
            raise IbusError(DISABLED)
        if action == "stop" and not uint(await epos.state(channel, 2)) & 0x03:
            raise IbusError("The shutter is not moving")
        if handle in ("FORCE_OPERATION", "FORCE_OPERATION_1", "BLOCKING"):
            knx, tool = (uint(v) for v in await epos.states(channel, 44, [1, 1]))
            states = shutter_priorities(knx, tool, settings.get("PRIO_ORDER", 0))
            if states[handle == "BLOCKING"] == ACTIVE:
                raise IbusError("The priority is active via the bus")
        await epos.send(channel, _SH_IN + handle, value)

    async def _set_thresholds(
        self,
        epos: Epos,
        channel: int,
        changes: Sequence[tuple[int, float]],
        prefix: str,
        settings: Mapping[str, int],
        group: bool,
    ) -> None:
        """Write the changed thresholds the monitoring option uses; the range follows the
        unit, which comes from the device."""
        unit = settings.get("MEASUREMENT_UNIT_1", 0)
        low, high = _THRESHOLD_RANGES[(group, unit)]
        used = _MONITORED.get(settings.get("MONITORING_OPTION", 0), ())
        for number, value in changes:
            if number not in used:
                raise IbusError(DISABLED)
            if not low <= value <= high:
                raise ValueError(f"The threshold must be between {low} and {high}")
        for number, value in changes:
            suffix = "_1" if unit == _POWER else ""
            limit = value if unit == _POWER else value / 1000
            await epos.send(
                channel,
                f"{prefix}{_THRESHOLD_INPUTS[number - 1]}_THRESHOLD{suffix}",
                float32(limit),
                4,
                gated=False,
            )

    async def _energy_action(
        self,
        epos: Epos,
        output: int,
        action: str,
        args: Mapping[str, ParamValue],
        edits: Edits,
    ) -> PageState | None:
        changes = _threshold_changes(edits)
        channel = output + 1
        await epos.start(write=True)
        if action in ("switch_on", "switch_off"):
            await self._required(epos, output, _SWITCH)
            await epos.send(output, f"{_SW_IN}SWITCHING", int(action == "switch_on"))
            return None
        await self._required(epos, channel, _ENERGY)
        settings = await self._energy_settings(epos, channel)
        if action == "set_thresholds":
            if settings.get("MONITOR_LOAD_STATUS") != 1 or 1 not in (
                settings.get("CHANGE_VIA_IBUS"),
                settings.get("CHANGE_VIA_IBUS_1"),
            ):
                raise IbusError(DISABLED)
            await self._set_thresholds(epos, channel, changes, _EM_IN, settings, False)
            return None
        consumption = settings.get("ENERGY_CONSUMPTION") == 1
        size, gated = 1, False
        if action in ("start_intermediate_meter", "stop_intermediate_meter"):
            handle = "START_STOP_INTERMEDIATE_METER"
            value = int(action == "start_intermediate_meter")
            allowed = consumption and bool(settings.get("INTERMEDIATE_METERS"))
        elif action == "reset_total_meter":
            handle, value, allowed, gated = (
                "RESET_TOTAL_ENERGY_CONSUMPTION",
                1,
                consumption,
                True,
            )
        elif action == "set_voltage":
            handle, value, size = "VOLTAGE_VALUE", float32(float(args["voltage"])), 4
            allowed = True
        elif action == "set_power_factor":
            handle, size, allowed = "POWER_FACTOR", 4, True
            value = float32(float(args["power_factor"]))
        else:
            handle, value, gated = "CONTACT_STATUS_SUPERVISION_ACKNOWLEDGE", 1, True
            allowed = settings.get("CONTACT_SUPERVISON") == 1
        if not allowed:
            raise IbusError(DISABLED)
        await epos.send(channel, _EM_IN + handle, value, size, gated=gated)
        if action in ("reset_total_meter", "stop_intermediate_meter"):
            return await self._energy(epos, channel)
        return None

    async def _group_action(
        self, epos: Epos, channel: int, action: str, edits: Edits
    ) -> PageState | None:
        changes = _threshold_changes(edits)
        await epos.start(write=True)
        if await epos.function_id(channel) != _GROUP:
            raise IbusError(str(NO_GROUP))
        settings = await self._group_settings(epos, channel)
        if action == "reset_total_meter":
            if settings.get("ENABLE_ENERGY_CONSUMPTION") != 1:
                raise IbusError(DISABLED)
            await epos.send(channel, f"{_GM_IN}RESET_TOTAL_ENERGY_CONSUMPTION", 1)
            return await self._group(epos, channel)
        if (
            settings.get("MONITOR_LOAD_STATUS") != 1
            or settings.get("CHANGE_VIA_IBUS") != 1
        ):
            raise IbusError(DISABLED)
        await self._set_thresholds(epos, channel, changes, _GM_IN, settings, True)
        return None


def _threshold_changes(edits: Edits) -> list[tuple[int, float]]:
    """The changed thresholds by number, checked before the device is asked anything."""
    return [
        (row_number(row, 1, 4, "threshold"), float(cells["value"]))
        for row, cells in edits.items()
    ]


def _scene(action: str, args: Mapping[str, ParamValue]) -> int:
    scene = int(args["scene"])
    return scene + 127 if action == "store_scene" else scene - 1


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The SA/S and SAH/S actuators of ABB and Busch-Jaeger from application version 1.2."""
    known = PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    if version < _MINIMUM_VERSION:
        return None
    name, outputs, key = known
    if manufacturer == BUSCH_JAEGER:
        name += "1"
    channels = tuple(chr(ord("A") + k) for k in range(outputs))
    return SahsDevice(Product(name, channels), version, RANGES[key])


def examples() -> tuple[Device, ...]:
    """Every product, for the labels and the tests."""
    return tuple(
        found
        for number in PRODUCTS
        if (found := device(ABB, number, _MINIMUM_VERSION)) is not None
    )
