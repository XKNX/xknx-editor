"""Connection state, settings and interface discovery shared by the Gateway menu and MCP."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import replace
from functools import cached_property
from typing import Any

from xknx.io.connection import ConnectionType
from xknx.io.const import DEFAULT_MCAST_GRP
from xknx.io.gateway_scanner import GatewayDescriptor
from xknx.io.self_description import request_description
from xknx.knxip.knxip_enum import KNXMedium

from editor_gui.error_text import without_credentials
from editor_gui.plugins.base import Logger, PluginAPI
from editor_gui.plugins.connection.attempt import ConnectAttempt
from editor_gui.plugins.connection.busmonitor import (
    DEFAULT_GATEWAY_PORT,
)
from editor_gui.plugins.connection.configured import (
    ConfiguredConnection,
    host_error,
    parse_parameter,
    unique_name,
)
from editor_gui.plugins.connection.discovery import (
    DEFAULT_CONTROLLER_IP as _DEFAULT_CONTROLLER_IP,
)
from editor_gui.plugins.connection.discovery import (
    fallback_ip,
    scan_addresses,
    search_gateways,
    startup_gateway,
)
from editor_gui.plugins.connection.interface import (
    ObservableKNXIPInterfaceThreaded,
)
from editor_gui.plugins.connection.service import (
    TOLD,
    LinkInfo,
)
from editor_gui.plugins.connection.service import (
    ConnectionState as ConnectionState,
)
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.connection.usb import (
    ObservableUSBInterfaceThreaded,
    UsbTarget,
    search_usb_interfaces,
    usb_device_name,
)
from editor_gui.plugins.connection.xknx_usb import (
    USBDeviceInfo,
    USBInterfaceInfo,
)


def connection_label(connection: ConfiguredConnection) -> str:
    """A configured connection as listed: its name, its address and a chosen protocol."""
    protocol = (
        "" if connection.protocol == "Auto" else f" {connection.protocol.upper()}"
    )
    where = connection.endpoint or "-"
    name = connection.name or where
    return f"{name} ({where}{protocol})" if connection.name else f"{name}{protocol}"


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


# Delay before the one-shot autostart re-scan (macOS Local Network permission grant window).
_AUTOSTART_RETRY_SECONDS = 30.0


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


# The tunnelling transports, by their persisted/MCP name. Routing is handled on its own.
TUNNEL_TYPES = (ConnectionType.TUNNELING, ConnectionType.TUNNELING_TCP)
_CONNECTION_TYPE_NAMES: dict[str, ConnectionType] = {
    "tunneling": ConnectionType.TUNNELING,
    "tunneling_tcp": ConnectionType.TUNNELING_TCP,
    "routing": ConnectionType.ROUTING,
}


def parse_connection_type(name: str) -> ConnectionType | None:
    """The ``ConnectionType`` for an MCP name ("tunneling"/"tunneling_tcp"/"routing"), or None."""
    return _CONNECTION_TYPE_NAMES.get(name.strip().lower())


def gateway_label(gateway: GatewayDescriptor) -> str:
    """A discovered gateway as the lists show it: its name, else its individual address (a
    gateway may answer the search without a name), then its IP address."""
    primary = gateway.name.strip() or (
        str(gateway.individual_address) if gateway.individual_address else ""
    )
    return f"{primary}  ({gateway.ip_addr})" if primary else gateway.ip_addr


def usb_target_label(target: UsbTarget) -> str:
    """A KNX USB interface in the USB Interface setting: its name, and its serial number to tell
    identical interfaces apart."""
    if target.serial_number:
        return f"{target.name} ({target.serial_number})"
    return target.name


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


# The connection types as the Gateway menu names them.
_TYPE_LABELS: dict[ConnectionType, Callable[[], str]] = {
    ConnectionType.TUNNELING: lambda: S.CONN_TYPE_TUNNELING,
    ConnectionType.TUNNELING_TCP: lambda: S.CONN_TYPE_TCP_TUNNELING,
    ConnectionType.ROUTING: lambda: S.CONN_TYPE_ROUTING,
}


class ConnectionSession:
    """Live fields shared with the code opening and closing connections.

    An in-memory session needs a running loop supplied at construction for discovery.
    The editor supplies its own settings store, KNX scheduler and startup callbacks.
    """

    _discovery_session = 0
    _use_project_bus = False
    _configured: tuple[ConfiguredConnection, ...] = ()
    _ip_after_usb = False
    _attempt: ConnectAttempt | None = None

    def __init__(
        self, api: PluginAPI, *, loop: asyncio.AbstractEventLoop | None = None
    ) -> None:
        self._loop = loop
        self._api = api
        self._log = Logger(api.log, "connection")
        self._error_message: str | None = None
        self._controller_ip: str = _DEFAULT_CONTROLLER_IP
        self._connection_type: ConnectionType = ConnectionType.TUNNELING
        self._multicast_group: str = DEFAULT_MCAST_GRP
        # The gateway the user last connected to; preferred on startup auto-connect.
        self._preferred_gateway_ip: str | None = None
        # The KNX USB interface connected through instead of a gateway (None: a gateway).
        self._usb_target: UsbTarget | None = None
        self._usb_local_device = False
        self._usb_local_busy = False
        self._usb_domain_busy = False
        self._usb_address_busy = False
        # Whether the editor looks for interfaces at start and connects to one (Settings >
        # Connection); off, it connects only when the user asks. None until the user answered the
        # question of the first start.
        self._connect_at_startup: bool | None = True
        self._startup_question_due = False
        # This start only (``--no-connect``): no connection at start, whatever the setting says.
        self.skip_startup_connect = False
        # "Use the Project's Bus Connection" (Settings > Connection): the open project's backbone
        # Bus Connection (a KNXnet/IP tunnel) replaces the gateway set here while the project is
        # open. Set before the saved settings are read, which restore it.
        self._use_project_bus = False
        # Configured Connections: the interfaces entered by their address (see configured.py),
        # also set before the saved settings are read.
        self._configured: tuple[ConfiguredConnection, ...] = ()
        self._interface: ObservableKNXIPInterfaceThreaded | None = None
        # What the connected USB interface reported about itself.
        self._usb_info: USBInterfaceInfo | None = None
        # The KNX USB interfaces plugged in, as the last scan found them.
        self._usb_devices: list[USBDeviceInfo] = []
        self._gateway_info: GatewayDescriptor | None = None
        self._retry_on_credentials = False
        # Counts the connects and disconnects the user asked for; a reopen of an older one stops.
        self._session: int = 0
        # A search or gateway change cancels startup discovery without ending a reopen
        # between attempts, when the connection also reports ERROR.
        self._discovery_session = 0
        self._gateways: list[GatewayDescriptor] = []
        # A manually entered interface's TCP support, from a one-shot description probe: the endpoint
        # probed and its result (True/False, or None while unknown / still checking).
        self._manual_probe_ip = ""
        self._manual_tcp: bool | None = None
        self._scanning = False
        # One-shot re-scan after autostart found nothing: on macOS the first discovery triggers the
        # "Local Network" permission prompt and returns no gateways; a delayed retry picks them up
        # once the user has allowed it. Guarded so it fires at most once per autostart.
        self._autostart_retry_done = False

    @cached_property
    def controller(self) -> ConnectionController:
        return ConnectionController(self)

    def scan(self, auto_connect: bool = False) -> None:
        """Discover USB interfaces and gateways, optionally connecting at startup."""
        self.controller.scan(auto_connect)

    def save_settings(self) -> None:
        """Persist the session's settings when backed by a store."""

    def discovery_runner(self) -> Callable[[Coroutine[Any, Any, None]], None]:
        """Get the scheduler before marking a scan or probe as started."""
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("Connection discovery requires a running event loop")

        def submit(coro: Coroutine[Any, Any, None]) -> None:
            asyncio.run_coroutine_threadsafe(coro, loop)

        return submit

    def start_gateway(self, gateway: GatewayDescriptor) -> None:
        """Connect to the discovered gateway at startup when a connector is available."""

    def start_ip(self) -> None:
        """Connect to the fallback IP at startup when a connector is available."""

    def start_usb(self, device: USBDeviceInfo) -> None:
        """Connect to the saved USB interface at startup when a connector is available."""

    def tell(
        self, log: Callable[..., None], event: str, text: str, **fields: Any
    ) -> None:
        """Log ``event`` and tell the user ``text`` instead of the technical entry."""
        if self._api.connection.tell_user(text):
            fields["shown"] = TOLD
        log(event, **fields)

    @property
    def api(self) -> PluginAPI:
        return self._api

    @property
    def log(self) -> Logger:
        return self._log

    @property
    def error_message(self) -> str | None:
        return self._error_message

    @property
    def target_ip(self) -> str:
        return self._controller_ip

    @target_ip.setter
    def target_ip(self, value: str) -> None:
        self._controller_ip = value

    @property
    def transport(self) -> ConnectionType:
        return self._connection_type

    @transport.setter
    def transport(self, value: ConnectionType) -> None:
        self._connection_type = value

    @property
    def routing_group(self) -> str:
        return self._multicast_group

    @routing_group.setter
    def routing_group(self, value: str) -> None:
        self._multicast_group = value

    @property
    def preferred_gateway_ip(self) -> str | None:
        return self._preferred_gateway_ip

    @property
    def selected_usb(self) -> UsbTarget | None:
        return self._usb_target

    @selected_usb.setter
    def selected_usb(self, value: UsbTarget | None) -> None:
        self._usb_target = value

    @property
    def local_device_requested(self) -> bool:
        return self._usb_local_device

    @property
    def switching_local_device(self) -> bool:
        return self._usb_local_busy

    @property
    def writing_usb_domain(self) -> bool:
        return self._usb_domain_busy

    @property
    def writing_usb_address(self) -> bool:
        return self._usb_address_busy

    @property
    def connect_at_startup(self) -> bool | None:
        return self._connect_at_startup

    @property
    def startup_question_due(self) -> bool:
        return self._startup_question_due

    @startup_question_due.setter
    def startup_question_due(self, value: bool) -> None:
        self._startup_question_due = value

    @property
    def use_project_bus(self) -> bool:
        return self._use_project_bus

    @property
    def configured(self) -> tuple[ConfiguredConnection, ...]:
        return self._configured

    @configured.setter
    def configured(self, value: tuple[ConfiguredConnection, ...]) -> None:
        self._configured = value

    @property
    def interface(self) -> ObservableKNXIPInterfaceThreaded | None:
        return self._interface

    @property
    def last_usb_info(self) -> USBInterfaceInfo | None:
        return self._usb_info

    @property
    def found_usb(self) -> list[USBDeviceInfo]:
        return self._usb_devices

    @found_usb.setter
    def found_usb(self, value: list[USBDeviceInfo]) -> None:
        self._usb_devices = value

    @property
    def gateway_description(self) -> GatewayDescriptor | None:
        return self._gateway_info

    @property
    def retry_on_credentials(self) -> bool:
        return self._retry_on_credentials

    @property
    def session(self) -> int:
        return self._session

    @property
    def discovery_session(self) -> int:
        return self._discovery_session

    @discovery_session.setter
    def discovery_session(self, value: int) -> None:
        self._discovery_session = value

    @property
    def found_gateways(self) -> list[GatewayDescriptor]:
        return self._gateways

    @found_gateways.setter
    def found_gateways(self, value: list[GatewayDescriptor]) -> None:
        self._gateways = value

    @property
    def manual_probe_ip(self) -> str:
        return self._manual_probe_ip

    @manual_probe_ip.setter
    def manual_probe_ip(self, value: str) -> None:
        self._manual_probe_ip = value

    @property
    def manual_tcp(self) -> bool | None:
        return self._manual_tcp

    @manual_tcp.setter
    def manual_tcp(self, value: bool | None) -> None:
        self._manual_tcp = value

    @property
    def scan_running(self) -> bool:
        return self._scanning

    @scan_running.setter
    def scan_running(self, value: bool) -> None:
        self._scanning = value

    @property
    def autostart_retry_done(self) -> bool:
        return self._autostart_retry_done

    @autostart_retry_done.setter
    def autostart_retry_done(self, value: bool) -> None:
        self._autostart_retry_done = value

    @property
    def ip_after_usb(self) -> bool:
        return self._ip_after_usb

    @ip_after_usb.setter
    def ip_after_usb(self, value: bool) -> None:
        self._ip_after_usb = value

    @property
    def attempt(self) -> ConnectAttempt | None:
        return self._attempt


class ConnectionController:
    """Read and edit a connection, and discover interfaces without rendering a panel."""

    def __init__(self, session: ConnectionSession) -> None:
        self._live = session

    @property
    def state(self) -> ConnectionState:
        return self._live.api.connection.state

    @property
    def connected(self) -> bool:
        return self.state == ConnectionState.CONNECTED

    @property
    def connect_error(self) -> str | None:
        """Why the last connect failed, while the connection is in that state."""
        return self._live.error_message if self.state == ConnectionState.ERROR else None

    @property
    def controller_ip(self) -> str:
        return self._live.target_ip

    @property
    def multicast_group(self) -> str:
        return self._live.routing_group

    @property
    def is_routing(self) -> bool:
        return (
            self._live.selected_usb is None
            and self._live.transport == ConnectionType.ROUTING
        )

    @property
    def is_usb(self) -> bool:
        """Whether the connection goes through a KNX USB interface instead of a gateway."""
        return self._live.selected_usb is not None

    @property
    def usb_target(self) -> UsbTarget | None:
        """The KNX USB interface connected (or to connect) through, None for a gateway."""
        return self._live.selected_usb

    @property
    def usb_devices(self) -> list[USBDeviceInfo]:
        """The KNX USB interfaces found by the most recent scan."""
        return list(self._live.found_usb)

    @property
    def usb_info(self) -> USBInterfaceInfo | None:
        """What the connected KNX USB interface reported about itself, its bus connection as it
        is now."""
        if isinstance(self._live.interface, ObservableUSBInterfaceThreaded):
            return self._live.interface.usb_info() or self._live.last_usb_info
        return self._live.last_usb_info

    @property
    def local_device_chosen(self) -> bool:
        """Whether the connection goes through a KNX USB interface to its own device (local
        device access) instead of to the bus, as chosen."""
        return self._live.selected_usb is not None and self._live.local_device_requested

    @property
    def usb_local_device(self) -> bool:
        """The choice of local device access for USB connections (Settings > Connection)."""
        return self._live.local_device_requested

    @property
    def local_device_connected(self) -> bool:
        """Whether the open connection reaches only the USB interface's own device."""
        info = self.usb_info
        return (
            self.connected
            and self._live.selected_usb is not None
            and info is not None
            and info.transport_layer
        )

    @property
    def usb_local_busy(self) -> bool:
        """Whether the connection is being switched to or from local device access."""
        return self._live.switching_local_device

    @property
    def usb_address_busy(self) -> bool:
        """Whether the connected USB interface's individual address is being set."""
        return self._live.writing_usb_address

    @property
    def usb_domain_address_busy(self) -> bool:
        """Whether the connected USB interface's domain address is being set."""
        return self._live.writing_usb_domain

    @property
    def connection_type(self) -> str:
        """The configured transport as an MCP name: "tunneling", "tunneling_tcp", "routing" or
        "usb"."""
        if self._live.selected_usb is not None:
            return "usb"
        return connection_type_name(self._live.transport)

    @property
    def scanning(self) -> bool:
        """Whether a gateway discovery scan is currently running."""
        return self._live.scan_running

    @property
    def gateways(self) -> list[GatewayDescriptor]:
        """The gateways found by the most recent scan."""
        return list(self._live.found_gateways)

    @property
    def configured_connections(self) -> list[ConfiguredConnection]:
        """The configured connections (Gateway menu > Configured Connections…), in order."""
        return list(self._live.configured)

    def set_configured_connections(
        self, connections: Iterable[ConfiguredConnection]
    ) -> None:
        """Replace the configured connections, and keep them for the next start."""
        self._live.configured = tuple(connections)
        self._live.log.info("configured connections", count=len(self._live.configured))
        self._live.save_settings()

    def add_configured_connection(
        self, connection: ConfiguredConnection
    ) -> ConfiguredConnection:
        """Add a connection (an empty name: the next free default one); the one added. Raises
        ``ValueError`` for an address no interface can have."""
        error = host_error(connection.host)
        if error is not None:
            raise ValueError(error)
        if not connection.name:
            connection = replace(
                connection,
                name=unique_name(
                    S.CONFIGURED_DEFAULT_NAME,
                    (c.name for c in self._live.configured),
                ),
            )
        self.set_configured_connections([*self._live.configured, connection])
        return connection

    def project_connection(self) -> ConfiguredConnection | None:
        """The open project's connection: its backbone's Bus Connection, when that is a
        KNXnet/IP tunnel; None otherwise."""
        project = self._live.api.project
        bus = project.backbone_bus_connection() if project.is_open else None
        return parse_parameter(bus[0]) if bus is not None else None

    def set_project_connection(self, connection: ConfiguredConnection | None) -> None:
        """Make ``connection`` the open project's connection (its backbone's Bus Connection;
        None: Automatic), one undo step."""
        if not self._live.api.project.is_open:
            return
        self._live.api.project.set_backbone_bus_connection(
            connection.to_parameter() if connection is not None else ""
        )

    def tunnel_type_of(self, connection: ConfiguredConnection) -> ConnectionType:
        """The tunnelling a configured connection uses: its protocol; for Automatic TCP when a
        discovered gateway at its address offers it, else UDP."""
        if connection.protocol == "Tcp":
            return ConnectionType.TUNNELING_TCP
        if connection.protocol == "Udp":
            return ConnectionType.TUNNELING
        gateway = next(
            (
                g
                for g in self._live.found_gateways
                if g.ip_addr == connection.host and g.port == connection.port
            ),
            None,
        )
        if gateway is not None and gateway.supports_tunnelling_tcp:
            return ConnectionType.TUNNELING_TCP
        return ConnectionType.TUNNELING

    def matches_configured(self, connection: ConfiguredConnection) -> bool:
        """Automatic accepts either open tunnel transport, even if the scan has changed."""
        transport = (
            None if connection.protocol == "Auto" else self.tunnel_type_of(connection)
        )
        return self._live.api.connection.connected_to_tunnel(
            connection.host, connection.port, transport
        )

    def matches_settings(self) -> bool:
        """Whether the next connection would use the open interface and transport."""
        link = self._live.api.connection.link_info
        return (
            link is not None
            and not self._live.ip_after_usb
            and link.target == self.link_info().target
        )

    def configure(
        self,
        controller_ip: str,
        multicast_group: str,
        routing: bool,
        *,
        connection_type: ConnectionType | None = None,
    ) -> str:
        """Persist the next connection settings and return the transport name. ``connection_type``
        sets the transport directly; without it, ``routing`` chooses routing or UDP tunnelling."""
        self._live.discovery_session += 1
        # Keep the live USB target available for its operations until it closes.
        self._live.ip_after_usb = (
            self._live.selected_usb is not None and self.connection_open
        )
        if not self._live.ip_after_usb:
            self._live.selected_usb = None
        self._live.target_ip = controller_ip.strip() or self._live.target_ip
        self._live.routing_group = multicast_group.strip() or self._live.routing_group
        self._live.transport = connection_type or (
            ConnectionType.ROUTING if routing else ConnectionType.TUNNELING
        )
        self._live.save_settings()
        self._live.log.info(
            "connection settings saved",
            controller_ip=self._live.target_ip,
            connection_type=self._live.transport.name.lower(),
        )
        return connection_type_name(self._live.transport)

    @property
    def failed_attempt(self) -> ConnectAttempt | None:
        """The attempt Retry repeats: the last one, while the connection is failed."""
        return self._live.attempt if self.state == ConnectionState.ERROR else None

    def configured_now(self, attempt: ConnectAttempt) -> ConfiguredConnection | None:
        """The configured connection (or the project's) ``attempt`` was made from as it is now;
        None when it is gone or leads to another interface."""
        before = attempt.configured
        if before is None:
            return None
        if attempt.of_project:
            project = self.project_connection() if self._live.use_project_bus else None
            known = [project] if project is not None else []
        else:
            known = [c for c in self._live.configured if c.same_interface(before)]
            # Several may lead to the same interface.
            known.sort(key=lambda c: (c != before, c.name != before.name))
        return next((c for c in known if c.same_interface(before)), None)

    @property
    def retry_target(self) -> str | None:
        """What Retry connects to, as the Gateway menu names it; None while nothing failed."""
        attempt = self.failed_attempt
        if attempt is None:
            return None
        if attempt.usb_target is not None:
            return usb_target_label(attempt.usb_target)
        connection_type = attempt.connection_type
        if attempt.configured is not None:
            configured = self.configured_now(attempt) or attempt.configured
            connection_type = self.retry_type(attempt)
            where = connection_label(configured)
            if configured.protocol != "Auto":
                return where  # which names the protocol
        elif attempt.gateway is not None:
            where = gateway_label(attempt.gateway)
        elif connection_type == ConnectionType.ROUTING:
            where = attempt.multicast_group
        else:
            where = attempt.controller_ip
        return f"{where}, {_TYPE_LABELS[connection_type]()}"

    def retry_type(self, attempt: ConnectAttempt) -> ConnectionType:
        """The connection type Retry uses: the one that failed, unless the protocol of the
        configured connection was changed since."""
        now = self.configured_now(attempt)
        if (
            now is None
            or attempt.configured is None
            or now.protocol == attempt.configured.protocol
        ):
            return attempt.connection_type
        return self.tunnel_type_of(now)

    @property
    def retry_refusal(self) -> str | None:
        """Why Retry cannot try again what failed; None when it can."""
        attempt = self.failed_attempt
        if (
            attempt is None
            or attempt.configured is None
            or self.configured_now(attempt) is not None
        ):
            return None
        return S.RETRY_PROJECT_GONE if attempt.of_project else S.RETRY_CONFIGURED_GONE

    def link_info(self) -> LinkInfo:
        """How the open connection is described in recordings."""
        if self._live.selected_usb is not None:
            usb = self.usb_info
            return LinkInfo(
                name=self._live.selected_usb.name,
                host=usb.device.path.decode(errors="replace")
                if usb is not None
                else "",
                port=0,
                connector="Usb",
                medium="Rf" if usb is not None and usb.medium is KNXMedium.RF else "Tp",
                local_device=(
                    str(usb.individual_address or "")
                    if usb is not None and usb.transport_layer
                    else None
                ),
            )
        name = ""
        if (
            self._live.gateway_description is not None
            and self._live.gateway_description.name
        ):
            name = "".join(
                c for c in self._live.gateway_description.name if c.isprintable()
            ).strip()
        if self._live.transport == ConnectionType.ROUTING:
            return LinkInfo(
                name=name or "IP Routing",
                host=self._live.routing_group,
                port=DEFAULT_GATEWAY_PORT,
                connector="IpRouting",
            )
        host, port = self.endpoint()
        return LinkInfo(
            name=name or "IP Tunneling",
            host=host,
            port=port,
            connector="IpTunneling",
            protocol=(
                "Tcp" if self._live.transport == ConnectionType.TUNNELING_TCP else "Udp"
            ),
        )

    def endpoint(self) -> tuple[str, int]:
        """The host and port of the tunnelling interface: the controller address as entered,
        ``host`` (port 3671) or ``host:port``."""
        return split_endpoint(self._live.target_ip)

    @property
    def discovery_context(self) -> tuple[int, int]:
        """A new connection or a new gateway choice supersedes startup discovery."""
        return self._live.session, self._live.discovery_session

    def scan(self, auto_connect: bool = False) -> None:
        """Discover USB interfaces and gateways, optionally connecting at startup."""
        if self._live.scan_running:
            return
        submit = self._live.discovery_runner()
        if not auto_connect:
            self._live.discovery_session += 1
        self._live.scan_running = True
        submit(self.scan_async(auto_connect))

    def autostart(self) -> None:
        """Discover gateways at startup and connect to the preferred (last-used) or first one,
        unless the connection at startup is turned off (the setting, or ``--no-connect``): then
        nothing is searched or connected until the user asks. On the first start the user is asked
        first."""
        if self.startup_question_open:
            self._live.log.info("no connection at startup", reason="not answered yet")
            self._live.startup_question_due = True
            return
        if not self._live.connect_at_startup or self._live.skip_startup_connect:
            self._live.log.info(
                "no connection at startup",
                reason="command line" if self._live.skip_startup_connect else "setting",
            )
            return
        if (
            self.state != ConnectionState.DISCONNECTED
            or self._live.api.connection.busmonitor_active
        ):
            return
        self._live.log.info("auto-discovering gateways")
        self._live.scan(auto_connect=True)

    @property
    def startup_question_open(self) -> bool:
        """Whether the user still has to answer if the editor connects at startup: on the first
        start, and on later ones until it is answered. Not with ``--no-connect``."""
        return (
            self._live.connect_at_startup is None
            and not self._live.skip_startup_connect
        )

    async def autostart_after_scan(self, context: tuple[int, int]) -> None:
        """Connect once the search that runs already has ended, unless the user chose another
        connection meanwhile."""
        while self._live.scan_running:
            await asyncio.sleep(0.1)
        if context == self.discovery_context:
            self.autostart()

    async def scan_async(
        self,
        auto_connect: bool = False,
        *,
        connect_from: ConnectionState = ConnectionState.DISCONNECTED,
    ) -> None:
        context = self.discovery_context
        try:
            self._live.found_usb = await search_usb_interfaces(
                lambda error: self._live.log.debug(
                    "USB interface search failed", error=str(error)
                )
            )
            for device in self._live.found_usb:
                self._live.log.debug(
                    "USB interface found",
                    name=usb_device_name(device),
                    serial_number=device.serial_number,
                )
            if (
                auto_connect
                and self.discovery_context == context
                and self._live.selected_usb is not None
            ):
                # The last connection went through a USB interface: only that one is
                # connected at startup, a gateway is not chosen in its place.
                auto_connect = False
                self._autostart_usb(self._live.selected_usb)
            addresses = scan_addresses()
            self._live.found_gateways = await search_gateways(
                3.0,
                addresses,
                lambda error: self._live.log.debug(
                    "gateway search failed", error=str(error)
                ),
            )
            self._live.log.info(
                "gateway scan complete",
                found=len(self._live.found_gateways),
                addresses=",".join(addresses),
            )
            for g in self._live.found_gateways:
                self._live.log.debug(
                    "gateway found",
                    name=g.name,
                    ip=g.ip_addr,
                    knx_address=str(g.individual_address or ""),
                )
            if not auto_connect or self.discovery_context != context:
                return
            if self.state != connect_from:
                return
            target = startup_gateway(
                self._live.found_gateways, self._live.preferred_gateway_ip
            )
            if target is not None:
                if not self._live.api.connection.busmonitor_active:
                    self._live.log.info(
                        "auto-connecting gateway",
                        name=target.name,
                        ip=target.ip_addr,
                        preferred=target.ip_addr == self._live.preferred_gateway_ip,
                    )
                    self._live.start_gateway(target)
                return

            self._live.tell(
                self._live.log.warning,
                "no gateways found on the network",
                S.NO_INTERFACE_FOUND,
            )
            address = fallback_ip(
                preferred_ip=self._live.preferred_gateway_ip,
                controller_ip=self._live.target_ip,
            )
            retry_from = ConnectionState.DISCONNECTED
            if address and not self._live.api.connection.busmonitor_active:
                self._live.log.info(
                    "no gateways discovered, trying configured IP",
                    ip=without_credentials(address),
                )
                self._live.target_ip = address
                self._live.start_ip()
                retry_from = ConnectionState.ERROR
            # On macOS the first search may only trigger the Local Network prompt.
            # The fallback starts synchronously but can still fail during the delay.
            if not self._live.autostart_retry_done:
                submit = self._live.discovery_runner()
                self._live.autostart_retry_done = True
                submit(
                    self._delayed_rescan(
                        _AUTOSTART_RETRY_SECONDS, self.discovery_context, retry_from
                    )
                )
        except Exception as e:
            self._live.tell(
                self._live.log.error,
                "gateway scan failed",
                S.SCAN_FAILED.format(error=str(e) or type(e).__name__),
                error=f"{type(e).__name__}: {e}",
            )
        finally:
            self._live.scan_running = False

    def _autostart_usb(self, target: UsbTarget) -> None:
        """Connect the USB interface last used at startup, when it is plugged in."""
        device = next((d for d in self._live.found_usb if target.matches(d)), None)
        if device is None:
            self._live.tell(
                self._live.log.warning,
                "USB interface not plugged in",
                S.USB_NOT_PLUGGED_IN.format(interface=target.label),
                interface=target.label,
            )
            return
        if (
            self.state != ConnectionState.DISCONNECTED
            or self._live.api.connection.busmonitor_active
        ):
            return
        self._live.log.info("auto-connecting USB interface", interface=target.label)
        self._live.start_usb(device)

    async def _delayed_rescan(
        self, delay: float, context: tuple[int, int], retry_from: ConnectionState
    ) -> None:
        """Retry an empty startup scan once, unless the user chose another connection."""
        await asyncio.sleep(delay)
        if (
            context != self.discovery_context
            or self._live.scan_running
            or self._live.api.connection.busmonitor_active
        ):
            return
        # A secure gateway waiting for the project's credentials also reports ERROR.
        if self.state != retry_from or self._live.retry_on_credentials:
            return
        self._live.log.info("retrying gateway discovery after delay", delay=delay)
        self._live.scan_running = True
        await self.scan_async(auto_connect=True, connect_from=retry_from)

    @property
    def connection_open(self) -> bool:
        return not self.state.can_connect

    def manual_tcp_support(self) -> bool | None:
        """Whether the manually entered interface supports TCP tunnelling: True/False from a
        matching discovered gateway or a finished probe, None while unknown (not yet probed or the
        device did not answer)."""
        endpoint = self._live.target_ip.strip()
        if not endpoint:
            return None
        host = split_endpoint(endpoint)[0]
        for gateway in self._live.found_gateways:
            if gateway.ip_addr == host:
                return gateway.supports_tunnelling_tcp
        return self._live.manual_tcp if endpoint == self._live.manual_probe_ip else None

    def maybe_probe_manual(self, editing: bool) -> None:
        """Probe the manually entered interface's capabilities once it is settled (not mid-edit),
        so the TCP option can hide for a v1 device. Discovered gateways are authoritative and need
        no probe."""
        endpoint = self._live.target_ip.strip()
        if editing or not endpoint or endpoint == self._live.manual_probe_ip:
            return
        host = split_endpoint(endpoint)[0]
        if any(gateway.ip_addr == host for gateway in self._live.found_gateways):
            return
        submit = self._live.discovery_runner()
        self._live.manual_probe_ip = endpoint
        self._live.manual_tcp = None
        submit(self._probe_manual_tcp(endpoint))

    async def _probe_manual_tcp(self, endpoint: str) -> None:
        host, port = split_endpoint(endpoint)
        supported: bool | None = None
        try:
            description = await request_description(host, port)
            supported = description.supports_tunnelling_tcp
        except Exception as err:
            self._live.log.debug(
                "manual interface description unavailable",
                endpoint=endpoint,
                error=f"{type(err).__name__}: {err}",
            )
        if self._live.manual_probe_ip == endpoint:
            self._live.manual_tcp = supported

    def offered_transports(self) -> list[tuple[ConnectionType, str]]:
        """The connection types the connected gateway offers, with their labels."""
        gateway = self._live.gateway_description
        if gateway is None:
            return []
        transports: list[tuple[ConnectionType, str]] = []
        if gateway.supports_tunnelling_tcp:
            transports.append((ConnectionType.TUNNELING_TCP, S.CONN_TYPE_TCP_TUNNELING))
        if gateway.supports_tunnelling:
            transports.append((ConnectionType.TUNNELING, S.CONN_TYPE_TUNNELING))
        if gateway.supports_routing:
            transports.append((ConnectionType.ROUTING, S.CONN_TYPE_ROUTING))
        return transports

    @property
    def gateway_info(self) -> GatewayDescriptor | None:
        """The description of the gateway connected to, while connected over KNXnet/IP."""
        return self._live.gateway_description
