"""The facade product and motor of a Griesser actuator's channels through the project
service: a choice sets the settings it gives, as one undo step."""

import pytest

from editor_gui.plugins.project.griesser.strings import S
from editor_gui.plugins.project.service_mixins.griesser import griesser_refs
from editor_gui.plugins.project.tests.test_smarttouch import project_with
from packages.vendor.tests.griesser_fixtures import synthetic
from xknxeditor.vendor.griesser import (
    MOTOR,
    MOTORS,
    PRODUCT,
    find_product,
    parameter,
)
from xknxeditor.vendor.griesser.library import MOTOR_PARAMETERS, PRODUCT_PARAMETERS


@pytest.fixture
def griesser(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    yield proj, node_id
    proj.close()


def device(proj, node_id):
    found = proj.find_device_by_node_id(node_id)
    assert found is not None
    return found


def value(proj, node_id, name):
    current = device(proj, node_id)
    return current.get_param_value(griesser_refs(current)[name])


def set_value(proj, node_id, name, text):
    current = device(proj, node_id)
    ref = griesser_refs(current)[name]
    proj.set_param(current, ref, text)


def test_the_channels_start_with_the_default_product(griesser):
    proj, node_id = griesser
    assert proj.is_griesser(device(proj, node_id))
    channels = proj.griesser(node_id)
    assert [c.number for c in channels] == [1, 2]
    assert [c.description for c in channels] == ["Window 1", "Window 2"]
    first = channels[0].choice
    assert (first.library, first.product, first.text) == (
        "GENERAL",
        find_product("GENERAL", 2052),
        "",
    )
    assert (first.motor_id, first.product_changed, first.motor_changed) == (
        1,
        False,
        False,
    )
    assert [m.id for m in channels[0].motors()] == [1, 2]


def test_a_product_sets_its_settings_in_one_step(griesser):
    proj, node_id = griesser
    steps = len(proj.history())
    proj.griesser_set(node_id, [2], library="GRIESSER", product=2108)
    assert len(proj.history()) == steps + 1
    chosen = find_product("GRIESSER", 2108)
    assert chosen is not None
    assert value(proj, node_id, parameter(PRODUCT, 2)) == "GRIESSER\\2108"
    for name, v in zip(PRODUCT_PARAMETERS, chosen.values, strict=True):
        assert value(proj, node_id, parameter(name, 2)) == str(v)
    # Channel 1 keeps its own.
    assert value(proj, node_id, parameter(PRODUCT, 1)) == ""
    channel = proj.griesser(node_id)[1]
    assert channel.choice.product == chosen
    assert not channel.choice.product_changed
    # A roller shutter has only the standard motor.
    assert [m.id for m in channel.motors()] == [1]
    proj.undo()
    assert value(proj, node_id, parameter(PRODUCT, 2)) == ""


def test_a_new_product_keeps_the_motor_it_can_have(griesser):
    proj, node_id = griesser
    proj.griesser_set(node_id, [1], motor=2)
    assert value(proj, node_id, parameter(MOTOR, 1)) == "2"
    proj.griesser_set(node_id, [1], library="GRIESSER", product=2001)
    assert value(proj, node_id, parameter(MOTOR, 1)) == "2"
    # A roller shutter cannot have it: it gets the product's own.
    proj.griesser_set(node_id, [1], library="GRIESSER", product=2108)
    assert value(proj, node_id, parameter(MOTOR, 1)) == "1"
    for name, v in zip(MOTOR_PARAMETERS, MOTORS[0].values, strict=True):
        assert value(proj, node_id, parameter(name, 1)) == str(v)


def test_a_changed_setting_is_told_and_choosing_again_sets_it_anew(griesser):
    proj, node_id = griesser
    name = parameter(PRODUCT_PARAMETERS[1], 1)
    set_value(proj, node_id, name, "77")
    assert proj.griesser(node_id)[0].choice.product_changed
    proj.griesser_set(node_id, [1], library="GENERAL", product=2052)
    assert not proj.griesser(node_id)[0].choice.product_changed
    assert value(proj, node_id, parameter(PRODUCT, 1)) == "GENERAL\\2052"
    # Nothing to change: no undo step.
    steps = len(proj.history())
    proj.griesser_set(node_id, [1], library="GENERAL", product=2052)
    assert len(proj.history()) == steps


def test_a_motor_changes_only_the_motor_settings(griesser):
    proj, node_id = griesser
    proj.griesser_set(node_id, [1, 2], motor=2)
    for n in (1, 2):
        assert value(proj, node_id, parameter(MOTOR, n)) == "2"
        assert value(proj, node_id, parameter(PRODUCT, n)) == ""
        for name, v in zip(MOTOR_PARAMETERS, MOTORS[1].values, strict=True):
            assert value(proj, node_id, parameter(name, n)) == str(v)


def test_wrong_choices_are_refused(griesser):
    proj, node_id = griesser
    steps = len(proj.history())
    with pytest.raises(ValueError, match="no channel 3"):
        proj.griesser_set(node_id, [3], motor=1)
    with pytest.raises(ValueError, match=S.UNKNOWN_PRODUCT):
        proj.griesser_set(node_id, [1], library="GENERAL", product=1)
    with pytest.raises(ValueError, match=S.UNKNOWN_PRODUCT):
        proj.griesser_set(node_id, [1], product=2052)
    with pytest.raises(ValueError, match="cannot have this motor"):
        proj.griesser_set(node_id, [1], library="GRIESSER", product=2108, motor=2)
    with pytest.raises(ValueError, match=S.NOTHING_TO_CHANGE):
        proj.griesser_set(node_id, [1])
    with pytest.raises(ValueError, match=S.NO_CHANNEL):
        proj.griesser_set(node_id, [], motor=1)
    assert len(proj.history()) == steps


def test_an_unknown_product_value_is_shown_and_can_be_replaced(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT, 1), "OTHER\\5")
    choice = proj.griesser(node_id)[0].choice
    assert (choice.library, choice.product, choice.text) == ("OTHER", None, "OTHER\\5")
    assert [m.id for m in proj.griesser(node_id)[0].motors()] == [1, 2]
    proj.griesser_set(node_id, [1], motor=2)
    assert value(proj, node_id, parameter(MOTOR, 1)) == "2"
    proj.griesser_set(node_id, [1], library="GENERAL", product=2055)
    assert proj.griesser(node_id)[0].choice.product == find_product("GENERAL", 2055)
    assert value(proj, node_id, parameter(MOTOR, 1)) == "1"


def test_another_device_is_no_actuator(griesser):
    proj, _node_id = griesser
    assert not proj.is_griesser(None)
    with pytest.raises(ValueError, match=S.NOT_AN_ACTUATOR):
        proj.griesser(10**6)


def test_a_hidden_channel_is_left_out(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter("PID_KANAL_SICHTBAR", 2), "0")
    assert [c.number for c in proj.griesser(node_id)] == [1]
    with pytest.raises(ValueError, match="no channel 2"):
        proj.griesser_set(node_id, [2], motor=2)
    with pytest.raises(ValueError, match="no channel 2"):
        proj.griesser_copy(node_id, 1, [2])


def test_a_hidden_product_is_only_set_again_where_it_is(griesser):
    proj, node_id = griesser
    with pytest.raises(ValueError, match=S.UNKNOWN_PRODUCT):
        proj.griesser_set(node_id, [1], library="GRIESSER", product=2066)
    set_value(proj, node_id, parameter(PRODUCT, 1), "GRIESSER\\2066")
    proj.griesser_set(node_id, [1], library="GRIESSER", product=2066)
    assert not proj.griesser(node_id)[0].choice.product_changed
    with pytest.raises(ValueError, match=S.UNKNOWN_PRODUCT):
        proj.griesser_set(node_id, [1, 2], library="GRIESSER", product=2066)
    steps = len(proj.history())
    with pytest.raises(ValueError, match=S.UNKNOWN_PRODUCT):
        proj.griesser_copy(node_id, 1, [2])
    assert len(proj.history()) == steps
    assert value(proj, node_id, parameter(PRODUCT, 2)) == ""


def test_a_copy_gives_the_channel_as_it_is_in_one_step(griesser):
    proj, node_id = griesser
    proj.griesser_set(node_id, [1], library="GRIESSER", product=2001, motor=2)
    set_value(proj, node_id, parameter("PID_PR_WIPPDAUER", 1), "8")
    set_value(proj, node_id, parameter(MOTOR, 1), "99")
    steps = len(proj.history())
    proj.griesser_copy(node_id, 1, [1, 2])
    assert len(proj.history()) == steps + 1
    assert value(proj, node_id, parameter(PRODUCT, 2)) == "GRIESSER\\2001"
    assert value(proj, node_id, parameter("PID_PR_WIPPDAUER", 2)) == "8"
    # An unknown motor is copied as it is, not replaced.
    assert value(proj, node_id, parameter(MOTOR, 2)) == "99"
    proj.undo()
    assert value(proj, node_id, parameter(PRODUCT, 2)) == ""
    with pytest.raises(ValueError, match="no channel 7"):
        proj.griesser_copy(node_id, 7, [1])
