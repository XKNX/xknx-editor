"""An application whose parameters switch others on: channels by their number, a page by its group
object, and settings one after another. Some take each other back."""

from __future__ import annotations

from typing import Any

APP = "M-00FA_A-0001-01-0000"
_FLAGS = (
    'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" '
    'TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
)
CHANNELS = 12
CHAIN = 4


def ref(number: int) -> str:
    return f"{APP}_P-{number}_R-{number}"


COUNT = ref(1)
# Each switches the next one on; the last has nothing after it.
STEPS = [ref(10 + n) for n in range(CHAIN)]
# Each is shown only while the other is 0.
RIVALS = (ref(20), ref(21))
# The setting on the page counts as shown once the group object beside it is stored.
PAGE, ON_PAGE = ref(30), ref(31)
# Each gives its value to the other.
TWINS = (ref(40), ref(41))
# Each sets the other to 9, and the first counts how often it was set.
FIRST, SECOND, COUNTER = ref(50), ref(51), ref(52)


def function(channel: int) -> str:
    return f"{APP}_MD-1_M-{channel}_MI-1_P-1_R-1"


def detail(channel: int) -> str:
    """Shown while the function of the channel is not 0."""
    return f"{APP}_MD-1_M-{channel}_MI-1_P-2_R-2"


def switching_app() -> Any:
    from xknxeditor.prod.application import parse_application_xml

    md = f"{APP}_MD-1"
    zero = (*(10 + n for n in range(CHAIN)), 20, 21, 30, 31, 40, 41, 50, 51, 52)
    numbers = {1: "1", **dict.fromkeys(zero, "0")}
    parameters = "".join(
        f'<Parameter Id="{APP}_P-{n}" Name="P{n}" Text="P{n}" Value="{value}" '
        f'ParameterType="{APP}_PT-Num"/>'
        for n, value in numbers.items()
    )
    refs = "".join(
        f'<ParameterRef Id="{ref(n)}" RefId="{APP}_P-{n}"/>' for n in numbers
    )

    def shown(ref_id: str) -> str:
        return f'<ParameterRefRef RefId="{ref_id}"/>'

    chain = ""
    for step in reversed(STEPS):
        chain = (
            f'{shown(step)}<choose ParamRefId="{step}"><when test="1">{chain}'
            "</when></choose>"
            if chain
            else shown(step)
        )
    first, second = RIVALS
    rivals = "".join(
        f'<choose ParamRefId="{other}"><when test="0">{shown(own)}</when></choose>'
        for own, other in ((first, second), (second, first))
    )
    plain = "".join(shown(r) for r in (PAGE, *TWINS, FIRST, SECOND, COUNTER))

    def calculation(number: int, function: str, source: str, *targets: str) -> str:
        outputs = "".join(
            f'<ParameterRefRef RefId="{target}" AliasName="{alias}"/>'
            for target, alias in zip(targets, "bc", strict=False)
        )
        return (
            f'<ParameterCalculation Id="{APP}_PC-{number}" Name="PC-{number}" '
            f'Language="JavaScript" LRTransformationFunc="{function}" '
            f'RLTransformationFunc="nothing"><LParameters><ParameterRefRef '
            f'RefId="{source}" AliasName="a"/></LParameters><RParameters>{outputs}'
            "</RParameters></ParameterCalculation>"
        )

    calculations = "".join(
        [
            calculation(1, "same", TWINS[0], TWINS[1]),
            calculation(2, "same", TWINS[1], TWINS[0]),
            calculation(3, "count", FIRST, SECOND, COUNTER),
            calculation(4, "nine", SECOND, FIRST),
        ]
    )
    modules = "".join(
        f'<choose ParamRefId="{COUNT}"><when test="&gt;={n}">'
        f'<Module Id="{md}_M-{n}" RefId="{md}"><NumericArg RefId="{md}_A-1" '
        f'Value="{n}"/></Module></when></choose>'
        for n in range(1, CHANNELS + 1)
    )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1"><ManufacturerData>
<Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{APP}" Name="Switching" ApplicationNumber="1" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" LoadProcedureStyle="MergedProcedure"
    PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
    MinEtsVersion="5.0">
  <Static>
    <Code/>
    <ParameterTypes><ParameterType Id="{APP}_PT-Num" Name="Num">
      <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100"/>
    </ParameterType></ParameterTypes>
    <Parameters>{parameters}</Parameters>
    <ParameterRefs>{refs}</ParameterRefs>
    <ParameterCalculations>{calculations}</ParameterCalculations>
    <ComObjectTable><ComObject Id="{APP}_O-500" Name="Page" Text="Page" Number="500"
      FunctionText="Switch" ObjectSize="1 Bit" {_FLAGS}/></ComObjectTable>
    <ComObjectRefs><ComObjectRef Id="{APP}_O-500_R-500" RefId="{APP}_O-500"/></ComObjectRefs>
    <Script>
function same(input, output) {{ output.b = input.a; }}
function count(input, output) {{ output.b = 9; output.c = output.c + 1; }}
function nine(input, output) {{ output.b = 9; }}
function nothing(input, output) {{}}
    </Script>
  </Static>
  <ModuleDefs><ModuleDef Id="{md}" Name="Channel">
    <Arguments><Argument Id="{md}_A-1" Name="NO"/></Arguments>
    <Static>
      <Parameters>
        <Parameter Id="{md}_P-1" Name="Function" Text="Function" Value="0" ParameterType="{APP}_PT-Num"/>
        <Parameter Id="{md}_P-2" Name="Detail" Text="Detail" Value="0" ParameterType="{APP}_PT-Num"/>
      </Parameters>
      <ParameterRefs>
        <ParameterRef Id="{md}_P-1_R-1" RefId="{md}_P-1"/>
        <ParameterRef Id="{md}_P-2_R-2" RefId="{md}_P-2"/>
      </ParameterRefs>
      <ComObjects><ComObject Id="{md}_O-0-1" Name="Object" Text="Object" Number="0"
        BaseNumber="{md}_A-1" FunctionText="Switch" ObjectSize="1 Bit"
        {_FLAGS}/></ComObjects>
      <ComObjectRefs><ComObjectRef Id="{md}_O-0-1_R-1" RefId="{md}_O-0-1"/></ComObjectRefs>
    </Static>
    <Dynamic><Channel Id="{md}_CH-1" Name="Channel" Number="1" Text="Channel">
      <ParameterBlock Id="{md}_PB-1" Text="Channel">{shown(f"{md}_P-1_R-1")}
        <choose ParamRefId="{md}_P-1_R-1"><when test="!=0">{shown(f"{md}_P-2_R-2")}</when></choose>
      </ParameterBlock>
      <ComObjectRefRef RefId="{md}_O-0-1_R-1"/>
    </Channel></Dynamic>
  </ModuleDef></ModuleDefs>
  <Dynamic><ChannelIndependentBlock>
    <ParameterBlock Id="{APP}_PB-1" Text="General">{shown(COUNT)}{plain}{chain}{rivals}</ParameterBlock>
    <choose ParamRefId="{PAGE}"><when test="1">
      <ParameterBlock Id="{APP}_PB-2" Text="Page">{shown(ON_PAGE)}
        <ComObjectRefRef RefId="{APP}_O-500_R-500"/></ParameterBlock>
    </when></choose>
    {modules}
  </ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]
