"""find_channel_targets on real products: a value set for all channels only ever reaches the same
parameter of the other channels, also of channels set to something else."""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest

from xknxeditor.prod import Application, load, parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui.channel_parameters import (
    ChannelLayout,
    _Section,  # pyright: ignore[reportPrivateUsage]
    find_channel_targets,
    find_shown_counterparts,
    flatten_parameters,
)

_TESTS = Path(__file__).parent
_PACKAGES = _TESTS.parents[1]


@cache
def _gira() -> Application:
    """A two-channel push-button interface whose channels are module instances."""
    (app,) = load(
        _TESTS / "fixtures" / "gira_2gang_button_interface.knxprod"
    ).applications.values()
    return app


@cache
def _abb() -> Application:
    """A four-channel shutter actuator without modules: each channel has its own parameters."""
    project = _PACKAGES / "proj/tests/fixtures/xknx_test_project_no_password.knxproj"
    with zipfile.ZipFile(project) as archive:
        xml = archive.read("M-0002/M-0002_A-A066-14-550B.xml")
    return parse_application_xml(xml, "M-0002")[0]


def _find(
    app: Application, prefix: str, ref_id: str, **values: str
) -> tuple[list[str], list[str]]:
    """The targets (without ``prefix``) and the skipped channels of ``ref_id`` with ``values``."""
    program, tree, pin = app.resolved(pin=True)
    ui = DynamicUI(program, tree_builder=tree, program_pin=pin)
    for ref, value in values.items():
        ui.edit_parameters([(prefix + ref.replace("__", "-"), value)], validate=False)
    found = find_channel_targets(ui.ui(), prefix + ref_id, ui)
    editable = {p.ref_id for p in flatten_parameters(ui.ui())}
    assert set(found.targets) <= editable
    return [ref.removeprefix(prefix) for ref in found.targets], found.skipped


_GIRA = "M-0008_A-7072-21-5CC3-O000A_MD-1_"


def _gira_targets(ref_id: str, **second: str) -> tuple[list[str], list[str]]:
    """The targets of a parameter of channel 1 with ``second`` set in channel 2."""
    values = {f"M__200_MI__1_{ref}": value for ref, value in second.items()}
    return _find(_gira(), _GIRA, f"M-100_MI-1_{ref_id}", **values)


@pytest.mark.parametrize(
    "ref_id",
    [
        "UP-3_R-6",  # "When pressed"
        "UP-4_R-7",  # "When released"
        "UP-36_R-48",  # "After bus voltage return"
    ],
)
def test_another_function_with_the_same_labels_is_not_changed(ref_id: str) -> None:
    # Channel 2 on "Forced position" shows other parameters with the same labels in the same
    # places: "When pressed" there is "Forcing active, ON" or "OFF", not a switching command.
    assert _gira_targets(ref_id) == ([f"M-200_MI-1_{ref_id}"], [])
    assert _gira_targets(ref_id, P__2_R__2="7") == ([], ["Channel 2 (...)"])


@pytest.mark.parametrize("function", ["1", "2", "3", "4", "5", "6", "7"])
@pytest.mark.parametrize(
    "ref_id",
    [
        "P-2_R-2",  # "Function"
        "P-738_R-1108",  # "Contact type"
        "UP-35_R-137",  # "Debounce time"
        "P-135_R-136",  # "Use disabling function"
    ],
)
def test_a_channel_with_another_function_gets_the_parameters_it_shares(
    ref_id: str, function: str
) -> None:
    found = _gira_targets(ref_id, P__2_R__2=function)
    assert found == ([f"M-200_MI-1_{ref_id}"], [])


def test_the_debounce_time_of_a_sensor_input_is_another_parameter() -> None:
    # Channel 2 as leakage sensor shows a "Debounce time" of its own (UP-35_R-121).
    found = _gira_targets("UP-35_R-137", P__149_R__142="6")
    assert found == ([], ["Channel 2 (...)"])


def test_the_reached_channels_are_named() -> None:
    ui = DynamicUI(_gira().program)
    contact = "M-100_MI-1_P-738_R-1108"
    assert find_channel_targets(ui.ui(), _GIRA + contact, ui).targets == {
        f"{_GIRA}M-200_MI-1_P-738_R-1108": "Channel 2 (...)"
    }


def test_what_the_product_can_show_is_worked_out_once() -> None:
    program, tree, pin = _abb().resolved(pin=True)
    layouts: list[object] = []
    for _ in range(2):
        ui = DynamicUI(program, tree_builder=tree, program_pin=pin)
        assert find_channel_targets(ui.ui(), f"{_ABB}P-214_R-214", ui).targets
        layouts.append(ui.indexer.channel_layouts[""])
    assert layouts[0] is layouts[1]


def _pages_compared(channels: int, monkeypatch: pytest.MonkeyPatch) -> int:
    """How often two pages or channels are compared to find the targets of the first parameter
    of a product whose ``channels`` have ten pages each."""
    pages = 10
    app = _application(
        "".join(
            _channel(
                n,
                f"Output {n}",
                "".join(
                    _page(first + page, f"Page {page}", _show(first + page))
                    for page in range(pages)
                ),
            )
            for n, first in enumerate(range(1, channels * pages, pages), 1)
        ),
        [f"Setting {page}" for page in range(pages)] * channels,
    )
    compared = 0
    equal = _Section.__eq__

    def count(self: _Section, other: object) -> bool:
        nonlocal compared
        compared += 1
        return equal(self, other)

    with monkeypatch.context() as patch:
        patch.setattr(_Section, "__eq__", count)
        targets, skipped = _find(app, f"{_SYN}_", "P-1_R-1")
    expected = [f"P-{n}_R-{n}" for n in range(1 + pages, channels * pages, pages)]
    assert (targets, skipped) == (expected, [])
    return compared


def test_the_work_grows_with_the_channels_and_not_faster(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    few, many = (_pages_compared(channels, monkeypatch) for channels in (6, 24))
    assert many <= 5 * few


def test_each_parameter_is_in_its_own_channel_element() -> None:
    channels = [
        _channel(
            n,
            f"Output {n}",
            _page(n, "Setting", _show(n)) + _page(n + 3, "Mode", _show(n + 3)),
        )
        for n in (1, 2, 3)
    ]
    app = _application(
        "".join([*channels, _general(_show(7))]),
        ["Setting"] * 3 + ["Mode"] * 3 + ["General"],
    )
    program, tree, pin = app.resolved(pin=True)
    ui = DynamicUI(program, tree_builder=tree, program_pin=pin)
    layout = ChannelLayout(program.dynamic, ui.indexer)
    first_page, second_page = (
        [layout.channel_of(f"{_SYN}_P-{n}_R-{n}") for n in numbers]
        for numbers in ((1, 2, 3), (4, 5, 6))
    )
    assert first_page == second_page
    assert None not in first_page and len(set(first_page)) == 3
    assert layout.channel_of(f"{_SYN}_P-7_R-7") is None


def test_a_parameter_of_no_channel_has_no_targets() -> None:
    general = "M-0008_A-7072-21-5CC3-O000A_"
    assert _find(_gira(), general, "P-99_R-110") == ([], [])


_ABB = "M-0002_A-A066-14-550B_"
_MODE_B = {"P__594_R__594": "1"}  # B: "Operation mode", for roller shutters


def test_channels_with_parameters_of_their_own_are_matched() -> None:
    assert _find(_abb(), _ABB, "P-59_R-250") == (  # "DOWN time"
        ["P-630_R-630", "P-1148_R-1148", "P-1666_R-1666"],
        [],
    )


def test_a_channel_in_another_mode_is_matched_by_the_product_not_by_what_it_shows() -> (
    None
):
    # The pages of A and B look different now, and "Operation mode" is still the same.
    assert _find(_abb(), _ABB, "P-214_R-214", **_MODE_B) == (
        ["P-594_R-594", "P-1112_R-1112", "P-1630_R-1630"],
        [],
    )


def test_a_channel_with_more_settings_shown_is_still_matched() -> None:
    # "Set dead times" shows more parameters on this page of A only.
    found = _find(_abb(), _ABB, "P-436_R-436", P__452_R__452="1")
    assert found == (["P-597_R-597", "P-1115_R-1115", "P-1633_R-1633"], [])


def test_a_channel_without_the_parameter_is_named() -> None:
    # Roller shutters have no slats to adjust.
    found = _find(_abb(), _ABB, "P-448_R-448", **_MODE_B)
    assert found == (["P-1127_R-1127", "P-1645_R-1645"], ["B: General"])


def test_the_same_parameter_under_another_ref_is_matched() -> None:
    # With settings of its own ("Parameter settings"), C shows the position under another ref.
    found = _find(_abb(), _ABB, "UP-1693_R-1693", P__1167_R__1167="1")
    assert found == (["UP-79_R-270", "UP-657_R-657", "UP-1175_R-1190"], [])


def test_the_same_page_of_another_mode_counts_as_the_same_parameter() -> None:
    # The page "Drive" looks the same in both modes, with the same types.
    found = _find(_abb(), _ABB, "P-59_R-250", **_MODE_B)
    assert found == (["P-630_R-1102", "P-1148_R-1148", "P-1666_R-1666"], [])


def _counterparts(
    app: Application, ref_id: str, edits: list[tuple[str, str]]
) -> list[str]:
    ui = DynamicUI(app.program)
    for ref, value in edits:
        ui.edit_parameters([(ref, value)], validate=False)
    assert ref_id not in {p.ref_id for p in flatten_parameters(ui.ui())}
    return find_shown_counterparts(ui.ui(), ref_id, ui)


def test_a_parameter_its_own_channel_does_not_show_is_found_in_the_others() -> None:
    function = f"{_GIRA}M-100_MI-1_P-2_R-2"
    pressed = f"{_GIRA}M-100_MI-1_UP-3_R-6"
    second = pressed.replace("M-100", "M-200")
    assert _counterparts(_gira(), pressed, [(function, "7")]) == [second]
    # Neither channel has it: "When pressed" of "Forced position" is another parameter.
    both = [(function, "7"), (function.replace("M-100", "M-200"), "7")]
    assert _counterparts(_gira(), pressed, both) == []


def test_the_same_goes_for_channels_with_parameters_of_their_own() -> None:
    # B has no slats to adjust as roller shutter.
    slats = [f"{_ABB}P-{n}_R-{n}" for n in (448, 609, 1127, 1645)]
    mode_b = (f"{_ABB}P-594_R-594", "1")
    assert _counterparts(_abb(), slats[1], [mode_b]) == [slats[0], *slats[2:]]


_SYN = "M-00FA_A-0009-01-0000"


def _application(dynamic: str, labels: list[str], module: str = "") -> Application:
    """A small application with a number parameter ``P-<n>_R-<n>`` for each of ``labels``."""
    parameters = "".join(
        f'<Parameter Id="{_SYN}_P-{n}" Name="P{n}" ParameterType="{_SYN}_PT-N" '
        f'Text="{label}" Value="0" />'
        for n, label in enumerate(labels, 1)
    )
    refs = "".join(
        f'<ParameterRef Id="{_SYN}_P-{n}_R-{n}" RefId="{_SYN}_P-{n}" />'
        for n in range(1, len(labels) + 1)
    )
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
  <ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
    <ApplicationProgram Id="{_SYN}" ApplicationNumber="9" ApplicationVersion="1"
        ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Channels"
        LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
        DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
      <Static>
        <ParameterTypes><ParameterType Id="{_SYN}_PT-N" Name="N">
          <TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="100" />
        </ParameterType></ParameterTypes>
        <Parameters>{parameters}</Parameters>
        <ParameterRefs>{refs}</ParameterRefs>
      </Static>
      {module}
      <Dynamic>{dynamic}</Dynamic>
    </ApplicationProgram>
  </ApplicationPrograms></Manufacturer></ManufacturerData>
</KNX>"""
    return parse_application_xml(xml.encode(), "M-00FA")[0]


def _show(*parameters: int, module: int = 0) -> str:
    """The fields of parameters of the application, or of the definition ``module``."""
    owner = f"{_SYN}_MD-{module}" if module else _SYN
    refs = (f"{owner}_P-{n}_R-{n}" for n in parameters)
    return "".join(f'<ParameterRefRef RefId="{ref}" />' for ref in refs)


def _when_0(parameter: int, content: str, module: int = 0) -> str:
    owner = f"{_SYN}_MD-{module}" if module else _SYN
    return (
        f'<choose ParamRefId="{owner}_P-{parameter}_R-{parameter}">'
        f'<when test="0">{content}</when></choose>'
    )


def _page(number: int, title: str, content: str, module: int = 0) -> str:
    owner = f"{_SYN}_MD-{module}" if module else _SYN
    return (
        f'<ParameterBlock Id="{owner}_PB-{number}" Text="{title}">{content}'
        "</ParameterBlock>"
    )


def _channel(number: int, title: str, content: str) -> str:
    return (
        f'<Channel Id="{_SYN}_CH-{number}" Name="{title}" Text="{title}" '
        f'Number="{number}">{content}</Channel>'
    )


def _general(content: str) -> str:
    page = _page(99, "General", content)
    return f"<ChannelIndependentBlock>{page}</ChannelIndependentBlock>"


def _module(definition: int, number: int) -> str:
    md = f"{_SYN}_MD-{definition}"
    return f'<Module Id="{md}_M-{number}" RefId="{md}" />'


def _module_def(number: int, labels: list[str], dynamic: str, inner: str = "") -> str:
    md = f"{_SYN}_MD-{number}"
    parameters = "".join(
        f'<Parameter Id="{md}_P-{n}" Name="P{n}" ParameterType="{_SYN}_PT-N" '
        f'Text="{label}" Value="0" />'
        for n, label in enumerate(labels, 1)
    )
    refs = "".join(
        f'<ParameterRef Id="{md}_P-{n}_R-{n}" RefId="{md}_P-{n}" />'
        for n in range(1, len(labels) + 1)
    )
    return f"""<ModuleDef Id="{md}" Name="M{number}"><Static>
      <Parameters>{parameters}</Parameters><ParameterRefs>{refs}</ParameterRefs>
      </Static>{inner}<Dynamic>{dynamic}</Dynamic></ModuleDef>"""


def _scene_app(*, own_labels: bool) -> Application:
    """Two outputs with two scenes each, every scene an instance of the same module."""
    module = f"""<ModuleDefs><ModuleDef Id="{_SYN}_MD-1" Name="Scene">
      <Static>
        <Parameters><Parameter Id="{_SYN}_MD-1_P-1" Name="S" ParameterType="{_SYN}_PT-N"
            Text="Scene" Value="0" /></Parameters>
        <ParameterRefs><ParameterRef Id="{_SYN}_MD-1_P-1_R-1" RefId="{_SYN}_MD-1_P-1" />
        </ParameterRefs>
      </Static>
      <Dynamic><ParameterBlock Id="{_SYN}_MD-1_PB-1" Text="Scene" Inline="true">
        <ParameterRefRef RefId="{_SYN}_MD-1_P-1_R-1" />
      </ParameterBlock></Dynamic>
    </ModuleDef></ModuleDefs>"""
    channels = "".join(
        f"""<Channel Id="{_SYN}_CH-{n}" Name="{n}" Text="Output {n}" Number="{n}">
          <ParameterBlock Id="{_SYN}_PB-{n}" Text="Scenes of {n}">
            <ParameterRefRef RefId="{_SYN}_P-{n}_R-{n}" />
            <Module Id="{_SYN}_MD-1_M-{n}1" RefId="{_SYN}_MD-1" />
            <Module Id="{_SYN}_MD-1_M-{n}2" RefId="{_SYN}_MD-1" />
          </ParameterBlock>
        </Channel>"""
        for n in (1, 2)
    )
    labels = ["Function of 1", "Function of 2"] if own_labels else ["Function"] * 2
    return _application(channels, labels, module)


def test_channels_the_product_builds_differently_are_matched_by_what_they_show() -> (
    None
):
    # Three channels shown by the same setting (P-1). Each can show another parameter (P-3, P-5,
    # P-7) with a label of its own, so only what they show now tells that they are alike.
    pages = "".join(
        f"""<ParameterBlock Id="{_SYN}_PB-{n}" Text="Channel {n}">
          <ParameterRefRef RefId="{_SYN}_P-{2 * n}_R-{2 * n}" />
          <choose ParamRefId="{_SYN}_P-{2 * n}_R-{2 * n}"><when test="9">
            <ParameterRefRef RefId="{_SYN}_P-{2 * n + 1}_R-{2 * n + 1}" />
          </when></choose>
        </ParameterBlock>"""
        for n in (1, 2, 3)
    )
    dynamic = f"""<ChannelIndependentBlock>
      <ParameterBlock Id="{_SYN}_PB-9" Text="General">
        <ParameterRefRef RefId="{_SYN}_P-1_R-1" />
      </ParameterBlock>
      <choose ParamRefId="{_SYN}_P-1_R-1"><when test="0">{pages}</when></choose>
    </ChannelIndependentBlock>"""
    labels = ["Channels", *(x for n in "ABC" for x in ("Time", f"Extra {n}"))]
    app = _application(dynamic, labels)
    assert _find(app, _SYN, "_P-2_R-2") == (["_P-4_R-4", "_P-6_R-6"], [])


def _mixed_app(*, chosen: bool = True) -> Application:
    """An actuator whose channel A has parameters of its own, while B and C are module instances
    with the same pages. The first setting of a channel (P-1 of A, P-2 of B, P-3 of C) chooses
    between shutter (0) and blinds (1). In the alarm page one label of A differs. Not ``chosen``:
    every channel always is a shutter."""

    def pages(ref: Callable[[int], str], page: str) -> tuple[str, str]:
        def show(n: int) -> str:
            return f'<ParameterRefRef RefId="{ref(n)}" />'

        shutter = f"""
          <ParameterBlock Id="{page}1" Text="Shutter">
            {show(4)}{show(5)}
            <choose ParamRefId="{ref(5)}"><when test="1">{show(6)}</when></choose>
          </ParameterBlock>
          <ParameterBlock Id="{page}2" Text="Alarm">
            {show(7)}
            <choose ParamRefId="{ref(7)}"><when test="1">{show(8)}</when></choose>
          </ParameterBlock>
          <ParameterBlock Id="{page}5" Text="Scenes">
            {show(12)}{show(13)}{show(14)}</ParameterBlock>"""
        blinds = f"""
          <ParameterBlock Id="{page}3" Text="Blinds">{show(9)}{show(10)}</ParameterBlock>
          <ParameterBlock Id="{page}4" Text="Alarm">{show(11)}</ParameterBlock>"""
        return shutter, blinds

    labels = [
        *("Function of A", "Function of B", "Function of C"),
        *("Travel time", "Dead time", "Length"),  # 4 to 6: shutter
        *("Wind", "Wind of A"),  # 7 and 8: its alarm
        *("Travel time", "Slat time"),  # 9 and 10: blinds
        *("Rain", "Scene", "Lock", "Status"),  # 11: its alarm, 12 to 14: shutter
    ]
    own = pages(lambda n: f"{_SYN}_P-{n}_R-{n}", f"{_SYN}_PB-")
    channel_a = [
        f"""<Channel Id="{_SYN}_CH-{mode}" Name="A{mode}" Text="Channel A" Number="1">
          {content}</Channel>"""
        for mode, content in enumerate(own)
    ]
    modules: list[str] = []
    for mode in (0, 1):
        md = f"{_SYN}_MD-{mode + 1}"

        def ref(n: int, md: str = md) -> str:
            return f"{md}_P-{n}_R-{n}"

        texts = [(n, labels[n - 1].replace(" of A", "")) for n in range(4, 15)]
        parameters = "".join(
            f'<Parameter Id="{md}_P-{n}" Name="P{n}" ParameterType="{_SYN}_PT-N" '
            f'Text="{text}" Value="0" />'
            for n, text in texts
        )
        refs = "".join(
            f'<ParameterRef Id="{ref(n)}" RefId="{md}_P-{n}" />' for n, _ in texts
        )
        modules.append(f"""<ModuleDef Id="{md}" Name="M{mode}">
          <Arguments><Argument Id="{md}_A-1" Name="ChNo" /></Arguments>
          <Static><Parameters>{parameters}</Parameters>
            <ParameterRefs>{refs}</ParameterRefs></Static>
          <Dynamic><Channel Id="{md}_CH-1" Name="C" Text="Channel {{{{ChNo}}}}" Number="1">
            {pages(ref, f"{md}_PB-")[mode]}</Channel></Dynamic>
        </ModuleDef>""")

    def module(n: int, name: str, mode: int) -> str:
        md = f"{_SYN}_MD-{mode + 1}"
        return f"""<Module Id="{md}_M-{n}{mode}" RefId="{md}">
          <TextArg Id="{md}_M-{n}{mode}_A-1" RefId="{md}_A-1" Value="{name}" /></Module>"""

    def by_function(n: int, modes: list[str]) -> str:
        if not chosen:
            return modes[0]
        whens = (f'<when test="{m}">{shown}</when>' for m, shown in enumerate(modes))
        return f'<choose ParamRefId="{_SYN}_P-{n}_R-{n}">{"".join(whens)}</choose>'

    channels = by_function(1, channel_a) + "".join(
        by_function(n, [module(n, name, mode) for mode in (0, 1)])
        for n, name in ((2, "B"), (3, "C"))
    )
    selectors = "".join(
        f'<ParameterRefRef RefId="{_SYN}_P-{n}_R-{n}" />' for n in (1, 2, 3)
    )
    dynamic = f"""<ChannelIndependentBlock>
        <ParameterBlock Id="{_SYN}_PB-9" Text="Channel selection">{selectors}</ParameterBlock>
      </ChannelIndependentBlock>{channels}"""
    return _application(dynamic, labels, f"<ModuleDefs>{''.join(modules)}</ModuleDefs>")


_A, _B, _C = (
    "_P-{0}_R-{0}",
    "_MD-1_M-20_MI-1_P-{0}_R-{0}",
    "_MD-1_M-30_MI-1_P-{0}_R-{0}",
)


@pytest.mark.parametrize("source", [_A, _B, _C])
@pytest.mark.parametrize(
    "values",
    [{}, {"_P__5_R__5": "1"}, {"_MD__1_M__30_MI__1_P__5_R__5": "1"}],
    ids=["alike", "A shows more", "C shows more"],
)
def test_a_channel_built_without_the_module_of_the_others_is_matched(
    source: str, values: dict[str, str]
) -> None:
    found = _find(_mixed_app(), _SYN, source.format(4), **values)
    others = [each.format(4) for each in (_A, _B, _C) if each != source]
    assert found == (others, [])


@pytest.mark.parametrize("parameter", [4, 7, 12])
def test_the_same_goes_for_channels_that_are_always_shown(parameter: int) -> None:
    app = _mixed_app(chosen=False)
    refs = [each.format(parameter) for each in (_A, _B, _C)]
    for ref in refs:
        assert _find(app, _SYN, ref) == ([other for other in refs if other != ref], [])


def test_a_setting_of_no_channel_names_none() -> None:
    assert _find(_mixed_app(), _SYN, "_P-1_R-1") == ([], [])
    assert _find(_mixed_app(chosen=False), _SYN, "_P-1_R-1") == ([], [])


def test_a_channel_set_to_something_else_is_named_whatever_it_is_built_from() -> None:
    # "Travel time" of a blind has the label and place of the one of a shutter, on another page.
    app = _mixed_app()
    of_b = _B.format(4)
    assert _find(app, _SYN, of_b, _P__1_R__1="1") == ([_C.format(4)], ["Channel A"])
    assert _find(app, _SYN, of_b, _P__3_R__3="1") == ([_A.format(4)], ["Channel C"])
    of_a = _A.format(4)
    assert _find(app, _SYN, of_a, _P__3_R__3="1") == ([_B.format(4)], ["Channel C"])
    found = _find(app, _SYN, of_a, _P__2_R__2="1", _P__3_R__3="1")
    assert found == ([], ["Channel B", "Channel C"])


def test_only_the_parameter_with_another_label_is_left_out() -> None:
    app = _mixed_app()
    values = {
        f"{ref}_P__7_R__7": "1"
        for ref in ("", "_MD__1_M__20_MI__1", "_MD__1_M__30_MI__1")
    }
    refs = [each.format(7) for each in (_A, _B, _C)]
    assert _find(app, _SYN, refs[1], **values) == ([refs[0], refs[2]], [])
    # "Wind of A" is at the place of "Wind".
    assert _find(app, _SYN, _B.format(8), **values) == ([_C.format(8)], ["Channel A"])


def test_one_of_several_modules_of_a_channel_reaches_only_its_counterpart() -> None:
    app = _scene_app(own_labels=False)
    found = _find(app, _SYN, "_MD-1_M-12_MI-1_P-1_R-1")
    assert found == (["_MD-1_M-22_MI-1_P-1_R-1"], [])


def test_modules_without_a_clear_counterpart_are_left_out() -> None:
    # The two pages differ in a label, so nothing tells which scene of B belongs to which of A.
    app = _scene_app(own_labels=True)
    found = _find(app, _SYN, "_MD-1_M-12_MI-1_P-1_R-1")
    assert found == ([], ["Scene"] * 3)


def _in_module(definition: int, module: int, parameter: int) -> str:
    return f"_MD-{definition}_M-{module}_MI-1_P-{parameter}_R-{parameter}"


def _inputs_app(*, setting: str = "") -> Application:
    """Four inputs on two pages, each a module chosen by a setting of its own. An input shows its
    debounce time while its function is 0."""

    def page(number: int, first: int, more: str = "") -> str:
        inputs = (first, first + 1)
        chosen = "".join(_when_0(n, _module(1, n)) for n in inputs)
        return _channel(
            number,
            f"Page {number}",
            _page(number, "Active", _show(*inputs) + more) + chosen,
        )

    labels = ["Input A", "Input B", "Input C", "Input D", "Delay of the output"]
    shown = _page(1, "Input", _show(1, module=1) + _when_0(1, _show(2, module=1), 1), 1)
    module = _module_def(1, ["Function", "Debounce time"], shown)
    return _application(
        page(1, 1, setting) + page(2, 3), labels, f"<ModuleDefs>{module}</ModuleDefs>"
    )


def test_inputs_listed_on_two_pages_are_named_and_not_changed() -> None:
    # The scenes of two outputs, each with a setting, are declared just like this.
    first, second = _in_module(1, 1, 2), _in_module(1, 3, 2)
    for app in (_inputs_app(), _inputs_app(setting=_show(5))):
        # Each is named itself, not the page it is on with others.
        for ref in (first, second):
            assert _find(app, _SYN, ref) == ([], ["Input"] * 3)


def test_inputs_are_named_whatever_they_are_set_to() -> None:
    app = _inputs_app()
    refs = [_in_module(1, n, 1) for n in (1, 2, 3, 4)]

    def off(*inputs: int) -> dict[str, str]:
        return {f"_MD__1_M__{n}_MI__1_P__1_R__1": "1" for n in inputs}

    # None looks like the first one, or only the one beside it on the same page does.
    assert _find(app, _SYN, refs[0], **off(1)) == ([], ["Input"] * 3)
    assert _find(app, _SYN, refs[0], **off(1, 2)) == ([refs[1]], ["Input"] * 2)
    # One on each page looks the same, like a scene of two outputs.
    assert _find(app, _SYN, refs[0], **off(1, 3)) == ([refs[2]], [])


@pytest.mark.parametrize("drive", [False, True])
def test_the_scenes_of_an_output_with_one_setting_are_no_channels(drive: bool) -> None:
    def output(n: int) -> str:
        modules = _module(1, 10 * n + 1) + _module(1, 10 * n + 2)
        if drive:
            modules += _module(2, 10 * n)
        shown = _page(n, "Function", _show(n)) + _when_0(n, modules)
        return _channel(n, f"Output {n}", shown)

    scene = _module_def(1, ["Scene"], _page(1, "Scene", _show(1, module=1), 1))
    time = _module_def(2, ["Time"], _page(1, "Drive", _show(1, module=2), 2))
    app = _application(
        output(1) + output(2),
        ["Function of 1", "Function of 2"],
        f"<ModuleDefs>{scene}{time}</ModuleDefs>",
    )
    found = _find(app, _SYN, _in_module(1, 11, 1))
    assert found == ([], ["Scene"] * 3)


def _alarm_app(*, submodule: bool) -> Application:
    """Channel A with parameters of its own beside two modules, each with two alarms that look
    the same (P-3 and P-4) and are shown by P-1 and P-2. With a ``submodule``, the modules hold a
    module of their own."""

    def shown(module: int = 0) -> str:
        return (
            _page(2, "Drive", _show(1, 2, module=module), module)
            + _when_0(1, _page(3, "Alarm", _show(3, module=module), module), module)
            + _when_0(2, _page(4, "Alarm", _show(4, module=module), module), module)
        )

    labels = ["Alarm 1 used", "Alarm 2 used", "Delay", "Delay"]
    dynamic = _channel(1, "Channel A", shown()) + _module(1, 1) + _module(1, 2)
    channel = f'<Channel Id="{_SYN}_MD-1_CH-1" Name="C" Text="Module" Number="1">'
    inner = more = ""
    if submodule:
        sub = f"{_SYN}_MD-1_SM-1"
        logic = _module_def(1, ["Logic"], _page(1, "Logic", _show(1, module=1), 1))
        logic = logic.replace(f"{_SYN}_MD-1", sub)
        inner = f"<SubModuleDefs>{logic}</SubModuleDefs>"
        more = f'<Module Id="{sub}_M-1" RefId="{sub}" />'
    dynamic_of_module = f"{channel}{shown(1)}{more}</Channel>"
    module = _module_def(1, labels, dynamic_of_module, inner)
    return _application(dynamic, labels, f"<ModuleDefs>{module}</ModuleDefs>")


def test_a_hidden_counterpart_is_not_replaced_by_what_looks_the_same() -> None:
    app = _alarm_app(submodule=False)
    ones, twos = _in_module(1, 1, 3), _in_module(1, 2, 3)
    assert _find(app, _SYN, ones) == (["_P-3_R-3", twos], [])
    # A shows only its second alarm now.
    assert _find(app, _SYN, ones, _P__1_R__1="1") == ([twos], ["Channel A"])
    # Nor does the first module, seen from A.
    found = _find(app, _SYN, "_P-3_R-3", _MD__1_M__1_MI__1_P__1_R__1="1")
    # The second alarm of A itself looks the same, and may be an output beside the first.
    assert found == ([twos], ["Alarm", "Module"])


def test_a_module_that_holds_more_than_the_channel_is_not_compared() -> None:
    app = _alarm_app(submodule=True)
    ones, twos = _in_module(1, 1, 3), _in_module(1, 2, 3)
    for shown in ({}, {"_P__1_R__1": "1"}):
        assert _find(app, _SYN, ones, **shown) == ([twos], [])


def test_what_looks_the_same_but_may_be_of_the_same_channel_is_named() -> None:
    # Four buttons in two pairs, each pair chosen by one setting. The pages of a pair differ in a
    # label that is hidden now, so they may as well be two pages of one channel.
    def button(i: int) -> str:
        function, side = 2 * i + 1, 2 * i + 2
        more = _when_0(function, _show(side)).replace('test="0"', 'test="1"')
        return _page(i, f"Button {i}", _show(function) + more)

    labels = ["Pair 1", "Pair 2", *("Function", "Left", "Function", "Right") * 2]
    pairs = "".join(_when_0(n, button(2 * n - 1) + button(2 * n)) for n in (1, 2))
    pages = _page(99, "General", _show(1, 2)) + pairs
    app = _application(
        f"<ChannelIndependentBlock>{pages}</ChannelIndependentBlock>", labels
    )
    found = _find(app, _SYN, "_P-3_R-3")
    assert found == (["_P-7_R-7"], ["Button 2", "Button 4"])


def test_scenes_and_general_pages_are_no_channels_of_their_own() -> None:
    # A has a page for its one scene and B has two scene modules. "Central" is of no channel.
    scene = _module_def(1, ["Scene"], _page(1, "Scene", _show(1, module=1), 1))
    central = f"<ChannelIndependentBlock>{_page(9, 'Central', _show(3))}"
    app = _application(
        central
        + "</ChannelIndependentBlock>"
        + _channel(1, "Output A", _page(1, "Scene", _show(1)))
        + _channel(
            2,
            "Output B",
            _page(2, "Function", _show(2)) + _module(1, 1) + _module(1, 2),
        ),
        ["Scene", "Function", "Scene"],
        f"<ModuleDefs>{scene}</ModuleDefs>",
    )
    for ref in ("_P-1_R-1", "_P-3_R-3", _in_module(1, 1, 1)):
        targets, _ = _find(app, _SYN, ref)
        assert not [t for t in targets if ("_MD-1" in t) != ("_MD-1" in ref)]


@pytest.mark.parametrize("shown_by_one_setting", ["none", "B and C", "A and B"])
def test_a_setting_that_decides_over_channels_does_not_join_them(
    shown_by_one_setting: str,
) -> None:
    # Channel A with parameters of its own beside two modules.
    own = _channel(1, "Channel A", _page(2, "Drive", _show(2, 3)))
    b, c = _module(1, 1), _module(1, 2)
    dynamic = {
        "none": own + b + c,
        "B and C": own + _when_0(1, b) + _when_0(1, c),
        "A and B": _when_0(1, own) + _when_0(1, b) + c,
    }[shown_by_one_setting]
    channel = f'<Channel Id="{_SYN}_MD-1_CH-1" Name="C" Text="Module" Number="1">'
    shown = _page(1, "Drive", _show(1, 2, module=1), 1)
    module = _module_def(1, ["Time", "Pause"], f"{channel}{shown}</Channel>")
    app = _application(
        _general(_show(1)) + dynamic,
        ["Global", "Time", "Pause"],
        f"<ModuleDefs>{module}</ModuleDefs>",
    )
    refs = ["_P-2_R-2", _in_module(1, 1, 1), _in_module(1, 2, 1)]
    for ref in refs:
        others = [other for other in refs if other != ref]
        targets, skipped = _find(app, _SYN, ref)
        assert (sorted(targets), skipped) == (sorted(others), [])
    assert _find(app, _SYN, "_P-1_R-1") == ([], [])


def _module_channel(definition: int, title: str, content: str) -> str:
    return (
        f'<Channel Id="{_SYN}_MD-{definition}_CH-1" Name="C" Text="{title}" '
        f'Number="1">{content}</Channel>'
    )


def _drive(first: int, module: int = 0) -> str:
    """Twelve parameters on a page."""
    return _page(1, "Drive", _show(*range(first, first + 12), module=module), module)


@pytest.mark.parametrize("shutter_last", [False, True])
def test_a_channel_like_two_modules_belongs_to_the_one_it_equals_or_to_none(
    shutter_last: bool,
) -> None:
    # Shutter and blinds, of A by parameters of its own, differ in a few labels.
    def app(others: int) -> Application:
        shutter = [f"Value {n}" for n in range(12)]
        blinds = [f"Slat {n}" if n < others else f"Value {n}" for n in range(12)]
        own = _when_0(1, _channel(1, "Channel A", _drive(3)))
        one, two = (2, 1) if shutter_last else (1, 2)
        modules = _when_0(2, _module(one, 1)) + _module(two, 2)
        definitions = "".join(
            _module_def(d, labels, _module_channel(d, title, _drive(1, d)))
            for d, labels, title in sorted(
                ((one, shutter, "Shutter"), (two, blinds, "Blinds"))
            )
        )
        return _application(
            _general(_show(1, 2)) + own + modules,
            ["Function A", "Function B", *shutter],
            f"<ModuleDefs>{definitions}</ModuleDefs>",
        )

    one, two = (2, 1) if shutter_last else (1, 2)
    # Too different to be blinds: only the shutter is the same channel.
    assert _find(app(4), _SYN, "_P-14_R-14") == ([_in_module(one, 1, 12)], [])
    # Nearly the same, so nothing tells.
    found = _find(app(1), _SYN, "_P-14_R-14")
    assert (found[0], sorted(found[1])) == ([], ["Blinds", "Shutter"])
    targets, skipped = _find(app(1), _SYN, _in_module(two, 2, 12))
    assert (targets, skipped) == ([], ["Channel A"])


@pytest.mark.parametrize(
    "told_by", ["setting", "page", "headline", "headline in a condition"]
)
def test_a_parameter_is_not_matched_with_the_one_of_another_alarm(told_by: str) -> None:
    # Wind before rain in channel A, rain before wind in the modules.
    base = [f"Value {n}" for n in range(12)]
    alarms = ["Wind alarm", "Delay", "Rain alarm", "Delay"]

    def shown(first: int, titles: tuple[str, str], module: int = 0) -> str:
        def alarm(n: int, title: str) -> str:
            setting, delay = _show(n, module=module), _show(n + 1, module=module)
            if told_by == "setting":
                return setting + _when_0(n, delay, module)
            if told_by == "page":
                return _page(n, title, delay, module)
            owner = f"{_SYN}_MD-{module}" if module else _SYN
            line = f'<ParameterSeparator Id="{owner}_PS-{n}" Text="{title}" />'
            if told_by == "headline in a condition":
                line = _when_0(first - 1, line, module)
            return line + delay

        both = alarm(first, titles[0]) + alarm(first + 2, titles[1])
        return _drive(first - 12, module) + _page(2, "Alarms", both, module)

    wind_first, rain_first = ("Wind", "Rain"), ("Rain", "Wind")
    dynamic = _channel(1, "Channel A", shown(13, wind_first)) + _module(1, 1)
    module = _module_def(
        1,
        [*base, *alarms[2:], *alarms[:2]],
        _module_channel(1, "Channel B", shown(13, rain_first, 1)),
    )
    app = _application(dynamic, [*base, *alarms], f"<ModuleDefs>{module}</ModuleDefs>")
    wind, rain = "_P-14_R-14", "_P-16_R-16"
    wind_of_b, rain_of_b = _in_module(1, 1, 16), _in_module(1, 1, 14)
    for ref in (wind, rain, wind_of_b, rain_of_b):
        targets, skipped = _find(app, _SYN, ref)
        assert not targets
        if told_by != "setting":  # two labels of 18 are others then
            assert ("Channel A" if "_MD-1" in ref else "Channel B") in skipped


def test_a_channel_that_is_named_already_stays_named() -> None:
    # B has parameters of its own too, with one more than A, and is set to something else.
    def shown(first: int, module: int = 0) -> str:
        function = first + 12
        time = _page(3, "Time", _show(function + 1, module=module), module)
        page = _show(function, module=module) + _when_0(function, time, module)
        return _drive(first, module) + _page(2, "Function", page, module)

    labels = [*(f"Value {n}" for n in range(12)), "Function", "Time"]
    dynamic = (
        _channel(1, "Channel A", shown(1))
        + _channel(2, "Channel B", shown(15) + _page(4, "Extra", _show(29)))
        + _module(1, 1)
    )
    module = _module_def(1, labels, _module_channel(1, "Channel C", shown(1, 1)))
    app = _application(
        dynamic, [*labels, *labels, "Extra"], f"<ModuleDefs>{module}</ModuleDefs>"
    )
    of_a, of_c = "_P-14_R-14", _in_module(1, 1, 14)
    assert _find(app, _SYN, of_a) == (["_P-28_R-28", of_c], [])
    assert _find(app, _SYN, of_a, _P__27_R__27="1") == ([of_c], ["Channel B"])


@pytest.mark.parametrize("general_page", [False, True])
@pytest.mark.parametrize("in_channel", [False, True])
def test_the_next_scene_of_an_output_is_no_channel(
    in_channel: bool, general_page: bool
) -> None:
    # Two outputs with a setting for each of their scenes.
    def output(n: int) -> str:
        scenes = (2 * n + 1, 2 * n + 2)
        chosen = "".join(_when_0(p, _module(1, p)) for p in scenes)
        page = _page(n, f"Output {n}: Scenes", _show(*scenes) + chosen)
        if general_page:
            page = _page(10 + n, f"Output {n}: General", _show(n)) + page
        return _channel(n, f"Output {n}", page) if in_channel else page

    pages = output(1) + output(2)
    if not in_channel:
        pages = f"<ChannelIndependentBlock>{pages}</ChannelIndependentBlock>"
    scene = _module_def(1, ["Number"], _page(1, "Scene", _show(1, module=1), 1))
    labels = [
        "Time",
        "Time",
        *(f"Output {o}: scene {i}" for o in (1, 2) for i in (1, 2)),
    ]
    app = _application(pages, labels, f"<ModuleDefs>{scene}</ModuleDefs>")
    assert _find(app, _SYN, _in_module(1, 3, 1)) == ([], ["Scene"] * 3)


def test_a_title_can_be_taken_from_a_parameter() -> None:
    # The page of the alarm has the label of a parameter as its title: wind in A, rain in B.
    def shown(module: int = 0) -> str:
        owner = f"{_SYN}_MD-{module}" if module else _SYN
        page = _page(2, "", _show(13, module=module), module)
        titled = f'TextParameterRefId="{owner}_P-14_R-14"'
        return _drive(1, module) + page.replace('Text=""', titled)

    labels = [*(f"Value {n}" for n in range(12)), "Delay"]
    module = _module_def(
        1, [*labels, "Rain"], _module_channel(1, "Channel B", shown(1))
    )
    app = _application(
        _channel(1, "Channel A", shown()) + _module(1, 1),
        [*labels, "Wind"],
        f"<ModuleDefs>{module}</ModuleDefs>",
    )
    assert _find(app, _SYN, "_P-1_R-1") == ([_in_module(1, 1, 1)], [])
    assert _find(app, _SYN, "_P-13_R-13") == ([], ["Channel B"])


def test_a_page_of_a_channel_that_got_the_value_is_not_named() -> None:
    # Each channel has two pages that look the same until a setting shows more on them.
    def channel(n: int) -> str:
        function, time, more, reserve, last = range(5 * n - 4, 5 * n + 1)

        def page(number: int, title: str, setting: int, shown: int) -> str:
            when = _when_0(setting, _show(shown)).replace('test="0"', 'test="1"')
            return _page(number, title, _show(setting) + when)

        pages = page(10 * n, "Main", time, more)
        pages += page(10 * n + 1, "Extra", reserve, last)
        general = _page(10 * n + 2, "Function", _show(function))
        return _channel(n, f"Channel {n}", general + _when_0(function, pages))

    labels = [
        label
        for n in (1, 2, 3)
        for label in (f"Function of {n}", "Time", "Object", "Time", "Reserve")
    ]
    app = _application("".join(channel(n) for n in (1, 2, 3)), labels)
    reached = ["_P-7_R-7", "_P-12_R-12"]
    of_others = {"_P__4_R__4": "1", "_P__7_R__7": "1", "_P__12_R__12": "1"}
    assert _find(app, _SYN, "_P-2_R-2", **of_others) == (reached, [])
    of_its_own = {f"_P__{n}_R__{n}": "1" for n in (7, 9, 12, 14)}
    assert _find(app, _SYN, "_P-2_R-2", **of_its_own) == (reached, [])


def test_the_modules_of_a_repeat_are_channels_of_their_own() -> None:
    labels = ["Function", "Time", "Scene"]
    repeat = f'<Repeat Id="{_SYN}_X-1" Name="R" Count="3">{_module(1, 1)}</Repeat>'
    page = _page(1, "Drive", _show(1, 2, 3))
    of_module = _page(1, "Drive", _show(1, 2, 3, module=1), 1)
    module = _module_def(1, labels, _module_channel(1, "Module", of_module))
    app = _application(
        _channel(1, "Channel A", page) + repeat,
        labels,
        f"<ModuleDefs>{module}</ModuleDefs>",
    )
    refs = ["_P-2_R-2", *(f"_MD-1_M-1_MI-{n}_P-2_R-2" for n in (1, 2, 3))]
    for ref in refs:
        assert _find(app, _SYN, ref) == ([other for other in refs if other != ref], [])


def _universal_app() -> Application:
    """Channel A with parameters of its own and two modules for B, each a shutter (0) or blinds (1).
    A has the same "Description" (P-3) in both functions."""
    shutter, blinds = ["Travel time", "Lock"], ["Slat time", "Slat position"]

    def a(number: int, *shown: int) -> str:
        return _channel(number, "Channel A", _page(number, "Drive", _show(3, *shown)))

    def when_1(parameter: int, content: str) -> str:
        return _when_0(parameter, content).replace('test="0"', 'test="1"')

    own = _when_0(1, a(1, 4, 5)) + when_1(1, a(2, 6, 7))
    of_b = _when_0(2, _module(1, 1)) + when_1(2, _module(2, 1))
    modules = "".join(
        _module_def(
            d,
            ["Description", *labels],
            _module_channel(d, title, _page(1, "Drive", _show(1, 2, 3, module=d), d)),
        )
        for d, title, labels in ((1, "Shutter", shutter), (2, "Blinds", blinds))
    )
    return _application(
        _general(_show(1, 2)) + own + of_b,
        ["Function A", "Function B", "Description", *shutter, *blinds],
        f"<ModuleDefs>{modules}</ModuleDefs>",
    )


def test_two_functions_of_a_channel_can_share_a_parameter() -> None:
    app = _universal_app()
    a, b, blinds_of_b = "_P-3_R-3", _in_module(1, 1, 1), _in_module(2, 1, 1)
    assert _find(app, _SYN, a) == ([b], [])
    assert _find(app, _SYN, b) == ([a], [])
    both = {"_P__1_R__1": "1", "_P__2_R__2": "1"}
    assert _find(app, _SYN, a, **both) == ([blinds_of_b], [])
    # A got the value: it is not named for its other function.
    assert _find(app, _SYN, blinds_of_b, **both) == ([a], [])
    # Only one of them is a blind.
    assert _find(app, _SYN, a, _P__1_R__1="1") == ([], ["Shutter"])
    assert _find(app, _SYN, b, _P__1_R__1="1") == ([], ["Channel A"])


@pytest.mark.parametrize("modules", [1, 2])
def test_a_channel_with_a_module_in_it_keeps_its_name(modules: int) -> None:
    # Three outputs with scenes that are modules. Those of the others do not show the parameter.
    shown = _show(1, module=1) + _when_0(1, _show(2, module=1), 1)
    scene = _module_def(1, ["Function", "Time"], _page(1, "Scene", shown, 1))
    outputs = "".join(
        _channel(
            o,
            f"Output {o}",
            _page(o, "Description", _show(o))
            + "".join(_module(1, 10 * o + m) for m in range(modules)),
        )
        for o in (1, 2, 3)
    )
    app = _application(outputs, ["Name"] * 3, f"<ModuleDefs>{scene}</ModuleDefs>")
    hidden = {f"_MD__1_M__{o}0_MI__1_P__1_R__1": "1" for o in (2, 3)}
    found = _find(app, _SYN, _in_module(1, 10, 2), **hidden)
    assert found == ([], ["Output 2", "Output 3"])


def test_a_channel_that_got_the_value_is_not_named_as_left_out() -> None:
    app = _abb()
    ui = DynamicUI(app.program)
    prefix = "M-0002_A-A066-14-550B_"
    ui.edit_parameters([(f"{prefix}P-214_R-214", "1")], validate=False)
    found = find_channel_targets(ui.ui(), f"{prefix}P-1685_R-1685", ui)
    assert [ref.removeprefix(prefix) for ref in found.targets] == [
        *("P-71_R-71", "P-649_R-649", "P-1167_R-1167")
    ]
    assert found.skipped == []


def test_a_submodule_reaches_the_same_one_of_the_other_modules() -> None:
    xml = _TESTS / "fixtures" / "allocator_submodule_application.xml"
    app = parse_application_xml(xml.read_bytes(), "M-00FA")[0]
    ui = DynamicUI(app.program)
    refs = [p.ref_id for p in flatten_parameters(ui.ui())]
    # Three channels with two inputs each: the second input of the first channel.
    assert len(refs) == 6
    found = find_channel_targets(ui.ui(), refs[1], ui)
    assert list(found.targets) == [refs[3], refs[5]]
    assert found.skipped == []
