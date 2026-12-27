"""A preview names what it could not compare: without that, a device could seem to match
although it keeps a property to itself or its memory ends early."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    MemoryWrite,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
)

from xknxeditor.download.image import DownloadImage, MemorySegment
from xknxeditor.download.preflight import (
    ByteRange,
    FunctionCall,
    PreflightReport,
    PropertyDiff,
    SegmentDiff,
)
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_invoke_function_prop_t import (
    LdCtrlInvokeFunctionProp,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_read_function_prop_t import (
    LdCtrlReadFunctionProp,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp

from .conftest import FakeDevice
from .preflight_support import _application
from .preview_reads_support import _BASE, _device
from .preview_reads_support import _runner as _relative_runner


class _RefusesProperty(FakeDevice):
    """Answers a read of property 51 of object 5 with no elements, as for a missing one."""

    def __init__(self, object_types: dict[int, int]) -> None:
        super().__init__(object_types)
        self.property_element_sizes[(5, 0x33)] = 1

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, PropertyValueRead) and payload.property_id == 0x33:
            return self._telegram(
                PropertyValueResponse(
                    object_index=payload.object_index,
                    property_id=0x33,
                    count=0,
                    start_index=payload.start_index,
                    data=b"",
                )
            )
        return await super().request(payload, expected)


def _write(data: bytes) -> LdCtrlWriteProp:
    return LdCtrlWriteProp(
        obj_idx=5,
        prop_id=0x33,
        start_element=1,
        count=1,
        verify=False,
        inline_data=data,
    )


async def _preview(device: FakeDevice, *controls: object) -> PreflightReport:
    memory = LdCtrlWriteMem(address=0x4000, size=2, verify=False, inline_data=None)
    controls = (memory, *controls)
    device.memory.update({0x4000: 0x11, 0x4001: 0x22})
    report = await LoadProcedureRunner(
        _application(*controls),
        DownloadImage((MemorySegment(address=0x4000, data=b"\x11\x22"),), ()),
        DeviceProgrammer(device),
        controls=list(controls),
    ).preflight()
    assert not any(
        isinstance(sent, MemoryWrite | PropertyValueWrite) for sent in device.sent
    )
    return report


@pytest.mark.parametrize("data", [b"\x00", b"\x01"])
async def test_a_property_the_device_does_not_tell_is_named(data: bytes) -> None:
    report = await _preview(_RefusesProperty({0: 0}), _write(data))
    (prop,) = report.properties
    assert (prop.current, prop.unread_bytes) == (b"", 1)
    # It would only change for certain when something other than zero is written.
    assert prop.changed == (data != b"\x00")
    assert report.incomplete and not report.nothing_compared
    summary = report.summary()
    assert "  not compared: object 5 property 51, not read from the device" in summary
    assert "(1 unchanged location(s) omitted)" in summary


def test_a_step_of_the_procedure_the_device_does_not_tell_is_no_gap() -> None:
    """The device never holds what one of the steps plans, so nothing is missing."""
    report = PreflightReport(
        (
            SegmentDiff(0x10, b"\x01", b"\x01"),
            SegmentDiff(0x20, b"", b"\x00", procedure_step=True),
        ),
        (PropertyDiff(0, 9, b"", b"\x00", procedure_step=True),),
    )
    assert not report.incomplete and not report.nothing_compared


async def test_a_property_the_device_has_is_compared() -> None:
    device = FakeDevice({0: 0})
    device.properties[(5, 0x33)] = b"\x01"
    device.property_element_sizes[(5, 0x33)] = 1
    report = await _preview(device, _write(b"\x01"))
    assert not report.has_changes and not report.incomplete
    assert len(report.properties) == 1
    assert "not compared" not in report.summary()


async def test_zeros_past_the_end_of_the_devices_segment_are_not_compared() -> None:
    planned = bytes(range(1, 9)) + bytes(8)
    device = _device(planned[:8])
    device.readable_end = _BASE + 8
    report = await _relative_runner(device, planned).preflight()
    (segment,) = report.segments
    assert segment.current == planned[:8]
    assert not segment.changed and segment.unread_bytes == 8
    assert report.incomplete and not report.nothing_compared
    summary = report.summary()
    assert "  not compared: 8/16 of memory 0x4000, not read from the device" in summary
    assert "unchanged location" not in summary


async def test_a_segment_read_to_its_end_is_complete() -> None:
    planned = bytes(range(1, 9)) + bytes(8)
    report = await _relative_runner(_device(planned), planned).preflight()
    assert not report.has_changes and not report.incomplete
    assert "(1 unchanged location(s) omitted)" in report.summary()


async def test_a_device_without_the_segment_holds_nothing_to_compare() -> None:
    device = _device(b"", base=0)
    report = await _relative_runner(device, bytes(4)).preflight()
    (segment,) = report.segments
    assert (segment.current, segment.unread_bytes, segment.changed) == (b"", 4, False)
    assert report.nothing_compared and report.incomplete


async def test_an_unload_compares_nothing() -> None:
    runner = LoadProcedureRunner(
        _application(),
        DownloadImage((), ()),
        DeviceProgrammer(FakeDevice({0: 0})),
        controls=[],
        scope=DownloadScope.UNLOAD,
    )
    report = await runner.preflight()
    assert report.nothing_compared and not report.has_changes
    assert "  nothing was compared" in report.summary()


def test_the_bytes_and_places_of_a_worked_out_example() -> None:
    """Counted by hand: memory 0x4000 differs in octets 1, 2 and 5, property 4/7 in octet 0;
    the two octets the device did not return at 0x5000 are 00 and 07, so one is a change."""
    report = PreflightReport(
        (
            SegmentDiff(
                0x4000, bytes.fromhex("102030405060"), b"\x10\x21\x31\x40\x50\x00"
            ),
            SegmentDiff(0x5000, b"\xaa", b"\xaa\x00\x07"),
            SegmentDiff(0x6000, b"\x01\x02", b"\x01\x02"),
        ),
        (
            PropertyDiff(4, 7, b"\x01\x02", b"\x03\x02"),
            PropertyDiff(4, 8, b"\x05", b"\x05"),
        ),
    )
    assert report.segments[0].changed_ranges == (ByteRange(1, 2), ByteRange(5, 1))
    assert report.segments[1].changed_ranges == (ByteRange(2, 1),)
    assert report.properties[0].changed_ranges == (ByteRange(0, 1),)
    assert [s.unread_bytes for s in report.segments] == [0, 2, 0]
    assert report.total_changed_bytes == 5
    assert report.summary().splitlines() == [
        "Pre-flight: 5 byte(s) would change (2 memory segment(s), 1 property write(s)).",
        "  not compared: 2/3 of memory 0x5000, not read from the device",
        "  memory 0x4000: 3/6 changed",
        "  memory 0x5000: 1/3 changed",
        "  object 4 property 7: 1/2 changed",
        "  (2 unchanged location(s) omitted)",
    ]


async def test_the_keys_of_a_secured_device_are_in_no_part_of_the_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib

    from xknxeditor.download.data_secure import DeviceSecurity

    dl = importlib.import_module("xknxeditor.download.download")
    key = bytes(range(0xA0, 0xB0))
    device = FakeDevice({0: 0})
    device.memory.update({0x4000: 0x11, 0x4001: 0x23})
    control = LdCtrlWriteMem(address=0x4000, size=2, verify=False, inline_data=None)

    async def opened() -> FakeDevice:
        return device

    async def closed() -> None:
        return None

    monkeypatch.setattr(
        dl,
        "_connection_manager",
        lambda *_: SimpleNamespace(open=opened, close=closed),
    )
    monkeypatch.setattr(dl, "_resolve_controls", lambda *_a, **_k: [control])
    application = _application(control)
    cast(Any, application).program.linkable = False
    cast(Any, application).program.static = SimpleNamespace(options=None)
    report = await dl.preflight(
        cast(Any, None),
        "1.1.1",
        application,
        image=DownloadImage((MemorySegment(address=0x4000, data=b"\x11\x22"),), ()),
        security=DeviceSecurity(IndividualAddress("1.1.1"), key),
        max_apdu_length=55,
    )
    assert report.total_changed_bytes == 1
    for text in (repr(report), report.summary()):
        assert key.hex() not in text.lower() and repr(key)[2:-1] not in text


async def test_a_function_property_is_named_and_not_called() -> None:
    calls = (
        LdCtrlInvokeFunctionProp(obj_idx=5, prop_id=70, inline_data=b"\x01"),
        # Object type 11 is not in the device: a preview does not look for it.
        LdCtrlInvokeFunctionProp(obj_type=11, occurrence=1, prop_id=71),
        LdCtrlInvokeFunctionProp(obj_type=11, prop_id=71),
        LdCtrlInvokeFunctionProp(obj_idx=5, prop_id=70, inline_data=b"\x02"),
    )
    device, plain = FakeDevice({0: 0}), FakeDevice({0: 0})
    report = await _preview(device, *calls)
    without = await _preview(plain)
    assert report.function_calls == (
        FunctionCall(70, object_index=5),
        FunctionCall(71, object_type=11, occurrence=1),
        FunctionCall(71, object_type=11),
    )
    # Nothing is sent for them, not even to find the object.
    assert device.sent == plain.sent
    assert report.incomplete and not report.nothing_compared and not report.has_changes
    named = [
        line for line in report.summary().splitlines() if "function property" in line
    ]
    assert named == [
        f"  not compared: object {what}, only a download calls it"
        for what in (
            "5 function property 70",
            "type 11 #2 function property 71",
            "type 11 function property 71",
        )
    ]
    # A procedure without one shows what it showed before.
    assert not without.function_calls and not without.incomplete
    assert "not compared" not in without.summary()


async def test_reading_a_function_property_leaves_nothing_out() -> None:
    """The download only reads it and keeps nothing of the answer."""
    report = await _preview(
        FakeDevice({0: 0}), LdCtrlReadFunctionProp(obj_idx=5, prop_id=70)
    )
    assert not report.function_calls and not report.incomplete


async def test_naming_a_function_property_is_no_comparison() -> None:
    control = LdCtrlInvokeFunctionProp(obj_idx=5, prop_id=70)
    report = await LoadProcedureRunner(
        _application(control),
        DownloadImage((), ()),
        DeviceProgrammer(FakeDevice({0: 0})),
        controls=[control],
    ).preflight()
    assert report.function_calls == (FunctionCall(70, object_index=5),)
    assert report.nothing_compared
