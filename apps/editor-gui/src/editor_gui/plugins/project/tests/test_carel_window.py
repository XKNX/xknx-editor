"""The Carel tab used with mouse and keyboard: each field changes the datapoint or the table shown
and nothing else, in one undo step, also when the project changes meanwhile; links are not lost
without a question; and an import that fails changes nothing."""

from __future__ import annotations

from dataclasses import replace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.carel_window import (
    CarelWindow,
    carel_window,
    contents,
    links,
)
from editor_gui.plugins.project.ui.refused_edit import refused_since
from packages.vendor.tests.carel_fixtures import synthetic
from packages.vendor.tests.carel_support import PLANT_2CF, PLANT_2CT
from xknxeditor.app.plugins.project.carel.strings import S
from xknxeditor.app.plugins.project.service_mixins.carel import CarelConfirmation
from xknxeditor.app.plugins.project.tests.carel_support import com_object
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.vendor.carel import gateway, rules

# The variables of the plant file, which has no header here and so asks for no crosstable.
TEMP, ALARM, HOURS = range(3)
PLAIN_2CF = PLANT_2CF.replace(b'<HEADER GENERATOR=" 1 " />', b"")
OTHER_2CF = (
    PLAIN_2CF.replace(b'"Temp"', b'"Pump"')
    .replace(b'"Alarm"', b'"Fan"')
    .replace(b'"Hours"', b'"Valve"')
)


@pytest.fixture
def gateway_project(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    proj.carel_import(node_id, PLAIN_2CF, PLANT_2CT, None)
    yield proj, node_id
    proj.close()


@pytest.fixture
def window(gateway_project, monkeypatch):
    """The gateway with the datapoints Temp (1), Alarm (2) and Hours (3)."""
    proj, node_id = gateway_project
    for variable in (TEMP, ALARM, HOURS):
        proj.carel_add(node_id, variable)
    with carel_window(monkeypatch, proj, node_id) as shown:
        yield shown


def second_gateway(window: CarelWindow) -> int:
    """Another gateway in the project, with the same datapoints."""
    proj = window.proj
    node_id = proj.add_device("P-1", "HP-1", "Second", synthetic())
    assert node_id is not None
    proj.carel_import(node_id, PLAIN_2CF, None, None)
    for variable in (TEMP, ALARM, HOURS):
        proj.carel_add(node_id, variable)
    return node_id


def linked(window: CarelWindow, number: int, address: int = 2051) -> int:
    ga = window.proj.create_group_address_value(address)
    assert ga is not None
    window.proj.link_com_object_to_ga(
        com_object(window.proj, window.node_id, number).db_id, ga
    )
    return ga


def names(window: CarelWindow) -> list[str]:
    return [p.name for p in window.contents().points]


# -- general settings -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "attribute", "typed", "stored"),
    [
        (gateway.SLAVE_ADDRESS, "slave_address", "12", 12),
        (gateway.MAX_COILS, "max_coils", "0", 1),
        (gateway.MAX_REGISTERS, "max_registers", " 7 ", 7),
        (gateway.TRANSMISSION_DELAY, "transmission_delay", "61", 60),
        (gateway.TELEGRAMS_PER_SECOND, "telegrams_per_second", "51", 50),
    ],
)
def test_a_general_setting(window, key, attribute, typed, stored):
    before = window.contents()
    with window.one_step():
        window.enter(key, typed)
    after = window.contents()
    assert after.general == replace(before.general, **{attribute: stored})
    assert after.tables == before.tables
    assert [replace(p, skip=0, next_object=0) for p in after.points] == [
        replace(p, skip=0, next_object=0) for p in before.points
    ]


def test_the_baud_rate(window):
    before = window.contents()
    with window.one_step():
        window.choose("baud", S.baud_rate(19200))
    assert window.contents() == before._replace(
        general=replace(before.general, baud=192)
    )


@pytest.mark.parametrize("typed", ["", "abc", "1.5", "-"])
def test_what_is_no_whole_number_keeps_the_stored_one(window, typed):
    window.enter(gateway.MAX_COILS, "12")
    with window.nothing_changes():
        window.enter(gateway.MAX_COILS, typed)
    window.click(f"##{gateway.MAX_COILS}")  # shows the stored number again
    window.key(imgui.Key.end)
    imgui.get_io().add_input_characters_utf8("0")
    window.frames(3)
    window.key(imgui.Key.enter)
    assert window.contents().general.max_coils == 120


SLAVE_RANGE = "Enter a value from 1 to 247."


@pytest.mark.parametrize("typed", ["300", "0", "-1", "", "abc", "4294967301"])
def test_a_slave_address_out_of_range_is_not_changed_to_another(window, typed):
    window.enter(gateway.SLAVE_ADDRESS, "12")
    with window.nothing_changes():
        window.enter(gateway.SLAVE_ADDRESS, typed)
        assert SLAVE_RANGE in window.texts
        # What was typed is there to correct.
        window.datapoints()
        window.general()
        assert SLAVE_RANGE in window.texts
        assert window.state.refused_address == (typed, 12)
    with window.one_step():
        window.enter(gateway.SLAVE_ADDRESS, "247")
    assert SLAVE_RANGE not in window.texts
    assert window.contents().general.slave_address == 247


def test_a_refused_slave_address_moves_nothing_below_it(window):
    below = f"##{gateway.MAX_COILS}"
    window.type(gateway.SLAVE_ADDRESS, "300")
    place = window.rects[below]
    for down in (True, False):
        imgui.get_io().add_key_event(imgui.Key.enter, down)
        for _ in range(3):
            window.frames()
            assert window.rects[below] == place
    assert SLAVE_RANGE in window.texts


def test_a_refused_slave_address_goes_when_it_is_changed_elsewhere(window):
    window.enter(gateway.SLAVE_ADDRESS, "300")
    window.proj.carel_set_general(window.node_id, gateway.SLAVE_ADDRESS, 9)
    window.frames(3)
    assert SLAVE_RANGE not in window.texts
    assert window.contents().general.slave_address == 9


def test_an_edit_is_kept_when_another_tab_is_chosen(window):
    window.type(gateway.SLAVE_ADDRESS, "12")
    window.datapoints()
    assert window.contents().general.slave_address == 12


def test_escape_leaves_a_field_unchanged(window):
    with window.nothing_changes():
        window.type(gateway.SLAVE_ADDRESS, "12")
        window.key(imgui.Key.escape)
        window.datapoints()


# -- fields of a datapoint --------------------------------------------------------------------


def only_point(window: CarelWindow, before, number: int, **changes: object) -> None:
    """Exactly ``changes`` of datapoint ``number`` differ from ``before``."""
    after = window.contents()
    expected = tuple(
        replace(p, **changes) if p.number == number else p for p in before.points
    )
    assert after.points == expected
    assert after._replace(points=()) == before._replace(points=())


@pytest.mark.parametrize(
    ("field", "typed", "changes"),
    [
        ("name", "Supply", {"name": "Supply"}),
        ("description", "Supply air", {"description": "Supply air"}),
        ("num_bits", "8", {"num_bits": 8, "truth_raw": 1}),
        ("num_bits", "17", None),  # the most there are, as stored
        ("bit_position", "99", None),
        ("truth_value", "-3", {"truth_raw": 2**32 - 3}),
        ("truth_value", "99999", {"truth_raw": 32767}),
    ],
)
def test_a_field_changes_only_the_datapoint_shown(window, field, typed, changes):
    window.datapoints()
    window.row(1)
    before = window.contents()
    if changes is None:
        with window.nothing_changes():
            window.enter(field, typed)
        return
    with window.one_step():
        window.enter(field, typed)
    only_point(window, before, 1, **changes)


@pytest.mark.parametrize(
    ("field", "typed", "changes"),
    [
        ("factor", "0,5", {"a": 5, "c": 10}),
        ("offset", "-4", {"b": -4}),
        ("difference", "0.5", {"difference_raw": 50}),
        ("interval", "70000", {"interval": 65535}),
        ("interval", "0", None),
    ],
)
def test_the_fields_of_a_number(window, field, typed, changes):
    proj, node_id = window.proj, window.node_id
    proj.carel_set_knx_type(node_id, 3, "DPT-9")
    proj.carel_set(node_id, 3, "send_condition", "2")
    proj.carel_set(node_id, 3, "cyclic", "1")
    window.datapoints()
    window.row(3)
    before = window.contents()
    if changes is None:
        with window.nothing_changes():
            window.enter(field, typed)
        return
    with window.one_step():
        window.enter(field, typed)
    only_point(window, before, 3, **changes)


@pytest.mark.parametrize(
    ("field", "typed"),
    [
        ("name", "x" * 65),
        ("description", "ä" * 65),
        ("factor", ""),
        ("factor", "much"),
        ("factor", "9999999999"),
        ("offset", ""),
        ("difference", ""),
        ("difference", "0"),
    ],
)
def test_a_refused_value_is_told_and_the_stored_one_shown_again(window, field, typed):
    proj, node_id = window.proj, window.node_id
    proj.carel_set_knx_type(node_id, 3, "DPT-9")
    proj.carel_set(node_id, 3, "send_condition", "2")
    window.datapoints()
    window.row(3)
    with window.nothing_changes():
        window.enter(field, typed)
        window.frames()
        assert window.state.error
        assert window.state.error in window.texts
        assert window.state.buffers.get(field, "") != typed or not typed
        # Entering the field and leaving it stores nothing either.
        window.click(f"##{field}")
        window.key(imgui.Key.enter)


@pytest.mark.parametrize(
    ("field", "entry", "changes"),
    [
        ("invert", S.YES, {"invert": True}),
        ("send_condition", S.ON_CHANGE, {"send_condition": rules.ON_CHANGE}),
        ("cyclic", S.YES, {"cyclic": True}),
        ("endianness", S.ENDIANNESS_ONE_REGISTER[2], {"endianness": 2}),
    ],
)
def test_a_choice_changes_only_the_datapoint_shown(window, field, entry, changes):
    window.datapoints()
    window.row(1)
    before = window.contents()
    with window.one_step():
        window.choose(field, entry)
    only_point(window, before, 1, **changes)


def test_rounding_and_the_string_table(window):
    window.proj.carel_set_knx_type(window.node_id, 3, "DPT-16")
    window.proj.carel_set_table(window.node_id, 4, name="Modes")
    window.datapoints()
    window.row(3)
    before = window.contents()
    with window.one_step():
        window.choose("rounding", S.ROUNDINGS[3])
    only_point(window, before, 3, rounding=3)
    before = window.contents()
    with window.one_step():
        window.choose("string_table", "Modes")
    only_point(window, before, 3, string_table=4)


def test_a_coil_has_no_truth_value_to_change(window):
    window.datapoints()
    window.row(2)
    with window.nothing_changes():
        window.enter("truth_value", "0")


def test_an_edit_is_kept_when_another_datapoint_is_clicked(window):
    window.datapoints()
    window.row(1)
    window.type("name", "Supply")
    window.row(3)
    assert names(window) == ["Supply", "Alarm", "Hours"]
    assert window.state.selected == 3
    window.enter("name", "Runtime")
    assert names(window) == ["Supply", "Alarm", "Runtime"]


def test_the_arrow_keys_choose_the_datapoint_that_is_edited(window):
    window.datapoints()
    window.row(1)
    window.key(imgui.Key.down_arrow)
    window.key(imgui.Key.down_arrow)
    window.key(imgui.Key.down_arrow)  # the last one stays
    assert window.state.selected == 3
    window.key(imgui.Key.up_arrow)
    assert window.state.selected == 2
    window.enter("name", "Fault")
    assert names(window) == ["Temp", "Fault", "Hours"]


# -- the project changes meanwhile ------------------------------------------------------------


def test_the_selection_follows_a_datapoint_that_moved(window):
    window.datapoints()
    window.row(2)
    window.proj.carel_delete(window.node_id, 1)
    window.frames(2)
    assert window.state.selected == 1
    window.enter("name", "Fault")
    assert names(window) == ["Fault", "Hours"]
    for _ in range(2):
        window.proj.undo()
        window.frames(2)
    assert window.state.selected == 2
    with window.one_step():
        window.click(S.DELETE)
    assert names(window) == ["Temp", "Hours"]


def test_the_selection_follows_one_of_two_datapoints_of_a_variable(window):
    proj, node_id = window.proj, window.node_id
    proj.carel_delete(node_id, 1)
    proj.carel_add(node_id, HOURS)
    proj.carel_set(node_id, 2, "name", "First")
    proj.carel_set(node_id, 3, "name", "Second")
    window.datapoints()
    window.row(2)
    proj.carel_delete(node_id, 1)
    window.frames(2)
    assert window.state.selected == 1
    # Its own number has a datapoint of the same variable, but not the same datapoint.
    proj.carel_delete(node_id, 1)
    window.frames(2)
    assert window.state.selected is None


def test_another_datapoint_in_the_place_of_the_selected_one_is_not_selected(window):
    window.datapoints()
    window.row(3)
    window.type("name", "Runtime")
    window.proj.carel_delete(window.node_id, 3)
    window.proj.carel_add(window.node_id, TEMP)
    window.frames(2)
    assert window.state.selected is None
    window.key(imgui.Key.enter)
    assert names(window) == ["Temp", "Alarm", "Temp"]


def test_what_is_typed_goes_to_the_datapoint_that_moved(window):
    window.datapoints()
    window.row(2)
    window.type("name", "Fault")
    window.proj.carel_delete(window.node_id, 1)
    window.frames(2)
    window.key(imgui.Key.enter)
    assert names(window) == ["Fault", "Hours"]


def test_what_is_typed_for_a_deleted_datapoint_goes_nowhere(window):
    window.datapoints()
    window.row(2)
    window.type("name", "Fault")
    window.proj.carel_delete(window.node_id, 2)
    window.frames(2)
    assert window.state.selected is None
    assert not window.state.buffers
    assert S.SELECT_DATAPOINT in window.texts
    window.key(imgui.Key.enter)
    window.row(2)
    assert names(window) == ["Temp", "Hours"]


def test_an_edit_elsewhere_keeps_the_selection_and_what_is_typed(window):
    window.datapoints()
    window.row(1)
    window.type("name", "Supply")
    window.proj.carel_set(window.node_id, 1, "description", "Changed")
    window.frames(2)
    window.key(imgui.Key.enter)
    point = window.contents().points[0]
    assert (point.name, point.description) == ("Supply", "Changed")


def test_another_device_does_not_get_what_is_typed(window):
    first, second = window.node_id, second_gateway(window)
    window.frames(2)
    window.type(gateway.SLAVE_ADDRESS, "12")
    before = contents(window.proj, second)
    window.node_id = second
    window.frames(2)
    window.key(imgui.Key.enter)
    window.frames(2)
    assert contents(window.proj, second) == before
    window.node_id = first
    window.datapoints()
    window.row(1)
    window.node_id = second
    window.frames(2)
    window.row(1)
    window.node_id = first
    window.frames(2)
    window.type("name", "Supply")
    window.node_id = second
    window.frames(2)
    window.key(imgui.Key.enter)
    window.frames(2)
    assert contents(window.proj, second) == before


def test_another_device_has_a_selection_of_its_own(window):
    first, second = window.node_id, second_gateway(window)
    window.datapoints()
    window.row(1)
    before = window.contents()
    window.node_id = second
    window.frames(2)
    window.row(3)
    window.enter("name", "Runtime")
    assert names(window) == ["Temp", "Alarm", "Runtime"]
    assert contents(window.proj, first) == before


# -- adding -----------------------------------------------------------------------------------


@pytest.mark.parametrize("double", [False, True])
def test_a_datapoint_is_added_for_the_variable_chosen(window, double):
    window.datapoints()
    before = window.contents()
    with window.one_step():
        window.click(S.ADD)
        if double:
            window.double_click(f"Hours##variable{HOURS}")
        else:
            window.click(f"Hours##variable{HOURS}")
            window.click(S.OK)
    after = window.contents()
    assert [p.varname for p in after.points] == ["Temp", "Alarm", "Hours", "Hours"]
    assert [p.name for p in after.points[:3]] == [p.name for p in before.points]
    assert window.state.selected == 4
    # Every object of the gateway is used now.
    assert S.ALL_USED in window.texts
    window.click(S.ADD)
    assert not window.labels("##variable")


def test_the_filter_does_not_change_what_is_added(window):
    window.datapoints()
    window.click(S.ADD)
    window.click(f"Temp##variable{TEMP}")
    window.type("carel_add_filter", "GENERAL")  # the description of Alarm
    assert window.labels("##variable") == [f"Alarm##variable{ALARM}"]
    with window.nothing_changes():
        window.click(S.OK)  # Temp is not listed, so nothing is chosen
    window.click(f"Alarm##variable{ALARM}")
    window.click(S.OK)
    assert [p.varname for p in window.contents().points][3:] == ["Alarm"]


def test_cancel_adds_nothing(window):
    window.datapoints()
    with window.nothing_changes():
        window.click(S.ADD)
        window.click(f"Temp##variable{TEMP}")
        window.click(S.CANCEL)
        window.click(S.ADD)
        assert window.state.add_choice is None
        window.click(f"Temp##variable{TEMP}")
        window.key(imgui.Key.escape)
        window.frames(4)
        assert not window.labels("##variable")


def test_another_file_imported_meanwhile_drops_the_variable_chosen(window):
    window.datapoints()
    window.click(S.ADD)
    window.click(f"Temp##variable{TEMP}")
    window.proj.carel_import(window.node_id, OTHER_2CF, None, None, confirmed=True)
    with window.nothing_changes():
        window.click(S.OK)
    window.click(f"Pump##variable{TEMP}")
    window.click(S.OK)
    assert [p.varname for p in window.contents().points] == ["Pump"]


def test_the_add_dialog_does_not_turn_into_the_one_of_another_device(window):
    first, second = window.node_id, second_gateway(window)
    before = contents(window.proj, second)
    window.datapoints()
    window.click(S.ADD)
    window.click(f"Temp##variable{TEMP}")
    window.node_id = second
    window.frames(4)
    assert not window.labels("##variable")
    window.key(imgui.Key.enter)
    assert contents(window.proj, second) == before
    window.node_id = first
    window.frames(4)
    assert len(window.contents().points) == 3


def test_a_variable_the_gateway_cannot_use_is_refused(window):
    odd = PLAIN_2CF.replace(b'VAR_TYPE="2"', b'VAR_TYPE="9"')
    window.proj.carel_import(window.node_id, odd, None, None, confirmed=True)
    window.datapoints()
    with window.nothing_changes():
        window.click(S.ADD)
        window.double_click(f"Temp##variable{TEMP}")
        window.frames(2)
        assert "Temp" in window.state.error
        assert refused_since(0) == [window.state.error]
        assert window.state.error in window.texts


# -- deleting and links -----------------------------------------------------------------------


def test_delete_removes_the_datapoint_selected(window):
    ga = linked(window, 3)
    window.datapoints()
    window.row(2)
    with window.one_step():
        window.click(S.DELETE)
    assert names(window) == ["Temp", "Hours"]
    assert links(window.proj, window.node_id, 2) == [(ga, True)]
    assert window.state.selected == 2  # the next one moved there
    window.click(S.DELETE)
    assert window.state.question is not None  # Hours has the link


def test_delete_asks_before_links_are_lost(window):
    ga = linked(window, 1)
    window.datapoints()
    window.row(1)
    with window.nothing_changes():
        window.click(S.DELETE)
        assert S.CONFIRM_REMOVE_LINKS in window.texts
        window.click(S.NO)
        window.click(S.DELETE)
        window.key(imgui.Key.escape)
        window.frames(4)
        assert S.CONFIRM_REMOVE_LINKS not in window.texts
    with window.one_step():  # undo brings the link back
        window.click(S.DELETE)
        window.click(S.YES)
    assert names(window) == ["Alarm", "Hours"]
    window.proj.undo()
    assert links(window.proj, window.node_id, 1) == [(ga, True)]


def test_a_type_of_another_size_asks_before_links_are_lost(window):
    linked(window, 1)
    window.datapoints()
    window.row(1)
    chosen = "9.001 temperature (°C)"
    with window.nothing_changes():
        window.choose("carel_type", chosen)
        assert S.CONFIRM_REMOVE_LINKS in window.texts
        window.click(S.NO)
    with window.one_step():
        window.choose("carel_type", chosen)
        window.click(S.YES)
    assert [p.knx_type for p in window.contents().points] == [9, 1, 1]
    assert links(window.proj, window.node_id, 1) == []


def test_a_type_of_the_same_size_keeps_the_links(window):
    window.proj.carel_set_knx_type(window.node_id, 1, "DPT-7")
    ga = linked(window, 1)
    window.datapoints()
    window.row(1)
    with window.one_step():
        window.choose("carel_type", "9.* 2-byte float value")
    assert links(window.proj, window.node_id, 1) == [(ga, True)]
    assert [p.knx_type for p in window.contents().points] == [9, 1, 1]


def test_a_question_is_not_answered_for_another_device(window):
    first, second = window.node_id, second_gateway(window)
    linked(window, 1)
    before = (contents(window.proj, first), contents(window.proj, second))
    window.datapoints()
    window.row(1)
    window.click(S.DELETE)
    window.node_id = second
    window.frames(4)
    assert S.CONFIRM_REMOVE_LINKS not in window.texts
    window.key(imgui.Key.enter)
    window.frames(2)
    assert (contents(window.proj, first), contents(window.proj, second)) == before


# -- string tables ----------------------------------------------------------------------------


@pytest.fixture
def tables(window):
    """The table 2 has two entries, table 3 has three; Hours shows its texts from table 2."""
    proj, node_id = window.proj, window.node_id
    proj.carel_set_table(node_id, 1, name="Modes", count=2)
    proj.carel_set_table(node_id, 2, name="States", count=3)
    proj.carel_set_entry(node_id, 1, 0, value=5, text="Off")
    proj.carel_set_entry(node_id, 1, 1, value=6, text="Auto")
    proj.carel_set_knx_type(node_id, 3, "DPT-16")
    proj.carel_set(node_id, 3, "string_table", "1")
    window.tables()
    window.click("2")
    return window


def only_table(window: CarelWindow, before, table: int, **changes: object) -> None:
    expected = tuple(
        replace(t, **changes) if t.index == table else t for t in before.tables
    )
    assert window.contents() == before._replace(tables=expected)


def test_the_name_of_a_table(tables):
    before = tables.contents()
    with tables.one_step():
        tables.enter("table2name", "Phases")
    only_table(tables, before, 2, name="Phases")
    with tables.nothing_changes():
        tables.enter("table2name", "x" * 33)
        assert tables.state.error


@pytest.mark.parametrize(("typed", "stored"), [("77", 77), ("40000", 32767), ("-2", 0)])
def test_the_value_of_an_entry(tables, typed, stored):
    before = tables.contents()
    with tables.one_step():
        tables.enter("entry1_1value", typed)
    values = before.tables[1].values
    only_table(tables, before, 1, values=(values[0], stored, *values[2:]))


@pytest.mark.parametrize("typed", ["", "x"])
def test_an_entry_keeps_its_value_without_a_number(tables, typed):
    with tables.nothing_changes():
        tables.enter("entry1_1value", typed)


@pytest.mark.parametrize("typed", ["", "Automatic mode"])
def test_the_text_of_an_entry(tables, typed):
    before = tables.contents()
    with tables.one_step():
        tables.enter("entry1_1text", typed)
    texts = before.tables[1].texts
    only_table(tables, before, 1, texts=(texts[0], typed, *texts[2:]))


def test_a_text_that_is_too_long_is_refused(tables):
    with tables.nothing_changes():
        tables.enter("entry1_1text", "Automatic modes")
        tables.frames()
        assert tables.state.error in tables.texts


@pytest.mark.parametrize("clicked", ["##table2name", "3", "##count"])
def test_the_text_of_an_entry_is_kept_when_another_table_is_clicked(tables, clicked):
    before = tables.contents()
    tables.type("entry1_1text", "Night")
    tables.click(clicked, 2 if clicked == "##count" else 0)
    texts = before.tables[1].texts
    only_table(tables, before, 1, texts=(texts[0], "Night", *texts[2:]))
    assert tables.state.table == 2


def test_a_table_in_use_gets_shorter_and_longer_again(tables):
    before = tables.contents()
    with tables.one_step():  # undo brings the value and the text back
        tables.choose("count", "1", nth=1)
    values = before.tables[1].values
    only_table(tables, before, 1, values=(values[0], rules.UNUSED_ENTRY, *values[2:]))
    assert tables.contents().points[2].string_table == 1
    assert tables.labels("entry1_") == ["##entry1_0value", "##entry1_0text"]
    with tables.one_step():
        tables.choose("count", "0", nth=1)
    tables.frames(2)
    assert not tables.labels("entry1_")
    with tables.one_step():
        tables.choose("count", "5", nth=1)
    unused = (rules.UNUSED_ENTRY,) * 11
    assert tables.contents().tables[1].values == (*range(5), *unused)


def test_an_entry_removed_meanwhile_does_not_get_what_is_typed(tables):
    tables.type("entry1_1text", "Night")
    tables.proj.carel_set_table(tables.node_id, 1, count=1)
    with tables.nothing_changes():
        tables.frames(2)
        tables.key(imgui.Key.enter)
        tables.frames(2)


# -- import -----------------------------------------------------------------------------------


def choose_files(window: CarelWindow, *paths: object) -> None:
    window.chosen_files.append([str(p) for p in paths])
    window.click(S.IMPORT)


def test_import_asks_before_it_deletes_datapoints_and_links(window, tmp_path):
    path = tmp_path / "other.2cf"
    path.write_bytes(OTHER_2CF)
    linked(window, 2)
    question = f"{S.CONFIRM_REMOVE_LINKS}\n\n{S.CONFIRM_IMPORT}"
    with window.nothing_changes():
        choose_files(window, path)
        assert question in window.texts
        window.click(S.NO)
    with window.one_step():  # undo brings the datapoints and the link back
        choose_files(window, path)
        window.click(S.YES)
    after = window.contents()
    assert (after.points, after.objects) == ((), {})
    assert [v.mnemonic for v in after.variables] == ["Pump", "Fan", "Valve"]


def test_import_without_links_asks_only_for_the_datapoints(window):
    with pytest.raises(CarelConfirmation) as asked:
        window.proj.carel_import(window.node_id, OTHER_2CF, None, None)
    assert asked.value.message == S.CONFIRM_IMPORT


def test_the_translations_beside_the_file_are_imported(window, tmp_path):
    for name in ("own", "chosen"):
        (tmp_path / f"{name}.2cf").write_bytes(PLAIN_2CF)
    (tmp_path / "own.2ct").write_bytes(PLANT_2CT)
    for paths in (["own.2cf"], ["chosen.2cf", "own.2ct"], ["own.2ct", "chosen.2cf"]):
        window.proj.carel_import(window.node_id, OTHER_2CF, None, None, confirmed=True)
        window.frames(2)
        choose_files(window, *(tmp_path / p for p in paths))
        state = window.proj.carel(window.node_id)
        assert state.descriptions == ["Room temp", "General alarm", "Hours"]


def test_canceling_the_file_dialog_changes_nothing(window):
    with window.nothing_changes():
        choose_files(window)
        window.frames(2)
    assert (window.state.error, window.state.question) == ("", None)


@pytest.mark.parametrize("answer", [S.CANCEL, None])
def test_canceling_the_crosstable_changes_nothing(window, tmp_path, answer):
    path = tmp_path / "plant.2cf"
    path.write_bytes(PLANT_2CF)
    with window.nothing_changes():
        choose_files(window, path)
        window.frames(8)
        assert S.CROSSTABLE_HINT in window.texts
        if answer is None:
            window.key(imgui.Key.escape)
        else:
            window.click(answer)
        window.frames(4)
        assert S.CROSSTABLE_HINT not in window.texts
        assert window.state.question is None


@pytest.mark.parametrize(
    "data",
    [
        b"",
        PLAIN_2CF[:400],
        b"\x00\xff\x00\xfe",
        b"<FILE_2CT/>",
        b"<html><body>Not found</body></html>",
        b"<FILE_2CF/>",
        b"<FILE_2CF><SV_VARIABLES/></FILE_2CF>",
        PLAIN_2CF.replace(b'VAR_INDEX="5"', b'VAR_INDEX="five"'),
        PLAIN_2CF.replace(b'VAR_INDEX="5"', b'VAR_INDEX="99999999999"'),
    ],
)
def test_a_file_that_cannot_be_imported_changes_nothing(window, tmp_path, data):
    path = tmp_path / "plant.2cf"
    path.write_bytes(data)
    with window.nothing_changes():
        choose_files(window, path)
        window.frames(2)
        assert window.state.question is None
        assert window.state.error in window.texts
        assert window.state.error.startswith(S.FILE_UNREADABLE.format(error=""))


def test_damaged_translations_change_nothing(window, tmp_path):
    (tmp_path / "plant.2cf").write_bytes(PLAIN_2CF)
    (tmp_path / "plant.2ct").write_bytes(b"<FILE_2CT>")
    with window.nothing_changes():
        choose_files(window, tmp_path / "plant.2cf")
        window.frames(2)
        assert window.state.error.startswith(S.FILE_UNREADABLE.format(error=""))


def test_a_file_that_is_gone_is_told(window, tmp_path):
    with window.nothing_changes():
        choose_files(window, tmp_path / "gone.2cf")
        window.frames(2)
        assert window.state.error in window.texts
        assert window.state.error.startswith(S.FILE_UNREADABLE.format(error=""))


def test_the_file_is_for_the_device_the_dialog_was_opened_for(window, tmp_path):
    first, second = window.node_id, second_gateway(window)
    path = tmp_path / "other.2cf"
    path.write_bytes(OTHER_2CF)
    window.proj.carel_import(first, PLAIN_2CF, None, None, confirmed=True)
    before = contents(window.proj, second)
    window.files_ready = False
    choose_files(window, path)
    window.node_id = second
    window.frames(2)
    window.files_ready = True
    window.frames(4)
    assert contents(window.proj, second) == before
    assert [v.mnemonic for v in contents(window.proj, first).variables] == [
        "Pump",
        "Fan",
        "Valve",
    ]


def test_an_open_dialog_does_not_reach_another_project(window, tmp_path):
    """The other project has the same gateway under the same id."""
    window.datapoints()
    window.row(1)
    window.click(S.ADD)
    window.click(f"Temp##variable{TEMP}")
    (tmp_path / "other").mkdir()
    proj = window.proj
    proj.new(tmp_path / "other" / "project.xknx")
    assert proj.add_device("P-1", "HP-1", "Other", synthetic()) == window.node_id
    proj.carel_import(window.node_id, PLAIN_2CF, PLANT_2CT, None)
    proj.carel_add(window.node_id, TEMP)
    before = window.contents()
    window.frames(4)
    assert not window.labels("##variable")
    window.key(imgui.Key.enter)
    window.frames(2)
    assert window.contents() == before
    assert window.state.selected is None
