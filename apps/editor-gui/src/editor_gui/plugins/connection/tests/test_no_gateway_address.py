"""Before the first connection no gateway address is set (#450): nothing is suggested, asked or
connected to, as the address filled in before was the router in many home networks."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from imgui_bundle import imgui
from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor

from editor_gui import settings as app_settings
from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection import session as session_module
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.connection.service import BusmonitorState, ConnectionState
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.connection.usb import UsbTarget
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.mcp.tests.test_connection_usb import _DEVICE
from editor_gui.plugins.mcp.tests.test_server import _build_ctx, _data
from editor_gui.plugins.monitor.strings import S as monitor_strings
from editor_gui.plugins.monitor.table import TelegramView

# pyright: reportPrivateUsage=false


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The editor on its first start; ``started`` lists what it would run on the network."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    ctx = _build_ctx(tmp_path)
    conn = cast(Any, ConnectionPlugin(ctx.api))
    conn.started = []

    def run(coro: Any) -> None:
        conn.started.append(coro.__name__)
        coro.close()

    conn._run_async = run
    ctx.connection_plugin = conn
    return ctx


def _stored() -> dict[str, Any]:
    return app_settings.load_settings("connection")


def test_the_first_start_suggests_no_gateway_address(editor: Any) -> None:
    conn = editor.connection_plugin
    settings = {s.key: s for s in conn.settings()}
    assert settings["gateway_ip"].get() == ""
    settings["use_serial_number"].set(False)
    assert _stored()["controller_ip"] == ""
    assert ConnectionPlugin(editor.api).controller_ip == ""


def test_an_address_entered_before_is_kept(editor: Any) -> None:
    editor.connection_plugin.configure("10.0.0.5", "", False)
    assert ConnectionPlugin(editor.api).controller_ip == "10.0.0.5"


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(("address", "enabled"), [(" ", False), ("10.0.0.5", True)])
def test_the_gateway_menu_connects_only_to_an_address(
    editor: Any, monkeypatch: pytest.MonkeyPatch, address: str, enabled: bool
) -> None:
    conn = editor.connection_plugin
    conn._controller_ip = address
    conn._scanning = True
    items: dict[str, bool] = {}
    real = plugin_module.imgui.menu_item

    def menu_item(
        label: str, shortcut: str, selected: bool, enabled: bool = True
    ) -> Any:
        items[label] = enabled
        return real(label, shortcut, selected, enabled)

    monkeypatch.setattr(plugin_module.imgui, "menu_item", menu_item)
    imgui.new_frame()
    imgui.begin("Gateway")
    conn._render_gateway_picker()
    imgui.end()
    imgui.end_frame()
    assert items[S.MENU_CONNECT] is enabled
    # Asked what it offers, only when there is one.
    assert conn.started == (["_probe_manual_tcp"] if enabled else [])


def test_connecting_without_an_address_opens_nothing(editor: Any) -> None:
    conn = editor.connection_plugin
    conn.connect()
    assert conn.state is ConnectionState.DISCONNECTED
    assert conn.started == []


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The hosts asked or connected to."""
    hosts: list[str] = []

    async def describe(host: str, _port: int) -> Any:
        hosts.append(host)
        raise OSError("no network in tests")

    def interface(*, connection_config: Any, **_kwargs: Any) -> Any:
        hosts.append(str(connection_config.gateway_ip))
        raise OSError("no network in tests")

    monkeypatch.setattr(session_module, "request_description", describe)
    monkeypatch.setattr(session_module, "ObservableKNXIPInterfaceThreaded", interface)
    return hosts


@pytest.mark.parametrize("address", ["", "10.0.0.5"])
async def test_the_connection_after_the_bus_monitor_needs_an_address(
    editor: Any, network: list[str], address: str
) -> None:
    # The type can change while the bus monitor runs, e.g. from USB to tunneling.
    conn = editor.connection_plugin
    conn._controller_ip = address
    await conn._restore_connection()
    assert network == ([address] * 2 if address else [])
    expected = ConnectionState.ERROR if address else ConnectionState.DISCONNECTED
    assert conn.state is expected


async def test_reopening_without_an_address_ends(
    editor: Any, network: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The project's Bus Connection was in use, and the own settings return without one.
    async def sleep(_seconds: float) -> None:
        pytest.fail("tried again")

    monkeypatch.setattr(plugin_module.asyncio, "sleep", sleep)
    conn = editor.connection_plugin
    await conn._reopen(conn._session)
    assert conn.state is ConnectionState.DISCONNECTED
    assert network == []


@pytest.mark.parametrize("usb", [False, True])
def test_the_bus_monitor_without_an_address_says_so(editor: Any, usb: bool) -> None:
    conn = editor.connection_plugin
    if usb:
        # Tunneling was set while the USB interface is open: the bus monitor would use it.
        conn._usb_target = UsbTarget.of(_DEVICE)
        conn._state = ConnectionState.CONNECTED
        conn.configure("", "", False)
    conn.start_busmonitor()
    service = editor.api.connection
    assert service.busmonitor_state is BusmonitorState.OFF
    panel = SimpleNamespace(_connection=service)
    text = TelegramView._busmon_error_text(cast(Any, panel))
    assert text == monitor_strings.BUSMON_NO_ADDRESS
    assert conn.started == []


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize(("address", "enabled"), [("", False), ("10.0.0.5", True)])
def test_the_select_connection_dialog_connects_only_to_an_address(
    editor: Any, monkeypatch: pytest.MonkeyPatch, address: str, enabled: bool
) -> None:
    conn = editor.connection_plugin
    conn._controller_ip = address
    conn._scanning = True
    conn._select_failures = []
    conn._open_select_connection()
    seen: dict[str, bool] = {}
    real = plugin_module.imgui.button

    def button(label: str, *args: Any) -> bool:
        clicked = bool(real(label, *args))
        flags = imgui.get_item_flags()
        seen[label] = not flags & imgui.ItemFlags_.disabled
        return clicked

    monkeypatch.setattr(plugin_module.imgui, "button", button)
    for _ in range(2):
        imgui.new_frame()
        conn._render_select_connection()
        imgui.end_frame()
    assert seen[f"{S.MENU_CONNECT}##select_connect"] is enabled


@pytest.mark.parametrize("through", ["menu", "settings"])
def test_tunneling_after_routing_goes_to_the_same_gateway(
    editor: Any, through: str
) -> None:
    conn = editor.connection_plugin
    gateway = GatewayDescriptor(
        "10.0.0.7", 3700, supports_routing=True, supports_tunnelling_tcp=True
    )
    conn.connect_to_gateway(gateway, connection_type=ConnectionType.ROUTING)
    conn._state = ConnectionState.CONNECTED
    if through == "menu":
        conn.switch_connection_type(ConnectionType.TUNNELING_TCP)
    else:
        settings = {s.key: s for s in conn.settings()}
        settings["connection_type"].set("tunneling_tcp")
    assert conn._endpoint() == ("10.0.0.7", 3700)


async def test_mcp_connect_without_an_address_names_the_tools_to_use(
    editor: Any,
) -> None:
    async with Client(build_server(editor)) as client:
        assert (await _data(client, "connection_status"))["controller_ip"] == ""
        with pytest.raises(ToolError, match="connection_configure"):
            await _data(client, "connection_connect")
    assert editor.connection_plugin.started == []
