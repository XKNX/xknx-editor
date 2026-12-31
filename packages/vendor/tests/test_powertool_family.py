"""Whole-image originals and validation of shared family configurations."""

import json
from dataclasses import replace

import pytest

from packages.vendor.tests.powertool_fixtures import (
    archive_cases,
    open_archive,
    reference_config,
)
from xknxeditor.vendor.numbers import float32
from xknxeditor.vendor.powertool.family import (
    FamilyConfig,
    FamilyEvaluation,
    edit,
    from_saved,
)
from xknxeditor.vendor.powertool.family_codec import compile_family
from xknxeditor.vendor.powertool.native import compile_native, dump, load

CASES = [r["case"] for r in archive_cases("family-images.zip")]
SEQUENCES = [r["case"] for r in archive_cases("family-sequences.zip")]


@pytest.mark.parametrize("case", CASES)
def test_family_original_pid(case):
    with open_archive("family-images.zip") as archive:
        config = load(reference_config(archive.read(case + "/config.json")))
        assert compile_family(config).pid == archive.read(case + "/image.pid")
        assert load(dump(config)) == config


@pytest.mark.parametrize("case", SEQUENCES)
def test_original_family_sequence(case):
    with open_archive("family-sequences.zip") as archive:
        config = load(reference_config(archive.read(case + "/config.json")))
        assert compile_family(config).pid == archive.read(case + "/image.pid")


def saved_config(case="DI-12"):
    with open_archive("host-projects.zip") as archive:
        return from_saved(archive.read(case + ".blob"))


@pytest.mark.parametrize(
    "change",
    [
        {"values": {"missing": 1}},
        {"options": {"missing": 0}},
        {"family_profile": "unknown"},
        {"values": []},
        {"bindings": {"one": "same", "two": "same"}},
        {"unexpected": 1},
    ],
)
def test_invalid_family_import(change):
    data = json.loads(dump(saved_config()))
    data.update(change)
    with pytest.raises(ValueError):
        load(json.dumps(data).encode())


def test_hidden_fields_and_unknown_flags_are_rejected():
    config = saved_config()
    state = FamilyEvaluation(config)
    hidden = next(
        n
        for n in state.nodes.values()
        if n.spec["kind"] == "parameter" and not state.property(n, "Visible")
    )
    with pytest.raises(ValueError, match=r"editable|unavailable"):
        edit(config, hidden.path, "1")
    with pytest.raises(ValueError, match="absent object"):
        compile_family(config, flags={"missing": 4})


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1e100, "wrong"])
def test_invalid_numeric_values(value):
    config = saved_config("DI-3")
    state = FamilyEvaluation(config)
    node = next(
        n for n in state.nodes.values() if n.spec.get("value_kind") == "V_FLOAT"
    )
    with pytest.raises(ValueError):
        load(dump(replace(config, values={**config.values, node.path: value})))


def test_noop_function_keeps_values():
    config = saved_config()
    state = FamilyEvaluation(config)
    channel = next(c for c in state.channels if state.active(c))
    assert edit(config, channel.path, str(config.options[channel.path])) == config


# The thermostat needs no local archive: its temperature sensor offset, a 32-bit float
# from -12.8 to 12.7, and its reference setpoint, a whole number from 10 to 40.
_OFFSET = "devices/0/attached/devices/0/channels/0/application/1/7"
_SETPOINT = "devices/0/attached/devices/0/channels/1/application/6/2/0"


def test_a_comma_is_a_decimal_separator():
    config = FamilyConfig("ObjektRTR")
    comma, point = edit(config, _OFFSET, "0,1"), edit(config, _OFFSET, "0.1")
    assert comma == point != config
    assert compile_native(comma).pid == compile_native(point).pid
    assert compile_native(comma).pid != compile_native(config).pid
    assert edit(comma, _OFFSET, "0,1") is comma


def test_entering_the_shown_default_of_a_float_changes_nothing():
    # A default such as 67076.09 is not a 32-bit float itself.
    config = FamilyConfig("ObjektRTR", values={_OFFSET: 0.1})
    assert edit(config, _OFFSET, "0.1") is config
    assert edit(config, _OFFSET, "0,10") is config
    rounded = replace(config, values={_OFFSET: float32(0.1)})
    assert edit(rounded, _OFFSET, "0,1") is rounded


@pytest.mark.parametrize("text", ["abc", "1.000,5", "1_0", "nan", ""])
def test_a_float_that_is_no_number_is_refused(text):
    with pytest.raises(ValueError, match="is not a number"):
        edit(FamilyConfig("ObjektRTR"), _OFFSET, text)


@pytest.mark.parametrize("text", ["12,8", "-12.9", "1e39", "-1e999"])
def test_a_float_outside_its_range_names_both_bounds(text):
    with pytest.raises(ValueError, match=r"from -12\.8 to 12\.7$"):
        edit(FamilyConfig("ObjektRTR"), _OFFSET, text)
    for bound in ("-12,8", "12,7"):
        assert edit(FamilyConfig("ObjektRTR"), _OFFSET, bound).values


def test_a_whole_number_takes_no_decimals_and_names_its_bounds():
    config = FamilyConfig("ObjektRTR")
    for text in ("21,5", "1_0", "abc"):
        with pytest.raises(ValueError, match="is not a whole number"):
            edit(config, _SETPOINT, text)
    with pytest.raises(ValueError, match=r"from 10 to 40$"):
        edit(config, _SETPOINT, "41")
    assert edit(config, _SETPOINT, "40").values == {_SETPOINT: 40}


def test_the_bounds_are_named_as_shown():
    # Scenes are stored from 0 to 63 and shown from 1 to 64.
    channel = "devices/0/attached/devices/0/channels/5/channels/0"
    scene = channel + "/application/31/1"
    config = edit(FamilyConfig("SmartTouch", database_code=20), channel, "1")
    for text in ("0", "65"):
        with pytest.raises(ValueError, match=r"from 1 to 64$"):
            edit(config, scene, text)
    assert FamilyEvaluation(edit(config, scene, "64")).stored(
        FamilyEvaluation(config).nodes[scene]
    ) in (63, 64)


def test_choices_that_are_no_number_are_refused():
    config = FamilyConfig("ObjektRTR")
    state = FamilyEvaluation(config)
    for path in (state.channels[0].path, next(iter(state.product_choices))):
        with pytest.raises(ValueError, match="is not a whole number"):
            edit(config, path, "x")
