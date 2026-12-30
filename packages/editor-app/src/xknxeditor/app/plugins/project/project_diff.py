"""Compare two KNX projects: what was added, removed or changed in their devices, group
addresses, main and middle groups, rooms, functions, topology and trades.

Pure over :class:`ProjectSnapshot` so it is unit-tested without imgui or a database. A snapshot
is the catalog-free slice both an open project and a project loaded from a file can provide (see
``project_snapshot.read_project_snapshot``). :func:`diff_projects` reports how ``other`` differs
from ``base`` (added = only in other, removed = only in base, changed = present in both with
differing attributes).

Devices are matched as the same device, not only by their address, so a device that got another
individual address is one changed device: first by the id the project file it was imported from
gave it, then (both files being the same project) by its id in the project, then by its address,
then, without an address, by what it is. An id the two files gave to different elements, as one
was deleted and another created since they parted, does not count (:data:`ReusedIds`).
Everything else is matched alike (see ``project_items``): by the two ids, then by its place, so
what was renamed or moved is one changed entry. What only follows from it is no difference of
its own: a device in a room that was renamed, or one linked with a group address that got another
number.
Parameters and group objects of devices are compared by a ``details`` callback, which needs their
applications, only for the devices whose stored settings differ.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

from xknxeditor.app.float_format import same_number
from xknxeditor.app.plugins.project.project_items import (
    Element,
    Item,
    Matcher,
    Member,
    SameProject,
    match_items,
    natural_key,
)

if TYPE_CHECKING:
    from xknxeditor.proj.core.reused_ids import HistoryMark

# The start of the name of a group object's links in :class:`StoredSettings`.
LINKS = "links "
# The start of the name of a parameter there, before its ref id.
PARAMETER = "parameter "


@dataclass(frozen=True)
class StoredSettings:
    """What a device's parameters and group objects are built from, as values by a name that is
    the same in every project of the device.

    ``chosen`` holds what was set in the project: a value only one device has is a difference.
    ``derived`` holds what follows from the application and the chosen values: a project file has
    it written out, the editor leaves it out, so it only counts where both devices have it."""

    chosen: Mapping[str, str] = field(default_factory=dict[str, str])
    derived: Mapping[str, str] = field(default_factory=dict[str, str])

    def differs(self, other: StoredSettings) -> bool:
        return self._lacks(other) or other._lacks(self)

    def differing_parameters(self, other: StoredSettings) -> list[str]:
        """The ref ids of the parameters both have, with another value or text."""
        return [
            name.removeprefix(PARAMETER)
            for name, value in (*self.chosen.items(), *self.derived.items())
            if name.startswith(PARAMETER) and other.get(name, value) != value
        ]

    def parameters_only_here(self, other: StoredSettings) -> dict[str, str]:
        """The values of the parameters set here for which ``other`` has nothing stored, by ref
        id, without those with a label of their own or released for the customer."""
        found: dict[str, str] = {}
        for name, stored in self.chosen.items():
            if name.startswith(PARAMETER) and other.get(name) is None:
                value, text, released = json.loads(stored)
                if not text and released in (None, "false", "0"):
                    found[name.removeprefix(PARAMETER)] = value
        return found

    def without_parameters(self, ref_ids: Collection[str]) -> StoredSettings:
        left_out = {f"{PARAMETER}{ref_id}" for ref_id in ref_ids}
        return StoredSettings(
            {n: v for n, v in self.chosen.items() if n not in left_out}, self.derived
        )

    def differs_as_numbers(
        self, other: StoredSettings, decimals: Collection[str]
    ) -> bool:
        """Whether they differ in more than how the numbers of the parameters ``decimals`` (ref
        ids) are written."""
        written = {f"{PARAMETER}{ref_id}" for ref_id in decimals}

        def as_other(values: Mapping[str, str]) -> dict[str, str]:
            return {
                name: theirs
                if name in written
                and (theirs := other.get(name)) is not None
                and _same_stored_number(value, theirs)
                else value
                for name, value in values.items()
            }

        return StoredSettings(as_other(self.chosen), as_other(self.derived)).differs(
            other
        )

    def _lacks(self, other: StoredSettings) -> bool:
        """Whether ``other`` has another value for one of these, or lacks a chosen one."""
        return any(
            other.get(name, value) != value for name, value in self.derived.items()
        ) or any(other.get(name) != value for name, value in self.chosen.items())

    def get(self, name: str, default: str | None = None) -> str | None:
        value = self.chosen.get(name)
        return value if value is not None else self.derived.get(name, default)


def _same_stored_number(a: str, b: str) -> bool:
    """Whether two parameters of :class:`StoredSettings` have the same number and are otherwise
    equal."""
    (value_a, *rest_a), (value_b, *rest_b) = json.loads(a), json.loads(b)
    return rest_a == rest_b and same_number(str(value_a), str(value_b))


@dataclass(frozen=True)
class DeviceSnap:
    """A device as compared: identified by ``id`` (in its project) and ``source_id`` (the id in
    the project file it was imported from, "" for one added in the editor). ``product`` and
    ``order`` are texts of the catalog product ``product_ref``, in the language it was read in."""

    ia: str
    name: str
    product: str
    order: str
    id: int = 0
    source_id: str = ""
    application: str = ""
    location: str = ""
    settings: StoredSettings = field(default_factory=StoredSettings)
    product_ref: str = ""
    description: str = ""
    comment: str = ""
    status: str = ""
    serial: str = ""
    secure: bool = False
    # The id of the room or other part of the building it is in.
    space: int | None = None


@dataclass(frozen=True)
class GaSnap:
    """A group address as compared. ``number`` is the address as a number, which is the same in
    every Group Address Style (-1: not known, then ``address`` counts).

    ``security`` is the mode that counts ("Auto", "On" or "Off"), ``own_security`` its own one,
    which a main or middle group can override. ``key_digest`` tells keys apart without holding
    one; "" without a stored key. ``comment`` is stored with its formatting."""

    address: str
    name: str
    dpt: str
    description: str = ""
    comment: str = ""
    security: str = "Auto"
    own_security: str = "Auto"
    key_digest: str = field(default="", repr=False)
    central: bool = False
    unfiltered: bool = False
    number: int = -1
    id: int = 0
    source_id: str = ""

    @property
    def place(self) -> str | int:
        return self.address if self.number < 0 else self.number


@dataclass(frozen=True)
class ProjectSnapshot:
    """A project as compared; ``name`` is what the comparison calls it, the project's own name
    is in ``info``, its fields by their names in ``FIELD_NAMES``. ``backbone`` has those of the IP
    routing of the backbone in the same way, each with its default where it is not set, and
    ``backbone_key_digest`` tells its keys apart without holding one ("" without a key)."""

    name: str
    devices: tuple[DeviceSnap, ...]
    group_addresses: dict[str, GaSnap]  # keyed by formatted address
    # The project's id; two files of the same project share it (and their device ids).
    project_id: str = ""
    # Whether this is the project it is compared with, after edits (see ``SameProject``).
    later_state: bool = False
    info: Mapping[str, str] = field(default_factory=dict[str, str])
    group_ranges: tuple[Item, ...] = ()
    spaces: tuple[Item, ...] = ()
    functions: tuple[Item, ...] = ()
    areas: tuple[Item, ...] = ()
    lines: tuple[Item, ...] = ()
    segments: tuple[Item, ...] = ()
    trades: tuple[Item, ...] = ()
    backbone: Mapping[str, str] = field(default_factory=dict[str, str])
    backbone_key_digest: str = field(default="", repr=False)


# The ids that stand for different elements in two files of one project, by the kind of element
# ("Device", "GroupAddress", "GroupRange", "Space", ...; see ``ProjectService.reused_ids``).
type ReusedIds = Mapping[str, Collection[int]]


type Side = Literal["open_project", "other_project"]


def _only_in(kind: str) -> Side | None:
    """The project a difference of this ``kind`` is only in, None for one in both. Neither side
    is the newer one: the other project can be a backup as well as a later file."""
    sides: dict[str, Side] = {"added": "other_project", "removed": "open_project"}
    return sides.get(kind)


@dataclass(frozen=True)
class DetailRow:
    """One parameter or group object of a changed device, group address of a changed function or
    device of a changed trade: its value in the open project (``current``) and in the other one
    (``other``), "" where it does not exist. A parameter's are as the parameter page shows them,
    ``stored`` has them as they are stored. ``roles`` are those of a group address of a function,
    which end its values ("1/1/1 (InfoOnOff)")."""

    section: str  # "parameter" | "group_object" | "group_address" | "device"
    label: str
    kind: str  # "added" | "removed" | "changed"
    current: str
    other: str
    stored: tuple[str, str] | None = None
    roles: tuple[str, str] = ("", "")

    @property
    def only_in(self) -> Side | None:
        """The project it is only in, None for one in both."""
        return _only_in(self.kind)


@dataclass(frozen=True)
class FieldChange:
    """A field that differs: ``name`` as in ``FIELD_NAMES``, with its value in the open project
    (``current``) and in the other one (``other``), both None for one that only is reported to
    differ (a key, stored settings)."""

    name: str
    current: str | bool | None = None
    other: str | bool | None = None


# The fields a comparison reports, as the detail of an entry names them.
FIELD_NAMES = {
    "address": "address",
    "name": "name",
    "product": "product",
    "order": "order",
    "application": "application",
    "location": "location",
    "dpt": "DPT",
    "description": "description",
    "comment": "comment",
    "comment_format": "formatting of the comment",
    "security": "security",
    "key": "security key",
    "central": "central",
    "unfiltered": "unfiltered",
    "status": "status",
    "serial": "serial number",
    "secure": "secure commissioning",
    "style": "group address style",
    "type": "type",
    "number": "number",
    "usage": "use",
    "line": "current line",
    "medium": "medium",
    "domain_address": "domain address",
    "multicast_address": "multicast address",
    "latency": "network latency in ms",
    # Stored settings that differ only where no parameter or group object shows it (e.g. a
    # hidden parameter).
    "settings": "stored settings",
}


@dataclass(frozen=True)
class DiffEntry:
    key: str
    kind: str  # "added" | "removed" | "changed"
    # What was added or removed, or the ``changes`` in words.
    detail: str
    # The parameters and group objects that differ, for a changed device, the group addresses of
    # a changed function, the devices of a changed trade.
    rows: tuple[DetailRow, ...] = ()
    # The fields that differ, for a changed entry.
    changes: tuple[FieldChange, ...] = ()
    # What it is where a section has several types: "backbone" (its IP routing; the backbone
    # itself is area 0), "area", "line", "segment", the type of a part of the building ("Room")
    # or of a function ("FT-1").
    type: str = ""
    # Its name, in the open project where it is in both; "" where ``key`` has it.
    name: str = ""
    # The element in the open project: its kind (a key of ``ELEMENT_MODELS``) and its id. None
    # for one that is only in the other project, and for the project itself.
    element: tuple[str, int] | None = None

    @property
    def only_in(self) -> Side | None:
        """The project it is only in, None for one in both."""
        return _only_in(self.kind)


# The kinds of elements an entry can be about, with the name of their database model.
ELEMENT_MODELS = {
    "device": "Device",
    "group_address": "GroupAddress",
    "group_range": "GroupRange",
    "space": "Space",
    "function": "Function",
    # The backbone is area 0.
    "backbone": "Area",
    "area": "Area",
    "line": "Line",
    "segment": "Segment",
    "trade": "Trade",
}


@dataclass
class DiffResult:
    devices: list[DiffEntry]
    group_addresses: list[DiffEntry]
    # The project itself: one entry when its name or another of its own fields differs.
    project: list[DiffEntry] = field(default_factory=list[DiffEntry])
    # Main and middle groups.
    group_ranges: list[DiffEntry] = field(default_factory=list[DiffEntry])
    # Rooms and the other parts of the building.
    spaces: list[DiffEntry] = field(default_factory=list[DiffEntry])
    functions: list[DiffEntry] = field(default_factory=list[DiffEntry])
    # The IP routing of the backbone, areas, lines and segments.
    topology: list[DiffEntry] = field(default_factory=list[DiffEntry])
    trades: list[DiffEntry] = field(default_factory=list[DiffEntry])
    # The history of the open project when it was compared, which tells later whether an entry's
    # element is still the same one (see ``ProjectService.still_compared``).
    history: HistoryMark | None = field(default=None, repr=False, compare=False)

    @property
    def sections(self) -> tuple[list[DiffEntry], ...]:
        """The entries by what they are about, in the order they are shown."""
        return (
            self.project,
            self.devices,
            self.group_addresses,
            self.group_ranges,
            self.spaces,
            self.functions,
            self.topology,
            self.trades,
        )

    @property
    def total(self) -> int:
        return sum(map(len, self.sections))


@dataclass(frozen=True)
class DiffOutcome:
    """A comparison's ``result``, or the ``error`` to show; ``needs_password`` when the other
    project is password-protected and the (given) password did not open it."""

    result: DiffResult | None
    error: str = ""
    needs_password: bool = False
    # The user stopped it.
    canceled: bool = False


class DiffCanceled(Exception):
    """A comparison the user stopped."""


@dataclass
class DiffJob:
    """A comparison running on a worker thread: ``future`` ends with its outcome, ``done`` of
    ``total`` changed devices are compared so far (``total`` 0 while the projects are read)."""

    future: Future[DiffOutcome] = field(default_factory=lambda: Future[DiffOutcome]())
    done: int = 0
    total: int = 0
    cancel_requested: bool = False

    def progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def cancel(self) -> None:
        """Stop it before the next device; it ends with a canceled outcome."""
        self.cancel_requested = True


# The differing parameters and group objects of a device in both projects (base, other); None
# where its stored settings differ only in how a number is written or in a value that is stored
# on one side and the same without being stored on the other.
DeviceDetails = Callable[[DeviceSnap, DeviceSnap], list[DetailRow] | None]
# How far the detailed comparison is: devices compared, of how many.
DiffProgress = Callable[[int, int], None]

# The detail of a change in the stored settings that no parameter or group object shows.
HIDDEN_SETTINGS = "stored settings differ (not shown as a parameter or group object)"


def diff_projects(
    base: ProjectSnapshot,
    other: ProjectSnapshot,
    details: DeviceDetails | None = None,
    progress: DiffProgress | None = None,
    reused: ReusedIds | None = None,
) -> DiffResult:
    """Report how ``other`` differs from ``base``; ``details`` lists the differing parameters
    and group objects of a device whose settings differ, and ``progress`` learns how many of
    those devices are compared. ``reused``: for two files of one project."""
    same_project = _same_project(base, other)
    reused = reused or {}
    addresses = _match_addresses(base, other, reused)
    lines, topology = _diff_topology(base, other, same_project, reused)
    spaces = _match(
        base.spaces, other.spaces, same_project, reused=reused.get("Space", ())
    )
    rooms = _ids(spaces.pairs)
    devices = match_devices(
        base.devices,
        _with_addresses(other.devices, _address_names(addresses)),
        same_project=same_project,
        rooms=rooms,
        reused=reused.get("Device", ()),
    )
    device_ids = {b.id: o.id for b, o in devices if b and o}
    return DiffResult(
        project=_diff_info(base.info, other.info),
        devices=_diff_devices(devices, details, progress, rooms),
        group_addresses=_diff_addresses(addresses),
        group_ranges=_diff_items(
            _match(
                base.group_ranges,
                other.group_ranges,
                same_project,
                reused=reused.get("GroupRange", ()),
            ),
            "group_range",
        ),
        spaces=_diff_items(spaces, "space", lines=lines),
        functions=_diff_items(
            _match(
                base.functions,
                other.functions,
                same_project,
                rooms,
                reused.get("Function", ()),
            ),
            "function",
            above=rooms,
            members=("group_address", _ids(addresses.pairs)),
        ),
        topology=topology,
        trades=_diff_items(
            _match(
                base.trades, other.trades, same_project, reused=reused.get("Trade", ())
            ),
            "trade",
            members=("device", device_ids),
        ),
    )


def _same_project(base: ProjectSnapshot, other: ProjectSnapshot) -> SameProject:
    if other.later_state:
        return "later"
    return bool(base.project_id) and base.project_id == other.project_id


def _ids[T: Element](pairs: Iterable[tuple[T, T]]) -> dict[int, int]:
    """The id in the other project by the one in the open project."""
    return {b.id: o.id for b, o in pairs}


def match_devices(
    base: Iterable[DeviceSnap],
    other: Iterable[DeviceSnap],
    *,
    same_project: SameProject = False,
    rooms: Mapping[int, int] | None = None,
    reused: Collection[int] = (),
) -> list[tuple[DeviceSnap | None, DeviceSnap | None]]:
    """Pair the devices of two projects that are the same device: by the id of the project file
    they were imported from, then (``same_project``: two files of one project) by their id for
    those added in the editor, except for one ``reused`` for another device, then by their
    individual address. Those without an address are paired by name, product, application and
    location (``rooms``: the same rooms in both projects), the ones with the same settings first.
    A device left over is only in its project (the pair's other side is None)."""
    matcher = Matcher(base, other)
    matcher.by_id(same_project=same_project, reused=reused)
    if same_project == "later":
        return matcher.all()
    matcher.by(lambda d: d.ia or None)
    for same_settings in (True, False):
        for left, device in list(matcher.left.items()):
            if device.ia:
                continue
            for right, theirs in matcher.right.items():
                if theirs.ia or _identity_changes(device, theirs, rooms or {}):
                    continue
                if same_settings and device.settings.differs(theirs.settings):
                    continue
                matcher.pair(left, right)
                break
    return matcher.all()


def _match_addresses(
    base: ProjectSnapshot, other: ProjectSnapshot, reused: ReusedIds
) -> Matcher[GaSnap]:
    matcher = Matcher(base.group_addresses.values(), other.group_addresses.values())
    same_project = _same_project(base, other)
    matcher.by_id(same_project=same_project, reused=reused.get("GroupAddress", ()))
    if same_project != "later":
        matcher.by(lambda g: g.place)
    return matcher


def renumbered_addresses(
    base: ProjectSnapshot, other: ProjectSnapshot, reused: ReusedIds | None = None
) -> dict[str, str]:
    """What the group addresses of ``other`` are called in ``base``, for those that are called
    something else there, so that a link with the same group address is the same."""
    return _address_names(_match_addresses(base, other, reused or {}))


def _address_names(matcher: Matcher[GaSnap]) -> dict[str, str]:
    names = {o.address: b.address for b, o in matcher.pairs if b.address != o.address}
    if names:
        # One only the other project has must not pass for the one that had its number.
        names.update((o.address, f"0/{o.address}") for o in matcher.right.values())
    return names


def _with_addresses(
    devices: Sequence[DeviceSnap], names: Mapping[str, str]
) -> Sequence[DeviceSnap]:
    """The devices with the group addresses they are linked with called by ``names``."""
    if not names:
        return devices

    def named(name: str, value: str) -> str:
        if not name.startswith(LINKS):
            return value
        links = json.loads(value)
        return json.dumps(sorted([names.get(ga, ga), *rest] for ga, *rest in links))

    return [
        replace(
            device,
            settings=replace(
                device.settings,
                chosen={n: named(n, v) for n, v in device.settings.chosen.items()},
            ),
        )
        for device in devices
    ]


def _diff_info(base: Mapping[str, str], other: Mapping[str, str]) -> list[DiffEntry]:
    changes = _mapping_changes(base, other)
    if not changes:
        return []
    return [
        DiffEntry(
            base.get("name", ""), "changed", _changes_text(changes), changes=changes
        )
    ]


def _diff_addresses(matcher: Matcher[GaSnap]) -> list[DiffEntry]:
    entries = [
        DiffEntry(
            b.address,
            "changed",
            _changes_text(changes),
            changes=changes,
            name=b.name,
            element=("group_address", b.id),
        )
        for b, o in matcher.pairs
        if (changes := _ga_changes(b, o))
    ]
    entries += [
        DiffEntry(
            g.address,
            "removed",
            _ga_label(g),
            name=g.name,
            element=("group_address", g.id),
        )
        for g in matcher.left.values()
    ]
    entries += [
        DiffEntry(g.address, "added", _ga_label(g), name=g.name)
        for g in matcher.right.values()
    ]
    return _sorted(entries)


def _sorted(entries: Iterable[DiffEntry]) -> list[DiffEntry]:
    return sorted(entries, key=lambda e: natural_key(e.key))


def _match(
    base: Sequence[Item],
    other: Sequence[Item],
    same_project: SameProject,
    above: Mapping[int, int] | None = None,
    reused: Collection[int] = (),
) -> Matcher[Item]:
    return match_items(
        base,
        other,
        same_project=same_project,
        above=above,
        reused=reused,
        alike=lambda b, o: not _mapping_changes(b.fields, o.fields),
    )


def _diff_topology(
    base: ProjectSnapshot,
    other: ProjectSnapshot,
    same_project: SameProject,
    reused: ReusedIds,
) -> tuple[dict[int, int], list[DiffEntry]]:
    """The lines that are the same, and what differs in the IP routing of the backbone, in areas,
    lines and segments."""
    areas = _match(base.areas, other.areas, same_project, reused=reused.get("Area", ()))
    in_areas = _ids(areas.pairs)
    lines = _match(
        base.lines, other.lines, same_project, in_areas, reused.get("Line", ())
    )
    in_lines = _ids(lines.pairs)
    segments = _match(
        base.segments,
        other.segments,
        same_project,
        in_lines,
        reused.get("Segment", ()),
    )
    # A line is added or removed with its segments: they are no differences of their own.
    for alone, of_lines in (
        (segments.left, lines.left),
        (segments.right, lines.right),
    ):
        gone = {line.id for line in of_lines.values()}
        for index in [i for i, s in alone.items() if s.parent in gone]:
            del alone[index]
    return in_lines, _sorted(
        [
            *_diff_backbone(base, other),
            *_diff_items(areas, "area"),
            *_diff_items(lines, "line", above=in_areas),
            *_diff_items(
                segments, "segment", above=in_lines, same_project=same_project
            ),
        ]
    )


def _diff_backbone(base: ProjectSnapshot, other: ProjectSnapshot) -> list[DiffEntry]:
    changes = _mapping_changes(base.backbone, other.backbone)
    mine, theirs = base.backbone_key_digest, other.backbone_key_digest
    # With "Auto" the backbone is secured once it has a key, so a key only one project has counts
    # too, except where the security is off in both. With another mode that is named already.
    used = {b.get("security") for b in (base.backbone, other.backbone)}
    if mine != theirs and ((mine and theirs) or used in ({"Auto"}, {"On"})):
        changes = (*changes, FieldChange("key"))
    if not changes:
        return []
    area = next((a.id for a in base.areas if a.place == "0"), None)
    return [
        DiffEntry(
            "0",
            "changed",
            _changes_text(changes),
            changes=changes,
            type="backbone",
            element=None if area is None else ("backbone", area),
        )
    ]


def _element(kind: str, item: Item) -> tuple[str, int]:
    """The element of an ``item`` of the open project."""
    return ("backbone" if kind == "area" and item.place == "0" else kind), item.id


def _diff_items(
    matcher: Matcher[Item],
    kind: str,
    *,
    above: Mapping[int, int] | None = None,
    lines: Mapping[int, int] | None = None,
    members: tuple[str, Mapping[int, int]] = ("", {}),
    same_project: SameProject = True,
) -> list[DiffEntry]:
    """What differs in the items of one tree, elements of ``kind``. ``above`` are the pairs of what they are in (None:
    items of the same tree), ``lines`` the pairs of the lines a room can name, and ``members``
    the section of the rows an item has, with the pairs of what is listed there."""
    parents = _ids(matcher.pairs) if above is None else above
    entries: list[DiffEntry] = []
    for b, o in matcher.pairs:
        skipped = frozenset[str]() if same_project else b.not_stored | o.not_stored
        changes = [
            c for c in _mapping_changes(b.fields, o.fields) if c.name not in skipped
        ]
        if b.numbered and b.place != o.place:
            changes.insert(0, FieldChange("address", b.key, o.key))
        if (None if b.parent is None else parents.get(b.parent, -1)) != o.parent:
            changes.append(FieldChange("location", b.location, o.location))
        if (None if b.line is None else (lines or {}).get(b.line, -1)) != o.line:
            changes.append(FieldChange("line", b.line_text, o.line_text))
        rows = _member_rows(b, o, *members)
        if changes or rows:
            detail = _changes_text(changes)
            entries.append(
                DiffEntry(
                    b.key,
                    "changed",
                    detail,
                    rows,
                    tuple(changes),
                    b.type,
                    b.label,
                    _element(kind, b),
                )
            )
    entries += [
        DiffEntry(
            i.key,
            "removed",
            i.label,
            type=i.type,
            name=i.label,
            element=_element(kind, i),
        )
        for i in matcher.left.values()
    ]
    entries += [
        DiffEntry(i.key, "added", i.label, type=i.type, name=i.label)
        for i in matcher.right.values()
    ]
    return _sorted(entries)


_NO_MEMBER = Member(0, "", "")


def _member_rows(
    b: Item, o: Item, section: str, same: Mapping[int, int]
) -> tuple[DetailRow, ...]:
    """The group addresses of a function or the devices of a trade that only one project has
    there, or with another role."""
    theirs = list(o.members)
    missing = [m for m in b.members if m.ref not in same]
    # Each with the member of the open project and of the other one, None where it is not there.
    differing: list[tuple[str, Member | None, Member | None]] = []
    rest = [m for m in b.members if m.ref in same]
    # Those with the same role first: a group address can be there with several.
    for same_value in (True, False):
        for mine in list(rest):
            match = next(
                (
                    m
                    for m in theirs
                    if m.ref == same[mine.ref]
                    and (not same_value or m.value == mine.value)
                ),
                None,
            )
            if match is None:
                continue
            rest.remove(mine)
            theirs.remove(match)
            if not same_value:
                differing.append(("changed", mine, match))
    differing += [("removed", m, None) for m in (*missing, *rest)]
    differing += [("added", None, m) for m in theirs]
    rows = [
        DetailRow(
            section,
            (mine or match or _NO_MEMBER).label,
            kind,
            (mine or _NO_MEMBER).shown,
            (match or _NO_MEMBER).shown,
            roles=((mine or _NO_MEMBER).value, (match or _NO_MEMBER).value),
        )
        for kind, mine, match in differing
    ]
    return tuple(sorted(rows, key=lambda row: natural_key(row.current or row.other)))


def _diff_devices(
    pairs: list[tuple[DeviceSnap | None, DeviceSnap | None]],
    details: DeviceDetails | None,
    progress: DiffProgress | None,
    rooms: Mapping[int, int],
) -> list[DiffEntry]:
    differing = [bool(b and o and b.settings.differs(o.settings)) for b, o in pairs]
    total = sum(differing) if details else 0
    if progress is not None:
        progress(0, total)
    rows: dict[int, tuple[DetailRow, ...]] = {}
    if details is not None:
        for index in _by_application(pairs, differing):
            b, o = pairs[index]
            assert b is not None and o is not None
            found = details(b, o)
            if found is None:
                differing[index] = False
            rows[index] = tuple(found or ())
            if progress is not None:
                progress(len(rows), total)
    entries: list[DiffEntry] = []
    for index, ((b, o), settings_differ) in enumerate(
        zip(pairs, differing, strict=True)
    ):
        if b is None:
            assert o is not None
            label = _device_label(o)
            entries.append(DiffEntry(_device_key(o), "added", label, name=label))
        elif o is None:
            label = _device_label(b)
            entries.append(
                DiffEntry(
                    _device_key(b),
                    "removed",
                    label,
                    name=label,
                    element=("device", b.id),
                )
            )
        else:
            changes = _device_changes(b, o, rooms)
            entry = _changed_device(b, changes, settings_differ, rows.get(index, ()))
            if entry is not None:
                entries.append(entry)
    return _sorted(entries)


def _by_application(
    pairs: list[tuple[DeviceSnap | None, DeviceSnap | None]], differing: list[bool]
) -> list[int]:
    """The indexes of the ``differing`` pairs, those of one application one after the other: only
    some applications stay in memory, so going back and forth would load them again each time."""

    def application(index: int) -> tuple[str, str]:
        b, o = pairs[index]
        assert b is not None and o is not None
        return b.application or b.product_ref, o.application or o.product_ref

    return sorted(
        (i for i, differs in enumerate(differing) if differs), key=application
    )


def _changed_device(
    b: DeviceSnap,
    changes: tuple[FieldChange, ...],
    settings_differ: bool,
    rows: tuple[DetailRow, ...],
) -> DiffEntry | None:
    """The entry of a device in both projects, with its ``changes`` and the ``rows`` of its
    details; None when nothing differs."""
    if settings_differ and not rows:
        changes = (*changes, FieldChange("settings"))
    if not changes and not rows:
        return None
    # Named by its address in the open project, where it is looked for.
    return DiffEntry(
        _device_key(b),
        "changed",
        _changes_text(changes),
        rows,
        tuple(changes),
        name=_device_label(b),
        element=("device", b.id),
    )


def _device_key(d: DeviceSnap) -> str:
    return d.ia or "-"


def _device_label(d: DeviceSnap) -> str:
    # A device the user named shows only that name, an unnamed one its product.
    return d.name or d.product or d.order


def _ga_label(g: GaSnap) -> str:
    return f"{g.name} ({g.dpt})" if g.dpt else g.name


def _changes_text(changes: Iterable[FieldChange]) -> str:
    """'<field> X -> Y' for each change, joined by ', '."""
    return ", ".join(_change_text(change) for change in changes)


def _change_text(change: FieldChange) -> str:
    if change.name == "settings":
        return HIDDEN_SETTINGS
    label = FIELD_NAMES[change.name]
    if change.current is None and change.other is None:
        return f"{label} differs"
    return f"{label} {_value(change.current)} -> {_value(change.other)}"


def _value(value: str | bool | None) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return repr(value or "")


def _field_changes(
    *fields: tuple[str, str | bool, str | bool],
) -> tuple[FieldChange, ...]:
    """The change of each differing (name, base, other)."""
    return tuple(FieldChange(name, b, o) for name, b, o in fields if b != o)


def _mapping_changes(
    b: Mapping[str, str | bool] | Mapping[str, str],
    o: Mapping[str, str | bool] | Mapping[str, str],
) -> tuple[FieldChange, ...]:
    """The change of each differing field of two mappings with the same names."""
    changes: list[FieldChange] = []
    for name, value in b.items():
        theirs = o[name]
        if name == "comment":
            changes += _comment_changes(str(value), str(theirs))
        else:
            changes += _field_changes((name, value, theirs))
    return tuple(changes)


def _device_changes(
    b: DeviceSnap, o: DeviceSnap, rooms: Mapping[int, int]
) -> tuple[FieldChange, ...]:
    return (
        *_identity_changes(b, o, rooms),
        *_field_changes(("description", b.description, o.description)),
        *_comment_changes(b.comment, o.comment),
        *_field_changes(
            ("status", b.status, o.status),
            ("serial", b.serial, o.serial),
            ("secure", b.secure, o.secure),
        ),
    )


def _identity_changes(
    b: DeviceSnap, o: DeviceSnap, rooms: Mapping[int, int]
) -> tuple[FieldChange, ...]:
    """The changes in what tells which device it is. ``rooms`` are the same rooms in both
    projects: a device in one of them that has another name is still in the same place."""
    # The same catalog product read in another language is no difference, nor is an application
    # a project of an early version does not name.
    same_product = bool(b.product_ref) and b.product_ref == o.product_ref
    unnamed = same_product and not (b.application and o.application)
    same_room = (
        b.space is not None and o.space is not None and rooms.get(b.space) == o.space
    )
    return _field_changes(
        ("address", b.ia, o.ia),
        ("name", b.name, o.name),
        ("product", b.product, b.product if same_product else o.product),
        ("order", b.order, b.order if same_product else o.order),
        ("application", b.application, b.application if unnamed else o.application),
        ("location", b.location, b.location if same_room else o.location),
    )


def _ga_changes(b: GaSnap, o: GaSnap) -> tuple[FieldChange, ...]:
    changes = list(
        _field_changes(
            ("address", b.address, b.address if b.place == o.place else o.address),
            ("name", b.name, o.name),
            ("dpt", b.dpt, o.dpt),
            ("description", b.description, o.description),
        )
    )
    changes += _comment_changes(b.comment, o.comment)
    # Its own mode is only named where the one that counts is the same.
    changes += _field_changes(("security", b.security, o.security)) or _field_changes(
        ("security", b.own_security, o.own_security)
    )
    # A project file has a key only while it is in use, the editor keeps it: that only one
    # project has one is no difference.
    if b.key_digest and o.key_digest and b.key_digest != o.key_digest:
        changes.append(FieldChange("key"))
    changes += _field_changes(
        ("central", b.central, o.central), ("unfiltered", b.unfiltered, o.unfiltered)
    )
    return tuple(changes)


def _comment_changes(current: str, other: str) -> tuple[FieldChange, ...]:
    """How two comments differ, compared as they are read, not by how they are stored."""
    from xknxeditor.proj.core.rich_text import parse_rich_text, plain_text

    if current == other:
        return ()
    a, b = parse_rich_text(current), parse_rich_text(other)
    if a == b:
        return ()
    return _field_changes(("comment", plain_text(a), plain_text(b))) or (
        FieldChange("comment_format"),
    )
