"""The Griesser actuators' product and motor libraries and the choice of a channel."""

import pytest

from packages.vendor.tests.griesser_fixtures import APPLICATIONS, product, synthetic
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.script.values import check_value
from xknxeditor.vendor.griesser import (
    LIBRARIES,
    MOTORS,
    PRODUCT,
    channels,
    choice_of,
    copied,
    edits,
    find_motor,
    find_product,
    parameter,
    product_key,
)
from xknxeditor.vendor.griesser.library import MOTOR_PARAMETERS, PRODUCT_PARAMETERS


def test_every_product_has_a_value_per_setting_and_its_motors() -> None:
    motor_ids = {m.id for m in MOTORS}
    for library in LIBRARIES:
        ids = [p.id for p in library.products]
        assert len(ids) == len(set(ids))
        for p in library.products:
            assert len(p.values) == len(PRODUCT_PARAMETERS)
            assert p.default_motor in p.motors
            assert set(p.motors) <= motor_ids
            assert set(p.hidden_settings) <= set(range(len(PRODUCT_PARAMETERS)))
    assert all(len(m.values) == len(MOTOR_PARAMETERS) for m in MOTORS)
    assert all(
        set(m.hidden_settings) <= set(range(len(MOTOR_PARAMETERS))) for m in MOTORS
    )
    assert [lib.key for lib in LIBRARIES] == ["GENERAL", "GRIESSER"]
    assert [len(lib.products) for lib in LIBRARIES] == [7, 20]


def _values(found: dict[str, str]):
    return found.get


def test_an_empty_product_is_the_default_product() -> None:
    choice = choice_of(_values({}), 1)
    assert (choice.library, choice.product) == (
        "GENERAL",
        find_product("GENERAL", 2052),
    )
    assert choice.text == ""
    # Nothing set: every setting differs from the product's.
    assert choice.product_changed


def test_a_choice_reads_back_as_set_and_tells_a_changed_setting() -> None:
    lamisol = find_product("GRIESSER", 2066)
    motor = find_motor(2)
    assert lamisol is not None and lamisol.hidden and motor is not None
    values = edits(3, motor, ("GRIESSER", lamisol))
    assert values[parameter(PRODUCT, 3)] == product_key("GRIESSER", 2066)
    assert values[parameter("PID_PR_MOTORID", 3)] == "2"
    assert values[parameter("PID_PR_MOTORTYP", 3)] == "2"
    choice = choice_of(_values(values), 3)
    assert (choice.library, choice.product, choice.motor) == (
        "GRIESSER",
        lamisol,
        motor,
    )
    assert not choice.product_changed and not choice.motor_changed
    values[parameter("PID_PR_WIPPDAUER", 3)] = "9"
    values[parameter("PID_PR_MOTORSPEEDNORMAL_RPM", 3)] = "30"
    changed = choice_of(_values(values), 3)
    assert changed.product_changed and not changed.motor_changed
    # The speed is a setting the library hides; the motor type is shown.
    values[parameter("PID_PR_MOTORTYP", 3)] = "1"
    assert choice_of(_values(values), 3).motor_changed


def test_a_hidden_setting_does_not_count_as_changed() -> None:
    general = find_product("GENERAL", 2052)
    assert general is not None and general.hidden_settings
    hidden = PRODUCT_PARAMETERS[general.hidden_settings[0]]
    motor = find_motor(1)
    assert motor is not None
    values = edits(1, motor, ("GENERAL", general))
    values[parameter(hidden, 1)] = "4321"
    assert not choice_of(_values(values), 1).product_changed


def test_only_ascii_digits_are_ids() -> None:
    choice = choice_of(
        _values(
            {parameter(PRODUCT, 1): "GENERAL\\2052\u00b2", "PID_PR_MOTORID#1": "\u0661"}
        ),
        1,
    )
    assert (choice.product, choice.motor_id, choice.motor) == (None, 0, None)


def test_a_copy_takes_the_choice_and_settings_as_they_are() -> None:
    motor = find_motor(2)
    lamisol = find_product("GRIESSER", 2001)
    assert motor is not None and lamisol is not None
    values = edits(1, motor, ("GRIESSER", lamisol))
    values[parameter("PID_PR_WIPPDAUER", 1)] = "8"
    copy = copied(_values(values), 1, 2)
    assert copy[parameter(PRODUCT, 2)] == "GRIESSER\\2001"
    assert copy[parameter("PID_PR_MOTORID", 2)] == "2"
    assert copy[parameter("PID_PR_WIPPDAUER", 2)] == "8"
    assert len(copy) == len(PRODUCT_PARAMETERS) + len(MOTOR_PARAMETERS) + 2


def test_a_motor_alone_leaves_the_product() -> None:
    motor = find_motor(1)
    assert motor is not None
    values = edits(1, motor)
    assert parameter(PRODUCT, 1) not in values
    assert not any(parameter(name, 1) in values for name in PRODUCT_PARAMETERS)
    assert len(values) == 1 + len(MOTOR_PARAMETERS)


def test_an_unknown_product_keeps_its_text() -> None:
    choice = choice_of(
        _values({parameter(PRODUCT, 1): "OTHER\\7", "PID_PR_MOTORID#1": "9"}), 1
    )
    assert (choice.library, choice.product, choice.text) == ("OTHER", None, "OTHER\\7")
    assert choice.motor is None and not choice.product_changed


def test_the_channels_are_those_with_every_parameter() -> None:
    names = [r.name for r in synthetic().program.static.parameters.choice]
    assert channels(names) == [1, 2]
    assert channels([n for n in names if n != "PID_PR_WIPPDAUER#2"]) == [1]
    assert channels(["Something#1"]) == []


@pytest.mark.parametrize("app_id", sorted(APPLICATIONS))
def test_the_libraries_fit_every_application(app_id: str) -> None:
    app = product().applications[app_id]
    dyn = DynamicUI(app.program)
    idx = dyn.indexer
    by_name: dict[str, str] = {}
    for ref_id in idx.parameter_refs:
        if (name := idx.parameter_name(ref_id)) is not None:
            by_name.setdefault(name, ref_id)
    found = channels(by_name)
    assert found == list(range(1, APPLICATIONS[app_id] + 1))
    for n in found:
        for library in LIBRARIES:
            for p in library.products:
                for name, value in edits(n, MOTORS[0], (library.key, p)).items():
                    ref = by_name[name]
                    check_value(
                        value, idx.type_of(ref), text_encoding=dyn.text_encoding
                    )
        for m in MOTORS:
            for name, value in edits(n, m).items():
                check_value(
                    value, idx.type_of(by_name[name]), text_encoding=dyn.text_encoding
                )
        # The application's defaults are the default product's settings.
        choice = choice_of(lambda name: dyn.get_value(by_name[name]), n)
        assert choice.product == find_product("GENERAL", 2052)
        assert not choice.product_changed
        # The default motor too: its settings that differ are those the library hides.
        assert choice.motor == find_motor(1)
        assert not choice.motor_changed
