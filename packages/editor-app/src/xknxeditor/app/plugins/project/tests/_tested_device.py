"""A simulated device of three masks for the tests of a programming test: an application with a
page of its own, two channels made by a module, a union, a parameter it never shows and several
settings in one octet; loaded with one configuration and tested with another."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from packages.download.tests.conftest import FakeDevice
from xknxeditor.app.device import Device
from xknxeditor.app.programming import with_device_tables
from xknxeditor.download import GroupCommunication, GroupObjectLink
from xknxeditor.download.image import DownloadImage, build_image
from xknxeditor.download.preflight import PreflightReport
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_rel_segment_t import LdCtrlRelSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import (
    LdCtrlWriteRelMem,
)
from xknxeditor.prod.application import Application, parse_application_xml

APP = "M-00FA_A-00F7-01-0000"
MD = f"{APP}_MD-1"
MASKS = ("MV-0705", "MV-0701", "MV-07B0")
OBJECT_TYPES = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3}
DEVICE_ADDRESS = 0x1105
# Where the device of mask 07B0 put the memory of each interface object.
_BASES = {1: 0x3000, 2: 0x3400, 3: 0x3800, 4: 0x4400}
_SIZE = 24
_SEGMENTS = {"P": 0x4400, "ADDR": 0x4000, "ASSOC": 0x4100, "CO": 0x4200}
_PROPERTY = 201

MODE = f"{APP}_P-1_R-1"
LAMP = f"{APP}_P-2_R-2"
TIME = f"{APP}_UP-3_R-3"
LEVEL = f"{APP}_UP-4_R-4"
HIDDEN = f"{APP}_P-5_R-5"
NAME = f"{APP}_P-6_R-6"
IN_PROPERTY = f"{APP}_P-7_R-7"


def channel_parameter(channel: int) -> str:
    """The delay of channel 1 or 2."""
    return f"{MD}_M-{channel}_MI-1_P-1_R-1"


def object_ref(number: int) -> str:
    return f"{APP}_O-{number}_R-{number}"


def _parameter(number: str, name: str, kind: str, value: str, place: str) -> str:
    return (
        f'<Parameter Id="{APP}_{number}" Name="{name}" Text="{name}" Value="{value}" '
        f'ParameterType="{APP}_PT-{kind}">{place}</Parameter>'
    )


def application(mask: str, changed: Mapping[str, str] | None = None) -> Application:
    """The application for ``mask``: 07B0 keeps parameters and tables in relative memory, the
    others at absolute addresses. ``changed`` replaces texts of its XML."""
    relative = mask == "MV-07B0"
    segment = f"{APP}_RS-04-00000" if relative else f"{APP}_AS-P"
    if relative:
        code = (
            f'<RelativeSegment Id="{segment}" Offset="0" Size="{_SIZE}" '
            'LoadStateMachine="4"><Data>AA==</Data></RelativeSegment>'
        )
        address_table = association_table = object_table = ""
    else:
        code = "".join(
            f'<AbsoluteSegment Id="{APP}_AS-{name}" Address="{address}" '
            f'Size="{_SIZE if name == "P" else 128}"><Data>AA==</Data></AbsoluteSegment>'
            for name, address in _SEGMENTS.items()
        )
        address_table = f'CodeSegment="{APP}_AS-ADDR" Offset="0"'
        association_table = f'CodeSegment="{APP}_AS-ASSOC" Offset="0"'
        object_table = f' CodeSegment="{APP}_AS-CO" Offset="0"'

    def memory(offset: int, bit: int = 0) -> str:
        return f'<Memory CodeSegment="{segment}" Offset="{offset}" BitOffset="{bit}" />'

    number = 'Type="unsignedInt" minInclusive="0"'
    objects = "".join(
        f'<ComObject Id="{APP}_O-{n}" Name="{name}" Text="{name}" Number="{n}" '
        f'FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled" '
        'WriteFlag="Enabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" '
        'UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />'
        for n, name in enumerate(("Central", "Output", "Status", "Alarm"), 1)
    )
    object_refs = "".join(
        f'<ComObjectRef Id="{object_ref(n)}" RefId="{APP}_O-{n}" />'
        for n in range(1, 5)
    )
    parameters = "".join(
        (
            _parameter("P-1", "Mode", "Mode", "0", memory(0)),
            _parameter("P-2", "Lamp", "Bit", "0", memory(0, 3)),
            f'<Union SizeInBit="16">{memory(2)}'
            f'<Parameter Id="{APP}_UP-3" Name="Time" Text="Run Time" Value="5" '
            f'ParameterType="{APP}_PT-Time" Offset="0" BitOffset="0" '
            'DefaultUnionParameter="true" />'
            f'<Parameter Id="{APP}_UP-4" Name="Level" Text="Level" Value="7" '
            f'ParameterType="{APP}_PT-Byte" Offset="0" BitOffset="0" /></Union>',
            _parameter("P-5", "Detection", "Byte", "9", memory(4)),
            _parameter("P-6", "Label", "Text", "Hall", memory(6)),
            _parameter(
                "P-7",
                "Limit",
                "Byte",
                "40",
                f'<Property ObjectIndex="4" PropertyId="{_PROPERTY}" Offset="1" '
                'BitOffset="0" />',
            ),
        )
    )
    refs = "".join(
        f'<ParameterRef Id="{ref}" RefId="{ref.rpartition("_")[0]}" />'
        for ref in (MODE, LAMP, TIME, LEVEL, HIDDEN, NAME, IN_PROPERTY)
    )
    modules = "".join(
        f'<Module Id="{MD}_M-{n}" RefId="{MD}" Name="Channel {n}">'
        f'<NumericArg RefId="{MD}_A-1" Value="{offset}" />'
        f'<TextArg Id="{MD}_M-{n}_TA-1" RefId="{MD}_A-2" Value="{letter}" /></Module>'
        for n, offset, letter in ((1, 16, "A"), (2, 18, "B"))
    )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{APP}" ApplicationNumber="247" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="{mask}" Name="Actuator"
        LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code>{code}</Code>
        <ParameterTypes>
          <ParameterType Id="{APP}_PT-Mode" Name="Mode"><TypeRestriction Base="Value" SizeInBit="2">
            <Enumeration Text="Staircase" Value="0" Id="{APP}_PT-Mode_EN-0" />
            <Enumeration Text="Dimmer" Value="1" Id="{APP}_PT-Mode_EN-1" />
          </TypeRestriction></ParameterType>
          <ParameterType Id="{APP}_PT-Bit" Name="Bit"><TypeRestriction Base="Value" SizeInBit="1">
            <Enumeration Text="Dark" Value="0" Id="{APP}_PT-Bit_EN-0" />
            <Enumeration Text="Bright" Value="1" Id="{APP}_PT-Bit_EN-1" />
          </TypeRestriction></ParameterType>
          <ParameterType Id="{APP}_PT-Byte" Name="Byte"><TypeNumber SizeInBit="8" {number} maxInclusive="100" /></ParameterType>
          <ParameterType Id="{APP}_PT-Time" Name="Time"><TypeTime SizeInBit="16" Unit="Seconds" minInclusive="0" maxInclusive="65535" /></ParameterType>
          <ParameterType Id="{APP}_PT-Text" Name="Text"><TypeText SizeInBit="64" /></ParameterType>
        </ParameterTypes>
        <Parameters>{parameters}</Parameters>
        <ParameterRefs>{refs}</ParameterRefs>
        <ComObjectTable{object_table}>{objects}</ComObjectTable>
        <ComObjectRefs>{object_refs}</ComObjectRefs>
        <AddressTable {address_table} MaxEntries="50" />
        <AssociationTable {association_table} MaxEntries="50" />
        <Options DownloadInvisibleParameters="DefaultValue" />
      </Static>
      <ModuleDefs>
        <ModuleDef Id="{MD}" Name="Channel">
          <Arguments><Argument Id="{MD}_A-1" Name="Offset" /><Argument Id="{MD}_A-2" Name="Letter" Type="Text" /></Arguments>
          <Static>
            <Parameters>
              <Parameter Id="{MD}_P-1" Name="Delay" Text="Delay" Value="10" ParameterType="{APP}_PT-Byte">
                <Memory CodeSegment="{segment}" Offset="0" BitOffset="0" BaseOffset="{MD}_A-1" />
              </Parameter>
            </Parameters>
            <ParameterRefs><ParameterRef Id="{MD}_P-1_R-1" RefId="{MD}_P-1" SuffixText="ms" /></ParameterRefs>
          </Static>
          <Dynamic><Channel Id="{MD}_CH-1" Name="Channel" Number="1" Text="Channel {{{{Letter}}}}">
            <ParameterBlock Id="{MD}_PB-1" Text="Switching"><ParameterRefRef RefId="{MD}_P-1_R-1" /></ParameterBlock>
          </Channel></Dynamic>
        </ModuleDef>
      </ModuleDefs>
      <Dynamic>
        <ChannelIndependentBlock><ParameterBlock Id="{APP}_PB-1" Text="General">
          <ParameterRefRef RefId="{MODE}" /><ParameterRefRef RefId="{LAMP}" />
          <ParameterRefRef RefId="{NAME}" /><ParameterRefRef RefId="{IN_PROPERTY}" />
          <choose ParamRefId="{MODE}">
            <when test="0"><ParameterRefRef RefId="{TIME}" /></when>
            <when test="1"><ParameterRefRef RefId="{LEVEL}" /><ComObjectRefRef RefId="{object_ref(4)}" /></when>
          </choose>
          <ComObjectRefRef RefId="{object_ref(1)}" /><ComObjectRefRef RefId="{object_ref(2)}" />
          <ComObjectRefRef RefId="{object_ref(3)}" />
        </ParameterBlock></ChannelIndependentBlock>
        {modules}
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""
    for old, new in (changed or {}).items():
        assert old in xml, old
        xml = xml.replace(old, new)
    return parse_application_xml(xml.encode(), "M-00FA")[0]


# (group object number, group address, sending)
Links = Sequence[tuple[int, int, bool]]


def device_with(
    mask: str,
    values: Mapping[str, str] | None = None,
    app: Application | None = None,
) -> Device:
    """A device of the project with the parameters ``values``."""
    device = Device(
        node_id=1,
        name="Actuator",
        individual_address="1.1.5",
        app=app or application(mask),
    )
    for ref, value in (values or {}).items():
        device.set_param_value(ref, value)
    return device


def image_of(device: Device, links: Links = ()) -> DownloadImage:
    assert device.app is not None
    return build_image(
        device.app,
        ui=device.dynamic_ui,
        group_communication=GroupCommunication(
            device_address=DEVICE_ADDRESS,
            links=[
                GroupObjectLink(object_ref(number), address, sending)
                for number, address, sending in links
            ],
        ),
    )


def loaded(mask: str, image: DownloadImage) -> FakeDevice:
    """A device of ``mask`` that holds ``image``."""
    bus = FakeDevice(dict(OBJECT_TYPES), int(mask[3:], 16))
    for segment in image.segments:
        for address, data in segment.masked_runs(include_initialized=True):
            bus.memory.update({address + i: b for i, b in enumerate(data)})
    relative: list[tuple[int, bytes]] = [
        (next(i for i, t in OBJECT_TYPES.items() if t == s.object_type), s.data)
        for s in image.relative_segments
    ] + [(s.object_index, s.memory.data) for s in image.application_segments]
    for index, data in relative:
        bus.table_references[index] = _BASES[index]
        bus.memory.update({_BASES[index] + i: b for i, b in enumerate(data)})
    for prop in image.properties:
        assert prop.object_index is not None
        bus.properties[(prop.object_index, prop.property_id)] = prop.data
    return bus


def controls(mask: str) -> list[Any]:
    """A load procedure that writes the parameters and the group tables."""
    write_property = LdCtrlWriteProp(
        obj_idx=4, prop_id=_PROPERTY, start_element=1, count=2, verify=True
    )
    if mask != "MV-07B0":
        return [
            *(
                LdCtrlWriteMem(
                    address=address, size=_SIZE if name == "P" else 128, verify=True
                )
                for name, address in _SEGMENTS.items()
            ),
            write_property,
        ]
    tables = [
        control
        for index in (1, 2, 3)
        for control in (
            LdCtrlLoad(lsm_idx=index),
            LdCtrlRelSegment(lsm_idx=index, size=2, mode=0, fill=0),
            LdCtrlWriteRelMem(obj_idx=index, offset=0, size=2, verify=True),
            LdCtrlLoadCompleted(lsm_idx=index),
        )
    ]
    return [
        *tables,
        LdCtrlWriteRelMem(obj_idx=4, offset=0, size=_SIZE, verify=True),
        write_property,
    ]


async def tested(
    device: Device, bus: FakeDevice, mask: str, links: Links = ()
) -> PreflightReport:
    """The report of a test of ``device`` with ``links`` on ``bus``, with the device's own
    group tables where they differ, as the editor gets it."""
    app = device.app
    assert app is not None
    bus.property_element_sizes[(4, _PROPERTY)] = 1
    runner = LoadProcedureRunner(
        app,
        image_of(device, links),
        DeviceProgrammer(bus),
        controls=controls(mask),
        object_types=dict(OBJECT_TYPES),
    )
    return await runner.preflight(
        lambda connect, r: with_device_tables(app, connect, r)
    )
