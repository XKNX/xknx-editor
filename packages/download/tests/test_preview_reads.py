"""A preview that finds octets of a run differ reads only those again, to tell the octets the
device's firmware rewrites from a real difference."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknx.telegram.apci import MemoryExtendedRead, MemoryRead

from xknxeditor.download.image import (
    DownloadImage,
    MemorySegment,
    ObjectMemorySegment,
)
from xknxeditor.download.preflight import memory_key
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import (
    LdCtrlWriteRelMem,
)

from .conftest import FakeDevice
from .test_group_communication import MAPPING
from .test_preflight import _application

if TYPE_CHECKING:
    from xknx.telegram import Telegram
    from xknx.telegram.apci import APCI

_BASE = 0x4000


def _runner(
    device: FakeDevice,
    data: bytes,
    *,
    extended: bool = False,
    max_apdu_length: int = 15,
    apdu_overhead: int = 0,
) -> LoadProcedureRunner:
    programmer = DeviceProgrammer(
        device, max_apdu_length=max_apdu_length, apdu_overhead=apdu_overhead
    )
    programmer.extended_memory = extended
    control = LdCtrlWriteRelMem(obj_idx=4, offset=0, size=len(data), verify=True)
    image = DownloadImage(
        segments=(),
        properties=(),
        application_segments=(
            ObjectMemorySegment(4, MemorySegment(0, data, mask=b"\xff" * len(data))),
        ),
    )
    return LoadProcedureRunner(
        _application(control),
        image,
        programmer,
        controls=[control],
        object_types=MAPPING,
        scope=DownloadScope.PARAMETERS,
    )


def _device(
    data: bytes, base: int = _BASE, cls: type[FakeDevice] = FakeDevice
) -> FakeDevice:
    device = cls(dict(MAPPING), 0x07B0)
    device.table_references[4] = base
    device.memory.update({base + i: b for i, b in enumerate(data)})
    return device


def _reads(device: FakeDevice) -> list[tuple[int, int]]:
    return [(p.address, p.count) for p in device.sent if isinstance(p, MemoryRead)]


async def test_a_difference_is_read_again_alone() -> None:
    data = bytes(range(1, 25))
    device = _device(data)
    device.memory[_BASE + 20] = 0x99

    report = await _runner(device, data).preflight()

    assert _reads(device) == [(_BASE, 12), (_BASE + 12, 12), (_BASE + 20, 1)]
    assert _BASE + 20 not in report.device_written


async def test_differences_in_one_telegram_are_read_again_together() -> None:
    data = bytes(range(1, 13))
    device = _device(data)
    device.memory[_BASE] = device.memory[_BASE + 11] = 0x99

    await _runner(device, data).preflight()

    assert _reads(device) == [(_BASE, 12), (_BASE, 12)]


async def test_differences_are_read_again_in_the_block_the_device_serves() -> None:
    data = bytes(range(1, 25))
    device = _device(data)
    device.memory_read_zero_above = 6
    device.memory[_BASE] = device.memory[_BASE + 23] = 0x99

    await _runner(device, data).preflight()

    assert _reads(device)[-2:] == [(_BASE, 1), (_BASE + 23, 1)]


async def test_a_run_read_with_the_extended_service_is_read_again_with_it() -> None:
    # The run reaches above 64 KiB; its first octet alone would be read with A_Memory_Read.
    data = bytes(range(1, 17))
    device = _device(data, base=0xFFF8)
    device.memory[0xFFF8] = 0x99

    await _runner(device, data, extended=True).preflight()

    reads = [
        (p.address, p.count) for p in device.sent if isinstance(p, MemoryExtendedRead)
    ]
    assert not _reads(device)
    assert reads[: len(reads) // 2] == reads[len(reads) // 2 :]
    assert reads[0][0] == 0xFFF8


async def test_a_run_without_differences_passes_without_extended_room() -> None:
    # A secured session leaves the extended service no room; the run is read without it.
    data = bytes(range(1, 9))
    device = _device(data)

    report = await _runner(
        device, data, extended=True, max_apdu_length=18, apdu_overhead=13
    ).preflight()

    assert [segment.current for segment in report.segments] == [data]


class _Rewriting(FakeDevice):
    """A device whose firmware changes an octet between two reads."""

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        telegram = await super().request(payload, expected)
        if isinstance(payload, MemoryRead):
            self.memory[_BASE + 20] = self.memory[_BASE + 20] + 1
        return telegram


async def test_an_octet_the_device_rewrites_is_its_own() -> None:
    data = bytes(range(1, 25))
    device = _device(data, cls=_Rewriting)

    report = await _runner(device, data).preflight()

    assert _BASE + 20 in report.device_written


async def test_each_difference_read_again_is_compared_with_its_own_octet() -> None:
    data = bytes(range(1, 25))
    device = _device(data, cls=_Rewriting)
    device.memory[_BASE + 2] = 0x99

    report = await _runner(device, data).preflight()

    assert _reads(device)[-2:] == [(_BASE + 2, 1), (_BASE + 20, 1)]
    assert {
        key for key in report.device_written if _BASE <= key < _BASE + len(data)
    } == {_BASE + 20}


async def test_a_relative_run_keeps_its_place_in_the_segment() -> None:
    # The address is the device's own; the product knows the octet by object and offset.
    data = bytes(range(1, 13))
    device = _device(data)
    device.memory[_BASE + 5] = 0x99

    (segment,) = (await _runner(device, data).preflight()).segments

    assert segment.memory_key(5) == _BASE + 5
    assert segment.parameter_key(5) == memory_key(5, relative_object=4)


def test_the_segments_of_two_objects_and_the_memory_have_keys_of_their_own() -> None:
    keys = {
        memory_key(5),
        memory_key(5, user=True),
        memory_key(5, filter_table=True),
        *(memory_key(5, relative_object=index) for index in range(16)),
    }
    assert len(keys) == 19
