"""KNX interface discovery and selection at startup."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any

from xknx import XKNX
from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor, GatewayScanner

# The controller IP before any save or scan: none.
DEFAULT_CONTROLLER_IP = ""
# What earlier versions had there. Their settings may still hold it without the user having
# entered it, so the start only connects to it when a previous connection selected it.
OLD_PLACEHOLDER_IP = "192.168.1.1"
DEFAULT_GATEWAY_PORT = 3671


def split_endpoint(address: str) -> tuple[str, int]:
    """The host and port of an interface address as entered: ``host`` (port 3671) or
    ``host:port``."""
    text = address.strip()
    host, colon, port = text.rpartition(":")
    if colon and host and ":" not in host and port.isdigit() and 0 < int(port) < 65536:
        return host, int(port)
    return text, DEFAULT_GATEWAY_PORT


def join_endpoint(host: str, port: int) -> str:
    """An interface address as entered: the host, with ``:port`` when not 3671."""
    return host if port == DEFAULT_GATEWAY_PORT else f"{host}:{port}"


async def host_addresses(host: str) -> list[str]:
    """The IPv4 addresses of ``host``, a name or an address; none when nobody knows it."""
    try:
        found = await asyncio.get_running_loop().getaddrinfo(
            host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM
        )
    except (OSError, UnicodeError):
        return []
    return [str(address[0]) for *_, address in found]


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


def default_transport(gateway: GatewayDescriptor) -> ConnectionType:
    """The connection type to use for ``gateway`` when none is chosen: TCP tunnelling when it is
    offered (ETS prefers it for v2 interfaces), else UDP tunnelling, else routing."""
    if gateway.supports_tunnelling_tcp:
        return ConnectionType.TUNNELING_TCP
    if gateway.supports_tunnelling:
        return ConnectionType.TUNNELING
    return ConnectionType.ROUTING


def startup_transport(
    gateway: GatewayDescriptor, chosen: ConnectionType
) -> ConnectionType:
    """The connection type the start uses for ``gateway``, the interface used last: UDP or TCP
    as ``chosen`` while it is offered, else the one used when none is chosen."""
    if chosen == ConnectionType.TUNNELING_TCP and gateway.supports_tunnelling_tcp:
        return chosen
    if chosen == ConnectionType.TUNNELING and gateway.supports_tunnelling:
        return chosen
    return default_transport(gateway)


def last_gateway(
    gateways: Sequence[GatewayDescriptor],
    last_used: str | None,
    addresses: Sequence[str] = (),
) -> GatewayDescriptor | None:
    """The one of ``gateways`` that is the interface used last (``host`` or ``host:port``): at
    its address, or at one of ``addresses`` its host name stands for. Of several there the one
    with its port."""
    if not last_used:
        return None
    host, port = split_endpoint(last_used)
    there = [g for g in gateways if g.ip_addr == host or g.ip_addr in addresses]
    return next((g for g in there if g.port == port), there[0] if there else None)


def startup_gateway(
    gateways: Sequence[GatewayDescriptor], clicked: str | None
) -> GatewayDescriptor | None:
    """Choose the gateway clicked last if it answered the scan, otherwise the first answer."""
    if not gateways:
        return None
    return last_gateway(gateways, clicked) or gateways[0]


def fallback_ip(*, preferred_ip: str | None, controller_ip: str) -> str | None:
    """The address to try when discovery found no gateways."""
    if controller_ip == OLD_PLACEHOLDER_IP:
        controller_ip = ""
    return preferred_ip or controller_ip or None
