"""Connection commands share the UI thread with the Gateway menu."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import get_ident
from typing import Any

from fastmcp import Client
from xknx.io.connection import ConnectionType

from editor_mcp.server import build_server
from editor_mcp.tests.connection_usb_support import _IpServerConnection, _UsbConnection
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.connection.service import ConnectionState


async def test_connection_commands_on_ui_thread(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    conn: Any = _UsbConnection()
    ctx.api.connection = conn.service
    ctx.live_connection = conn
    calls: dict[str, int] = {}

    def connect() -> None:
        calls["connect"] = get_ident()
        ctx.api.connection.state = ConnectionState.CONNECTED

    def disconnect(*, interrupt: bool) -> None:
        calls["disconnect"] = get_ident()
        ctx.api.connection.state = ConnectionState.DISCONNECTING

    conn.connect = connect
    conn.scan = lambda: calls.update(scan=get_ident())
    conn.matches_settings = lambda: True
    conn.disconnect = disconnect
    with ThreadPoolExecutor(max_workers=1) as ui:
        thread = ui.submit(get_ident).result()
        ctx.run_on_ui = lambda fn, **kw: ui.submit(fn).result(timeout=60)
        async with Client(build_server(ctx)) as client:
            await _data(client, "connection_connect")
            status = await _data(client, "connection_status")
            overview = await _data(client, "status")
            await _data(client, "connection_scan")
            await _data(client, "connection_disconnect")
    assert calls == {"connect": thread, "disconnect": thread, "scan": thread}
    assert status["connected"] and overview["connection"]["connected"]


async def test_connection_settings_on_ui_thread(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    calls: list[str] = []

    def record[T](name: str, result: T) -> T:
        assert get_ident() == thread, name
        calls.append(name)
        return result

    class Connection(_IpServerConnection):
        @property
        def configured_connections(self) -> list[Any]:
            return record("export", [])

    conn: Any = Connection()
    ctx.api.connection = conn.service
    ctx.live_connection = conn
    conn.offered_transports = lambda: record(
        "offers", [(ConnectionType.TUNNELING, "UDP")]
    )
    conn.switch_connection_type = lambda kind, *, interrupt: record("switch", None)
    conn.set_usb_interface_address = lambda address: record("address", conn.outcome)
    conn.set_usb_interface_domain_address = lambda address: record(
        "domain", conn.outcome
    )
    conn.check_usb_interface_address = lambda address: record("check", conn.outcome)
    conn.set_usb_local_device = lambda local: record("local", conn.outcome)
    conn.ip_server_tunnels = lambda: record("server read", [])
    conn.configure_ip_server = lambda settings: record("server write", conn.outcome)

    with ThreadPoolExecutor(max_workers=1) as ui:
        thread = ui.submit(get_ident).result()
        ctx.run_on_ui = lambda fn, **kw: ui.submit(fn).result(timeout=60)
        async with Client(build_server(ctx)) as client:
            await _data(client, "connection_switch_type", connection_type="tunneling")
            await _data(
                client,
                "connection_set_usb_interface_address",
                individual_address="1.1.1",
            )
            await _data(
                client,
                "connection_set_usb_interface_domain_address",
                domain_address="0001:23456789",
            )
            await _data(
                client,
                "connection_check_individual_address",
                individual_address="1.1.2",
            )
            await _data(client, "connection_set_usb_local_device", local_device=True)
            await _data(client, "connection_ip_server")
            await _data(client, "connection_set_ip_server", enabled=False)
            await _data(client, "connection_export_configured")
    assert calls == [
        "offers",
        "switch",
        "address",
        "domain",
        "check",
        "local",
        "server read",
        "server write",
        "server read",
        "export",
    ]
