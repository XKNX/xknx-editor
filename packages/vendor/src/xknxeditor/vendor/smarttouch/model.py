"""The SmartTouch panel kept in an application's parameters: read it, and turn each change into
the ordered parameter edits that make it.

A :class:`SmartTouch` is a snapshot of one device's parameter state. Each operation returns edits
``(ref id, value)`` in the order they have to be applied: a gate (a page's ``FunctionCode``, a
``ModuleExists`` ref, a module's ``FunctionCode``) comes before the parameters it switches on. A
deletion's edits also reach parameters that are not active: they are set as they are, without
checks or calculations. Build a new snapshot after the edits are applied.

A change the panel does not allow raises :class:`SmartTouchError`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property, partial
from typing import ClassVar

from xknxeditor.namespaces.intermediate import Access, ApplicationProgram

from .layout import Layout, Ref, Slot, Texts, layout, satisfies
from .profile import (
    DASHBOARD,
    DOOR_COMMUNICATION,
    ROOT,
    SYSTEM_SETTINGS,
    Functions,
    Profile,
    profile_of,
)

FLOORS = 3000
ROOMS = 10000
LOGIC_FUNCTIONS = 5100
ALARMS = 5200
SCENE_ACTUATORS = 5300
TIME_PROGRAMS = 4300
NAME_BYTES = 36
# Pages of these types; on an FTS-Display the first page is a homepage, the others pages.
_HOMEPAGE_TYPE, _PAGE_TYPE = "10", "50"
_SIZE = re.compile(r"(\d+)\s*[xX]\s*(\d+)")

Values = Callable[[str], str | None]
Active = Callable[[str], bool]
Edits = list[tuple[str, str]]

# The end of the name of a range's minimum or maximum, e.g. ``_Min``, ``-2Max``.
_RANGE_END = re.compile(r"[\-_]\d*(Min|Max)$")
_SPECIAL = re.compile(r"^(P-[0-9A-F]{4}(?:-[0-9A-F]{4})?-)(.*)$")
_LOCKED_TYPES = ("Ext-PT-CtrlFunctionCode", "Ext-PT-FRPFunctionCode")
# What a copy of an item leaves out: where it is and the gates of its children.
_NOT_COPIED = re.compile(
    r"-(ControlId|ParentId|ChannelLength|ObjectIndex|ChannelOffset|Position|PositionX"
    r"|PositionY)$|ModuleExists"
)


class SmartTouchError(ValueError):
    """A change the panel does not allow. ``key`` names the rule and ``values`` the values its
    message is formatted with, so that a user interface can word it in its own language;
    ``str()`` is the message in English."""

    MESSAGES: ClassVar[dict[str, str]] = {
        "name_too_long": "The name {name!r} is longer than {limit} bytes",
        "off_grid": "Position {position} is not on the page's grid",
        "does_not_fit": (
            "A control of {columns} x {rows} cells does not fit at position {position}"
        ),
        "overlaps": "The place overlaps the control {name!r}",
        "too_wide": "The control {name!r} cannot be {columns} columns wide",
        "no_size": "The control {name!r} cannot be {columns} x {rows} cells",
        "page_columns": "The control needs a page of at most {limit} columns",
        "layout_locked": "The page's layout can change only while it has no controls",
        "prerequisite": "{name} can be deleted only while it is the only one",
        "no_link_target": "No page {page} to link to",
        "minimum_above_maximum": "{parameter}: A minimum must not be above its maximum",
        "homepages": "A panel has at most {limit} homepages",
        "room_pages": "A room has at most {limit} pages",
        "floor_rooms": "A floor has at most {limit} rooms",
        "page_controls": "A page has at most {limit} controls",
        "controls": "A panel has at most {limit} controls",
        "page_channels": "All page channels are in use",
        "modules": "All modules of channel {channel} are in use",
    }
    LIMITS: ClassVar[frozenset[str]] = frozenset(
        (
            "homepages",
            "room_pages",
            "floor_rooms",
            "page_controls",
            "controls",
            "page_channels",
            "modules",
        )
    )
    """The keys of the limits of the panel."""

    def __init__(self, key: str, **values: str | int) -> None:
        super().__init__(self.MESSAGES[key].format(**values))
        self.key = key
        self.values = values


@dataclass(frozen=True)
class Control:
    """A control on a page's grid; ``position`` is ``row * columns + column``."""

    id: int
    page: int
    slot: int
    function_code: int
    name: str
    position: int
    columns: int
    rows: int
    color_scheme: int
    instance: str


@dataclass(frozen=True)
class Page:
    id: int
    parent: int
    name: str
    position: int
    controls: tuple[Control, ...]


@dataclass(frozen=True)
class Room:
    id: int
    parent: int
    name: str
    position: int
    instance: str
    pages: tuple[Page, ...]


@dataclass(frozen=True)
class Floor:
    id: int
    name: str
    position: int
    instance: str
    rooms: tuple[Room, ...]


@dataclass(frozen=True)
class Function:
    """A fault/alarm message, logic function, scene actuator, time program or internal RTC."""

    id: int
    name: str
    function_code: int
    instance: str


@dataclass(frozen=True)
class Group:
    """A channel without modules, shown as its active parameters."""

    number: int
    text: str
    refs: tuple[str, ...]


@dataclass(frozen=True)
class Panel:
    homepages: tuple[Page, ...]
    rooms: tuple[Room, ...]
    floors: tuple[Floor, ...]
    alarms: tuple[Function, ...]
    logic_functions: tuple[Function, ...]
    scene_actuators: tuple[Function, ...]
    settings: tuple[Group, ...]
    alarms_enabled: bool
    door_communication: bool
    orphans: tuple[Page | Room, ...]
    """Pages and rooms whose parent does not exist."""
    time_programs: tuple[Function, ...] = ()
    rtc_internals: tuple[Function, ...] = ()


def cells(position: int, columns: int, rows: int, width: int) -> set[int]:
    """The cells a control occupies on a grid ``width`` cells wide."""
    return {position + c + r * width for c in range(columns) for r in range(rows)}


def _int(value: str | None, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


class SmartTouch:
    """The panel of one device: ``value`` gives a ref's current value (None when its module
    instance does not exist), ``active`` whether the ref is active in the current state;
    ``names`` the names the navigation data keeps of functions without a name parameter, by
    their id."""

    def __init__(
        self,
        program: ApplicationProgram,
        value: Values,
        active: Active,
        names: Mapping[int, str] | None = None,
    ) -> None:
        self.program = program
        self.layout: Layout = layout(program)
        self.texts = Texts(program)
        self._value = value
        self._active = active
        self._names = names or {}
        self.family: Profile = profile_of(program.id)
        """The panel's family; :attr:`profile` is the one of its orientation."""
        self.profile: Profile = self.family
        vertical, ref = self.family.vertical, self.orientation_ref
        if vertical is not None and ref is not None and self._value(ref) == "1":
            self.profile = vertical

    @property
    def orientation_ref(self) -> str | None:
        """The active parameter that chooses whether the panel is mounted upright."""
        return next(
            (
                r
                for r in self.layout.by_name.get(self.family.orientation, [])
                if self._active(r)
            ),
            None,
        )

    @property
    def vertical(self) -> bool:
        return self.profile is not self.family

    # -- reading ---------------------------------------------------------------------------

    def _app(self, channel: int, special: str) -> str | None:
        """The first active application ref named ``P-{channel:X4}-{special}``."""
        return next(
            (r for r in self.layout.named(channel, special) if self._active(r)), None
        )

    def _special(self, slot: Slot, suffix: str) -> str | None:
        """The first active ref of a module instance whose parameter name ends with ``suffix``."""
        return next(
            (r for r in self.layout.suffixed(slot, suffix) if self._active(r)), None
        )

    def _read(self, ref: str | None, default: int = 0) -> int:
        return _int(self._value(ref) if ref is not None else None, default)

    def _text(self, ref: str | None) -> str:
        value = self._value(ref) if ref is not None else None
        return value or ""

    def _slot_on(self, slot: Slot) -> bool:
        return (
            self._active(slot.module_exists) and self._value(slot.module_exists) == "1"
        )

    def _page_ref(self, page_id: int, special: str) -> str | None:
        return self._app(self.profile.page_channel(page_id), special)

    def _size_choices(self, ref_id: str) -> dict[int, tuple[int, int]]:
        """The columns and rows each value of a ``ControlSize`` that names them gives."""
        info = self._ref_info(ref_id)
        found: dict[int, tuple[int, int]] = {}
        for value, text in zip(info.enum_values, info.enum_texts, strict=False):
            match = _SIZE.fullmatch(text.strip())
            if match is not None:
                found[value] = (int(match[2]), int(match[1]))
        return found

    def _size(self, slot: Slot, function_code: int) -> tuple[int, int]:
        kind = self.layout.controls.get(function_code)
        least = (kind.min_columns, kind.min_rows) if kind else (1, 1)
        size = self._special(slot, "ControlSize")
        if self.profile.size_text:
            if size is None:
                return least
            return self._size_choices(size).get(self._read(size), least)
        row = self._special(slot, "ControlSizeRow")
        return least[0] + self._read(size), least[1] + self._read(row)

    def _page(self, channel: int) -> Page | None:
        fc = self._app(channel, "FunctionCode")
        if fc is None or self._value(fc) != "1":
            return None
        page_id = self.profile.page_id(channel)
        controls: list[Control] = []
        for n, slot in enumerate(self.layout.channels[channel].slots, 1):
            if not self._slot_on(slot):
                continue
            function_code = self._read(self._special(slot, "FunctionCode"))
            if function_code == 0:
                continue
            columns, rows = self._size(slot, function_code)
            controls.append(
                Control(
                    page_id + 10 + n,
                    page_id,
                    n,
                    function_code,
                    self._text(self._special(slot, "ControlName")),
                    self._read(self._special(slot, "Position")),
                    columns,
                    rows,
                    self._read(self._special(slot, "ColorScheme")),
                    slot.instance,
                )
            )
        return Page(
            page_id,
            self._read(self._app(channel, "ParentId"), ROOT),
            self._text(self._app(channel, "ControlName")),
            self._read(self._app(channel, "Position")),
            tuple(controls),
        )

    def grid(self, page_id: int) -> tuple[int, int]:
        """The columns and rows of a page."""
        profile = self.profile
        ref = (
            self._page_ref(page_id, "PanelControlNumber") if profile.page_grid else None
        )
        return profile.page_grid_of(None if ref is None else self._read(ref))

    def _modules(self, channel: int, exact: bool) -> Iterable[tuple[int, Slot, int]]:
        """The switched on module instances of a channel: their index, slot and FunctionCode
        (``exact``: only those with FunctionCode 1; else also those whose FunctionCode is 0, so
        that a function set to inactive can still be selected, changed and deleted)."""
        found = self.layout.channels.get(channel)
        for n, slot in enumerate(found.slots if found else ()):
            if not self._slot_on(slot):
                continue
            function_code = self._read(self._special(slot, "FunctionCode"))
            if function_code == 1 or not exact:
                yield n, slot, function_code

    def _functions(self, kind: Functions) -> tuple[Function, ...]:
        found: list[Function] = []
        for n, slot, function_code in self._modules(kind.channel, exact=False):
            item_id = kind.channel + kind.offset + n
            name = (
                self._names.get(item_id) or kind.default_name(n + 1)
                if kind.name is None
                else self._text(self._special(slot, kind.name))
            )
            found.append(Function(item_id, name, function_code, slot.instance))
        return tuple(found)

    def _pool(self) -> list[int]:
        """The page channels besides the main homepage's, in order."""
        low, high = self.profile.pages
        return [n for n in sorted(self.layout.channels) if low <= n <= high]

    @cached_property
    def panel(self) -> Panel:
        profile = self.profile
        pages = [
            page for number in self._pool() if (page := self._page(number)) is not None
        ]
        rooms: list[Room] = []
        for n, slot, _ in self._modules(ROOMS, exact=True):
            room_id = ROOMS + 1000 * n
            rooms.append(
                Room(
                    room_id,
                    self._read(self._special(slot, "ParentId"), ROOT),
                    self._text(self._special(slot, "ControlName")),
                    self._read(self._special(slot, "Position")),
                    slot.instance,
                    tuple(
                        sorted((p for p in pages if p.parent == room_id), key=_order)
                    ),
                )
            )
        floors: list[Floor] = []
        for n, slot, _ in self._modules(FLOORS, exact=True):
            floor_id = FLOORS + 1 + n
            floors.append(
                Floor(
                    floor_id,
                    self._text(self._special(slot, "ControlName")),
                    self._read(self._special(slot, "Position")),
                    slot.instance,
                    tuple(
                        sorted((r for r in rooms if r.parent == floor_id), key=_order)
                    ),
                )
            )
        main = (
            self._page(profile.home) if profile.home in self.layout.channels else None
        )
        parents = {ROOT, *(r.id for r in rooms)}
        alarms = self._app(ALARMS, "UseAlarmmessages")
        door = self._app(DOOR_COMMUNICATION, "UseDoorCommunication") or self._app(
            DOOR_COMMUNICATION, "Usdoco"
        )
        homepages = sorted((p for p in pages if p.parent == ROOT), key=_order)
        if main is not None:
            if profile.main == "first":
                homepages = sorted([main, *homepages], key=_order)
            else:
                homepages.insert(0, main)
        lists = {kind.key: self._functions(kind) for kind in profile.functions}
        return Panel(
            homepages=tuple(homepages),
            rooms=tuple(sorted((r for r in rooms if r.parent == ROOT), key=_order)),
            floors=tuple(sorted(floors, key=_order)),
            alarms=lists.get("alarms", ()),
            logic_functions=lists.get("logic_functions", ()),
            scene_actuators=lists.get("scene_actuators", ()),
            time_programs=lists.get("time_programs", ()),
            rtc_internals=lists.get("rtc_internals", ()),
            settings=tuple(
                Group(
                    n,
                    self.texts.channels.get(n, ""),
                    tuple(r for r in c.refs if self._active(r)),
                )
                for n in profile.settings
                if (c := self.layout.channels.get(n)) is not None
            ),
            alarms_enabled=alarms is not None and self._value(alarms) == "1",
            door_communication=door is not None and self._value(door) == "1",
            orphans=(
                *(p for p in pages if p.parent not in parents),
                *(
                    r
                    for r in rooms
                    if r.parent != ROOT and r.parent not in {f.id for f in floors}
                ),
            ),
        )

    @cached_property
    def _items(self) -> dict[int, Page | Room | Floor | Control | Function]:
        panel = self.panel
        items: dict[int, Page | Room | Floor | Control | Function] = {}
        rooms = [*panel.rooms, *(r for f in panel.floors for r in f.rooms)]
        rooms += [r for r in panel.orphans if isinstance(r, Room)]
        pages = [*panel.homepages, *(p for r in rooms for p in r.pages)]
        pages += [p for p in panel.orphans if isinstance(p, Page)]
        for item in (
            *panel.floors,
            *rooms,
            *pages,
            *(c for p in pages for c in p.controls),
            *self.functions(),
        ):
            items[item.id] = item
        return items

    def functions(self) -> tuple[Function, ...]:
        """Every function of the panel."""
        panel = self.panel
        return (
            *panel.alarms,
            *panel.logic_functions,
            *panel.scene_actuators,
            *panel.time_programs,
            *panel.rtc_internals,
        )

    def is_set_up(self) -> bool:
        """Whether the panel has its main homepage (where it may be deleted: any page)."""
        homepages = self.panel.homepages
        if self.profile.main == "fixed":
            return bool(homepages) and homepages[0].id == ROOT
        return bool(homepages)

    def main_homepage(self) -> Page | None:
        homepages = self.panel.homepages
        if not homepages:
            return None
        if self.profile.main == "first" or homepages[0].id == ROOT:
            return homepages[0]
        return None

    def control_count(self) -> int:
        """How many controls all pages of the panel have."""
        return sum(
            len(item.controls)
            for item in self._items.values()
            if isinstance(item, Page)
        )

    def item(self, item_id: int) -> Page | Room | Floor | Control | Function:
        found = self._items.get(item_id)
        if found is None:
            raise ValueError(f"No page, room, floor, control or function {item_id}")
        return found

    # -- where items live --------------------------------------------------------------------

    def _slot(self, item: Room | Floor | Control | Function) -> Slot:
        match item:
            case Control():
                channel = self.profile.page_channel(item.page)
                return self.layout.channels[channel].slots[item.slot - 1]
            case Room():
                return self.layout.channels[ROOMS].slots[(item.id - ROOMS) // 1000]
            case Floor():
                return self.layout.channels[FLOORS].slots[item.id - FLOORS - 1]
            case Function():
                kind = self.function_kind(item.id)
                slots = self.layout.channels[kind.channel].slots
                return slots[item.id - kind.channel - kind.offset]

    def function_kind(self, item_id: int) -> Functions:
        """The list a function's id belongs to."""
        for kind in self.profile.functions:
            channel = self.layout.channels.get(kind.channel)
            count = len(channel.slots) if channel is not None else 0
            if 0 <= item_id - kind.channel - kind.offset < count:
                return kind
        raise ValueError(f"{item_id} is no function")

    def function_channel(self, item_id: int) -> int:
        """The channel of a function."""
        return self.function_kind(item_id).channel

    def names_kept(self, item_id: int) -> bool:
        """Whether the navigation data keeps the name of the item, not a parameter."""
        item = self.item(item_id)
        return isinstance(item, Function) and self.function_kind(item.id).name is None

    def _position_ref(self, item: Page | Room | Floor) -> str | None:
        if isinstance(item, Page):
            return self._page_ref(item.id, "Position")
        return self._special(self._slot(item), "Position")

    def _name_ref(self, item: Page | Room | Floor | Control | Function) -> str | None:
        if isinstance(item, Page):
            return self._page_ref(item.id, "ControlName")
        if isinstance(item, Function):
            name = self.function_kind(item.id).name
            return None if name is None else self._special(self._slot(item), name)
        return self._special(self._slot(item), "ControlName")

    def _ref_info(self, ref_id: str) -> Ref:
        return self.layout.ref_of(ref_id)

    def _will_be_active(self, ref_id: str, plan: Mapping[str, str]) -> bool:
        """Whether a ref is active once the gate values of ``plan`` are set."""
        return any(
            all(
                satisfies(test, plan.get(gate, self._value(gate)))
                for gate, test in chain
            )
            for chain in self.layout.chains_of(ref_id)
        )

    def _planned(self, refs: Sequence[str], plan: Mapping[str, str], what: str) -> str:
        found = next((r for r in refs if self._will_be_active(r, plan)), None)
        if found is None:
            raise ValueError(f"The application has no parameter {what}")
        return found

    # -- checks ------------------------------------------------------------------------------

    def _check_name(self, ref_id: str, name: str) -> None:
        info = self._ref_info(ref_id)
        limit = info.text_bytes
        if limit is not None and info.parameter_name.endswith("ControlName"):
            limit = min(limit, NAME_BYTES)
        if limit is not None and len(name.encode()) > limit:
            raise SmartTouchError("name_too_long", name=name, limit=limit)

    def _check_place(
        self, page: Page, position: int, columns: int, rows: int, moving: int = 0
    ) -> None:
        width, height = self.grid(page.id)
        if not 0 <= position < width * height:
            raise SmartTouchError("off_grid", position=position)
        row, column = divmod(position, width)
        if column + columns > width or row + rows > height:
            raise SmartTouchError(
                "does_not_fit", columns=columns, rows=rows, position=position
            )
        used = cells(position, columns, rows, width)
        for other in page.controls:
            if other.id != moving and used & cells(
                other.position, other.columns, other.rows, width
            ):
                raise SmartTouchError("overlaps", name=other.name)

    def _page_of(self, item_id: int) -> Page:
        page = self.item(item_id)
        if not isinstance(page, Page):
            raise ValueError(f"{item_id} is not a page")
        return page

    def _control(self, item_id: int) -> Control:
        control = self.item(item_id)
        if not isinstance(control, Control):
            raise ValueError(f"{item_id} is not a control")
        return control

    # -- order of siblings -------------------------------------------------------------------

    def _children(
        self, parent: int, kind: type[Page | Room | Floor]
    ) -> list[Page | Room | Floor]:
        """The children of ``parent`` in the order their positions count: the homepages after
        the main homepage's place, on the top level the rooms before the floors."""
        panel = self.panel
        if parent == ROOT:
            if kind is Page:
                return list(panel.homepages)
            return [*panel.rooms, *panel.floors]
        owner = self.item(parent)
        if isinstance(owner, Room) and kind is Page:
            return list(owner.pages)
        if isinstance(owner, Floor) and kind is Room:
            return list(owner.rooms)
        raise ValueError(f"{parent} cannot hold a {kind.__name__.lower()}")

    def _numbered(
        self,
        parent: int,
        order: Sequence[Page | Room | Floor | str],
        kind: type[Page | Room | Floor],
    ) -> Edits:
        """Positions for children of ``kind`` in ``order`` (a str: the Position ref of a new
        child)."""
        # On the top level place 0 is the homepages' (and there the main homepage's, also
        # before it exists), unless the first page is the main homepage.
        main = bool(order) and isinstance(order[0], Page) and order[0].id == ROOT
        start = (
            1
            if parent == ROOT
            and not main
            and (kind is not Page or self.profile.main == "fixed")
            else 0
        )
        edits: Edits = []
        for n, child in enumerate(order, start):
            ref = child if isinstance(child, str) else self._position_ref(child)
            if ref is not None and self._value(ref) != str(n):
                edits.append((ref, str(n)))
        return edits

    @staticmethod
    def _default_name(base: str, taken: Iterable[str]) -> str:
        names = set(taken)
        n = 1
        while f"{base} {n}" in names:
            n += 1
        return f"{base} {n}"

    # -- pages, rooms and floors -------------------------------------------------------------

    def add_main_homepage(self, plan: Mapping[str, str] | None = None) -> Edits:
        """Create the main homepage, as the configuration does when it opens a new device;
        ``plan``: values set before, that the edits count on (a new orientation)."""
        if plan is None and self.main_homepage() is not None:
            raise ValueError("The main homepage exists already")
        home = self.profile.home
        planned = dict(plan or {})
        fc = self._planned(
            self.layout.named(home, "FunctionCode"), planned, "FunctionCode"
        )
        planned[fc] = "1"
        name = self._planned(
            self.layout.named(home, "ControlName"), planned, "ControlName"
        )
        control_id = self._planned(
            self.layout.named(home, "ControlId"), planned, "ControlId"
        )
        return [
            (fc, "1"),
            (control_id, str(ROOT)),
            (name, "Homepage"),
            *self._first_open(home, planned),
        ]

    def _first_open(self, channel: int, plan: Mapping[str, str]) -> Edits:
        """Mark a page with a layout of its own as opened, so that the configuration does not
        ask for its layout again."""
        if not self.profile.page_grid:
            return []
        ref = next(
            (
                r
                for r in self.layout.named(channel, "IsFirstOpen")
                if self._will_be_active(r, plan)
            ),
            None,
        )
        return [] if ref is None or self._value(ref) == "1" else [(ref, "1")]

    def _free_page(self) -> int | None:
        profile = self.profile
        channels = self._pool()
        if profile.main != "fixed" and profile.home in self.layout.channels:
            channels.insert(0, profile.home)
        for number in channels:
            fc = self._app(number, "FunctionCode")
            if fc is None:
                return None
            if self._value(fc) == "0":
                return number
        return None

    def _new_page(self, channel: int, parent: int, name: str) -> tuple[Edits, str]:
        """Edits switching on the page channel ``channel`` under ``parent``, and its Position
        ref."""
        layout = self.layout
        fc = self._planned(layout.named(channel, "FunctionCode"), {}, "FunctionCode")
        plan = {fc: "1"}

        def ref(special: str) -> str:
            return self._planned(layout.named(channel, special), plan, special)

        edits: Edits = [
            (fc, "1"),
            (ref("ControlId"), str(self.profile.page_id(channel))),
            (ref("ParentId"), str(parent)),
            *self._first_open(channel, plan),
        ]
        edits += [
            (s.module_exists, "0")
            for s in layout.channels[channel].slots
            if self._value(s.module_exists) not in (None, "0")
        ]
        self._check_name(ref("ControlName"), name)
        edits.append((ref("ControlName"), name))
        return edits, ref("Position")

    def _homepage_count(self, homepages: Sequence[Page | Room | Floor]) -> int:
        """How many homepages count against the limit: a main homepage that is fixed counts
        also before it exists."""
        if self.profile.main == "fixed":
            return 1 + sum(1 for p in homepages if p.id != ROOT)
        return len(homepages)

    def add_page(self, parent: int = ROOT, name: str | None = None) -> Edits:
        """Add a homepage (``parent`` ROOT) or a page of the room ``parent``."""
        profile = self.profile
        siblings = self._children(parent, Page)
        if parent == ROOT:
            if self._homepage_count(siblings) >= profile.max_homepages:
                raise SmartTouchError("homepages", limit=profile.max_homepages)
        elif len(siblings) >= profile.max_room_pages:
            raise SmartTouchError("room_pages", limit=profile.max_room_pages)
        channel = self._free_page()
        if channel is None:
            raise SmartTouchError("page_channels")
        if channel == profile.home and profile.main == "deletable":
            edits = self.add_main_homepage()
            if name is not None:
                self._check_name(edits[2][0], name)
                edits[2] = (edits[2][0], name)
            position = self._planned(
                self.layout.named(channel, "Position"), dict(edits), "Position"
            )
            return edits + self._numbered(parent, [position, *siblings], Page)
        base = "Homepage" if parent == ROOT and profile.rooms else "Page"
        edits, position = self._new_page(
            channel,
            parent,
            name
            if name is not None
            else self._default_name(base, (p.name for p in siblings)),
        )
        if profile.main == "first":
            ref = self._page_ref(profile.page_id(channel), "ControlType")
            wanted = _PAGE_TYPE if siblings else _HOMEPAGE_TYPE
            if ref is not None and self._value(ref) != wanted:
                edits.append((ref, wanted))
        return edits + self._numbered(parent, [*siblings, position], Page)

    def _activate(self, channel: int) -> tuple[int, Slot, Edits, dict[str, str]]:
        """Switch on the first free module of a channel: its index, slot, edits and plan."""
        found = self.layout.channels.get(channel)
        if found is None:
            raise ValueError(f"The application has no channel {channel}")
        for n, slot in enumerate(found.slots):
            if (
                self._active(slot.module_exists)
                and self._value(slot.module_exists) == "0"
            ):
                plan = {slot.module_exists: "1"}
                return n, slot, [(slot.module_exists, "1")], plan
        raise SmartTouchError("modules", channel=channel)

    def _new_module(
        self, channel: int, first_id: int, step: int, parent: int, name: str
    ) -> tuple[Edits, str, int]:
        """Edits switching on the first free module of a floor or room channel, its Position
        ref and its id."""
        n, slot, edits, plan = self._activate(channel)
        layout = self.layout
        fc = self._planned(layout.suffixed(slot, "FunctionCode"), plan, "FunctionCode")
        edits.append((fc, "1"))
        plan[fc] = "1"

        def ref(suffix: str) -> str:
            return self._planned(layout.suffixed(slot, suffix), plan, suffix)

        item_id = first_id + step * n
        edits += [(ref("ControlId"), str(item_id)), (ref("ParentId"), str(parent))]
        self._check_name(ref("ControlName"), name)
        edits.append((ref("ControlName"), name))
        return edits, ref("Position"), item_id

    def _check_rooms(self) -> None:
        if not self.profile.rooms:
            raise ValueError("The panel has no rooms and floors")

    def add_floor(self, name: str | None = None) -> Edits:
        self._check_rooms()
        siblings = self._children(ROOT, Floor)
        edits, position, _ = self._new_module(
            FLOORS,
            FLOORS + 1,
            1,
            ROOT,
            name
            if name is not None
            else self._default_name("Floor", (s.name for s in siblings)),
        )
        return edits + self._numbered(ROOT, [*siblings, position], Floor)

    def add_room(
        self, parent: int = ROOT, name: str | None = None, first_page: bool = True
    ) -> Edits:
        """Add a room on the top level or to the floor ``parent``, with its first page when a
        page channel is free (and ``first_page``)."""
        self._check_rooms()
        siblings = self._children(parent, Room)
        limit = self.profile.max_floor_rooms
        if parent != ROOT and len(siblings) >= limit:
            raise SmartTouchError("floor_rooms", limit=limit)
        edits, position, room_id = self._new_module(
            ROOMS,
            ROOMS,
            1000,
            parent,
            name
            if name is not None
            else self._default_name("Room", (s.name for s in siblings)),
        )
        rooms = [s for s in siblings if isinstance(s, Room)]
        rest = [s for s in siblings if not isinstance(s, Room)]
        edits += self._numbered(parent, [*rooms, position, *rest], Room)
        channel = self._free_page() if first_page else None
        if channel is not None:
            page, page_position = self._new_page(channel, room_id, "Page 1")
            edits += page
            if self._value(page_position) != "0":
                edits.append((page_position, "0"))
        return edits

    def rename(self, item_id: int, name: str) -> Edits:
        """Rename a page, room, floor, control or function."""
        ref = self._name_ref(self.item(item_id))
        if ref is None:
            raise ValueError(f"{item_id} has no name parameter")
        self._check_name(ref, name)
        return [] if self._value(ref) == name else [(ref, name)]

    def move(self, item_id: int, index: int, parent: int | None = None) -> Edits:
        """Move a page, room or floor to ``index`` among the children of its kind of ``parent``
        (default: its own parent): homepages count the main homepage at 0."""
        item = self.item(item_id)
        profile = self.profile
        if not isinstance(item, (Page, Room, Floor)) or (
            item.id == ROOT and profile.main != "first"
        ):
            raise ValueError(f"{item_id} cannot be moved")
        kind = type(item)
        old = ROOT if isinstance(item, Floor) else item.parent
        new = old if parent is None else parent
        if isinstance(item, Floor) and new != ROOT:
            raise ValueError("Floors are on the top level")
        siblings = [s for s in self._children(new, kind) if s.id != item.id]
        same = [s for s in siblings if isinstance(s, kind)]
        if new != old:
            homepages = self._homepage_count(same)
            if (
                isinstance(item, Page)
                and new == ROOT
                and homepages >= profile.max_homepages
            ):
                raise SmartTouchError("homepages", limit=profile.max_homepages)
            if (
                isinstance(item, Page)
                and new != ROOT
                and len(same) >= profile.max_room_pages
            ):
                raise SmartTouchError("room_pages", limit=profile.max_room_pages)
            if (
                isinstance(item, Room)
                and new != ROOT
                and len(same) >= profile.max_floor_rooms
            ):
                raise SmartTouchError("floor_rooms", limit=profile.max_floor_rooms)
        first = int(profile.main != "first" and any(s.id == ROOT for s in same))
        if not first <= index <= len(same):
            raise ValueError(f"Index {index} is out of range {first}..{len(same)}")
        same.insert(index, item)
        order = [*same, *(s for s in siblings if not isinstance(s, kind))]
        if isinstance(item, Floor):
            order = [*(s for s in siblings if isinstance(s, Room)), *same]
        edits: Edits = []
        if new != old:
            ref = (
                self._page_ref(item.id, "ParentId")
                if isinstance(item, Page)
                else self._special(self._slot(item), "ParentId")
            )
            if ref is None:
                raise ValueError(f"{item_id} has no ParentId parameter")
            edits.append((ref, str(new)))
            # An orphan's parent does not exist or holds other items: there are no siblings to
            # number.
            if self._holds(old, kind):
                edits += self._numbered(
                    old,
                    [s for s in self._children(old, kind) if s.id != item.id],
                    kind,
                )
        edits += self._numbered(new, order, kind)
        if profile.main == "first" and new == ROOT:
            edits += self._page_types([p for p in same if isinstance(p, Page)])
        return edits

    def _page_types(self, homepages: Sequence[Page]) -> Edits:
        """The first page a homepage, the others pages."""
        edits: Edits = []
        for n, page in enumerate(homepages):
            ref = self._page_ref(page.id, "ControlType")
            wanted = _HOMEPAGE_TYPE if n == 0 else _PAGE_TYPE
            if ref is not None and self._value(ref) != wanted:
                edits.append((ref, wanted))
        return edits

    def _holds(self, parent: int, kind: type[Page | Room | Floor]) -> bool:
        """Whether ``parent`` exists and items of ``kind`` can be in it."""
        owner = Room if kind is Page else Floor
        return parent == ROOT or isinstance(self._items.get(parent), owner)

    # -- deleting ----------------------------------------------------------------------------

    def _scope(self, item: Page | Room | Floor | Control | Function) -> list[str]:
        """The refs an item's deletion sets back, its children's first."""
        match item:
            case Page():
                refs = [r for c in item.controls for r in self._scope(c)]
                channel = self.layout.channels[self.profile.page_channel(item.id)]
                return refs + list(channel.refs)
            case Room() | Floor():
                children = item.pages if isinstance(item, Room) else item.rooms
                refs = [r for c in children for r in self._scope(c)]
            case Control() | Function():
                refs = []
        slot = self._slot(item)
        return [*refs, *self.layout.instance_refs(slot), slot.module_exists]

    def _reset(self, refs: Iterable[str]) -> Edits:
        """The refs whose value is not their default, set back to it: active or not, also those
        the configuration never writes, as a slot never used has them."""
        values: dict[str, str] = {}
        for ref in refs:
            value = self._value(ref)
            default = self._ref_info(ref).default
            if ref not in values and value is not None and value != default:
                values[ref] = default
        return list(values.items())

    def delete(self, item_id: int) -> Edits:
        """Delete a page, room, floor, control or function with everything in it: every
        parameter of it goes back to its default (also those not active now, so that its slot
        is used again with the defaults), its gates are switched off, and its siblings are
        numbered anew. The edits are set as they are, without checks or calculations."""
        item = self.item(item_id)
        main = self.main_homepage()
        if main is not None and item.id == main.id and self.profile.main != "deletable":
            raise ValueError("The main homepage cannot be deleted")
        if isinstance(item, Function):
            self._check_prerequisite(item)
        edits = self._reset(self._scope(item))
        if isinstance(item, (Page, Room, Floor)):
            parent = ROOT if isinstance(item, Floor) else item.parent
            kind = type(item)
            if self._holds(parent, kind):
                edits += self._numbered(
                    parent,
                    [s for s in self._children(parent, kind) if s.id != item.id],
                    kind,
                )
        return edits

    def _check_prerequisite(self, item: Function) -> None:
        """Refuse to delete a function the others of its list need."""
        kind = self.function_kind(item.id)
        index = item.id - kind.channel - kind.offset
        others = [
            f
            for f in self.functions()
            if f.id != item.id and self.function_kind(f.id) is kind
        ]
        if index < kind.prerequisite and others:
            raise SmartTouchError("prerequisite", name=item.name)

    def copyable(self, item_id: int) -> bool:
        """Whether the item can be copied: not a function the others of its list need."""
        item = self.item(item_id)
        if not isinstance(item, Function):
            return True
        kind = self.function_kind(item.id)
        return item.id - kind.channel - kind.offset >= kind.prerequisite

    def clear_all(self, keep_mounting: bool = True) -> Edits:
        """Every parameter of the application and of its module instances back to its
        default, set as they are (see :meth:`delete`); the mounting position stays unless
        not ``keep_mounting`` (a project file sets its own)."""
        layout = self.layout
        kept = self.orientation_ref if keep_mounting else None
        return self._reset(
            (
                *(r for r in layout.order if r != kept),
                *(
                    ref
                    for channel in layout.channels.values()
                    for slot in channel.slots
                    for ref in layout.instance_refs(slot)
                ),
            )
        )

    def repair(self) -> Edits:
        """The edits that give the parameters the configuration keeps itself the values the
        panel reads: first a switched on room or floor whose FunctionCode is not 1 gets 1 (it
        is not on the panel before), then, once none is left, every page, room, floor, control
        and function its own ControlId. Apply them and ask again until there are none."""
        edits: Edits = []
        for number in (FLOORS, ROOMS):
            channel = self.layout.channels.get(number)
            for slot in channel.slots if channel else ():
                code = self._special(slot, "FunctionCode")
                if (
                    self._slot_on(slot)
                    and code is not None
                    and self._value(code) != "1"
                ):
                    edits.append((code, "1"))
        if edits:
            return edits
        for item in self._items.values():
            ref = (
                self._page_ref(item.id, "ControlId")
                if isinstance(item, Page)
                else self._special(self._slot(item), "ControlId")
            )
            if ref is not None and self._value(ref) != str(item.id):
                edits.append((ref, str(item.id)))
        return edits

    def copy_values(self, source_id: int, target_id: int) -> Edits:
        """The values of the item ``source_id`` its copy ``target_id`` (an item of the same kind)
        takes, set as they are: its parameters (a page's own, not those of its controls), but
        not where it is, nor the gates of its children, nor what the application fixes or
        computes."""
        source, target = self.item(source_id), self.item(target_id)
        if type(source) is not type(target):
            raise ValueError(f"{target_id} is no copy of {source_id}")
        pairs: list[tuple[str, str, Ref]] = []
        if isinstance(source, Page):
            mine = self.profile.page_channel(source.id)
            head = f"P-{mine:04X}-"
            other = f"P-{self.profile.page_channel(target.id):04X}-"
            seen: dict[str, int] = {}
            for ref_id in self.layout.channels[mine].refs:
                ref = self.layout.refs[ref_id]
                if not ref.name.startswith(head):
                    continue
                name = other + ref.name[len(head) :]
                n = seen[name] = seen.get(name, -1) + 1
                found = self.layout.by_name.get(name, [])
                if n < len(found):
                    pairs.append((ref_id, found[n], ref))
        else:
            assert not isinstance(target, Page)
            mine, theirs = self._slot(source), self._slot(target)
            if mine.definition != theirs.definition:
                raise ValueError(f"{target_id} is no copy of {source_id}")
            for ref_id in self.layout.instance_refs(mine):
                ref = self.layout.definition_ref(mine, ref_id)
                pairs.append((ref_id, theirs.qualify(ref.id), ref))
        edits: Edits = []
        for mine_id, theirs_id, ref in pairs:
            value = self._value(mine_id)
            if (
                value is not None
                and copied(ref)
                and self._value(theirs_id) not in (None, value)
            ):
                edits.append((theirs_id, value))
        return edits

    # -- controls ----------------------------------------------------------------------------

    def add_control(
        self,
        page_id: int,
        function_code: int,
        position: int,
        name: str | None = None,
        size: tuple[int, int] | None = None,
    ) -> Edits:
        """Add a control of type ``function_code`` at ``position`` of a page; ``size`` (columns,
        rows) is the size it has to fit with, if not that of its type."""
        page = self._page_of(page_id)
        kind = self.layout.controls.get(function_code)
        if kind is None:
            raise ValueError(f"Unknown control type {function_code}")
        profile = self.profile
        if profile.max_controls and self.control_count() >= profile.max_controls:
            raise SmartTouchError("controls", limit=profile.max_controls)
        if kind.max_page_columns and self.grid(page.id)[0] > kind.max_page_columns:
            raise SmartTouchError("page_columns", limit=kind.max_page_columns)
        channel = self.layout.channels[profile.page_channel(page.id)]
        found = next(
            (
                (n, s)
                for n, s in enumerate(channel.slots, 1)
                if self._active(s.module_exists) and self._value(s.module_exists) == "0"
            ),
            None,
        )
        edits: Edits = []
        plan: dict[str, str] = {}
        if found is None:
            used = {c.slot for c in page.controls}
            found = next(
                (
                    (n, s)
                    for n, s in enumerate(channel.slots, 1)
                    if n not in used and self._slot_on(s)
                ),
                None,
            )
            if found is None:
                raise SmartTouchError("page_controls", limit=len(channel.slots))
        else:
            edits.append((found[1].module_exists, "1"))
            plan[found[1].module_exists] = "1"
        n, slot = found
        suffixed = self.layout.suffixed
        fc = self._planned(suffixed(slot, "FunctionCode"), plan, "FunctionCode")
        plan[fc] = str(function_code)

        def ref(suffix: str) -> str:
            return self._planned(suffixed(slot, suffix), plan, suffix)

        def planned(suffix: str) -> str | None:
            return next(
                (r for r in suffixed(slot, suffix) if self._will_be_active(r, plan)),
                None,
            )

        def default(suffix: str) -> int:
            found = planned(suffix)
            return 0 if found is None else _int(self._ref_info(found).default)

        if size is None and profile.size_text:
            found = planned("ControlSize")
            least = (kind.min_columns, kind.min_rows)
            size = (
                least
                if found is None
                else self._size_choices(found).get(default("ControlSize"), least)
            )
        columns, rows = size or (
            kind.min_columns + default("ControlSize"),
            kind.min_rows + default("ControlSizeRow"),
        )
        self._check_place(page, position, columns, rows)
        edits += [
            (fc, str(function_code)),
            (ref("ControlId"), str(page.id + 10 + n)),
            (ref("ParentId"), str(page.id)),
            (ref("Position"), str(position)),
        ]
        if name is not None:
            self._check_name(ref("ControlName"), name)
            edits.append((ref("ControlName"), name))
        return edits

    def check_grid(self, page_id: int) -> None:
        """Raise ValueError when a control of a page leaves the grid or overlaps another, e.g.
        after an option gave it an extra row."""
        page = self._page_of(page_id)
        for c in page.controls:
            self._check_place(page, c.position, c.columns, c.rows, c.id)

    def move_control(self, control_id: int, position: int) -> Edits:
        control = self._control(control_id)
        page = self._page_of(control.page)
        self._check_place(page, position, control.columns, control.rows, control.id)
        ref = self._special(self._slot(control), "Position")
        if ref is None:
            raise ValueError(f"{control_id} has no Position parameter")
        return [] if control.position == position else [(ref, str(position))]

    def resize_control(
        self, control_id: int, columns: int, rows: int | None = None
    ) -> Edits:
        """Make a control ``columns`` cells wide (and ``rows`` high where its size names
        both), as far as its type allows."""
        control = self._control(control_id)
        ref = self._special(self._slot(control), "ControlSize")
        if ref is None:
            raise ValueError(f"The control {control.name!r} has a fixed size")
        if self.profile.size_text:
            rows = control.rows if rows is None else rows
            value = next(
                (
                    v
                    for v, size in self._size_choices(ref).items()
                    if size == (columns, rows)
                ),
                None,
            )
            if value is None:
                raise SmartTouchError(
                    "no_size", name=control.name, columns=columns, rows=rows
                )
        else:
            if rows is not None and rows != control.rows:
                raise SmartTouchError(
                    "no_size", name=control.name, columns=columns, rows=rows
                )
            rows = control.rows
            value = columns - (control.columns - self._read(ref))
            if value not in self._ref_info(ref).enum_values:
                raise SmartTouchError("too_wide", name=control.name, columns=columns)
        page = self._page_of(control.page)
        self._check_place(page, control.position, columns, rows, control.id)
        return [] if self._read(ref) == value else [(ref, str(value))]

    def type_sizes(self, function_code: int) -> dict[int, tuple[int, int]]:
        """The sizes (columns, rows) by ``ControlSize`` value of a control type whose size names
        them; empty for any other."""
        channel = self.layout.channels.get(self.profile.home)
        if not self.profile.size_text or channel is None or not channel.slots:
            return {}
        slot = channel.slots[0]
        plan = {gate: test for gate, test in slot.chain if test is not None}
        plan[slot.module_exists] = "1"
        suffixed = self.layout.suffixed
        fc = self._planned(suffixed(slot, "FunctionCode"), plan, "FunctionCode")
        plan[fc] = str(function_code)
        ref = next(
            (r for r in suffixed(slot, "ControlSize") if self._will_be_active(r, plan)),
            None,
        )
        return {} if ref is None else self._size_choices(ref)

    def size_value(self, control_id: int) -> int:
        """The value of a control's ``ControlSize`` (0 without)."""
        control = self._control(control_id)
        return self._read(self._special(self._slot(control), "ControlSize"))

    def sizes(self, control_id: int) -> list[tuple[int, int]]:
        """The sizes (columns, rows) a resize of the control is accepted with now."""
        control = self._control(control_id)
        width, height = self.grid(control.page)
        found: list[tuple[int, int]] = []
        for rows in range(1, height + 1) if self.profile.size_text else (control.rows,):
            for columns in range(1, width + 1):
                try:
                    self.resize_control(control.id, columns, rows)
                except ValueError:
                    continue
                found.append((columns, rows))
        return found

    # -- fault/alarm messages, logic functions, scene actuators --------------------------------

    def add_function(self, key: str, name: str | None = None) -> Edits:
        """Add a function to the list ``key`` (see :class:`Functions`). A list whose names the
        navigation data keeps gets none here."""
        kind = self.profile.functions_of(key)
        if kind is None:
            raise ValueError(f"The panel has no {key.replace('_', ' ')}")
        if key == "alarms" and not self.panel.alarms_enabled:
            raise ValueError("Fault and alarm messages are not enabled")
        n, slot, edits, plan = self._activate(kind.channel)
        suffixed = self.layout.suffixed
        fc = self._planned(suffixed(slot, "FunctionCode"), plan, "FunctionCode")
        code = str(kind.code(n))
        edits.append((fc, code))
        plan[fc] = code

        def ref(suffix: str) -> str:
            return self._planned(suffixed(slot, suffix), plan, suffix)

        edits += [
            (ref("ControlId"), str(kind.channel + kind.offset + n)),
            (ref("ParentId"), str(kind.channel)),
        ]
        if kind.name is None:
            return edits
        if name is None:
            taken = {
                f.name for f in self.functions() if self.function_kind(f.id) is kind
            }
            number = 1
            while kind.default_name(number) in taken:
                number += 1
            name = kind.default_name(number)
        self._check_name(ref(kind.name), name)
        edits.append((ref(kind.name), name))
        return edits

    def add_alarm(self, name: str | None = None) -> Edits:
        return self.add_function("alarms", name)

    def add_logic_function(self, name: str | None = None) -> Edits:
        return self.add_function("logic_functions", name)

    def add_scene_actuator(self, name: str | None = None) -> Edits:
        return self.add_function("scene_actuators", name)

    # -- editing a single parameter ------------------------------------------------------------

    def page_link_targets(self) -> list[int]:
        """The ids a page link may lead to."""
        panel = self.panel
        pages = [
            *panel.homepages,
            *(p for r in panel.rooms for p in r.pages),
            *(p for f in panel.floors for r in f.rooms for p in r.pages),
        ]
        targets = [ROOT, *(p.id for p in pages if p.id != ROOT), SYSTEM_SETTINGS]
        if self.dashboard_name:
            targets.append(DASHBOARD)
        targets.append(TIME_PROGRAMS)
        if panel.door_communication:
            targets.append(DOOR_COMMUNICATION)
        if panel.alarms_enabled:
            targets.append(ALARMS)
        return targets

    @property
    def dashboard_name(self) -> str:
        """The name of the dashboard a page link may lead to, empty without."""
        return self._text(self._app(SYSTEM_SETTINGS, "AsLinkPage"))

    def check_edit(self, ref_id: str, value: str) -> None:
        """Raise ValueError when the configuration would not let the user set ``ref_id`` to
        ``value`` (a parameter it keeps itself, a name too long, a page link to no page, a
        minimum above its maximum, a control size that does not fit)."""
        if ref_id not in self.layout.refs and self.layout.slot_of(ref_id) is None:
            raise ValueError(f"Unknown parameter {ref_id}")
        info = self._ref_info(ref_id)
        name = info.parameter_name
        if (
            info.access in (Access.NONE, Access.READ)
            or not info.writable
            or name.endswith(("ModuleExists", "ParentId"))
            or ref_id == self.orientation_ref
            or info.type_name in _LOCKED_TYPES
            or re.search(r"ModuleExists\d*$", info.name)
        ):
            raise ValueError(
                f"{self.texts.parameter(info)} is kept by the configuration"
            )
        if info.text_bytes is not None:
            self._check_name(ref_id, value)
        if (
            name.endswith("LinkedPage")
            and _int(value, -1) not in self.page_link_targets()
        ):
            raise SmartTouchError("no_link_target", page=value)
        found = self.layout.slot_of(ref_id)
        if found is not None and name.endswith("ControlSize"):
            channel, n = found
            control = self._items.get(self.profile.page_id(channel.number) + 11 + n)
            if isinstance(control, Control):
                if self.profile.size_text:
                    size = self._size_choices(ref_id).get(_int(value))
                    if size is not None:
                        self.resize_control(control.id, *size)
                else:
                    self.resize_control(
                        control.id, control.columns - self._read(ref_id) + _int(value)
                    )
        if name.endswith("PanelControlNumber") and found is None:
            page = self._items.get(self.profile.page_id(_channel_of(info.name)))
            if isinstance(page, Page) and page.controls:
                raise SmartTouchError("layout_locked")
        end = _RANGE_END.search(name)
        if end is None or info.kind not in ("number", "float"):
            return
        partner = self._partner(ref_id, _range_partners(name))
        other = None if partner is None else self._value(partner)
        if other is None:
            return
        low, high = (value, other) if end[1] == "Min" else (other, value)
        try:
            refused = float(low) > float(high)
        except ValueError:
            return
        if refused:
            raise SmartTouchError(
                "minimum_above_maximum", parameter=self.texts.parameter(info)
            )

    def _partner(self, ref_id: str, names: Sequence[str]) -> str | None:
        """The first active ref with one of the parameter ``names``, in the module instance of
        ``ref_id`` (or among the application's refs)."""
        found = self.layout.slot_of(ref_id)
        if found is not None:
            channel, n = found
            slot = channel.slots[n]
            refs = [r for r in self.layout.instance_refs(slot) if r != ref_id]
            info: Callable[[str], Ref] = partial(self.layout.definition_ref, slot)
        else:
            refs = [r for r in self.layout.order if r != ref_id]
            info = self.layout.refs.__getitem__
        for wanted in names:
            for ref in refs:
                if info(ref).parameter_name == wanted and self._active(ref):
                    return ref
        return None


def copied(ref: Ref) -> bool:
    """Whether a copy of an item (or a favourite) takes the value of ``ref``."""
    return (
        ref.writable
        and "-oPtr_" not in ref.name
        and _NOT_COPIED.search(ref.parameter_name) is None
        and _NOT_COPIED.search(ref.name) is None
    )


def _range_partners(name: str) -> tuple[str, ...]:
    """The names the other end of the range ``name`` is a minimum or maximum of may have, the
    closest first: the end swapped and the leading ``Mi``/``Ma`` of the name with it
    (``P-0001-Miobva_Min`` and ``P-0001-Maobva_Max``, ``P-0001-Midiva_Min`` and
    ``P-0001-Madiva_Max``), else the end alone (``P-0001-Val_Min`` and ``P-0001-Val_Max``)."""
    end = _RANGE_END.search(name)
    if end is None:
        return ()
    mine, other = ("Mi", "Ma") if end[1] == "Min" else ("Ma", "Mi")
    swapped = name[: end.start(1)] + ("Max" if end[1] == "Min" else "Min")
    special = _SPECIAL.match(swapped)
    if special is not None and special[2].startswith(mine):
        return (f"{special[1]}{other}{special[2][len(mine) :]}", swapped)
    return (swapped,)


def _order(item: Page | Room | Floor) -> tuple[int, int]:
    return item.position, item.id


def _channel_of(name: str) -> int:
    """The channel of an application parameter named ``P-{channel:X4}-...``."""
    match = re.match(r"P-([0-9A-F]{4})-", name)
    return int(match[1], 16) if match is not None else 0
