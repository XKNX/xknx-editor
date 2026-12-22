"""KNX interface discovery and selection at startup."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import TYPE_CHECKING, Any

from xknx import XKNX
from xknx.io.gateway_scanner import GatewayDescriptor, GatewayScanner

if TYPE_CHECKING:
    from editor_gui.plugins.connection.usb import UsbTarget
    from editor_gui.plugins.connection.xknx_usb import USBDeviceInfo


DEFAULT_CONTROLLER_IP = "192.168.1.1"


def scan_addresses(adapters: Iterable[Any] | None = None) -> list[str]:
    """The local IPv4 addresses a gateway search goes out from: those of every network adapter
    (``ifaddr`` adapters), but loopback ones. Link-local (169.254.x.x) ones stay: a gateway
    connected directly to the computer, without a DHCP server, uses AutoIP as the computer
    does."""
    if adapters is None:
        import ifaddr

        adapters = ifaddr.get_adapters()
    found: list[str] = []
    for adapter in adapters:
        for ip in adapter.ips:
            address = ip.ip
            if (
                isinstance(address, str)
                and not address.startswith("127.")
                and address not in found
            ):
                found.append(address)
    return found


async def search_gateways(
    timeout: float,
    addresses: list[str] | None = None,
    on_error: Callable[[BaseException], None] | None = None,
) -> list[GatewayDescriptor]:
    """The KNXnet/IP devices that answer a search within ``timeout`` seconds, each once. The
    search goes out from every local address (``addresses``, :func:`scan_addresses` by
    default): the one the system routes multicast through alone may be a virtual network (WSL,
    Hyper-V, VPN) without any interface. ``on_error`` hears of a search that failed."""
    xknx = XKNX()
    if addresses is None:
        addresses = scan_addresses()
    scans = [
        GatewayScanner(xknx, local_ip=address, timeout_in_seconds=timeout).scan()
        for address in addresses
    ] or [GatewayScanner(xknx, timeout_in_seconds=timeout).scan()]
    found: dict[tuple[str, int], GatewayDescriptor] = {}
    for result in await asyncio.gather(*scans, return_exceptions=True):
        if isinstance(result, BaseException):
            if on_error is not None:
                on_error(result)
            continue
        for gateway in result:
            found.setdefault((gateway.ip_addr, gateway.port), gateway)
    return list(found.values())


async def find_by_serial(
    serial: bytes,
    tries: int = 6,
    search: Callable[[float], Awaitable[list[GatewayDescriptor]]] = search_gateways,
) -> str | None:
    """The IP address of the KNXnet/IP device with ``serial``: up to ``tries`` searches of a
    second each. None when it does not answer."""
    for _ in range(tries):
        for gateway in await search(1.0):
            if bytes.fromhex(gateway.serial_number.replace(":", "")) == serial:
                return gateway.ip_addr
    return None


def startup_usb(
    target: UsbTarget, devices: Sequence[USBDeviceInfo]
) -> USBDeviceInfo | None:
    """Only reconnect the saved USB interface, even if others are plugged in."""
    return next((device for device in devices if target.matches(device)), None)


def startup_gateway(
    gateways: Sequence[GatewayDescriptor],
    *,
    preferred_ip: str | None,
    controller_ip: str,
) -> GatewayDescriptor | str | None:
    """Prefer a discovered gateway. Only try a bare IP when discovery was empty."""
    if gateways:
        return next((g for g in gateways if g.ip_addr == preferred_ip), gateways[0])
    # The initial controller address is a placeholder until the user configures it.
    return preferred_ip or (
        controller_ip if controller_ip != DEFAULT_CONTROLLER_IP else None
    )
