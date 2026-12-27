"""Home Assistant > Connect like Home Assistant: the editor connects the way the KNX integration
does, over routing as well as over a tunnel."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from xknx.io.connection import ConnectionType

from editor_gui.main import KnxGuiApp
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.base import API_VERSION, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.service import ConnectionService, ConnectionState
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


@pytest.fixture
def connection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The real connection plugin; only what goes to the network is replaced."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    interface = session_module.ObservableKNXIPInterfaceThreaded
    monkeypatch.setattr(interface, "start", AsyncMock())
    monkeypatch.setattr(interface, "read_max_apdu_length", AsyncMock(return_value=254))
    monkeypatch.setattr(
        session_module, "request_description", AsyncMock(return_value=None)
    )
    catalog = CatalogService(tmp_path / "catalog.xknxcatalog")
    plugin = cast(
        Any,
        editor_session(
            PluginAPI(
                api_version=API_VERSION,
                project=ProjectService(catalog),
                catalog=catalog,
                connection=ConnectionService(),
                log=LogService(),
            )
        ),
    )
    plugin._run_async = asyncio.run
    return plugin


@pytest.mark.parametrize(
    ("transport", "address", "connection_type"),
    [
        ("routing", "224.0.23.99", ConnectionType.ROUTING),
        ("tunneling", "192.0.2.7", ConnectionType.TUNNELING),
        ("tunneling_tcp", "192.0.2.7", ConnectionType.TUNNELING_TCP),
    ],
)
def test_the_editor_connects_like_home_assistant(
    connection: Any, transport: str, address: str, connection_type: ConnectionType
) -> None:
    # Routing needs no gateway address.
    connection._controller_ip = ""
    app = cast(Any, KnxGuiApp.__new__(KnxGuiApp))
    app._connection_session = connection

    app._connect_like_home_assistant(transport, address)

    assert connection.state is ConnectionState.CONNECTED
    config = connection._config
    assert config.connection_type is connection_type
    routing = connection_type is ConnectionType.ROUTING
    assert (config.multicast_group if routing else config.gateway_ip) == address
    link = connection._api.connection.link_info
    assert (link.connector, link.host) == (
        "IpRouting" if routing else "IpTunneling",
        address,
    )
    # Kept for the next connect.
    stored = app_settings.load_settings("connection")
    assert stored["connection_type"] == connection_type.value
