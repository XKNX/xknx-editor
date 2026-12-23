"""The open connection's Data Secure tables follow the open project: another project, just opened,
has the same revision as the one before it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx.telegram import GroupAddress

from editor_gui import main
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.connection.group_security import ConnectionDataSecure
from editor_gui.plugins.connection.plugin import ConnectionState
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.connection.usb import UsbTarget
from editor_gui.plugins.keyring.service import KeyringService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.runtime.wiring import use_project_lookups
from editor_gui.tests.app_patch import patch_app_global

from .conftest import FakeHIDModule
from .test_usb_connection import _DEVICE, _plugin

_PASSWORD = "test"
_IN_A, _IN_B = "1/1/1", "1/1/2"


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(MagicMock())
    yield service
    service.close()


def _saved(project: ProjectService, path: Path, secured: str) -> Path:
    """A closed project whose only secured group address is ``secured``."""
    project.new(path)
    project.set_project_password(_PASSWORD)
    for address in (_IN_A, _IN_B):
        ga = project.create_group_address(address, address)
        assert ga is not None
        project.set_group_address_security(ga, "On" if address == secured else "Off")
    project.close()
    return path


@pytest.fixture
def paths(project: ProjectService, tmp_path: Path) -> tuple[Path, Path]:
    return (
        _saved(project, tmp_path / "a.xknx", _IN_A),
        _saved(project, tmp_path / "b.xknx", _IN_B),
    )


async def _connected(project: ProjectService, **attributes: Any) -> Any:
    """The connection plugin with the real services, connected through the simulated interface."""
    connection = ConnectionService()
    connection.set_logger(MagicMock())
    use_project_lookups(connection, project, KeyringService())
    plugin = _plugin()
    plugin._api.connection = connection
    plugin._api.project = project
    plugin._usb_target = UsbTarget.of(_DEVICE)
    plugin._ensure_async_loop = asyncio.get_running_loop
    plugin._save_current_settings = lambda: None
    for name, value in attributes.items():
        setattr(plugin, name, value)
    await plugin._connect_async()
    assert plugin._state is ConnectionState.CONNECTED, plugin._error_message
    return plugin


def _sent_secured(plugin: Any) -> set[GroupAddress]:
    """The group addresses the open connection does not send in the clear."""
    data_secure = plugin._xknx.cemi_handler.data_secure
    if data_secure is None:
        return set()
    assert isinstance(data_secure, ConnectionDataSecure)
    return set(data_secure.sent_secured)


async def test_another_project_brings_its_own_keys(
    fake_hid: FakeHIDModule, project: ProjectService, paths: tuple[Path, Path]
) -> None:
    first, second = paths
    project.open(first, _PASSWORD)
    assert project.revision == 0
    plugin = await _connected(project)
    try:
        assert _sent_secured(plugin) == {GroupAddress(_IN_A)}
        project.open(second, _PASSWORD)
        assert project.revision == 0
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == {GroupAddress(_IN_B)}
        assert set(plugin._api.connection.secure_group_keys()) == {
            GroupAddress(_IN_B).raw
        }
        # Nothing changed since: the tables are not built again.
        tables = plugin._xknx.cemi_handler.data_secure
        plugin._refresh_data_secure()
        assert plugin._xknx.cemi_handler.data_secure is tables
        # A closed project leaves no keys behind.
        project.close()
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == set()
        assert plugin._api.connection.secure_group_keys() == {}
    finally:
        await plugin._disconnect_async()


async def test_the_first_project_after_connecting_brings_its_keys(
    fake_hid: FakeHIDModule, project: ProjectService, paths: tuple[Path, Path]
) -> None:
    plugin = await _connected(project)
    try:
        assert _sent_secured(plugin) == set()
        project.open(paths[0], _PASSWORD)
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == {GroupAddress(_IN_A)}
    finally:
        await plugin._disconnect_async()


async def test_a_project_opened_while_connecting_brings_its_keys(
    fake_hid: FakeHIDModule,
    project: ProjectService,
    paths: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = paths
    project.open(first, _PASSWORD)

    built: list[int | None] = []
    tables = project.data_secure_tables

    def counted(local_address: int | None, rf_domain_address: int | None) -> Any:
        built.append(local_address)
        return tables(local_address, rf_domain_address)

    async def on_main_thread[T](fn: Callable[[], T]) -> T:
        """The main thread opens the other project right after it built the connection's tables
        (the first ones are for the interface's setup), before the connecting task goes on."""
        result = fn()
        if len(built) == 2 and project.path == first:
            project.open(second, _PASSWORD)
        return result

    monkeypatch.setattr(project, "data_secure_tables", counted)
    plugin = await _connected(project, _on_main_thread=on_main_thread)
    try:
        assert project.path == second
        plugin._refresh_data_secure()
        assert _sent_secured(plugin) == {GroupAddress(_IN_B)}
    finally:
        await plugin._disconnect_async()


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    for name in ("hello_imgui", "imgui", "render_section_menus", "set_window_title"):
        patch_app_global(monkeypatch, name, MagicMock())
    app = MagicMock()
    app._gl_logged = True
    app._render_status_bar.side_effect = lambda: main.KnxGuiApp._render_status_bar(app)
    return app


async def test_project_keys_follow_with_status_bar_hidden(
    fake_hid: FakeHIDModule,
    project: ProjectService,
    paths: tuple[Path, Path],
    app: MagicMock,
) -> None:
    first, second = paths
    project.open(first, _PASSWORD)
    plugin = await _connected(project)
    try:
        app._show_status_bar = False
        app._connection_plugin = plugin
        plugin.render_window = MagicMock()
        assert _sent_secured(plugin) == {GroupAddress(_IN_A)}
        project.open(second, _PASSWORD)
        main.KnxGuiApp.render_overlays(app)
        assert _sent_secured(plugin) == {GroupAddress(_IN_B)}
    finally:
        await plugin._disconnect_async()


@pytest.mark.parametrize("visible", [True, False])
def test_connection_ticks_once_per_frame(app: MagicMock, visible: bool) -> None:
    app._show_status_bar = visible
    main.KnxGuiApp.render_overlays(app)
    app._connection_plugin.tick.assert_called_once_with()
    assert app.gui_status_bar.called == visible


def test_all_project_lookups_are_wired(project: ProjectService) -> None:
    connection = ConnectionService()
    keyring = KeyringService()
    use_project_lookups(connection, project, keyring)
    assert connection.keyring is keyring
    missing = [
        name
        for name, value in vars(connection).items()
        if name.startswith("project_") and not callable(value)
    ]
    assert not missing
