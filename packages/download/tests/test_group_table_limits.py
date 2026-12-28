"""What ``group_table_limits`` says fits is what the table builders accept, for every way a
download keeps the group address table and the association table."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from packages.download.tests import (
    bcu1_tables_support as bcu,
)
from packages.download.tests import (
    packed_tables_support as m112,
)
from packages.download.tests.system300_tables_support import _LEGACY_XML, _XML
from xknxeditor.download.errors import TooManyEntries
from xknxeditor.download.image import (
    GroupCommunication,
    _group_communication_segments,
    build_image,
    group_table_limits,
)
from xknxeditor.download.project_data import GroupObjectLink
from xknxeditor.download.tables import GroupTableLimits
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.prod.application import parse_application_xml

# Whether a download refuses this many group addresses and links.
type Refuses = Callable[[int, int], bool]


def _links(refs: list[str], addresses: int, links: int) -> list[GroupObjectLink]:
    """``links`` links on ``addresses`` group addresses, each address used."""
    return [
        GroupObjectLink(refs[i % len(refs)], 0x0800 + i % addresses, sending=False)
        for i in range(links)
    ]


def _refused(build: Callable[[], object]) -> bool:
    try:
        build()
    except TooManyEntries:
        return True
    return False


def _segments(application: Any, bases: dict[str, int], seeds: Any) -> Refuses:
    nodes = [
        bcu._com_object(n, read=True, write=True, transmit=True, update=True)
        for n in range(3)
    ]

    def refuses(addresses: int, links: int) -> bool:
        gc = GroupCommunication(
            0x1101, _links([node.ref_id for node in nodes], addresses, links)
        )
        return _refused(
            lambda: _group_communication_segments(
                application,
                bcu._UI(nodes),  # type: ignore[arg-type]
                bases,
                seeds,
                gc,
            )
        )

    return refuses


def _m112(
    *, mask: str = "MV-0705", dynamic: bool = True, entries: tuple[int, int], **kw: int
) -> tuple[Any, Refuses]:
    application = m112._application(mask, dynamic=dynamic)
    static = application.program.static
    static.address_table.max_entries, static.association_table.max_entries = entries
    address, association = static.code.absolute_segment
    address.size = kw.get("size", address.size)
    association.address = kw.get("association", association.address)
    bases = {address.id: address.address, association.id: association.address}
    return application, _segments(application, bases, {})


def _bcu(
    mask: str, *, dynamic: bool, checksum: bool = False, offset: int = 59
) -> tuple[Any, Refuses]:
    controls: list[object] = [
        LdCtrlAbsSegment(
            lsm_idx=1,
            seg_type=0,
            address=0x0116,
            size=40,
            access=0xFF,
            mem_type=3,
            seg_flags=0x80 if checksum else 0,
        )
    ]
    application = bcu._application(
        mask, dynamic=dynamic, association_offset=offset, controls=controls
    )
    seed = bcu._seed()
    return application, _segments(
        application, {bcu._SEGMENT: bcu._BASE}, {bcu._SEGMENT: (seed, bytes(256))}
    )


def _parsed(xml: bytes, manufacturer: str) -> tuple[Any, Refuses]:
    (application,) = parse_application_xml(xml, manufacturer)
    ui = application.dynamic_ui()
    assert ui is not None
    objects = {ref["ref_id"] for ref in ui.declared_com_objects()}
    active: list[str] = []
    stack: list[Any] = list(ui.ui())
    while stack:
        node = stack.pop()
        if getattr(node, "ref_id", None) in objects:
            active.append(node.ref_id)
        stack.extend(getattr(node, "children", ()))
    assert active

    def refuses(addresses: int, links: int) -> bool:
        gc = GroupCommunication(0x1101, _links(active, addresses, links))
        return _refused(lambda: build_image(application, group_communication=gc))

    return application, refuses


def _systemb() -> tuple[Any, Refuses]:
    xml = Path(__file__).parent / "fixtures/systemb_application.xml"
    return _parsed(
        xml.read_bytes().replace(
            b'<AssociationTable MaxEntries="128" />',
            b'<AssociationTable MaxEntries="140" />',
        ),
        "M-00FA",
    )


_EXACT = {
    "0701": lambda: _m112(mask="MV-0701", dynamic=False, entries=(20, 30)),
    "0701, the count octet is less": lambda: _m112(
        mask="MV-0701", dynamic=False, entries=(300, 400)
    ),
    "packed": lambda: _m112(entries=(10, 20)),
    "packed, little room": lambda: _m112(entries=(10, 20), size=41, association=0x4020),
    "packed, room for few": lambda: _m112(entries=(10, 0), association=0x4012),
    "packed into a small segment": lambda: _m112(entries=(10, 200), size=61),
    "System B": _systemb,
    "System 300, properties": lambda: _parsed(_XML.encode(), "M-00FD"),
    "System 300, memory": lambda: _parsed(_LEGACY_XML.encode(), "M-00FD"),
}


@pytest.mark.parametrize("name", _EXACT)
def test_the_limits_are_those_of_the_download(name: str) -> None:
    application, refuses = _EXACT[name]()
    limits = group_table_limits(application)
    assert limits.addresses is not None
    beside = {
        n: limits.link_places(n) for n in {1, limits.addresses // 2, limits.addresses}
    }
    # The links around their limit, with few and with many group addresses.
    for addresses, places in beside.items():
        if places is None:
            continue
        for links in range(max(places - 1, addresses), places + 3):
            assert refuses(addresses, links) != limits.hold(addresses, links), (
                addresses,
                links,
            )
    # The group addresses around theirs, with one link each.
    for addresses in range(max(1, limits.addresses - 1), limits.addresses + 3):
        if limits.link_places(addresses) is not None or addresses > limits.addresses:
            assert refuses(addresses, addresses) != limits.hold(addresses, addresses)


@pytest.mark.parametrize(
    ("mask", "dynamic", "checksum", "limits"),
    [
        ("MV-0012", False, False, GroupTableLimits(17, 17)),
        # 0 group addresses and 17 links declared, in one room.
        ("MV-0012", True, False, GroupTableLimits(254, 255, 34)),
        ("MV-0020", False, False, GroupTableLimits(17, 17)),
        # From 0119h to the end of the association table, 013Bh + 1 + 2 * 17, less its count.
        ("MV-0020", True, False, GroupTableLimits(254, 255, 68)),
        ("MV-0020", True, True, GroupTableLimits(254, 255, 67)),
    ],
)
def test_bcu_limits_refuse_nothing_the_download_takes(
    mask: str, dynamic: bool, checksum: bool, limits: GroupTableLimits
) -> None:
    """The reserved slots of an association list can take up places, so a download can refuse
    fewer links than the limits: never the other way round. Without spare slots both agree."""
    application, refuses = _bcu(mask, dynamic=dynamic, checksum=checksum)
    assert group_table_limits(application) == limits
    agreed = 0
    for addresses in range(1, 22):
        for links in range(addresses, 40):
            if not limits.hold(addresses, links):
                assert refuses(addresses, links), (addresses, links)
            elif not refuses(addresses, links):
                agreed += 1
    assert agreed
    # One group address per link: no slot is lost.
    fits = max(n for n in range(3, 40) if limits.hold(n, n))
    assert not refuses(fits, fits)
    assert refuses(fits + 1, fits + 1)


def test_nothing_is_told_where_no_table_is_declared() -> None:
    application = m112._application("MV-0701", dynamic=False)
    static = application.program.static
    static.address_table = static.association_table = None
    assert group_table_limits(application) == GroupTableLimits()  # type: ignore[arg-type]
    application = bcu._application("MV-0020")
    application.program.static.association_table = None
    assert group_table_limits(application) == GroupTableLimits()  # type: ignore[arg-type]
    application = SimpleNamespace(**vars(m112._application("MV-0705")))
    application.program.static.association_table = None
    assert group_table_limits(application) == GroupTableLimits(254)  # type: ignore[arg-type]
    # Product data that leaves no room even without a group address says nothing.
    application, _ = _m112(entries=(10, 0), association=0x4000)
    assert group_table_limits(application) == GroupTableLimits()


@pytest.mark.parametrize(
    "limits",
    [
        GroupTableLimits(),
        GroupTableLimits(5, 7),
        GroupTableLimits(9, 9, 20),
        GroupTableLimits(9, 9, 40, links_known_to=4),
    ],
)
def test_the_quick_answer_holds_whatever_the_addresses(
    limits: GroupTableLimits,
) -> None:
    for most in range(15):
        if limits.hold_any(most):
            assert all(
                limits.hold(addresses, links)
                for links in range(most + 1)
                for addresses in range(links + 1)
            )
