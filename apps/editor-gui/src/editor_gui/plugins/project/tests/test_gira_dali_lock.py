"""The Gira DALI window tells when a line may still be locked and when a search has no numbers."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import gira_dali as ui
from xknxeditor.app import programming_dali
from xknxeditor.app.canceled_operation import CanceledWithHint, gira_lock_hint
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import (
    BusAction,
    OperationState,
    ProgramQueue,
    QueueItem,
)
from xknxeditor.app.plugins.project.tests.gira_dali_support import _PanelFakeProgrammer
from xknxeditor.app.tests.gira_bus import (
    FIRST_ERROR,
    RELEASE_ERROR,
    LockProgrammer,
    gira_bus,
    queued_operations,
)
from xknxeditor.dali.gira_commissioning import reset_evgs
from xknxeditor.dali.gira_model import PID_EVG_ADDRESSES

from .gira_dali_window import GiraWindow
from .gira_dali_window import gira_window as gira_window


def _run(
    monkeypatch: pytest.MonkeyPatch,
    window: GiraWindow,
    programmer: LockProgrammer,
    click: Callable[[], None],
) -> tuple[QueueItem, LogService]:
    """Click in the window with the real queue and connection service behind it, cancel what
    hangs, and draw the window again once the operation has ended."""
    log = LogService()
    connection = ConnectionService()
    connection.set_logger(Logger(log, "connection"))
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(
        connection=connection, main_thread=None, project=window.project, log=log
    )
    plugin.operations = queued_operations(plugin._api)
    queue = plugin.operations.program_queue
    window.panel = ui.GiraDaliPanel(plugin._run_gira_dali, window.project)
    with gira_bus(monkeypatch, connection, programmer):
        click()
        item = queue.current or queue.history[0]
        if programmer.command == "hangs":
            assert programmer.reached.wait(60)
            queue.cancel_current()
        item.ended.result(timeout=60)
        window.frame()
    return item, log


def _reset(window: GiraWindow) -> None:
    window.frame(M.GIRA_DALI_RESET_EVGS)
    window.frame(S.DALI_CONTINUE)


@pytest.mark.parametrize("releases", [False, True])
def test_the_first_error_stays_and_the_lock_is_added(
    monkeypatch: pytest.MonkeyPatch, window: GiraWindow, releases: bool
) -> None:
    programmer = LockProgrammer(window.gateway, "fails", releases=releases)
    item, _ = _run(monkeypatch, window, programmer, lambda: _reset(window))
    text = FIRST_ERROR if releases else f"{FIRST_ERROR} {M.GIRA_DALI_MAY_BE_LOCKED}"
    assert (item.state, item.message) == (OperationState.FAILED, text)
    assert text in window.messages


def test_groups_refused_for_other_ecgs_tell_of_the_lock(
    monkeypatch: pytest.MonkeyPatch, window: GiraWindow
) -> None:
    window.gateway._tables[11, PID_EVG_ADDRESSES] = (b"\x0a\xbc\xde" * 64, 3)

    def program_groups() -> None:
        window.frame(M.DALI_PROGRAM_GROUPS)
        window.frame(S.DALI_CONTINUE)

    programmer = LockProgrammer(window.gateway, "ends", releases=False)
    item, _ = _run(monkeypatch, window, programmer, program_groups)
    refused = M.GIRA_DALI_ERR_ECGS_UNKNOWN.format(addresses="0")
    text = f"{refused} {M.GIRA_DALI_MAY_BE_LOCKED}"
    assert (item.state, item.message) == (OperationState.FAILED, text)
    assert text in window.messages
    assert not window.edits


def test_a_failed_release_alone_tells_of_the_lock(
    monkeypatch: pytest.MonkeyPatch, window: GiraWindow
) -> None:
    programmer = LockProgrammer(window.gateway, "ends", releases=False)
    item, _ = _run(monkeypatch, window, programmer, lambda: _reset(window))
    text = f"{RELEASE_ERROR} {M.GIRA_DALI_MAY_BE_LOCKED}"
    assert (item.state, item.message) == (OperationState.FAILED, text)
    assert text in window.messages


def test_a_gateway_with_another_application_gets_no_command(
    monkeypatch: pytest.MonkeyPatch, window: GiraWindow
) -> None:
    programmer = LockProgrammer(window.gateway, "fails", releases=False)
    programmer.application = bytes.fromhex("0008C03021")
    item, _ = _run(monkeypatch, window, programmer, lambda: _reset(window))
    # Neither the lock nor the command was sent: their errors are not told.
    text = M.OTHER_APPLICATION_LOADED
    assert (item.state, item.message) == (OperationState.FAILED, text)
    assert text in window.messages


@pytest.mark.parametrize("releases", [False, True])
def test_a_canceled_command_tells_of_the_lock(
    monkeypatch: pytest.MonkeyPatch, window: GiraWindow, releases: bool
) -> None:
    programmer = LockProgrammer(window.gateway, "hangs", releases=releases)
    item, log = _run(monkeypatch, window, programmer, lambda: _reset(window))
    text = M.OPERATION_CANCELED_BY_USER
    if not releases:
        text = f"{text} {M.GIRA_DALI_MAY_BE_LOCKED}"
    assert (item.state, item.message) == (OperationState.CANCELED, text)
    assert text in window.messages
    # A cancel is no failure.
    assert not [r for r in log.get_records() if r.level == "error"]


@pytest.mark.parametrize(
    "button", [M.GIRA_DALI_SEARCH_NEW, M.GIRA_DALI_SEARCH_FULL, "sensors"]
)
@pytest.mark.parametrize("command", ["idle", "ends"])
def test_a_search_without_numbers_says_so(
    monkeypatch: pytest.MonkeyPatch, window: GiraWindow, button: str, command: str
) -> None:
    def click() -> None:
        if button == "sensors":
            window.panel._run_commissioning_action(
                window.device, 0, "search_sensors_new", None
            )
            return
        window.frame(button)
        if button == M.GIRA_DALI_SEARCH_FULL:
            window.frame(S.DALI_CONTINUE)

    programmer = LockProgrammer(window.gateway, command, releases=True)
    item, _ = _run(monkeypatch, window, programmer, click)
    assert item.state is OperationState.FINISHED
    assert (S.GIRA_DALI_SEARCH_WITHOUT_NUMBERS in window.messages) == (
        command == "idle"
    )
    # The scan is there, and the text belongs to its line and to this search only.
    state = window.panel._state(window.device)
    assert 0 in state.scans
    state.uncounted_search = 1
    window.frame()
    assert S.GIRA_DALI_SEARCH_WITHOUT_NUMBERS not in window.messages
    state.uncounted_search = 0
    window.panel._start(window.device, "x", "x", _nothing)
    assert state.uncounted_search is None


async def test_a_cancel_while_the_connection_closes_keeps_the_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Manager:
        async def open(self) -> object:
            return object()

        async def close(self) -> None:
            raise asyncio.CancelledError

    programmer = LockProgrammer(_PanelFakeProgrammer(), "fails", releases=False)
    monkeypatch.setattr(programming_dali, "management_session", lambda *_: Manager())
    monkeypatch.setattr(
        programming_dali, "DeviceProgrammer", lambda *_, **__: programmer
    )
    address, xknx = "1.1.30", cast(Any, None)
    with pytest.raises(CanceledWithHint, match=re.escape(M.GIRA_DALI_MAY_BE_LOCKED)):
        await programming_dali.run_gira_dali_operation(xknx, address, None, reset_evgs)
    programmer.releases = True
    with pytest.raises(asyncio.CancelledError):
        await programming_dali.run_gira_dali_operation(xknx, address, None, reset_evgs)


async def _failed() -> Exception:
    """The error of a command whose lock could not be released either."""
    programmer: Any = LockProgrammer(_PanelFakeProgrammer(), "fails", releases=False)
    with pytest.raises(ConnectionError) as error:
        await reset_evgs(programmer)
    return error.value


@pytest.mark.parametrize(
    ("by_user", "hinted", "message"),
    [
        # The command failed just when the user canceled it.
        (True, False, f"{M.OPERATION_CANCELED_BY_USER} {M.GIRA_DALI_MAY_BE_LOCKED}"),
        # Canceled by the editor, such as at the end of the connection.
        (False, True, M.GIRA_DALI_MAY_BE_LOCKED),
    ],
)
async def test_every_cancel_in_the_queue_tells_of_the_lock(
    by_user: bool, hinted: bool, message: str
) -> None:
    bus: Future[Any] = Future()
    queue = ProgramQueue(
        is_busy=lambda: False, start=lambda _: bus, cancel=lambda _: None
    )
    item = QueueItem(30, "1.1.30", "Gateway", None, ended=Future())
    item.action = BusAction("gira_dali", "Reset", lambda: bus)
    queue.enqueue(item)
    if by_user:
        queue.cancel_current()
    error = await _failed()
    bus.set_exception(CanceledWithHint(gira_lock_hint(error)) if hinted else error)
    assert (item.state, item.message) == (OperationState.CANCELED, message)


async def _nothing(_programmer: Any) -> None:
    pass
