"""ABB's JRA/S x.x.x.2 blind/shutter actuators: device status, the blind, roller shutter and
ventilation flap outputs, and logic.

The pages need the device descriptions of ABB's i-bus Tool (``Extension.NGFC.dll``), which
:func:`xknxeditor.vendor.ibus._epos.load_descriptions` reads.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import NamedTuple

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus._epos import (
    DISABLED,
    OFF,
    ON,
    Epos,
    EposDevice,
    Logic,
    bit,
    from_percent,
    logic_page,
    percent,
    row_number,
    sint,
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

FAMILY = "Extension.NGFC"
DESCRIPTIONS_NEEDED = Label(
    "The device descriptions from Extension.NGFC.dll of ABB's i-bus Tool are needed"
)

_BLIND, _SHUTTER, _SWITCH = 0xE005, 0xE007, 0xE03E
_DEVICE = 1
_LOGIC_COUNT = 12
_FULL = 1020
_SCENES = 16
_PRIORITIES = 8
# A measured travel time of this many seconds or more is unknown.
_UNKNOWN_TIME = 4294967

BLIND = Label("Blind")
SHUTTER = Label("Roller shutter")
SWITCH = Label("Switch/ventilation flap")
DEACTIVATED = Label("Deactivated")
ACTIVE, INACTIVE = Label("Active"), Label("Inactive")
NOT_BLIND = Label("The output is no blind output")
NOT_SHUTTER = Label("The output is no roller shutter output")
NOT_SWITCH = Label("The output is no switch output")
NO_SHADING = Label("The output is no blind or roller shutter output")
NOT_ENABLED = Label("Not enabled")
UNCHANGED = Label("Unchanged")
UNKNOWN = Label("Unknown")
UNUSED = Label("Unused")
CENTRAL_SAFETY = Label("Central safety")
OUTPUT_SAFETY = Label("Output safety")
FORCED_2BIT = Label("Forced operation 2-bit")
WORKING_POSITION = Label("Working position")
POSITION = Label("Position")
SCENE_ASSIGNMENT = Label("Scene assignment")
REACTIONS = {
    0: Label("No reaction"),
    1: Label("Up"),
    2: Label("Down"),
    3: Label("Stop"),
    8: Label("Height and slat via object"),
    9: Label("Only slat via object"),
    31: WORKING_POSITION,
}
GLARE_PROTECTION = Label("Glare protection")
HEATING_COOLING = Label("Heating/cooling automatic")
OVERHEAT_PROTECTION = Label("Overheat protection")
# The mode of the automatic shading by bit of its status byte (the last set bit wins).
SHADING_MODES = (
    (4, GLARE_PROTECTION),
    (5, Label("Cooling")),
    (6, Label("Heating")),
    (7, OVERHEAT_PROTECTION),
)
STANDBY = Label("In standby")
OVERRIDDEN = Label("Overridden by priority")
NOT_ACTIVE = Label("Not active")


@dataclass(frozen=True)
class Layout:
    """Where a product range keeps its channels (outputs from ``first_output``)."""

    key: str
    safety: int
    logic: int
    blind_template: int
    shutter_template: int
    first_output: int
    switches: bool
    calibration: bool


def _layout(rated: int, variant: int) -> Layout:
    key = f"{rated}_{variant}"
    switches = (rated, variant) not in ((230, 4), (230, 7))
    calibration = (rated, variant) == (230, 5)
    if (rated, variant) == (230, 4):
        return Layout(key, 2, 4, 16, 17, 18, switches, calibration)
    return Layout(key, 3, 5, 17, 18, 19, switches, calibration)


def _products() -> dict[int, tuple[str, int, Layout]]:
    kinds = [
        (outputs, rated, variant)
        for rated, variant, counts in (
            (230, 2, (2, 4, 8, 12)),
            (230, 5, (2, 4, 8, 12)),
            (24, 2, (2, 4, 8)),
            (24, 5, (4,)),
            (230, 4, (4, 8)),
            (230, 7, (4,)),
        )
        for outputs in counts
    ]
    return {
        number: (
            f"JRA/S {outputs}.{rated}.{variant}.2",
            outputs,
            _layout(rated, variant),
        )
        for number, (outputs, rated, variant) in enumerate(kinds, 0xB100)
    }


PRODUCTS = _products()
_MINIMUM_VERSION = 0x10

_BL, _BL_IN = "PID_JASBLIND_", "AL_JASBLIND_"
_SH, _SH_IN = "PID_JASSHUTTER_", "AL_JASSHUTTER_"
_SW, _SW_IN = "PID_JASSWITCH_", "AL_JASSWITCH_"
_SAFETY = "PID_JASSAFETY_"
_DEVICE_IN = "AL_JASDEVICE_"
_BASIC, _DRIVE, _SAFETIES, _SUN, _SCENE = (
    "USE_TEMPLATE",
    "USE_TEMPLATE_1",
    "USE_TEMPLATE_2",
    "USE_TEMPLATE_3",
    "USE_TEMPLATE_4",
)


class _Reaction(NamedTuple):
    label: Label
    position: str
    delay: str
    function: str


_REACTION_ROWS = {
    "glare_sun": _Reaction(
        Label("Glare protection at sun"),
        "POS_SUN_0",
        "SP_SUN_DELAY_0",
        "ENABLE_SUN_PROTECTION",
    ),
    "glare_no_sun": _Reaction(
        Label("Glare protection without sun"),
        "POS_SUN_1",
        "SP_SUN_DELAY_1",
        "ENABLE_SUN_PROTECTION",
    ),
    "heating_sun": _Reaction(
        Label("Heating at sun"),
        "POS_HEATING_0",
        "HC_SUN_DELAY_0",
        "ENABLE_HEATING_COOLING",
    ),
    "cooling_sun": _Reaction(
        Label("Cooling at sun"),
        "POS_COOLING_0",
        "HC_SUN_DELAY_0",
        "ENABLE_HEATING_COOLING",
    ),
    "heating_no_sun": _Reaction(
        Label("Heating without sun"),
        "POS_HEATING_1",
        "HC_SUN_DELAY_1",
        "ENABLE_HEATING_COOLING",
    ),
    "cooling_no_sun": _Reaction(
        Label("Cooling without sun"),
        "POS_COOLING_1",
        "HC_SUN_DELAY_1",
        "ENABLE_HEATING_COOLING",
    ),
    "overheat": _Reaction(
        OVERHEAT_PROTECTION, "POS_OVERHEAT", "", "ENABLE_OVERHEAT_PROTECTION"
    ),
}
_SHADING_FUNCTIONS = (
    ("ENABLE_SUN_PROTECTION", GLARE_PROTECTION),
    ("ENABLE_HEATING_COOLING", HEATING_COOLING),
    ("ENABLE_OVERHEAT_PROTECTION", OVERHEAT_PROTECTION),
)


def _shading_settings() -> dict[str, str]:
    settings = {
        "LOGIC_CHANNEL": "",
        _SAFETIES: "",
        "TRAVEL_TIME_DETECTION": _DRIVE,
        "TRAVEL_TIME_UP": _DRIVE,
        "TRAVEL_TIME_DOWN": _DRIVE,
        "SLAT_WORKING_POSITON_ENABLED": _DRIVE,
        "DUR_OF_TOTAL_SLAT_ADJUST": _DRIVE,
        "NUMR_OF_SLAT_TURNS": _DRIVE,
        "ENABLE_CHANNEL_ALARM_1": _SAFETIES,
        "ENABLE_CHANNEL_ALARM_2": _SAFETIES,
        "ENABLE_FORCED_2BIT": _SAFETIES,
        "DELAY_PRESENCE_1": _SUN,
        "DELAY_PRESENCE_0": _SUN,
        "UPPER_OVERHEAT_LIMIT": _SUN,
        "ENABLE_SCENES": "",
    }
    settings |= {f"SELECTED_ALARM_{n}": _SAFETIES for n in range(1, _PRIORITIES + 1)}
    settings |= {name: _SUN for name, _ in _SHADING_FUNCTIONS}
    for reaction in _REACTION_ROWS.values():
        settings[reaction.position] = _SUN
        if reaction.delay:
            settings[reaction.delay] = _SUN
    settings |= {
        f"{kind}_{n}": _BASIC
        for n in range(1, 6)
        for kind in ("POS_HEIGHT", "POS_SLAT")
    }
    settings |= {
        f"{kind}_{n}": _SCENE
        for n in range(1, _SCENES + 1)
        for kind in ("USE_SCENE", "KNX_SCENE_NO", "SCENE_DELAY")
    }
    return settings


_SHADING_SETTINGS = _shading_settings()
_SWITCH_PARAMETERS = (
    "LOGIC_CHANNEL",
    "INVERT_OUTPUT",
    "STAIRCASE_FUNCTION",
    "ENABLE_CHANNEL_ALARM_1",
    "ENABLE_CHANNEL_ALARM_2",
    "ENABLE_FORCED_2BIT",
    *(f"SELECTED_ALARM_{n}" for n in range(1, _PRIORITIES + 1)),
)


def reaction(value: int) -> tuple[Label | None, int | None]:
    """A reaction of the automatic shading and the number of its position or scene."""
    if 10 <= value <= 13:
        return POSITION, value - 9
    if 14 <= value <= 29:
        return SCENE_ASSIGNMENT, value - 13
    return REACTIONS.get(value), None


def shading_mode(status: int, enabled: Label | None) -> Label | None:
    """The current mode of the automatic shading from its status byte; ``enabled`` is the
    function the parameters enable, for an active automatic without a mode bit."""
    mode = enabled
    if bit(status, 0):
        for position, label in SHADING_MODES:
            if bit(status, position):
                mode = label
    if bit(status, 1):
        mode = STANDBY
    if bit(status, 2):
        mode = OVERRIDDEN
    if not status & 0x07:
        mode = NOT_ACTIVE
    return mode


def _scaled(value: int | None) -> Value:
    if value is None:
        return None
    return UNCHANGED if value == 253 else percent(value, 255)


def _travel_time(data: bytes) -> Value:
    seconds = uint(data) / 1000
    return UNKNOWN if seconds >= _UNKNOWN_TIME else round(seconds, 1)


_PERCENT = Param("position", "Position", "float", maximum=100, unit="%")
_SCENE_NUMBER = Param("scene", "Scene", minimum=1, maximum=64, default=1)
_SCENE_ACTIONS = (
    Action("recall_scene", "Recall Scene", (_SCENE_NUMBER,)),
    Action("store_scene", "Store Scene", (_SCENE_NUMBER,), confirm=STORE_SCENE_CONFIRM),
)
_REVOKE = Action("revoke", "Revoke Changes", confirm="Do you want to revoke changes?")
_PRIORITY_TABLE = Table(
    "priorities",
    "Safety and Priorities",
    (
        Column("assigned", "Assigned To"),
        Column("number", "Number"),
        Column("name", "Name"),
        Column("status", "Status"),
    ),
)


def _status_page(switches: bool) -> Page:
    actions = [
        Action("move_up", "Move Up"),
        Action("stop", "Stop"),
        Action("move_down", "Move Down"),
    ]
    if switches:
        actions += [
            Action("switch_on", "Switch On"),
            Action("switch_off", "Switch Off"),
        ]
    return Page(
        "status",
        "Device Status",
        (
            Table(
                "outputs",
                "Outputs",
                (
                    Column("application", "Application"),
                    Column("sector", "Sector Address"),
                    Column("height", "Height", "%"),
                    Column("slat", "Slat", "%"),
                    Column("moving", "Moving"),
                    Column("flap", "Ventilation Flap"),
                    Column("priority", "Blocked by Active Priority"),
                ),
                tuple(actions),
            ),
            Values(
                "central",
                "Central",
                (
                    Field("shutter_actuator", "Central Shutter Actuator"),
                    Field("scenes", "Central Scenes"),
                ),
            ),
            Table(
                "safety",
                "Safety Alarms",
                (Column("name", "Name"), Column("status", "Status")),
            ),
        ),
        (
            Action("all_up", "Move All Up"),
            Action("all_down", "Move All Down"),
            Action("stop_all", "Stop All"),
            Action("move_all_height", "Move All to Height", (_PERCENT,)),
            Action("move_all_slat", "Move All Slats to Position", (_PERCENT,)),
            *_SCENE_ACTIONS,
            _REVOKE,
        ),
    )


def _shading_page(blind: bool) -> Page:
    control = [
        Field("height", "Height", "%"),
        Field("position_valid", "Position Valid"),
        Field("upper_end", "Upper End Position"),
        Field("lower_end", "Lower End Position"),
        Field("limited", "Limited Travel Range"),
        Field("travel_time_up", "Travel Time Up", "s"),
        Field("travel_time_down", "Travel Time Down", "s"),
        Field("working_position", "Working Position Enabled"),
    ]
    positions = [Column("height", "Height", "%")]
    scenes = [
        Column("used", "Used"),
        Column("number", "Scene Number"),
        Column("height", "Height", "%"),
    ]
    actions = [
        Action("move_up", "Move Up"),
        Action("move_down", "Move Down"),
        Action("step_up", "Step Up"),
        Action("step_down", "Step Down"),
        Action("stop", "Stop"),
        Action("move_to_height", "Move to Height", (_PERCENT,)),
    ]
    if blind:
        control[1:1] = [Field("slat", "Slat", "%"), Field("slat_valid", "Slat Valid")]
        control += [
            Field("slat_turn_time", "Total Slat Turn Time", "ms"),
            Field("slat_steps", "Slat Steps"),
        ]
        positions.append(Column("slat", "Slat", "%"))
        scenes.append(Column("slat", "Slat", "%"))
        actions.append(Action("move_to_slat", "Move to Slat Position", (_PERCENT,)))
    scenes.append(Column("delay", "Delay", "s"))
    actions += [
        Action("working_position", "Move to Working Position"),
        Action("limit_travel_on", "Activate Limited Travel Range"),
        Action("limit_travel_off", "Deactivate Limited Travel Range"),
        Action("reference_travel", "Reference Travel"),
        Action("activate_automatic", "Activate Automatic Control"),
        Action("deactivate_automatic", "Deactivate Automatic Control"),
        Action("block_automatic", "Block Automatic Control"),
        Action("release_automatic", "Release Automatic Control"),
        Action("block_direct", "Block Direct Control"),
        Action("release_direct", "Release Direct Control"),
        Action("set_sun_height", "Set Height for Sun", (_PERCENT,)),
    ]
    if blind:
        actions.append(Action("set_sun_slat", "Set Slat for Sun", (_PERCENT,)))
    actions += _SCENE_ACTIONS
    return Page(
        "blind" if blind else "shutter",
        "Blind" if blind else "Roller Shutter",
        (
            Values(
                "general",
                "General",
                (
                    Field("name", "Name"),
                    Field("logic", "Logic Channel"),
                    Field("sun_protection", "Automatic Sun Protection Active"),
                    Field("moving", "Moving"),
                    Field("priority", "Priority Active"),
                ),
            ),
            Values("control", "Control Status", tuple(control)),
            _PRIORITY_TABLE,
            Values(
                "shading",
                "Automatic Shading",
                (
                    Field("mode", "Current Mode"),
                    Field("glare_protection", "Glare Protection"),
                    Field("heating_cooling", "Heating/Cooling Automatic"),
                    Field("overheat_protection", "Overheat Protection"),
                    Field("automatic", "Automatic Control"),
                    Field("automatic_blocked", "Automatic Control Blocked"),
                    Field("direct_blocked", "Direct Control Blocked"),
                    Field("sun", "Sun"),
                    Field("presence", "Presence"),
                    Field("room_temperature", "Room Temperature", "°C"),
                    Field("presence_delay", "Delay at Presence", "s"),
                    Field("absence_delay", "Delay without Presence", "s"),
                    Field("overheat_limit", "Overheat Protection above", "°C"),
                ),
            ),
            Table(
                "reactions",
                "Automatic Shading Reactions",
                (
                    Column("reaction", "Reaction"),
                    Column("number", "Number"),
                    Column("delay", "Delay", "s"),
                ),
            ),
            Table("positions", "Predefined Positions", tuple(positions)),
            Table("scenes", "Scenes", tuple(scenes)),
        ),
        tuple(actions),
    )


_SWITCH_PAGE = Page(
    "switch",
    "Switch/Ventilation Flap",
    (
        Values(
            "general",
            "General",
            (
                Field("name", "Name"),
                Field("flap", "Ventilation Flap"),
                Field("inverted", "Output Inverted"),
                Field("staircase", "Automatic Switch-Off"),
                Field("logic", "Logic Channel"),
                Field("priority", "Priority Active"),
            ),
        ),
        _PRIORITY_TABLE,
    ),
    (
        Action("switch_on", "Switch On"),
        Action("switch_off", "Switch Off"),
        Action("forced_on", "Forced Operation On"),
        Action("forced_off", "Forced Operation Off"),
        Action("forced_release", "Release Forced Operation"),
    ),
)
_BLIND_PAGE = _shading_page(True)
_SHUTTER_PAGE = _shading_page(False)


def _pages(layout: Layout) -> tuple[Page, ...]:
    pages = [_status_page(layout.switches), _BLIND_PAGE, _SHUTTER_PAGE]
    if layout.switches:
        pages.append(_SWITCH_PAGE)
    pages.append(logic_page(_LOGIC_COUNT))
    return tuple(pages)


def _scene(action: str, args: Mapping[str, ParamValue]) -> int:
    scene = int(args["scene"])
    return scene + 127 if action == "store_scene" else scene - 1


_FUNCTION_FIELDS = {
    "ENABLE_SUN_PROTECTION": "glare_protection",
    "ENABLE_HEATING_COOLING": "heating_cooling",
    "ENABLE_OVERHEAT_PROTECTION": "overheat_protection",
}


@dataclass(frozen=True)
class _Texts:
    """The texts of an output, taken from the template channel when ``shared``."""

    epos: Epos
    channel: int
    template: int
    prefix: str
    shared: bool

    async def read(self, name: str) -> str:
        if self.shared:
            return await self.epos.text(self.template, f"{self.prefix}TEMPLATE_{name}")
        return await self.epos.text(self.channel, self.prefix + name)


class NgfcDevice(EposDevice):
    """A JRA/S x.x.x.2 actuator; the channels are its outputs."""

    family = FAMILY
    needed = DESCRIPTIONS_NEEDED

    def __init__(self, product: Product, version: int, layout: Layout) -> None:
        super().__init__(
            product, version, f"S_{layout.key}_{len(product.channels)}_1_0"
        )
        self.layout = layout
        self._pages = _pages(layout)
        self.logic = Logic(
            "JASLOGIC", layout.logic, _LOGIC_COUNT, thresholds(wind=True)
        )

    def pages(self) -> tuple[Page, ...]:
        return self._pages

    def _output(self, index: int) -> int:
        return self.layout.first_output + index

    async def show(
        self, epos: Epos, page: str, channel: int, item: ParamValue | None
    ) -> PageState:
        if page == "logic":
            return await self.logic.read(epos, item)
        if page == "status":
            return await self._status(epos)
        if page == "switch":
            return await self._switch(epos, self._output(channel))
        return await self._shading(epos, self._output(channel), page == "blind")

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
            await self._switch_action(epos, self._output(channel), action)
        else:
            await self._shading_action(
                epos, self._output(channel), page == "blind", action, args
            )
        return None

    async def _status(self, epos: Epos) -> PageState:
        outputs = [
            (k, self._output(k), await epos.function_id(self._output(k)))
            for k in range(len(self.channels))
        ]
        blinds = [c for _, c, f in outputs if f == _BLIND]
        shutters = [c for _, c, f in outputs if f == _SHUTTER]
        switches = [c for _, c, f in outputs if f == _SWITCH]
        heights = await epos.channel_states(blinds + shutters, 9, 2)
        slats = await epos.channel_states(blinds, 10, 2)
        operation = await epos.channel_states(blinds + shutters, 8)
        relays = await epos.channel_states(switches, 1)
        masks = await epos.channel_states(switches, 2)
        sector = "PID_JASDEVICE_OBJ_CND_SECTOR_CONTROL"
        sectors: dict[int, int] = {}
        if (await epos.parameters(_DEVICE, (sector,))).get(sector):
            sectors = await epos.channel_parameters(blinds, f"{_BL}SECTOR")
            sectors |= await epos.channel_parameters(shutters, f"{_SH}SECTOR")
        rows: list[Row] = []
        for k, channel, function in outputs:
            cells: dict[str, Value] = {"application": DEACTIVATED}
            if function in (_BLIND, _SHUTTER):
                state = operation[channel][0]
                cells = {
                    "application": BLIND if function == _BLIND else SHUTTER,
                    "sector": sectors.get(channel),
                    "height": percent(uint(heights[channel]), _FULL),
                    "slat": percent(uint(slats[channel]), _FULL)
                    if channel in slats
                    else None,
                    "moving": bool(state & 0x03),
                    "priority": bit(state, 2),
                }
            elif function == _SWITCH:
                cells = {
                    "application": SWITCH,
                    "flap": relays[channel][0] == 1,
                    "priority": masks[channel][0] != 0,
                }
            rows.append(Row(str(k), self.channels[k], cells))
        central: dict[str, Value] = {
            "shutter_actuator": await epos.enabled(
                _DEVICE, f"{_DEVICE_IN}COMMON_HEIGHT"
            ),
            "scenes": await epos.enabled(_DEVICE, f"{_DEVICE_IN}COMMON_SCENE_8_BIT"),
        }
        safety: list[Row] = []
        if await epos.function(self.layout.safety) is not None:
            active = uint(await epos.state(self.layout.safety, 1))
            for n in range(1, _PRIORITIES + 1):
                name = await epos.text(self.layout.safety, f"{_SAFETY}SAFETY_NAME_{n}")
                status = ACTIVE if bit(active, n - 1) else INACTIVE
                safety.append(Row(str(n), n, {"name": name or None, "status": status}))
        return PageState(
            values={"central": central}, rows={"outputs": rows, "safety": safety}
        )

    async def _priorities(
        self,
        epos: Epos,
        texts: _Texts,
        settings: Mapping[str, int],
        mask: int,
    ) -> list[Row]:
        """The eight priorities of an output: what they are assigned to and their state."""
        safety = self.layout.safety
        central: dict[str, int] = {}
        if await epos.function(safety) is not None:
            central = await epos.parameters(
                safety,
                [f"{_SAFETY}SAFETY_ACTIVATED_{k}" for k in range(1, _PRIORITIES + 1)],
            )
        rows: list[Row] = []
        for n in range(1, _PRIORITIES + 1):
            assigned = settings.get(f"SELECTED_ALARM_{n}", 0)
            kind: Label | None = None
            number: int | None = None
            name: Value = None
            if assigned == 0:
                kind = UNUSED
            elif assigned <= _PRIORITIES:
                kind, number = CENTRAL_SAFETY, assigned
                if f"{_SAFETY}SAFETY_ACTIVATED_{assigned}" in central:
                    name = NOT_ENABLED
                    if central[f"{_SAFETY}SAFETY_ACTIVATED_{assigned}"]:
                        name = await epos.text(
                            safety, f"{_SAFETY}SAFETY_NAME_{assigned}"
                        )
            elif assigned in (9, 10):
                kind, number = OUTPUT_SAFETY, assigned - 8
                name = NOT_ENABLED
                if settings.get(f"ENABLE_CHANNEL_ALARM_{number}"):
                    name = await texts.read(f"NAME_CHANNEL_ALARM_{number}")
            elif assigned == 11:
                kind, name = FORCED_2BIT, NOT_ENABLED
                if settings.get("ENABLE_FORCED_2BIT"):
                    name = await texts.read("NAME_FORCED_2BIT")
            status = ACTIVE if bit(mask, n - 1) else INACTIVE
            rows.append(
                Row(
                    str(n),
                    n,
                    {
                        "assigned": kind,
                        "number": number,
                        "name": name or None,
                        "status": status,
                    },
                )
            )
        return rows

    async def _shading(self, epos: Epos, channel: int, blind: bool) -> PageState:
        if await epos.function_id(channel) != (_BLIND if blind else _SHUTTER):
            return PageState(notes=[NOT_BLIND if blind else NOT_SHUTTER])
        prefix = _BL if blind else _SH
        template = self.layout.blind_template if blind else self.layout.shutter_template
        settings = await epos.settings(channel, template, prefix, _SHADING_SETTINGS)
        internals, sun = (uint(v) for v in await epos.states(channel, 1, [1, 1]))
        status, temperature, operation, height, slat = await epos.states(
            channel, 6, [1, 2, 1, 2, 2]
        )
        mask, up, down, limited = await epos.states(channel, 43, [1, 4, 4, 1])
        moving = bool(operation[0] & 0x03)
        position = uint(height)
        valid = bit(internals, 1) and not moving
        detection = bool(settings.get("TRAVEL_TIME_DETECTION"))
        control: dict[str, Value] = {
            "height": percent(position, _FULL),
            "position_valid": valid,
            "upper_end": valid and position < 2,
            "lower_end": valid and position > _FULL - 2,
            "limited": limited[0] == 1,
            "travel_time_up": _travel_time(up)
            if detection
            else settings.get("TRAVEL_TIME_UP"),
            "travel_time_down": _travel_time(down)
            if detection
            else settings.get("TRAVEL_TIME_DOWN"),
            "working_position": bool(settings.get("SLAT_WORKING_POSITON_ENABLED")),
        }
        if blind:
            control |= {
                "slat": percent(uint(slat), _FULL),
                "slat_valid": bit(internals, 0) and not moving,
                "slat_turn_time": settings.get("DUR_OF_TOTAL_SLAT_ADJUST"),
                "slat_steps": settings.get("NUMR_OF_SLAT_TURNS"),
            }
        sun_protection = bool(settings.get("ENABLE_SUN_PROTECTION"))
        general: dict[str, Value] = {
            "name": await epos.text(channel, f"{prefix}DESCRIPTION") or None,
            "logic": settings.get("LOGIC_CHANNEL") or None,
            "sun_protection": sun_protection and bit(operation[0], 3),
            "moving": moving,
            "priority": mask[0] != 0,
        }
        enabled: Label | None = None
        shading: dict[str, Value] = {}
        for name, label in _SHADING_FUNCTIONS:
            shading[_FUNCTION_FIELDS[name]] = bool(settings.get(name))
            if settings.get(name):
                enabled = label
        shading |= {
            "mode": shading_mode(status[0], enabled),
            "automatic": bit(status[0], 0),
            "automatic_blocked": bit(sun, 1),
            "direct_blocked": bit(sun, 2),
            "sun": bit(sun, 3),
            "presence": bit(sun, 5),
            "room_temperature": sint(temperature) / 100,
            "presence_delay": settings.get("DELAY_PRESENCE_1"),
            "absence_delay": settings.get("DELAY_PRESENCE_0"),
        }
        if settings.get("ENABLE_OVERHEAT_PROTECTION"):
            shading["overheat_limit"] = settings.get("UPPER_OVERHEAT_LIMIT")
        rows: dict[str, list[Row]] = {"priorities": [], "scenes": []}
        if await epos.function(self.layout.safety) is not None:
            texts = _Texts(
                epos, channel, template, prefix, settings.get(_SAFETIES) == 1
            )
            rows["priorities"] = await self._priorities(epos, texts, settings, mask[0])
        rows["reactions"] = []
        for key, row in _REACTION_ROWS.items():
            if not settings.get(row.function):
                continue
            kind, number = reaction(settings.get(row.position, 0))
            cells: dict[str, Value] = {"reaction": kind, "number": number}
            if row.delay:
                cells["delay"] = settings.get(row.delay)
            rows["reactions"].append(Row(key, row.label, cells))
        rows["positions"] = []
        for n in range(1, 6):
            cells = {"height": _scaled(settings.get(f"POS_HEIGHT_{n}"))}
            if blind:
                cells["slat"] = _scaled(settings.get(f"POS_SLAT_{n}"))
            rows["positions"].append(
                Row(str(n), WORKING_POSITION if n == 5 else n, cells)
            )
        if settings.get("ENABLE_SCENES") == 1:
            levels = [uint(v) for v in await epos.states(channel, 11, [1] * 32)]
            for n in range(1, _SCENES + 1):
                used = bool(settings.get(f"USE_SCENE_{n}"))
                cells = {"used": used}
                if used:
                    cells |= {
                        "number": settings.get(f"KNX_SCENE_NO_{n}"),
                        "height": percent(levels[2 * n - 2], 255),
                        "delay": settings.get(f"SCENE_DELAY_{n}"),
                    }
                    if blind:
                        cells["slat"] = percent(levels[2 * n - 1], 255)
                rows["scenes"].append(Row(str(n), n, cells))
        return PageState(
            values={"general": general, "control": control, "shading": shading},
            rows=rows,
        )

    async def _switch(self, epos: Epos, channel: int) -> PageState:
        if await epos.function_id(channel) != _SWITCH:
            return PageState(notes=[NOT_SWITCH])
        found = await epos.parameters(channel, [_SW + n for n in _SWITCH_PARAMETERS])
        settings = {name.removeprefix(_SW): value for name, value in found.items()}
        relay, mask = (uint(v) for v in await epos.states(channel, 1, [1, 1]))
        general: dict[str, Value] = {
            "name": await epos.text(channel, f"{_SW}DESCRIPTION") or None,
            "flap": ON if relay == 1 else OFF,
            "inverted": bool(settings.get("INVERT_OUTPUT")),
            "staircase": bool(settings.get("STAIRCASE_FUNCTION")),
            "logic": settings.get("LOGIC_CHANNEL") or None,
            "priority": mask != 0,
        }
        texts = _Texts(epos, channel, channel, _SW, False)
        return PageState(
            values={"general": general},
            rows={"priorities": await self._priorities(epos, texts, settings, mask)},
        )

    async def _move(self, epos: Epos, channel: int, blind: bool, action: str) -> None:
        prefix = _BL_IN if blind else _SH_IN
        if action == "stop":
            if not uint(await epos.state(channel, 8)) & 0x03:
                raise IbusError("The output is not moving")
            await epos.send(
                channel, prefix + ("STEP_STOP" if blind else "STOP_STEP"), 1
            )
            return
        await epos.send(channel, f"{prefix}UP_DOWN", int(action == "move_down"))

    async def _status_action(
        self,
        epos: Epos,
        action: str,
        args: Mapping[str, ParamValue],
        row: str | None,
    ) -> None:
        if action == "revoke":
            await epos.revoke()
            return
        if action in ("move_up", "stop", "move_down", "switch_on", "switch_off"):
            channel = self._output(row_number(row, 0, len(self.channels) - 1, "output"))
            await epos.start(write=True)
            function = await epos.function_id(channel)
            if action.startswith("switch"):
                if function != _SWITCH:
                    raise IbusError(str(NOT_SWITCH))
                await epos.send(channel, f"{_SW_IN}ON_OFF", int(action == "switch_on"))
                return
            if function not in (_BLIND, _SHUTTER):
                raise IbusError(str(NO_SHADING))
            await self._move(epos, channel, function == _BLIND, action)
            return
        central = {
            "all_up": ("COMMON_TRAVEL_UP_DOWN", 0),
            "all_down": ("COMMON_TRAVEL_UP_DOWN", 1),
            "stop_all": ("COMMON_TRAVEL_STOP", 1),
        }
        if action in central:
            handle, value = central[action]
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

    async def _shading_action(
        self,
        epos: Epos,
        channel: int,
        blind: bool,
        action: str,
        args: Mapping[str, ParamValue],
    ) -> None:
        await epos.start(write=True)
        if await epos.function_id(channel) != (_BLIND if blind else _SHUTTER):
            raise IbusError(str(NOT_BLIND if blind else NOT_SHUTTER))
        if action in ("move_up", "move_down", "stop"):
            await self._move(epos, channel, blind, action)
            return
        step = "STEP_STOP" if blind else "STOP_STEP"
        calibration = self.layout.calibration and not blind
        simple = {
            "step_up": (step, 0),
            "step_down": (step, 1),
            "working_position": ("UP_SHADING", 1),
            "limit_travel_on": ("LIMIT_TRAVEL", 1),
            "limit_travel_off": ("LIMIT_TRAVEL", 0),
            "reference_travel": (
                "CALIBRATION_TRAVEL" if calibration else "REFERENCE_TRAVEL",
                0,
            ),
            "activate_automatic": ("ACTIVATION_AUTOMATIC", 1),
            "deactivate_automatic": ("ACTIVATION_AUTOMATIC", 0),
            "block_automatic": ("AUTOMATIC_MODE_DISABLE", 1),
            "release_automatic": ("AUTOMATIC_MODE_DISABLE", 0),
            "block_direct": ("DIRECT_MODE_DISABLE", 1),
            "release_direct": ("DIRECT_MODE_DISABLE", 0),
        }
        positions = {
            "move_to_height": "HEIGHT_POSITION",
            "move_to_slat": "SLATPOSITION",
            "set_sun_height": "SUN_HEIGHT",
            "set_sun_slat": "SUN_SLAT",
        }
        if action in simple:
            handle, value = simple[action]
        elif action in positions:
            handle, value = positions[action], from_percent(float(args["position"]))
        else:
            handle, value = "SCENE_8_BIT", _scene(action, args)
        prefix = _BL if blind else _SH
        if action == "working_position":
            template = (
                self.layout.blind_template if blind else self.layout.shutter_template
            )
            found = await epos.settings(
                channel, template, prefix, {"SLAT_WORKING_POSITON_ENABLED": _DRIVE}
            )
            if not found.get("SLAT_WORKING_POSITON_ENABLED"):
                raise IbusError(DISABLED)
        if handle == "SCENE_8_BIT":
            name = f"{prefix}ENABLE_SCENES"
            if (await epos.parameters(channel, (name,))).get(name) != 1:
                raise IbusError(DISABLED)
        await epos.send(channel, (_BL_IN if blind else _SH_IN) + handle, value)

    async def _switch_action(self, epos: Epos, channel: int, action: str) -> None:
        await epos.start(write=True)
        if await epos.function_id(channel) != _SWITCH:
            raise IbusError(str(NOT_SWITCH))
        handle, value = {
            "switch_on": ("ON_OFF", 1),
            "switch_off": ("ON_OFF", 0),
            "forced_on": ("FORCED_OPERATION", 3),
            "forced_off": ("FORCED_OPERATION", 2),
            "forced_release": ("FORCED_OPERATION", 0),
        }[action]
        await epos.send(channel, _SW_IN + handle, value)


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The JRA/S x.x.x.2 actuators of ABB and Busch-Jaeger from application version 1.0."""
    known = PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    if version < _MINIMUM_VERSION:
        return None
    name, outputs, layout = known
    if manufacturer == BUSCH_JAEGER:
        name += "1"
    channels = tuple(chr(ord("A") + k) for k in range(outputs))
    return NgfcDevice(Product(name, channels), version, layout)


def examples() -> tuple[Device, ...]:
    """Every product, for the labels and the tests."""
    return tuple(
        found
        for number in PRODUCTS
        if (found := device(ABB, number, _MINIMUM_VERSION)) is not None
    )
