"""KNX interface discovery and selection at startup."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any

from xknx import XKNX
from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor, GatewayScanner

# The initial controller IP before any save or scan. It is a placeholder, not a
# configured fallback address, unless a previous connection selected it.
DEFAULT_CONTROLLER_IP = "192.168.1.1"


def gateway_services(gateway: GatewayDescriptor) -> list[str]:
    """The KNXnet/IP services a gateway offers, as their names."""
    services: list[str] = []
    if gateway.supports_tunnelling:
        services.append("Tunneling")
    if gateway.supports_tunnelling_tcp:
        services.append("TCP Tunneling")
    if gateway.supports_routing:
        services.append("Routing")
    if gateway.supports_secure:
        services.append("Secure")
    return services


_CONNECTION_TYPE_NAMES: dict[str, ConnectionType] = {
    "tunneling": ConnectionType.TUNNELING,
    "tunneling_tcp": ConnectionType.TUNNELING_TCP,
    "routing": ConnectionType.ROUTING,
}


def parse_connection_type(name: str) -> ConnectionType | None:
    """The ``ConnectionType`` for an MCP name ("tunneling"/"tunneling_tcp"/"routing"), or None."""
    return _CONNECTION_TYPE_NAMES.get(name.strip().lower())


def connection_type_name(connection_type: ConnectionType) -> str:
    """The MCP name of a ``ConnectionType`` (the secure variants map to their plain transport)."""
    if connection_type in (ConnectionType.ROUTING, ConnectionType.ROUTING_SECURE):
        return "routing"
    if connection_type in (
        ConnectionType.TUNNELING_TCP,
        ConnectionType.TUNNELING_TCP_SECURE,
    ):
        return "tunneling_tcp"
    return "tunneling"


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


def startup_gateway(
    gateways: Sequence[GatewayDescriptor], preferred_ip: str | None
) -> GatewayDescriptor | None:
    """Choose the last gateway if it answered the scan, otherwise the first answer."""
    if not gateways:
        return None
    return next((g for g in gateways if g.ip_addr == preferred_ip), gateways[0])


def fallback_ip(*, preferred_ip: str | None, controller_ip: str) -> str | None:
    """The address to try when discovery found no gateways."""
    return preferred_ip or (
        controller_ip if controller_ip != DEFAULT_CONTROLLER_IP else None
    )
