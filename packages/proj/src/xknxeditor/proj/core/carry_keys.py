"""The way into the devices, carried into a restored backup.

A device commissioned securely only takes the Tool Key it holds, and its factory key (FDSK) is found
by its serial number. A backup from before a key was loaded has neither. :func:`carry_keys` gives
them to the restored project, by these rules:

1. A device is the one with the same id that the same step added, or that came from an imported file
   with the same id there, as far as nothing shows that the id means another device there (see
   ``Knowledge.tell_apart``). One the open project removed, or that belongs to another project
   imported over the one of the backup, is looked for by its serial number, also among those the
   open project removed.
2. The device keeps the keys of both projects, first those of the one with the later download. A
   download tries one after the other and notes the one the device answered to: a key too many
   costs a moment, a lost one the way into the device.
3. The serial number is that of the open project when something was loaded or unloaded since, or
   when the backup has none. The MAC address and the Sequence Number go with it.
4. Keys of devices that were replaced stay with their serial numbers (see :mod:`.loaded_keys`).
5. The certificates (FDSK) the backup does not have are added, also in the steps of the backup that
   replace the list of certificates, and take the place of one that cannot be used: all of them when
   the open project goes on from the state of the backup, else only those of the serial numbers of
   its devices. The others can be of another house.

The keys of a device the backup does not have cannot be kept, nor the certificates left out:
:class:`LostKey` tells which.
No key is ever part of what is told."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from itertools import groupby
from typing import Any, cast

from sqlalchemy import String, or_
from sqlalchemy.orm import Session

from xknxeditor.proj.core.carry_loaded import Knowledge, Load, LostKey, dicts
from xknxeditor.proj.core.events import SetDeviceCertificates
from xknxeditor.proj.core.fdsk import InvalidFdskError, parse_certificate
from xknxeditor.proj.core.loaded_keys import HeldKeys, held_keys, with_held_keys
from xknxeditor.proj.core.project_secrets import (
    InvalidProjectPassword,
    ProjectCipher,
    recrypt,
)
from xknxeditor.proj.models import Event, Project

_TIME = re.compile(
    r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(?:Z|\+00:00)", re.ASCII
)
_MAC = "MACAddress"
_SEQUENCE = "SequenceNumber"
_SEQUENCE_TIME = "SequenceNumberTimestamp"
_CERTIFICATES = "DeviceCertificates"


class _Keys:
    """The keys of both projects in one form, so that equal ones are equal texts: as the restored
    project stores them."""

    def __init__(
        self, restored: ProjectCipher | None, current: ProjectCipher | None
    ) -> None:
        self._restored, self._current = restored, current
        self._stored: dict[str, str] = {}

    def of_backup(self, stored: str) -> str:
        try:
            text = self._restored.value(stored) if self._restored else stored
        except (InvalidProjectPassword, ValueError):
            return stored
        return self._stored.setdefault(text or "", stored)

    def of_current(self, stored: str) -> str:
        """Empty for a key that cannot be read."""
        try:
            text = self._current.value(stored) if self._current else stored
        except (InvalidProjectPassword, ValueError):
            return ""
        if not text or text.startswith("enc1:"):
            return ""
        if text not in self._stored:
            seal = self._restored.seal_attribute if self._restored else str
            self._stored[text] = seal(text)
        return self._stored[text]

    def usable(self, certificate: ET.Element) -> bool:
        """Whether a certificate can be used, stored as the restored project does it."""
        serial, stored = certificate.get("SerialNumber"), certificate.get("FDSK")
        try:
            code = self._restored.value(stored) if self._restored else stored
            parse_certificate(serial or "", code or "")
        except (InvalidFdskError, InvalidProjectPassword, ValueError):
            return False
        return True


@dataclass
class _Known:
    """What a project knows of the way into one device."""

    load: Load
    # Whose the loaded keys are, and all keys by the serial number of the device that has them.
    owner: str
    keys: dict[str, HeldKeys]

    @property
    def subtrees(self) -> Mapping[str, str]:
        return self.load.values.get("extra_subtrees") or {}

    @property
    def mac_address(self) -> str | None:
        config = cast("dict[str, str]", self.load.values.get("ip_config") or {})
        return config.get(_MAC)

    def later_than(self, other: _Known) -> bool:
        """Whether its last download is known to be a later one."""
        time, before = _moment(self.load.time), _moment(other.load.time)
        return bool(time and before and time > before)


class _Carry:
    def __init__(self, backup: Knowledge, now: Knowledge, keys: _Keys) -> None:
        self._backup, self._now = backup, now
        self._keys = keys
        # Whether the restored project was given a key.
        self.sealed = False
        # The serial numbers of its devices, also of those a step can bring back.
        self.serial_numbers: set[str] = set()
        present = [self._known(load) for load in now.rows.values()]
        self._present = {known.load.device_id: known for known in present}
        # The last state of each device, by its id and its origin.
        self._states = {
            (known.load.device_id, known.load.origin): known
            for known in (*map(self._known, now.kept.values()), *present)
        }
        self._by_serial: dict[str, list[_Known]] = defaultdict(list)
        for known in present:
            if known.owner:
                self._by_serial[known.owner].append(known)
        # Those the project removed, and those of its undone steps.
        self._gone = [
            known
            for known in self._states.values()
            if known is not self._present.get(known.load.device_id)
        ]

    def _known(self, load: Load) -> _Known:
        subtrees = load.values.get("extra_subtrees")
        owner, keys = held_keys(load.serial_number, subtrees, self._keys.of_current)
        for held in keys.values():
            held.tool_keys = [key for key in held.tool_keys if key]
            held.others = {name: key for name, key in held.others.items() if key}
        known = {k: held for k, held in keys.items() if held.tool_keys or held.others}
        return _Known(load, owner, known)

    def changes(self, load: Load, *, bare: bool = False) -> dict[str, Any]:
        """The fields of a device of the backup that change. ``bare``: it is kept without its
        serial number, which later steps give it."""
        subtrees = load.values.get("extra_subtrees")
        was = _Known(
            load, *held_keys(load.serial_number, subtrees, self._keys.of_backup)
        )
        own = self._states.get((load.device_id, load.origin))
        now = own
        if own is None or own is not self._present.get(load.device_id):
            # It can have been added again.
            now = next(iter(self._by_serial.get(was.owner, ())), own)
        if now is None:
            now = next(self._gone_with(was.owner), None)
        self.serial_numbers.add(was.owner)
        if now is None:
            return {}
        serial, owner, moved = self._serial(was, now)
        self.serial_numbers.add(owner)
        sources = [now, *(k for k in self._by_serial.get(owner, ()) if k is not now)]
        if own is not None and own is not now:
            sources.append(own)
        sources += [k for k in self._gone_with(owner) if k not in sources]
        sources.insert(0 if was.later_than(now) else len(sources), was)
        keys: dict[str, HeldKeys] = {}
        for source in sources:
            for holder, held in source.keys.items():
                # A key of a device that is not known is the one of this device.
                keys.setdefault(holder or owner, HeldKeys()).add(held)
        changed: dict[str, Any] = {}
        same_keys = (owner, keys) == (was.owner, was.keys)
        if not same_keys or (serial != load.serial_number and not bare):
            subtrees = with_held_keys(subtrees, "" if bare else serial, owner, keys)
            self.sealed |= bool(keys)
        # Read after a secure download, so of the device whose key was noted then.
        same = [
            source
            for source in sources
            if source.owner in ("", owner)
            and (source is was or source.owner in source.keys)
        ]
        subtrees = self._sequence(subtrees, same)
        if (subtrees or None) != (was.subtrees or None):
            changed["extra_subtrees"] = subtrees
        if bare:
            return changed
        if serial != load.serial_number:
            changed["serial_number"] = serial
        mac_address = now.mac_address
        if (moved or now.load.serial_number == serial) and (
            mac_address or serial != load.serial_number
        ):
            config = dict(load.values.get("ip_config") or {})
            config.pop(_MAC, None)
            if mac_address:
                config[_MAC] = mac_address
            if config != (load.values.get("ip_config") or {}):
                changed["ip_config"] = config or None
        return changed

    def _gone_with(self, owner: str) -> Iterator[_Known]:
        """The devices the open project does not have any more with this serial number."""
        return (known for known in self._gone if owner and known.owner == owner)

    @staticmethod
    def _serial(was: _Known, now: _Known) -> tuple[str, str, bool]:
        """The serial number the device gets, whose its loaded keys are, and whether that is from
        the open project."""
        later = now.later_than(was)
        # A device that was only given a key by a restore has no later download. The backup can
        # have it already, under the number before a new one was typed in.
        known = now.owner in now.keys and not was.keys.keys() & {was.owner, now.owner}
        since = later or known or now.load.revision > was.load.revision
        if later or (
            now.load.serial_number
            and not was.later_than(now)
            and (since or not was.load.serial_number)
        ):
            return now.load.serial_number, now.owner, True
        return was.load.serial_number, was.owner or now.owner, False

    @staticmethod
    def _sequence(
        subtrees: dict[str, str] | None, sources: Sequence[_Known]
    ) -> dict[str, str] | None:
        """``subtrees`` with the Sequence Number of the device that was read last."""
        read = [_sequence_of(source.subtrees) for source in sources]
        last = max(
            read,
            default=dict[str, str](),
            key=lambda f: (bool(f), f.get(_SEQUENCE_TIME, "")),
        )
        if last == _sequence_of(subtrees or {}):
            return subtrees
        security = _security(subtrees or {})
        for name in (_SEQUENCE, _SEQUENCE_TIME):
            security.attrib.pop(name, None)
        security.attrib.update(last)
        changed = {**(subtrees or {})}
        changed.pop("Security", None)
        if security.attrib or len(security):
            changed["Security"] = ET.tostring(security, encoding="unicode")
        return changed

    def devices(self) -> None:
        for device_id, device in self._backup.devices.items():
            for name, value in self.changes(self._backup.rows[device_id]).items():
                setattr(device, name, value)

    def history(self) -> None:
        """The devices the steps of the backup can bring back."""
        steps = {step.id: step for step in self._backup.steps}
        for step_id, kept in groupby(self._backup.kept.items(), lambda i: i[0][0]):
            step = steps[step_id]
            # A new object: a change inside of the old one would not be written.
            data = deepcopy(step.data)
            # All of them first: a change can add a dict.
            places = list(dicts({"type": step.type, "data": data}))
            any_changed = False
            for (_step_id, place), load in kept:
                changed = self.changes(load, bare=step.reverted)
                if not changed:
                    continue
                any_changed = True
                if step.reverted:
                    places[place]["data"]["security"] = changed["extra_subtrees"] or {}
                else:
                    places[place].update(changed)
            if any_changed:
                step.data = data

    def lost(self) -> list[LostKey]:
        """The devices of the open project with a key no device of the restored one has now. When it
        was imported over that of the backup, also those removed from it since."""
        there: set[str] = set()
        for device in self._backup.devices.values():
            _owner, keys = held_keys(
                device.serial_number, device.extra_subtrees, self._keys.of_backup
            )
            there.update(key for held in keys.values() for key in held.tool_keys)
        gone = [] if self._now.continues else self._gone
        lost: dict[LostKey, None] = {}
        for known in (*self._present.values(), *gone):
            device_id = known.load.device_id
            name = known.load.values.get("name") or ""
            # The id can be that of another device by now.
            other = self._present.get(device_id, known) is not known
            for holder, held in known.keys.items():
                if not there.issuperset(held.tool_keys):
                    own = holder == known.owner and not other
                    serial = "" if own else holder
                    lost[LostKey(device_id, name, serial, other)] = None
        return list(lost)


def _moment(time: str | None) -> tuple[str, str] | None:
    """A stored UTC time to compare it: the fraction of a second is written without zeros at the
    end. None for one that is not known."""
    found = _TIME.fullmatch(time or "")
    return (found[1], found[2] or "") if found else None


def _security(subtrees: Mapping[str, str]) -> ET.Element:
    try:
        return ET.fromstring(subtrees.get("Security") or "<Security/>")
    except ET.ParseError:
        return ET.Element("Security")


def _sequence_of(subtrees: Mapping[str, str]) -> dict[str, str]:
    attributes = _security(subtrees).attrib
    return {
        name: attributes[name]
        for name in (_SEQUENCE, _SEQUENCE_TIME)
        if name in attributes
    }


def _certificates(raw: str | None) -> ET.Element:
    try:
        return ET.fromstring(raw) if raw else ET.Element(_CERTIFICATES)
    except ET.ParseError:
        return ET.Element(_CERTIFICATES)


def _with_certificates(
    raw: str | None, more: Mapping[str, ET.Element], keys: _Keys
) -> str:
    """The certificates with those of ``more``, by serial number, that are not among them. One
    that cannot be used makes way."""
    certificates = _certificates(raw)
    known = {entry.get("SerialNumber") for entry in certificates if keys.usable(entry)}
    added = {serial: entry for serial, entry in more.items() if serial not in known}
    for entry in list(certificates):
        if entry.get("SerialNumber") in added:
            certificates.remove(entry)
    certificates.extend(added.values())
    return ET.tostring(certificates, encoding="unicode")


def _add_certificates(
    restored: Session,
    current: Session,
    serial_numbers: Collection[str] | None,
    keys: _Keys,
) -> tuple[bool, list[LostKey]]:
    """Add the certificates of these serial numbers, or with None all of them. Returns whether one
    was added, and those left out."""
    project, before = restored.query(Project).one(), current.query(Project).one()
    subtrees = project.info_subtrees or {}
    raw = subtrees.get(_CERTIFICATES)
    # Whether each serial number has one that can be used.
    known: dict[str | None, bool] = {}
    for entry in _certificates(raw):
        serial = entry.get("SerialNumber")
        known[serial] = known.get(serial, False) or keys.usable(entry)
    more: dict[str, ET.Element] = {}
    left_out: dict[str, LostKey] = {}
    for entry in _certificates((before.info_subtrees or {}).get(_CERTIFICATES)):
        serial, code = entry.get("SerialNumber"), keys.of_current(entry.get("FDSK", ""))
        if not serial or not code or known.get(serial):
            continue
        entry.set("FDSK", code)
        if (serial in known or serial in more) and not keys.usable(entry):
            continue
        if serial_numbers is None or serial in serial_numbers:
            more[serial] = entry
        else:
            left_out[serial] = LostKey(None, "", serial)
    lost = list(left_out.values())
    if not more:
        return False, lost
    project.info_subtrees = {
        **subtrees,
        _CERTIFICATES: _with_certificates(raw, more, keys),
    }
    # Each such step has the whole list, which an undo or a redo puts in place.
    name = SetDeviceCertificates.event_type
    steps = restored.query(Event).filter(
        or_(Event.type == name, Event.data.cast(String).contains(f'"{name}"'))
    )
    for step in steps:
        data = deepcopy(step.data)
        for values in list(dicts({"type": step.type, "data": data})):
            if values.get("type") == name:
                for field in ("certificates", "old_certificates"):
                    stored = values["data"].get(field)
                    values["data"][field] = _with_certificates(stored, more, keys)
        step.data = data
    return True, lost


def carry_keys(
    restored: Session,
    current: Session,
    backup: Knowledge,
    now: Knowledge,
    restored_cipher: ProjectCipher | None,
    current_cipher: ProjectCipher | None,
) -> tuple[list[LostKey], bool]:
    """Take the way into the devices from the project ``current`` over into the ``restored`` one,
    which replaces it. ``backup`` and ``now`` are what the two know, read before anything is
    changed. A ``restored`` project without a password gets that of the open one when it is given
    a key or a certificate. Only ``restored`` is changed, the caller commits. Returns the devices
    whose key the restored project does not have and the certificates left out, and whether it was
    given the password."""
    # Keys are sealed for the project they come to.
    keys = _Keys(restored_cipher or current_cipher, current_cipher)
    carry = _Carry(backup, now, keys)
    carry.devices()
    carry.history()
    serial_numbers = None if now.continues else carry.serial_numbers
    sealed, left_out = _add_certificates(restored, current, serial_numbers, keys)
    sealed |= carry.sealed
    lost = [*carry.lost(), *left_out]
    if restored_cipher is not None or current_cipher is None or not sealed:
        return lost, False
    recrypt(restored, None, current_cipher)
    project, before = restored.query(Project).one(), current.query(Project).one()
    project.password_salt = before.password_salt
    project.password_check = before.password_check
    return lost, True
