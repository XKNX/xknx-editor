"""find_channel_targets on real products: a value set for all channels only ever reaches the same
parameter of the other channels, also of channels set to something else."""

from __future__ import annotations

import zipfile
from functools import cache
from pathlib import Path

import pytest

from xknxeditor.prod import Application, load, parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui.channel_parameters import (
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


def test_one_of_several_modules_of_a_channel_reaches_only_its_counterpart() -> None:
    app = _scene_app(own_labels=False)
    found = _find(app, _SYN, "_MD-1_M-12_MI-1_P-1_R-1")
    assert found == (["_MD-1_M-22_MI-1_P-1_R-1"], [])


def test_modules_without_a_clear_counterpart_are_left_out() -> None:
    # The two pages differ in a label, so nothing tells which scene of B belongs to which of A.
    app = _scene_app(own_labels=True)
    assert _find(app, _SYN, "_MD-1_M-12_MI-1_P-1_R-1") == ([], [])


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
