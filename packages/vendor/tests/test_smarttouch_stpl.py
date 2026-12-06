"""SmartTouch project files (``.stpl``): the format the original tool writes, and what importing
one sets on a device or exporting one reads from it."""

import os
import struct
import zipfile
from dataclasses import replace
from functools import cache
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from packages.vendor.tests.smarttouch_fixtures import (
    CONTROL,
    Device,
    S,
    fixture_path,
    product,
    synthetic_xml,
)
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.vendor.smarttouch import ROOT, layout
from xknxeditor.vendor.smarttouch.blob import (
    Connector,
    Control,
    ControlType,
    Favourite,
    GroupObjectRefValue,
    GroupObjectSnapshot,
    ModuleInstance,
    NavigationItem,
    Number,
    NumberType,
    PagePicture,
    ParameterRefValue,
    ParameterSnapshot,
    ProjectData,
    SpecialApplication,
)
from xknxeditor.vendor.smarttouch.layout import Ref
from xknxeditor.vendor.smarttouch.project_data import project_data
from xknxeditor.vendor.smarttouch.stpl import (
    Flag,
    build_export,
    plan_import,
    read_stpl,
    write_stpl,
)

GENUINE = "genuine_project.stpl"
_REPO = next(p for p in Path(__file__).parents if (p / "packages/vendor").is_dir())
PROJECT = Path(
    os.environ.get(
        "XKNX_SMARTTOUCH_PROJECT", _REPO / ".references/bjtouch/~touch.knxproj"
    )
)
N = NumberType


def _single(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


# -- the file format ---------------------------------------------------------------------

SMALL = ProjectData(
    application_program_version="v0007_6136_0032",
    home_room=NavigationItem(
        parent_id=ROOT,
        id=ROOT,
        control_type=ControlType.ROOM,
        is_expanded=True,
        parameters=(
            ParameterSnapshot("ControlType", ControlType.ROOM),
            ParameterSnapshot("ControlName", "Start pages"),
        ),
    ),
    start_pages=(
        NavigationItem(
            parent_id=ROOT,
            id=ROOT,
            control_type=ControlType.HOMEPAGE,
            parameters=(),
            group_objects=(),
            controls=(Control("A & <B>", 1, ROOT, 2, 1, 5, 1, 1),),
            type_picture=False,
        ),
    ),
    favourites=(Favourite(name='"F"', index=1),),
    rtc_internals=None,
    parameter_refs=(
        ParameterRefValue(None, "R-1", Number(1.5, N.DOUBLE), "AB"),
        ParameterRefValue("N", "R-2", "", None),
    ),
    group_object_refs=(
        GroupObjectRefValue("O-1", (Connector(2305, True, 'a"b\nc'),), None, 0x14),
    ),
    module_instances=(ModuleInstance("MD-1_M-1"),),
    page_pictures=(PagePicture("p.jpg", b"\x01\x02"),),
)

# As the original serializer writes SMALL (checked with it; its reader makes absent and nil
# lists empty ones).
SMALL_FILE = """\
<?xml version="1.0" encoding="utf-8"?>
<Instances xmlns:xsd="http://www.w3.org/2001/XMLSchema" \
xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" ToolVersion="1.3.11.0" \
ApplicationProgramVersion="v0007_6136_0032" PanelRootExpanded="true">
  <HomeRoom>
    <parentId>1000</parentId>
    <Id>1000</Id>
    <Index>0</Index>
    <type>Room</type>
    <IsExpanded>true</IsExpanded>
    <ParameterInstanceRefs>
      <ParameterInstanceRef>
        <Name>ControlType</Name>
        <Value xsi:type="ControlType">Room</Value>
      </ParameterInstanceRef>
      <ParameterInstanceRef>
        <Name>ControlName</Name>
        <Value xsi:type="xsd:string">Start pages</Value>
      </ParameterInstanceRef>
    </ParameterInstanceRefs>
    <TypePicture xsi:nil="true" />
    <PagePicture xsi:nil="true" />
    <PagePictureBytes xsi:nil="true" />
  </HomeRoom>
  <StartPages>
    <CNBInstance>
      <parentId>1000</parentId>
      <Id>1000</Id>
      <Index>0</Index>
      <type>Homepage</type>
      <IsExpanded>false</IsExpanded>
      <ParameterInstanceRefs />
      <ComObjectInstanceRefs />
      <ControlInstanceCollection>
        <ControlInstance>
          <DisplayName>A &amp; &lt;B&gt;</DisplayName>
          <ColorScheme>1</ColorScheme>
          <ParentId>1000</ParentId>
          <FunctionCode>2</FunctionCode>
          <Index>1</Index>
          <Position>5</Position>
          <ControlSizeColumn>1</ControlSizeColumn>
          <ControlSizeRow>1</ControlSizeRow>
          <Bubble>false</Bubble>
        </ControlInstance>
      </ControlInstanceCollection>
      <TypePicture>false</TypePicture>
      <PagePicture xsi:nil="true" />
      <PagePictureBytes xsi:nil="true" />
    </CNBInstance>
  </StartPages>
  <Floors />
  <Rooms />
  <Pages />
  <Favourites>
    <FavouriteInstance>
      <Buble xsi:nil="true" />
      <name>"F"</name>
      <index>1</index>
      <functioncode>0</functioncode>
      <ControlSizeColumn>0</ControlSizeColumn>
      <ControlSizeRow>0</ControlSizeRow>
    </FavouriteInstance>
  </Favourites>
  <Alarmmessages />
  <Scenesactuators />
  <Logicfunctions />
  <RTCInternals xsi:nil="true" />
  <Timeprograms />
  <ParameterInstanceRefs>
    <ParameterRefInstance>
      <RefId>R-1</RefId>
      <Value xsi:type="xsd:double">1.5</Value>
      <Tag>AB</Tag>
    </ParameterRefInstance>
    <ParameterRefInstance>
      <Name>N</Name>
      <RefId>R-2</RefId>
      <Value xsi:type="xsd:string" />
    </ParameterRefInstance>
  </ParameterInstanceRefs>
  <ComObjectInstanceRefs>
    <GroupObjectRefInstance>
      <RefId>O-1</RefId>
      <Connectors>
        <ConnectorInstance address="2305" send="true" name="a&quot;b&#xA;c" />
      </Connectors>
      <Flags>20</Flags>
      <SubTypeNumber xsi:nil="true" />
    </GroupObjectRefInstance>
  </ComObjectInstanceRefs>
  <ModuleInstances>
    <ModuleInstance>
      <ModuleId>MD-1_M-1</ModuleId>
      <ParameterRefInstances />
      <GroupObjectRefInstances />
    </ModuleInstance>
  </ModuleInstances>
  <PagePictures>
    <BinayData>
      <CustomFile>p.jpg</CustomFile>
      <Data>AQI=</Data>
    </BinayData>
  </PagePictures>
</Instances>""".replace("\n", "\r\n").encode()


def test_writes_the_format_of_the_original() -> None:
    assert write_stpl(SMALL) == SMALL_FILE
    assert read_stpl(SMALL_FILE) == SMALL


@pytest.mark.parametrize(
    ("value", "text"),
    [
        (Number(-5, N.INT32), 'int">-5'),
        (Number(2**32 - 1, N.UINT32), 'unsignedInt">4294967295'),
        (Number(-(2**53) - 1, N.INT64), 'long">-9007199254740993'),
        (Number(2**64 - 1, N.UINT64), 'unsignedLong">18446744073709551615'),
        (Number(1 / 3, N.DOUBLE), 'double">0.33333333333333331'),
        (Number(999999999999999.9, N.DOUBLE), 'double">999999999999999.88'),
        (Number(1234567890123456.0, N.DOUBLE), 'double">1234567890123456'),
        (Number(1e15, N.DOUBLE), 'double">1E+15'),
        (Number(1e-5, N.DOUBLE), 'double">1E-05'),
        (Number(0.0001, N.DOUBLE), 'double">0.0001'),
        (Number(-21.0, N.DOUBLE), 'double">-21'),
        (Number(-0.0, N.DOUBLE), 'double">-0'),
        (Number(float("inf"), N.DOUBLE), 'double">INF'),
        (Number(float("-inf"), N.DOUBLE), 'double">-INF'),
        (Number(float("nan"), N.DOUBLE), 'double">NaN'),
        (Number(_single(2 / 3), N.SINGLE), 'float">0.6666667'),
        (Number(_single(123456789.0), N.SINGLE), 'float">123456792'),
        (Number(_single(0.1), N.SINGLE), 'float">0.1'),
        (ControlType.SCENES_ACTUATOR, 'ControlType">ScenesActuator'),
        (
            "a&b<c>d\"e'f \U0001f600\ttab",
            'string">a&amp;b&lt;c&gt;d"e\'f \U0001f600\ttab',
        ),
    ],
)
def test_values_are_written_as_the_original_writes_them(
    value: Number | ControlType | str, text: str
) -> None:
    data = ProjectData("v", parameter_refs=(ParameterRefValue(value=value),))
    written = write_stpl(data).decode()
    assert f":{text}</Value>" in written or f'="{text}</Value>' in written
    (read,) = read_stpl(written.encode()).parameter_refs
    if isinstance(value, Number) and value.value != value.value:
        assert isinstance(read.value, Number) and read.value.value != read.value.value
    else:
        assert read.value == value


_PAGE = NavigationItem(
    parent_id=ROOT,
    index=1,
    control_type=ControlType.PAGE,
    is_expanded=True,
    parameters=(
        ParameterSnapshot("P-Position", Number(3, N.INT64), "R-1", "AB12CD34"),
        ParameterSnapshot(),
    ),
    group_objects=(GroupObjectSnapshot("O-1_R-1", "11223344"), GroupObjectSnapshot()),
    controls=(),
)


FULL = ProjectData(
    application_program_version="v0007_6136_0032",
    tool_version=None,
    panel_root_expanded=False,
    home_room=replace(
        _PAGE,
        id=ROOT,
        control_type=ControlType.ROOM,
        group_objects=None,
        controls=None,
        type_picture=True,
        page_picture="pic & co.jpg",
        page_picture_bytes=b"\x00\x01\xfe\xff",
    ),
    start_pages=(
        replace(
            _PAGE,
            id=ROOT,
            controls=(
                Control("Rocker", 6, ROOT, 2, 1, 5, 2, 1, True),
                Control(),
                Control(""),
            ),
            type_picture=False,
            page_picture="",
            page_picture_bytes=b"",
        ),
    ),
    floors=(replace(_PAGE, id=3001, control_type=ControlType.FLOOR, parameters=None),),
    pages=(replace(_PAGE, id=10100, parameters=()),),
    favourites=(
        Favourite(
            None, "Fav", 1, 2, 2, 1, (ParameterSnapshot("x", Number(1, N.UINT32)),)
        ),
        Favourite(True, None, 0, 0, 0, 0, None),
        Favourite(False, "", 3, 4, 5, 6, ()),
    ),
    alarm_messages=(
        SpecialApplication(5201, "Alarm <1>"),
        SpecialApplication(5202, None, 3),
    ),
    logic_functions=(SpecialApplication(5101, "Logic", 1),),
    rtc_internals=None,
    time_programs=(SpecialApplication(4301, "T"),),
    parameter_refs=(ParameterRefValue(), ParameterRefValue("", "", " spaced ", "")),
    group_object_refs=(
        GroupObjectRefValue(
            "O-3_R-4",
            (Connector(2305, True, "Light"), Connector(), Connector(65535, False, "")),
            "AA",
            0xFC,
            1,
        ),
        GroupObjectRefValue(None, (), "", 0, 0),
    ),
    module_instances=(
        ModuleInstance(
            "MD-6_M-1",
            (
                ParameterRefValue(
                    "P-0001-ControlName", "MD-6_P-12_R-12", "Name", "19A5FE5B"
                ),
            ),
            (
                GroupObjectRefValue(
                    "MD-6_O-2_R-1", (Connector(1, True, "GA"),), "77", None, 5
                ),
            ),
        ),
        ModuleInstance(),
    ),
    page_pictures=(
        PagePicture("custom.jpg", bytes(range(256))),
        PagePicture(),
        PagePicture("", b""),
    ),
)


def test_every_member_reads_back() -> None:
    written = write_stpl(FULL)
    assert read_stpl(written) == FULL
    assert write_stpl(read_stpl(written)) == written


def test_absent_members_read_as_their_defaults() -> None:
    data = read_stpl(
        b"<Instances><HomeRoom><type>Room</type></HomeRoom>"
        b"<Floors><CNBInstance /></Floors></Instances>"
    )
    assert data == ProjectData(
        application_program_version=None,
        tool_version=None,
        home_room=NavigationItem(control_type=ControlType.ROOM),
        floors=(NavigationItem(),),
        rtc_internals=None,
        time_programs=None,
    )


@pytest.mark.parametrize(
    "data",
    [
        b"not xml",
        b"<Other />",
        b'<Instances PanelRootExpanded="maybe" />',
        b"<Instances><HomeRoom><type>Lobby</type></HomeRoom></Instances>",
        b'<Instances xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        b"<ParameterInstanceRefs><ParameterRefInstance>"
        b'<Value xsi:type="xsd:boolean">true</Value>'
        b"</ParameterRefInstance></ParameterInstanceRefs></Instances>",
    ],
)
def test_invalid_files_are_refused(data: bytes) -> None:
    with pytest.raises(ValueError, match="Invalid SmartTouch project file"):
        read_stpl(data)


# -- importing and exporting a device ----------------------------------------------------

# The synthetic application under an id with a hash, with a colour and a floating point
# parameter and group objects of its own and of its control module.
H = S.replace("-0000", "-8B05")
HC = CONTROL.replace(S, H)
COLOUR, SETPOINT = f"{H}_P-900_R-900", f"{H}_P-901_R-901"
APP_OBJECT = f"{H}_O-1_R-1"
CONTROL_OBJECT, CONTROL_OBJECT_2 = f"{HC}_O-2_R-3", f"{HC}_O-2_R-4"


def _com_object(object_id: str) -> str:
    return (
        f'<ComObject Id="{object_id}" Name="O" Text="O" Number="1" FunctionText="f" '
        'ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
        'CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" '
        'ReadOnInitFlag="Disabled" />'
    )


@cache
def _application() -> Application:
    return parse_application_xml(_application_xml().encode(), "M-00FA")[0]


def _application_xml() -> str:
    xml = synthetic_xml().decode().replace(S, H)
    xml = xml.replace(
        "<ParameterTypes>",
        f'<ParameterTypes><ParameterType Id="{H}_PT-COL" Name="Colour">'
        '<TypeColor Space="RGB" /></ParameterType>'
        f'<ParameterType Id="{H}_PT-FLT" Name="Float"><TypeFloat Encoding="DPT 9" '
        'minInclusive="-100" maxInclusive="100" /></ParameterType>',
        1,
    )
    xml = xml.replace(
        "<Parameters>",
        f'<Parameters><Parameter Id="{H}_P-900" Name="P-1130-Colour" '
        f'ParameterType="{H}_PT-COL" Text="Colour" Value="#0076FF" />'
        f'<Parameter Id="{H}_P-901" Name="P-1130-Setpoint" ParameterType="{H}_PT-FLT" '
        'Text="Setpoint" Value="21" />',
        1,
    )
    xml = xml.replace(
        "<ParameterRefs>",
        f'<ParameterRefs><ParameterRef Id="{COLOUR}" RefId="{H}_P-900" Tag="C0C0C0C0" />'
        f'<ParameterRef Id="{SETPOINT}" RefId="{H}_P-901" />',
        1,
    )
    end = xml.index("</ParameterRefs>") + len("</ParameterRefs>")
    xml = (
        xml[:end]
        + f"<ComObjectTable>{_com_object(f'{H}_O-1')}</ComObjectTable><ComObjectRefs>"
        f'<ComObjectRef Id="{APP_OBJECT}" RefId="{H}_O-1" Tag="0A0B0C0D" /></ComObjectRefs>'
        + xml[end:]
    )
    module = xml.index(f'<ModuleDef Id="{HC}"')
    end = xml.index("</ParameterRefs>", module) + len("</ParameterRefs>")
    xml = (
        xml[:end]
        + f"<ComObjects>{_com_object(f'{HC}_O-2')}</ComObjects><ComObjectRefs>"
        f'<ComObjectRef Id="{CONTROL_OBJECT}" RefId="{HC}_O-2" Tag="11223344" />'
        f'<ComObjectRef Id="{CONTROL_OBJECT_2}" RefId="{HC}_O-2" /></ComObjectRefs>'
        + xml[end:]
    )
    return xml


def _zeroed(item_id: str) -> str:
    return item_id.replace("-8B05", "-0000")


@pytest.fixture
def device() -> Device:
    return Device(_application())


def _panel(device: Device) -> None:
    """A main homepage with a switch at cell 5, a floor and a room on it."""
    device.apply(device.touch().add_main_homepage())
    device.apply(device.touch().add_control(ROOT, 1, 5, "Light"))
    device.apply(device.touch().add_floor())
    device.apply(device.touch().add_room(3001, "Kitchen"))
    device.ui.apply_parameter_values({COLOUR: "#112233", SETPOINT: "21.5"})


def _export(
    device: Device,
    group_objects: tuple[GroupObjectRefValue, ...] = (),
    previous: ProjectData | None = None,
) -> ProjectData:
    active = device.ui.active_parameter_ref_ids()
    return build_export(
        device.program, device.value, active.__contains__, group_objects, previous
    )


def test_export_lists_what_the_original_lists(device: Device) -> None:
    _panel(device)
    found = layout(device.program)
    (switch,) = device.touch().panel.homepages[0].controls
    switch_object = f"{switch.instance}_O-2_R-3"
    data = _export(
        device,
        group_objects=(
            GroupObjectRefValue(APP_OBJECT, (Connector(2305, True, "Light"),)),
            GroupObjectRefValue(switch_object, flags=Flag.COMMUNICATION | Flag.WRITE),
            GroupObjectRefValue(f"{switch.instance}_O-2_R-4"),
        ),
    )
    by_id = {p.ref_id: p for p in data.parameter_refs}
    specials = [
        r
        for r in found.order
        if any(
            s in found.refs[r].name
            for s in (
                "ModuleExists",
                "FunctionCode",
                "ControlName",
                "ParentId",
                "ControlId",
                "Position",
            )
        )
    ]
    assert [p.ref_id for p in data.parameter_refs] == [
        _zeroed(r) for r in found.order if r in specials or r in (COLOUR, SETPOINT)
    ]
    page_code = found.named(ROOT, "FunctionCode")[0]
    page_name = found.named(ROOT, "ControlName")[0]
    assert by_id[_zeroed(page_code)] == ParameterRefValue(
        found.refs[page_code].name, _zeroed(page_code), Number(1, N.UINT32)
    )
    assert by_id[_zeroed(page_name)].value == "Homepage"
    # A tagged parameter is listed by its tag only, unless it is a special one.
    assert by_id[_zeroed(COLOUR)] == ParameterRefValue(
        None, _zeroed(COLOUR), Number(0x112233, N.UINT32), "C0C0C0C0"
    )
    assert by_id[_zeroed(SETPOINT)].value == Number(21.5, N.DOUBLE)

    modules = [m.module_id for m in data.module_instances]
    assert modules == [
        _zeroed(f"{HC}_M-1"),
        _zeroed(f"{H}_MD-2_M-1"),
        _zeroed(f"{H}_MD-3_M-1"),
    ]
    control = data.module_instances[0]
    slot = found.slots[switch.instance][0].slots[0]
    listed = [
        r
        for r in found.instance_refs(slot)
        if device.active(r)
        and any(
            s in found.definition_ref(slot, r).name
            for s in (
                "FunctionCode",
                "ControlId",
                "ParentId",
                "Position",
                "ControlName",
            )
        )
    ]
    assert [p.ref_id for p in control.parameters] == [
        _zeroed(found.definition_ref(slot, r).id) for r in listed
    ]
    assert control.group_objects == (
        GroupObjectRefValue(_zeroed(CONTROL_OBJECT), (), "11223344", 0x14),
    )
    assert data.group_object_refs == (
        GroupObjectRefValue(
            _zeroed(APP_OBJECT), (Connector(2305, True, "Light"),), "0A0B0C0D"
        ),
    )


def test_export_keeps_the_navigation_data(device: Device) -> None:
    _panel(device)
    blob = project_data(device.touch(), device.value, H)
    data = _export(device)
    assert data.home_room == blob.home_room
    assert [c for p in data.start_pages for c in p.controls or ()] == [
        c for p in blob.start_pages for c in p.controls or ()
    ]

    # A file holds a position as the number it is, not unsigned as the blob does.
    def position(data: ProjectData) -> Number:
        (floor,) = data.floors
        found = next(
            p.value
            for p in floor.parameters or ()
            if (p.name or "").endswith("-Position")
        )
        assert isinstance(found, Number)
        return found

    assert position(blob).type == N.UINT32
    assert position(data) == Number(position(blob).value, N.INT64)


def test_export_then_import_gives_the_values_back(device: Device) -> None:
    _panel(device)
    found = layout(device.program)
    (switch,) = device.touch().panel.homepages[0].controls
    links = (
        GroupObjectRefValue(APP_OBJECT, (Connector(2305, True, "Light"),)),
        GroupObjectRefValue(
            f"{switch.instance}_O-2_R-3", (Connector(2306, False, None),), None, 0x5C, 1
        ),
    )
    data = read_stpl(write_stpl(_export(device, group_objects=links)))
    plan = plan_import(data, device.program)
    for ref_id, value in plan.parameters.items():
        ref = found.refs[ref_id]
        assert value == (device.value(ref_id) or ref.default), ref.name
    assert plan.parameters[COLOUR] == "#112233"
    assert plan.parameters[SETPOINT] == "21.5"
    assert not any("-oPtr_" in found.refs[r].name for r in plan.parameters)
    assert set(plan.modules) == {
        f"{HC}_M-1_MI-1",
        f"{H}_MD-2_M-1_MI-1",
        f"{H}_MD-3_M-1_MI-1",
    }
    for values in plan.modules.values():
        for ref_id, value in values.items():
            assert value == device.value(ref_id), ref_id
    assert plan.modules[f"{HC}_M-1_MI-1"]
    assert [(g.ref_id, g.connectors, g.flags) for g in plan.group_objects] == [
        (APP_OBJECT, (Connector(2305, True, "Light"),), None),
        (f"{switch.instance}_O-2_R-3", (Connector(2306, False, None),), 0x5C),
    ]


def test_import_takes_the_first_entry_of_this_application(device: Device) -> None:
    found = layout(device.program)
    page_code = found.named(ROOT, "FunctionCode")[0]
    pointer = found.named(ROOT, "oPtr_ControlName")[0]
    name = found.named(ROOT, "ControlName")[0]
    instance = f"{HC}_M-1_MI-1"
    slot = found.slots[instance][0].slots[0]
    code = found.suffixed(slot, "FunctionCode")[0]
    module_pointer = next(
        r
        for r in found.instance_refs(slot)
        if "-oPtr_" in found.definition_ref(slot, r).name
    )
    data = ProjectData(
        "v00fa_6136_0099",
        parameter_refs=(
            ParameterRefValue(ref_id=_zeroed(page_code), value=Number(1, N.UINT32)),
            ParameterRefValue(ref_id=_zeroed(page_code), value=Number(0, N.UINT32)),
            ParameterRefValue(ref_id=_zeroed(pointer), value=Number(7, N.INT64)),
            ParameterRefValue(ref_id=_zeroed(name), value=None),
            ParameterRefValue(ref_id=_zeroed(COLOUR), value=Number(0x1A2B3C, N.UINT32)),
            ParameterRefValue(ref_id=_zeroed(SETPOINT), value=Number(-3.25, N.DOUBLE)),
            ParameterRefValue(ref_id="M-00FA_A-6136-99-0000_P-999_R-999", value="x"),
        ),
        group_object_refs=(
            GroupObjectRefValue(
                _zeroed(APP_OBJECT), (Connector(1, True, "A"),), "x", 0x14, 7
            ),
            GroupObjectRefValue("M-00FA_A-6136-99-0000_O-9_R-9", (Connector(2),)),
        ),
        module_instances=(
            ModuleInstance(
                _zeroed(f"{HC}_M-1"),
                (
                    ParameterRefValue(
                        ref_id=_zeroed(found.definition_ref(slot, code).id),
                        value=Number(1, N.UINT32),
                    ),
                    ParameterRefValue(
                        ref_id=_zeroed(found.definition_ref(slot, code).id),
                        value=Number(9, N.UINT32),
                    ),
                    ParameterRefValue(
                        ref_id=_zeroed(found.definition_ref(slot, module_pointer).id),
                        value=Number(5, N.INT64),
                    ),
                ),
                (GroupObjectRefValue(_zeroed(CONTROL_OBJECT), (Connector(3, False),)),),
            ),
            ModuleInstance(_zeroed(f"{H}_MD-9_M-1"), (ParameterRefValue(ref_id="x"),)),
        ),
    )
    plan = plan_import(data, device.program)
    assert plan.parameters == {
        page_code: "1",
        name: found.refs[name].default,
        COLOUR: "#1A2B3C",
        SETPOINT: "-3.25",
    }
    assert plan.modules == {instance: {code: "1"}}
    assert plan.group_objects == (
        GroupObjectRefValue(APP_OBJECT, (Connector(1, True, "A"),), "x", 0x14, 7),
        GroupObjectRefValue(f"{instance}_O-2_R-3", (Connector(3, False),)),
    )


def test_import_refuses_a_newer_version_or_another_application(
    device: Device,
) -> None:
    for version in ("v00fa_6136_009a", "v00fa_6137_0098", "v00fa_6136", "", "x"):
        with pytest.raises(ValueError, match=f"is for {version}"):
            plan_import(ProjectData(version), device.program)
    # As in the original, the manufacturer is not compared.
    plan = plan_import(ProjectData("v0007_6136_0098"), device.program)
    assert (plan.parameters, plan.modules, plan.set_up) == ({}, {}, False)


# The application under another id, with its colour, setpoint and group objects placed: those
# of the application always active, those of the control by the control type (O-2_R-3 a
# switch's, O-2_R-4 a dimmer's); a module parameter of the switch, a special parameter of a
# page and an application parameter the application computes with a tag or text of their own.
OLDER = "M-00FA_A-6136-98-0000"
P = S.replace("-0000", "-8B06")
PC = CONTROL.replace(S, P)
P_APP_OBJECT = f"{P}_O-1_R-1"
P_SWITCH_OBJECT, P_DIMMER_OBJECT = f"{PC}_O-2_R-3", f"{PC}_O-2_R-4"


def _tagged(xml: str, name: str, tag: str) -> str:
    """``xml`` with the refs of the parameter ``name`` tagged ``tag``."""
    start = xml.index(f'Name="{name}"')
    pid = xml[
        xml.rindex('Id="', 0, start) + 4 : xml.index(
            '"', xml.rindex('Id="', 0, start) + 4
        )
    ]
    return xml.replace(f'RefId="{pid}" />', f'RefId="{pid}" Tag="{tag}" />')


@cache
def _older_application() -> Application:
    xml = _application_xml().replace(H, P)
    xml = _tagged(xml, "P-0001-Val_Min", "7A7A7A7A")
    xml = _tagged(xml, "P-2774-FunctionCode", "FCFCFCFC")
    alarms = xml.index('Name="P-1450-UseAlarmmessages"')
    xml = xml[:alarms] + xml[alarms:].replace(
        'Text="Use alarms"', 'Text="CalcParam"', 1
    )
    clock = xml.index('Text="Settings">', xml.index('Text="Settings 4400"'))
    clock += len('Text="Settings">')
    placed = (
        f'<ParameterRefRef RefId="{P}_P-900_R-900" />'
        f'<ParameterRefRef RefId="{P}_P-901_R-901" />'
        f'<ComObjectRefRef RefId="{P_APP_OBJECT}" />'
    )
    xml = xml[:clock] + placed + xml[clock:]
    dynamic = xml.index("<Dynamic>", xml.index(f'<ModuleDef Id="{PC}"'))
    for test, ref in (("1", P_SWITCH_OBJECT), ("4", P_DIMMER_OBJECT)):
        at = xml.index(f'<when test="{test}">', dynamic) + len(f'<when test="{test}">')
        xml = xml[:at] + f'<ComObjectRefRef RefId="{ref}" />' + xml[at:]
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _old(number: int) -> str:
    """An id of the older version, numbered as the current one is not."""
    return f"{OLDER}_P-{700 + number}_R-{700 + number}"


def test_import_of_an_older_version_matches_by_name_and_tag() -> None:
    program = Device(_older_application()).program
    found = layout(program)
    page_code = found.named(ROOT, "FunctionCode")[0]
    page_name = found.named(ROOT, "ControlName")[0]
    first, second = found.module_exists(ROOT)[:2]
    data = ProjectData(
        "v00fa_6136_0098",
        parameter_refs=(
            # A name of the page shown only once its FunctionCode is set before it.
            ParameterRefValue("P-03E8-ControlName", _old(1), "Start"),
            ParameterRefValue("P-03E8-FunctionCode", _old(2), Number(1, N.UINT32)),
            ParameterRefValue("P-03E8-FunctionCode", _old(3), Number(0, N.UINT32)),
            ParameterRefValue("P-03E8-ModuleExists1", _old(4), Number(1, N.UINT32)),
            ParameterRefValue("P-03E8-ModuleExists2", _old(5), Number(1, N.UINT32)),
            # Of a page not switched on: not active.
            ParameterRefValue("P-2774-ControlName", _old(6), "Hidden"),
            # A special parameter is taken by its name only, never by its tag.
            ParameterRefValue("P-2774-FunctionCodeOld", _old(7), Number(1), "FCFCFCFC"),
            ParameterRefValue(None, _old(8), Number(0x112233, N.UINT32), "C0C0C0C0"),
            ParameterRefValue("P-1130-Setpoint", _old(9), Number(-3.25, N.DOUBLE)),
            ParameterRefValue("P-03E8-oPtr_ControlName", _old(10), Number(7, N.INT64)),
            ParameterRefValue("P-1450-UseAlarmmessages", _old(11), Number(1)),
            ParameterRefValue("P-1450-Unknown", _old(12), Number(1)),
        ),
        group_object_refs=(
            GroupObjectRefValue(
                f"{OLDER}_O-5_R-5", (Connector(1, True, "A"),), "0A0B0C0D", 0x14
            ),
            GroupObjectRefValue(f"{OLDER}_O-6_R-6", (Connector(2),), "FFFFFFFF"),
        ),
        module_instances=(
            ModuleInstance(
                f"{OLDER}_MD-1_M-1",
                (
                    ParameterRefValue("P-0001-FunctionCode", None, Number(4)),
                    ParameterRefValue("P-0001-ControlName", None, "Dim"),
                    # A switch's parameter: by its tag only while active, by its name always.
                    ParameterRefValue(None, None, Number(12), "7A7A7A7A"),
                    ParameterRefValue("P-0001-Val_Max", None, Number(30)),
                    ParameterRefValue("P-0001-oPtr_ControlName", None, Number(5)),
                ),
                (
                    GroupObjectRefValue(
                        f"{OLDER}_MD-1_O-7_R-7", (Connector(3),), "11223344"
                    ),
                    GroupObjectRefValue(f"{OLDER}_MD-1_O-2_R-4", (Connector(4),)),
                ),
            ),
            ModuleInstance(
                f"{OLDER}_MD-1_M-2",
                (
                    ParameterRefValue("P-0001-FunctionCode", None, Number(1)),
                    ParameterRefValue(None, None, Number(12), "7A7A7A7A"),
                ),
                (
                    GroupObjectRefValue(
                        f"{OLDER}_MD-1_O-8_R-8", (Connector(5),), "11223344"
                    ),
                ),
            ),
            ModuleInstance(f"{OLDER}_MD-1_MD-2_M-1", (ParameterRefValue("x"),)),
            ModuleInstance(f"{OLDER}_MD-9_M-1", (ParameterRefValue("x"),)),
        ),
    )
    plan = plan_import(data, program)
    colour, setpoint = (
        found.by_name[name][0] for name in ("P-1130-Colour", "P-1130-Setpoint")
    )
    assert plan.parameters == {
        page_code: "1",
        page_name: "Start",
        first: "1",
        second: "1",
        colour: "#112233",
        setpoint: "-3.25",
    }
    dimmer, switch = (f"{PC}_M-{n}_MI-1" for n in (1, 2))

    def ref(instance: str, name: str, index: int = 0) -> str:
        slot = found.slots[instance][0].slots[found.slots[instance][1]]
        return [
            r
            for r in found.instance_refs(slot)
            if found.definition_ref(slot, r).name == name
        ][index]

    assert plan.modules == {
        dimmer: {
            ref(dimmer, "P-0001-FunctionCode"): "4",
            # The dimmer's name, not the switch's before it.
            ref(dimmer, "P-0001-ControlName", 1): "Dim",
            ref(dimmer, "P-0001-Val_Max"): "30",
        },
        switch: {
            ref(switch, "P-0001-FunctionCode"): "1",
            ref(switch, "P-0001-Val_Min"): "12",
        },
    }
    # The switch's object of the first control is not active: its tag finds nothing there.
    assert [(g.ref_id, g.connectors) for g in plan.group_objects] == [
        (P_APP_OBJECT, (Connector(1, True, "A"),)),
        (f"{dimmer}_O-2_R-4", (Connector(4),)),
        (f"{switch}_O-2_R-3", (Connector(5),)),
    ]
    assert plan.group_objects[0].flags == 0x14
    assert plan.set_up


def test_import_of_an_older_version_checks_the_panel_is_set_up() -> None:
    program = Device(_older_application()).program
    data = ProjectData(
        "v00fa_6136_0098",
        parameter_refs=(ParameterRefValue("P-03E8-ControlName", _old(1), "Start"),),
    )
    assert not plan_import(data, program).set_up


def test_import_of_an_older_version_takes_the_favourites_onto_this_version() -> None:
    program = Device(_older_application()).program
    found = layout(program)

    def ref(name: str, index: int = 0) -> str:
        # As a favourite holds it: with the hash of the file.
        refs = found.definitions[PC].refs
        return [r for r in refs if found.refs[r].name == name][index].replace(P, S)

    def old(number: int) -> str:
        return f"{OLDER}_MD-1_P-{900 + number}_R-{900 + number}"

    code = ParameterSnapshot("P-0001-FunctionCode", Number(4), old(1))
    name = ParameterSnapshot("P-0001-ControlName", "Dim", old(2))
    # A switch's parameter: not active in a dimmer, so its tag finds nothing.
    switch = ParameterSnapshot(None, Number(12), old(3), "7A7A7A7A")
    maximum = ParameterSnapshot("P-0001-Val_Max", Number(30), old(4))
    unknown = ParameterSnapshot("P-0001-Unknown", Number(1), old(5))
    item = Favourite(
        name="Dim",
        index=1,
        function_code=4,
        parameters=(code, name, switch, maximum, unknown),
    )
    plan = plan_import(ProjectData("v00fa_6136_0098", favourites=(item,)), program)
    assert plan.favourites == (
        replace(
            item,
            parameters=(
                replace(code, parameter_ref_id=ref("P-0001-FunctionCode")),
                # The dimmer's name, not the switch's before it.
                replace(name, parameter_ref_id=ref("P-0001-ControlName", 1)),
                switch,
                replace(maximum, parameter_ref_id=ref("P-0001-Val_Max")),
                unknown,
            ),
        ),
    )
    # Of this version the favourites are taken as they are.
    data = ProjectData("v00fa_6136_0099", favourites=(item,))
    assert plan_import(data, program).favourites == (item,)


# -- the file of the original tool (optional local fixtures) -----------------------------


def _genuine() -> bytes:
    path = fixture_path(GENUINE)
    if not path.is_file():
        pytest.skip(f"Local SmartTouch project file unavailable: {GENUINE}")
    return path.read_bytes()


def test_genuine_file_is_written_back_byte_for_byte() -> None:
    source = _genuine()
    data = read_stpl(source)
    assert write_stpl(data) == source
    assert (data.tool_version, data.application_program_version) == (
        "1.3.11.0",
        "v0007_6136_0032",
    )
    assert [
        len(x) for x in (data.start_pages, data.floors, data.rooms, data.pages)
    ] == [
        2,
        1,
        2,
        3,
    ]
    assert sum(len(p.controls or ()) for p in data.start_pages) == 11
    assert len(data.parameter_refs) == 858
    assert data.group_object_refs == ()
    assert len(data.module_instances) == 14
    assert sum(len(m.parameters) for m in data.module_instances) == 93


def _project_values(module_ids: set[str]) -> dict[str, str]:
    """The parameter values of the device of the local project whose module instances are
    ``module_ids``."""
    if not PROJECT.is_file():
        pytest.skip("Optional SmartTouch project is not installed")
    with zipfile.ZipFile(PROJECT) as archive:
        name = next(n for n in archive.namelist() if n.endswith("/0.xml"))
        root = ET.fromstring(archive.read(name))
    ns = root.tag.split("}")[0] + "}"
    for device in root.iter(f"{ns}DeviceInstance"):
        instances = {m.get("Id") for m in device.iter(f"{ns}ModuleInstance")}
        if instances == module_ids:
            refs = device.find(f"{ns}ParameterInstanceRefs")
            return {
                p.get("RefId", ""): p.get("Value", "")
                for p in (() if refs is None else refs)
            }
    raise AssertionError("No device of the project has the file's module instances")


def test_genuine_file_matches_its_project() -> None:
    genuine = read_stpl(_genuine())
    application = product()
    values = _project_values(
        {
            f"{m.module_id.split('-0000_')[1]}_MI-1"
            for m in genuine.module_instances
            if m.module_id
        }
    )
    device = Device(application)
    device.ui.apply_parameter_values(
        {k: v for k, v in values.items() if "_MD-" not in k}
    )
    device.ui.active_parameter_ref_ids()
    device.ui.apply_parameter_values({k: v for k, v in values.items() if "_MD-" in k})
    found = layout(device.program)

    def ref(ref_id: str) -> Ref:
        place = found.slot_of(ref_id)
        if place is None:
            return found.refs[ref_id]
        return found.definition_ref(place[0].slots[place[1]], ref_id)

    plan = plan_import(genuine, device.program)
    planned = {
        **plan.parameters,
        **{r: v for m in plan.modules.values() for r, v in m.items()},
    }
    assert planned == {r: values.get(r, ref(r).default) for r in planned}
    # Only values the application computes are not taken.
    assert [r for r in values if r not in planned and not ref(r).calculated] == []

    data = _export(device, previous=genuine)
    assert data.parameter_refs == genuine.parameter_refs
    assert data.module_instances == genuine.module_instances
    assert data.group_object_refs == genuine.group_object_refs
    for ours, theirs in zip(
        (*data.start_pages, *data.floors, *data.rooms, *data.pages),
        (*genuine.start_pages, *genuine.floors, *genuine.rooms, *genuine.pages),
        strict=True,
    ):
        assert (ours.id, ours.parent_id, ours.control_type, ours.parameters) == (
            theirs.id,
            theirs.parent_id,
            theirs.control_type,
            theirs.parameters,
        )


def test_genuine_file_of_an_older_version_gives_the_same_device() -> None:
    source = _genuine()
    application = product()
    older = read_stpl(
        source.replace(b"v0007_6136_0032", b"v0007_6136_0031").replace(
            b"M-0007_A-6136-32-0000", b"M-0007_A-6136-31-0000"
        )
    )
    assert older.parameter_refs[0].ref_id == "M-0007_A-6136-31-0000_P-1_R-1"

    def imported(data: ProjectData) -> Device:
        device = Device(application)
        plan = plan_import(data, device.program)
        assert plan.set_up
        device.ui.apply_parameter_values(dict(device.touch().clear_all()))
        device.ui.apply_parameter_values(plan.parameters)
        device.ui.recalculate(plan.parameters)
        instances = device.instances()
        values = {
            r: v
            for instance, values in plan.modules.items()
            if instance in instances
            for r, v in values.items()
        }
        device.ui.apply_parameter_values(values)
        device.ui.recalculate(values)
        return device

    same, other = imported(read_stpl(source)), imported(older)
    active = same.ui.active_parameter_ref_ids()
    assert other.ui.active_parameter_ref_ids() == active
    assert {r: other.value(r) for r in active} == {r: same.value(r) for r in active}
    assert other.touch().panel == same.touch().panel
