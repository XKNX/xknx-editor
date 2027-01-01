"""A preview tells when the device has too little room for what the download writes: the
download is refused then, so what it would write there is no mere difference."""

from __future__ import annotations

from typing import cast

import pytest
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import Telegram
from xknx.telegram.apci import (
    APCI,
    MemoryWrite,
    PropertyDescriptionRead,
    PropertyValueRead,
    PropertyValueWrite,
)

from xknxeditor.download.errors import TooManyEntries
from xknxeditor.download.image import DownloadImage, MemorySegment, PropertyValue
from xknxeditor.download.preflight import ExceededCapacity, PreflightReport
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import ConnectionManager
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import LdCtrlCompareProp
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp

from .conftest import FakeDevice
from .procedure_support import _ADDRESS_TABLE_TYPE, _application, _device, _FakeManager

_IMAGE = DownloadImage(
    segments=(MemorySegment(address=0x4000, data=b"\x11\x22"),),
    properties=(PropertyValue(1, 53, 0, b"\x01\x02\x03", element_size=1),),
    capacity_properties=frozenset({(1, 53)}),
)


def _write(
    data: bytes, *, start: int = 1, index: int = 1, pid: int = 53
) -> LdCtrlWriteProp:
    return LdCtrlWriteProp(
        obj_idx=index,
        prop_id=pid,
        start_element=start,
        count=len(data),
        verify=False,
        inline_data=data,
    )


_FLAGS = _write(b"\x01\x02\x03")
_MEMORY = LdCtrlWriteMem(address=0x4000, size=2, verify=False, inline_data=None)
_OTHER = _write(b"\x07", index=4, pid=50)


def _holding(capacity: int, device: FakeDevice | None = None) -> FakeDevice:
    device = device or _device()
    device.property_element_sizes[1, 53] = 1
    device.property_max_counts[1, 53] = capacity
    device.properties[1, 53] = b"\x01\x02\x03"[:capacity]
    device.properties[4, 50] = b"\x06"
    device.memory.update({0x4000: 0x11, 0x4001: 0x00})
    return device


def _runner(
    device: FakeDevice,
    *controls: object,
    image: DownloadImage = _IMAGE,
    scope: DownloadScope = DownloadScope.FULL,
) -> tuple[LoadProcedureRunner, _FakeManager]:
    manager = _FakeManager(device)
    runner = LoadProcedureRunner(
        _application(*controls),
        image,
        connection_manager=cast("ConnectionManager", manager),
        controls=list(controls),
        scope=scope,
    )
    return runner, manager


async def _preview(device: FakeDevice, *controls: object) -> PreflightReport:
    runner, manager = _runner(device, *controls)
    report = await runner.preflight()
    assert manager.closes >= 1
    _assert_nothing_written(device)
    return report


def _assert_nothing_written(device: FakeDevice) -> None:
    assert not any(isinstance(s, MemoryWrite | PropertyValueWrite) for s in device.sent)


def _descriptions(device: FakeDevice) -> list[tuple[int, int]]:
    return [
        (s.object_index, s.property_id)
        for s in device.sent
        if isinstance(s, PropertyDescriptionRead)
    ]


async def test_a_property_that_is_exactly_full_is_compared() -> None:
    device = _holding(3)
    report = await _preview(device, _FLAGS)
    assert report.exceeded_capacities == ()
    (prop,) = report.properties
    assert (prop.current, prop.changed) == (b"\x01\x02\x03", False)
    assert not report.incomplete and "refused" not in report.summary()


async def test_what_the_device_has_no_room_for_is_told_as_a_refusal() -> None:
    device = _holding(2)
    controls = (
        LdCtrlUnload(obj_type=_ADDRESS_TABLE_TYPE, occurrence=0),
        _FLAGS,
        _MEMORY,
        _OTHER,
    )
    report = await _preview(device, *controls)
    (exceeded,) = report.exceeded_capacities
    assert exceeded == ExceededCapacity(1, 53, planned=3, capacity=2)
    # The rest is compared as ever, and nothing is made up about the elements it lacks.
    assert [(p.object_index, p.property_id) for p in report.properties] == [(4, 50)]
    assert report.properties[0].changed
    assert [s.changed_bytes for s in report.segments] == [1]
    assert report.incomplete
    assert not any(
        isinstance(s, PropertyValueRead) and (s.object_index, s.property_id) == (1, 53)
        for s in device.sent
    )
    told = "holds at most 2 elements in object 1 property 53, the download writes 3"
    assert f"  download refused: the device {told}" in report.summary().splitlines()

    # The download says the same, and writes nothing either.
    device = _holding(2)
    runner, _ = _runner(device, *controls)
    with pytest.raises(TooManyEntries, match=told):
        await runner.run()
    _assert_nothing_written(device)


async def test_the_writes_that_fit_are_still_compared() -> None:
    """Written in parts, only the one past the end is left out; the largest one is told."""
    device = _holding(2)
    device.properties[1, 53] = b"\x01\x09"
    report = await _preview(
        device,
        _write(b"\x01\x02"),
        _write(b"\x04\x05", start=4),
        _write(b"\x03", start=3),
    )
    (prop,) = report.properties
    assert (prop.current, prop.planned) == (b"\x01\x09", b"\x01\x02")
    assert report.exceeded_capacities == (ExceededCapacity(1, 53, 5, 2),)
    assert _descriptions(device).count((1, 53)) == 1


async def test_a_compare_after_the_write_left_out_does_not_end_the_preview() -> None:
    compare = LdCtrlCompareProp(
        obj_idx=1, prop_id=53, start_element=1, count=1, inline_data=b"\x55"
    )
    report = await _preview(_holding(2), _FLAGS, compare, _MEMORY)
    assert report.exceeded_capacities and report.segments


async def test_a_property_described_with_no_maximum_is_compared_unchecked() -> None:
    device = _holding(3)
    device.property_max_counts[1, 53] = 0
    report = await _preview(device, _FLAGS)
    assert report.exceeded_capacities == ()
    assert [p.changed for p in report.properties] == [False]


async def test_the_description_is_read_only_where_a_capacity_counts() -> None:
    device = _holding(3)
    await _preview(device, _FLAGS)
    checked = _descriptions(device).count((1, 53))

    device = _holding(2)
    image = DownloadImage(_IMAGE.segments, _IMAGE.properties)
    runner, _ = _runner(device, _FLAGS, image=image)
    assert (await runner.preflight()).exceeded_capacities == ()
    assert _descriptions(device).count((1, 53)) == checked - 1

    # Another property than the image names, and a download that does not write it.
    device = _holding(2)
    assert (await _preview(device, _MEMORY, _OTHER)).exceeded_capacities == ()
    assert (1, 53) not in _descriptions(device)


async def test_the_connection_is_closed_when_the_description_gets_no_answer() -> None:
    class Silent(FakeDevice):
        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if isinstance(payload, PropertyDescriptionRead):
                self.sent.append(payload)
                raise ManagementConnectionTimeout("no answer")
            return await super().request(payload, expected)

    types = {0: 0, 1: _ADDRESS_TABLE_TYPE}
    device = _holding(2, Silent(object_types=types, descriptor=0x07B0))
    runner, manager = _runner(device, _FLAGS, _MEMORY)
    with pytest.raises(ManagementConnectionTimeout):
        await runner.preflight()
    assert manager.closes >= 1
    _assert_nothing_written(device)
