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

ROOT = 1000
"""Parent id of the homepages and of the rooms and floors on the panel's top level; also the id
and channel of the main homepage."""
PAGE_CHANNELS = (10100, 21100)
"""The channel numbers of further homepages and room pages, both included."""
FLOORS = 3000
ROOMS = 10000
LOGIC_FUNCTIONS = 5100
ALARMS = 5200
SCENE_ACTUATORS = 5300
SYSTEM_SETTINGS = 4400
TIME_PROGRAMS = 4300
DOOR_COMMUNICATION = 4200
PRESENCE_SIMULATION = 5010
RTC_INTERNAL = 5020
SETTINGS = (
    SYSTEM_SETTINGS,
    TIME_PROGRAMS,
    DOOR_COMMUNICATION,
    PRESENCE_SIMULATION,
    RTC_INTERNAL,
)
COLUMNS = ROWS = 4
MAX_HOMEPAGES = 10
MAX_ROOM_PAGES = 3
MAX_FLOOR_ROOMS = 15
NAME_BYTES = 36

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
        "off_grid": "Position {position} is not on the 4 x 4 grid",
        "does_not_fit": (
            "A control of {columns} x {rows} cells does not fit at position {position}"
        ),
        "overlaps": "The place overlaps the control {name!r}",
        "too_wide": "The control {name!r} cannot be {columns} columns wide",
        "no_link_target": "No page {page} to link to",
        "minimum_above_maximum": "{parameter}: A minimum must not be above its maximum",
        "homepages": "A panel has at most {limit} homepages",
        "room_pages": "A room has at most {limit} pages",
        "floor_rooms": "A floor has at most {limit} rooms",
        "page_controls": "A page has at most {limit} controls",
        "page_channels": "All page channels are in use",
        "modules": "All modules of channel {channel} are in use",
    }
    LIMITS: ClassVar[frozenset[str]] = frozenset(
        (
            "homepages",
            "room_pages",
            "floor_rooms",
            "page_controls",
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
    """A control on a page's 4 x 4 grid; ``position`` is ``row * 4 + column``."""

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
    """A fault/alarm message, logic function or scene actuator."""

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


def cells(position: int, columns: int, rows: int) -> set[int]:
    """The grid cells a control occupies."""
    return {position + c + r * COLUMNS for c in range(columns) for r in range(rows)}


def _int(value: str | None, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


class SmartTouch:
    """The panel of one device: ``value`` gives a ref's current value (None when its module
    instance does not exist), ``active`` whether the ref is active in the current state."""

    def __init__(
        self, program: ApplicationProgram, value: Values, active: Active
    ) -> None:
        self.program = program
        self.layout: Layout = layout(program)
        self.texts = Texts(program)
        self._value = value
        self._active = active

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

    def _page(self, channel: int) -> Page | None:
        fc = self._app(channel, "FunctionCode")
        if fc is None or self._value(fc) != "1":
            return None
        controls: list[Control] = []
        for n, slot in enumerate(self.layout.channels[channel].slots, 1):
            if not self._slot_on(slot):
                continue
            function_code = self._read(self._special(slot, "FunctionCode"))
            if function_code == 0:
                continue
            kind = self.layout.controls.get(function_code)
            size = self._special(slot, "ControlSize")
            row = self._special(slot, "ControlSizeRow")
            controls.append(
                Control(
                    channel + 10 + n,
                    channel,
                    n,
                    function_code,
                    self._text(self._special(slot, "ControlName")),
                    self._read(self._special(slot, "Position")),
                    (kind.min_columns if kind else 1) + self._read(size),
                    (kind.min_rows if kind else 1) + self._read(row),
                    self._read(self._special(slot, "ColorScheme")),
                    slot.instance,
                )
            )
        return Page(
            channel,
            self._read(self._app(channel, "ParentId"), ROOT),
            self._text(self._app(channel, "ControlName")),
            self._read(self._app(channel, "Position")),
            tuple(controls),
        )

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

    def _functions(self, channel: int, offset: int, name: str) -> tuple[Function, ...]:
        return tuple(
            Function(
                channel + offset + n,
                self._text(self._special(slot, name)),
                function_code,
                slot.instance,
            )
            for n, slot, function_code in self._modules(channel, exact=False)
        )

    @cached_property
    def panel(self) -> Panel:
        pages = [
            page
            for number in sorted(self.layout.channels)
            if PAGE_CHANNELS[0] <= number <= PAGE_CHANNELS[1]
            and (page := self._page(number)) is not None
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
        main = self._page(ROOT) if ROOT in self.layout.channels else None
        parents = {ROOT, *(r.id for r in rooms)}
        alarms = self._app(ALARMS, "UseAlarmmessages")
        door = self._app(DOOR_COMMUNICATION, "UseDoorCommunication") or self._app(
            DOOR_COMMUNICATION, "Usdoco"
        )
        return Panel(
            homepages=(
                *((main,) if main else ()),
                *sorted((p for p in pages if p.parent == ROOT), key=_order),
            ),
            rooms=tuple(sorted((r for r in rooms if r.parent == ROOT), key=_order)),
            floors=tuple(sorted(floors, key=_order)),
            alarms=self._functions(ALARMS, 1, "ControlName"),
            logic_functions=self._functions(LOGIC_FUNCTIONS, 0, "ChannelName"),
            scene_actuators=self._functions(SCENE_ACTUATORS, 0, "ControlName"),
            settings=tuple(
                Group(
                    n,
                    self.texts.channels.get(n, ""),
                    tuple(r for r in c.refs if self._active(r)),
                )
                for n in SETTINGS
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
            *panel.alarms,
            *panel.logic_functions,
            *panel.scene_actuators,
        ):
            items[item.id] = item
        return items

    def item(self, item_id: int) -> Page | Room | Floor | Control | Function:
        found = self._items.get(item_id)
        if found is None:
            raise ValueError(f"No page, room, floor, control or function {item_id}")
        return found

    # -- where items live --------------------------------------------------------------------

    def _slot(self, item: Room | Floor | Control | Function) -> Slot:
        match item:
            case Control():
                return self.layout.channels[item.page].slots[item.slot - 1]
            case Room():
                return self.layout.channels[ROOMS].slots[(item.id - ROOMS) // 1000]
            case Floor():
                return self.layout.channels[FLOORS].slots[item.id - FLOORS - 1]
            case Function():
                channel = self.function_channel(item.id)
                offset = 1 if channel == ALARMS else 0
                return self.layout.channels[channel].slots[item.id - channel - offset]

    def function_channel(self, item_id: int) -> int:
        """The channel of a fault/alarm message, logic function or scene actuator."""
        return next(
            c
            for c in (LOGIC_FUNCTIONS, ALARMS, SCENE_ACTUATORS)
            if c <= item_id < c + 100
        )

    def _position_ref(self, item: Page | Room | Floor) -> str | None:
        if isinstance(item, Page):
            return self._app(item.id, "Position")
        return self._special(self._slot(item), "Position")

    def _name_ref(self, item: Page | Room | Floor | Control | Function) -> str | None:
        if isinstance(item, Page):
            return self._app(item.id, "ControlName")
        logic = isinstance(item, Function) and (
            self.function_channel(item.id) == LOGIC_FUNCTIONS
        )
        return self._special(
            self._slot(item), "ChannelName" if logic else "ControlName"
        )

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
        if not 0 <= position < COLUMNS * ROWS:
            raise SmartTouchError("off_grid", position=position)
        row, column = divmod(position, COLUMNS)
        if column + columns > COLUMNS or row + rows > ROWS:
            raise SmartTouchError(
                "does_not_fit", columns=columns, rows=rows, position=position
            )
        used = cells(position, columns, rows)
        for other in page.controls:
            if other.id != moving and used & cells(
                other.position, other.columns, other.rows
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
        self, parent: int, order: Sequence[Page | Room | Floor | str]
    ) -> Edits:
        """Positions for children in ``order`` (a str: the Position ref of a new child)."""
        # On the top level place 0 is the homepages' (and there the main homepage's, also
        # before it exists).
        main = bool(order) and isinstance(order[0], Page) and order[0].id == ROOT
        start = 1 if parent == ROOT and not main else 0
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

    def add_main_homepage(self) -> Edits:
        """Create the main homepage, as the configuration does when it opens a new device."""
        if self.panel.homepages and self.panel.homepages[0].id == ROOT:
            raise ValueError("The main homepage exists already")
        fc = self._planned(self.layout.named(ROOT, "FunctionCode"), {}, "FunctionCode")
        plan = {fc: "1"}
        name = self._planned(
            self.layout.named(ROOT, "ControlName"), plan, "ControlName"
        )
        control_id = self._planned(
            self.layout.named(ROOT, "ControlId"), plan, "ControlId"
        )
        return [(fc, "1"), (control_id, str(ROOT)), (name, "Homepage")]

    def _free_page(self) -> int | None:
        for number in sorted(self.layout.channels):
            if not PAGE_CHANNELS[0] <= number <= PAGE_CHANNELS[1]:
                continue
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
            (ref("ControlId"), str(channel)),
            (ref("ParentId"), str(parent)),
        ]
        edits += [
            (s.module_exists, "0")
            for s in layout.channels[channel].slots
            if self._value(s.module_exists) not in (None, "0")
        ]
        self._check_name(ref("ControlName"), name)
        edits.append((ref("ControlName"), name))
        return edits, ref("Position")

    def add_page(self, parent: int = ROOT, name: str | None = None) -> Edits:
        """Add a homepage (``parent`` ROOT) or a page of the room ``parent``."""
        siblings = self._children(parent, Page)
        if parent == ROOT:
            homepages = 1 + sum(1 for p in siblings if p.id != ROOT)
            if homepages >= MAX_HOMEPAGES:
                raise SmartTouchError("homepages", limit=MAX_HOMEPAGES)
        elif len(siblings) >= MAX_ROOM_PAGES:
            raise SmartTouchError("room_pages", limit=MAX_ROOM_PAGES)
        channel = self._free_page()
        if channel is None:
            raise SmartTouchError("page_channels")
        base = "Homepage" if parent == ROOT else "Page"
        edits, position = self._new_page(
            channel,
            parent,
            name
            if name is not None
            else self._default_name(base, (p.name for p in siblings)),
        )
        return edits + self._numbered(parent, [*siblings, position])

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

    def add_floor(self, name: str | None = None) -> Edits:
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
        return edits + self._numbered(ROOT, [*siblings, position])

    def add_room(
        self, parent: int = ROOT, name: str | None = None, first_page: bool = True
    ) -> Edits:
        """Add a room on the top level or to the floor ``parent``, with its first page when a
        page channel is free (and ``first_page``)."""
        siblings = self._children(parent, Room)
        if parent != ROOT and len(siblings) >= MAX_FLOOR_ROOMS:
            raise SmartTouchError("floor_rooms", limit=MAX_FLOOR_ROOMS)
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
        edits += self._numbered(parent, [*rooms, position, *rest])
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
        if not isinstance(item, (Page, Room, Floor)) or item.id == ROOT:
            raise ValueError(f"{item_id} cannot be moved")
        kind = type(item)
        old = ROOT if isinstance(item, Floor) else item.parent
        new = old if parent is None else parent
        if isinstance(item, Floor) and new != ROOT:
            raise ValueError("Floors are on the top level")
        siblings = [s for s in self._children(new, kind) if s.id != item.id]
        same = [s for s in siblings if isinstance(s, kind)]
        if new != old:
            homepages = 1 + sum(1 for s in same if s.id != ROOT)
            if isinstance(item, Page) and new == ROOT and homepages >= MAX_HOMEPAGES:
                raise SmartTouchError("homepages", limit=MAX_HOMEPAGES)
            if isinstance(item, Page) and new != ROOT and len(same) >= MAX_ROOM_PAGES:
                raise SmartTouchError("room_pages", limit=MAX_ROOM_PAGES)
            if isinstance(item, Room) and new != ROOT and len(same) >= MAX_FLOOR_ROOMS:
                raise SmartTouchError("floor_rooms", limit=MAX_FLOOR_ROOMS)
        first = int(any(s.id == ROOT for s in same))
        if not first <= index <= len(same):
            raise ValueError(f"Index {index} is out of range {first}..{len(same)}")
        same.insert(index, item)
        order = [*same, *(s for s in siblings if not isinstance(s, kind))]
        if isinstance(item, Floor):
            order = [*(s for s in siblings if isinstance(s, Room)), *same]
        edits: Edits = []
        if new != old:
            ref = (
                self._app(item.id, "ParentId")
                if isinstance(item, Page)
                else self._special(self._slot(item), "ParentId")
            )
            if ref is None:
                raise ValueError(f"{item_id} has no ParentId parameter")
            edits.append((ref, str(new)))
            # An orphan's parent does not exist: there are no siblings to number.
            if self._exists(old):
                edits += self._numbered(
                    old, [s for s in self._children(old, kind) if s.id != item.id]
                )
        return edits + self._numbered(new, order)

    def _exists(self, parent: int) -> bool:
        return parent == ROOT or parent in self._items

    # -- deleting ----------------------------------------------------------------------------

    def _scope(self, item: Page | Room | Floor | Control | Function) -> list[str]:
        """The refs an item's deletion sets back, its children's first."""
        match item:
            case Page():
                refs = [r for c in item.controls for r in self._scope(c)]
                return refs + list(self.layout.channels[item.id].refs)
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
        if item.id == ROOT:
            raise ValueError("The main homepage cannot be deleted")
        edits = self._reset(self._scope(item))
        if isinstance(item, (Page, Room, Floor)):
            parent = ROOT if isinstance(item, Floor) else item.parent
            if self._exists(parent):
                kind = type(item)
                edits += self._numbered(
                    parent, [s for s in self._children(parent, kind) if s.id != item.id]
                )
        return edits

    def clear_all(self) -> Edits:
        """Every parameter of the application and of its module instances back to its
        default, set as they are (see :meth:`delete`)."""
        layout = self.layout
        return self._reset(
            (
                *layout.order,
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
                self._app(item.id, "ControlId")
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
            head, other = f"P-{source.id:04X}-", f"P-{target.id:04X}-"
            seen: dict[str, int] = {}
            for ref_id in self.layout.channels[source.id].refs:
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
        channel = self.layout.channels[page.id]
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

        def default(suffix: str) -> int:
            size = next(
                (r for r in suffixed(slot, suffix) if self._will_be_active(r, plan)),
                None,
            )
            return 0 if size is None else _int(self._ref_info(size).default)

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

    def resize_control(self, control_id: int, columns: int) -> Edits:
        """Make a control ``columns`` cells wide, as far as its type allows."""
        control = self._control(control_id)
        ref = self._special(self._slot(control), "ControlSize")
        if ref is None:
            raise ValueError(f"The control {control.name!r} has a fixed size")
        value = columns - (control.columns - self._read(ref))
        if value not in self._ref_info(ref).enum_values:
            raise SmartTouchError("too_wide", name=control.name, columns=columns)
        page = self._page_of(control.page)
        self._check_place(page, control.position, columns, control.rows, control.id)
        return [] if self._read(ref) == value else [(ref, str(value))]

    # -- fault/alarm messages, logic functions, scene actuators --------------------------------

    def _add_function(
        self,
        channel: int,
        offset: int,
        name_suffix: str,
        template: str,
        name: str | None,
    ) -> Edits:
        n, slot, edits, plan = self._activate(channel)
        suffixed = self.layout.suffixed
        fc = self._planned(suffixed(slot, "FunctionCode"), plan, "FunctionCode")
        edits.append((fc, "1"))
        plan[fc] = "1"

        def ref(suffix: str) -> str:
            return self._planned(suffixed(slot, suffix), plan, suffix)

        edits += [
            (ref("ControlId"), str(channel + offset + n)),
            (ref("ParentId"), str(channel)),
        ]
        if name is None:
            taken = {
                f.name
                for f in (
                    *self.panel.alarms,
                    *self.panel.logic_functions,
                    *self.panel.scene_actuators,
                )
                if self.function_channel(f.id) == channel
            }
            number = 1
            while template.format(number) in taken:
                number += 1
            name = template.format(number)
        self._check_name(ref(name_suffix), name)
        edits.append((ref(name_suffix), name))
        return edits

    def add_alarm(self, name: str | None = None) -> Edits:
        if not self.panel.alarms_enabled:
            raise ValueError("Fault and alarm messages are not enabled")
        return self._add_function(ALARMS, 1, "ControlName", "Message {}", name)

    def add_logic_function(self, name: str | None = None) -> Edits:
        return self._add_function(LOGIC_FUNCTIONS, 0, "ChannelName", "Channel {}", name)

    def add_scene_actuator(self, name: str | None = None) -> Edits:
        return self._add_function(
            SCENE_ACTUATORS, 0, "ControlName", "Actuator {}", name
        )

    # -- editing a single parameter ------------------------------------------------------------

    def page_link_targets(self) -> list[int]:
        """The ids a page link may lead to."""
        panel = self.panel
        pages = [
            *panel.homepages,
            *(p for r in panel.rooms for p in r.pages),
            *(p for f in panel.floors for r in f.rooms for p in r.pages),
        ]
        targets = [ROOT, *(p.id for p in pages if p.id != ROOT)]
        targets += [SYSTEM_SETTINGS, TIME_PROGRAMS]
        if panel.door_communication:
            targets.append(DOOR_COMMUNICATION)
        if panel.alarms_enabled:
            targets.append(ALARMS)
        return targets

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
            control = self._items.get(channel.number + 11 + n)
            if isinstance(control, Control):
                self.resize_control(
                    control.id, control.columns - self._read(ref_id) + _int(value)
                )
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
