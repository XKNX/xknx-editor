"""Read PE/CLI metadata and resolve IL tokens, without loading managed code."""

from __future__ import annotations

import gc
import hashlib
import struct
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol, cast

import dnfile

from .il import (
    MAX_METHOD_BYTES,
    ExceptionRegion,
    MethodBody,
    read_body,
    read_exception_section,
)
from .model import PdbError
from .resources import Reader, compressed_uint

MAX_ASSEMBLY_BYTES = 64 << 20
MAX_METADATA_ROWS = 250_000


class _Index(Protocol):
    row_index: int
    row: object


class _Blob(Protocol):
    value: bytes


class _TypeRow(Protocol):
    TypeName: object
    TypeNamespace: object
    Extends: _Index | None
    MethodList: list[_Index]
    FieldList: list[_Index]


class _MemberRow(Protocol):
    Name: object
    Signature: _Blob
    Class: _Index


class _TypeRefRow(_TypeRow, Protocol):
    ResolutionScope: _Index | None


class _MethodRow(Protocol):
    Name: object
    Signature: _Blob
    Rva: int


class _NestedRow(Protocol):
    NestedClass: _Index
    EnclosingClass: _Index


class _TableNumber(Protocol):
    number: int


class _ConstructorIndex(Protocol):
    row_index: int
    table: _TableNumber


class _AttributeRow(Protocol):
    Parent: _Index
    Type: _ConstructorIndex
    Value: _Blob


class _AssemblyRow(Protocol):
    Name: object
    Culture: object
    MajorVersion: int
    MinorVersion: int
    BuildNumber: int
    RevisionNumber: int


class _ResourceRow(Protocol):
    Name: object
    Offset: int
    Implementation: _Index | None


class _FieldRvaRow(Protocol):
    Field: _Index
    Rva: int


class _Table(Protocol):
    rows: list[object]


class _Tables(Protocol):
    tables: dict[int, _Table]


class _Heap(Protocol):
    def sizeof(self) -> int: ...
    def get_data_at_offset(self, offset: int, size: int) -> bytes: ...


class _Net(Protocol):
    mdtables: _Tables | None
    user_strings: _Heap | None


class _Pe(Protocol):
    net: _Net | None

    def parse_data_directories(self, directories: list[int]) -> None: ...


@dataclass(frozen=True, slots=True)
class Signature:
    instance: bool
    parameters: tuple[str, ...]
    result: str


@dataclass(frozen=True, slots=True)
class Member:
    owner: str
    name: str
    signature: Signature

    @property
    def full_name(self) -> str:
        return self.owner + "::" + self.name


@dataclass(frozen=True, slots=True)
class TypeInfo:
    token: int
    name: str
    base: str
    parent: str | None
    methods: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class MethodInfo:
    token: int
    member: Member
    rva: int


@dataclass(frozen=True, slots=True)
class Attribute:
    owner: str
    constructor: Member
    data: bytes


class _Image:
    def __init__(self, data: bytes) -> None:
        self.data = data
        if len(data) > MAX_ASSEMBLY_BYTES or len(data) < 64 or data[:2] != b"MZ":
            raise PdbError("Invalid PE image or assembly size limit exceeded")
        pe = self.u32(60)
        if self.span(pe, 4) != b"PE\0\0":
            raise PdbError("Invalid PE signature")
        sections = self.u16(pe + 6)
        optional_size = self.u16(pe + 20)
        optional = pe + 24
        magic = self.u16(optional)
        directory = optional + (96 if magic == 0x10B else 112 if magic == 0x20B else 0)
        if (
            directory == optional
            or sections > 96
            or optional_size < directory - optional + 15 * 8
        ):
            raise PdbError("Invalid PE optional header")
        if self.u32(directory - 4) < 15:
            raise PdbError("PE image has no CLI directory")
        self.sections: list[tuple[int, int, int]] = []
        for i in range(sections):
            section = optional + optional_size + i * 40
            self.span(section, 40)
            rva, size, raw = (
                self.u32(section + 12),
                self.u32(section + 16),
                self.u32(section + 20),
            )
            self.span(raw, size)
            self.sections.append((rva, size, raw))
        cli = self.offset(self.u32(directory + 14 * 8), 40)
        metadata = self.offset(self.u32(cli + 8), self.u32(cli + 12))
        metadata_size = self.u32(cli + 12)
        header = Reader(self.span(metadata, metadata_size))
        if header.u32() != 0x424A5342:
            raise PdbError("Invalid CLI metadata signature")
        header.take(8)
        header.take(header.u32())
        header.u16()
        streams = header.u16()
        if streams > 16:
            raise PdbError("Metadata stream count limit exceeded")
        table_data: bytes | None = None
        for _ in range(streams):
            start, length = header.u32(), header.u32()
            name = bytearray()
            for _ in range(32):
                char = header.u8()
                if char == 0:
                    break
                name.append(char)
            else:
                raise PdbError("Invalid metadata stream name")
            header.take((-header.position) % 4)
            if start + length > metadata_size:
                raise PdbError("Metadata stream outside metadata section")
            if bytes(name) in (b"#~", b"#-"):
                if table_data is not None:
                    raise PdbError("Duplicate metadata table stream")
                table_data = self.span(metadata + start, length)
        if table_data is None:
            raise PdbError("Missing metadata tables")
        tables = Reader(table_data)
        tables.take(8)
        valid = int.from_bytes(tables.take(8), "little")
        tables.take(8)
        count = sum(tables.u32() for i in range(64) if valid & (1 << i))
        if count > MAX_METADATA_ROWS or count > len(table_data) - tables.position:
            raise PdbError("Metadata row count limit exceeded")
        self.resources = (
            self.rva(self.u32(cli + 24), self.u32(cli + 28))
            if self.u32(cli + 28)
            else b""
        )

    def span(self, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0 or offset + size > len(self.data):
            raise PdbError(f"PE span outside image: offset 0x{offset:x}, size {size}")
        return self.data[offset : offset + size]

    def u16(self, offset: int) -> int:
        return int.from_bytes(self.span(offset, 2), "little")

    def u32(self, offset: int) -> int:
        return int.from_bytes(self.span(offset, 4), "little")

    def offset(self, rva: int, size: int) -> int:
        matches = [
            raw + rva - base
            for base, length, raw in self.sections
            if base <= rva and rva + size <= base + length
        ]
        if len(matches) != 1:
            raise PdbError(f"Invalid or ambiguous PE address 0x{rva:x}")
        return matches[0]

    def rva(self, rva: int, size: int) -> bytes:
        return self.span(self.offset(rva, size), size)


def read_file(path: Path) -> bytes:
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_ASSEMBLY_BYTES + 1)
    except OSError as exc:
        raise PdbError(f"Cannot read product database {path.name}: {exc}") from exc
    if len(data) > MAX_ASSEMBLY_BYTES:
        raise PdbError("Assembly size limit exceeded")
    return data


def _rows(tables: dict[int, _Table], number: int) -> list[object]:
    table = tables.get(number)
    return table.rows if table else []


class Assembly:
    """A metadata reader that keeps what the extraction reads, not the parsed tables."""

    def __init__(self, data: bytes) -> None:
        self.image = _Image(data)
        self.sha256 = hashlib.sha256(data).hexdigest()
        self._read(data)
        # The parsed rows reference each other: free them now, not during the extraction.
        gc.collect()

    def _read(self, data: bytes) -> None:
        try:
            pe = cast(
                _Pe,
                cast(
                    object, dnfile.dnPE(data=data, fast_load=True, clr_lazy_load=True)
                ),
            )
            pe.parse_data_directories(directories=[14])
            if pe.net is None or pe.net.mdtables is None:
                raise PdbError("Missing CLI metadata")
            tables = pe.net.mdtables.tables
            heap = pe.net.user_strings
            self._user_strings = (
                heap.get_data_at_offset(0, heap.sizeof()) if heap else None
            )
            self._type_specs = [
                cast(_MemberRow, row).Signature.value for row in _rows(tables, 27)
            ]
            if len(_rows(tables, 2)) > 25000 or len(_rows(tables, 6)) > 100000:
                raise PdbError("Type or method count limit exceeded")
            self._strings: dict[int, str] = {}
            self._string_characters = 0
            self._method_section_bytes = 0
            self.names: dict[int, str] = {}
            self.type_tokens: dict[int, int] = {}
            for table_id in (1, 2):
                for index, row in enumerate(_rows(tables, table_id), 1):
                    typed = cast(_TypeRow, row)
                    name, namespace = str(typed.TypeName), str(typed.TypeNamespace)
                    if len(name) + len(namespace) > 4096:
                        raise PdbError("Type name length limit exceeded")
                    self.names[id(row)] = namespace + "." + name if namespace else name
                    self.type_tokens[(table_id << 24) | index] = id(row)
            parents: dict[int, object] = {}
            for row in _rows(tables, 1):
                scope = cast(_TypeRefRow, row).ResolutionScope
                if scope is not None and id(scope.row) in self.names:
                    parents[id(row)] = scope.row
            for row in _rows(tables, 41):
                nested = cast(_NestedRow, row)
                parents[id(nested.NestedClass.row)] = nested.EnclosingClass.row
            for row in [*_rows(tables, 1), *_rows(tables, 2)]:
                parts = [str(cast(_TypeRow, row).TypeName)]
                current = row
                visited = {id(row)}
                while id(current) in parents:
                    current = parents[id(current)]
                    if id(current) in visited or len(visited) >= 32:
                        raise PdbError("Cyclic or excessive type nesting")
                    visited.add(id(current))
                    parts.append(str(cast(_TypeRow, current).TypeName))
                namespace = str(cast(_TypeRow, current).TypeNamespace)
                self.names[id(row)] = (namespace + "." if namespace else "") + "+".join(
                    reversed(parts)
                )
                if len(self.names[id(row)]) > 4096:
                    raise PdbError("Nested type name length limit exceeded")
            self.members: dict[int, Member] = {}
            self._resolving_types: set[int] = set()
            for index, row in enumerate(_rows(tables, 27), 1):
                self.names[id(row)] = self.type_name(0x1B000000 | index)
            self.methods: dict[int, MethodInfo] = {}
            self.types: dict[str, TypeInfo] = {}
            for index, row in enumerate(_rows(tables, 2), 1):
                typed = cast(_TypeRow, row)
                name = self.names[id(row)]
                tokens: list[int] = []
                for entry in typed.MethodList:
                    method = cast(_MethodRow, entry.row)
                    token = 0x06000000 | entry.row_index
                    member = Member(
                        name, str(method.Name), self.signature(method.Signature.value)
                    )
                    self.members[token] = member
                    self.methods[token] = MethodInfo(token, member, method.Rva)
                    tokens.append(token)
                for entry in typed.FieldList:
                    member = cast(_MemberRow, entry.row)
                    self.members[0x04000000 | entry.row_index] = Member(
                        name, str(member.Name), self.signature(member.Signature.value)
                    )
                base = (
                    self.names.get(id(typed.Extends.row), "") if typed.Extends else ""
                )
                self.types[name] = TypeInfo(
                    0x02000000 | index,
                    name,
                    base,
                    self.names.get(id(parents.get(id(row)))),
                    tuple(tokens),
                )
            for index, row in enumerate(_rows(tables, 10), 1):
                member = cast(_MemberRow, row)
                owner = self.names.get(id(member.Class.row))
                if owner is None:
                    raise PdbError("Unsupported member owner in metadata")
                self.members[0x0A000000 | index] = Member(
                    owner, str(member.Name), self.signature(member.Signature.value)
                )
            self.attributes: list[Attribute] = []
            for row in _rows(tables, 12):
                attribute = cast(_AttributeRow, row)
                owner = self.names.get(id(attribute.Parent.row))
                if owner is None or owner not in self.types:
                    continue
                kind = attribute.Type
                constructor = self.member((kind.table.number << 24) | kind.row_index)
                self.attributes.append(
                    Attribute(owner, constructor, attribute.Value.value)
                )
            assemblies = _rows(tables, 32)
            if len(assemblies) != 1:
                raise PdbError("Expected exactly one assembly identity")
            identity = cast(_AssemblyRow, assemblies[0])
            self.name = str(identity.Name)
            self.culture = str(identity.Culture)
            self.version = ".".join(
                str(n)
                for n in (
                    identity.MajorVersion,
                    identity.MinorVersion,
                    identity.BuildNumber,
                    identity.RevisionNumber,
                )
            )
            self.dependencies: dict[str, str] = {}
            for row in _rows(tables, 35):
                reference = cast(_AssemblyRow, row)
                reference_name = str(reference.Name)
                version = ".".join(
                    str(n)
                    for n in (
                        reference.MajorVersion,
                        reference.MinorVersion,
                        reference.BuildNumber,
                        reference.RevisionNumber,
                    )
                )
                if reference_name in self.dependencies:
                    if reference_name in ("ProductData", "PDBEnums"):
                        raise PdbError("Ambiguous product contract assembly reference")
                    reference_name += ", Version=" + version
                    if reference_name in self.dependencies:
                        raise PdbError("Duplicate assembly reference identity")
                self.dependencies[reference_name] = version
            self.resources: dict[str, bytes] = {}
            resource_bytes = 0
            if len(_rows(tables, 40)) > 4096:
                raise PdbError("Manifest resource count limit exceeded")
            for row in _rows(tables, 40):
                resource = cast(_ResourceRow, row)
                name = str(resource.Name)
                if name in self.resources:
                    raise PdbError("Duplicate manifest resource name")
                if resource.Implementation is not None:
                    raise PdbError(f"External manifest resource is unsupported: {name}")
                reader = Reader(self.image.resources, resource.Offset)
                length = reader.u32()
                resource_bytes += length
                if resource_bytes > MAX_ASSEMBLY_BYTES:
                    raise PdbError("Total manifest resource size limit exceeded")
                self.resources[name] = reader.take(length)
            self.field_rvas = {
                0x04000000 | cast(_FieldRvaRow, row).Field.row_index: cast(
                    _FieldRvaRow, row
                ).Rva
                for row in _rows(tables, 29)
            }
        except Exception as exc:
            if isinstance(exc, PdbError):
                raise
            raise PdbError(f"Invalid CLI metadata: {exc}") from exc

    def member(self, token: int) -> Member:
        try:
            return self.members[token]
        except KeyError as exc:
            raise PdbError(f"Unresolved member token 0x{token:08x}") from exc

    def type_name(self, token: int) -> str:
        if token >> 24 == 27:
            index = (token & 0xFFFFFF) - 1
            if (
                not 0 <= index < len(self._type_specs)
                or token in self._resolving_types
                or len(self._resolving_types) >= 16
            ):
                raise PdbError("Invalid or cyclic signature type specification")
            self._resolving_types.add(token)
            try:
                reader = Reader(self._type_specs[index])
                name = self._sig_type(reader, 0)
                if reader.position != len(reader.data):
                    raise PdbError("Invalid type specification suffix")
                return name
            finally:
                self._resolving_types.remove(token)
        try:
            return self.names[self.type_tokens[token]]
        except KeyError as exc:
            raise PdbError(f"Unresolved type token 0x{token:08x}") from exc

    def string(self, token: int) -> str:
        if token >> 24 != 0x70 or self._user_strings is None:
            raise PdbError(f"Invalid string token 0x{token:08x}")
        if token in self._strings:
            return self._strings[token]
        reader = Reader(self._user_strings, token & 0xFFFFFF)
        # UTF-16 and a final flag byte; the empty first entry has none.
        data = reader.take(compressed_uint(reader))
        try:
            result = data[: len(data) & ~1].decode("utf-16-le")
        except UnicodeError as exc:
            raise PdbError(f"Invalid string of token 0x{token:08x}") from exc
        self._string_characters += len(result)
        if len(result) > 1 << 20 or self._string_characters > 16 << 20:
            raise PdbError("User string size limit exceeded")
        self._strings[token] = result
        return result

    def body(self, method: MethodInfo) -> MethodBody:
        rva = method.rva
        first = self.image.rva(rva, 1)[0]
        if first & 3 == 2:
            size = 1 + (first >> 2)
        else:
            header = self.image.rva(rva, 12)
            size = ((header[1] >> 4) * 4) + struct.unpack_from("<I", header, 4)[0]
        if size > MAX_METHOD_BYTES + 60:
            raise PdbError("Method body size limit exceeded")
        body = read_body(self.image.rva(rva, size))
        if not body.has_sections:
            return body
        position = (rva + size + 3) & ~3
        regions: list[ExceptionRegion] = []
        for _ in range(64):
            header = self.image.rva(position, 4)
            length = (
                int.from_bytes(header[1:4], "little") if header[0] & 0x40 else header[1]
            )
            if not 4 <= length <= 65536:
                raise PdbError("Invalid method section length")
            self._method_section_bytes += length
            if self._method_section_bytes > 32 << 20:
                raise PdbError("Total method section size limit exceeded")
            regions.extend(
                read_exception_section(self.image.rva(position, length), len(body.code))
            )
            if not header[0] & 0x80:
                return replace(body, regions=tuple(regions))
            position = (position + length + 3) & ~3
        raise PdbError("Method section count limit exceeded")

    def field_data(self, token: int, size: int) -> bytes:
        if token not in self.field_rvas:
            raise PdbError("Field has no static data")
        return self.image.rva(self.field_rvas[token], size)

    def signature(self, blob: bytes) -> Signature:
        reader = Reader(blob)
        flags = reader.u8()
        if flags == 6:
            return Signature(False, (), self._sig_type(reader, 0))
        if flags & 0x10:
            compressed_uint(reader)
        count = compressed_uint(reader)
        if count > 256:
            raise PdbError("Method argument count limit exceeded")
        result = self._sig_type(reader, 0)
        parameters = tuple(self._sig_type(reader, 0) for _ in range(count))
        if reader.position != len(blob):
            raise PdbError("Unsupported method signature suffix")
        return Signature(bool(flags & 0x20), parameters, result)

    def _sig_type(self, reader: Reader, depth: int) -> str:
        if depth >= 16:
            raise PdbError("Signature nesting limit exceeded")
        code = reader.u8()
        primitives = {
            1: "void",
            2: "bool",
            3: "char",
            4: "i1",
            5: "u1",
            6: "i2",
            7: "u2",
            8: "i4",
            9: "u4",
            10: "i8",
            11: "u8",
            12: "r4",
            13: "r8",
            14: "string",
            24: "native int",
            25: "native uint",
            28: "object",
        }
        if code in primitives:
            return primitives[code]
        if code in (19, 30):
            return ("!" if code == 19 else "!!") + str(compressed_uint(reader))
        if code == 21:
            name = self._sig_type(reader, depth + 1)
            count = compressed_uint(reader)
            if not 1 <= count <= 256:
                raise PdbError("Generic argument count limit exceeded")
            return (
                name
                + "<"
                + ",".join(self._sig_type(reader, depth + 1) for _ in range(count))
                + ">"
            )
        if code in (15, 16, 29, 69):
            return {15: "*", 16: "&", 29: "[]", 69: "pinned "}[code] + self._sig_type(
                reader, depth + 1
            )
        if code in (17, 18):
            index = compressed_uint(reader)
            table = {0: 2, 1: 1, 2: 27}.get(index & 3)
            if table is None:
                raise PdbError("Invalid signature type token")
            return self.type_name((table << 24) | (index >> 2))
        raise PdbError(f"Unsupported signature element 0x{code:02x}")
