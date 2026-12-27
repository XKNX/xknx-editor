"""The gateway search goes out from every local address, so an interface is found also when the
system routes multicast through a virtual network (WSL, Hyper-V, VPN) without any."""

from __future__ import annotations

import asyncio
import socket
from types import SimpleNamespace
from typing import Any

import pytest
from xknx.io.gateway_scanner import GatewayDescriptor

from xknxeditor.app.plugins.connection import discovery
from xknxeditor.app.plugins.connection.discovery import (
    DEFAULT_CONTROLLER_IP,
    OLD_PLACEHOLDER_IP,
    fallback_ip,
    find_by_serial,
    host_addresses,
    scan_addresses,
    search_gateways,
    startup_gateway,
)


def _adapter(*ips: object) -> Any:
    return SimpleNamespace(ips=[SimpleNamespace(ip=ip) for ip in ips])


def test_every_usable_local_address_is_searched_from() -> None:
    adapters = [
        _adapter("172.17.64.1"),
        _adapter("169.254.41.236"),
        _adapter("192.168.16.172", ("fe80::1", 0, 3)),
        _adapter("127.0.0.1", "127.1.2.3"),
        _adapter("192.168.16.172"),
    ]
    # Link-local stays: a gateway plugged into the computer without DHCP uses AutoIP.
    assert scan_addresses(adapters) == [
        "172.17.64.1",
        "169.254.41.236",
        "192.168.16.172",
    ]
    # The adapters of this machine, whatever they are, give IPv4 addresses.
    assert all(a.count(".") == 3 for a in scan_addresses())


def test_the_gateways_found_from_all_addresses_are_merged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gateway = SimpleNamespace(ip_addr="192.168.16.88", port=3671, name="IP-Interface")
    other = SimpleNamespace(ip_addr="192.168.16.103", port=3671, name="")
    answers: dict[str | None, Any] = {
        "172.17.64.1": [],
        "192.168.16.172": [gateway, other],
        "192.168.16.202": [gateway],
        "192.168.56.1": OSError("no route"),
    }

    class Scanner:
        def __init__(self, _xknx: Any, local_ip: str | None = None, **_k: Any) -> None:
            self.local_ip = local_ip

        async def scan(self) -> Any:
            answer = answers[self.local_ip]
            if isinstance(answer, BaseException):
                raise answer
            return answer

    monkeypatch.setattr(discovery, "GatewayScanner", Scanner)
    addresses = [a for a in answers if a is not None]
    errors: list[BaseException] = []
    assert asyncio.run(search_gateways(3.0, addresses, errors.append)) == [
        gateway,
        other,
    ]
    assert errors == [answers["192.168.56.1"]]
    # Without any usable address the system's choice searches.
    answers.clear()
    answers[None] = [other]
    assert asyncio.run(search_gateways(3.0, [])) == [other]


def test_a_device_is_found_by_its_serial_number() -> None:
    router = SimpleNamespace(
        ip_addr="192.168.16.103", serial_number="00:fa:12:34:56:78"
    )
    other = SimpleNamespace(ip_addr="192.168.16.88", serial_number="00:c5:01:01:00:01")
    rounds: list[list[Any]] = [[other], [other, router]]
    timeouts: list[float] = []

    async def search(timeout: float) -> list[Any]:
        timeouts.append(timeout)
        return rounds.pop(0) if rounds else []

    serial = bytes.fromhex("00fa12345678")
    # It answers the second search.
    assert asyncio.run(find_by_serial(serial, search=search)) == "192.168.16.103"
    assert timeouts == [1.0, 1.0]
    # A device that never answers ends the search after its tries.
    assert asyncio.run(find_by_serial(serial, tries=3, search=search)) is None
    assert len(timeouts) == 5


def test_startup_prefers_the_last_gateway_then_the_first_answer() -> None:
    first = GatewayDescriptor("192.168.16.88", 3671)
    last = GatewayDescriptor("192.168.16.103", 3671)
    assert startup_gateway([first, last], last.ip_addr) is last
    assert startup_gateway([first, last], "10.0.0.1") is first
    assert startup_gateway([], last.ip_addr) is None


def test_empty_discovery_tries_the_last_ip_then_the_configured_ip() -> None:
    assert fallback_ip(preferred_ip="10.0.0.1", controller_ip="10.0.0.2") == "10.0.0.1"
    assert fallback_ip(preferred_ip=None, controller_ip="10.0.0.2") == "10.0.0.2"
    assert fallback_ip(preferred_ip=None, controller_ip=DEFAULT_CONTROLLER_IP) is None
    # The address earlier versions filled in counts only as the last one connected to.
    old = OLD_PLACEHOLDER_IP
    assert fallback_ip(preferred_ip=None, controller_ip=old) is None
    assert fallback_ip(preferred_ip=old, controller_ip=old) == old


def test_a_host_name_nobody_knows_has_no_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def getaddrinfo(host: str, *_args: object, **_kwargs: object) -> list[object]:
        if host != "knx.example":
            raise socket.gaierror
        kind = (socket.AF_INET, socket.SOCK_DGRAM, 17, "")
        return [(*kind, ("192.0.2.10", 0)), (*kind, ("192.0.2.11", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    found = ["192.0.2.10", "192.0.2.11"]
    assert asyncio.run(host_addresses("knx.example")) == found
    assert asyncio.run(host_addresses("other.example")) == []
