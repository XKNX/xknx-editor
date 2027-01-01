"""The commissioning of Gira DALI gateways the window and the MCP tools share."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from xknxeditor.app.gira_dali import (
    edit_ecg_groups,
    gira_identifies,
    read_project_line,
    set_identifying,
)
from xknxeditor.app.identifying import IdentifyingOperation
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.programming_gira_dali import (
    Action,
    GuardedOperation,
    Operation,
    prepare_operation,
    save_programmed,
    target_of,
)
from xknxeditor.app.tests.gira_bus import LockProgrammer, command_timeouts, gira_bus
from xknxeditor.app.tests.gira_commissioning_support import Gateway, gateway_project
from xknxeditor.dali.gira_model import (
    PID_EVG_ADDRESSES,
    PID_EVG_GROUP_ASSIGNMENTS,
    PID_PROJECT_DEVICE_ID,
)


@pytest.fixture(name="gateway")
def _gateway(tmp_path: Path) -> Iterator[Gateway]:
    with gateway_project(tmp_path) as gateway:
        yield gateway


def _prepare(gateway: Gateway, action: Action, **options: Any) -> Operation:
    return prepare_operation(
        gateway.project,
        gateway.device,
        action,
        line=0,
        project_line=read_project_line(gateway.device, 0),
        **options,
    )


@pytest.mark.parametrize(
    ("action", "options", "commands", "tables", "renumbers", "writes_groups"),
    [
        ("scan", {}, [], set(), False, False),
        # What is not given is as set in the project: brightness adapted, no compatibility mode.
        ("search_new", {"compatibility": True}, ["01070000"], set(), True, False),
        ("search_full", {"adapt_brightness": False}, ["01000000"], set(), True, False),
        ("search_full", {}, ["01040000"], set(), True, False),
        ("search_sensors_new", {}, ["09010000"], set(), True, False),
        ("search_sensors_full", {}, ["09000000"], set(), True, False),
        (
            "program_groups",
            {},
            ["03ff0000"],
            {PID_EVG_GROUP_ASSIGNMENTS, PID_PROJECT_DEVICE_ID},
            False,
            True,
        ),
        (
            "program_groups",
            {"short_address": 0, "update_project_id": False},
            ["03010000"],
            {PID_EVG_GROUP_ASSIGNMENTS},
            False,
            True,
        ),
        (
            "program_short_addresses",
            {},
            ["04ff0000", "03ff0000"],
            {PID_EVG_ADDRESSES, PID_EVG_GROUP_ASSIGNMENTS, PID_PROJECT_DEVICE_ID},
            True,
            False,
        ),
        (
            "program_short_addresses",
            {"groups": False, "update_project_id": False},
            ["04ff0000"],
            {PID_EVG_ADDRESSES},
            True,
            False,
        ),
        ("delete_groups", {}, ["02000000"], set(), False, True),
        ("reset_evgs", {}, ["05000000"], set(), True, False),
        ("reset_sensors", {}, ["0b000000"], set(), True, False),
    ],
)
async def test_what_each_action_sends_and_makes_old(
    gateway: Gateway,
    action: Action,
    options: dict[str, Any],
    commands: list[str],
    tables: set[int],
    renumbers: bool,
    writes_groups: bool,
) -> None:
    before = gateway.versions()
    operation = _prepare(gateway, action, **options)
    assert gateway.versions() == before
    result = await operation(gateway.bus)
    assert [command.hex() for command in gateway.commands] == commands
    assert gateway.tables == tables
    assert operation.writes is bool(commands)
    assert gateway.versions() == (result.version, result.tables)
    assert (result.version != before[0]) is renumbers
    assert (result.tables != before[1]) is writes_groups
    assert (result.search is not None) is action.startswith("search")
    assert [ecg.long_address for ecg in result.scan.ecgs] == [0x0BB930]


async def test_a_search_the_gateway_gave_no_numbers_for(gateway: Gateway) -> None:
    programmer: Any = LockProgrammer(gateway.bus, "idle", releases=True)
    result = await _prepare(gateway, "search_new")(programmer)
    assert result.search is not None and result.search.total_found is None
    assert result.scan.ecgs


async def test_a_search_that_fails_makes_the_scans_old(gateway: Gateway) -> None:
    programmer: Any = LockProgrammer(gateway.bus, "fails", releases=True)
    before = gateway.versions()
    with pytest.raises(ConnectionError):
        await _prepare(gateway, "search_new")(programmer)
    assert gateway.versions()[0] != before[0]


async def test_groups_planned_before_a_search_are_not_written(
    gateway: Gateway,
) -> None:
    operation = _prepare(gateway, "program_groups")
    await _prepare(gateway, "search_new")(gateway.bus)
    with pytest.raises(ValueError, match="new addresses"):
        await operation(gateway.bus)
    assert not gateway.tables


def test_what_cannot_work_is_refused_without_the_bus(gateway: Gateway) -> None:
    project, device = gateway.project, gateway.device
    with pytest.raises(ValueError, match=r"line must be in 0\.\.1, got 2"):
        prepare_operation(project, device, "scan", line=2)
    with pytest.raises(ValueError, match="no readable Gira IBN"):
        prepare_operation(project, device, "program_groups", line=0)
    assert device.app is not None
    for app_id, action, reason in (
        ("M-0008_A-C030-21-0000", "search_sensors_new", "does not support DALI-2"),
        ("M-0083_A-0001-01-0000", "scan", "not a supported Gira/Insta"),
    ):
        other: Any = MagicMock(individual_address="1.1.5")
        other.app.id = app_id
        with pytest.raises(ValueError, match=reason):
            prepare_operation(project, other, action, line=0)
    other.individual_address = ""
    with pytest.raises(ValueError, match="no individual address"):
        prepare_operation(project, other, "scan", line=0)


async def test_a_scan_can_leave_out_the_sensors(
    gateway: Gateway,
) -> None:
    result = await _prepare(gateway, "scan", include_sensors=False)(gateway.bus)
    assert result.scan.control_addresses_raw == b""
    result = await _prepare(gateway, "scan")(gateway.bus)
    assert result.scan.control_addresses_raw


async def test_what_was_programmed_is_saved_as_one_undo_step(gateway: Gateway) -> None:
    project = gateway.project
    edit_ecg_groups(project, gateway.device, 0, 0, (2,), label="Edit")
    before = read_project_line(gateway.device, 0)
    operation = _prepare(gateway, "program_groups")
    result = await operation(gateway.bus)
    saved = save_programmed(operation, result)
    assert saved is not None and saved[0]
    line = read_project_line(gateway.device, 0)
    assert line is not None and line.project_id == result.scan.project_id
    assert line.groups == {2: (0,)}
    assert project.undo()
    assert read_project_line(gateway.device, 0) == before


def _search(gateway: Gateway) -> None:
    gateway.project.dali_lamps.changed(gateway.device.node_id, 0)


def _open_another_project(gateway: Gateway) -> None:
    gateway.project._generation += 1


@pytest.mark.parametrize("change", [_search, Gateway.move, _open_another_project])
async def test_nothing_is_saved_for_another_gateway_or_other_lamps(
    gateway: Gateway, change: Callable[[Gateway], None]
) -> None:
    operation = _prepare(gateway, "program_groups")
    result = await operation(gateway.bus)
    before = read_project_line(gateway.device, 0)
    change(gateway)
    assert save_programmed(operation, result) is None
    assert read_project_line(gateway.device, 0) == before


@pytest.mark.parametrize("changed", [False, True])
def test_a_gateway_changed_while_the_connection_opens_gets_nothing(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch, changed: bool
) -> None:
    service = ConnectionService()
    service.set_logger(MagicMock())
    programmer = LockProgrammer(gateway.bus, "ends", releases=True)
    opening: Future[None] = Future()
    connector = MagicMock()
    connector.submit.side_effect = lambda fn: fn()
    connector.open.return_value = opening
    service.operation_connector = connector
    operation = _prepare(gateway, "delete_groups")
    with gira_bus(monkeypatch, service, programmer):
        future = service.run_gira_dali(gateway.device, operation, writes=True)
        assert future is not None and service.waiting_for_connection(future)
        if changed:
            gateway.move()
        opening.set_result(None)
        if changed:
            with pytest.raises(ValueError, match=S.DEVICE_CHANGED):
                future.result(60)
        else:
            assert future.result(60).scan.ecgs
    assert bool(gateway.bus.writes) is not changed
    assert service.busy_operation is None


@contextmanager
def _held(gateway: Gateway) -> Iterator[None]:
    """Another thread holds the project, as an import does."""
    held, free = threading.Event(), threading.Event()

    def hold() -> None:
        with gateway.project.io_lock:
            held.set()
            free.wait(60)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(60)
    try:
        yield
    finally:
        free.set()
        thread.join()


@pytest.mark.parametrize("meanwhile", ["nothing", "changed", "canceled"])
def test_a_project_busy_when_the_connection_opens_is_waited_for(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch, meanwhile: str
) -> None:
    """Its devices cannot be read then, which does not mean that the gateway was changed."""
    service = ConnectionService()
    service.set_logger(MagicMock())
    programmer = LockProgrammer(gateway.bus, "ends", releases=True)
    opening: Future[None] = Future()
    tasks: queue.Queue[Callable[[], None]] = queue.Queue()
    connector = MagicMock()
    connector.submit.side_effect = tasks.put
    connector.open.return_value = opening
    service.operation_connector = connector
    operation = _prepare(gateway, "delete_groups")
    with gira_bus(monkeypatch, service, programmer):
        future = service.run_gira_dali(gateway.device, operation, writes=True)
        assert future is not None
        tasks.get(timeout=60)()
        opening.set_result(None)
        with _held(gateway):
            # Once when the connection is open, and once more later.
            for _ in range(2):
                tasks.get(timeout=60)()
                assert service.waiting_for_connection(future)
            if meanwhile == "canceled":
                service.cancel_operation(future)
        if meanwhile == "changed":
            gateway.move()
        while connector.release.call_count == 0:
            tasks.get(timeout=60)()
        if meanwhile == "nothing":
            assert future.result(60).scan.ecgs
        elif meanwhile == "changed":
            with pytest.raises(ValueError, match=S.DEVICE_CHANGED):
                future.result(60)
        else:
            assert future.cancelled()
    assert bool(gateway.bus.writes) is (meanwhile == "nothing")
    connector.release.assert_called_once()


@pytest.mark.parametrize(
    ("action", "seconds"),
    [
        ("search_new", 180),
        ("search_full", 180),
        ("search_sensors_new", 180),
        ("search_sensors_full", 180),
        ("program_groups", 60),
        ("delete_groups", 60),
        ("program_short_addresses", 120),
        ("reset_evgs", 120),
        ("reset_sensors", 120),
    ],
)
async def test_how_long_the_gateway_may_take(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch, action: Action, seconds: float
) -> None:
    timeouts = command_timeouts(monkeypatch)
    await _prepare(gateway, action)(gateway.bus)
    assert set(timeouts) == {seconds}
    timeouts.clear()
    await _prepare(gateway, action, timeout=7)(gateway.bus)
    assert set(timeouts) == {7}


def test_a_gateway_changed_before_opens_no_connection(gateway: Gateway) -> None:
    service = ConnectionService()
    service.set_logger(MagicMock())
    service.operation_connector = MagicMock()
    operation = _prepare(gateway, "scan")
    gateway.move()
    with pytest.raises(ValueError, match=S.DEVICE_CHANGED):
        service.run_gira_dali(gateway.device, operation)
    service.operation_connector.open.assert_not_called()


def test_an_identification_is_still_noted_behind_the_guard(
    gateway: Gateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise nobody would stop the lamp when the project closes."""
    service = ConnectionService()
    service.set_logger(MagicMock())
    programmer = LockProgrammer(gateway.bus, "ends", releases=True)
    identification = IdentifyingOperation[Any, None](
        lambda p: set_identifying(p, ("ecg", 0, 0), True),
        gira_identifies(start=(("ecg", 0, 0),)),
    )
    guarded = GuardedOperation(
        gateway.project,
        target_of(gateway.project, gateway.device),
        identification,
        identification.identifies,
    )
    with gira_bus(monkeypatch, service, programmer):
        future = service.run_gira_dali(gateway.device, guarded, writes=True)
        assert future is not None
        future.result(60)
        started = list(gateway.bus.funcs)
        assert service.identifying.stop_all(service, lambda _: gateway.device) == []
    assert len(started) == 1 and len(gateway.bus.funcs) == 2
    assert gateway.bus.funcs[0] != gateway.bus.funcs[1]
