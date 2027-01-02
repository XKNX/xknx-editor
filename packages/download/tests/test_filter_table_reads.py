"""LoadImageMem and CompareMem in a coupler's filter table (``AddressSpace="LcFilter"``): an
address space of its own that only the A_FilterTable services reach."""

from __future__ import annotations

import pytest
from xknx.telegram.apci import FilterTableRead, FilterTableWrite, MemoryRead

from xknxeditor.download.errors import CompareMismatch
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.namespaces.intermediate.ld_ctrl_clear_lcfilter_table_t import (
    LdCtrlClearLcfilterTable,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_compare_mem_t import LdCtrlCompareMem
from xknxeditor.namespaces.intermediate.ld_ctrl_load_image_mem_t import (
    LdCtrlLoadImageMem,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem

from .conftest import FakeDevice
from .procedure_support import _application  # pyright: ignore[reportPrivateUsage]

_FILTER = LdCtrlMemAddrSpace.LC_FILTER
_START = 0x0200
# More than one block of the A_FilterTable services (11 octets).
_TABLE = bytes(range(1, 15))
_OTHER = bytes(len(_TABLE))


def _runner(
    *controls: object,
    held: bytes = _TABLE,
    standard: bytes = _OTHER,
    table: bytes | None = None,
) -> tuple[LoadProcedureRunner, FakeDevice]:
    """A coupler with ``held`` in its filter table and ``standard`` at the same addresses of its
    standard memory, and ``table`` as the computed filter table."""
    device = FakeDevice(object_types={0: 0, 1: 6})
    device.filter_table = {_START + n: octet for n, octet in enumerate(held)}
    device.memory.update({_START + n: octet for n, octet in enumerate(standard)})
    image = DownloadImage(segments=(), properties=(), filter_table=table)
    return (
        LoadProcedureRunner(_application(*controls), image, DeviceProgrammer(device)),
        device,
    )


def _compare(
    data: bytes | None = _TABLE, *, space: LdCtrlMemAddrSpace = _FILTER
) -> LdCtrlCompareMem:
    return LdCtrlCompareMem(
        address=_START, size=len(_TABLE), inline_data=data, address_space=space
    )


def _write(size: int = len(_TABLE)) -> LdCtrlWriteMem:
    return LdCtrlWriteMem(
        address=_START,
        size=size,
        verify=False,
        inline_data=None,
        address_space=_FILTER,
    )


def _assert_only_filter_table_reads(device: FakeDevice) -> None:
    assert any(isinstance(p, FilterTableRead) for p in device.sent)
    assert not any(isinstance(p, MemoryRead) for p in device.sent)


@pytest.mark.parametrize("preview", [False, True])
async def test_a_compare_reads_the_filter_table(preview: bool) -> None:
    runner, device = _runner(_compare())
    await (runner.preflight() if preview else runner.run())
    _assert_only_filter_table_reads(device)


@pytest.mark.parametrize("preview", [False, True])
async def test_a_compare_finds_a_difference_in_the_filter_table(preview: bool) -> None:
    # The standard memory holds the expected octets: a compare there would pass.
    runner, device = _runner(_compare(), held=_OTHER, standard=_TABLE)
    with pytest.raises(CompareMismatch, match="filter table compare failed at 0x0200"):
        await (runner.preflight() if preview else runner.run())
    _assert_only_filter_table_reads(device)


async def test_a_compare_without_inline_data_checks_the_computed_table() -> None:
    runner, device = _runner(_write(), _compare(None), held=_OTHER, table=_TABLE)
    await runner.run()
    _assert_only_filter_table_reads(device)


async def test_load_image_reads_the_filter_table_into_the_image() -> None:
    # The computed table has only the first two octets; what LoadImageMem read fills the rest
    # of the write.
    runner, device = _runner(
        LdCtrlLoadImageMem(address=_START, size=len(_TABLE), address_space=_FILTER),
        _write(),
        table=b"\xaa\xbb",
    )
    await runner.run()
    held = bytes(device.filter_table[_START + n] for n in range(len(_TABLE)))
    assert held == b"\xaa\xbb" + _TABLE[2:]
    _assert_only_filter_table_reads(device)


@pytest.mark.parametrize(
    "change", [_write(), LdCtrlClearLcfilterTable(use_function_prop=True)]
)
async def test_a_preview_does_not_check_a_compare_after_a_change_it_left_out(
    change: object,
) -> None:
    runner, device = _runner(change, _compare(), held=_OTHER, table=_TABLE)
    await runner.preflight()
    assert not any(isinstance(p, FilterTableWrite) for p in device.sent)


async def test_a_preview_checks_a_compare_after_a_clear_that_does_nothing() -> None:
    runner, _ = _runner(
        LdCtrlClearLcfilterTable(use_function_prop=False), _compare(), held=_OTHER
    )
    with pytest.raises(CompareMismatch, match="filter table"):
        await runner.preflight()


async def test_a_preview_keeps_the_filter_table_apart_from_the_standard_memory() -> (
    None
):
    # The same addresses in the other space were not written: still compared.
    runner, _ = _runner(
        _write(), _compare(space=LdCtrlMemAddrSpace.STANDARD), table=_TABLE
    )
    with pytest.raises(CompareMismatch, match=r"^memory compare failed"):
        await runner.preflight()

    written = LdCtrlWriteMem(
        address=_START, size=len(_TABLE), verify=False, inline_data=_TABLE
    )
    runner, _ = _runner(written, _compare(), held=_OTHER)
    with pytest.raises(CompareMismatch, match=r"^filter table compare failed"):
        await runner.preflight()
