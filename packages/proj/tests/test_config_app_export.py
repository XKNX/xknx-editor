import io
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import ProjectService, export_knxproj
from xknxeditor.proj.core.project_secrets import SECRET_ATTRIBUTES, ProjectCipher
from xknxeditor.proj.core.service import BinaryDataEntry
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, GroupAddress, Installation, Project


@pytest.mark.parametrize("protected", [True, False])
def test_plain_device_export_never_reads_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, protected: bool
) -> None:
    source = tmp_path / "test.xknx"
    svc = ProjectService()
    pid = svc.create(source, "P-1234")
    segment = next(
        segment.id
        for area in svc.topology(pid, 0).areas
        for line in area.lines
        for segment in line.segments
    )
    ids = [
        svc.add_device(
            pid,
            segment,
            f"M-00FA_H-{n}_P-1",
            address=n,
            hardware2program_ref_id=f"M-00FA_H-{n}_HP-1",
        )
        for n in [1, 2]
    ]
    ga = svc.create_group_address(pid, 0, 7, "Light")
    for n, node in enumerate(ids):
        svc.copy_device_binary_data(pid, node, [BinaryDataEntry("Sample", bytes([n]))])
    svc.close(pid)
    attachment = io.BytesIO()
    with zipfile.ZipFile(attachment, "w") as files:
        files.writestr("UserFiles/other.txt", b"outside")
    with Session(make_engine(url_for(source))) as db:
        project = db.get(Project, pid)
        target = db.get(Device, ids[0])
        group = db.get(GroupAddress, ga)
        assert project and target and group
        project.imported_project_files = attachment.getvalue()
        project.extra_attributes = {"ProjectTracingPassword": "dummy"}
        project.info_subtrees = {
            "DeviceCertificates": '<DeviceCertificates><DeviceCertificate FDSK="dummy"/></DeviceCertificates>'
        }
        target.extra_subtrees = {
            "Security": '<Security ToolKey="dummy" />',
            "BusInterfaces": '<BusInterfaces><BusInterface Password="dummy"/></BusInterfaces>',
        }
        installation = db.query(Installation).one()
        installation.p2p_links_xml = '<P2PLinks><P2PLink Key="dummy"/></P2PLinks>'
        installation.extra_attributes = {
            "BCUKey": "dummy",
            "IPRoutingBackboneKey": "dummy",
        }
        installation.unassigned_devices_xml = [
            '<DeviceInstance Id="spare"><Security ToolKey="dummy"/></DeviceInstance>'
        ]
        group.security_key = "dummy"
        db.commit()
    if protected:
        svc.open(source)
        svc.set_project_password(pid, "synthetic")
        svc.close(pid)

    def fail(*_args: object) -> None:
        pytest.fail("No project cipher is needed")

    monkeypatch.setattr(ProjectCipher, "derive", fail)
    monkeypatch.setattr(ProjectCipher, "reveal", fail)
    path = tmp_path / "out.knxproj"
    before = source.read_bytes()
    program = "M-0001_A-0001-01-0000"

    def xml(body: str) -> bytes:
        return f'<KNX xmlns="http://knx.org/xml/project/23">{body}</KNX>'.encode()

    extra = {
        "M-00FA/Hardware.xml": xml(
            f'<Hardware Id="M-00FA_H-1"><Product Id="M-00FA_H-1_P-1"/><Hardware2Program Id="M-00FA_H-1_HP-1"><ApplicationProgramRef RefId="{program}"/></Hardware2Program></Hardware><Hardware Id="M-00FA_H-2"><Product Id="M-00FA_H-2_P-1"/><Hardware2Program Id="M-00FA_H-2_HP-1"/></Hardware>'
        ),
        "M-0001/Hardware.xml": xml('<Hardware Id="M-0001_H-2"/>'),
        f"M-0001/{program}.xml": xml(f'<ApplicationProgram Id="{program}"/>'),
        "M-00FA.signature": b"example",
    }
    result = export_knxproj(
        source, path, schema="23", config_device_id=ids[0], extra_files=extra
    )
    assert source.read_bytes() == before
    with zipfile.ZipFile(path) as archive:
        assert f"M-0001/{program}.xml" in archive.namelist()
        assert b"M-00FA_H-2_P-1" in archive.read("M-00FA/Hardware.xml")
        assert "M-00FA.signature" in archive.namelist()
        assert not json.loads(archive.read(pid + ".info"))["IsPasswordProtected"]
        assert [n for n in archive.namelist() if n.endswith(".dat")] == [
            f"{pid}/BinaryData/{result.device_ids[ids[0]]}_Sample.dat"
        ]
        assert not any(n.endswith((".zip", ".txt")) for n in archive.namelist())
        for name in ("project", "0"):
            raw = archive.read(f"{pid}/{name}.xml")
            assert b"dummy" not in raw and b"enc1:" not in raw
            assert not any(
                SECRET_ATTRIBUTES.intersection(e.attrib)
                for e in ET.fromstring(raw).iter()
            )
        root = ET.fromstring(archive.read(f"{pid}/0.xml"))
        assert {
            item.get("Id") for item in root.iterfind(".//{*}DeviceInstance")
        } == set(result.device_ids.values())
        assert root.find(".//{*}GroupAddress").get("Id") == result.group_address_ids[ga]
