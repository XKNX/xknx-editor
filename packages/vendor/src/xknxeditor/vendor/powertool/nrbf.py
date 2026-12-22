"""Read a bounded NRBF object graph as data without constructing runtime classes."""

from __future__ import annotations

import struct
from collections import deque
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class Reference:
    id: int


@dataclass(slots=True)
class Record:
    type_name: str
    members: dict[str, Value]


type Value = bool | int | float | str | bytes | Reference | Record | list[Value] | None


@dataclass(frozen=True)
class TypeInfo:
    kind: int
    detail: int | str | None = None
    library: int | None = None


@dataclass(frozen=True)
class ClassInfo:
    name: str
    members: tuple[str, ...]
    types: tuple[TypeInfo, ...]
    library: int | None = None


_GUID = "System.Guid"
_GUID_MEMBERS = tuple("_" + char for char in "abcdefghijk")
_GUID_TYPES = tuple(TypeInfo(0, kind) for kind in (8, 7, 7, *([2] * 8)))
_GUID_FORMAT = struct.Struct("<ihh8B")


def _is_guid(info: ClassInfo) -> bool:
    return (
        info.name == _GUID
        and info.members == _GUID_MEMBERS
        and info.types == _GUID_TYPES
    )


class _Guid(Record):
    """A Guid as its 16 bytes: a Busch-Jaeger RCP project can hold hundreds of thousands.

    Its members are made when first asked for. As they can be changed, they hold the value
    from then on, and ``raw`` is None."""

    __slots__ = ("raw",)

    def __init__(self, raw: bytes) -> None:
        self.type_name = _GUID
        self.raw: bytes | None = raw

    def __getattr__(self, name: str) -> dict[str, Value]:
        # Called only for an attribute that is not set.
        if name != "members" or self.raw is None:
            raise AttributeError(f"Record has no attribute {name!r}")
        values = _GUID_FORMAT.unpack(self.raw)
        self.members = dict(zip(_GUID_MEMBERS, values, strict=True))
        self.raw = None
        return self.members

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _Guid) and self.raw is not None and other.raw is not None:
            return self.raw == other.raw
        if isinstance(other, Record):
            return self.type_name == other.type_name and self.members == other.members
        return NotImplemented

    def __reduce__(self) -> tuple[type[Record], tuple[str, dict[str, Value]]]:
        return Record, (self.type_name, self.members)


@dataclass(frozen=True)
class ArrayInfo:
    tag: int
    element: TypeInfo
    shape: int = 0


@dataclass(frozen=True)
class Document:
    root: Reference
    objects: dict[int, Value]
    length: int
    libraries: dict[int, str] = field(default_factory=lambda: {})
    classes: dict[int, ClassInfo] = field(default_factory=lambda: {})
    arrays: dict[int, ArrayInfo] = field(default_factory=lambda: {})
    primitives: dict[tuple[int, str | int], int] = field(default_factory=lambda: {})

    def resolve(self, value: Value) -> Value:
        return self.objects[value.id] if isinstance(value, Reference) else value


@dataclass(frozen=True)
class _Primitive:
    kind: int
    value: Value


@dataclass(frozen=True)
class _Nulls:
    count: int


@dataclass(frozen=True)
class Limits:
    """The most a stream may hold: its size in bytes, its records and the members and items
    of its classes and arrays together. The defaults suit a PowerTool or SmartTouch blob; a
    larger graph (such as a Busch-Jaeger RCP project) passes its own."""

    size: int = 32 * 1024 * 1024
    records: int = 200_000
    cells: int = 1_000_000


class _Reader:
    def __init__(
        self, data: bytes, limits: Limits, nans: dict[bytes, float] | None = None
    ) -> None:
        if not 17 <= len(data) <= limits.size:
            raise ValueError("Invalid or oversized PowerTool blob")
        self.limits = limits
        self.nans: dict[bytes, float] = {} if nans is None else nans
        self.data = data
        self.offset = 0
        self.objects: dict[int, Value] = {}
        self.classes: dict[int, ClassInfo] = {}
        self.arrays: dict[int, ArrayInfo] = {}
        self.primitives: dict[tuple[int, str | int], int] = {}
        self.libraries: dict[int, str] = {}
        self.library_refs: set[int] = set()
        self.references: set[int] = set()
        self.cells = 0
        self.records = 0

    def take(self, size: int) -> bytes:
        end = self.offset + size
        if size < 0 or end > len(self.data):
            raise ValueError("Truncated PowerTool blob")
        data = self.data[self.offset : end]
        self.offset = end
        return data

    def byte(self) -> int:
        return self.take(1)[0]

    def integer(self) -> int:
        return int.from_bytes(self.take(4), "little", signed=True)

    def count(self, value: int) -> int:
        self.cells += value
        if value < 0 or self.cells > self.limits.cells:
            raise ValueError("PowerTool blob collection limit exceeded")
        return value

    def string(self) -> str:
        length = 0
        for shift in range(0, 35, 7):
            byte = self.byte()
            length |= (byte & 127) << shift
            if not byte & 128:
                if length > 1024 * 1024:
                    raise ValueError("PowerTool blob string limit exceeded")
                return self.take(length).decode("utf-8", errors="strict")
        raise ValueError("Invalid PowerTool string length")

    def primitive(self, kind: int) -> Value:
        formats = {
            2: "B",
            6: "d",
            7: "h",
            8: "i",
            9: "q",
            10: "b",
            11: "f",
            12: "q",
            13: "Q",
            14: "H",
            15: "I",
            16: "Q",
        }
        if kind == 1:
            value = self.byte()
            if value not in (0, 1):
                raise ValueError("Invalid PowerTool Boolean")
            return bool(value)
        if kind == 3:
            first = self.byte()
            size = 1 if first < 128 else 2 if 0xC2 <= first <= 0xDF else 3
            return (bytes([first]) + self.take(size - 1)).decode("utf-8")
        if kind == 5 or kind == 18:
            return self.string()
        if kind == 17:
            return None
        if kind not in formats:
            raise ValueError(f"Unsupported PowerTool primitive {kind}")
        fmt = "<" + formats[kind]
        raw = self.take(struct.calcsize(fmt))
        value: int | float = struct.unpack(fmt, raw)[0]
        if value != value:
            value = self.nans.setdefault(raw, value)
        return value

    def type_info(self, kind: int) -> TypeInfo:
        detail: int | str | None = None
        library = None
        if kind in (0, 7):
            detail = self.byte()
        elif kind in (3, 4):
            detail = self.string()
            if kind == 4:
                library = self.integer()
                self.library_refs.add(library)
        elif kind not in (1, 2, 5, 6):
            raise ValueError(f"Unsupported PowerTool member type {kind}")
        return TypeInfo(kind, detail, library)

    def unbox(self, value: Value | _Primitive, identity: int, slot: str | int) -> Value:
        if isinstance(value, _Primitive):
            self.primitives[identity, slot] = value.kind
            return value.value
        return value

    def add(self, identity: int, value: Value) -> Reference:
        if identity == 0 or identity in self.objects:
            raise ValueError("Duplicate or zero PowerTool object ID")
        self.objects[identity] = value
        return Reference(identity)

    def value(self, depth: int) -> Value | _Nulls | _Primitive:
        if depth > 128:
            raise ValueError("PowerTool blob nesting limit exceeded")
        while True:
            self.records += 1
            if self.records > self.limits.records:
                raise ValueError("PowerTool blob record limit exceeded")
            tag = self.byte()
            if tag != 12:
                break
            identity = self.integer()
            if identity <= 0 or identity in self.libraries:
                raise ValueError("Invalid PowerTool library ID")
            self.libraries[identity] = self.string()
        if tag in (1, 4, 5):
            identity = self.integer()
            if tag == 1:
                metadata_id = self.integer()
                if metadata_id not in self.classes:
                    raise ValueError("Missing PowerTool class metadata")
                metadata = self.classes[metadata_id]
                self.count(len(metadata.members))
            else:
                name = self.string()
                count = self.count(self.integer())
                members = tuple(self.string() for _ in range(count))
                if len(set(members)) != count:
                    raise ValueError("Duplicate PowerTool member")
                kinds = self.take(count)
                types = tuple(self.type_info(k) for k in kinds)
                library = self.integer() if tag == 5 else None
                if library is not None:
                    self.library_refs.add(library)
                metadata = ClassInfo(name, members, types, library)
                if _is_guid(metadata):
                    # The same tuples for all make the checks of each Guid fast.
                    metadata = ClassInfo(_GUID, _GUID_MEMBERS, _GUID_TYPES, library)
            self.classes[identity] = metadata
            if _is_guid(metadata):
                return self.add(identity, _Guid(self.take(_GUID_FORMAT.size)))
            record = Record(metadata.name, {})
            reference = self.add(identity, record)
            for name, info in zip(metadata.members, metadata.types, strict=True):
                value = (
                    self.primitive(info.detail)
                    if info.kind == 0 and isinstance(info.detail, int)
                    else self.value(depth + 1)
                )
                if isinstance(value, _Nulls):
                    raise ValueError("Null run outside PowerTool array")
                record.members[name] = self.unbox(value, identity, name)
            return reference
        if tag == 6:
            identity = self.integer()
            return self.add(identity, self.string())
        if tag == 8:
            kind = self.byte()
            return _Primitive(kind, self.primitive(kind))
        if tag == 9:
            identity = self.integer()
            self.references.add(identity)
            return Reference(identity)
        if tag == 10:
            return None
        if tag in (13, 14):
            return _Nulls(self.byte() if tag == 13 else self.integer())
        if tag in (7, 15, 16, 17):
            identity = self.integer()
            if tag == 7:
                shape = self.byte()
                rank = self.integer()
                if shape not in (0, 1) or rank != 1:
                    raise ValueError("Unsupported PowerTool array shape")
                count = self.count(self.integer())
                info = self.type_info(self.byte())
            else:
                count = self.count(self.integer())
                shape = 0
                info = (
                    TypeInfo(0, self.byte())
                    if tag == 15
                    else TypeInfo(1 if tag == 17 else 2)
                )
            self.arrays[identity] = ArrayInfo(tag, info, shape)
            if info.kind == 0 and info.detail == 2:
                return self.add(identity, self.take(count))
            values: list[Value] = []
            reference = self.add(identity, values)
            while len(values) < count:
                value = (
                    self.primitive(info.detail)
                    if info.kind == 0 and isinstance(info.detail, int)
                    else self.value(depth + 1)
                )
                if isinstance(value, _Nulls):
                    if not 1 <= value.count <= count - len(values):
                        raise ValueError("Invalid PowerTool array null run")
                    values.extend([None] * value.count)
                else:
                    values.append(self.unbox(value, identity, len(values)))
            return reference
        raise ValueError(f"Unsupported PowerTool NRBF record {tag}")

    def read(self) -> Document:
        if self.byte() != 0:
            raise ValueError("Invalid PowerTool blob header")
        root = self.integer()
        self.integer()
        if self.integer() != 1 or self.integer() != 0:
            raise ValueError("Unsupported PowerTool blob version")
        while self.offset < len(self.data) and self.data[self.offset] != 11:
            if isinstance(self.value(0), _Nulls):
                raise ValueError("Null run outside PowerTool array")
        if self.byte() != 11 or any(self.data[self.offset :]):
            raise ValueError("Invalid PowerTool blob end or padding")
        if root not in self.objects or not self.references.issubset(self.objects):
            raise ValueError("Missing PowerTool object reference")
        if not self.library_refs.issubset(self.libraries):
            raise ValueError("Missing PowerTool library reference")
        return Document(
            Reference(root),
            self.objects,
            self.offset,
            self.libraries,
            self.classes,
            self.arrays,
            self.primitives,
        )


def read_document(
    data: bytes,
    limits: Limits | None = None,
    nans: dict[bytes, float] | None = None,
) -> Document:
    """Parse supported records and retain references, including cycles, without executing them.

    ``limits``: the most the stream may hold (default: :class:`Limits`). ``nans``: the NaN
    values by their bytes, shared by reads whose documents are compared (NaN is not equal
    to itself, only the same object is)."""
    return _Reader(data, limits or Limits(), nans).read()


class _Writer:
    def __init__(self, document: Document, limits: Limits) -> None:
        self.document = document
        self.limits = limits
        self.data = bytearray()
        self.emitted: set[int] = set()
        self.metadata: dict[ClassInfo, int] = {}
        self.pending: deque[int] = deque()
        self.queued: set[int] = set()

    def integer(self, value: int) -> None:
        self.data.extend(struct.pack("<i", value))

    def string(self, value: str) -> None:
        encoded = value.encode("utf-8")
        if len(encoded) > 1024 * 1024:
            raise ValueError("PowerTool blob string limit exceeded")
        length = len(encoded)
        while length >= 128:
            self.data.append((length & 127) | 128)
            length >>= 7
        self.data.append(length)
        self.data.extend(encoded)

    def primitive(self, kind: int, value: Value) -> None:
        formats = {
            1: "?",
            2: "B",
            6: "d",
            7: "h",
            8: "i",
            9: "q",
            10: "b",
            11: "f",
            12: "q",
            13: "Q",
            14: "H",
            15: "I",
            16: "Q",
        }
        if kind == 17 and value is None:
            return
        if kind in (3, 5, 18) and isinstance(value, str):
            if kind == 3:
                self.data.extend(value.encode("utf-8"))
            else:
                self.string(value)
        elif kind in formats and isinstance(value, (int, float)):
            self.data.extend(struct.pack("<" + formats[kind], value))
        else:
            raise ValueError("Invalid PowerTool primitive value")

    def nulls(self, count: int) -> None:
        """Write a run of null array items as one record."""
        if count == 1:
            self.data.append(10)
        elif 1 < count < 256:
            self.data.extend((13, count))
        elif count >= 256:
            self.data.append(14)
            self.integer(count)

    def type_info(self, info: TypeInfo) -> None:
        if info.kind in (0, 7) and isinstance(info.detail, int):
            self.data.append(info.detail)
        elif info.kind in (3, 4) and isinstance(info.detail, str):
            self.string(info.detail)
            if info.kind == 4 and info.library is not None:
                self.integer(info.library)

    def value(self, value: Value, primitive: int | None = None, depth: int = 0) -> None:
        if depth > 128 or len(self.data) > self.limits.size:
            raise ValueError("PowerTool blob serialization limit exceeded")
        if primitive is not None:
            self.data.extend((8, primitive))
            self.primitive(primitive, value)
        elif value is None:
            self.data.append(10)
        elif isinstance(value, Reference):
            # Strings and value types are written in place where they first occur.
            inline = value.id < 0 or isinstance(
                self.document.objects.get(value.id), str
            )
            if not inline or value.id in self.emitted:
                if value.id not in self.emitted and value.id not in self.queued:
                    self.pending.append(value.id)
                    self.queued.add(value.id)
                self.data.append(9)
                self.integer(value.id)
            else:
                self.object(value.id, depth + 1)
        else:
            raise ValueError("PowerTool object requires a typed reference")

    def object(self, identity: int, depth: int) -> None:
        if len(self.data) > self.limits.size:
            raise ValueError("PowerTool blob serialization limit exceeded")
        self.emitted.add(identity)
        value = self.document.objects[identity]
        if isinstance(value, str):
            self.data.append(6)
            self.integer(identity)
            self.string(value)
        elif isinstance(value, Record):
            info = self.document.classes[identity]
            raw = value.raw if isinstance(value, _Guid) and _is_guid(info) else None
            if raw is None and tuple(value.members) != info.members:
                raise ValueError("PowerTool class members do not match metadata")
            previous = self.metadata.get(info)
            if previous is not None:
                self.data.append(1)
                self.integer(identity)
                self.integer(previous)
            else:
                self.metadata[info] = identity
                self.data.append(4 if info.library is None else 5)
                self.integer(identity)
                self.string(info.name)
                self.integer(len(info.members))
                for member in info.members:
                    self.string(member)
                self.data.extend(t.kind for t in info.types)
                for member_type in info.types:
                    self.type_info(member_type)
                if info.library is not None:
                    self.integer(info.library)
            if raw is not None:
                self.data.extend(raw)
                return
            for name, member_type in zip(info.members, info.types, strict=True):
                member = value.members[name]
                if member_type.kind == 0 and isinstance(member_type.detail, int):
                    self.primitive(member_type.detail, member)
                else:
                    self.value(
                        member, self.document.primitives.get((identity, name)), depth
                    )
        elif isinstance(value, (list, bytes)):
            array = self.document.arrays[identity]
            self.data.append(array.tag)
            self.integer(identity)
            if array.tag == 7:
                self.data.append(array.shape)
                self.integer(1)
            self.integer(len(value))
            if array.tag == 7:
                self.data.append(array.element.kind)
                self.type_info(array.element)
            elif array.tag == 15:
                assert isinstance(array.element.detail, int)
                self.data.append(array.element.detail)
            if isinstance(value, bytes):
                self.data.extend(value)
            elif array.element.kind == 0 and isinstance(array.element.detail, int):
                for item in value:
                    self.primitive(array.element.detail, item)
            else:
                nulls = 0
                for index, item in enumerate(value):
                    if item is None:
                        nulls += 1
                        continue
                    self.nulls(nulls)
                    nulls = 0
                    self.value(
                        item, self.document.primitives.get((identity, index)), depth
                    )
                self.nulls(nulls)
        else:
            raise ValueError("Unsupported PowerTool serialized object")


def _cells(value: Value) -> int:
    """How much ``value`` counts towards ``Limits.cells``."""
    if isinstance(value, _Guid) and value.raw is not None:
        return len(_GUID_MEMBERS)
    if isinstance(value, Record):
        return len(value.members)
    return len(value) if isinstance(value, (list, bytes)) else 0


def write_document(
    document: Document,
    limits: Limits | None = None,
    *,
    preserve_unreferenced: bool = False,
) -> bytes:
    """Serialize a typed graph without loading or instantiating any runtime classes."""
    limits = limits or Limits()
    if len(document.objects) > limits.records:
        raise ValueError("PowerTool blob record limit exceeded")
    if sum(map(_cells, document.objects.values())) > limits.cells:
        raise ValueError("PowerTool blob collection limit exceeded")
    writer = _Writer(document, limits)
    writer.data.append(0)
    for number in (document.root.id, -1, 1, 0):
        writer.integer(number)
    for identity, library in document.libraries.items():
        writer.data.append(12)
        writer.integer(identity)
        writer.string(library)
    try:
        writer.object(document.root.id, 0)
        if preserve_unreferenced:
            writer.pending.extend(document.objects)
        while writer.pending:
            identity = writer.pending.popleft()
            if identity not in writer.emitted:
                writer.object(identity, 0)
    except (KeyError, OverflowError, struct.error) as exc:
        raise ValueError("Invalid PowerTool serialization graph") from exc
    writer.data.append(11)
    data = bytes(writer.data)
    read_document(data, limits)
    return data
