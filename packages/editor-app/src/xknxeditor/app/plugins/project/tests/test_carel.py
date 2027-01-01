"""The Carel gateway through the project service: each operation is one undo step over the
parameters, the group objects' flags, data point types and links, and the imported variables."""

import pytest

from packages.vendor.tests.carel_fixtures import product, synthetic
from packages.vendor.tests.carel_support import PLANT_2CF
from xknxeditor.app.plugins.project.service_mixins.carel import CarelConfirmation
from xknxeditor.app.plugins.project.tests.carel_support import carel as carel
from xknxeditor.app.plugins.project.tests.carel_support import (
    com_object,
    device,
    imported,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.vendor.carel import rules
from xknxeditor.vendor.carel.blob import BLOB_NAME, decode

APP = synthetic().program.id


def value(proj, node_id, name):
    from xknxeditor.app.plugins.project.service_mixins.carel import carel_keys

    current = device(proj, node_id)
    return current.get_param_value(carel_keys(current)[name])


# The priority, the description and the two texts set on a group object.
NOTED = ("High", "Note", "Own name", "Own function")
NOTHING = (None, None, None, None)
_OWN = ("priority", "description_override", "text_override", "function_text_override")


def own(proj, node_id, number):
    """What is stored for the group object, not what it has from the application."""
    row = proj._find_com_object_row(com_object(proj, node_id, number).db_id)
    return tuple(getattr(row, name) for name in _OWN)


def set_own(proj, node_id, number, values):
    row = proj._find_com_object_row(com_object(proj, node_id, number).db_id)
    proj._svc.set_fields(
        proj._pid, [["com_object", row.id, dict(zip(_OWN, values, strict=True))]]
    )
    proj._bump_device(node_id)


def test_a_gateway_is_recognized(carel):
    proj, node_id = carel
    assert proj.is_carel(device(proj, node_id))
    state = proj.carel(node_id)
    assert (state.count, state.datapoints, state.catalogue.variables) == (4, [], None)
    assert not proj.is_carel(None)


def test_import_stores_the_variables_in_one_step(carel):
    proj, node_id = carel
    steps = len(proj.history())
    imported(proj, node_id)
    assert len(proj.history()) == steps + 1
    stored = decode(proj.device_binary_data(device(proj, node_id), BLOB_NAME))
    assert stored.variables is not None
    assert [v.index for v in stored.variables] == [1, 5, 138]
    assert [k.name for k in stored.languages.languages[0].keys] == ["K1", "K2"]
    state = proj.carel(node_id)
    assert state.general.crosstable == 1
    assert state.descriptions == ["Room temp", "General alarm", "Hours"]
    # The parameter page's hint to use the configuration tool is gone.
    assert value(proj, node_id, "d_enableNote") == "0"
    proj.undo()
    assert proj.device_binary_data(device(proj, node_id), BLOB_NAME) is None


def test_import_asks_before_it_deletes_datapoints(carel):
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)
    with pytest.raises(CarelConfirmation):
        proj.carel_import(node_id, PLANT_2CF, None, None)
    assert len(proj.carel(node_id).datapoints) == 1
    proj.carel_import(node_id, PLANT_2CF, None, None, confirmed=True)
    state = proj.carel(node_id)
    assert state.datapoints == []
    assert state.general.crosstable == 1  # no choice keeps it
    assert state.descriptions == ["Temp", "Alarm", "Hours"]
    assert {co.number for co in device(proj, node_id).com_objects} == set()


def test_an_unreadable_file_is_refused(carel):
    proj, node_id = carel
    with pytest.raises(ValueError, match="cannot be read"):
        proj.carel_import(node_id, b"<nope/>", None, None)


def test_add_sets_the_flags_of_the_access(carel):
    proj, node_id = carel
    imported(proj, node_id)
    steps = len(proj.history())
    assert proj.carel_add(node_id, 1) == 1  # Alarm: discrete input, read only
    assert len(proj.history()) == steps + 1
    co = com_object(proj, node_id, 1)
    assert co.id == f"{APP}_O-1_R-10000"
    flags = co.flags
    assert (flags.read, flags.transmit, flags.write, flags.update) == (
        True,
        True,
        False,
        False,
    )
    point = proj.carel(node_id).datapoints[0]
    assert (point.varname, point.description, point.modbus) == (
        "Alarm",
        "General alarm",
        rules.DISCRETE_INPUT,
    )
    proj.undo()
    assert proj.carel(node_id).datapoints == []
    with pytest.raises(ValueError):
        proj.carel_add(node_id, 3)


def test_delete_moves_flags_types_and_links(carel):
    proj, node_id = carel
    imported(proj, node_id)
    for variable in (0, 2, 0):
        proj.carel_add(node_id, variable)
    proj.carel_set_knx_type(node_id, 2, "DPST-7-7")
    proj.carel_set_knx_type(node_id, 3, "DPST-5-1")
    first = proj.create_group_address_value(2051)
    second = proj.create_group_address_value(2052)
    assert first is not None and second is not None
    proj.link_com_object_to_ga(com_object(proj, node_id, 1).db_id, first)
    proj.link_com_object_to_ga(com_object(proj, node_id, 2).db_id, second, True)
    proj.set_flag(
        device(proj, node_id), com_object(proj, node_id, 3).id, "update", False
    )
    proj.set_flag(
        device(proj, node_id), com_object(proj, node_id, 2).id, "read_on_init", True
    )
    set_own(proj, node_id, 2, NOTED)
    with pytest.raises(CarelConfirmation):
        proj.carel_delete(node_id, 1)
    before = {n: own(proj, node_id, n) for n in (1, 2, 3)}
    assert before == {1: NOTHING, 2: NOTED, 3: NOTHING}
    steps = len(proj.history())
    proj.carel_delete(node_id, 1, confirmed=True)
    assert len(proj.history()) == steps + 1
    state = proj.carel(node_id)
    assert [p.varname for p in state.datapoints] == ["Hours", "Temp"]
    assert [p.knx_type for p in state.datapoints] == [7, rules.PERCENT]
    moved = com_object(proj, node_id, 1)
    assert moved.id == f"{APP}_O-1_R-10003"
    assert moved.datapoint_type_override == "DPST-7-7"
    assert not moved.flags.read_on_init
    links = proj.get_links_for_com_object(moved.db_id)
    assert [(a.group_address_id, a.is_sending) for a in links] == [(second, True)]
    last = com_object(proj, node_id, 2)
    assert last.datapoint_type_override == "DPST-5-1"
    assert not last.flags.update
    assert {co.number for co in device(proj, node_id).com_objects} == {1, 2}
    assert [own(proj, node_id, n) for n in (1, 2)] == [NOTED, NOTHING]
    assert (moved.priority, moved.description) == ("High", "Note")
    assert (moved.name, moved.function_text) == ("Own name", "Own function")
    assert (last.priority, last.description) == ("Low", "")
    proj.undo()
    assert {n: own(proj, node_id, n) for n in (1, 2, 3)} == before
    assert [p.varname for p in proj.carel(node_id).datapoints] == [
        "Temp",
        "Hours",
        "Temp",
    ]
    assert proj.get_links_for_com_object(com_object(proj, node_id, 1).db_id)


@pytest.mark.parametrize("sizes", ["same", "different"])
def test_delete_moves_what_was_set_on_each_object(carel, sizes):
    proj, node_id = carel
    imported(proj, node_id)
    for variable in (0, 0, 0, 0):
        proj.carel_add(node_id, variable)
    if sizes == "different":
        for number, token in ((2, "DPT-9"), (3, "DPT-1"), (4, "DPT-14")):
            proj.carel_set_knx_type(node_id, number, token)
    third = ("Alert", "Third", None, "Status")
    # The second has nothing of its own: it must not get what the first had.
    set_own(proj, node_id, 1, NOTED)
    set_own(proj, node_id, 3, third)
    before = {n: own(proj, node_id, n) for n in (1, 2, 3, 4)}
    assert before == {1: NOTED, 2: NOTHING, 3: third, 4: NOTHING}
    steps = len(proj.history())
    proj.carel_delete(node_id, 1)
    assert len(proj.history()) == steps + 1
    assert [own(proj, node_id, n) for n in (1, 2, 3)] == [NOTHING, third, NOTHING]
    first = com_object(proj, node_id, 1)
    assert (first.priority, first.description) == ("Low", "")
    assert first.name != "Own name"
    proj.undo()
    assert {n: own(proj, node_id, n) for n in (1, 2, 3, 4)} == before
    proj.redo()
    assert [own(proj, node_id, n) for n in (1, 2, 3)] == [NOTHING, third, NOTHING]


def test_a_deleted_datapoint_leaves_nothing_behind(carel):
    proj, node_id = carel
    imported(proj, node_id)
    for variable in (0, 0):
        proj.carel_add(node_id, variable)
    set_own(proj, node_id, 2, NOTED)
    proj.carel_delete(node_id, 2)  # the last one: no other moves
    assert own(proj, node_id, 1) == NOTHING
    # A new datapoint on the object of the deleted one.
    assert proj.carel_add(node_id, 0) == 2
    assert own(proj, node_id, 2) == NOTHING
    assert com_object(proj, node_id, 2).priority == "Low"


def test_a_refused_link_leaves_the_datapoints_as_they_were(carel, monkeypatch):
    proj, node_id = carel
    imported(proj, node_id)
    for variable in (0, 2):
        proj.carel_add(node_id, variable)
    ga = proj.create_group_address_value(2051)
    assert ga is not None
    proj.link_com_object_to_ga(com_object(proj, node_id, 2).db_id, ga)
    set_own(proj, node_id, 2, NOTED)
    steps = len(proj.history())

    def refuse(_co, _ga, _sending=False, *, on_refused=None):
        if on_refused is not None:
            on_refused("Refused")

    monkeypatch.setattr(proj, "link_com_object_to_ga", refuse)
    with pytest.raises(ValueError, match="Refused"):
        proj.carel_delete(node_id, 1)
    assert len(proj.history()) == steps
    assert [p.varname for p in proj.carel(node_id).datapoints] == ["Temp", "Hours"]
    assert value(proj, node_id, "objParam_varname_0") == "Temp"
    assert [own(proj, node_id, n) for n in (1, 2)] == [NOTHING, NOTED]
    links = proj.get_links_for_com_object(com_object(proj, node_id, 2).db_id)
    assert [a.group_address_id for a in links] == [ga]


def test_a_link_without_an_object_to_go_to_refuses_the_delete(carel, monkeypatch):
    import copy

    from xknxeditor.app.plugins.project.service_mixins import carel as mixin

    proj, node_id = carel
    imported(proj, node_id)
    for variable in (0, 2):
        proj.carel_add(node_id, variable)
    ga = proj.create_group_address_value(2051)
    assert ga is not None
    proj.link_com_object_to_ga(com_object(proj, node_id, 2).db_id, ga)
    steps = len(proj.history())
    found = mixin._object_of

    def unstored(device, number):
        co = found(device, number)
        if co is None or number != 1:
            return co
        # As in a project whose group object 1 was never stored.
        hidden = copy.copy(co)
        hidden.db_id = None
        return hidden

    monkeypatch.setattr(mixin, "_object_of", unstored)
    with pytest.raises(ValueError, match="cannot be moved"):
        proj.carel_delete(node_id, 1)
    assert len(proj.history()) == steps
    assert value(proj, node_id, "objParam_varname_0") == "Temp"
    links = proj.get_links_for_com_object(com_object(proj, node_id, 2).db_id)
    assert [a.group_address_id for a in links] == [ga]


def test_a_datapoint_without_a_stored_object_moves_in_like_a_new_one(
    carel, monkeypatch
):
    from xknxeditor.app.plugins.project.service_mixins import carel as mixin

    proj, node_id = carel
    imported(proj, node_id)
    for variable in (0, 1):  # Temp (read and write), Alarm (read only)
        proj.carel_add(node_id, variable)
    proj.carel_set_knx_type(node_id, 1, "DPST-1-7")  # the size of Alarm's object
    proj.set_flag(
        device(proj, node_id), com_object(proj, node_id, 1).id, "read_on_init", True
    )
    set_own(proj, node_id, 1, NOTED)
    found = mixin._object_of
    monkeypatch.setattr(
        mixin,
        "_object_of",
        lambda dev, number: None if number == 2 else found(dev, number),
    )
    proj.carel_delete(node_id, 1)
    point = proj.carel(node_id).datapoints[0]
    assert (point.number, point.varname) == (1, "Alarm")
    moved = com_object(proj, node_id, 1)
    assert moved.datapoint_type_override is None
    flags = {f: getattr(moved.flags, f) for f in rules.flags_for_access(point.access)}
    assert flags == rules.flags_for_access(point.access)
    assert not flags["write"] and not flags["read_on_init"]
    assert own(proj, node_id, 1) == NOTHING


def test_descriptions_in_the_region_of_the_product_language(monkeypatch):
    import xknxeditor.app.languages as languages
    from xknxeditor.app.plugins.project.service_mixins import carel as mixin

    for language, code in (("en-DE", "DE"), ("ja-JP", "JP"), ("de", "DE")):
        monkeypatch.setattr(
            languages, "product_text_languages", lambda chosen=language: chosen
        )
        assert mixin._language() == code  # pyright: ignore[reportPrivateUsage]


def test_knx_type_of_another_size_asks_and_keeps_the_flags(carel):
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)
    proj.set_flag(
        device(proj, node_id), com_object(proj, node_id, 1).id, "transmit", False
    )
    proj.set_com_object_priority(
        device(proj, node_id), com_object(proj, node_id, 1).id, "High"
    )
    proj.carel_set_knx_type(node_id, 1, "DPT-9")
    co = com_object(proj, node_id, 1)
    assert co.id == f"{APP}_O-1_R-10003"
    assert co.datapoint_type_override == "DPT-9"
    assert not co.flags.transmit
    assert co.priority == "High"
    ga = proj.create_group_address_value(2051)
    proj.link_com_object_to_ga(co.db_id, ga)
    # The same size keeps the group object and its links.
    proj.carel_set_knx_type(node_id, 1, "DPST-7-1")
    assert proj.get_links_for_com_object(com_object(proj, node_id, 1).db_id)
    with pytest.raises(CarelConfirmation):
        proj.carel_set_knx_type(node_id, 1, "DPST-1-1")
    proj.carel_set_knx_type(node_id, 1, "DPST-1-1", confirmed=True)
    co = com_object(proj, node_id, 1)
    assert co.id == f"{APP}_O-1_R-10000"
    assert proj.get_links_for_com_object(co.db_id) == []
    for token in ("DPT-3", "DPST-5-7x", "nonsense", "DPT-200", "DPT-201"):
        with pytest.raises(ValueError):
            proj.carel_set_knx_type(node_id, 1, token)
    with pytest.raises(ValueError):
        proj.carel_set_knx_type(node_id, 4, "DPT-9")


def test_knx_type_of_another_size_keeps_what_was_set_on_the_object(carel):
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)
    set_own(proj, node_id, 1, NOTED)
    for token in ("DPT-9", "DPT-1"):
        steps = len(proj.history())
        old = com_object(proj, node_id, 1).id
        proj.carel_set_knx_type(node_id, 1, token)
        assert len(proj.history()) == steps + 1
        co = com_object(proj, node_id, 1)
        assert co.id != old
        assert own(proj, node_id, 1) == NOTED
        assert (co.priority, co.description, co.name, co.function_text) == NOTED
    proj.undo()
    proj.undo()
    assert own(proj, node_id, 1) == NOTED


def test_knx_type_of_another_size_sets_nothing_that_was_not_set(carel):
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)
    proj.carel_set_knx_type(node_id, 1, "DPT-9")
    assert own(proj, node_id, 1) == NOTHING


def test_datapoint_settings(carel):
    proj, node_id = carel
    imported(proj, node_id)
    proj.carel_add(node_id, 0)
    proj.carel_set_knx_type(node_id, 1, "DPT-9")
    for field, text in (
        ("name", "Supply"),
        ("description", "Supply temperature"),
        ("endianness", "2"),
        ("factor", "0.1"),
        ("offset", "-4"),
        ("rounding", "3"),
        ("send_condition", "2"),
        ("difference", "0.5"),
        ("cyclic", "1"),
        ("interval", "30"),
        ("num_bits", "12"),
        ("bit_position", "4"),
    ):
        proj.carel_set(node_id, 1, field, text)
    point = proj.carel(node_id).datapoints[0]
    assert (point.name, point.description, point.endianness) == (
        "Supply",
        "Supply temperature",
        2,
    )
    assert (point.factor, point.offset, point.c, point.rounding) == ("0.1", "-4", 10, 3)
    assert (point.send_condition, point.difference_raw) == (2, 50)
    assert (point.cyclic, point.interval, point.num_bits, point.bit_position) == (
        True,
        30,
        12,
        4,
    )
    assert com_object(proj, node_id, 1).name == "Supply"
    with pytest.raises(ValueError):
        proj.carel_set(node_id, 1, "colour", "1")
    with pytest.raises(ValueError):
        proj.carel_set(node_id, 1, "truth_value", "1")  # not a DPT 1 datapoint
    with pytest.raises(ValueError, match="no setting"):
        proj.carel_set(node_id, 1, "string_table", "1")  # not a DPT 16 datapoint
    proj.carel_set(node_id, 1, "cyclic", "0")
    with pytest.raises(ValueError, match="no setting"):
        proj.carel_set(node_id, 1, "interval", "20")
    with pytest.raises(ValueError):
        proj.carel_set(node_id, 2, "name", "x")


def test_general_settings_and_string_tables(carel):
    proj, node_id = carel
    proj.carel_set_general(node_id, "GEN_slaveAddress", 12)
    proj.carel_set_general(node_id, "GEN_uartBaud", 192)
    with pytest.raises(ValueError):
        proj.carel_set_general(node_id, "GEN_slaveAddress", 0)
    proj.carel_set_table(node_id, 2, name="Modes", count=2)
    proj.carel_set_entry(node_id, 2, 1, value=7, text="Auto")
    state = proj.carel(node_id)
    assert (state.general.slave_address, state.general.baud) == (12, 192)
    table = state.tables[2]
    assert (table.name, table.count, table.values[:2], table.texts[1]) == (
        "Modes",
        2,
        (0, 7),
        "Auto",
    )
    with pytest.raises(ValueError):
        proj.carel_set_table(node_id, 8, name="x")
    with pytest.raises(ValueError):
        proj.carel_set_entry(node_id, 2, 2, value=1)


def test_no_change_while_the_device_is_programmed(carel, monkeypatch):
    proj, node_id = carel
    monkeypatch.setattr(proj, "programming_conflict", lambda _node: "Busy")
    steps = len(proj.history())
    with pytest.raises(ValueError, match="Busy"):
        proj.carel_import(node_id, PLANT_2CF, None, None)
    assert len(proj.history()) == steps
    assert value(proj, node_id, "d_enableNote") == "1"


def test_genuine_application(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, product())
    try:
        imported(proj, node_id)
        assert proj.carel(node_id).count == 250
        proj.carel_add(node_id, 0)
        proj.carel_add(node_id, 2)
        proj.carel_set_knx_type(node_id, 1, "DPT-9")
        proj.carel_set(node_id, 1, "endianness", "2")
        proj.carel_delete(node_id, 1)
        state = proj.carel(node_id)
        assert [p.varname for p in state.datapoints] == ["Hours"]
        assert [
            (co.number, co.id.rsplit("_", 1)[1])
            for co in device(proj, node_id).com_objects
        ] == [(1, "R-10000")]
    finally:
        proj.close()
