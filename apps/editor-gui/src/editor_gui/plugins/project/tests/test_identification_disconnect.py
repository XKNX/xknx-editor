"""What the editor made blink is stopped before the user's connection closes.

The real connection plugin, project, operations queue and connection service on a real bus loop; only
the interface and the session with the gateway are simulated. The test is the main thread, which draws
frames (``_Online.until``) while the connection closes."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client
from xknx import XKNX
from xknx.io.connection import ConnectionType

from editor_gui import identifying, programming_dali
from editor_gui import settings as app_settings
from editor_gui.gira_dali import gira_identifies, set_identifying
from editor_gui.identifying import Identifies, IdentifyingOperation
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.connection import session as session_module
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.connection.service import BusmonitorState, ConnectionState
from editor_gui.plugins.connection.tests.editor_session import editor_session
from editor_gui.plugins.connection.usb import UsbTarget
from editor_gui.plugins.mcp.context import McpContext
from editor_gui.plugins.mcp.server import build_server

from .test_identification_stop import _WAIT, _ecg, _Editor

_CLOSED = "closed"


class _Monitor:
    """The bus monitor connection, without a gateway."""

    def __init__(self, *_: Any, **__: Any) -> None:
        pass

    async def connect(self) -> None:
        pass

    async def disconnect(self) -> None:
        pass


class _Online(_Editor):
    """The editor connected through the connection plugin. ``events`` holds what each gateway was
    sent and when the interface was closed, in order."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(folder, monkeypatch)
        self.api.catalog = CatalogService(folder / "tools.xknxcatalog")
        self.events: list[Any] = []
        self.connects = 0
        self.plugin = cast("Any", editor_session(self.api))
        self.window = ConnectionPlugin(self.plugin)
        self.plugin._async_loop = self.loop
        self.plugin._controller_ip = "127.0.0.1"
        self.plugin._connect_async = self._connect_async
        self.plugin.scan = lambda *_a, **_k: None
        self.on_bus(self._open())
        session = self.bus.session

        async def noted(xknx: Any, address: str, *args: Any, **options: Any) -> Any:
            before = len(self.bus.sent(address))
            try:
                return await session(xknx, address, *args, **options)
            finally:
                self.events += self.bus.sent(address)[before:]

        for name in ("dali", "gira_dali", "siemens_dali"):
            monkeypatch.setattr(programming_dali, f"run_{name}_operation", noted)

    def on_bus(self, coro: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(_WAIT)

    async def _open(self) -> None:
        async def stop() -> None:
            self.events.append(_CLOSED)

        xknx = XKNX()
        self.plugin._xknx = xknx
        self.plugin._interface = SimpleNamespace(stop=stop)
        self.connection.set_connection(xknx, self.loop)
        self.plugin._state = ConnectionState.CONNECTED

    async def _connect_async(self, reopen: bool = False) -> None:
        self.connects += 1
        await self._open()

    def reconnect(self) -> None:
        self.on_bus(self._open())

    @property
    def closed(self) -> bool:
        return _CLOSED in self.events

    def wait_closed_without_a_frame(self) -> None:
        deadline = time.monotonic() + _WAIT
        while not self.closed:
            assert time.monotonic() < deadline
            time.sleep(0.002)


@pytest.fixture(name="editor")
def _editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Online]:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(session_module, "BusmonitorConnection", _Monitor)
    editor = _Online(tmp_path, monkeypatch)
    yield editor
    editor.end()


def _through_mcp(editor: _Online) -> None:
    """The MCP tool, called from another thread as by the server."""
    context = McpContext(
        api=editor.api,
        run_on_ui=lambda fn, **_: editor.main.run(fn, timeout=_WAIT),
        live_connection=editor.plugin.controller,
        monitor=cast(Any, None),
        keyring=cast(Any, None),
        log=Logger(editor.log, "mcp"),
    )
    result: Future[Any] = Future()

    async def call() -> Any:
        async with Client(build_server(context)) as client:
            return (await client.call_tool("connection_disconnect", {})).data

    def run() -> None:
        try:
            result.set_result(asyncio.run(call()))
        except BaseException as exc:
            result.set_exception(exc)

    threading.Thread(target=run, daemon=True).start()
    editor.until(result.done)
    assert result.result() == {"status": "disconnecting", "state": "disconnecting"}


def _back_from_the_project(editor: _Online) -> None:
    """The project's Bus Connection was in use, and the project has none any more."""
    plugin = editor.plugin
    plugin._project_bus = ("127.0.0.1", ConnectionType.TUNNELING)
    plugin._project_restore = (
        "127.0.0.2",
        ConnectionType.TUNNELING,
        None,
        plugin._multicast_group,
        None,
    )
    plugin._follow_project_bus_connection()


def _local_device(editor: _Online) -> None:
    editor.plugin._usb_target = UsbTarget(0x147B, 0x5120, "", "USB")
    editor.plugin.set_usb_local_device(True)


# What closes the connection, and whether it is opened again.
_CLOSINGS: dict[str, tuple[Callable[[_Online], object], bool]] = {
    "disconnect": (lambda editor: editor.plugin.disconnect(), False),
    "mcp": (_through_mcp, False),
    "bus monitor": (lambda editor: editor.connection.start_busmonitor(), False),
    "transport": (
        lambda editor: editor.plugin.switch_connection_type(
            ConnectionType.TUNNELING_TCP
        ),
        True,
    ),
    "gateway": (lambda editor: editor.plugin.set_controller_ip("127.0.0.2"), True),
    "project's connection": (_back_from_the_project, True),
    "local device": (_local_device, True),
}


@pytest.mark.parametrize("closing", _CLOSINGS)
def test_what_blinks_is_stopped_before_the_connection_closes(
    editor: _Online, closing: str
) -> None:
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5), ("sensor", 0, 3), ("emergency", 0, 7))
    editor.events.clear()
    close, opens_again = _CLOSINGS[closing]
    close(editor)
    editor.until(lambda: editor.closed)
    assert editor.events == [
        _ecg(5, False),
        _ecg(3, False, function=80),
        _ecg(7, False, function=3),
        _CLOSED,
    ]
    if opens_again:
        editor.until(lambda: editor.connects == 1 and editor.plugin.connected)
    elif closing == "bus monitor":
        editor.until(
            lambda: editor.connection.busmonitor_state is BusmonitorState.RUNNING
        )
    else:
        editor.until(lambda: editor.plugin.state is ConnectionState.DISCONNECTED)
        # None is opened for it either.
        assert not editor.connects
    # Once only: closing the project has nothing left to stop.
    editor.reconnect()
    editor.project.close()
    assert len(editor.events) == 4
    assert not editor.warnings()


@pytest.mark.parametrize("closing", ["disconnect", "bus monitor", "transport"])
@pytest.mark.parametrize("reason", ["nothing blinks", "link lost", "writes blocked"])
def test_nothing_is_sent_and_nothing_waits(
    editor: _Online, reason: str, closing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))
    if reason == "nothing blinks":
        stop = IdentifyingOperation(
            lambda programmer: set_identifying(programmer, ("ecg", 0, 5), False),
            gira_identifies(stop=[("ecg", 0, 5)]),
        )
        editor.finish(editor.queue(device, stop))
    elif reason == "link lost":
        editor.connection.dispatch_link_state(False)
    else:
        editor.connection.block_bus_writes = True
    opened = len(editor.bus.opened)
    editor.events.clear()
    # It would wait for the main thread, which draws no frame here.
    monkeypatch.setattr(identifying, "STOP_TIMEOUT", 10 * _WAIT)
    _CLOSINGS[closing][0](editor)
    editor.wait_closed_without_a_frame()
    assert editor.events == [_CLOSED]
    assert len(editor.bus.opened) == opened


def test_a_gateway_that_does_not_answer_holds_it_up_only_briefly(
    editor: _Online, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(identifying, "STOP_TIMEOUT", 0.6)
    silent = editor.new_project()
    answering = editor.add_gateway("1.1.31")
    editor.blinking(silent, ("ecg", 0, 5))
    editor.blinking(answering, ("ecg", 0, 6))
    editor.bus.silent.add("1.1.30")
    editor.events.clear()
    editor.plugin.disconnect()
    # The window goes on: the call returned with the connection still open.
    assert not editor.closed
    started = time.monotonic()
    editor.until(lambda: editor.closed)
    # Far from the time the gateway would have been waited for.
    assert time.monotonic() - started < _WAIT / 2
    # Given up before the connection was closed, and the other gateway still got its stop.
    assert editor.bus.canceled == ["1.1.30"]
    assert editor.events == [_ecg(6, False), _CLOSED]
    assert len(editor.warnings()) == 1
    # The lamp goes on blinking: closing the project tries it again on the next connection.
    editor.bus.silent.clear()
    editor.reconnect()
    editor.project.close()
    assert editor.events == [_ecg(6, False), _CLOSED, _ecg(5, False)]


def test_a_window_that_draws_no_frame_does_not_keep_it_open(
    editor: _Online, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(identifying, "STOP_TIMEOUT", 0.1)
    editor.blinking(editor.new_project(), ("ecg", 0, 5))
    editor.events.clear()
    editor.plugin.disconnect()
    editor.wait_closed_without_a_frame()
    editor.main.drain()
    assert editor.events == [_CLOSED]


def test_what_blinks_only_while_it_runs_stops_and_the_next_waits(
    editor: _Online,
) -> None:
    """Disconnect Anyway during the test session of a Gira gateway, with another operation queued
    after it: that one does not start on the connection that closes."""
    device = editor.new_project()
    events = editor.events

    async def session(_programmer: Any) -> None:
        events.append("start")
        try:
            await asyncio.sleep(_WAIT)
        finally:
            await asyncio.sleep(0.02)
            events.append("stop")

    editor.blinking(device, ("ecg", 0, 5))
    events.clear()
    editor.queue(device, IdentifyingOperation(session, Identifies(until_canceled=True)))
    waiting = editor.blink(device, ("ecg", 0, 6))
    editor.until(lambda: "start" in events)
    editor.plugin.disconnect()
    # The question first: nothing is stopped or closed before it is answered.
    assert editor.plugin.disconnect_asked
    assert editor.plugin.connected
    editor.plugin.disconnect(interrupt=True)
    editor.until(lambda: editor.closed)
    assert events == ["start", "stop", _ecg(5, False), _CLOSED]
    # Now it goes on, and asks for a connection.
    editor.until(lambda: editor.plugin.select_open)
    assert waiting.future is not None and not waiting.future.done()
    editor.plugin.cancel_select_connection()
    editor.finish(waiting)
    assert len(events) == 4


def test_a_start_still_connecting_sends_nothing_any_more(editor: _Online) -> None:
    device = editor.new_project()
    hold = editor.bus.hold = asyncio.Event()
    running = editor.blink(device, ("ecg", 0, 5))
    editor.until(lambda: editor.bus.opened == ["1.1.30"])
    editor.plugin.disconnect(interrupt=True)
    editor.until(lambda: editor.closed)
    editor.loop.call_soon_threadsafe(hold.set)
    editor.finish(running)
    assert editor.events == [_CLOSED]


def test_a_long_operation_holds_it_up_only_briefly(
    editor: _Online, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disconnect Anyway, as an operation hangs."""
    monkeypatch.setattr(identifying, "STOP_TIMEOUT", 0.1)
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))
    editor.events.clear()
    done = asyncio.Event()

    async def op(_programmer: Any) -> None:
        await done.wait()

    running = editor.queue(device, op)
    editor.until(lambda: len(editor.bus.opened) == 2)
    editor.plugin.disconnect(interrupt=True)
    editor.until(lambda: editor.closed)
    assert editor.events == [_CLOSED]
    assert len(editor.warnings()) == 1
    editor.loop.call_soon_threadsafe(done.set)
    editor.finish(running)


@pytest.mark.parametrize("connects_again", [False, True])
def test_a_connection_canceled_meanwhile_is_left_alone(
    editor: _Online, connects_again: bool
) -> None:
    """Another transport is chosen, and Cancel while the stop is on its way: that connection is
    not opened any more, and one the user opened since is not closed."""
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))
    editor.events.clear()
    hold = editor.bus.hold = asyncio.Event()
    editor.plugin.switch_connection_type(ConnectionType.TUNNELING_TCP)
    editor.until(lambda: len(editor.bus.opened) == 2)
    editor.plugin.disconnect()
    editor.until(lambda: editor.plugin.state is ConnectionState.DISCONNECTED)
    if connects_again:
        editor.reconnect()
    editor.loop.call_soon_threadsafe(hold.set)
    editor.until(lambda: not editor.connection.busy_for_queue(lambda: None))
    # What follows the stop on the bus loop has run too.
    editor.on_bus(asyncio.sleep(0.02))
    assert editor.events.count(_CLOSED) == 1
    assert editor.plugin.connected is connects_again
    assert not editor.connects


def test_a_hanging_operation_does_not_hold_it_up_when_nothing_blinks(
    editor: _Online, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(identifying, "STOP_TIMEOUT", 10 * _WAIT)
    device = editor.new_project()
    done = asyncio.Event()

    async def op(_programmer: Any) -> None:
        await done.wait()

    running = editor.queue(device, op)
    editor.until(lambda: len(editor.bus.opened) == 1)
    editor.plugin.disconnect(interrupt=True)
    editor.wait_closed_without_a_frame()
    editor.loop.call_soon_threadsafe(done.set)
    editor.finish(running)


def test_a_held_queue_goes_on_afterwards(editor: _Online) -> None:
    resumed: list[bool] = []
    with editor.connection.queue_held():
        assert editor.connection.busy_for_queue(lambda: resumed.append(True))
        assert not resumed
    assert resumed == [True]
    assert not editor.connection.busy_for_queue(lambda: None)


def test_the_project_closing_meanwhile_sends_no_second_stop(editor: _Online) -> None:
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))
    editor.events.clear()
    hold = editor.bus.hold = asyncio.Event()
    editor.plugin.disconnect()
    editor.until(lambda: len(editor.bus.opened) == 2)
    editor.loop.call_soon_threadsafe(editor.loop.call_later, 0.05, hold.set)
    editor.project.close()
    editor.until(lambda: editor.closed)
    assert editor.events == [_ecg(5, False), _CLOSED]
    assert not editor.warnings()


def test_another_device_gets_no_stop(editor: _Online) -> None:
    device = editor.new_project()
    editor.blinking(device, ("ecg", 0, 5))
    editor.events.clear()
    editor.renumber(device, "1.1.99")
    editor.plugin.disconnect()
    editor.until(lambda: editor.closed)
    assert editor.events == [_CLOSED]


def test_an_error_does_not_keep_the_connection_open(
    editor: _Online, monkeypatch: pytest.MonkeyPatch
) -> None:
    editor.blinking(editor.new_project(), ("ecg", 0, 5))
    editor.events.clear()

    def fails(*_: Any, **__: Any) -> Any:
        raise RuntimeError("no route")

    monkeypatch.setattr(editor.connection, "run_dali_while_closing", fails)
    editor.plugin.disconnect()
    editor.until(lambda: editor.closed)
    assert editor.events == [_CLOSED]
    assert len(editor.warnings()) == 1
