"""Tests for the read-only pre-flight (dry-run) check."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace
from typing import cast

import pytest
from xknx.telegram.apci import (
    FilterTableWrite,
    MemoryRead,
    MemoryWrite,
    PropertyValueWrite,
)

from xknxeditor.download.errors import ImageError, VerificationError
from xknxeditor.download.image import (
    DownloadImage,
    MemorySegment,
    PropertyValue,
    seed_mask_bits,
)
from xknxeditor.download.preflight import (
    ByteRange,
    PreflightReport,
    PropertyDiff,
    SegmentDiff,
)
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.tables import GroupTableContents
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_prop_t import LdCtrlCompareProp
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)

from .conftest import FakeDevice

if True:  # keep import used for typing without a runtime dependency cycle
    from xknxeditor.prod import Application

_ADDRESS_TABLE_TYPE = 1


def _application(*controls: object) -> Application:
    """Wrap Load Controls into a minimal application stand-in."""
    procedure = LoadProceduresLoadProcedure(choice=list(controls))  # type: ignore[arg-type]
    load_procedures = LoadProcedures(load_procedure=[procedure])
    fake = SimpleNamespace(
        load_procedures=load_procedures,
        load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
        manufacturer_id="M-0072",
        program=SimpleNamespace(
            pei_type=1,
            application_number=1,
            application_version=1,
            mask_version="MV-0705",
        ),
    )
    return cast("Application", fake)


def _runner(
    application: Application, image: DownloadImage
) -> tuple[LoadProcedureRunner, FakeDevice]:
    device = FakeDevice(object_types={0: 0x0000, 1: _ADDRESS_TABLE_TYPE})
    programmer = DeviceProgrammer(device)
    return LoadProcedureRunner(application, image, programmer), device


# --- report dataclass units ------------------------------------------------


def test_changed_ranges_finds_contiguous_runs() -> None:
    diff = SegmentDiff(
        address=0x100,
        current=b"\x00\x00\x00\x00\x00",
        planned=b"\x00\xff\xff\x00\xff",
    )
    assert diff.changed_ranges == (ByteRange(1, 2), ByteRange(4, 1))
    assert diff.changed_bytes == 3
    assert diff.changed


def test_report_totals_and_summary() -> None:
    report = PreflightReport(
        segments=(
            SegmentDiff(address=0x10, current=b"\x00\x00", planned=b"\x01\x02"),
            SegmentDiff(address=0x20, current=b"\xaa", planned=b"\xaa"),
        ),
        properties=(
            PropertyDiff(
                object_index=3, property_id=5, current=b"\x00", planned=b"\x09"
            ),
        ),
    )
    assert report.total_changed_bytes == 3
    assert report.has_changes
    assert len(report.changed_segments) == 1
    assert len(report.changed_properties) == 1
    assert "3 byte(s) would change" in report.summary()


# --- runner preflight behaviour ---------------------------------------------


async def test_preflight_reports_memory_change_without_writing() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=b"\x01\x02\x03\x04"),),
        properties=(),
    )
    application = _application(
        LdCtrlWriteMem(address=0x4000, size=4, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)
    # device currently holds different bytes at two positions
    device.memory.update({0x4000: 0x01, 0x4001: 0xFF, 0x4002: 0x03, 0x4003: 0xFF})

    report = await runner.preflight()

    assert not any(isinstance(p, MemoryWrite) for p in device.sent)  # nothing written
    assert any(isinstance(p, MemoryRead) for p in device.sent)  # only read
    (segment,) = report.segments
    assert segment.address == 0x4000
    assert segment.current == b"\x01\xff\x03\xff"
    assert segment.planned == b"\x01\x02\x03\x04"
    assert segment.changed_ranges == (ByteRange(1, 1), ByteRange(3, 1))
    assert report.total_changed_bytes == 2


async def test_preflight_reports_no_change_when_matching() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=b"\xde\xad"),),
        properties=(),
    )
    application = _application(
        LdCtrlWriteMem(address=0x4000, size=2, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)
    device.memory.update({0x4000: 0xDE, 0x4001: 0xAD})

    report = await runner.preflight()

    assert not report.has_changes
    assert report.segments[0].changed is False


async def test_preflight_marks_memory_written_with_different_values_as_a_step() -> None:
    # A download handshake flag: 01 at the start, 02 at the end; a value written once is a
    # setting. Every step is planned with what the procedure leaves, so a device holding 02
    # shows no change there.
    image = DownloadImage(segments=(), properties=())
    application = _application(
        LdCtrlWriteMem(address=0x80, size=1, verify=False, inline_data=b"\x01"),
        LdCtrlWriteMem(address=0x90, size=1, verify=False, inline_data=b"\x05"),
        LdCtrlWriteMem(address=0x80, size=1, verify=False, inline_data=b"\x02"),
    )
    runner, device = _runner(application, image)
    device.memory.update({0x80: 0x02, 0x90: 0x00})

    report = await runner.preflight()

    assert [(s.address, s.planned, s.procedure_step) for s in report.segments] == [
        (0x80, b"\x02", True),
        (0x90, b"\x05", False),
        (0x80, b"\x02", True),
    ]
    assert [s.changed for s in report.segments] == [False, True, False]


async def test_a_memory_step_left_otherwise_by_the_procedure_shows_its_last_value() -> (
    None
):
    """A device holding the start value of a step (00) changes to the value the procedure
    leaves (FF): both writes show that change, none plans 00."""
    image = DownloadImage(segments=(), properties=())
    application = _application(
        LdCtrlWriteMem(address=0x10D, size=1, verify=False, inline_data=b"\x00"),
        LdCtrlWriteMem(address=0x10D, size=1, verify=False, inline_data=b"\xff"),
    )
    runner, device = _runner(application, image)
    device.memory.update({0x10D: 0x00})

    report = await runner.preflight()

    assert [(s.planned, s.changed) for s in report.segments] == [
        (b"\xff", True),
        (b"\xff", True),
    ]


async def test_an_inline_memory_step_the_image_write_ends_shows_no_change() -> None:
    """BCU 1: 01 at 0116h while the device loads, the address table's length (image) at the
    end. A device holding that length shows no change; one holding another shows the length."""
    image = DownloadImage(segments=(MemorySegment(0x116, b"\x04"),), properties=())
    application = _application(
        LdCtrlWriteMem(address=0x116, size=1, verify=False, inline_data=b"\x01"),
        LdCtrlWriteMem(address=0x116, size=1, verify=False),
    )
    runner, device = _runner(application, image)
    device.memory.update({0x116: 0x04})

    report = await runner.preflight()

    assert [(s.planned, s.changed, s.procedure_step) for s in report.segments] == [
        (b"\x04", False, True),
        (b"\x04", False, False),
    ]

    runner, device = _runner(application, image)
    device.memory.update({0x116: 0x02})
    report = await runner.preflight()
    assert [(s.planned, s.changed) for s in report.segments] == [
        (b"\x04", True),
        (b"\x04", True),
    ]


async def test_preflight_previews_abs_segment_without_allocating() -> None:
    image = DownloadImage(
        segments=(MemorySegment(address=0x4400, data=b"\x11\x22\x33"),),
        properties=(),
    )
    application = _application(
        LdCtrlAbsSegment(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            seg_type=0,
            address=0x4400,
            size=3,
            access=0xFF,
            mem_type=3,
            seg_flags=0x80,
        )
    )
    runner, device = _runner(application, image)

    report = await runner.preflight()

    # no allocation (no load state changed) and no memory written
    assert device.load_states == {}
    assert not any(isinstance(p, MemoryWrite) for p in device.sent)
    (segment,) = report.segments
    assert segment.address == 0x4400
    assert segment.planned == b"\x11\x22\x33"
    assert segment.changed_bytes == 3  # device is all zeros


async def test_preflight_abs_segment_uncovered_range_is_clean_not_error() -> None:
    """A RAM/system AbsSegment the image never fills must preview as allocate-only, not fail.

    Regression: a real device (Interra ITR524, schema 20) allocates a RAM segment at 0x0700 that
    the download image does not cover. ``_abs_segment`` allocates it and writes nothing (``if
    runs:``). The preflight must mirror that - a missing image slice for an *AbsSegment* is a clean
    allocate-only preview, not the ``ImageError`` that a missing *WriteMem* slice raises. Sharing
    ``_diff_masked``'s raise-on-None across both once made this device fail its read-only test even
    though a real download of the same scope succeeded.
    """
    image = DownloadImage(
        segments=(MemorySegment(address=0x4400, data=b"\x11\x22\x33"),),
        properties=(),
    )
    application = _application(
        LdCtrlAbsSegment(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            seg_type=0,
            address=0x0700,  # RAM; no image segment covers it
            size=538,
            access=0xFF,
            mem_type=2,
            seg_flags=0x80,
        )
    )
    runner, device = _runner(application, image)

    report = await runner.preflight()  # must not raise ImageError

    assert not any(
        isinstance(p, MemoryWrite) for p in device.sent
    )  # allocate-only, read-only
    assert report.segments == ()  # nothing to diff for the uncovered range
    assert not report.has_changes


async def test_preflight_previews_property_without_writing() -> None:
    application = _application(
        LdCtrlWriteProp(
            obj_idx=5,
            prop_id=0x33,
            start_element=1,
            count=1,
            verify=False,
            inline_data=b"\xaa\xbb",
        )
    )
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))
    device.properties[(5, 0x33)] = b"\xaa\x00"

    report = await runner.preflight()

    assert not any(isinstance(p, PropertyValueWrite) for p in device.sent)
    (prop,) = report.properties
    assert prop.object_index == 5
    assert prop.property_id == 0x33
    assert prop.current == b"\xaa\x00"
    assert prop.planned == b"\xaa\xbb"
    assert prop.changed_ranges == (ByteRange(1, 1),)


async def test_preflight_compare_prop_gate_raises_on_mismatch() -> None:
    device = FakeDevice()
    device.properties[(0, 78)] = b"\x00\x00\x00\x00\x09\x99"
    application = _application(
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=78,
            start_element=1,
            count=1,
            inline_data=b"\x00\x00\x00\x00\x02\x27",
        )
    )
    runner = LoadProcedureRunner(
        application, DownloadImage(segments=(), properties=()), DeviceProgrammer(device)
    )
    with pytest.raises(VerificationError, match="compare failed"):
        await runner.preflight()


def _hardware_type_handshake(second: bytes, *, invert: bool = False) -> Application:
    """A Hager TR131N procedure: the device reports hardware type 208Ah, and E817h after
    the write to object 9 PID 51."""
    return _application(
        LdCtrlWriteProp(
            obj_idx=5,
            prop_id=51,
            start_element=1,
            count=1,
            verify=False,
            inline_data=b"\x01" + bytes(9),
        ),
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=78,
            start_element=1,
            count=1,
            inline_data=bytes.fromhex("000009208A0000000000"),
        ),
        LdCtrlWriteProp(
            obj_idx=9,
            prop_id=51,
            start_element=1,
            count=1,
            verify=False,
            inline_data=b"\x01",
        ),
        LdCtrlCompareProp(
            obj_idx=0,
            prop_id=78,
            start_element=1,
            count=1,
            inline_data=second,
            invert=invert,
        ),
    )


async def test_preflight_leaves_out_a_compare_of_a_change_the_procedure_causes() -> (
    None
):
    application = _hardware_type_handshake(bytes.fromhex("000009E8170000000000"))
    runner, device = _runner(application, DownloadImage(segments=(), properties=()))
    device.properties[(0, 78)] = bytes.fromhex("000009208a00")
    for key in ((5, 51), (9, 51)):
        device.property_element_sizes[key] = 1

    await runner.preflight()

    assert not any(isinstance(p, PropertyValueWrite) for p in device.sent)


async def test_preflight_still_checks_a_compare_that_repeats_or_inverts() -> None:
    # The same data again, and data the device must not hold, are no change: checked.
    for second, invert, device_type in (
        (bytes.fromhex("000009208A0000000000"), False, "000009e81700"),
        (bytes.fromhex("000009E8170000000000"), True, "000009e81700"),
    ):
        application = _hardware_type_handshake(second, invert=invert)
        runner, device = _runner(application, DownloadImage(segments=(), properties=()))
        device.properties[(0, 78)] = bytes.fromhex(device_type)
        for key in ((5, 51), (9, 51)):
            device.property_element_sizes[key] = 1
        with pytest.raises(VerificationError, match="compare failed"):
            await runner.preflight()


async def test_preflight_ignores_inline_property_source() -> None:
    # inline data is used directly as the planned value (no image lookup needed)
    application = _application(
        LdCtrlWriteProp(
            obj_idx=5,
            prop_id=0x33,
            start_element=1,
            count=1,
            verify=False,
            inline_data=b"\x01",
        )
    )
    runner, _device = _runner(application, DownloadImage(segments=(), properties=()))
    _device.property_element_sizes[(5, 0x33)] = 1

    report = await runner.preflight()

    assert report.properties[0].planned == b"\x01"
    assert report.properties[0].current == b""  # unset property reads empty


def test_property_trailing_zero_padding_is_not_a_change() -> None:
    # Device stores 8 octets; the planned value is the same 8 octets padded with
    # two trailing zeros (property carried at its maximum element size). The pad
    # must not count as a change.
    current = bytes.fromhex("000040000000a611")
    planned = bytes.fromhex("000040000000a6110000")
    diff = PropertyDiff(
        object_index=3, property_id=204, current=current, planned=planned
    )
    assert diff.changed_bytes == 0
    assert not diff.changed


def test_property_nonzero_extension_still_counts() -> None:
    # A non-zero octet beyond the device length is a real change, still reported.
    diff = PropertyDiff(
        object_index=3,
        property_id=204,
        current=bytes.fromhex("0000"),
        planned=bytes.fromhex("000001"),
    )
    assert diff.changed_bytes == 1


# --- missing programming data must not preview as "no change" ----------------


async def test_preflight_rejects_missing_image_data() -> None:
    """A range no image segment covers is a fatal ImageError in the download, so the preview
    must not report it as nothing-to-change.

    ``DownloadImage.masked_writes`` deliberately distinguishes ``None`` (no segment covers the
    range - the programming data is missing) from ``[]`` (covered, but nothing to write there).
    Collapsing them let a preflight report a clean, no-change preview for a download that then
    aborts with ImageError partway through, after the Load State Machine had been unloaded.
    """
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=b"\x01\x02\x03\x04"),),
        properties=(),
    )
    # The control targets 0x9000, which no segment covers.
    application = _application(
        LdCtrlWriteMem(address=0x9000, size=4, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)

    with pytest.raises(ImageError, match="no image data for address range"):
        await runner.preflight()

    assert not any(isinstance(p, MemoryWrite) for p in device.sent)  # still read-only


async def test_preflight_still_allows_a_covered_range_that_writes_nothing() -> None:
    """The empty-list case (segment covers the range, mask writes nothing) stays a clean preview."""
    image = DownloadImage(
        segments=(
            MemorySegment(address=0x4000, data=b"\x01\x02\x03\x04", mask=b"\x00" * 4),
        ),
        properties=(),
    )
    application = _application(
        LdCtrlWriteMem(address=0x4000, size=4, verify=False, inline_data=None)
    )
    runner, _device = _runner(application, image)

    report = await runner.preflight()

    assert not report.has_changes


async def test_only_an_eeprom_segment_gets_its_data_written() -> None:
    """An allocation writes the image data only into EEPROM (memory type 3); a RAM segment
    is allocated, and neither written nor previewed, although the image covers it."""
    image = DownloadImage(
        segments=(
            MemorySegment(address=0x0700, data=b"\x01\x02"),
            MemorySegment(address=0x4400, data=b"\x11\x22"),
        ),
        properties=(),
    )

    def segment(address: int, mem_type: int) -> LdCtrlAbsSegment:
        return LdCtrlAbsSegment(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            seg_type=0,
            address=address,
            size=2,
            access=0xFF,
            mem_type=mem_type,
            seg_flags=0x80,
        )

    application = _application(segment(0x0700, 2), segment(0x4400, 3))
    runner, _device = _runner(application, image)
    report = await runner.preflight()
    assert [s.address for s in report.segments] == [0x4400]

    runner, device = _runner(application, image)
    await runner.run()
    writes = [p for p in device.sent if isinstance(p, MemoryWrite)]
    assert [w.address for w in writes] == [0x4400]
    assert device.memory.get(0x0700) is None


async def test_overlapping_segments_are_written_and_previewed_once() -> None:
    """A group object table built on the code segment that also holds the parameters (BIM
    M112) covers the parameter segment: the download writes each octet once, and the preview
    lists and counts a changed octet once."""
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4400,
                data=b"\x00\xa1\x00\xb1",
                mask=b"\x00\xff\x00\xff",
            ),
            MemorySegment(
                address=0x4400,
                data=b"\x08\xa1\x30\xb1",
                mask=b"\xff\x00\x00\x00",
                initialized_mask=b"\xff" * 4,
            ),
        ),
        properties=(),
    )
    application = _application(
        LdCtrlAbsSegment(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            seg_type=0,
            address=0x4400,
            size=4,
            access=0xFF,
            mem_type=3,
            seg_flags=0x80,
        )
    )
    runner, device = _runner(application, image)
    device.memory.update({0x4400: 0x08, 0x4401: 0x00, 0x4402: 0x30, 0x4403: 0x00})
    report = await runner.preflight()
    (segment,) = report.segments
    assert (segment.address, segment.planned) == (0x4400, b"\x08\xa1\x30\xb1")
    assert report.total_changed_bytes == 2

    runner, device = _runner(application, image)
    await runner.run()
    writes = [p for p in device.sent if isinstance(p, MemoryWrite)]
    assert sum(w.count for w in writes) == 4
    assert [device.memory[0x4400 + i] for i in range(4)] == [0x08, 0xA1, 0x30, 0xB1]


async def test_preflight_marks_the_bytes_of_a_group_table() -> None:
    # An address table at 0x4002..0x4006 inside a write of a whole segment: its bytes are
    # configuration whether or not a parameter writes them.
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=bytes(8)),),
        properties=(),
        group_table_memory=((0x4002, 0x4006),),
    )
    application = _application(
        LdCtrlWriteMem(address=0x4000, size=8, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)
    device.memory.update(dict.fromkeys(range(0x4000, 0x4008), 0xFF))

    (segment,) = (await runner.preflight()).segments

    assert segment.table_bytes == frozenset({2, 3, 4, 5})
    assert image.in_group_tables(0x4005)
    assert not image.in_group_tables(0x4006)
    assert segment.unused_object_flags == frozenset()


async def test_preflight_marks_the_flags_of_objects_not_in_use() -> None:
    # Flag bytes at 0x4001..0x4004. 0x4001: the communication bit is off in the device and
    # the download (another tool wrote the object's own flags, the download keeps the
    # product's). 0x4002: on in the device. 0x4003: on in the download. 0x4004 lies past
    # the write, 0x4000 is no flag byte.
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4000,
                data=bytes.fromhex("53535757"),
            ),
        ),
        properties=(),
        group_table_memory=((0x4000, 0x4004),),
        group_object_flag_memory=frozenset(range(0x4001, 0x4005)),
    )
    application = _application(
        LdCtrlWriteMem(address=0x4000, size=4, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)
    device.memory.update(
        dict(zip(range(0x4000, 0x4004), b"\x93\x93\x97\x93", strict=True))
    )

    (segment,) = (await runner.preflight()).segments

    assert segment.unused_object_flags == frozenset({1})


@pytest.mark.parametrize("application_loaded", [False, True])
@pytest.mark.parametrize("abs_segment", [False, True])
async def test_preflight_marks_the_octets_only_a_partial_download_writes(
    application_loaded: bool, abs_segment: bool
) -> None:
    # The object count at 0x4001: the product data says 0xC8, the application 0x7D. A full
    # download writes the product's octet, one on a loaded application the count. After either
    # one, the other changes the octet, and it is marked for both.
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4000,
                data=bytes.fromhex("00c80102"),
                partial_octets=((1, 0x7D),),
            ),
        ),
        properties=(),
    )
    application = _application(
        LdCtrlAbsSegment(
            obj_type=_ADDRESS_TABLE_TYPE,
            occurrence=0,
            seg_type=0,
            address=0x4000,
            size=4,
            access=0xFF,
            mem_type=3,
            seg_flags=0x80,
        )
        if abs_segment
        else LdCtrlWriteMem(address=0x4000, size=4, verify=False, inline_data=None)
    )
    device = FakeDevice(object_types={0: 0x0000, 1: _ADDRESS_TABLE_TYPE})
    runner = LoadProcedureRunner(
        application,
        image,
        DeviceProgrammer(device),
        application_loaded=application_loaded,
    )
    # The device holds what the other kind of download wrote.
    held = "00c80102" if application_loaded else "007d0102"
    device.memory.update(enumerate(bytes.fromhex(held), start=0x4000))

    (segment,) = (await runner.preflight()).segments

    assert segment.planned[1] == (0x7D if application_loaded else 0xC8)
    assert segment.changed_bytes == 1
    assert segment.corrected_bytes == frozenset({1})


@pytest.mark.parametrize(
    ("scope", "planned"),
    [
        (DownloadScope.PARAMETERS, None),
        (DownloadScope.GROUP_COMMUNICATION, 0x7D),
        (DownloadScope.FULL, 0xC8),
    ],
)
async def test_a_parameters_preview_plans_no_group_table_octet(
    scope: DownloadScope, planned: int | None
) -> None:
    # The device holds the product's count 0xC8 (a full download wrote it), the application
    # counts 0x7D. A download of the parameters alone leaves the table: its preview plans no
    # octet of it, and the device's count is no difference.
    image = DownloadImage(
        segments=(
            MemorySegment(
                address=0x4000,
                data=bytes.fromhex("00c80102"),
                mask=bytes.fromhex("00ffffff"),
                partial_octets=((1, 0x7D),),
                group_table=True,
            ),
        ),
        properties=(),
    )
    application = _application(
        LdCtrlWriteMem(address=0x4000, size=4, verify=False, inline_data=None)
    )
    device = FakeDevice(object_types={0: 0x0000, 1: _ADDRESS_TABLE_TYPE})
    runner = LoadProcedureRunner(
        application, image, DeviceProgrammer(device), scope=scope
    )
    device.memory.update(enumerate(bytes.fromhex("00c80000"), start=0x4000))

    segments = (await runner.preflight()).segments

    if planned is None:
        assert not any(segment.changed for segment in segments)
    else:
        (segment,) = segments
        assert segment.planned[0x4001 - segment.address] == planned


def test_a_product_mask_over_part_of_an_octet_splits_whole_from_partial() -> None:
    whole, partial = seed_mask_bits(bytes([0xFF, 0x0F, 0x00, 0x30]), 5)
    assert whole == bytes([0xFF, 0xFF, 0x00, 0xFF, 0x00])
    assert partial == {1: 0x0F, 3: 0x30}


async def test_an_octet_the_product_gives_some_bits_of_keeps_the_others() -> None:
    # The image gives the low nibble of 0x4001 only: the download reads the octet and writes
    # its own bits into it; the preview compares the same.
    image = DownloadImage(
        segments=(MemorySegment(address=0x4000, data=bytes.fromhex("11050033")),),
        properties=(),
        bit_masks=MappingProxyType({0x4001: 0x0F}),
    )
    application = _application(
        LdCtrlWriteMem(address=0x4000, size=4, verify=False, inline_data=None)
    )
    runner, device = _runner(application, image)
    device.memory.update(enumerate(bytes.fromhex("00a00000"), start=0x4000))

    (segment,) = (await runner.preflight()).segments
    assert segment.planned == bytes.fromhex("11a50033")

    await runner.run()
    assert [device.memory[0x4000 + i] for i in range(4)] == [0x11, 0xA5, 0x00, 0x33]


async def test_preflight_compares_a_coupler_filter_table_with_its_own_services() -> (
    None
):
    from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
        LdCtrlMemAddrSpace,
    )

    # A line coupler (MV-0912): parameters in the standard memory, then the filter table,
    # which the memory services do not reach (an A_Memory_Read of it is answered with no
    # octets). Standard memory at the same addresses holds something else.
    table = bytes([0x0F, 0x00, 0xAA]) + bytes(20)
    app = _application(
        LdCtrlWriteMem(address=0x0108, size=1, verify=True, inline_data=b"\x77"),
        LdCtrlWriteMem(
            address=0x0200,
            size=len(table),
            verify=True,
            inline_data=None,
            address_space=LdCtrlMemAddrSpace.LC_FILTER,
        ),
    )
    image = DownloadImage(segments=(), properties=(), filter_table=table)

    runner, device = _runner(app, image)
    device.memory[0x0108] = 0x77
    device.memory[0x0200] = 0xEE
    device.filter_table = {0x0200 + i: byte for i, byte in enumerate(table)}
    report = await runner.preflight()
    assert not report.has_changes
    parameters, filter_table = report.segments
    assert not parameters.filter_table
    assert filter_table.filter_table and filter_table.current == table
    reads = [p.address for p in device.sent if isinstance(p, MemoryRead)]
    assert reads and all(address < 0x0200 for address in reads)

    # A group address the coupler does not route yet is a difference, a configured one.
    runner, device = _runner(app, image)
    device.memory[0x0108] = 0x77
    device.filter_table = {0x0200: 0x07}
    report = await runner.preflight()
    (changed,) = report.changed_segments
    assert changed.filter_table and changed.configuration
    assert changed.changed_bytes == 2
    assert "  filter table 0x0200: 2/23 changed" in report.summary()
    assert not any(isinstance(p, MemoryWrite | FilterTableWrite) for p in device.sent)


async def test_a_caller_reads_more_while_the_connection_is_open() -> None:
    application = _application(LdCtrlWriteMem(address=0x100, size=2, verify=False))
    image = DownloadImage(segments=(MemorySegment(0x100, b"\x01\x02"),), properties=())
    runner, device = _runner(application, image)
    device.memory.update({0x100: 1, 0x101: 9, 0x300: 0x55})
    more: list[bytes] = []

    async def read_more(
        connect: Callable[[], Awaitable[DeviceProgrammer]], report: PreflightReport
    ) -> PreflightReport:
        assert report.has_changes
        more.append(await (await connect()).read_memory(0x300, 1))
        return replace(report, device_tables=GroupTableContents((0x801,), ()))

    report = await runner.preflight(read_more)

    assert more == [b"\x55"]
    assert report.device_tables == GroupTableContents((0x801,), ())
    assert report.total_changed_bytes == 1
    assert not any(isinstance(p, MemoryWrite) for p in device.sent)


async def test_a_property_tells_where_the_parameters_have_it() -> None:
    """The octets of the elements written, in the property as the parameters address it; none
    for a property no parameter is in, or the number of elements."""

    def control(prop_id: int, start: int) -> LdCtrlWriteProp:
        return LdCtrlWriteProp(
            obj_idx=5,
            prop_id=prop_id,
            start_element=start,
            count=1,
            verify=False,
            inline_data=b"\xaa\xbb",
        )

    application = _application(control(0x33, 3), control(0x33, 0), control(0x34, 1))
    image = DownloadImage(
        segments=(),
        properties=(PropertyValue(5, 0x33, 0, bytes(8), element_size=2),),
    )
    runner, device = _runner(application, image)
    device.property_element_sizes[(5, 0x34)] = 2

    report = await runner.preflight()

    assert [p.parameter_place for p in report.properties] == [
        ((5, None, 0x33, 0), 4),
        None,
        None,
    ]
