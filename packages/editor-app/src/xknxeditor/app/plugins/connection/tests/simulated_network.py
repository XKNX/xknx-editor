from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame
from xknx.core.connection_state import XknxConnectionState
from xknx.exceptions import CommunicationError
from xknx.io.connection import ConnectionConfig, ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor

from xknxeditor.app.plugins.connection import controller
from xknxeditor.app.plugins.connection import session as session_module

# pyright: reportPrivateUsage=false


class _Link:
    """Stands for the interface of one connection attempt."""

    def __init__(self, network: _Network, xknx: XKNX, target: str, config: Any) -> None:
        self.network = network
        self.xknx = xknx
        self.target = target
        self.config = config
        self.open = False
        self.stopping = False
        self.closed = asyncio.Event()
        self.connection_config = ConnectionConfig()

    async def start(self) -> None:
        self.network.starting.append(self.target)
        for step in self.network.steps.get(self.target, ()):
            await step(self)
        self.open = True
        self.network.most_open = max(self.network.most_open, len(self.network.open))
        self.set_link(True)

    async def stop(self) -> None:
        # As xknx: every call asks the interface to disconnect. The first one it confirms to ends
        # the others with an error, and then waits for the end of its thread.
        if not self.open:
            return
        self.stopping = True
        await self.network.stop_gate.wait()
        if not self.open:
            raise CommunicationError("Request on KNX connection thread was cancelled.")
        self.open = False
        self.closed.set()
        await self.network.thread_gate.wait()
        if self.network.stop_error is not None:
            raise self.network.stop_error

    async def send_cemi(self, _frame: CEMIFrame) -> None:
        self.network.sending.set()
        if self.network.hold_send:
            await self.closed.wait()
            raise CommunicationError("Interface closed during send")

    async def read_max_apdu_length(self) -> int | None:
        self.network.reading_apdu.set()
        await self.network.apdu_gate.wait()
        return 254

    def usb_info(self) -> None:
        return None

    def set_link(self, up: bool) -> None:
        """The link is lost or back, as xknx notices it by itself."""
        self.xknx.connection_manager.connection_state_changed(
            XknxConnectionState.CONNECTED if up else XknxConnectionState.DISCONNECTED
        )


class _Network:
    """What the search finds and how each interface answers, by its address."""

    def __init__(self) -> None:
        self.gateways: list[GatewayDescriptor] = []
        self.usb: list[Any] = []
        self.searches = 0
        self.links: list[_Link] = []
        self.starting: list[str] = []
        # The most interfaces that were open at the same time.
        self.most_open = 0
        # What an interface does before it is open: raises, or waits.
        self.steps: dict[str, list[Callable[[_Link], Awaitable[None]]]] = {}
        self.description_gate = asyncio.Event()
        self.description_gate.set()
        self.sending = threading.Event()
        self.hold_send = False
        self.reading_apdu = threading.Event()
        self.apdu_gate = asyncio.Event()
        self.apdu_gate.set()
        self.stop_gate = asyncio.Event()
        self.stop_gate.set()
        self.thread_gate = asyncio.Event()
        self.thread_gate.set()
        self.stop_error: Exception | None = None

    async def search_usb(self, _on_error: Any = None) -> list[Any]:
        return list(self.usb)

    async def search(self, *_args: Any) -> list[GatewayDescriptor]:
        self.searches += 1
        return list(self.gateways)

    async def describe(self, host: str, _port: int) -> GatewayDescriptor:
        await self.description_gate.wait()
        for gateway in self.gateways:
            if gateway.ip_addr == host:
                return gateway
        raise CommunicationError("no description")

    def fail(self, target: str, error: Exception) -> None:
        async def step(_link: _Link) -> None:
            raise error

        self.steps[target] = [step]

    def hold(self, target: str) -> asyncio.Event:
        """``target`` answers once the event is set."""
        gate = asyncio.Event()

        async def step(_link: _Link) -> None:
            await gate.wait()

        self.steps[target] = [step]
        return gate

    def ip(self, *, xknx: XKNX, connection_config: Any, **_kwargs: Any) -> _Link:
        config = connection_config
        target = (
            config.multicast_group
            if config.connection_type
            in (ConnectionType.ROUTING, ConnectionType.ROUTING_SECURE)
            else config.gateway_ip
        )
        link = _Link(self, xknx, target, config)
        self.links.append(link)
        return link

    @property
    def open(self) -> list[str]:
        return [link.target for link in self.links if link.open]


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> _Network:
    network = _Network()
    monkeypatch.setattr(controller, "search_usb_interfaces", network.search_usb)
    monkeypatch.setattr(session_module, "search_usb_interfaces", network.search_usb)
    monkeypatch.setattr(controller, "search_gateways", network.search)
    monkeypatch.setattr(controller, "scan_addresses", lambda: [])
    monkeypatch.setattr(session_module, "request_description", network.describe)
    monkeypatch.setattr(controller, "request_description", network.describe)
    monkeypatch.setattr(session_module, "ObservableKNXIPInterfaceThreaded", network.ip)

    class UsbLink(_Link):
        def __init__(self, xknx: XKNX, target: Any, **_kwargs: Any) -> None:
            super().__init__(network, xknx, target.name, None)
            network.links.append(self)

    monkeypatch.setattr(session_module, "ObservableUSBInterfaceThreaded", UsbLink)
    return network
