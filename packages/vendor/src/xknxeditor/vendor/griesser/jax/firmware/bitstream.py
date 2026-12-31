"""The bit stream of the firmware modules in the configuration blob: values are written most
significant bit first; a value written unpacked ends the run of packed bits before it and
pads it to a whole byte.

Padding a partial byte shifts its bits by ``7 - n`` (not ``8 - n``) for ``n`` bits in it:
its top bit stays zero and its last bit lands one place above the bottom. The writer
reproduces this, and the reader reads such bytes back.
"""

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from typing import ClassVar, Protocol, Self


class DecodeError(ValueError):
    """The bytes do not match the module's layout."""


class BitWriter:
    def __init__(self) -> None:
        self._out = bytearray()
        self._byte = 0
        self._bits = 0

    def write(self, value: int, bits: int, pack: bool = False) -> None:
        """``value`` in ``bits`` bits; negative values as two's complement. Without
        ``pack`` the partial byte is written out after it."""
        if not -(1 << bits) <= value < 1 << bits:
            raise ValueError(f"The value {value} exceeds the range of {bits} bits")
        value &= (1 << bits) - 1
        for shift in range(bits - 1, -1, -1):
            self._byte = self._byte << 1 | value >> shift & 1
            self._bits += 1
            if self._bits == 8:
                self._emit()
        if not pack:
            self.flush()

    def flush(self) -> None:
        if self._bits:
            self._byte = self._byte << (7 - self._bits) & 0xFF
            self._emit()

    def _emit(self) -> None:
        self._out.append(self._byte)
        self._byte = 0
        self._bits = 0

    @property
    def size(self) -> int:
        """The bytes written so far, without a partial byte still open."""
        return len(self._out)

    def getvalue(self) -> bytes:
        return bytes(self._out)


class BitReader:
    """Reads what :class:`BitWriter` wrote, given the same sequence of sizes and packing.

    ``flushed`` maps byte indices to the number of bits of a padded partial byte. The reader
    finds them itself when a run of packed bits ends; when it finds one only after reading
    bits from it (``late``), the bytes have to be read again with the map it found.
    """

    def __init__(self, data: bytes, flushed: Mapping[int, int] | None = None) -> None:
        self._data = data
        self._pos = 0
        self._limit: int = len(data) * 8
        self.flushed = dict(flushed or {})
        self.late = False

    def read(self, bits: int, pack: bool = False) -> int:
        start = self._pos
        end = start + bits
        if end > len(self._data) * 8:
            raise DecodeError("The data ends inside a value")
        if not pack:
            self._close(start, end)
        value = 0
        for index in range(start, end):
            value = value << 1 | self._bit(index)
        self._pos = -(-end // 8) * 8 if not pack else end
        return value

    def signed(self, bits: int, pack: bool = False) -> int:
        """Reads a value in two's complement, for the fields that take negative values."""
        value = self.read(bits, pack)
        return value - (1 << bits) if value >> (bits - 1) else value

    def flag(self, pack: bool = False) -> bool:
        return self.read(1, pack) != 0

    def expect(self, value: int, bits: int, pack: bool = False) -> None:
        found = self.read(bits, pack)
        if found != value:
            raise DecodeError(f"Expected {value}, found {found}")

    def finish(self) -> None:
        """The end of a node: its last partial byte is padded, nothing may follow."""
        self._close(self._pos, self._pos)
        self._pos = -(-self._pos // 8) * 8
        if self._pos != len(self._data) * 8:
            raise DecodeError(f"{len(self._data) - self._pos // 8} bytes left over")

    def remaining(self) -> int:
        """Bits up to the end of the data or of the innermost :meth:`window`."""
        return max(0, self._limit - self._pos)

    @contextmanager
    def window(self, size: int) -> Generator[None]:
        """Limits :meth:`remaining` to the next ``size`` bytes."""
        saved = self._limit
        self._limit = min(saved, self._pos + 8 * size)
        try:
            yield
        finally:
            self._limit = saved

    def repeat[T](self, count: int, read: Callable[[], T]) -> list[T]:
        return [read() for _ in range(count)]

    def until_end[T](self, read: Callable[[], T]) -> list[T]:
        items: list[T] = []
        while self.remaining() > 0:
            items.append(read())
        return items

    def check_count(self, count: int, low: int, high: int | None) -> None:
        if count < low or (high is not None and count > high):
            raise DecodeError(f"{count} items, not between {low} and {high}")

    def mark(self) -> tuple[int, int, dict[int, int], bool]:
        return self._pos, self._limit, dict(self.flushed), self.late

    def reset(self, mark: tuple[int, int, dict[int, int], bool]) -> None:
        self._pos, self._limit, flushed, self.late = mark
        self.flushed = dict(flushed)

    def _close(self, start: int, end: int) -> None:
        bits = end % 8
        if not bits:
            return
        index = end // 8
        known = self.flushed.get(index)
        if known is None:
            self.flushed[index] = bits
            # Bits read from this byte before were taken from the wrong places.
            if start > 8 * index:
                self.late = True
        elif known != bits:
            raise DecodeError("Inconsistent padding")

    def _bit(self, index: int) -> int:
        byte, offset = divmod(index, 8)
        bits = self.flushed.get(byte)
        if bits is None:
            return self._data[byte] >> (7 - offset) & 1
        if offset >= bits:
            raise DecodeError("A value reaches into padding")
        return self._data[byte] >> (6 - offset) & 1


class Encodable(Protocol):
    def encode(self, w: BitWriter) -> None: ...


class Decodable(Encodable, Protocol):
    @classmethod
    def decode(cls, r: BitReader) -> Self: ...


class Choosable(Decodable, Protocol):
    ID: ClassVar[int]


def check_count(count: int, low: int, high: int | None) -> None:
    if count < low or (high is not None and count > high):
        raise ValueError(f"{count} items, not between {low} and {high}")


def isolated_size(item: Encodable) -> int:
    """The size field of a nested module: its bytes written on their own, without padding
    a last partial byte."""
    w = BitWriter()
    item.encode(w)
    return w.size


def encode(item: Encodable) -> bytes:
    """A node's payload: the module, its last partial byte padded."""
    w = BitWriter()
    item.encode(w)
    w.flush()
    return w.getvalue()


def decode[T: Decodable](kind: type[T], data: bytes) -> T:
    """``data`` as a whole node of ``kind``; reads it again when a padded byte turned up
    only after reading from it."""
    flushed: dict[int, int] = {}
    for _ in range(4):
        r = BitReader(data, flushed)
        item = kind.decode(r)
        r.finish()
        if not r.late:
            return item
        flushed = r.flushed
    raise DecodeError("The padding does not settle")


def decode_choice[T: Choosable](
    r: BitReader, ident: int, candidates: tuple[type[T], ...]
) -> T:
    """The first candidate with the id ``ident`` that reads without an error."""
    return decode_any(r, tuple(c for c in candidates if ident == c.ID))


def decode_any[T: Decodable](r: BitReader, candidates: tuple[type[T], ...]) -> T:
    for candidate in candidates:
        mark = r.mark()
        try:
            return candidate.decode(r)
        except DecodeError:
            r.reset(mark)
    raise DecodeError(f"None of {[c.__name__ for c in candidates]} matches")
