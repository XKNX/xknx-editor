"""Moving, deleting and typing several group addresses is one undo step that changes all of them or
none."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.bulk_undo_support import _secure_pair
from xknxeditor.proj.core import event_store
from xknxeditor.proj.core.events import RemoveGroupAddress, SetGroupAddressAddress
from xknxeditor.proj.models import Device

_ADDRESSES = ("1/1/1", "1/1/2", "1/2/1", "2/1/1")


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    _, service, _ = _project_with_device(tmp_path)
    for address in _ADDRESSES:
        service.create_group_address(address, f"GA {address}")
    yield service
    service.close()


def _ids(proj: ProjectService) -> list[int]:
    by_name = {ga.name: ga.id for ga in proj.group_addresses}
    return [by_name[f"GA {address}"] for address in _ADDRESSES]


def _state(proj: ProjectService) -> list[tuple[int, str, str | None]]:
    return sorted((g.id, g.address, g.datapoint_type) for g in proj.group_addresses)


def _group(proj: ProjectService, address: str) -> int:
    return next(
        middle.id
        for main in proj.get_group_range_tree()
        for middle in main.children
        if middle.address == address
    )


def _link(proj: ProjectService, *ga_ids: int) -> None:
    objects = [c.db_id for c in proj.devices[0].com_objects if c.db_id is not None]
    for object_id, ga_id in zip(objects, ga_ids, strict=False):
        assert proj.link_com_object_to_ga(object_id, ga_id) is not None


_Edit = Callable[[ProjectService, list[int]], str | None]
_EDITS: dict[str, tuple[_Edit, Callable[[int], str]]] = {
    "move": (
        lambda proj, ids: proj.move_group_addresses(ids, _group(proj, "2/1")),
        S.HISTORY_EV_MOVE_GROUP_ADDRESSES,
    ),
    "remove": (
        lambda proj, ids: proj.remove_group_addresses(ids),
        S.HISTORY_EV_REMOVE_GROUP_ADDRESSES,
    ),
    "type": (
        lambda proj, ids: proj.set_group_addresses_dpt(ids, "1.001"),
        S.HISTORY_EV_SET_GROUP_ADDRESSES_DPT,
    ),
}


@pytest.mark.parametrize("name", list(_EDITS))
def test_an_edit_of_several_is_one_named_step(proj: ProjectService, name: str) -> None:
    edit, label = _EDITS[name]
    ids, state, steps = _ids(proj)[:3], _state(proj), len(proj.history())
    assert edit(proj, ids) is None
    changed = set(_state(proj)) ^ set(state)
    assert {ga_id for ga_id, _, _ in changed} == set(ids)
    assert len(proj.history()) == steps + 1
    entries = {entry.id: entry.display_text for entry in proj.history()}
    assert entries[max(entries)] == label(3).format(count=3)
    assert proj.undo()
    assert _state(proj) == state
    assert proj.redo()
    assert _state(proj) != state


@pytest.mark.parametrize("name", list(_EDITS))
def test_none_is_changed_while_a_linked_device_is_programmed(
    proj: ProjectService, name: str
) -> None:
    edit, _ = _EDITS[name]
    ids = _ids(proj)[:3]
    _link(proj, ids[2])
    node = proj.devices[0].node_id
    state, history = _state(proj), proj.history()
    told: list[str] = []
    proj.set_programming_guard(
        lambda each: "busy" if each in (None, node) else None, told.append
    )
    # The caller tells the reason, once.
    assert edit(proj, ids) == "busy"
    assert told == []
    assert (_state(proj), proj.history()) == (state, history)
    # Those that are not linked with the device can be changed.
    assert edit(proj, ids[:2]) is None


@pytest.mark.parametrize("name", list(_EDITS))
def test_an_address_that_is_gone_changes_none(proj: ProjectService, name: str) -> None:
    edit, _ = _EDITS[name]
    state, history = _state(proj), proj.history()
    assert edit(proj, [*_ids(proj)[:2], 999]) == S.ELEMENT_DELETED
    assert (_state(proj), proj.history()) == (state, history)


def test_what_is_in_the_group_already_stays(proj: ProjectService) -> None:
    ids, history = _ids(proj), proj.history()
    assert proj.move_group_addresses([ids[3]], _group(proj, "2/1")) is None
    assert proj.history() == history
    assert proj.move_group_addresses(ids, _group(proj, "2/1")) is None
    addresses = {ga.id: ga.address for ga in proj.group_addresses}
    # Each keeps its number when it is free, in the order given.
    assert [addresses[i] for i in ids] == ["2/1/0", "2/1/2", "2/1/3", "2/1/1"]
    # The history counts only those moved.
    entries = {entry.id: entry.display_text for entry in proj.history()}
    assert entries[max(entries)] == S.HISTORY_EV_MOVE_GROUP_ADDRESSES(3).format(count=3)


def test_a_refused_move_puts_back_what_was_undone_before(proj: ProjectService) -> None:
    with proj.one_undo_step():
        for number in (0, *range(2, 256)):
            proj.create_group_address(f"2/1/{number}", "Full")
    proj.rename_group_address(_ids(proj)[0], "GA 1/1/1")
    proj.set_group_address_dpt(_ids(proj)[0], "1.001")
    assert proj.undo() and proj.can_redo()
    state = _state(proj)
    reason = proj.move_group_addresses(_ids(proj)[:3], _group(proj, "2/1"))
    assert reason is not None
    assert reason.splitlines()[0] == S.GA_NONE_MOVED(3).format(count=3)
    assert _state(proj) == state
    assert proj.can_redo()


def test_a_long_list_of_refused_ones_is_cut(proj: ProjectService) -> None:
    with proj.one_undo_step():
        for number in (0, *range(2, 256)):
            proj.create_group_address(f"2/1/{number}", "Full")
        for number in range(12):
            proj.create_group_address(f"3/1/{number}", f"More {number}")
    more = [ga.id for ga in proj.group_addresses if ga.name.startswith("More")]
    reason = proj.move_group_addresses(more, _group(proj, "2/1"))
    assert reason is not None
    lines = reason.splitlines()
    assert lines[1] == f"3/1/0 More 0: {S.GA_MOVE_NO_FREE}"
    assert len(lines) == 12 and lines[-1] == "+ 2 more"


def test_a_type_that_is_none_is_refused(proj: ProjectService) -> None:
    state, history = _state(proj), proj.history()
    assert proj.set_group_addresses_dpt(_ids(proj), "light")
    assert (_state(proj), proj.history()) == (state, history)
    assert proj.set_group_addresses_dpt(_ids(proj), "1.001") is None
    assert proj.set_group_addresses_dpt(_ids(proj), "") is None
    assert _state(proj) == state


def test_the_links_of_several_are_counted(proj: ProjectService) -> None:
    ids = _ids(proj)
    _link(proj, ids[0], ids[2], ids[2])
    assert proj.group_address_link_count(ids) == 3
    assert proj.group_address_link_count(ids[:2]) == 1
    assert proj.group_address_link_count(ids[1:2]) == 0


def _renumber(proj: ProjectService, ga_ids: list[int], *addresses: str) -> str | None:
    return proj.renumber_group_addresses(list(zip(ga_ids, addresses, strict=True)))


@pytest.mark.parametrize(
    "addresses",
    [
        pytest.param(("3/1/1", "3/1/2", "3/1/3"), id="renumber"),
        pytest.param(("1/1/9", "1/1/1", "1/1/2"), id="to numbers that get free"),
        pytest.param((), id="remove"),
    ],
)
def test_the_project_is_changed_and_compared_once(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, addresses: tuple[str, ...]
) -> None:
    """In one transaction, so that no device counts as loaded with other security tables when
    the editor ends in the middle; the tables are compared before and after it."""
    nodes, ids = _secure_pair(proj), _ids(proj)[:3]
    for node in nodes:
        device = proj.find_device_by_node_id(node)
        assert device is not None
        objects = [c.db_id for c in device.com_objects if c.db_id is not None]
        for object_id, ga_id in zip(objects, ids, strict=False):
            assert proj.link_com_object_to_ga(object_id, ga_id) is not None
    for node in nodes:
        proj.record_download(node, "full")
    state = _state(proj)
    steps: list[None] = []
    compared: list[None] = []
    append = event_store.EventStore.append
    tables = event_store.device_security_tables
    monkeypatch.setattr(
        event_store.EventStore,
        "append",
        lambda self, event: (steps.append(None), append(self, event))[1],
    )
    monkeypatch.setattr(
        event_store,
        "device_security_tables",
        lambda session: (compared.append(None), tables(session))[1],
    )
    if addresses:
        assert _renumber(proj, ids, *addresses) is None
    else:
        assert proj.remove_group_addresses(ids) is None
    assert (len(steps), len(compared)) == (1, 2)

    def loaded() -> set[bool]:
        pid = proj._pid  # pyright: ignore[reportPrivateUsage]
        assert pid is not None
        state = proj._svc._state(pid)  # pyright: ignore[reportPrivateUsage]
        rows = state.session.query(Device.communication_part_loaded)
        return {row for (row,) in rows.filter(Device.id.in_(nodes))}

    assert loaded() == {False}
    changed = _state(proj)
    assert proj.undo()
    assert (_state(proj), loaded()) == (state, {True})
    assert proj.redo()
    assert (_state(proj), loaded()) == (changed, {False})


def test_addresses_can_take_each_others_numbers(proj: ProjectService) -> None:
    ids, steps = _ids(proj)[:3], len(proj.history())
    assert _renumber(proj, ids, "1/1/9", "1/1/1", "1/1/2") is None
    addresses = {ga.id: ga.address for ga in proj.group_addresses}
    assert [addresses[i] for i in ids] == ["1/1/9", "1/1/1", "1/1/2"]
    assert len(proj.history()) == steps + 1


@pytest.mark.parametrize("wrong", ["2/1/1", "1/1/7", "1/8/1", "0/0/0", "?"])
def test_the_number_that_cannot_be_assigned_is_named(
    proj: ProjectService, wrong: str
) -> None:
    """One in use, one given twice, and three that are no group address."""
    ids, state, history = _ids(proj)[:3], _state(proj), proj.history()
    assert _renumber(proj, ids, "1/1/7", wrong, "1/1/8") == wrong
    assert (_state(proj), proj.history()) == (state, history)


def test_the_same_numbers_are_no_step(proj: ProjectService) -> None:
    history = proj.history()
    assert _renumber(proj, _ids(proj), *_ADDRESSES) is None
    assert proj.history() == history


def test_the_object_sends_on_the_first_address_that_stays(proj: ProjectService) -> None:
    ids = _ids(proj)
    first, second, *_ = [c.db_id for c in proj.devices[0].com_objects if c.db_id]
    for object_id, ga_ids in ((first, ids), (second, [ids[2], ids[0]])):
        for ga_id in ga_ids:
            assert proj.link_com_object_to_ga(object_id, ga_id) is not None

    def links(object_id: int) -> dict[int, bool]:
        found = proj.get_links_for_com_object(object_id)
        return {link.group_address_id: link.is_sending for link in found}

    before = links(first), links(second)
    assert before == (
        {ids[0]: True, ids[1]: False, ids[2]: False, ids[3]: False},
        {ids[2]: True, ids[0]: False},
    )
    assert proj.remove_group_addresses([ids[0], ids[1], ids[0]]) is None
    after = {ids[2]: True, ids[3]: False}, {ids[2]: True}
    assert (links(first), links(second)) == after
    newest = max(proj.history(), key=lambda entry: entry.id)
    label = S.HISTORY_EV_REMOVE_GROUP_ADDRESSES(2).format(count=2)
    assert newest.display_text == label
    assert proj.undo() and (links(first), links(second)) == before
    assert proj.redo() and (links(first), links(second)) == after


@pytest.mark.parametrize("name", ["move", "remove"])
def test_a_device_without_a_link_can_be_affected_too(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """KNX Secure: its security tables can change with those of the others."""
    state, history = _state(proj), proj.history()
    monkeypatch.setattr(proj, "_step_conflict", lambda _step: "busy")
    reason = _EDITS[name][0](proj, _ids(proj)[:3])
    assert reason is not None and "busy" in reason
    assert (_state(proj), proj.history()) == (state, history)


@pytest.mark.parametrize("name", ["renumber", "remove"])
def test_a_step_that_fails_midway_leaves_the_undone_one(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    ids = _ids(proj)[:3]
    proj.rename_group_address(ids[0], "Undone")
    assert proj.undo() and proj.can_redo()
    state, history = _state(proj), proj.history()
    event = SetGroupAddressAddress if name == "renumber" else RemoveGroupAddress
    apply = event.apply
    left = iter((True, False))

    def fail_second(self: Any, session: Any) -> None:
        apply(self, session)
        if not next(left):
            raise MemoryError

    monkeypatch.setattr(event, "apply", fail_second)
    with pytest.raises(MemoryError):
        if name == "remove":
            proj.remove_group_addresses(ids)
        else:
            _renumber(proj, ids, "3/1/1", "3/1/2", "3/1/3")
    assert (_state(proj), proj.history(), proj.can_redo()) == (state, history, True)
