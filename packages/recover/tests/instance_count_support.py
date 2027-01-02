"""An application whose numbers of tiles and messages the device keeps no copy of, and whose
number of pages it does.

The segment: byte 0 holds "Mode", byte 1 "Number of pages", 2 to 5 a byte for each page, from 8 on
four bytes for each of up to six tiles, from 32 on two bytes for each of up to four messages.
No setting is stored from byte 40 on, nor in 6 and 7."""

from __future__ import annotations

from collections.abc import Mapping

from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.recover.recover import seed_dynamic_ui

APP = "M-00FA_A-00F9-01-0000"
SEGMENT = f"{APP}_RS-04-00000"
MODE = f"{APP}_P-1_R-1"
PAGES = f"{APP}_P-2_R-2"
TILES = f"{APP}_P-3_R-3"
MESSAGES = f"{APP}_P-4_R-4"
SIZE = 48
PAGE_BYTES = 2
TILE_BYTES = 8
MESSAGE_BYTES = 32

_NAMES = {1: "Page", 2: "Tile", 3: "Message"}


def member(definition: int, instance: int, parameter: int) -> str:
    """The reference of a setting of the module instance ``instance`` (from 1 on)."""
    return f"{APP}_MD-{definition}_M-{definition}_MI-{instance}_P-{parameter}_R-{parameter}"


def _number(name: str, low: int, high: int) -> str:
    return (
        f'<ParameterType Id="{APP}_PT-{name}" Name="{name}"><TypeNumber SizeInBit="8"'
        f' Type="unsignedInt" minInclusive="{low}" maxInclusive="{high}" /></ParameterType>'
    )


def _setting(
    scope: str, number: int, text: str, kind: str, value: int, offset: int | None
) -> str:
    base = f' BaseOffset="{scope}_A-1"' if "_MD-" in scope else ""
    memory = (
        ""
        if offset is None
        else f'<Memory CodeSegment="{SEGMENT}" Offset="{offset}" BitOffset="0"{base} />'
    )
    return (
        f'<Parameter Id="{scope}_P-{number}" Name="{text}" Text="{text}"'
        f' ParameterType="{APP}_PT-{kind}" Value="{value}">{memory}</Parameter>'
    )


def _refs(scope: str, count: int) -> str:
    return "".join(
        f'<ParameterRef Id="{scope}_P-{n}_R-{n}" RefId="{scope}_P-{n}" />'
        for n in range(1, count + 1)
    )


def _definition(number: int, settings: list[tuple[str, str, int]]) -> str:
    scope = f"{APP}_MD-{number}"
    parameters = "".join(
        _setting(scope, n, text, kind, value, n - 1)
        for n, (text, kind, value) in enumerate(settings, 1)
    )
    shown = "".join(
        f'<ParameterRefRef RefId="{scope}_P-{n}_R-{n}" />'
        for n in range(1, len(settings) + 1)
    )
    return f"""
      <ModuleDef Id="{scope}" Name="{_NAMES[number]}">
        <Arguments><Argument Id="{scope}_A-1" Name="Offset" Allocates="{len(settings)}" /></Arguments>
        <Static><Parameters>{parameters}</Parameters>
          <ParameterRefs>{_refs(scope, len(settings))}</ParameterRefs></Static>
        <Dynamic><ParameterBlock Id="{scope}_PB-1" Text="{_NAMES[number]}">{shown}</ParameterBlock></Dynamic>
      </ModuleDef>"""


def module(definition: int, number: int, allocator: int | None = None) -> str:
    return (
        f'<Module Id="{APP}_MD-{definition}_M-{number}" RefId="{APP}_MD-{definition}">'
        f'<NumericArg RefId="{APP}_MD-{definition}_A-1"'
        f' AllocatorRefId="{APP}_L-{allocator or definition}" /></Module>'
    )


def repeat(definition: int, count: str, allocator: int | None = None) -> str:
    return (
        f'<Repeat Id="{APP}_X-{definition}" Name="R{definition}" ParameterRefId="{count}">'
        f"{module(definition, definition, allocator)}</Repeat>"
    )


def xml(
    *,
    fill: int = 0,
    tiles: str | None = None,
    messages: str | None = None,
    counts: tuple[int, int] = (6, 4),
    level: int = 50,
    function: int = 1,
) -> str:
    """The application, its segment filled with ``fill``. ``tiles`` and ``messages`` stand in
    place of their repeats, ``counts`` are the highest numbers of both, ``level`` and
    ``function`` the defaults of two settings of a tile."""
    shown = "".join(
        f'<ParameterRefRef RefId="{ref}" />' for ref in (MODE, PAGES, TILES, MESSAGES)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{APP}" ApplicationNumber="249" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Numbers of instances"
        LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><RelativeSegment Id="{SEGMENT}" Name="Parameters" Offset="0" Size="{SIZE}" LoadStateMachine="4" /></Code>
        <ParameterTypes>{_number("Mode", 0, 3)}{_number("Pages", 1, 4)}{_number("Tiles", 1, counts[0])}{_number("Messages", 1, counts[1])}{_number("Function", 0, 3)}{_number("Level", 0, 100)}{_number("Byte", 0, 255)}</ParameterTypes>
        <Parameters>
          {_setting(APP, 1, "Mode", "Mode", 0, 0)}
          {_setting(APP, 2, "Number of pages", "Pages", 1, 1)}
          {_setting(APP, 3, "Number of tiles", "Tiles", 1, None)}
          {_setting(APP, 4, "Number of messages", "Messages", 1, None)}
        </Parameters>
        <ParameterRefs>{_refs(APP, 4)}</ParameterRefs>
        <Allocators>
          <Allocator Id="{APP}_L-1" Name="Pages" Start="{PAGE_BYTES}" maxInclusive="5" />
          <Allocator Id="{APP}_L-2" Name="Tiles" Start="{TILE_BYTES}" maxInclusive="31" />
          <Allocator Id="{APP}_L-3" Name="Messages" Start="{MESSAGE_BYTES}" maxInclusive="39" />
        </Allocators>
        <LoadProcedures><LoadProcedure>
          <LdCtrlConnect /><LdCtrlUnload LsmIdx="4" /><LdCtrlLoad LsmIdx="4" />
          <LdCtrlRelSegment AppliesTo="full" LsmIdx="4" Size="{SIZE}" Mode="1" Fill="{fill}" />
          <LdCtrlRelSegment AppliesTo="par" LsmIdx="4" Size="{SIZE}" Mode="0" Fill="{fill}" />
          <LdCtrlWriteRelMem ObjIdx="4" Offset="0" Size="{SIZE}" Verify="true" />
          <LdCtrlLoadCompleted LsmIdx="4" /><LdCtrlRestart />
        </LoadProcedure></LoadProcedures>
      </Static>
      <ModuleDefs>
        {_definition(1, [("Page type", "Mode", 1)])}
        {_definition(2, [("Function", "Function", function), ("Level", "Level", level), ("Scene", "Byte", 0), ("Color", "Byte", 0)])}
        {_definition(3, [("Code", "Byte", 0), ("Priority", "Mode", 0)])}
      </ModuleDefs>
      <Dynamic><ChannelIndependentBlock>
        <ParameterBlock Id="{APP}_PB-1" Text="General">{shown}</ParameterBlock>
        {repeat(1, PAGES)}
        {repeat(2, TILES) if tiles is None else tiles}
        {repeat(3, MESSAGES) if messages is None else messages}
      </ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>
"""


def application(text: str) -> Application:
    return parse_application_xml(text.encode(), "M-00FA")[0]


def image(application: Application, values: Mapping[str, str], fill: int = 0) -> bytes:
    """What the device holds after a full download of ``values``."""
    ui = seed_dynamic_ui(application, values)
    assert ui is not None
    ui.ui()
    own = ui.encode_to_memory()[SEGMENT]
    mask = ui.written_bit_mask()[SEGMENT]
    return bytes(
        value if offset < len(mask) and mask[offset] else fill
        for offset, value in enumerate(own)
    )
