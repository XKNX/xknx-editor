"""A full download writes every code segment the product gives Data and no Mask for whole
(its data, zeros past it, with the parameters), one with neither only where parameters are, and a relative segment allocated with a fill (mode 1) is
written without the runs of the fill the allocation left there: at the start and the end of
the segment at any length, inside it from a write's worth of octets on."""

from __future__ import annotations

from types import SimpleNamespace
from typing import cast

import pytest
from xknx.telegram.apci import MemoryWrite

from packages.download.tests.full_segment_writes_support import _SEGMENT, _absolute
from xknxeditor.download.image import (
    DownloadImage,
    build_image,
    relative_segment_fills,
    with_second_program,
    written_octets,
)
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.application_program_static_t_code_relative_segment import (
    ApplicationProgramStaticCodeRelativeSegment,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_rel_segment_t import LdCtrlRelSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import LdCtrlWriteRelMem
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)
from xknxeditor.prod import Application, load
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

from .conftest import FakeDevice
from .group_communication_support import MAPPING
from .image_support import _FIXTURE

_BASE = 0x4000
_SIZE = 48
# The parameters (one of value 0) of the segment, by offset.
_PARAMETERS = {4: 0x11, 8: 0x22, 10: 0x00, 11: 0x55, 21: 0x33}
# Data of the product that says nothing but that the segment has some.
_ZERO = b"\x00"


def _encoded(data: bytes | None = None) -> tuple[bytes, bytes]:
    buffer = bytearray((data or b"").ljust(_SIZE, b"\x00"))
    mask = bytearray(_SIZE)
    for offset, value in _PARAMETERS.items():
        buffer[offset] = value
        mask[offset] = 0xFF
    return bytes(buffer), bytes(mask)


def _application(
    *,
    mode: int = 1,
    fill: int = 0,
    data: bytes | None = None,
    mask: bytes | None = None,
    style: LoadProcedureStyle = LoadProcedureStyle.MERGED_PROCEDURE,
) -> tuple[Application, DynamicUI, list[object]]:
    """An application with one relative code segment of object 4 (``_SIZE`` octets), its
    procedure allocating the segment (``mode``, ``fill``) and writing it, as an OpenKNX
    application's merged procedure does."""
    original = next(iter(load(_FIXTURE).applications.values()))
    program = original.program
    assert program.static.code is not None
    declaration = ApplicationProgramStaticCodeRelativeSegment(
        id="parameters",
        size=_SIZE,
        data=data,
        mask=mask,
        load_state_machine=4,
        offset=0,
    )
    program.static.code.absolute_segment = []
    program.static.code.relative_segment = [declaration]
    program.application_number = 0x200
    program.application_version = 0x10
    if program.static.options is not None:
        program.static.options.prefer_partial_download_if_application_loaded = False
    controls: list[object] = [
        LdCtrlRelSegment(lsm_idx=4, size=_SIZE, mode=mode, fill=fill),
        LdCtrlWriteRelMem(obj_idx=4, offset=0, size=_SIZE, verify=False),
    ]
    app = cast(
        Application,
        SimpleNamespace(
            id="M-00FA_A-0200-10-0000",
            program=program,
            manufacturer_id="M-00FA",
            load_procedures=LoadProcedures(
                load_procedure=[LoadProceduresLoadProcedure(choice=controls)]  # type: ignore[arg-type]
            ),
            load_procedure_style=style,
        ),
    )
    ui = cast(
        DynamicUI,
        SimpleNamespace(
            segment_base_addrs=lambda: {"parameters": 0},
            encode_to_memory_masked=lambda: {"parameters": _encoded(data)},
            encode_to_typed_properties_masked=lambda: {},
            module_load_controls=lambda: {},
        ),
    )
    return app, ui, controls


def _runner(
    app: Application,
    image: DownloadImage,
    controls: list[object],
    scope: DownloadScope = DownloadScope.FULL,
    max_apdu_length: int = 15,
) -> tuple[LoadProcedureRunner, FakeDevice]:
    device = FakeDevice(MAPPING, 0x07B0)
    device.table_references = {4: _BASE}
    runner = LoadProcedureRunner(
        app,
        image,
        DeviceProgrammer(device, max_apdu_length=max_apdu_length),
        controls=controls,
        object_types=MAPPING,
        scope=scope,
    )
    return runner, device


def _written(device: FakeDevice) -> set[int]:
    """The offsets in object 4's memory the download wrote."""
    return {
        p.address + n - _BASE
        for p in device.sent
        if isinstance(p, MemoryWrite)
        for n in range(len(p.data))
    }


async def _preview(
    app: Application,
    image: DownloadImage,
    controls: list[object],
    scope: DownloadScope = DownloadScope.FULL,
) -> set[int]:
    """The offsets in object 4's memory a preview of the download plans."""
    runner, _device = _runner(app, image, controls, scope)
    report = await runner.preflight()
    return {
        s.address + n - _BASE for s in report.segments for n in range(len(s.planned))
    }


async def test_a_full_download_writes_the_segment_whole_less_the_runs_of_its_fill() -> (
    None
):
    app, ui, controls = _application(data=_ZERO)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls)
    await runner.run()
    # Not the zeros at the start (0-3) and the end (22-47) of the segment, nor the run of 9
    # inside it (12-20, as long as a write of its own costs at an APDU of 15); the short
    # gaps (5-7, 9-10), the parameter of value 0 at 10 among them, are written.
    expected = {*range(4, 12), 21}
    assert _written(device) == expected
    # The device holds the whole segment as the image has it.
    assert bytes(device.memory[_BASE + n] for n in range(_SIZE)) == _encoded()[0]
    assert await _preview(app, image, controls) == expected


async def test_a_run_of_the_fill_inside_is_left_out_from_31_octets_on() -> None:
    # At an APDU of 40 a run inside the segment is left out from 31 octets on (the lesser of
    # 31 and the APDU less 7): the 9 zeros at 12-20 are written now.
    app, ui, controls = _application(data=_ZERO)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls, max_apdu_length=40)
    await runner.run()
    assert _written(device) == set(range(4, 22))


async def test_data_of_the_segment_is_written_with_the_parameters() -> None:
    # Data up to offset 30 (0x44 there): written with the parameters, the zeros before it a
    # run of the fill (22-29) like the others.
    data = bytes(30) + b"\x44"
    app, ui, controls = _application(data=data)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls)
    await runner.run()
    assert _written(device) == {*range(4, 12), 21, 30}
    assert bytes(device.memory[_BASE + n] for n in range(_SIZE)) == _encoded(data)[0]


async def test_another_fill_leaves_out_its_own_runs() -> None:
    # Filled with 0x55, the zeros of the segment are written, its parameter of 0x55 is too:
    # a single octet of the fill inside the segment.
    app, ui, controls = _application(fill=0x55, data=_ZERO)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls)
    await runner.run()
    assert _written(device) == set(range(_SIZE))
    assert bytes(device.memory[_BASE + n] for n in range(_SIZE)) == _encoded()[0]


async def test_a_segment_allocated_without_a_fill_is_written_whole() -> None:
    app, ui, controls = _application(mode=0, data=_ZERO)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls)
    await runner.run()
    assert _written(device) == set(range(_SIZE))
    assert bytes(device.memory[_BASE + n] for n in range(_SIZE)) == _encoded()[0]
    assert await _preview(app, image, controls) == set(range(_SIZE))


@pytest.mark.parametrize(("mode", "fill"), [(0, 0), (1, 0), (1, 0x55)])
async def test_a_segment_without_data_writes_its_parameters_alone(
    mode: int, fill: int
) -> None:
    # The product says nothing of the other octets: the device keeps what it has there, the
    # fill of the allocation or, without one, what was there before.
    app, ui, controls = _application(mode=mode, fill=fill)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls)
    await runner.run()
    # The parameter of 0x55 at 11 ends in a run of the fill of 0x55 and is held already.
    expected = set(_PARAMETERS) - ({11} if fill else set())
    assert _written(device) == expected
    # The device may still have another value at 11: the preview allocates nothing.
    assert await _preview(app, image, controls) == set(_PARAMETERS)


@pytest.mark.parametrize("data", [None, _ZERO])
@pytest.mark.parametrize("mode", [0, 1])
async def test_the_preview_shows_a_parameter_set_back_to_the_fill(
    monkeypatch: pytest.MonkeyPatch, mode: int, data: bytes | None
) -> None:
    """The allocation writes it, so no write of its own does: the preview has to compare it."""
    monkeypatch.setitem(_PARAMETERS, 40, 0x00)
    app, ui, controls = _application(mode=mode, data=data)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls)
    await runner.run()
    for n, value in enumerate(_encoded()[0]):
        device.memory[_BASE + n] = value
    runner, held = _runner(app, image, controls)
    held.memory = dict(device.memory)
    assert not (await runner.preflight()).has_changes
    runner, held = _runner(app, image, controls)
    held.memory = {**device.memory, _BASE + 40: 0x2A}
    assert (await runner.preflight()).total_changed_bytes == 1


@pytest.mark.parametrize("mode", [0, 1])
async def test_a_parameter_download_writes_the_parameters_alone(mode: int) -> None:
    app, ui, controls = _application(mode=mode)
    image = build_image(app, ui=ui)
    runner, device = _runner(app, image, controls, DownloadScope.PARAMETERS)
    await runner.run()
    assert _written(device) == set(_PARAMETERS)
    assert await _preview(app, image, controls, DownloadScope.PARAMETERS) == set(
        _PARAMETERS
    )


async def test_a_segment_with_a_mask_writes_its_data_and_the_parameters_alone() -> None:
    app, ui, controls = _application(
        mode=0, data=b"\x01\x02\x03\x04", mask=b"\xff\xff\x00\xff"
    )
    image = build_image(app, ui=ui)
    assert image.application_segments[0].memory.whole_mask is None
    runner, device = _runner(app, image, controls)
    await runner.run()
    assert _written(device) == {0, 1, 3, *_PARAMETERS}


def test_the_image_marks_a_segment_with_data_and_no_mask_for_a_whole_write() -> None:
    parameters = [(4, b"\x11"), (8, b"\x22"), (10, b"\x00\x55"), (21, b"\x33")]
    app, ui, _controls = _application(data=_ZERO)
    memory = build_image(app, ui=ui).application_segments[0].memory
    assert memory.whole_mask == b"\xff" * _SIZE
    assert memory.initialized_mask == b"\xff" + bytes(_SIZE - 1)
    image = DownloadImage((memory,), ())
    whole = image.masked_writes(0, _SIZE, include_initialized=True, whole=True)
    assert whole == [(0, _encoded()[0])]
    # Without ``whole`` (a download that is not a full one) its Data and the parameters.
    assert image.masked_writes(0, _SIZE, include_initialized=True) == [
        (0, _ZERO),
        *parameters,
    ]
    # Without Data there is nothing but the parameters to write.
    app, ui, _controls = _application()
    memory = build_image(app, ui=ui).application_segments[0].memory
    assert memory.whole_mask is None
    image = DownloadImage((memory,), ())
    assert (
        image.masked_writes(0, _SIZE, include_initialized=True, whole=True)
        == parameters
    )


def test_a_fill_is_held_only_in_a_segment_without_data() -> None:
    # A full download writes the Data of a segment, without a Mask the whole segment: the
    # device holds what the encoding has there. Without Data it holds the fill of the
    # allocation wherever no parameter is written.
    product = LoadProcedureStyle.PRODUCT_PROCEDURE
    app, _ui, _controls = _application(fill=0xFF, data=_ZERO, style=product)
    assert relative_segment_fills(app, None) == {}
    app, _ui, _controls = _application(fill=0xFF, style=product)
    assert relative_segment_fills(app, None) == {"parameters": 0xFF}
    app, _ui, _controls = _application(fill=0xFF, mask=b"\x00", style=product)
    assert relative_segment_fills(app, None) == {"parameters": 0xFF}


@pytest.mark.parametrize(
    ("data", "written"), [(None, None), (b"\x07", [(0, b"\x07" + bytes(_SIZE - 1))])]
)
def test_a_relative_segment_of_a_second_program_is_written_whole_with_data_only(
    data: bytes | None, written: list[tuple[int, bytes]] | None
) -> None:
    first, ui, _controls = _application()
    second, _ui, _controls = _application(data=data)
    image = with_second_program(build_image(first, ui=ui), second)
    memory = image.application_segments[-1].memory
    assert (
        DownloadImage((memory,), ()).masked_writes(
            0, _SIZE, include_initialized=True, whole=True
        )
        or None
    ) == written


def test_an_absolute_segment_without_a_mask_is_written_whole_but_reserved_octets() -> (
    None
):
    app = _absolute()
    image = build_image(app)
    full = image.masked_writes(0x4000, 8, include_initialized=True, whole=True)
    assert full == [(0x4000, b"\x07"), (0x4003, b"\x00\x00\x09\x00\x00")]
    # Otherwise the seed is its Data.
    assert image.masked_writes(0x4000, 8, include_initialized=True) == [
        (0x4000, b"\x07"),
        (0x4005, b"\x09"),
    ]
    ui = app.dynamic_ui()
    assert ui is not None
    assert written_octets(app, ui) == {_SEGMENT: b"\xff\x00\x00\xff\xff\xff\xff\xff"}


def test_an_absolute_segment_without_data_writes_its_parameters_alone() -> None:
    # The product says nothing of the other octets: the device keeps what it has there.
    app = _absolute(data=None)
    image = build_image(app)
    for whole in (True, False):
        assert image.masked_writes(
            0x4000, 8, include_initialized=True, whole=whole
        ) == [(0x4005, b"\x09")]
    ui = app.dynamic_ui()
    assert ui is not None
    assert written_octets(app, ui) == {_SEGMENT: b"\x00\x00\x00\x00\x00\xff\x00\x00"}


def test_an_absolute_segment_of_a_second_program_without_data_is_not_written() -> None:
    first, second = _absolute(), _absolute(data=None)
    assert second.program.static.code is not None
    second.program.static.code.absolute_segment[0].address = 0x5000
    image = with_second_program(build_image(first), second)
    assert not image.masked_writes(0x5000, 8, include_initialized=True, whole=True)
    second.program.static.code.absolute_segment[0].data = b"\x07"
    image = with_second_program(build_image(first), second)
    assert image.masked_writes(0x5000, 8, include_initialized=True, whole=True) == [
        (0x5000, b"\x07" + bytes(7))
    ]


def test_an_absolute_segment_with_a_mask_keeps_its_seed() -> None:
    app = _absolute(mask=b"\xff\xff")
    image = build_image(app)
    assert image.segments[0].whole_mask is None
    assert image.masked_writes(
        0x4000, 8, include_initialized=True, whole=True
    ) == image.masked_writes(0x4000, 8, include_initialized=True)


def test_invalidated_octets_are_left_out_of_a_whole_write_too() -> None:
    from xknxeditor.download.image import (
        MemorySegment,
        _invalidate,  # pyright: ignore[reportPrivateUsage]
        _patch_identity,  # pyright: ignore[reportPrivateUsage]
    )

    full = b"\xff" * 6
    segments = [MemorySegment(0x10, bytes(6), bytes(6), bytes(6), whole_mask=full)]
    _invalidate(segments, 0x12, 0x14)
    assert segments[0].whole_mask == b"\xff\xff\x00\x00\xff\xff"
    assert segments[0].initialized_mask == bytes(6)
    # The identity octets written by every download that writes the seed, a full one too.
    assert _patch_identity(segments, 0x12, b"\x01")
    assert segments[0].whole_mask == b"\xff\xff\xff\x00\xff\xff"
    assert segments[0].initialized_mask == b"\x00\x00\xff\x00\x00\x00"
    # A segment without a whole mask keeps none.
    plain = [MemorySegment(0x10, bytes(2), bytes(2), bytes(2))]
    _invalidate(plain, 0x10, 0x11)
    assert plain[0].whole_mask is None
