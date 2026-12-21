"""The data-block linker of the LkExt plug-ins: memory classes, byte blocks, placement and
Motorola S19 / Intel HEX output.

A memory class is an address range; blocks belong to a class and receive bytes. ``link`` places
the blocks of each class from its start address upward in creation order (the address after a
block is rounded up to even) and the ``make_*`` functions write every non-empty block from its
start address, 16 data bytes per record, in block creation order. The pointer slots and
constant pools of the original linker are left out: the compilers that use it never call them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from xknxeditor.vendor.lkext.records import LkExtError

__all__ = [
    "Assembler",
    "AssemblerError",
    "Block",
    "MemoryClass",
]

_RECORD_DATA = 16
_S0 = "S00600004844521B"
_S9 = "S9030000FC"
_INTEL_END = ":00000001FF"


class AssemblerError(LkExtError):
    """The blocks do not fit their memory. ``vendor_text`` is the original message."""

    def __init__(self, message: str, vendor_text: str) -> None:
        super().__init__(message)
        self.vendor_text = vendor_text


@dataclass(eq=False)
class MemoryClass:
    """The address range ``start``..``end`` (inclusive)."""

    name: str
    start: int
    end: int
    used: int = 0

    @property
    def size(self) -> int:
        return self.end - self.start + 1


@dataclass(eq=False)
class Block:
    """Bytes of one memory class. Words and double words are little-endian unless
    ``big_endian``; ``origin`` is the start address ``Assembler.link`` assigned."""

    name: str
    memory_class: MemoryClass
    big_endian: bool = False
    data: bytearray = field(default_factory=bytearray)
    origin: int = 0

    def add(self, data: bytes) -> None:
        """Appends the bytes; the class's capacity counts every byte added to its blocks."""
        if not data:
            return
        self.data += data
        self.memory_class.used += len(data)
        if self.memory_class.used > self.memory_class.size:
            raise AssemblerError(
                f"{self.name} does not fit its memory ({self.memory_class.size} bytes)",
                f"Block: '{self.name}'",
            )

    def add_byte(self, value: int) -> None:
        self.add(bytes((value & 0xFF,)))

    def add_word(self, value: int) -> None:
        self.add((value & 0xFFFF).to_bytes(2, self._order))

    def add_dword(self, value: int) -> None:
        self.add((value & 0xFFFFFFFF).to_bytes(4, self._order))

    def fill(self, value: int, count: int) -> None:
        self.add(bytes((value & 0xFF,)) * count)

    @property
    def _order(self) -> Literal["little", "big"]:
        return "big" if self.big_endian else "little"


class Assembler:
    """The classes and blocks of one target memory."""

    def __init__(self) -> None:
        self.blocks: list[Block] = []

    def new_block(
        self, name: str, memory_class: MemoryClass, *, big_endian: bool = False
    ) -> Block:
        block = Block(name, memory_class, big_endian)
        self.blocks.append(block)
        return block

    def link(self) -> None:
        """Places the blocks: the classes in the order of their first block, each from its
        start address, its blocks in creation order with the address after a block rounded up
        to even. The end of a class is not checked (only the bytes added are)."""
        address: dict[int, int] = {}
        for block in self.blocks:
            key = id(block.memory_class)
            block.origin = address.get(key, block.memory_class.start)
            end = block.origin + len(block.data)
            address[key] = end + (end & 1)

    def make_s19(self) -> tuple[str, ...]:
        """S0 ``HDR``, S1 records with 16-bit addresses, S9 with address 0."""
        lines = [_S0]
        for block in self.blocks:
            if block.origin > 0xFFFF:
                raise _range_error(block, "MakeS19: BlockLauf->dwOrg > 0xFFFF")
            if block.origin + len(block.data) > 0xFFFF:
                raise _range_error(
                    block, "MakeS19: BlockLauf->dwOrg + BlockLauf->dwSize > 0xFFFF"
                )
            for address, chunk in _chunks(block):
                lines.append(_s_record(address, chunk))
        lines.append(_S9)
        return tuple(lines)

    def make_intel_hex(self) -> tuple[str, ...]:
        """Data records with 16-bit offsets, an extended segment address record (type 02)
        before the first chunk outside the current 64 KiB segment, and the end record."""
        lines: list[str] = []
        segment = 0
        for block in self.blocks:
            if block.origin > 0xFFFFF:
                raise _range_error(block, "MakeIntelHex: BlockLauf->dwOrg > 0xFFFFF")
            if block.origin + len(block.data) > 0xFFFFF:
                raise _range_error(
                    block,
                    "MakeIntelHex: BlockLauf->dwOrg + BlockLauf->dwSize > 0xFFFFF",
                )
            for address, chunk in _chunks(block):
                if (address - segment) & 0xFFFFFFFF > 0xFFFF:
                    segment = address & 0xFFFF0000
                    lines.append(_intel_record(2, 0, (segment >> 4).to_bytes(2, "big")))
                lines.append(_intel_record(0, address - segment, chunk))
        lines.append(_INTEL_END)
        return tuple(lines)


def _chunks(block: Block) -> list[tuple[int, bytes]]:
    return [
        (block.origin + offset, bytes(block.data[offset : offset + _RECORD_DATA]))
        for offset in range(0, len(block.data), _RECORD_DATA)
    ]


def _s_record(address: int, data: bytes) -> str:
    raw = bytes((len(data) + 3, address >> 8 & 0xFF, address & 0xFF)) + data
    return "S1" + (raw + bytes((0xFF - sum(raw) & 0xFF,))).hex().upper()


def _intel_record(kind: int, address: int, data: bytes) -> str:
    raw = bytes((len(data), address >> 8 & 0xFF, address & 0xFF, kind)) + data
    return ":" + (raw + bytes((-sum(raw) & 0xFF,))).hex().upper()


def _range_error(block: Block, vendor_text: str) -> AssemblerError:
    return AssemblerError(
        f"{block.name} at 0x{block.origin:X} is outside the output's address range",
        vendor_text,
    )
