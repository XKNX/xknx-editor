"""What Recover writes into the project stays right when the project changes meanwhile: Search
Again only replaces the device it added, nothing is written while a background task holds the
project, and a device that could not be added leaves nothing behind for the next one."""

from __future__ import annotations

import dataclasses
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from editor_gui.plugins.mcp.tools.recover import (
    _entry,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.recover.service import RecoverEntry
from editor_gui.plugins.recover.strings import S
from editor_gui.plugins.recover.tests import test_project_switch as switch
from editor_gui.plugins.recover.tests.test_project_switch import Recovery
from xknxeditor.recover import RecoveredDevice
from xknxeditor.recover.recover import com_object_ref_by_number
from xknxeditor.recover.tables_decode import DecodedLink

files = switch.files
recovery = switch.recovery

_GROUP_ADDRESS = 0x0B00  # 1/3/0


@contextmanager
def _held(recovery: Recovery) -> Iterator[None]:
    """A background task holds the project, as an import into the catalog does."""
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with recovery.project.io_lock:
            held.set()
            release.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(10)
    try:
        assert recovery.project.loading
        yield
    finally:
        release.set()
        thread.join()


# --- Search Again replaces only the device it added --------------------------------------


def _add_by_hand(recovery: Recovery, *, address: int, same_product: bool) -> None:
    entry, project = recovery.entry, recovery.project
    segment_id = project.find_or_create_segment_for_address("1.1.3")
    assert entry.product_ref_id is not None
    added = project.add_device(
        entry.product_ref_id if same_product else f"{entry.product_ref_id}-2",
        entry.hardware2program_ref_id,
        "By hand",
        entry.application,
        segment_id=segment_id,
        address=address,
    )
    assert added is not None


def _undo_the_add(recovery: Recovery) -> None:
    while recovery.project.devices:
        assert recovery.project.undo()


def _delete(recovery: Recovery) -> None:
    ((node_id, _name, _value),) = recovery.devices()
    recovery.project.remove_device(node_id)


@pytest.mark.parametrize(
    ("address", "same_product"),
    [(7, True), (3, False)],
    ids=["other address", "other product"],
)
@pytest.mark.parametrize("remove", [_undo_the_add, _delete], ids=["undone", "deleted"])
def test_search_again_leaves_another_device_with_the_same_id_alone(
    recovery: Recovery,
    remove: Callable[[Recovery], None],
    address: int,
    same_product: bool,
) -> None:
    service, entry = recovery.service, recovery.entry
    assert service.apply_to_open_project() == 1
    added_id = entry.device_id
    remove(recovery)
    _add_by_hand(recovery, address=address, same_product=same_product)
    before, cursor = recovery.devices(), recovery.project.cursor
    # The database gave the number of the removed device to the new one.
    assert [device[:2] for device in before] == [(added_id, "By hand")]
    service.start_search_again()
    recovery.finish_search()
    service.poll()
    assert recovery.devices() == before
    assert recovery.project.cursor == cursor
    # The result is kept, and the window and an MCP client say why it is not in the project.
    assert entry.recovered is not None and entry.recovered.parameters.complete
    assert S.NOT_REPLACED in service.entry_detail(entry)
    assert _entry(service, entry)["error"] == S.NOT_REPLACED


def _move(recovery: Recovery) -> None:
    ((node_id, _name, _value),) = recovery.devices()
    recovery.project.set_device_individual_address(node_id, "1.1.3", "1.1.9")


@pytest.mark.parametrize("automatic", [False, True], ids=["by hand", "automatic"])
def test_search_again_keeps_a_device_whose_address_was_changed(
    recovery: Recovery, automatic: bool
) -> None:
    service, entry = recovery.service, recovery.entry
    assert service.apply_to_open_project() == 1
    _move(recovery)
    service.auto_apply = automatic
    before = recovery.devices()
    service.start_search_again()
    recovery.finish_search()
    # Nor is the result added next to it by itself.
    service.poll()
    assert recovery.devices() == before
    assert [d.individual_address for d in recovery.project.devices] == ["1.1.9"]
    assert entry.error == S.NOT_REPLACED
    # The user can still add it, as a device of its own.
    assert not service.is_applied(entry)
    assert service.apply_to_open_project() == 1
    assert entry.error is None
    assert sorted(
        (d.individual_address, value)
        for d, (_id, _name, value) in zip(
            recovery.project.devices, recovery.devices(), strict=True
        )
    ) == [("1.1.3", "5"), ("1.1.9", before[0][2])]


def test_search_again_replaces_a_device_that_was_renamed(recovery: Recovery) -> None:
    service = recovery.service
    assert service.apply_to_open_project() == 1
    ((node_id, name, _value),) = recovery.devices()
    recovery.project.set_device_name(node_id, name, "Renamed")
    service.start_search_again()
    recovery.finish_search()
    assert [value for _id, _name, value in recovery.devices()] == ["5"]
    assert recovery.entry.error is None


def test_search_again_replaces_a_device_added_again_by_redo(recovery: Recovery) -> None:
    service, project = recovery.service, recovery.project
    assert service.apply_to_open_project() == 1
    _undo_the_add(recovery)
    while project.redo():
        pass
    service.start_search_again()
    recovery.finish_search()
    assert [value for _id, _name, value in recovery.devices()] == ["5"]


# --- nothing is written while a background task holds the project ------------------------


def test_a_search_that_ends_while_the_project_is_held_is_applied_afterwards(
    recovery: Recovery,
) -> None:
    service = recovery.service
    assert service.apply_to_open_project() == 1
    before = recovery.devices()
    service.start_search_again()
    with _held(recovery):
        recovery.finish_search()
        service.poll()
        # The result is there and nothing waits for the project.
        assert (service.phase, service.busy) == ("recovered", False)
    assert recovery.devices() == before
    service.poll()
    assert [value for _id, _name, value in recovery.devices()] == ["5"]
    # Once.
    cursor = recovery.project.cursor
    service.poll()
    assert recovery.project.cursor == cursor


def test_a_search_that_ends_while_another_project_is_opened_changes_neither(
    recovery: Recovery,
) -> None:
    service = recovery.service
    assert service.apply_to_open_project() == 1
    service.start_search_again()
    with _held(recovery):
        recovery.finish_search()
    recovery.open("B")
    before = recovery.devices()
    service.poll()
    assert recovery.devices() == before


def test_a_device_read_while_the_project_is_held_is_added_afterwards(
    recovery: Recovery,
) -> None:
    service, entry = recovery.service, recovery.entry
    _link(entry, 1)
    service.auto_apply = True
    with _held(recovery):
        # Nor can it be added by hand meanwhile: the button is off.
        assert service.waiting()
        service.poll()
        service.poll()
    assert not service.waiting()
    assert recovery.devices() == []
    assert (entry.error, entry.applied) == (None, False)
    service.poll()
    assert service.is_applied(entry)
    assert _linked_addresses(recovery) == {"1.1.3": ["1/3/0"]}
    # One undo step for the device, as always.
    service.poll()
    assert len(recovery.devices()) == 1


def test_an_add_by_hand_waits_for_the_project(recovery: Recovery) -> None:
    held = threading.Event()

    def hold() -> None:
        with recovery.project.io_lock:
            held.set()
            threading.Event().wait(0.3)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(10)
    assert recovery.service.apply_to_open_project() == 1
    thread.join()
    assert len(recovery.devices()) == 1


# --- a device that could not be added leaves nothing for the next one --------------------


def _link(entry: RecoverEntry, count: int) -> None:
    """Link the first ``count`` group objects of ``entry`` to the same group address."""
    assert entry.recovered is not None and entry.application is not None
    numbers = list(com_object_ref_by_number(entry.application))[:count]
    entry.recovered = dataclasses.replace(
        entry.recovered,
        group_addresses=[_GROUP_ADDRESS],
        links=[
            DecodedLink(
                group_address=_GROUP_ADDRESS, group_object_number=number, sending=True
            )
            for number in numbers
        ],
    )


def _linked_addresses(recovery: Recovery) -> dict[str, list[str]]:
    """The group addresses the group objects of each device are linked to."""
    project = recovery.project
    printed = {ga.id: ga.address for ga in project.group_addresses}
    return {
        device.individual_address: [
            printed[link.group_address_id]
            for com_object in device.com_objects
            if com_object.db_id is not None
            for link in project.get_links_for_com_object(com_object.db_id)
        ]
        for device in project.devices
    }


@pytest.mark.parametrize("automatic", [False, True], ids=["by hand", "automatic"])
def test_a_failed_device_does_not_cost_the_next_one_its_links(
    recovery: Recovery, monkeypatch: pytest.MonkeyPatch, automatic: bool
) -> None:
    service, project, first = recovery.service, recovery.project, recovery.entry
    _link(first, 1)
    assert first.recovered is not None
    recovered: RecoveredDevice = dataclasses.replace(
        first.recovered, address="1.1.4", device_address=0x1104
    )
    second = dataclasses.replace(first, address="1.1.4", recovered=recovered)
    service.entries = [first, second]
    recalculate = project.recalculate_params
    calls: list[int] = []

    def fail_once(node_id: int, *args: Any, **kwargs: Any) -> Any:
        # The step after the links.
        calls.append(node_id)
        if len(calls) == 1:
            raise RuntimeError("refused")
        return recalculate(node_id, *args, **kwargs)

    monkeypatch.setattr(project, "recalculate_params", fail_once)
    service.auto_apply = automatic
    if automatic:
        service.poll()
    else:
        assert service.apply_to_open_project() == 1
    assert (first.error, service.is_applied(second)) == ("refused", True)
    assert _linked_addresses(recovery) == {"1.1.4": ["1/3/0"]}
