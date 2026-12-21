"""The econ1 bootloader: frames, data reads and writes, the cluster/page engine, checksums
and retries, against a device simulated at byte level."""

import struct
from collections import defaultdict

import pytest
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout

from xknxeditor.download.errors import CompareMismatch, MemoryWriteNotAcknowledged
from xknxeditor.vendor.lkext.bootloader import (
    COMMAND_BUFFER,
    COMMIT_AREA,
    RESPONSE_BUFFER,
    Bootloader,
    BootloaderError,
    MemoryType,
    PageChecksumError,
    SystemInfo,
    checksum8,
    checksum16,
    plan_clusters,
    runs,
)
from xknxeditor.vendor.lkext.records import LkExtError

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


def _bootloader(device: FakeEcon1Device) -> tuple[Bootloader, Pauses]:
    pauses = Pauses()
    return Bootloader(device, sleep=pauses), pauses


def test_checksums_cover_every_byte():
    assert checksum8(b"") == 0xFF
    assert checksum8(b"\x01\x02") == 0xFC
    assert checksum8(bytes([0xFF]) * 0x100) == 0xFF
    assert checksum16(bytes([0xFF]) * 0x100) == 0x00FF
    assert checksum16(b"\x01\x02") == 0xFFFC


def test_runs_split_at_gaps_and_at_the_limit():
    data = {a: a & 0xFF for a in (*range(0x10, 0x28), 0x30, 0x31)}
    assert runs(data, 11) == [
        (0x10, bytes(range(0x10, 0x1B))),
        (0x1B, bytes(range(0x1B, 0x26))),
        (0x26, b"\x26\x27"),
        (0x30, b"\x30\x31"),
    ]
    assert runs(data) == [(0x10, bytes(range(0x10, 0x28))), (0x30, b"\x30\x31")]


def test_clusters_are_aligned_clipped_and_hold_only_what_differs():
    image = {
        **{0x0105 + i: i + 1 for i in range(13)},
        0x0130: 0xFF,
        0x0190: 0x42,
        0x0250: 0xFF,
        0x02F4: 0x07,
    }
    clusters = plan_clusters(image, 0x0102, 0x02F4, 0xFF, 2, 0x80)

    def data(start: int, size: int) -> bytes:
        return bytes(image.get(a, 0xFF) for a in range(start, start + size))

    assert [(c.start, c.size) for c in clusters] == [(0x0102, 0xFE), (0x0200, 0xF5)]
    first, second = clusters
    assert first.checksum == checksum16(data(0x0102, 0xFE))
    assert [(p.number, p.start, p.size) for p in first.pages] == [
        (0, 0x0102, 0x7E),
        (1, 0x0180, 0x80),
    ]
    # Offsets count from the aligned cluster, a byte equal to the fill is not sent.
    assert first.pages[0].writes == (
        (0x05, bytes(range(1, 12))),
        (0x10, b"\x0c\x0d"),
    )
    assert first.pages[0].checksum == checksum8(data(0x0102, 0x7E))
    assert first.pages[1].writes == ((0x90, b"\x42"),)
    assert [(p.number, p.start, p.size) for p in second.pages] == [(1, 0x0280, 0x75)]
    assert second.pages[0].writes == ((0xF4, b"\x07"),)
    assert first.octets == 14 and second.octets == 1


def test_every_byte_sends_whole_pages():
    clusters = plan_clusters({0x10: 0x01}, 0x00, 0x1FF, 0x00, 1, 0x100, every_byte=True)
    assert [(c.start, c.size, len(c.pages)) for c in clusters] == [
        (0x000, 0x100, 1),
        (0x100, 0x100, 1),
    ]
    page = clusters[1].pages[0]
    assert [offset for offset, _ in page.writes] == list(range(0, 0x100, 11))
    assert sum(len(chunk) for _, chunk in page.writes) == 0x100
    assert page.checksum == checksum8(bytes(0x100))
    assert plan_clusters({0x10: 0x00}, 0x00, 0x1FF, 0x00, 1, 0x100) == ()


@pytest.mark.parametrize("geometry", [(0, 0x100), (1, 0), (0x100, 0x10), (2, 0x8001)])
def test_an_unsupported_geometry_is_refused(geometry):
    with pytest.raises(LkExtError, match="geometry"):
        plan_clusters({}, 0, 0xFF, 0xFF, *geometry)


async def test_commands_are_frames_in_the_command_buffer():
    device = FakeEcon1Device(project_id=0x89ABCDEF)
    bootloader, _ = _bootloader(device)
    assert await bootloader.system_info() == SystemInfo(0x0104, 0x0042, 0x020A)
    await bootloader.application_stop()
    await bootloader.application_start()
    await bootloader.watchdog_retrigger()
    await bootloader.select_device(1)
    await bootloader.select_memory(MemoryType.EEPROM)
    assert await bootloader.read_project_id() == 0x89ABCDEF
    await bootloader.write_project_id(0x12345678)
    await bootloader.download_start(0x12300, 0x100, 0x00)
    await bootloader.download_stop()
    assert await bootloader.checksum(0x10000, 0x100) == checksum16(
        bytes([ERASED]) * 0x100
    )
    assert [frame.hex(" ") for frame in device.commands] == [
        "aa 40",
        "aa 41",
        "aa 42",
        "aa 43 ff",
        "aa 49 00 01",
        "aa 4a 02",
        "aa 4e",
        "aa 4f 12 34 56 78",
        "aa 45 01 23 00 00 01 00 01 00",
        "aa 46",
        "aa 44 01 00 00 00 01 00",
    ]
    assert device.log[:2] == [
        ("write", COMMAND_BUFFER, b"\xaa\x40"),
        ("read", RESPONSE_BUFFER, 6),
    ]


async def test_data_is_read_in_chunks_and_written_in_the_selected_memory():
    device = FakeEcon1Device()
    device.store(0, MemoryType.FLASH, 0x6000, bytes(range(0x34)))
    bootloader, _ = _bootloader(device)
    await bootloader.select_device(0)
    await bootloader.select_memory(MemoryType.FLASH)
    device.log.clear()
    assert await bootloader.read(0x6000, 0x34) == bytes(range(0x34))
    assert device.log == [
        ("read", 0x6000 + offset, min(11, 0x34 - offset))
        for offset in range(0, 0x34, 11)
    ]
    await bootloader.write(0x0002, b"\x01\x02\x03\x04")
    assert device.memory_bytes(0, MemoryType.FLASH, 0x0002, 4) == b"\x01\x02\x03\x04"


async def test_a_failed_command_or_read_is_tried_again_after_a_pause():
    device = FakeEcon1Device()
    bootloader, pauses = _bootloader(device)
    device.fail_writes = 2
    await bootloader.watchdog_retrigger()
    assert device.commands == [b"\xaa\x43\xff"]
    assert pauses == [1.0, 1.0]
    pauses.clear()
    device.fail_reads = 1
    assert (await bootloader.system_info()).firmware == 0x020A
    assert device.commands[-1] == b"\xaa\x40" and pauses == [1.0]


async def test_a_command_fails_after_three_tries():
    device = FakeEcon1Device()
    bootloader, pauses = _bootloader(device)
    device.fail_writes = 3
    with pytest.raises(BootloaderError, match=r"did not answer \(ApplicationStop\)"):
        await bootloader.application_stop()
    assert pauses == [1.0, 1.0] and not device.commands
    device.fail_reads = 3
    with pytest.raises(BootloaderError, match="ProjectIdRead response"):
        await bootloader.read_project_id()


def _image() -> dict[int, int]:
    return {
        **{0x10010 + i: i + 1 for i in range(30)},
        0x10050: 0x99,
        0x10180: 0x01,
    }


async def _prepared(device: FakeEcon1Device) -> tuple[Bootloader, Pauses]:
    bootloader, pauses = _bootloader(device)
    await bootloader.select_device(1)
    await bootloader.select_memory(MemoryType.FLASH)
    return bootloader, pauses


async def test_clusters_are_programmed_page_by_page():
    device = FakeEcon1Device()
    bootloader, pauses = await _prepared(device)
    image = _image()
    clusters = plan_clusters(image, 0x10000, 0x101FF, 0x00, 1, 0x100)
    sent = []
    device.log.clear()
    await bootloader.transfer(clusters, 0x00, sent.append)
    assert sent == [cluster.pages[0] for cluster in clusters]
    assert device.memory_bytes(1, MemoryType.FLASH, 0x10000, 0x200) == bytes(
        image.get(a, 0) for a in range(0x10000, 0x10200)
    )
    page = clusters[0].pages[0]
    assert device.log[:8] == [
        ("write", COMMAND_BUFFER, bytes.fromhex("aa45010000000100 0100")),
        ("write", 0x10, bytes(range(1, 12))),
        ("write", 0x1B, bytes(range(12, 23))),
        ("write", 0x26, bytes(range(23, 31))),
        ("write", 0x50, b"\x99"),
        ("write", COMMIT_AREA, bytes((0xAA, page.checksum))),
        ("read", COMMIT_AREA, 2),
        ("write", COMMAND_BUFFER, b"\xaa\x46"),
    ]
    assert device.log[8:10] == [
        ("write", COMMAND_BUFFER, bytes.fromhex("aa44010000000100")),
        ("read", RESPONSE_BUFFER, 2),
    ]
    assert pauses == [0.1, 0.1]


async def test_a_page_not_accepted_is_sent_again():
    device = FakeEcon1Device()
    bootloader, pauses = await _prepared(device)
    clusters = plan_clusters(_image(), 0x10000, 0x100FF, 0x00, 1, 0x100)
    device.drop_window_writes = 1
    await bootloader.transfer(clusters, 0x00)
    assert pauses == [7.5, 0.1]
    commits = [entry for entry in device.log if entry[1] == COMMIT_AREA]
    assert len(commits) == 4
    assert device.memory_bytes(1, MemoryType.FLASH, 0x10010, 3) == b"\x01\x02\x03"


async def test_a_page_fails_after_three_tries():
    device = FakeEcon1Device()
    bootloader, pauses = await _prepared(device)
    clusters = plan_clusters(_image(), 0x10000, 0x100FF, 0x00, 1, 0x100)
    device.drop_window_writes = 100
    with pytest.raises(PageChecksumError, match="0x10000 after 3 tries"):
        await bootloader.transfer(clusters, 0x00)
    assert pauses == [7.5, 7.5, 7.5]
    assert b"\xaa\x46" not in device.commands


async def test_a_lost_acknowledgement_fails_the_page_try():
    device = FakeEcon1Device()
    bootloader, pauses = await _prepared(device)
    clusters = plan_clusters(_image(), 0x10000, 0x100FF, 0x00, 1, 0x100)
    device.fail_window_writes = 1
    await bootloader.transfer(clusters, 0x00)
    assert pauses == [7.5, 0.1]
    assert device.memory_bytes(1, MemoryType.FLASH, 0x10050, 1) == b"\x99"


async def test_the_cluster_checksum_is_asked_again_while_not_ready():
    device = FakeEcon1Device()
    bootloader, _ = await _prepared(device)
    clusters = plan_clusters(_image(), 0x10000, 0x100FF, 0x00, 1, 0x100)
    device.not_ready = 3
    await bootloader.transfer(clusters, 0x00)
    assert sum(frame[1] == 0x44 for frame in device.commands) == 4


async def test_the_cluster_checksum_fails_when_never_ready():
    device = FakeEcon1Device()
    bootloader, _ = await _prepared(device)
    clusters = plan_clusters(_image(), 0x10000, 0x100FF, 0x00, 1, 0x100)
    device.not_ready = 12
    with pytest.raises(BootloaderError, match="did not finish the checksum"):
        await bootloader.transfer(clusters, 0x00)
    assert sum(frame[1] == 0x44 for frame in device.commands) == 12


async def test_a_wrong_cluster_checksum_fails():
    device = FakeEcon1Device()
    bootloader, _ = await _prepared(device)
    clusters = plan_clusters(_image(), 0x10000, 0x100FF, 0x00, 1, 0x100)
    device.checksum_offset = 1
    expected = clusters[0].checksum
    with pytest.raises(
        BootloaderError,
        match=f"expected {expected:#06x}, the device has {expected + 1:#06x}",
    ):
        await bootloader.transfer(clusters, 0x00)


async def test_the_pages_of_a_cluster_are_committed_by_their_number():
    device = FakeEcon1Device(page_size=0x80)
    bootloader, _ = await _prepared(device)
    image = {0x10010: 0x01, 0x10090: 0x02, 0x10190: 0x03}
    clusters = plan_clusters(image, 0x10000, 0x101FF, 0x00, 2, 0x80)
    assert [len(c.pages) for c in clusters] == [2, 1]
    await bootloader.transfer(clusters, 0x00)
    commits = [
        entry for entry in device.log if COMMIT_AREA <= entry[1] < RESPONSE_BUFFER
    ]
    assert [(kind, address) for kind, address, _ in commits] == [
        ("write", COMMIT_AREA),
        ("read", COMMIT_AREA),
        ("write", COMMIT_AREA + 1),
        ("read", COMMIT_AREA + 1),
        ("write", COMMIT_AREA + 1),
        ("read", COMMIT_AREA + 1),
    ]
    writes = [
        entry[1:] for entry in device.log if entry[0] == "write" and entry[1] < 0x100
    ]
    assert writes == [(0x10, b"\x01"), (0x90, b"\x02"), (0x90, b"\x03")]
    assert device.memory_bytes(1, MemoryType.FLASH, 0x10000, 0x200) == bytes(
        image.get(a, 0) for a in range(0x10000, 0x10200)
    )


async def test_a_closed_connection_is_opened_again_before_the_next_try():
    device = FakeEcon1Device()
    device.close_on_failure = True
    device.fail_window_writes = 1
    pauses = Pauses()
    bootloader = Bootloader(device, reconnect=device.reconnect, sleep=pauses)
    await bootloader.select_device(1)
    await bootloader.select_memory(MemoryType.FLASH)
    await bootloader.transfer(plan_clusters(_image(), 0x10000, 0x100FF, 0, 1, 0x100), 0)
    assert device.reconnects == 1 and pauses == [7.5, 0.1]
    device.closed = True
    await bootloader.watchdog_retrigger()
    assert device.reconnects == 2


async def test_without_reconnect_a_closed_connection_fails_every_try():
    device = FakeEcon1Device()
    bootloader, _ = await _prepared(device)
    device.close_on_failure = True
    device.fail_window_writes = 1
    with pytest.raises(PageChecksumError, match="closed"):
        await bootloader.transfer(
            plan_clusters(_image(), 0x10000, 0x100FF, 0, 1, 0x100), 0
        )


async def test_a_failed_reconnect_fails_the_command():
    device = FakeEcon1Device()

    async def reconnect() -> FakeEcon1Device:
        raise ManagementConnectionRefused("no connection")

    bootloader = Bootloader(device, reconnect=reconnect, sleep=Pauses())
    device.fail_writes = 1
    with pytest.raises(BootloaderError, match="could not be opened again"):
        await bootloader.application_stop()
