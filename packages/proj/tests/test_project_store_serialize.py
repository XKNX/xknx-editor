"""Serialize a project into ETS6 internal project-store streams and check their shape.

Builds a synthetic project (no copyrighted fixtures) and asserts the store streams the dongle
export writes: section decomposition, the compact tag/id scheme, the com-object write gate, and the
integrity sidecars (``.ets5hash``, ``storeVersion``, ``{pid}.store``).
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from packages.proj.tests.project_store_serialize_support import (
    GUID,
    INSTALLER_GUID,
    PID,
    _di,
    _project,
    _session,
)
from xknxeditor.proj.core import project_store
from xknxeditor.proj.core.project_store_serialize import (
    MissingStoreReferences,
    audit_store_refs,
    build_store_streams,
    next_free_pid,
    store_pid_exists,
    write_project_store,
)
from xknxeditor.proj.models import (
    ComObject,
    Device,
    DeviceAdditionalAddress,
    ModuleInstance,
    Parameter,
)


def test_section_decomposition() -> None:
    with _session() as session:
        project, inst = _project(session)
        built = build_store_streams(project, inst)

    assert set(built.streams) >= {
        "P",
        "B",
        "I",
        "U",
        "G",
        "PT",
        f"{PID}-0_A-1",
        f"{PID}-0_A-2",
    }
    # P header: project id and the project guid flow into the mask.
    proj = ET.fromstring(built.streams["P"].decode("utf-8-sig"))
    assert proj.get("Id") == PID
    info = proj.find("ProjInfo")
    assert info is not None
    assert info.get("Guid") == GUID
    assert info.get("Birdy-DeviceCount") == "1"
    assert info.get("Birdy-RoomCount") == "1"
    assert info.get("Birdy-LineCount") == "2"
    # Unassigned-device and traces sections are unused -- a genuine store has no base file for
    # those, only a ``.ets5hash`` of zero bytes (see write_store_stream), so the in-memory stream
    # content here is the same "empty" b"" rather than a serialized empty root element.
    assert built.streams["U"] == b""
    assert built.streams["PT"] == b""


def test_building_tree_links_device() -> None:
    with _session() as session:
        project, inst = _project(session)
        built = build_store_streams(project, inst)
    ls = ET.fromstring(built.streams["B"].decode("utf-8-sig"))
    building = ls.find("Sp")
    assert building is not None and building.get("Type") == "Building"
    room = building.find("Sp")
    assert room is not None and room.get("Type") == "Room"
    dirs = room.findall("DIR")
    assert [d.get("RefId") for d in dirs] == [f"{PID}-0_DI-1"]


def test_device_streams_and_write_gate() -> None:
    with _session() as session:
        project, inst = _project(session)
        built = build_store_streams(project, inst)
    di = _di(built.streams, f"{PID}-0_A-2")
    assert di.get("Id") == f"{PID}-0_DI-1"
    assert di.get("IsActivityCalculated") == "true"

    # Parameter instance carries the full ref id.
    pis = di.find("PIs")
    assert pis is not None
    assert [p.get("RefId") for p in pis.findall("PI")] == ["M-0083_A-1_P-183_R-243"]

    # Write gate: only the linked object gets a CI; the unlinked one is carried by the tree.
    cis = di.find("CIs")
    assert cis is not None
    refs = [c.get("RefId") for c in cis.findall("CI")]
    assert refs == ["O-1_R-1"]
    linked_ci = cis.find("CI")
    assert linked_ci is not None
    assert linked_ci.get("Links") == "GA-1"
    assert linked_ci.get("Birdy-SecurityState") == "false"

    # Module instance round-trips with its arguments.
    modinsts = di.find("ModInsts")
    assert modinsts is not None
    modinst = modinsts.find("ModInst")
    assert modinst is not None
    assert modinst.get("Id") == "MD-1_M-1_MI-1"
    assert modinst.get("RepeatIndex") == "548x1"
    arg = modinst.find("Arguments/Argument")
    assert arg is not None and arg.get("RefId") == "MD-1_A-1"

    # Group-object tree is renamed and keeps both active instances.
    tree = di.find("GrpObjTree")
    assert tree is not None
    assert set((tree.get("GroupObjectInstances") or "").split()) == {
        "O-1_R-1",
        "O-2_R-2",
    }
    node = tree.find("Nodes/Node")
    assert node is not None and node.get("GroupObjectInstances") == "O-2_R-2"


def test_ets5_store_drops_what_ets5_cannot_read() -> None:
    """ETS 5's object model rejects the ETS 6 topology.

    A line must carry ``MediumTypeRefId`` with the devices directly under it (a ``<Segment>``
    makes ETS 5 drop the line). ``Birdy-SecurityState`` is an ETS 6 annotation a genuine ETS 5
    store never carries. The legacy sections ETS 5 always accounts for are present but empty.
    """
    with _session() as session:
        project, inst = _project(session)
        built = build_store_streams(
            project, inst, store_format=project_store.StoreFormat.ETS5
        )

    for name in ("AI", "BA", "D", "HE", "IPSD", "S", "T", "UF"):
        assert built.streams[name] == b""

    installation = ET.fromstring(built.streams["I"].decode("utf-8-sig"))
    assert installation.tag == "I"
    assert installation.get("DefaultLine") == ""

    info = ET.fromstring(built.streams["P"].decode("utf-8-sig")).find("ProjInfo")
    assert info is not None
    assert info.get("CompletionStatus") == "Editing"
    assert info.get("Birdy-DeviceCount") == "1"
    assert info.get("Birdy-RoomCount") is None

    area = ET.fromstring(built.streams[f"{PID}-0_A-2"].decode("utf-8-sig"))
    assert area.find("Segment") is None
    line = area.find("Line")
    assert line is not None and line.get("MediumTypeRefId") == "MT-0"
    assert line.find("DI") is not None
    ci = area.find(".//CI")
    assert ci is not None and ci.get("Birdy-SecurityState") is None


def test_store_writes_coupler_ip_config_and_extra_addresses() -> None:
    """An IP interface keeps the address ETS programs it at, and the tunnel addresses it reserves."""
    with _session() as session:
        project, inst = _project(session)
        device = inst.areas[1].lines[0].segments[0].devices[0]
        device.ip_config = {
            "Assign": "Fixed",
            "IPAddress": "192.168.3.23",
            "SubnetMask": "255.255.255.0",
            "DefaultGateway": "192.168.3.1",
            "MACAddress": "70:B3:D5:DC:84:06",
        }
        device.additional_addresses.append(DeviceAdditionalAddress(address=2, name=""))
        session.flush()
        built = build_store_streams(
            project, inst, store_format=project_store.StoreFormat.ETS5
        )
    di = _di(built.streams, f"{PID}-0_A-2")
    ip = di.find("IP")
    assert ip is not None
    assert ip.get("Assign") == "Fixed"
    assert ip.get("IPAddress") == "192.168.3.23"
    assert ip.get("MACAddress") == "70:B3:D5:DC:84:06"
    extra = di.find("AA")
    assert extra is not None
    assert [(a.get("Address"), a.get("Name")) for a in extra.findall("Addr")] == [
        ("2", "")
    ]


def test_write_project_store_sidecars(tmp_path: Path) -> None:
    with _session() as session:
        project, inst = _project(session)
        store_dir = tmp_path / PID
        built = write_project_store(
            store_dir,
            project,
            inst,
            INSTALLER_GUID,
            product_members={"M-0083/Hardware.xml": b"<KNX/>"},
        )

    mask = project_store.project_mask(built.guid, built.pid)
    # Every stream has a self-consistent .ets5hash sidecar.
    for name, data in built.streams.items():
        sidecar = (store_dir / f"{name}.ets5hash").read_text(encoding="ascii")
        assert sidecar == project_store.ets5hash(data, mask)
    # storeVersion, the installation-bound descriptor, product data and the empty folders.
    assert (store_dir / "storeVersion").read_text(
        encoding="utf-8", newline=""
    ) == project_store.StoreFormat.ETS6.store_version
    assert (store_dir / f"{PID}.store").read_text(
        encoding="utf-8"
    ) == project_store.store_descriptor(PID, INSTALLER_GUID)
    assert (store_dir / "M-0083" / "Hardware.xml").read_bytes() == b"<KNX/>"
    for folder in ("BinaryData", "UserFiles", "AddinData"):
        assert (store_dir / folder).is_dir()
    # Every manufacturer folder gets its own installer-bound descriptor, the same mechanism as the
    # project folder's own {pid}.store (verified against a genuine ProjectStore: a manufacturer
    # folder without one is otherwise treated as missing even though its files are all correct).
    assert (store_dir / "M-0083" / "M-0083.store").read_text(
        encoding="utf-8"
    ) == project_store.store_descriptor("M-0083", INSTALLER_GUID)
    # Unused sections (no unassigned devices, no traces) get no base file at all, only a
    # .ets5hash of zero bytes -- matching a genuine store rather than a present-but-empty file.
    for name in ("U", "PT"):
        assert not (store_dir / name).exists()
        assert (store_dir / f"{name}.ets5hash").read_text(
            encoding="ascii"
        ) == project_store.ets5hash(b"", mask)


def test_existing_folder_overwrite_is_clean(tmp_path: Path) -> None:
    with _session() as session:
        project, inst = _project(session)
        store_root = tmp_path
        write_project_store(store_root / PID, project, inst, INSTALLER_GUID)
        assert store_pid_exists(store_root, PID)
        # A stale stream from a hypothetical earlier export must not survive a re-export.
        stale = store_root / PID / f"{PID}-0_A-9"
        stale.write_bytes(b"stale")
        write_project_store(store_root / PID, project, inst, INSTALLER_GUID, pid=PID)
    assert not stale.exists()


def test_reexport_preserves_content_this_writer_does_not_own(tmp_path: Path) -> None:
    """Re-exporting into an existing, genuine ETS folder must not destroy what ETS put there.

    Regression test for the "project is damaged" / "M-XXXX folders are missing" reports: an
    earlier version of ``write_project_store`` unconditionally ``rmtree``'d the destination before
    swapping the freshly built folder in, which silently dropped every stream type this writer does
    not model yet (``AI``/``BA``/``D``/``HE``/``IPSD``/``S``/``T``/``UF`` -- see project_store.py), any
    manufacturer folder this export could not resolve, and real ``BinaryData``/``UserFiles``
    attachments.
    """
    with _session() as session:
        project, inst = _project(session)
        store_dir = tmp_path / PID
        write_project_store(
            store_dir,
            project,
            inst,
            INSTALLER_GUID,
            product_members={
                "M-0083/Hardware.xml": b"<old/>",
                "M-0083/Stale.xml": b"gone",
            },
        )

        # Simulate a genuine ETS install having since touched this folder: a legacy stream type
        # this writer never emits, a real binary attachment, and a manufacturer this export's
        # catalog cannot resolve (e.g. its source .knxprod was removed).
        (store_dir / "AI.ets5hash").write_text("untouched", encoding="ascii")
        (store_dir / "BinaryData" / "note.pdf").write_bytes(b"real attachment")
        other_manufacturer = store_dir / "M-00FF" / "Hardware.xml"
        other_manufacturer.parent.mkdir(parents=True)
        other_manufacturer.write_bytes(b"<other/>")

        write_project_store(
            store_dir,
            project,
            inst,
            INSTALLER_GUID,
            pid=PID,
            product_members={"M-0083/Hardware.xml": b"<new/>"},
        )

    # Unmodelled stream type and the real attachment: untouched.
    assert (store_dir / "AI.ets5hash").read_text(encoding="ascii") == "untouched"
    assert (store_dir / "BinaryData" / "note.pdf").read_bytes() == b"real attachment"
    # Manufacturer this export could not resolve: untouched.
    assert other_manufacturer.read_bytes() == b"<other/>"
    # Manufacturer this export *did* resolve: replaced wholesale (new content; stale file from
    # the previous export of the same manufacturer is gone) and still has its own descriptor.
    assert (store_dir / "M-0083" / "Hardware.xml").read_bytes() == b"<new/>"
    assert not (store_dir / "M-0083" / "Stale.xml").exists()
    assert (store_dir / "M-0083" / "M-0083.store").read_text(
        encoding="utf-8"
    ) == project_store.store_descriptor("M-0083", INSTALLER_GUID)


def test_new_copy_uses_free_id_and_tagged_name(tmp_path: Path) -> None:
    with _session() as session:
        project, inst = _project(session)
        store_root = tmp_path
        write_project_store(store_root / PID, project, inst, INSTALLER_GUID)

        pid = next_free_pid(store_root)
        assert pid != PID
        assert not (store_root / pid).exists()
        built = write_project_store(
            store_root / pid,
            project,
            inst,
            INSTALLER_GUID,
            pid=pid,
            project_name=f"{project.name} (XKNX Export)",
        )
    assert built.pid == pid
    info = ET.fromstring(built.streams["P"].decode("utf-8-sig")).find("ProjInfo")
    assert info is not None
    assert info.get("Name") == "Taster (XKNX Export)"
    # The original folder is untouched.
    assert store_pid_exists(store_root, PID)


def test_a_space_s_default_line_is_the_store_s_id_of_its_line(tmp_path: Path) -> None:
    with _session() as session:
        project, inst = _project(session)
        building = next(s for s in inst.spaces if s.space_type == "Building")
        building.default_line = next(a for a in inst.areas if a.address == 1).lines[0]
        new_pid = "P-0001"
        built = write_project_store(
            tmp_path / new_pid, project, inst, INSTALLER_GUID, pid=new_pid
        )
    sp = ET.fromstring(built.streams["B"].decode("utf-8-sig")).find("Sp")
    assert sp is not None
    area = ET.fromstring(built.streams[f"{new_pid}-0_A-2"].decode("utf-8-sig"))
    line = area.find("Line")
    assert line is not None
    assert line.get("Id", "").startswith(f"{new_pid}-0_L-")
    assert sp.get("DefaultLine") == line.get("Id")


def test_new_copy_refuses_to_clobber_taken_slot(tmp_path: Path) -> None:
    with _session() as session:
        project, inst = _project(session)
        taken = tmp_path / "P-0001"
        taken.mkdir()
        (taken / "sentinel").write_bytes(b"keep")
        with pytest.raises(FileExistsError):
            write_project_store(
                tmp_path / "P-0001",
                project,
                inst,
                INSTALLER_GUID,
                pid="P-0001",
                overwrite=False,
            )
    assert (taken / "sentinel").read_bytes() == b"keep"  # untouched


def test_unsafe_project_id_rejected(tmp_path: Path) -> None:
    with _session() as session:
        project, inst = _project(session)
        with pytest.raises(ValueError, match="unsafe project id"):
            write_project_store(
                tmp_path / "victim", project, inst, INSTALLER_GUID, pid="../victim"
            )


def test_traversal_product_member_dropped(tmp_path: Path) -> None:
    with _session() as session:
        project, inst = _project(session)
        write_project_store(
            tmp_path / PID,
            project,
            inst,
            INSTALLER_GUID,
            product_members={
                "M-0083/../../escape.xml": b"x",
                "C:/x": b"x",
                "C:x": b"x",
                "D:/x": b"x",
                "M-0083/C:/x": b"x",
                "M-0083\\..\\x": b"x",
                "M-0083/ok.xml": b"y",
                "M-0083.signature": b"z",
            },
        )
    assert [p.name for p in tmp_path.iterdir()] == [PID]
    folder = tmp_path / PID
    assert (folder / "M-0083" / "ok.xml").read_bytes() == b"y"
    assert (folder / "M-0083.signature").read_bytes() == b"z"
    assert not [p for p in folder.rglob("*") if p.name in ("x", "C:", "C:x", "D:")]
    assert not [p for p in folder.rglob("*") if "\\" in p.name]


def test_a_newly_active_object_needs_its_tree() -> None:
    with _session() as session:
        project, inst = _project(session)
        device = session.query(Device).one()
        device.com_objects.append(
            ComObject(ref_id="O-3_R-3", instance_ref_id="O-3_R-3", channel_id="CH-1")
        )
        session.flush()
        # The stored tree lacks the new object: its activity is calculated again.
        stale = build_store_streams(project, inst)
        tree = (
            '<GroupObjectTree GroupObjectInstances="O-1_R-1 O-2_R-2">'
            '<Nodes><Node Type="Channel" RefId="CH-1" GroupObjectInstances="O-2_R-2 O-3_R-3" />'
            "</Nodes></GroupObjectTree>"
        )
        given = build_store_streams(project, inst, group_object_trees={device.id: tree})
    assert _di(stale.streams, f"{PID}-0_A-2").get("IsActivityCalculated") == "false"
    di = _di(given.streams, f"{PID}-0_A-2")
    assert di.get("IsActivityCalculated") == "true"
    node = di.find("GrpObjTree/Nodes/Node")
    assert node is not None
    assert node.get("GroupObjectInstances") == "O-2_R-2 O-3_R-3"


def test_module_instance_writes_module_ref_id_not_definition_id() -> None:
    """In the project database, ModuleInstance.ref_id holds the ModuleDef id (MD-1), while
    instance_id holds the module and instance (MD-1_M-100_MI-1). The store must emit the Module
    id (MD-1_M-100) as @RefId, matching the .knxproj export."""
    with _session() as session:
        project, inst = _project(session)
        device = session.query(Device).one()
        device.module_instances[0].instance_id = "MD-1_M-100_MI-1"
        device.module_instances[0].ref_id = "MD-1"
        session.flush()
        built = build_store_streams(project, inst)
    di = _di(built.streams, f"{PID}-0_A-2")
    modinst = di.find("ModInsts/ModInst")
    assert modinst is not None
    assert modinst.get("Id") == "MD-1_M-100_MI-1"
    assert modinst.get("RefId") == "MD-1_M-100"


def test_unassigned_device_in_space_leaves_no_dangling_dir() -> None:
    """A device on no line (segment_id=None) is not emitted in any area stream, so buildings must
    not emit a dangling <DIR> pointing at it."""
    with _session() as session:
        project, inst = _project(session)
        room = next(s for s in inst.spaces if s.space_type == "Room")
        loose = Device(
            segment_id=None,
            address=None,
            name="Unassigned",
            product_ref_id="M-0083_H-1_P-X",
            hardware2program_ref_id="M-0083_H-1_HP-Y",
            space=room,
        )
        session.add(loose)
        session.flush()
        built = build_store_streams(project, inst)
    emitted_dis = {
        el.get("Id")
        for name, data in built.streams.items()
        if data and "_A-" in name
        for el in ET.fromstring(data.decode("utf-8-sig")).findall(".//DI")
    }
    building_refs = {
        el.get("RefId")
        for el in ET.fromstring(built.streams["B"].decode("utf-8-sig")).findall(
            ".//DIR"
        )
    }
    assert building_refs <= emitted_dis
    assert len(building_refs) == 1
    assert built.omitted_unassigned_devices == 1


def test_omitted_unassigned_devices_counts_both_loose_and_xml() -> None:
    """omitted_unassigned_devices counts editor loose devices and imported unassigned_devices_xml."""
    with _session() as session:
        project, inst = _project(session)
        inst.unassigned_devices_xml = ['<DeviceInstance Id="P-9001-0_DI-99" />']
        session.add(
            Device(
                segment_id=None,
                address=None,
                name="Loose",
                product_ref_id="M-0083_H-1_P-X",
                hardware2program_ref_id="M-0083_H-1_HP-Y",
            )
        )
        session.flush()
        built = build_store_streams(project, inst)
    assert built.omitted_unassigned_devices == 2


def test_module_arguments_repeat_index_ordering_and_orphan_filtering() -> None:
    """When module_arguments and product_members are supplied, build_store_streams fills missing
    instances, arguments and RepeatIndex, orders submodules before their parents, and drops
    parameters and com-objects belonging to inactive module instances."""
    app_id = "M-0083_A-1"
    app_xml = (
        f'<?xml version="1.0" encoding="utf-8"?>'
        f'<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
        f'<Manufacturer RefId="M-0083"><ApplicationPrograms>'
        f'<ApplicationProgram Id="{app_id}" ApplicationNumber="1" ApplicationVersion="1"'
        f' ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Test"'
        f' LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"'
        f' DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">'
        f"<ModuleDefs>"
        f'<ModuleDef Id="{app_id}_MD-1" Name="Outer"><Dynamic>'
        f'<Module Id="{app_id}_MD-1_SM-1_M-1" RefId="{app_id}_MD-2" />'
        f"</Dynamic></ModuleDef>"
        f'<ModuleDef Id="{app_id}_MD-2" Name="Inner"><Dynamic /></ModuleDef>'
        f"</ModuleDefs>"
        f"<Dynamic>"
        f'<Module Id="{app_id}_MD-1_M-1" RefId="{app_id}_MD-1" />'
        f"</Dynamic>"
        f"</ApplicationProgram></ApplicationPrograms></Manufacturer>"
        f"</ManufacturerData></KNX>"
    ).encode()
    outer = f"{app_id}_MD-1_M-1_MI-1"
    inner = f"{app_id}_MD-1_M-1_MI-1_SM-1_M-1_MI-1"
    with _session() as session:
        project, inst = _project(session)
        device = session.query(Device).one()
        device.application_program_ref_id = app_id
        # Parent stored before submodule, with empty repeat_index/arguments and ModuleDef ref_id.
        device.module_instances = [
            ModuleInstance(instance_id="MD-1_M-1_MI-1", ref_id="MD-1"),
            ModuleInstance(instance_id="MD-1_M-1_MI-1_SM-1_M-1_MI-1", ref_id="MD-2"),
        ]
        device.parameters = [
            Parameter(ref_id=f"{outer}_P-1_R-1", value="1"),
            Parameter(ref_id=f"{app_id}_MD-1_M-9_MI-1_P-1_R-1", value="stale"),
        ]
        device.com_objects.append(
            ComObject(
                ref_id="MD-1_O-9_R-9",
                instance_ref_id="MD-1_M-9_MI-1_O-9_R-9",
            )
        )
        session.flush()
        built = build_store_streams(
            project,
            inst,
            module_arguments={
                device.id: {
                    outer: [("MD-1_A-1", "42")],
                    inner: [("MD-2_A-1", "7")],
                }
            },
            product_members={f"M-0083/{app_id}.xml": app_xml},
        )
    di = _di(built.streams, f"{PID}-0_A-2")
    mods = di.findall("ModInsts/ModInst")
    # Submodule instance comes before its enclosing instance.
    assert [m.get("Id") for m in mods] == [
        "MD-1_M-1_MI-1_SM-1_M-1_MI-1",
        "MD-1_M-1_MI-1",
    ]
    assert [m.get("RefId") for m in mods] == ["MD-1_M-1", "MD-1_M-1"]
    assert all(m.get("RepeatIndex") for m in mods)
    assert [
        [(a.get("RefId"), a.get("Value")) for a in m.findall("Arguments/Argument")]
        for m in mods
    ] == [[("MD-2_A-1", "7")], [("MD-1_A-1", "42")]]
    # Orphan parameter and com-object of removed module instance M-9 were dropped.
    assert [p.get("RefId") for p in di.findall("PIs/PI")] == [f"{outer}_P-1_R-1"]
    assert "MD-1_M-9_MI-1_O-9_R-9" not in {c.get("RefId") for c in di.findall("CIs/CI")}


def test_audit_and_require_store_references(tmp_path: Path) -> None:
    """write_project_store(require_references=True) refuses to touch disk when a device's
    Hardware2Program, Product or ApplicationProgram XML is absent."""
    hardware_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
        b'<Manufacturer RefId="M-0083"><Hardware><Hardware Id="M-0083_H-1">'
        b'<Products><Product Id="M-0083_H-1_P-X" /></Products>'
        b'<Hardware2Programs><Hardware2Program Id="M-0083_H-1_HP-Y">'
        b'<ApplicationProgramRef RefId="M-0083_A-1" />'
        b"</Hardware2Program></Hardware2Programs>"
        b"</Hardware></Hardware></Manufacturer></ManufacturerData></KNX>"
    )
    with _session() as session:
        project, inst = _project(session)
        # Missing everything: refused before writing dest_dir.
        dest = tmp_path / PID
        with pytest.raises(MissingStoreReferences) as exc:
            write_project_store(
                dest,
                project,
                inst,
                INSTALLER_GUID,
                product_members={},
                require_references=True,
            )
        assert not dest.exists()
        assert "hardware2program M-0083_H-1_HP-Y" in exc.value.references
        assert "application program M-0083_A-1" in exc.value.references
        assert "product M-0083_H-1_P-X" in exc.value.references

        # Hardware.xml present, application XML missing (even without parameters): still caught.
        device = session.query(Device).one()
        device.parameters.clear()
        session.flush()
        built = build_store_streams(project, inst)
        assert audit_store_refs(
            built.streams, {"M-0083/Hardware.xml": hardware_xml}
        ) == ["application program M-0083_A-1"]

        # Complete product data: succeeds.
        written = write_project_store(
            dest,
            project,
            inst,
            INSTALLER_GUID,
            product_members={
                "M-0083/Hardware.xml": hardware_xml,
                "M-0083/M-0083_A-1.xml": b"<KNX/>",
            },
            require_references=True,
        )
        assert written.missing_references == []
        assert (dest / f"{PID}.store").is_file()


def test_overwrite_uses_preserved_destination_product_data_and_refuses_when_absent(
    tmp_path: Path,
) -> None:
    """Overwriting an existing P-XXXX folder preserves untouched M-XXXX folders already on disk,
    so their product files satisfy require_references=True. When this export replaces that M-XXXX
    folder with incomplete data, or neither source has the data, the export is refused without
    touching the existing folder."""
    hardware_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
        b'<Manufacturer RefId="M-0083"><Hardware><Hardware Id="M-0083_H-1">'
        b'<Products><Product Id="M-0083_H-1_P-X" /></Products>'
        b'<Hardware2Programs><Hardware2Program Id="M-0083_H-1_HP-Y">'
        b'<ApplicationProgramRef RefId="M-0083_A-1" />'
        b"</Hardware2Program></Hardware2Programs>"
        b"</Hardware></Hardware></Manufacturer></ManufacturerData></KNX>"
    )
    incomplete_hw = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<KNX xmlns="http://knx.org/xml/project/23"><ManufacturerData>'
        b'<Manufacturer RefId="M-0083"><Hardware /></Manufacturer>'
        b"</ManufacturerData></KNX>"
    )
    with _session() as session:
        project, inst = _project(session)
        dest = tmp_path / PID
        write_project_store(
            dest,
            project,
            inst,
            INSTALLER_GUID,
            product_members={
                "M-0083/Hardware.xml": hardware_xml,
                "M-0083/M-0083_A-1.xml": b"<KNX/>",
            },
            require_references=True,
        )
        sentinel = dest / "keep.txt"
        sentinel.write_bytes(b"existing")

        # 1. Data present only in destination (export has no M-0083 members): succeeds & preserves.
        reexported = write_project_store(
            dest,
            project,
            inst,
            INSTALLER_GUID,
            product_members={},
            overwrite=True,
            require_references=True,
        )
        assert reexported.missing_references == []
        assert (dest / "M-0083" / "Hardware.xml").read_bytes() == hardware_xml
        assert sentinel.read_bytes() == b"existing"

        # 2. Export supplies an M-0083/Hardware.xml lacking HP-Y (which would replace dest's
        #    M-0083 wholesale): refused, and existing folder stays untouched.
        p_before = (dest / "P").read_bytes()
        with pytest.raises(MissingStoreReferences):
            write_project_store(
                dest,
                project,
                inst,
                INSTALLER_GUID,
                project_name="Should Not Be Written",
                product_members={"M-0083/Hardware.xml": incomplete_hw},
                overwrite=True,
                require_references=True,
            )
        assert (dest / "P").read_bytes() == p_before
        assert (dest / "M-0083" / "Hardware.xml").read_bytes() == hardware_xml
        assert sentinel.read_bytes() == b"existing"

        # 3. Data in neither export nor destination: refused, existing folder untouched.
        (dest / "M-0083" / "Hardware.xml").unlink()
        (dest / "M-0083" / "M-0083_A-1.xml").unlink()
        with pytest.raises(MissingStoreReferences):
            write_project_store(
                dest,
                project,
                inst,
                INSTALLER_GUID,
                project_name="Should Not Be Written",
                product_members={},
                overwrite=True,
                require_references=True,
            )
        assert (dest / "P").read_bytes() == p_before
        assert sentinel.read_bytes() == b"existing"
