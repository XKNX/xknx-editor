"""What differs between the touch panels the configuration supports: their grid, the channels of
their pages, their limits, their lists of functions, their control types and their settings.

A panel's family follows from the number and version of its application program
(:func:`family_of`). An application of none of them is configured as a SmartTouch 7.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

ROOT = 1000
"""Parent id of the homepages and of the rooms and floors on the panel's top level; also the id
of the main homepage."""


@dataclass(frozen=True)
class ControlType:
    function_code: int
    min_columns: int
    min_rows: int
    color_scheme: int
    row_setting: bool
    max_page_columns: int = 0
    """The most columns a page may have for the type to be placed on it (0: any)."""


@dataclass(frozen=True)
class Functions:
    """A list of functions kept in the module instances of one channel."""

    key: str
    """``alarms``, ``logic_functions``, ``scene_actuators``, ``time_programs`` or
    ``rtc_internals``."""
    channel: int
    template: str
    """The default name, ``{}`` standing for its number."""
    offset: int = 0
    """The id of the first instance minus the channel."""
    name: str | None = "ControlName"
    """The end of the name of the parameter holding an instance's name; None: the navigation
    data keeps it."""
    codes: tuple[int, ...] = ()
    """The FunctionCode an instance gets, per index (1 past the end)."""
    prerequisite: int = 0
    """How many first instances the others need: the first can be deleted only alone and is
    not copied, the others are named with ``(ext)``."""

    def code(self, index: int) -> int:
        return self.codes[index] if index < len(self.codes) else 1

    def default_name(self, number: int) -> str:
        name = self.template.format(number)
        return (
            f"{name} (ext)"
            if self.prerequisite and number > self.prerequisite
            else name
        )


_ALARMS = Functions("alarms", 5200, "Message {}", offset=1)
_LOGIC = Functions("logic_functions", 5100, "Channel {}", name="ChannelName")
_SCENES = Functions("scene_actuators", 5300, "Actuator {}")
_TIME_PROGRAMS = Functions("time_programs", 4300, "Time program {}")

SYSTEM_SETTINGS = 4400
INPUTS = 4201
DOOR_COMMUNICATION = 4200
INFORMATION = 4500
PRESENCE_SIMULATION = 5010
RTC_INTERNAL = 5020
DASHBOARD = 100
"""The page link target of the SmartTouch 10's dashboard."""

# The page layouts of an FTS-Display by its PanelControlNumber: (columns, rows).
_FTS_GRIDS = {0: (1, 1), 1: (1, 2), 2: (2, 2), 3: (2, 1)}


@dataclass(frozen=True)
class Profile:
    key: str
    columns: int
    rows: int
    pages: tuple[int, int]
    """The channels of the pages besides the main homepage's, both included."""
    settings: tuple[int, ...]
    """The channels shown as plain settings, in order."""
    functions: tuple[Functions, ...]
    max_homepages: int
    """How many homepages (the main homepage included) the panel has at most."""
    home: int = ROOT
    """The channel of the main homepage."""
    page_offset: int = 0
    """A page's channel minus its id."""
    rooms: bool = False
    max_room_pages: int = 3
    max_floor_rooms: int = 15
    max_controls: int = 0
    """How many controls all pages have at most (0: no limit but the pages' own)."""
    controls: tuple[ControlType, ...] = ()
    """The control types; empty: those of the application's ``Ext-PT-CtrlDefaultSize``."""
    labels: dict[int, int] = field(default_factory=dict[int, int])
    """The value of ``Ext-PT-CtrlFunctionCode`` naming a type, where it is not its own."""
    row_setting: tuple[int, ...] = ()
    """The types that can get an extra row."""
    color_schemes: bool = True
    size_text: bool = False
    """A control's ``ControlSize`` names its rows and columns (``2x1``), else it adds columns to
    its type's."""
    main: str = "fixed"
    """``fixed``: the main homepage stays first and cannot be deleted; ``deletable``: it stays
    first but can be deleted; ``first``: the first page is the main homepage."""
    page_grid: str = ""
    """How a page's ``PanelControlNumber`` lays it out: ``columns`` (as many columns as it
    says, plus one), ``fts`` (one of four layouts), empty: not at all."""
    orientation: str = ""
    """The parameter choosing the vertical profile, ``P-{channel:X4}-{name}``."""
    vertical: Profile | None = None
    force_tag: bool = False
    """A project file of the same version is taken by the tags of its parameters, as one of
    an older version."""

    def page_id(self, channel: int) -> int:
        return channel - self.page_offset

    def page_channel(self, page_id: int) -> int:
        return page_id + self.page_offset

    def is_page(self, channel: int) -> bool:
        return channel == self.home or self.pages[0] <= channel <= self.pages[1]

    def page_grid_of(self, panel_control_number: int | None) -> tuple[int, int]:
        """The columns and rows of a page with the ``PanelControlNumber`` given."""
        if self.page_grid == "columns" and panel_control_number is not None:
            return min(panel_control_number + 1, self.columns), self.rows
        if self.page_grid == "fts" and panel_control_number is not None:
            return _FTS_GRIDS.get(panel_control_number, (1, 1))
        return self.columns, self.rows

    def functions_of(self, key: str) -> Functions | None:
        return next((f for f in self.functions if f.key == key), None)


def _types(
    rows: tuple[tuple[int, int, int, int], ...], row_setting: tuple[int, ...] = ()
) -> tuple[ControlType, ...]:
    return tuple(
        ControlType(fc, columns, min_rows, color, fc in row_setting)
        for fc, columns, min_rows, color in rows
    )


# Switch, rocker, dimmer, dimmer slider, RGBW, value slider, blind, fan, scene, display, RTC,
# page link, audio.
_TOUCH_TYPES = (
    (1, 1, 1, 1),
    (2, 1, 1, 1),
    (3, 1, 1, 1),
    (4, 2, 1, 1),
    (5, 1, 1, 1),
    (6, 2, 1, 0),
    (7, 1, 1, 2),
    (8, 1, 1, 3),
    (9, 1, 2, 4),
    (10, 1, 1, 0),
    (11, 1, 2, 3),
    (12, 1, 1, 0),
    (13, 1, 4, 0),
)
_TOUCH_ROW_SETTING = (5, 10)
# The type names of an IP-Touch whose Ext-PT-CtrlFunctionCode is numbered as on the SmartTouch 10.
_RENUMBERED_LABELS = {6: 12, 7: 6, 9: 11, 10: 13, 11: 7, 12: 15, 13: 14}

SMARTTOUCH_7 = Profile(
    "smarttouch_7",
    columns=4,
    rows=4,
    pages=(10100, 21100),
    settings=(
        SYSTEM_SETTINGS,
        _TIME_PROGRAMS.channel,
        DOOR_COMMUNICATION,
        PRESENCE_SIMULATION,
        RTC_INTERNAL,
    ),
    functions=(_ALARMS, _LOGIC, _SCENES),
    max_homepages=10,
    rooms=True,
    row_setting=_TOUCH_ROW_SETTING,
)

SMARTTOUCH_10 = Profile(
    "smarttouch_10",
    columns=6,
    rows=3,
    pages=(10100, 21100),
    settings=(SYSTEM_SETTINGS, DOOR_COMMUNICATION, INPUTS, PRESENCE_SIMULATION),
    functions=(
        _ALARMS,
        _LOGIC,
        _SCENES,
        _TIME_PROGRAMS,
        Functions(
            "rtc_internals",
            RTC_INTERNAL,
            "RTC {}",
            name=None,
            codes=(1, 2, 2),
            prerequisite=1,
        ),
    ),
    max_homepages=10,
    rooms=True,
    color_schemes=False,
    size_text=True,
)

_IP_TOUCH_FUNCTIONS = (
    _ALARMS,
    _LOGIC,
    _SCENES,
    Functions("rtc_internals", RTC_INTERNAL, "Internal RTC {}", name=None),
)

IP_TOUCH_7 = Profile(
    "ip_touch_7",
    columns=4,
    rows=4,
    pages=(1100, 1700),
    settings=(
        SYSTEM_SETTINGS,
        _TIME_PROGRAMS.channel,
        DOOR_COMMUNICATION,
        PRESENCE_SIMULATION,
    ),
    functions=_IP_TOUCH_FUNCTIONS,
    max_homepages=8,
    max_controls=64,
    controls=_types(_TOUCH_TYPES, _TOUCH_ROW_SETTING),
    row_setting=_TOUCH_ROW_SETTING,
)

IP_TOUCH_10 = replace(
    IP_TOUCH_7, key="ip_touch_10", columns=5, rows=5, max_controls=100
)

ROOMTOUCH_VERTICAL = Profile(
    "roomtouch_vertical",
    columns=1,
    rows=10,
    home=2000,
    pages=(2100, 2500),
    page_offset=1000,
    settings=(
        SYSTEM_SETTINGS,
        _TIME_PROGRAMS.channel,
        DOOR_COMMUNICATION,
        RTC_INTERNAL,
    ),
    functions=(_ALARMS, _LOGIC, _SCENES),
    max_homepages=6,
    max_controls=30,
    # Switch .. scene, display, RTC, split unit, audio: one cell each; on a landscape page
    # the scene needs at most two columns, RTC, split unit and audio one.
    controls=tuple(
        ControlType(fc, 1, 1, 0, False, {9: 2, 11: 1, 12: 1, 13: 1}.get(fc, 0))
        for fc in range(1, 14)
    ),
    color_schemes=False,
    main="deletable",
)

ROOMTOUCH = replace(
    ROOMTOUCH_VERTICAL,
    key="roomtouch",
    columns=3,
    rows=1,
    home=ROOT,
    pages=(1100, 1900),
    page_offset=0,
    max_homepages=10,
    page_grid="columns",
    orientation=f"P-{SYSTEM_SETTINGS:04X}-PanelPresentation",
    vertical=ROOMTOUCH_VERTICAL,
)

FTS_DISPLAY = Profile(
    "fts_display",
    columns=2,
    rows=2,
    pages=(1100, 2100),
    settings=(SYSTEM_SETTINGS, DOOR_COMMUNICATION, INFORMATION),
    functions=(
        _LOGIC,
        _SCENES,
        Functions(
            "rtc_internals",
            RTC_INTERNAL,
            "RTC {}",
            name=None,
            codes=(1, 2),
            prerequisite=1,
        ),
    ),
    max_homepages=12,
    max_controls=12,
    controls=tuple(ControlType(fc, 1, 1, 0, False) for fc in range(1, 14)),
    color_schemes=False,
    main="first",
    page_grid="fts",
)

_APPLICATION = re.compile(r"^M-(0002|0007)_A-([0-9A-F]{4})-([0-9A-F]{2})-")


def family_of(application_id: str) -> Profile | None:
    """The panel family of an application program of Busch-Jaeger (or ABB) the configuration
    supports, by its number and version; None for any other."""
    match = _APPLICATION.match(application_id)
    if match is None:
        return None
    number, version = match[2], int(match[3], 16)
    match number:
        case "6136" if version in (0x32, 0x33):
            return SMARTTOUCH_7
        case "6136" if 0x50 <= version <= 0x77:
            return replace(SMARTTOUCH_10, force_tag=version >= 0x70)
        case "8236" if version in (0x20, 0x21):
            return IP_TOUCH_7
        case "8236" if version in (0x30, 0x31):
            return replace(IP_TOUCH_7, labels=_RENUMBERED_LABELS)
        case "8237" if version in (0x10, 0x11):
            return IP_TOUCH_10
        case "8237" if version in (0x20, 0x21):
            return replace(IP_TOUCH_10, labels=_RENUMBERED_LABELS)
        case "4110" if version in (0x10, 0x11, 0x20, 0x21):
            return ROOMTOUCH
        case "4352" if version in (0x10, 0x20):
            return FTS_DISPLAY
        case _:
            return None


def profile_of(application_id: str) -> Profile:
    """The family of an application, a SmartTouch 7 for one of no family."""
    return family_of(application_id) or SMARTTOUCH_7
