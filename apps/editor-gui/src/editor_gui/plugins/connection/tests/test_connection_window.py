"""The Gateway menu from the choice to the open connection: the editor connects to the interface
chosen, says why when it cannot, and only the last choice is open in the end. The search and the
interfaces are replaced; nothing here reaches a network but the server on this computer."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.connection_usb_support import _DEVICE
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError
from imgui_bundle import imgui
from xknx import XKNX
from xknx.exceptions import CommunicationError, IPSecureError, RequestResponseError
from xknx.io.connection import ConnectionConfig, ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor
from xknx.knxip.dib import TunnelingSlotStatus
from xknx.knxip.error_code import ErrorCode
from xknx.telegram import IndividualAddress

from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionState
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S as app_strings
from editor_gui.widgets.menu_action import MenuAction
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection import controller
from xknxeditor.app.plugins.connection import session as session_module
from xknxeditor.app.plugins.connection.configured import ConfiguredConnection
from xknxeditor.app.plugins.connection.messages import S as M
from xknxeditor.app.plugins.connection.service import SecureTunnel
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.tests.server.conftest import (
    FakeInterface as FakeBus,
)
from xknxeditor.app.plugins.connection.tests.simulated_network import (
    _Link,
    _Network,
)
from xknxeditor.app.plugins.connection.tests.simulated_network import (
    network as network,
)
from xknxeditor.app.plugins.connection.usb import UsbTarget, usb_device_name
from xknxeditor.app.plugins.connection.write_guard import (
    protected_patterns,
    set_protected,
)
from xknxeditor.app.plugins.connection.xknx_server import KNXIPTunnellingServer
from xknxeditor.app.plugins.keyring.service import KeyringIpSecrets
from xknxeditor.app.tests.waiting import until
from xknxeditor.download.timeouts import bus_timeouts, set_bus_timeouts

# pyright: reportPrivateUsage=false

_A, _B, _C = "192.0.2.10", "192.0.2.20", "192.0.2.30"
_PASSWORD, _WRONG = "right-Secret-1", "wrong-Secret-2"
_USB_NAME = usb_device_name(_DEVICE)
_USB = f"{_USB_NAME}  ({_DEVICE.serial_number})##usb_{_DEVICE.path.hex()}"


def _gateway(ip: str, name: str = "", *, secure: bool = False) -> GatewayDescriptor:
    gateway = GatewayDescriptor(
        ip,
        3671,
        name=name or f"Interface {ip}",
        individual_address=IndividualAddress("1.1.10"),
        supports_routing=True,
        supports_tunnelling=True,
        supports_tunnelling_tcp=True,
        supports_secure=secure,
    )
    gateway.tunnelling_requires_secure = secure
    if secure:
        gateway.tunnelling_slots = {
            IndividualAddress("1.1.250"): TunnelingSlotStatus(True, True, True)
        }
    return gateway


def _refused(cause: BaseException) -> CommunicationError:
    """A failed connect as xknx raises it: what went wrong is the cause."""
    error = CommunicationError("Tunnel connection could not be established")
    error.__cause__ = cause
    return error


class _Window:
    """The editor's connection with its Gateway menu, drawn without a screen."""

    def __init__(self, ctx: Any, network: _Network, clicks: Clicks) -> None:
        self.ctx = ctx
        self.network = network
        self.clicks = clicks
        self.radios: set[str] = set()
        self.shown: list[str] = []
        self.tasks: list[asyncio.Task[None]] = []
        self.conn = self.start()
        self.service = ctx.api.connection

    def start(self) -> Any:
        """The connection of a newly started editor, with the settings saved."""
        conn = cast(Any, editor_session(self.ctx.api))

        loop = asyncio.get_running_loop()

        def run(coro: Coroutine[Any, Any, None]) -> None:
            if threading.current_thread() is threading.main_thread():
                self.tasks.append(loop.create_task(coro))
            else:  # an MCP tool
                loop.call_soon_threadsafe(run, coro)

        conn._run_async = run
        self.plugin = ConnectionPlugin(conn)
        self.ctx.live_connection = conn.controller
        return conn

    def draw(self, frames: int = 2) -> str:
        """Draw the menu; the texts of the last frame."""
        for _ in range(frames):
            self.shown.clear()
            imgui.new_frame()
            imgui.begin("Gateway")
            self.plugin.render_status_indicator()
            self.plugin.render_menu()
            imgui.end()
            imgui.end_frame()
        assert not self.clicks.items and not self.radios, "nothing to click"
        return "\n".join(self.shown)

    async def open_menu(self) -> str:
        """Open the menu, which searches for interfaces, and wait for the result."""
        self.draw()
        await until(lambda: not self.conn.scanning)
        return self.draw()

    def click(self, item: str) -> None:
        self.clicks.items.add(item)
        self.draw(1)

    def pick(self, ip: str, connection_type: ConnectionType) -> None:
        """Click a connection type of a discovered gateway."""
        self.radios.add(f"##gw_{ip}_{connection_type.name}")
        self.draw(1)

    def retry(self) -> None:
        self.click(S.MENU_RETRY.format(target=self.conn.retry_target))

    def frame(self) -> None:
        """What the editor does in each frame for an operation that waits: the session's work
        and the "Select Connection" dialog."""
        self.conn.tick()
        imgui.new_frame()
        self.plugin._render_select_connection()
        imgui.end_frame()

    async def frames_until(self, reached: Callable[[], bool]) -> None:
        def drawn() -> bool:
            self.frame()
            return reached()

        await until(drawn)

    async def frames(self) -> None:
        """Enough frames for whatever is still to happen."""
        for _ in range(5):
            await asyncio.sleep(0.01)
            self.frame()

    async def settled(self) -> None:
        await until(
            lambda: (
                self.conn.state
                not in (ConnectionState.CONNECTING, ConnectionState.DISCONNECTING)
            )
        )

    async def connect(self, ip: str) -> None:
        self.pick(ip, ConnectionType.TUNNELING_TCP)
        await self.settled()

    def logged(self, level: str | None = None) -> str:
        return "\n".join(
            f"{r.event} {r.payload}"
            for r in self.ctx.api.log.get_records()
            if level is None or r.level == level
        )

    async def close(self) -> None:
        self.conn._session += 1
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.conn._disconnect_async()
        if self.ctx.api.project.is_open:
            self.ctx.api.project.close()


@pytest.fixture
def clicks(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clicks]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Clicks(monkeypatch, plugin_module)
    imgui.destroy_context(ctx)


@pytest.fixture
async def window(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    network: _Network,
    clicks: Clicks,
) -> AsyncIterator[_Window]:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0.01)
    patterns, timeouts = protected_patterns(), bus_timeouts()
    window = _Window(_build_ctx(tmp_path), network, clicks)
    real_radio = plugin_module.radio_button

    def radio_button(label: str, active: bool) -> bool:
        clicked = real_radio(label, active)
        key = label[label.index("##") :]
        if key in window.radios:
            window.radios.discard(key)
            return True
        return clicked

    monkeypatch.setattr(plugin_module, "radio_button", radio_button)

    def noting(real: Callable[..., None]) -> Callable[..., None]:
        def show(*args: Any) -> None:
            window.shown.append(args[-1])
            real(*args)

        return show

    for name in ("text", "text_wrapped", "text_disabled", "text_colored"):
        monkeypatch.setattr(imgui, name, noting(getattr(imgui, name)))
    yield window
    await window.close()
    set_protected(patterns)
    set_bus_timeouts(timeouts)


# --- the command palette ---------------------------------------------------------------------


def _palette(window: _Window) -> dict[str, MenuAction]:
    return {a.label: a for a in window.plugin.menu_actions() if a.enabled}


async def test_the_command_palette_connects_and_disconnects(window: _Window) -> None:
    window.network.gateways = [_gateway(_A)]
    window.conn.add_configured_connection(ConfiguredConnection("Home", _B, 3671, "Tcp"))
    await window.open_menu()
    home = plugin_module.connection_label(window.conn.configured_connections[0])
    offered = _palette(window)
    assert list(offered) == [
        f"Interface {_A}  ({_A})  ({M.CONN_TYPE_TCP_TUNNELING})",
        f"Interface {_A}  ({_A})  ({M.CONN_TYPE_TUNNELING})",
        f"Interface {_A}  ({_A})  ({M.CONN_TYPE_ROUTING})",
        home,
        S.MENU_CONFIGURED_CONNECTIONS,
    ]
    offered[f"Interface {_A}  ({_A})  ({M.CONN_TYPE_TUNNELING})"].run()
    await window.settled()
    (link,) = window.network.links
    assert link.target == _A
    assert link.config.connection_type is ConnectionType.TUNNELING

    offered = _palette(window)
    assert list(offered) == [
        S.MENU_READ_PROGMODE,
        S.MENU_DISCONNECT,
        S.MENU_CONFIGURED_CONNECTIONS,
    ]
    offered[S.MENU_DISCONNECT].run()
    await until(lambda: window.conn.state is ConnectionState.DISCONNECTED)
    _palette(window)[home].run()
    await window.settled()
    assert window.network.links[-1].target == _B


# --- choosing --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("connection_type", "target"),
    [
        (ConnectionType.TUNNELING, _B),
        (ConnectionType.TUNNELING_TCP, _B),
        (ConnectionType.ROUTING, "224.0.23.12"),
    ],
)
async def test_the_gateway_clicked_is_connected_over_the_type_clicked(
    window: _Window, connection_type: ConnectionType, target: str
) -> None:
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    shown = await window.open_menu()
    assert f"Interface {_A}  ({_A})" in shown and f"Interface {_B}  ({_B})" in shown
    window.pick(_B, connection_type)
    await window.settled()
    (link,) = window.network.links
    assert (link.target, link.config.connection_type) == (target, connection_type)
    assert window.network.open == [target]
    assert window.service.xknx is link.xknx
    # The menu names what it is connected to.
    assert S.STATUS_CONNECTED_TO.format(ip=window.plugin.shown_target) in window.draw()
    assert target in window.plugin.shown_target
    # The next start takes the same interface first.
    saved = app_settings.load_settings("connection")
    assert saved["preferred_gateway_ip"] == _B


async def test_a_typed_address_is_connected_with_its_port_and_type(
    window: _Window,
) -> None:
    window.conn._controller_ip = f"{_A}:3700"
    await window.open_menu()
    window.radios.add("##manual_udp")
    window.draw(1)
    window.click(S.MENU_CONNECT)
    await window.settled()
    (link,) = window.network.links
    assert (link.config.gateway_ip, link.config.gateway_port) == (_A, 3700)
    assert link.config.connection_type is ConnectionType.TUNNELING
    assert window.network.open == [_A]


async def test_a_configured_connection_is_connected_as_it_is_configured(
    window: _Window,
) -> None:
    window.conn.add_configured_connection(
        ConfiguredConnection("Office", _A, 3700, "Udp", use_nat=True)
    )
    window.conn.add_configured_connection(ConfiguredConnection("Home", _B, 3671, "Tcp"))
    await window.open_menu()
    label = plugin_module.connection_label(window.conn.configured_connections[0])
    window.click(f"{label}##configured_0")
    await window.settled()
    config = window.network.links[0].config
    assert (config.gateway_ip, config.gateway_port) == (_A, 3700)
    assert config.connection_type is ConnectionType.TUNNELING
    assert config.route_back
    assert window.network.open == [_A]


async def test_a_usb_interface_unplugged_before_the_click_can_be_tried_again(
    window: _Window,
) -> None:
    window.network.usb = [_DEVICE]
    window.network.fail(_USB_NAME, CommunicationError("not plugged in"))
    await window.open_menu()
    window.click(_USB)
    await window.settled()
    assert window.conn.state is ConnectionState.ERROR
    assert "not plugged in" in window.draw()
    # Plugged in again: the same entry connects.
    window.network.steps.clear()
    window.click(_USB)
    await window.settled()
    assert window.conn.state is ConnectionState.CONNECTED
    assert window.conn.is_usb
    assert window.network.open == [_USB_NAME]


async def test_the_interface_chosen_stays_when_a_search_no_longer_finds_it(
    window: _Window,
) -> None:
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    await window.open_menu()
    gate = window.network.hold(_A)
    window.pick(_A, ConnectionType.TUNNELING_TCP)
    await until(lambda: window.network.starting == [_A])
    window.network.gateways = [_gateway(_B)]
    window.conn.scan()
    await until(lambda: not window.conn.scanning)
    gate.set()
    await window.settled()
    assert window.network.open == [_A]
    window.click(S.MENU_DISCONNECT)
    await window.settled()
    assert window.network.open == []
    # Offered is only what the last search found.
    shown = await window.open_menu()
    assert f"({_A})" not in shown and f"({_B})" in shown
    assert not window.conn.connect_to_gateway_by_ip(_A)
    assert window.conn.state is ConnectionState.DISCONNECTED


@pytest.mark.parametrize(
    ("last_used", "found", "connected"),
    [(_B, [_A, _B], _B), (None, [_A, _B], _A), (_B, [_A], _A), (_B, [], _B)],
    ids=["the last one", "never one", "the last one is gone", "none found"],
)
async def test_the_start_chooses_the_interface(
    window: _Window, last_used: str | None, found: list[str], connected: str
) -> None:
    window.network.gateways = [_gateway(ip) for ip in found]
    window.conn._last_interface = last_used
    window.conn._connect_at_startup = True
    window.conn.autostart()
    await until(lambda: bool(window.network.links))
    await window.settled()
    assert window.network.open == [connected]


# --- secured interfaces ----------------------------------------------------------------------


def _tunnels(password: str) -> Callable[[str], list[SecureTunnel]]:
    return lambda host: (
        [SecureTunnel(2, "1.1.250", password, "auth-Secret-3")]
        if host == "1.1.10"
        else []
    )


def _keyring(host: str) -> Any:
    """A loaded keyring with the interface ``host`` only."""
    secrets = KeyringIpSecrets(
        "auth-Secret-3", "mgmt-Secret-4", [(2, "1.1.250", _PASSWORD)]
    )
    return SimpleNamespace(
        ip_secrets=lambda address: secrets if address == host else None,
        data_secure_tables=lambda: None,
        backbone_key=lambda: None,
        changes=1,
    )


def _check_password(window: _Window) -> None:
    async def step(link: _Link) -> None:
        if link.config.secure_config.user_password != _PASSWORD:
            raise _refused(IPSecureError("Secure session authentication failed"))

    window.network.gateways = [_gateway(_A, secure=True), _gateway(_B)]
    window.network.steps[_A] = [step]


def _assert_no_secret(window: _Window, caplog: pytest.LogCaptureFixture) -> None:
    for text in (window.logged(), caplog.text, window.draw()):
        assert "Secret" not in text


async def test_a_wrong_password_says_so_and_the_right_one_connects(
    window: _Window, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _check_password(window)
    window.service.project_tunnels = _tunnels(_WRONG)
    await window.open_menu()
    await window.connect(_A)
    assert window.conn.state is ConnectionState.ERROR
    assert M.CONNECT_SECURE_REFUSED in window.draw()
    assert M.CONNECT_SECURE_REFUSED in window.logged("error")
    _assert_no_secret(window, caplog)
    window.service.project_tunnels = _tunnels(_PASSWORD)
    await window.connect(_A)
    assert window.conn.state is ConnectionState.CONNECTED
    config = window.network.links[-1].config
    assert config.connection_type is ConnectionType.TUNNELING_TCP_SECURE
    assert config.secure_config.user_id == 2
    assert window.network.open == [_A]
    _assert_no_secret(window, caplog)


async def test_without_the_password_it_connects_once_a_keyring_has_it(
    window: _Window,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    _check_password(window)
    await window.open_menu()
    await window.connect(_A)
    assert window.conn.state is ConnectionState.ERROR
    assert M.CONNECT_SECURE_NO_CREDENTIALS in window.draw()
    # Nothing was opened without a password, secured or not.
    assert window.network.links == []
    # A keyring without this interface changes nothing.
    window.service.keyring = _keyring("1.1.99")
    window.conn.tick()
    assert window.conn.state is ConnectionState.ERROR
    window.service.keyring = _keyring("1.1.10")
    window.conn.tick()
    await window.settled()
    assert window.network.open == [_A]
    _assert_no_secret(window, caplog)


async def test_an_interface_secured_before_connects_without_it_only_when_chosen(
    window: _Window,
) -> None:
    window.service.project_tunnels = _tunnels(_PASSWORD)
    window.network.gateways = [_gateway(_A, secure=True)]
    await window.open_menu()
    await window.connect(_A)
    assert S.GATEWAY_SECURED in window.draw()
    # The link is lost, and the interface no longer reports KNX IP Secure.
    window.network.gateways = [_gateway(_A)]
    window.network.links[-1].set_link(False)
    await until(lambda: window.conn.unsecured_refused)
    assert M.CONNECT_SECURED_BEFORE in window.draw()
    assert f"'error': '{M.CONNECT_SECURED_BEFORE}'" in window.logged("error")
    window.conn.disconnect()
    await window.settled()

    # Also after a new start, and when it does not answer.
    window.conn = window.start()
    window.conn.load_settings()
    window.network.gateways = []
    window.conn.connect()
    await window.settled()
    assert window.conn.connect_error == M.CONNECT_SECURED_BEFORE
    assert len(window.network.links) == 1
    async with Client(build_server(window.ctx)) as client:
        status = await _data(client, "connection_status")
        assert status["retry"]["unsecured_refused"] is True
        assert status["secured"] is None
        with pytest.raises(ToolError, match="only if you choose so"):
            await client.call_tool("connection_retry", {})
        assert len(window.network.links) == 1

        window.click(S.MENU_CONNECT_UNSECURED)
        await window.settled()
        assert window.network.open == [_A]
        assert S.GATEWAY_NOT_SECURED in window.draw()
        status = await _data(client, "connection_status")
        assert (status["secured"], status["retry"]) == (False, None)

        # Allowed from now on, until it is connected with KNX IP Secure again.
        window.network.gateways = [_gateway(_A, secure=True)]
        window.conn.disconnect()
        await window.settled()
        window.conn.connect()
        await window.settled()
        assert (await _data(client, "connection_status"))["secured"] is True
        window.network.gateways = [_gateway(_A)]
        window.conn.disconnect()
        await window.settled()
        window.conn.connect()
        await window.settled()
        assert window.conn.unsecured_refused
        # Allowed only in the window: an MCP client has nothing to choose there.
        tools = {tool.name: tool for tool in await client.list_tools()}
        schema = tools["connection_retry"].input_schema
        assert list(schema["properties"]) == ["timeout"]


def _only_routing(ip: str) -> GatewayDescriptor:
    gateway = _gateway(ip)
    gateway.supports_tunnelling = gateway.supports_tunnelling_tcp = False
    return gateway


@pytest.mark.parametrize("found", ["another one", "none", "it only routes"])
async def test_the_start_takes_no_other_interface_in_place_of_a_secured_one(
    window: _Window, found: str
) -> None:
    window.service.project_tunnels = _tunnels(_PASSWORD)
    window.network.gateways = [_gateway(_A, secure=True), _gateway(_B)]
    await window.open_menu()
    await window.connect(_A)
    await window.close()
    window.network.gateways = {
        "another one": [_gateway(_B)],
        "none": [],
        "it only routes": [_only_routing(_A), _gateway(_B)],
    }[found]
    window.conn = window.start()
    window.conn._connect_at_startup = True
    window.conn.autostart()
    await until(lambda: window.conn.unsecured_refused)
    assert window.conn.connect_error == M.CONNECT_SECURED_BEFORE
    assert window.conn.controller_ip == _A
    assert len(window.network.links) == 1 and window.network.open == []
    if found == "another one":
        # The user can choose it.
        await window.open_menu()
        await window.connect(_B)
        assert window.network.open == [_B]
        return
    # Back again, the next start connects to it.
    window.network.gateways = [_gateway(_B), _gateway(_A, secure=True)]
    config = await _next_start(window)
    assert _where(config) == (_A, 3671, ConnectionType.TUNNELING_TCP_SECURE)


def _backbone(window: _Window, *keys: bytes) -> list[bytes]:
    """The backbone key of the project, the first of the list; none when it is empty."""
    known = list(keys)
    window.service.project_backbone = lambda: (known[0], 1000) if known else None
    return known


@pytest.mark.parametrize("found", [_A, _B, None])
@pytest.mark.parametrize("key", ["the key", "no key yet", "a project without the key"])
async def test_the_start_goes_on_with_secured_routing_only_secured(
    window: _Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    found: str | None,
    key: str,
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    known = _backbone(window, bytes(range(16)))
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    window.pick(_A, ConnectionType.ROUTING)
    await window.settled()
    assert window.conn.secured
    await window.close()
    window.network.gateways = [_gateway(found)] if found is not None else []
    if key != "the key":
        known.clear()
    if key == "a project without the key":
        window.ctx.api.project.new(tmp_path / "other.xknx")
    window.conn = window.start()
    window.conn._connect_at_startup = True
    window.conn.autostart()
    ended = (ConnectionState.CONNECTED, ConnectionState.ERROR)
    await until(lambda: not window.conn.scanning and window.conn.state in ended)
    if key != "the key":
        # No tunnel in its place, neither used nor saved: the user can choose.
        assert window.conn.unsecured_refused
        assert len(window.network.links) == 1
        saved = app_settings.load_settings("connection")
        assert saved["connection_type"] == ConnectionType.ROUTING.value
    if key == "no key yet":
        known.append(bytes(range(16)))
        window.conn.tick()
        await until(lambda: len(window.network.links) == 2)
        await window.settled()
    if key == "a project without the key":
        window.click(S.MENU_CONNECT_UNSECURED)
        await window.settled()
    _first, link = window.network.links
    assert window.conn.state is ConnectionState.CONNECTED
    assert link.target == "224.0.23.12"
    assert window.conn.secured is (key != "a project without the key")


async def test_after_routing_connected_by_choice_the_start_tunnels_as_usual(
    window: _Window,
) -> None:
    known = _backbone(window, bytes(range(16)))
    other = _gateway(_B)
    other.routing_requires_secure = False
    window.network.gateways = [_gateway(_A), other]
    await window.open_menu()
    window.pick(_A, ConnectionType.ROUTING)
    await window.settled()
    window.conn.disconnect()
    await window.settled()
    # Another installation in the same group, whose interface does not secure the routing.
    known[:] = [bytes(range(16, 32))]
    window.pick(_B, ConnectionType.ROUTING)
    await window.settled()
    assert window.conn.unsecured_refused
    window.click(S.MENU_CONNECT_UNSECURED)
    await window.settled()
    assert window.conn.secured is False
    assert _where(await _next_start(window))[2] is ConnectionType.TUNNELING_TCP


@pytest.mark.parametrize("goes_on", ["another project", "the key", "the choice"])
async def test_routing_without_the_key_waits_for_the_project_or_the_choice(
    window: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, goes_on: str
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    key = bytes(range(16))
    known = _backbone(window, key)
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    window.pick(_A, ConnectionType.ROUTING)
    await window.settled()
    (link,) = window.network.links
    assert link.config.connection_type is ConnectionType.ROUTING_SECURE
    saved = app_settings.settings_file("connection").read_text(encoding="utf-8")
    assert "routing 224.0.23.12" in saved and key.hex() not in saved.lower()
    window.conn.disconnect()
    await window.settled()

    known.clear()
    window.conn.connect()
    await window.settled()
    assert window.conn.connect_error == M.CONNECT_SECURE_NO_CREDENTIALS
    window.conn.tick()
    assert window.conn.state is ConnectionState.ERROR
    expected = ConnectionType.ROUTING
    if goes_on == "another project":
        # Many installations use the same multicast group: this one has no key. Only the user
        # connects to it.
        window.ctx.api.project.new(tmp_path / "other.xknx")
        window.conn.tick()
        await asyncio.sleep(0.05)
        assert window.conn.state is ConnectionState.ERROR
        window.retry()
        await window.settled()
        assert window.conn.connect_error == M.CONNECT_SECURED_BEFORE
        assert len(window.network.links) == 1
        window.click(S.MENU_CONNECT_UNSECURED)
    elif goes_on == "the key":
        known.append(key)
        window.conn.tick()
        expected = ConnectionType.ROUTING_SECURE
    else:
        window.click(S.MENU_CONNECT_UNSECURED)
    await until(lambda: len(window.network.links) == 2)
    await window.settled()
    assert window.network.links[-1].config.connection_type is expected
    assert window.conn.secured is (goes_on == "the key")


@pytest.mark.parametrize(
    "other_key", [None, bytes(range(16, 32))], ids=["no key", "its own key"]
)
async def test_secured_routing_that_was_lost_goes_on_only_secured(
    window: _Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    other_key: bytes | None,
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    key = bytes(range(16))
    known = _backbone(window, key)
    gateway = _gateway(_A)
    window.network.gateways = [gateway]
    await window.open_menu()
    window.pick(_A, ConnectionType.ROUTING)
    await window.settled()
    # Meanwhile a project of another installation is open, without the key or with its own.
    window.ctx.api.project.new(tmp_path / "other.xknx")
    known[:] = [other_key] if other_key is not None else []
    gateway.routing_requires_secure = False
    window.network.links[0].set_link(False)
    await until(lambda: window.conn.unsecured_refused)
    assert window.conn.connect_error == M.CONNECT_SECURED_BEFORE
    window.conn.tick()
    await asyncio.sleep(0.05)
    assert len(window.network.links) == 1 and window.network.open == []
    await until(lambda: window.conn.unsecured_refused)
    window.click(S.MENU_CONNECT_UNSECURED)
    await until(lambda: len(window.network.links) == 2)
    await window.settled()
    assert window.conn.secured is False


async def test_the_wait_for_the_password_ends_only_in_a_secured_connection(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    window.network.gateways = [_gateway(_A, secure=True)]
    await window.open_menu()
    await window.connect(_A)
    assert window.conn.connect_error == M.CONNECT_SECURE_NO_CREDENTIALS
    # Another connection set meanwhile is not opened either.
    window.conn.configure(_B, "224.0.23.12", True)
    window.conn.tick()
    assert window.conn.state is ConnectionState.ERROR
    window.conn.configure(_A, "224.0.23.12", False)
    # The interface no longer requires it when the password is there.
    window.network.gateways = [_gateway(_A)]
    window.service.project_tunnels = _tunnels(_PASSWORD)
    window.conn.tick()
    await window.settled()
    assert window.conn.unsecured_refused
    assert window.network.links == []


@pytest.mark.parametrize("set_by", ["address", "settings", "routing", "project"])
async def test_the_password_of_one_interface_does_not_connect_to_another(
    window: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, set_by: str
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    project = window.ctx.api.project
    if set_by == "project":
        project.new(tmp_path / "site.xknx")
        window.conn.set_project_connection(
            ConfiguredConnection("Site", _B, 3671, "Tcp")
        )
        project.close()
        window.conn.set_use_project_bus(True)
        window.conn.tick()
    _backbone(window, bytes(range(16)))
    window.network.gateways = [_gateway(_A, secure=True), _gateway(_B)]
    await window.open_menu()
    await window.connect(_A)
    assert window.conn.connect_error == M.CONNECT_SECURE_NO_CREDENTIALS
    if set_by == "address":
        window.conn.set_controller_ip(_B)
    elif set_by == "project":
        # Only a click connects to another interface, but for the project's own.
        project.open(tmp_path / "site.xknx")
        window.conn.tick()
        await window.settled()
        assert window.network.open == [_B] and window.conn.secured is False
        assert window.conn._secured_interfaces == {}
        return
    else:
        window.conn.configure(_B, "224.0.23.12", set_by == "routing")
    # The password of the first interface is there: the one set now is left to the user.
    window.service.keyring = _keyring("1.1.10")
    window.conn.tick()
    await asyncio.sleep(0.05)
    assert window.conn.state is ConnectionState.ERROR
    assert window.network.links == []
    assert window.conn._secured_interfaces == {}
    if set_by == "routing":
        window.conn.configure(_A, "224.0.23.12", False)
        window.conn.tick()
        await window.settled()
        assert window.network.open == [_A] and window.conn.secured
        return
    window.conn.connect()
    await window.settled()
    assert window.network.open == [_B] and window.conn.secured is False
    assert window.conn._secured_interfaces == {}


async def test_an_attempt_to_another_interface_ends_the_wait_for_the_password(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    window.network.gateways = [_gateway(_A, secure=True), _gateway(_B)]
    await window.open_menu()
    await window.connect(_A)
    assert window.conn.connect_error == M.CONNECT_SECURE_NO_CREDENTIALS
    window.conn.set_controller_ip(_B)
    window.network.fail(_B, _refused(OSError()))
    # As after the bus monitor.
    window.conn._busmonitor_restores = True
    await window.conn._restore_connection()
    window.service.keyring = _keyring("1.1.10")
    window.conn.tick()
    await window.settled()
    assert window.conn.state is ConnectionState.ERROR
    assert window.conn._secured_interfaces == {}


async def test_another_choice_ends_the_wait_for_the_password(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    _check_password(window)
    await window.open_menu()
    await window.connect(_A)
    window.network.fail(_B, _refused(OSError()))
    await window.connect(_B)
    # The failure of the other interface stays, the first one is not connected instead.
    window.service.keyring = _keyring("1.1.10")
    window.conn.tick()
    assert window.conn.state is ConnectionState.ERROR
    assert M.CONNECT_NOT_REACHED in window.draw()
    assert [link.target for link in window.network.links] == [_B]


# --- failures --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (_refused(OSError()), lambda: M.CONNECT_NOT_REACHED),
        (_refused(RequestResponseError("timeout")), lambda: M.CONNECT_NOT_REACHED),
        (
            _refused(
                RequestResponseError("", error_code=ErrorCode.E_NO_MORE_CONNECTIONS)
            ),
            lambda: M.CONNECT_NO_FREE_TUNNEL,
        ),
        (
            _refused(
                RequestResponseError(
                    "", error_code=ErrorCode.E_NO_MORE_UNIQUE_CONNECTIONS
                )
            ),
            lambda: M.CONNECT_NO_UNIQUE_ADDRESS,
        ),
        (
            _refused(RequestResponseError("", error_code=ErrorCode.E_CONNECTION_TYPE)),
            lambda: M.CONNECT_REFUSED.format(code="E_CONNECTION_TYPE"),
        ),
        (CommunicationError("something else"), lambda: "something else"),
    ],
    ids=[
        "unreachable",
        "no answer",
        "tunnels in use",
        "no unique address",
        "refused",
        "other",
    ],
)
async def test_a_failed_connect_says_why_and_can_be_tried_again(
    window: _Window, error: Exception, reason: Callable[[], str]
) -> None:
    window.network.gateways = [_gateway(_A)]
    window.network.fail(_A, error)
    await window.open_menu()
    await window.connect(_A)
    assert window.conn.state is ConnectionState.ERROR
    shown = window.draw()
    assert M.STATUS_CONNECTION_FAILED in shown and reason() in shown
    assert reason() in window.logged("error")
    assert window.network.open == []
    async with Client(build_server(window.ctx)) as client:
        assert (await _data(client, "connection_status"))["error"] == reason()
        with pytest.raises(ToolError) as failed:
            await client.call_tool("connection_connect_gateway", {"ip": _A})
        assert reason() in str(failed.value)
        window.network.steps.clear()
        window.retry()
        await window.settled()
        assert (await _data(client, "connection_status"))["error"] is None
    assert window.network.open == [_A]
    assert reason() not in window.draw()


async def test_a_failure_after_the_interface_opened_closes_it(window: _Window) -> None:
    window.network.gateways = [_gateway(_A)]

    def broken(*_args: Any) -> None:
        raise ValueError("unreadable keys")

    window.service.data_secure = broken
    await window.open_menu()
    await window.connect(_A)
    assert window.conn.connect_error == "unreadable keys"
    assert window.network.starting == [_A]
    assert window.network.open == []


async def test_a_lost_connection_is_shown_until_it_is_back(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(plugin_module, "_SHOW_LOST_SECONDS", 0)
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    await window.connect(_A)
    (link,) = window.network.links
    link.set_link(False)
    assert app_strings.WEB_RECONNECTING in window.draw()
    link.set_link(True)
    assert app_strings.WEB_RECONNECTING not in window.draw()
    await until(lambda: not window.conn._watching_lost)
    # The same connection, not another one.
    assert window.network.links == [link] and window.network.open == [_A]


async def test_a_connection_lost_for_good_says_why_until_it_is_canceled(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_RECONNECT_GRACE_SECONDS", 0)
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    await window.connect(_A)
    window.network.fail(_A, _refused(OSError()))
    window.network.links[0].set_link(False)
    await until(lambda: len(window.network.links) >= 3)  # tried more than once
    assert M.CONNECT_NOT_REACHED in window.logged("error")
    # Between two attempts the menu shows the failure, during one Cancel.
    await until(lambda: window.conn.state is ConnectionState.ERROR)
    assert M.CONNECT_NOT_REACHED in window.draw()
    window.conn.disconnect()
    await window.settled()
    tried = len(window.network.links)
    await asyncio.sleep(0.05)
    assert len(window.network.links) == tried
    window.network.steps.clear()
    await window.connect(_A)
    assert window.conn.state is ConnectionState.CONNECTED
    assert window.network.open == [_A]


# --- trying again what failed ----------------------------------------------------------------

_ROUTING = "224.0.23.12"
_OFFICE = ConfiguredConnection("Office", _A, 3700, "Udp", use_nat=True)


async def _fail(window: _Window, kind: str) -> str:
    """Connect to one kind of interface, which fails; the interface's address. Every
    setting is then changed to something else."""
    network, conn = window.network, window.conn
    network.usb = [_DEVICE]
    network.gateways = [_gateway(_A)]
    for target in (_A, _ROUTING, _USB_NAME):
        network.fail(target, _refused(OSError()))
    conn.set_configured_connections([_OFFICE])
    if kind == "typed":
        conn._controller_ip = f"{_A}:3700"
    await window.open_menu()
    if kind == "usb":
        window.click(_USB)
    elif kind == "configured":
        window.click(f"{plugin_module.connection_label(_OFFICE)}##configured_0")
    elif kind == "typed":
        window.radios.add("##manual_udp")
        window.draw(1)
        window.click(S.MENU_CONNECT)
    else:
        window.pick(_A, ConnectionType[kind])
    await window.settled()
    assert conn.state is ConnectionState.ERROR
    other = {"TUNNELING_TCP": ConnectionType.ROUTING}.get(
        kind, ConnectionType.TUNNELING_TCP
    )
    conn.configure(_B, "224.0.23.99", False, connection_type=other)
    network.steps.clear()
    return {"usb": _USB_NAME, "ROUTING": _ROUTING}.get(kind, _A)


@pytest.mark.parametrize(
    ("kind", "named"),
    [
        ("TUNNELING", f"Interface {_A}  ({_A}), UDP tunneling"),
        ("TUNNELING_TCP", f"Interface {_A}  ({_A}), TCP tunneling"),
        ("ROUTING", f"Interface {_A}  ({_A}), Routing"),
        ("usb", f"{_USB_NAME} ({_DEVICE.serial_number})"),
        ("configured", f"Office ({_A}:3700 UDP)"),
        ("typed", f"{_A}:3700, UDP tunneling"),
    ],
)
async def test_retry_names_and_connects_what_failed(
    window: _Window, kind: str, named: str
) -> None:
    target = await _fail(window, kind)
    failed = window.network.links[-1].config
    window.click(f"Retry: {named}")
    await window.settled()
    link = window.network.links[-1]
    assert window.network.starting == [target, target]
    assert window.network.open == [target]
    assert window.conn.state is ConnectionState.CONNECTED
    assert window.conn.is_usb == (kind == "usb")
    if kind != "usb":
        assert session_module._config_key(link.config) == session_module._config_key(
            failed
        )
        assert link.config.route_back == (kind in ("configured", "typed"))
    # The next start takes it too.
    saved = editor_session(window.ctx.api)
    assert saved.connection_type == window.conn.connection_type
    assert saved.usb_target == window.conn.usb_target
    if target == _A:
        assert saved.controller_ip == window.conn.controller_ip


async def test_routing_without_a_router_is_tried_again(window: _Window) -> None:
    window.conn.configure(_B, "224.0.23.99", True)
    window.network.fail("224.0.23.99", CommunicationError("no network"))
    window.conn.connect()
    await window.settled()
    window.network.steps.clear()
    window.click("Retry: 224.0.23.99, Routing")
    await window.settled()
    assert window.network.open == ["224.0.23.99"]
    assert window.conn.is_routing


async def test_after_a_failure_connect_takes_the_address_typed(window: _Window) -> None:
    window.network.usb = [_DEVICE]
    window.network.fail(_USB_NAME, CommunicationError("not plugged in"))
    window.conn._controller_ip = _B
    await window.open_menu()
    window.click(_USB)
    await window.settled()
    window.click(S.MENU_CONNECT)
    await window.settled()
    assert window.network.open == [_B]
    assert not window.conn.is_usb


async def test_nothing_is_tried_again_unless_a_connect_failed(window: _Window) -> None:
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    assert window.conn.retry_target is None
    await window.connect(_A)
    window.conn.retry()
    window.click(S.MENU_DISCONNECT)
    await window.settled()
    window.conn.retry()
    await asyncio.sleep(0.01)
    assert window.conn.retry_target is None
    assert window.network.starting == [_A]


@pytest.mark.parametrize(
    "now",
    [
        [],
        [ConfiguredConnection("Office", _B, 3700, "Udp")],
        [ConfiguredConnection("Office", _A, 3701, "Udp")],
    ],
    ids=["deleted", "another address", "another port"],
)
async def test_retry_says_when_the_configured_connection_is_gone(
    window: _Window, now: list[ConfiguredConnection]
) -> None:
    await _fail(window, "configured")
    window.conn.set_configured_connections(now)
    assert M.RETRY_CONFIGURED_GONE in window.draw()
    window.retry()  # clicked in the frame it was deleted in
    async with Client(build_server(window.ctx)) as client:
        status = await _data(client, "connection_status")
        assert status["retry"] == {
            "target": f"Office ({_A}:3700 UDP)",
            "refused": M.RETRY_CONFIGURED_GONE,
            "unsecured_refused": False,
        }
        with pytest.raises(ToolError, match="was deleted or its address"):
            await client.call_tool("connection_retry", {})
    assert window.conn.state is ConnectionState.ERROR
    assert len(window.network.links) == 1
    assert window.network.open == []


@pytest.mark.parametrize(
    ("now", "named", "connection_type", "nat"),
    [
        (
            ConfiguredConnection("Office", _A, 3700, "Tcp"),
            f"Office ({_A}:3700 TCP)",
            ConnectionType.TUNNELING_TCP,
            False,
        ),
        (
            ConfiguredConnection("Attic", _A, 3700, "Udp"),
            f"Attic ({_A}:3700 UDP)",
            ConnectionType.TUNNELING,
            False,
        ),
        (
            ConfiguredConnection("Office", _A, 3700, "Auto", use_nat=True),
            f"Office ({_A}:3700), UDP tunneling",
            ConnectionType.TUNNELING,
            True,
        ),
    ],
    ids=["protocol", "name and NAT", "automatic"],
)
async def test_retry_uses_the_configured_connection_as_it_is_now(
    window: _Window,
    now: ConfiguredConnection,
    named: str,
    connection_type: ConnectionType,
    nat: bool,
) -> None:
    await _fail(window, "configured")
    # Another one to the same interface is not mistaken for it.
    window.conn.set_configured_connections(
        [ConfiguredConnection("First", _B, 3700, "Tcp"), now]
    )
    window.click(f"Retry: {named}")
    await window.settled()
    config = window.network.links[-1].config
    assert (config.gateway_ip, config.gateway_port) == (_A, 3700)
    assert config.connection_type is connection_type
    assert bool(config.route_back) == nat


async def test_a_retry_that_fails_can_be_tried_again_as_before(window: _Window) -> None:
    await _fail(window, "configured")
    window.network.fail(_A, _refused(OSError()))
    window.retry()
    await window.settled()
    assert window.conn.retry_target == f"Office ({_A}:3700 UDP)"
    window.conn.set_configured_connections([])
    assert window.conn.retry_refusal == M.RETRY_CONFIGURED_GONE


async def test_retry_keeps_to_its_own_of_two_connections_to_one_interface(
    window: _Window,
) -> None:
    await _fail(window, "configured")
    window.conn.set_configured_connections(
        [ConfiguredConnection("Other", _A, 3700, "Tcp"), _OFFICE]
    )
    assert window.conn.retry_target == f"Office ({_A}:3700 UDP)"
    window.retry()
    await window.settled()
    config = window.network.links[-1].config
    assert config.connection_type is ConnectionType.TUNNELING


async def test_an_address_set_since_makes_it_no_configured_connection(
    window: _Window,
) -> None:
    await _fail(window, "configured")
    window.conn._controller_ip = _A
    settings = {s.key: s for s in window.plugin.settings()}
    settings["gateway_ip"].set(_B)
    window.network.fail(_B, _refused(OSError()))
    window.conn._run_async(window.conn._restore_connection())
    await until(lambda: window.network.starting[-1] == _B)
    await window.settled()
    window.conn.set_configured_connections([])
    assert window.conn.retry_refusal is None
    assert window.conn.retry_target == f"{_B}, TCP tunneling"


async def test_retry_says_when_the_usb_interface_is_unplugged(window: _Window) -> None:
    await _fail(window, "usb")
    # Another one of the same kind is no replacement.
    other = replace(_DEVICE, serial_number="other", path=b"other")
    window.network.usb = [other]
    window.retry()
    await window.settled()
    assert window.conn.connect_error == M.RETRY_USB_GONE
    assert M.RETRY_USB_GONE in window.draw()
    assert M.RETRY_USB_GONE in window.logged("error")
    assert len(window.network.links) == 1
    # Plugged in again it connects.
    window.network.usb = [other, _DEVICE]
    window.retry()
    await window.settled()
    assert window.network.open == [_USB_NAME]


async def test_retry_connects_when_the_usb_interfaces_cannot_be_listed(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _fail(window, "usb")
    window.network.fail(_USB_NAME, CommunicationError("no access to USB"))

    async def search(on_error: Callable[[BaseException], None]) -> list[Any]:
        on_error(CommunicationError("no access"))
        return []

    monkeypatch.setattr(session_module, "search_usb_interfaces", search)
    window.retry()
    await window.settled()
    # The reason of the connect, not that the interface is gone.
    assert window.conn.connect_error == "no access to USB"


async def test_retry_canceled_while_it_looks_for_the_usb_interface(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _fail(window, "usb")
    gate, ended = asyncio.Event(), asyncio.Event()

    async def search(_on_error: Any) -> list[Any]:
        await gate.wait()
        ended.set()
        return [_DEVICE]

    monkeypatch.setattr(session_module, "search_usb_interfaces", search)
    window.retry()
    window.click(S.SELECT_CONNECTION_CANCEL)
    await window.settled()
    gate.set()
    await ended.wait()
    await asyncio.gather(*window.tasks)
    assert window.conn.state is ConnectionState.DISCONNECTED
    assert len(window.network.links) == 1


async def test_retry_uses_the_corrected_password(
    window: _Window, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _check_password(window)
    window.service.project_tunnels = _tunnels(_WRONG)
    await window.open_menu()
    await window.connect(_A)
    window.conn._controller_ip = _B
    window.service.project_tunnels = _tunnels(_PASSWORD)
    window.retry()
    await window.settled()
    assert window.network.open == [_A]
    config = window.network.links[-1].config
    assert config.connection_type is ConnectionType.TUNNELING_TCP_SECURE
    _assert_no_secret(window, caplog)


async def test_retry_knows_when_a_router_was_secured_meanwhile(window: _Window) -> None:
    await _fail(window, "ROUTING")
    secured = _gateway(_A)
    secured.routing_requires_secure = True
    window.network.gateways = [secured]
    await window.open_menu()
    window.conn.scan()
    await until(lambda: not window.conn.scanning)
    window.retry()
    await window.settled()
    # Not opened in the clear.
    assert window.conn.connect_error == M.CONNECT_SECURE_NO_CREDENTIALS
    assert len(window.network.links) == 1


async def _fail_with_the_projects_connection(window: _Window, tmp_path: Path) -> Any:
    """The connection of the open project is used and fails; it is not tried again by itself
    during the test."""
    project = window.ctx.api.project
    project.new(tmp_path / "own.xknx")
    window.conn.set_project_connection(ConfiguredConnection("Site", _A, 3700, "Tcp"))
    window.network.gateways = [_gateway(_B)]
    await window.open_menu()
    await window.connect(_B)
    window.network.fail(_A, _refused(OSError()))
    settings = {s.key: s for s in window.plugin.settings()}
    settings["use_project_bus_connection"].set(True)
    window.conn.tick()
    await until(lambda: window.network.starting == [_B, _A])
    await window.settled()
    assert window.conn.state is ConnectionState.ERROR
    window.network.steps.clear()
    return project


async def test_retry_with_the_projects_connection_keeps_it_the_projects(
    window: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 3600)
    project = await _fail_with_the_projects_connection(window, tmp_path)
    window.click(f"Retry: Site ({_A}:3700 TCP)")
    await window.settled()
    assert window.network.open == [_A]
    # The gateway set here is still the own one, and connected again without the project.
    assert app_settings.load_settings("connection")["controller_ip"] == _B
    project.close()
    window.conn.tick()
    await until(lambda: window.network.open == [_B])


@pytest.mark.parametrize("change", ["address", "automatic", "setting off", "closed"])
async def test_retry_says_when_the_projects_connection_is_gone(
    window: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 3600)
    project = await _fail_with_the_projects_connection(window, tmp_path)
    if change == "address":
        window.conn.set_project_connection(ConfiguredConnection("Site", _B, 3700))
    elif change == "automatic":
        window.conn.set_project_connection(None)
    elif change == "setting off":
        window.conn.set_use_project_bus(False)
    else:
        project.close()
    for _ in range(2):  # before and after the editor notices the change
        assert M.RETRY_PROJECT_GONE in window.draw()
        window.retry()
        window.conn.tick()
    assert window.conn.state is ConnectionState.ERROR
    assert window.network.starting == [_B, _A]


async def test_retry_of_the_own_connection_ends_the_projects(
    window: _Window, tmp_path: Path
) -> None:
    """The own gateway failed, then a project with another connection was opened."""
    project = window.ctx.api.project
    project.new(tmp_path / "own.xknx")
    window.conn.set_project_connection(ConfiguredConnection("Site", _B, 3700, "Tcp"))
    project.close()
    window.conn.tick()
    window.conn.set_use_project_bus(True)
    window.network.gateways = [_gateway(_A)]
    window.network.fail(_A, _refused(OSError()))
    await window.open_menu()
    await window.connect(_A)
    project.open(tmp_path / "own.xknx")
    window.conn.tick()
    assert window.conn.controller_ip == f"{_B}:3700"
    window.network.steps.clear()
    window.retry()
    await window.settled()
    assert window.network.open == [_A]
    # It is the user's choice now: a changed gateway address applies to it at once.
    settings = {s.key: s for s in window.plugin.settings()}
    settings["gateway_ip"].set(_B)
    await until(lambda: window.network.open == [_B])


async def test_retry_replaces_the_editors_own_attempts(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While a lost connection is opened again and again, Retry ends that: one connection."""
    monkeypatch.setattr(session_module, "_RECONNECT_GRACE_SECONDS", 0)
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    await window.connect(_A)
    window.network.fail(_A, _refused(OSError()))
    window.network.links[0].set_link(False)
    await until(lambda: len(window.network.links) >= 3)
    await until(lambda: window.conn.state is ConnectionState.ERROR)
    window.network.steps.clear()
    window.retry()
    await window.settled()
    await asyncio.sleep(0.05)
    assert window.network.open == [_A]
    assert window.conn.state is ConnectionState.CONNECTED


async def test_retry_over_mcp(window: _Window) -> None:
    await _fail(window, "usb")
    window.network.fail(_USB_NAME, CommunicationError("still broken"))
    async with Client(build_server(window.ctx)) as client:
        assert (await _data(client, "connection_status"))["retry"] == {
            "target": f"{_USB_NAME} ({_DEVICE.serial_number})",
            "refused": None,
            "unsecured_refused": False,
        }
        with pytest.raises(ToolError, match="still broken"):
            await client.call_tool("connection_retry", {})
        window.network.steps.clear()
        assert (await _data(client, "connection_retry"))["connected"]
        assert (await _data(client, "connection_status"))["retry"] is None
        with pytest.raises(ToolError, match="no connect has failed; state: connected"):
            await client.call_tool("connection_retry", {})
    assert window.network.open == [_USB_NAME]


# --- canceling and choosing again ------------------------------------------------------------


@pytest.mark.parametrize("at", ["scheduled", "description", "start", "apdu"])
async def test_a_canceled_connect_leaves_nothing_open(window: _Window, at: str) -> None:
    """Canceled at every point it waits, then another interface is chosen: that one is the only
    one open, also once the first would have answered."""
    network = window.network
    network.gateways = [_gateway(_A), _gateway(_B)]
    await window.open_menu()
    gates = [network.description_gate, network.hold(_A), network.apdu_gate]
    waits = {"description": 0, "start": 1, "apdu": 2}
    for index, gate in enumerate(gates):
        gate.clear()
        if at != "scheduled" and index < waits[at]:
            gate.set()
    window.pick(_A, ConnectionType.TUNNELING_TCP)
    if at == "start":
        await until(lambda: network.starting == [_A])
    elif at == "apdu":
        await until(lambda: network.open == [_A])
    elif at == "description":
        await asyncio.sleep(0.01)
    assert S.STATUS_CONNECTING in window.draw()
    window.click(S.SELECT_CONNECTION_CANCEL)
    await window.settled()
    assert window.conn.state is ConnectionState.DISCONNECTED
    assert network.open == []
    assert window.service.xknx is None
    network.description_gate.set()
    network.apdu_gate.set()
    await window.open_menu()
    window.pick(_B, ConnectionType.TUNNELING_TCP)
    gates[1].set()
    await window.settled()
    await asyncio.sleep(0.01)
    assert network.open == [_B]
    assert window.conn.state is ConnectionState.CONNECTED
    assert window.service.xknx is network.links[-1].xknx
    assert window.conn.connect_error is None
    # Canceling is no failure.
    assert window.logged("error") == ""


@pytest.mark.parametrize("at", ["description", "start"])
async def test_an_address_changed_while_it_connects_is_the_one_connected(
    window: _Window, at: str
) -> None:
    network = window.network
    network.gateways = [_gateway(_A), _gateway(_B)]
    await window.open_menu()
    gate = network.hold(_A)
    if at == "description":
        network.description_gate.clear()
    window.pick(_A, ConnectionType.TUNNELING_TCP)
    if at == "start":
        await until(lambda: network.starting == [_A])
    else:
        await asyncio.sleep(0.01)
    settings = {s.key: s for s in window.plugin.settings()}
    settings["gateway_ip"].set(_B)
    network.description_gate.set()
    await until(lambda: network.open == [_B])
    gate.set()
    await window.settled()
    await asyncio.sleep(0.01)
    assert network.open == [_B]
    assert window.conn.state is ConnectionState.CONNECTED
    assert window.service.xknx is network.links[-1].xknx
    assert window.logged("error") == ""


async def test_an_operation_asks_again_when_its_connect_is_canceled(
    window: _Window,
) -> None:
    window.network.hold(_A)
    window.conn._controller_ip = _B
    pending = window.conn.open_for_operation()
    window.conn.connect_for_operation("Office", _A, None)
    await until(lambda: window.network.starting == [_A])
    window.conn.disconnect()
    await until(lambda: window.conn.select_failures != [])
    await window.settled()
    assert not pending.done()
    assert window.conn.select_open
    # The connection the user chose is back in the field.
    assert window.conn.controller_ip == _B
    assert window.network.open == []


# --- operations while a connection is opened, lost or closed ---------------------------------


class _Operation:
    """An online operation that starts once it has a connection and ends when the test says so."""

    def __init__(self, window: _Window) -> None:
        self.window = window
        self.xknx: XKNX | None = None
        self.work: Future[None] = Future()
        result = window.service.connect_for_operation("program_device", self._start)
        assert result is not None
        self.result: Future[Any] = result

    def _start(self) -> Future[None]:
        self.xknx = self.window.service.xknx
        return self.work

    @property
    def started(self) -> bool:
        return self.xknx is not None

    async def end(self) -> None:
        self.work.set_result(None)
        await self.window.frames()


def _assert_only(window: _Window, target: str | None) -> None:
    """Only ``target`` is open and the editor knows it; there never were two."""
    network = window.network
    assert network.open == ([target] if target is not None else [])
    assert network.most_open <= 1
    if target is None:
        assert window.service.xknx is None
        assert window.conn.state is ConnectionState.DISCONNECTED
    else:
        assert window.service.xknx is network.links[-1].xknx
        assert window.conn.interface is network.links[-1]
        assert window.conn.state is ConnectionState.CONNECTED
    # Nothing waits for a connection any more.
    assert window.conn._operation_users == 0
    assert window.conn._operation_pending is None
    assert not window.conn.select_open


def _project_with_connection(window: _Window, tmp_path: Path, ip: str) -> None:
    window.ctx.api.project.new(tmp_path / "site.xknx")
    window.conn.set_project_connection(ConfiguredConnection("Site", ip, 3671, "Tcp"))


async def _lose(window: _Window, monkeypatch: pytest.MonkeyPatch) -> None:
    """Connected to A, which goes away: the editor tries it again and again."""
    monkeypatch.setattr(session_module, "_RECONNECT_GRACE_SECONDS", 0)
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    await window.open_menu()
    await window.connect(_A)
    window.network.fail(_A, _refused(OSError()))
    lost = window.network.links[-1]
    lost.set_link(False)
    await until(lambda: len(window.network.links) >= 3)


@pytest.mark.parametrize("clicked", [False, True], ids=["waits", "clicks at once"])
async def test_a_lost_connection_that_is_back_serves_the_operation_that_waits(
    window: _Window, monkeypatch: pytest.MonkeyPatch, clicked: bool
) -> None:
    await _lose(window, monkeypatch)
    operation = _Operation(window)
    # Asked at once: the interface may never come back.
    assert window.conn.select_open
    window.frame()
    assert window.plugin._select_shown
    window.network.steps.clear()
    await window.settled()
    await until(lambda: window.conn.state is ConnectionState.CONNECTED)
    if clicked:
        # Connect in the dialog, in the frame before it closes.
        window.conn.connect_for_operation(_B, _B, None)
    await window.frames()
    assert operation.started and not window.plugin._select_shown
    assert not window.conn.opened_for_operations
    await operation.end()
    # It is the user's connection and stays open.
    _assert_only(window, _A)
    assert window.conn.controller_ip == _A
    window.conn.disconnect()
    await window.settled()
    _assert_only(window, None)


@pytest.mark.parametrize("attempt", ["running", "failed"])
async def test_connecting_for_an_operation_ends_the_attempts_to_a_lost_interface(
    window: _Window, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, attempt: str
) -> None:
    _project_with_connection(window, tmp_path, _B)
    await _lose(window, monkeypatch)
    if attempt == "running":
        gate = window.network.hold(_A)
        tried = len(window.network.starting)
        await until(lambda: len(window.network.starting) > tried)
        # Its own interface answers only once the other one is open.
    else:
        gate = asyncio.Event()
        await until(lambda: window.conn.state is ConnectionState.ERROR)
    operation = _Operation(window)
    assert not window.conn.select_open
    await window.frames_until(lambda: operation.started)
    gate.set()
    await window.frames()
    assert window.network.open == [_B]
    assert window.conn.opened_for_operations
    await operation.end()
    _assert_only(window, None)
    assert window.conn.controller_ip == _A


async def _first_connection(window: _Window, tmp_path: Path, chosen_by: str) -> None:
    """Begin to connect to A, for the first time, while the project's backbone has B, or A
    itself is the project's."""
    project = chosen_by == "project"
    _project_with_connection(window, tmp_path, _A if project else _B)
    window.network.gateways = [_gateway(_A)]
    if project:
        window.conn._controller_ip = _B
        window.conn.connect(connection_type=ConnectionType.TUNNELING_TCP)
        await window.settled()
        window.conn.set_use_project_bus(True)
        window.conn.tick()
    elif chosen_by == "user":
        await window.open_menu()
        window.pick(_A, ConnectionType.TUNNELING_TCP)
    else:
        window.conn._connect_at_startup = True
        window.conn.autostart()
    await until(lambda: window.network.starting[-1:] == [_A])
    assert window.conn.state is ConnectionState.CONNECTING


@pytest.mark.parametrize("chosen_by", ["user", "startup", "project"])
async def test_an_operation_takes_the_connection_that_is_being_opened(
    window: _Window, tmp_path: Path, chosen_by: str
) -> None:
    gate = window.network.hold(_A)
    await _first_connection(window, tmp_path, chosen_by)
    tried = len(window.network.starting)
    first, second = _Operation(window), _Operation(window)
    await window.frames()
    assert not first.started and not window.conn.select_open
    gate.set()
    await window.frames_until(lambda: first.started and second.started)
    assert len(window.network.starting) == tried
    assert not window.conn.opened_for_operations
    await first.end()
    await second.end()
    _assert_only(window, _A)
    assert window.conn.controller_ip.split(":")[0] == _A


@pytest.mark.parametrize("ends", ["fails", "is canceled"])
@pytest.mark.parametrize("backbone", [True, False])
async def test_an_operation_goes_on_without_the_connection_that_did_not_open(
    window: _Window, tmp_path: Path, ends: str, backbone: bool
) -> None:
    gate = window.network.hold(_A)
    await _first_connection(window, tmp_path, "user")
    if not backbone:
        window.conn.set_project_connection(None)
    operation = _Operation(window)
    if ends == "fails":
        window.network.steps[_A].append(_failing)
        gate.set()
    else:
        window.conn.disconnect()
    if not backbone:
        await window.frames_until(lambda: window.conn.select_open)
        window.conn.connect_for_operation(_B, _B, None)
    await window.frames_until(lambda: operation.started)
    assert window.network.open == [_B]
    await operation.end()
    _assert_only(window, None)
    assert window.conn.controller_ip == _A


async def _failing(_link: _Link) -> None:
    raise _refused(OSError())


async def test_without_the_password_the_operation_asks_until_it_is_there(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    _check_password(window)
    window.network.description_gate.clear()
    await window.open_menu()
    window.pick(_A, ConnectionType.TUNNELING_TCP)
    operation = _Operation(window)
    window.frame()
    assert not window.conn.select_open
    window.network.description_gate.set()
    await window.frames_until(lambda: window.conn.select_open)
    window.service.keyring = _keyring("1.1.10")
    await window.frames_until(lambda: operation.started)
    await operation.end()
    _assert_only(window, _A)


async def test_the_dialog_says_where_to_connect_without_knx_ip_secure(
    window: _Window, tmp_path: Path
) -> None:
    window.service.project_tunnels = _tunnels(_PASSWORD)
    window.network.gateways = [_gateway(_A, secure=True)]
    await window.open_menu()
    await window.connect(_A)
    window.conn.disconnect()
    await window.settled()
    window.network.gateways = [_gateway(_A)]
    _project_with_connection(window, tmp_path, _A)
    operation = _Operation(window)
    await window.frames_until(lambda: window.conn.select_open)
    window.shown.clear()
    await window.frames()
    hint = S.SELECT_CONNECTION_UNSECURED.format(action=S.MENU_CONNECT_UNSECURED)
    assert hint in window.shown
    assert len(window.network.links) == 1
    window.conn.cancel_select_connection()
    assert operation.result.cancelled()

    # Not for a connection that failed for another reason.
    window.conn.set_project_connection(ConfiguredConnection("Site", _B, 3671, "Tcp"))
    window.network.fail(_B, _refused(OSError()))
    operation = _Operation(window)
    await window.frames_until(lambda: window.conn.select_open)
    window.shown.clear()
    await window.frames()
    assert S.SELECT_CONNECTION_INSTEAD in window.shown and hint not in window.shown
    window.conn.cancel_select_connection()


async def test_nobody_is_asked_for_an_operation_canceled_while_it_waited(
    window: _Window, tmp_path: Path
) -> None:
    gate = window.network.hold(_A)
    await _first_connection(window, tmp_path, "user")
    operation = _Operation(window)
    window.service.cancel_operation(operation.result)
    window.network.steps[_A].append(_failing)
    gate.set()
    await window.settled()
    window.conn.tick()
    assert not window.conn.select_open
    assert window.conn._operation_pending is None
    assert window.conn.state is ConnectionState.ERROR
    assert window.network.starting == [_A]


async def test_an_address_changed_while_an_operation_waits_is_the_one_connected(
    window: _Window, tmp_path: Path
) -> None:
    window.network.hold(_A)
    await _first_connection(window, tmp_path, "user")
    window.conn.set_project_connection(None)
    operation = _Operation(window)
    settings = {s.key: s for s in window.plugin.settings()}
    settings["gateway_ip"].set(_B)
    await window.frames_until(lambda: operation.started)
    await operation.end()
    _assert_only(window, _B)


@pytest.mark.parametrize("backbone", [True, False])
async def test_an_operation_waits_until_the_previous_connection_has_closed(
    window: _Window, tmp_path: Path, backbone: bool
) -> None:
    if backbone:
        _project_with_connection(window, tmp_path, _B)
    window.conn._controller_ip = _A
    first = _Operation(window)
    if not backbone:
        window.conn.connect_for_operation(_B, _B, None)
    await window.frames_until(lambda: first.started)
    window.network.stop_gate.clear()
    await first.end()
    assert window.conn.state is ConnectionState.DISCONNECTING
    # The service opens one for it too, instead of running it on the one that closes.
    assert window.conn.opened_for_operations
    second = _Operation(window)
    await window.frames()
    assert not second.started and not window.conn.select_open
    assert window.network.open == [_B]
    window.network.stop_gate.set()
    if not backbone:
        await window.frames_until(lambda: window.conn.select_open)
        window.conn.connect_for_operation(_B, _B, None)
    await window.frames_until(lambda: second.started)
    await window.frames()
    assert second.xknx is window.service.xknx is not first.xknx
    assert window.conn.opened_for_operations
    await second.end()
    _assert_only(window, None)
    assert window.conn.controller_ip == _A
    assert not window.conn.opened_for_operations


async def test_the_dialog_connects_only_once_the_canceled_connection_has_closed(
    window: _Window,
) -> None:
    network = window.network
    network.apdu_gate.clear()
    window.conn._controller_ip = _B
    operation = _Operation(window)
    window.conn.connect_for_operation(_A, _A, None)
    await until(lambda: network.open == [_A])
    network.stop_gate.clear()
    window.conn.disconnect()
    await window.frames()
    window.conn.connect_for_operation(_B, _B, None)
    await window.frames()
    network.stop_gate.set()
    network.apdu_gate.set()
    await window.frames()
    assert window.conn.select_open and network.open == []
    window.conn.connect_for_operation(_B, _B, None)
    await window.frames_until(lambda: operation.started)
    await operation.end()
    _assert_only(window, None)


@pytest.mark.parametrize("blinking", [False, True])
async def test_a_connection_still_closing_twice_takes_no_new_one_with_it(
    window: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blinking: bool
) -> None:
    """Disconnect while the editor closes a lost connection to open it anew, at once or after it
    stopped a lamp that blinks."""
    stopped = asyncio.Event()
    if blinking:
        monkeypatch.setattr(window.conn, "_stopping_identification", stopped.wait)
    monkeypatch.setattr(session_module, "_RECONNECT_GRACE_SECONDS", 0)
    _project_with_connection(window, tmp_path, _B)
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    await window.connect(_A)
    window.network.stop_gate.clear()
    (link,) = window.network.links
    link.set_link(False)
    await until(lambda: link.stopping)
    window.conn.disconnect()
    operation = _Operation(window)
    await window.frames()
    window.network.thread_gate.clear()
    window.network.stop_gate.set()
    await window.frames()
    window.network.thread_gate.set()
    await window.frames()
    stopped.set()
    await window.frames_until(lambda: operation.started)
    await window.frames()
    assert window.network.open == [_B]
    assert window.service.xknx is operation.xknx
    await operation.end()
    _assert_only(window, None)


async def test_a_selection_canceled_while_it_connects_leaves_the_next_operation_one(
    window: _Window,
) -> None:
    gate = window.network.hold(_A)
    first = _Operation(window)
    window.conn.connect_for_operation(_A, _A, None)
    await until(lambda: window.network.starting == [_A])
    window.conn.cancel_select_connection()
    assert first.result.cancelled()
    second = _Operation(window)
    await window.frames()
    assert not window.conn.select_open
    gate.set()
    await window.frames_until(lambda: second.started)
    assert window.network.starting == [_A]
    await second.end()
    _assert_only(window, None)


async def test_when_the_connection_of_a_canceled_selection_fails_the_next_operation_has_its_own(
    window: _Window, tmp_path: Path
) -> None:
    gate = window.network.hold(_A)
    window.network.steps[_A].append(_failing)
    _Operation(window)
    window.conn.connect_for_operation(_A, _A, None)
    await until(lambda: window.network.starting == [_A])
    window.conn.cancel_select_connection()
    _project_with_connection(window, tmp_path, _B)
    operation = _Operation(window)
    gate.set()
    await until(lambda: window.conn._operation_restore is None)
    # The project has a connection for it: the user is not asked.
    assert not window.conn.select_open
    await window.frames_until(lambda: operation.started)
    assert window.network.open == [_B]
    await operation.end()
    _assert_only(window, None)


async def test_an_operation_waits_for_the_project_another_thread_holds(
    window: _Window, tmp_path: Path
) -> None:
    """It would seem to have no Bus Connection during e.g. an export."""
    gate = window.network.hold(_A)
    window.network.steps[_A].append(_failing)
    await _first_connection(window, tmp_path, "user")
    operation = _Operation(window)
    held, release = threading.Event(), threading.Event()

    def export() -> None:
        with window.ctx.api.project.io_lock:
            held.set()
            release.wait(60)

    exporting = threading.Thread(target=export)
    exporting.start()
    try:
        assert held.wait(60)
        gate.set()
        await window.settled()
        await window.frames()
        assert not window.conn.select_open and not operation.started
    finally:
        release.set()
        exporting.join()
    await window.frames_until(lambda: operation.started)
    assert window.network.open == [_B]
    await operation.end()
    _assert_only(window, None)


async def test_a_changed_type_is_connected_although_the_interface_confirms_no_disconnect(
    window: _Window,
) -> None:
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    await window.connect(_A)
    window.network.stop_error = CommunicationError("no answer")
    window.conn.switch_connection_type(ConnectionType.TUNNELING)
    operation = _Operation(window)
    await window.frames_until(lambda: operation.started)
    window.network.stop_error = None
    await operation.end()
    _assert_only(window, _A)
    assert window.network.links[-1].config.connection_type is ConnectionType.TUNNELING


@pytest.mark.parametrize("returns", [True, False])
async def test_an_operation_starts_while_the_connection_of_another_is_lost(
    window: _Window, monkeypatch: pytest.MonkeyPatch, returns: bool
) -> None:
    monkeypatch.setattr(session_module, "_RECONNECT_GRACE_SECONDS", 0)
    window.conn._controller_ip = "192.0.2.30"
    first = _Operation(window)
    window.conn.connect_for_operation(_A, _A, None)
    await window.frames_until(lambda: first.started)
    window.network.fail(_A, _refused(OSError()))
    window.network.links[0].set_link(False)
    await until(lambda: len(window.network.links) >= 3)
    await until(lambda: window.conn.state is ConnectionState.ERROR)
    second = _Operation(window)
    assert window.conn.select_open
    if returns:
        window.network.steps.clear()
    else:
        window.conn.connect_for_operation(_B, _B, None)
    await window.frames_until(lambda: second.started)
    await first.end()
    assert window.network.open == [_A if returns else _B]
    await second.end()
    _assert_only(window, None)
    assert window.conn.controller_ip == "192.0.2.30"


@pytest.fixture
def bus_monitor(monkeypatch: pytest.MonkeyPatch) -> None:
    class Monitor:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        async def connect(self) -> None:
            pass

        async def disconnect(self) -> None:
            pass

    monkeypatch.setattr(session_module, "BusmonitorConnection", Monitor)
    monkeypatch.setattr(session_module, "UsbBusmonitorConnection", Monitor)


@pytest.mark.usefixtures("bus_monitor")
async def test_the_dialog_opens_no_connection_beside_the_bus_monitor(
    window: _Window, tmp_path: Path
) -> None:
    window.network.hold(_A)
    await _first_connection(window, tmp_path, "user")
    operation = _Operation(window)
    window.service.start_busmonitor()
    # Not through the backbone's connection either.
    await window.frames_until(lambda: window.conn.select_open)
    await until(lambda: window.conn._busmonitor is not None)
    window.conn.connect_for_operation(_B, _B, None)
    await window.frames()
    assert window.network.open == [] and not operation.started
    # Afterwards the connection there was before returns, for the operation too.
    window.network.steps.clear()
    window.service.stop_busmonitor()
    await window.frames_until(lambda: operation.started)
    await operation.end()
    _assert_only(window, _A)


@pytest.mark.usefixtures("bus_monitor")
async def test_the_bus_monitor_does_not_replace_a_secured_connection(
    window: _Window,
) -> None:
    window.service.project_tunnels = _tunnels(_PASSWORD)
    window.network.gateways = [_gateway(_A, secure=True), _gateway(_B)]
    await window.open_menu()
    await window.connect(_A)
    window.service.start_busmonitor()
    await window.frames()
    assert window.service.busmonitor_error == "secured"
    assert not window.service.busmonitor_active
    assert window.conn.secured and window.network.open == [_A]
    assert len(window.network.links) == 1
    # Nor does it open one while nothing is connected.
    window.conn.disconnect()
    await window.settled()
    window.service.start_busmonitor()
    assert not window.service.busmonitor_active
    # On another interface it starts.
    await window.connect(_B)
    window.service.start_busmonitor()
    await until(lambda: window.conn._busmonitor is not None)


@pytest.mark.usefixtures("bus_monitor")
async def test_the_bus_monitor_replaces_a_connect_that_just_began(
    window: _Window,
) -> None:
    window.conn._controller_ip = _A
    window.conn.connect()
    window.service.start_busmonitor()
    await until(lambda: window.conn._busmonitor is not None)
    await window.frames()
    assert window.network.open == []


@pytest.mark.usefixtures("bus_monitor")
async def test_after_the_bus_monitor_an_operation_does_not_wait_for_the_attempt_it_ended(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _fail(window, "usb")
    searched = asyncio.Event()

    async def slow(_on_error: Any = None) -> list[Any]:
        await searched.wait()
        return []

    monkeypatch.setattr(session_module, "search_usb_interfaces", slow)
    window.conn.retry()
    await asyncio.sleep(0)
    window.service.start_busmonitor()
    await until(lambda: window.conn._busmonitor is not None)
    searched.set()
    window.service.stop_busmonitor()
    await window.frames()
    operation = _Operation(window)
    await window.frames_until(lambda: window.conn.select_open or operation.started)


async def test_a_connection_opened_over_mcp_serves_the_operation_that_waits(
    window: _Window,
) -> None:
    window.conn._controller_ip = _A
    operation = _Operation(window)
    assert window.conn.select_open
    async with Client(build_server(window.ctx)) as client:
        assert (await _data(client, "connection_connect"))["connected"]
    await window.frames_until(lambda: operation.started)
    await operation.end()
    _assert_only(window, _A)


# --- before the first telegram ---------------------------------------------------------------


async def test_the_saved_guards_are_in_place_when_the_start_connects(
    window: _Window,
) -> None:
    settings = {s.key: s for s in window.plugin.settings()}
    settings["connect_at_startup"].set(True)
    settings["block_bus_writes"].set(True)
    settings["protected_group_addresses"].set("7/ 1/2/3")
    settings["response_timeout"].set(9)
    window.conn.configure(_A, "", False, connection_type=ConnectionType.TUNNELING)
    # The next start begins without them.
    window.service.block_bus_writes = False
    set_protected([])
    set_bus_timeouts(type(bus_timeouts())())
    seen: list[Any] = []

    async def step(link: _Link) -> None:
        seen.append(
            (
                window.service.writes_blocked(),
                protected_patterns(),
                bus_timeouts().response,
                link.config.connection_type,
            )
        )

    window.network.steps[_A] = [step]
    window.conn = window.start()
    window.conn.autostart()
    await until(lambda: window.network.open == [_A])
    assert seen == [(True, ["1/2/3", "7/"], 9, ConnectionType.TUNNELING)]


# --- the project's connection at the start ---------------------------------------------------


class _Start:
    """A newly started editor that uses the project's Bus Connection, to ``_B``, while the
    interface set in the settings is ``_A``. The search for interfaces ends with ``searched``."""

    def __init__(
        self, window: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.window = window
        self.network = window.network
        self.project = window.ctx.api.project
        self._path = tmp_path / "site.xknx"
        self.project.new(self._path)
        window.conn.set_project_connection(
            ConfiguredConnection("Site", _B, 3700, "Tcp")
        )
        self.project.close()
        window.conn.set_use_project_bus(True)
        window.conn.set_connect_at_startup(True)
        self.network.gateways = [_gateway(_A)]
        self.searched = asyncio.Event()

        async def search(*args: Any) -> list[GatewayDescriptor]:
            found = await self.network.search(*args)
            await self.searched.wait()
            return found

        monkeypatch.setattr(controller, "search_gateways", search)
        self.restart()

    def restart(self) -> None:
        self.conn = self.window.conn = self.window.start()
        self.conn.tick()

    def open_project(self) -> None:
        self.project.open(self._path)
        self.conn.tick()

    async def begin(self) -> None:
        """Start the search and wait until it runs."""
        self.conn.autostart()
        self.conn.tick()
        await until(lambda: self.network.searches == 1)

    async def end_search(self) -> None:
        self.searched.set()
        await until(lambda: not self.conn.scanning)
        await self.window.settled()
        self.conn.tick()
        await asyncio.sleep(0.02)
        await self.window.settled()


@pytest.fixture
async def started(
    window: _Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> _Start:
    return _Start(window, tmp_path, monkeypatch)


@pytest.mark.parametrize("check_seconds", [0, 60])
async def test_the_projects_connection_replaces_a_start_that_waits_for_a_password(
    started: _Start, monkeypatch: pytest.MonkeyPatch, check_seconds: int
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", check_seconds)
    started.network.gateways = [_gateway(_A, secure=True), _gateway(_B)]
    await started.begin()
    await started.end_search()
    assert started.conn.state is ConnectionState.ERROR
    assert started.conn.connect_error == M.CONNECT_SECURE_NO_CREDENTIALS
    started.open_project()
    await until(lambda: started.network.open == [_B])
    await started.window.settled()
    started.conn.tick()
    assert started.conn.state is ConnectionState.CONNECTED
    assert started.network.starting == [_B]
    assert started.conn._secured_interfaces == {}


async def test_a_password_that_comes_between_two_attempts_opens_one_connection(
    started: _Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(session_module, "_CREDENTIALS_CHECK_SECONDS", 0)
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 0.2)
    started.network.gateways = [_gateway(_A, secure=True), _gateway(_B, secure=True)]
    await started.begin()
    await started.end_search()
    started.open_project()
    await until(
        lambda: (
            started.conn.state is ConnectionState.ERROR
            and started.conn.connection_target.startswith(_B)
        )
    )
    # The project's connection is tried again and again, the password comes in the pause.
    started.window.service.keyring = _keyring("1.1.10")
    started.conn.tick()
    await until(lambda: started.network.open == [_B])
    await asyncio.sleep(0.4)
    assert started.conn.state is ConnectionState.CONNECTED and started.conn.secured
    assert started.network.starting == [_B]


@pytest.mark.parametrize("found", [True, False], ids=["found", "nothing found"])
@pytest.mark.parametrize("opened", ["before", "during", "after"])
async def test_the_start_connects_through_the_projects_connection(
    started: _Start, opened: str, found: bool
) -> None:
    if not found:
        started.network.gateways = []
    if opened == "before":
        started.open_project()
    await started.begin()
    if opened == "during":
        started.open_project()
    if opened != "after":
        # At once, without another interface before it.
        await until(lambda: started.network.open == [_B])
        assert started.network.starting == [_B]
    await started.end_search()
    if opened == "after":
        assert started.network.open == ([_A] if found else [])
        started.open_project()
        await until(lambda: started.network.open == [_B])
    await started.window.settled()
    assert started.network.open == [_B]
    assert started.conn.state is ConnectionState.CONNECTED
    config = started.network.links[-1].config
    assert (config.gateway_ip, config.gateway_port) == (_B, 3700)
    # The search went on for the list of interfaces.
    assert len(started.conn.gateways) == int(found)
    # The project's connection does not become the one set here.
    saved = app_settings.load_settings("connection")
    assert _B not in str(saved.get("controller_ip"))
    assert saved.get("preferred_gateway_ip") != _B


async def test_the_project_takes_over_after_the_address_tried_failed(
    started: _Start,
) -> None:
    """Nothing found and the interface used last does not answer: the start searches once more
    later, and until then the project's connection is taken."""
    started.network.gateways = []
    started.network.fail(_A, _refused(OSError()))
    started.conn._last_interface = _A
    await started.begin()
    await started.end_search()
    assert started.conn.state is ConnectionState.ERROR
    started.open_project()
    await until(lambda: started.network.open == [_B])


async def test_once_the_start_has_given_up_the_project_connects_nothing(
    started: _Start, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(controller, "_AUTOSTART_RETRY_SECONDS", 0)
    started.network.gateways = []
    await started.begin()
    started.searched.set()
    await until(lambda: started.network.searches == 2 and not started.conn.scanning)
    started.open_project()
    await asyncio.sleep(0.02)
    assert started.conn.state is ConnectionState.DISCONNECTED
    assert started.network.starting == []


async def test_a_missing_usb_interface_does_not_keep_the_project_from_connecting(
    started: _Start,
) -> None:
    started.conn._usb_target = UsbTarget.of(_DEVICE)
    await started.begin()
    started.open_project()
    await until(lambda: started.network.open == [_B])
    await started.end_search()
    assert started.network.starting == [_B]


@pytest.mark.parametrize("why", ["setting", "--no-connect", "question"])
async def test_the_project_connects_nothing_when_the_start_does_not(
    started: _Start, why: str
) -> None:
    if why == "setting":
        started.conn.set_connect_at_startup(False)
    elif why == "question":
        started.conn._connect_at_startup = None
    else:
        started.conn.skip_startup_connect = True
    started.conn.autostart()
    # Also not while the user only looks for interfaces.
    started.conn.scan()
    started.conn.tick()
    started.open_project()
    await started.end_search()
    assert started.conn.state is ConnectionState.DISCONNECTED
    assert started.network.starting == []
    if why == "question":
        started.conn.answer_startup_question(True)
        started.conn.tick()
        await until(lambda: started.network.open == [_B])
        assert started.network.starting == [_B]


async def test_yes_during_a_search_connects_through_the_project(
    started: _Start,
) -> None:
    started.conn._connect_at_startup = None
    started.conn.autostart()
    started.conn.scan()
    await until(lambda: started.network.searches == 1)
    started.conn.answer_startup_question(True)
    started.open_project()
    await until(lambda: started.network.open == [_B])
    await started.end_search()
    assert started.network.starting == [_B]


async def test_turned_off_during_the_search_the_project_connects_nothing(
    started: _Start,
) -> None:
    await started.begin()
    started.conn.set_connect_at_startup(False)
    started.open_project()
    await started.end_search()
    assert started.network.starting == []


@pytest.mark.parametrize("opened", ["before the choice", "after the choice"])
async def test_the_users_choice_during_the_search_wins(
    started: _Start, opened: str
) -> None:
    other = "192.0.2.30"
    await started.begin()
    if opened == "before the choice":
        started.open_project()
        await until(lambda: started.network.open == [_B])
        started.conn.disconnect()
        await started.window.settled()
    started.conn.connect_to_configured(ConfiguredConnection("Own", other, 3671, "Tcp"))
    await started.window.settled()
    if opened == "after the choice":
        started.open_project()
    await started.end_search()
    assert started.network.open == [other]
    # It stays also when the project is edited.
    started.conn._project_bus_seen = (-2, -2)
    started.conn.tick()
    await asyncio.sleep(0.02)
    assert started.network.open == [other]
    # A project opened later is followed again.
    started.project.close()
    started.conn.tick()
    started.open_project()
    await until(lambda: started.network.open == [_B])


async def test_a_disconnect_during_the_search_stays(started: _Start) -> None:
    await started.begin()
    started.conn.connect_to_configured(ConfiguredConnection("Own", _A, 3671, "Tcp"))
    await started.window.settled()
    started.conn.disconnect()
    await started.window.settled()
    started.open_project()
    await started.end_search()
    assert started.conn.state is ConnectionState.DISCONNECTED
    assert started.network.starting == [_A]


async def test_after_a_disconnect_the_project_does_not_connect_again(
    started: _Start,
) -> None:
    await started.begin()
    started.open_project()
    await until(lambda: started.network.open == [_B])
    await started.window.settled()
    started.conn.disconnect()
    await started.window.settled()
    started.conn._project_bus_seen = None
    started.conn.tick()
    await started.end_search()
    assert started.conn.state is ConnectionState.DISCONNECTED
    assert started.network.starting == [_B]


# --- the interface used last at the start ----------------------------------------------------

_UDP, _TCP = ConnectionType.TUNNELING, ConnectionType.TUNNELING_TCP


def _at_port(ip: str, port: int) -> GatewayDescriptor:
    gateway = _gateway(ip)
    gateway.port = port
    return gateway


async def _next_start(window: _Window) -> Any:
    """End the editor and start it anew with what it saved; the configuration of the interface
    the start connects to."""
    await window.close()
    window.conn = window.start()
    window.conn._connect_at_startup = True
    before = len(window.network.links)
    window.conn.autostart()
    await until(lambda: len(window.network.links) > before)
    await window.settled()
    assert window.conn.state is ConnectionState.CONNECTED
    return window.network.links[-1].config


def _where(config: Any) -> tuple[str, int, ConnectionType]:
    return config.gateway_ip, config.gateway_port, config.connection_type


async def _use(window: _Window, how: str, connection_type: ConnectionType) -> None:
    """Connect to ``_B`` at port 3700 as the user can, after ``_A`` was clicked before."""
    await window.open_menu()
    await window.connect(_A)
    window.click(S.MENU_DISCONNECT)
    await window.settled()
    await window.open_menu()
    if how == "clicked":
        window.pick(_B, connection_type)
    elif how == "typed":
        window.conn.target_ip = f"{_B}:3700"
        window.radios.add("##manual_tcp" if connection_type is _TCP else "##manual_udp")
        window.draw(1)
        window.click(S.MENU_CONNECT)
    elif how == "configured":
        protocol = "Tcp" if connection_type is _TCP else "Udp"
        window.conn.connect_to_configured(
            ConfiguredConnection("Own", _B, 3700, protocol)
        )
    else:  # the settings, with the connection to _A open
        await window.connect(_A)
        window.conn.set_connection_type_name(
            "tunneling_tcp" if connection_type is _TCP else "tunneling"
        )
        window.conn.set_controller_ip(f"{_B}:3700")
        await until(lambda: window.network.open == [_B])
    await window.settled()
    assert window.network.open == [_B]


@pytest.mark.parametrize("connection_type", [_UDP, _TCP], ids=["udp", "tcp"])
@pytest.mark.parametrize("how", ["clicked", "typed", "configured", "settings"])
async def test_the_start_takes_the_interface_used_last(
    window: _Window, how: str, connection_type: ConnectionType
) -> None:
    window.network.gateways = [_gateway(_A), _at_port(_B, 3700)]
    await _use(window, how, connection_type)
    assert _where(await _next_start(window)) == (_B, 3700, connection_type)
    # And the start after that one too.
    assert _where(await _next_start(window)) == (_B, 3700, connection_type)


async def test_the_start_takes_the_server_used_last_of_two_at_one_address(
    window: _Window,
) -> None:
    window.network.gateways = [_gateway(_B), _at_port(_B, 3700)]
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, 3700, "Tcp"))
    await window.settled()
    assert _where(await _next_start(window)) == (_B, 3700, _TCP)


async def test_the_start_keeps_the_port_when_the_search_tells_another(
    window: _Window,
) -> None:
    """The address is reached through another port than the interface names itself."""
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, 3700, "Udp"))
    await window.settled()
    assert _where(await _next_start(window)) == (_B, 3700, _UDP)


@pytest.mark.parametrize("known", [True, False])
async def test_the_start_finds_an_interface_used_by_its_host_name(
    window: _Window, monkeypatch: pytest.MonkeyPatch, known: bool
) -> None:
    async def addresses(host: str) -> list[str]:
        assert host == "knx.example"
        return [_B] if known else []

    monkeypatch.setattr(controller, "host_addresses", addresses)
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    window.conn.connect_to_configured(
        ConfiguredConnection("Own", "knx.example", 3671, "Tcp")
    )
    await window.settled()
    config = await _next_start(window)
    assert config.gateway_ip == ("knx.example" if known else _A)
    saved = app_settings.load_settings("connection")
    assert saved["controller_ip"] == "knx.example"


async def test_a_choice_while_the_host_name_is_looked_up_wins(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked, answer = asyncio.Event(), asyncio.Event()

    async def addresses(_host: str) -> list[str]:
        asked.set()
        await answer.wait()
        return [_B]

    monkeypatch.setattr(controller, "host_addresses", addresses)
    window.network.gateways = [_gateway(_B)]
    window.conn._last_interface = "knx.example"
    window.conn._connect_at_startup = True
    window.conn.autostart()
    await asked.wait()
    window.conn.connect_to_configured(ConfiguredConnection("Own", _A, 3671, "Tcp"))
    answer.set()
    await until(lambda: not window.conn.scanning)
    await window.settled()
    assert window.network.starting == [_A]


@pytest.mark.parametrize(
    ("chosen", "offers"), [(_UDP, "tcp"), (_TCP, "udp")], ids=["udp", "tcp"]
)
@pytest.mark.parametrize("port", [3671, 3700], ids=["port found", "other port"])
async def test_the_start_takes_another_type_when_the_one_chosen_is_not_offered(
    window: _Window, chosen: ConnectionType, offers: str, port: int
) -> None:
    window.network.gateways = [_gateway(_B)]
    protocol = "Tcp" if chosen is _TCP else "Udp"
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, port, protocol))
    await window.settled()
    gateway = _gateway(_B)
    gateway.supports_tunnelling = offers == "udp"
    gateway.supports_tunnelling_tcp = offers == "tcp"
    window.network.gateways = [gateway]
    other = _UDP if chosen is _TCP else _TCP
    assert _where(await _next_start(window)) == (_B, port, other)


async def test_an_interface_the_start_chose_does_not_replace_the_users(
    window: _Window,
) -> None:
    window.network.gateways = [_gateway(_A), _at_port(_B, 3700)]
    await _use(window, "configured", _UDP)
    # Away for one start: the first one found is taken, and the editor saves other settings.
    window.network.gateways = [_gateway(_A)]
    assert _where(await _next_start(window)) == (_A, 3671, _TCP)
    window.conn.set_use_serial_number(False)
    saved = app_settings.load_settings("connection")
    assert saved["controller_ip"] == f"{_B}:3700"
    assert saved["connection_type"] == _UDP.value
    window.network.gateways = [_gateway(_A), _at_port(_B, 3700)]
    assert _where(await _next_start(window)) == (_B, 3700, _UDP)


async def test_trying_the_starts_choice_again_does_not_replace_the_users(
    window: _Window,
) -> None:
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    await window.open_menu()
    await window.connect(_B)
    window.network.gateways = [_gateway(_A)]
    await _next_start(window)
    window.conn.disconnect()
    await window.settled()
    window.network.fail(_A, _refused(OSError()))
    window.conn._run_async(window.conn._connect_async())
    await until(lambda: window.conn.state is ConnectionState.ERROR)
    window.network.steps.clear()
    window.retry()
    await window.settled()
    assert window.network.open == [_A]
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    assert _where(await _next_start(window))[0] == _B


@pytest.mark.parametrize("how", ["connect", "address", "configure"])
async def test_what_the_user_chooses_after_the_starts_choice_is_kept(
    window: _Window, how: str
) -> None:
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, 3671, "Tcp"))
    await window.settled()
    window.network.gateways = [_gateway(_A)]
    await _next_start(window)
    third = "192.0.2.30"
    if how == "connect":
        # The interface the start took, now chosen by the user.
        window.click(S.MENU_DISCONNECT)
        await window.settled()
        await window.open_menu()
        await window.connect(_A)
        chosen = _A
    else:
        chosen = third
        if how == "address":
            window.conn.set_controller_ip(third)
        else:
            window.conn.configure(third, "", False)
        await window.settled()
    window.network.gateways = [_gateway(_B), _gateway(_A), _gateway(third)]
    assert _where(await _next_start(window))[0] == chosen


async def test_the_type_chosen_on_the_starts_choice_is_kept(window: _Window) -> None:
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, 3671, "Tcp"))
    await window.settled()
    window.network.gateways = [_gateway(_A)]
    await _next_start(window)
    window.conn.switch_connection_type(_UDP)
    await window.settled()
    assert _where(window.network.links[-1].config) == (_A, 3671, _UDP)
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    assert _where(await _next_start(window)) == (_B, 3671, _UDP)


async def test_a_usb_interface_chosen_after_the_starts_choice_is_used_last(
    window: _Window,
) -> None:
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    window.network.usb = [_DEVICE]
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, 3671, "Tcp"))
    await window.settled()
    window.network.gateways = [_gateway(_A)]
    await _next_start(window)
    window.conn.disconnect()
    await window.settled()
    window.conn.set_connection_type_name("usb")
    saved = app_settings.load_settings("connection")
    assert saved["usb_interface"] is not None
    assert saved["controller_ip"] == _B
    await _next_start(window)
    assert window.network.open == [_USB_NAME]


async def test_the_projects_connection_after_the_starts_choice_keeps_the_users(
    started: _Start,
) -> None:
    """The start took ``_A``, the project then ``_B``: the interface chosen last stays."""
    chosen = "192.0.2.30"
    started.conn.connect_to_configured(ConfiguredConnection("Own", chosen, 3671, "Udp"))
    await started.window.settled()
    await started.window.close()
    started.restart()
    await started.begin()
    await started.end_search()
    assert started.network.open == [_A]
    started.open_project()
    await until(lambda: started.network.open == [_B])
    await started.window.settled()
    started.conn.save_settings()
    saved = app_settings.load_settings("connection")
    assert (saved["controller_ip"], saved["connection_type"]) == (chosen, _UDP.value)
    assert saved["last_interface"] == chosen


@pytest.mark.parametrize("how", ["used", "only tried", "settings of 0.18.0"])
async def test_the_start_takes_the_interface_clicked_last_when_the_last_used_is_gone(
    window: _Window, how: str
) -> None:
    elsewhere = "192.0.2.30"
    window.network.gateways = [_gateway(_B), _gateway(_A)]
    await window.open_menu()
    await window.connect(_A)
    window.click(S.MENU_DISCONNECT)
    await window.settled()
    if how == "only tried":
        window.network.fail(elsewhere, _refused(OSError()))
    window.conn.connect_to_configured(
        ConfiguredConnection("VPN", elsewhere, 3671, "Udp")
    )
    await window.settled()
    if how == "settings of 0.18.0":
        await window.close()
        path = app_settings.settings_file("connection")
        stored = json.loads(path.read_text(encoding="utf-8"))
        del stored["last_interface"]
        path.write_text(json.dumps(stored), encoding="utf-8")
    # Also at the start after that one: the start's choice changes neither of the two.
    for _ in range(2):
        assert _where(await _next_start(window))[0] == _A
    window.network.steps.clear()
    window.network.gateways.append(_gateway(elsewhere))
    assert _where(await _next_start(window))[0] == elsewhere


async def test_an_empty_address_does_not_choose_the_projects_connection(
    started: _Start,
) -> None:
    started.conn.connect_to_configured(ConfiguredConnection("Own", _A, 3671, "Tcp"))
    await started.window.settled()
    started.open_project()
    await until(lambda: started.network.open == [_B])
    await started.window.settled()
    started.conn.configure("", "", False)
    saved = app_settings.load_settings("connection")
    assert (saved["controller_ip"], saved["last_interface"]) == (_A, _A)


async def test_an_empty_address_does_not_choose_the_starts_choice(
    window: _Window,
) -> None:
    """The address the user chose stays, the other settings are taken."""
    window.network.gateways = [_gateway(_A), _gateway(_B)]
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, 3671, "Tcp"))
    await window.settled()
    window.network.gateways = [_gateway(_A)]
    await _next_start(window)
    window.conn.configure(" ", "239.1.2.3", True)
    saved = app_settings.load_settings("connection")
    assert (saved["controller_ip"], saved["last_interface"]) == (_B, _B)
    assert saved["connection_type"] == ConnectionType.ROUTING.value
    assert saved["multicast_group"] == "239.1.2.3"


async def test_the_menu_marks_the_interface_used_last(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.network.gateways = [_gateway(_A), _at_port(_B, 3700)]
    window.conn.connect_to_configured(ConfiguredConnection("Own", _B, 3700, "Udp"))
    await window.settled()
    window.click(S.MENU_DISCONNECT)
    await window.settled()
    marked: set[str] = set()
    real = plugin_module.radio_button

    def radio_button(label: str, active: bool) -> bool:
        if active and "##gw_" in label:
            marked.add(label[label.index("##") :])
        return real(label, active)

    monkeypatch.setattr(plugin_module, "radio_button", radio_button)
    window.conn.scan()
    await window.open_menu()
    assert marked == {f"##gw_{_B}_{_UDP.name}"}


async def test_a_first_start_keeps_the_interface_it_found(window: _Window) -> None:
    window.network.gateways = [_gateway(_A)]
    await _next_start(window)
    window.network.gateways = [_gateway(_B), _gateway(_A)]
    assert _where(await _next_start(window)) == (_A, 3671, _TCP)


# --- another project -------------------------------------------------------------------------


@pytest.mark.parametrize("follow", [False, True])
async def test_another_project_changes_the_connection_only_when_told_to(
    window: _Window, tmp_path: Path, follow: bool
) -> None:
    project = window.ctx.api.project
    project.new(tmp_path / "other.xknx")
    window.conn.set_project_connection(ConfiguredConnection("Other", _B, 3671, "Tcp"))
    project.close()
    window.network.gateways = [_gateway(_A)]
    await window.open_menu()
    await window.connect(_A)
    first = window.network.links[0]
    settings = {s.key: s for s in window.plugin.settings()}
    settings["use_project_bus_connection"].set(follow)
    window.conn.tick()
    project.open(tmp_path / "other.xknx")
    assert window.conn.project_connection() is not None
    window.conn.tick()
    if not follow:
        assert window.conn.state is ConnectionState.CONNECTED
        assert window.network.links == [first] and first.open
        assert window.conn.controller_ip == _A
        return
    await until(lambda: window.network.open == [_B])
    await window.settled()
    project.close()
    window.conn.tick()
    await until(lambda: window.network.open == [_A])


def _saved() -> dict[str, Any]:
    return app_settings.load_settings("connection")


async def _with_the_projects_connection(
    window: _Window, tmp_path: Path, address: str = _A
) -> Any:
    """The own gateway is _B. The open project's Bus Connection, _A (written as ``address``),
    replaces it."""
    project = window.ctx.api.project
    project.new(tmp_path / "none.xknx")
    project.close()
    project.new(tmp_path / "site.xknx")
    window.conn.set_project_connection(
        ConfiguredConnection("Site", address, 3671, "Tcp")
    )
    window.network.gateways = [_gateway(_A), _gateway(_B), _gateway(_C)]
    window.network.usb = [_DEVICE]
    await window.open_menu()
    await window.connect(_B)
    window.conn.set_use_project_bus(True)
    window.conn.tick()
    await until(lambda: window.network.open == [_A])
    await window.settled()
    return project


async def _disconnected_again(window: _Window) -> None:
    window.click(S.MENU_DISCONNECT)
    await window.settled()
    assert window.conn.state is ConnectionState.DISCONNECTED
    await window.open_menu()


async def _connect_again(window: _Window, how: str) -> None:
    """Connect to the project's interface (still in the address field) without choosing
    another one."""
    if how.startswith("mcp"):
        tool, args = {
            "mcp": ("connection_connect", {}),
            "mcp, udp set": ("connection_connect", {}),
            "mcp gateway": ("connection_connect_gateway", {"ip": _A}),
        }[how]
        async with Client(build_server(window.ctx)) as client:
            if how == "mcp, udp set":  # only the type, not the address
                await _data(
                    client,
                    "connection_configure",
                    controller_ip="",
                    connection_type="tunneling",
                )
            assert (await _data(client, tool, **args))["connected"]
        return
    if how.startswith("discovered"):
        window.pick(
            _A, ConnectionType["TUNNELING" if "udp" in how else "TUNNELING_TCP"]
        )
    else:
        if how == "menu, port typed":
            window.conn.target_ip = f" {_A}:3671"
        if how == "menu, udp":
            window.radios.add("##manual_udp")
            window.draw(1)
        window.click(S.MENU_CONNECT)
    await window.settled()


@pytest.mark.parametrize(
    ("how", "after"),
    [
        ("menu", "closed"),
        ("menu", "another project"),
        ("menu", "setting off"),
        ("menu, udp", "closed"),
        ("menu, port typed", "closed"),
        ("discovered", "closed"),
        ("discovered, udp", "closed"),
        ("mcp", "closed"),
        ("mcp, udp set", "closed"),
        ("mcp gateway", "closed"),
    ],
)
async def test_connecting_again_to_the_projects_interface_keeps_the_own_gateway(
    window: _Window, tmp_path: Path, how: str, after: str
) -> None:
    project = await _with_the_projects_connection(window, tmp_path)
    own = _saved()
    assert (own["controller_ip"], own["preferred_gateway_ip"]) == (_B, _B)
    await _disconnected_again(window)
    await _connect_again(window, how)
    assert window.network.open == [_A]
    assert window.network.links[-1].config.connection_type is (
        ConnectionType.TUNNELING if "udp" in how else ConnectionType.TUNNELING_TCP
    )
    assert _saved() == own
    if after == "setting off":
        window.conn.set_use_project_bus(False)
    else:
        project.close()
    if after == "another project":
        project.open(tmp_path / "none.xknx")
    window.conn.tick()
    await until(lambda: window.network.open == [_B])
    await window.settled()
    assert window.conn.preferred_gateway_ip == _B
    assert _saved()["controller_ip"] == _B


@pytest.mark.parametrize("how", ["menu", "discovered"])
@pytest.mark.parametrize("found", ["clicked", "gone at the start"])
async def test_the_next_start_takes_the_own_gateway_after_the_projects_was_used_again(
    window: _Window, tmp_path: Path, how: str, found: str
) -> None:
    project = await _with_the_projects_connection(window, tmp_path)
    if found == "gone at the start":
        # The own gateway does not answer: the start takes another one, then the project's.
        project.close()
        window.network.gateways = [_gateway(_C)]
        await _next_start(window)
        assert window.network.open == [_C]
        window.network.gateways = [_gateway(_A), _gateway(_C)]
        window.conn.scan()
        await until(lambda: not window.conn.scanning)
        project.open(tmp_path / "site.xknx")
        window.conn.tick()
        await until(lambda: window.network.open == [_A])
        await window.settled()
    own = _saved()
    await _disconnected_again(window)
    await _connect_again(window, how)
    assert window.network.open == [_A]
    assert _saved() == own
    project.close()
    window.network.gateways = [_gateway(_A), _gateway(_B), _gateway(_C)]
    assert _where(await _next_start(window))[0] == _B


async def test_a_multicast_group_set_for_the_projects_connection_is_kept(
    window: _Window, tmp_path: Path
) -> None:
    project = await _with_the_projects_connection(window, tmp_path)
    own = _saved()
    await _disconnected_again(window)
    async with Client(build_server(window.ctx)) as client:
        await _data(
            client,
            "connection_configure",
            controller_ip="",
            multicast_group="224.0.23.99",
            connection_type="tunneling_tcp",
        )
        assert (await _data(client, "connection_connect"))["connected"]
    assert window.network.open == [_A]
    assert _saved() == own | {"multicast_group": "224.0.23.99"}
    project.close()
    window.conn.tick()
    await until(lambda: window.network.open == [_B])
    await window.settled()
    assert window.conn.multicast_group == "224.0.23.99"


async def test_after_connecting_again_a_changed_bus_connection_is_followed(
    window: _Window, tmp_path: Path
) -> None:
    await _with_the_projects_connection(window, tmp_path)
    await _disconnected_again(window)
    await _connect_again(window, "menu")
    window.conn.set_project_connection(ConfiguredConnection("Site", _C))
    window.conn.tick()
    await until(lambda: window.network.open == [_C])
    await window.settled()
    assert _saved()["controller_ip"] == _B


@pytest.mark.parametrize(
    ("how", "address", "added", "connection_type"),
    [
        ("menu", _A, "", ConnectionType.TUNNELING_TCP),
        ("menu", f"{_A}:3671", "", ConnectionType.TUNNELING_TCP),
        ("menu, port typed", _A, "", ConnectionType.TUNNELING_TCP),
        ("menu, udp", _A, ", UDP tunneling", ConnectionType.TUNNELING),
        ("discovered", _A, "", ConnectionType.TUNNELING_TCP),
        ("discovered", f"{_A}:3671", "", ConnectionType.TUNNELING_TCP),
    ],
)
async def test_retry_after_connecting_again_keeps_it_the_projects(
    window: _Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    address: str,
    added: str,
    connection_type: ConnectionType,
) -> None:
    monkeypatch.setattr(session_module, "_REOPEN_SECONDS", 3600)
    project = await _with_the_projects_connection(window, tmp_path, address)
    own = _saved()
    await _disconnected_again(window)
    window.network.fail(_A, _refused(OSError()))
    await _connect_again(window, how)
    assert window.conn.state is ConnectionState.ERROR
    window.network.steps.clear()
    window.click(f"Retry: Site ({address} TCP){added}")
    await window.settled()
    assert window.network.open == [_A]
    assert window.network.links[-1].config.connection_type is connection_type
    assert _saved() == own
    project.close()
    window.conn.tick()
    await until(lambda: window.network.open == [_B])


@pytest.mark.parametrize(
    ("choice", "saved"),
    [
        ("typed", {"controller_ip": _C}),
        ("another port", {"controller_ip": f"{_A}:3700"}),
        ("discovered", {"controller_ip": _C, "preferred_gateway_ip": _C}),
        ("routing", {"connection_type": ConnectionType.ROUTING.value}),
        ("usb", {}),
        ("configured", {"controller_ip": _A}),
        ("set", {"controller_ip": _A}),
        ("set over mcp", {"controller_ip": _A}),
    ],
)
async def test_an_interface_the_user_chooses_replaces_the_projects(
    window: _Window, tmp_path: Path, choice: str, saved: dict[str, Any]
) -> None:
    """Also the project's own interface, when it is chosen by its address or as a configured
    connection."""
    project = await _with_the_projects_connection(window, tmp_path)
    conn = window.conn
    office = ConfiguredConnection("Office", _A, 3671, "Tcp")
    conn.set_configured_connections([office])
    await _disconnected_again(window)
    if choice == "set over mcp":
        async with Client(build_server(window.ctx)) as client:
            await _data(client, "connection_configure", controller_ip=_A)
            assert (await _data(client, "connection_connect"))["connected"]
    elif choice == "discovered":
        window.pick(_C, ConnectionType.TUNNELING_TCP)
    elif choice == "routing":
        window.pick(_A, ConnectionType.ROUTING)
    elif choice == "usb":
        window.click(_USB)
    elif choice == "configured":
        window.click(f"{plugin_module.connection_label(office)}##configured_0")
    else:
        if choice == "set":
            conn.configure(_A, "", False, connection_type=ConnectionType.TUNNELING_TCP)
        else:
            conn.target_ip = _C if choice == "typed" else f"{_A}:3700"
        window.click(S.MENU_CONNECT)
    await window.settled()
    assert conn.state is ConnectionState.CONNECTED
    used = window.network.open
    now = _saved()
    assert {key: now[key] for key in saved} == saved
    assert conn.is_usb == (choice == "usb")
    assert editor_session(window.ctx.api).usb_target == conn.usb_target
    # It stays without the project.
    project.close()
    conn.tick()
    await asyncio.sleep(0.05)
    await window.settled()
    assert window.network.open == used


# --- the real interface ----------------------------------------------------------------------


async def _server() -> KNXIPTunnellingServer:
    """A KNXnet/IP server with one tunnel, on this computer only, in front of no bus."""
    xknx = XKNX()
    bus = FakeBus(xknx)
    xknx.knxip_interface._interface = bus
    await bus.connect()
    server = KNXIPTunnellingServer(
        xknx,
        individual_addresses=["1.1.240"],
        local_ip="127.0.0.1",
        port=0,
        discovery=False,
        tcp=True,
    )
    await server.start()
    return server


@pytest.fixture
def real_interface(network: _Network, monkeypatch: pytest.MonkeyPatch) -> None:
    from xknxeditor.app.plugins.connection import interface

    monkeypatch.setattr(
        session_module,
        "ObservableKNXIPInterfaceThreaded",
        interface.ObservableKNXIPInterfaceThreaded,
    )


def _interface_threads() -> int:
    return sum(thread.name == "KNX Interface" for thread in threading.enumerate())


@pytest.mark.parametrize(
    "connection_type", [ConnectionType.TUNNELING, ConnectionType.TUNNELING_TCP]
)
@pytest.mark.usefixtures("real_interface")
async def test_when_all_tunnels_are_in_use_it_says_so_until_one_is_free(
    window: _Window, connection_type: ConnectionType
) -> None:
    server = await _server()
    other = XKNX(
        connection_config=ConnectionConfig(
            connection_type=ConnectionType.TUNNELING_TCP,
            gateway_ip="127.0.0.1",
            gateway_port=server.port,
            auto_reconnect=False,
        )
    )
    try:
        await other.start()
        window.conn._controller_ip = f"127.0.0.1:{server.port}"
        window.conn.connect(connection_type=connection_type)
        await window.settled()
        assert window.conn.connect_error == M.CONNECT_NO_FREE_TUNNEL
        await other.stop()
        await until(lambda: server.tunnels == [])
        window.conn.connect(connection_type=connection_type)
        await window.settled()
        assert window.conn.state is ConnectionState.CONNECTED
        assert len(server.tunnels) == 1
        window.conn.disconnect()
        await window.settled()
        await until(lambda: server.tunnels == [])
    finally:
        await window.conn._disconnect_async()
        await other.stop()
        await server.stop()


@pytest.mark.usefixtures("real_interface")
async def test_a_connect_canceled_while_the_interface_is_silent_ends_completely(
    window: _Window,
) -> None:
    """An interface that takes the connection but never answers: after Cancel its socket is
    closed and its thread has ended."""
    asked, closed = asyncio.Event(), asyncio.Event()

    async def silent(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.read(1)
        asked.set()
        await reader.read()
        closed.set()
        writer.close()

    threads = _interface_threads()
    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    try:
        port = server.sockets[0].getsockname()[1]
        window.conn._controller_ip = f"127.0.0.1:{port}"
        window.conn.connect(connection_type=ConnectionType.TUNNELING_TCP)
        async with asyncio.timeout(5):
            await asked.wait()
            window.conn.disconnect()
            await window.settled()
            await closed.wait()
        assert window.conn.state is ConnectionState.DISCONNECTED
        assert _interface_threads() == threads
        assert all(task.done() for task in window.tasks)
        assert window.logged("error") == ""
    finally:
        server.close()


# --- settings changed while another connection is in use ---------------------------------------

_OTHER_USB = replace(_DEVICE, path=b"usb-2", serial_number="00C501053FB3")


def _setting(window: _Window, key: str) -> Any:
    return next(s for s in window.plugin.settings() if s.key == key)


def _choose(window: _Window, choice: str) -> None:
    """Change the settings as in the Settings window, which shows the new choice at once."""
    setting = _setting(window, "connection_type")
    name = "usb" if choice == "other usb" else choice
    assert name in [key for key, _ in setting.choices()]
    assert not setting.read_only()
    setting.set(name)
    assert setting.get() == name
    interface = _setting(window, "usb_interface")
    assert interface.shown() is (name == "usb")
    assert _setting(window, "gateway_ip").shown() is (name != "usb")
    if choice == "other usb":
        key = UsbTarget.of(_OTHER_USB).key
        assert key in [known for known, _ in interface.choices()]
        assert not interface.read_only()
        interface.set(key)
        assert interface.get() == key


def _assert_saved(choice: str) -> None:
    saved = _saved()
    assert saved["controller_ip"] == _B
    if choice in ("usb", "other usb"):
        device = _OTHER_USB if choice == "other usb" else _DEVICE
        assert saved["usb_interface"]["serial_number"] == device.serial_number
    else:
        assert saved["usb_interface"] is None
        kind = controller.parse_connection_type(choice)
        assert kind is not None and saved["connection_type"] == kind.value


def _assert_connected(window: _Window, choice: str) -> None:
    link = window.network.links[-1]
    if choice in ("usb", "other usb"):
        assert window.network.open == [_USB_NAME]
        device = _OTHER_USB if choice == "other usb" else _DEVICE
        assert window.conn.usb_target == UsbTarget.of(device)
    else:
        target = "224.0.23.12" if choice == "routing" else _B
        assert window.network.open == [target]
        kind = controller.parse_connection_type(choice)
        assert link.config.connection_type is kind


_CHOICES = ["tunneling", "routing", "usb", "other usb"]


@pytest.mark.parametrize("choice", _CHOICES)
async def test_a_choice_while_the_projects_connection_is_in_use_is_for_afterwards(
    window: _Window, tmp_path: Path, choice: str
) -> None:
    project = await _with_the_projects_connection(window, tmp_path)
    window.network.usb = [_DEVICE, _OTHER_USB]
    window.conn.scan()
    await until(lambda: not window.conn.scanning)
    links = len(window.network.links)
    _choose(window, choice)
    _assert_saved(choice)
    window.conn.tick()
    await window.frames()
    # The open connection is the project's as before.
    assert window.network.open == [_A] and len(window.network.links) == links
    assert window.conn.controller_ip == _A and not window.conn.is_usb
    project.close()
    window.conn.tick()
    await until(lambda: window.network.open not in ([], [_A]))
    await window.settled()
    _assert_connected(window, choice)
    _assert_saved(choice)


@pytest.mark.parametrize("through", ["gateway", "usb"])
@pytest.mark.parametrize("choice", _CHOICES)
async def test_a_choice_while_a_connection_for_an_operation_is_open_is_for_afterwards(
    window: _Window, choice: str, through: str
) -> None:
    window.conn.set_controller_ip(_B)
    window.conn.set_connection_type_name("tunneling_tcp")
    window.network.usb = [_DEVICE, _OTHER_USB]
    await window.open_menu()
    operation = _Operation(window)
    if through == "gateway":
        window.conn.connect_for_operation(_A, _A, None)
    else:
        window.conn.connect_usb_for_operation("USB", _OTHER_USB)
    await window.frames_until(lambda: operation.started)
    opened = [_A] if through == "gateway" else [_USB_NAME]
    _choose(window, choice)
    _assert_saved(choice)
    await window.frames()
    assert window.network.open == opened and len(window.network.links) == 1
    await operation.end()
    _assert_only(window, None)
    _assert_saved(choice)
    _start_as_set(window)
    await window.settled()
    _assert_connected(window, choice)


def _start_as_set(window: _Window) -> None:
    """Connect through the interface set."""
    usb = window.conn.usb_target
    if usb is not None:
        window.conn.connect_to_usb(usb)
    else:
        window.conn.connect()


async def test_a_gateway_chosen_while_the_projects_replaces_the_own_usb_interface(
    window: _Window, tmp_path: Path
) -> None:
    project = window.ctx.api.project
    _project_with_connection(window, tmp_path, _A)
    window.network.usb = [_DEVICE]
    window.conn.set_controller_ip(_B)
    await window.open_menu()
    window.conn.connect_to_usb(_DEVICE)
    await window.settled()
    assert _setting(window, "connection_type").read_only()
    window.conn.set_use_project_bus(True)
    window.conn.tick()
    await until(lambda: window.network.open == [_A])
    await window.settled()
    assert _setting(window, "connection_type").get() == "usb"
    _choose(window, "tunneling_tcp")
    _assert_saved("tunneling_tcp")
    assert window.network.open == [_A]
    project.close()
    window.conn.tick()
    await until(lambda: window.network.open == [_B])
    await window.settled()
    _assert_connected(window, "tunneling_tcp")


async def test_closing_a_project_leaves_the_connection_the_user_chose(
    window: _Window, tmp_path: Path
) -> None:
    project = await _with_the_projects_connection(window, tmp_path)
    window.click(S.MENU_DISCONNECT)
    await window.settled()
    await window.open_menu()
    await window.connect(_C)
    links = len(window.network.links)
    project.close()
    window.conn.tick()
    await window.frames()
    assert window.network.open == [_C] and len(window.network.links) == links
    assert window.conn.state is ConnectionState.CONNECTED
    # Opened again, the project's connection is used as before.
    project.open(tmp_path / "site.xknx")
    window.conn.tick()
    await until(lambda: window.network.open == [_A])
    await window.settled()
    project.close()
    window.conn.tick()
    await until(lambda: window.network.open == [_C])
    await window.settled()
