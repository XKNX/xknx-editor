"""The Mass Linker links what its tables show: driven with mouse and keyboard on a real project."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from threading import Event, Thread

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import _secure_pair
from xknxeditor.app.plugins.project.tests.sending_address_support import (
    _full_receiver,
    _output,
)

from ._mass_linker_frame import mass_linker_context
from ._mass_linker_window import MassLinkerWindow
from .apply_all_channels_support import _FUNCTION_SECOND

# The four objects of the push-button, in the order of its rows.
STATUS_1, SWITCH_1, STATUS_2, SWITCH_2 = 254, 253, 262, 261
NONE = "(none)"


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    service.set_device_text(service.devices[0].node_id, name="Kitchen")
    yield service
    service.close()


@pytest.fixture
def window(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MassLinkerWindow]:
    with mass_linker_context():
        imgui.get_io().display_size = imgui.ImVec2(1500, 1100)
        yield MassLinkerWindow(monkeypatch, proj)


def _node(proj: ProjectService, name: str = "Kitchen") -> int:
    return _device(proj, name).node_id


def _device(proj: ProjectService, name: str = "Kitchen") -> Device:
    return next(d for d in proj.devices if d.name == name)


def _second_device(proj: ProjectService, name: str = "Hall") -> int:
    node = proj.clone_device(_node(proj))[0]
    proj.set_device_text(node, name=name)
    return node


def _object(proj: ProjectService, number: int, name: str = "Kitchen") -> ComObject:
    objects = _device(proj, name).get_visible_com_objects()
    return next(co for co in objects if co.number == number)


def _object_id(proj: ProjectService, number: int, name: str = "Kitchen") -> int:
    db_id = _object(proj, number, name).db_id
    assert db_id is not None
    return db_id


def _entry(proj: ProjectService, number: int, name: str = "Kitchen") -> str:
    """The object in the drop-down of target objects, where each device has the same ones."""
    from editor_gui.plugins.project.ui import mass_linker

    co = _object(proj, number, name)
    return f"{mass_linker.object_text(co)}##c{co.db_id}"


def _addresses(proj: ProjectService, *addresses: tuple[str, str, str]) -> list[int]:
    ids = [proj.create_group_address(*address) for address in addresses]
    return [ga for ga in ids if ga is not None]


def _targets(window: MassLinkerWindow) -> list[tuple[str, str]]:
    """The mark and the target of each row of Object <> GA."""
    return [(row[0], row[-1]) for row in window.rows()]


def _pairs(window: MassLinkerWindow) -> list[tuple[str, str, str]]:
    """The target, address and name of each row of Object <> Object."""
    return [(row[2], row[3], row[4]) for row in window.rows()]


# -- Object <> GA ------------------------------------------------------------------------------


def test_link_all_links_the_rows_that_fit_in_one_undo_step(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _addresses(
        proj, ("1/1/1", "A", "1.001"), ("1/1/2", "B", "5.001"), ("1/1/4", "C", "1.001")
    )
    window.add_device(_node(proj))
    window.pick(0, "1/1/4  C")
    # Listed only without the filter for the type.
    window.click("1:target")
    window.click(S.ML_MATCHING_DPT_ONLY)
    window.click("1/1/2  B  (5.1)")
    window.pick(3, "1/1/1  A  (1.1)")
    shown = [
        ("OK", "1/1/4  C"),
        ("x", "1/1/2  B"),
        ("-", NONE),
        ("OK", "1/1/1  A"),
    ]
    assert _targets(window) == shown
    before = len(proj.history())

    assert window.link_all(2) == ["Linked 2 objects to group addresses"]
    linked = {("Kitchen", STATUS_1): ["1/1/4*"], ("Kitchen", SWITCH_2): ["1/1/1*"]}
    assert window.links() == linked
    assert _targets(window) == shown
    assert len(proj.history()) == before + 1

    assert proj.undo()
    assert window.links() == {}
    assert len(proj.group_addresses) == 3
    assert proj.redo()
    assert window.links() == linked


def test_link_all_is_off_without_a_row_to_link(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    window.add_device(_node(proj))
    window.click(S.ML_LINK_ALL.format(count=0))
    assert window.calls == 0


def test_only_problems_hides_ready_rows_but_links_them(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _addresses(proj, ("1/1/1", "A", "1.001"), ("1/1/2", "B", "1.011"))
    window.add_device(_node(proj))
    window.pick(0, "1/1/1  A")
    window.pick(1, "1/1/2  B")
    window.click(S.ML_SHOW_PROBLEMS)
    assert _targets(window) == [("!", "1/1/2  B"), ("-", NONE), ("-", NONE)]
    assert window.shows(S.ML_SUMMARY.format(ready=1, amb=1, bad=0, none=2))
    # The button counts the rows, also the hidden one.
    window.link_all(2)
    assert window.links() == {
        ("Kitchen", STATUS_1): ["1/1/1*"],
        ("Kitchen", SWITCH_1): ["1/1/2*"],
    }


def test_assign_sequential_takes_the_next_addresses_there_are(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    # Created out of order, with a gap and one of another type.
    _addresses(
        proj,
        ("1/1/9", "Last", "1.001"),
        ("1/1/3", "Third", "5.001"),
        ("1/1/1", "First", "1.001"),
        ("1/1/2", "Second", "1.001"),
    )
    window.add_device(_node(proj))
    window.enter(S.ML_SEQ_FROM, "1/1/2")
    window.click(S.ML_ASSIGN_SEQ)
    assert _targets(window) == [
        ("OK", "1/1/2  Second"),
        ("x", "1/1/3  Third"),
        ("OK", "1/1/9  Last"),
        ("-", NONE),
    ]
    window.link_all(2)
    assert window.links() == {
        ("Kitchen", STATUS_1): ["1/1/2*"],
        ("Kitchen", STATUS_2): ["1/1/9*"],
    }
    # Without a start from the first one, also in rows that have a target.
    window.enter(S.ML_SEQ_FROM, "")
    window.click(S.ML_ASSIGN_SEQ)
    assert [target for _, target in _targets(window)] == [
        "1/1/1  First",
        "1/1/2  Second",
        "1/1/3  Third",
        "1/1/9  Last",
    ]


@pytest.mark.parametrize("start", ["1/1", "1/9/1", "abc"])
def test_assign_sequential_does_not_start_anywhere_for_a_mistyped_address(
    proj: ProjectService, window: MassLinkerWindow, start: str
) -> None:
    _addresses(proj, ("0/0/1", "First", "1.001"))
    window.add_device(_node(proj))
    window.enter(S.ML_SEQ_FROM, start)
    window.click(S.ML_ASSIGN_SEQ)
    assert _targets(window) == [("-", NONE)] * 4


def test_match_by_name_with_equal_names_and_objects_of_another_size(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    # The second channel dims: a 1 bit and a 4 bit object.
    proj.set_param(_device(proj), _FUNCTION_SECOND, "1")
    _addresses(
        proj,
        ("1/1/1", "K 1 Input Switching Status", "1.001"),
        ("1/1/2", "K 1 (...) - Input: Switching - Status", "1.001"),
        ("1/1/3", "K 1 Output Switching", "5.001"),
        ("1/1/4", "K 2 Output Dimming Brightness", "1.001"),
        ("1/1/5", "K 2 Output Dimming Brightness", "3.007"),
        ("1/1/6", "K 2 Output Dimming Switching", "1.001"),
    )
    window.add_device(_node(proj))
    window.click(S.ML_MATCH_NAME)
    rows = window.rows()
    assert [(row[0], row[2].split()[0], row[-1].split()[0]) for row in rows] == [
        ("!", "#254", "1/1/1"),  # two of the same name: the first, to be checked
        ("x", "#253", NONE),  # only one of another type
        ("OK", "#324", "1/1/5"),  # 4 bit, not the 1 bit one of the same name
        ("OK", "#323", "1/1/6"),
    ]
    window.link_all(3)
    assert window.links() == {
        ("Kitchen", STATUS_1): ["1/1/1*"],
        ("Kitchen", 324): ["1/1/5*"],
        ("Kitchen", 323): ["1/1/6*"],
    }


def test_adding_objects_fills_only_rows_the_user_did_not_choose(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    hall = _second_device(proj)
    _addresses(
        proj,
        ("1/1/1", "K 1 Output Switching", "1.001"),
        ("1/1/2", "K 2 Output Switching", "1.001"),
        ("1/1/3", "Other", "1.001"),
    )
    window.add_device(_node(proj))
    matched = [
        ("-", NONE),
        ("OK", "1/1/1  K 1 Output Switching"),
        ("-", NONE),
        ("OK", "1/1/2  K 2 Output Switching"),
    ]
    assert _targets(window) == matched
    window.pick(1, "1/1/3  Other")
    window.pick(3, NONE)
    chosen = [("-", NONE), ("OK", "1/1/3  Other"), ("-", NONE), ("-", NONE)]
    assert _targets(window) == chosen

    window.add_device(hall)
    assert _targets(window) == chosen + matched

    # Match by Name fills all rows, as the guide above the table says.
    window.click(S.ML_MATCH_NAME)
    assert _targets(window) == matched * 2


@pytest.mark.parametrize("picker", [False, True])
def test_a_linked_object_is_added_with_its_group_address(
    proj: ProjectService, window: MassLinkerWindow, picker: bool
) -> None:
    listening, sending, _named = _addresses(
        proj,
        ("1/1/1", "Listening", "1.001"),
        ("1/1/2", "Sending", "1.001"),
        ("1/1/3", "K 1 Output Switching", "1.001"),
    )
    switch = _object_id(proj, SWITCH_1)
    proj.link_com_object_to_ga(switch, listening, is_sending=False)
    proj.set_com_object_sending(switch, listening)
    proj.link_com_object_to_ga(switch, sending)
    proj.set_com_object_sending(switch, sending)
    if picker:
        window.click(S.ML_ADD_OBJECTS)
        window.click(S.ML_SELECT_ALL)
        window.click(S.ML_ADD_SELECTED)
    else:
        window.add_device(_node(proj))
    assert _targets(window)[1] == ("OK", "1/1/2  Sending")
    assert window.link_all(1)[1:] == [f"{_object(proj, SWITCH_1).name}: already linked"]
    assert window.links() == {("Kitchen", SWITCH_1): ["1/1/1", "1/1/2*"]}


# -- the project changes meanwhile -------------------------------------------------------------


def test_changed_and_deleted_group_addresses_are_seen(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    first, second = _addresses(
        proj, ("1/1/1", "First", "1.001"), ("1/1/2", "Second", "1.001")
    )
    window.add_device(_node(proj))
    window.pick(0, "1/1/1  First")
    window.pick(1, "1/1/2  Second")
    proj.rename_group_address(first, "Renamed")
    proj.set_group_address_dpt(second, "5.001")
    assert _targets(window)[:2] == [("OK", "1/1/1  Renamed"), ("x", "1/1/2  Second")]
    proj.set_group_address_dpt(second, "1.001")
    proj.remove_group_address(first)
    assert _targets(window)[:2] == [("-", NONE), ("OK", "1/1/2  Second")]
    # The last address there is.
    proj.remove_group_address(second)
    assert _targets(window)[:2] == [("-", NONE), ("-", NONE)]
    # Back, but not chosen again.
    assert proj.undo() and proj.undo()
    assert _targets(window)[:2] == [("-", NONE), ("-", NONE)]
    window.click(S.ML_LINK_ALL.format(count=0))
    assert window.calls == 0


def test_an_object_linked_elsewhere_meanwhile_keeps_its_sender(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _shown, other = _addresses(
        proj, ("1/1/1", "Shown", "1.001"), ("1/1/2", "Other", "1.001")
    )
    window.add_device(_node(proj))
    window.pick(1, "1/1/1  Shown")
    proj.link_com_object_to_ga(_object_id(proj, SWITCH_1), other, is_sending=True)
    window.link_all(1)
    assert window.links() == {("Kitchen", SWITCH_1): ["1/1/2*", "1/1/1"]}


def test_a_renamed_device_and_object_show_their_new_names(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    hall = _second_device(proj)
    window.add_device(_node(proj))
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1, "Hall"))
    proj.set_device_text(_node(proj), name="Pantry")
    proj.set_device_text(hall, name="Porch")
    proj.set_com_object_datapoint_type(
        _device(proj, "Pantry"), _object(proj, STATUS_1, "Pantry").id, "1.011"
    )
    row = window.rows()[0]
    assert row[0].startswith("1.1.1  Pantry  #254") and row[1] == "1.11"
    assert row[2].startswith("1.1.2  Porch  ·  #253")
    window.click(S.ML_TAB_GA_CO)
    assert window.rows()[0][1] == "1.1.1  Pantry"
    assert window.rows()[0][3] == "1.11"


def test_an_object_hidden_by_a_parameter_leaves_the_table(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    """Link All links none of the objects of the new function instead of those the rows named."""
    _addresses(proj, ("1/1/1", "Light", "1.001"))
    window.add_device(_node(proj))
    window.pick(1, "1/1/1  Light")
    window.pick(3, "1/1/1  Light")
    old = _object_id(proj, STATUS_2)
    proj.set_param(_device(proj), _FUNCTION_SECOND, "1")
    assert _object_id(proj, 323) != old
    assert [row[2].split()[0] for row in window.rows()] == ["#254", "#253"]
    window.link_all(1)
    assert window.links() == {("Kitchen", SWITCH_1): ["1/1/1*"]}


@pytest.mark.parametrize("replaced", [False, True])
def test_the_rows_of_a_deleted_device_go(
    proj: ProjectService, window: MassLinkerWindow, replaced: bool
) -> None:
    hall = _second_device(proj)
    _addresses(proj, ("1/1/1", "Light", "1.001"))
    window.add_device(hall)
    window.pick(1, "1/1/1  Light")
    window.add_device(_node(proj))
    window.pick(5, "1/1/1  Light")
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.add_device(hall)
    window.pick(0, _entry(proj, SWITCH_1, "Hall"))
    window.pick(1, _entry(proj, STATUS_1))
    proj.remove_device(hall)
    window.frame()
    if replaced:  # with the database ids of the deleted one
        assert _second_device(proj, "Bath") == hall
    assert [row[0].split()[1] for row in window.rows()] == ["Kitchen"] * 4
    assert [target for target, *_ in _pairs(window)][2:] == [NONE] * 2
    assert _pairs(window)[0] == (NONE, "", "")
    window.link_all(1)
    window.click(S.ML_TAB_GA_CO)
    assert [row[1] for row in window.rows()] == ["1.1.1  Kitchen"] * 4
    window.link_all(1)
    assert window.links() == {
        ("Kitchen", STATUS_1): ["0/0/1*"],
        ("Kitchen", SWITCH_1): ["0/0/1*", "1/1/1"],
    }


def test_the_rows_of_the_last_device_go(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    window.add_device(_node(proj))
    proj.remove_device(_node(proj))
    assert window.shows(S.ML_TABLE_EMPTY)


def test_the_rows_stay_while_the_project_is_busy(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _addresses(proj, ("1/1/1", "Light", "1.001"))
    window.add_device(_node(proj))
    window.pick(1, "1/1/1  Light")
    shown = _targets(window)
    held, done = Event(), Event()

    def background() -> None:
        with proj.io_lock:
            held.set()
            done.wait(60)

    task = Thread(target=background)
    task.start()
    try:
        assert held.wait(60)
        assert proj.devices == [] and proj.get_group_range_tree() == []
        assert len(window.rows()) == 4
        window.click(S.ML_LINK_ALL.format(count=0))
        assert window.calls == 0
    finally:
        done.set()
        task.join()
    assert _targets(window) == shown


def test_no_row_of_another_project_is_left(
    proj: ProjectService, window: MassLinkerWindow, tmp_path: Path
) -> None:
    _addresses(proj, ("1/1/1", "Light", "1.001"))
    window.add_device(_node(proj))
    window.pick(1, "1/1/1  Light")
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.click(S.ML_ADD_OBJECTS)
    # The same file again: the same ids, but maybe another content.
    proj.open(tmp_path / "p.xknx")
    assert window.shows(S.ML_TABLE_EMPTY)
    assert not window.shows(S.ML_ADD_SELECTED)
    window.click(S.ML_TAB_GA_CO)
    assert window.shows(S.ML_TABLE_EMPTY)
    proj.close()
    assert window.shows(S.ML_NO_PROJECT)


# -- refused links -----------------------------------------------------------------------------


def test_a_link_for_which_a_table_is_full_shows_the_reason(
    proj: ProjectService, window: MassLinkerWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, shared, sender = _full_receiver(proj, monkeypatch)
    full = proj.find_device_by_node_id(receiver)
    assert full is not None
    plain = _addresses(proj, ("1/1/1", "Plain", "1.001"))
    window.add_device(_node(proj))
    address = next(ga for ga in proj.group_addresses if ga.id == shared)
    window.pick(1, f"{address.address}  Shared")
    window.pick(3, "1/1/1  Plain")
    assert _output(proj, _node(proj)).db_id == sender
    result = window.link_all(2)
    assert result[0] == "Linked 1 object to a group address  1 error"
    assert result[1].startswith(f"{_object(proj, SWITCH_1).name}: The security tables")
    assert proj.get_links_for_com_object(sender) == []
    # The other row is linked, and the refused one still there.
    links = proj.get_links_for_com_object(_object_id(proj, SWITCH_2))
    assert [link.group_address_id for link in links] == plain
    assert _targets(window)[1] == ("OK", f"{address.address}  Shared")


def test_a_link_data_secure_refuses_shows_the_reason(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _secure_pair(proj)
    plain = _second_device(proj, "Plain")
    device = proj.find_device_by_node_id(plain)
    assert device is not None
    proj.set_secure_commissioning(device, False)
    (secured, _open) = _addresses(
        proj, ("1/1/1", "Secured", "1.001"), ("1/1/2", "Open", "1.001")
    )
    proj.set_group_address_security(secured, "On")
    window.add_device(plain)
    window.pick(0, "1/1/1  Secured")
    window.pick(1, "1/1/2  Open")
    name = _object(proj, STATUS_1).name
    assert window.link_all(2)[1:] == [f"{name}: {M.GA_SECURE_LINK_REFUSED}"]
    assert window.links() == {("Plain", SWITCH_1): ["1/1/2*"]}


def test_a_pair_refused_for_a_full_table_leaves_no_group_address(
    proj: ProjectService, window: MassLinkerWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    receiver, _shared, _sender = _full_receiver(proj, monkeypatch)
    name = "Full"
    proj.set_device_text(receiver, name=name)
    before = {ga.address for ga in proj.group_addresses}
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, STATUS_2))
    window.pick(1, _entry(proj, STATUS_1, name))
    created = _pairs(window)[0][1]
    result = window.link_all(2)
    assert result[0].endswith("1 error") and result[1].endswith(
        M.GA_SECURE_TABLES_FULL.format(device=f"1.1.2 {name}")
    )
    assert {ga.address for ga in proj.group_addresses} == before | {created}


# -- Object <> Object --------------------------------------------------------------------------


@pytest.mark.parametrize("start", ["1/1/300", "-5", "0/0/0", "1/1"])
def test_a_start_address_out_of_range_links_nothing(
    proj: ProjectService, window: MassLinkerWindow, start: str
) -> None:
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1))
    window.pick(3, _entry(proj, STATUS_2))
    window.enter("1:4", "2/0/1")
    assert window.shows(S.ML_START_HINT)
    window.enter(S.ML_START_ADDRESS, start)
    allowed = M.RANGE_ALLOWED.format(
        field=S.ML_START_ADDRESS, low="0/0/1", high="31/7/255"
    )
    assert window.shows(allowed) and not window.shows(S.ML_START_HINT)
    before = len(proj.history())
    window.click(S.ML_LINK_ALL.format(count=0))
    window.key(imgui.Key.enter)
    assert window.calls == 0 and len(proj.history()) == before
    assert window.panel._co_start == start  # pyright: ignore[reportPrivateUsage]
    # Without one it is the lowest free address, as the hint says.
    window.enter(S.ML_START_ADDRESS, "")
    assert window.shows(S.ML_START_HINT)
    window.link_all(2)
    assert {ga.address for ga in proj.group_addresses} == {"0/0/1", "0/0/2"}


def test_too_little_room_from_the_start_address_is_told(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1))
    window.pick(3, _entry(proj, STATUS_2))
    window.enter(S.ML_START_ADDRESS, "31/7/255")
    assert window.shows(S.NO_ROOM_FROM.format(start="31/7/255"))
    window.enter(S.ML_START_ADDRESS, "31/7/254")
    assert window.shows(S.ML_START_HINT)
    window.link_all(2)
    assert {ga.address for ga in proj.group_addresses} == {"31/7/254", "31/7/255"}


def test_find_free_range_takes_the_next_gap_for_all_rows(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _second_device(proj)
    # Free are 1/1/2 and 1/1/3, then 1/1/5 and 1/1/6, then all from 1/1/8 on.
    linked, *_ = _addresses(
        proj, ("1/1/1", "A", ""), ("1/1/4", "B", ""), ("1/1/7", "C", "")
    )
    for device in ("Kitchen", "Hall"):
        proj.link_com_object_to_ga(_object_id(proj, SWITCH_2, device), linked)
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1, "Hall"))
    window.pick(1, _entry(proj, STATUS_1, "Hall"))
    window.pick(2, _entry(proj, STATUS_2, "Hall"))
    window.pick(3, _entry(proj, SWITCH_2, "Hall"))
    window.enter("1:4", "1/1/8")
    window.enter(S.ML_START_ADDRESS, "1/1/1")
    before = len(proj.history())
    # The row with an address of its own and the pair that is linked need none.
    window.click(S.ML_FIND_RANGE)
    assert window.panel._co_start == "1/1/2"  # pyright: ignore[reportPrivateUsage]
    assert window.shows(S.ML_START_HINT)
    assert [row[1] for row in _pairs(window)] == ["1/1/2", "1/1/8", "1/1/3", ""]
    # With the typed one gone three are needed, and 1/1/8 is free.
    window.enter("1:4", "")
    window.click(S.ML_FIND_RANGE)
    assert window.panel._co_start == "1/1/8"  # pyright: ignore[reportPrivateUsage]
    # Typed in the table, it counts as used.
    window.enter(S.ML_START_ADDRESS, "1/1/7")
    window.enter("1:4", "1/1/9")
    window.click(S.ML_FIND_RANGE)
    assert window.panel._co_start == "1/1/10"  # pyright: ignore[reportPrivateUsage]
    assert len(proj.history()) == before  # nothing is created or reserved
    window.link_all(3)
    assert {ga.address for ga in proj.group_addresses} == {
        *("1/1/1", "1/1/4", "1/1/7"),
        *("1/1/9", "1/1/10", "1/1/11"),
    }


def test_find_free_range_tells_when_it_leaves_the_group_or_finds_nothing(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1))
    window.pick(3, _entry(proj, STATUS_2))
    window.enter(S.ML_START_ADDRESS, "1/1/255")
    window.click(S.ML_FIND_RANGE)
    assert window.panel._co_start == "1/2/0"  # pyright: ignore[reportPrivateUsage]
    told = S.ML_RANGE_ELSEWHERE.format(start="1/1/255", found="1/2/0")
    assert window.shows(told)
    # It stands until something is changed.
    window.enter(S.ML_START_ADDRESS, "31/7/255")
    assert not window.shows(told)
    window.click(S.ML_FIND_RANGE)
    assert window.panel._co_start == "31/7/255"  # pyright: ignore[reportPrivateUsage]
    nothing = S.ML_RANGE_NONE.format(start="31/7/255")
    assert window.shows(nothing)
    window.enter("0:4", "2/0/1")
    assert not window.shows(nothing)
    # Without a start address it looks from the first one on.
    window.enter(S.ML_START_ADDRESS, "")
    window.click(S.ML_FIND_RANGE)
    assert window.panel._co_start == "0/0/1"  # pyright: ignore[reportPrivateUsage]


def test_find_free_range_stays_in_view_in_a_narrow_window(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1))
    beside = window.place(S.ML_FIND_RANGE), window.place(S.ML_START_ADDRESS)
    assert beside[0][0] > beside[1][0] and abs(beside[0][1] - beside[1][1]) < 2
    window.width = 330.0
    below = window.place(S.ML_FIND_RANGE), window.place(S.ML_START_ADDRESS)
    assert below[0][1] > below[1][1] and below[0][0] < window.width / 2
    link_all = window.place(S.ML_LINK_ALL.format(count=1))
    assert below[0][1] < link_all[1] < 1100
    window.click(S.ML_FIND_RANGE)
    assert window.panel._co_start == "0/0/1"  # pyright: ignore[reportPrivateUsage]


def test_pairs_get_the_address_and_name_shown_in_one_undo_step(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _second_device(proj)
    # One in use, then a gap, and a name that is taken.
    _addresses(proj, ("1/1/1", "Used", "1.001"), ("1/1/3", "Kitchen light", ""))
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.enter(S.ML_START_ADDRESS, "1/1/1")
    window.enter(S.ML_NAME_TEMPLATE, "Kitchen light")
    window.pick(0, _entry(proj, SWITCH_1, "Hall"))
    window.pick(1, _entry(proj, STATUS_1, "Hall"))
    window.pick(3, _entry(proj, STATUS_2, "Hall"))
    window.enter("1:4", "1/1/4")
    window.enter("1:5", "Landing")
    assert [row[1:] for row in _pairs(window)] == [
        ("1/1/2", "Kitchen light (2)"),
        ("1/1/4", "Landing"),
        ("", ""),
        ("1/1/5", "Kitchen light (3)"),
    ]
    before = len(proj.history())
    assert window.link_all(3) == ["Linked 3 object pairs via new group addresses"]
    assert {ga.address: ga.name for ga in proj.group_addresses} == {
        "1/1/1": "Used",
        "1/1/2": "Kitchen light (2)",
        "1/1/3": "Kitchen light",
        "1/1/4": "Landing",
        "1/1/5": "Kitchen light (3)",
    }
    # The first group address of an object is also the one it sends on.
    assert window.links() == {
        ("Kitchen", STATUS_1): ["1/1/2*"],
        ("Hall", SWITCH_1): ["1/1/2*"],
        ("Kitchen", SWITCH_1): ["1/1/4*"],
        ("Hall", STATUS_1): ["1/1/4*"],
        ("Kitchen", SWITCH_2): ["1/1/5*"],
        ("Hall", STATUS_2): ["1/1/5*"],
    }
    assert len(window.rows()) == 4
    assert len(proj.history()) == before + 1
    assert proj.undo()
    assert window.links() == {} and len(proj.group_addresses) == 2


def test_a_pair_with_an_address_in_use_or_none_is_left_out(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _addresses(proj, ("1/1/1", "Used", "1.001"))
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    for row, target in enumerate((SWITCH_1, STATUS_2, SWITCH_2)):
        window.pick(row, _entry(proj, target))
        window.enter(f"{row}:5", f"Pair {row}")
    window.enter("0:4", "1/1/1")
    window.enter("1:4", "1/9/1")
    window.enter("2:4", "1/1/2")
    result = window.link_all(3)
    assert result[0].startswith("Linked 1 object pair ") and result[0].endswith(
        "2 errors"
    )
    in_use = M.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/1 Used")
    assert result[1] == f"Pair 0: {in_use}"
    assert result[2] == f"Pair 1: {M.GA_RENUMBER_FAILED}"
    assert {ga.address: ga.name for ga in proj.group_addresses} == {
        "1/1/1": "Used",
        "1/1/2": "Pair 2",
    }


def test_a_pair_without_a_free_address_is_not_linked_to_another_one(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.enter(S.ML_START_ADDRESS, "31/7/255")
    window.pick(0, _entry(proj, SWITCH_1))
    window.pick(2, _entry(proj, SWITCH_2))
    assert [row[1] for row in _pairs(window)] == ["31/7/255", "", "", ""]
    window.link_all(1)
    assert [ga.address for ga in proj.group_addresses] == ["31/7/255"]


def test_the_target_objects_offered_are_others_of_the_same_type(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    proj.set_param(_device(proj), _FUNCTION_SECOND, "1")
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    itself, dimming = _entry(proj, STATUS_1), _entry(proj, 324)
    window.click("0:target")
    offered = set(window._places)  # pyright: ignore[reportPrivateUsage]
    assert _entry(proj, SWITCH_1) in offered
    assert not {itself, dimming} & offered
    window.click(S.ML_MATCHING_DPT_ONLY)
    offered = set(window._places)  # pyright: ignore[reportPrivateUsage]
    assert dimming in offered and itself not in offered


def test_a_name_being_typed_stays_in_its_row_when_one_above_goes(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    hall = _second_device(proj)
    window.click(S.ML_TAB_CO_CO)
    window.add_device(hall)
    window.add_device(_node(proj))
    window.pick(4, _entry(proj, SWITCH_1))
    window.start_typing("4:5", "Land")
    proj.remove_device(hall)
    window.frame(2)
    imgui.get_io().add_input_characters_utf8("ing")
    window.frame(2)
    assert [row[2] for row in _pairs(window)] == ["Landing", "", "", ""]


# -- pairs that are linked already -------------------------------------------------------------


def _linked(*addresses: str) -> str:
    return S.ML_PAIR_LINKED.format(addresses=", ".join(addresses))


def _states(window: MassLinkerWindow) -> list[str]:
    """What the status column of each row of Object <> Object says."""
    return [row[5] if len(row) > 5 else "" for row in window.rows()]


def _two_pairs(proj: ProjectService, window: MassLinkerWindow) -> None:
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1))
    window.pick(2, _entry(proj, SWITCH_2))


def test_a_second_click_on_link_all_links_no_pair_again(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _two_pairs(proj, window)
    window.link_all(2)
    linked = window.links()
    assert len(proj.group_addresses) == 2

    calls = window.calls
    window.click(S.ML_LINK_ALL.format(count=0))
    assert window.calls == calls
    assert len(proj.group_addresses) == 2 and window.links() == linked
    assert _states(window) == [_linked("0/0/1"), "", _linked("0/0/2"), ""]
    # Nothing is offered for them any more.
    assert [row[1:] for row in _pairs(window)] == [("", "")] * 4

    # A row chosen afterwards is the only one linked.
    window.pick(1, _entry(proj, STATUS_2))
    window.link_all(1)
    assert [ga.address for ga in proj.group_addresses] == ["0/0/1", "0/0/2", "0/0/3"]


def test_pairs_can_be_linked_again_after_undo(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _two_pairs(proj, window)
    window.enter("2:4", "1/1/1")
    shown = _pairs(window)
    window.link_all(2)
    linked = window.links()
    assert _states(window) == [_linked("0/0/1"), "", _linked("1/1/1"), ""]

    assert proj.undo()
    assert _states(window) == [""] * 4 and _pairs(window) == shown
    assert proj.redo()
    assert _states(window) == [_linked("0/0/1"), "", _linked("1/1/1"), ""]
    assert proj.undo()
    window.link_all(2)
    assert window.links() == linked


def test_an_address_that_was_typed_does_not_link_its_pair_twice(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _two_pairs(proj, window)
    window.pick(2, NONE)
    window.enter("0:4", "1/1/1")
    window.link_all(1)
    # The typed address is free again, but it was used for this pair.
    assert proj.set_group_address_address(proj.group_addresses[0].id, "1/1/9")
    assert _states(window)[0] == _linked("1/1/9")
    calls = window.calls
    window.click(S.ML_LINK_ALL.format(count=0))
    assert window.calls == calls


def test_a_refused_pair_stays_with_the_reason_and_can_be_tried_again(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _addresses(proj, ("1/1/1", "Used", "1.001"))
    _two_pairs(proj, window)
    window.enter("2:4", "1/1/1")
    window.link_all(2)
    first, _, refused, _ = _states(window)
    assert first == _linked("0/0/1")
    assert refused == M.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/1 Used")

    # Tried again as it is, then with another address: the reason goes with the change.
    window.link_all(1)
    assert _states(window)[2] == refused
    window.enter("2:4", "1/1/2")
    assert _states(window)[2] == ""
    window.link_all(1)
    assert _states(window) == [_linked("0/0/1"), "", _linked("1/1/2"), ""]
    assert len(proj.group_addresses) == 3


def test_a_refused_pair_linked_elsewhere_is_shown_as_linked(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    used = _addresses(proj, ("1/1/1", "Used", "1.001"))[0]
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.pick(0, _entry(proj, SWITCH_1))
    window.enter("0:4", "1/1/1")
    window.link_all(1)
    assert _states(window)[0] == M.TOPOLOGY_ADDRESS_IN_USE.format(address="1/1/1 Used")
    for number in (STATUS_1, SWITCH_1):
        proj.link_com_object_to_ga(
            _object_id(proj, number), used, is_sending=number == STATUS_1
        )
    assert _states(window)[0] == _linked("1/1/1")
    # It is done now, so there is nothing to try again.
    calls = window.calls
    window.click(S.ML_LINK_ALL.format(count=0))
    assert window.calls == calls


def test_a_refusal_of_everything_shows_in_every_row(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _two_pairs(proj, window)
    window.panel._on_link_co_co = lambda _pairs, _refused: (0, ["all undone"])  # pyright: ignore[reportPrivateUsage]
    window.link_all(2)
    assert _states(window) == ["all undone", "", "all undone", ""]


def test_a_pair_sharing_an_address_is_shown_and_linked_only_on_purpose(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    ids = _addresses(proj, ("1/1/1", "A", "1.001"), ("1/1/2", "B", "1.001"))
    for ga_id in ids:
        # The target of the pair sends here: the direction does not matter.
        for number in (SWITCH_1, STATUS_1):
            proj.link_com_object_to_ga(
                _object_id(proj, number), ga_id, is_sending=ga_id == ids[0]
            )
    # An address only one of the two has does not count.
    proj.link_com_object_to_ga(_object_id(proj, STATUS_2), ids[0], is_sending=True)
    _two_pairs(proj, window)
    both = _linked("1/1/1", "1/1/2")
    assert _states(window) == [both, "", "", ""]
    assert [row[1] for row in _pairs(window)] == ["", "", "0/0/1", ""]

    # An address they share is no new one.
    window.enter("0:4", "1/1/2")
    window.click(S.ML_LINK_ALL.format(count=1))
    window.click(S.ML_OK)
    assert len(proj.group_addresses) == 3

    window.enter("0:4", "1/1/3")
    # Now it gets a name like any other pair.
    assert _pairs(window)[0][1:] == ("1/1/3", _object(proj, STATUS_1).name)
    window.link_all(1)
    assert _states(window)[0] == _linked("1/1/1", "1/1/2", "1/1/3")
    assert len(proj.group_addresses) == 4


def test_linked_pairs_stay_marked_while_the_project_is_busy(
    proj: ProjectService, window: MassLinkerWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    _two_pairs(proj, window)
    window.link_all(2)
    marked = _states(window)
    # As a project held by a background task reads.
    window.panel._get_links_for_co = lambda _co: []  # pyright: ignore[reportPrivateUsage]
    window.panel._is_loading = lambda: True  # pyright: ignore[reportPrivateUsage]
    calls = window.calls
    window.click(S.ML_LINK_ALL.format(count=0))
    assert window.calls == calls and _states(window) == marked


# -- rows --------------------------------------------------------------------------------------


def test_adding_a_device_says_why_nothing_is_added(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    window.click(S.ML_ADD_DEVICE)
    assert window.shows(S.ML_NOTE_NO_DEVICE)
    window.add_device(_node(proj))
    assert len(window.rows()) == 4
    window.click(S.ML_ADD_DEVICE)
    assert window.shows(S.ML_NOTE_ALL_LISTED.format(device="1.1.1  Kitchen"))
    assert len(window.rows()) == 4


def test_rows_are_removed_one_by_one_and_all_at_once(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _addresses(proj, ("1/1/1", "A", "1.001"), ("1/1/2", "B", "1.001"))
    window.add_device(_node(proj))
    window.click(S.ML_TAB_CO_CO)
    window.add_device(_node(proj))
    window.click("##rm20")
    assert [row[0].split()[2] for row in window.rows()] == ["#253", "#262", "#261"]
    window.click(S.ML_TAB_GA_CO)
    window.pick(0, "1/1/1  A")
    window.pick(2, "1/1/2  B")
    window.click("##rm10")
    assert [(row[2].split()[0], row[-1]) for row in window.rows()] == [
        ("#253", NONE),
        ("#262", "1/1/2  B"),
        ("#261", NONE),
    ]
    window.link_all(1)
    assert window.links() == {("Kitchen", STATUS_2): ["1/1/2*"]}
    window.click(S.ML_CLEAR_ALL)
    assert window.shows(S.ML_TABLE_EMPTY)
    # Only this table.
    window.click(S.ML_TAB_CO_CO)
    assert len(window.rows()) == 3


def test_the_picker_adds_the_ticked_objects_once(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _second_device(proj)
    window.add_device(_node(proj))
    window.click("##rm10")
    window.click(S.ML_ADD_OBJECTS)
    window.click("##ml_pick_flt")
    imgui.get_io().add_input_characters_utf8("hall")
    window.frame(2)
    # Only the device the filter leaves.
    window.click(S.ML_SELECT_ALL)
    window.click(f"{_entry(proj, SWITCH_1, 'Hall').replace('##c', '##co')}")
    window.click(S.ML_ADD_SELECTED)
    rows = [(row[1].split()[1], row[2].split()[0]) for row in window.rows()]
    assert rows == [
        ("Kitchen", "#253"),
        ("Kitchen", "#262"),
        ("Kitchen", "#261"),
        ("Hall", "#254"),
        ("Hall", "#262"),
        ("Hall", "#261"),
    ]
    # Canceled: nothing, and nothing ticked the next time.
    window.click(S.ML_ADD_OBJECTS)
    window.click(f"{_entry(proj, STATUS_1).replace('##c', '##co')}")
    window.click(S.ML_CANCEL)
    window.click(S.ML_ADD_OBJECTS)
    window.click(S.ML_ADD_SELECTED)
    assert len(window.rows()) == 6
    window.click(S.ML_ADD_OBJECTS)
    window.click(f"{_entry(proj, STATUS_1).replace('##c', '##co')}")
    window.click(f"{_entry(proj, SWITCH_1).replace('##c', '##co')}")
    window.click(S.ML_ADD_SELECTED)
    assert [row[2].split()[0] for row in window.rows()][6:] == ["#254"]


def test_the_log_lists_what_was_linked(
    proj: ProjectService, window: MassLinkerWindow
) -> None:
    _addresses(proj, ("1/1/1", "A", "1.001"))
    window.add_device(_node(proj))
    window.pick(0, "1/1/1  A")
    window.link_all(1)
    window.link_all(1)
    window.click(S.ML_TAB_LOG)
    window.frame()
    logged = [text.partition("]  ")[2] for text in window.texts if text[:1] == "["]
    assert logged == [
        "Linked 0 objects to group addresses  1 error",
        "Linked 1 object to a group address",
    ]
    window.click(S.ML_LOG_CLEAR)
    assert window.shows(S.ML_LOG_EMPTY)
