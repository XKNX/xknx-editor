"""A download lets the device verify its memory writes wherever the mask offers it (verify
mode, PID 14 bit 2: each write answered with what the device stored), and a coupler whose
procedure clears the filter table with the function property gets only the octets of the
table that are not zero (#430)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import (
    APCI,
    FilterTableOpen,
    FilterTableRead,
    FilterTableWrite,
    FunctionPropertyCommand,
    MemoryExtendedRead,
    MemoryExtendedWrite,
    MemoryRead,
    MemoryWrite,
    PropertyValueRead,
    PropertyValueWrite,
    UserMemoryWrite,
)

from packages.download.tests.verify_mode_and_filter_clear_support import (
    _ROUTER,
    _app,
    _coupler,
    _filter_write,
)
from xknxeditor.download.errors import CompareMismatch, SerialNumberDiffers
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.procedure import (
    LoadProcedureRunner,
    _non_zero_runs,  # pyright: ignore[reportPrivateUsage]
    memory_services,
)
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.serial_check import SerialNumberCheck
from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
    ApplicationProgramStaticOptions,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_clear_lcfilter_table_t import (
    LdCtrlClearLcfilterTable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem

from .conftest import FakeDevice

if TYPE_CHECKING:
    from xknxeditor.download.programmer import ConnectionManager
    from xknxeditor.prod import Application


def _write_mem(address: int, data: bytes) -> LdCtrlWriteMem:
    return LdCtrlWriteMem(
        address=address, size=len(data), verify=True, inline_data=data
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


async def test_another_device_found_when_the_clearing_connects_is_not_written() -> None:
    # A procedure that begins with the clearing, without a connect of its own.
    device = _coupler()
    device.properties[0, 11] = bytes.fromhex("00FA12345678")

    async def open_() -> FakeDevice:
        return device

    async def close() -> None:
        return None

    controls = [
        LdCtrlClearLcfilterTable(use_function_prop=True),
        _filter_write(len(_TABLE)),
    ]
    runner = LoadProcedureRunner(
        _app("MV-0912"),
        DownloadImage((), (), filter_table=_TABLE),
        connection_manager=cast(
            "ConnectionManager", SimpleNamespace(open=open_, close=close)
        ),
        controls=controls,
        serial_check=SerialNumberCheck(
            IndividualAddress("1.1.0"), bytes.fromhex("00FA0A0B0C0D")
        ),
    )
    with pytest.raises(SerialNumberDiffers):
        await runner.run()
    assert _clears(device) == []
    assert _filter_writes(device) == []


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


def _extended_app(mask: str, *controls: object) -> Application:
    """An application whose device takes the extended memory services."""
    application = _app(mask, *controls)
    cast("SimpleNamespace", application.program).static = SimpleNamespace(
        options=ApplicationProgramStaticOptions(supports_extended_memory_services=True)
    )
    return application


def _extended_programmer(device: FakeDevice, app: Application) -> DeviceProgrammer:
    programmer = DeviceProgrammer(device)
    memory_services(app).apply(programmer)
    return programmer


async def test_a_coupler_with_extended_memory_services_keeps_its_verify_mode_off() -> (
    None
):
    # As ETS 6.4.1 loads the Schneider MTN6500-0101 (MV-0912): the filter table with
    # A_MemoryExtended_Write, whose response confirms each write, and no access to PID 14.
    # The coupler does not restart after its load, so a verify mode would stay on.
    device = _coupler()
    app = _extended_app(
        "MV-0912",
        LdCtrlClearLcfilterTable(use_function_prop=True),
        _filter_write(len(_TABLE)),
    )
    image = DownloadImage((), (), filter_table=_TABLE)
    await LoadProcedureRunner(app, image, _extended_programmer(device, app)).run()
    assert [
        (p.address, p.data)
        for p in _sent(device, MemoryExtendedWrite)
        if isinstance(p, MemoryExtendedWrite)
    ] == [(0x200, b"\xfe"), (0x203, b"\x02\x02")]
    assert not _sent(device, FilterTableOpen) + _sent(device, FilterTableWrite)
    assert _verify_mode_writes(device) == []


@pytest.mark.parametrize(
    ("address_space", "written_with", "verify_mode"),
    [
        (LdCtrlMemAddrSpace.STANDARD, MemoryExtendedWrite, []),
        # The user memory has no extended service.
        (LdCtrlMemAddrSpace.USER, UserMemoryWrite, [b"\x04"]),
    ],
)
async def test_the_verify_mode_is_for_the_standard_memory_services(
    address_space: LdCtrlMemAddrSpace, written_with: type, verify_mode: list[bytes]
) -> None:
    device = FakeDevice(descriptor=0x07B0)
    control = _write_mem(0x4000, b"\x01\x02")
    control.address_space = address_space
    app = _extended_app("MV-07B0", control)
    await LoadProcedureRunner(
        app, DownloadImage((), ()), _extended_programmer(device, app)
    ).run()
    assert [p.data for p in _sent(device, written_with)] == [b"\x01\x02"]  # type: ignore[attr-defined]
    assert _verify_mode_writes(device) == verify_mode


async def test_the_filter_table_falls_back_to_its_own_services() -> None:
    device = _coupler()
    device.extended_memory_unanswered = True
    programmer = DeviceProgrammer(device)
    programmer.extended_memory = programmer.extended_memory_fallback = True
    await programmer.write_filter_table(0x200, _TABLE, verify=True)
    assert _filter_writes(device) == [(0x200, _TABLE)]
    assert bytes(device.filter_table[0x200 + n] for n in range(len(_TABLE))) == _TABLE


_OWN_OCTET = 0x0119


class _PutsItsOwnOctetBack(FakeDevice):
    """Takes no extended memory services after all, and puts its own octet back after a write
    (as a Zennio ZSYLCCL does, #430): a read-back sees it, the echo of the write does not."""

    def __init__(self) -> None:
        super().__init__(object_types={0: 0, 1: _ROUTER}, descriptor=0x0912)
        self.extended_memory_unanswered = True
        self.properties[0, 14] = b"\x00"

    def _store_memory(self, address: int, data: bytes) -> None:
        super()._store_memory(address, data)
        if address <= _OWN_OCTET < address + len(data):
            self.memory[_OWN_OCTET] = 0x77

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        await super().send_data(payload, wait_for_ack)
        if isinstance(payload, FilterTableWrite):
            self.filter_table[0x200] = 0x77


def _fallback_app(mask: str, *controls: object) -> Application:
    """An application whose device may fall back to the standard memory services."""
    application = _extended_app(mask, *controls)
    cast("SimpleNamespace", application).id = "M-0071_A-4381-12-8943"
    return application


async def test_a_memory_write_that_falls_back_is_verified_by_the_echo() -> None:
    device = _PutsItsOwnOctetBack()
    app = _fallback_app(
        "MV-0912", _write_mem(_OWN_OCTET, b"\x00\x05"), _write_mem(0x0125, b"\x33")
    )
    await LoadProcedureRunner(
        app, DownloadImage((), ()), _extended_programmer(device, app)
    ).run()
    # The verify mode goes on after the extended service failed, before the standard write.
    assert [
        type(p)
        for p in device.sent
        if isinstance(p, MemoryExtendedWrite | PropertyValueWrite | MemoryWrite)
    ] == [MemoryExtendedWrite, PropertyValueWrite, MemoryWrite, MemoryWrite]
    assert _verify_mode_writes(device) == [b"\x04"]
    assert not _sent(device, MemoryRead)
    assert (device.memory[0x011A], device.memory[0x0125]) == (0x05, 0x33)


async def test_a_filter_table_write_that_falls_back_is_verified_by_the_echo() -> None:
    device = _PutsItsOwnOctetBack()
    app = _fallback_app("MV-0912", _filter_write(len(_TABLE)))
    image = DownloadImage((), (), filter_table=_TABLE)
    await LoadProcedureRunner(app, image, _extended_programmer(device, app)).run()
    assert len(_sent(device, MemoryExtendedWrite)) == 1
    assert _verify_mode_writes(device) == [b"\x04"]
    assert _filter_writes(device) == [(0x200, _TABLE)]
    assert not _sent(device, FilterTableRead)


async def test_a_write_whose_first_read_falls_back_is_verified_by_the_echo() -> None:
    # The bits the product data leaves out are read first, with an extended service on a
    # device that takes long frames: that read already falls back.
    device = _PutsItsOwnOctetBack()
    device.memory[_OWN_OCTET + 1] = 0xF0
    app = _fallback_app("MV-0912", _write_mem(_OWN_OCTET, b"\x00\x05"))
    image = DownloadImage((), (), bit_masks={_OWN_OCTET + 1: 0x0F})
    programmer = _extended_programmer(device, app)
    programmer.max_apdu_length = 55
    await LoadProcedureRunner(app, image, programmer).run()
    assert len(_sent(device, MemoryExtendedRead)) == 1
    assert not _sent(device, MemoryExtendedWrite)
    assert _verify_mode_writes(device) == [b"\x04"]
    assert device.memory[_OWN_OCTET + 1] == 0xF5


async def test_a_fallback_does_not_verify_against_the_applications_wish() -> None:
    device = _PutsItsOwnOctetBack()
    app = _fallback_app("MV-0912", _write_mem(0x0125, b"\x33"))
    cast(
        "SimpleNamespace", app.program
    ).static.options.legacy_no_memory_verify_mode = True
    await LoadProcedureRunner(
        app, DownloadImage((), ()), _extended_programmer(device, app)
    ).run()
    assert _verify_mode_writes(device) == []
    assert _sent(device, MemoryWrite)


async def test_a_preview_that_falls_back_leaves_the_verify_mode_alone() -> None:
    device = _PutsItsOwnOctetBack()
    app = _fallback_app("MV-0912", _write_mem(0x0125, b"\x33"))
    programmer = _extended_programmer(device, app)
    programmer.max_apdu_length = 55
    await LoadProcedureRunner(app, DownloadImage((), ()), programmer).preflight()
    assert _sent(device, MemoryExtendedRead)
    assert not programmer.extended_memory
    assert not _sent(device, PropertyValueWrite) + _sent(device, MemoryWrite)


async def test_a_wrong_crc_fails_a_write_the_procedure_does_not_verify() -> None:
    device = FakeDevice(descriptor=0x07B0)
    device.extended_write_code = 1
    device.extended_crc = 0x1234
    control = _write_mem(0x4000, b"\x01\x02")
    control.verify = False
    app = _extended_app("MV-07B0", control)
    with pytest.raises(CompareMismatch, match="CRC 1234"):
        await LoadProcedureRunner(
            app, DownloadImage((), ()), _extended_programmer(device, app)
        ).run()
    assert not _sent(device, MemoryRead)
