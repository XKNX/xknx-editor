"""The device's ``DcaCarel`` binary data: the variables of the last imported ``.2cf`` file and
the translations of their descriptions, which the Add dialog lists.

Fields follow each other without padding: ``i32`` is a signed little-endian 32-bit integer,
``str`` a UTF-8 string after its byte length as a 7-bit varint. The variables come first, then
the languages; a part that cannot be read counts as missing.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from functools import cached_property

BLOB_NAME = "DcaCarel"


@dataclass(frozen=True)
class Variable:
    """A variable of a ``.2cf`` file (its attributes ``VAR_MNEMONIC_NAME`` ... ``VAR_VISIBILITY``)."""

    mnemonic: str = ""
    description_key: str = ""
    var_type: int = 0
    index: int = 0
    index_write: int = 0
    dimension: int = 0
    length: int = 0
    bit_position: int = 0
    signed: int = 0
    rw: int = 0
    unit: int = 0
    visibility: str = ""


@dataclass(frozen=True)
class Translation:
    name: str = ""
    description: str = ""
    long_description: str = ""

    @property
    def text(self) -> str:
        """The long description, else the short one."""
        return (
            self.long_description if self.long_description.strip() else self.description
        )


@dataclass(frozen=True)
class Language:
    iso_name: str = ""
    keys: tuple[Translation, ...] = ()

    @cached_property
    def by_name(self) -> dict[str, Translation]:
        found: dict[str, Translation] = {}
        for key in self.keys:
            found.setdefault(key.name, key)
        return found


@dataclass(frozen=True)
class Languages:
    default: str = ""
    languages: tuple[Language, ...] = ()


@dataclass(frozen=True)
class Catalogue:
    """The blob's content; ``variables`` is None when no import was stored (or it is unreadable)."""

    variables: tuple[Variable, ...] | None = None
    languages: Languages = Languages()


class _Writer:
    def __init__(self) -> None:
        self.out = bytearray()

    def i32(self, value: int) -> None:
        self.out += struct.pack("<i", value)

    def str(self, value: str) -> None:
        data = value.encode("utf-8")
        size = len(data)
        while True:
            byte = size & 0x7F
            size >>= 7
            self.out.append(byte | (0x80 if size else 0))
            if not size:
                break
        self.out += data


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def _take(self, size: int) -> bytes:
        if size < 0 or self.pos + size > len(self.data):
            raise ValueError("unexpected end of the Carel data")
        chunk = self.data[self.pos : self.pos + size]
        self.pos += size
        return chunk

    def i32(self) -> int:
        return struct.unpack("<i", self._take(4))[0]

    def str(self) -> str:
        size = shift = 0
        while True:
            byte = self._take(1)[0]
            size |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
            if shift > 28:
                raise ValueError("invalid string length in the Carel data")
        return self._take(size).decode("utf-8", errors="replace")


def _numbers(variable: Variable) -> tuple[int, ...]:
    v = variable
    return (
        v.var_type,
        v.index,
        v.index_write,
        v.dimension,
        v.length,
        v.bit_position,
        v.signed,
        v.rw,
        v.unit,
    )


def encode(variables: tuple[Variable, ...], languages: Languages) -> bytes:
    w = _Writer()
    w.i32(len(variables))
    for variable in variables:
        w.str(variable.mnemonic)
        w.str(variable.description_key)
        for number in _numbers(variable):
            w.i32(number)
        w.str(variable.visibility)
    w.str(languages.default)
    w.i32(len(languages.languages))
    for language in languages.languages:
        w.str(language.iso_name)
        w.i32(len(language.keys))
        for key in language.keys:
            w.str(key.name)
            w.str(key.description)
            w.str(key.long_description)
    return bytes(w.out)


def _read_variables(r: _Reader) -> tuple[Variable, ...]:
    out: list[Variable] = []
    for _ in range(r.i32()):
        mnemonic, key = r.str(), r.str()
        numbers = [r.i32() for _ in range(9)]
        out.append(Variable(mnemonic, key, *numbers, visibility=r.str()))
    return tuple(out)


def _read_languages(r: _Reader) -> Languages:
    default = r.str()
    languages: list[Language] = []
    for _ in range(r.i32()):
        iso_name = r.str()
        keys = tuple(Translation(r.str(), r.str(), r.str()) for _ in range(r.i32()))
        languages.append(Language(iso_name, keys))
    return Languages(default, tuple(languages))


def decode(data: bytes | None) -> Catalogue:
    """The blob's variables and languages; a part that cannot be read is missing (no variables,
    no languages)."""
    if data is None:
        return Catalogue()
    r = _Reader(data)
    try:
        variables: tuple[Variable, ...] | None = _read_variables(r)
    except ValueError:
        variables = None
    try:
        languages = _read_languages(r)
    except ValueError:
        languages = Languages()
    return Catalogue(variables, languages)
