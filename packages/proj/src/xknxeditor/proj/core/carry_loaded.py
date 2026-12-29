"""What the devices hold, carried into a restored backup.

A backup says what was loaded when it was made. What was loaded or unloaded since only the project
that was open before knows. :func:`carry_loaded` tells the restored project, by these rules:

1. ``Device.loaded_revision`` and ``Device.last_download`` name one load of a device: each load and
   unload counts the first up, and so does a restore. Undo leaves it. A load stamps the second. When
   both projects have the same, nothing was loaded in between and the device stays as the backup
   has it.
2. Otherwise a part stays loaded only when it is loaded in both projects with the same content. The
   content is compared as stored, never decrypted.
3. A device whose address or serial number another device was loaded with since holds that one,
   also when the other one was unloaded, its download was cut off, or it was given a new address
   after that.
4. A device in the backup's history that was loaded since comes back as not loaded.
5. A restore notes the loads the restored project does not have (:class:`DeviceLoad`), to go back
   later. Such a note alone is enough only when that project did not have the device at all.
6. The digest of a coupler's filter table is that of the one it was loaded with last, so the
   coupler needs a download when the restored project has another table. A digest that is not known
   counts as outdated.

The open project can be another one than that of the backup, when it was imported over it. Both count
their devices from 1, so an id alone tells nothing: see ``Load.origin`` and
:meth:`Knowledge.tell_apart`.

What is unclear counts as not loaded, which only takes another download. Three things are not seen,
all about another device at the address: a load before its line or area was given another number or
removed, a load whose adding was undone and dropped by another edit, and a new address it was given
in version 0.18.
"""

from __future__ import annotations

import datetime
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import String, delete, inspect, or_
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from xknxeditor.proj.core import ip_secure
from xknxeditor.proj.core.events import (
    COM_OBJECT_FLAGS,
    LOADED_FIELDS,
    AddDevice,
    MoveDevice,
)
from xknxeditor.proj.core.ga_security import (
    device_security_tables,
    secured_group_addresses,
)
from xknxeditor.proj.core.ip_settings import ASSIGN_AUTO, ASSIGN_FIXED
from xknxeditor.proj.core.medium import MEDIUM_IP, MEDIUM_PL
from xknxeditor.proj.core.origin import read_origin
from xknxeditor.proj.models import (
    Area,
    Base,
    ComObject,
    ComObjectLink,
    Device,
    DeviceLoad,
    Event,
    GroupAddress,
    Installation,
    Line,
    Project,
    Segment,
)

_TABLE = Base.metadata.tables[DeviceLoad.__tablename__]
_ADDRESS = "individual_address_loaded"
_APPLICATION = "application_program_loaded"
_MEDIUM = "medium_config_loaded"
# What the last download left in ``extra_attributes``.
_LOAD_DATA = ("LoadedImage", "CheckSums")
# The digest of a filter table that is not known, but not the one the project has.
_OUTDATED_TABLE = ""


# See ``Load.origin``; a tuple for a device that is not the one the backup has with the same id.
_Origin = datetime.datetime | str | tuple[str, int]
_UNLIKE = "unlike the backup"


@dataclass(frozen=True)
class Carried:
    """What :func:`carry_loaded` changed. ``parts``: by device id, the parts (names of
    ``LOADED_FIELDS``) that no longer count as loaded. ``tables``: the devices that got another
    ``filter_table_digest``, which only means something for couplers. ``lost_keys``: the devices
    whose KNX Secure key the restored project does not have, and the certificates left out. ``protected``: it had no password and
    was given that of the open project, as it holds a key now (see :mod:`.carry_keys`)."""

    parts: dict[int, tuple[str, ...]]
    tables: frozenset[int]
    lost_keys: tuple[LostKey, ...] = ()
    protected: bool = False


@dataclass(frozen=True)
class LostKey:
    """A device of the open project that holds a KNX Secure key the restored one does not have.
    ``serial_number`` (as the project stores it) is set when the key is that of another device,
    which it was before or after a replacement. ``id_reused``: the device was removed, and another
    one has its id by now. ``device_id`` None: not a key a device holds, but the scanned certificate
    (FDSK) for the device with this serial number."""

    device_id: int | None
    name: str
    serial_number: str = ""
    id_reused: bool = False


class Load:
    """The last load of a device as a project knows it: from the device's row, from the step that
    removed the device, or ``noted`` by an earlier restore. A ``past`` one only tells that something
    was loaded at an address: before the device was given another one, before an undo, or before it
    was unloaded or its download was cut off."""

    def __init__(
        self,
        values: Mapping[str, Any],
        address: str,
        added: datetime.datetime | None = None,
        *,
        noted: bool = False,
        past: bool = False,
        raised: bool = False,
    ) -> None:
        # As the project had them when it was read.
        self.values = values
        self.device_id: int = values["id"]
        self.revision: int = values.get("loaded_revision") or 0
        # Noted for a device the restored project had too (see :class:`DeviceLoad`).
        self.shared = bool(values.get("shared"))
        self.time: str | None = values.get("last_download")
        self.key = self.device_id, self.revision, self.time
        # The individual address it was loaded with, empty when that is not known.
        self.address = address
        self.serial_number: str = values.get("serial_number") or ""
        self.source_id: str = values.get("source_id") or ""
        # Tells the device together with its id: the time of the step that added it, for an imported
        # one its id in the file it came from. The id alone is not enough: SQLite gives that of a
        # removed device to the next, and the devices of every project count from 1. Two houses made
        # from the same .knxproj cannot be told apart, nor can an export that gives the id to a new
        # device with the address or the name of the one before, as long as no Puid or serial number
        # shows it (see :meth:`Knowledge.tell_apart`).
        self.added = added
        self.origin: _Origin = added or self.source_id
        self.puid: int | None = values.get("puid")
        self.program: str | None = values.get("application_program_ref_id")
        self.digest: str | None = values.get("filter_table_digest")
        self.parts = {part for part in LOADED_FIELDS if values.get(part)}
        self.noted = noted
        self.past = past or bool(values.get("past"))
        # Otherwise nothing was ever written into the device, or nothing is known of it. A download
        # cut off only counts the revision up, and so does a restore (``raised``).
        self.used = bool(self.time or self.parts or (self.revision and not raised))


def dicts(data: Any) -> Iterator[dict[str, Any]]:
    """Every dict in the data of a step, also those of the steps in a composite."""
    waiting = [data]
    while waiting:
        item = waiting.pop()
        if isinstance(item, dict):
            values = cast("dict[str, Any]", item)
            yield values
            inner = list(values.values())
        else:
            inner = cast("list[Any]", item)
        # Reversed, so that they come in the order they are in.
        waiting += [i for i in reversed(inner) if isinstance(i, (dict, list))]


def _values(row: Base) -> dict[str, Any]:
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


# Devices as rows, each with the time of the step that added it (None for an imported one).
_Added = list[tuple[dict[str, Any], datetime.datetime | None]]


def _before_move(data: dict[str, Any]) -> dict[str, Any] | None:
    """The place a :class:`MoveDevice` took a device from, when it was loaded there."""
    device_id = data["device_id"]
    loaded: dict[str, Any] = data.get("address_loaded") or {}
    before = loaded.get(str(device_id))
    if not before or not before[0]:
        return None
    return {
        "id": device_id,
        "loaded_revision": before[1],
        "segment_id": data["old_segment_id"],
        "address": data["old_address"],
    }


def _unloaded(
    devices: _Added, moved: _Added, raised: Collection[tuple[int, int]]
) -> _Added:
    """The devices whose address does not count as loaded, although something was written into
    them: unloaded, or a download was cut off. Not one that only waits for a new address, nor one
    a restore marked as not loaded (``raised``)."""
    waiting = {(row["id"], step, row.get("loaded_revision")) for row, step in moved}
    return [
        (row, step)
        for row, step in devices
        if not row.get(_ADDRESS)
        and (row["id"], row.get("loaded_revision")) not in raised
        and (row["id"], step, row.get("loaded_revision")) not in waiting
    ]


def _other_import(load: Load, other: Load) -> bool:
    """Whether two loads are of different imported devices, although their ids are the same."""
    imported = not (load.noted or other.noted or load.added or other.added)
    return imported and load.origin != other.origin


def _same_history(one: Session, other: Session) -> bool:
    """Whether two project files are states of the same one. Either their histories start from the
    same state, or they share a step: a state of an earlier version tells no start, and can have been
    given another one later."""
    start = _start(one)
    if start and start == _start(other):
        return True
    steps = [
        {(step.id, step.timestamp) for step in session.query(Event.id, Event.timestamp)}
        for session in (one, other)
    ]
    return not steps[0].isdisjoint(steps[1])


def _start(session: Session) -> str:
    """The state a project's history starts from, empty when that is not known."""
    try:
        return read_origin(session, session.query(Project.id).scalar() or "")
    except DatabaseError:
        # Of a damaged project: what can still be read of the rest tells enough.
        return ""


def _other_puid(loads: Sequence[Load], others: Sequence[Load]) -> bool:
    """Whether the devices of two projects had another ``Puid`` each in the files they came from. A
    device made in an earlier version, or in no file, has none."""
    mine, theirs = ({x.puid for x in each if x.puid} for each in (loads, others))
    return bool(mine and theirs and mine.isdisjoint(theirs))


def _undone_moves(moves: _Added, devices: _Added) -> _Added:
    """The places devices were moved to by steps undone now. They can have been loaded there: the
    undo only leaves their revision."""
    revisions = {(row["id"], step): row.get("loaded_revision") for row, step in devices}
    return [
        (
            {
                "id": data["device_id"],
                "loaded_revision": revisions.get((data["device_id"], step)),
                "segment_id": data["segment_id"],
                "address": data["address"],
            },
            step,
        )
        for data, step in moves
    ]


class Knowledge:
    """What a project knows of its devices: those it has, those it removed and those an earlier
    restore noted (:class:`DeviceLoad`)."""

    def __init__(self, session: Session, *, noted: bool = True) -> None:
        """``noted`` False: without those an earlier restore noted, which only tell what was
        loaded."""
        self._session = session
        # Whether it goes on from the state of the backup, or from an earlier one of the same
        # project file: no project was imported over it. See :meth:`tell_apart`.
        self.continues = False
        text = Event.data.cast(String)
        needed = "__model__", AddDevice.event_type, MoveDevice.event_type
        # The steps that brought a device here, moved it or can bring it back.
        self.steps = (
            session.query(Event)
            .filter(
                or_(
                    Event.reverted,
                    Event.type.in_(needed),
                    *(text.contains(f'"{name}"', autoescape=True) for name in needed),
                )
            )
            .order_by(Event.id)
            .all()
        )
        table: list[dict[str, Any]] = []
        if noted and inspect(session.connection()).has_table(_TABLE.name):
            rows = session.query(DeviceLoad).order_by(DeviceLoad.id)
            table = [{**_values(row), "id": row.device_id} for row in rows]
        # The devices, by id and revision, whose revision only a restore counted up.
        self.raised = {
            (row["id"], row["loaded_revision"]) for row in table if row["raised"]
        }
        added: dict[int, datetime.datetime] = {}
        # By a redo.
        added_again: dict[int, datetime.datetime] = {}
        # Rows, and for the last three the step that added the device.
        removed: list[dict[str, Any]] = []
        devices: _Added = []
        past: _Added = []
        undone: _Added = []
        # The devices kept in the steps, by the id of the step and their place in its ``dicts``.
        self.kept: dict[tuple[int, int], Load] = {}
        for step in self.steps:
            found = dicts({"type": step.type, "data": step.data})
            for place, values in enumerate(found):
                kind, data = values.get("type"), values.get("data")
                if kind == AddDevice.event_type and data:
                    if step.reverted:
                        past.append(({**data, "id": data["device_id"]}, step.timestamp))
                        added_again[data["device_id"]] = step.timestamp
                        row = {
                            "id": data["device_id"],
                            "extra_subtrees": data.get("security"),
                        }
                        self.kept[step.id, place] = Load(row, "", step.timestamp)
                    else:
                        added[data["device_id"]] = step.timestamp
                elif kind == MoveDevice.event_type and data and step.reverted:
                    device_id = data["device_id"]
                    by = added_again.get(device_id, added.get(device_id))
                    undone.append((data, by))
                elif step.reverted:
                    continue
                elif kind == MoveDevice.event_type and data:
                    if row := _before_move(data):
                        past.append((row, added.get(row["id"])))
                elif "__model__" in values:
                    removed.append(values)
                    if values["__model__"] == Device.__name__:
                        by = added.get(values["id"])
                        devices.append((values, by))
                        self.kept[step.id, place] = Load(values, "", by)
        # The topology with what was removed from it, by model and id.
        self._topology = {(row["__model__"], row["id"]): row for row in removed}
        for model in (Segment, Line, Area):
            for row in session.query(model):
                self._topology[model.__name__, row.id] = _values(row)
        self.devices = {
            row.id: row for row in session.query(Device).order_by(Device.id)
        }
        present = [(_values(row), added.get(i)) for i, row in self.devices.items()]
        self.loads = [self.load(row, step) for row, step in (*present, *devices)]
        self.rows = {load.device_id: load for load in self.loads[: len(present)]}
        known = [*present, *devices]
        past += _unloaded(known, past, self.raised)
        past += _undone_moves(undone, [*present, *past])
        # A step that moved an imported device does not tell its id in the file.
        sources = {row["id"]: row.get("source_id") for row, by in known if by is None}
        past = [
            (row if by else {**row, "source_id": sources.get(row["id"])}, by)
            for row, by in past
        ]
        self.past = [self.load(row, step, past=True) for row, step in past]
        # The devices the project has, had or gets by a redo: their origins by id.
        self.present: dict[int, set[_Origin]] = defaultdict(set)
        for load in (*self.loads, *self.past):
            self.present[load.device_id].add(load.origin)
        self.loads += [
            Load(row, row["address"], noted=True) for row in table if not row["raised"]
        ]
        self.by_id: dict[int, list[Load]] = defaultdict(list)
        # By address and by serial number.
        self.near: dict[tuple[str, str], list[Load]] = defaultdict(list)
        for load in self.loads:
            self.by_id[load.device_id].append(load)
        for load in (*self.loads, *self.past):
            if load.used:
                self.near["address", load.address].append(load)
                self.near["serial", load.serial_number].append(load)

    def tell_apart(self, backup: Knowledge) -> None:
        """Before this project, the open one, is compared with ``backup``: find the imported devices
        that have the id of another one there, and give them an origin of their own.

        An export of the editor counts the devices made in it anew each time, so after one was added
        or removed, the next ones have the ids their neighbors had in the export before. With the same
        serial number it is the same device, also when an earlier version did not keep its id in the
        file. Without one in common, the first of these that fits tells:

        1. The Puids differ: another device.
        2. The same address and the same name of its own (see :meth:`_names`): the same device. Two
           that changed places on the wall have the number of each other.
        3. The serial number of one is that of a device with another id in the other project: another
           device.
        4. Neither the address nor a name of its own in common: another device. So for a device
           without a name a new address is enough to count as another one.
        5. Otherwise the same device: a replaced one has a new number, which no other one has.

        What is left: a new device with the id of a removed one that also has its address, or its
        name, counts as the same one when the Puids do not tell and no other device has its number.
        The other way round, a device given a new number, a new address and a new name counts as
        another one, so its key is asked about.

        In a project that was not imported again an id stays with its device, so there the numbers of
        two devices can have been exchanged."""
        self.continues = _same_history(self._session, backup._session)
        if self.continues:
            return
        mine, theirs = self._imported(), backup._imported()
        my_numbers, their_numbers = self._numbers(), backup._numbers()
        my_names, their_names = self._names(), backup._names()
        origins: dict[tuple[int, _Origin], _Origin] = {}
        for (device_id, origin), loads in mine.items():
            numbers = {load.serial_number for load in loads} - {""}
            for (other_id, before), others in theirs.items():
                if other_id != device_id or (before != origin and before and origin):
                    continue
                known = {load.serial_number for load in others} - {""}
                if numbers & known:
                    origins[device_id, origin] = before
                    continue
                if before != origin:
                    continue
                device = device_id, origin
                same_name = bool(my_names[device] & their_names[device])
                same_address = bool(self._places(loads) & backup._places(others))
                if not _other_puid(loads, others):
                    if same_name and same_address:
                        continue
                    if (same_name or same_address) and not (
                        any(their_numbers[n] - {device_id} for n in numbers)
                        or any(my_numbers[n] - {device_id} for n in known)
                    ):
                        continue
                origins[device] = (_UNLIKE, device_id)
        if not origins:
            return
        for load in {id(x): x for x in self._own_loads()}.values():
            load.origin = origins.get((load.device_id, load.origin), load.origin)
        for device_id in {device_id for device_id, _origin in origins}:
            self.present[device_id] = {
                origins.get((device_id, origin), origin)
                for origin in self.present[device_id]
            }

    def _own_loads(self) -> Iterator[Load]:
        """The loads of the devices the project has, had or gets by a redo."""
        for load in (*self.loads, *self.past, *self.kept.values()):
            if not load.noted:
                yield load

    def _imported(self) -> dict[tuple[int, _Origin], list[Load]]:
        """The loads of the devices no step added, by their ids and origins."""
        found: dict[tuple[int, _Origin], list[Load]] = defaultdict(list)
        for load in self._own_loads():
            if load.added is None:
                found[load.device_id, load.origin].append(load)
        return found

    def _numbers(self) -> dict[str, set[int]]:
        """The ids of the devices that have or had each serial number."""
        found: dict[str, set[int]] = defaultdict(set)
        for load in self._own_loads():
            if load.serial_number:
                found[load.serial_number].add(load.device_id)
        return found

    def _names(self) -> dict[tuple[int, _Origin], set[str]]:
        """The names of their own the devices have, or had when removed: not empty, and of no other device. One
        added from the catalog has no name, and a name given twice does not tell which it is."""
        devices: dict[str, set[tuple[int, _Origin]]] = defaultdict(set)
        for load in self._own_loads():
            if name := (load.values.get("name") or "").strip():
                devices[name].add((load.device_id, load.origin))
        found: dict[tuple[int, _Origin], set[str]] = defaultdict(set)
        for name, those in devices.items():
            if len(those) == 1:
                found[next(iter(those))].add(name)
        return found

    def _places(self, loads: Iterable[Load]) -> set[str]:
        """The individual address a device has, or had when it was removed, whether it was loaded
        there or not. Not one it was moved away from: another device can have that by now."""
        places = {
            self.place(load.values)
            for load in loads
            if not load.past and load.values.get("address") is not None
        }
        return places - {""}

    def load(
        self,
        values: Mapping[str, Any],
        added: datetime.datetime | None = None,
        *,
        past: bool = False,
    ) -> Load:
        address = self.place(values) if past or values.get(_ADDRESS) else ""
        raised = (values["id"], values.get("loaded_revision")) in self.raised
        return Load(values, address, added, past=past, raised=raised)

    def has(self, load: Load) -> bool:
        """Whether the project has the device of a load, had it or gets it by a redo. Of a noted
        load only the id is known."""
        origins = self.present.get(load.device_id, ())
        return bool(origins) if load.noted else load.origin in origins

    def other(self, before: Knowledge, device_id: int) -> bool:
        """Whether the two projects mean different devices by an id, as far as they tell."""
        mine, theirs = self.present.get(device_id), before.present.get(device_id)
        return bool(mine and theirs and mine.isdisjoint(theirs))

    def place(self, device: Mapping[str, Any]) -> str:
        """The individual address of a device, with its installation: each has its own bus. Empty
        for a device on no line."""
        try:
            segment = self._topology["Segment", device["segment_id"]]
            line = self._topology["Line", segment["line_id"]]
            area = self._topology["Area", line["area_id"]]
        except KeyError:
            return ""
        numbers = f"{area['address']}.{line['address']}.{device['address']}"
        return f"{area['installation_id']}/{numbers}"

    def knows(self, load: Load) -> bool:
        """Whether the project, a backup, had this load already."""
        known = self.by_id.get(load.device_id, ())
        if load.past and load.noted:
            return any(own.key == load.key for own in known)
        if load.past:
            rows = (own for own in known if not own.noted and own.origin == load.origin)
            return any(load.revision <= own.revision for own in rows)
        # A restore counts one up without a load, so only two more tell of an unload since.
        return any(
            own.time == load.time and load.revision <= own.revision + 1
            for own in known
            # Without a time only the same device has the same load.
            if own.noted
            or own.origin == load.origin
            or (load.time and not _other_import(own, load))
        )

    def same(self, was: Load) -> Load | None:
        """The same load of the device, when nothing was loaded or unloaded since."""
        known = self.by_id.get(was.device_id, [])
        # Without a time only the same imported device has the same load.
        same = [
            load
            for load in known
            if load.key == was.key
            and not load.past
            and not _other_import(was, load)
            and (was.time or (was.source_id and load.source_id == was.source_id))
        ]
        own = next((load for load in same if not load.noted), None)
        noted = [load for load in same if load.noted]
        if own is not None:
            # Version 0.18 did not count an unload. A state restored without the application looks
            # alike, but its load is noted.
            uncounted = _APPLICATION in was.parts - own.parts
            if uncounted and own.program == was.program and not noted:
                return None
            return own
        return next((load for load in noted if not load.shared), None)

    def removed(self, was: Load) -> Load | None:
        """The last load of a device the project removed."""
        loads = self.kept.values()
        mine = (
            x for x in loads if (x.device_id, x.origin) == (was.device_id, was.origin)
        )
        return next(mine, None)

    def new_revision(self, device_id: int, own: int) -> int:
        """A revision that is new for a backup, so none of its steps marks a part as loaded again,
        and not below the one this project knows."""
        known = (load.revision for load in self.by_id.get(device_id, ()))
        return max((own + 1, *known))


class _Contents:
    """What the parts of a project's devices are made of, to compare with another state of the
    project."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._tables = device_security_tables(session)
        self._secures = bool(secured_group_addresses(session))
        # The number and the stored key of each group address, by its id and by what a bus
        # interface names it by.
        self._group_addresses: dict[int | str, tuple[int, str | None]] = {}
        for row in session.query(GroupAddress):
            value = row.address, row.security_key
            self._group_addresses[row.id] = value
            if row.source_id:
                self._group_addresses[row.source_id.rsplit("_", 1)[-1]] = value
        self._parts = {
            _ADDRESS: self._address,
            _APPLICATION: self._application,
            "communication_part_loaded": self._communication,
            _MEDIUM: self._medium,
            "parameters_loaded": self._parameters,
        }

    def same(self, part: str, device: Device, before: _Contents, held: Device) -> bool:
        """Whether a part is the same in both projects."""
        if part == _MEDIUM and not (_has_medium(device) or _has_medium(held)):
            return True
        content = self._parts[part](device)
        return content is not None and content == before._parts[part](held)

    def _address(self, device: Device) -> object:
        line = _line(device)
        if device.segment is None or line is None or device.address is None:
            return None
        return line, device.address, device.segment.domain_address

    def _application(self, device: Device) -> object:
        return device.application_program_ref_id, device.hardware2program_ref_id

    def _parameters(self, device: Device) -> object:
        instance = "instance_id", "ref_id", "repeat_index", "arguments"
        return (
            self._application(device),
            _rows(device.parameters, "ref_id", "value"),
            _rows(device.module_instances, *instance),
            _rows(device.binary_data, "name", "ref_id", "data"),
            _rows(device.addin_data, "app_id", "suffix", "data"),
        )

    def _communication(self, device: Device) -> object:
        """None for a coupler of a project with a secured group address: what it translates as a
        Security Proxy cannot be told without the products."""
        if device.address == 0 and self._secures:
            return None
        links: dict[int, list[tuple[int, bool]]] = defaultdict(list)
        for link, address in (
            self._session.query(ComObjectLink, GroupAddress.address)
            .join(ComObject, ComObject.id == ComObjectLink.com_object_id)
            .join(GroupAddress, GroupAddress.id == ComObjectLink.group_address_id)
            .filter(ComObject.device_id == device.id)
            .order_by(ComObjectLink.id)
        ):
            links[link.com_object_id].append((address, link.is_sending))
        names = "ref_id", "instance_ref_id", "priority", "acknowledges"
        objects = [
            _rows([row], *names, *sorted(COM_OBJECT_FLAGS)) + repr(links[row.id])
            for row in device.com_objects
        ]
        # A group address by its number and key, as its row can be another one. The entries of a
        # Security Proxy have the number already.
        tables = frozenset(
            (self._group_addresses.get(entry[0]), entry[1])
            if len(entry) == 2
            else entry
            for entry in self._tables.get(device.id, frozenset[Any]())
        )
        segment, installation = device.segment, _installation(device)
        powerline = segment is not None and segment.medium_type == MEDIUM_PL
        partners = installation.p2p_links_xml if installation else ""
        return (
            self._application(device),
            sorted(objects),
            _subtree(device, "Security"),
            tables,
            self._connected(device),
            self._address(device) if device.address == 0 else None,
            segment.domain_address if segment and powerline else None,
            partners if device.source_id and device.source_id in partners else "",
            (device.extra_attributes or {}).get("UnicastBroadcastBlocking"),
        )

    def _medium(self, device: Device) -> object:
        config = device.ip_config or {}
        assign = config.get("Assign") or ASSIGN_AUTO
        fixed = ("IPAddress", "SubnetMask", "DefaultGateway")
        additional = tuple(row.address for row in device.additional_addresses)
        installation = _installation(device)
        attributes = (installation.extra_attributes if installation else None) or {}
        return (
            assign,
            tuple(config.get(n) for n in fixed) if assign == ASSIGN_FIXED else None,
            additional,
            _line(device) if any(a is not None for a in additional) else None,
            (device.name, device.product_name),
            # The settings of KNXnet/IP Routing.
            sorted(item for item in attributes.items() if item[0].startswith("IP")),
            _subtree(device, "Security"),
            _subtree(device, "BusInterfaces"),
            self._connected(device),
        )

    def _connected(self, device: Device) -> object:
        """The group addresses of the device's bus interfaces."""
        raw = (device.extra_subtrees or {}).get("BusInterfaces")
        found: list[object] = []
        for element in ip_secure.bus_interfaces(raw).iter():
            ref = element.get("GroupAddressRefId") or ""
            address = self._group_addresses.get(ref.rsplit("_", 1)[-1])
            found.append((element.get("RefId"), ref, address))
        return tuple(found)


def _rows(rows: Sequence[Base], *names: str) -> str:
    """The values of rows in any order."""
    return repr(sorted(repr([getattr(row, name) for name in names]) for row in rows))


def _installation(device: Device) -> Installation | None:
    return device.segment.line.area.installation if device.segment else None


def _line(device: Device) -> tuple[int, int, int] | None:
    if device.segment is None:
        return None
    line = device.segment.line
    return line.area.installation_id, line.area.address, line.address


def _has_medium(device: Device) -> bool:
    """Whether the device has a medium configuration, as far as the project tells: every device is
    given the flag."""
    return bool(
        device.ip_config
        or device.additional_addresses
        or (device.extra_subtrees or {}).get("BusInterfaces")
        or (device.segment and device.segment.medium_type == MEDIUM_IP)
    )


def _subtree(device: Device, name: str) -> str | None:
    """A stored subtree without the keys and sequence numbers a download notes in it."""
    raw = (device.extra_subtrees or {}).get(name)
    if not raw:
        return None
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return raw
    for element in root.iter():
        for key in list(element.attrib):
            if key.startswith(("Loaded", "Sequence")):
                del element.attrib[key]
    if not root.attrib and not len(root):
        return None
    return ET.canonicalize(ET.tostring(root, encoding="unicode"), strip_text=True)


def _without_load_data(attributes: dict[str, str] | None) -> dict[str, str] | None:
    if not attributes or not any(name in attributes for name in _LOAD_DATA):
        return attributes
    return {k: v for k, v in attributes.items() if k not in _LOAD_DATA}


class _Carry:
    def __init__(
        self, restored: Session, current: Session, backup: Knowledge, now: Knowledge
    ) -> None:
        self.session = restored
        self.backup, self.now = backup, now
        self._contents, self._before = _Contents(restored), _Contents(current)
        self.raised = set(self.backup.raised)

    def _raise(self, device_id: int, own: int) -> int:
        """The new revision of a device of the backup."""
        revision = self.now.new_revision(device_id, own)
        self.raised.add((device_id, revision))
        return revision

    def _taken(self, was: Load, place: str) -> set[str]:
        """The parts the device cannot hold, because another one was loaded since at its address
        ``place`` or with its serial number."""
        near = [("address", place), ("serial", was.serial_number)]
        if _ADDRESS not in was.parts:
            # It is still at the address before.
            near += [
                ("address", load.address)
                for load in self.backup.past
                if load.revision == was.revision and self._own(was, load)
            ]
        others = [
            load
            for key in near
            if key[1]
            for load in self.now.near.get(key, ())
            if not self._own(was, load) and not self.backup.knows(load)
        ]
        if not others:
            return set()
        # At the same address the address is still right, as long as the other one is there.
        here = all(load.address == place and not load.past for load in others)
        return {part for part in LOADED_FIELDS if part != _ADDRESS or not here}

    def _own(self, was: Load, load: Load) -> bool:
        """Whether a load is one of the device itself."""
        if load.device_id != was.device_id:
            return False
        if load.noted:
            shared = load.shared and not self.now.other(self.backup, load.device_id)
            return shared or load.key == was.key
        return load.origin == was.origin

    def device(self, device: Device) -> tuple[str, ...]:
        """Carry over one device of the restored project. Returns the parts that are not loaded
        any more."""
        was = self.backup.rows[device.id]
        same = self.now.same(was)
        now = self.now.rows.get(device.id)
        if now and now.origin != was.origin:
            now = None
        held = same or now
        # Of a device removed since, only the time is taken over.
        last = held or self.now.removed(was)
        taken = self._taken(was, self.backup.place(_values(device)))
        if not was.used and not (last and last.used):
            return ()
        if same and not taken:
            # Noted since: what the coupler had when the project was opened.
            if device.filter_table_digest is None and same.digest:
                device.filter_table_digest = same.digest
            return ()
        kept = was.parts - taken
        if not same:
            before = self.now.devices.get(device.id)
            kept = {
                part
                for part in kept
                if now
                and before
                and part in now.parts
                and self._contents.same(part, device, self._before, before)
            }
        lost = tuple(p for p in LOADED_FIELDS if p in was.parts - kept)
        for part in lost:
            setattr(device, part, False)
        device.loaded_revision = self._raise(device.id, was.revision)
        device.last_download = last.time if last else None
        # Not None: opening the project would take its own table for the loaded one.
        table = held.digest if held and not taken else None
        device.filter_table_digest = table or _OUTDATED_TABLE
        if not device.application_program_loaded:
            device.extra_attributes = _without_load_data(device.extra_attributes)
        return lost

    def removed(self, row: dict[str, Any]) -> bool:
        """Carry over a removed device, which an undo brings back as the step keeps it. Returns
        whether it was changed."""
        was = self.backup.load(row)
        same = self.now.same(was)
        taken = self._taken(was, self.backup.place(row))
        if not was.used or (same and not taken):
            return False
        row.update(dict.fromkeys(LOADED_FIELDS, False))
        row["loaded_revision"] = self._raise(was.device_id, was.revision)
        # Its load is not known, so it is never the same as another one.
        row["last_download"] = None
        row["filter_table_digest"] = _OUTDATED_TABLE
        row["extra_attributes"] = _without_load_data(row.get("extra_attributes"))
        return True

    def history(self) -> None:
        """Carry over the devices the steps of the backup can bring back."""
        for step in self.backup.steps:
            if not (step.reverted or any("__model__" in v for v in dicts(step.data))):
                continue
            # A new object: a change inside of the old one would not be written.
            data = deepcopy(step.data)
            changed = False
            for values in dicts({"type": step.type, "data": data}):
                if step.reverted and values.get("type") == AddDevice.event_type:
                    # With a new revision a redo does not mark the device as loaded again.
                    added = values["data"]
                    if own := added.get("loaded_revision"):
                        added["loaded_revision"] = self._raise(added["device_id"], own)
                        changed = True
                elif not step.reverted and values.get("__model__") == Device.__name__:
                    changed |= self.removed(values)
            if changed:
                step.data = data

    def _entry(self, load: Load, shared: bool) -> tuple[Any, ...]:
        """The values of a :class:`DeviceLoad`."""
        load_values = load.revision, load.time, load.address, load.serial_number
        return load.device_id, *load_values, shared, load.past

    def note(self) -> None:
        """Note the loads the restored project does not have, for a later restore. Those only its
        table has are dropped: the project before forgot them, maybe with a later load."""
        self.session.flush()
        restored = [load for load in Knowledge(self.session).loads if not load.noted]
        there = {load.key for load in restored}
        with_application = {load.key for load in restored if _APPLICATION in load.parts}
        noted: dict[tuple[Any, ...], None] = {}
        for load in (*self.now.loads, *self.now.past):
            if load.past:
                known = not load.used or self.backup.knows(load)
            else:
                unloaded = _APPLICATION not in load.parts and not load.noted
                # Version 0.18 did not count an unload, so revision 0 does not tell of one. With the
                # application only loaded before it is noted too (see Knowledge.same).
                known = (
                    load.time is None
                    or (unloaded and load.revision == 0)
                    or load.key in (there if unloaded else with_application)
                )
            if not known:
                other = self.now.other(self.backup, load.device_id)
                shared = load.shared or self.backup.has(load)
                noted[self._entry(load, shared and not other)] = None
        before = [
            self._entry(load, load.shared) for load in self.backup.loads if load.noted
        ]
        if list(noted) == before and self.raised == self.backup.raised:
            return
        _TABLE.create(self.session.connection(), checkfirst=True)
        self.session.execute(delete(DeviceLoad))
        names = [column.name for column in _TABLE.columns if column.name != "id"]
        self.session.add_all(
            DeviceLoad(**dict(zip(names, entry, strict=False))) for entry in noted
        )
        self.session.add_all(
            DeviceLoad(device_id=device_id, loaded_revision=revision, raised=True)
            for device_id, revision in sorted(self.raised)
        )


def carry_loaded(
    restored: Session, current: Session, backup: Knowledge, now: Knowledge
) -> Carried:
    """Take what the devices hold from the project ``current`` over into the ``restored`` one,
    which replaces it. ``backup`` and ``now`` are what the two know, read before anything is
    changed. Only ``restored`` is changed, the caller commits. Both sessions have no security
    context, so both sides are computed alike."""
    carry = _Carry(restored, current, backup, now)
    devices = carry.backup.devices.values()
    tables = {device.id: device.filter_table_digest for device in devices}
    parts = {device.id: lost for device in devices if (lost := carry.device(device))}
    carry.history()
    carry.note()
    return Carried(
        parts, frozenset(d.id for d in devices if d.filter_table_digest != tables[d.id])
    )
