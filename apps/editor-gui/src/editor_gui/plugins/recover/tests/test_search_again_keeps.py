"""Search Again takes nothing away from the user: a device it replaces in the project keeps what
no search can find, and one whose settings were changed since it was added is not replaced."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import Any

import pytest
from editor_mcp.tools.recover import (
    _entry,  # pyright: ignore[reportPrivateUsage]
)
from sqlalchemy import text

from editor_gui.plugins.recover.tests import project_switch_support as switch
from editor_gui.plugins.recover.tests.project_switch_support import Recovery
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.recover.recover import com_object_ref_by_number
from xknxeditor.recover.tables_decode import DecodedLink

files = switch.files
recovery = switch.recovery

_GROUP_ADDRESS = 0x0B00  # 1/3/0
_COMMENT = r"{\rtf1 Behind the door}"
_HINTS = r"{\rtf1 Ladder needed}"
_TABLES = (
    "areas",
    "lines",
    "segments",
    "devices",
    "module_instances",
    "parameters",
    "com_objects",
    "com_object_links",
    "device_additional_addresses",
    "device_addin_data",
    "device_binary_data",
    "group_ranges",
    "group_addresses",
    "functions",
    "function_group_addresses",
    "trades",
    "trade_devices",
)


def _link_first_object(recovery: Recovery) -> None:
    entry = recovery.entry
    assert entry.recovered is not None and entry.application is not None
    number = next(iter(com_object_ref_by_number(entry.application)))
    entry.recovered = dataclasses.replace(
        entry.recovered,
        group_addresses=[_GROUP_ADDRESS],
        links=[
            DecodedLink(
                group_address=_GROUP_ADDRESS, group_object_number=number, sending=True
            )
        ],
    )


def _added(recovery: Recovery) -> Device:
    """The device added to the project, linked to 1/3/0."""
    _link_first_object(recovery)
    assert recovery.service.apply_to_open_project() == 1
    return _device(recovery)


def _device(recovery: Recovery) -> Device:
    (device,) = recovery.project.devices
    return device


def _search_again(recovery: Recovery) -> None:
    recovery.service.start_search_again()
    recovery.finish_search()


def _value(recovery: Recovery) -> str | None:
    ((_id, _name, value),) = recovery.devices()
    return value


def _linked_object(recovery: Recovery) -> tuple[str, int, int, int]:
    """The linked group object: its id, its row, its link and the group address."""
    project = recovery.project
    ((ref_id, db_id, link),) = [
        (com_object.id, com_object.db_id, link)
        for com_object in _device(recovery).com_objects
        if com_object.db_id is not None
        for link in project.get_links_for_com_object(com_object.db_id)
    ]
    return ref_id, db_id, link.id, link.group_address_id


def _rows(recovery: Recovery) -> dict[str, list[dict[str, Any]]]:
    """Everything stored in the project of its devices, group addresses and buildings, but not
    when a device was last changed: undoing counts as a change. An empty JSON column is stored
    in two ways."""
    project: Any = recovery.project
    session = project._svc._state(project._pid).session
    return {
        table: [
            {
                key: None if value == "null" else value
                for key, value in row.items()
                if key != "last_modified"
            }
            for row in session.execute(text(f"SELECT * FROM {table}")).mappings()
        ]
        for table in _TABLES
    }


# --- what no search can find stays -------------------------------------------------------


def test_what_no_search_can_find_stays_with_the_device(recovery: Recovery) -> None:
    project = recovery.project
    device = _added(recovery)
    node_id = device.node_id
    project.set_device_text(node_id, name="Hall", description="Left of the door")
    project.set_comment("device", node_id, _COMMENT)
    project.set_comment("device", node_id, _HINTS, "installation_hints")
    project.set_completion_status("device", node_id, "Tested")
    project.set_device_commissioning(node_id, serial_number="00FA12345678")
    building = project.create_space(None, "Building", "House")
    room = project.create_space(building, "Room", "Hall")
    assert room is not None
    project.set_device_space(node_id, room)
    trade = project.create_trade(None, "Light")
    assert trade is not None
    project.add_trade_device(trade, node_id)
    function = project.create_function(room, "FT-0", "Hall light")
    assert function is not None
    *_object, ga_id = _linked_object(recovery)
    project.add_function_group_address(function, ga_id)
    before, cursor = _rows(recovery), project.cursor

    _search_again(recovery)

    assert (recovery.entry.error, _value(recovery)) == (None, "5")
    new_id = _device(recovery).node_id
    info = project.get_device_info(new_id)
    assert info is not None
    assert (info.name, info.description) == ("Hall", "Left of the door")
    assert info.serial_number == "00FA12345678"
    assert project.comment("device", new_id) == _COMMENT
    assert project.comment("device", new_id, "installation_hints") == _HINTS
    assert project.completion_status("device", new_id) == "Tested"
    place = project.device_place(new_id)
    assert place is not None and place.space_id == room
    assert place.trades == ((trade, 0),)
    # The function still has the group address the device is linked to.
    assert _linked_object(recovery)[3] == ga_id
    after = _rows(recovery)
    for table in ("functions", "function_group_addresses", "group_addresses"):
        assert after[table] == before[table]

    # One undo step, which brings all of it back as it was.
    assert project.cursor > cursor
    assert project.undo()
    assert _rows(recovery) == before
    assert project.redo()
    assert _rows(recovery) == after


def test_the_device_keeps_its_place_among_others(recovery: Recovery) -> None:
    project = recovery.project
    node_id = _added(recovery).node_id
    entry = recovery.entry
    assert entry.product_ref_id is not None
    segment = project.device_segments()[node_id]
    assert segment is not None
    trade = project.create_trade(None, "Light")
    assert trade is not None
    project.add_trade_device(trade, node_id)
    for address in (1, 9):
        other = project.add_device(
            entry.product_ref_id,
            entry.hardware2program_ref_id,
            f"Other {address}",
            entry.application,
            segment_id=segment,
            address=address,
        )
        assert other is not None
        project.add_trade_device(trade, other)
    before = _rows(recovery)
    listed = [d.node_id for d in project.devices]

    _search_again(recovery)

    places = {
        device.individual_address: place.trades
        for device in project.devices
        if (place := project.device_place(device.node_id)) is not None
    }
    assert places == {
        "1.1.3": ((trade, 0),),
        "1.1.1": ((trade, 1),),
        "1.1.9": ((trade, 2),),
    }
    assert project.undo()
    assert _rows(recovery) == before
    assert [d.node_id for d in project.devices] == listed


def test_the_device_stays_in_its_segment(recovery: Recovery) -> None:
    project = recovery.project
    node_id = _added(recovery).node_id
    found = project._line_of_segment(  # pyright: ignore[reportPrivateUsage]
        project.device_segments()[node_id]
    )
    assert found is not None
    segment = project.add_segment(found[1].id, "Second")
    assert segment is not None
    project.move_device_to_segment(node_id, segment)
    assert project.device_segments() == {node_id: segment}
    _search_again(recovery)
    assert _value(recovery) == "5"
    assert list(project.device_segments().values()) == [segment]


# --- a device whose settings were changed is not replaced --------------------------------


def _set_parameter(recovery: Recovery) -> None:
    recovery.project.set_param(_device(recovery), recovery.parameter, "7")


def _set_flag(recovery: Recovery) -> None:
    device = _device(recovery)
    ref_id = _linked_object(recovery)[0]
    com_object = device.find_com_object(ref_id)
    assert com_object is not None
    recovery.project.set_flag(device, ref_id, "read", not com_object.flags.read)


def _set_priority(recovery: Recovery) -> None:
    ref_id = _linked_object(recovery)[0]
    recovery.project.set_com_object_priority(_device(recovery), ref_id, "High")


def _describe_object(recovery: Recovery) -> None:
    ref_id = _linked_object(recovery)[0]
    recovery.project.set_com_object_description(_device(recovery), ref_id, "Lamp")


def _unlink(recovery: Recovery) -> None:
    _ref_id, db_id, link_id, ga_id = _linked_object(recovery)
    recovery.project.unlink_com_object_from_ga(link_id, db_id, ga_id, True)


def _link_another(recovery: Recovery) -> None:
    project = recovery.project
    db_id = _linked_object(recovery)[1]
    ga_id = project.create_group_address_value(_GROUP_ADDRESS + 1)
    assert ga_id is not None
    assert project.link_com_object_to_ga(db_id, ga_id) is not None


def _renumber(recovery: Recovery) -> None:
    ga_id = _linked_object(recovery)[3]
    assert recovery.project.renumber_group_addresses([(ga_id, "1/3/9")]) is None


_CHANGES = pytest.mark.parametrize(
    "change",
    [
        _set_parameter,
        _set_flag,
        _set_priority,
        _describe_object,
        _unlink,
        _link_another,
        _renumber,
    ],
)


@_CHANGES
def test_a_changed_device_is_not_replaced(
    recovery: Recovery, change: Callable[[Recovery], None]
) -> None:
    service, project, entry = recovery.service, recovery.project, recovery.entry
    _added(recovery)
    change(recovery)
    service.auto_apply = True
    before, cursor = _rows(recovery), project.cursor
    _search_again(recovery)
    service.poll()
    assert (_rows(recovery), project.cursor) == (before, cursor)
    # The window and an MCP client say why; the new result is kept.
    told = _entry(service, entry)
    assert (told["error"], told["applied"]) == (S.NOT_REPLACED_CHANGED, False)
    assert S.NOT_REPLACED_CHANGED in service.entry_detail(entry)
    assert entry.recovered is not None and entry.recovered.parameters.complete
    # Adding it says so again, and works once the user deleted the device.
    entry.error = None
    assert service.apply_to_open_project() == 0
    assert (_rows(recovery), entry.error) == (before, S.NOT_REPLACED_CHANGED)
    assert service.apply_error == S.APPLY_FAILED(1) % {"count": 1}
    project.remove_device(_device(recovery).node_id)
    assert service.apply_to_open_project() == 1
    assert (entry.error, _value(recovery)) == (None, "5")


@_CHANGES
def test_an_undone_change_is_none(
    recovery: Recovery, change: Callable[[Recovery], None]
) -> None:
    project = recovery.project
    _added(recovery)
    cursor = project.cursor
    change(recovery)
    assert project.cursor > cursor
    while project.cursor > cursor:
        assert project.undo()
    _search_again(recovery)
    assert (recovery.entry.error, _value(recovery)) == (None, "5")


def test_a_result_is_used_when_asked_for_once_the_change_is_undone(
    recovery: Recovery,
) -> None:
    service, project, entry = recovery.service, recovery.project, recovery.entry
    node_id = _added(recovery).node_id
    project.set_device_text(node_id, name="Hall")
    cursor = project.cursor
    _set_parameter(recovery)
    _search_again(recovery)
    assert entry.error == S.NOT_REPLACED_CHANGED
    while project.cursor > cursor:
        assert project.undo()
    assert service.apply_to_open_project() == 1
    assert [device[1:] for device in recovery.devices()] == [("Hall", "5")]
    assert (entry.error, service.is_applied(entry)) == (None, True)


# --- adding, renaming and undoing in any order is no change of the settings ---------------


def _undo_all(recovery: Recovery) -> None:
    while recovery.project.undo():
        pass


def _redo_all(recovery: Recovery) -> None:
    while recovery.project.redo():
        pass


def _rename(recovery: Recovery) -> None:
    device = _device(recovery)
    recovery.project.set_device_text(device.node_id, name=f"{device.name}+")


def _undo(recovery: Recovery) -> None:
    assert recovery.project.undo()


def _redo(recovery: Recovery) -> None:
    assert recovery.project.redo()


@pytest.mark.parametrize(
    ("steps", "name"),
    [
        ((_rename, _undo), "Recovered"),
        ((_rename, _undo, _redo), "Recovered+"),
        ((_rename, _undo_all, _redo_all), "Recovered+"),
        ((_undo_all, _redo_all, _rename), "Recovered+"),
        ((_rename, _rename, _undo), "Recovered+"),
    ],
)
def test_renaming_and_undoing_does_not_count(
    recovery: Recovery, steps: tuple[Callable[[Recovery], None], ...], name: str
) -> None:
    _added(recovery)
    for step in steps:
        step(recovery)
    _search_again(recovery)
    assert recovery.entry.error is None
    assert [device[1:] for device in recovery.devices()] == [(name, "5")]


@pytest.mark.parametrize("others", [0, 1], ids=["same id", "other id"])
def test_a_device_brought_back_by_undoing_the_replacement_is_replaced_again(
    recovery: Recovery, monkeypatch: pytest.MonkeyPatch, others: int
) -> None:
    """The database gives the id of a removed device to the next one only when it was the last."""
    project, entry = recovery.project, recovery.entry
    node_id = _added(recovery).node_id
    for address in range(20, 20 + others):
        assert entry.product_ref_id is not None
        project.add_device(
            entry.product_ref_id,
            entry.hardware2program_ref_id,
            "Other",
            entry.application,
            segment_id=project.device_segments()[node_id],
            address=address,
        )
    incomplete = entry.recovered
    _search_again(recovery)
    assert project.undo()
    # The next search starts from an incomplete result again.
    entry.recovered = incomplete
    _search_again(recovery)
    assert entry.error is None
    values = {name: value for _id, name, value in recovery.devices()}
    assert values["Recovered"] == "5"


def test_a_replacement_that_would_lose_something_is_taken_back(
    recovery: Recovery, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, entry = recovery.project, recovery.entry
    _added(recovery)
    before = _rows(recovery)
    monkeypatch.setattr(project, "take_over_place", lambda *_args: ["IP settings"])
    _search_again(recovery)
    assert _rows(recovery) == before
    assert entry.error == "IP settings"


def test_the_states_of_another_project_do_not_count(recovery: Recovery) -> None:
    service, project, entry = recovery.service, recovery.project, recovery.entry
    _added(recovery)
    recovery.open("B")
    recovery.open("A")
    # Found in the project opened again: it is not the one this session added.
    assert service.apply_to_open_project() == 0
    assert entry.device_id is None
    assert entry.added == ()
    before = _rows(recovery)
    _search_again(recovery)
    assert (_rows(recovery), project.can_redo()) == (before, False)
