"""Reading a device back: a shown union member of a module definition that a hidden member of the
same union, written after it, writes over in full keeps no copy of its value in the device, as
one of the application does. Each module instance has its own: the linked group object a value
of the shown member makes in one instance tells that instance's value."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import RecoveryEffort, recover_parameters

_APP = "M-00FA_A-00F3-01-0000"
_MD = f"{_APP}_MD-1"
_SEGMENT = f"{_APP}_AS-0000"
_STATUS = f"{_MD}_UP-1_R-1"
_SHADOW = f"{_MD}_UP-2_R-2"
_FIRST = f"{_MD}_M-1_MI-1"
_SECOND = f"{_MD}_M-2_MI-1"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="243" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Written over in a module"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="4"><Data>AAAAAA==</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-B" Name="B">
            <TypeRestriction Base="Value" SizeInBit="8">
              <Enumeration Text="Off" Value="0" Id="{_APP}_PT-B_EN-0" />
              <Enumeration Text="On" Value="1" Id="{_APP}_PT-B_EN-1" />
            </TypeRestriction>
          </ParameterType>
        </ParameterTypes>
      </Static>
      <ModuleDefs>
        <ModuleDef Id="{_MD}" Name="Heating">
          <Arguments>
            <Argument Id="{_MD}_A-1" Name="Offset" />
            <Argument Id="{_MD}_A-2" Name="ObjectBase" />
          </Arguments>
          <Static>
            <Parameters>
              <Union SizeInBit="16">
                <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" BaseOffset="{_MD}_A-1" />
                <Parameter Id="{_MD}_UP-3" Name="Switch" ParameterType="{_APP}_PT-B" Text="Switch" Value="0" Offset="0" BitOffset="0" />
                <Parameter Id="{_MD}_UP-1" Name="Status" ParameterType="{_APP}_PT-B" Text="Status" Value="0" Offset="1" BitOffset="0" />
                <Parameter Id="{_MD}_UP-2" Name="Shadow" ParameterType="{_APP}_PT-B" Text="Status" Access="None" Value="0" Offset="1" BitOffset="0" />
              </Union>
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{_MD}_UP-3_R-3" RefId="{_MD}_UP-3" />
              <ParameterRef Id="{_STATUS}" RefId="{_MD}_UP-1" />
              <ParameterRef Id="{_SHADOW}" RefId="{_MD}_UP-2" />
            </ParameterRefs>
            <ComObjects>
              <ComObject Id="{_MD}_O-1" Name="Status" Text="Status" Number="1" FunctionText=""
                  ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
                  TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"
                  BaseNumber="{_MD}_A-2" />
              <ComObject Id="{_MD}_O-2" Name="Value" Text="Value" Number="2" FunctionText=""
                  ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
                  TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"
                  BaseNumber="{_MD}_A-2" />
            </ComObjects>
            <ComObjectRefs>
              <ComObjectRef Id="{_MD}_O-1_R-1" RefId="{_MD}_O-1" />
              <ComObjectRef Id="{_MD}_O-2_R-2" RefId="{_MD}_O-2" />
            </ComObjectRefs>
          </Static>
          <Dynamic>
            <ParameterBlock Id="{_MD}_PB-1" Text="Heating">
              <ParameterRefRef RefId="{_MD}_UP-3_R-3" />
              <ParameterRefRef RefId="{_STATUS}" />
              <choose ParamRefId="{_STATUS}">
                <when default="true" />
                <when test="1"><ComObjectRefRef RefId="{_MD}_O-1_R-1" /></when>
              </choose>
              <ParameterRefRef RefId="{_SHADOW}" />
              <choose ParamRefId="{_SHADOW}">
                <when default="true" />
                <when test="1"><ComObjectRefRef RefId="{_MD}_O-2_R-2" /></when>
              </choose>
            </ParameterBlock>
          </Dynamic>
        </ModuleDef>
      </ModuleDefs>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General">
            <Module Id="{_MD}_M-1" RefId="{_MD}" Name="First">
              <NumericArg RefId="{_MD}_A-1" Value="0" />
              <NumericArg RefId="{_MD}_A-2" Value="10" />
            </Module>
            <Module Id="{_MD}_M-2" RefId="{_MD}" Name="Second">
              <NumericArg RefId="{_MD}_A-1" Value="2" />
              <NumericArg RefId="{_MD}_A-2" Value="20" />
            </Module>
          </ParameterBlock>
        </ChannelIndependentBlock>
      </Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


def _status(instance: str) -> str:
    return instance + _STATUS[len(_MD) :]


def _shadow(instance: str) -> str:
    return instance + _SHADOW[len(_MD) :]


def test_the_later_members_are_those_of_the_same_instance(
    application: Application,
) -> None:
    ui = application.dynamic_ui()
    assert ui is not None
    ui.ui()

    assert ui.later_union_members(_STATUS) == {_SHADOW}
    assert ui.later_union_members(_status(_SECOND)) == {_shadow(_SECOND)}
    assert ui.union_member_covered(_status(_SECOND), {_shadow(_SECOND)})
    # The member of another instance writes other bytes.
    assert not ui.union_member_covered(_status(_SECOND), {_shadow(_FIRST)})
    assert ui.later_union_members(f"{_SECOND}_UP-3_R-3") == frozenset()


def test_the_value_the_linked_object_shows_is_found(application: Application) -> None:
    ui = application.dynamic_ui()
    assert ui is not None
    ui.set_parameter_ref(_status(_SECOND), "1")
    memory = ui.encode_to_memory()
    # "Shadow" wrote over "Status": the device holds nothing of it.
    assert memory[_SEGMENT] == bytes(4)

    result = recover_parameters(
        application,
        memory,
        linked_objects={21},
        object_sizes={21: "1 Bit"},
        effort=RecoveryEffort.FAST,
    )

    assert result.values.get(_status(_SECOND)) == "1"
    assert result.values.get(_status(_FIRST), "0") == "0"
    assert result.complete


def test_without_a_linked_object_the_status_stays_off(
    application: Application,
) -> None:
    ui = application.dynamic_ui()
    assert ui is not None

    result = recover_parameters(
        application, ui.encode_to_memory(), linked_objects=set()
    )

    assert result.values.get(_status(_FIRST), "0") == "0"
    assert result.values.get(_status(_SECOND), "0") == "0"
    assert result.complete
