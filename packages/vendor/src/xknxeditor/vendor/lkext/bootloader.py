"""The "econ1" bootloader of LkExt devices, reached through the KNX user memory of their BCU.

Every command is a frame ``AA <code> ...`` written to the command buffer at 0xFFB00, a
response is read from 0xFFD00. Data reads and writes address the device and memory chosen
with SelectDevice / SelectMemory directly. A memory is programmed cluster by cluster: after
DownloadStart, the bytes of a page go to their offset in the cluster, the page is committed
with ``AA <8-bit checksum>`` at 0xFFC00 + page number, and after DownloadStop the device's
16-bit checksum of the cluster is compared with the expected one.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import IntEnum
from functools import partial
from typing import Protocol

from xknx.exceptions import ManagementConnectionError

from xknxeditor.download.errors import DownloadError
from xknxeditor.vendor.lkext.records import LkExtError

__all__ = [
    "COMMAND_BUFFER",
    "COMMIT_AREA",
    "MAX_DATA",
    "MAX_REPEAT",
    "RESPONSE_BUFFER",
    "Bootloader",
    "BootloaderError",
    "Cluster",
    "MemoryType",
    "Page",
    "PageChecksumError",
    "SystemInfo",
    "Transport",
    "checksum8",
    "checksum16",
    "plan_clusters",
    "runs",
]

logger = logging.getLogger(__name__)

COMMAND_BUFFER = 0xFFB00
COMMIT_AREA = 0xFFC00
RESPONSE_BUFFER = 0xFFD00
# Data bytes per user-memory write and read.
MAX_DATA = 11
# Tries of a command, a response read, a data chunk and a page.
MAX_REPEAT = 3

_FRAME_START = 0xAA
# DownloadStart: fill the cluster with the fill byte before the pages land.
_INIT = 1
_NOT_READY = 0xAA44
_CHECKSUM_READS = 12
_ERROR_PAUSE = 1.0
_PAGE_PAUSE = 0.1
# The transport's recovery after a failed page (5 s) and the page retry pause (2.5 s).
_PAGE_ERROR_PAUSE = 7.5

_TRANSPORT_ERRORS = (DownloadError, ManagementConnectionError)


class Transport(Protocol):
    """The services the bootloader and its BCU are reached with: a ``DeviceProgrammer``,
    told that the BCU has no properties (``skip_property_verify_probe``)."""

    async def read_device_descriptor(self) -> int: ...

    async def read_memory(self, address: int, size: int) -> bytes: ...

    async def write_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None: ...

    async def read_user_memory(self, address: int, size: int) -> bytes: ...

    async def write_user_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None: ...


class BootloaderError(DownloadError):
    """The bootloader did not answer or reported a wrong checksum."""


class PageChecksumError(BootloaderError):
    """A page was not accepted after :data:`MAX_REPEAT` tries."""


class MemoryType(IntEnum):
    DEFAULT = 0
    RAM = 1
    EEPROM = 2
    FLASH = 3


@dataclass(frozen=True, slots=True)
class SystemInfo:
    bootloader: int
    hardware: int
    firmware: int


@dataclass(frozen=True, slots=True)
class Page:
    """A page of a cluster: its data writes as (offset in the cluster, at most
    :data:`MAX_DATA` bytes) and the 8-bit checksum of all its bytes."""

    number: int
    start: int
    size: int
    writes: tuple[tuple[int, bytes], ...]
    checksum: int

    @property
    def octets(self) -> int:
        return sum(len(data) for _, data in self.writes)


@dataclass(frozen=True, slots=True)
class Cluster:
    """A cluster with the pages that have bytes to send, and the 16-bit checksum of all its
    bytes."""

    start: int
    size: int
    checksum: int
    pages: tuple[Page, ...]

    @property
    def octets(self) -> int:
        return sum(page.octets for page in self.pages)


def checksum8(data: bytes) -> int:
    return (0xFF - sum(data)) & 0xFF


def checksum16(data: bytes) -> int:
    return (0xFFFF - sum(data)) & 0xFFFF


def plan_clusters(
    image: Mapping[int, int],
    start: int,
    end: int,
    fill: int,
    pages_per_cluster: int,
    page_size: int,
    *,
    every_byte: bool = False,
) -> tuple[Cluster, ...]:
    """The clusters of the memory ``start..end`` with something to send.

    ``image`` holds the defined bytes, every other byte is ``fill``. A byte is sent when it
    is defined and differs from ``fill``, or always with ``every_byte``. Clusters and
    pages are aligned to their size and clipped to ``start..end``; pages and clusters with
    nothing to send are left out. Checksums cover every byte of a page or cluster.
    """
    size = page_size * pages_per_cluster
    # Offsets in a cluster are 16 bit, page commits must stay below the response buffer.
    if (
        page_size <= 0
        or not 0 < pages_per_cluster < RESPONSE_BUFFER - COMMIT_AREA
        or size > 0x10000
    ):
        raise LkExtError(f"Unsupported memory geometry {pages_per_cluster}x{page_size}")

    def byte(address: int) -> int:
        return image.get(address, fill)

    def sent(address: int) -> bool:
        return every_byte or image.get(address, fill) != fill

    clusters: list[Cluster] = []
    for base in range(start // size * size, end + 1, size):
        pages: list[Page] = []
        for number in range(pages_per_cluster):
            page_start = max(base + number * page_size, start)
            page_end = min(base + (number + 1) * page_size - 1, end)
            chosen = {a: byte(a) for a in range(page_start, page_end + 1) if sent(a)}
            if not chosen:
                continue
            data = bytes(byte(a) for a in range(page_start, page_end + 1))
            writes = tuple(
                (address - base, chunk) for address, chunk in runs(chosen, MAX_DATA)
            )
            pages.append(Page(number, page_start, len(data), writes, checksum8(data)))
        if pages:
            cluster_start = max(base, start)
            data = bytes(
                byte(a) for a in range(cluster_start, min(base + size, end + 1))
            )
            clusters.append(
                Cluster(cluster_start, len(data), checksum16(data), tuple(pages))
            )
    return tuple(clusters)


def runs(data: Mapping[int, int], limit: int | None = None) -> list[tuple[int, bytes]]:
    """``data`` as runs of consecutive addresses, of at most ``limit`` bytes each."""
    result: list[tuple[int, bytearray]] = []
    for address in sorted(data):
        if (
            result
            and result[-1][0] + len(result[-1][1]) == address
            and (limit is None or len(result[-1][1]) < limit)
        ):
            result[-1][1].append(data[address])
        else:
            result.append((address, bytearray((data[address],))))
    return [(address, bytes(chunk)) for address, chunk in result]


class Bootloader:
    """The commands of the bootloader over ``transport``.

    A failed write or read is tried :data:`MAX_REPEAT` times. After a failure, ``sleep``
    waits a pause and ``reconnect`` opens the connection again (a transport closes it
    after an unacknowledged frame) and returns the new transport.
    """

    def __init__(
        self,
        transport: Transport,
        *,
        reconnect: Callable[[], Awaitable[Transport]] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.transport = transport
        self._reconnect = reconnect
        self._sleep = sleep

    async def _recover(self, pause: float) -> None:
        await self._sleep(pause)
        if self._reconnect is None:
            return
        try:
            self.transport = await self._reconnect()
        except _TRANSPORT_ERRORS as exc:
            raise BootloaderError(
                f"The connection could not be opened again: {exc}"
            ) from exc

    async def _retry[T](self, what: str, operation: Callable[[], Awaitable[T]]) -> T:
        failure: Exception | None = None
        for attempt in range(MAX_REPEAT):
            if attempt:
                await self._recover(_ERROR_PAUSE)
            try:
                return await operation()
            except _TRANSPORT_ERRORS as exc:
                failure = exc
                logger.warning(
                    "bootloader: %s failed (try %d of %d): %s",
                    what,
                    attempt + 1,
                    MAX_REPEAT,
                    exc,
                )
        raise BootloaderError(
            f"The bootloader did not answer ({what}): {failure}"
        ) from failure

    async def _command(self, what: str, code: int, payload: bytes = b"") -> None:
        frame = bytes((_FRAME_START, code)) + payload
        logger.debug("bootloader: %s [%s]", what, frame.hex(" "))
        await self._retry(
            what, lambda: self.transport.write_user_memory(COMMAND_BUFFER, frame)
        )

    async def _response(self, what: str, size: int) -> bytes:
        response = await self._retry(
            f"{what} response",
            lambda: self.transport.read_user_memory(RESPONSE_BUFFER, size),
        )
        logger.debug("bootloader: %s -> %s", what, response.hex(" "))
        return response

    async def system_info(self) -> SystemInfo:
        await self._command("SystemInfo", 0x40)
        return SystemInfo(*struct.unpack(">3H", await self._response("SystemInfo", 6)))

    async def application_stop(self) -> None:
        await self._command("ApplicationStop", 0x41)

    async def application_start(self) -> None:
        await self._command("ApplicationStart", 0x42)

    async def watchdog_retrigger(self, value: int = 0xFF) -> None:
        await self._command("WatchdogRetrigger", 0x43, bytes((value,)))

    async def checksum(self, start: int, size: int) -> int:
        """The device's 16-bit checksum of ``size`` bytes from ``start`` (0xAA44: not
        ready yet)."""
        await self._command("ChecksumGet", 0x44, _put3(start) + _put3(size))
        return int.from_bytes(await self._response("ChecksumGet", 2), "big")

    async def download_start(self, start: int, size: int, fill: int) -> None:
        await self._command(
            "DownloadStart", 0x45, _put3(start) + _put3(size) + bytes((_INIT, fill))
        )

    async def download_stop(self) -> None:
        await self._command("DownloadStop", 0x46)

    async def select_device(self, device: int) -> None:
        await self._command(f"SelectDevice {device}", 0x49, device.to_bytes(2, "big"))

    async def select_memory(self, memory: MemoryType) -> None:
        await self._command(f"SelectMemory {memory.name}", 0x4A, bytes((memory,)))

    async def read_project_id(self) -> int:
        await self._command("ProjectIdRead", 0x4E)
        return int.from_bytes(await self._response("ProjectIdRead", 4), "big")

    async def write_project_id(self, value: int) -> None:
        await self._command("ProjectIdWrite", 0x4F, value.to_bytes(4, "big"))

    async def read(self, address: int, size: int) -> bytes:
        """DataRead: ``size`` bytes from ``address`` of the selected device and memory."""
        result = bytearray()
        while len(result) < size:
            at = address + len(result)
            count = min(MAX_DATA, size - len(result))
            result += await self._retry(
                f"DataRead {at:#07x}", partial(self._read_chunk, at, count)
            )
        return bytes(result)

    async def _read_chunk(self, address: int, size: int) -> bytes:
        return await self.transport.read_user_memory(address, size)

    async def write(self, address: int, data: bytes) -> None:
        """DataWrite: ``data`` at ``address`` of the selected device and memory."""
        await self._retry(
            f"DataWrite {address:#07x}",
            lambda: self.transport.write_user_memory(address, data),
        )

    async def transfer(
        self,
        clusters: Sequence[Cluster],
        fill: int,
        page_sent: Callable[[Page], None] | None = None,
    ) -> None:
        """Program ``clusters`` into the selected device and memory; ``fill`` is the byte the
        bytes not sent hold."""
        for cluster in clusters:
            logger.info(
                "bootloader: cluster %#07x+%#x, %d page(s)",
                cluster.start,
                cluster.size,
                len(cluster.pages),
            )
            await self.download_start(cluster.start, cluster.size, fill)
            for page in cluster.pages:
                await self._send_page(page)
                if page_sent is not None:
                    page_sent(page)
            await self.download_stop()
            await self._check_cluster(cluster)

    async def _send_page(self, page: Page) -> None:
        commit = bytes((_FRAME_START, page.checksum))
        failure: Exception | None = None
        for attempt in range(MAX_REPEAT):
            try:
                for offset, data in page.writes:
                    await self.transport.write_user_memory(offset, data)
                await self.transport.write_user_memory(
                    COMMIT_AREA + page.number, commit, verify=True
                )
            except _TRANSPORT_ERRORS as exc:
                failure = exc
                logger.warning(
                    "bootloader: page %#07x not accepted (try %d of %d): %s",
                    page.start,
                    attempt + 1,
                    MAX_REPEAT,
                    exc,
                )
                await self._recover(_PAGE_ERROR_PAUSE)
                continue
            logger.debug(
                "bootloader: page %#07x+%#x committed, checksum %#04x",
                page.start,
                page.size,
                page.checksum,
            )
            await self._sleep(_PAGE_PAUSE)
            return
        raise PageChecksumError(
            f"The device did not accept the page at {page.start:#07x} after "
            f"{MAX_REPEAT} tries: {failure}"
        ) from failure

    async def _check_cluster(self, cluster: Cluster) -> None:
        for _ in range(_CHECKSUM_READS):
            value = await self.checksum(cluster.start, cluster.size)
            if value == cluster.checksum:
                return
            if value != _NOT_READY:
                raise BootloaderError(
                    f"The checksum of {cluster.start:#07x}+{cluster.size:#x} differs: "
                    f"expected {cluster.checksum:#06x}, the device has {value:#06x}"
                )
        raise BootloaderError(
            f"The bootloader did not finish the checksum of {cluster.start:#07x}+"
            f"{cluster.size:#x}"
        )


def _put3(value: int) -> bytes:
    return value.to_bytes(3, "big")
