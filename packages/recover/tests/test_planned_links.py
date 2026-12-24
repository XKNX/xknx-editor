"""The links an image tells it writes (``DownloadImage.group_table_contents``) are those read back
from its tables, also which address each object sends on: a programming test compares the two."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from packages.download.tests.test_bcu1_tables import (
    _BASE,  # pyright: ignore[reportPrivateUsage]
    _SEGMENT,  # pyright: ignore[reportPrivateUsage]
    _UI,  # pyright: ignore[reportPrivateUsage]
    _application,  # pyright: ignore[reportPrivateUsage]
    _com_object,  # pyright: ignore[reportPrivateUsage]
    _seed,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.download import GroupCommunication, GroupObjectLink
from xknxeditor.download.image import (
    _group_communication_segments,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.download.tables import (
    Association,
    GroupLink,
    build_association_table,
    in_table_order,
    table_links,
)
from xknxeditor.download.tables_systemb import build_association_table_b
from xknxeditor.recover.tables_decode import (
    DecodedLink,
    decode_association_table,
    decode_association_table_b,
    decode_group_address_table,
)

# Object 1 sends on the higher address, object 2 on the first one of two, object 0 only
# receives.
_LINKS = [(1, 0x090D, False), (1, 0x0A01, True), (2, 0x0A01, True), (2, 0x0B00, False)]
_ADDRESSES = [0x090D, 0x0A01, 0x0B00]


def _plain(
    links: Sequence[GroupLink] | Sequence[DecodedLink],
) -> list[tuple[int, int, bool]]:
    return [(x.group_object_number, x.group_address, x.sending) for x in links]


@pytest.mark.parametrize("mask", ["MV-0011", "MV-0020", "MV-0701"])
def test_memory_mapped_tables(mask: str) -> None:
    nodes = [
        _com_object(n, read=True, write=True, transmit=True, update=True)
        for n in range(3)
    ]
    tables = _group_communication_segments(
        _application(mask),  # type: ignore[arg-type]
        _UI(nodes),  # type: ignore[arg-type]
        {_SEGMENT: _BASE},
        {_SEGMENT: (_seed(), bytes(256))},
        GroupCommunication(
            device_address=0x1133,
            links=[
                GroupObjectLink(f"O-{number}_R", address, sending)
                for number, address, sending in _LINKS
            ],
        ),
    )
    data = {segment.address: segment.data for segment in tables.segments}
    _own, addresses = decode_group_address_table(data[0x0116])
    read = decode_association_table(
        data[0x013B], addresses, reserved_slots=mask != "MV-0701"
    )
    assert tables.contents is not None and tables.contents.links is not None
    assert list(tables.contents.group_addresses) == addresses == _ADDRESSES
    assert _plain(tables.contents.links) == _plain(read)
    assert sorted(_plain(read)) == sorted(_LINKS)


def _associations(first_index: int) -> list[Association]:
    return [
        Association(_ADDRESSES.index(address) + first_index, number, sending)
        for number, address, sending in _LINKS
    ]


def test_tables_without_reserved_slots() -> None:
    own, system_b = _associations(1), _associations(0)
    for associations, first, read in (
        (own, 1, decode_association_table(build_association_table(own), _ADDRESSES)),
        (
            system_b,
            0,
            decode_association_table_b(build_association_table_b(system_b), _ADDRESSES),
        ),
    ):
        links = table_links(in_table_order(associations), _ADDRESSES, first_index=first)
        assert _plain(links) == _plain(read)


def test_an_object_sends_on_one_address() -> None:
    # Two marked as sending: the device sends on the first of the table.
    both = [Association(1, 5, sending=True), Association(0, 5, sending=True)]
    links = table_links(in_table_order(both), _ADDRESSES, first_index=0)
    assert _plain(links) == [(5, 0x090D, True), (5, 0x0A01, False)]


def test_an_entry_for_no_address_is_no_link() -> None:
    unused = [Association(0xFE, 0, sending=False), Association(1, 1)]
    links = table_links(unused, _ADDRESSES, first_index=1, reserved_slots=True)
    assert _plain(links) == [(1, 0x090D, True)]
