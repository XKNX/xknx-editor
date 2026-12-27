"""The lost-connection watchdog: xknx's own auto-reconnect gets a grace period, then a full
teardown/reconnect is forced (what a manual disconnect/connect does). A USB link is left to replug.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from xknx import XKNX
from xknx.core.connection_state import XknxConnectionState
from xknx.exceptions import CommunicationError
from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor

from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.tests.conftest import until
from xknxeditor.app.plugins.connection.tests.server.conftest import FakeInterface
from xknxeditor.app.plugins.connection.xknx_server import KNXIPTunnellingServer
from xknxeditor.app.plugins.monitor.records import RecordKind
from xknxeditor.app.plugins.monitor.service import LINK_LAYER_KINDS, MonitorService

from .usb_connection_support import _plugin as _connectable_plugin


def _plugin(*, usb: bool = False) -> Any:
    plugin = cast(Any, object.__new__(ConnectionSession))
    plugin._watching_lost = False
    plugin._session = 1
    plugin._link_up = False
    plugin._lost_since = 0.0  # the outage started at t=0 on the fake clock
    plugin._config = object()
    plugin._usb_target = object() if usb else None
    plugin._usb_addresses = {}
    plugin._connection_type = ConnectionType.TUNNELING
    plugin._multicast_group = "224.0.23.12"
    plugin._controller_ip = "192.0.2.1"
    plugin._log = SimpleNamespace(info=lambda *a, **k: None)
    return plugin


def _run_watchdog(
    plugin: Any, monkeypatch: pytest.MonkeyPatch, clock: list[float]
) -> None:
    calls = {"n": 0}

    def monotonic() -> float:
        value = clock[min(calls["n"], len(clock) - 1)]  # clamp: last value repeats
        calls["n"] += 1
        return value

    # Drive the coroutine by hand with a zero interval and a fake clock. The only suspension point
    # is asyncio.sleep(0) (a bare yield), so stepping with send(None) needs no event loop — which
    # keeps the test independent of pytest-asyncio's loop management.
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0)
    monkeypatch.setattr(session_module.time, "monotonic", monotonic)
    coro = ConnectionSession._reopen_while_lost(plugin, 1)  # pyright: ignore[reportPrivateUsage]
    try:
        while True:
            coro.send(None)
    except StopIteration:
        pass
    finally:
        coro.close()


def test_forces_full_reconnect_after_grace(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin()
    forced: list[int] = []

    async def reopen_if_changed(_session: int) -> bool:
        return True  # same config: xknx is left to reconnect in place, which never recovers

    async def reopen(session: int, retry: bool = True) -> None:
        forced.append(session)
        plugin._link_up = True  # the forced reconnect succeeds

    plugin._reopen_if_changed = reopen_if_changed
    plugin._reopen = reopen
    # _lost_since = 0, clock at 100s -> past the grace period -> force on the first iteration.
    _run_watchdog(plugin, monkeypatch, clock=[100.0])
    assert forced == [1]


def test_no_force_while_xknx_recovers_within_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = _plugin()
    forced: list[int] = []

    async def reopen_if_changed(_session: int) -> bool:
        plugin._link_up = True  # xknx restored the link on its own
        return True

    async def reopen(session: int, retry: bool = True) -> None:
        forced.append(session)

    plugin._reopen_if_changed = reopen_if_changed
    plugin._reopen = reopen
    _run_watchdog(plugin, monkeypatch, clock=[0.0])
    assert forced == []  # link came back; no forced reconnect


def test_usb_link_is_not_force_reconnected(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _plugin(usb=True)
    forced: list[int] = []
    calls = {"n": 0}

    async def reopen_if_changed(_session: int) -> bool:
        calls["n"] += 1
        if calls["n"] >= 2:
            plugin._session = 2  # end the watch (as a new connect/disconnect would)
        return True

    async def reopen(session: int, retry: bool = True) -> None:
        forced.append(session)

    plugin._reopen_if_changed = reopen_if_changed
    plugin._reopen = reopen
    # Always past the grace period; a USB link must still never be force-reconnected.
    _run_watchdog(plugin, monkeypatch, clock=[100.0])
    assert forced == []


def test_no_force_when_config_cleared_mid_watch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Bus monitor mode (or a failed credentialed reopen) clears _config during the watch; the
    # watchdog must stop rather than force a normal reconnect alongside it.
    plugin = _plugin()
    forced: list[int] = []

    async def reopen_if_changed(_session: int) -> bool:
        plugin._config = None  # the connection was taken over / torn down
        return True

    async def reopen(session: int, retry: bool = True) -> None:
        forced.append(session)

    plugin._reopen_if_changed = reopen_if_changed
    plugin._reopen = reopen
    _run_watchdog(plugin, monkeypatch, clock=[100.0])
    assert forced == []  # config gone -> no forced reconnect


def test_grace_is_measured_per_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    # _on_link_state tracks a single outage: it stamps _lost_since on the first loss, clears it on
    # reconnect, and stamps afresh on the next loss — so a brief reconnect does not consume the
    # grace of the outage that follows.
    plugin = _plugin()
    plugin._lost_since = None
    plugin._session = 1
    plugin._api = SimpleNamespace(
        connection=SimpleNamespace(dispatch_link_state=lambda _up: None)
    )
    plugin._run_async = lambda coro: coro.close()  # don't start the real watchdog here

    clock = iter([5.0, 100.0])
    monkeypatch.setattr(session_module.time, "monotonic", lambda: next(clock))

    ConnectionSession._on_link_state(plugin, XknxConnectionState.DISCONNECTED)  # pyright: ignore[reportPrivateUsage]
    assert plugin._lost_since == 5.0
    ConnectionSession._on_link_state(plugin, XknxConnectionState.CONNECTED)  # pyright: ignore[reportPrivateUsage]
    assert plugin._lost_since is None  # outage ended
    ConnectionSession._on_link_state(plugin, XknxConnectionState.DISCONNECTED)  # pyright: ignore[reportPrivateUsage]
    assert plugin._lost_since == 100.0  # fresh grace for the new outage


async def _tunnelling_server(port: int = 0) -> KNXIPTunnellingServer:
    """A KNXnet/IP server on this computer only, in front of a bus that is not there."""
    xknx = XKNX()
    interface = FakeInterface(xknx)
    xknx.knxip_interface._interface = interface
    await interface.connect()
    server = KNXIPTunnellingServer(
        xknx,
        individual_addresses=["1.1.240"],
        local_ip="127.0.0.1",
        port=port,
        discovery=False,
        tcp=True,
    )
    await server.start()
    return server


async def test_an_outage_after_a_forced_reconnect_has_its_own_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(session_module, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0.01)
    # No search of the network, whatever fails.
    monkeypatch.setattr(ConnectionSession, "scan", MagicMock(side_effect=OSError))
    server = await _tunnelling_server()
    port = server.port
    plugin = _connectable_plugin()
    connection = plugin._api.connection = ConnectionService()
    connection.set_logger(MagicMock())
    plugin._controller_ip = f"127.0.0.1:{port}"
    # Each check asks the interface first; one that is gone would be waited for.
    monkeypatch.setattr(plugin, "_gateway_description", AsyncMock(return_value=None))
    plugin._watching_lost = False
    loop = asyncio.get_running_loop()
    watchdogs: list[Future[None]] = []

    def run_async(coro: Coroutine[Any, Any, None]) -> None:
        # called on the thread of the connection, as the loss is noticed there
        watchdogs.append(asyncio.run_coroutine_threadsafe(coro, loop))

    plugin._run_async = run_async
    forced = 0
    checks = 0
    reopen, reopen_if_changed = plugin._reopen, plugin._reopen_if_changed

    async def counted_reopen(session: int, retry: bool = True) -> None:
        nonlocal forced
        forced += 1
        await reopen(session, retry)

    async def counted_check(session: int) -> bool:
        nonlocal checks
        checks += 1
        return await reopen_if_changed(session)

    async def watched() -> None:
        """Let the watchdog look at the lost connection a few times."""
        before = checks
        await until(lambda: checks >= before + 3)

    plugin._reopen = counted_reopen
    plugin._reopen_if_changed = counted_check
    await plugin._connect_async()
    try:
        assert plugin.connected, plugin._error_message
        await server.stop()
        await until(lambda: not plugin._link_up)
        await watched()
        assert forced == 0
        now += 21
        await until(lambda: forced == 1)
        server = await _tunnelling_server(port)
        await until(lambda: plugin.connected and plugin._link_up, timeout=10)

        now += 3600
        await server.stop()
        await until(lambda: not plugin._link_up)
        await watched()
        now += 19
        await watched()
        assert forced == 1  # xknx has its 20 seconds again
        now += 2
        await until(lambda: forced == 2)
    finally:
        plugin._session += 1
        await asyncio.gather(*map(asyncio.wrap_future, watchdogs))
        await plugin._disconnect_async()
        await server.stop()


@pytest.mark.parametrize(
    ("reported", "name", "typed"),
    [
        (None, "localhost:{port}", "localhost:{port}"),  # it does not describe itself
        ("", "", None),
        ("MDT SCN-IP100.03", "MDT SCN-IP100.03", None),
    ],
)
async def test_a_typed_address_shown_as_the_name_is_known_as_such(
    monkeypatch: pytest.MonkeyPatch, reported: str | None, name: str, typed: str | None
) -> None:
    server = await _tunnelling_server()
    plugin = _connectable_plugin()
    connection = plugin._api.connection = ConnectionService()
    connection.set_logger(MagicMock())
    plugin._controller_ip = f"localhost:{server.port}"
    gateway = (
        None
        if reported is None
        else GatewayDescriptor("127.0.0.1", server.port, name=reported)
    )
    monkeypatch.setattr(plugin, "_gateway_description", AsyncMock(return_value=gateway))
    await plugin._connect_async()
    try:
        assert plugin.connected, plugin._error_message
        assert connection.interface_name == name.format(port=server.port)
        assert connection.typed_address == (typed and typed.format(port=server.port))
    finally:
        await plugin._disconnect_async()
        await server.stop()
    assert connection.typed_address is None


def _reopening_plugin(monkeypatch: pytest.MonkeyPatch, failures: list[str]) -> Any:
    """A plugin whose connection is opened anew without any network: every attempt fails with the
    next of ``failures`` (the user disconnects during the last one). What it logs is in
    ``plugin.logged``."""
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0)
    monkeypatch.setattr(
        session_module, "request_description", AsyncMock(side_effect=OSError)
    )
    plugin = _connectable_plugin()
    plugin._api.connection = ConnectionService()
    plugin._api.connection.set_logger(MagicMock())
    plugin._session = 1
    logged: list[tuple[str, str]] = []
    plugin.logged = logged

    def record(level: str) -> Any:
        return lambda event, **kwargs: logged.append((event, kwargs.get("error", "")))

    plugin._log = SimpleNamespace(
        **{level: record(level) for level in ("debug", "info", "warning", "error")}
    )
    left = iter(failures)
    remaining = len(failures)

    async def start(_interface: Any) -> None:
        nonlocal remaining
        remaining -= 1
        if not remaining:
            plugin._session += 1
        raise CommunicationError(next(left))

    monkeypatch.setattr(session_module.ObservableKNXIPInterfaceThreaded, "start", start)
    return plugin


def _failed(plugin: Any) -> list[str]:
    return [error for event, error in plugin.logged if event == "connection failed"]


async def test_a_long_outage_logs_each_failure_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failures = [*["unreachable"] * 50, *["refused", "unreachable"] * 20, "end"]
    plugin = _reopening_plugin(monkeypatch, failures)
    await plugin._reopen(1)
    # Each is a toast as well. The last attempt is of a session that ended.
    assert _failed(plugin)[:2] == [
        "CommunicationError: unreachable",
        "CommunicationError: refused",
    ]
    assert len(_failed(plugin)) == 3
    assert [event for event, _ in plugin.logged].count("connecting") == 1
    assert len(plugin.logged) < 10


async def test_a_failure_is_logged_again_in_the_next_outage_and_by_hand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = _reopening_plugin(monkeypatch, ["unreachable"] * 9)
    unreachable = "CommunicationError: unreachable"
    await plugin._reopen(1, retry=False)
    await plugin._reopen(1, retry=False)
    assert _failed(plugin) == [unreachable] * 2
    await plugin._connect_async()
    assert _failed(plugin) == [unreachable] * 3
    # Connecting by hand while the connection is still opened anew.
    plugin._reopen_failures = (1, {plugin.connection_target: {unreachable}})
    plugin._session = 2
    await plugin._connect_async()
    assert _failed(plugin) == [unreachable] * 4


async def test_another_interface_chosen_in_an_outage_has_its_own_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = _reopening_plugin(monkeypatch, ["unreachable"] * 10)
    connect = plugin._connect_async
    attempts = 0

    async def connect_and_choose(reopen: bool = False) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 5:
            plugin._controller_ip = "192.0.2.7"
        await connect(reopen)

    plugin._connect_async = connect_and_choose
    await plugin._reopen(1)
    # One for each interface, and the last attempt's, of a session that ended.
    assert _failed(plugin) == ["CommunicationError: unreachable"] * 3


async def test_the_group_monitor_records_a_real_loss_once() -> None:
    """xknx reports the loss again with each of its attempts to reconnect."""
    server = await _tunnelling_server()
    port = server.port
    plugin = _connectable_plugin()
    connection = plugin._api.connection = ConnectionService()
    connection.set_logger(MagicMock())
    plugin._connection_type = ConnectionType.TUNNELING_TCP
    plugin._controller_ip = f"127.0.0.1:{port}"
    monitor = MonitorService(connection)
    reports: list[bool] = []
    connection.add_link_state_listener(reports.append)
    connection.add_link_state_listener(monitor.on_link_state)
    connection.add_connected_listener(monitor.on_connected)
    await plugin._connect_async()
    try:
        assert plugin.connected, plugin._error_message
        plugin._interface._interface.auto_reconnect_wait = 0.01
        await server.stop()
        # On Windows, each attempt to reach the closed port takes 2 s.
        await until(lambda: reports.count(False) >= 3, timeout=20)
        server = await _tunnelling_server(port)
        await until(lambda: reports[-1], timeout=10)
        for kind in LINK_LAYER_KINDS:
            assert [r.kind for r in monitor.channel(kind).log.snapshot()] == [
                RecordKind.START,
                RecordKind.CONNECTION_LOST,
                RecordKind.CONNECTION_ESTABLISHED,
            ]
    finally:
        await plugin._disconnect_async()
        await server.stop()
