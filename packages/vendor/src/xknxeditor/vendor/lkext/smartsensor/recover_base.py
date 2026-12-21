"""What the parts of the SmartSensor reconstruction share: read-only views of the device
memories, the records being built, the parameters set to their defaults and the
communication objects with their group addresses."""

from __future__ import annotations

import re
import struct
from collections.abc import Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache

from xknxeditor.vendor.lkext.blob import ENCODING, Section
from xknxeditor.vendor.lkext.records import (
    BOOL_COUNT,
    PARAM_COUNT,
    STRING_COUNT,
    Record,
    RecordType,
)
from xknxeditor.vendor.lkext.smartsensor.catalog import labels, recovery
from xknxeditor.vendor.lkext.smartsensor.model import ON_OFF, Text

__all__ = [
    "NO_OBJECT",
    "TEXT_SIZE",
    "Context",
    "Db",
    "Default",
    "Failed",
    "Objects",
    "Rec",
    "View",
    "catalog_text",
    "decode",
    "float32",
    "modules",
    "signed",
]

TEXT_SIZE = 0x16
NO_OBJECT = 0xFFFF

_NEXT = 0x18
_PARAMS = 0x1C
_BOOLS = 0x68
_STRINGS = 0x74
_INTERNAL = 0x8000
# Object table: header, descriptor size and the field offsets in a descriptor.
_OBJECT_HEADER = 2
_DESCRIPTOR = 8
_FLAG_BYTE = 6
_TYPE = 7
# The flags of a descriptor: record field, bit and the name in the closing message.
_FLAGS = (
    (0x6B, 2, recovery.COMMUNICATION),
    (0x6C, 3, recovery.READ),
    (0x6E, 4, recovery.WRITE),
    (0x6D, 6, recovery.TRANSMIT),
    (0x6A, 7, recovery.STATUS_REQUEST),
)
_OFF = ON_OFF[1].text
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_OBJECT_NUMBER_BASE = 1000
_LINK_ENTRY = 4


class Failed(Exception):
    """A part stops: a read outside its memory, or a value it cannot go on with."""


@dataclass(frozen=True, slots=True)
class Default:
    """A parameter set to its default: the name of its record (``unit``), the parameter and
    the value, each a catalog text or a plain text such as a number."""

    unit: str
    parameter: Text | str
    value: Text | str

    @property
    def german(self) -> str:
        """The line of the plug-in's closing message."""
        return f"{self.unit}: {_german(self.parameter)} = {_german(self.value)}"


def _german(text: Text | str) -> str:
    return text if isinstance(text, str) else text.de


type _Pattern = tuple[re.Pattern[str], int, Text]


@cache
def _catalog_texts() -> tuple[dict[str, Text], tuple[_Pattern, ...]]:
    """The catalog's texts by their German text, and those with placeholders as patterns
    with the length of their fixed text; a German text with two English ones is left
    out."""
    english: dict[str, set[str]] = {}
    for msgid, german in labels().items():
        english.setdefault(german, set()).add(msgid)
    exact: dict[str, Text] = {}
    patterns: list[_Pattern] = []
    for german, msgids in english.items():
        if len(msgids) != 1:
            continue
        text = Text(next(iter(msgids)), german)
        names = _PLACEHOLDER.findall(german)
        fixed = len(_PLACEHOLDER.sub("", german).strip())
        if not names:
            exact[german] = text
        elif len(set(names)) == len(names) and fixed:
            parts = _PLACEHOLDER.split(german)
            pattern = "".join(
                f"(?P<{part}>.+?)" if index % 2 else re.escape(part)
                for index, part in enumerate(parts)
            )
            patterns.append((re.compile(pattern), fixed, text))
    return exact, tuple(patterns)


def catalog_text(text: Text | str) -> Text | str:
    """The catalog text whose German text ``text`` is, its placeholders filled (of the
    patterns that match, the one with the most fixed text); ``text`` when there is none or
    no single one."""
    if not isinstance(text, str):
        return text
    exact, patterns = _catalog_texts()
    found = exact.get(text)
    if found is not None:
        return found
    matches = sorted(
        (
            (fixed, template(**match.groupdict()))
            for pattern, fixed, template in patterns
            if (match := pattern.fullmatch(text)) is not None
        ),
        key=lambda found: found[0],
        reverse=True,
    )
    if not matches or (len(matches) > 1 and matches[0][0] == matches[1][0]):
        return text
    return matches[0][1]


def decode(data: bytes) -> str:
    """The text of a fixed text field: its bytes up to the first NUL, one character each."""
    return data.split(b"\0", 1)[0].decode(ENCODING, "surrogateescape")


def signed(byte: int) -> int:
    """A byte as a signed number."""
    return byte - (byte >> 7 << 8)


def float32(raw: int) -> float:
    """The IEEE single-precision value of ``raw``'s 32 bits."""
    return struct.unpack("<f", (raw & 0xFFFFFFFF).to_bytes(4, "little"))[0]


def modules(upc: View, konfig: View, kind: int) -> Iterator[int]:
    """The byte addresses of the modules of type ``kind`` in the UP controller's module
    table, read one entry after the other."""
    table = konfig.dword(0x20)
    for index in range(upc.word_at(table)):
        base = 2 * upc.word_at(table + 2 + 2 * index)
        if upc.word_at(base) == kind:
            yield base


class View:
    """The bytes of a memory from address ``start`` (a data manager of the plug-in). Words
    and double words are little endian unless ``big_endian``; a read outside the bytes raises
    ``Failed``. The ``*_at`` getters take absolute addresses, the others offsets."""

    __slots__ = ("big_endian", "data", "start")

    def __init__(self, data: bytes, start: int, *, big_endian: bool = False) -> None:
        self.data = data
        self.start = start
        self.big_endian = big_endian

    def _get(self, offset: int, size: int) -> bytes:
        if offset < 0 or offset + size > len(self.data):
            raise Failed(
                f"{size} byte(s) at {self.start + offset:#x} lie outside "
                f"{self.start:#x}..{self.start + len(self.data) - 1:#x}"
            )
        return self.data[offset : offset + size]

    def _number(self, offset: int, size: int) -> int:
        return int.from_bytes(
            self._get(offset, size), "big" if self.big_endian else "little"
        )

    def byte(self, offset: int) -> int:
        return self._get(offset, 1)[0]

    def bits(self, offset: int, shift: int, count: int) -> int:
        return self.byte(offset) >> shift & ((1 << count) - 1)

    def word(self, offset: int) -> int:
        return self._number(offset, 2)

    def dword(self, offset: int) -> int:
        return self._number(offset, 4)

    def byte_at(self, address: int) -> int:
        return self.byte(address - self.start)

    def bits_at(self, address: int, shift: int, count: int) -> int:
        return self.bits(address - self.start, shift, count)

    def word_at(self, address: int) -> int:
        return self.word(address - self.start)

    def dword_at(self, address: int) -> int:
        return self.dword(address - self.start)

    def block(self, address: int, size: int) -> bytes:
        return self._get(address - self.start, size)

    def sub(self, address: int, size: int, readable: int | None = None) -> View:
        """A view of ``size`` bytes copied from ``address``, of which the first ``readable``
        can be read."""
        data = self.block(address, size)
        return View(data[:readable], address, big_endian=self.big_endian)

    def text(self, address: int) -> str:
        """The 22-byte text field at ``address``."""
        return decode(self.block(address, TEXT_SIZE))

    def texts(self, address: int, count: int) -> list[str]:
        """``count`` NUL-terminated texts one after the other from ``address``."""
        result: list[str] = []
        for _ in range(count):
            end = address
            while self.byte_at(end):
                end += 1
            result.append(decode(self.block(address, end - address)))
            address = end + 1
        return result


class Rec:
    """A record being built. A field is set by its offset in the plug-in's record: 0x18
    ``Next``, 0x1C + 4 (n - 1) ``ParamN``, 0x68 + (n - 1) ``BoolN``, 0x74 + 4 (n - 1)
    ``StringN``."""

    __slots__ = (
        "bools",
        "handle",
        "name",
        "next",
        "params",
        "parent",
        "record_type",
        "strings",
        "system",
    )

    def __init__(self, handle: int, record_type: int, parent: int, system: int) -> None:
        self.handle = handle
        self.record_type = record_type
        self.parent = parent
        self.system = system
        self.name = ""
        self.next = 0
        self.params = [0] * PARAM_COUNT
        self.bools = [False] * BOOL_COUNT
        self.strings = [""] * STRING_COUNT

    def __getitem__(self, offset: int) -> int:
        if _BOOLS <= offset < _BOOLS + BOOL_COUNT:
            return int(self.bools[offset - _BOOLS])
        return self.params[self._param(offset)]

    @staticmethod
    def _param(offset: int) -> int:
        index, rest = divmod(offset - _PARAMS, 4)
        if rest or not 0 <= index < PARAM_COUNT:
            raise ValueError(f"No number field at {offset:#x}")
        return index

    def __setitem__(self, offset: int, value: int | str) -> None:
        if isinstance(value, str):
            index, rest = divmod(offset - _STRINGS, 4)
            if rest or not 0 <= index < STRING_COUNT:
                raise ValueError(f"No string field at {offset:#x}")
            self.strings[index] = value
        elif offset == _NEXT:
            self.next = value
        elif _BOOLS <= offset < _BOOLS + BOOL_COUNT:
            self.bools[offset - _BOOLS] = bool(value)
        else:
            self.params[self._param(offset)] = value

    def record(self) -> Record:
        return Record(
            handle=self.handle,
            name=self.name,
            record_type=self.record_type,
            parent=self.parent,
            system=self.system,
            next=self.next,
            params=tuple(_int32(value) for value in self.params),
            bools=tuple(self.bools),
            strings=tuple(self.strings),
        )


def _int32(value: int) -> int:
    return (value + 0x80000000) % 0x100000000 - 0x80000000


class Db:
    """The records in the order they are created; handles count from 1."""

    def __init__(self) -> None:
        self.records: list[Rec] = []

    def create(self, record_type: int, parent: int, name: str = "") -> Rec:
        rec = Rec(len(self.records) + 1, record_type, parent, 1)
        rec.name = name
        self.records.append(rec)
        return rec

    def continuation(self, previous: Rec, owner: int, name: str) -> Rec:
        """A record continuing ``previous``, owned by the record ``owner``."""
        rec = self.create(RecordType.CONTINUATION, owner, name)
        previous.next = rec.handle
        return rec

    def chain(self, main: Rec, count: int, unit: str) -> list[Rec]:
        """``count`` records continuing ``main`` one after the other, each named after the
        record it continues."""
        chain = [main]
        for _ in range(count):
            previous = chain[-1]
            chain.append(
                self.continuation(
                    previous, main.handle, f"Next from {unit} {previous.handle}"
                )
            )
        return chain[1:]

    def find_param10(self, value: int) -> Rec | None:
        return next((r for r in self.records if r.params[9] == value), None)


@dataclass
class _Links:
    """The group addresses of an object in link table order: bus addresses, internal
    groups (0x8000 set) and whether its first link is internal."""

    external: list[int] = field(default_factory=list[int])
    internal: list[int] = field(default_factory=list[int])
    first_internal: bool = False


class Objects:
    """The communication objects: their descriptors in the object table, their group
    addresses from the link table and the BCU's group address table."""

    def __init__(
        self, db: Db, defaults: list[Default], table: View, links: View, addresses: View
    ) -> None:
        self._db = db
        self._defaults = defaults
        self._table = table
        # The record the internal groups are created in.
        self.folder = 0
        self._links: dict[int, _Links] = {}
        number = group = 0
        for index in range(links.word(0)):
            entry = _OBJECT_HEADER + index * _LINK_ENTRY
            internal = False
            # An entry it cannot read repeats the one before, as a bus address.
            with suppress(Failed):
                number = links.word(entry + 2)
                group = links.word(entry)
                internal = bool(group & _INTERNAL)
            try:
                address = group if internal else addresses.word(2 * group + 1)
            except Failed:
                break
            found = self._links.get(number)
            if found is None:
                found = _Links(first_internal=internal)
                self._links[number] = found
            # A group address from 16/0/0 up stays a bus address.
            (found.internal if internal else found.external).append(address)

    def create(
        self,
        number: int,
        parent: int,
        name: str,
        text: str,
        position: int,
        function: int,
        *,
        selectable: int = -1,
        access: int = 0xFF,
        direction: int = 0,
        update: bool = False,
    ) -> Rec:
        """The record of object ``number`` with its continuation records and internal groups.
        ``position`` and ``function`` go to Param1 and Param9, ``selectable`` to Param13,
        ``access`` to Param18, ``direction`` to Param1 of the first continuation and
        ``update`` to Bool8."""
        try:
            descriptor: bytes | None = self._table.block(
                self._table.start + _OBJECT_HEADER + _DESCRIPTOR * number, _DESCRIPTOR
            )
        except Failed:
            # The plug-in goes on with a descriptor it cannot read.
            descriptor = None
        rec = self._db.create(RecordType.COM_OBJECT, parent, name)
        rec[0x28] = number
        rec[0x1C] = position
        rec[0x78] = text
        rec[0x3C] = function
        rec[0x4C] = selectable
        rec[0x60] = access
        rec[0x6F] = update
        kind = 0xFF
        if descriptor is not None:
            rec[0x44] = int.from_bytes(descriptor[:2], "little")
            rec[0x48] = descriptor[4] & 0xF
            kind = descriptor[_TYPE]
        for offset, bit, flag in _FLAGS:
            if descriptor is None:
                self._defaults.append(Default(name, flag, _OFF))
            else:
                rec[offset] = descriptor[_FLAG_BYTE] >> bit & 1
        if kind <= 15:
            rec[0x38] = kind + 1
        else:
            self._defaults.append(
                Default(name, recovery.OBJECT_TYPE, recovery.INVISIBLE)
            )
        rec[0x58] = number + _OBJECT_NUMBER_BASE
        rec[0x5C] = kind + 1
        links = self._links.get(number, _Links())
        rec[0x71] = links.first_internal
        chain = [rec, self._continuation(rec, rec)]
        chain[1][0x1C] = direction
        for index in range(max(len(links.external), len(links.internal))):
            if index >= len(chain):
                chain.append(self._continuation(chain[-1], rec))
            if index < len(links.external):
                chain[index][0x54] = links.external[index]
            if index < len(links.internal):
                chain[index][0x64] = self._group(links.internal[index], rec, index == 0)
        return rec

    def _continuation(self, previous: Rec, rec: Rec) -> Rec:
        return self._db.continuation(
            previous, rec.handle, f"Next from {rec.name} {rec.handle}"
        )

    def _group(self, value: int, rec: Rec, first: bool) -> int:
        """The handle of the internal group ``value``, created when no record has it."""
        found = self._db.find_param10(value)
        if found is not None:
            return found.handle
        group = self._db.create(
            RecordType.INTERNAL_ADDRESS, self.folder, "Neue interne Gruppe"
        )
        group[0x40] = value
        group[0x44] = rec.params[7]
        if first:
            group[0x1C] = value & 0x7FFF
        return group.handle


@dataclass
class Context:
    """One reconstruction: the records, the parameters set to their defaults (the lines of
    the closing message), the objects and the memories: the UP controller's (``upc``), its
    configuration table, the room unit's flash and EEPROM, and the parts of the room unit's
    module in the UP controller. ``line_names`` names the display lines: 0 "Zeile n", 1 or
    2 their text in that language. ``image`` is the background image once found."""

    db: Db
    defaults: list[Default]
    objects: Objects
    upc: View
    konfig: View
    flash: View
    eeprom: View
    allg: View
    buttons: View
    keys: View
    temperature: View
    call: View
    scenes: View
    line_names: int = 0
    image: Section | None = None

    def default(self, unit: str, parameter: Text | str, value: Text | str) -> None:
        """A default line; German texts of the catalog become its texts."""
        self.defaults.append(
            Default(unit, catalog_text(parameter), catalog_text(value))
        )

    def pick[K](
        self,
        unit: str,
        raw: K,
        values: Mapping[K, int],
        initial: int,
        parameter: Text | str,
        text: Text | str,
    ) -> int:
        """The value ``raw`` stands for, or ``initial`` with a default line when it stands
        for none."""
        value = values.get(raw)
        if value is None:
            self.default(unit, parameter, text)
            return initial
        return value

    def object(
        self, number: int, parent: int, name: str, text: str, function: int, offset: int
    ) -> Rec:
        """An object whose position is its number plus ``offset``."""
        return self.objects.create(
            number, parent, name, text, number + offset, function
        )
