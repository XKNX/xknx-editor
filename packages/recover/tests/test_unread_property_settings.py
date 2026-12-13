"""Settings stored in properties the device read did not give, and properties a load control
addresses by object type.

A setting kept in a property of an object the device does not have (a converted product
whose plug-in writes it) has no copy the read could decode: like a setting the device keeps
no copy of, it takes the value that shows the group objects the tables link.

A load control that writes a property of an object addressed by type (the group object
table's property 51) may be the property a setting is kept in at an object index (an
application object's property 51) only where the device has the type's object at that
index: once the read located the object of the type elsewhere, the setting's property is one
no load control writes, and the device keeps its own value there.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.prod.parser_v2.encode import TypedPropertyKey
from xknxeditor.recover.parameters import _addresses, recover_parameters
from xknxeditor.recover.read_config import read_object_indices

_APP = "M-00FA_A-00F8-01-0000"
_SEGMENT = f"{_APP}_AS-0000"
_ENABLE = f"{_APP}_P-1_R-1"
_FEEDBACK = f"{_APP}_P-2_R-2"
_FEEDBACK_KEY: TypedPropertyKey = (5, None, 177, 0)
_SAVING_KEY: TypedPropertyKey = (52, None, 51, 0)
# The group object table's property 51, written by the object's type.
_TABLE_WRITE = '<LdCtrlWriteProp ObjType="9" PropId="51" Count="0" Verify="false" InlineData="00" />'


def _xml(writes: str) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="248" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Unread property"
        LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="1"><Data>AA==</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-B" Name="B"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="1" /></ParameterType>
          <ParameterType Id="{_APP}_PT-F" Name="F"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="3" /></ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="Enable" ParameterType="{_APP}_PT-B" Text="Enable" Value="0">
            <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-2" Name="Feedback" ParameterType="{_APP}_PT-F" Text="Feedback" Value="0">
            <Property ObjectIndex="5" PropertyId="177" Offset="0" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-3" Name="Saving" ParameterType="{_APP}_PT-B" Text="Saving" Value="1">
            <Property ObjectIndex="52" PropertyId="51" Offset="0" BitOffset="0" />
          </Parameter>
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_ENABLE}" RefId="{_APP}_P-1" />
          <ParameterRef Id="{_FEEDBACK}" RefId="{_APP}_P-2" />
          <ParameterRef Id="{_APP}_P-3_R-3" RefId="{_APP}_P-3" />
        </ParameterRefs>
        <ComObjectTable>
          <ComObject Id="{_APP}_O-1" Name="Height" Text="Height" Number="1" FunctionText="Feedback" ObjectSize="1 Byte" ReadFlag="Enabled" WriteFlag="Disabled" CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" />
        </ComObjectTable>
        <ComObjectRefs>
          <ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" />
        </ComObjectRefs>
        <LoadProcedures>
          <LoadProcedure>
            <LdCtrlConnect />
            {writes}
            <LdCtrlRestart />
          </LoadProcedure>
        </LoadProcedures>
      </Static>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General">
            <ParameterRefRef RefId="{_ENABLE}" />
            <ParameterRefRef RefId="{_FEEDBACK}" />
            <choose ParamRefId="{_FEEDBACK}">
              <when test="2"><ComObjectRefRef RefId="{_APP}_O-1_R-1" /></when>
            </choose>
            <choose ParamRefId="{_ENABLE}">
              <when test="1"><ParameterRefRef RefId="{_APP}_P-3_R-3" /></when>
            </choose>
          </ParameterBlock>
        </ChannelIndependentBlock>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


def _application(writes: str = _TABLE_WRITE) -> Application:
    return parse_application_xml(_xml(writes).encode(), "M-00FA")[0]


def test_a_setting_in_a_property_the_read_did_not_give_shows_the_linked_object() -> (
    None
):
    recovered = recover_parameters(
        _application(), {_SEGMENT: b"\x00"}, {}, linked_objects={1}
    )
    assert recovered.values[_FEEDBACK] == "2"
    assert recovered.complete


def test_a_setting_in_a_property_the_read_gave_keeps_its_value() -> None:
    # The device holds 0 there: no other value is tried, and the linked object stays hidden.
    recovered = recover_parameters(
        _application(),
        {_SEGMENT: b"\x00"},
        {_FEEDBACK_KEY: b"\x00", _SAVING_KEY: b"\x01"},
        linked_objects={1},
    )
    assert recovered.values[_FEEDBACK] == "0"
    assert recovered.differing_objects == 1


def test_without_properties_read_no_setting_in_one_is_tried() -> None:
    # Nothing is known of the properties (a search of the memory alone).
    recovered = recover_parameters(
        _application(), {_SEGMENT: b"\x00"}, None, linked_objects={1}
    )
    assert recovered.values.get(_FEEDBACK) != "2"
    assert recovered.differing_objects == 1


def test_a_property_written_by_type_is_another_object_once_located() -> None:
    # Saving is hidden (Enable 0): a download writes its property with zeros where it
    # writes it, but the device holds 1 there.
    application = _application()
    properties = {_FEEDBACK_KEY: b"\x00", _SAVING_KEY: b"\x01"}
    unlocated = recover_parameters(application, {_SEGMENT: b"\x00"}, properties)
    assert unlocated.differing_bytes == 1
    located = recover_parameters(
        application, {_SEGMENT: b"\x00"}, properties, object_indices={(9, 0): 9}
    )
    assert located.complete
    assert located.values[_ENABLE] == "0"
    # The type's object at the setting's index is the same property.
    same = recover_parameters(
        application, {_SEGMENT: b"\x00"}, properties, object_indices={(9, 0): 52}
    )
    assert same.differing_bytes == 1


def test_addresses_tells_objects_apart_by_their_located_indices() -> None:
    by_type = frozenset({(None, 9, 0, 51)})
    by_index = frozenset({(52, None, 0, 51)})
    assert _addresses(by_type, _SAVING_KEY)
    assert not _addresses(by_type, _SAVING_KEY, {(9, 0): 9})
    assert _addresses(by_type, _SAVING_KEY, {(9, 0): 52})
    assert not _addresses(by_type, (52, None, 52, 0), {(9, 0): 52})
    # A key addressed by type against a control addressed by index.
    assert _addresses(by_index, (None, 9, 51, 0))
    assert _addresses(by_index, (None, 9, 51, 0), {(9, 0): 52})
    assert not _addresses(by_index, (None, 9, 51, 0), {(9, 0): 9})
    # Both by type: the type and the occurrence tell.
    assert _addresses(by_type, (None, 9, 51, 0))
    assert not _addresses(by_type, (None, 9, 51, 1))


class _Programmer:
    def __init__(self, types: dict[int, int]) -> None:
        self.types = types
        self.located: list[tuple[int, int]] = []

    async def locate_object(self, object_type: int, occurrence: int = 0) -> int:
        from xknxeditor.download.errors import LoadStateError

        self.located.append((object_type, occurrence))
        found = [index for index, kind in self.types.items() if kind == object_type]
        if occurrence >= len(found):
            raise LoadStateError(f"no object of type {object_type}")
        return found[occurrence]


async def test_the_objects_the_procedure_addresses_by_type_are_located() -> None:
    choose = (
        '<choose ParamRefId="'
        + _ENABLE
        + '"><when test="1"><LdCtrlWriteProp ObjType="2" PropId="51" Count="0"'
        ' Verify="false" InlineData="00" /></when></choose>'
    )
    application = _application(
        _TABLE_WRITE
        + choose
        + '<LdCtrlWriteProp ObjType="3" Occurrence="1" PropId="51" Count="0"'
        ' Verify="false" InlineData="00" />'
        + '<LdCtrlWriteProp ObjIdx="4" PropId="51" Count="0" Verify="false"'
        ' InlineData="00" />'
    )
    programmer = _Programmer({0: 0, 1: 1, 2: 2, 3: 3, 9: 9})
    indices = await read_object_indices(cast(Any, programmer), application)
    # The second object of type 3 is not there; the control by index needs no locating.
    assert indices == {(2, 0): 2, (9, 0): 9}
    assert sorted(programmer.located) == [(2, 0), (3, 1), (9, 0)]


async def test_no_object_is_located_without_a_control_by_type() -> None:
    programmer = _Programmer({})
    application = cast(
        Any, SimpleNamespace(load_procedures=None, program=SimpleNamespace())
    )
    assert await read_object_indices(cast(Any, programmer), application) == {}
    assert programmer.located == []
