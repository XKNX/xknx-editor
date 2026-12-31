"""A test counts a difference in a parameter nobody can set as a configured change where its value
follows from a setting: a variant a setting chooses, or the result of a calculation or an Assign.
What the device keeps itself (a mark that it was downloaded) stays the device's."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

import pytest

from xknxeditor.app.plugins.project.tests import _tested_device as t
from xknxeditor.app.programming import (
    VERDICT_BENIGN,
    VERDICT_DIFFERENT,
    VERDICT_MATCH,
    PreflightClassification,
    classify_preflight,
    parameter_driven_bits,
    preflight_verdict,
    runtime_managed_addresses,
)
from xknxeditor.download.load_state import LoadState

every_mask = pytest.mark.parametrize("mask", t.MASKS)
# Where the devices of all three masks hold the parameters.
_START = 0x4400
_SCRIPT = (
    "<Script>function twice(input, output) { output.detection = input.mode * 2 + 1; }\n"
    "function unused(input, output) { /* one way { only } */ // }\n }</Script>"
)


def _hidden(name: str) -> dict[str, str]:
    """The parameter ``name`` as one nobody can set."""
    return {f'Name="{name}"': f'Name="{name}" Access="None"'}


def _segment(mask: str) -> str:
    return f"{t.APP}_RS-04-00000" if mask == "MV-07B0" else f"{t.APP}_AS-P"


def _mode_not_stored(mask: str) -> dict[str, str]:
    """The mode only chooses the parameters: the device keeps no copy of it, and it shows no
    group object."""
    return {
        f'<Memory CodeSegment="{_segment(mask)}" Offset="0" BitOffset="0" />': "",
        f'<ComObjectRefRef RefId="{t.object_ref(4)}" />': "",
    }


_VARIANTS = _hidden("Time") | _hidden("Level")
_MARK = _hidden("Detection")


def _computed(function: str, back: str) -> dict[str, str]:
    """The hidden parameter is computed from the mode by ``function``, the mode from it by
    ``back``."""
    calculation = (
        f'<ParameterCalculations><ParameterCalculation Id="{t.APP}_PC-1" Name="PC-1" '
        f'Language="JavaScript" LRTransformationFunc="{function}" '
        f'RLTransformationFunc="{back}">'
        f'<LParameters><ParameterRefRef RefId="{t.MODE}" AliasName="mode" /></LParameters>'
        f'<RParameters><ParameterRefRef RefId="{t.HIDDEN}" AliasName="detection" />'
        "</RParameters></ParameterCalculation></ParameterCalculations>"
    )
    name = f'<ParameterRefRef RefId="{t.NAME}" />'
    return _MARK | {
        name: f'{name}<ParameterRefRef RefId="{t.HIDDEN}" />',
        "</ParameterRefs>\n        <ComObjectTable": f"</ParameterRefs>{calculation}"
        "\n        <ComObjectTable",
        "</Static>\n      <ModuleDefs>": f"{_SCRIPT}</Static>\n      <ModuleDefs>",
    }


async def _test(
    mask: str,
    changed: Mapping[str, str],
    in_device: Mapping[str, str] | None = None,
    octets: Mapping[int, int] | None = None,
    device_written: frozenset[int] = frozenset(),
) -> tuple[str, PreflightClassification]:
    """The result of a test on a device that holds the application with the settings
    ``in_device`` (the project has the defaults) but for ``octets``, by their offset."""
    app = t.application(mask, changed)
    bus = t.loaded(mask, t.image_of(t.device_with(mask, in_device, app)))
    bus.memory.update({_START + at: octet for at, octet in (octets or {}).items()})
    bus.load_states.update(dict.fromkeys(t.OBJECT_TYPES, LoadState.LOADED))
    device = t.device_with(mask, app=app)
    report = await t.tested(device, bus, mask)
    report = replace(report, device_written=report.device_written | device_written)
    classes = classify_preflight(
        report, runtime_managed_addresses(device), parameter_driven_bits(device)
    )
    return preflight_verdict(report, classes), classes


def _counts(classes: PreflightClassification) -> tuple[int, int, int]:
    return classes.config_bytes, classes.default_bytes, classes.runtime_bytes


@every_mask
async def test_a_variant_a_setting_chooses_is_configuration(mask: str) -> None:
    # The device is a dimmer: its level (7) lies in the first octet of the run time (00 05).
    # The second octet is the run time's alone, so nothing tells it from a mark of the device.
    changed = _VARIANTS | _mode_not_stored(mask)
    verdict, classes = await _test(mask, changed, {t.MODE: "1"})
    assert verdict == VERDICT_DIFFERENT
    assert _counts(classes) == (1, 0, 1)


@every_mask
async def test_a_variant_without_another_one_stays_the_devices(mask: str) -> None:
    # The same octets, with the level elsewhere in the union's place: nothing shares the first.
    changed = _VARIANTS | {
        f'ParameterType="{t.APP}_PT-Byte" Offset="0"': f'ParameterType="{t.APP}_PT-Byte" '
        'Offset="1"'
    }
    verdict, classes = await _test(mask, changed, octets={2: 0x11})
    assert verdict == VERDICT_BENIGN
    assert _counts(classes) == (0, 0, 1)


@every_mask
async def test_the_result_of_a_calculation_is_configuration(mask: str) -> None:
    changed = _computed("twice", "unused") | _mode_not_stored(mask)
    verdict, classes = await _test(mask, changed, {t.MODE: "1"})
    assert verdict == VERDICT_DIFFERENT
    # The result (3 in the device), and the level in place of the run time, which are both
    # settings.
    assert _counts(classes) == (3, 0, 0)


@every_mask
async def test_a_calculation_that_does_nothing_writes_nothing(mask: str) -> None:
    changed = _computed("unused", "unused") | _mode_not_stored(mask)
    verdict, classes = await _test(mask, changed, octets={4: 0})
    assert verdict == VERDICT_BENIGN
    assert _counts(classes) == (0, 0, 1)


@every_mask
async def test_what_an_assign_writes_is_configuration(mask: str) -> None:
    assign = f'<Assign TargetParamRefRef="{t.HIDDEN}" Value="33" />'
    changed = (
        _MARK | _mode_not_stored(mask) | {'<when test="1">': f'<when test="1">{assign}'}
    )
    verdict, classes = await _test(mask, changed, {t.MODE: "1"})
    assert verdict == VERDICT_DIFFERENT
    # The assigned value, and the level in place of the run time, which are both settings.
    assert _counts(classes) == (3, 0, 0)


@every_mask
async def test_hidden_parameters_on_bits_of_their_own_stay_the_devices(
    mask: str,
) -> None:
    # As in M-0009_A-C00C-13: the mark is bit 7 of its octet, another hidden parameter bit 6.
    changed = _hidden("Mode") | _hidden("Lamp")
    verdict, classes = await _test(mask, changed, octets={0: 0x90})
    assert verdict == VERDICT_BENIGN
    assert _counts(classes) == (0, 0, 1)


@every_mask
async def test_a_mark_beside_variants_that_are_not_in_use_stays_the_devices(
    mask: str,
) -> None:
    # Two variants share a bit of the mark's octet, but no setting chooses one of them now: the
    # download writes only the mark there.
    segment = _segment(mask)
    variants = "".join(
        f'<Parameter Id="{t.APP}_P-{n}" Name="V{n}" Text="" Access="None" Value="1" '
        f'ParameterType="{t.APP}_PT-Bit"><Memory CodeSegment="{segment}" Offset="5" '
        'BitOffset="7" /></Parameter>'
        for n in (8, 9)
    )
    refs = "".join(
        f'<ParameterRef Id="{t.APP}_P-{n}_R-{n}" RefId="{t.APP}_P-{n}" />'
        for n in (8, 9)
    )
    chosen = "".join(
        f'<when test="{n}"><ParameterRefRef RefId="{t.APP}_P-{m}_R-{m}" /></when>'
        for n, m in ((1, 8), (2, 9))
    )
    changed = (
        _hidden("Lamp")
        | _mode_not_stored(mask)
        | {
            'Offset="0" BitOffset="3" /></Parameter><Union': (
                f'Offset="5" BitOffset="3" /></Parameter>{variants}<Union'
            ),
            "</ParameterRefs>\n        <ComObjectTable": f"{refs}</ParameterRefs>"
            "\n        <ComObjectTable",
            f'<choose ParamRefId="{t.MODE}">': f'<choose ParamRefId="{t.MODE}">{chosen}'
            f'</choose><choose ParamRefId="{t.MODE}">',
            'DownloadInvisibleParameters="DefaultValue"': 'DownloadInvisibleParameters="None"',
        }
    )
    verdict, classes = await _test(mask, changed, octets={5: 0x10})
    assert verdict == VERDICT_BENIGN
    assert _counts(classes) == (0, 0, 1)


@every_mask
async def test_a_hidden_parameter_alone_stays_the_devices(mask: str) -> None:
    verdict, classes = await _test(mask, _MARK, octets={4: 0})
    assert verdict == VERDICT_BENIGN
    assert _counts(classes) == (0, 0, 1)


@every_mask
async def test_an_octet_seen_changing_stays_the_devices(mask: str) -> None:
    changed = _VARIANTS | _mode_not_stored(mask)
    _verdict, classes = await _test(
        mask, changed, {t.MODE: "1"}, device_written=frozenset({_START + 2})
    )
    assert _counts(classes) == (0, 0, 2)


@every_mask
@pytest.mark.parametrize("mode", ["0", "1"])
async def test_the_device_as_the_project_has_it_matches(mask: str, mode: str) -> None:
    changed = _VARIANTS | _computed("twice", "unused") | _mode_not_stored(mask)
    default = {'Text="Mode" Value="0"': f'Text="Mode" Value="{mode}"'}
    verdict, classes = await _test(mask, changed | default)
    assert verdict == VERDICT_MATCH
    assert _counts(classes) == (0, 0, 0)


@every_mask
async def test_a_variant_of_a_module_instance_is_configuration(mask: str) -> None:
    # Each channel has two hidden variants at its second octet, chosen by its delay, and a mark.
    def hidden(number: int, value: int, offset: str) -> str:
        return (
            f'<Parameter Id="{t.MD}_P-{number}" Name="H{number}" Text="" Access="None" '
            f'Value="{value}" ParameterType="{t.APP}_PT-Byte">'
            f'<Memory CodeSegment="{_segment(mask)}" Offset="{offset}" BitOffset="0" '
            f'BaseOffset="{t.MD}_A-1" /></Parameter>'
        )

    refs = "".join(
        f'<ParameterRef Id="{t.MD}_P-{n}_R-{n}" RefId="{t.MD}_P-{n}" />'
        for n in (2, 3, 4)
    )
    end = "</Parameter>\n            </Parameters>"
    shown = f'<ParameterRefRef RefId="{t.MD}_P-1_R-1" />'
    changed = {
        end: f"</Parameter>{hidden(2, 21, '1')}{hidden(3, 22, '1')}{hidden(4, 23, '4')}"
        "</Parameters>",
        f'<ParameterRefs><ParameterRef Id="{t.MD}': f"<ParameterRefs>{refs}"
        f'<ParameterRef Id="{t.MD}',
        shown: f'{shown}<choose ParamRefId="{t.MD}_P-1_R-1">'
        f'<when test="10"><ParameterRefRef RefId="{t.MD}_P-2_R-2" /></when>'
        f'<when test="11"><ParameterRefRef RefId="{t.MD}_P-3_R-3" /></when></choose>'
        f'<ParameterRefRef RefId="{t.MD}_P-4_R-4" />',
    }
    # The second channel is at 18: its delay, its variant and at 22 its mark.
    second = {t.channel_parameter(2): "11"}
    verdict, classes = await _test(mask, changed, second, {22: 0})
    assert verdict == VERDICT_DIFFERENT
    assert _counts(classes) == (2, 0, 1)
