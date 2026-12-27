"""Tests for the coupler filter-table bitmap and routed-set computation."""

import pytest

from xknxeditor.download.filter_table import (
    FILTER_TABLE_SIZE,
    addresses_in_filter_table,
    build_filter_table,
    compute_coupler_filter_table,
    is_coupler_address,
    needs_filter_table,
    routed_group_addresses,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_base_choose_t import (
    LdCtrlBaseChoose,
    LdCtrlBaseChooseWhen,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import LdCtrlWriteRelMem
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.prod import Application

from .procedure_support import _application


def test_build_bit_indexing() -> None:
    # ga 0 -> byte 0 bit 0; ga 7 -> byte 0 bit 7; ga 8 -> byte 1 bit 0; ga 65535 -> last byte bit 7.
    table = build_filter_table([0, 7, 8, 65535])
    assert len(table) == FILTER_TABLE_SIZE
    assert table[0] == 0b1000_0001
    assert table[1] == 0b0000_0001
    assert table[8191] == 0b1000_0000


def test_round_trip() -> None:
    gas = [0, 1, 100, 2305, 30000, 65535]  # 2305 = 1/1/1 in 3-level
    table = build_filter_table(gas)
    assert addresses_in_filter_table(table) == sorted(gas)


def test_truncation_drops_out_of_range() -> None:
    # BCU1 coupler stores 3584 bytes -> first 28672 GAs; higher ones are dropped.
    table = build_filter_table([100, 28671, 28672, 65535], length=3584)
    assert len(table) == 3584
    assert addresses_in_filter_table(table) == [100, 28671]


def test_out_of_range_raises() -> None:
    import pytest

    with pytest.raises(ValueError):
        build_filter_table([65536])
    with pytest.raises(ValueError):
        build_filter_table([-1])


def test_is_coupler_address() -> None:
    assert is_coupler_address(0x1100)  # 1.1.0
    assert is_coupler_address(0x1000)  # 1.0.0 (area/backbone coupler)
    assert not is_coupler_address(0x1101)  # 1.1.1
    assert not is_coupler_address(0x110A)  # 1.1.10


def test_routed_crossing_only() -> None:
    # Only addresses linked on BOTH sides cross the coupler.
    inside = [10, 11, 12]
    outside = [11, 12, 13]
    assert routed_group_addresses(inside, outside) == [11, 12]


def _ia(area: int, line: int, device: int) -> int:
    return (area << 12) | (line << 8) | device


def test_compute_coupler_filter_line_coupler() -> None:
    # Line coupler 1.1.0. Devices in line 1.1 are "inside"; devices elsewhere are "outside".
    # GA 100: linked inside (1.1.5) and outside (1.2.5) -> crosses. GA 200: only inside -> blocked.
    # GA 300: only outside -> blocked.
    coupler = _ia(1, 1, 0)
    device_gas = {
        _ia(1, 1, 5): {100, 200},
        _ia(1, 1, 6): {200},
        _ia(1, 2, 5): {100, 300},
        _ia(1, 2, 6): {300},
    }
    table = compute_coupler_filter_table(coupler, device_gas)
    assert addresses_in_filter_table(table) == [100]


def test_compute_coupler_filter_area_coupler() -> None:
    # Area coupler 1.0.0: the whole area 1 is "inside"; area 2 is "outside".
    coupler = _ia(1, 0, 0)
    device_gas = {
        _ia(1, 1, 5): {100},
        _ia(1, 2, 5): {200},
        _ia(2, 1, 5): {100, 200},  # outside area -> both GAs cross
    }
    table = compute_coupler_filter_table(coupler, device_gas)
    assert addresses_in_filter_table(table) == [100, 200]


def test_compute_coupler_filter_length_and_extras() -> None:
    coupler = _ia(1, 1, 0)
    device_gas = {_ia(1, 1, 5): {10}, _ia(1, 2, 5): {10}}
    table = compute_coupler_filter_table(
        coupler, device_gas, length=3584, unfiltered=[7000], additional=[9000]
    )
    assert len(table) == 3584
    assert addresses_in_filter_table(table) == [10, 7000, 9000]


def test_routed_includes_unfiltered_and_additional() -> None:
    routed = routed_group_addresses(
        inside=[10], outside=[99], unfiltered=[500, 500], additional=[600]
    )
    # 10 does not cross (not outside); unfiltered + additional always route; de-duplicated + sorted.
    assert routed == [500, 600]


def _write_mem(
    space: LdCtrlMemAddrSpace, inline_data: bytes | None = None
) -> LdCtrlWriteMem:
    return LdCtrlWriteMem(
        address=512,
        size=3584,
        verify=False,
        inline_data=inline_data,
        address_space=space,
    )


def _write_rel_mem(obj_type: int) -> LdCtrlWriteRelMem:
    return LdCtrlWriteRelMem(
        obj_type=obj_type,
        occurrence=0,
        offset=0,
        size=8192,
        verify=False,
        inline_data=None,
    )


@pytest.mark.parametrize(
    ("control", "needed"),
    [
        (_write_mem(LdCtrlMemAddrSpace.LC_FILTER), True),
        (_write_mem(LdCtrlMemAddrSpace.LC_FILTER, b"\xff"), False),
        (_write_mem(LdCtrlMemAddrSpace.LC_SLAVE), False),
        (_write_rel_mem(6), True),
        (_write_rel_mem(1), False),
        # The parameter that selects it may be changed later.
        (
            LdCtrlBaseChoose(
                param_ref_id="P-1",
                when=[
                    LdCtrlBaseChooseWhen(
                        test="1",
                        default=False,
                        choice=[_write_mem(LdCtrlMemAddrSpace.LC_FILTER)],
                    )
                ],
            ),
            True,
        ),
    ],
)
def test_an_own_procedure_tells_whether_it_needs_a_table(
    control: object, needed: bool
) -> None:
    assert needs_filter_table(_application(LdCtrlConnect(), control)) is needed


def _with_mask(mask: str, style: LoadProcedureStyle | None) -> Application:
    application = _application()
    application.program.mask_version = mask
    application.load_procedure_style = style  # type: ignore[misc]  # pyright: ignore[reportAttributeAccessIssue]
    return application


@pytest.mark.parametrize("mask", ["MV-0912", "MV-091A", "MV-2920"])
def test_without_an_own_procedure_the_mask_tells_it(mask: str) -> None:
    for style in (
        None,
        LoadProcedureStyle.DEFAULT_PROCEDURE,
        LoadProcedureStyle.MERGED_PROCEDURE,
    ):
        assert needs_filter_table(_with_mask(mask, style))
        assert not needs_filter_table(_with_mask("MV-07B0", style))
    # A repeater application of the same hardware with a procedure of its own.
    own = _with_mask(mask, LoadProcedureStyle.PRODUCT_PROCEDURE)
    assert not needs_filter_table(own)
