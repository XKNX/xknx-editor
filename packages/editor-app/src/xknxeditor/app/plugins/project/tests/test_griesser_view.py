"""What the project service gives a user interface to show of a Griesser actuator."""

import json
from dataclasses import asdict

import pytest

from packages.vendor.tests.griesser_fixtures import synthetic
from xknxeditor.app import i18n
from xknxeditor.app.plugins.project.griesser.strings import S
from xknxeditor.app.plugins.project.griesser.view import GriesserLabels
from xknxeditor.app.plugins.project.tests.griesser_support import set_value, value
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.vendor.griesser import LIBRARIES, MOTOR, PRODUCT, parameter
from xknxeditor.vendor.griesser.library import MOTOR_PARAMETERS, PRODUCT_PARAMETERS


@pytest.fixture
def griesser(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    yield proj, node_id
    proj.close()


def options(channel):
    return [option for group in channel.product.groups for option in group.options]


def test_a_channel_shows_its_choice_and_what_it_can_have(griesser):
    proj, node_id = griesser
    view = proj.griesser_view(node_id)
    assert view.hint == S.HINT
    first, second = view.channels
    assert (first.number, first.description, first.copy_to) == (1, "Window 1", (2,))
    assert second.copy_to == (1,)
    assert first.product.text == "General: Venetian blind open"
    assert (first.product.changed, first.product.note) == (False, "")
    assert [group.label for group in first.product.groups] == ["General", "Griesser"]
    assert [(o.library, o.product) for o in options(first)] == [
        (library.key, product.id)
        for library in LIBRARIES
        for product in library.products
        if not product.hidden
    ]
    assert [(o.library, o.product) for o in options(first) if o.current] == [
        ("GENERAL", 2052)
    ]
    assert first.motor.text == "Standard"
    assert [(o.motor, o.current) for o in first.motor.options] == [
        (1, True),
        (2, False),
    ]


def test_every_offered_choice_is_accepted_and_shown(griesser):
    proj, node_id = griesser
    for offered in options(proj.griesser_view(node_id).channels[0]):
        proj.griesser_set(
            node_id, [1], library=offered.library, product=offered.product
        )
        channel = proj.griesser_view(node_id).channels[0]
        (current,) = [o for o in options(channel) if o.current]
        assert (current.library, current.product) == (offered.library, offered.product)
        assert channel.product.text.endswith(f": {offered.label}")
        assert not channel.product.changed
        for motor in channel.motor.options:
            proj.griesser_set(node_id, [1], motor=motor.motor)
            shown = proj.griesser_view(node_id).channels[0].motor
            assert (shown.text, shown.changed) == (motor.label, False)


def test_a_hidden_product_is_offered_only_where_it_is(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT, 2), "GRIESSER\\2066")
    first, second = proj.griesser_view(node_id).channels
    assert second.product.text == "Griesser: Lamisol (2066)"
    assert ("GRIESSER", 2066, True) in [
        (o.library, o.product, o.current) for o in options(second)
    ]
    assert 2066 not in [o.product for o in options(first)]
    with pytest.raises(ValueError, match="No library"):
        proj.griesser_copy(node_id, 2, second.copy_to)
    assert value(proj, node_id, parameter(PRODUCT, 1)) == ""


def test_an_unknown_product_and_motor_show_their_values(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT, 1), "OTHER\\5")
    set_value(proj, node_id, parameter(MOTOR, 1), "9")
    channel = proj.griesser_view(node_id).channels[0]
    assert channel.product.text == "Unknown (OTHER\\5)"
    assert channel.motor.text == "Unknown (9)"
    assert not any(o.current for o in (*options(channel), *channel.motor.options))
    assert [o.motor for o in channel.motor.options] == [1, 2]


def test_a_changed_setting_is_told(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT_PARAMETERS[0], 1), "7")
    set_value(proj, node_id, parameter(MOTOR_PARAMETERS[0], 2), "7")
    first, second = proj.griesser_view(node_id).channels
    assert (first.product.changed, first.product.note) == (True, S.PRODUCT_CHANGED)
    assert (second.motor.changed, second.motor.note) == (True, S.MOTOR_CHANGED)
    proj.undo()
    assert not proj.griesser_view(node_id).channels[1].motor.changed


def test_the_view_follows_the_language(griesser, monkeypatch):
    proj, node_id = griesser
    english = proj.griesser_view(node_id)
    assert proj.griesser_view(node_id) is english
    monkeypatch.setattr(i18n, "_current_locale", "de")
    german = proj.griesser_view(node_id)
    assert german.hint == S.HINT
    assert german.labels == GriesserLabels(
        channel=S.CHANNEL,
        description=S.DESCRIPTION,
        product=S.PRODUCT,
        motor=S.MOTOR,
        changed=S.CHANGED,
        copy_to_all=S.COPY_TO_ALL,
        copy_to_all_note=S.COPY_TO_ALL_TIP,
    )
    assert german.labels != english.labels
    assert german.hint != english.hint
    assert german.channels[0].product.text != english.channels[0].product.text


def test_the_view_can_be_sent_as_json(griesser):
    proj, node_id = griesser
    sent = json.loads(json.dumps(asdict(proj.griesser_view(node_id))))
    assert sent["channels"][0]["copy_to"] == [2]
    assert sent["channels"][0]["product"]["groups"][0]["options"][0]["current"] is True


def test_another_device_has_no_view(griesser):
    proj, _ = griesser
    with pytest.raises(ValueError, match="no Griesser actuator"):
        proj.griesser_view(-1)
