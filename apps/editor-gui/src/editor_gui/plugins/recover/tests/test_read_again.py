"""What the list shows and what the project has stay the same: a device that is not in the project
any more can be added again, and the result of reading an added device again replaces it there, or
the entry says why not."""

from __future__ import annotations

import asyncio
import dataclasses
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any

import pytest
from editor_mcp.tools.recover import (
    _entry,  # pyright: ignore[reportPrivateUsage]
)

from editor_gui.plugins.recover.tests import project_switch_support as switch
from editor_gui.plugins.recover.tests.project_switch_support import Recovery
from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.recover import RecoveredDevice, RecoveredParameters

files = switch.files
recovery = switch.recovery

ReadAgain = Callable[..., None]


@pytest.fixture
def read_again(recovery: Recovery, monkeypatch: pytest.MonkeyPatch) -> ReadAgain:
    """Reads the device back with the value ``value`` (Recover Selected), up to the next frame."""
    found: list[RecoveredDevice | Exception] = []

    async def recover_device_at(*_args: Any, **_kwargs: Any) -> RecoveredDevice:
        result = found.pop()
        if isinstance(result, Exception):
            raise result
        return result

    class Routes:
        def __init__(self, *_args: Any) -> None:
            pass

        async def to(self, *_args: Any) -> tuple[int, bool]:
            return 254, False

        def got_through(self, *_args: Any) -> None:
            pass

    def run_async(work: Coroutine[Any, Any, Any]) -> Future[Any]:
        done: Future[Any] = Future()
        done.set_result(asyncio.run(work))
        return done

    service = recovery.service
    monkeypatch.setattr(recover_service, "recover_device_at", recover_device_at)
    monkeypatch.setattr(recover_service, "ReadingRoutes", Routes)
    monkeypatch.setattr(recover_service, "_SETTLE_SECONDS", 0)
    monkeypatch.setattr(service, "_factory_image", lambda _program: None)
    monkeypatch.setattr(service, "_native_reader", lambda _entry: None)
    api: Any = service._api  # pyright: ignore[reportPrivateUsage]
    api.catalog = SimpleNamespace(hardware_is_ip_enabled=lambda _program: False)
    api.connection = SimpleNamespace(
        master=None,
        xknx=object(),
        interface_max_apdu_length=254,
        local_device_refusal=lambda *_addresses: None,
        begin_operation=lambda *_args: True,
        end_operation=lambda *_args: None,
        run_async=run_async,
    )

    def read(value: str = "5", *, fail: bool = False, poll: bool = True) -> None:
        assert recovery.entry.recovered is not None
        found.append(
            TimeoutError("no answer")
            if fail
            else dataclasses.replace(
                recovery.entry.recovered,
                parameters=RecoveredParameters(
                    values={recovery.parameter: value}, unknown=[]
                ),
            )
        )
        service.start_recover()
        assert not found
        if poll:
            service.poll()

    return read


def _undo(recovery: Recovery) -> None:
    while recovery.project.devices:
        assert recovery.project.undo()


def _delete(recovery: Recovery) -> None:
    ((node_id, _name, _value),) = recovery.devices()
    recovery.project.remove_device(node_id)


_GONE = pytest.mark.parametrize("remove", [_undo, _delete], ids=["undone", "deleted"])


def _values(recovery: Recovery) -> list[str | None]:
    return [value for _id, _name, value in recovery.devices()]


# --- a device that is not in the project any more -----------------------------------------


@pytest.mark.parametrize("found", [False, True], ids=["added", "found"])
@_GONE
def test_a_device_that_is_gone_can_be_added_again(
    recovery: Recovery, remove: Callable[[Recovery], None], found: bool
) -> None:
    service, entry = recovery.service, recovery.entry
    service.auto_apply = True
    service.poll()
    assert service.is_applied(entry)
    if found:
        # As a new scan of the same device: the project has it already.
        entry = recovery.entry = dataclasses.replace(
            entry, applied=False, device_id=None, added=(), session=None
        )
        service.entries = [entry]
        assert service.apply_to_open_project() == 0
        assert (service.entry_state(entry), service.is_applied(entry)) == (
            S.STATE_EXISTS,
            True,
        )
    remove(recovery)
    assert not service.is_applied(entry)
    told = _entry(service, entry)
    assert (told["applied"], told["status"]) == (False, "incomplete")
    # Not by itself.
    service.poll()
    assert recovery.devices() == []
    assert service.apply_to_open_project() == 1
    assert len(recovery.devices()) == 1
    assert service.is_applied(entry)
    # Once.
    assert service.apply_to_open_project() == 0
    assert len(recovery.devices()) == 1


def test_a_device_brought_back_by_redo_is_in_the_project_again(
    recovery: Recovery,
) -> None:
    service, project = recovery.service, recovery.project
    assert service.apply_to_open_project() == 1
    _undo(recovery)
    assert not service.is_applied(recovery.entry)
    while project.redo():
        pass
    assert service.is_applied(recovery.entry)
    assert service.apply_to_open_project() == 0
    assert len(recovery.devices()) == 1


def test_another_device_at_the_address_is_told(recovery: Recovery) -> None:
    service, entry, project = recovery.service, recovery.entry, recovery.project
    assert service.apply_to_open_project() == 1
    _delete(recovery)
    assert entry.product_ref_id is not None
    other = project.add_device(
        f"{entry.product_ref_id}-2",
        entry.hardware2program_ref_id,
        "By hand",
        entry.application,
        segment_id=project.find_or_create_segment_for_address("1.1.3"),
        address=3,
    )
    # The database gave it the number of the deleted one.
    assert other == entry.device_id
    assert not service.is_applied(entry)
    assert service.apply_to_open_project() == 0
    assert service.entry_state(entry) == S.STATE_EXISTS
    assert [name for _id, name, _value in recovery.devices()] == ["By hand"]


@pytest.mark.parametrize("gone", [False, True])
def test_what_is_known_stays_while_a_background_task_holds_the_project(
    recovery: Recovery, gone: bool
) -> None:
    service, entry = recovery.service, recovery.entry
    assert service.apply_to_open_project() == 1
    if gone:
        _delete(recovery)
    assert service.is_applied(entry) is not gone
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with recovery.project.io_lock:
            held.set()
            release.wait(60)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(60)
        assert recovery.project.devices == []
        assert service.is_applied(entry) is not gone
    finally:
        release.set()
        thread.join()


# --- an added device read again -----------------------------------------------------------


@pytest.mark.parametrize("automatic", [False, True], ids=["by hand", "automatic"])
def test_an_added_device_read_again_is_replaced(
    recovery: Recovery, read_again: ReadAgain, automatic: bool
) -> None:
    service, project, entry = recovery.service, recovery.project, recovery.entry
    service.auto_apply = automatic
    if automatic:
        service.poll()
    else:
        assert service.apply_to_open_project() == 1
    ((node_id, _name, _value),) = before = recovery.devices()
    project.set_device_text(node_id, name="Hall")
    read_again("5")
    assert [device[1:] for device in recovery.devices()] == [("Hall", "5")]
    assert (entry.error, service.is_applied(entry)) == (None, True)
    # Once, in one undo step.
    cursor = project.cursor
    service.poll()
    assert project.cursor == cursor
    assert project.undo()
    assert [device[1:] for device in recovery.devices()] == [("Hall", before[0][2])]
    # And again, also for the device the undo brought back.
    read_again("7")
    assert _values(recovery) == ["7"]
    read_again("9")
    assert _values(recovery) == ["9"]


def _change(recovery: Recovery) -> None:
    (device,) = recovery.project.devices
    recovery.project.set_param(device, recovery.parameter, "7")


def _load_key(recovery: Recovery) -> None:
    project = recovery.project
    (device,) = project.devices
    project.set_project_password("test")
    assert project.set_secure_commissioning(device, True)
    stored = project.device_keys(device)
    assert stored is not None and stored.tool_key is not None
    project.set_tool_key_loaded(device, stored.tool_key)


@pytest.mark.parametrize(
    ("prepare", "reason"),
    [
        (_change, "NOT_REPLACED_CHANGED"),
        (_load_key, "NOT_REPLACED_LOADED_KEY"),
        (_undo, "NOT_REPLACED"),
        (_delete, "NOT_REPLACED"),
    ],
    ids=["changed", "loaded key", "undone", "deleted"],
)
def test_a_device_not_replaced_says_why(
    recovery: Recovery,
    read_again: ReadAgain,
    prepare: Callable[[Recovery], None],
    reason: str,
) -> None:
    service, project, entry = recovery.service, recovery.project, recovery.entry
    text = getattr(S, reason)
    assert service.apply_to_open_project() == 1
    prepare(recovery)
    service.auto_apply = True
    before, cursor = recovery.devices(), project.cursor
    read_again("5")
    service.poll()
    assert (recovery.devices(), project.cursor) == (before, cursor)
    told = _entry(service, entry)
    assert (told["error"], told["applied"]) == (text, False)
    assert text in service.entry_detail(entry)
    if before:
        # Reading it once more does not take the reason away.
        read_again("5")
        assert (recovery.devices(), entry.error) == (before, text)
        _delete(recovery)
    assert service.apply_to_open_project() == 1
    assert (_values(recovery), entry.error) == (["5"], None)


def test_a_device_read_again_is_replaced_once_the_change_is_undone(
    recovery: Recovery, read_again: ReadAgain
) -> None:
    service, project = recovery.service, recovery.project
    assert service.apply_to_open_project() == 1
    cursor = project.cursor
    _change(recovery)
    read_again("5")
    assert recovery.entry.error == S.NOT_REPLACED_CHANGED
    while project.cursor > cursor:
        assert project.undo()
    read_again("5")
    assert (_values(recovery), recovery.entry.error) == (["5"], None)
    assert service.is_applied(recovery.entry)


def test_a_device_that_could_not_be_read_again_stays(
    recovery: Recovery, read_again: ReadAgain
) -> None:
    assert recovery.service.apply_to_open_project() == 1
    before, cursor = recovery.devices(), recovery.project.cursor
    read_again(fail=True)
    assert (recovery.devices(), recovery.project.cursor) == (before, cursor)
    assert recovery.entry.kept_reason is not None
    assert recovery.service.is_applied(recovery.entry)


def test_a_device_found_in_the_project_stays_and_says_so(
    recovery: Recovery, read_again: ReadAgain
) -> None:
    service, entry = recovery.service, recovery.entry
    assert service.apply_to_open_project() == 1
    recovery.open("A")
    assert service.apply_to_open_project() == 0
    before = recovery.devices()
    read_again("5")
    assert recovery.devices() == before
    assert (service.entry_state(entry), service.is_applied(entry)) == (
        S.STATE_EXISTS,
        True,
    )
    _delete(recovery)
    read_again("5")
    assert recovery.devices() == []
    assert service.entry_state(entry) == S.STATE_RECOVERED
    assert service.apply_to_open_project() == 1
    assert _values(recovery) == ["5"]


def test_a_device_read_again_changes_no_other_project(
    recovery: Recovery, read_again: ReadAgain
) -> None:
    assert recovery.service.apply_to_open_project() == 1
    read_again("5", poll=False)
    recovery.open("B")
    before = recovery.devices()
    recovery.service.poll()
    assert recovery.devices() == before
