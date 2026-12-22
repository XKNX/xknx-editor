"""Part 7: the group address table (BCU), the object, connection and link controller tables,
the project id and the unique ids."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from xknxeditor.vendor.lkext.records import Record, RecordType
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    INTERNAL_GROUP,
    VK,
    ComObject,
    CompilerError,
    Context,
    Source,
    Step,
    enum_text,
)

__all__ = ["communication", "read_objects"]

_INTERNAL_INDEX = 0x8000
_UNUSED = 0xFFFF
_VK_INPUT_FUNCTION = 0x1A
_VK_OUTPUT_FUNCTION = 0x1B
_VK_DISABLE_FUNCTION = 0x19
_VK_OUTPUT_VALUE = 8
_VK_DISABLE_VALUE = 9
_VK_INPUTS = 8
_VK_VARIABLES = 4
_VK_GATE_KINDS = {0: 0, 1: 2, 2: 1, 3: 3}
_VK_SEND_ON = {1: 0, 2: 1}
_VK_INVERTED = {1: 0, 2: 1}
_PROJECT_ID = 0xFFFFFFFF


def read_objects(source: Source) -> list[ComObject]:
    """The communication objects in record order."""
    objects: list[ComObject] = []
    for record in source.of_type(RecordType.COM_OBJECT):
        chain = source.chain(record)
        direction = chain[1].params[0] & 0xFF if len(chain) > 1 else 0
        objects.append(ComObject(record, direction))
    return objects


def communication(ctx: Context) -> Mapping[str, Step]:
    """Reads the group addresses of the objects and the link controller records."""
    addresses = [_group_addresses(ctx.source, obj.record) for obj in ctx.objects]
    links = _Links.read(ctx) if ctx.modules_of(VK) else None

    def group_addresses() -> None:
        block = ctx.blocks["BcuGrpAddrTabelle"]
        ctx.group_addresses = sorted({v for values in addresses for v in values})
        bus = [v for v in ctx.group_addresses if v < INTERNAL_GROUP]
        block.add_byte(len(bus) + 1)
        block.add_word(ctx.physical_address)
        for value in bus:
            block.add_word(value)

    def connections() -> None:
        block = ctx.blocks["UserVerbindungsTabelle"]
        pairs = zip(ctx.objects, addresses, strict=True)
        entries = [(values[0], obj.number) for obj, values in pairs if values]
        entries += [
            (value, obj.number)
            for obj, values in zip(ctx.objects, addresses, strict=True)
            for value in values[1:]
        ]
        block.add_word(len(entries))
        for value, number in entries:
            block.add_word(_group_index(ctx.group_addresses, value))
            block.add_word(number)

    def unique_id() -> None:
        ctx.blocks["UserUniqueId"].add(ctx.unique_ids)

    def project_id() -> None:
        ctx.blocks["UserProjektId"].add_dword(_PROJECT_ID)

    steps: dict[str, Step] = {
        "group_addresses": group_addresses,
        "project_id": project_id,
        "unique_id": unique_id,
        "objects": lambda: _object_table(ctx),
        "connections": connections,
    }
    if links is not None:
        steps["vk"] = links.build
    return steps


def _group_addresses(source: Source, record: Record) -> list[int]:
    """The object's group addresses and internal groups, the first one being its sending
    address (bus address first unless ``Bool10``)."""
    internal_first = record.bools[9]
    values: list[int] = []
    for item in source.chain(record):
        address = item.params[14] & 0xFFFFFFFF
        internal = 0
        if handle := item.params[18] & 0xFFFF:
            group = source.find(
                handle, "Suchfehler: Src->Find<int>(Handle, wHandleInternGA)"
            )
            internal = (group.params[9] + INTERNAL_GROUP) & 0xFFFFFFFF
        pair = (internal, address) if internal_first else (address, internal)
        values += [value for value in pair if value > 0]
    return values


def _group_index(addresses: list[int], value: int) -> int:
    """The connection table's reference to ``value``: its position in the group address
    table (1 = the first group address), flagged 0x8000 above ``INTERNAL_GROUP``."""
    if value not in addresses:
        return 0
    position = addresses.index(value) + 1
    return position + _INTERNAL_INDEX if value > INTERNAL_GROUP else position


def _object_table(ctx: Context) -> None:
    """Object count, then one descriptor per object number; numbers without an object are
    filled with 0xFF."""
    block = ctx.blocks["UserObjectTabelle"]
    numbers = sorted(obj.number for obj in ctx.objects)
    block.add_word(max(numbers, default=0) + 1)
    expected = 0
    for number in numbers:
        for obj in ctx.objects:
            if obj.number != number:
                continue
            if gap := (number - expected) & 0xFFFF:
                block.fill(0xFF, gap * 8 & 0xFFFF)
                expected = (expected + gap) & 0xFFFF
            block.add(_object_descriptor(obj))
            expected += 1


def _object_descriptor(obj: ComObject) -> bytes:
    record = obj.record
    if obj.direction not in (0, 3):
        raise CompilerError(
            f"Object {obj.number} has the unknown memory direction {obj.direction}",
            enum_text("TEnumMemoryDirection", obj.direction),
        )
    pointer = record.params[10] + (0x50 if obj.direction == 3 else 0)
    size = _s8(record.params[7])
    if not 0 <= size <= 16:
        raise CompilerError(
            f"Object {obj.number} has the unknown size {size}",
            "Dieses enum 'TEnumObjectType' wird nicht unterstuetzt!",
        )
    bools = record.bools
    # 0x03 is the priority Low: the plug-in's compiler writes it for every object.
    flags = 0x03 | bools[3] << 2 | bools[4] << 3 | bools[6] << 4 | bools[5] << 6
    flags |= bools[2] << 7
    return bytes(
        (
            pointer & 0xFF,
            pointer >> 8 & 0xFF,
            obj.module_index & 0xFF,
            obj.module_index >> 8 & 0xFF,
            record.params[11] & 0x0F | (obj.value >> 8 & 0x0F) << 4,
            obj.value & 0xFF,
            flags,
            size - 1 & 0xFF,
        )
    )


def _s8(value: int) -> int:
    value &= 0xFF
    return value - 0x100 if value & 0x80 else value


@dataclass(eq=False)
class _LinkEnd:
    """An input or output of a link gate and the object number it found."""

    record: Record
    number: int = _UNUSED

    @property
    def inverted(self) -> int:
        behaviour = self.record.params[4] & 0xFF
        if behaviour not in _VK_INVERTED:
            raise CompilerError(
                f"Link input or output {self.record.handle} has the unknown behaviour "
                f"{behaviour}",
                "Dieses enum 'TEnumVerhaltenEingang' wird nicht unterstuetzt!",
            )
        return _VK_INVERTED[behaviour]


@dataclass(eq=False)
class _Links:
    """The link controller: the gates of the first controller module, the inputs and the
    outputs."""

    ctx: Context
    handle: int
    inputs: list[_LinkEnd]
    outputs: list[_LinkEnd]
    gates: list[Record]

    @classmethod
    def read(cls, ctx: Context) -> _Links:
        source = ctx.source

        def ends(record_type: RecordType) -> list[_LinkEnd]:
            records = source.of_type(record_type)
            for record in records:
                source.chain(record)
            return [_LinkEnd(record) for record in records]

        handle = ctx.modules_of(VK)[0].handle
        gates = [r for r in source.of_type(RecordType.LOGIC_GATE) if r.parent == handle]
        inputs = ends(RecordType.LOGIC_GATE_INPUT)
        return cls(ctx, handle, inputs, ends(RecordType.LOGIC_GATE_OUTPUT), gates)

    def build(self) -> None:
        self._find_objects(self.inputs, _VK_INPUT_FUNCTION, "Eingang")
        self._find_objects(self.outputs, _VK_OUTPUT_FUNCTION, "Ausgang")
        block = self.ctx.blocks["UserParameterVK"]
        descriptor = self.ctx.descriptor(VK)
        block.add_word(descriptor.module_type)
        block.add_byte(descriptor.byte2)
        block.add_byte(descriptor.byte3)
        for module in self.ctx.modules_of(VK):
            number = 1
            for gate in self.gates:
                if gate.parent == module.handle:
                    block.add(self._gate(gate, module.index, number))
                    number += 1

    def _find_objects(self, ends: list[_LinkEnd], function: int, kind: str) -> None:
        for end in ends:
            found = self._objects_of(end.record.handle)
            if len(found) > 1:
                raise CompilerError(
                    f"Link {kind.lower()} {end.record.handle} has several objects",
                    f"Zu viele Objekte für einen {kind}",
                )
            if found and found[0].function == function:
                end.number = found[0].number
                found[0].value = (
                    (end.record.params[0] - 1) & 0xFFFF
                    if function == _VK_INPUT_FUNCTION
                    else _VK_OUTPUT_VALUE
                )
            if end.number == _UNUSED:
                raise CompilerError(
                    f"Link {kind.lower()} {end.record.handle} has no matching object",
                    f"Kein passendes {kind}sobjekt für {kind} gefunden ",
                )

    def _objects_of(self, handle: int) -> list[ComObject]:
        return [obj for obj in self.ctx.objects if obj.record.parent == handle]

    def _gate(self, gate: Record, index: int, number: int) -> bytes:
        """The gate's 26 bytes; claims the objects and variables of the gate for the module
        ``index``."""
        disable = _UNUSED
        owned = self._objects_of(gate.handle)
        if len(owned) > 1:
            raise CompilerError(
                f"Link gate {gate.handle} has several objects",
                "Zu viele Objekte für eine Verknüpfung",
            )
        if owned:
            owned[0].module_index = index
            if owned[0].function == _VK_DISABLE_FUNCTION:
                disable = owned[0].number
                owned[0].value = _VK_DISABLE_VALUE
        if disable == _UNUSED and gate.params[5] & 0xFF == 1:
            raise CompilerError(
                f"Link gate {gate.handle} has no disable object",
                "Kein passendes Sperrobjekt für Verknuepfung gefunden ",
            )
        inputs = [end for end in self.inputs if end.record.parent == gate.handle]
        mask = 0
        for slot, end in enumerate(inputs):
            if slot >= _VK_INPUTS:
                raise CompilerError(
                    f"Link gate {gate.handle} has more than {_VK_INPUTS} inputs",
                    "Zu viele Eingänge für Verknüpfung gefunden",
                )
            mask |= end.inverted << slot
            self._claim(end, index, number)
        if not inputs:
            raise CompilerError(
                f"Link gate {gate.handle} has no input",
                "Keinen Eingang für Verknüpfung gefunden",
            )
        output: _LinkEnd | None = None
        output_inverted = 0
        for end in self.outputs:
            if end.record.parent == gate.handle:
                output, output_inverted = end, end.inverted
                self._claim(end, index, number)
        if output is None:
            raise CompilerError(
                f"Link gate {gate.handle} has no output",
                "Keinen Ausgang für Verknüpfung gefunden",
            )
        variables = [v for v in self.ctx.variables if v.record.parent == self.handle]
        if len(variables) > _VK_VARIABLES:
            raise CompilerError(
                f"The link controller has more than {_VK_VARIABLES} variables",
                "Zu viele Variablen für Verknüpfung",
            )
        for variable in variables:
            if variable.kind >> 8 == number:
                variable.module_index = index
        kind = gate.params[4] & 0xFF
        if kind not in _VK_GATE_KINDS:
            raise CompilerError(
                f"Link gate {gate.handle} has the unknown kind {kind}",
                "Dieses enum 'TEnumArtDerVerknuepfung' wird nicht unterstuetzt!",
            )
        send_on = gate.params[8] & 0xFF
        if send_on not in _VK_SEND_ON:
            raise CompilerError(
                f"Link gate {gate.handle} has the unknown sending mode {send_on}",
                "Dieses enum 'TEnumSendenBei' wird nicht unterstuetzt!",
            )
        slots = [end.number for end in inputs] + [_UNUSED] * (_VK_INPUTS - len(inputs))
        words = (*slots, output.number, disable, _UNUSED)
        head = bytes(
            (
                _VK_GATE_KINDS[kind] | len(inputs) << 4,
                mask,
                _VK_SEND_ON[send_on] | output_inverted << 1,
                0,
            )
        )
        return head + b"".join(w.to_bytes(2, "little") for w in words)

    def _claim(self, end: _LinkEnd, index: int, number: int) -> None:
        for obj in self._objects_of(end.record.handle):
            obj.module_index = index
            obj.value = (obj.value + (number << 8)) & 0xFFFF
