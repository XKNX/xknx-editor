"""Which settings share their place in memory with others the application can store there: a
device set up otherwise holds another one's value, with or without a Union in the product data."""

from __future__ import annotations

import pytest

from xknxeditor.namespaces.intermediate import ApplicationProgram
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

_APP = "M-00FA_A-00F9-01-0000"
_SEGMENT = f"{_APP}_AS-0"


def _parameter(
    prefix: str, number: int, offset: int, bit: int = 0, kind: str = "B", base: str = ""
) -> str:
    return (
        f'<Parameter Id="{prefix}_P-{number}" Name="P{number}" Text="P{number}" Value="0" '
        f'ParameterType="{_APP}_PT-{kind}"><Memory CodeSegment="{_SEGMENT}" '
        f'Offset="{offset}" BitOffset="{bit}"{base} /></Parameter>'
    )


def _refs(prefix: str, *numbers: int) -> str:
    return "".join(
        f'<ParameterRef Id="{prefix}_P-{n}_R-{n}" RefId="{prefix}_P-{n}" />'
        for n in numbers
    )


def _shown(prefix: str, *numbers: int) -> str:
    return "".join(f'<ParameterRefRef RefId="{prefix}_P-{n}_R-{n}" />' for n in numbers)


def _module(number: int, allocates: str = "") -> str:
    """A module with one parameter at the address of its argument."""
    md = f"{_APP}_MD-{number}"
    base = f' BaseOffset="{md}_A-1"'
    return (
        f'<ModuleDef Id="{md}" Name="M{number}"><Arguments>'
        f'<Argument Id="{md}_A-1" Name="Base"{allocates} /></Arguments><Static><Parameters>'
        f"{_parameter(md, 1, 0, base=base)}</Parameters><ParameterRefs>{_refs(md, 1)}"
        f'</ParameterRefs></Static><Dynamic><ParameterBlock Id="{md}_PB-1" Text="M">'
        f"{_shown(md, 1)}</ParameterBlock></Dynamic></ModuleDef>"
    )


def _place(number: int, place: int, argument: str) -> str:
    md = f"{_APP}_MD-{number}"
    return (
        f'<Module Id="{md}_M-{place}" RefId="{md}" Name="M">'
        f'<NumericArg RefId="{md}_A-1" {argument} /></Module>'
    )


def _program(
    parameters: str,
    refs: str,
    dynamic: str,
    modules: str = "",
    static: str = "",
) -> ApplicationProgram:
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_APP}" ApplicationNumber="249" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Shared places"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <Code><AbsoluteSegment Id="{_SEGMENT}" Address="0" Size="64"><Data>AA==</Data></AbsoluteSegment></Code>
        <ParameterTypes>
          <ParameterType Id="{_APP}_PT-B" Name="B"><TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" /></ParameterType>
          <ParameterType Id="{_APP}_PT-N" Name="N"><TypeNumber SizeInBit="4" Type="unsignedInt" minInclusive="0" maxInclusive="15" /></ParameterType>
          <ParameterType Id="{_APP}_PT-W" Name="W"><TypeNumber SizeInBit="16" Type="unsignedInt" minInclusive="0" maxInclusive="65535" /></ParameterType>
        </ParameterTypes>
        <Parameters>{parameters}</Parameters>
        <ParameterRefs>{refs}</ParameterRefs>
        {static}
      </Static>
      {f"<ModuleDefs>{modules}</ModuleDefs>" if modules else ""}
      <Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="General">
        {_shown(_APP, 1)}</ParameterBlock>{dynamic}</ChannelIndependentBlock></Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0].program


def _shared(
    parameters: str,
    refs: str,
    dynamic: str,
    modules: str = "",
    static: str = "",
) -> dict[str, bool]:
    """Whether each setting in use shares its place, by its param-ref without the program."""
    program = _program(parameters, refs, dynamic, modules, static)
    written = DynamicUI(program).written_fields()
    return {
        field.ref_ids[0].removeprefix(f"{_APP}_"): written.shares_memory(field)
        for field in written.fields
    }


def _choose(*whens: str) -> str:
    """Each of ``whens`` for another value of parameter 1."""
    return (
        f'<choose ParamRefId="{_APP}_P-1_R-1">'
        + "".join(f'<when test="{n}">{when}</when>' for n, when in enumerate(whens))
        + "</choose>"
    )


def _page(*numbers: int) -> str:
    return (
        f'<ParameterBlock Id="{_APP}_PB-{numbers[0]}" Text="Page">'
        f"{_shown(_APP, *numbers)}</ParameterBlock>"
    )


def test_parameters_over_each_other_without_a_union() -> None:
    shared = _shared(
        _parameter(_APP, 1, 0)
        + _parameter(_APP, 2, 1)
        + _parameter(_APP, 3, 1, bit=4, kind="N"),
        _refs(_APP, 1, 2, 3),
        _choose(_page(2), _page(3)),
    )
    assert shared == {"P-1_R-1": False, "P-2_R-2": True}


def test_neighbours_in_an_octet_and_what_no_reference_uses_share_nothing() -> None:
    shared = _shared(
        _parameter(_APP, 1, 0)
        + _parameter(_APP, 2, 1, kind="N")
        + _parameter(_APP, 3, 1, bit=4, kind="N")
        + _parameter(_APP, 4, 1),
        _refs(_APP, 1, 2, 3),
        _choose(_page(2, 3)),
    )
    assert shared == {"P-1_R-1": False, "P-2_R-2": False, "P-3_R-3": False}


@pytest.mark.parametrize(("other", "shared"), [("8", True), ("9", False)])
def test_modules_in_place_of_one_another(other: str, shared: bool) -> None:
    """As in the Gira 1042: the module the device has is not the one of the project."""
    found = _shared(
        _parameter(_APP, 1, 0),
        _refs(_APP, 1),
        _choose(_place(1, 1, 'Value="8"'), _place(2, 2, f'Value="{other}"')),
        _module(1) + _module(2),
    )
    assert found == {"P-1_R-1": False, "MD-1_M-1_MI-1_P-1_R-1": shared}


def test_a_module_over_a_parameter_of_the_application() -> None:
    found = _shared(
        _parameter(_APP, 1, 0) + _parameter(_APP, 2, 8),
        _refs(_APP, 1, 2),
        _choose(_place(1, 1, 'Value="8"'), _page(2)),
        _module(1),
    )
    assert found["MD-1_M-1_MI-1_P-1_R-1"]


def test_the_same_parameter_of_two_instances_is_one_setting() -> None:
    found = _shared(
        _parameter(_APP, 1, 0),
        _refs(_APP, 1),
        _choose(_place(1, 1, 'Value="8"'), _place(1, 2, 'Value="8"')),
        _module(1),
    )
    assert not found["MD-1_M-1_MI-1_P-1_R-1"]


@pytest.mark.parametrize(
    ("dynamic", "shared"),
    [
        # Which module takes the first address depends on the parameter.
        ("choose", True),
        # Always both, in this order.
        ("both", False),
        # Instances of one module alone.
        ("one", False),
    ],
)
def test_modules_whose_address_an_allocator_gives(dynamic: str, shared: bool) -> None:
    allocator = f'AllocatorRefId="{_APP}_L-1"'
    first, second = _place(1, 1, allocator), _place(2, 2, allocator)
    found = _shared(
        _parameter(_APP, 1, 0),
        _refs(_APP, 1),
        {
            "choose": _choose(first, second),
            "both": first + second,
            "one": _choose(first, _place(1, 2, allocator)),
        }[dynamic],
        _module(1, ' Allocates="1"') + _module(2, ' Allocates="1"'),
        f'<Allocators><Allocator Id="{_APP}_L-1" Name="L" Start="8" maxInclusive="40" />'
        "</Allocators>",
    )
    assert found["MD-1_M-1_MI-1_P-1_R-1"] is shared


def test_only_the_octets_another_setting_reaches_follow_from_a_setting() -> None:
    # Two octets, of which the second is also another parameter's.
    program = _program(
        _parameter(_APP, 1, 0)
        + _parameter(_APP, 2, 1, kind="W")
        + _parameter(_APP, 3, 2),
        _refs(_APP, 1, 2, 3),
        _choose(_page(2), _page(3)),
    )
    written = DynamicUI(program).written_fields()
    assert written.cells_following_settings() == {(_SEGMENT, 2)}


_CALCULATED = "function f(i, o) { o.b = i.a; }"


@pytest.mark.parametrize(
    ("script", "right", "left"),
    [
        (f"{_CALCULATED} function g(i, o) {{ o.a = i.b; }}", True, True),
        # Named for the direction the product does not use.
        (f"{_CALCULATED} function g(i, o) {{}}", True, False),
        (
            f"{_CALCULATED} function g(i, o) {{ // }} o.a\n /* o.a = {{1}} */ }}",
            True,
            False,
        ),
        # The last of two functions with one name counts.
        (
            f"{_CALCULATED} function g(i, o) {{}} function g(i, o) {{ o.a = 1; }}",
            True,
            True,
        ),
        # Not in the script: it cannot be told what it does.
        (_CALCULATED, True, True),
    ],
)
def test_what_a_calculation_can_write_follows_from_a_setting(
    script: str, right: bool, left: bool
) -> None:
    def side(name: str, number: int, alias: str) -> str:
        return (
            f'<{name}><ParameterRefRef RefId="{_APP}_P-{number}_R-{number}" '
            f'AliasName="{alias}" /></{name}>'
        )

    program = _program(
        _parameter(_APP, 1, 0) + _parameter(_APP, 2, 1) + _parameter(_APP, 3, 2),
        _refs(_APP, 1, 2, 3),
        _page(2, 3),
        static=f'<ParameterCalculations><ParameterCalculation Id="{_APP}_PC-1" Name="C" '
        'Language="JavaScript" LRTransformationFunc="f" RLTransformationFunc="g">'
        f"{side('LParameters', 1, 'a')}{side('RParameters', 2, 'b')}"
        f"</ParameterCalculation></ParameterCalculations><Script>{script}</Script>",
    )
    cells = DynamicUI(program).written_fields().cells_following_settings()
    assert cells == {
        (_SEGMENT, at) for at, follows in enumerate((left, right)) if follows
    }


def test_what_an_assign_in_a_module_writes_follows_from_a_setting() -> None:
    md = f"{_APP}_MD-1"
    module = _module(1).replace(
        _shown(md, 1),
        f'{_shown(md, 1)}<Assign TargetParamRefRef="{md}_P-1_R-1" Value="3" />',
    )
    program = _program(
        _parameter(_APP, 1, 0),
        _refs(_APP, 1),
        _place(1, 1, 'Value="8"'),
        module,
    )
    cells = DynamicUI(program).written_fields().cells_following_settings()
    assert cells == {(_SEGMENT, 8)}
