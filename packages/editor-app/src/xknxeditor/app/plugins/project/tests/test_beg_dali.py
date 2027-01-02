"""The configuration of a B.E.G. DALI KNX gateway as the project service reads and changes it:
the gateway, its DALI devices with their parameters, groups and scenes, the check of the
application's "Device" parameters against the binding, and each change as one undo step."""

import dataclasses
import json
import zipfile
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from packages.dali.tests.beg_support import FIXTURES, fixture
from xknxeditor.app.i18n import set_locale
from xknxeditor.app.plugins.project.beg_dali.strings import S
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service_mixins.beg_dali import (
    BLOB_NAME,
    is_beg_dali,
)
from xknxeditor.app.plugins.project.tests.beg_dali_support import (
    APPLICATION_ID,
    DEVICE_REFS,
    TYPE_REFS,
    beg_project,
    gateway_project,
    set_values,
    store,
    stored,
    synthetic,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import current
from xknxeditor.dali.beg import editing
from xknxeditor.dali.beg.blob import Project, parse_blob, serialize_blob
from xknxeditor.dali.beg.parameters import MASK
from xknxeditor.prod import parse_application_xml

_MAX_LEVEL = "LNG_PARAM_VALUELNG_PARAM_MAX_LEVEL"
_TARGET_GROUP = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_TARGET_GROUP"


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    proj, node_id = beg_project(tmp_path, monkeypatch)
    yield proj, node_id
    proj.close()


@pytest.fixture
def configured(gateway):
    proj, node_id = gateway
    store(proj, node_id, gateway_project())
    return proj, node_id


def _device(proj, node_id, dali_device: int):
    return next(d for d in proj.beg_dali(node_id).devices if d.id == dali_device)


def _parameter(proj, node_id, dali_device: int, key: str):
    return next(
        p for p in _device(proj, node_id, dali_device).parameters if p.key == key
    )


def _blob(proj, node_id) -> bytes | None:
    return proj.device_binary_data(current(proj, node_id), BLOB_NAME)


@pytest.mark.parametrize(
    ("app_id", "expected"),
    [
        ("M-00C8_A-7401-10-DCDD", True),
        ("M-00C8_A-7401-10-D0BF", True),
        ("M-00C8_A-7405-10-DD7F", True),
        ("M-00C8_A-7405-12-10BC", True),
        # A version the binding check does not know is still the gateway.
        ("M-00C8_A-7405-13-0000", True),
        # Gateways of the app the editor does not handle, and another manufacturer's.
        ("M-00C8_A-7415-10-0000", False),
        ("M-0001_A-7405-12-10BC", False),
        (None, False),
    ],
)
def test_the_gateways(app_id: str | None, expected: bool) -> None:
    app = None if app_id is None else SimpleNamespace(id=app_id)
    assert is_beg_dali(cast(Any, SimpleNamespace(app=app))) is expected
    assert is_beg_dali(None) is False


def test_a_gateway_without_a_configuration(gateway):
    proj, node_id = gateway

    summary = proj.beg_dali(node_id)

    assert (summary.stored, summary.error) == (False, None)
    assert summary.model == summary.name == "DA64-230/KNX REG"
    assert summary.hardware_version == "1.2"
    assert summary.devices == ()
    assert len(summary.scene_names) == 16
    assert (summary.binding_checked, summary.mismatches) == (True, ())


def test_the_devices_of_a_configuration(configured):
    proj, node_id = configured

    summary = proj.beg_dali(node_id)

    assert summary.stored
    assert [
        (d.id, d.role, d.device_type, d.device_number, d.short_address)
        for d in summary.devices
    ] == [
        (1, "lamp", 0, 0, None),
        (2, "lamp", 8, None, None),
        (3, "control", 101, None, None),
        (4, "push_button", 102, None, None),
    ]
    lamp, colour, sensor, coupler = summary.devices
    assert lamp.type_name == "Fluorescent lamp"
    assert {d.highest_device_number for d in summary.devices} == {63}
    assert (lamp.groups, lamp.scenes) == ((), (None,) * 16)
    assert (sensor.scenes, coupler.channels) == ((), 4)
    assert colour.virtual
    level = _parameter(proj, node_id, 1, _MAX_LEVEL)
    assert (level.kind, level.value, level.text) == ("number", 100, "100%")
    assert (level.section, level.name, level.minimum, level.maximum) == (
        "Value",
        "Max Level",
        1,
        100,
    )
    target = _parameter(proj, node_id, 3, _TARGET_GROUP)
    assert target.kind == "choice"
    assert target.choices[0].text == "Group 0"
    assert target.text == "Broadcast"
    kinds = {p.kind for d in summary.devices for p in d.parameters}
    assert kinds == {"choice", "switch", "level", "number"}


def test_instance_parameters_are_named_by_their_instance(configured):
    proj, node_id = configured

    sections = {p.section for p in _device(proj, node_id, 3).parameters}

    assert {"Motion Sensor 0", "Light Sensor 1"} <= sections
    assert not any(s.startswith("LNG_") for s in sections)


def test_texts_in_the_language_of_the_editor(configured):
    proj, node_id = configured
    try:
        set_locale("de")
        german = _parameter(proj, node_id, 3, _TARGET_GROUP)
        # The app has no texts in Czech: English then.
        set_locale("cs")
        czech = _parameter(proj, node_id, 3, _TARGET_GROUP)
    finally:
        set_locale("en")
    assert german.name == "Ziel-Gruppe"
    # A label in English is in title case, as the editor's own.
    assert czech.name == "Target Group"
    assert czech.section == "Basic Settings"


def test_the_binding_against_the_application_parameters(configured):
    proj, node_id = configured
    # The lamp is bound to device number 0, which the parameters leave off.
    assert proj.beg_dali(node_id).mismatches == (0,)

    set_values(proj, node_id, {DEVICE_REFS[0]: "1"})
    assert proj.beg_dali(node_id).mismatches == ()

    # Device number 1 is on without a device, and device number 0 a colour lamp.
    set_values(proj, node_id, {DEVICE_REFS[1]: "1", TYPE_REFS[0]: "2"})
    assert proj.beg_dali(node_id).mismatches == (0, 1)


def test_an_application_whose_parameters_are_not_known(tmp_path, monkeypatch):
    proj, node_id = beg_project(
        tmp_path, monkeypatch, synthetic("M-00C8_A-7405-13-0000")
    )
    try:
        store(proj, node_id, gateway_project())
        summary = proj.beg_dali(node_id)
    finally:
        proj.close()
    assert (summary.binding_checked, summary.mismatches) == (False, ())
    assert len(summary.devices) == 4


def test_another_device_is_refused(tmp_path, monkeypatch):
    proj, node_id = beg_project(
        tmp_path, monkeypatch, synthetic("M-00C8_A-7415-10-0000")
    )
    try:
        with pytest.raises(ValueError, match=S.NOT_A_GATEWAY):
            proj.beg_dali(node_id)
        with pytest.raises(ValueError, match=S.NOT_A_GATEWAY):
            proj.beg_dali_set_location(node_id, 1, "Hall")
    finally:
        proj.close()


def test_a_configuration_with_a_device_that_is_no_object(gateway):
    proj, node_id = gateway
    root = json.loads(serialize_blob(gateway_project()))
    devices = root["Project"][0]["Devices"][0]["devices"]
    root["Project"][0]["Devices"][0]["devices"] = [devices[0], "lamp"]
    data = json.dumps(root).encode()
    store(proj, node_id, data)

    summary = proj.beg_dali(node_id)

    assert summary.error is not None and "device 1 is not an object" in summary.error
    # Saving it would lose the device.
    with pytest.raises(ValueError, match="cannot be read"):
        proj.beg_dali_set_gateway(node_id, name="Hall")
    assert _blob(proj, node_id) == data


def test_an_unreadable_configuration(gateway):
    proj, node_id = gateway
    store(proj, node_id, b'{"Project":[]}')

    summary = proj.beg_dali(node_id)

    assert summary.stored
    assert summary.error
    assert summary.devices == ()
    with pytest.raises(ValueError, match="cannot be read"):
        proj.beg_dali_set_gateway(node_id, name="Hall")
    assert _blob(proj, node_id) == b'{"Project":[]}'


# -- changes ---------------------------------------------------------------------------


def _undone(proj, node_id, before: bytes | None) -> None:
    """The change was one undo step: undoing it restores the configuration."""
    assert _blob(proj, node_id) != before
    assert proj.undo()
    assert _blob(proj, node_id) == before


def test_a_parameter(configured):
    proj, node_id = configured
    before = _blob(proj, node_id)

    proj.beg_dali_set_parameter(node_id, 1, _MAX_LEVEL, 80)

    level = _parameter(proj, node_id, 1, _MAX_LEVEL)
    assert (level.value, level.text) == (80, "80%")
    assert "80%" in str(
        stored(proj, node_id).gateways[0].devices[0].fields["parameters"]
    )
    _undone(proj, node_id, before)
    assert _parameter(proj, node_id, 1, _MAX_LEVEL).value == 100


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        (_MAX_LEVEL, 0, "outside 1..100"),
        ("LNG_PARAM_VALUELNG_PARAM_FADE_TIME", 99, "is not one of"),
        ("LNG_NOT_A_KEY", 1, "has no parameter"),
    ],
)
def test_a_refused_parameter(configured, key: str, value: int, reason: str):
    proj, node_id = configured
    before = _blob(proj, node_id)

    with pytest.raises(ValueError, match=reason):
        proj.beg_dali_set_parameter(node_id, 1, key, value)

    assert _blob(proj, node_id) == before


def test_an_unknown_dali_device(configured):
    proj, node_id = configured
    with pytest.raises(ValueError, match="no device 9"):
        proj.beg_dali_set_location(node_id, 9, "Hall")


def test_the_groups_of_a_lamp(configured):
    proj, node_id = configured
    before = _blob(proj, node_id)

    proj.beg_dali_set_group(node_id, 1, 3, True)
    proj.beg_dali_set_group(node_id, 1, 5, True)

    assert _device(proj, node_id, 1).groups == (3, 5)
    assert _parameter(proj, node_id, 1, "LNG_PARAM_GROUPLNG_PARAM_GROUP_3").value == 1
    proj.beg_dali_set_group(node_id, 1, 3, False)
    assert _device(proj, node_id, 1).groups == (5,)
    for _ in range(2):
        proj.undo()
    _undone(proj, node_id, before)


def test_a_control_device_sends_to_one_group(configured):
    proj, node_id = configured

    proj.beg_dali_set_group(node_id, 3, 4, True)
    proj.beg_dali_set_group(node_id, 3, 7, True)
    assert _device(proj, node_id, 3).groups == (7,)

    # Taken out of a group it does not send to, nothing changes.
    proj.beg_dali_set_group(node_id, 3, 4, False)
    assert _device(proj, node_id, 3).groups == (7,)
    proj.beg_dali_set_group(node_id, 3, 7, False)
    assert _device(proj, node_id, 3).groups == ()
    assert _parameter(proj, node_id, 3, _TARGET_GROUP).text == "Broadcast"


def test_a_push_button_channel_sends_to_one_group(configured):
    proj, node_id = configured

    proj.beg_dali_set_group(node_id, 4, 2, True, channel=3)

    assert _device(proj, node_id, 4).groups == (2,)
    target = "LNG_PARAM_PB3LNG_PARAM_TARGET_ADDRESS"
    assert _parameter(proj, node_id, 4, target).value == 2
    with pytest.raises(ValueError, match="needs a channel"):
        proj.beg_dali_set_group(node_id, 4, 2, True)
    with pytest.raises(ValueError, match="no group 16"):
        proj.beg_dali_set_group(node_id, 1, 16, True)


def test_the_scenes_of_a_lamp(configured):
    proj, node_id = configured
    before = _blob(proj, node_id)

    proj.beg_dali_set_scene(node_id, 2, 4, 40)

    assert _device(proj, node_id, 2).scenes[4] == 40
    scene = _parameter(proj, node_id, 2, "LNG_PARAM_SCENELNG_PARAM_SCENE_4")
    assert (scene.kind, scene.value, scene.text) == ("level", 40, "40%")
    proj.beg_dali_set_scene(node_id, 2, 4, None)
    assert _device(proj, node_id, 2).scenes[4] is None
    assert _parameter(proj, node_id, 2, scene.key).value == MASK
    proj.undo()
    _undone(proj, node_id, before)


def test_scenes_are_refused_for_other_devices(configured):
    proj, node_id = configured
    with pytest.raises(ValueError, match="has no scenes"):
        proj.beg_dali_set_scene(node_id, 3, 0, 50)
    with pytest.raises(ValueError, match=r"outside 0\.\.100"):
        proj.beg_dali_set_scene(node_id, 1, 0, 101)


def test_the_location(configured):
    proj, node_id = configured
    before = _blob(proj, node_id)

    proj.beg_dali_set_location(node_id, 3, "Hall")

    assert _device(proj, node_id, 3).location == "Hall"
    assert "Location: Hall" in str(stored(proj, node_id).gateways[0].devices[2].fields)
    _undone(proj, node_id, before)


def test_the_device_number(configured):
    proj, node_id = configured
    before = _blob(proj, node_id)

    proj.beg_dali_set_device_number(node_id, 3, 1)

    assert _device(proj, node_id, 3).device_number == 1
    # The app counts from 1.
    assert stored(proj, node_id).gateways[0].devices[2].device_number == 2
    # The application's parameters are not changed: device number 1 is off there.
    assert proj.beg_dali(node_id).mismatches == (0, 1)
    _undone(proj, node_id, before)


def test_a_device_number_is_released(configured):
    proj, node_id = configured

    proj.beg_dali_set_device_number(node_id, 1, None)

    assert _device(proj, node_id, 1).device_number is None
    assert proj.beg_dali(node_id).mismatches == ()


@pytest.mark.parametrize(
    ("number", "reason"),
    [
        (64, S.NUMBER_RANGE.format(maximum=63)),
        (-1, S.NUMBER_RANGE.format(maximum=63)),
        # The lamp has device number 0.
        (0, S.NUMBER_TAKEN.format(number=0, device="Fluorescent lamp")),
    ],
)
def test_a_refused_device_number(configured, number: int, reason: str):
    proj, node_id = configured
    before = _blob(proj, node_id)
    lamp = _device(proj, node_id, 1)
    assert lamp.name == "Fluorescent lamp"

    with pytest.raises(ValueError) as refused:
        proj.beg_dali_set_device_number(node_id, 2, number)

    assert str(refused.value) == reason
    assert _blob(proj, node_id) == before


def test_the_hardware_version_is_the_applications(gateway):
    proj, node_id = gateway
    project = gateway_project()
    claimed = dataclasses.replace(project.gateways[0], hw_version="2.0")
    store(proj, node_id, dataclasses.replace(project, gateways=(claimed,)))

    # Application 7405 is hardware 1.2, whose devices share the device numbers.
    assert proj.beg_dali(node_id).hardware_version == "1.2"
    assert _device(proj, node_id, 3).highest_device_number == 63
    taken = S.NUMBER_TAKEN.format(number=0, device="Fluorescent lamp")
    with pytest.raises(ValueError) as refused:
        proj.beg_dali_set_device_number(node_id, 3, 0)
    assert str(refused.value) == taken
    proj.beg_dali_set_location(node_id, 3, "Hall")
    assert stored(proj, node_id).gateways[0].hw_version == "1.2"


# -- channel 1 and the operating mode of the sensor -------------------------------------

_CHANNEL = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_ENABLE_CH1"
_MODE = "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_MASTER_OPERATING_MODE"


def _shown(proj, node_id, key: str) -> tuple[int, int, str, bool]:
    """Stored and shown value, text and whether it can be changed."""
    p = _parameter(proj, node_id, 3, key)
    return p.value, p.shown_value, p.text, p.enabled


def _choice(proj, node_id, key: str, value: int) -> str:
    choices = _parameter(proj, node_id, 3, key).choices
    return next(c.text for c in choices if c.value == value)


def test_channel_1_and_the_operating_mode(configured):
    proj, node_id = configured
    on, off = (_choice(proj, node_id, _CHANNEL, v) for v in (0, 3))
    modes = [_choice(proj, node_id, _MODE, v) for v in range(3)]

    proj.beg_dali_set_parameter(node_id, 3, _MODE, 1)
    # Channel 1 stores the mode and shows it as on.
    assert _shown(proj, node_id, _CHANNEL) == (1, 0, on, True)
    assert _shown(proj, node_id, _MODE) == (1, 1, modes[1], True)
    # Choosing "on" again keeps the mode.
    proj.beg_dali_set_parameter(node_id, 3, _CHANNEL, 0)
    assert _shown(proj, node_id, _MODE)[0] == 1

    proj.beg_dali_set_parameter(node_id, 3, _CHANNEL, 3)
    assert _shown(proj, node_id, _CHANNEL) == (3, 3, off, True)
    # No mode while the channel is off, which the mode cannot be changed in.
    assert _shown(proj, node_id, _MODE) == (3, 3, off, False)
    with pytest.raises(ValueError, match="while channel 1 is off"):
        proj.beg_dali_set_parameter(node_id, 3, _MODE, 2)

    proj.beg_dali_set_parameter(node_id, 3, _CHANNEL, 0)
    assert _shown(proj, node_id, _MODE) == (0, 0, modes[0], True)
    proj.beg_dali_set_parameter(node_id, 3, _MODE, 2)
    assert _shown(proj, node_id, _CHANNEL) == (2, 0, on, True)
    assert _shown(proj, node_id, _MODE) == (2, 2, modes[2], True)


# -- units ---------------------------------------------------------------------------------


def _emergency_light(proj, node_id, key: str):
    """A parameter of an emergency light added to the configuration (id 5)."""
    device = next(d for d in proj.beg_dali(node_id).devices if d.device_type == 1)
    return next(p for p in device.parameters if p.key.endswith(key))


def test_values_are_shown_with_their_units(gateway):
    proj, node_id = gateway
    store(proj, node_id, editing.add_virtual_devices(gateway_project(), 1))

    assert _emergency_light(proj, node_id, "FTINTERVAL").text == "7 days"
    assert _emergency_light(proj, node_id, "DTINTERVAL").text == "52 weeks"
    brightness = _parameter(
        proj, node_id, 3, "LNG_PARAM_COMMON_PARAMETERSLNG_PARAM_SET_VALUE_BRIGHTNESS"
    )
    assert (brightness.value, brightness.text) == (2500, "2500Lux")
    interval = _emergency_light(proj, node_id, "FTINTERVAL")
    proj.beg_dali_set_parameter(node_id, 5, interval.key, 1)
    try:
        set_locale("de")
        german = _emergency_light(proj, node_id, "FTINTERVAL").text
    finally:
        set_locale("en")
    assert (_emergency_light(proj, node_id, "FTINTERVAL").text, german) == (
        "1 day",
        "1 Tag",
    )


# -- a configuration under the name of older versions of the app --------------------------

_OLDER = f"{BLOB_NAME}_1.1.1"


def _names(proj, node_id) -> set[str]:
    return {row.name for row in current(proj, node_id).binary_data}


def test_a_configuration_under_the_older_name(gateway):
    proj, node_id = gateway
    proj.persist_device_blob(
        current(proj, node_id), _OLDER, serialize_blob(gateway_project())
    )

    summary = proj.beg_dali(node_id)
    assert summary.stored and len(summary.devices) == 4

    # The first change stores it under the name of today's app, in one step.
    steps = len(proj.history())
    proj.beg_dali_set_location(node_id, 3, "Hall")
    assert len(proj.history()) == steps + 1
    assert _names(proj, node_id) == {BLOB_NAME}
    assert [d.location for d in proj.beg_dali(node_id).devices] == ["", "", "Hall", ""]
    proj.undo()
    assert _names(proj, node_id) == {_OLDER}
    assert _device(proj, node_id, 3).location == ""


def test_an_older_name_of_another_address_is_not_the_configuration(gateway):
    proj, node_id = gateway
    proj.persist_device_blob(
        current(proj, node_id), f"{BLOB_NAME}_1.1.9", serialize_blob(gateway_project())
    )
    assert not proj.beg_dali(node_id).stored


def _place(proj, node_id) -> tuple[int, int, int]:
    """The ids of the area, the line and the segment the gateway is on."""
    return next(
        (area.id, line.id, segment.id)
        for area in proj._svc.topology(proj._pid, 0).areas
        for line in area.lines
        for segment in line.segments
        if segment.id == proj._svc.device_placement(proj._pid, node_id).segment_id
    )


def _other_line(proj, node_id) -> int:
    line = proj.create_line(_place(proj, node_id)[0], 5)
    assert line is not None
    return line


def _to_another_line(proj, node_id) -> None:
    line = _other_line(proj, node_id)
    segment = next(
        ln.segments[0].id
        for area in proj._svc.topology(proj._pid, 0).areas
        for ln in area.lines
        if ln.id == line
    )
    proj.move_device_to_segment(node_id, segment)


def _with_its_line(proj, node_id) -> None:
    area = proj.create_area(7)
    assert proj.move_line(_place(proj, node_id)[1], area) is None


def _with_its_segment(proj, node_id) -> None:
    line = _other_line(proj, node_id)
    segment = proj.add_segment(_place(proj, node_id)[1])
    proj.move_device_to_segment(node_id, segment)
    assert proj.move_segment(segment, line) is None


_NEW_ADDRESS = {
    "typed": lambda p, n: p.set_device_individual_address(n, "1.1.1", "1.1.44"),
    "another line": _to_another_line,
    "line moved": _with_its_line,
    "segment moved": _with_its_segment,
    "line renumbered": lambda p, n: p.set_topology_address(
        "line", _place(p, n)[1], "9"
    ),
    "area renumbered": lambda p, n: p.set_topology_address(
        "area", _place(p, n)[0], "9"
    ),
    "parked": lambda p, n: p.park_device(n),
    "off its line": lambda p, n: p.unlink_device(n),
}


@pytest.mark.parametrize("way", _NEW_ADDRESS)
def test_a_new_address_keeps_a_configuration_under_the_older_name(gateway, way: str):
    proj, node_id = gateway
    _put(proj, node_id, _OLDER, _located("Own"), ref_id="R-7", do_not_copy=True)
    assert current(proj, node_id).individual_address == "1.1.1"

    _NEW_ADDRESS[way](proj, node_id)

    assert current(proj, node_id).individual_address != "1.1.1"
    assert _device(proj, node_id, 3).location == "Own"
    assert _entries(proj, node_id) == {BLOB_NAME: ("R-7", True)}
    # The address and the name are one undo step.
    proj.undo()
    assert current(proj, node_id).individual_address == "1.1.1"
    assert _entries(proj, node_id) == {_OLDER: ("R-7", True)}
    assert _device(proj, node_id, 3).location == "Own"
    proj.redo()
    assert current(proj, node_id).individual_address != "1.1.1"
    assert _device(proj, node_id, 3).location == "Own"
    # The first change keeps what was set up.
    proj.beg_dali_set_location(node_id, 1, "Hall")
    assert [d.location for d in proj.beg_dali(node_id).devices] == [
        "Hall",
        "",
        "Own",
        "",
    ]


def test_a_new_address_leaves_the_configuration_in_use(gateway):
    proj, node_id = gateway
    _put(proj, node_id, _OLDER, _located("Older"))
    _put(proj, node_id, BLOB_NAME, _located("Today"))

    proj.set_device_individual_address(node_id, "1.1.1", "1.1.44")

    assert _device(proj, node_id, 3).location == "Today"
    assert _names(proj, node_id) == {BLOB_NAME, _OLDER}


def test_an_empty_entry_gives_way_to_the_configuration(gateway):
    proj, node_id = gateway
    _put(proj, node_id, _OLDER, _located("Own"))
    proj._svc.upsert_device_binary_data(proj._pid, node_id, BLOB_NAME, b"")
    proj._bump()

    proj.set_device_individual_address(node_id, "1.1.1", "1.1.44")

    assert _device(proj, node_id, 3).location == "Own"
    proj.undo()
    assert _names(proj, node_id) == {BLOB_NAME, _OLDER}
    assert _device(proj, node_id, 3).location == "Own"


def test_a_new_address_does_not_take_over_the_entry_of_another_gateway(gateway):
    proj, node_id = gateway
    _put(proj, node_id, _STALE, _located("Stale"))

    proj.set_device_individual_address(node_id, "1.1.1", "1.1.44")

    assert not proj.beg_dali(node_id).stored
    assert _names(proj, node_id) == {_STALE}


def test_a_copy_after_a_new_address_has_the_configuration(gateway):
    proj, node_id = gateway
    _put(proj, node_id, _STALE, _located("Stale"))
    _put(proj, node_id, _OLDER, _located("Own"))
    proj.set_device_individual_address(node_id, "1.1.1", "1.1.44")

    (copy,) = proj.clone_device(node_id)

    assert _device(proj, copy, 3).location == "Own"
    assert _names(proj, copy) == {BLOB_NAME}


_STALE = f"{BLOB_NAME}_1.1.9"


def _put(proj, node_id, name: str, project: Project, **row: Any) -> None:
    """Stores ``project`` under ``name`` with the fields ``row`` of its entry."""
    proj._svc.upsert_device_binary_data(
        proj._pid, node_id, name, serialize_blob(project), **row
    )
    proj._bump()


def _located(location: str) -> Project:
    return editing.set_location(gateway_project(), 3, location)


def _entries(proj, node_id) -> dict[str, tuple[str, bool]]:
    return {
        row.name: (row.ref_id, row.do_not_copy)
        for row in current(proj, node_id).binary_data
    }


def test_the_configuration_of_the_gateways_own_address_is_read_and_copied(gateway):
    proj, node_id = gateway
    # That of another gateway, out of date, comes first.
    _put(proj, node_id, _STALE, _located("Stale"))
    _put(proj, node_id, _OLDER, _located("Own"))
    assert _device(proj, node_id, 3).location == "Own"

    (copy,) = proj.clone_device(node_id)

    assert _device(proj, copy, 3).location == "Own"


def test_a_configuration_the_gateway_does_not_read_is_not_copied(gateway):
    proj, node_id = gateway
    _put(proj, node_id, _STALE, gateway_project())

    (copy,) = proj.clone_device(node_id)

    assert current(proj, copy).individual_address != "1.1.9"
    assert not proj.beg_dali(copy).stored
    assert not any(name.startswith(BLOB_NAME) for name in _names(proj, copy))


def test_an_out_of_date_configuration_does_not_keep_a_paste_out(gateway):
    proj, node_id = gateway
    (target,) = proj.clone_device(node_id)
    assert current(proj, target).individual_address != "1.1.9"
    _put(proj, target, _STALE, _located("Stale"))
    store(proj, node_id, _located("Source"))
    clip = proj.copy_device_config(node_id)
    assert clip is not None

    proj.paste_device_config(target, clip)

    assert _device(proj, target, 3).location == "Source"


def test_a_configuration_not_to_copy_stays_so_under_todays_name(gateway):
    proj, node_id = gateway
    _put(proj, node_id, _OLDER, gateway_project(), ref_id="R-7", do_not_copy=True)
    lost, on_lost = _told()
    (copy,) = proj.clone_device(node_id, on_lost=on_lost)
    assert not proj.beg_dali(copy).stored
    assert lost == [M.COPY_LOST_PLUGIN_DATA.format(name=_OLDER)]

    proj.beg_dali_set_location(node_id, 3, "Hall")

    assert _entries(proj, node_id) == {BLOB_NAME: ("R-7", True)}
    (second,) = proj.clone_device(node_id)
    assert not proj.beg_dali(second).stored
    proj.undo()
    proj.undo()
    assert _entries(proj, node_id) == {_OLDER: ("R-7", True)}


def test_the_value_shown_changes_nothing(gateway):
    proj, node_id = gateway
    for name in (_OLDER, BLOB_NAME):
        _put(proj, node_id, name, gateway_project())
        entries, steps = _entries(proj, node_id), proj.steps_key()
        data = proj.device_binary_data(current(proj, node_id), name)

        proj.beg_dali_set_parameter(node_id, 1, _MAX_LEVEL, 100)

        assert (proj.steps_key(), _entries(proj, node_id)) == (steps, entries)
        assert proj.device_binary_data(current(proj, node_id), name) == data


# -- copies of the gateway -------------------------------------------------------------------


def _found(project: Project) -> Project:
    """The lamp was found on the bus: it has a short address and a serial number."""
    gateway = project.gateways[0]
    lamp = dataclasses.replace(
        gateway.devices[0], short_address=12, serial0=99, virtual=False
    )
    devices = (lamp, *gateway.devices[1:])
    return dataclasses.replace(
        project, gateways=(dataclasses.replace(gateway, devices=devices),)
    )


def _told():
    lost: list[str] = []
    return lost, lambda _device, what: lost.append(what)


def _for_the_copy(proj, copy: int) -> None:
    """The configuration a copy has: its own address, the lamp not found yet."""
    gateway = stored(proj, copy).gateways[0]
    assert gateway.address == current(proj, copy).individual_address != "1.1.1"
    lamp = gateway.devices[0]
    assert (lamp.short_address, lamp.serial0, lamp.virtual) == (255, 0, True)
    # What was set up stays.
    assert (lamp.device_number, len(gateway.devices)) == (1, 4)


def test_a_copy_of_a_gateway(gateway):
    proj, node_id = gateway
    store(proj, node_id, _found(gateway_project()))
    before = _blob(proj, node_id)
    steps = len(proj.history())
    lost, on_lost = _told()

    (copy,) = proj.clone_device(node_id, on_lost=on_lost)

    _for_the_copy(proj, copy)
    assert lost == [M.COPY_LOST_DALI_DEVICES]
    assert _blob(proj, node_id) == before
    assert len(proj.history()) == steps + 1
    proj.undo()
    assert proj.find_device_by_node_id(copy) is None


def test_a_copy_of_a_configuration_under_the_older_name(gateway):
    proj, node_id = gateway
    proj.persist_device_blob(
        current(proj, node_id), _OLDER, serialize_blob(gateway_project())
    )
    lost, on_lost = _told()

    (copy,) = proj.clone_device(node_id, on_lost=on_lost)

    assert _names(proj, copy) == {BLOB_NAME}
    assert len(proj.beg_dali(copy).devices) == 4
    assert lost == []


def test_a_configuration_pasted_onto_a_gateway_without_one(gateway):
    proj, node_id = gateway
    (target,) = proj.clone_device(node_id)
    store(proj, node_id, _found(gateway_project()))
    clip = proj.copy_device_config(node_id)
    assert clip is not None
    lost, on_lost = _told()

    proj.paste_device_config(target, clip, on_lost=on_lost)

    _for_the_copy(proj, target)
    assert lost == [M.COPY_LOST_DALI_DEVICES]
    proj.undo()
    assert _blob(proj, target) is None


def test_a_gateway_keeps_its_configuration_when_another_is_pasted(gateway):
    proj, node_id = gateway
    (target,) = proj.clone_device(node_id)
    store(proj, node_id, _found(gateway_project()))
    store(proj, target, editing.set_location(gateway_project(), 3, "Own"))
    own = _blob(proj, target)
    clip = proj.copy_device_config(node_id)
    assert clip is not None
    lost, on_lost = _told()

    proj.paste_device_config(target, clip, on_lost=on_lost)

    assert _blob(proj, target) == own
    assert lost == [M.COPY_LOST_PLUGIN_DATA.format(name=BLOB_NAME)]


def test_the_gateway(configured):
    proj, node_id = configured
    before = _blob(proj, node_id)

    proj.beg_dali_set_gateway(node_id, name="Floor 1", description="Lights")

    summary = proj.beg_dali(node_id)
    assert (summary.name, summary.description) == ("Floor 1", "Lights")
    _undone(proj, node_id, before)


def test_the_first_change_stores_a_configuration(gateway):
    proj, node_id = gateway

    proj.beg_dali_set_gateway(node_id, description="Hall")

    summary = proj.beg_dali(node_id)
    assert (summary.stored, summary.description, summary.devices) == (True, "Hall", ())
    # The gateway's individual address goes with it, as the app keeps it.
    assert stored(proj, node_id).gateways[0].address == "1.1.1"
    _undone(proj, node_id, None)
    assert not proj.beg_dali(node_id).stored


def test_a_change_to_the_same_value_is_no_step(configured):
    proj, node_id = configured
    proj.beg_dali_set_location(node_id, 3, "Hall")
    steps = proj.steps_key()

    proj.beg_dali_set_location(node_id, 3, "Hall")

    assert proj.steps_key() == steps


# -- the configuration of a real gateway (DI-16 of the project, application 7405-12) ----


def _real_application():
    fixture("DA64-230-KNX-DALI-2_93338_2026.knxprod")
    path = FIXTURES / "DA64-230-KNX-DALI-2_93338_2026.knxprod"
    with zipfile.ZipFile(path) as archive:
        xml = archive.read(f"M-00C8/{APPLICATION_ID}.xml")
    return parse_application_xml(xml, "M-00C8")[0]


def test_a_real_configuration(tmp_path, monkeypatch):
    blob = fixture("gateway_7405_12.json")
    proj, node_id = beg_project(tmp_path, monkeypatch, _real_application())
    try:
        store(proj, node_id, blob)
        summary = proj.beg_dali(node_id)
        assert (summary.name, summary.description) == (
            "DA64-230/KNX REGxxxx",
            "wqwwwsadsadsa",
        )
        assert [d.device_type for d in summary.devices] == [0, 0, 1, 6, 8, 101]
        assert summary.devices[5].location == "dfsfdsfds"
        regulation = "LNG_PARAM_MULTI_CHANNALSLNG_PARAM_BOARD_OUTPUT_TYPE"
        label = _parameter(proj, node_id, 6, regulation).name
        assert label == "Regulation (Blackboard Light)"
        # Nothing is bound, and the parameters leave every device number off.
        assert (summary.binding_checked, summary.mismatches) == (True, ())

        proj.beg_dali_set_scene(node_id, 1, 0, 30)

        changed = stored(proj, node_id).gateways[0]
        assert changed.devices[1:] == parse_blob(blob).gateways[0].devices[1:]
        assert _device(proj, node_id, 1).scenes[0] == 30
    finally:
        proj.close()


def _found_lamp(proj, node_id) -> None:
    """The first lamp of the configuration is on the line of the gateway."""
    project = gateway_project()
    gateway = project.gateways[0]
    lamp = replace(gateway.devices[0], short_address=7, serial0=1234, virtual=False)
    gateway = replace(gateway, mac="MAC", devices=(lamp, *gateway.devices[1:]))
    store(proj, node_id, replace(project, gateways=(gateway,)))


def test_a_copy_of_the_gateway_has_the_plan_but_not_the_lamps_found(gateway):
    proj, node_id = gateway
    _found_lamp(proj, node_id)
    lost: list[str] = []
    copy = proj.clone_device(node_id, on_lost=lambda _name, what: lost.append(what))[0]
    assert lost == [M.COPY_LOST_DALI_DEVICES]
    (copied,) = stored(proj, copy).gateways
    assert copied.address == current(proj, copy).individual_address != "1.1.1"
    assert copied.mac == ""
    assert (copied.devices[0].short_address, copied.devices[0].serial0) == (255, 0)
    assert copied.devices[0].device_number == 1
    # The source keeps its own.
    assert stored(proj, node_id).gateways[0].devices[0].short_address == 7


def test_a_gateway_keeps_its_own_configuration_when_one_is_pasted(gateway):
    proj, node_id = gateway
    store(proj, node_id, gateway_project())
    target = proj.clone_device(node_id)[0]
    _found_lamp(proj, target)
    # The source has its lamp on device number 0, the target on 1.
    set_values(proj, node_id, {DEVICE_REFS[0]: "1", DEVICE_REFS[1]: "0"})
    proj.beg_dali_set_device_number(target, 1, 1)
    set_values(proj, target, {DEVICE_REFS[0]: "0", DEVICE_REFS[1]: "1"})
    assert proj.beg_dali(target).mismatches == ()
    before = stored(proj, target)
    lost: list[str] = []
    clip = proj.copy_device_config(node_id)
    assert proj.paste_device_config(
        target, clip, on_lost=lambda _name, what: lost.append(what)
    )[0]
    assert stored(proj, target) == before
    assert proj.beg_dali(target).mismatches == ()
    assert lost == [M.COPY_LOST_PLUGIN_DATA.format(name="BegDaliKnxGateway")]


def test_a_configuration_that_cannot_be_read_is_not_copied(gateway):
    proj, node_id = gateway
    store(proj, node_id, b"{}")
    lost: list[str] = []
    copy = proj.clone_device(node_id, on_lost=lambda _name, what: lost.append(what))[0]
    assert lost == [M.COPY_LOST_PLUGIN_DATA.format(name="BegDaliKnxGateway")]
    assert not proj.beg_dali(copy).stored


def test_the_channel_and_the_mode_a_sensor_keeps_in_one_value(configured):
    proj, node_id = configured
    section = "LNG_PARAM_COMMON_PARAMETERS"
    channel = f"{section}LNG_PARAM_ENABLE_CH1"
    mode = f"{section}LNG_PARAM_MASTER_OPERATING_MODE"

    def shown(key: str) -> tuple[int, str]:
        found = _parameter(proj, node_id, 3, key)
        # Each value shown is one of the choices.
        shown = (found.shown_value, found.text)
        assert shown in [(c.value, c.text) for c in found.choices]
        return shown

    active = shown(channel)
    proj.beg_dali_set_parameter(node_id, 3, mode, 1)
    assert shown(channel) == active
    assert shown(mode)[0] == 1
    proj.beg_dali_set_parameter(node_id, 3, channel, 3)
    assert shown(mode) == shown(channel) != active


def test_a_level_that_is_not_set_is_no_percentage(configured):
    proj, node_id = configured
    key = next(
        p.key
        for p in _device(proj, node_id, 2).parameters
        if p.kind == "level" and "SYSFAIL" in p.key
    )
    proj.beg_dali_set_parameter(node_id, 2, key, MASK)
    level = _parameter(proj, node_id, 2, key)
    assert level.value == MASK and "101" not in level.text
