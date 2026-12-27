"""The econ1 bootloader: frames, data reads and writes, the cluster/page engine, checksums
and retries, against a device simulated at byte level."""

import pytest
from xknx.exceptions import ManagementConnectionRefused

from packages.vendor.tests.lkext_bootloader_support import (
    ERASED,
    FakeEcon1Device,
    Pauses,
)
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
