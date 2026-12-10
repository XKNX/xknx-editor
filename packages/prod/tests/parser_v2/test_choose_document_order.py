"""Sibling whens with the same test keep their own place: the content of every when is shown
where it stands in the document, also when an earlier sibling has the same test and a when in
between matches the value too."""

from __future__ import annotations

from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameterBlock, UiSeparator, UiTab

APP = "M-00FA_A-0003-01-0000"
XML = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData>
    <Manufacturer RefId="M-00FA">
      <ApplicationPrograms>
        <ApplicationProgram Id="{APP}" ApplicationNumber="3" ApplicationVersion="1"
            ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Order"
            LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
            DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
          <Static>
            <ParameterTypes>
              <ParameterType Id="{APP}_PT-N" Name="N">
                <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />
              </ParameterType>
            </ParameterTypes>
            <Parameters>
              <Parameter Id="{APP}_P-1" Name="Operation" ParameterType="{APP}_PT-N" Text="Operation" Value="1" />
            </Parameters>
            <ParameterRefs>
              <ParameterRef Id="{APP}_P-1_R-1" RefId="{APP}_P-1" />
            </ParameterRefs>
          </Static>
          <Dynamic>
            <ChannelIndependentBlock>
              <ParameterBlock Id="{APP}_PB-1" Text="Logic">
                <ParameterRefRef RefId="{APP}_P-1_R-1" />
                <choose ParamRefId="{APP}_P-1_R-1">
                  <when test="1 2 4">
                    <ParameterSeparator Id="{APP}_PS-1" Text="first" />
                  </when>
                  <when test="4">
                    <ParameterSeparator Id="{APP}_PS-2" Text="only-four" />
                  </when>
                  <when test="!=0">
                    <ParameterSeparator Id="{APP}_PS-3" Text="trigger" />
                  </when>
                  <when test="1 2 4">
                    <ParameterSeparator Id="{APP}_PS-4" Text="forward" />
                  </when>
                  <when default="true">
                    <ParameterSeparator Id="{APP}_PS-5" Text="default" />
                  </when>
                </choose>
              </ParameterBlock>
            </ChannelIndependentBlock>
          </Dynamic>
        </ApplicationProgram>
      </ApplicationPrograms>
    </Manufacturer>
  </ManufacturerData>
</KNX>
""".encode()


def _texts(nodes: list[UiNode] | tuple[UiNode, ...]) -> list[str]:
    out: list[str] = []
    for node in nodes:
        if isinstance(node, UiSeparator) and node.text:
            out.append(node.text)
        elif isinstance(node, (UiTab, UiParameterBlock)):
            out += _texts(node.children)
    return out


def _ui() -> DynamicUI:
    return DynamicUI(parse_application_xml(XML, "M-00FA")[0].program)


def test_whens_with_the_same_test_keep_document_order() -> None:
    ui = _ui()
    assert _texts(ui.ui()) == ["first", "trigger", "forward"]
    ui.set_parameter_ref(f"{APP}_P-1_R-1", "4")
    assert _texts(ui.ui()) == ["first", "only-four", "trigger", "forward"]
    ui.set_parameter_ref(f"{APP}_P-1_R-1", "3")
    assert _texts(ui.ui()) == ["trigger"]
    ui.set_parameter_ref(f"{APP}_P-1_R-1", "0")
    assert _texts(ui.ui()) == ["default"]
