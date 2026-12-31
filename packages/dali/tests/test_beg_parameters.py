"""Parameter sets, value texts and the group and scene views of B.E.G. DALI devices."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from packages.dali.tests.beg_support import empty_project, real_devices
from xknxeditor.dali.beg.blob import ParameterRow
from xknxeditor.dali.beg.catalog import ParameterDefinition
from xknxeditor.dali.beg.data.parameters import PARAMETERS
from xknxeditor.dali.beg.editing import add_virtual_devices, set_group, set_parameter
from xknxeditor.dali.beg.parameters import (
    TARGET_GROUP_KEY,
    apply_scene_items,
    device_definitions,
    device_groups,
    device_profile,
    device_scenes,
    group_text,
    group_word,
    instance_types,
    loaded_rows,
    opened_rows,
    parameter_categories,
    parameter_definitions,
    pb_target_key,
    refresh_scene_flags,
    scene_items,
    scene_key,
    scene_text,
    table_order,
    table_rows,
    validate,
    value_text,
)
from xknxeditor.dali.beg.texts import labels, text

_LOCALES = (
    Path(__file__).parents[3]
    / "packages/editor-app/src/xknxeditor/app/plugins/project/beg_dali/locales"
)


def _definition(category: int, name: str) -> ParameterDefinition:
    return next(d for d in PARAMETERS if d.category == category and d.name == name)


def test_real_parameter_sets_and_texts_match_the_stored_tables() -> None:
    for name, device in real_devices():
        assert (
            device_profile(device.device_type, device.part_number).name == device.name
        )
        if device.parameters is None:
            continue
        definitions = {d.key: d for d in device_definitions(device)}
        stored = [row.key for row in device.parameters]
        assert sorted(definitions) == sorted(stored), (name, device.id)
        rows = loaded_rows(device)
        assert [row.key for row in table_rows(device, rows)] == stored
        for row in device.parameters:
            shown = value_text(definitions[row.key], row.value)
            assert shown == row.value_text.replace(",", "."), (name, row.key)
        # Opening changes nothing but the flags of the levels that can be switched off.
        refresh_scene_flags(device, rows)
        assert opened_rows(device) == rows, (name, device.id)


def test_rule_is_chosen_by_version() -> None:
    rule = "0=0,1;20=0,2;-25=0,3;"
    assert parameter_categories(rule, 1, 9) == (0, 1)
    assert parameter_categories(rule, 2, 0) == (0, 2)
    assert parameter_categories(rule, 2, 5) == (0, 3)
    assert parameter_categories(rule, 2, 6) == (0, 2)
    assert parameter_categories("", 0, 0) == ()
    assert parameter_categories("0=x;", 0, 0) == (255,)


def test_instance_types() -> None:
    assert instance_types("0=3,1=4,") == ((0, 3), (1, 4))
    assert instance_types("0=3") == ()
    assert instance_types("x=3,0=y,") == ()


def test_profiles_by_type_and_part_number() -> None:
    assert device_profile(0).name == "Fluorescent lamp"
    assert device_profile(7).name == "Relay (DT7)"
    sensor = device_profile(101)
    assert (sensor.name, sensor.instance_info) == (
        "B.E.G. DALI-LINK Sensor",
        "0=3,1=4,",
    )
    flat = device_profile(101, 93068)
    assert flat.name == "PD11-DALI-LINK-FLAT-DE"
    # A part number may name another type; the BLE push-button coupler keeps its own.
    assert device_profile(101, 93377).device_type == 110
    assert device_profile(24, 92732).device_type == 24
    assert device_profile(300).name == text("LNG_UNKNOWN")
    assert device_profile(77).name == text("LNG_UNKNOWN")


def test_sensor_parameters_have_instance_copies_in_id_order() -> None:
    old = parameter_definitions(101, major=1)
    new = parameter_definitions(101, major=10)
    assert {d.category for d in old} >= {101, 105, 201}
    assert {d.category for d in new if d.instance is None} == {1101, 201}
    copies = [d for d in new if d.instance is not None]
    assert {d.instance for d in copies} == {0, 1}
    assert {d.category for d in copies if d.instance == 0} == {202}
    assert {d.category for d in copies if d.instance == 1} == {203}
    first = [d for d in copies if d.instance == 0]
    assert [d.id for d in first] == sorted(d.id for d in first)
    assert all(d.name.endswith("0") and d.section.endswith("0") for d in first)
    assert first[0].base_name + "0" == first[0].name
    assert first[0].base_section + "0" == first[0].section


def test_merged_categories_keep_the_first_position() -> None:
    keys = [d.key for d in parameter_definitions(7, major=1)]
    assert len(keys) == len(set(keys))
    lamp = [d.key for d in parameter_definitions(0)]
    assert keys[: len(lamp)] == lamp


def test_value_texts() -> None:
    scene = _definition(0, "LNG_PARAM_SCENE_0")
    assert value_text(scene, 101) == "Deactivated"
    assert value_text(scene, 40) == "40%"
    follow_up = _definition(19, "LNG_PARAM_FOLLOW-UP_TIME")
    assert value_text(follow_up, 3725) == "1:2:5"
    target = _definition(105, "LNG_PARAM_TARGET_GROUP")
    assert value_text(target, 16) == text("LNG_PARAM_BROADCAST")
    assert value_text(target, 3) == text("LNG_PARAM_GROUP_3")
    assert value_text(target, 40) == "40%"
    assert value_text(_definition(1, "LNG_PARAM_PROLONGTIME"), 3) == "1.5min"
    assert value_text(_definition(101, "LNG_PARAM_BURN-IN_TIME"), 7) == "7hours"
    upper = lambda value: value.upper()  # noqa: E731
    assert value_text(scene, 101, upper) == "DEACTIVATED"


def test_validation() -> None:
    target = _definition(105, "LNG_PARAM_TARGET_GROUP")
    assert validate(target, 16) is None
    assert validate(target, 17) is not None
    level = _definition(0, "LNG_PARAM_MAX_LEVEL")
    assert validate(level, 0) == "0 is outside 1..100"
    assert validate(level, 100) is None
    scene = _definition(0, "LNG_PARAM_SCENE_0")
    assert validate(scene, 101) is None
    assert validate(scene, 102) is not None


def test_table_order_sorts_sections_then_numbers() -> None:
    rows = [
        ParameterRow("B", "N10", 0),
        ParameterRow("A", "N2", 0),
        ParameterRow("B", "N9", 0),
        ParameterRow("A1", "N", 0),
        ParameterRow("A_", "N", 0),
        ParameterRow("A", "M2", 0),
    ]
    ordered = [(row.section, row.name) for row in table_order(rows)]
    assert ordered == [
        ("A", "N2"),
        ("A", "M2"),
        ("A_", "N"),
        ("A1", "N"),
        ("B", "N9"),
        ("B", "N10"),
    ]


def test_lamp_groups_and_scenes() -> None:
    project = add_virtual_devices(empty_project(), 0)
    project = set_group(project, 1, 2, True)
    project = set_group(project, 1, 5, True)
    lamp = project.gateways[0].devices[0]
    assert device_groups(lamp) == (2, 5)
    assert group_word(lamp) == 0b100100
    assert lamp.group_text == "2,5"
    assert lamp.scene_text == "*"
    project = set_parameter(project, 1, scene_key(3), 40)
    lamp = project.gateways[0].devices[0]
    assert device_scenes(lamp) == {3: 40}
    assert lamp.scene_text == "3"
    assert lamp.scenes[3].active and lamp.scenes[3].value == 40


def test_control_device_and_push_button_groups() -> None:
    project = add_virtual_devices(empty_project(), 101)
    project = add_virtual_devices(project, 102)
    sensor, coupler = project.gateways[0].devices
    assert group_text(sensor, loaded_rows(sensor)) == "BC"
    assert group_word(sensor) == 16
    assert group_text(coupler, loaded_rows(coupler)) == "BC;BC;BC;BC;"
    project = set_group(project, sensor.id, 4, True)
    project = set_group(project, coupler.id, 7, True, channel=4)
    sensor, coupler = project.gateways[0].devices
    assert device_groups(sensor) == (4,)
    assert sensor.group_text == "4"
    assert loaded_rows(sensor)[TARGET_GROUP_KEY].value == 4
    assert coupler.group_text == "BC;BC;BC;7;"
    assert group_word(coupler) == 7
    assert loaded_rows(coupler)[pb_target_key(4)].value == 7
    assert scene_text(sensor, [1]) == "*"


def test_colour_scene_items_and_back() -> None:
    project = add_virtual_devices(empty_project(), 8)
    lamp = project.gateways[0].devices[0]
    rows = loaded_rows(lamp)
    key = scene_key(1)
    rows[key] = replace(rows[key], value=50, tc_value=15, rgb_value=0x0201FF, w_value=9)
    items = scene_items(8, rows)
    assert items[1].active and not items[1].tc_enabled
    assert (items[1].tc_value, items[1].rgb_value, items[1].w_value) == (
        4000,
        "#FFFF0102",
        9,
    )
    apply_scene_items(8, rows, items)
    assert rows[key].tc_value is None
    assert rows[key].rgb_value == 0x0201FE
    items = (*items[:2], replace(items[2], active=False), *items[3:])
    apply_scene_items(8, rows, items)
    assert rows[scene_key(2)].value == 101


def test_labels_are_texts_and_translated_in_every_language() -> None:
    shown = labels()
    assert "Fluorescent lamp" in shown
    assert "" not in shown
    pattern = re.compile(r'^msgid "(.*)"$', re.MULTILINE)
    # The tab's own texts are beside them, in every UI language.
    languages = sorted(
        path.parents[1].name for path in _LOCALES.glob("*/LC_MESSAGES/beg.po")
    )
    assert languages == ["da", "de", "es", "fr", "it", "nl", "pt"]
    for language in languages:
        folder = _LOCALES / language / "LC_MESSAGES"
        assert (folder / "beg.mo").is_file()
        text_of_po = (folder / "beg.po").read_text(encoding="utf-8")
        msgids = {
            match.replace('\\"', '"').replace("\\\\", "\\")
            for match in pattern.findall(text_of_po)
        }
        assert shown <= msgids, (language, sorted(shown - msgids)[:5])


@pytest.mark.parametrize("key", ["LNG_NOT_A_KEY", "LNG_PARAM_CONVERTOR"])
def test_keys_without_text_stay_as_they_are(key: str) -> None:
    assert text(key) == key
