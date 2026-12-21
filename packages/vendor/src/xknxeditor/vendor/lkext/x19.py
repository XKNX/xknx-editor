"""The compiler output of the plug-in (``.x19``): tagged blocks of text lines.

The file starts with the device tree, lists such as ``<ListeDevice>`` or ``<Device0BcuEeprom>``,
each followed by an empty line. A memory list holds a commented header, one ``Data:`` line with
the memory's geometry and the names of the sections that fill it. The sections follow, each
``<Name>`` with its S19 or Intel HEX records (or a raw vendor file) and ``</Name>``.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from xknxeditor.vendor.lkext.records import LkExtError

__all__ = [
    "Block",
    "CompilerOutput",
    "Memory",
    "parse_hex",
    "read_x19",
    "write_x19",
]

_EOL = b"\r\n"
_DATA = "Data:"


@dataclass(frozen=True, slots=True)
class Block:
    """``<tag>`` with its lines; ``blank`` is the empty line that follows a list."""

    tag: str
    lines: tuple[str, ...]
    blank: bool = False


@dataclass(frozen=True, slots=True)
class Memory:
    """A memory of a device (``Device0ApplicationFlash``, ...) and the sections filling it."""

    name: str
    start: int
    end: int
    offset: int
    e_init: int
    b_init: int
    pages_per_cluster: int
    page_size: int
    sections: tuple[str, ...]

    @property
    def device(self) -> int:
        return int(self.name[len("Device")])


@dataclass(frozen=True, slots=True)
class CompilerOutput:
    blocks: tuple[Block, ...]

    def block(self, tag: str) -> Block | None:
        return next((b for b in self.blocks if b.tag == tag), None)

    def section(self, tag: str) -> tuple[str, ...]:
        """The lines of section ``tag``; empty when it is missing."""
        block = self.block(tag)
        return block.lines if block is not None else ()

    def memories(self) -> Iterator[Memory]:
        for block in self.blocks:
            data = [line for line in block.lines if line.startswith(_DATA)]
            if not data:
                continue
            values = data[0][len(_DATA) :].split()
            if len(values) != 7:
                raise LkExtError(f"Malformed data line in {block.tag}")
            try:
                start, end, offset, e_init, b_init, pages, size = (
                    int(v, 16) for v in values
                )
            except ValueError as exc:
                raise LkExtError(f"Malformed data line in {block.tag}") from exc
            sections = tuple(
                line
                for line in block.lines
                if line and not line.startswith(("#", _DATA))
            )
            yield Memory(
                block.tag, start, end, offset, e_init, b_init, pages, size, sections
            )

    def data(self, memory: Memory) -> dict[int, int]:
        """The bytes the sections of ``memory`` define, by address."""
        result: dict[int, int] = {}
        for tag in memory.sections:
            result.update(parse_hex(self.section(tag)))
        return result


def read_x19(data: bytes) -> CompilerOutput:
    lines = data.decode("cp1252").split("\r\n")
    if lines and lines[-1] == "":
        lines.pop()
    blocks: list[Block] = []
    index = 0
    while index < len(lines):
        start = lines[index]
        if not (start.startswith("<") and start.endswith(">")) or start[1] == "/":
            raise LkExtError(f"Compiler output has no block start at line {index + 1}")
        tag = start[1:-1]
        try:
            end = lines.index(f"</{tag}>", index + 1)
        except ValueError as exc:
            raise LkExtError(f"Compiler output block {tag} has no end") from exc
        blank = end + 1 < len(lines) and lines[end + 1] == ""
        blocks.append(Block(tag, tuple(lines[index + 1 : end]), blank))
        index = end + 1 + blank
    return CompilerOutput(tuple(blocks))


def write_x19(output: CompilerOutput) -> bytes:
    parts: list[str] = []
    for block in output.blocks:
        parts.append(f"<{block.tag}>")
        parts.extend(block.lines)
        parts.append(f"</{block.tag}>")
        if block.blank:
            parts.append("")
    return _EOL.join(p.encode("cp1252") for p in parts) + _EOL


def parse_hex(lines: Sequence[str]) -> dict[int, int]:
    """The data bytes of Motorola S19 (S1/S2/S3) or Intel HEX records, by address. Other
    lines (``SX`` comments, headers, end records) define no bytes."""
    result: dict[int, int] = {}
    base = 0
    for line in lines:
        if line.startswith(":"):
            base = _intel_record(line, base, result)
        elif line[:2] in ("S1", "S2", "S3"):
            _s_record(line, result)
    return result


def _bytes(text: str, line: str) -> bytes:
    try:
        return bytes.fromhex(text)
    except ValueError as exc:
        raise LkExtError(f"Malformed hex record {line!r}") from exc


def _intel_record(line: str, base: int, out: dict[int, int]) -> int:
    raw = _bytes(line[1:], line)
    if len(raw) < 5 or len(raw) != raw[0] + 5 or sum(raw) & 0xFF:
        raise LkExtError(f"Malformed hex record {line!r}")
    kind, payload = raw[3], raw[4:-1]
    if kind == 0:
        address = base + int.from_bytes(raw[1:3], "big")
        _store(out, address, payload)
    elif kind == 2:
        return int.from_bytes(payload, "big") << 4
    elif kind == 4:
        return int.from_bytes(payload, "big") << 16
    return base


def _s_record(line: str, out: dict[int, int]) -> None:
    raw = _bytes(line[2:], line)
    width = int(line[1]) + 1
    if len(raw) < width + 2 or len(raw) != raw[0] + 1 or (sum(raw) & 0xFF) != 0xFF:
        raise LkExtError(f"Malformed hex record {line!r}")
    _store(out, int.from_bytes(raw[1 : 1 + width], "big"), raw[1 + width : -1])


def _store(out: dict[int, int], address: int, payload: bytes) -> None:
    for i, value in enumerate(payload):
        out[address + i] = value
