"""Another project opened while devices are recovered: a device added to the project before is
replaced by the result of a search again only there, and can be added to the next one as well.
Database ids start again in every project, so its id means another device in the next one."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from editor_mcp.tools.recover import (
    _entry,  # pyright: ignore[reportPrivateUsage]
)

from editor_gui.plugins.recover.tests.project_switch_support import Recovery
from editor_gui.plugins.recover.tests.project_switch_support import files as files
from editor_gui.plugins.recover.tests.project_switch_support import recovery as recovery
from xknxeditor.app.plugins.recover.messages import S


def _other_project(recovery: Recovery) -> None:
    recovery.open("B")


def _reopened(recovery: Recovery) -> None:
    # The file may have been changed meanwhile, by a restored backup or another editor.
    recovery.open("A")


def _same_project(_recovery: Recovery) -> None:
    pass


def _saved_as(recovery: Recovery) -> None:
    recovery.project.save_as(recovery.folder / "copy.xknx")


@pytest.mark.parametrize("automatic", [False, True], ids=["by hand", "automatic"])
@pytest.mark.parametrize("running", [False, True], ids=["before", "while running"])
@pytest.mark.parametrize(
    "switch", [_other_project, _reopened], ids=["other project", "opened again"]
)
def test_search_again_leaves_the_devices_of_another_session_alone(
    recovery: Recovery,
    switch: Callable[[Recovery], None],
    running: bool,
    automatic: bool,
) -> None:
    service = recovery.service
    service.auto_apply = automatic
    if automatic:
        service.poll()
    else:
        assert service.apply_to_open_project() == 1
    # The id of the device added is one of a device in project B too.
    assert [device[0] for device in recovery.devices()] == [1]
    if running:
        service.start_search_again()
        switch(recovery)
    else:
        switch(recovery)
        service.start_search_again()
    before, cursor = recovery.devices(), recovery.project.cursor
    assert [device[0] for device in before] == [1]
    recovery.finish_search()
    # Nor is it added there by itself in the frames after that.
    service.poll()
    assert recovery.devices() == before
    assert recovery.project.cursor == cursor
    # The result itself is kept.
    assert recovery.entry.recovered is not None
    assert recovery.entry.recovered.parameters.complete


@pytest.mark.parametrize("between", [_same_project, _saved_as], ids=["now", "save as"])
def test_search_again_replaces_the_device_in_its_own_project(
    recovery: Recovery, between: Callable[[Recovery], None]
) -> None:
    assert recovery.service.apply_to_open_project() == 1
    ((_id, name, value),) = recovery.devices()
    assert value != "5"
    recovery.service.start_search_again()
    between(recovery)
    recovery.finish_search()
    assert [device[1:] for device in recovery.devices()] == [(name, "5")]


@pytest.mark.parametrize("automatic", [False, True], ids=["by hand", "automatic"])
def test_a_device_added_to_another_project_can_be_added_to_the_open_one(
    recovery: Recovery, automatic: bool
) -> None:
    service, entry = recovery.service, recovery.entry
    service.auto_apply = automatic
    if automatic:
        service.poll()
    else:
        assert service.apply_to_open_project() == 1
    assert service.is_applied(entry)
    assert _entry(service, entry)["applied"] is True
    recovery.open("B")
    assert not service.is_applied(entry)
    assert _entry(service, entry)["applied"] is False
    # Only when asked for, not by itself.
    service.poll()
    assert [device[1] for device in recovery.devices()] == ["B device"]
    assert service.apply_to_open_project() == 1
    assert service.is_applied(entry)
    assert [device[1] for device in recovery.devices()] == ["B device", "Recovered"]
    # Once.
    assert service.apply_to_open_project() == 0
    assert len(recovery.devices()) == 2
    # From now on a search again replaces it here, and only it.
    service.start_search_again()
    recovery.finish_search()
    assert [device[1:] for device in recovery.devices()] == [
        ("B device", None),
        ("Recovered", "5"),
    ]


def test_a_device_found_in_the_project_is_not_replaced(recovery: Recovery) -> None:
    service, entry = recovery.service, recovery.entry
    assert service.apply_to_open_project() == 1
    _reopened(recovery)
    # A device is at its address already. It may be another one than the one added before.
    assert service.apply_to_open_project() == 0
    assert (entry.state, service.is_applied(entry)) == (S.STATE_EXISTS, True)
    before = recovery.devices()
    service.start_search_again()
    recovery.finish_search()
    assert recovery.devices() == before


def test_a_device_skipped_in_one_project_is_not_shown_as_skipped_in_the_next(
    recovery: Recovery,
) -> None:
    service, entry = recovery.service, recovery.entry
    assert service.apply_to_open_project() == 1
    _reopened(recovery)
    assert service.apply_to_open_project() == 0
    assert service.entry_state(entry) == S.STATE_EXISTS
    assert _entry(service, entry)["status"] == "exists"
    # Project B does not have it: nothing says it does, before and after it is added.
    recovery.open("B")
    assert service.entry_state(entry) == S.STATE_INCOMPLETE
    assert _entry(service, entry)["status"] == "incomplete"
    assert _entry(service, entry)["state"] == S.STATE_INCOMPLETE
    assert service.apply_to_open_project() == 1
    assert service.entry_state(entry) == S.STATE_INCOMPLETE
