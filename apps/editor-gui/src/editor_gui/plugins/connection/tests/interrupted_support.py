from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

from xknx import XKNX

from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.server.conftest import FakeInterface
from xknxeditor.app.plugins.connection.xknx_server import KNXIPTunnellingServer

from .usb_connection_support import _plugin


def _stub(connection: ConnectionService) -> Any:
    plugin = _plugin()
    plugin._api.connection = connection
    # Neither a project's connection nor changed settings to follow.
    plugin._project_bus_seen = (-1, -1)
    plugin._reopen_when_idle = False
    return plugin


def _real_service_plugin() -> Any:
    """The connection plugin with the real connection service, on the test's event loop."""
    connection = ConnectionService()
    connection.set_logger(MagicMock())
    plugin = _stub(connection)
    plugin._ensure_async_loop = asyncio.get_running_loop
    plugin._save_current_settings = lambda: None
    plugin.controller.offered_transports = lambda: []
    plugin.window.open_settings = None
    plugin.window._progmode_open = False
    return plugin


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
