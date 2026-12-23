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
from xknx.io.gateway_scanner import GatewayDescriptor

import editor_gui.plugins.connection.plugin as plugin_module
from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionType
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.xknx_server import KNXIPTunnellingServer

from .conftest import until
from .server.conftest import FakeInterface
from .test_usb_connection import _plugin as _connectable_plugin


def _plugin(*, usb: bool = False) -> Any:
    plugin = cast(Any, object.__new__(ConnectionPlugin))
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
    monkeypatch.setattr(plugin_module, "_REOPEN_SECONDS", 0)
    monkeypatch.setattr(plugin_module.time, "monotonic", monotonic)
    coro = ConnectionPlugin._reopen_while_lost(plugin, 1)  # pyright: ignore[reportPrivateUsage]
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
    monkeypatch.setattr(plugin_module.time, "monotonic", lambda: next(clock))

    ConnectionPlugin._on_link_state(plugin, XknxConnectionState.DISCONNECTED)  # pyright: ignore[reportPrivateUsage]
    assert plugin._lost_since == 5.0
    ConnectionPlugin._on_link_state(plugin, XknxConnectionState.CONNECTED)  # pyright: ignore[reportPrivateUsage]
    assert plugin._lost_since is None  # outage ended
    ConnectionPlugin._on_link_state(plugin, XknxConnectionState.DISCONNECTED)  # pyright: ignore[reportPrivateUsage]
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
    monkeypatch.setattr(plugin_module, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(plugin_module, "_REOPEN_SECONDS", 0.01)
    # No search of the network, whatever fails.
    monkeypatch.setattr(ConnectionPlugin, "_scan_async", MagicMock(side_effect=OSError))
    server = await _tunnelling_server()
    port = server.port
    plugin = _connectable_plugin()
    connection = plugin._api.connection = ConnectionService()
    connection.set_logger(MagicMock())
    plugin._controller_ip = f"127.0.0.1:{port}"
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
