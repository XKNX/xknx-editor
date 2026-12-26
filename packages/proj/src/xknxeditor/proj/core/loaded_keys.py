"""Which device the loaded keys of ``<Security>`` belong to.

``@LoadedToolKey`` and the other ``@Loaded…`` attributes say what one physical device holds, the one
with the serial number the project has. When that becomes the serial number of another device (a
replacement, or a number typed in), the keys are kept in ``<LoadedKeys>`` under the old number: the
other device does not hold them, but they are the only way into the one that does. They return with
its serial number. Only the project file has ``<LoadedKeys>``, a ``.knxproj`` has no place for it.

It also has the Tool Keys a device may have taken without its answer arriving, one
``<UnconfirmedKey Device="serial number" Key="…"/>`` each, until the device is known to have one
key. They have a name and attributes of their own, so that an editor that does not know them leaves
them as they are, and encrypts them again with a new project password.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from xknxeditor.proj.models import Device

LOADED_KEYS = "LoadedKeys"
#: What the project stores of a device's KNX Secure data, by its name in ``extra_subtrees``.
SECURITY_SUBTREES = ("Security", "BusInterfaces", LOADED_KEYS)
_TOOL_KEY = "LoadedToolKey"
_LOADED = (
    _TOOL_KEY,
    "LoadedIPRoutingBackboneKey",
    "LoadedDeviceAuthenticationCodeHash",
    "LoadedDeviceManagementPasswordHash",
)
_SERIAL = "SerialNumber"
_UNCONFIRMED = "UnconfirmedKey"
# What the subtrees of a device with a Tool Key it holds or may have taken contain.
KEY_NAMES = (_TOOL_KEY, _UNCONFIRMED)
_DEVICE = "Device"
_KEY = "Key"


@dataclass
class HeldKeys:
    """What the project knows of the keys one physical device holds, as stored. ``tool_keys``: the
    loaded one, then those it may have taken, the last one first. ``others``: the other
    ``@Loaded…`` attributes."""

    tool_keys: list[str] = field(default_factory=list[str])
    others: dict[str, str] = field(default_factory=dict[str, str])

    def add(self, more: HeldKeys) -> None:
        """Add what is only in ``more``, behind what is known here."""
        self.tool_keys += [key for key in more.tool_keys if key not in self.tool_keys]
        self.others = {**more.others, **self.others}


def held_keys(
    serial: str, subtrees: Mapping[str, str] | None, stored: Callable[[str], str]
) -> tuple[str, dict[str, HeldKeys]]:
    """Whose the loaded keys of a device with the serial number ``serial`` are ("" when that is not
    known), and all keys it has by the serial number of the device that holds them. ``stored``
    gives each key as it is to be compared."""
    security, kept = _parse(subtrees, "Security"), _parse(subtrees, LOADED_KEYS)
    own = serial or kept.get(_SERIAL, "")
    found = {own: _held(security, stored)}
    for entry in kept.iterfind(_DEVICE):
        found.setdefault(entry.get(_SERIAL, ""), HeldKeys()).add(_held(entry, stored))
    for entry in kept.iterfind(_UNCONFIRMED):
        if key := entry.get(_KEY):
            keys = HeldKeys([stored(key)])
            found.setdefault(entry.get(_DEVICE) or own, HeldKeys()).add(keys)
    return own, {
        serial: keys for serial, keys in found.items() if keys.tool_keys or keys.others
    }


def with_held_keys(
    subtrees: Mapping[str, str] | None,
    serial: str,
    own: str,
    keys: Mapping[str, HeldKeys],
) -> dict[str, str] | None:
    """The ``subtrees`` with these keys instead of theirs, the inverse of :func:`held_keys`: for a
    device with the serial number ``serial``, whose loaded keys are of the device ``own``."""
    security, kept = _parse(subtrees, "Security"), _parse(subtrees, LOADED_KEYS)
    for name in _LOADED:
        security.attrib.pop(name, None)
    kept.attrib.pop(_SERIAL, None)
    for entry in [*kept.iterfind(_DEVICE), *kept.iterfind(_UNCONFIRMED)]:
        kept.remove(entry)
    for owner, held in keys.items():
        loaded = dict(held.others)
        if held.tool_keys:
            loaded[_TOOL_KEY] = held.tool_keys[0]
        if owner == own:
            security.attrib.update(loaded)
        else:
            ET.SubElement(kept, _DEVICE, {_SERIAL: owner, **loaded})
        for key in held.tool_keys[1:]:
            ET.SubElement(kept, _UNCONFIRMED, {_DEVICE: owner, _KEY: key})
    if own and not serial and keys:
        kept.set(_SERIAL, own)
    return _with(subtrees, {"Security": security, LOADED_KEYS: kept})


def _held(element: ET.Element, stored: Callable[[str], str]) -> HeldKeys:
    loaded = {name: stored(v) for name in _LOADED if (v := element.get(name))}
    tool_key = loaded.pop(_TOOL_KEY, None)
    return HeldKeys([] if tool_key is None else [tool_key], loaded)


def set_serial_number(
    device: Device, serial: str, *, same_device: bool = False
) -> None:
    """Give the device the serial number ``serial`` (as the project stores it). Unless it is known
    to be the ``same_device``, the loaded keys go with the old number and those of the new one
    return. An empty number is not known, not another one: the keys stay, with a note whose they
    are, for the next number."""
    if serial == device.serial_number:
        return
    security, kept = _read(device, "Security"), _read(device, LOADED_KEYS)
    owner = _owner(device, kept)
    device.serial_number = serial
    loaded = {
        name: security.attrib[name] for name in _LOADED if name in security.attrib
    }
    if not loaded and not len(kept):
        return
    for entry in kept.iterfind(_UNCONFIRMED):
        if entry.get(_DEVICE, "") in ("", owner):
            entry.set(_DEVICE, (same_device and serial) or owner or serial)
    kept.attrib.pop(_SERIAL, None)
    if not serial:
        if owner:
            kept.set(_SERIAL, owner)
    # Without loaded keys here, the same device has them under its number already: when the step is
    # redone after all others.
    elif owner and owner != serial and not (same_device and loaded):
        entries = {entry.get(_SERIAL): entry for entry in kept.iterfind("Device")}
        for number in (owner, serial) if loaded else (serial,):
            if number in entries:
                kept.remove(entries[number])
        for name in loaded:
            del security.attrib[name]
        if loaded:
            ET.SubElement(kept, "Device", {_SERIAL: owner, **loaded})
        if serial in entries:
            security.attrib.update(
                {k: v for k, v in entries[serial].attrib.items() if k in _LOADED}
            )
    _store(device, {"Security": security, LOADED_KEYS: kept})


def unconfirmed_keys(device: Device) -> list[str]:
    """The Tool Keys the device may have taken, as stored, the last one first."""
    return [entry.get(_KEY, "") for entry in _unconfirmed(device)[1]]


def set_unconfirmed_keys(device: Device, keys: Sequence[str]) -> None:
    """Keep ``keys`` (as stored) as the only ones the device may have taken. Those of a device with
    another serial number stay."""
    kept, entries = _unconfirmed(device)
    if not entries and not keys:
        return
    for entry in entries:
        kept.remove(entry)
    for key in keys:
        ET.SubElement(kept, _UNCONFIRMED, {_DEVICE: _owner(device, kept), _KEY: key})
    _store(device, {LOADED_KEYS: kept})


def _unconfirmed(device: Device) -> tuple[ET.Element, list[ET.Element]]:
    kept = _read(device, LOADED_KEYS)
    owners = ("", _owner(device, kept))
    return kept, [
        entry
        for entry in kept.iterfind(_UNCONFIRMED)
        if entry.get(_DEVICE, "") in owners
    ]


def _owner(device: Device, kept: ET.Element) -> str:
    """The serial number of the device the loaded keys are of, "" when it is not known."""
    return device.serial_number or kept.get(_SERIAL, "")


def _read(device: Device, name: str) -> ET.Element:
    return _parse(device.extra_subtrees, name)


def _parse(subtrees: Mapping[str, str] | None, name: str) -> ET.Element:
    raw = (subtrees or {}).get(name)
    try:
        return ET.fromstring(raw) if raw else ET.Element(name)
    except ET.ParseError:
        return ET.Element(name)


def _store(device: Device, elements: dict[str, ET.Element]) -> None:
    device.extra_subtrees = _with(device.extra_subtrees, elements)


def _with(
    subtrees: Mapping[str, str] | None, elements: dict[str, ET.Element]
) -> dict[str, str] | None:
    changed = dict(subtrees or {})
    for name, element in elements.items():
        if element.attrib or len(element):
            changed[name] = ET.tostring(element, encoding="unicode")
        else:
            changed.pop(name, None)
    return changed or None
