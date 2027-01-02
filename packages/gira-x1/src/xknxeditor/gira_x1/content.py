"""What a Gira project (.gpa) holds beside its logic: data points, tiles, rooms, devices, timers.

The copy of gira-gpa-mcp reads the logic; this module reads the rest of the same archive, with the
unsaved edits laid over it. The features follow Miotosu-labs/gira-gpa-mcp and EugHel/ets-gpa-sync
(both MIT), ported to work on the file.

A record is ``<collection>/$<id>.xml``. A link between two records is stored twice, as
``<record>/<link>/$<link id>.assoc`` under each of them, each file naming both records.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.gira_x1.gira_logic.project import Project

# Fields of records that are secret; never shown.
SECRET_FIELDS = frozenset(
    {
        "Password",
        "PinCode",
        "SdaAuthorizationKey",
        "SdaAuthorizationKeyName",
        "EmailAddress",
        "LastSetSdaPortalEmail",
        "PasswordComment",
        "DevicePassword",
        "Key",
        "Secret",
        "Token",
    }
)
# Parts of a name that mark a field, an attribute or a tile's parameter as secret as well.
SECRET_NAME = re.compile(
    r"password|passwort|passwd|secret|token|pincode"
    r"|(?:licen[cs]e|api|access|private|shared|activation|product|encryption)[ _-]?key",
    re.IGNORECASE,
)
# The secret address of a private Google calendar: its key is part of the path.
SECRET_PATH = re.compile(r"(/private-)[^/\s\"'<>]+(?=/)", re.IGNORECASE)
_HIDDEN_USERS = frozenset({"System"})
_PLACE_KINDS = frozenset({"Location", "Trade"})
_TILE_LINKS = ("locations", "trades", "devices", "users")
# The timers of the tiles, and the switch times of the X1.
_TIMERS = ("FunctionTimer", "SwitchTimeSet")
_SLOT = re.compile(r"/channelviews/\$[^/]+/datapointviews/\$[^/]+$")


def is_secret(name: str) -> bool:
    return name in SECRET_FIELDS or SECRET_NAME.search(name) is not None


def shown_value(name: str, value: str) -> str:
    """The value of the field or parameter ``name`` as it may be shown.

    One with a secret name is hidden as a whole, any other without the passwords and keys inside
    it, such as the login in the address of a camera.
    """
    # Only imported when a project is read, as the rest of the copy.
    from xknxeditor.gira_x1.gira_logic.livepage import mask_value

    if value and is_secret(name):
        return "***"
    return SECRET_PATH.sub(r"\1***", mask_value(name, value))


def entity_id(path: str) -> str:
    """The id of the record at ``path`` (the part after its last ``$``)."""
    return path.rsplit("$", 1)[-1]


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def text(element: ET.Element | None, name: str) -> str:
    """The text of the child ``name`` of ``element``, in any namespace; "" if it has none."""
    if element is None:
        return ""
    for child in element:
        if local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def group_address(value: str) -> int:
    """A group address as GPA stores it (its raw value); 0 for none."""
    try:
        raw = int(value)
    except ValueError:
        return 0
    return raw if 0 < raw <= 0xFFFF else 0


@dataclass(frozen=True)
class End:
    href: str
    cat: str
    uid: str


@dataclass(frozen=True)
class Link:
    """One of the two files of a link: stored under ``owner`` in its folder ``kind``."""

    file: str
    owner: str
    kind: str
    uid: str
    uaid: str
    ends: tuple[End, ...]


class Archive:
    """The entries of a .gpa with unsaved edits laid over them."""

    def __init__(self, data: bytes, changes: Mapping[str, bytes | None]) -> None:
        self._data = data
        self._zip = zipfile.ZipFile(io.BytesIO(data))
        self._changes = dict(changes)
        names = {n for n in self._zip.namelist() if not n.endswith("/")}
        names |= {n for n, c in self._changes.items() if c is not None}
        names -= {n for n, c in self._changes.items() if c is None}
        self.names = frozenset(names)
        roots = [n for n in names if re.fullmatch(r"projects/\$[^/]+\.xml", n)]
        if len(roots) != 1:
            raise ValueError("not a Gira project archive (no projects/$<id>.xml)")
        self.root = roots[0][:-4]
        self._parsed: dict[str, ET.Element | None] = {}

    def overlaid(self, entries: Mapping[str, bytes | None]) -> Archive:
        """The archive with ``entries`` laid over it as well."""
        return Archive(self._data, {**self._changes, **entries})

    def read(self, name: str) -> bytes:
        if name in self._changes:
            change = self._changes[name]
            if change is None:
                raise KeyError(f"{name} is deleted")
            return change
        return self._zip.read(name)

    def xml(self, name: str) -> ET.Element | None:
        """The parsed entry, None if it is missing or cannot be read."""
        if name not in self._parsed:
            element: ET.Element | None = None
            if name in self.names:
                try:
                    element = ET.fromstring(self.read(name))
                except ET.ParseError:
                    element = None
            self._parsed[name] = element
        return self._parsed[name]

    def record(self, path: str) -> ET.Element | None:
        return self.xml(path + ".xml")

    def records(self, pattern: str) -> Iterator[str]:
        """Paths (without ``.xml``) of the records whose name matches ``pattern``, in order."""
        compiled = re.compile(pattern)
        for name in sorted(self.names):
            if name.endswith(".xml") and compiled.search(name[:-4]):
                yield name[:-4]

    def children(self, folder: str) -> list[str]:
        """Paths of the records directly in ``folder``."""
        prefix = folder + "/$"
        return sorted(
            n[:-4]
            for n in self.names
            if n.startswith(prefix)
            and n.endswith(".xml")
            and "/" not in n[len(prefix) :]
        )

    @cached_property
    def links(self) -> Mapping[str, tuple[Link, ...]]:
        """The link files by the record they are stored under."""
        found: dict[str, list[Link]] = defaultdict(list)
        for name in sorted(self.names):
            if not name.endswith(".assoc") or name.count("/") < 2:
                continue
            element = self.xml(name)
            if element is None:
                continue
            owner, kind, _ = name.rsplit("/", 2)
            ends = tuple(
                End(e.get("href", ""), e.get("cat", ""), e.get("uid", ""))
                for e in element.iter()
                if local(e.tag) == "End"
            )
            uid = element.get("uid") or entity_id(name[: -len(".assoc")])
            found[owner].append(
                Link(name, owner, kind, uid, element.get("uaid", ""), ends)
            )
        return {owner: tuple(links) for owner, links in found.items()}

    @cached_property
    def link_files(self) -> Mapping[str, tuple[str, ...]]:
        """Both files of each link, by link id."""
        found: dict[str, list[str]] = defaultdict(list)
        for links in self.links.values():
            for link in links:
                found[link.uid].append(link.file)
        return {uid: tuple(files) for uid, files in found.items()}

    def record_of(self, record_id: str) -> ET.Element | None:
        """The record with this id, wherever it is."""
        return self.record(self._by_id.get(record_id.lower(), ""))

    @cached_property
    def _by_id(self) -> Mapping[str, str]:
        return {
            entity_id(n[:-4]).lower(): n[:-4]
            for n in self.names
            if n.endswith(".xml") and "/$" in n
        }

    def target(self, link: Link) -> str:
        """The path of the other record of ``link``; "" if it is not in the archive."""
        for end in link.ends:
            path = self._path(end)
            if path and path != link.owner:
                return path
        return ""

    def _path(self, end: End) -> str:
        href = end.href.strip("/")
        for candidate in (href, f"{self.root}/{href}"):
            if candidate and candidate + ".xml" in self.names:
                return candidate
        key = end.uid or (entity_id(href) if "$" in href else "")
        return self._by_id.get(key.lower(), "")

    def linked(self, owner: str, *kinds: str) -> list[tuple[Link, str]]:
        """The links of ``owner`` of these kinds, each with the record it leads to."""
        return [
            (link, self.target(link))
            for link in self.links.get(owner, ())
            if not kinds or link.kind in kinds
        ]


@dataclass(frozen=True)
class DataPoint:
    path: str
    id: str
    name: str
    logical_name: str
    read: int
    write: int
    listeners: tuple[int, ...]
    dpt: str
    type: str
    device: str

    @property
    def addresses(self) -> tuple[int, ...]:
        """Write, read and listener addresses, each once."""
        return tuple(
            dict.fromkeys(a for a in (self.write, self.read, *self.listeners) if a)
        )


@dataclass(frozen=True)
class Place:
    """A room, floor or building (``Location``) or a trade (``Trade``)."""

    path: str
    id: str
    name: str
    kind: str
    subtype: str
    names: tuple[str, ...]  # from below the top of its tree down to it


@dataclass(frozen=True)
class Slot:
    path: str
    id: str
    name: str
    type: str
    urn: str
    datapoints: tuple[str, ...]  # ids of the linked KNX data points
    # Ids of other data points linked: the X1's internal ones, which have no group address.
    others: tuple[str, ...]


@dataclass(frozen=True)
class TileParameter:
    name: str
    value: str
    label: str
    default: str
    type: str


@dataclass(frozen=True)
class Tile:
    """A function of the visualisation (a channel view)."""

    path: str
    id: str
    name: str
    type: str
    channel_type: str
    full_name: str
    icon: str
    logical_name: str
    parameters: tuple[TileParameter, ...]
    slots: tuple[Slot, ...]
    locations: tuple[str, ...]  # place ids
    trades: tuple[str, ...]
    devices: tuple[str, ...]  # device names
    users: tuple[str, ...]  # user names
    # Shows a channel of the device, such as an audio player: its slots need no data points.
    shows_channel: bool


@dataclass(frozen=True)
class Device:
    path: str
    id: str
    name: str
    part: str
    system: str
    type: str
    channel_types: Mapping[str, int]


@dataclass(frozen=True)
class Schedule:
    time: str  # "" at dawn and dusk
    kind: str  # "pointInTime", "dawn" or "dusk"
    weekdays: str
    recurrence: str
    enabled: bool
    # At dawn and dusk: how long "before" or "after" it, and the earliest time of day.
    offset: str
    direction: str
    earliest: str


@dataclass(frozen=True)
class Timer:
    path: str
    id: str
    name: str
    tile: str  # name of the tile that shows it, "" if none
    datapoints: tuple[str, ...]  # ids, also of internal data points
    schedules: tuple[Schedule, ...]


@dataclass(frozen=True)
class Change:
    when: str
    author: str
    key: str


@dataclass(frozen=True)
class LogicUse:
    page: str
    page_state: str
    node: str
    node_type: str
    # "sends" (the logic writes the data point), "triggered" (telegrams on it start the logic)
    # or "uses"
    role: str


@dataclass(frozen=True)
class TileUse:
    tile: str
    tile_id: str
    slot: str
    rooms: tuple[str, ...]
    users: tuple[str, ...]


@dataclass(frozen=True)
class References:
    tiles: tuple[TileUse, ...] = ()
    logic: tuple[LogicUse, ...] = ()
    timers: tuple[str, ...] = ()  # timer names

    @property
    def used(self) -> bool:
        return bool(self.tiles or self.logic or self.timers)


@dataclass(frozen=True)
class TypeClash:
    address: int
    datapoints: tuple[str, ...]  # ids


@dataclass(frozen=True)
class ProjectCheck:
    # Data points of different main types on one address (3.x beside 5.x is normal: a dimmer
    # reading its brightness).
    type_clashes: tuple[TypeClash, ...]
    # Several data points send on one address.
    shared_writes: tuple[TypeClash, ...]
    without_address: tuple[str, ...]
    unused: tuple[str, ...]
    empty_slots: tuple[tuple[str, str], ...]  # (tile id, slot name)


@dataclass(frozen=True)
class Content:
    project_id: str
    project_name: str
    created: str
    modified: str
    datapoints: Mapping[str, DataPoint]  # by id, in archive order
    tiles: Mapping[str, Tile]
    places: Mapping[str, Place]
    devices: tuple[Device, ...]
    users: tuple[str, ...]
    timers: tuple[Timer, ...]
    changes: tuple[Change, ...]  # newest first
    references: Mapping[str, References]  # by data point id
    check: ProjectCheck
    # Names of the data points without a group address that tiles and timers use, by id.
    others: Mapping[str, str]

    def datapoint_name(self, dp_id: str) -> str:
        dp = self.datapoints.get(dp_id)
        return dp.name if dp is not None else self.others.get(dp_id) or dp_id

    def place_name(self, place_id: str) -> str:
        place = self.places.get(place_id)
        return " / ".join(place.names) if place is not None else place_id


def _datapoints(archive: Archive, devices: Mapping[str, str]) -> dict[str, DataPoint]:
    found: dict[str, DataPoint] = {}
    for path in archive.records(r"/channels/\$[^/]+/knxdatapoints/\$[^/]+$"):
        element = archive.record(path)
        if element is None:
            continue
        listeners = tuple(
            address
            for child in element
            if local(child.tag) == "ListenerGroupAddresses"
            for item in child.iter()
            if (address := group_address((item.text or "").strip()))
        )
        device = path.split("/subdevices/", 1)[0]
        dp = DataPoint(
            path=path,
            id=entity_id(path),
            name=text(element, "EntityName"),
            logical_name=text(element, "LogicalName"),
            read=group_address(text(element, "ReadGroupAddress")),
            write=group_address(text(element, "WriteGroupAddress")),
            listeners=tuple(dict.fromkeys(listeners)),
            dpt=text(element, "DataTypeKnxString") or text(element, "DataTypeKnx"),
            type=text(element, "DataPointTypeUrn").rsplit(".", 1)[-1],
            device=devices.get(device, ""),
        )
        found[dp.id] = dp
    return found


def _places(archive: Archive) -> dict[str, Place]:
    found: dict[str, Place] = {}
    for path in archive.records(r"^projects/\$[^/]+(/typedelements/\$[^/]+)+$"):
        element = archive.record(path)
        kind = text(element, "Type")
        if kind not in _PLACE_KINDS:
            continue
        # The first level is the top of the tree (the building and devices, or the trades).
        root, *levels = path.split("/typedelements/")
        names = [
            text(
                archive.record(
                    root + "".join(f"/typedelements/{p}" for p in levels[: i + 1])
                ),
                "EntityName",
            )
            for i in range(1, len(levels))
        ]
        name = text(element, "EntityName")
        place_id = entity_id(path)
        found[place_id] = Place(
            path,
            place_id,
            name,
            kind,
            text(element, "Subtype"),
            tuple(names) or (name,),
        )
    return found


def _parameters(element: ET.Element | None) -> tuple[TileParameter, ...]:
    if element is None:
        return ()
    for child in element:
        if local(child.tag) == "FunctionParameters":
            return tuple(map(_parameter, child))
    return ()


def _parameter(element: ET.Element) -> TileParameter:
    name, kind = local(element.tag), element.get("type", "")
    value, default = (element.text or "").strip(), element.get("defaultValue", "")
    if is_secret(kind):
        value, default = "***" if value else "", "***" if default else ""
    value, default = shown_value(name, value), shown_value(name, default)
    return TileParameter(name, value, element.get("label", ""), default, kind)


def _user_name(archive: Archive, path: str) -> str:
    element = archive.record(path)
    name = text(element, "EntityName")
    if (
        not name
        or name in _HIDDEN_USERS
        or text(element, "BuiltInType") in _HIDDEN_USERS
    ):
        return ""
    return name


def _tiles(
    archive: Archive, places: Mapping[str, Place], datapoints: Mapping[str, DataPoint]
) -> dict[str, Tile]:
    # A link is read from both of its files, in case one is missing.
    from_datapoints: dict[str, list[str]] = defaultdict(list)
    for dp in datapoints.values():
        for _, target in archive.linked(dp.path, "datapointviews"):
            if _SLOT.search(target):
                from_datapoints[target].append(dp.id)
    from_others: dict[str, list[str]] = defaultdict(list)
    for path in archive.records(r"/internaldatapoints/\$[^/]+$"):
        for _, target in archive.linked(path, "datapointviews"):
            if _SLOT.search(target):
                from_others[target].append(entity_id(path))
    found: dict[str, Tile] = {}
    for path in archive.children(f"{archive.root}/channelviews"):
        element = archive.record(path)
        slots: list[Slot] = []
        for slot_path in archive.children(f"{path}/datapointviews"):
            slot = archive.record(slot_path)
            linked = [
                entity_id(target)
                for _, target in archive.linked(slot_path, "knxdatapoints")
                if target
            ] + from_datapoints.get(slot_path, [])
            others = [
                entity_id(target)
                for link, target in archive.linked(slot_path)
                if target and link.kind != "knxdatapoints"
            ] + from_others.get(slot_path, [])
            slots.append(
                Slot(
                    slot_path,
                    entity_id(slot_path),
                    text(slot, "EntityName"),
                    text(slot, "DataPointTypeUrn").rsplit(".", 1)[-1],
                    text(slot, "DataPointUrn"),
                    tuple(dict.fromkeys(linked)),
                    tuple(dict.fromkeys(others)),
                )
            )
        targets: dict[str, list[str]] = defaultdict(list)
        for link, target in archive.linked(path, *_TILE_LINKS):
            if target:
                targets[link.kind].append(target)
        tile_id = entity_id(path)
        found[tile_id] = Tile(
            path=path,
            id=tile_id,
            name=text(element, "EntityName"),
            type=text(element, "Urn").rsplit(".", 1)[-1],
            channel_type=text(element, "ChannelTypeId").rsplit(".", 1)[-1],
            full_name=text(element, "FullName"),
            icon=text(element, "IconId"),
            logical_name=text(element, "LogicalName"),
            parameters=_parameters(element),
            slots=tuple(slots),
            locations=tuple(
                entity_id(t) for t in targets["locations"] if entity_id(t) in places
            ),
            trades=tuple(
                entity_id(t) for t in targets["trades"] if entity_id(t) in places
            ),
            devices=tuple(
                name
                for t in targets["devices"]
                if (name := text(archive.record(t), "EntityName"))
            ),
            users=tuple(
                sorted(
                    {
                        name
                        for t in targets["users"]
                        if (name := _user_name(archive, t))
                    },
                    key=str.casefold,
                )
            ),
            shows_channel=any(t for _, t in archive.linked(path, "channels")),
        )
    return found


def _devices(archive: Archive) -> tuple[Device, ...]:
    found: list[Device] = []
    for path in archive.records(
        r"^projects/\$[^/]+/projectparts/\$[^/]+/devices/\$[^/]+$"
    ):
        element = archive.record(path)
        part = archive.record(path.split("/devices/", 1)[0])
        channel_types: Counter[str] = Counter()
        for channel in archive.records(
            "^" + re.escape(path) + r"/subdevices/\$[^/]+/channels/\$[^/]+$"
        ):
            urn = text(archive.record(channel), "ChannelTypeUrn")
            channel_types[urn.rsplit(".", 1)[-1] or "?"] += 1
        found.append(
            Device(
                path,
                entity_id(path),
                text(element, "EntityName"),
                text(part, "EntityName"),
                text(part, "SystemType"),
                text(element, "DeviceTypeUrn") or text(element, "LogicalName"),
                dict(sorted(channel_types.items())),
            )
        )
    return tuple(found)


def _schedule(element: ET.Element) -> Schedule:
    values: dict[str, list[str]] = defaultdict(list)
    for item in element.iter():
        if item is not element:
            values[local(item.tag)].append((item.text or "").strip())
    kinds = values["Type"]
    return Schedule(
        time=next(iter(values["Time"]), ""),
        kind=kinds[0] if kinds else "",
        weekdays=next(iter(values["WeekDays"]), ""),
        recurrence=kinds[1] if len(kinds) > 1 else "",
        enabled=next(iter(values["Enabled"]), "").lower() != "false",
        offset=next(iter(values["Offset"]), ""),
        direction=next(iter(values["Direction"]), ""),
        earliest=next(iter(values["AtEarliest"]), ""),
    )


def _timers(archive: Archive, tiles: Mapping[str, Tile]) -> tuple[Timer, ...]:
    found: list[Timer] = []
    for path in archive.records(r"/channels/\$[^/]+$"):
        element = archive.record(path)
        if element is None or not text(element, "ChannelTypeUrn").endswith(_TIMERS):
            continue
        datapoints = tuple(
            dict.fromkeys(
                entity_id(e.get("EntityId", "")).lower()
                for e in element.iter()
                if local(e.tag) == "SceneDataPoint" and e.get("EntityId")
            )
        )
        schedules = tuple(
            _schedule(e) for e in element.iter() if local(e.tag) == "Timer"
        )
        if not datapoints and not schedules:
            # One of the hundreds the X1 keeps ready, not set up.
            continue
        shown = [
            tiles[entity_id(target)].name
            for _, target in archive.linked(path, "channelviewtrigger")
            if entity_id(target) in tiles
        ]
        found.append(
            Timer(
                path,
                entity_id(path),
                text(element, "EntityName"),
                shown[0] if shown else "",
                datapoints,
                schedules,
            )
        )
    return tuple(found)


def _changes(archive: Archive) -> tuple[Change, ...]:
    found = [
        Change(
            text(element, "Created"),
            text(element, "Author"),
            text(element, "Key") or text(element, "SubType"),
        )
        for path in archive.children(f"{archive.root}/changes")
        if (element := archive.record(path)) is not None
    ]
    return tuple(sorted(found, key=lambda c: c.when, reverse=True))


def _logic_uses(prj: Project) -> dict[str, list[LogicUse]]:
    found: dict[str, list[LogicUse]] = defaultdict(list)
    for page in prj.pages.values():
        for node in page.nodes.values():
            kind = node.type.rsplit(".", 1)[-1]
            role = (
                "sends"
                if kind == "DatapointAction"
                else "triggered"
                if kind == "DatapointEvent"
                else "uses"
            )
            paths = {
                p.datapoint_path
                for p in (*node.inputs, *node.outputs)
                if p.datapoint_path
            }
            for path in paths:
                found[entity_id(path).lower()].append(
                    LogicUse(page.name, page.state, node.name, kind, role)
                )
    return found


def _references(
    datapoints: Mapping[str, DataPoint],
    tiles: Mapping[str, Tile],
    places: Mapping[str, Place],
    timers: Iterable[Timer],
    prj: Project | None,
) -> dict[str, References]:
    by_tile: dict[str, list[TileUse]] = defaultdict(list)
    for tile in tiles.values():
        rooms = tuple(
            " / ".join(places[p].names) for p in tile.locations if p in places
        )
        for slot in tile.slots:
            for dp in slot.datapoints:
                by_tile[dp.lower()].append(
                    TileUse(tile.name, tile.id, slot.name, rooms, tile.users)
                )
    by_timer: dict[str, list[str]] = defaultdict(list)
    for timer in timers:
        for dp in timer.datapoints:
            by_timer[dp].append(timer.tile or timer.name)
    logic = _logic_uses(prj) if prj is not None else {}
    found: dict[str, References] = {}
    for dp_id in datapoints:
        key = dp_id.lower()
        found[dp_id] = References(
            tuple(by_tile.get(key, ())),
            tuple(logic.get(key, ())),
            tuple(by_timer.get(key, ())),
        )
    return found


def _main_type(dpt: str) -> str:
    return dpt.split(".", 1)[0].strip() if "." in dpt else "?"


def _check(
    datapoints: Mapping[str, DataPoint],
    tiles: Mapping[str, Tile],
    references: Mapping[str, References],
) -> ProjectCheck:
    on_address: dict[int, list[DataPoint]] = defaultdict(list)
    writers: dict[int, list[str]] = defaultdict(list)
    for dp in datapoints.values():
        for address in dp.addresses:
            on_address[address].append(dp)
        if dp.write:
            writers[dp.write].append(dp.id)
    clashes: list[TypeClash] = []
    for address in sorted(on_address):
        types = {_main_type(dp.dpt) for dp in on_address[address]}
        if "5" in types:
            types.discard("3")
        if len(types) > 1:
            clashes.append(
                TypeClash(address, tuple(dp.id for dp in on_address[address]))
            )
    return ProjectCheck(
        type_clashes=tuple(clashes),
        shared_writes=tuple(
            TypeClash(address, tuple(ids))
            for address, ids in sorted(writers.items())
            if len(ids) > 1
        ),
        without_address=tuple(dp.id for dp in datapoints.values() if not dp.addresses),
        unused=tuple(dp_id for dp_id, refs in references.items() if not refs.used),
        empty_slots=tuple(
            (tile.id, slot.name)
            for tile in tiles.values()
            if not tile.shows_channel
            for slot in tile.slots
            if not slot.datapoints and not slot.others
        ),
    )


def read(
    data: bytes, changes: Mapping[str, bytes | None], prj: Project | None
) -> Content:
    """Everything the editor shows of the archive beside the logic of ``prj``."""
    archive = Archive(data, changes)
    project = archive.record(archive.root)
    devices = _devices(archive)
    places = _places(archive)
    datapoints = _datapoints(archive, {d.path: d.name for d in devices})
    tiles = _tiles(archive, places, datapoints)
    timers = _timers(archive, tiles)
    references = _references(datapoints, tiles, places, timers, prj)
    users = sorted(
        {
            name
            for path in archive.children(f"{archive.root}/users")
            if (name := _user_name(archive, path))
        },
        key=str.casefold,
    )
    others = {
        *(i for t in tiles.values() for s in t.slots for i in s.others),
        *(i for t in timers for i in t.datapoints if i not in datapoints),
    }
    return Content(
        project_id=entity_id(archive.root),
        project_name=text(project, "EntityName") or text(project, "ProjectName"),
        created=text(project, "Created"),
        modified=text(project, "LastModified"),
        datapoints=datapoints,
        tiles=tiles,
        places=places,
        devices=devices,
        users=tuple(users),
        timers=timers,
        changes=_changes(archive),
        references=references,
        check=_check(datapoints, tiles, references),
        others={i: text(archive.record_of(i), "EntityName") for i in sorted(others)},
    )


def redacted(element: ET.Element) -> str:
    """The record as XML text with its secret fields masked."""
    copy = ET.fromstring(ET.tostring(element))
    for item in copy.iter():
        # A tile's parameter is secret by its name or its type, its default too.
        secret = is_secret(local(item.tag)) or is_secret(item.get("type", ""))
        if secret and (item.text or len(item)):
            item.text = "***"
            for child in list(item):
                item.remove(child)
        elif item.text:
            item.text = shown_value(local(item.tag), item.text)
        # A parameter of a logic node has its name and its value in attributes.
        parameter = item.get("Name", "")
        for attribute, value in item.attrib.items():
            if secret and attribute == "defaultValue":
                item.attrib[attribute] = "***"
            else:
                name = parameter if attribute == "Value" else local(attribute)
                item.attrib[attribute] = shown_value(name, value)
    return ET.tostring(copy, encoding="unicode")


class NotFound(LookupError):
    """No record, or more than one, matches what a caller named."""


def _find[T](
    items: Iterable[T], ref: str, what: str, key: Callable[[T], tuple[str, str]]
) -> T:
    """By id, then by exact name, then by the one name that contains ``ref`` (any case)."""
    wanted = ref.strip().casefold()
    if not wanted:
        raise NotFound(f"no {what} given")
    rows = [(item, *key(item)) for item in items]
    for mode in ("id", "name", "part"):
        hits = [
            item
            for item, item_id, name in rows
            if (mode == "id" and item_id.casefold() == wanted)
            or (mode == "name" and name.casefold() == wanted)
            or (mode == "part" and wanted in name.casefold())
        ]
        if len(hits) == 1:
            return hits[0]
        if hits:
            names = ", ".join(sorted(f"{key(h)[1]} [{key(h)[0]}]" for h in hits)[:12])
            raise NotFound(f"{len(hits)} {what}s match {ref!r}: {names}")
    raise NotFound(f"no {what} matches {ref!r}")


def find_datapoint(content: Content, ref: str) -> DataPoint:
    return _find(
        content.datapoints.values(), ref, "KNX data point", lambda d: (d.id, d.name)
    )


def find_tile(content: Content, ref: str) -> Tile:
    return _find(content.tiles.values(), ref, "tile", lambda t: (t.id, t.name))


def find_place(content: Content, ref: str, kind: str | None = None) -> Place:
    """By id, by its whole path, by its own name (or the end of its path), then by a part."""
    places = [p for p in content.places.values() if kind is None or p.kind == kind]
    wanted = ref.strip().casefold()
    if not any(wanted in (p.id.casefold(), _path(p.names)) for p in places):
        # "Kitchen" is the kitchen, also beside a "Kitchen Pantry".
        places = [
            p
            for p in places
            if wanted in (_path(p.names[i:]) for i in range(len(p.names)))
        ] or places
    return _find(places, ref, "place", lambda p: (p.id, " / ".join(p.names)))


def _path(names: Sequence[str]) -> str:
    return " / ".join(names).casefold()


@dataclass(frozen=True)
class NameRow:
    """A data point beside the name its group address has in the KNX project."""

    datapoint: str  # id
    name: str
    address: int  # the address the name is taken from; 0 if none fits
    via: str  # "write", "read" or "listener"
    project_name: str
    # "same", "different", "spacing" (only spaces differ), "ambiguous" (its addresses have
    # different names), "shared" (another data point sends on its address too) or
    # "not_in_project"
    status: str
    # For "different" and "spacing": unique among the data points; "" if that is its name already
    new_name: str


_BREAKS = re.compile(r" *[\t\r\n][\t\r\n ]*")


def _spaced(name: str) -> str:
    return " ".join(name.split())


def _one_line(name: str) -> str:
    """``name`` with each tab or line break, and the spaces around it, as one space."""
    return _BREAKS.sub(" ", name).strip()


def compare_names(
    content: Content, project: Mapping[int, Sequence[str]]
) -> list[NameRow]:
    """Each data point with an address beside the name of that address in the KNX project
    (``project``: the names of each raw address there).

    The address it sends on decides; else all of its addresses the project names have to lead to
    one name. Addresses without a name count as not in the project. A tab or line break in a
    project's name becomes a space.
    """
    named = {
        a: {line for n in names if (line := _one_line(n))}
        for a, names in project.items()
    }
    named = {a: names for a, names in named.items() if names}
    senders = Counter(d.write for d in content.datapoints.values() if d.write in named)
    rows: dict[str, NameRow] = {}
    resolved: list[tuple[DataPoint, int, str, str]] = []
    for dp in content.datapoints.values():
        if not dp.addresses:
            continue
        names = {a: named[a] for a in dp.addresses if a in named}
        if dp.write in names and senders[dp.write] > 1:
            rows[dp.id] = NameRow(
                dp.id,
                dp.name,
                dp.write,
                "write",
                " / ".join(sorted(names[dp.write])),
                "shared",
                "",
            )
            continue
        if dp.write in names and len(names[dp.write]) == 1:
            resolved.append((dp, dp.write, "write", next(iter(names[dp.write]))))
            continue
        every = {n for found in names.values() for n in found}
        if not every:
            rows[dp.id] = NameRow(dp.id, dp.name, 0, "", "", "not_in_project", "")
            continue
        if len(every) > 1:
            rows[dp.id] = NameRow(
                dp.id,
                dp.name,
                min(names),
                "",
                " / ".join(sorted(every)),
                "ambiguous",
                "",
            )
            continue
        address = dp.read if dp.read in names else min(names)
        via = "read" if address == dp.read else "listener"
        resolved.append((dp, address, via, next(iter(every))))
    # Names that stay are taken before the new ones are given.
    renamed = {dp.id for dp, _, _, name in resolved if name != dp.name}
    used = {d.name for d in content.datapoints.values() if d.id not in renamed}
    for dp, address, via, project_name in resolved:
        target = dp.name if dp.id not in renamed else unique_name(project_name, used)
        used.add(target)
        status = (
            "same"
            if project_name == dp.name
            else "spacing"
            if _spaced(project_name) == _spaced(dp.name)
            else "different"
        )
        rows[dp.id] = NameRow(
            dp.id,
            dp.name,
            address,
            via,
            project_name,
            status,
            "" if target == dp.name else target,
        )
    return [rows[d] for d in content.datapoints if d in rows]


def unique_name(name: str, used: set[str]) -> str:
    """``name``, or ``name (2)``, ``name (3)``, … whichever is not in ``used`` first."""
    if name not in used:
        return name
    number = 2
    while f"{name} ({number})" in used:
        number += 1
    return f"{name} ({number})"
