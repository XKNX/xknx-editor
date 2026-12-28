"""The group communication tables of a System 300 device (mask 0300, property based): the
product's own WriteProp controls write them as properties, with the number of elements of each
table, the group addresses ascending, the links sending first, and each object's flags."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from xknx.telegram.apci import PropertyValueWrite

from xknxeditor.download.group_communication import (
    materialize_group_communication_controls,
)
from xknxeditor.download.image import GroupCommunication, build_image
from xknxeditor.download.merge import resolve_download_controls
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.project_data import GroupObjectLink
from xknxeditor.download.scope import DownloadScope
from xknxeditor.download.secure_config import GroupSecurity
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.prod import Application
from xknxeditor.prod.application import parse_application_xml

from .conftest import FakeDevice
from .system300_tables_support import _APP, _LEGACY, _LEGACY_XML, _MASK, _XML

_GA_LOW = 0x0802
_GA_HIGH = 0x0901


# Object index -> type on the device: the address, association and group object tables.
_OBJECTS = {0: 0, 1: 1, 2: 2, 3: 9}


def _application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FD")[0]


def _image(app: Application):  # type: ignore[no-untyped-def]
    links = [
        GroupObjectLink(f"{_APP}_O-1_R-1", _GA_HIGH, sending=True),
        GroupObjectLink(f"{_APP}_O-1_R-1", _GA_LOW, sending=False),
        GroupObjectLink(f"{_APP}_O-3_R-3", _GA_LOW, sending=False),
    ]
    return build_image(app, group_communication=GroupCommunication(0x1105, links))


def _controls(app: Application, scope: DownloadScope) -> list[object]:
    return materialize_group_communication_controls(
        _image(app),
        resolve_download_controls(app, None, scope=scope),
        {},
        scope,
        property_tables=True,
    )


@dataclass
class _Written:
    """The elements written to one property, joined over its frames."""

    count: int = 0
    data: bytes = b""


def _writes(device: FakeDevice) -> dict[tuple[int, int], _Written]:
    written: dict[tuple[int, int], _Written] = {}
    frames = sorted(
        (w for w in device.sent if isinstance(w, PropertyValueWrite)),
        key=lambda w: (w.object_index, w.property_id, w.start_index),
    )
    for w in frames:
        entry = written.setdefault((w.object_index, w.property_id), _Written())
        entry.count += w.count
        entry.data += w.data
    return written


async def _download(
    scope: DownloadScope, *, association_width: int = 2
) -> dict[tuple[int, int], _Written]:
    app = _application()
    device = FakeDevice(object_types=_OBJECTS, descriptor=0x0300)
    device.property_element_sizes.update(
        {(1, 23): 2, (2, 23): association_width, (3, 51): 6}
    )
    # What the device holds before: its own octets in every group object element.
    device.properties[(3, 51)] = b"\xee" * 18
    programmer = DeviceProgrammer(device)
    programmer.skip_property_verify_probe()
    await LoadProcedureRunner(
        app,
        _image(app),
        programmer,
        controls=resolve_download_controls(app, None, scope=scope),
        scope=scope,
    ).run()
    return _writes(device)


def test_the_tables_are_built_from_the_links() -> None:
    tables = _image(_application()).property_tables
    assert tables is not None
    assert tables.address_data == bytes.fromhex("0802 0901")
    # Sending first, then by object number; each link names its address by its element. Object
    # 3's only link sends: a linked group object always sends on one of its group addresses.
    assert tables.association_data(2) == bytes.fromhex("0201 0103 0101")
    assert tables.association_data(4) == bytes.fromhex("00020001 00010003 00010001")
    # Objects 1..3, with object 2 a hole; bit 5 (read on init) is left out.
    assert len(tables.object_flags) == 3
    assert tables.object_flags[0] & 0x20 == 0
    assert tables.object_flags[0] & 0x5C == 0x54  # communication, write, transmit
    assert tables.object_flags[1] == 0x03


def test_the_security_flags_follow_the_group_object_numbers() -> None:
    app = _application()
    links = [
        GroupObjectLink(f"{_APP}_O-1_R-1", _GA_HIGH, sending=True),
        GroupObjectLink(f"{_APP}_O-3_R-3", _GA_LOW, sending=True),
    ]
    image = build_image(
        app,
        group_communication=GroupCommunication(
            0x1105, links, security=GroupSecurity(keys={_GA_LOW: bytes(16)})
        ),
    )
    assert image.security_tables is not None
    # Objects are numbered from 1, as is PID 61: object 3 is its third element.
    assert image.security_tables.go_flags == bytes([0, 0, 3])


def test_each_table_write_gets_its_number_of_elements() -> None:
    app = _application()
    writes = {
        (c.obj_type, c.prop_id): c.count
        for c in _controls(app, DownloadScope.FULL)
        if isinstance(c, LdCtrlWriteProp)
    }
    assert writes == {(1, 23): 2, (2, 23): 3, (9, 51): 3, (9, 52): 3}
    # A group communication download leaves the references to the parameters.
    grp = {
        (c.obj_type, c.prop_id)
        for c in _controls(app, DownloadScope.GROUP_COMMUNICATION)
        if isinstance(c, LdCtrlWriteProp)
    }
    assert grp == {(1, 23), (2, 23), (9, 51)}
    # A parameters download writes no table, and no empty table write is left either.
    assert not [
        c
        for c in _controls(app, DownloadScope.PARAMETERS)
        if isinstance(c, LdCtrlWriteProp) and c.count == 0
    ]


async def test_a_full_download_writes_the_tables() -> None:
    writes = await _download(DownloadScope.FULL)
    assert writes[(1, 23)].data == bytes.fromhex("0802 0901")
    assert writes[(1, 23)].count == 2
    assert writes[(2, 23)].data == bytes.fromhex("0201 0103 0101")
    objects = writes[(3, 51)]
    assert objects.count == 3
    # Object 1: its flags, and its type from the parameter (65537 = 0x00010001).
    assert objects.data[1] & 0x5C == 0x54
    assert objects.data[2:6] == bytes.fromhex("00010001")
    # Object 2 is a hole.
    assert objects.data[6:12] == bytes.fromhex("000300000000")


async def test_four_octet_associations_follow_the_device() -> None:
    writes = await _download(DownloadScope.FULL, association_width=4)
    assert writes[(2, 23)].data == bytes.fromhex("00020001 00010003 00010001")


async def test_a_group_communication_download_keeps_the_device_bytes() -> None:
    writes = await _download(DownloadScope.GROUP_COMMUNICATION)
    # Only the flags are written; the device's other octets stay.
    objects = writes[(3, 51)].data
    assert objects[0] == 0xEE
    assert objects[1] & 0x5C == 0x54
    assert objects[2:6] == b"\xee" * 4
    assert objects[7] == 0x03
    assert (3, 52) not in writes


async def test_a_parameters_download_writes_no_group_object_element() -> None:
    # The product's writes of PID 51 and 52 have no elements of their own: a download of the
    # parameters alone writes neither, not even the octets its parameters are stored at. They
    # are written by a download with the group communication.
    writes = await _download(DownloadScope.PARAMETERS)
    assert (3, 51) not in writes
    assert (3, 52) not in writes
    assert (1, 23) not in writes
    assert (2, 23) not in writes


def test_the_descriptor_completes_a_plain_system_300_mask() -> None:
    from xknxeditor.download.merge import device_mask_version

    xml = _XML.replace(f'MaskVersion="{_MASK}"', 'MaskVersion="MV-0300"').replace(
        "<LoadProcedure>",
        '<LoadProcedure><LdCtrlCompareProp ObjIdx="0" PropId="72" '
        'InlineData="01000001000000000000" />',
    )
    app = parse_application_xml(xml.encode(), "M-00FD")[0]
    assert app.program.mask_version == "MV-0300"
    assert device_mask_version(app) == _MASK
    assert _image(app).property_tables is not None


async def test_a_memory_configuration_writes_only_its_eeprom_segment() -> None:
    from xknx.telegram.apci import MemoryWrite

    from xknxeditor.download.load_state import LoadState

    app = parse_application_xml(_LEGACY_XML.encode(), "M-00FD")[0]
    links = [
        GroupObjectLink(f"{_LEGACY}_O-1_R-1", _GA_HIGH, sending=True),
        GroupObjectLink(f"{_LEGACY}_O-1_R-1", _GA_LOW, sending=False),
    ]
    image = build_image(app, group_communication=GroupCommunication(0x1105, links))
    device = FakeDevice(descriptor=0x0300)
    programmer = DeviceProgrammer(device)
    programmer.skip_property_verify_probe()
    await LoadProcedureRunner(
        app,
        image,
        programmer,
        controls=resolve_download_controls(app, None, scope=DownloadScope.FULL),
        scope=DownloadScope.FULL,
    ).run()
    written = {
        w.address + i
        for w in device.sent
        if isinstance(w, MemoryWrite)
        for i in range(len(w.data))
    }
    # The EEPROM segment, and in it the count of the group address table (1 + 2).
    assert written == set(range(256, 279))
    assert device.memory[278] == 3
    # The RAM segment of the table is only allocated; LSM 5 is not announced.
    assert device.load_states[1] == LoadState.LOADED
    assert 5 not in device.load_states


@pytest.mark.parametrize(
    ("scope", "count"),
    [
        (DownloadScope.FULL, True),
        (DownloadScope.GROUP_COMMUNICATION, True),
        (DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION, True),
        (DownloadScope.PARAMETERS, False),
    ],
)
def test_the_group_address_count_in_memory_is_a_group_table(
    scope: DownloadScope, count: bool
) -> None:
    """The count of the group address table in the EEPROM segment is written by a download
    of the group communication, not by one of the parameters alone."""
    app = parse_application_xml(_LEGACY_XML.encode(), "M-00FD")[0]
    links = [GroupObjectLink(f"{_LEGACY}_O-1_R-1", _GA_HIGH, sending=True)]
    image = build_image(app, group_communication=GroupCommunication(0x1105, links))
    runner = LoadProcedureRunner(
        app, image, DeviceProgrammer(FakeDevice(descriptor=0x0300)), scope=scope
    )
    written = {
        address + i: value
        for address, data in runner._memory_runs(256, 23) or []
        for i, value in enumerate(data)
    }
    assert (written.get(278) == 2) is count


async def test_a_preview_counts_the_group_address_count_as_a_group_table() -> None:
    """A count in memory that differs is a difference of the group communication, not a
    default the device would only get back by a download."""
    app = parse_application_xml(_LEGACY_XML.encode(), "M-00FD")[0]
    links = [GroupObjectLink(f"{_LEGACY}_O-1_R-1", _GA_HIGH, sending=True)]
    image = build_image(app, group_communication=GroupCommunication(0x1105, links))
    assert image.in_group_tables(278)
    device = FakeDevice(descriptor=0x0300)
    device.memory[278] = 1
    programmer = DeviceProgrammer(device)
    programmer.skip_property_verify_probe()
    report = await LoadProcedureRunner(
        app,
        image,
        programmer,
        controls=resolve_download_controls(
            app, None, scope=DownloadScope.GROUP_COMMUNICATION
        ),
        scope=DownloadScope.GROUP_COMMUNICATION,
    ).preflight()
    [diff] = [
        segment
        for segment in report.segments
        if segment.address <= 278 < segment.address + len(segment.planned)
        and segment.current != segment.planned
    ]
    assert 278 - diff.address in diff.table_bytes
