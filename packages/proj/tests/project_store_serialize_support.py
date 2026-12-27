from __future__ import annotations

from xml.etree import ElementTree as ET

from sqlalchemy.orm import Session

from xknxeditor.proj.db import make_engine
from xknxeditor.proj.models import (
    Area,
    Base,
    ComObject,
    ComObjectLink,
    Device,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    ModuleInstance,
    Parameter,
    Project,
    Segment,
    Space,
)

PID = "P-9001"
GUID = "17727eba-16e9-4445-a058-4b22c580963f"
INSTALLER_GUID = "8084aff1-f6d2-4368-b7f8-186ae9dadcaa"


def _project(session: Session) -> tuple[Project, Installation]:
    project = Project(
        id=PID,
        name="Taster",
        group_address_style="ThreeLevel",
        guid=GUID,
        comment="",
    )
    inst = Installation(index=0, name="")

    # Two areas: backbone (no devices) and a line that holds the device.
    backbone = Area(address=0, name="")
    backbone_line = Line(address=0, name="")
    backbone_line.segments = [Segment(number=0, medium_type="MT-5")]
    backbone.lines = [backbone_line]

    main = Area(address=1, name="")
    main_line = Line(address=1, name="")
    segment = Segment(number=0, medium_type="MT-0")
    main_line.segments = [segment]
    main.lines = [main_line]
    inst.areas = [backbone, main]

    # Group address the sending object links to.
    gr_main = GroupRange(range_start=1, range_end=2047, name="New main group")
    gr_mid = GroupRange(range_start=1, range_end=255, name="New middle group")
    ga = GroupAddress(address=1, name="Switch", datapoint_type="DPST-1-1")
    gr_mid.group_addresses = [ga]
    gr_main.children = [gr_mid]
    inst.group_ranges = [gr_main, gr_mid]

    # One device with: a parameter, a linked object, an active-but-unlinked object carried by the
    # group-object tree, and a module instance.
    device = Device(
        address=1,
        name="",
        product_ref_id="M-0083_H-1_P-X",
        hardware2program_ref_id="M-0083_H-1_HP-Y",
        comment="",
        description="",
        group_object_tree=(
            '<GroupObjectTree GroupObjectInstances="O-1_R-1 O-2_R-2">'
            '<Nodes><Node Type="Channel" RefId="CH-1" GroupObjectInstances="O-2_R-2" />'
            "</Nodes></GroupObjectTree>"
        ),
    )
    device.parameters = [Parameter(ref_id="M-0083_A-1_P-183_R-243", value="Time")]
    linked = ComObject(ref_id="O-1_R-1", instance_ref_id="O-1_R-1", channel_id=None)
    linked.links = [ComObjectLink(group_address=ga, is_sending=True)]
    unlinked = ComObject(ref_id="O-2_R-2", instance_ref_id="O-2_R-2", channel_id="CH-1")
    device.com_objects = [linked, unlinked]
    device.module_instances = [
        ModuleInstance(
            instance_id="MD-1_M-1_MI-1",
            ref_id="MD-1_M-1",
            repeat_index="548x1",
            arguments=[{"ref_id": "MD-1_A-1", "value": "0"}],
        )
    ]
    segment.devices = [device]

    # A building holding the device.
    building = Space(space_type="Building", name="Taster", order=0)
    room = Space(space_type="Room", name="Room", order=0)
    room.devices = [device]
    building.children = [room]
    inst.spaces = [building, room]

    session.add_all([project, inst])
    session.flush()
    return project, inst


def _session() -> Session:
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    return Session(engine)


def _di(streams: dict[str, bytes], name: str) -> ET.Element:
    area = ET.fromstring(streams[name].decode("utf-8-sig"))
    di = area.find(".//DI")
    assert di is not None
    return di
