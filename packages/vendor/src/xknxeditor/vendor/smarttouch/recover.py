"""What the memory of a SmartTouch tells of its panel, for reading a device back.

The function table, at the offset the ``Ext-P-FuncTable`` parameter holds, lists the
configuration blocks of the pages, channels and module instances: ``count:u16``, then ``count``
entries ``offset:u32, flag:u16`` (big-endian). An entry's flag is the memory of its
``FunctionCode`` (``FF FF``: switched off); its block runs from its offset to the next entry's,
the last one's to the table. The ``ModuleExists`` refs that switch the module instances on keep no
copy on the device: an instance is on where its flag is not ``FF FF``. Several control types (and
logic function types) share one flag; the hidden settings each type fixes in its block tell them
apart.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from xknxeditor.namespaces.intermediate import (
    Access,
    ApplicationProgram,
    ApplicationProgramStaticParametersParameter,
    ApplicationProgramStaticParametersUnion,
    MemoryParameter,
    MemoryUnion,
    ModuleDefStaticParametersParameter,
    ModuleDefStaticParametersParameterMemory,
    ModuleDefStaticParametersUnion,
    ModuleDefStaticParametersUnionMemory,
    ParameterTypeTypeNumber,
    ParameterTypeTypeRestriction,
    ParameterTypeTypeRestrictionBase,
)

from .layout import (
    Chain,
    Layout,
    Slot,
    _parameters,  # pyright: ignore[reportPrivateUsage]
    _static_parameters,  # pyright: ignore[reportPrivateUsage]
    layout,
    satisfies,
)
from .profile import profile_of

OFF = b"\xff\xff"
_TABLE = "Ext-P-FuncTable"
_COUNT = 2
_ENTRY = 6


@dataclass(frozen=True)
class Entry:
    """An entry of the function table."""

    offset: int
    flag: bytes


def table_entries(data: bytes) -> list[Entry]:
    """The entries of the function table ``data`` starts with (as many as it holds)."""
    count = int.from_bytes(data[:_COUNT], "big")
    entries: list[Entry] = []
    for n in range(count):
        at = _COUNT + n * _ENTRY
        if at + _ENTRY > len(data):
            break
        entries.append(
            Entry(
                int.from_bytes(data[at : at + 4], "big"), bytes(data[at + 4 : at + 6])
            )
        )
    return entries


def table_size(count: int) -> int:
    """The length of a function table of ``count`` entries."""
    return _COUNT + count * _ENTRY


@dataclass(frozen=True)
class Kind:
    """A value of a ``FunctionCode``, its flag and the bytes written by the hidden settings fixed
    for it but not for every value: (address in the code segment, bytes)."""

    value: str
    flag: bytes
    fixed: tuple[tuple[int, bytes], ...] = ()


@dataclass(frozen=True)
class Gate:
    """A ``FunctionCode`` in the function table: the address of its flag, its ref and its values;
    for a module instance also its ``ModuleExists`` ref, the gates further out it is under and
    the settings without memory the configuration numbers a function it adds with."""

    address: int
    function_code: str
    kinds: tuple[Kind, ...]
    module_exists: str | None = None
    chain: Chain = ()
    numbered: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Plan:
    """Where a program keeps its function table (the code segment and the table's offset in it),
    the gates in it and the code segments that hold parameters."""

    segment: str
    table: int
    gates: tuple[Gate, ...]
    segments: frozenset[str]


@dataclass(frozen=True)
class _Field:
    segment: str
    base: str | None
    """The module argument the offset counts from (None: the segment's start)."""
    offset: int
    bit_offset: int


def _sections(program: ApplicationProgram) -> list[Sequence[object]]:
    """The static parameters of the program and of each of its module definitions."""
    return [
        _static_parameters(program),
        *(
            md.static.parameters.choice
            for md in (program.module_defs.module_def if program.module_defs else ())
            if md.static.parameters
        ),
    ]


def _fields(program: ApplicationProgram) -> dict[str, _Field]:
    """Where each parameter with memory is, by parameter id; a member of a union where the
    union is plus its own offset."""
    fields: dict[str, _Field] = {}
    for nodes in _sections(program):
        for node in nodes:
            if isinstance(
                node,
                (
                    ApplicationProgramStaticParametersUnion,
                    ModuleDefStaticParametersUnion,
                ),
            ):
                union = node.choice
                if not isinstance(union, MemoryUnion):
                    continue
                base = (
                    union.base_offset
                    if isinstance(union, ModuleDefStaticParametersUnionMemory)
                    else None
                )
                for member in node.parameter:
                    fields[member.id] = _Field(
                        union.code_segment,
                        base,
                        union.offset + member.offset,
                        union.bit_offset + member.bit_offset,
                    )
            elif isinstance(
                node,
                (
                    ApplicationProgramStaticParametersParameter,
                    ModuleDefStaticParametersParameter,
                ),
            ) and isinstance(memory := node.choice, MemoryParameter):
                base = (
                    memory.base_offset
                    if isinstance(memory, ModuleDefStaticParametersParameterMemory)
                    else None
                )
                fields[node.id] = _Field(
                    memory.code_segment, base, memory.offset, memory.bit_offset
                )
    return fields


def _table_offset(program: ApplicationProgram) -> int | None:
    for node in _parameters(_static_parameters(program)):
        if node.name == _TABLE:
            try:
                return int(node.value)
            except ValueError:
                return None
    return None


class _Planner:
    def __init__(self, program: ApplicationProgram) -> None:
        self.layout: Layout = layout(program)
        self.fields = _fields(program)
        types = program.static.parameter_types
        choices = {
            t.id: t.choice for t in (types.parameter_type if types is not None else ())
        }
        self.types = {
            p.id: choices.get(p.parameter_type)
            for nodes in _sections(program)
            for p in _parameters(nodes)
        }
        order = (
            program.static.options.parameter_byte_order
            if program.static.options
            else None
        )
        self.little_endian = order is not None and order.value == "LittleEndian"

    def kinds(self, parameter_id: str) -> tuple[Kind, ...]:
        """The values of a ``FunctionCode`` with the flag each writes."""
        kind = self.types.get(parameter_id)
        if (
            not isinstance(kind, ParameterTypeTypeRestriction)
            or kind.base is not ParameterTypeTypeRestrictionBase.BINARY_VALUE
            or kind.size_in_bit != 8 * len(OFF)
        ):
            return ()
        return tuple(
            Kind(str(e.value), e.binary_value)
            for e in kind.enumeration
            if e.binary_value is not None and len(e.binary_value) == len(OFF)
        )

    def encoded(self, parameter_id: str, value: str) -> bytes | None:
        """The bytes an integer value of a whole-octet number or enumeration writes."""
        kind = self.types.get(parameter_id)
        if not isinstance(kind, ParameterTypeTypeNumber | ParameterTypeTypeRestriction):
            return None
        bits = kind.size_in_bit
        if (
            isinstance(kind, ParameterTypeTypeRestriction)
            and kind.base is ParameterTypeTypeRestrictionBase.BINARY_VALUE
        ) or (not bits or bits % 8):
            return None
        try:
            number = int(value)
        except ValueError:
            return None
        data = (number % (1 << bits)).to_bytes(bits // 8, "big")
        return data[::-1] if self.little_endian else data

    def module_gate(self, channel: int, n: int, slot: Slot) -> tuple[str, Gate] | None:
        """The code segment of the ``FunctionCode`` of the ``n``-th module instance of a channel
        and its gate."""
        layout = self.layout
        definition = layout.definitions[slot.definition]
        arguments = dict(slot.arguments)

        def address(field: _Field) -> int | None:
            if field.base is None:
                return None
            base = arguments.get(field.base)
            return None if base is None else base + field.offset

        function_code = flag = None
        for ref_id in definition.refs:
            ref = layout.refs[ref_id]
            field = self.fields.get(ref.parameter_id)
            if ref.parameter_name.endswith("-FunctionCode") and field is not None:
                function_code, flag = ref_id, field
                break
        if function_code is None or flag is None:
            return None
        flag_address = address(flag)
        kinds = self.kinds(layout.refs[function_code].parameter_id)
        if flag_address is None or not kinds:
            return None
        fixed: dict[str, list[tuple[int, bytes]]] = {k.value: [] for k in kinds}
        for ref_id in definition.refs:
            ref = layout.refs[ref_id]
            field = self.fields.get(ref.parameter_id)
            chains = definition.chains.get(ref_id, ())
            # A setting each type fixes, under the FunctionCode alone.
            if (
                ref.writable
                or field is None
                or field.segment != flag.segment
                or field.bit_offset
                or not chains
                or any(not c or any(g != function_code for g, _ in c) for c in chains)
            ):
                continue
            at = address(field)
            data = self.encoded(ref.parameter_id, ref.default)
            under = [
                k.value
                for k in kinds
                if any(all(satisfies(t, k.value) for _, t in c) for c in chains)
            ]
            if at is None or data is None or len(under) == len(kinds):
                continue
            for value in under:
                fixed[value].append((at, data))
        numbered: list[tuple[str, str]] = []
        # The channels of the functions and what their item ids count from beyond the channel.
        offsets = {f.channel: f.offset for f in profile_of(layout.app_id).functions}
        if channel in offsets:
            item_id = channel + offsets[channel] + n
            for suffix, value in (("ControlId", item_id), ("ParentId", channel)):
                numbered += [
                    (r, str(value))
                    for r in layout.suffixed(slot, suffix)
                    if layout.definition_ref(slot, r).parameter_id not in self.fields
                ]
        return flag.segment, Gate(
            flag_address,
            slot.qualify(function_code),
            tuple(Kind(k.value, k.flag, tuple(fixed[k.value])) for k in kinds),
            slot.module_exists,
            tuple((g, t) for g, t in slot.chain if g != slot.module_exists),
            tuple(numbered),
        )

    def plan(self, table: int) -> Plan | None:
        layout = self.layout
        found = [
            gate
            for channel in layout.channels.values()
            for n, slot in enumerate(channel.slots)
            if (gate := self.module_gate(channel.number, n, slot)) is not None
        ]
        if not found:
            return None
        segment = found[0][0]
        gates: list[Gate] = []
        for number in layout.channels:
            for ref_id in layout.named(number, "FunctionCode"):
                parameter_id = layout.refs[ref_id].parameter_id
                field = self.fields.get(parameter_id)
                kinds = self.kinds(parameter_id)
                if (
                    field is not None
                    and field.base is None
                    and field.segment == segment
                    and kinds
                ):
                    gates.append(Gate(field.offset, ref_id, kinds))
        # The pages' own gates first: the module instances on a page are under them.
        gates += [gate for at, gate in found if at == segment]
        return Plan(
            segment,
            table,
            tuple(gates),
            frozenset(f.segment for f in self.fields.values()),
        )


_PLANS: dict[str, Plan | None] = {}


def plan(program: ApplicationProgram) -> Plan | None:
    """The function table of ``program`` and the gates in it (None: it has none); derived on
    first use and kept per application id."""
    if program.id not in _PLANS:
        table = _table_offset(program)
        _PLANS[program.id] = None if table is None else _Planner(program).plan(table)
    return _PLANS[program.id]


def _kind(gate: Gate, flag: bytes, segment: bytes) -> str | None:
    kinds = [k for k in gate.kinds if k.flag == flag]
    if len(kinds) > 1:
        kinds = [
            k
            for k in kinds
            if k.fixed and all(segment[a : a + len(d)] == d for a, d in k.fixed)
        ]
    return kinds[0].value if len(kinds) == 1 else None


def gate_values(plan: Plan, segment: bytes) -> dict[str, str]:
    """The settings the function table in ``segment`` (the plan's code segment as read off the
    device) tells: every ``ModuleExists`` ref, the ``FunctionCode`` of each page and switched on
    module instance whose flag (and block) names one value, the gates further out a switched on
    instance is under and the numbers of a switched on function. A gate whose flag lies beyond
    the end of ``segment`` gives nothing."""
    values: dict[str, str] = {}
    for gate in plan.gates:
        flag = bytes(segment[gate.address : gate.address + 2])
        if len(flag) < len(OFF):
            continue
        if gate.module_exists is not None:
            values[gate.module_exists] = "0" if flag == OFF else "1"
            if flag == OFF:
                continue
            for ref_id, test in gate.chain:
                if test is not None and test.isdigit():
                    values.setdefault(ref_id, test)
            for ref_id, value in gate.numbered:
                values.setdefault(ref_id, value)
        value = _kind(gate, flag, segment)
        if value is not None:
            values.setdefault(gate.function_code, value)
    return values


def read_ranges(
    plan: Plan, table: bytes, default: bytes
) -> list[tuple[int, int]] | None:
    """The parts ``(start, end)`` of the code segment that hold a device's configuration besides
    its function table ``table`` (read from its start): what lies before the first block and the
    blocks of the entries switched on, on the device or in ``default`` (the segment as the
    application's defaults encode it), joined where they meet. None when the table does not fit
    the segment: then all of it is read."""
    entries = table_entries(table)
    defaults = table_entries(default[plan.table :])
    offsets = [e.offset for e in entries]
    if (
        not entries
        or len(entries) != len(defaults)
        or offsets != sorted(offsets)
        or offsets[-1] > plan.table
    ):
        return None
    ranges: list[tuple[int, int]] = [(0, offsets[0])] if offsets[0] else []
    for n, entry in enumerate(entries):
        end = offsets[n + 1] if n + 1 < len(entries) else plan.table
        if (entry.flag != OFF or defaults[n].flag != OFF) and end > entry.offset:
            if ranges and ranges[-1][1] == entry.offset:
                ranges[-1] = (ranges[-1][0], end)
            else:
                ranges.append((entry.offset, end))
    return ranges


def editable_refs(program: ApplicationProgram) -> frozenset[str]:
    """The hidden refs the configuration writes (all but those each type fixes and the
    calculated ones): their values are read from the memory, not taken as fixed."""
    refs = layout(program).refs
    return frozenset(
        r for r, ref in refs.items() if ref.writable and ref.access is Access.NONE
    )
