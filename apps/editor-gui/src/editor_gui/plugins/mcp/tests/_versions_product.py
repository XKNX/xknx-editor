"""A product whose hardware has several application programs, for the random edits: three versions
of a KNX Secure switch, each of which replaces the ones before, and another application without
KNX Secure. They differ in what an application update has to carry over: defaults, the values a
parameter allows, the size of a group object, the modules, and how many group keys fit."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

_MID = "M-00FA"
_HARDWARE = f"{_MID}_H-1-1"
PRODUCT = f"{_HARDWARE}_P-1"
# What the parameters of the application are set to, by their number: some values only one of the
# versions allows, and some none.
VALUES = {
    1: ("0", "1", "2", "3", "9"),
    2: ("0", "1", "2"),
    3: ("", "Hall", "Küche"),
    4: ("0", "1", "2"),
    5: ("0", "1"),
}
# The parameters of a module instance, by the instance and the number.
MODULE_VALUES = {(1, 1): ("0", "1"), (2, 1): ("0", "1")}

_NS = 'xmlns="http://knx.org/xml/project/20"'
_FLAGS = (
    'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"'
    ' TransmitFlag="Enabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
)


@dataclass(frozen=True)
class _Program:
    number: int
    version: int
    replaces: str = ""
    # How many group keys fit; None without KNX Secure.
    keys: int | None = None
    # The default and the highest value of "Channels", which shows the second group object
    # (from 1) and the modules (from 2 and 3).
    channels: tuple[int, int] = (1, 3)
    # Whether "Mode" has the value 2.
    timed: bool = True
    # The size of the second group object.
    size: str = "1 Byte"
    # The default of the switch the calculation writes.
    active: int = 0

    @property
    def application(self) -> str:
        return f"{_MID}_A-{self.number:04X}-{self.version:02X}-0000"

    @property
    def id(self) -> str:
        return f"{_HARDWARE}_HP-{self.number:04X}-{self.version:02X}-0000"


_ALL = (
    _Program(1, 1, keys=4),
    _Program(1, 2, "1", keys=2, channels=(2, 3), active=1),
    _Program(1, 3, "1 2", keys=1, channels=(3, 3), timed=False, size="2 Bytes"),
    _Program(2, 1, channels=(0, 2)),
)
PROGRAMS = tuple(program.id for program in _ALL)
FIRST_APPLICATION = _ALL[0].application


def _manufacturer(content: str) -> str:
    return (
        f'<KNX {_NS} CreatedBy="test" ToolVersion="1"><ManufacturerData>'
        f'<Manufacturer RefId="{_MID}">{content}</Manufacturer></ManufacturerData></KNX>'
    )


def _object(scope: str, n: int, size: str, number: str) -> str:
    return (
        f'<ComObject Id="{scope}_O-{n}" Name="Object {n}" Text="Object {n}" {number}'
        f' FunctionText="Value" ObjectSize="{size}" {_FLAGS} />'
    )


def _application(program: _Program) -> str:
    app = program.application
    md = f"{app}_MD-1"
    default, most = program.channels
    secure = (
        ""
        if program.keys is None
        else ' IsSecureEnabled="true" MaxSecurityIndividualAddressEntries="8"'
        f' MaxSecurityGroupKeyTableEntries="{program.keys}"'
        ' MaxSecurityP2PKeyTableEntries="4"'
    )
    replaces = f' ReplacesVersions="{program.replaces}"' if program.replaces else ""
    parameters = "".join(
        f'<Parameter Id="{app}_P-{n}" Name="{name}" ParameterType="{app}_PT-{kind}"'
        f' Text="{name}" Value="{value}" />'
        for n, name, kind, value in (
            (1, "Channels", "Channels", default),
            (2, "Mode", "Mode", 0),
            (3, "Label", "Label", ""),
            (4, "Input", "Mode", 0),
            (5, "Active", "Switch", program.active),
        )
    )
    timed = f'<Enumeration Text="Timed" Value="2" Id="{app}_PT-Mode_EN-2" />'
    modules = "".join(
        f'<choose ParamRefId="{app}_P-1_R-1"><when test="&gt;{n}">'
        f'<Module Id="{md}_M-{n}" RefId="{md}" Name="Channel {n}">'
        f'<NumericArg RefId="{md}_A-1" Value="{10 * n}" /></Module></when></choose>'
        for n in (1, 2)
    )
    return _manufacturer(
        f"""<ApplicationPrograms>
<ApplicationProgram Id="{app}" ApplicationNumber="{program.number}"
    ApplicationVersion="{program.version}"{replaces}{secure} ProgramType="ApplicationProgram"
    MaskVersion="MV-07B0" Name="Switch {program.number}" LoadProcedureStyle="MergedProcedure"
    PeiType="0" DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"
    MinEtsVersion="5.0">
<Static><Code />
<ParameterTypes>
<ParameterType Id="{app}_PT-Channels" Name="Channels"><TypeNumber SizeInBit="8"
    Type="unsignedInt" minInclusive="0" maxInclusive="{most}" /></ParameterType>
<ParameterType Id="{app}_PT-Mode" Name="Mode"><TypeRestriction Base="Value" SizeInBit="8">
<Enumeration Text="Off" Value="0" Id="{app}_PT-Mode_EN-0" />
<Enumeration Text="On" Value="1" Id="{app}_PT-Mode_EN-1" />{timed if program.timed else ""}
</TypeRestriction></ParameterType>
<ParameterType Id="{app}_PT-Label" Name="Label"><TypeText SizeInBit="80" /></ParameterType>
<ParameterType Id="{app}_PT-Switch" Name="Switch"><TypeRestriction Base="Value" SizeInBit="8">
<Enumeration Text="Inactive" Value="0" Id="{app}_PT-Switch_EN-0" />
<Enumeration Text="Active" Value="1" Id="{app}_PT-Switch_EN-1" />
</TypeRestriction></ParameterType>
</ParameterTypes>
<Parameters>{parameters}</Parameters>
<ParameterRefs>
{"".join(f'<ParameterRef Id="{app}_P-{n}_R-{n}" RefId="{app}_P-{n}" />' for n in VALUES)}
</ParameterRefs>
<ComObjectTable>
{_object(app, 1, "1 Bit", 'Number="1"')}
{_object(app, 2, program.size, 'Number="2"')}
{_object(app, 3, "1 Bit", 'Number="3"')}
</ComObjectTable>
<ComObjectRefs>
{"".join(f'<ComObjectRef Id="{app}_O-{n}_R-{n}" RefId="{app}_O-{n}" />' for n in (1, 2, 3))}
</ComObjectRefs>
<ParameterCalculations>
<ParameterCalculation Id="{app}_PC-1" Name="Active" Language="JavaScript">
<LRTransformation>active = input == 0 ? 0 : 1;</LRTransformation>
<RLTransformation>input = active;</RLTransformation>
<LParameters><ParameterRefRef RefId="{app}_P-4_R-4" AliasName="input" /></LParameters>
<RParameters><ParameterRefRef RefId="{app}_P-5_R-5" AliasName="active" /></RParameters>
</ParameterCalculation>
</ParameterCalculations>
</Static>
<ModuleDefs><ModuleDef Id="{md}" Name="Channel">
<Arguments><Argument Id="{md}_A-1" Name="First" /></Arguments>
<Static>
<Parameters><Parameter Id="{md}_P-1" Name="Dim" ParameterType="{app}_PT-Switch" Text="Dim"
    Value="0" /></Parameters>
<ParameterRefs><ParameterRef Id="{md}_P-1_R-1" RefId="{md}_P-1" /></ParameterRefs>
<ComObjects>
{_object(md, 1, "1 Bit", f'Number="1" BaseNumber="{md}_A-1"')}
{_object(md, 2, "4 Bit", f'Number="2" BaseNumber="{md}_A-1"')}
</ComObjects>
<ComObjectRefs>
{"".join(f'<ComObjectRef Id="{md}_O-{n}_R-{n}" RefId="{md}_O-{n}" />' for n in (1, 2))}
</ComObjectRefs>
</Static>
<Dynamic><ParameterBlock Id="{md}_PB-1" Text="Channel">
<ParameterRefRef RefId="{md}_P-1_R-1" />
<ComObjectRefRef RefId="{md}_O-1_R-1" />
<choose ParamRefId="{md}_P-1_R-1"><when test="1">
<ComObjectRefRef RefId="{md}_O-2_R-2" />
</when></choose>
</ParameterBlock></Dynamic>
</ModuleDef></ModuleDefs>
<Dynamic><ChannelIndependentBlock>
<ParameterBlock Id="{app}_PB-1" Text="General">
{"".join(f'<ParameterRefRef RefId="{app}_P-{n}_R-{n}" />' for n in VALUES)}
<ComObjectRefRef RefId="{app}_O-1_R-1" />
<choose ParamRefId="{app}_P-1_R-1"><when test="&gt;0">
<ComObjectRefRef RefId="{app}_O-2_R-2" />
</when></choose>
<choose ParamRefId="{app}_P-5_R-5"><when test="1">
<ComObjectRefRef RefId="{app}_O-3_R-3" />
</when></choose>
</ParameterBlock>
{modules}
</ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms>"""
    )


def write_product(path: Path) -> Path:
    """The product as a ``.knxprod``."""
    links = "".join(
        f'<Hardware2Program Id="{program.id}" MediumTypes="MT-0">'
        f'<ApplicationProgramRef RefId="{program.application}" />'
        '<RegistrationInfo RegistrationStatus="Registered" /></Hardware2Program>'
        for program in _ALL
    )
    items = "".join(
        f'<CatalogItem Id="{program.id}_CI-1" Name="Switch" Number="{n}"'
        f' ProductRefId="{PRODUCT}" Hardware2ProgramRefId="{program.id}"'
        ' DefaultLanguage="en-US" />'
        for n, program in enumerate(_ALL)
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "knx_master.xml",
            f'<KNX {_NS}><MasterData Id="MD-1" Version="1" Signature="QUJD"><Manufacturers>'
            f'<Manufacturer Id="{_MID}" KnxManufacturerId="250" Name="Test"'
            ' DefaultLanguage="en-US" /></Manufacturers></MasterData></KNX>',
        )
        archive.writestr(
            f"{_MID}/Hardware.xml",
            _manufacturer(
                f'<Hardware><Hardware Id="{_HARDWARE}" Name="Switch" SerialNumber="1"'
                ' VersionNumber="1" BusCurrent="10" HasIndividualAddress="true"'
                f' HasApplicationProgram="true"><Products><Product Id="{PRODUCT}" Text="Switch"'
                ' OrderNumber="1" IsRailMounted="true" DefaultLanguage="en-US" /></Products>'
                f"<Hardware2Programs>{links}</Hardware2Programs></Hardware></Hardware>"
            ),
        )
        archive.writestr(
            f"{_MID}/Catalog.xml",
            _manufacturer(
                f'<Catalog><CatalogSection Id="{_MID}_CS-1" Name="Devices" Number="1"'
                f' DefaultLanguage="en-US">{items}</CatalogSection></Catalog>'
            ),
        )
        for program in _ALL:
            archive.writestr(f"{_MID}/{program.application}.xml", _application(program))
    return path
