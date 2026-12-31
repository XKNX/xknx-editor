from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any

from xknx.telegram import IndividualAddress

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.connection.ip_server import IpServerSettings, OpenTunnel
from xknxeditor.app.plugins.connection.service import ConnectionService, ConnectionState
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.plugins.connection.xknx_usb import USBDeviceInfo, USBInterfaceInfo
from xknxeditor.app.plugins.connection.xknx_usb.const import SupportedEMIType

_DEVICE = USBDeviceInfo(
    vendor_id=0x16DE,
    product_id=0x008E,
    path=b"usb-1",
    serial_number="00C501053FB2",
    manufacturer="KNX Manufacturer",
    product="KNX-USB Interface",
)


class _UsbConnection:
    """A controller with one KNX USB interface plugged in."""

    def __init__(self) -> None:
        self.service = ConnectionService()
        self.connected = False
        self.controller_ip = "192.168.1.1"
        self.multicast_group = "224.0.23.12"
        self.is_routing = False
        self.startup_question_open = False
        self.connect_error = None
        self.retry_target = None
        self.secured: bool | None = None
        self.connection_type = "tunneling"
        self.scanning = False
        self.gateways: tuple[Any, ...] = ()
        self.gateway_info = None
        self.usb_devices = [_DEVICE]
        self.usb_target: UsbTarget | None = None
        self.usb_info: USBInterfaceInfo | None = None
        self.connect_requests: list[str] = []
        self.usb_local_device = False
        self.operation_on_connection: str | None = None

    def scan(self) -> None:
        pass

    def connect_to_usb_by_serial(
        self, serial_number: str, *, local_device: bool | None = None
    ) -> bool:
        self.connect_requests.append(serial_number)
        if serial_number not in ("", _DEVICE.serial_number):
            return False
        if local_device is not None:
            self.usb_local_device = local_device
        self.usb_target = UsbTarget.of(_DEVICE)
        self.connection_type = "usb"
        self.service.state = ConnectionState.CONNECTED
        self.connected = True
        self.usb_info = USBInterfaceInfo(
            device=_DEVICE,
            individual_address=IndividualAddress("1.0.2"),
            max_apdu_length=55,
            supported_emi_types=SupportedEMIType.CEMI,
            bus_connected=True,
            transport_layer=self.usb_local_device,
        )
        return True


def _server(tmp_path: Path, conn: Any) -> Any:
    ctx = _build_ctx(tmp_path)
    ctx.live_connection = conn
    ctx.api.connection = conn.service
    return build_server(ctx)


class _IpServerConnection(_UsbConnection):
    """A connected USB interface with a KNXnet/IP server that starts as told."""

    def __init__(self) -> None:
        super().__init__()
        self.connect_to_usb_by_serial("")
        self.ip_server_settings = IpServerSettings()
        self.ip_server_running = False
        self.ip_server_port: int | None = None
        self.ip_server_error: str | None = None
        self.outcome: Future[Any] = Future()
        self.outcome.set_result(None)

    def ip_server_refusal(self) -> str | None:
        return None

    def ip_server_tunnels(self) -> list[OpenTunnel]:
        if not self.ip_server_running:
            return []
        return [OpenTunnel(1, "127.0.0.1:50000", "TCP", "1.0.240")]

    def suggest_ip_server_addresses(self) -> list[str]:
        return ["1.0.250", "1.0.249"]

    def configure_ip_server(self, settings: IpServerSettings) -> Future[Any]:
        if settings.enabled and not settings.tunnel_addresses:
            raise ValueError("At least one tunnel address is needed.")
        self.ip_server_settings = settings
        if self.outcome.done() and self.outcome.exception() is None:
            self.ip_server_running = settings.enabled
            self.ip_server_port = settings.port if settings.enabled else None
        return self.outcome
