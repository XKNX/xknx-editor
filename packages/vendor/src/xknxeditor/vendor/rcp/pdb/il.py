"""Bounded decoding of CLI method bodies and instructions."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .model import Instruction, PdbError

MAX_METHOD_BYTES = 1 << 20
MAX_INSTRUCTIONS = 100_000

# Operand encodings: none, signed/unsigned integer, floating point, token, branch, switch.
_OPS: dict[int, tuple[str, str]] = {}


def _group(start: int, names: str, operand: str = "") -> None:
    for code, name in enumerate(names.split(), start):
        if name != "-":
            _OPS[code] = (name, operand)


_group(
    0x00,
    "nop break ldarg.0 ldarg.1 ldarg.2 ldarg.3 ldloc.0 ldloc.1 ldloc.2 ldloc.3 stloc.0 stloc.1 stloc.2 stloc.3",
)
_group(0x0E, "ldarg.s ldarga.s starg.s ldloc.s ldloca.s stloc.s", "B")
_group(
    0x14,
    "ldnull ldc.i4.m1 ldc.i4.0 ldc.i4.1 ldc.i4.2 ldc.i4.3 ldc.i4.4 ldc.i4.5 ldc.i4.6 ldc.i4.7 ldc.i4.8",
)
_OPS.update(
    {
        0x1F: ("ldc.i4.s", "b"),
        0x20: ("ldc.i4", "i"),
        0x21: ("ldc.i8", "q"),
        0x22: ("ldc.r4", "f"),
        0x23: ("ldc.r8", "d"),
    }
)
_group(0x25, "dup pop")
_group(0x27, "jmp call calli", "I")
_group(0x2A, "ret")
_BRANCHES = "br brfalse brtrue beq bge bgt ble blt bne.un bge.un bgt.un ble.un blt.un"
_group(0x2B, " ".join(n + ".s" for n in _BRANCHES.split()), "branch8")
_group(0x38, _BRANCHES, "branch32")
_OPS[0x45] = ("switch", "switch")
_group(
    0x46,
    "ldind.i1 ldind.u1 ldind.i2 ldind.u2 ldind.i4 ldind.u4 ldind.i8 ldind.i ldind.r4 ldind.r8 ldind.ref stind.ref stind.i1 stind.i2 stind.i4 stind.i8 stind.r4 stind.r8 add sub mul div div.un rem rem.un and or xor shl shr shr.un neg not conv.i1 conv.i2 conv.i4 conv.i8 conv.r4 conv.r8 conv.u4 conv.u8",
)
_group(0x6F, "callvirt cpobj ldobj ldstr newobj castclass isinst", "I")
_group(0x76, "conv.r.un")
_group(0x79, "unbox", "I")
_group(0x7A, "throw")
_group(0x7B, "ldfld ldflda stfld ldsfld ldsflda stsfld stobj", "I")
_group(
    0x82,
    "conv.ovf.i1.un conv.ovf.i2.un conv.ovf.i4.un conv.ovf.i8.un conv.ovf.u1.un conv.ovf.u2.un conv.ovf.u4.un conv.ovf.u8.un conv.ovf.i.un conv.ovf.u.un",
)
_group(0x8C, "box newarr", "I")
_group(0x8E, "ldlen")
_group(0x8F, "ldelema", "I")
_group(
    0x90,
    "ldelem.i1 ldelem.u1 ldelem.i2 ldelem.u2 ldelem.i4 ldelem.u4 ldelem.i8 ldelem.i ldelem.r4 ldelem.r8 ldelem.ref stelem.i stelem.i1 stelem.i2 stelem.i4 stelem.i8 stelem.r4 stelem.r8 stelem.ref",
)
_group(0xA3, "ldelem stelem unbox.any", "I")
_group(
    0xB3,
    "conv.ovf.i1 conv.ovf.u1 conv.ovf.i2 conv.ovf.u2 conv.ovf.i4 conv.ovf.u4 conv.ovf.i8 conv.ovf.u8",
)
_group(0xC2, "refanyval", "I")
_group(0xC3, "ckfinite")
_group(0xC6, "mkrefany", "I")
_group(0xD0, "ldtoken", "I")
_group(
    0xD1,
    "conv.u2 conv.u1 conv.i conv.ovf.i conv.ovf.u add.ovf add.ovf.un mul.ovf mul.ovf.un sub.ovf sub.ovf.un endfinally",
)
_OPS.update({0xDD: ("leave", "branch32"), 0xDE: ("leave.s", "branch8")})
_group(0xDF, "stind.i conv.u")
_group(0xFE00, "arglist ceq cgt cgt.un clt clt.un")
_group(0xFE06, "ldftn ldvirtftn", "I")
_group(0xFE09, "ldarg ldarga starg ldloc ldloca stloc", "H")
_group(0xFE0F, "localloc")
_group(0xFE11, "endfilter")
_group(0xFE12, "unaligned.", "B")
_group(0xFE13, "volatile. tail.")
_group(0xFE15, "initobj constrained.", "I")
_group(0xFE17, "cpblk initblk")
_group(0xFE19, "no.", "B")
_group(0xFE1A, "rethrow")
_group(0xFE1C, "sizeof", "I")
_group(0xFE1D, "refanytype readonly.")


class IlError(PdbError):
    def __init__(self, offset: int, construct: str) -> None:
        super().__init__(f"IL_{offset:04x}: {construct}")
        self.offset = offset
        self.construct = construct


def decode_il(code: bytes) -> tuple[Instruction, ...]:
    if len(code) > MAX_METHOD_BYTES:
        raise IlError(0, "method size limit exceeded")
    result: list[Instruction] = []
    pos = 0
    while pos < len(code):
        start = pos
        opcode = code[pos]
        pos += 1
        if opcode == 0xFE:
            if pos == len(code):
                raise IlError(start, "truncated opcode")
            opcode = 0xFE00 | code[pos]
            pos += 1
        if opcode not in _OPS:
            raise IlError(start, f"unknown opcode 0x{opcode:04x}")
        name, form = _OPS[opcode]
        operand: int | float | tuple[int, ...] | None = None
        try:
            if form == "switch":
                count = struct.unpack_from("<I", code, pos)[0]
                pos += 4
                if count > MAX_INSTRUCTIONS or count > (len(code) - pos) // 4:
                    raise IlError(start, "invalid switch target count")
                end = pos + count * 4
                operand = tuple(
                    end + struct.unpack_from("<i", code, pos + i * 4)[0]
                    for i in range(count)
                )
                pos = end
            elif form:
                fmt = "b" if form == "branch8" else "i" if form == "branch32" else form
                number: int | float = struct.unpack_from("<" + fmt, code, pos)[0]
                operand = number
                pos += struct.calcsize(fmt)
                if form.startswith("branch"):
                    operand = pos + int(number)
        except struct.error as exc:
            raise IlError(start, f"truncated {name} operand") from exc
        result.append(Instruction(start, name, operand))
        if len(result) > MAX_INSTRUCTIONS:
            raise IlError(start, "instruction count limit exceeded")
    boundaries = {i.offset for i in result}
    for ins in result:
        targets = (
            ins.operand
            if isinstance(ins.operand, tuple)
            else (ins.operand,)
            if ins.opcode.removesuffix(".s") in {*_BRANCHES.split(), "leave"}
            else ()
        )
        if any(target not in boundaries for target in targets):
            raise IlError(ins.offset, "branch target is not an instruction boundary")
    return tuple(result)


@dataclass(frozen=True, slots=True)
class ExceptionRegion:
    flags: int
    try_start: int
    try_length: int
    handler_start: int
    handler_length: int
    catch_type: int


@dataclass(frozen=True, slots=True)
class MethodBody:
    code: bytes
    max_stack: int
    local_signature: int
    has_sections: bool
    regions: tuple[ExceptionRegion, ...] = ()


def read_exception_section(data: bytes, code_size: int) -> tuple[ExceptionRegion, ...]:
    if len(data) < 4 or data[0] & 0x3F != 1:
        raise IlError(0, "unsupported method section")
    fat = bool(data[0] & 0x40)
    size = int.from_bytes(data[1:4], "little") if fat else data[1]
    stride = 24 if fat else 12
    if size != len(data) or size < 4 or (size - 4) % stride or size > 65536:
        raise IlError(0, "invalid exception section size")
    regions: list[ExceptionRegion] = []
    for offset in range(4, size, stride):
        fields = struct.unpack_from("<6I" if fat else "<HHBHBI", data, offset)
        region = ExceptionRegion(*fields)
        if (
            not 0 < region.try_length <= code_size - region.try_start
            or not 0 < region.handler_length <= code_size - region.handler_start
        ):
            raise IlError(0, "exception region outside method")
        regions.append(region)
    return tuple(regions)


def read_body(data: bytes) -> MethodBody:
    if not data:
        raise IlError(0, "missing method header")
    if data[0] & 3 == 2:
        size = data[0] >> 2
        offset, stack, signature, sections = 1, 8, 0, False
    elif data[0] & 3 == 3:
        if len(data) < 12:
            raise IlError(0, "truncated fat header")
        flags, stack, size, signature = struct.unpack_from("<HHII", data)
        offset = (flags >> 12) * 4
        sections = bool(flags & 8)
        if offset < 12 or offset > len(data):
            raise IlError(0, "invalid fat header size")
    else:
        raise IlError(0, "invalid method header")
    if size > MAX_METHOD_BYTES or offset + size > len(data):
        raise IlError(0, "invalid method body size")
    return MethodBody(data[offset : offset + size], stack, signature, sections)
