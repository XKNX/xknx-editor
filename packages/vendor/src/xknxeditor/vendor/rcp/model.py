"""The configuration of a Busch-Jaeger/ABB SMARTtouch (RCP) (6136/100C, application 6136
"Switch/Value/1" 2.x) as the RCP tool keeps it: read-only."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

__all__ = [
    "PAGES",
    "Channel",
    "CommunicationObject",
    "Function",
    "Link",
    "ObjectFlags",
    "Panel",
    "Setting",
    "object_dpt",
    "object_size",
]

# The function that holds the pages (the start page's buttons and their pages' controls).
PAGES = "Prod_HomepageButtons"

# Object types of the tool's product data (the group address's type for a linked object):
# their size, and the main type of the datapoints they carry.
_SIZES: dict[int, tuple[str, str]] = {
    1: ("1 Bit", "DPT-1"),
    2: ("4 Bit", "DPT-3"),
    3: ("1 Bit", "DPT-1"),
    4: ("1 Bit", "DPT-1"),
    5: ("2 Bit", "DPT-2"),
    6: ("3 Bytes", "DPST-10-1"),
    7: ("3 Bytes", "DPST-11-1"),
    8: ("2 Bytes", "DPT-9"),
    9: ("2 Bytes", "DPT-9"),
    10: ("2 Bytes", "DPT-9"),
    11: ("1 Byte", "DPT-5"),
    12: ("1 Byte", "DPT-5"),
    13: ("1 Byte", "DPT-5"),
    14: ("1 Byte", "DPT-5"),
    15: ("1 Byte", "DPT-5"),
    16: ("4 Bytes", "DPT-13"),
    17: ("4 Bytes", "DPT-12"),
    18: ("2 Bytes", "DPT-8"),
    19: ("2 Bytes", "DPT-7"),
    20: ("2 Bytes", "DPT-9"),
    21: ("2 Bytes", "DPT-9"),
    22: ("2 Bytes", "DPT-9"),
    23: ("2 Bytes", "DPT-9"),
    24: ("1 Byte", ""),
    25: ("2 Bytes", ""),
    26: ("3 Bytes", ""),
    27: ("4 Bytes", ""),
    28: ("14 Bytes", "DPT-16"),
    29: ("4 Bytes", "DPT-14"),
    30: ("14 Bytes", "DPT-16"),
}


def object_size(object_type: int) -> str | None:
    """The size of an object of ``object_type`` (``"1 Bit"``, ``"2 Bytes"``, …); None for a
    type whose size the configuration does not fix."""
    entry = _SIZES.get(object_type)
    return entry[0] if entry else None


def object_dpt(object_type: int) -> str:
    """The datapoint type an object of ``object_type`` carries, or ``""``."""
    entry = _SIZES.get(object_type)
    return entry[1] if entry else ""


@dataclass(frozen=True, slots=True)
class Link:
    """A group address an object is linked to (``address``: the raw 16-bit address;
    ``internal``: one of the panel's internal addresses, which never reach the bus)."""

    address: int
    name: str
    sending: bool
    internal: bool = False


@dataclass(frozen=True, slots=True)
class ObjectFlags:
    communication: bool
    read: bool
    write: bool
    transmit: bool
    update: bool
    read_on_init: bool

    def descriptor(self, linked: bool) -> int:
        """The flags byte of the object's descriptor (priority low), as the panel holds it
        for a linked object."""
        bits = (
            (self.communication and linked, 0x04),
            (self.read, 0x08),
            (self.write, 0x10),
            (self.read_on_init, 0x20),
            (self.transmit, 0x40),
            (self.update, 0x80),
        )
        return 0x03 | sum(bit for on, bit in bits if on)


@dataclass(frozen=True, slots=True)
class CommunicationObject:
    """A group object of the panel: ``number`` is its number in the panel's tables (from 1)."""

    number: int
    key: str  # the product object, e.g. "App_CtrlSTaster+Obj_Schalten1"
    name: str  # its name in the product data, e.g. "Switch"
    object_type: int
    flags: ObjectFlags
    links: tuple[Link, ...] = ()
    stored_size: str | None = None
    default_flags: ObjectFlags | None = None  # the product object's

    @property
    def size(self) -> str | None:
        return self.stored_size or object_size(self.object_type)

    @property
    def dpt(self) -> str:
        return "" if self.stored_size is not None else object_dpt(self.object_type)


@dataclass(frozen=True, slots=True)
class Setting:
    """A parameter of a channel: ``value`` as the tool shows it, ``raw`` as stored.

    ``kind``: "text", "choice", "number", "time", "symbol" (the number of a symbol), "group"
    (a heading over ``settings``), "column" or "table" (such as switching times)."""

    key: str
    label: str
    value: str
    raw: int | float | str | None = None
    kind: str = "number"
    visible: bool = True
    settings: tuple[Setting, ...] = ()


@dataclass(frozen=True, slots=True)
class Channel:
    """A channel: a page, a control on a page, a time program, a logic function, …

    ``name`` is the tool's name for it ("Page 1", "Symbol1"); ``text`` what the user typed
    (a page's or button's name, "" when none); ``kind`` the function chosen for it ("Push
    button", "Room thermostat"); ``symbols`` the numbers of its symbols, each with the text of
    its setting ("Symbol for 1"; "" for a button's fixed symbol); ``visible`` whether the tool
    shows it (a hidden channel is kept for its group objects)."""

    key: str
    name: str
    text: str
    application: str
    kind: str
    active: bool
    symbols: tuple[tuple[str, int], ...] = ()
    settings: tuple[Setting, ...] = ()
    objects: tuple[CommunicationObject, ...] = ()
    channels: tuple[Channel, ...] = ()
    visible: bool = True

    @property
    def title(self) -> str:
        return f"{self.name}: {self.text}" if self.text else self.name

    def all_objects(self) -> Iterator[CommunicationObject]:
        yield from self.objects
        for channel in self.channels:
            yield from channel.all_objects()

    def setting(self, key: str) -> Setting | None:
        """The setting whose key is ``key`` or ends with ``"+" + key``, also nested."""
        for item in _flat(self.settings):
            if item.key == key or item.key.endswith("+" + key):
                return item
        return None


@dataclass(frozen=True, slots=True)
class Function:
    """A function of the panel ("Basic settings", "Pages", "Time programs", …)."""

    key: str
    name: str
    channels: tuple[Channel, ...] = ()


@dataclass(frozen=True, slots=True)
class Panel:
    functions: tuple[Function, ...]
    group_addresses: Mapping[int, str] = field(default_factory=dict[int, str])
    start_page: str = ""

    @property
    def objects(self) -> tuple[CommunicationObject, ...]:
        """Every group object, by number."""
        return tuple(
            sorted(
                (
                    obj
                    for function in self.functions
                    for channel in function.channels
                    for obj in channel.all_objects()
                ),
                key=lambda obj: obj.number,
            )
        )

    @property
    def pages(self) -> tuple[Channel, ...]:
        """The pages (each a button of the start page), active or not."""
        for function in self.functions:
            if function.key == PAGES:
                return function.channels
        return ()

    @property
    def links(self) -> int:
        return sum(len(obj.links) for obj in self.objects)

    def function(self, key: str) -> Function | None:
        return next((f for f in self.functions if f.key == key), None)


def _flat(settings: tuple[Setting, ...]) -> Iterator[Setting]:
    for setting in settings:
        yield setting
        yield from _flat(setting.settings)
