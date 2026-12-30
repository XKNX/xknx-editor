"""Edits of a B.E.G. DALI gateway project."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import cast

import pytest

from packages.dali.tests.beg_support import empty_project, fixture
from xknxeditor.dali.beg.blob import (
    BOM,
    Gateway,
    JsonValue,
    Project,
    device_to_json,
    dumps,
    parse_blob,
    serialize_blob,
    serialize_rows,
)
from xknxeditor.dali.beg.editing import (
    BegEditError,
    add_virtual_devices,
    apply_device_file,
    bind_device_number,
    copy_parameters,
    delete_device,
    device_file,
    display_name,
    find_device,
    for_another_gateway,
    max_device_number,
    new_device,
    new_project,
    set_group,
    set_location,
    set_parameter,
    set_scene,
    set_scene_name,
    unbind_device_number,
    update_gateway,
    update_project,
)
from xknxeditor.dali.beg.parameters import loaded_rows, scene_key

_MAX_LEVEL = "LNG_PARAM_VALUELNG_PARAM_MAX_LEVEL"


def _lamps(count: int = 2, hw_version: str = "1.2") -> Project:
    return add_virtual_devices(empty_project(hw_version), 0, count)


@pytest.mark.parametrize(
    ("name", "batches"),
    [
        ("gateway_7405_10.json", ((8, 4), (7, 8), (102, 3))),
        ("gateway_7401_10.json", ((0, 1), (1, 1), (6, 1), (8, 1), (102, 1))),
    ],
)
def test_added_devices_match_the_ones_the_app_added(
    name: str, batches: tuple[tuple[int, int], ...]
) -> None:
    # The last device of each batch is stored with its default table.
    gateway = parse_blob(fixture(name)).gateways[0]
    stored = gateway.devices
    project = empty_project(gateway.hw_version)
    for device_type, count in batches:
        project = add_virtual_devices(project, device_type, count)
    made = project.gateways[0].devices
    assert len(made) == len(stored)
    for mine, theirs in zip(made, stored, strict=True):
        assert dumps(device_to_json(mine)) == dumps(dict(theirs.fields)), theirs.id


def test_new_sensor_uses_the_new_parameter_set() -> None:
    sensor = new_device(101, 4)
    assert sensor.name == "B.E.G. DALI-LINK Sensor"
    assert (sensor.version, sensor.instance_type) == ("10.0", "0=3,1=4,")
    assert sensor.fields["ParameterTypeList"] == [1101, 201]
    assert sensor.short_address == 255 and sensor.virtual and sensor.device_number == 0


def test_added_devices_are_numbered_after_the_highest_id() -> None:
    project = _lamps(2)
    assert [device.id for device in project.gateways[0].devices] == [1, 2]
    project = delete_device(project, 1)
    project = add_virtual_devices(project, 7)
    assert [device.id for device in project.gateways[0].devices] == [2, 3]
    with pytest.raises(BegEditError):
        delete_device(project, 1)


@pytest.mark.parametrize(
    ("hw_version", "existing", "device_type", "count", "allowed"),
    [
        ("1.1", 63, 102, 1, True),
        ("1.1", 63, 0, 2, False),
        ("2.0", 64, 101, 16, True),
        ("2.0", 0, 101, 17, False),
        ("2.0", 64, 0, 1, False),
        ("2.1", 0, 102, 1, False),
        ("2.2", 0, 101, 1, False),
        ("2.2", 0, 0, 64, True),
    ],
)
def test_device_limits(
    hw_version: str, existing: int, device_type: int, count: int, allowed: bool
) -> None:
    project = empty_project(hw_version)
    if existing:
        project = add_virtual_devices(project, 0, existing)
    if allowed:
        project = add_virtual_devices(project, device_type, count)
        assert len(project.gateways[0].devices) == existing + count
    else:
        with pytest.raises(BegEditError):
            add_virtual_devices(project, device_type, count)


def test_only_offered_types_can_be_added() -> None:
    with pytest.raises(BegEditError, match="cannot be added"):
        add_virtual_devices(empty_project(), 2)
    with pytest.raises(BegEditError, match="outside"):
        add_virtual_devices(empty_project(), 0, 0)
    with pytest.raises(BegEditError, match="no gateway"):
        add_virtual_devices(empty_project(), 0, gateway=1)


def test_set_parameter_validates_and_writes_the_table() -> None:
    project = set_parameter(_lamps(1), 1, _MAX_LEVEL, 80)
    lamp = find_device(project, 1)
    row = next(row for row in lamp.parameters or () if row.key == _MAX_LEVEL)
    assert (row.value, row.value_text) == (80, "80%")
    assert loaded_rows(lamp)[_MAX_LEVEL].value == 80
    with pytest.raises(BegEditError, match="outside"):
        set_parameter(project, 1, _MAX_LEVEL, 0)
    with pytest.raises(BegEditError, match="no parameter"):
        set_parameter(project, 1, "LNG_PARAM_VALUELNG_NOPE", 1)
    with pytest.raises(BegEditError, match="no device"):
        set_parameter(project, 9, _MAX_LEVEL, 80)
    again = parse_blob(serialize_blob(project))
    assert loaded_rows(find_device(again, 1))[_MAX_LEVEL].value == 80


def test_groups_and_scenes_are_checked() -> None:
    project = add_virtual_devices(_lamps(1), 102)
    with pytest.raises(BegEditError, match="no group"):
        set_group(project, 1, 16, True)
    with pytest.raises(BegEditError, match="needs a channel"):
        set_group(project, 2, 1, True)
    with pytest.raises(BegEditError, match="has no scenes"):
        set_scene(project, 2, 0, 50)
    with pytest.raises(BegEditError, match="outside"):
        set_scene(project, 1, 0, 101)
    with pytest.raises(BegEditError, match="no scene"):
        set_scene(project, 1, 16, 1)
    project = set_scene(project, 1, 4, 30)
    assert find_device(project, 1).scene_text == "4"
    project = set_scene(project, 1, 4, None)
    lamp = find_device(project, 1)
    assert lamp.scene_text == "*"
    assert loaded_rows(lamp)[scene_key(4)].value == 101


def test_removing_a_control_device_group_sends_to_all_again() -> None:
    project = add_virtual_devices(empty_project(), 101)
    project = set_group(project, 1, 3, True)
    project = set_group(project, 1, 2, False)
    assert find_device(project, 1).group_text == "3"
    project = set_group(project, 1, 3, False)
    assert find_device(project, 1).group_text == "BC"


def test_project_gateway_and_scene_names() -> None:
    project = update_project(
        empty_project(),
        name="Hall",
        customer="C",
        integrator_company="I",
        integrator_person="P",
        programming_version="1",
        description="D",
        date=datetime(2026, 12, 30, 8, 5, 1),
    )
    assert project.date == "2026-12-30 08:05:01"
    assert (project.name, project.customer, project.description) == ("Hall", "C", "D")
    assert update_project(project).date == project.date
    project = update_gateway(project, name="GW", description="desc", address="1.1.9")
    gateway = project.gateways[0]
    assert (gateway.name, gateway.description, gateway.address) == (
        "GW",
        "desc",
        "1.1.9",
    )
    project = set_scene_name(project, 15, "Evening")
    assert project.gateways[0].scene_names[15] == "Evening"
    with pytest.raises(BegEditError, match="comma"):
        set_scene_name(project, 0, "a,b")
    with pytest.raises(BegEditError, match="no scene"):
        set_scene_name(project, 16, "x")
    names = parse_blob(serialize_blob(project)).gateways[0].scene_names
    assert names[15] == "Evening" and len(names) == 16


def test_binding_takes_a_free_number_only() -> None:
    project = bind_device_number(_lamps(2), 1, 5)
    lamp = find_device(project, 1)
    assert lamp.device_number == 5
    assert lamp.fields["DisplayName"] == display_name(lamp)
    assert display_name(lamp).startswith("D4 - Fluorescent lamp (A255 V0.0")
    with pytest.raises(BegEditError, match="taken"):
        bind_device_number(project, 2, 5)
    with pytest.raises(BegEditError, match="outside"):
        bind_device_number(project, 2, 65)
    assert bind_device_number(project, 1, 5) == project
    project = unbind_device_number(project, 1)
    assert find_device(project, 1).device_number == 0
    assert find_device(bind_device_number(project, 2, 5), 2).device_number == 5


def test_location_shows_in_the_display_name() -> None:
    project = set_location(_lamps(1), 1, "Hall")
    lamp = find_device(project, 1)
    assert lamp.location == "Hall"
    assert str(lamp.fields["DisplayName"]).endswith("Location: Hall)")


def test_copy_parameters_with_and_without_groups() -> None:
    project = set_group(_lamps(3), 1, 6, True)
    project = set_parameter(project, 1, _MAX_LEVEL, 70)
    project = set_scene(project, 1, 2, 20)
    copied = copy_parameters(project, 1, [2])
    target = find_device(copied, 2)
    assert loaded_rows(target)[_MAX_LEVEL].value == 70
    assert target.group_text == "6"
    assert target.scene_text == "2"
    assert target.scenes[2].value == 20
    without = copy_parameters(project, 1, [3], groups=False)
    target = find_device(without, 3)
    assert loaded_rows(target)[_MAX_LEVEL].value == 70
    assert target.group_text == ""
    other = add_virtual_devices(project, 7)
    with pytest.raises(BegEditError, match="another type"):
        copy_parameters(other, 1, [4])


def test_device_file_export_and_import() -> None:
    project = set_parameter(_lamps(2), 1, _MAX_LEVEL, 60)
    project = set_scene(project, 1, 7, 33)
    data = device_file(project, 1)
    assert data.startswith(b"\xef\xbb\xbf")
    project = set_location(project, 2, "Kept")
    imported = apply_device_file(project, 2, data)
    target = find_device(imported, 2)
    assert loaded_rows(target)[_MAX_LEVEL].value == 60
    assert target.scene_text == "7"
    assert (target.location, target.id) == ("Kept", 2)
    relay = add_virtual_devices(project, 7)
    with pytest.raises(BegEditError, match="does not match"):
        apply_device_file(relay, 3, data)


def test_real_device_file_can_be_imported() -> None:
    data = fixture("lamp.dali")
    project = apply_device_file(_lamps(1), 1, data)
    assert find_device(project, 1).parameters is not None


@pytest.mark.parametrize(
    ("application", "name", "main_type", "hw_version"),
    [
        ("M-00C8_A-7401-10-DCDD", "DA64-230/KNX REG", 2, "1.1"),
        ("M-00C8_H-20190201-1_HP-7405-12-10BC", "DA64-230/KNX REG", 2, "1.2"),
        ("M-00C8_A-7415-10-0000", "DA-SM-DUO-230/KNX REG DALI-2", 3, "2.1"),
        ("M-00C8_A-7416-10-0000", "LNG_MENU_GATEWAY_MINI", 4, "2.2"),
    ],
)
def test_new_project_for_a_gateway(
    application: str, name: str, main_type: int, hw_version: str
) -> None:
    project = new_project(application, "1.1.20", datetime(2026, 12, 30, 9, 0, 0))
    assert (project.id, project.name, project.date) == (
        "0",
        "Project",
        "2026-12-30 09:00:00",
    )
    gateway = project.gateways[0]
    assert (gateway.name, gateway.main_type, gateway.hw_version) == (
        name,
        main_type,
        hw_version,
    )
    assert gateway.address == "1.1.20" and gateway.online and not gateway.devices
    assert parse_blob(serialize_blob(project)) == project


def test_new_project_needs_a_known_gateway() -> None:
    with pytest.raises(BegEditError, match=r"no B\.E\.G\. DALI gateway"):
        new_project("M-00C8_A-7403-10-0000", "1.1.1", datetime(2026, 1, 1))


def test_colour_values_survive_later_edits() -> None:
    project = add_virtual_devices(empty_project(), 8, 2)
    data = json.loads(device_file(project, 1).decode().removeprefix(BOM))
    data["SceneItems"][1].update(IsActive=True, SceneValue=50, SceneTcValue=3200)
    imported = apply_device_file(project, 1, json.dumps(data).encode())
    assert loaded_rows(find_device(imported, 1))[scene_key(1)].tc_value == 3200
    edited = set_group(imported, 1, 3, True)
    assert loaded_rows(find_device(edited, 1))[scene_key(1)].tc_value == 3200
    copied = copy_parameters(edited, 1, [2])
    assert loaded_rows(find_device(copied, 2))[scene_key(1)].tc_value == 3200


def test_lamp_limits_follow_edits() -> None:
    project = set_parameter(_lamps(1), 1, "LNG_PARAM_VALUELNG_PARAM_MIN_LEVEL", 30)
    assert find_device(project, 1).min_level == 30
    project = set_parameter(project, 1, _MAX_LEVEL, 20)
    lamp = find_device(project, 1)
    assert lamp.min_level == 20
    assert loaded_rows(lamp)["LNG_PARAM_VALUELNG_PARAM_MIN_LEVEL"].value == 20
    colour = add_virtual_devices(empty_project(), 8)
    colour = set_parameter(
        colour, 1, "LNG_PARAM_VALUELNG_PARAM_PHYSICAL_WARM_COLOR", 6535
    )
    lamp = find_device(colour, 1)
    assert (lamp.tc_min, lamp.tc_max) == (6500, 6500)


def test_linked_parameters_are_edited_together() -> None:
    project = add_virtual_devices(empty_project(), 101)
    report = "LNG_PARAM_ADVANCED1_PARAMETERSLNG_PARAM_MOTION_REPORT_TIME"
    instance = "LNG_PARAM_MOTION_PARAMETERS0LNG_PARAM_INSTANCE_REPORT_TIME0"
    project = set_parameter(project, 1, report, 45)
    rows = loaded_rows(find_device(parse_blob(serialize_blob(project)), 1))
    assert (rows[report].value, rows[instance].value) == (45, 45)
    project = set_parameter(project, 1, instance, 50)
    assert loaded_rows(find_device(project, 1))[report].value == 50
    common = "LNG_PARAM_COMMON_PARAMETERS"
    project = set_parameter(project, 1, common + "LNG_PARAM_ENABLE_CH1", 3)
    rows = loaded_rows(find_device(project, 1))
    assert rows[common + "LNG_PARAM_MASTER_OPERATING_MODE"].value == 3


def _scene_row(project: Project, device_id: int, scene: int) -> tuple[int, int]:
    device = find_device(project, device_id)
    row = next(r for r in device.parameters or () if r.key == scene_key(scene))
    assert device.scenes[scene].active == (row.scene_active == 1)
    return row.value, row.scene_active


def test_scene_flag_follows_the_scene_level() -> None:
    project = set_scene(_lamps(2), 1, 2, 40)
    assert _scene_row(project, 1, 2) == (40, 1)
    # Later edits that rebuild the table keep the flag, also after a reload.
    project = parse_blob(serialize_blob(set_group(project, 1, 3, True)))
    assert _scene_row(project, 1, 2) == (40, 1)
    project = set_parameter(project, 1, _MAX_LEVEL, 80)
    assert _scene_row(project, 1, 2) == (40, 1)
    copied = copy_parameters(project, 1, [2])
    assert _scene_row(copied, 2, 2) == (40, 1)
    project = set_scene(project, 1, 2, None)
    assert _scene_row(project, 1, 2) == (101, 0)


def _device_file_json(project: Project, device_id: int) -> dict[str, JsonValue]:
    return json.loads(device_file(project, device_id).decode().removeprefix(BOM))


def _scenes_of(data: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    scenes = data["SceneItems"]
    assert isinstance(scenes, list)
    return [item for item in scenes if isinstance(item, dict)]


def test_device_file_needs_a_scene_list() -> None:
    project = _lamps(1)
    data = _device_file_json(project, 1)
    del data["SceneItems"]
    with pytest.raises(BegEditError, match="list of 16 scenes"):
        apply_device_file(project, 1, json.dumps(data).encode())


def _no_fields(scenes: list[dict[str, JsonValue]]) -> None:
    scenes[:] = [{} for _ in scenes]


def _fifteen(scenes: list[dict[str, JsonValue]]) -> None:
    del scenes[15]


def _numbers_swapped(scenes: list[dict[str, JsonValue]]) -> None:
    scenes[0]["Num"], scenes[1]["Num"] = 1, 0


def _flag_as_text(scenes: list[dict[str, JsonValue]]) -> None:
    scenes[4]["IsActive"] = "true"


def _level_as_text(scenes: list[dict[str, JsonValue]]) -> None:
    scenes[4]["SceneValue"] = "40"


def _level_too_high(scenes: list[dict[str, JsonValue]]) -> None:
    scenes[4].update(IsActive=True, SceneValue=150)


def _name_missing(scenes: list[dict[str, JsonValue]]) -> None:
    del scenes[4]["UserName"]


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (_no_fields, "scene 0 of the device file has no valid Header"),
        (_fifteen, "list of 16 scenes"),
        (_numbers_swapped, "scene 0 of the device file has the number 1"),
        (_flag_as_text, "scene 4 of the device file has no valid IsActive"),
        (_level_as_text, "scene 4 of the device file has no valid SceneValue"),
        (
            _level_too_high,
            r"scene 4 of the device file has the level 150, outside 0\.\.100",
        ),
        (_name_missing, "scene 4 of the device file has no valid UserName"),
    ],
)
def test_malformed_scene_list_is_refused(
    damage: Callable[[list[dict[str, JsonValue]]], None], message: str
) -> None:
    project = set_scene(_lamps(2), 2, 2, 40)
    data = _device_file_json(project, 1)
    scenes = _scenes_of(data)
    damage(scenes)
    data["SceneItems"] = cast("list[JsonValue]", scenes)
    with pytest.raises(BegEditError, match=message):
        apply_device_file(project, 2, json.dumps(data).encode())
    assert _scene_row(project, 2, 2) == (40, 1)


def test_colour_scene_of_a_device_file_is_checked() -> None:
    project = add_virtual_devices(empty_project(), 8, 2)
    data = _device_file_json(project, 1)
    scenes = _scenes_of(data)
    scenes[3].update(IsActive=True, SceneValue=50, SceneRgbValue="red")
    data["SceneItems"] = cast("list[JsonValue]", scenes)
    with pytest.raises(
        BegEditError, match="scene 3 of the device file has no valid colour"
    ):
        apply_device_file(project, 2, json.dumps(data).encode())
    scenes[3]["SceneRgbValue"] = "#FF102030"
    imported = apply_device_file(project, 2, json.dumps(data).encode())
    assert find_device(imported, 2).scenes[3].rgb_value == "#FF102030"
    assert _scene_row(imported, 2, 3) == (50, 1)


def _lamp_and_colour_lamp_with_ids(*ids: JsonValue | None) -> Project:
    # None leaves the id out.
    project = add_virtual_devices(add_virtual_devices(empty_project(), 0), 8)
    root = json.loads(serialize_blob(project))
    devices = root["Project"][0]["Devices"][0]["devices"]
    for device, value in zip(devices, ids, strict=True):
        if value is None:
            del device["id"]
        else:
            device["id"] = value
    return parse_blob(json.dumps(root).encode())


@pytest.mark.parametrize(
    "ids",
    [(1, 1), (2, 2), (1, None), (None, None), ("x", 2), (1.5, 2), (True, 2), (-1, 2)],
)
def test_ambiguous_device_ids_are_numbered_again(ids: tuple[JsonValue, ...]) -> None:
    project = _lamp_and_colour_lamp_with_ids(*ids)
    assert [(d.id, d.device_type) for d in project.gateways[0].devices] == [
        (1, 0),
        (2, 8),
    ]
    moved = set_location(project, 1, "Hall")
    assert [(d.device_type, d.location) for d in moved.gateways[0].devices] == [
        (0, "Hall"),
        (8, ""),
    ]
    reloaded = parse_blob(serialize_blob(moved))
    assert [d.fields["id"] for d in reloaded.gateways[0].devices] == [1, 2]
    left = delete_device(reloaded, 2)
    assert [d.device_type for d in left.gateways[0].devices] == [0]


def test_unique_device_ids_are_kept() -> None:
    project = _lamp_and_colour_lamp_with_ids(7, 3)
    assert [d.id for d in project.gateways[0].devices] == [7, 3]


def test_device_id_used_twice_in_a_built_project_cannot_be_edited() -> None:
    gateway = Gateway(name="Gateway", devices=(new_device(0, 1), new_device(8, 1)))
    project = Project(gateways=(gateway,))
    for edit in (
        lambda: set_location(project, 1, "Hall"),
        lambda: delete_device(project, 1),
        lambda: bind_device_number(project, 1, 3),
    ):
        with pytest.raises(BegEditError, match="not unique"):
            edit()


_GOTO = "LNG_PARAM_MASTER_GOTO_SCENELNG_PARAM_SCENE_{}"


def test_copy_keeps_values_the_target_does_not_allow() -> None:
    # Firmware 10.0 offers eight choices, firmware 1.0 four.
    old = replace(new_device(101, 2), major_version=1, version="1.0")
    gateway = Gateway(name="Gateway", devices=(new_device(101, 1), old))
    project = Project(gateways=(gateway,))
    kept = loaded_rows(old)[_GOTO.format(0)].value
    project = set_parameter(project, 1, _GOTO.format(0), 7)
    project = set_parameter(project, 1, _GOTO.format(1), 3 - kept)
    copied = parse_blob(serialize_blob(copy_parameters(project, 1, [2])))
    rows = loaded_rows(find_device(copied, 2))
    assert [rows[_GOTO.format(n)].value for n in range(2)] == [kept, 3 - kept]
    edited = set_parameter(copied, 2, _GOTO.format(2), 3)
    rows = loaded_rows(find_device(edited, 2))
    assert [rows[_GOTO.format(n)].value for n in range(3)] == [kept, 3 - kept, 3]


def _lamp_and_sensor(hw_version: str) -> Project:
    return add_virtual_devices(
        add_virtual_devices(empty_project(hw_version), 0, 2), 101
    )


def test_hardware_2_0_numbers_lamps_and_control_devices_separately() -> None:
    project = _lamp_and_sensor("2.0")
    gateway = project.gateways[0]
    assert max_device_number(gateway, find_device(project, 1)) == 64
    assert max_device_number(gateway, find_device(project, 3)) == 16
    project = bind_device_number(project, 1, 5)
    project = bind_device_number(project, 3, 5)
    assert [d.device_number for d in project.gateways[0].devices] == [5, 0, 5]
    with pytest.raises(BegEditError, match="taken by device 1"):
        bind_device_number(project, 2, 5)
    with pytest.raises(BegEditError, match=r"outside 1\.\.16"):
        bind_device_number(project, 3, 17)
    assert find_device(bind_device_number(project, 2, 64), 2).device_number == 64


def test_hardware_1_x_shares_the_device_numbers() -> None:
    project = bind_device_number(_lamp_and_sensor("1.2"), 1, 5)
    assert max_device_number(project.gateways[0], find_device(project, 3)) == 64
    with pytest.raises(BegEditError, match="taken by device 1"):
        bind_device_number(project, 3, 5)
    assert find_device(bind_device_number(project, 3, 64), 3).device_number == 64


def test_each_line_has_its_own_device_numbers() -> None:
    project = _lamps(2, "2.1")
    gateway = project.gateways[0]
    second = replace(gateway.devices[1], line=1)
    project = Project(
        gateways=(replace(gateway, devices=(gateway.devices[0], second)),)
    )
    project = bind_device_number(bind_device_number(project, 1, 5), 2, 5)
    assert [d.device_number for d in project.gateways[0].devices] == [5, 5]


def test_a_change_to_what_is_there_changes_nothing() -> None:
    """The colour of a scene is stored in another way when the table is written again."""
    project = set_scene(add_virtual_devices(empty_project(), 8), 1, 0, 40)
    lamp = find_device(project, 1)
    assert lamp.parameters is not None
    rows = tuple(
        replace(row, tc_value=15, rgb_value=0xFF) if row.scene_active else row
        for row in lamp.parameters
    )
    fields = {**lamp.fields, "parameters": serialize_rows(rows)}
    gateway = replace(
        project.gateways[0], devices=(replace(lamp, parameters=rows, fields=fields),)
    )
    project = replace(project, gateways=(gateway,))
    assert set_group(project, 1, 3, False) == project
    assert set_scene(project, 1, 0, 40) == project
    assert set_group(project, 1, 3, True) != project


def test_a_change_keeps_rows_that_are_not_known() -> None:
    project = set_group(add_virtual_devices(empty_project(), 101), 1, 2, True)
    lamp = find_device(project, 1)
    assert lamp.parameters is not None
    unknown = replace(
        lamp.parameters[0], section="LNG_NEW", name="LNG_NEW_1", value_text="new"
    )
    not_loaded = [
        replace(unknown, name=name)
        for name in ("LNG_PARAM_INSTANCE_TYPE", "LNG_PARAM_SET_VALUE_BRIGHTNESS1")
    ]
    rows = (*lamp.parameters, unknown, *not_loaded)
    fields = {**lamp.fields, "parameters": serialize_rows(rows)}
    gateway = replace(
        project.gateways[0], devices=(replace(lamp, parameters=rows, fields=fields),)
    )
    project = parse_blob(serialize_blob(replace(project, gateways=(gateway,))))
    changed = find_device(set_group(project, 1, 3, True), 1)
    assert changed.parameters is not None
    # The app does not load the others either.
    assert [r for r in changed.parameters if r.section == "LNG_NEW"] == [unknown]
    assert len(changed.parameters) == len(lamp.parameters) + 1


def test_a_configuration_for_another_gateway() -> None:
    project = set_location(set_scene(_lamps(2), 1, 3, 40), 1, "Hall")
    project = bind_device_number(set_group(project, 1, 2, True), 1, 5)
    planned = project.gateways[0]
    lamp = find_device(project, 1)
    on_line = replace(
        lamp,
        short_address=7,
        virtual=False,
        serial0=1234,
        random_h=9,
        fields={**lamp.fields, "serial_number": "1234", "isExisting": True},
    )
    gateway = replace(
        planned,
        address="1.1.1",
        mac="MAC",
        uuid="UUID",
        version="3.1",
        devices=(on_line, *planned.devices[1:]),
    )
    project = replace(project, gateways=(gateway,), others=({"Name": "Second"},))
    copy, found = for_another_gateway(project, "1.1.9")
    assert found and not copy.others
    (other,) = parse_blob(serialize_blob(copy)).gateways
    assert (other.address, other.mac, other.uuid, other.version) == (
        "1.1.9",
        "",
        None,
        "",
    )
    # The plan stays: parameters, groups, scenes, location and device number.
    assert device_to_json(other.devices[0]) == device_to_json(lamp)
    assert other.devices[0].device_number == 5
    # A configuration that was only planned names nothing on a line.
    assert for_another_gateway(copy, "1.1.9") == (copy, False)
