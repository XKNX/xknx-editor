"""Made-up applications with group tables at fixed addresses, and full downloads of them into a
simulated device."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

from xknx.telegram.apci import MemoryWrite

from packages.download.tests.conftest import FakeDevice
from xknxeditor.app.device import Device
from xknxeditor.app.memory_read import PlannedMemory
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.programming import download_image
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import Application, parse_application_xml

APP = "M-00FA_A-00FC-01-0000"
OBJECTS = 4


def _segment(address: int, data: bytes) -> str:
    return (
        f'<AbsoluteSegment Id="{APP}_AS-{address:04X}" Address="{address}" '
        f'Size="{len(data)}"><Data>{base64.b64encode(data).decode()}</Data></AbsoluteSegment>'
    )


def _application(
    mask: str,
    segments: dict[int, bytes],
    tables: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int]],
    controls: str,
    parameter: tuple[int, int],
    *,
    dynamic: bool,
) -> Application:
    """``tables``: the segment, offset and MaxEntries of the address and the association table,
    the segment and offset of the group object table. ``parameter``: where its value lies."""
    (a_seg, a_off, a_max), (s_seg, s_off, s_max), (o_seg, o_off) = tables
    objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="O{n}" Text="O{n}" Number="{n}" '
        f'FunctionText="F" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
        f'CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled" '
        f'ReadOnInitFlag="Disabled" />'
        for n in range(OBJECTS)
    )
    refs = "".join(
        f'<ComObjectRef Id="{APP}_O-{n}_R-{n}" RefId="{APP}_O-{n}" />'
        for n in range(OBJECTS)
    )
    shown = "".join(
        f'<ComObjectRefRef RefId="{APP}_O-{n}_R-{n}" />' for n in range(OBJECTS)
    )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{APP}" ApplicationNumber="252" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="{mask}" Name="Tables"
        LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="{str(dynamic).lower()}" Linkable="false" MinEtsVersion="4.0">
      <Static>
        <Code>{"".join(_segment(a, d) for a, d in segments.items())}</Code>
        <ParameterTypes>
          <ParameterType Id="{APP}_PT-V" Name="V"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{APP}_P-1" Name="Value" ParameterType="{APP}_PT-V" Text="Value" Value="9">
            <Memory CodeSegment="{APP}_AS-{parameter[0]:04X}" Offset="{parameter[1]}" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs><ParameterRef Id="{APP}_P-1_R-1" RefId="{APP}_P-1" /></ParameterRefs>
        <ComObjectTable CodeSegment="{APP}_AS-{o_seg:04X}" Offset="{o_off}">{objects}</ComObjectTable>
        <ComObjectRefs>{refs}</ComObjectRefs>
        <AddressTable CodeSegment="{APP}_AS-{a_seg:04X}" Offset="{a_off}" MaxEntries="{a_max}" />
        <AssociationTable CodeSegment="{APP}_AS-{s_seg:04X}" Offset="{s_off}" MaxEntries="{s_max}" />
        <LoadProcedures><LoadProcedure>{controls}</LoadProcedure></LoadProcedures>
      </Static>
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="General">
        <ParameterRefRef RefId="{APP}_P-1_R-1" />{shown}
      </ParameterBlock></ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _load(lsm: int, address: int, size: int, flags: int = 0) -> str:
    return (
        f'<LdCtrlLoad LsmIdx="{lsm}" />'
        f'<LdCtrlAbsSegment LsmIdx="{lsm}" SegType="0" Address="{address}" Size="{size}" '
        f'Access="255" MemType="3" SegFlags="{flags}" />'
        f'<LdCtrlLoadCompleted LsmIdx="{lsm}" />'
    )


def packed_application(association_entries: int = 40) -> Application:
    """Mask 0705 with dynamic table management: a download packs the association table
    against the address table."""
    objects = bytes([OBJECTS, 0, 0]) + bytes.fromhex("00001700") * OBJECTS
    return _application(
        "MV-0705",
        {
            0x4000: bytes.fromhex("01ffff0001000200030004").ljust(64, b"\xee"),
            0x4040: b"\xdd" * (1 + 2 * association_entries),
            0x4400: objects + b"\x5a" * 16,
        },
        ((0x4000, 0, 30), (0x4040, 0, association_entries), (0x4400, 0)),
        "".join(f'<LdCtrlUnload LsmIdx="{n}" />' for n in (1, 2, 3))
        + _load(1, 0x4000, 64)
        + _load(2, 0x4040, 1 + 2 * association_entries)
        + _load(3, 0x4400, len(objects) + 16),
        (0x4400, len(objects) + 4),
        dynamic=True,
    )


def bcu2_application() -> Application:
    """Mask 0021: the three tables share the segment 0100h with the parameters."""
    seed = bytearray(b"\xa5" * 256)
    seed[0x5E : 0x5E + 2 + 3 * OBJECTS] = (
        bytes([OBJECTS, 0xCE]) + bytes.fromhex("d89700") * OBJECTS
    )
    return _application(
        "MV-0021",
        {0x0100: bytes(seed)},
        ((0x0100, 0x16, 17), (0x0100, 0x3B, 17), (0x0100, 0x5E)),
        "".join(f'<LdCtrlUnload LsmIdx="{n}" />' for n in (1, 2, 3))
        + _load(1, 0x0116, 37)
        + _load(2, 0x013B, 35)
        + _load(3, 0x0100, 256),
        (0x0100, 0xF0),
        dynamic=False,
    )


def new_project(tmp_path: Path) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx")
    return project


def link(project: ProjectService, node_id: int, number: int, address: str) -> int:
    """Link the group object ``number`` to a new group address; the link's object."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    com_object = next(
        co.db_id
        for co in device.com_objects
        if co.number == number and co.db_id is not None
    )
    group_address = project.create_group_address(address, address)
    assert group_address is not None
    assert project.link_com_object_to_ga(com_object, group_address) is not None
    return com_object


async def full_download(
    project: ProjectService, device: Device, *, loaded: bool = False
) -> dict[int, int]:
    """The memory a full download writes into a simulated device, by address."""
    app: Any = device.app
    mask = int(app.program.mask_version.removeprefix("MV-"), 16)
    bus = FakeDevice({0: 0, 1: 1, 2: 2, 3: 3, 4: 4}, mask)
    state = LoadState.LOADED if loaded else LoadState.UNLOADED
    bus.load_states = dict.fromkeys((1, 2, 3, 4), state)
    # The program id the procedures compare: manufacturer, application number and version.
    bus.properties[(3, 13)] = (
        int(app.manufacturer_id.removeprefix("M-"), 16).to_bytes(2, "big")
        + app.program.application_number.to_bytes(2, "big")
        + app.program.application_version.to_bytes(1, "big")
    )
    runner = LoadProcedureRunner(
        app,
        download_image(device, project.group_communication_for(device)),
        DeviceProgrammer(bus),
        controls=list(app.load_procedures.load_procedure[0].choice),
        scope=DownloadScope.FULL,
    )
    await runner.run()
    return {
        payload.address + offset: octet
        for payload in bus.sent
        if isinstance(payload, MemoryWrite)
        # The load events of these masks are memory writes too, not part of the image.
        and payload.address != 0x0104
        for offset, octet in enumerate(payload.data)
    }


def planned_octets(memory: PlannedMemory) -> dict[int, int | None]:
    """The absolute memory shown, by address; None where it is not determined."""
    return {
        segment.request.address + offset: None
        if segment.undetermined and segment.undetermined[offset]
        else octet
        for segment in memory.segments.values()
        for offset, octet in enumerate(segment.data)
    }
