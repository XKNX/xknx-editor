"""Bounded resource reads and conservative inversion of stored panel functions."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Protocol

from .blob import RcpError
from .image import Image
from .parameters import ParameterSpec, RecoveredParameter, recover_parameter
from .pdb.evaluation import Values
from .pdb.layout import Layout
from .pdb.model import Database, Definition, Expression, Method, Value
from .tables import RecoveredTables, Tables, recover_tables

MAX_APPLICATION = 1 << 20
MAX_SPEAKER_BYTES = 256


class MemoryReader(Protocol):
    async def read_table_reference(self, object_index: int) -> int: ...

    async def read_property_element_size(
        self, object_index: int, property_id: int
    ) -> int: ...

    async def read_memory(
        self, address: int, size: int, *, user: bool = False
    ) -> bytes: ...

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        start_index: int = 1,
        count: int = 1,
    ) -> bytes: ...


@dataclass(frozen=True)
class DeviceImage:
    application: bytes
    tables: Tables

    @classmethod
    def from_image(cls, image: Image) -> DeviceImage:
        image.validate()
        resources = {r.index: r.data for r in image.resources}
        if not {4, 6, 7, 8} <= resources.keys():
            raise RcpError("The image lacks panel application or table resources")
        speakers = next(
            (p.data for p in image.properties if (p.object_index, p.pid) == (1, 53)),
            b"",
        )
        return cls(
            resources[4],
            Tables(resources[6], resources[7], resources[8], speakers),
        )


@dataclass(frozen=True)
class Function:
    index: int
    code: int
    offset: int
    data: bytes


@dataclass(frozen=True)
class Parameter:
    key: str
    offset: int
    value: RecoveredParameter


@dataclass(frozen=True)
class FunctionRecovery:
    function: Function
    candidates: tuple[str, ...]
    parameters: tuple[Parameter, ...]
    issues: tuple[str, ...]


@dataclass(frozen=True)
class Recovery:
    tables: RecoveredTables
    functions: tuple[FunctionRecovery, ...]
    losses: tuple[str, ...]


def functions(application: bytes) -> tuple[Function, ...]:
    """Decode relative function pointers without assuming slot or application identities."""
    if not 30 <= len(application) <= MAX_APPLICATION:
        raise RcpError("Invalid panel application resource size")
    header = struct.unpack_from(">7I", application)
    table = header[6]
    if header[0] != 28 or not 28 <= table <= len(application) - 2:
        raise RcpError("Invalid panel function table pointer")
    count = int.from_bytes(application[table : table + 2], "big")
    if table + 2 + 5 * count != len(application):
        raise RcpError("Panel function count does not match its resource size")
    entries = tuple(struct.iter_unpack(">IB", application[table + 2 :]))
    if any(not 28 <= offset <= table for offset, _ in entries):
        raise RcpError("Panel function parameter pointer is outside its resource")
    offsets = sorted({offset for offset, _ in entries} | {table})
    ends = dict(zip(offsets, (*offsets[1:], table), strict=True))
    return tuple(
        Function(i, code, offset, application[offset : ends[offset]])
        for i, (offset, code) in enumerate(entries)
    )


def _fit_speakers(bitmap: bytes, count: int) -> bytes:
    """``bitmap`` as long as ``count`` addresses need it: an address past the device's
    bitmap is no group speaker, and bits past the last address belong to none."""
    if not count:
        return b"\0"
    size = (count + 7) // 8
    fitted = bytearray(bitmap[:size].ljust(size, b"\0"))
    if count & 7:
        fitted[-1] &= (1 << (count & 7)) - 1
    return bytes(fitted)


async def read_device_image(device: MemoryReader) -> DeviceImage:
    """Read main application and tables through their reported pointers, without writes.

    Reads crossing the 64 KiB boundary are split. Larger unqualified user-memory
    ranges are refused before issuing any memory request to them. The speaker bitmap is
    read as long as the device holds it, which can differ from its address table when
    another tool or a manual edit changed one of them.
    """

    async def read(address: int, size: int) -> bytes:
        if address <= 0 or size < 0 or address + size > 1 << 20:
            raise RcpError("Panel memory read is outside the qualified 20-bit range")
        chunks: list[bytes] = []
        while size:
            length = min(size, 0x10000 - address) if address < 0x10000 else size
            data = await device.read_memory(address, length, user=address >= 0x10000)
            if len(data) != length:
                raise RcpError("Incomplete panel memory read")
            chunks.append(data)
            address += length
            size -= length
        return b"".join(chunks)

    async def table(index: int, width: int) -> bytes:
        base = await device.read_table_reference(index)
        head = await read(base, 2)
        size = width * int.from_bytes(head, "big")
        return head + await read(base + 2, size)

    width = await device.read_property_element_size(2, 23)
    if width not in (2, 4):
        raise RcpError("Unknown panel association table element size")
    addresses = await table(1, 2)
    associations = await table(2, width)
    objects = await table(3, 2)
    head = await device.read_property(1, 53, start_index=0)
    if len(head) != 2:
        raise RcpError("Invalid panel speaker bitmap element count")
    length = int.from_bytes(head, "big")
    if length > MAX_SPEAKER_BYTES:
        raise RcpError("Panel speaker bitmap exceeds the product's address capacity")
    bitmap = bytearray()
    while len(bitmap) < length:
        block_size = min(10, length - len(bitmap))
        block = await device.read_property(
            1, 53, start_index=len(bitmap) + 1, count=block_size
        )
        if len(block) != block_size:
            raise RcpError("Incomplete panel speaker bitmap read")
        bitmap.extend(block)
    tables = Tables(
        addresses,
        associations,
        objects,
        _fit_speakers(bytes(bitmap), int.from_bytes(addresses[:2], "big")),
        width == 2,
    )
    recover_tables(tables)
    base = await device.read_table_reference(4)
    header = await read(base, 28)
    offset = struct.unpack(">7I", header)[6]
    if not 28 <= offset <= MAX_APPLICATION - 2:
        raise RcpError("Invalid panel function table pointer")
    head = await read(base + offset, 2)
    size = offset + 2 + 5 * int.from_bytes(head, "big")
    if size > MAX_APPLICATION:
        raise RcpError("Panel application resource exceeds the read limit")
    application = await read(base, size)
    if application[:28] != header or application[offset : offset + 2] != head:
        raise RcpError("Panel application changed during the read")
    functions(application)
    return DeviceImage(application, tables)


def _relative(value: Value, allocation: int) -> int:
    if value == Expression("result", (allocation,)):
        return 0
    if isinstance(value, Expression) and value.operation == "add":
        left, right = value.arguments
        if type(right) is int:
            return _relative(left, allocation) + right
    raise RcpError("Recipe parameter ownership is not uniquely mapped")


def _layout(method: Method) -> tuple[int | None, frozenset[int]]:
    if not method.understood or len(method.cases) != 1 or method.cases[0].guards:
        raise RcpError("Conditional or incomplete image recipe")
    allocation: int | None = None
    size: int | None = None
    writes: set[int] = set()
    entries = 0
    for effect in method.cases[0].effects:
        if effect.operation == "store" and effect.target.endswith(
            "::ObjectIndexParameterOffset"
        ):
            offset = effect.arguments[-1]
            if type(offset) is not int:
                raise RcpError("Dynamic object-index relocation")
            if offset >= 0:
                writes.update((offset, offset + 1))
            continue
        if effect.operation != "call":
            raise RcpError("Unsupported inverse recipe effect")
        name = effect.target.rsplit("::", 1)[-1]
        args = effect.arguments[1:]
        if name == "CreateStdParameters":
            if allocation is not None:
                raise RcpError("Several parameter allocations share one function")
            allocation = effect.offset
            size = args[0] if type(args[0]) is int else None
        elif name == "CreateStdFunctionTabEntry":
            if allocation is None or _relative(args[0], allocation) != 0:
                raise RcpError("Function does not own its parameter allocation")
            entries += 1
        elif name in ("ApplyWordParameter", "ApplyByteParameter"):
            if allocation is None:
                raise RcpError("Recipe writes before its parameter allocation")
            start = _relative(args[0], allocation)
            writes.update(
                range(start, start + (2 if name == "ApplyWordParameter" else 1))
            )
        elif name not in (
            "GetTotalParameterSize",
            "CreateRcpCommunicationObjects",
            "CreateStdCommunicationObjects",
        ):
            raise RcpError(f"Unsupported inverse recipe call {name}")
    if allocation is None or entries != 1:
        raise RcpError("Recipe has no uniquely owned parameter block")
    return size, frozenset(writes)


def _spec(layout: Layout, definition: Definition) -> ParameterSpec | None:
    fields = layout.fields(definition, Values())

    def number(name: str) -> int:
        return layout.integer(fields.get(name, 0), Values())

    kind = layout.integer(layout.property(definition, "Type", Values()), Values())
    if number("AddressAttribute") != 1 or kind in (6, 7, 15, 16, 23):
        return None
    # A built-in symbol (kind 20) stores its firmware index; user symbols refer to the
    # project's symbol resources instead.
    if number("SubType") == 2 or kind == 21:
        raise RcpError("Symbol resource identity is not reconstructable")
    return ParameterSpec(
        number("Addr"),
        number("Size"),
        kind,
        number("Mask"),
        number("Shift"),
        number("Init"),
    )


def _fields(
    database: Database,
    layout: Layout,
    application: Definition,
    size: int,
    issues: list[str],
) -> dict[str, ParameterSpec]:
    """The parameters ``application``'s recipe stores unconditionally and alone in a
    function of ``size`` bytes, by key relative to the application; ``issues`` gets the
    reasons for the ones left out."""
    expected, overwritten = _layout(application.methods["CompileImage"])
    if expected is not None and size not in (expected, expected + (expected & 1)):
        raise RcpError("Function size differs from its recipe")
    specs: list[tuple[Definition, ParameterSpec]] = []
    unresolved = False
    for definition in database.descendants(application.type_name, "parameter"):
        try:
            spec = _spec(layout, definition)
            if spec is not None:
                specs.append((definition, spec))
        except RcpError as exc:
            issues.append(f"{definition.type_name}: {exc}")
            unresolved = True
    if unresolved:
        raise RcpError("Unresolved fields may overlap the parameter block")
    result: dict[str, ParameterSpec] = {}
    for definition, spec in specs:
        try:
            parent: Definition | None = definition
            while parent is not None and parent is not application:
                if parent.attributes.get("Conditional", False):
                    raise RcpError("Conditional parameter presence is unknown")
                parent = database.definitions.get(parent.parent or "")
            start, end = spec.span(size, 0)
            if any(i in overwritten for i in range(start, end)):
                raise RcpError("Recipe overwrites the parameter mapping")
            for other, other_spec in specs:
                if other is definition:
                    continue
                if max(start, other_spec.offset) < min(
                    end, other_spec.offset + other_spec.size
                ):
                    if (
                        spec.size == other_spec.size == 1
                        and not spec.mask & other_spec.mask
                    ):
                        continue
                    raise RcpError("Parameter mapping overlaps another field")
            result[definition.type_name.removeprefix(application.type_name + "+")] = (
                spec
            )
        except RcpError as exc:
            issues.append(f"{definition.type_name}: {exc}")
    return result


def _mapping(spec: ParameterSpec | None) -> tuple[int, ...] | None:
    return (
        None
        if spec is None
        else (spec.offset, spec.size, spec.kind, spec.mask, spec.shift)
    )


def recover(
    image: DeviceImage, database: Database, *, encoding: str | None = None
) -> Recovery:
    """Decode only unconditional parameters of the function recipes; ``encoding`` is the
    single-byte code page of the panel's texts, None for UTF-8.

    Candidates use all extracted function codes, including unsupported recipes. When
    several applications share a function code, only the fields all of them store alike
    are decoded, by their key relative to the application.
    A successful decode establishes stored values, never original slot identities.
    Conditional, overlapping and later overwritten fields remain unknown.
    """
    layout = Layout(database)
    by_code: dict[int, list[Definition]] = {}
    for application in database.applications:
        for code in {code for r in application.recipes for code in r.function_codes}:
            by_code.setdefault(code, []).append(application)
    results: list[FunctionRecovery] = []
    for function in functions(image.application):
        candidates = by_code.get(function.code, [])
        issues: list[str] = []
        decoded: list[dict[str, ParameterSpec]] = []
        for application in candidates:
            try:
                decoded.append(
                    _fields(database, layout, application, len(function.data), issues)
                )
            except (RcpError, KeyError) as exc:
                issues.append(str(exc))
        fields: dict[str, ParameterSpec] = {}
        if len(candidates) != 1:
            issues.append("Function code has no unique application identity")
        if candidates and len(decoded) == len(candidates):
            first, *others = decoded
            prefix = candidates[0].type_name + "+" if len(candidates) == 1 else ""
            fields = {
                prefix + key: spec
                for key, spec in first.items()
                if all(_mapping(o.get(key)) == _mapping(spec) for o in others)
            }
        parameters: list[Parameter] = []
        for key, spec in fields.items():
            try:
                value = recover_parameter(
                    function.data, spec, utf8=encoding is None, encoding=encoding
                )
                parameters.append(Parameter(key, function.offset + spec.offset, value))
            except RcpError as exc:
                issues.append(f"{key}: {exc}")
        results.append(
            FunctionRecovery(
                function,
                tuple(d.type_name for d in candidates),
                tuple(parameters),
                tuple(issues),
            )
        )
    return Recovery(
        recover_tables(image.tables),
        tuple(results),
        (
            "Original slot identities and ambiguous applications are not reconstructed",
            "Instance identifiers, host group identities, names and edit history are lost",
            "Internal address numbers are compiled identities, not original editor numbers",
            "The first association is a sending candidate, not the original sending flag",
            "Conditional, unstored, overlapping and overwritten parameters remain unknown",
            "Font and symbol editor resources are not reconstructed",
        ),
    )
