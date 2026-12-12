"""One device's configuration reads, keyed by KNX location, never by catalog id."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from xknxeditor.download.errors import LoadStateError, VerificationError

from .errors import RecoverError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from xknxeditor.download import DeviceProgrammer


@dataclass(frozen=True, order=True, slots=True)
class Region:
    """A half-open range in one KNX address space."""

    user: bool
    start: int
    end: int


def merge_ranges(regions: Iterable[Region]) -> list[Region]:
    """Merge overlapping ranges without crossing gaps or address spaces."""
    merged: list[Region] = []
    for region in sorted(regions):
        if merged and merged[-1].user == region.user and region.start < merged[-1].end:
            last = merged[-1]
            merged[-1] = Region(last.user, last.start, max(last.end, region.end))
        else:
            merged.append(region)
    return merged


@dataclass(slots=True)
class ReadImage:
    """Successful reads for a single device and session. Property element zero holds the count."""

    memory: dict[tuple[bool, int], bytes] = field(
        default_factory=dict[tuple[bool, int], bytes]
    )
    properties: dict[tuple[int, int, int], bytes] = field(
        default_factory=dict[tuple[int, int, int], bytes]
    )
    objects: dict[tuple[int, int], int | None] = field(
        default_factory=dict[tuple[int, int], int | None]
    )
    bases: dict[int, int | None] = field(default_factory=dict[int, int | None])
    widths: dict[tuple[int, int], int] = field(
        default_factory=dict[tuple[int, int], int]
    )
    wide: bool | None = None

    def parts(self, region: Region) -> Iterator[tuple[int, int, bytes | None]]:
        """Yield saved slices and gaps in address order."""
        pos = region.start
        for (user, base), data in sorted(self.memory.items()):
            if user != region.user or base + len(data) <= pos:
                continue
            if base >= region.end:
                break
            if pos < base:
                yield pos, base, None
                pos = base
            end = min(region.end, base + len(data))
            yield pos, end, data[pos - base : end - base]
            pos = end
            if pos >= region.end:
                return
        if pos < region.end:
            yield pos, region.end, None


class MissingRead(RecoverError):
    """The snapshot does not contain a required location."""


class DiscoveryStopped(RecoverError):
    """Stop the current plan without publishing a partial ranking."""


class ImageReader:
    """Read through a device-local image. Without a source there is no path to the bus."""

    def __init__(
        self,
        image: ReadImage,
        source: DeviceProgrammer | None = None,
        cancel: Callable[[], bool] | None = None,
    ) -> None:
        self.image = image
        self.source = source
        self.cancel = cancel
        self.memory_chunk_size = source.memory_chunk_size if source else 12
        self._width_read = source is None

    def _live(self, location: str) -> DeviceProgrammer:
        if self.cancel and self.cancel():
            raise DiscoveryStopped
        if self.source is None:
            raise MissingRead(location)
        return self.source

    async def read_memory(
        self, address: int, size: int, *, user: bool = False
    ) -> bytes:
        result = bytearray()
        for start, end, data in self.image.parts(Region(user, address, address + size)):
            if data is not None:
                result.extend(data)
                continue
            # Check Stop during long segments too. Keep each successful batch if the
            # device refuses the end of a merged range, so fallback reads reuse it.
            batch = self.memory_chunk_size * 8
            for pos in range(start, end, batch):
                length = min(batch, end - pos)
                source = self._live(f"memory {pos:#x}..{pos + length:#x}")
                block = await source.read_memory(pos, length, user=user)
                if len(block) != length:
                    raise VerificationError("short memory read")
                self.image.memory[user, pos] = block
                result.extend(block)
        return bytes(result)

    def property_chunk_size(self, element_size: int) -> int:
        return self.source.property_chunk_size(element_size) if self.source else 15

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        values = self.image.properties
        key = (object_index, property_id)
        pos = start_index
        end = pos + count
        while pos < end:
            if (*key, pos) in values:
                pos += 1
                continue
            stop = pos + 1
            while stop < end and (*key, stop) not in values:
                stop += 1
            source = self._live(f"property {key}, element {pos}")
            data = await source.read_property(*key, start_index=pos, count=stop - pos)
            width, remainder = divmod(len(data), stop - pos)
            if not width or remainder:
                raise VerificationError("inconsistent property element width")
            for index in range(pos, stop):
                offset = (index - pos) * width
                values[*key, index] = data[offset : offset + width]
            pos = stop
        return b"".join(values[*key, i] for i in range(start_index, end))

    async def locate_object(self, object_type: int, occurrence: int = 0) -> int:
        key = (object_type, occurrence)
        if key not in self.image.objects:
            try:
                self.image.objects[key] = await self._live(
                    f"object {key}"
                ).locate_object(*key)
            except LoadStateError:
                self.image.objects[key] = None
        index = self.image.objects[key]
        if index is None:
            raise LoadStateError(f"object {key} absent")
        return index

    async def read_table_reference(self, object_index: int) -> int:
        if object_index not in self.image.bases:
            try:
                source = self._live(f"table reference {object_index}")
                self.image.bases[object_index] = await source.read_table_reference(
                    object_index
                )
            except LoadStateError:
                self.image.bases[object_index] = None
        base = self.image.bases[object_index]
        if base is None:
            raise LoadStateError(f"no table reference for object {object_index}")
        return base

    async def read_property_element_size(
        self, object_index: int, property_id: int
    ) -> int:
        key = (object_index, property_id)
        if key not in self.image.widths:
            source = self._live(f"property width {key}")
            self.image.widths[key] = await source.read_property_element_size(*key)
        return self.image.widths[key]

    async def read_association_table_wide(self) -> bool | None:
        if not self._width_read:
            self.image.wide = await self._live(
                "association format"
            ).read_association_table_wide()
            self._width_read = True
        return self.image.wide
