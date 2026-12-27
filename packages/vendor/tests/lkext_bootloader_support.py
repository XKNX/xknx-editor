import struct
from collections import defaultdict

from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout

from xknxeditor.download.errors import CompareMismatch, MemoryWriteNotAcknowledged
from xknxeditor.vendor.lkext.bootloader import (
    COMMAND_BUFFER,
    COMMIT_AREA,
    RESPONSE_BUFFER,
    MemoryType,
    checksum8,
    checksum16,
)

ERASED = 0x5A


class FakeEcon1Device:
    """A BCU with the econ1 bootloader behind its user memory.

    The command buffer, the response buffer and the page commits work as the bootloader
    does; DownloadStart fills the cluster with the fill byte, a commit with the right
    checksum programs the page. Faults: ``fail_writes`` / ``fail_reads`` user-memory
    services fail, ``drop_window_writes`` page data writes are lost, ``not_ready``
    checksum requests answer 0xAA44, ``checksum_offset`` corrupts the device's checksum and
    ``wrong_checksums`` that of the clusters starting there once; ``fail_window_writes`` page
    data writes are not acknowledged, after which ``close_on_failure`` closes the
    connection until :meth:`reconnect`; writes to ``stuck_bcu`` addresses are lost.
    """

    def __init__(
        self,
        *,
        mask: int = 0x0012,
        manufacturer: int = 0x08,
        system: tuple[int, int, int] = (0x0104, 0x0042, 0x020A),
        project_id: int = 0x01020304,
        cluster_size: int = 0x100,
        page_size: int = 0x100,
    ) -> None:
        self.mask = mask
        self.bcu = bytearray([ERASED]) * 0x200
        self.bcu[0x0104] = manufacturer
        self.system = system
        self.project_id = project_id
        self.project_ids: list[int] = []
        self.memories: defaultdict[tuple[int, int], dict[int, int]] = defaultdict(dict)
        self.cluster_size = cluster_size
        self.page_size = page_size
        self.device: int | None = None
        self.memory: int | None = None
        self.cluster: tuple[int, int, int, bytearray] | None = None
        self.commit_area = bytearray(0x100)
        self.response = b""
        self.commands: list[bytes] = []
        self.log: list[tuple[str, int, bytes | int]] = []
        self.fail_writes = 0
        self.fail_reads = 0
        self.drop_window_writes = 0
        self.fail_window_writes = 0
        self.wrong_checksums: set[int] = set()
        self.stuck_bcu: set[int] = set()
        self.close_on_failure = False
        self.closed = False
        self.reconnects = 0
        self.not_ready = 0
        self.checksum_offset = 0
        self.running = True

    def memory_bytes(self, device: int, memory: int, start: int, size: int) -> bytes:
        cells = self.memories[device, memory]
        return bytes(cells.get(a, ERASED) for a in range(start, start + size))

    def store(self, device: int, memory: int, address: int, data: bytes) -> None:
        cells = self.memories[device, memory]
        for i, value in enumerate(data):
            cells[address + i] = value

    async def reconnect(self) -> "FakeEcon1Device":
        self.reconnects += 1
        self.closed = False
        return self

    def _check_open(self) -> None:
        if self.closed:
            raise ManagementConnectionRefused("Management connection is closed.")

    async def read_device_descriptor(self) -> int:
        return self.mask

    async def read_memory(self, address: int, size: int) -> bytes:
        self.log.append(("memory read", address, size))
        return bytes(self.bcu[address : address + size])

    async def write_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None:
        self.log.append(("memory write", address, data))
        for i, value in enumerate(data):
            if address + i not in self.stuck_bcu:
                self.bcu[address + i] = value
        if verify and await self.read_memory(address, len(data)) != data:
            raise CompareMismatch(f"memory verification failed at {address:#06x}")

    async def read_user_memory(self, address: int, size: int) -> bytes:
        self.log.append(("read", address, size))
        self._check_open()
        if self.fail_reads:
            self.fail_reads -= 1
            raise ManagementConnectionTimeout("no response")
        if address == RESPONSE_BUFFER:
            assert size == len(self.response)
            return self.response
        if COMMIT_AREA <= address < RESPONSE_BUFFER:
            offset = address - COMMIT_AREA
            return bytes(self.commit_area[offset : offset + size])
        assert self.cluster is None and size <= 11
        assert self.device is not None and self.memory is not None
        return self.memory_bytes(self.device, self.memory, address, size)

    async def write_user_memory(
        self, address: int, data: bytes, *, verify: bool = False
    ) -> None:
        self.log.append(("write", address, data))
        self._check_open()
        if self.fail_writes:
            self.fail_writes -= 1
            raise MemoryWriteNotAcknowledged("no acknowledgement")
        assert len(data) <= 11
        if address == COMMAND_BUFFER:
            self._command(data)
        elif COMMIT_AREA <= address < RESPONSE_BUFFER:
            self._commit(address - COMMIT_AREA, data)
        elif self.cluster is not None:
            _base, _start, _size, buffer = self.cluster
            assert address + len(data) <= self.cluster_size
            if self.fail_window_writes:
                self.fail_window_writes -= 1
                self.closed = self.close_on_failure
                raise MemoryWriteNotAcknowledged("no acknowledgement")
            if self.drop_window_writes:
                self.drop_window_writes -= 1
            else:
                buffer[address : address + len(data)] = data
        else:
            assert self.device is not None and self.memory is not None
            self.store(self.device, self.memory, address, data)
        if verify and await self.read_user_memory(address, len(data)) != data:
            raise CompareMismatch(f"user memory verification failed at {address:#07x}")

    def _commit(self, number: int, data: bytes) -> None:
        assert self.cluster is not None and self.device is not None
        assert self.memory is not None
        base, start, size, buffer = self.cluster
        page_start = max(base + number * self.page_size, start)
        page_end = min(base + (number + 1) * self.page_size, start + size)
        page = bytes(buffer[page_start - base : page_end - base])
        if data == bytes((0xAA, checksum8(page))):
            self.store(self.device, self.memory, page_start, page)
            self.commit_area[number : number + 2] = data
        else:
            self.commit_area[number : number + 2] = b"\x00\x00"

    def _command(self, frame: bytes) -> None:
        self.commands.append(frame)
        assert frame[0] == 0xAA
        code, payload = frame[1], frame[2:]
        match code:
            case 0x40:
                assert not payload
                self.response = struct.pack(">3H", *self.system)
            case 0x41 | 0x42:
                assert not payload
                self.running = code == 0x42
            case 0x43:
                assert payload == b"\xff"
            case 0x44:
                start, size = _get3(payload, 0), _get3(payload, 3)
                assert len(payload) == 6
                assert self.device is not None and self.memory is not None
                if self.not_ready:
                    self.not_ready -= 1
                    self.response = b"\xaa\x44"
                else:
                    data = self.memory_bytes(self.device, self.memory, start, size)
                    value = (checksum16(data) + self.checksum_offset) & 0xFFFF
                    if start in self.wrong_checksums:
                        self.wrong_checksums.discard(start)
                        value ^= 0x0101
                    self.response = value.to_bytes(2, "big")
            case 0x45:
                assert len(payload) == 8 and payload[6] == 1
                assert self.device is not None and self.memory is not None
                start, size, fill = _get3(payload, 0), _get3(payload, 3), payload[7]
                base = start // self.cluster_size * self.cluster_size
                assert start + size <= base + self.cluster_size
                self.store(self.device, self.memory, start, bytes([fill]) * size)
                buffer = bytearray([fill]) * self.cluster_size
                self.cluster = (base, start, size, buffer)
            case 0x46:
                assert not payload and self.cluster is not None
                self.cluster = None
            case 0x49:
                assert len(payload) == 2
                self.device = int.from_bytes(payload, "big")
            case 0x4A:
                assert len(payload) == 1 and payload[0] in tuple(MemoryType)
                self.memory = payload[0]
            case 0x4E:
                assert not payload
                self.response = self.project_id.to_bytes(4, "big")
            case 0x4F:
                assert len(payload) == 4
                self.project_id = int.from_bytes(payload, "big")
                self.project_ids.append(self.project_id)
            case _:
                raise AssertionError(f"unexpected command {frame.hex(' ')}")


def _get3(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 3], "big")


class Pauses(list[float]):
    async def __call__(self, seconds: float) -> None:
        self.append(seconds)
