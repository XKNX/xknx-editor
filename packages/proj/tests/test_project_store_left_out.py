"""What an export to the ETS project store tells it leaves out."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from packages.proj.tests.project_store_serialize_support import (
    INSTALLER_GUID,
    _project,
    _session,
)
from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.project_store_left_out import (
    STORE_BCU_KEY,
    LeftOut,
    LeftOutGroup,
    LeftOutKind,
    left_out_of_store,
)
from xknxeditor.proj.core.project_store_serialize import (
    build_store_streams,
    write_project_store,
)
from xknxeditor.proj.models import (
    Device,
    DeviceAdditionalAddress,
    Function,
    Installation,
    Line,
    Project,
    Segment,
    Trade,
)

# pyright: reportPrivateUsage=false

_KEY = "c2VjcmV0LXRvb2wta2V5IQ=="
_KIND = LeftOutKind


def _zip(*names: str) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name in names:
            archive.writestr(name, b"x")
    return data.getvalue()


def _fill(session: Session, project: Project, inst: Installation) -> None:
    """Gives the project everything the store does not get, each kind another number of times
    where that is possible."""
    main = next(a for a in inst.areas if a.address == 1)
    line = main.lines[0]
    segment = line.segments[0]
    first = segment.devices[0]
    others = [
        Device(address=n, name=f"D{n}", product_ref_id="M-0083_H-1_P-X")
        for n in range(2, 8)
    ]
    segment.devices.extend(others)
    devices = [first, *others]

    for device in devices[:6]:
        device.serial_number = "AIMAAAAB"
    devices[0].last_download = "2027-01-01T00:00:00Z"
    devices[1].parameters_loaded = True
    devices[2].extra_attributes = {"LoadedImage": "AAAA"}
    for device in devices[3:5]:
        device.extra_subtrees = {"Security": f'<Security ToolKey="{_KEY}" />'}
    devices[5].extra_subtrees = {
        "BusInterfaces": f'<BusInterfaces><BusInterface Password="{_KEY}" /></BusInterfaces>'
    }
    devices[6].extra_subtrees = {
        "ChannelInstances": '<ChannelInstances><ChannelInstance RefId="CH-1" Name="Hall" />'
        "</ChannelInstances>"
    }
    devices[0].extra_subtrees = {
        "RfFastAckSlots": "<RfFastAckSlots><Slot /></RfFastAckSlots>"
    }
    devices[1].extra_attributes = {"IsRFRetransmitter": "true"}
    devices[2].additional_addresses = [
        DeviceAdditionalAddress(address=20, name="Tunnel", description="For the tablet")
    ]
    devices[0].installation_hints = "Behind the panel"
    devices[1].installation_hints = r"{\rtf1\ansi Behind the \b door\b0}"
    devices[2].completion_status = "Tested"

    main.description = "Ground floor"
    line.comment = "Left riser"
    radio = Line(address=2, name="", additional_group_addresses="2305,2306")
    radio.segments = [
        Segment(
            number=0,
            medium_type="MT-2",
            domain_address=0x1234,
            bus_access={"Name": "USB", "Parameter": "x"},
        ),
        Segment(number=1, name="Attic", medium_type="MT-2", domain_address=0x1235),
    ]
    main.lines.append(radio)

    room = next(s for s in inst.spaces if s.space_type == "Room")
    room.completion_status = "Accepted"
    room.functions = [Function(name=f"F{n}") for n in range(3)]
    parent = Trade(name="Lighting")
    child = Trade(name="Dimmers")
    parent.children = [child]
    inst.trades = [parent, child]
    inst.extra_attributes = {
        "BCUKey": "305419896",
        "IPRoutingMulticastAddress": "224.0.23.99",
        "IPRoutingBackboneKey": _KEY,
    }
    inst.p2p_links_xml = "<P2PLinks><P2PLink /><P2PLink /></P2PLinks>"
    inst.unassigned_devices_xml = ['<DeviceInstance Id="P-9001-0_DI-99" />']
    session.add(Device(segment_id=None, name="Loose", product_ref_id="M-0083_H-1_P-X"))

    project.extra_attributes = {
        "ProjectStart": "2026-01-01",
        "ProjectNumber": "42",
        "ContractNumber": "",
    }
    project.info_subtrees = {
        "Tags": '<Tags><Tag Text="a" /></Tags>',
        "HistoryEntries": "<HistoryEntries><HistoryEntry /><HistoryEntry /></HistoryEntries>",
        "DeviceCertificates": f'<DeviceCertificates><DeviceCertificate FDSK="{_KEY}" />'
        "</DeviceCertificates>",
    }
    project.imported_project_files = _zip(
        "UserFiles/plan.pdf", "AddinData/M0083-A0041/x.dat"
    )
    project.extra_subtrees = {
        "UserFiles": '<UserFiles><UserFile Filename="plan.pdf" />'
        '<UserFile Filename="lost.pdf" /></UserFiles>'
    }
    session.flush()


_EVERYTHING = {
    _KIND.UNASSIGNED_DEVICES: 2,
    _KIND.SERIAL_NUMBER: 6,
    _KIND.LOADED_STATE: 3,
    _KIND.SECURITY: 3,
    _KIND.BUS_INTERFACES: 1,
    _KIND.INSTALLATION_HINTS: 2,
    _KIND.DEVICE_DETAILS: 4,
    _KIND.TOPOLOGY_TEXTS: 3,
    _KIND.DOMAIN_ADDRESS: 2,
    _KIND.LINE_GROUP_ADDRESSES: 1,
    _KIND.BUS_ACCESS: 1,
    _KIND.IP_ROUTING: 1,
    _KIND.FUNCTIONS: 3,
    _KIND.TRADES: 2,
    _KIND.COMPLETION_STATUS: 2,
    _KIND.BCU_KEY: 1,
    _KIND.POINT_TO_POINT: 2,
    _KIND.DEVICE_CERTIFICATES: 1,
    _KIND.USER_FILES: 2,
    _KIND.PROJECT_DETAILS: 4,
}


def test_every_kind_a_project_has_is_counted() -> None:
    assert set(_EVERYTHING) == set(LeftOutKind)
    with _session() as session:
        project, inst = _project(session)
        _fill(session, project, inst)
        found = left_out_of_store(project, inst)
    assert {entry.kind: entry.count for entry in found} == _EVERYTHING
    # Together by group, in the order of the groups.
    groups = [entry.kind.group for entry in found]
    assert groups == sorted(groups, key=list(LeftOutGroup).index)
    # Never a key or a password.
    assert _KEY not in repr(found) and "305419896" not in repr(found)


def test_what_is_announced_is_not_in_the_store() -> None:
    """The list names only what the streams really lack."""
    with _session() as session:
        project, inst = _project(session)
        _fill(session, project, inst)
        built = build_store_streams(project, inst)
    assert {entry.kind: entry.count for entry in built.left_out} == _EVERYTHING
    assert built.omitted_unassigned_devices == 2
    written = b"".join(built.streams.values()).decode()
    for value in (
        "AIMAAAAB", "2027-01-01T00:00:00Z", _KEY, "Behind the", "Hall", "For the tablet", "Attic", "Ground floor",
        "Left riser", "4660", "2305", "USB", "224.0.23.99", "F0", "Lighting", "Tested",
        "Accepted", "305419896", "plan.pdf",
    ):  # fmt: skip
        assert value not in written, value
    assert STORE_BCU_KEY in written


def test_nothing_is_announced_without_a_reason() -> None:
    """A project full of what the store gets, and of empty and default values of the rest."""
    with _session() as session:
        project, inst = _project(session)
        project.comment = "Kept"
        project.completion_status = "Tested"
        project.extra_attributes = {"ProjectStart": "2026-01-01", "ProjectNumber": ""}
        project.info_subtrees = {"Tags": "<Tags />", "ToDoItems": "<ToDoItems />"}
        project.extra_subtrees = {
            "UserFiles": "<UserFiles />",
            "AddinData": "<A><B /></A>",
        }
        project.imported_project_files = _zip(
            "AddinData/M0083-A0041/x.dat", "UserFiles/"
        )
        inst.extra_attributes = {
            "BCUKey": "4294967295",
            "IPRoutingMulticastAddress": "224.0.23.12",
            "IPRoutingBackboneKey": "",
            "IPRoutingLatencyTolerance": "2000",
        }
        line = inst.areas[1].lines[0]
        line.comment = r"{\rtf1\ansi\pard\par}"
        line.segments[0].domain_address = 0
        device = line.segments[0].devices[0]
        device.description = device.comment = "Kept"
        device.additional_addresses = [DeviceAdditionalAddress(address=9, name="Kept")]
        device.ip_config = {"Assign": "Auto"}
        device.installation_hints = r"{\rtf1\ansi\pard\par}"
        device.extra_attributes = {"UniqueId": "1", "IsRFRetransmitter": "false"}
        device.extra_subtrees = {
            "Security": "<Security />",
            "BusInterfaces": "<BusInterfaces />",
            "ChannelInstances": "<broken",
        }
        for space in inst.spaces:
            space.description = "Kept"
        session.flush()
        assert left_out_of_store(project, inst) == []
        assert build_store_streams(project, inst).left_out == []
        assert left_out_of_store(project, None) == []


@pytest.mark.parametrize(
    ("key", "own"),
    [("305419896", True), ("4294967295", False), (STORE_BCU_KEY, False), ("", False)],
)
def test_only_a_key_of_its_own_counts_as_the_bcu_key(key: str, own: bool) -> None:
    with _session() as session:
        project, inst = _project(session)
        inst.extra_attributes = {"BCUKey": key}
        found = left_out_of_store(project, inst)
    assert found == ([LeftOut(_KIND.BCU_KEY, 1)] if own else [])


@pytest.mark.parametrize("key", ["305419896", "4294967295"])
def test_the_bcu_key_of_a_project_with_a_password(tmp_path: Path, key: str) -> None:
    """It is stored encrypted, the default one too: both ways read it in the clear first."""
    path = tmp_path / "p.xknx"
    service = ProjectService()
    pid = service.create(path)
    state = service._projects[pid]
    inst = state.session.query(Installation).one()
    inst.extra_attributes = {"BCUKey": key}
    state.session.commit()
    service.set_project_password(pid, "secret")
    stored = json.dumps(state.session.query(Installation).one().extra_attributes)
    assert key not in stored
    expected = [LeftOut(_KIND.BCU_KEY, 1)] if key == "305419896" else []
    assert service.left_out_of_store(pid) == expected
    cipher = state.cipher
    assert cipher is not None
    reveal: Callable[[bytes], bytes] = cipher.reveal
    built = write_project_store(
        tmp_path / "P-0001",
        state.session.query(Project).one(),
        state.session.query(Installation).one(),
        INSTALLER_GUID,
        pid="P-0001",
        reveal=reveal,
    )
    assert built.left_out == expected
    service.close(pid)
