"""The embedded server is built and run on its own thread: the editor's start does not import
FastMCP, and a stop at any point leaves no server running."""

from __future__ import annotations

import asyncio
import socket
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from editor_mcp import plugin
from editor_mcp.settings import McpSettings
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.ports import (
    AddressNotLocalError,
    PortInUseError,
    PortNotAllowedError,
)
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.prod import MasterData


async def _app(scope: Any, receive: Any, send: Any) -> None:
    if scope["type"] == "lifespan":
        while (await receive())["type"] != "lifespan.shutdown":
            await send({"type": "lifespan.startup.complete"})
        await send({"type": "lifespan.shutdown.complete"})


def _plugin(monkeypatch: pytest.MonkeyPatch, built: threading.Event) -> Any:
    def build(_ctx: Any, _auth: Any) -> Any:
        built.set()
        return _app

    monkeypatch.setattr(plugin, "build_http_app", build)
    monkeypatch.setattr(plugin.McpServerPlugin, "_context", lambda self: None)
    return plugin.McpServerPlugin(
        cast(Any, SimpleNamespace(log=LogService())),
        lambda *_a: None,
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
    )


def test_runtime_starts_and_stops_the_server(tmp_path: Path) -> None:
    rt = build_runtime(
        tmp_path / "c.xknxcatalog", RuntimeHooks(), master=MasterData(None)
    )
    config = McpSettings(managed_endpoint=("127.0.0.1", 0))
    interface_tools = Mock()
    mcp = plugin.McpServerPlugin.attach(
        rt, config, integration_tools=(interface_tools,)
    )

    def started() -> bool:
        server = mcp._server  # pyright: ignore[reportPrivateUsage]
        return server is not None and server.started

    try:
        assert not mcp.is_running
        assert mcp._context().integrations == ()
        interface_tools.assert_not_called()
        mcp.start(config.host, int(config.port), config.token)
        wait_until(started)
        interface_tools.assert_called_once()
        assert mcp.is_running
    finally:
        rt.close()
    assert not mcp.is_running


def test_an_idle_connection_outlives_the_clients_reuse_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clients reuse an idle connection for up to 5 s; the server must not close it first."""
    mcp = _plugin(monkeypatch, threading.Event())
    mcp.start("127.0.0.1", 0)
    try:
        wait_until(lambda: mcp._server is not None and mcp._server.started)
        assert mcp._server.config.timeout_keep_alive == plugin.KEEP_ALIVE_SECONDS
        assert plugin.KEEP_ALIVE_SECONDS > 5
    finally:
        mcp.stop()


def test_the_client_is_the_peer_not_a_forwarded_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients: list[Any] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await _app(scope, receive, send)
            return
        clients.append(scope["client"])
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    mcp = _plugin(monkeypatch, threading.Event())
    monkeypatch.setattr(plugin, "build_http_app", lambda _ctx, _auth: app)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    mcp.start("127.0.0.1", port)
    try:
        wait_until(lambda: mcp._server is not None and mcp._server.started)
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/", headers={"X-Forwarded-For": "192.0.2.1"}
        )
        with urllib.request.urlopen(request) as reply:
            assert reply.status == 204
    finally:
        mcp.stop()
    assert clients[0][0] == "127.0.0.1"


def test_a_stop_before_the_server_is_built_leaves_none_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = threading.Event()
    release = threading.Event()
    mcp = _plugin(monkeypatch, built)
    original = plugin.build_http_app

    def slow_build(ctx: Any, auth: Any) -> Any:
        release.wait(60)
        return original(ctx, auth)

    monkeypatch.setattr(plugin, "build_http_app", slow_build)
    mcp.start("127.0.0.1", 0)
    stopper = threading.Thread(target=mcp.stop)
    stopper.start()
    wait_until(lambda: mcp._stop_requested)
    release.set()
    stopper.join(60)
    assert not mcp.is_running
    assert mcp._server is None


def test_a_client_connects_before_the_server_is_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await _app(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    def slow_build(_ctx: Any, _auth: Any) -> Any:
        release.wait(60)
        return app

    mcp = _plugin(monkeypatch, threading.Event())
    monkeypatch.setattr(plugin, "build_http_app", slow_build)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        address = free.getsockname()
    mcp.start(*address)
    try:
        with socket.create_connection(address, timeout=60) as client:
            release.set()
            client.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
            assert client.recv(12) == b"HTTP/1.1 204"
    finally:
        release.set()
        mcp.stop()


def test_a_port_in_use_is_reported_and_starts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = threading.Event()
    mcp = _plugin(monkeypatch, built)
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        with pytest.raises(PortInUseError) as raised:
            mcp.start("127.0.0.1", port)
    assert raised.value.port == port
    assert not mcp.is_running
    assert not built.is_set()


@pytest.mark.parametrize(
    "error", [AddressNotLocalError("192.0.2.7"), PortNotAllowedError(80)]
)
def test_an_address_or_port_that_cannot_be_used_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    built = threading.Event()
    mcp = _plugin(monkeypatch, built)

    def bind_port(_host: str, _port: int) -> socket.socket:
        raise error

    monkeypatch.setattr(plugin, "bind_port", bind_port)
    with pytest.raises(OSError) as raised:
        mcp.start("192.0.2.7", 80)
    assert raised.value is error
    assert not mcp.is_running
    assert not built.is_set()


def test_shutdown_still_drains_when_the_subscription_api_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopped = threading.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await _app(scope, receive, send)
        if scope["type"] == "lifespan":
            stopped.set()

    def unavailable(_app: Any) -> None:
        raise AttributeError("get_request_handler")

    mcp = _plugin(monkeypatch, threading.Event())
    monkeypatch.setattr(plugin, "build_http_app", lambda _ctx, _auth: app)
    monkeypatch.setattr(plugin, "_close_subscriptions", unavailable)
    mcp.start("127.0.0.1", 0)
    try:
        wait_until(lambda: mcp._server is not None and mcp._server.started)
    finally:
        mcp.stop()
    assert stopped.is_set()
    assert not mcp.is_running


def test_stop_drains_ordinary_http_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tool can still be waiting for the UI when a stalled listener is disconnected."""
    entered = threading.Event()
    disconnected = threading.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await _app(scope, receive, send)
            return
        if (b"mcp-method", b"subscriptions/listen") in scope["headers"]:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            while (await receive())["type"] != "http.disconnect":
                pass
            disconnected.set()
            return
        entered.set()
        assert await asyncio.to_thread(disconnected.wait, 6)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"done"})

    def request(method: str) -> urllib.request.Request:
        return urllib.request.Request(
            f"http://127.0.0.1:{mcp._server.config.port}/mcp",
            headers={"Mcp-Method": method},
            data=b"{}",
        )

    def call() -> bytes:
        with urllib.request.urlopen(request("tools/call"), timeout=60) as response:
            return response.read()

    mcp = _plugin(monkeypatch, threading.Event())
    monkeypatch.setattr(plugin, "build_http_app", lambda _ctx, _auth: app)
    mcp.start("127.0.0.1", 0)
    try:
        wait_until(lambda: mcp._server and mcp._server.started)
        with (
            urllib.request.urlopen(request("subscriptions/listen"), timeout=60),
            ThreadPoolExecutor(1) as pool,
        ):
            response = pool.submit(call)
            assert entered.wait(60)
            mcp.stop()
            assert disconnected.is_set()
            assert response.result() == b"done"
            assert not mcp.is_running
    finally:
        mcp.stop()
