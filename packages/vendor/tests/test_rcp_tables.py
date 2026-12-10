"""Synthetic table vectors and recovery with explicit limits on link identity."""

from dataclasses import replace

import pytest

from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.tables import (
    Address,
    Association,
    Object,
    format_functions,
    format_tables,
    recover_tables,
)


def test_sorted_addresses_sender_first_wide_associations_and_flags() -> None:
    tables = format_tables(
        (Address(0x1234), Address(0x0123, speaker=True), Address(0x1234, speaker=True)),
        (Association(0, 1, False), Association(1, 0, True), Association(2, 0, False)),
        (Object(0xD7, 0), Object(0x13, 9)),
    )
    assert tables.addresses == bytes.fromhex("000201231234")
    assert tables.associations == bytes.fromhex("0003000100010002000200020001")
    assert tables.objects == bytes.fromhex("0002d7001309")
    assert tables.speakers == b"\x03"
    recovered = recover_tables(tables)
    assert [a.number for a in recovered.addresses] == [0x0123, 0x1234]
    assert [a.address for a in recovered.associations] == [0x0123, 0x1234, 0x1234]
    assert [a.first_for_object for a in recovered.associations] == [True, True, False]
    assert recovered.objects == (Object(0xD7, 0), Object(0x13, 9))


def test_internal_address_assignment_preserves_duplicate_compaction_order() -> None:
    addresses = tuple(Address(n, True) for n in (10, 20, 20, 30, 10, 40, 50))
    tables = format_tables(
        addresses, tuple(Association(i, 0, False) for i in range(7)), (Object(0xD7, 0),)
    )
    assert tables.addresses == b"\0\0"
    assert tables.speakers == b""
    assert [a.address for a in recover_tables(tables).associations] == [
        0xF800,
        0xF801,
        0xF801,
        0xF803,
        0xF800,
        0xF802,
        0xF804,
    ]


def test_internal_and_external_equal_numbers_are_distinct() -> None:
    tables = format_tables(
        (Address(1, True), Address(1)),
        (Association(0, 0, True), Association(1, 0, False)),
        (Object(3, 0),),
        short=True,
    )
    assert tables.associations == bytes.fromhex("000202010101")
    assert [(a.address, a.internal) for a in recover_tables(tables).associations] == [
        (0xF800, True),
        (1, False),
    ]


def test_short_indices_and_external_range_are_validated() -> None:
    with pytest.raises(RcpError, match="Short association"):
        format_tables(
            (Address(1),),
            (Association(0, 255, True),),
            (Object(0, 0),) * 256,
            short=True,
        )
    with pytest.raises(RcpError, match="overlaps"):
        format_tables((Address(0xF800),), (), ())
    with pytest.raises(RcpError, match="absent"):
        format_tables((), (Association(0, 0, False),), (Object(0, 0),))


def test_empty_tables_and_function_pointer_vector() -> None:
    tables = format_tables((), (), ())
    assert tables.addresses == tables.associations == tables.objects == b"\0\0"
    assert tables.speakers == b"\0"
    assert recover_tables(tables).objects == ()
    assert format_functions(((0x01020304, 17), (0x11223344, 18))) == bytes.fromhex(
        "000201020304111122334412"
    )


@pytest.mark.parametrize(
    "field,data",
    [
        ("addresses", b"\0\1"),
        ("objects", b"\0\0x"),
        ("associations", b"\0\1\0\0\0\1"),
        ("associations", b"\0\1\0\1\0\2"),
        ("speakers", b"\x80"),
    ],
)
def test_damaged_device_tables_are_refused(field: str, data: bytes) -> None:
    tables = format_tables((Address(1),), (), (Object(3, 0),))
    with pytest.raises(RcpError):
        recover_tables(replace(tables, **{field: data}))
