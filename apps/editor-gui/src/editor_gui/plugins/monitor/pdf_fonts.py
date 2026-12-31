"""The parts of the bundled fonts a PDF needs: the outlines of the characters it shows.

Reads TrueType (``glyf``) and CID-keyed OpenType (``CFF``) files and writes a font program with
only the glyphs asked for, numbered in the order given, as PDF embeds them.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable, Sequence
from functools import cached_property
from pathlib import Path

# Flags of a component of a composite glyph.
_ARGS_ARE_WORDS = 0x0001
_HAS_SCALE = 0x0008
_MORE_COMPONENTS = 0x0020
_HAS_XY_SCALE = 0x0040
_HAS_2X2 = 0x0080

# Operators of a CFF DICT; 12 introduces one of two bytes.
_CHARSET = 15
_CHAR_STRINGS = 17
_PRIVATE = 18
_SUBRS = 19
_FONT_BBOX = 5
_ROS = 12 << 8 | 30
_CID_COUNT = 12 << 8 | 34
_FD_ARRAY = 12 << 8 | 36
_FD_SELECT = 12 << 8 | 37
# The first string number that is not one of the standard strings.
_FIRST_SID = 391


class FontFile:
    """A bundled font, read from ``path``."""

    def __init__(self, path: Path) -> None:
        self.name = path.stem
        self._data = data = path.read_bytes()
        (count,) = struct.unpack_from(">H", data, 4)
        self._tables: dict[bytes, tuple[int, int]] = {}
        for i in range(count):
            tag, _, offset, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
            self._tables[tag] = (offset, length)
        head = self._table(b"head")
        (self.em,) = struct.unpack_from(">H", head, 18)
        self.bbox: tuple[int, ...] = struct.unpack_from(">4h", head, 36)
        hhea = self._table(b"hhea")
        self.ascent, self.descent = struct.unpack_from(">2h", hhea, 4)
        (long_metrics,) = struct.unpack_from(">H", hhea, 34)
        self._metrics: list[tuple[int, int]] = list(
            struct.iter_unpack(">Hh", self._table(b"hmtx")[: 4 * long_metrics])
        )

    @property
    def is_cff(self) -> bool:
        return b"CFF " in self._tables

    def _table(self, tag: bytes) -> bytes:
        offset, length = self._tables[tag]
        return self._data[offset : offset + length]

    def advance(self, glyph: int) -> int:
        """The width of ``glyph`` in units of the font."""
        return self._metrics[min(glyph, len(self._metrics) - 1)][0]

    @cached_property
    def glyphs(self) -> dict[int, int]:
        """The glyph of each character code the font has."""
        cmap = self._table(b"cmap")
        (count,) = struct.unpack_from(">H", cmap, 2)
        formats: dict[int, int] = {}
        for i in range(count):
            platform, _, offset = struct.unpack_from(">HHI", cmap, 4 + 8 * i)
            if platform in (0, 3):
                formats[struct.unpack_from(">H", cmap, offset)[0]] = offset
        if 12 in formats:
            return _segmented_coverage(cmap, formats[12])
        return _segment_mapping(cmap, formats[4])

    def subset(self, glyphs: Sequence[int]) -> bytes:
        """The font program with ``glyphs`` as its glyphs 1, 2, …; 0 stays the box for a missing
        character."""
        if self.is_cff:
            return _subset_cff(self._table(b"CFF "), [0, *glyphs], self.bbox)
        return self._subset_truetype([0, *glyphs])

    def _subset_truetype(self, glyphs: list[int]) -> bytes:
        glyf, loca = self._table(b"glyf"), self._table(b"loca")
        head = bytearray(self._table(b"head"))
        long_offsets = struct.unpack_from(">H", head, 50)[0]

        def outline(glyph: int) -> bytes:
            if long_offsets:
                start, end = struct.unpack_from(">2I", loca, 4 * glyph)
            else:
                start, end = (2 * n for n in struct.unpack_from(">2H", loca, 2 * glyph))
            return glyf[start:end]

        # The parts of composite glyphs follow the glyphs asked for.
        parts: dict[int, int] = {}
        outlines: list[bytes] = []
        for glyph in glyphs:  # grows meanwhile
            data = bytearray(outline(glyph))
            for position in _components(data):
                (part,) = struct.unpack_from(">H", data, position)
                if part not in parts:
                    parts[part] = len(glyphs)
                    glyphs.append(part)
                struct.pack_into(">H", data, position, parts[part])
            outlines.append(bytes(data) + bytes(-len(data) % 4))

        offsets = [0]
        for data in outlines:
            offsets.append(offsets[-1] + len(data))
        struct.pack_into(">H", head, 50, 1)
        hhea = bytearray(self._table(b"hhea"))
        struct.pack_into(">H", hhea, 34, len(glyphs))
        maxp = bytearray(self._table(b"maxp"))
        struct.pack_into(">H", maxp, 4, len(glyphs))
        tables = {
            b"glyf": b"".join(outlines),
            b"head": bytes(head),
            b"hhea": bytes(hhea),
            b"hmtx": b"".join(
                struct.pack(">Hh", *self._metrics[min(g, len(self._metrics) - 1)])
                for g in glyphs
            ),
            b"loca": struct.pack(f">{len(offsets)}I", *offsets),
            b"maxp": bytes(maxp),
        }
        for tag in (b"cvt ", b"fpgm", b"prep"):  # the hinting, where there is any
            if tag in self._tables:
                tables[tag] = self._table(tag)
        return _sfnt(tables)


def _segmented_coverage(cmap: bytes, start: int) -> dict[int, int]:
    """A ``cmap`` subtable of format 12."""
    (groups,) = struct.unpack_from(">I", cmap, start + 12)
    found: dict[int, int] = {}
    for i in range(groups):
        first, last, glyph = struct.unpack_from(">3I", cmap, start + 16 + 12 * i)
        codes = range(first, last + 1)
        found.update(zip(codes, range(glyph, glyph + len(codes)), strict=True))
    return found


def _segment_mapping(cmap: bytes, start: int) -> dict[int, int]:
    """A ``cmap`` subtable of format 4."""
    count = struct.unpack_from(">H", cmap, start + 6)[0] // 2
    layout = f">{count}H"
    ends = struct.unpack_from(layout, cmap, start + 14)
    starts = struct.unpack_from(layout, cmap, start + 16 + 2 * count)
    deltas = struct.unpack_from(layout, cmap, start + 16 + 4 * count)
    ranges_at = start + 16 + 6 * count
    ranges = struct.unpack_from(layout, cmap, ranges_at)
    found: dict[int, int] = {}
    for i, (first, last) in enumerate(zip(starts, ends, strict=True)):
        for code in range(first, last + 1):
            glyph = code
            if ranges[i]:
                position = ranges_at + 2 * i + ranges[i] + 2 * (code - first)
                if position + 2 > len(cmap):
                    continue
                (glyph,) = struct.unpack_from(">H", cmap, position)
                if not glyph:
                    continue
            glyph = (glyph + deltas[i]) & 0xFFFF
            if glyph:
                found[code] = glyph
    return found


def _components(outline: bytes | bytearray) -> list[int]:
    """Where the numbers of the parts of a composite glyph stand."""
    if len(outline) < 10 or struct.unpack_from(">h", outline, 0)[0] >= 0:
        return []
    found: list[int] = []
    position = 10
    more = True
    while more:
        (flags,) = struct.unpack_from(">H", outline, position)
        found.append(position + 2)
        position += 8 if flags & _ARGS_ARE_WORDS else 6
        if flags & _HAS_SCALE:
            position += 2
        elif flags & _HAS_XY_SCALE:
            position += 4
        elif flags & _HAS_2X2:
            position += 8
        more = bool(flags & _MORE_COMPONENTS)
    return found


def _checksum(data: bytes) -> int:
    padded = data + bytes(-len(data) % 4)
    return sum(struct.unpack(f">{len(padded) // 4}I", padded)) & 0xFFFFFFFF


def _sfnt(tables: dict[bytes, bytes]) -> bytes:
    count = len(tables)
    power = count.bit_length() - 1
    out = bytearray(
        struct.pack(
            ">I4H", 0x00010000, count, 16 << power, power, 16 * count - (16 << power)
        )
    )
    offset = 12 + 16 * count
    for tag, data in sorted(tables.items()):
        out += struct.pack(">4s3I", tag, _checksum(data), offset, len(data))
        offset += len(data) + -len(data) % 4
    for _, data in sorted(tables.items()):
        out += data + bytes(-len(data) % 4)
    return bytes(out)


# --- CFF ("The Compact Font Format Specification", Adobe Technical Note 5176) ---------------


class _Index:
    """An INDEX: a list of byte strings."""

    def __init__(self, data: bytes, start: int) -> None:
        self._data = data
        (self.count,) = struct.unpack_from(">H", data, start)
        self._size = data[start + 2] if self.count else 0
        self._offsets = start + 3
        self._base = self._offsets + (self.count + 1) * self._size - 1
        self.end = self._base + self._offset(self.count) if self.count else start + 2

    def _offset(self, item: int) -> int:
        at = self._offsets + item * self._size
        return int.from_bytes(self._data[at : at + self._size])

    def __getitem__(self, item: int) -> bytes:
        return self._data[
            self._base + self._offset(item) : self._base + self._offset(item + 1)
        ]


def _index(items: Sequence[bytes]) -> bytes:
    if not items:
        return b"\0\0"
    offsets = [1]
    for item in items:
        offsets.append(offsets[-1] + len(item))
    size = (offsets[-1].bit_length() + 7) // 8
    return b"".join(
        (
            struct.pack(">HB", len(items), size),
            *(offset.to_bytes(size) for offset in offsets),
            *items,
        )
    )


def _dict(data: bytes) -> dict[int, tuple[bytes, list[int]]]:
    """The entries of a DICT: the operands as they stand, and those that are integers."""
    found: dict[int, tuple[bytes, list[int]]] = {}
    position = start = 0
    numbers: list[int] = []
    while position < len(data):
        first = data[position]
        if first <= 21:
            end = position
            operator = first
            position += 1
            if first == 12:
                operator = first << 8 | data[position]
                position += 1
            found[operator] = (data[start:end], numbers)
            start, numbers = position, []
        elif first == 30:  # a real number: two digits per byte, up to the nibble 15
            position += 1
            while data[position] & 0xF != 0xF:
                position += 1
            position += 1
        else:
            number, position = _number(data, position)
            numbers.append(number)
    return found


def _number(data: bytes, position: int) -> tuple[int, int]:
    """The integer at ``position`` of a DICT or a charstring, and where the next item starts."""
    first = data[position]
    if first == 28:
        return struct.unpack_from(">h", data, position + 1)[0], position + 3
    if first == 29:
        return struct.unpack_from(">i", data, position + 1)[0], position + 5
    if first < 247:
        return first - 139, position + 1
    if first < 251:
        return (first - 247) * 256 + data[position + 1] + 108, position + 2
    return -(first - 251) * 256 - data[position + 1] - 108, position + 2


def _entry(operator: int, *numbers: int) -> bytes:
    """A DICT entry whose length does not depend on its numbers."""
    operands = b"".join(b"\x1d" + struct.pack(">i", number) for number in numbers)
    return operands + (
        bytes((operator,)) if operator < 256 else operator.to_bytes(2, "big")
    )


class _Subroutines:
    """The global subroutines, or those of one font DICT, with the ones used."""

    def __init__(self, index: _Index | None) -> None:
        self._index = index
        self.count = index.count if index else 0
        self.used: set[int] = set()

    def called(self, operand: int) -> bytes:
        bias = (
            107 if self.count < 1240 else 1131 if self.count < 33900 else 32768
        )  # Technical Note 5177, "Subroutine Operators"
        number = operand + bias
        self.used.add(number)
        assert self._index is not None
        return self._index[number]

    def kept(self) -> bytes:
        """The used ones with their numbers; the others are empty. An INDEX without any when
        none is used: macOS shows nothing of a glyph whose subroutines are all empty."""
        if self._index is None or not self.used:
            return _index([])
        return _index(
            [self._index[i] if i in self.used else b"" for i in range(self.count)]
        )


class _Reader:
    """Follows a charstring (Technical Note 5177) as far as is needed to find the subroutines it
    calls: the numbers on the stack and the number of hints."""

    def __init__(self, shared: _Subroutines, own: _Subroutines) -> None:
        self._shared = shared
        self._own = own
        self._stack: list[int] = []
        self._hints = 0

    def run(self, code: bytes) -> bool:
        """False when the glyph has ended."""
        position = 0
        while position < len(code):
            operator = code[position]
            if operator == 255:  # a number with a fraction, never one of a subroutine
                self._stack.append(0)
                position += 5
                continue
            if operator >= 32 or operator == 28:
                number, position = _number(code, position)
                self._stack.append(number)
                continue
            position += 1
            if operator in (10, 29):  # callsubr, callgsubr
                subroutines = self._own if operator == 10 else self._shared
                if not self.run(subroutines.called(self._stack.pop())):
                    return False
                continue
            if operator == 11:  # return
                return True
            if operator == 14:  # endchar
                return False
            if operator in (1, 3, 18, 23, 19, 20):  # the hints, and the masks of them
                self._hints += len(self._stack) // 2
                if operator in (19, 20):
                    position += (self._hints + 7) // 8
            elif operator == 12:
                position += 1
            self._stack.clear()
        return True


def _font_dict_of(data: bytes, start: int, glyphs: Iterable[int]) -> list[int]:
    """The number of the font DICT of each of ``glyphs``, from the FDSelect at ``start``."""
    if data[start] == 0:
        return [data[start + 1 + glyph] for glyph in glyphs]
    (count,) = struct.unpack_from(">H", data, start + 1)
    ranges = list(struct.iter_unpack(">HB", data[start + 3 : start + 3 + 3 * count]))
    return [
        next(number for first, number in reversed(ranges) if first <= glyph)
        for glyph in glyphs
    ]


def _subset_cff(data: bytes, glyphs: list[int], bbox: Sequence[int]) -> bytes:
    names = _Index(data, data[2])
    tops = _Index(data, names.end)
    strings = _Index(data, tops.end)
    shared = _Subroutines(_Index(data, strings.end))
    top = _dict(tops[0])
    char_strings = _Index(data, top[_CHAR_STRINGS][1][0])
    font_dicts = _Index(data, top[_FD_ARRAY][1][0])
    numbers = _font_dict_of(data, top[_FD_SELECT][1][0], glyphs)
    used = sorted(set(numbers))

    privates: dict[int, bytes] = {}
    own: dict[int, _Subroutines] = {}
    for number in used:
        size, start = _dict(font_dicts[number])[_PRIVATE][1]
        privates[number] = data[start : start + size]
        subrs = _dict(privates[number]).get(_SUBRS)
        own[number] = _Subroutines(_Index(data, start + subrs[1][0]) if subrs else None)
    outlines = [char_strings[glyph] for glyph in glyphs]
    for outline, number in zip(outlines, numbers, strict=True):
        _Reader(shared, own[number]).run(outline)

    head = b"\x01\x00\x04\x04" + _index([names[0]])
    after_top = _index([b"Adobe", b"Identity"]) + shared.kept()
    charset = struct.pack(">BHH", 2, 1, max(len(glyphs) - 2, 0))
    select = bytes((0, *(used.index(number) for number in numbers)))
    outline_index = _index(outlines)

    def top_dict(at_charset: int, at_select: int, at_outlines: int, at_fonts: int):
        return _index(
            [
                _entry(_ROS, _FIRST_SID, _FIRST_SID + 1, 0)
                + _entry(_FONT_BBOX, *bbox)
                + _entry(_CID_COUNT, len(glyphs))
                + _entry(_CHARSET, at_charset)
                + _entry(_FD_SELECT, at_select)
                + _entry(_CHAR_STRINGS, at_outlines)
                + _entry(_FD_ARRAY, at_fonts)
            ]
        )

    # Every number takes the same room, so the places are known before they are written.
    at_charset = len(head) + len(top_dict(0, 0, 0, 0)) + len(after_top)
    at_select = at_charset + len(charset)
    at_outlines = at_select + len(select)
    at_private = at_outlines + len(outline_index)
    private_part = bytearray()
    font_entries: list[bytes] = []
    for number in used:
        private = b"".join(
            operands + (bytes((op,)) if op < 256 else op.to_bytes(2, "big"))
            for op, (operands, _) in _dict(privates[number]).items()
            if op != _SUBRS
        )
        if own[number].used:
            private += _entry(_SUBRS, len(private) + len(_entry(_SUBRS, 0)))
        font_entries.append(
            _entry(_PRIVATE, len(private), at_private + len(private_part))
        )
        private_part += private
        if own[number].used:
            private_part += own[number].kept()
    at_fonts = at_private + len(private_part)
    return b"".join(
        (
            head,
            top_dict(at_charset, at_select, at_outlines, at_fonts),
            after_top,
            charset,
            select,
            outline_index,
            private_part,
            _index(font_entries),
        )
    )
