"""What the Griesser tab shows and offers, as a user interface gets it, and what comes of the
user's choices."""

import json
from dataclasses import asdict

import pytest

from packages.vendor.tests.griesser_fixtures import synthetic
from xknxeditor.app import i18n
from xknxeditor.app.plugins.project.griesser.session import (
    GriesserSession,
    GriesserSessions,
)
from xknxeditor.app.plugins.project.griesser.strings import S
from xknxeditor.app.plugins.project.griesser.view import COPY, griesser_view
from xknxeditor.app.plugins.project.tab_blocks import ChoiceView, Notice
from xknxeditor.app.plugins.project.tests.griesser_support import set_value, value
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.vendor.griesser import LIBRARIES, MOTOR, PRODUCT, parameter
from xknxeditor.vendor.griesser.library import MOTOR_PARAMETERS, PRODUCT_PARAMETERS


@pytest.fixture
def griesser(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    yield proj, node_id
    proj.close()


def cell(session, row, column):
    """The cell and everything its drop-down offers."""
    (table,) = session.view().blocks
    (shown,) = [
        c for r in table.rows if r.key == row for c in r.cells if c.column == column
    ]
    (head,) = [c for c in table.columns if c.key == column]
    return shown, (*head.choices, *(shown.input.choices if shown.input else ()))


def test_a_channel_shows_its_choice_and_what_it_can_have(griesser):
    session = GriesserSession(*griesser)
    view = session.view()
    assert view.notices == (Notice("hint", S.HINT),)
    (table,) = view.blocks
    assert (table.row_title, [c.text for c in table.columns]) == (
        S.CHANNEL,
        [S.DESCRIPTION, S.PRODUCT, S.MOTOR, ""],
    )
    assert [(r.key, r.cells[0].text) for r in table.rows] == [
        ("1", "Window 1"),
        ("2", "Window 2"),
    ]
    product, offered = cell(session, "1", "product")
    assert (product.text, product.note) == ("General: Venetian blind open", "")
    assert [c.value for c in offered] == [
        f"{library.key}:{product.id}"
        for library in LIBRARIES
        for product in library.products
        if not product.hidden
    ]
    assert list(dict.fromkeys(c.group for c in offered)) == ["General", "Griesser"]
    assert product.input.value == "GENERAL:2052" and product.input.again
    # The library is offered once for all channels.
    assert not product.input.choices
    motor, offered = cell(session, "1", "motor")
    assert (motor.text, motor.input.value) == ("Standard", 1)
    assert [c.value for c in offered] == [1, 2]
    copy = cell(session, "1", COPY)[0].action
    assert (copy.enabled, copy.note, copy.reason) == (True, S.COPY_TO_ALL_TIP, "")


def test_every_offered_choice_is_accepted_and_shown(griesser):
    session = GriesserSession(*griesser)
    for offered in cell(session, "1", "product")[1]:
        session.choose("1", "product", offered.value)
        assert not session.error
        shown, _ = cell(session, "1", "product")
        assert shown.input.value == offered.value
        assert shown.text == f"{offered.group}: {offered.text}" and not shown.note
        for motor in cell(session, "1", "motor")[1]:
            session.choose("1", "motor", motor.value)
            shown, _ = cell(session, "1", "motor")
            assert (shown.text, shown.input.value) == (motor.text, motor.value)


def test_a_hidden_product_is_offered_only_where_it_is(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT, 2), "GRIESSER\\2066")
    session = GriesserSession(proj, node_id)
    hidden = ChoiceView("GRIESSER:2066", "Lamisol (2066)", "Griesser")
    shown, offered = cell(session, "2", "product")
    assert shown.text == f"Griesser: Lamisol (2066) {S.CHANGED}"
    assert shown.input.value == hidden.value and offered[-1] == hidden
    assert hidden not in cell(session, "1", "product")[1]
    # Neither copied nor chosen elsewhere.
    session.run("2", COPY)
    assert session.error == S.UNKNOWN_PRODUCT
    session.choose("1", "product", hidden.value)
    assert session.view().notices[-1] == Notice("error", S.UNKNOWN_PRODUCT)
    assert value(proj, node_id, parameter(PRODUCT, 1)) == ""
    # Set anew where it is.
    session.choose("2", "product", hidden.value)
    assert not session.error and not cell(session, "2", "product")[0].note


def test_an_unknown_product_and_motor_show_their_values(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT, 1), "OTHER\\5")
    set_value(proj, node_id, parameter(MOTOR, 1), "9")
    session = GriesserSession(proj, node_id)
    product, _ = cell(session, "1", "product")
    motor, offered = cell(session, "1", "motor")
    assert product.text == "Unknown (OTHER\\5)" and product.input.value is None
    assert motor.text == "Unknown (9)" and motor.input.value is None
    assert [c.value for c in offered] == [1, 2]


def test_a_changed_setting_is_told(griesser):
    proj, node_id = griesser
    set_value(proj, node_id, parameter(PRODUCT_PARAMETERS[0], 1), "7")
    set_value(proj, node_id, parameter(MOTOR_PARAMETERS[0], 2), "7")
    session = GriesserSession(proj, node_id)
    product, _ = cell(session, "1", "product")
    motor, _ = cell(session, "2", "motor")
    assert product.note == S.PRODUCT_CHANGED and product.text.endswith(S.CHANGED)
    assert motor.note == S.MOTOR_CHANGED and motor.text == f"Standard {S.CHANGED}"
    # The same choice again sets its settings anew.
    session.choose("1", "product", product.input.value)
    assert not cell(session, "1", "product")[0].note


def test_a_channel_is_copied_to_all_others(griesser):
    proj, node_id = griesser
    session = GriesserSession(proj, node_id)
    session.choose("1", "product", "GRIESSER:2001")
    session.choose("1", "motor", 2)
    steps = len(proj.history())
    session.run("1", COPY)
    assert len(proj.history()) == steps + 1 and not session.error
    assert value(proj, node_id, parameter(PRODUCT, 2)) == "GRIESSER\\2001"
    assert value(proj, node_id, parameter(MOTOR, 2)) == "2"


def test_a_single_channel_has_no_other_to_copy_to(griesser):
    proj, node_id = griesser
    (table,) = griesser_view(proj.griesser(node_id)[:1]).blocks
    action = table.rows[0].cells[-1].action
    assert (action.enabled, action.reason) == (False, S.ONLY_CHANNEL)


@pytest.mark.parametrize(
    ("row", "column", "wrong"),
    [
        ("1", "product", "GRIESSER"),
        ("1", "product", "GRIESSER:x"),
        ("1", "product", 2001),
        ("1", "motor", "2"),
        ("1", "motor", True),
        ("1", "motor", 7),
        ("1", "description", "Window"),
        ("9", "motor", 1),
    ],
)
def test_what_is_no_choice_changes_nothing(griesser, row, column, wrong):
    """A user interface may send anything, or too late."""
    proj, node_id = griesser
    session = GriesserSession(proj, node_id)
    steps = len(proj.history())
    session.choose(row, column, wrong)
    assert session.error and len(proj.history()) == steps
    for late in ((row, "forget"), ("9", COPY), ("x", COPY)):
        session.error = ""
        session.run(*late)
        assert session.error and len(proj.history()) == steps
    session.choose("1", "motor", 2)
    assert not session.error


def test_an_unexpected_failure_is_told(griesser, monkeypatch):
    proj, node_id = griesser

    def broken(*_args, **_kwargs):
        raise RuntimeError

    monkeypatch.setattr(proj, "griesser_set", broken)
    session = GriesserSession(proj, node_id)
    session.choose("1", "motor", 2)
    assert session.view().notices[-1] == Notice("error", "RuntimeError")


def test_the_view_follows_the_language(griesser, monkeypatch):
    session = GriesserSession(*griesser)
    english = session.view()
    assert session.view() is english
    monkeypatch.setattr(i18n, "_current_locale", "de")
    german = session.view()
    assert german.notices == (Notice("hint", S.HINT),) != english.notices
    assert german.blocks[0].columns[1].text == S.PRODUCT
    assert german.blocks[0].columns != english.blocks[0].columns
    assert german.blocks[0].rows[0].cells[1] != english.blocks[0].rows[0].cells[1]


def test_the_view_can_be_sent_as_json(griesser):
    sent = json.loads(json.dumps(asdict(GriesserSession(*griesser).view())))
    (table,) = sent["blocks"]
    assert table["kind"] == "table"
    assert table["rows"][0]["cells"][1]["input"]["value"] == "GENERAL:2052"
    assert table["columns"][1]["choices"][0]["group"] == "General"


def test_another_device_has_only_a_hint(griesser):
    proj, _ = griesser
    view = GriesserSession(proj, -1).view()
    assert (view.notices, view.blocks) == ((Notice("hint", S.NOT_AN_ACTUATOR),), ())


def test_another_project_gets_new_sessions(griesser, monkeypatch):
    proj, node_id = griesser
    sessions = GriesserSessions()
    session = sessions.of(proj, node_id)
    assert sessions.of(proj, node_id) is session
    assert sessions.of(proj, node_id + 1) is not session
    monkeypatch.setattr(
        type(proj), "generation", property(lambda _self: 99), raising=False
    )
    assert sessions.of(proj, node_id) is not session
