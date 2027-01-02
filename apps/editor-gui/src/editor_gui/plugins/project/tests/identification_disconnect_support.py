from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from fastmcp import Client
from xknx import XKNX
from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection.plugin import ConnectionPlugin
from xknxeditor.app import programming_dali
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionState
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.plugins.project.tests.identification_stop_support import (
    _WAIT,
    _Editor,
)
from xknxeditor.app.tests.waiting import wait_until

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
        wait_until(lambda: self.closed, "the closed connection")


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
    told = result.result()
    assert told["status"] == "disconnecting", told
    # On a busy computer the connection can be closed before the tool looks at its state.
    assert told["state"] in ("disconnecting", "disconnected"), told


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
