"""Symbolically interpret a bounded subset of generated product definitions."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from .il import ExceptionRegion, IlError, decode_il
from .metadata import Member, MethodInfo, TypeInfo
from .model import (
    Case,
    Diagnostic,
    Effect,
    Expression,
    Instruction,
    Method,
    PdbError,
    Value,
)

MAX_STEPS = 50_000
MAX_PATHS = 256
MAX_ARRAY = 4096
MAX_STACK = 256
MAX_DEPTH = 32
_PD = "BJE.pp.ProductData."
_INITIALIZERS = {
    "Product": "Name BCU Reference OrderNo Version Type EibCode Status TopBitMap BottomBitMap PDFFile PDFPage InfoText UIPlugin MinMaskVersion MinMaskRevision IconID DialogID ItemID",
    "Channel": "Name Num DName DNum Visible DisplayOrder ItemID",
    "Application": "Name Reference Version Status Type MinMaskVersion MinMaskRevision Absolute Auto ItemID",
    "Parameter": "Addr AddressAttribute Size Mask Shift Init Type Text Variable DisplayOrder ApplIndex Visible ItemID",
    "ProdObject": "Name Position Ramptr Attrib Visible IsSend IsReceive IsSingleGroup DisplayOrder Type ItemID",
    "Variable_Enum": "Options ItemID",
    "Variable_UnSigned": "Max Min ItemID",
    "Variable_Signed": "Max Min ItemID",
    "Variable_Float": "Max Min ItemID",
    "Variable_String": "Init Length ItemID",
    "Variable_Timer": "Max Min Step Format ItemID",
    "Variable_Bitmap": "ImageList ItemID",
}
_SETTERS = {
    "Parameter": {"StringValue", "FloatValue", "SubType"},
    "Channel": {"AppType"},
    "Timer": {"Factor", "Range"},
}
# Bits an integer element occupies on the evaluation stack; a new array holds zeros.
_ELEMENT_BITS = {
    "System.Boolean": 32,
    "System.Char": 32,
    "System.SByte": 32,
    "System.Byte": 32,
    "System.Int16": 32,
    "System.UInt16": 32,
    "System.Int32": 32,
    "System.UInt32": 32,
    "System.Int64": 64,
    "System.UInt64": 64,
}
_COMPILER_CALLS = {
    "GetTotalParameterSize",
    "CreateStdParameters",
    "CreateRcpCommunicationObjects",
    "CreateStdFunctionTabEntry",
    "ApplyWordParameter",
    "ApplyByteParameter",
    "SetPropertyValue",
    "AllocCommObjTabEntries",
    "AllocParameters",
    "CreateStdCommunicationObjects",
}


class Metadata(Protocol):
    types: dict[str, TypeInfo]

    def member(self, token: int) -> Member: ...
    def type_name(self, token: int) -> str: ...
    def string(self, token: int) -> str: ...
    def field_data(self, token: int, size: int) -> bytes: ...


type _Value = Value | _Object


class _Int(int):
    bits: int

    def __new__(cls, value: int, bits: int = 32) -> _Int:
        result = super().__new__(cls, value)
        result.bits = bits
        return result

    def __deepcopy__(self, memo: dict[int, object]) -> _Int:
        return self


@dataclass(slots=True)
class _Object:
    type_name: str
    fields: dict[str, _Value] = field(default_factory=dict[str, _Value])
    items: list[_Value] = field(default_factory=list[_Value])
    pairs: list[tuple[_Value, _Value]] = field(
        default_factory=list[tuple[_Value, _Value]]
    )


def _freeze(value: _Value, depth: int = 0, budget: list[int] | None = None) -> Value:
    if budget is None:
        budget = [65536]
    budget[0] -= 1
    if budget[0] < 0:
        raise PdbError("Value size limit exceeded")
    if depth > MAX_DEPTH:
        raise PdbError("Value nesting limit exceeded")
    if isinstance(value, _Int):
        return int(value)
    if isinstance(value, _Object):
        if value.type_name.endswith("[]"):
            return tuple(_freeze(v, depth + 1, budget) for v in value.items)
        if value.type_name in ("options", "references"):
            return tuple(
                (_freeze(k, depth + 1, budget), _freeze(v, depth + 1, budget))
                for k, v in value.pairs
            )
        return Expression(
            "instance",
            (
                value.type_name,
                tuple(
                    (k, _freeze(v, depth + 1, budget)) for k, v in value.fields.items()
                ),
            ),
        )
    return value


def instance_fields(value: Value) -> dict[str, Value] | None:
    if (
        not isinstance(value, Expression)
        or value.operation != "instance"
        or len(value.arguments) != 2
    ):
        return None
    pairs = value.arguments[1]
    if not isinstance(pairs, tuple):
        return None
    result: dict[str, Value] = {}
    for pair in pairs:
        if (
            not isinstance(pair, tuple)
            or len(pair) != 2
            or not isinstance(pair[0], str)
        ):
            return None
        result[pair[0]] = pair[1]
    return result


def _sized(value: Value, kind: str) -> _Value:
    """Give a stored integer the width of its declared type back."""
    return _Int(value, 64) if type(value) is int and kind in ("i8", "u8") else value


def _integer(value: _Value) -> int:
    if not isinstance(value, int):
        raise PdbError("Expected a constant integer")
    return value


def _expr(op: str, *args: _Value) -> Expression:
    return Expression(op, tuple(_freeze(a) for a in args))


def _substitute(value: Value, arguments: tuple[Value, ...]) -> Value:
    if isinstance(value, Expression):
        if value.operation == "argument":
            index = _integer(value.arguments[0])
            if not 0 <= index < len(arguments):
                raise PdbError("Invalid helper argument")
            return arguments[index]
        return Expression(
            value.operation, tuple(_substitute(v, arguments) for v in value.arguments)
        )
    if isinstance(value, tuple):
        return tuple(_substitute(v, arguments) for v in value)
    return value


@dataclass(slots=True)
class _State:
    pc: int = 0
    stack: list[_Value] = field(default_factory=list[_Value])
    locals: dict[int, _Value] = field(default_factory=dict[int, _Value])
    guards: tuple[Value, ...] = ()
    effects: list[Effect] = field(default_factory=list[Effect])

    def pop(self) -> _Value:
        if not self.stack:
            raise PdbError("Evaluation stack underflow")
        return self.stack.pop()


class Interpreter:
    def __init__(self, metadata: Metadata) -> None:
        self.metadata = metadata
        self.static_fields: dict[str, Value] = {}
        self.constructors: dict[str, dict[str, Value]] = {}
        self.helpers: dict[Member, Case] = {}
        # Built-in symbols of bitmap variables: (stored index, resource name) in list order.
        self.image_lists: dict[str, tuple[tuple[int, str], ...]] = {}
        self._allocated_cells = 0

    def interpret(
        self,
        info: MethodInfo,
        code: bytes,
        *,
        has_sections: bool = False,
        regions: tuple[ExceptionRegion, ...] = (),
    ) -> Method:
        diagnostics: list[Diagnostic] = []
        self._allocated_cells = 0

        def issue(offset: int, construct: str) -> None:
            diagnostic = Diagnostic(
                info.member.owner, info.member.name, offset, construct
            )
            if diagnostic not in diagnostics:
                diagnostics.append(diagnostic)

        try:
            instructions = decode_il(code)
        except IlError as exc:
            issue(exc.offset, exc.construct)
            return Method(info.member.name, info.token, (), tuple(diagnostics))
        registration = has_sections and self._registration_region(instructions, regions)
        if has_sections and not registration:
            issue(0, "exception handling sections")
        offsets = {i.offset: index for index, i in enumerate(instructions)}
        merge_paths = info.member.name in {
            "CanCreate",
            "get_Type",
            "get_Visible",
        } and not any(
            i.opcode in {"newobj", "newarr", "stfld", "stsfld"} for i in instructions
        )
        block_starts = {
            offsets[i.operand]
            for i in instructions
            if i.opcode.startswith(("br", "beq", "bne", "bge", "bgt", "ble", "blt"))
            and isinstance(i.operand, int)
        }
        # Scan the entire body, including paths that cannot be symbolically followed.
        for ins in instructions:
            if not self._known_opcode(ins.opcode) and not (
                registration and ins.opcode.removesuffix(".s") == "leave"
            ):
                issue(ins.offset, "opcode " + ins.opcode)
            if ins.opcode in ("call", "callvirt", "newobj"):
                try:
                    member = self.metadata.member(_integer(ins.operand))
                    if not self._known_call(member, ins.opcode):
                        issue(ins.offset, "call " + member.full_name)
                except PdbError as exc:
                    issue(ins.offset, str(exc))
        pending = [_State()]
        cases: list[Case] = []
        steps = 0
        while pending:
            if merge_paths:
                pending.sort(key=lambda s: s.pc, reverse=True)
            state = pending.pop()
            try:
                if merge_paths:
                    for other in pending[:]:
                        if (
                            other.pc == state.pc
                            and other.stack == state.stack
                            and other.locals == state.locals
                            and not other.effects
                            and not state.effects
                        ):
                            state.guards = (
                                _expr(
                                    "or",
                                    _expr("all", *state.guards),
                                    _expr("all", *other.guards),
                                ),
                            )
                            pending.remove(other)
                while state.pc < len(instructions):
                    ins = instructions[state.pc]
                    steps += 1
                    if steps > MAX_STEPS or len(cases) + len(pending) > MAX_PATHS:
                        raise PdbError("Symbolic interpretation budget exceeded")
                    if len(state.stack) > MAX_STACK:
                        raise PdbError("Evaluation stack limit exceeded")
                    state.pc += 1
                    op = ins.opcode.removesuffix(".s")
                    if op == "leave" and registration:
                        state.stack.clear()
                        state.pc = offsets[_integer(ins.operand)]
                        continue
                    if op == "ret":
                        value = (
                            state.pop()
                            if info.member.signature.result != "void"
                            else None
                        )
                        if state.stack:
                            raise PdbError("Nonempty evaluation stack at return")
                        cases.append(
                            Case(state.guards, _freeze(value), tuple(state.effects))
                        )
                        break
                    if op in (
                        "br",
                        "brfalse",
                        "brtrue",
                        "beq",
                        "bne.un",
                        "bge",
                        "bgt",
                        "ble",
                        "blt",
                        "bge.un",
                        "bgt.un",
                        "ble.un",
                        "blt.un",
                    ):
                        target = offsets[_integer(ins.operand)]
                        if target < state.pc:
                            raise PdbError("backward branch")
                        if op == "br":
                            state.pc = target
                            if merge_paths:
                                pending.append(state)
                                break
                            continue
                        if op in ("brtrue", "brfalse"):
                            predicate = _expr("truth", state.pop())
                            if op == "brfalse":
                                predicate = _expr("not", predicate)
                        else:
                            right, left = state.pop(), state.pop()
                            predicate = _expr(op, left, right)
                        if not merge_paths:
                            for value in [*state.stack, *state.locals.values()]:
                                _freeze(value)
                        alternative = (
                            _State(
                                state.pc,
                                list(state.stack),
                                dict(state.locals),
                                state.guards,
                                list(state.effects),
                            )
                            if merge_paths
                            else copy.deepcopy(state)
                        )
                        alternative.pc = target
                        alternative.guards += (predicate,)
                        pending.append(alternative)
                        state.guards += (_expr("not", predicate),)
                        if merge_paths:
                            pending.append(state)
                            break
                        continue
                    self._step(ins, state, info)
                    if op == "throw":
                        if state.stack:
                            raise PdbError("Nonempty evaluation stack at throw")
                        cases.append(Case(state.guards, None, tuple(state.effects)))
                        break
                    if merge_paths and state.pc in block_starts:
                        pending.append(state)
                        break
                else:
                    raise PdbError("Method falls through without return")
            except (PdbError, KeyError, IndexError, ValueError, OverflowError) as exc:
                issue(
                    instructions[max(0, state.pc - 1)].offset if instructions else 0,
                    str(exc),
                )
                if steps > MAX_STEPS:
                    break
        return Method(
            info.member.name,
            info.token,
            tuple(cases),
            tuple(diagnostics),
            info.member.signature.parameters,
            info.member.signature.result,
            info.member.signature.instance,
        )

    def _registration_region(
        self,
        instructions: tuple[Instruction, ...],
        regions: tuple[ExceptionRegion, ...],
    ) -> bool:
        if len(regions) != 1:
            return False
        region = regions[0]
        try:
            if (
                region.flags != 0
                or self.metadata.type_name(region.catch_type) != "System.Exception"
            ):
                return False
            body = tuple(
                i
                for i in instructions
                if region.try_start <= i.offset < region.try_start + region.try_length
            )
            handler = tuple(
                i
                for i in instructions
                if region.handler_start
                <= i.offset
                < region.handler_start + region.handler_length
            )
            if (
                not body
                or len(handler) != 2
                or handler[0].opcode != "pop"
                or handler[1].opcode.removesuffix(".s") != "leave"
                or body[-1].opcode.removesuffix(".s") != "leave"
                or handler[1].operand != body[-1].operand
                or handler[1].operand != region.handler_start + region.handler_length
                or region.try_start + region.try_length != region.handler_start
                or body[0].offset != region.try_start
            ):
                return False
            allowed_calls = {
                _PD + "SuperGlobalParameterList::get_Instance",
                _PD + "SuperGlobalParameterList::Add",
                _PD + "Parameter::get_Init",
                _PD + "Parameter::get_SubType",
                "System.Type::GetTypeFromHandle",
            }
            calls: list[str] = []
            for instruction in body[:-1]:
                if instruction.opcode in ("call", "callvirt"):
                    name = self.metadata.member(_integer(instruction.operand)).full_name
                    if name not in allowed_calls:
                        return False
                    calls.append(name)
                elif not (
                    instruction.opcode.startswith("ldloc")
                    and not instruction.opcode.startswith("ldloca")
                ) and instruction.opcode not in {"ldtoken", "box"}:
                    return False
            if calls.count(_PD + "SuperGlobalParameterList::Add") != 1:
                return False
            for instruction in instructions:
                if instruction.opcode.startswith(
                    ("br", "beq", "bne", "bge", "bgt", "ble", "blt", "switch")
                ):
                    return False
                if instruction.opcode.removesuffix(
                    ".s"
                ) == "leave" and instruction not in (body[-1], handler[-1]):
                    return False
            return True
        except (PdbError, IndexError, TypeError):
            return False

    def _known_call(self, member: Member, opcode: str) -> bool:
        owner, name = member.owner, member.name
        short = owner.removeprefix(_PD)
        if member in self.helpers:
            return True
        if (
            owner in self.metadata.types
            and name == ".ctor"
            and not member.signature.parameters
        ):
            return True
        if short in _INITIALIZERS or short == "Timer":
            if name == ".ctor" or (name == "Initialize" and short in _INITIALIZERS):
                return True
            if name.startswith("set_") and name[4:] in _SETTERS.get(short, set()):
                return True
            if (short, name) in {
                ("ProdObject", "InitializeRCPFlags"),
                ("Application", "get_Referenced"),
            }:
                return True
        if short == "ParameterValueList" and name in {
            "get_List",
            "get_GlobalList",
            "get_Item",
        }:
            return True
        if short == "Referenced" and name == "set_Item":
            return True
        if short == "CreateImageContext" and name in _COMPILER_CALLS:
            return True
        if short == "Element" and name == "get_ItemID":
            return True
        if short == "Variable_Bitmap" and name == "get_ImageList":
            return True
        if short == "Parameter" and name in {"get_Init", "get_SubType"}:
            return True
        if short == "SuperGlobalParameterList" and name in {
            "get_Instance",
            "get_Item",
            "RegisterUseOfSuperGlobalParameter",
            "Add",
        }:
            return True
        return (owner, name) in {
            ("System.Guid", ".ctor"),
            ("System.Object", ".ctor"),
            ("BJE.pp.PDBEnums.OptionStruct", ".ctor"),
            ("BJE.pp.PDBEnums.OptionStruct", "set_Item"),
            ("BJE.RCP.ProductDatabase.ResourceFactory", "get_RManager"),
            ("System.Resources.ResourceManager", "GetString"),
            ("System.InvalidOperationException", ".ctor"),
            ("System.Collections.Hashtable", ".ctor"),
            ("System.Collections.Hashtable", "Contains"),
            ("System.Collections.Hashtable", "Add"),
            ("System.Runtime.CompilerServices.RuntimeHelpers", "InitializeArray"),
            ("System.Type", "GetTypeFromHandle"),
            ("System.Convert", "ToInt64"),
        } and opcode in {"newobj", "call", "callvirt"}

    @staticmethod
    def _known_opcode(opcode: str) -> bool:
        return opcode.startswith(
            ("ldc.", "ldloc", "stloc", "ldarg", "ldelem", "stelem", "conv.")
        ) or opcode.removesuffix(".s") in {
            "nop",
            "ldnull",
            "ldstr",
            "dup",
            "pop",
            "ret",
            "call",
            "callvirt",
            "newobj",
            "newarr",
            "ldfld",
            "ldflda",
            "ldsfld",
            "ldsflda",
            "stfld",
            "stsfld",
            "box",
            "isinst",
            "castclass",
            "unbox.any",
            "ldtoken",
            "throw",
            "add",
            "sub",
            "and",
            "or",
            "xor",
            "shr.un",
            "shl",
            "ceq",
            "cgt",
            "clt",
            "cgt.un",
            "clt.un",
            "br",
            "brtrue",
            "brfalse",
            "beq",
            "bne.un",
            "bge",
            "bgt",
            "ble",
            "blt",
            "bge.un",
            "bgt.un",
            "ble.un",
            "blt.un",
        }

    def _step(self, ins: Instruction, state: _State, info: MethodInfo) -> None:
        op, operand = ins.opcode, ins.operand
        stack = state.stack
        if op == "nop":
            return
        if op == "ldnull":
            stack.append(None)
        elif op == "ldstr":
            stack.append(self.metadata.string(_integer(operand)))
        elif op.startswith("ldc."):
            if op == "ldc.i4.m1":
                stack.append(_Int(-1))
            elif op.startswith("ldc.i4.") and op[-1].isdigit():
                stack.append(_Int(int(op[-1])))
            elif isinstance(operand, (int, float)):
                stack.append(
                    _Int(operand, 64 if op == "ldc.i8" else 32)
                    if isinstance(operand, int)
                    else operand
                )
            else:
                raise PdbError("Invalid numeric constant")
        elif op == "dup":
            value = state.pop()
            stack.extend((value, value))
        elif op == "pop":
            state.pop()
        elif op.startswith(("ldloc", "stloc")):
            index = int(op[-1]) if op[-1].isdigit() else _integer(operand)
            if index >= 4096:
                raise PdbError("Local index limit exceeded")
            if op.startswith("stloc"):
                state.locals[index] = state.pop()
            elif op.startswith("ldloca"):
                stack.append(_expr("local-address", index))
            else:
                if index not in state.locals:
                    raise PdbError(f"Read of uninitialized local {index}")
                stack.append(state.locals[index])
        elif op.startswith("ldarg"):
            index = int(op[-1]) if op[-1].isdigit() else _integer(operand)
            if index >= len(info.member.signature.parameters) + int(
                info.member.signature.instance
            ):
                raise PdbError(f"Invalid argument index {index}")
            stack.append(
                _expr(
                    "argument-address" if op.startswith("ldarga") else "argument", index
                )
            )
        elif op in ("call", "callvirt", "newobj"):
            self._call(ins, state)
        elif op == "newarr":
            count = _integer(state.pop())
            self._allocated_cells += count
            if not 0 <= count <= MAX_ARRAY:
                raise PdbError("Array size limit exceeded")
            if self._allocated_cells > 65536:
                raise PdbError("Total array allocation limit exceeded")
            name = self.metadata.type_name(_integer(operand))
            empty: _Value = None
            if name in _ELEMENT_BITS:
                empty = _Int(0, _ELEMENT_BITS[name])
            elif name in ("System.Single", "System.Double"):
                empty = 0.0
            stack.append(_Object(name + "[]", items=[empty] * count))
        elif op.startswith("stelem"):
            value, index, array = state.pop(), _integer(state.pop()), state.pop()
            if not isinstance(array, _Object) or not 0 <= index < len(array.items):
                raise PdbError("Invalid array store")
            array.items[index] = value
        elif op.startswith("ldelem"):
            index, array = state.pop(), state.pop()
            if isinstance(array, _Object):
                idx = _integer(index)
                if not 0 <= idx < len(array.items):
                    raise PdbError("Invalid array load")
                stack.append(array.items[idx])
            else:
                stack.append(
                    _expr(
                        "element-address" if op == "ldelema" else "element",
                        array,
                        index,
                    )
                )
        elif op in ("ldfld", "ldflda", "ldsfld", "ldsflda", "stfld", "stsfld"):
            member = self.metadata.member(_integer(operand))
            if op.startswith("st"):
                value = state.pop()
                target = None if op == "stsfld" else state.pop()
                if isinstance(target, _Object):
                    target.fields[member.name] = value
                state.effects.append(
                    Effect(
                        ins.offset,
                        "store",
                        member.full_name,
                        (_freeze(target), _freeze(value)),
                    )
                )
            elif op.startswith("lds") and member.full_name in self.static_fields:
                stack.append(
                    _sized(
                        self.static_fields[member.full_name], member.signature.result
                    )
                )
            elif op.startswith("lds"):
                raise PdbError("unresolved static field " + member.full_name)
            else:
                target = None if op.startswith("lds") else state.pop()
                if isinstance(target, _Object) and member.name in target.fields:
                    stack.append(target.fields[member.name])
                else:
                    stack.append(
                        _expr(
                            "field-address" if op.endswith("a") else "field",
                            member.full_name,
                            target,
                        )
                    )
        elif op.startswith("conv."):
            value = state.pop()
            if isinstance(value, int) and op in {
                "conv.u1",
                "conv.u2",
                "conv.u4",
                "conv.u8",
                "conv.i1",
                "conv.i2",
                "conv.i4",
                "conv.i8",
            }:
                bits = int(op[-1]) * 8
                source_bits = value.bits if isinstance(value, _Int) else 32
                value &= (1 << source_bits) - 1
                if ".i" in op and value & (1 << (source_bits - 1)):
                    value -= 1 << source_bits
                value &= (1 << bits) - 1
                if ".i" in op and value & (1 << (bits - 1)):
                    value -= 1 << bits
                stack.append(_Int(value, max(32, bits)))
            else:
                stack.append(_expr(op, value))
        elif op in {
            "add",
            "sub",
            "and",
            "or",
            "xor",
            "shr.un",
            "shl",
            "ceq",
            "cgt",
            "clt",
            "cgt.un",
            "clt.un",
        }:
            right, left = state.pop(), state.pop()
            if (
                isinstance(left, int)
                and isinstance(right, int)
                and op in {"and", "or", "xor"}
            ):
                bits = max(
                    left.bits if isinstance(left, _Int) else 32,
                    right.bits if isinstance(right, _Int) else 32,
                )
                number = (
                    left & right
                    if op == "and"
                    else left | right
                    if op == "or"
                    else left ^ right
                )
                number &= (1 << bits) - 1
                if number & (1 << (bits - 1)):
                    number -= 1 << bits
                stack.append(_Int(number, bits))
            else:
                stack.append(_expr(op, left, right))
        elif op == "box":
            stack.append(
                _expr("box", self.metadata.type_name(_integer(operand)), state.pop())
            )
        elif op in {"isinst", "castclass", "unbox.any"}:
            stack.append(
                _expr(op, self.metadata.type_name(_integer(operand)), state.pop())
            )
        elif op == "ldtoken":
            stack.append(_expr("token", _integer(operand)))
        elif op == "throw":
            state.effects.append(
                Effect(ins.offset, "throw", "", (_freeze(state.pop()),))
            )
        else:
            raise PdbError("opcode " + op)

    def _call(self, ins: Instruction, state: _State) -> None:
        member = self.metadata.member(_integer(ins.operand))
        if not self._known_call(member, ins.opcode):
            raise PdbError("call " + member.full_name)
        if ins.opcode == "newobj" and member.name != ".ctor":
            raise PdbError("Object allocation requires a constructor token")
        args = [state.pop() for _ in member.signature.parameters][::-1]
        target = (
            state.pop()
            if member.signature.instance and ins.opcode != "newobj"
            else None
        )
        owner, name = member.owner, member.name
        short = owner.removeprefix(_PD)
        result: _Value = None
        if member in self.helpers:
            inputs = tuple(
                _freeze(a)
                for a in ([target, *args] if member.signature.instance else args)
            )
            case = self.helpers[member]
            result = _sized(_substitute(case.value, inputs), member.signature.result)
            for effect in case.effects:
                state.effects.append(
                    Effect(
                        ins.offset,
                        effect.operation,
                        effect.target,
                        tuple(_substitute(a, inputs) for a in effect.arguments),
                    )
                )
        elif ins.opcode == "newobj":
            if owner == "System.Guid":
                if len(args) != 1 or not isinstance(args[0], str):
                    raise PdbError("Unsupported GUID constructor")
                UUID(args[0])
                result = _expr("guid", args[0])
            elif owner == "BJE.pp.PDBEnums.OptionStruct":
                result = _Object("options")
            elif owner == "System.InvalidOperationException":
                result = _expr("exception", owner, *args)
            elif owner == "System.Collections.Hashtable":
                state.effects.append(Effect(ins.offset, "new", owner, ()))
                result = _expr("result", ins.offset)
            else:
                if owner not in self.constructors:
                    raise PdbError("unresolved constructor " + owner)
                result = _Object(owner, dict(self.constructors[owner]))
                references = result.fields.get("Referenced")
                if isinstance(references, tuple):
                    # The factory may add references to those of the constructor.
                    result.fields["Referenced"] = _Object(
                        "references",
                        pairs=[
                            (r[0], r[1]) for r in references if isinstance(r, tuple)
                        ],
                    )
        elif name == ".ctor":
            state.effects.append(
                Effect(
                    ins.offset,
                    "base-constructor",
                    member.full_name,
                    tuple(_freeze(a) for a in args),
                )
            )
        elif short in _INITIALIZERS and name == "Initialize":
            if not isinstance(target, _Object):
                raise PdbError("Initialize receiver is not a new definition")
            names = _INITIALIZERS[short].split()
            if len(names) != len(args):
                raise PdbError("Unsupported Initialize signature")
            target.fields.update(zip(names, args, strict=True))
            mask = target.fields.get("Mask")
            if short == "Parameter" and isinstance(mask, int) and mask < 0:
                # The mask is an unsigned 64-bit argument; ulong.MaxValue arrives as -1.
                target.fields["Mask"] = mask & ((1 << 64) - 1)
        elif name == "InitializeRCPFlags":
            if not isinstance(target, _Object) or len(args) != 4:
                raise PdbError("Invalid object flag initializer")
            target.fields.update(
                zip(
                    ("Communication", "Read", "Receive", "StateRequest"),
                    args,
                    strict=True,
                )
            )
        elif name.startswith("set_") and name != "set_Item":
            if len(args) != 1:
                raise PdbError("Invalid property setter")
            if isinstance(target, _Object):
                target.fields[name[4:]] = args[0]
            else:
                state.effects.append(
                    Effect(
                        ins.offset, "set", name[4:], (_freeze(target), _freeze(args[0]))
                    )
                )
        elif name == "set_Item":
            if (
                short == "Referenced"
                and not isinstance(target, _Object)
                and len(args) == 2
            ):
                state.effects.append(
                    Effect(
                        ins.offset,
                        "reference",
                        "Referenced",
                        tuple(_freeze(a) for a in [target, *args]),
                    )
                )
            elif not isinstance(target, _Object) or len(args) != 2:
                raise PdbError("Invalid value list entry")
            else:
                target.pairs.append((args[0], args[1]))
        elif name == "get_Referenced":
            result = (
                target.fields.setdefault("Referenced", _Object("references"))
                if isinstance(target, _Object)
                else _expr("references", target)
            )
        elif short == "ParameterValueList":
            if name == "get_Item":
                result = _expr("parameter", target, *args)
            else:
                result = _expr("parameter-list", name[4:], *args)
        elif short == "Variable_Bitmap" and name == "get_ImageList":
            if (
                not isinstance(target, _Object)
                or target.type_name not in self.image_lists
            ):
                raise PdbError("Unresolved bitmap image list")
            result = self.image_lists[target.type_name]
        elif (short == "Element" and name == "get_ItemID") or (
            short == "Parameter" and name in {"get_Init", "get_SubType"}
        ):
            if not isinstance(target, _Object) or name[4:] not in target.fields:
                raise PdbError("Uninitialized element field")
            result = target.fields[name[4:]]
        elif short == "SuperGlobalParameterList":
            if name == "get_Instance" and not args:
                result = _expr("super-global-list")
            elif name == "get_Item" and len(args) == 1:
                result = _expr("super-global", *args)
            elif name == "RegisterUseOfSuperGlobalParameter" and len(args) == 1:
                state.effects.append(
                    Effect(ins.offset, "register-global", "", (_freeze(args[0]),))
                )
            elif name == "Add" and len(args) == 3:
                state.effects.append(
                    Effect(
                        ins.offset, "define-global", "", tuple(_freeze(a) for a in args)
                    )
                )
            else:
                raise PdbError("Unsupported global parameter operation")
        elif owner == "System.Type" and name == "GetTypeFromHandle":
            if (
                len(args) != 1
                or not isinstance(args[0], Expression)
                or args[0].operation != "token"
            ):
                raise PdbError("Unsupported type handle")
            result = _expr(
                "type", self.metadata.type_name(_integer(args[0].arguments[0]))
            )
        elif owner == "System.Convert" and name == "ToInt64":
            if len(args) != 1:
                raise PdbError("Unsupported integer conversion")
            result = _expr("conv.i8", args[0])
        elif name == "get_RManager":
            result = _expr("resource-manager")
        elif name == "GetString":
            if len(args) != 1 or not isinstance(args[0], str):
                raise PdbError("Unsupported resource lookup")
            result = _expr("resource", args[0])
        elif short == "CreateImageContext":
            state.effects.append(
                Effect(
                    ins.offset,
                    "call",
                    member.full_name,
                    tuple(_freeze(a) for a in [target, *args]),
                )
            )
            result = _expr("result", ins.offset)
        elif (
            owner == "System.Runtime.CompilerServices.RuntimeHelpers"
            and name == "InitializeArray"
        ):
            if (
                len(args) != 2
                or not isinstance(args[0], _Object)
                or args[0].type_name != "System.Byte[]"
            ):
                raise PdbError("Unsupported static array initializer")
            token = args[1]
            if not isinstance(token, Expression) or token.operation != "token":
                raise PdbError("Missing static array data token")
            args[0].items[:] = self.metadata.field_data(
                _integer(token.arguments[0]), len(args[0].items)
            )
        elif owner == "System.Collections.Hashtable":
            state.effects.append(
                Effect(
                    ins.offset,
                    "call",
                    member.full_name,
                    tuple(_freeze(a) for a in [target, *args]),
                )
            )
            result = _expr("result", ins.offset)
        else:
            raise PdbError("call " + member.full_name)
        if ins.opcode == "newobj" or member.signature.result != "void":
            state.stack.append(result)
