"""The configuration of a B.E.G. DALI KNX gateway as the project service reads and changes it:
the gateway, its DALI devices with their parameters, groups and scenes, the check of the
application's "Device" parameters against the binding, and each change as one undo step."""

import dataclasses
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
from xknxeditor.dali.beg.blob import parse_blob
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
    assert czech.name == "Target group"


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


def test_device_numbers_on_hardware_2(gateway):
    proj, node_id = gateway
    project = gateway_project()
    hardware_2 = dataclasses.replace(project.gateways[0], hw_version="2.0")
    store(proj, node_id, dataclasses.replace(project, gateways=(hardware_2,)))

    sensor = _device(proj, node_id, 3)
    assert (
        sensor.highest_device_number,
        _device(proj, node_id, 1).highest_device_number,
    ) == (15, 63)
    with pytest.raises(ValueError, match="from 0 to 15"):
        proj.beg_dali_set_device_number(node_id, 3, 16)
    # Control devices have numbers of their own: the lamp's 0 is free for the sensor.
    proj.beg_dali_set_device_number(node_id, 3, 0)
    assert _device(proj, node_id, 3).device_number == 0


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
        assert (found.value, found.text) in [(c.value, c.text) for c in found.choices]
        return found.value, found.text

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
