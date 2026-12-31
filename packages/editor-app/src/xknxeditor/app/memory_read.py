"""Read the memory ranges shown in the editor's image preview."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from xknx.telegram import IndividualAddress

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.programming import DeviceProgrammingError, download_image
from xknxeditor.download.errors import DownloadError, VerificationError
from xknxeditor.download.image import build_image, dynamic_tables, group_table_bits
from xknxeditor.download.merge import device_mask_version
from xknxeditor.download.procedure import MemoryServices
from xknxeditor.download.programmer import DeviceProgrammer, negotiated_apdu_length
from xknxeditor.download.resources import property_group_tables
from xknxeditor.download.session import apdu_overhead, management_session

if TYPE_CHECKING:
    from xknx import XKNX

    from xknxeditor.app.device import Device
    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.download.image import DownloadImage, GroupCommunication
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.prod import Application


@dataclass(frozen=True)
class MemoryReadRequest:
    segment: str
    address: int
    size: int
    object_index: int | None = None
    user_memory: bool = False

    def __post_init__(self) -> None:
        if not self.segment or not 0 <= self.address < 0x1000000:
            raise ValueError("Invalid memory address")
        if not 0 < self.size <= 0x1000000 - self.address:
            raise ValueError("Invalid memory length")
        if self.object_index is not None and (
            not 0 <= self.object_index <= 255 or self.user_memory
        ):
            raise ValueError("Invalid relative memory object")


@dataclass(frozen=True)
class PreviewSegment:
    request: MemoryReadRequest
    data: bytes
    # One byte per byte of ``data``: 1 where the image does not determine the value (``data``
    # is 0 there), else 0. Empty: all of ``data`` is planned.
    undetermined: bytes = b""

    def undetermined_ranges(self) -> list[tuple[int, int]]:
        """``(offset, size)`` of each run of bytes the image does not determine."""
        ranges: list[tuple[int, int]] = []
        start = self.undetermined.find(1)
        while start >= 0:
            end = self.undetermined.find(0, start)
            if end < 0:
                end = len(self.undetermined)
            ranges.append((start, end - start))
            start = self.undetermined.find(1, end)
        return ranges


@dataclass(frozen=True)
class PreviewTables:
    """What the group tables of a device's preview are built from; ``communication`` is None
    for a device without an individual address."""

    communication: GroupCommunication | None


@dataclass(frozen=True)
class PlannedMemory:
    segments: dict[str, PreviewSegment]
    # Why the group tables are not determined, for a device whose tables cannot be built.
    tables_error: str | None = None


@dataclass(frozen=True)
class MemoryReadResult:
    request: MemoryReadRequest
    address: int
    data: bytes


def preview_segments(
    device: Device, prepared: PreparedDownload | None
) -> dict[str, PreviewSegment]:
    """Keep preview bytes and their address spaces together."""
    result: dict[str, PreviewSegment] = {}

    def add(
        key: str,
        address: int,
        data: bytes,
        object_index: int | None = None,
        user_memory: bool = False,
    ) -> None:
        if data:
            result[key] = PreviewSegment(
                MemoryReadRequest(key, address, len(data), object_index, user_memory),
                data,
            )

    if prepared is not None:
        for relative in prepared.image.application_segments:
            add(
                f"Object {relative.object_index}",
                relative.memory.address,
                relative.memory.data,
                relative.object_index,
            )
        for absolute in prepared.image.segments:
            add(f"0x{absolute.address:04X}", absolute.address, absolute.data)
        return result
    if device.app is None:
        return result
    code = device.app.program.static.code
    if code is None:
        return result
    absolute_segments = {s.id: s for s in code.absolute_segment}
    relative_segments = {s.id: s for s in code.relative_segment}
    for key, data in device.encode_to_memory().items():
        if key in relative_segments:
            relative = relative_segments[key]
            add(key, relative.offset, data, relative.load_state_machine)
        elif key in absolute_segments:
            absolute = absolute_segments[key]
            add(key, absolute.address, data, user_memory=bool(absolute.user_memory))
        else:
            raise ValueError(f"Unknown memory segment {key}")
    return result


def shows_group_tables(application: Application) -> bool:
    """Whether a group communication table lies in an absolute memory segment of the preview."""
    static = application.program.static
    if static.code is None or property_group_tables(device_mask_version(application)):
        return False
    shown = {s.id for s in static.code.absolute_segment if not s.user_memory}
    return any(
        table is not None and table.code_segment in shown
        for table in (
            static.address_table,
            static.association_table,
            static.com_object_table,
        )
    )


def planned_memory(
    device: Device, prepared: PreparedDownload | None, tables: PreviewTables | None
) -> PlannedMemory:
    """The segments of :func:`preview_segments` with the bytes a full download gives them into
    a device whose application is not loaded. ``tables`` is None for a device whose preview
    holds no group tables: its segments stay as they are."""
    segments = preview_segments(device, prepared)
    if prepared is not None or tables is None or device.app is None or not segments:
        return PlannedMemory(segments)
    image: DownloadImage | None = None
    error: str | None = None
    if tables.communication is None:
        error = S.MEMORY_TABLES_NO_ADDRESS
    else:
        try:
            image = download_image(device, tables.communication)
        except (DownloadError, DeviceProgrammingError, ValueError) as exc:
            error = str(exc)
    left_out: list[tuple[int, int]] = []
    if image is None:
        # Everything but the tables, also where a parameter lies in one: the table is written
        # over it.
        image = build_image(device.app, ui=device.dynamic_ui)
        left_out = _table_areas(device, device.app)
    return PlannedMemory(
        {
            key: segment
            if segment.request.object_index is not None
            else _planned(segment, image, left_out)
            for key, segment in segments.items()
        },
        error,
    )


def _planned(
    segment: PreviewSegment, image: DownloadImage, left_out: list[tuple[int, int]]
) -> PreviewSegment:
    """``segment`` with the merged bytes of ``image``, less the memory ``(start, end)`` of
    ``left_out``."""
    request = segment.request
    data = bytearray(request.size)
    undetermined = bytearray(b"\x01" * request.size)
    runs = image.masked_writes(
        request.address,
        request.size,
        include_initialized=True,
        user=request.user_memory,
        whole=True,
    )
    for address, octets in runs or ():
        start = address - request.address
        data[start : start + len(octets)] = octets
        undetermined[start : start + len(octets)] = bytes(len(octets))
    if not request.user_memory:
        for first, last in left_out:
            start = max(first - request.address, 0)
            size = min(last - request.address, request.size) - start
            if size > 0:
                data[start : start + size] = bytes(size)
                undetermined[start : start + size] = b"\x01" * size
    return replace(
        segment,
        data=bytes(data),
        undetermined=bytes(undetermined) if any(undetermined) else b"",
    )


def _table_areas(device: Device, application: Application) -> list[tuple[int, int]]:
    """The memory ``(start, end)`` the group tables can take, whatever the links are."""
    static = application.program.static
    code = static.code
    bases = {s.id: s.address for s in code.absolute_segment} if code else {}
    areas: list[tuple[int, int]] = []
    # The count, the device address and two octets per group address; the count and two
    # octets per association.
    for table, head in ((static.address_table, 3), (static.association_table, 1)):
        base = bases.get(table.code_segment or "") if table is not None else None
        if table is not None and base is not None:
            start = base + (table.offset or 0)
            areas.append((start, start + head + 2 * table.max_entries))
    if dynamic_tables(application) and len(areas) == 2 and areas[0] < areas[1]:
        # The association table follows the used part of the address table.
        areas.append((areas[0][0], areas[1][1]))
    if device.dynamic_ui is not None:
        # The records of the group object table.
        areas.extend(
            (address, address + 1)
            for address in group_table_bits(application, device.dynamic_ui)
        )
    return areas


async def read_memory(
    xknx: XKNX,
    address: str,
    request: MemoryReadRequest,
    *,
    security: DeviceSecurity | None = None,
    services: MemoryServices | None = None,
    interface_max_apdu: int | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> MemoryReadResult:
    """Read a whole selected range; a refusal or short read never produces a dump."""
    manager = management_session(xknx, IndividualAddress(address), security)
    connection = await manager.open()
    try:
        programmer = DeviceProgrammer(connection, apdu_overhead=apdu_overhead(security))
        if services is not None:
            services.apply(programmer)
        if security is not None:
            programmer.max_apdu_length = negotiated_apdu_length(
                await programmer.read_max_apdu_length(), interface_max_apdu
            )
        base = request.address
        if request.object_index is not None:
            base += await programmer.read_table_reference(request.object_index)
        if base + request.size > 0x1000000:
            raise ValueError("Memory range exceeds the supported address space")
        data = bytearray()
        if progress is not None:
            progress(0, request.size)
        while len(data) < request.size:
            count = min(256, request.size - len(data))
            part = await programmer.read_memory(
                base + len(data), count, user=request.user_memory
            )
            if len(part) != count:
                raise VerificationError("Incomplete device memory read")
            data.extend(part)
            if progress is not None:
                progress(len(data), request.size)
        return MemoryReadResult(request, base, bytes(data))
    finally:
        await manager.close()
