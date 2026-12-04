"""Reading a device back: an application whose shown settings a calculation copies into hidden
references of the same parameters (the ones its conditions test) keeps a hidden copy at the
value set before when another mode hides the shown one, and shows a group object the device
links by it. The calculation has further shown settings the device keeps no copy of, but only
the hidden copy's own shown reference decides it: while that is hidden, the search tries the
copy's values."""

from __future__ import annotations

import pytest

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.parameters import (
    RecoveryEffort,
    _kept_values_to_try,  # pyright: ignore[reportPrivateUsage]
    recover_parameters,
)
from xknxeditor.recover.recover import seed_dynamic_ui

_APP = "M-00FA_A-00F5-01-0000"
_SEGMENT = f"{_APP}_AS-0000"
_MODE = f"{_APP}_P-1_R-1"
_STATUS = f"{_APP}_P-2_R-2"
_STATUS_COPY = f"{_APP}_P-2_R-3"
_NAME = f"{_APP}_P-3_R-4"
_NAME_COPY = f"{_APP}_P-3_R-5"

_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="245" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Kept hidden copy"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="1"><Data>AA==</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-OnOff" Name="OnOff">
            <TypeRestriction Base="Value" SizeInBit="8">
              <Enumeration Text="Off" Value="0" Id="{_APP}_PT-OnOff_EN-0" />
              <Enumeration Text="On" Value="1" Id="{_APP}_PT-OnOff_EN-1" />
            </TypeRestriction>
          </ParameterType>
        </ParameterTypes>
        <Parameters>
          <Parameter Id="{_APP}_P-1" Name="Mode" ParameterType="{_APP}_PT-OnOff" Text="Output" Value="0">
            <Memory CodeSegment="{_SEGMENT}" Offset="0" BitOffset="0" />
          </Parameter>
          <Parameter Id="{_APP}_P-2" Name="Status" ParameterType="{_APP}_PT-OnOff" Text="Extended status" Value="0" />
          <Parameter Id="{_APP}_P-3" Name="Extended" ParameterType="{_APP}_PT-OnOff" Text="Extended settings" Value="0" />
        </Parameters>
        <ParameterRefs>
          <ParameterRef Id="{_MODE}" RefId="{_APP}_P-1" />
          <ParameterRef Id="{_STATUS}" RefId="{_APP}_P-2" Access="ReadWrite" />
          <ParameterRef Id="{_STATUS_COPY}" RefId="{_APP}_P-2" Access="None" />
          <ParameterRef Id="{_NAME}" RefId="{_APP}_P-3" Access="ReadWrite" />
          <ParameterRef Id="{_NAME_COPY}" RefId="{_APP}_P-3" Access="None" />
        </ParameterRefs>
        <ParameterCalculations>
          <ParameterCalculation Id="{_APP}_PC-1" Name="Copies" Language="JavaScript">
            <RLTransformation>status = statusCopy; extended = extendedCopy;</RLTransformation>
            <LRTransformation>statusCopy = status; extendedCopy = extended;</LRTransformation>
            <LParameters>
              <ParameterRefRef RefId="{_STATUS}" AliasName="status" />
              <ParameterRefRef RefId="{_NAME}" AliasName="extended" />
            </LParameters>
            <RParameters>
              <ParameterRefRef RefId="{_STATUS_COPY}" AliasName="statusCopy" />
              <ParameterRefRef RefId="{_NAME_COPY}" AliasName="extendedCopy" />
            </RParameters>
          </ParameterCalculation>
        </ParameterCalculations>
        <ComObjectTable>
          <ComObject Id="{_APP}_O-1" Name="Status" Text="Status" Number="1" FunctionText=""
              ObjectSize="1 Bit" ReadFlag="Enabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
              TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" DatapointType="DPST-1-1" />
        </ComObjectTable>
        <ComObjectRefs>
          <ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" />
        </ComObjectRefs>
      </Static>
      <Dynamic>
        <ChannelIndependentBlock>
          <ParameterBlock Id="{_APP}_PB-1" Text="General">
            <ParameterRefRef RefId="{_MODE}" />
            <ParameterRefRef RefId="{_NAME}" />
            <choose ParamRefId="{_MODE}">
              <when test="0"><ParameterRefRef RefId="{_STATUS}" /></when>
            </choose>
            <ParameterRefRef RefId="{_STATUS_COPY}" />
            <ParameterRefRef RefId="{_NAME_COPY}" />
            <choose ParamRefId="{_STATUS_COPY}">
              <when test="1"><ComObjectRefRef RefId="{_APP}_O-1_R-1" /></when>
            </choose>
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


@pytest.mark.parametrize("effort", list(RecoveryEffort))
def test_the_hidden_copy_is_found_from_the_linked_object(
    application: Application, effort: RecoveryEffort
) -> None:
    # The extended status switched on shows the object; the other mode then hides the switch,
    # its hidden copy keeps the value and the object stays.
    ui = application.dynamic_ui()
    assert ui is not None
    ui.set_parameter_ref(_STATUS, "1")
    assert ui.get_value(_STATUS_COPY) == "1"
    ui.set_parameter_ref(_MODE, "1")
    assert ui.get_value(_STATUS_COPY) == "1"
    memory = ui.encode_to_memory()

    result = recover_parameters(
        application,
        memory,
        linked_objects={1},
        object_sizes={1: "1 Bit"},
        effort=effort,
    )

    assert result.values.get(_MODE) == "1"
    assert result.values.get(_STATUS_COPY) == "1"
    assert result.complete


def test_the_copy_is_tried_only_while_its_own_shown_reference_is_hidden(
    application: Application,
) -> None:
    hidden = seed_dynamic_ui(application, {_MODE: "1"}, None)
    assert hidden is not None
    # The other shown setting of the calculation does not decide the copy.
    assert _kept_values_to_try(hidden, _STATUS_COPY, {_NAME}) == ["1"]

    shown = seed_dynamic_ui(application, {_MODE: "0"}, None)
    assert shown is not None
    # The switch itself is shown: its values are tried, which compute the copy.
    assert _kept_values_to_try(shown, _STATUS_COPY, {_STATUS, _NAME}) == []


def test_hidden_references_of_a_shared_condition_are_no_copies() -> None:
    # Both references hidden (a condition parameter many hidden references share, computed
    # from each other): neither is a setting the user edits, so the other shown setting the
    # device keeps no copy of decides, as for any calculated setting.
    xml = _XML.replace(
        f'<ParameterRef Id="{_STATUS}" RefId="{_APP}_P-2" Access="ReadWrite" />',
        f'<ParameterRef Id="{_STATUS}" RefId="{_APP}_P-2" Access="None" />',
    )
    application = parse_application_xml(xml.encode(), "M-00FA")[0]
    hidden = seed_dynamic_ui(application, {_MODE: "1"}, None)
    assert hidden is not None
    assert _kept_values_to_try(hidden, _STATUS_COPY, {_NAME}) == []
