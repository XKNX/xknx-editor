"""A download lets the device verify its memory writes wherever the mask offers it (verify
mode, PID 14 bit 2: each write answered with what the device stored), and a coupler whose
procedure clears the filter table with the function property gets only the octets of the
table that are not zero (#430)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from xknx.telegram.apci import (
    FilterTableWrite,
    FunctionPropertyCommand,
    MemoryRead,
    MemoryWrite,
    PropertyValueRead,
    PropertyValueWrite,
)

from xknxeditor.download.image import DownloadImage
from xknxeditor.download.procedure import (
    LoadProcedureRunner,
    _non_zero_runs,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
    ApplicationProgramStaticOptions,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_clear_lcfilter_table_t import (
    LdCtrlClearLcfilterTable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import LdCtrlDisconnect
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem

from .conftest import FakeDevice
from .test_procedure import _application

if TYPE_CHECKING:
    from xknxeditor.prod import Application

_ROUTER = 6


def _app(mask: str, *controls: object, legacy: bool = False) -> Application:
    application = _application(LdCtrlConnect(), *controls, LdCtrlDisconnect())
    program = cast("SimpleNamespace", application.program)
    program.mask_version = mask
    if legacy:
        program.static = SimpleNamespace(
            options=ApplicationProgramStaticOptions(legacy_no_memory_verify_mode=True)
        )
    return application


def _coupler() -> FakeDevice:
    return FakeDevice(object_types={0: 0, 1: _ROUTER}, descriptor=0x0912)


def _write_mem(address: int, data: bytes) -> LdCtrlWriteMem:
    return LdCtrlWriteMem(
        address=address, size=len(data), verify=True, inline_data=data
    )


def _filter_write(size: int) -> LdCtrlWriteMem:
    return LdCtrlWriteMem(
        address=0x200,
        size=size,
        verify=True,
        inline_data=None,
        address_space=LdCtrlMemAddrSpace.LC_FILTER,
    )


def _sent(device: FakeDevice, kind: type) -> list[object]:
    return [p for p in device.sent if isinstance(p, kind)]


def _verify_mode_writes(device: FakeDevice) -> list[bytes]:
    return [
        p.data
        for p in _sent(device, PropertyValueWrite)
        if isinstance(p, PropertyValueWrite)
        and (p.object_index, p.property_id) == (0, 14)
    ]


@pytest.mark.parametrize(
    ("mask", "legacy", "expected"),
    [
        ("MV-0912", False, True),  # a line coupler
        ("MV-0025", False, True),
        ("MV-07B0", False, True),
        ("MV-2920", False, True),
        ("MV-0920", False, False),  # the mask does not offer it
        ("MV-0912", True, False),  # the application asks for the read-back
    ],
)
def test_the_mask_offers_the_verify_mode(
    mask: str, legacy: bool, expected: bool
) -> None:
    runner = LoadProcedureRunner(
        _app(mask, legacy=legacy),
        DownloadImage((), ()),
        DeviceProgrammer(_coupler()),
    )
    assert runner._uses_auto_verify() is expected  # pyright: ignore[reportPrivateUsage]


def test_the_procedure_decides_over_the_mask() -> None:
    runner = LoadProcedureRunner(
        _app("MV-0912"), DownloadImage((), ()), DeviceProgrammer(_coupler())
    )
    runner._memory_auto_verify = False  # pyright: ignore[reportPrivateUsage]
    assert runner._uses_auto_verify() is False  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("property_services", [True, False])
async def test_a_coupler_verifies_by_the_echo_and_reads_nothing_back(
    property_services: bool,
) -> None:
    # A Zennio ZSYLCCL (MV-0912) puts its own value back at 0x0119 a moment after a write; a
    # read-back may see it, the echo of the write does not. The master data gives MV-0912 the
    # management model of a BCU 1, so a download runs it without property services (#430):
    # the mask's feature VerifyMode decides all the same.
    device = _coupler()
    device.properties[0, 14] = b"\x00"
    app = _app("MV-0912", _write_mem(0x0119, b"\x00\x05"), _write_mem(0x0125, b"\x33"))
    await LoadProcedureRunner(
        app,
        DownloadImage((), ()),
        DeviceProgrammer(device),
        property_services=property_services,
    ).run()
    assert _verify_mode_writes(device) == [b"\x04"]
    assert [p.address for p in _sent(device, MemoryWrite)] == [0x0119, 0x0125]  # type: ignore[attr-defined]
    assert not _sent(device, MemoryRead)
    assert (device.memory[0x0119], device.memory[0x011A]) == (0x00, 0x05)


async def test_a_device_without_verify_mode_is_read_back() -> None:
    device = _coupler()
    device.properties[0, 14] = b""  # no PID 14
    app = _app("MV-0912", _write_mem(0x0119, b"\x00\x05"), _write_mem(0x0125, b"\x33"))
    await LoadProcedureRunner(
        app, DownloadImage((), ()), DeviceProgrammer(device)
    ).run()
    assert _verify_mode_writes(device) == []
    assert [p.address for p in _sent(device, MemoryRead)] == [0x0119, 0x0125]  # type: ignore[attr-defined]
    # It is asked once, not before every write.
    pid14_reads = [
        p
        for p in _sent(device, PropertyValueRead)
        if isinstance(p, PropertyValueRead)
        and (p.object_index, p.property_id) == (0, 14)
    ]
    assert len(pid14_reads) == 1


_TABLE = bytes([0xFE, 0x00, 0x00, 0x02, 0x02, 0x00, 0x00, 0x00])


def _filter_writes(device: FakeDevice) -> list[tuple[int, bytes]]:
    return [
        (p.filter_table_address, p.data)
        for p in _sent(device, FilterTableWrite)
        if isinstance(p, FilterTableWrite)
    ]


def _clears(device: FakeDevice) -> list[tuple[int, int, bytes]]:
    return [
        (p.object_index, p.property_id, p.data)
        for p in _sent(device, FunctionPropertyCommand)
        if isinstance(p, FunctionPropertyCommand)
    ]


async def test_a_cleared_filter_table_gets_only_its_octets_that_are_not_zero() -> None:
    device = _coupler()
    app = _app(
        "MV-0912",
        LdCtrlClearLcfilterTable(use_function_prop=True),
        _filter_write(len(_TABLE)),
    )
    image = DownloadImage((), (), filter_table=_TABLE)
    await LoadProcedureRunner(app, image, DeviceProgrammer(device)).run()
    assert _clears(device) == [(1, 56, b"\x00\x01")]
    assert _filter_writes(device) == [(0x200, b"\xfe"), (0x203, b"\x02\x02")]


async def test_without_the_function_property_the_table_is_written_whole() -> None:
    device = _coupler()
    app = _app("MV-0912", LdCtrlClearLcfilterTable(), _filter_write(len(_TABLE)))
    image = DownloadImage((), (), filter_table=_TABLE)
    await LoadProcedureRunner(app, image, DeviceProgrammer(device)).run()
    assert _clears(device) == []
    assert _filter_writes(device) == [(0x200, _TABLE)]


async def test_a_coupler_that_does_not_clear_gets_the_whole_table() -> None:
    device = _coupler()
    device.function_property_return_code = 1
    app = _app(
        "MV-0912",
        LdCtrlClearLcfilterTable(use_function_prop=True),
        _filter_write(len(_TABLE)),
    )
    image = DownloadImage((), (), filter_table=_TABLE)
    await LoadProcedureRunner(app, image, DeviceProgrammer(device)).run()
    assert _clears(device) == [(1, 56, b"\x00\x01")]
    assert _filter_writes(device) == [(0x200, _TABLE)]


def test_the_runs_that_are_not_zero() -> None:
    assert _non_zero_runs([(0x200, _TABLE), (0x300, b"\x00\x07")]) == [
        (0x200, b"\xfe"),
        (0x203, b"\x02\x02"),
        (0x301, b"\x07"),
    ]
    assert _non_zero_runs([(0x200, bytes(4))]) == []
    assert _non_zero_runs([(0x200, b"\x01\x02")]) == [(0x200, b"\x01\x02")]


async def test_the_preview_clears_nothing() -> None:
    device = _coupler()
    app = _app(
        "MV-0912",
        LdCtrlClearLcfilterTable(use_function_prop=True),
        _filter_write(len(_TABLE)),
    )
    image = DownloadImage((), (), filter_table=_TABLE)
    await LoadProcedureRunner(app, image, DeviceProgrammer(device)).preflight()
    assert _clears(device) == []
    assert _filter_writes(device) == []
