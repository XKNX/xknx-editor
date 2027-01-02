"""The live KNX connection and its lifecycle, shared by the window and MCP."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import threading
import time
from collections.abc import Callable, Coroutine, Iterable
from concurrent.futures import Future
from dataclasses import replace
from functools import cached_property
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from xknx import XKNX
from xknx.core.connection_state import XknxConnectionState
from xknx.exceptions import (
    CommunicationError,
    CouldNotParseAddress,
    RequestResponseError,
)
from xknx.io.connection import ConnectionConfig, ConnectionType, SecureConfig
from xknx.io.const import DEFAULT_MCAST_GRP
from xknx.io.gateway_scanner import GatewayDescriptor
from xknx.io.self_description import request_description
from xknx.knxip.knxip_enum import KNXMedium
from xknx.telegram import IndividualAddress

from xknxeditor.app.cemi_diagnostics import DiagnosticCEMIHandler
from xknxeditor.app.error_text import without_credentials
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.connection import bus_settings, settings_store
from xknxeditor.app.plugins.connection.attempt import ConnectAttempt
from xknxeditor.app.plugins.connection.busmonitor import (
    BusmonitorConnection,
    rejection_reason,
)
from xknxeditor.app.plugins.connection.configured import (
    ConfiguredConnection,
    parse_parameter,
)
from xknxeditor.app.plugins.connection.connect_errors import connect_failure_reason
from xknxeditor.app.plugins.connection.controller import (
    TUNNEL_TYPES,
    ConnectionController,
    connection_type_name,
    parse_connection_type,
)
from xknxeditor.app.plugins.connection.discovery import (
    DEFAULT_CONTROLLER_IP as _DEFAULT_CONTROLLER_IP,
)
from xknxeditor.app.plugins.connection.discovery import (
    default_transport,
    find_by_serial,
    join_endpoint,
    split_endpoint,
)
from xknxeditor.app.plugins.connection.interface import (
    ObservableKNXIPInterfaceThreaded,
    interface_apdu_limit,
)
from xknxeditor.app.plugins.connection.ip_server import (
    IpServer,
    IpServerSettings,
    OpenTunnel,
    check_tunnel_addresses,
    suggest_tunnel_addresses,
    valid_port,
)
from xknxeditor.app.plugins.connection.messages import S
from xknxeditor.app.plugins.connection.secured import (
    SECURED_TYPES,
    SecuredInterfaces,
    UnsecuredConnectionError,
    check_unsecured,
    routing_key,
    secured_keys,
    tunnel_key,
)
from xknxeditor.app.plugins.connection.service import (
    LOG_ONLY,
    SHOWN_IN_WINDOW,
    BusmonitorState,
    ConnectionState,
    LinkInfo,
    LocalDevice,
    SecureTunnel,
)
from xknxeditor.app.plugins.connection.usb import (
    ObservableUSBInterfaceThreaded,
    UsbBusmonitorConnection,
    UsbTarget,
    cancel_hidapi_atexit,
    emi_type_name,
    mask_version_text,
    medium_name,
    parse_rf_domain_address,
    rf_domain_address_text,
    search_usb_interfaces,
    supported_emi_type_names,
)
from xknxeditor.app.plugins.connection.write_guard import (
    parse_protected_entry,
    protected_patterns,
    set_protected,
)
from xknxeditor.app.plugins.connection.xknx_usb import (
    USBDeviceInfo,
    USBInterfaceInfo,
)
from xknxeditor.download.timeouts import bus_timeouts, set_bus_timeouts

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue

# Seconds between the attempts to reopen a lost connection.
_REOPEN_SECONDS = 5.0
# How long the end of the editor waits for the interface to confirm that it is disconnected.
_SHUTDOWN_SECONDS = 3.0
# How long a lost connection is left to xknx's own in-place auto-reconnect before a full
# teardown and reconnect is forced (the recovery a manual disconnect/connect does). xknx retries
# every few seconds; a wedged tunnel (e.g. after a heartbeat timeout) never recovers on its own.
_RECONNECT_GRACE_SECONDS = 20.0
# How often an interface that was just downloaded is asked what connection it requires.
_REOPEN_ATTEMPTS = 12
# Seconds between the checks whether the credentials an interface requires are available now.
_CREDENTIALS_CHECK_SECONDS = 2.0


class MissingCredentialsError(ConnectionError):
    """The interface requires KNX IP Secure, and neither the project nor a keyring has the
    credentials. ``interface`` is what the user can allow without it (see ``secured_keys``), None
    when it cannot be connected otherwise."""

    def __init__(
        self,
        gateway: GatewayDescriptor | None,
        interface: str | None = None,
        reason: str | None = None,
    ) -> None:
        super().__init__(reason or S.CONNECT_SECURE_NO_CREDENTIALS)
        self.gateway = gateway
        self.interface = interface


# The connection settings a connection through another interface replaces while it is open:
# the gateway's address, the connection type, the scanned gateway, the routing multicast group
# and the USB interface.
_KeptSettings = tuple[
    str, ConnectionType, "GatewayDescriptor | None", str, "UsbTarget | None"
]


class _OperationConnector:
    """The connection session as the connection service's ``OperationConnector``."""

    def __init__(self, session: ConnectionSession) -> None:
        self._session = session

    def open(self) -> Future[None]:
        return self._session.open_for_operation()

    def release(self) -> None:
        self._session.release_operation()

    def opened_for_operations(self) -> bool:
        return self._session.opened_for_operations

    def submit(self, fn: Callable[[], None]) -> None:
        self._session.on_main_thread(fn)


class ConnectionSession:
    """Manage the live KNX connection shared by the UI thread and the KNX-Async loop."""

    _discovery_session = 0
    _connect_at_startup: bool | None = None
    skip_startup_connect = False
    # The discovery context of the start's search while it may still connect; None without one.
    _startup_search: tuple[int, int] | None = None
    # The user connected during that search, before the project was open.
    _chosen_during_startup = False
    _use_project_bus = False
    _configured: tuple[ConfiguredConnection, ...] = ()
    _ip_after_usb = False
    _attempt: ConnectAttempt | None = None

    # Set in __init__ (see there); the class has them for a session made without it (tests).
    _persist_settings = False
    _use_knx_loop = False
    _scanning = False
    _reopen_when_idle = False
    # While a lost connection is opened anew: the session and, by target, the failures logged.
    _reopen_failures: tuple[int, dict[str, set[str]]] | None = None
    disconnect_asked = False
    _operation_open = False
    _operation_pending: Future[None] | None = None
    _operation_asked = False
    _operation_restore: _KeptSettings | None = None
    _project_bus_seen: tuple[int, int] | None = None
    _project_bus: tuple[str, ConnectionType] | None = None
    _project_restore: _KeptSettings | None = None
    _start_restore: _KeptSettings | None = None
    _interface: ObservableKNXIPInterfaceThreaded | None = None
    _usb_opened: UsbTarget | None = None
    _opening: asyncio.Task[None] | None = None
    _busmonitor_task: asyncio.Task[None] | None = None
    _busmonitor_restores = True
    _shutting_down = False
    _chosen_configured: ConfiguredConnection | None = None
    _project_configured: ConfiguredConnection | None = None
    # The interfaces secured before (see secured.py), and the one the last connect was refused
    # to because the connection would not be secured any more. Whether that is one of the
    # ``select_failures`` of the waiting operations.
    _secured_interfaces: SecuredInterfaces = MappingProxyType({})
    _unsecured_refused: str | None = None
    select_unsecured_refused = False
    # The interface (its key) downloaded here without KNX IP Secure, see _note_downloaded.
    _downloaded_unsecured: str | None = None

    def __init__(
        self,
        api: PluginAPI,
        *,
        loop: asyncio.AbstractEventLoop | None = None,
        persist_settings: bool = False,
        connect_unasked: bool = False,
    ) -> None:
        self._connect_unasked = connect_unasked
        self._loop = loop
        self._api = api
        self._log = Logger(api.log, "connection")
        self._error_message: str | None = None
        self._controller_ip: str = _DEFAULT_CONTROLLER_IP
        self._connection_type: ConnectionType = ConnectionType.TUNNELING
        self._multicast_group: str = DEFAULT_MCAST_GRP
        # What the start connects to: the interface used last (``host`` or ``host:port``), else
        # the found one clicked last (its address), else the first one found.
        self._last_interface: str | None = None
        self._preferred_gateway_ip: str | None = None
        # The KNX USB interface connected through instead of a gateway (None: a gateway).
        self._usb_target: UsbTarget | None = None
        # The one the connection was last opened with. The settings can name another one by then.
        self._usb_opened: UsbTarget | None = None
        self._usb_local_device = False
        self._usb_local_busy = False
        self._usb_domain_busy = False
        self._usb_address_busy = False
        self.usb_address_checking = False
        self.usb_address_error: str | None = None
        self.usb_address_free: tuple[str, bool] | None = None
        self.usb_domain_error: str | None = None
        self.usb_local_error: str | None = None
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

        self._selected_gateway: GatewayDescriptor | None = None
        # The individual addresses of the USB interfaces that forget theirs when unplugged
        # (UsbTarget.keeps_address), by UsbTarget.key: set again on connect.
        self._usb_addresses: dict[str, str] = {}
        self._usb_address_write: IndividualAddress | None = None
        self._ip_settings = IpServerSettings()
        self._ip_server = IpServer()
        self._ip_busy = False
        # Block Bus Writes as stored (Settings > Connection), and this start only
        # (``--no-bus-writes``), which keeps it on whatever the setting says.
        self._block_bus_writes_setting = False
        self.block_bus_writes_forced = False

        self._xknx: XKNX | None = None
        self._async_loop: asyncio.AbstractEventLoop | None = None
        self._async_thread: threading.Thread | None = None
        # Unregisters the lost/re-established callback of the open connection.
        self._unregister_link_state: Callable[[], None] | None = None
        # The configuration of the open connection, and whether its link is up.
        self._config: ConnectionConfig | None = None
        self._link_up = False
        # The connection being opened, until it is open or has failed; closing cancels it.
        self._opening = None
        # Held while a connection is closed: who else closes it waits for the end.
        self._closing = asyncio.Lock()
        # The last attempt to connect, for Retry when it failed; and the configured connection
        # the user chose, and the project's connection in use, to tell what it was made from.
        self._attempt = None
        self._chosen_configured = None
        self._project_configured = None
        self._watching_lost = False
        # When the link first went down in the current outage (reset on reconnect), so the grace
        # before a forced reconnect is measured per outage, not from the first ever loss.
        self._lost_since: float | None = None
        # The interface a connection failed to for missing credentials, and the next check.
        self._awaiting_credentials: GatewayDescriptor | None = None
        self._credentials_check_at = 0.0
        # The connection made at startup: missing credentials are no error while no project has
        # opened yet (the one being opened may have them). The error then waits for a project.
        self._startup_connect = False
        # The tunnel user the interface took for a tunnelling address in this session, by
        # (interface address, tunnel address): some interfaces hand out tunnels shifted against
        # the project's users.
        self._tunnel_users: dict[tuple[str, str], int] = {}
        self._credentials_error: str | None = None
        self._reopen_failures = None
        # The bus monitor connection while it runs (the normal connection is closed then).
        self._busmonitor: BusmonitorConnection | UsbBusmonitorConnection | None = None
        # What the connection's Data Secure tables were built from (see _data_secure_stamp).
        self._data_secure_seen: tuple[int, ...] | None = None

        # A connection opened for online operations while none was open: through the backbone's
        # Bus Connection, else the one chosen in "Select Connection". How many operations use
        # it, whether it is open, the open() all of them wait for, whether one was opened or the
        # user asked for it (until then they wait for the connection being opened or closed), the
        # connection settings it replaces while it is open, the name it is opened as, and the
        # failed attempts.
        self._operation_users = 0
        self._operation_open = False
        self._operation_pending: Future[None] | None = None
        self._operation_asked = False
        self._operation_restore: _KeptSettings | None = None
        # Changed connection settings wait for the running bus operation before the open
        # connection opens anew with them.
        self._reopen_when_idle = False
        # Disconnect was chosen while bus operations run: the user is asked first.
        self.disconnect_asked = False
        # The project state "Use the Project's Bus Connection" was last looked at for
        # (generation, revision), the tunnel applied (host, connection type) and the settings it
        # replaces. The setting itself is read with the saved settings above.
        self._project_bus_seen: tuple[int, int] | None = None
        self._project_bus: tuple[str, ConnectionType] | None = None
        self._project_restore: _KeptSettings | None = None
        self._operation_name = ""
        self.select_open = False
        self.select_failures: list[tuple[str, str]] = []
        self._persist_settings = False
        if persist_settings:
            self.load_settings()

    def load_settings(self) -> None:
        """Restore the editor's settings and save subsequent changes."""
        self._persist_settings = True
        self._load_saved_settings()

    def set_dialogs(
        self,
        select_connection: Callable[[], None],
        operation_status: Callable[[ProgramQueue], str],
    ) -> None:
        """Use the window to select a connection and describe the running operation."""
        self._select_connection = select_connection
        self._operation_status_text = operation_status
        # Only a host that can ask for a connection can offer to open one for an operation.
        self._api.connection.operation_connector = _OperationConnector(self)

    def bind_service(self) -> None:
        """Handle the editor's connection requests on the KNX loop."""
        self._use_knx_loop = True
        api = self._api
        api.connection.set_busmonitor_controller(
            start=self.start_busmonitor,
            stop=self.stop_busmonitor,
            supported=lambda: not self.is_routing and not self.local_device_chosen,
            local_device=lambda: self.local_device_chosen,
            operation=lambda: self.operation_on_connection,
        )
        api.connection.set_reopen_controller(self.reopen)
        api.connection.set_local_address_writer(self._start_usb_address_write)
        api.connection.set_device_ip_finder(
            lambda serial: asyncio.run_coroutine_threadsafe(
                find_by_serial(serial), self._ensure_async_loop()
            )
        )

    @cached_property
    def controller(self) -> ConnectionController:
        return ConnectionController(self)

    def scan(self, auto_connect: bool = False) -> None:
        """Discover USB interfaces and gateways, optionally connecting at startup."""
        self.controller.scan(auto_connect)

    def save_settings(self) -> None:
        """Save the current connection settings to disk when persistence is enabled."""
        if self._persist_settings:
            self._save_current_settings()

    def _load_saved_settings(self) -> None:
        settings = settings_store.load()
        self._controller_ip = settings.controller_ip
        self._multicast_group = settings.multicast_group
        self._connection_type = settings.connection_type
        self._last_interface = settings.last_interface
        self._preferred_gateway_ip = settings.preferred_gateway_ip
        self._usb_target = settings.usb_target
        self._usb_addresses = settings.usb_addresses
        self._usb_local_device = settings.usb_local_device
        self._ip_settings = settings.ip_settings
        self._api.connection.use_serial_number = settings.use_serial_number
        self._connect_at_startup = settings.connect_at_startup
        if self._connect_at_startup is None and self._connect_unasked:
            self._connect_at_startup = True
        self._use_project_bus = settings.use_project_bus
        self._configured = settings.configured
        self._secured_interfaces = settings.secured_interfaces
        self._block_bus_writes_setting = settings.block_bus_writes
        self._apply_block_bus_writes()
        self._load_protected(settings.protected_group_addresses)
        set_bus_timeouts(settings.timeouts)

    def _save_current_settings(self) -> None:
        # The settings of their own, not those a connection through the project's Bus
        # Connection or one opened for operations puts in place while it is open, nor those of
        # an interface the start took because the one chosen last did not answer.
        kept = self._start_restore or self._project_restore or self._operation_restore
        if kept is not None:
            controller_ip, connection_type, _gateway, multicast_group, usb_target = kept
        else:
            controller_ip, connection_type, multicast_group, usb_target = (
                self._controller_ip,
                self._connection_type,
                self._multicast_group,
                None if self._ip_after_usb else self._usb_target,
            )
        settings_store.save(
            settings_store.ConnectionSettings(
                controller_ip=controller_ip,
                multicast_group=multicast_group,
                connection_type=connection_type,
                last_interface=self._last_interface,
                preferred_gateway_ip=self._preferred_gateway_ip,
                usb_target=usb_target,
                usb_addresses=self._usb_addresses,
                usb_local_device=self._usb_local_device,
                ip_settings=self._ip_settings,
                use_serial_number=self._api.connection.use_serial_number,
                connect_at_startup=self._connect_at_startup,
                use_project_bus=self._use_project_bus,
                configured=self._configured,
                secured_interfaces=dict(self._secured_interfaces),
                block_bus_writes=self._block_bus_writes_setting,
                protected_group_addresses=" ".join(protected_patterns()),
                timeouts=bus_timeouts(),
            )
        )

    @property
    def _connection_open(self) -> bool:
        """See :attr:`ConnectionController.connection_open`."""
        return self.controller.connection_open

    def set_connection_type_name(self, value: object) -> None:
        """Set the stored transport from an MCP name ("tunneling"/"tunneling_tcp"/"routing" or
        "usb": the stored KNX USB interface, else the first one found). An open gateway connection
        opens anew with it (see ``_reopen_with_settings``); the USB interface takes effect on the
        next connect. Nothing changes while the connection is open through another kind of
        interface. While the project's Bus Connection or a connection opened for operations is in
        use, the choice is kept for afterwards."""
        name = str(value).strip().lower()
        kept = self._kept_settings
        if name == "usb":
            if self.usb_target_setting is not None or not self._usb_devices:
                return
            if kept is not None:
                self._keep_usb_target(kept, UsbTarget.of(self._usb_devices[0]))
                return
            if self._connection_open:
                return
            self._take_back_chosen_settings()
            self._usb_target = UsbTarget.of(self._usb_devices[0])
            self.save_settings()
            return
        connection_type = parse_connection_type(name)
        if connection_type is None:
            return
        if kept is not None:
            if name != self.connection_type_setting:
                self._replace_kept_settings(
                    (kept[0], connection_type, *kept[2:4], None)
                )
                self._change_chosen_type(connection_type)
                self.save_settings()
            return
        if self._usb_target is not None:
            if self._connection_open:
                return
            self._usb_target = None
        elif connection_type == self._connection_type:
            return
        self._choose_connection_type(connection_type)
        self.save_settings()
        self._reopen_with_settings()

    def usb_interface_targets(self) -> list[UsbTarget]:
        """The KNX USB interfaces the USB Interface setting offers: the stored one, then those the
        last scan found."""
        targets: list[UsbTarget] = []
        stored = self.usb_target_setting
        if stored is not None:
            targets.append(stored)
        for device in self._usb_devices:
            target = UsbTarget.of(device)
            if all(target.key != known.key for known in targets):
                targets.append(target)
        return targets

    def set_usb_interface_key(self, value: object) -> None:
        """Store the KNX USB interface with the key ``value`` (see ``UsbTarget.key``) for the
        next connect; nothing changes while a connection is open, except that while the project's
        Bus Connection or a connection opened for operations is in use, it is kept for
        afterwards."""
        kept = self._kept_settings
        if kept is None and self._connection_open:
            return
        key = str(value).strip()
        target = next(
            (t for t in self.usb_interface_targets() if t.key == key),
            None,
        )
        if target is None or target == self.usb_target_setting:
            return
        if kept is not None:
            self._keep_usb_target(kept, target)
            return
        self._usb_target = target
        self.save_settings()

    def set_usb_local_device_setting(self, value: object) -> None:
        """Store the choice of local device access for the next connect; nothing changes while
        a connection is open (the USB Interface dialog switches that one)."""
        if self._connection_open or bool(value) == self._usb_local_device:
            return
        self._usb_local_device = bool(value)
        self.save_settings()

    @property
    def _kept_settings(self) -> _KeptSettings | None:
        """The settings chosen here while the project's Bus Connection or a connection opened for
        operations is in use in their place; None when they are the ones in use."""
        return self._project_restore or self._operation_restore

    def _replace_kept_settings(self, changed: _KeptSettings) -> None:
        """Change the settings that return after the connection in use (``_kept_settings``)."""
        if self._project_restore is not None:
            self._project_restore = changed
        else:
            self._operation_restore = changed

    def _keep_usb_target(self, kept: _KeptSettings, target: UsbTarget) -> None:
        """Save the USB interface ``target`` for after the connection in use, with the gateway
        the user chose, not one the start took in its place."""
        chosen, self._start_restore = self._start_restore or kept, None
        self._replace_kept_settings((*chosen[:4], target))
        self.save_settings()

    @property
    def settings_kept(self) -> bool:
        """Whether the connection in use is not the one set here, whose settings can be changed
        for afterwards without touching it."""
        return self._kept_settings is not None

    @property
    def connection_type_setting(self) -> str:
        """The connection type as set here, by its MCP name (see ``gateway_ip_setting``)."""
        if self.usb_target_setting is not None:
            return "usb"
        kept = self._kept_settings
        return connection_type_name(
            kept[1] if kept is not None else self._connection_type
        )

    @property
    def usb_target_setting(self) -> UsbTarget | None:
        """The KNX USB interface as set here, None for a gateway (see ``gateway_ip_setting``)."""
        kept = self._kept_settings
        return kept[4] if kept is not None else self._usb_target

    def gateway_ip_setting(self) -> str:
        """The gateway's address as set here (not the one of the project's Bus Connection or of a
        connection opened for operations, in use for a while)."""
        kept = self._kept_settings
        return kept[0] if kept is not None else self._controller_ip

    def set_controller_ip(self, value: object) -> None:
        """Set the gateway's address; an open tunnelling connection opens anew with it (see
        ``_reopen_with_settings``). While the project's Bus Connection or a connection opened for
        operations is in use, the address is kept for afterwards."""
        address = str(value).strip()
        if not address or address == self.gateway_ip_setting():
            return
        self._discovery_session += 1
        kept = self._kept_settings
        if kept is not None:
            self._replace_kept_settings((address, *kept[1:]))
            self._note_chosen(address, kept[1])
            self.save_settings()
            return
        self._controller_ip = address
        self._selected_gateway = None
        self.note_chosen_interface()
        self.save_settings()
        if self._connection_type != ConnectionType.ROUTING:
            self._reopen_with_settings()

    def block_bus_writes_this_start(self) -> None:
        """``--no-bus-writes``: Block Bus Writes stays on until the editor ends, whatever the
        setting says (the setting itself is kept as it is)."""
        self.block_bus_writes_forced = True
        self._apply_block_bus_writes()

    def _load_protected(self, text: str) -> None:
        """The saved list; an entry that is no group address (saved by an older version) is
        left out and logged."""
        kept: list[str] = []
        for item in text.replace(",", " ").split():
            try:
                kept.append(parse_protected_entry(item).text)
            except ValueError:
                self.tell(
                    self._log.warning,
                    "protected group address left out",
                    S.PROTECTED_LEFT_OUT.format(entry=item),
                    entry=item,
                )
        set_protected(kept)

    def set_protected(self, value: object) -> None:
        """Raises :class:`ValueError` naming the entries that are no group address or group."""
        bus_settings.apply_protected(value, self._log, self.save_settings)

    def set_block_bus_writes(self, value: object) -> None:
        self._block_bus_writes_setting = bool(value)
        self.save_settings()
        self._apply_block_bus_writes()

    def set_connect_at_startup(self, value: object) -> None:
        # Answers the first start's question too.
        self._startup_question_due = False
        self._connect_at_startup = bool(value)
        self.save_settings()

    def set_use_serial_number(self, value: object) -> None:
        self._api.connection.use_serial_number = bool(value)
        self.save_settings()

    def discovery_runner(self) -> Callable[[Coroutine[Any, Any, None]], None]:
        """Get the scheduler before marking a scan or probe as started."""
        if self._use_knx_loop:
            return self._run_async
        loop = self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("Connection discovery requires a running event loop")

        def submit(coro: Coroutine[Any, Any, None]) -> None:
            asyncio.run_coroutine_threadsafe(coro, loop)

        return submit

    def start_gateway(
        self, gateway: GatewayDescriptor, transport: ConnectionType | None = None
    ) -> None:
        if transport is None or transport == default_transport(gateway):
            self.connect_to_gateway(gateway, startup=True)
        else:
            self.connect_to_gateway(gateway, connection_type=transport, startup=True)

    def start_ip(self) -> None:
        self.connect(startup=True)

    def start_usb(self, device: USBDeviceInfo) -> None:
        self.connect_to_usb(device, startup=True)

    def tell(
        self, log: Callable[..., None], event: str, text: str, **fields: Any
    ) -> None:
        """Log ``event`` and tell the user ``text`` instead of the technical entry."""
        self._api.connection.log_and_tell(log, event, text, **fields)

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
    def last_interface(self) -> str | None:
        """The interface used last, however it was chosen (``host`` or ``host:port``)."""
        return self._last_interface

    @property
    def preferred_gateway_ip(self) -> str | None:
        """The address of the found interface clicked last."""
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

    def begin_startup_search(self) -> None:
        """The start looks for an interface to connect to. Until it has one, the open project's
        Bus Connection, if it is used, is connected instead (also one taken over before)."""
        self.keep_startup_search()
        self._project_bus_seen = None
        self._project_bus = None

    def keep_startup_search(self) -> None:
        """The start searches, or will search again, unless something is chosen meanwhile."""
        self._startup_search = self._discovery_context

    def end_startup_search(self) -> None:
        self._startup_search = None

    @property
    def _startup_searching(self) -> bool:
        """Whether the start would still connect by itself to what it finds."""
        return (
            self._startup_search is not None
            and self._startup_search == self._discovery_context
            and bool(self._connect_at_startup)
            and not self.skip_startup_connect
            and self._state.can_connect
        )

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

    @property
    def state(self) -> ConnectionState:
        """See :attr:`ConnectionController.state`."""
        return self.controller.state

    # Forward internal state transitions to the service so they wake waiting clients.
    @property
    def _state(self) -> ConnectionState:
        return self.state

    @_state.setter
    def _state(self, value: ConnectionState) -> None:
        self._api.connection.state = value

    @property
    def connected(self) -> bool:
        """See :attr:`ConnectionController.connected`."""
        return self.controller.connected

    @property
    def connect_error(self) -> str | None:
        """Why the last connect failed, while the connection is in that state."""
        return self.controller.connect_error

    @property
    def controller_ip(self) -> str:
        """See :attr:`ConnectionController.controller_ip`."""
        return self.controller.controller_ip

    @property
    def multicast_group(self) -> str:
        """See :attr:`ConnectionController.multicast_group`."""
        return self.controller.multicast_group

    @property
    def is_routing(self) -> bool:
        """See :attr:`ConnectionController.is_routing`."""
        return self.controller.is_routing

    @property
    def is_usb(self) -> bool:
        """Whether the connection goes through a KNX USB interface instead of a gateway."""
        return self.controller.is_usb

    @property
    def usb_target(self) -> UsbTarget | None:
        """The KNX USB interface connected (or to connect) through, None for a gateway."""
        return self.controller.usb_target

    @property
    def usb_devices(self) -> list[USBDeviceInfo]:
        """The KNX USB interfaces found by the most recent scan."""
        return self.controller.usb_devices

    @property
    def usb_info(self) -> USBInterfaceInfo | None:
        """What the connected KNX USB interface reported about itself, its bus connection as it
        is now."""
        return self.controller.usb_info

    @property
    def local_device_chosen(self) -> bool:
        """Whether the connection goes through a KNX USB interface to its own device (local
        device access) instead of to the bus, as chosen."""
        return self.controller.local_device_chosen

    @property
    def usb_local_device(self) -> bool:
        """The choice of local device access for USB connections (Settings > Connection)."""
        return self.controller.usb_local_device

    @property
    def local_device_connected(self) -> bool:
        """Whether the open connection reaches only the USB interface's own device."""
        return self.controller.local_device_connected

    @property
    def usb_local_busy(self) -> bool:
        """Whether the connection is being switched to or from local device access."""
        return self.controller.usb_local_busy

    @property
    def connection_type(self) -> str:
        """The configured transport as an MCP name: "tunneling", "tunneling_tcp", "routing" or
        "usb"."""
        return self.controller.connection_type

    @property
    def scanning(self) -> bool:
        """Whether a gateway discovery scan is currently running."""
        return self.controller.scanning

    @property
    def gateways(self) -> list[GatewayDescriptor]:
        """The gateways found by the most recent scan."""
        return self.controller.gateways

    def connect_to_gateway_by_ip(
        self, ip: str, connection_type: ConnectionType | None = None
    ) -> bool:
        """Connect to a previously discovered gateway by IP, over ``connection_type`` (its best
        when None). Returns ``False`` if none matches."""
        gateway = next((g for g in self._gateways if g.ip_addr == ip), None)
        if gateway is None:
            return False
        self.connect_to_gateway(gateway, connection_type=connection_type)
        return True

    # --- configured connections ------------------------------------------------------------

    @property
    def configured_connections(self) -> list[ConfiguredConnection]:
        """The configured connections (Gateway menu > Configured Connections…), in order."""
        return self.controller.configured_connections

    def set_configured_connections(
        self, connections: Iterable[ConfiguredConnection]
    ) -> None:
        """Replace the configured connections, and keep them for the next start."""
        return self.controller.set_configured_connections(connections)

    def add_configured_connection(
        self, connection: ConfiguredConnection
    ) -> ConfiguredConnection:
        """Add a connection (an empty name: the next free default one); the one added. Raises
        ``ValueError`` for an address no interface can have."""
        return self.controller.add_configured_connection(connection)

    def project_connection(self) -> ConfiguredConnection | None:
        """The open project's connection: its backbone's Bus Connection, when that is a
        KNXnet/IP tunnel; None otherwise."""
        return self.controller.project_connection()

    def set_project_connection(self, connection: ConfiguredConnection | None) -> None:
        """Make ``connection`` the open project's connection (its backbone's Bus Connection;
        None: Automatic), one undo step."""
        return self.controller.set_project_connection(connection)

    def tunnel_type_of(self, connection: ConfiguredConnection) -> ConnectionType:
        """The tunnelling a configured connection uses: its protocol; for Automatic TCP when a
        discovered gateway at its address offers it, else UDP."""
        return self.controller.tunnel_type_of(connection)

    def matches_configured(self, connection: ConfiguredConnection) -> bool:
        """Automatic accepts either open tunnel transport, even if the scan has changed."""
        return self.controller.matches_configured(connection)

    def matches_settings(self) -> bool:
        """Whether the next connection would use the open interface and transport."""
        return self.controller.matches_settings()

    def connect_to_configured(self, connection: ConfiguredConnection) -> None:
        """Connect through a configured connection, as the connection the user chose."""
        if not self._state.can_connect:
            return
        self._controller_ip = connection.endpoint
        self.connect(
            connection_type=self.tunnel_type_of(connection), configured=connection
        )

    def _uses_nat(self, host: str, port: int) -> bool:
        """Whether the tunnel to ``host``:``port`` goes through NAT: a configured connection or
        the project's connection to it says so."""
        project = self.project_connection()
        known = [*self._configured, *([project] if project is not None else [])]
        target = ConfiguredConnection("", host, port)
        return any(
            c.use_nat and c.protocol != "Tcp" and c.same_interface(target)
            for c in known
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
        return self.controller.configure(
            controller_ip, multicast_group, routing, connection_type=connection_type
        )

    def _ensure_async_loop(self) -> asyncio.AbstractEventLoop:
        if self._async_loop is not None and self._async_loop.is_running():
            return self._async_loop

        loop_ready = threading.Event()

        def run_loop() -> None:
            self._async_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._async_loop)
            loop_ready.set()
            self._async_loop.run_forever()

        self._async_thread = threading.Thread(
            target=run_loop, daemon=True, name="KNX-Async"
        )
        self._async_thread.start()
        loop_ready.wait()
        return self._async_loop  # type: ignore

    def _run_async(self, coro: Coroutine[Any, Any, None]) -> None:
        loop = self._ensure_async_loop()
        asyncio.run_coroutine_threadsafe(coro, loop)

    def connect(
        self,
        *,
        connection_type: ConnectionType | None = None,
        startup: bool = False,
        configured: ConfiguredConnection | None = None,
    ) -> None:
        """Connect over ``connection_type`` (UDP or TCP tunnelling); without one, over the type
        set, routing included. ``startup``: the connection made at startup, a tunnel unless
        routing was secured: it opens without any router there, so the search would not be repeated.
        ``configured``: the configured connection the address set is from. A tunnel to the address
        of the project's Bus Connection in use stays the project's."""
        if not self._state.can_connect:
            return
        if self._busmonitor_blocks("connect"):
            return
        routing = (
            connection_type not in TUNNEL_TYPES
            and self._connection_type == ConnectionType.ROUTING
            and (not startup or self.last_secured)
        )
        if not routing and not self._controller_ip.strip():
            self.tell(
                self._log.warning,
                "connect refused: no gateway address is set",
                S.NO_GATEWAY_ADDRESS,
            )
            return
        of_project = (
            not (startup or routing)
            and configured is None
            and self._is_projects_interface(self._controller_ip)
        )
        if of_project:
            self._ip_after_usb = False
        else:
            self._chosen_connection(startup)
            self._chosen_configured = configured
        if connection_type in TUNNEL_TYPES:
            self._connection_type = connection_type
        elif self._connection_type not in TUNNEL_TYPES and not routing:
            self._connection_type = ConnectionType.TUNNELING
        if not (startup or of_project):
            self.note_chosen_interface()
        self._selected_gateway = None
        self._usb_target = None
        self._session += 1
        self._retry_on_credentials = False
        self._startup_connect = startup
        self._credentials_error = None
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self.save_settings()
        self._run_async(self._connect_async())

    def connect_to_gateway(
        self,
        gateway: GatewayDescriptor,
        *,
        connection_type: ConnectionType | None = None,
        startup: bool = False,
    ) -> None:
        """Connect to a scanned gateway over ``connection_type`` (one the gateway offers); without
        one, TCP tunnelling when available, else UDP tunnelling, else routing. A tunnel to the
        interface of the project's Bus Connection in use stays the project's. ``startup``: the
        connection made at startup."""
        if not self._state.can_connect:
            return
        if self._busmonitor_blocks("connect"):
            return
        endpoint = join_endpoint(gateway.ip_addr, gateway.port)
        connection_type = connection_type or default_transport(gateway)
        of_project = (
            not startup
            and connection_type in TUNNEL_TYPES
            and self._is_projects_interface(endpoint)
        )
        if of_project:
            self._ip_after_usb = False
        else:
            self._chosen_connection(startup)
            if startup and self._last_interface not in (None, endpoint):
                self._keep_chosen_settings()
            else:
                self._start_restore = None
                self._last_interface = endpoint
            # The start's own choice counts only while none was clicked.
            if not startup or self._preferred_gateway_ip is None:
                self._preferred_gateway_ip = gateway.ip_addr
        self._connection_type = connection_type
        if self._connection_type == ConnectionType.ROUTING:
            self._multicast_group = gateway.multicast_address or DEFAULT_MCAST_GRP
        # With routing only when none is set, for a later change to tunnelling.
        if (
            self._connection_type != ConnectionType.ROUTING
            or not self._controller_ip.strip()
        ):
            self._controller_ip = endpoint
        self._selected_gateway = gateway
        self._usb_target = None
        self._session += 1
        self._retry_on_credentials = False
        self._startup_connect = startup
        self._credentials_error = None
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self.save_settings()
        self._run_async(self._connect_async())

    def connect_to_usb(
        self,
        device: USBDeviceInfo | UsbTarget,
        *,
        startup: bool = False,
        local_device: bool | None = None,
    ) -> None:
        """Connect through a KNX USB interface. ``startup``: the connection made at startup.
        ``local_device`` chooses local device access (kept as the setting is); None connects as
        chosen."""
        if not self._state.can_connect:
            return
        if self._busmonitor_blocks("connect"):
            return
        self._chosen_connection(startup)
        self._take_back_chosen_settings()
        self._usb_target = (
            device if isinstance(device, UsbTarget) else UsbTarget.of(device)
        )
        if local_device is not None:
            self._usb_local_device = local_device
        self._selected_gateway = None
        self._session += 1
        self._retry_on_credentials = False
        self._startup_connect = startup
        self._credentials_error = None
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self.save_settings()
        self._run_async(self._connect_async())

    # --- trying again what failed ---------------------------------------------------------

    def _current_attempt(self) -> ConnectAttempt:
        """The connection the settings stand for now."""
        of_project = self._project_restore is not None
        configured = self._project_configured if of_project else self._chosen_configured
        if configured is not None and (
            self._usb_target is not None
            or self._connection_type not in TUNNEL_TYPES
            or split_endpoint(configured.endpoint)
            != split_endpoint(self._controller_ip)
        ):
            # The settings were changed since to something else.
            configured = None
        return ConnectAttempt(
            controller_ip=self._controller_ip,
            connection_type=self._connection_type,
            gateway=self._selected_gateway,
            multicast_group=self._multicast_group,
            usb_target=self._usb_target,
            configured=configured,
            of_project=of_project and configured is not None,
        )

    @property
    def _failed_attempt(self) -> ConnectAttempt | None:
        """The attempt Retry repeats: the last one, while the connection is failed."""
        return self.controller.failed_attempt

    def _configured_now(self, attempt: ConnectAttempt) -> ConfiguredConnection | None:
        """The configured connection (or the project's) ``attempt`` was made from as it is now;
        None when it is gone or leads to another interface."""
        return self.controller.configured_now(attempt)

    @property
    def retry_target(self) -> str | None:
        """What Retry connects to, as the Gateway menu names it; None while nothing failed."""
        return self.controller.retry_target

    def _retry_type(self, attempt: ConnectAttempt) -> ConnectionType:
        """The connection type Retry uses: the one that failed, unless the protocol of the
        configured connection was changed since."""
        return self.controller.retry_type(attempt)

    @property
    def retry_refusal(self) -> str | None:
        """Why Retry cannot try again what failed; None when it can."""
        return self.controller.retry_refusal

    def retry(self) -> None:
        """Try again what failed: the same interface over the same connection type, with its
        settings and passwords as they are now. Nothing else is connected when it is gone (see
        ``retry_refusal``)."""
        attempt = self._failed_attempt
        if attempt is None or self._busmonitor_blocks("connect"):
            return
        refusal = self.retry_refusal
        if refusal is not None:
            self.tell(self._log.warning, "not connected again", refusal, reason=refusal)
            return
        connection_type = self._retry_type(attempt)
        configured = self._configured_now(attempt)
        if attempt.of_project:
            # In place already, unless the project was opened again just now. It stays the
            # project's connection and does not become the one set here.
            self._follow_project_bus_connection()
            if self._project_restore is None:
                return  # not now: something else holds the connection
            self._project_configured = configured
        else:
            self._chosen_connection(startup=False)
            self._chosen_configured = configured
        self._controller_ip = attempt.controller_ip
        self._connection_type = connection_type
        self._multicast_group = attempt.multicast_group
        self._usb_target = attempt.usb_target
        if (
            self._start_restore is None
            and not attempt.of_project
            and attempt.usb_target is None
        ):
            self.note_chosen_interface()
        self._selected_gateway = self._found_again(attempt.gateway)
        self._session += 1
        self._retry_on_credentials = False
        self._startup_connect = False
        self._credentials_error = None
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self.save_settings()
        self._run_async(
            self._connect_async()
            if attempt.usb_target is None
            else self._retry_usb(attempt.usb_target, self._session)
        )

    @property
    def secured(self) -> bool | None:
        """Whether the open connection uses KNX IP Secure; None without one over KNXnet/IP."""
        config = self._config
        if config is None or self._usb_opened is not None or not self.connected:
            return None
        return config.connection_type in SECURED_TYPES

    @property
    def last_secured(self) -> bool:
        """Whether the connection used last is only made with KNX IP Secure."""
        key = (
            routing_key(self._multicast_group)
            if self._connection_type == ConnectionType.ROUTING
            else tunnel_key(self._last_interface or "")
        )
        return self._secured_interfaces.get(key) is True

    @property
    def unsecured_refused(self) -> bool:
        """Whether the last connect failed only because it would not be secured any more, which
        ``connect_unsecured`` allows."""
        return (
            self._state == ConnectionState.ERROR and self._unsecured_refused is not None
        )

    def connect_unsecured(self) -> None:
        """The user allows the connection that failed to be without KNX IP Secure from now on:
        try it again."""
        interface = self._unsecured_refused
        if not self.unsecured_refused or interface is None:
            return
        self._log.info("connecting without KNX IP Secure allowed", interface=interface)
        self._secured_interfaces = {**self._secured_interfaces, interface: False}
        self.retry()

    def _note_secured(self, config: ConnectionConfig) -> None:
        """Keep that the interface is connected with KNX IP Secure, for routing also whether the
        last connection in the multicast group was."""
        noted = dict.fromkeys(secured_keys(config), True)
        if self._downloaded_unsecured in noted:
            self._downloaded_unsecured = None
        group = routing_key(str(config.multicast_group))
        if (
            config.connection_type is ConnectionType.ROUTING
            and group in self._secured_interfaces
        ):
            noted[group] = False
        if any(self._secured_interfaces.get(key) is not v for key, v in noted.items()):
            self._secured_interfaces = {**self._secured_interfaces, **noted}
            self.save_settings()

    def _note_downloaded(self, session: int) -> None:
        """The interface connected to was downloaded. When neither the project nor the keyring
        secures its tunnels, it counts as not secured as soon as it reports so."""
        config, service = self._open_config(session), self._api.connection
        self._downloaded_unsecured = (
            secured_keys(config)[0]
            if config is not None
            and config.connection_type is ConnectionType.TUNNELING_TCP_SECURE
            and service.interface_address is not None
            and not service.tunnels_secured(service.interface_address)
            else None
        )

    def _forget_secured(self, interface: str) -> None:
        self._downloaded_unsecured = None
        self._secured_interfaces = {
            k: v for k, v in self._secured_interfaces.items() if k != interface
        }
        self.save_settings()

    def _found_again(
        self, gateway: GatewayDescriptor | None
    ) -> GatewayDescriptor | None:
        """``gateway`` as the last search described it (its download may have secured it), else
        as it was."""
        if gateway is None:
            return None
        endpoint = (gateway.ip_addr, gateway.port)
        return next(
            (g for g in self._gateways if (g.ip_addr, g.port) == endpoint), gateway
        )

    async def _retry_usb(self, target: UsbTarget, session: int) -> None:
        """Connect the USB interface again when it is plugged in, else say that it is not."""
        errors: list[BaseException] = []
        devices = await search_usb_interfaces(errors.append)
        if session != self._session:
            return
        # When they cannot be listed, the connect says why.
        if not errors:
            self._usb_devices = devices
            if not any(target.matches(device) for device in devices):
                self._error_message = S.RETRY_USB_GONE
                self._log_failure(S.RETRY_USB_GONE)
                self._state = ConnectionState.ERROR
                return
        await self._connect_async()

    def connect_to_usb_by_serial(
        self, serial_number: str, *, local_device: bool | None = None
    ) -> bool:
        """Connect through the plugged-in KNX USB interface with ``serial_number`` (the first one
        found when empty), with ``local_device`` as in ``connect_to_usb``. ``False`` if the last
        scan found none that matches."""
        device = next(
            (
                d
                for d in self._usb_devices
                if not serial_number or d.serial_number == serial_number
            ),
            None,
        )
        if device is None:
            return False
        self.connect_to_usb(device, local_device=local_device)
        return True

    @property
    def operation_on_connection(self) -> str | None:
        """The bus operations that closing the open connection would cut off, as the status bar
        names them; None without any. Not once the connection is closed: an operation that hangs
        then holds nothing back any more."""
        if self._state != ConnectionState.CONNECTED:
            return None
        from xknxeditor.app.plugins.project.operation_text import bus_operation_text
        from xknxeditor.app.plugins.project.program_queue import operations_pending

        connection = self._api.connection
        operations = getattr(self._api, "operations", None)
        if operations is None:
            busy = connection.busy_operation
            return bus_operation_text(*busy) if busy is not None else None
        queue = operations.program_queue
        if not operations_pending(queue, connection):
            return None
        return self._operation_status_text(queue)

    def _operation_status_text(self, queue: ProgramQueue, /) -> str:
        """Name the operation even without the window's progress display."""
        from xknxeditor.app.plugins.project.operation_text import (
            bus_operation_text,
            operation_text,
        )

        item = queue.current or queue.next_waiting
        if item is not None:
            return f"{item.address or item.name} {operation_text(item)}".strip()
        busy = self._api.connection.busy_operation
        return bus_operation_text(*busy) if busy is not None else ""

    def _refuse_during_operation(self) -> None:
        """Raise ``ValueError`` with the reason while closing the connection would cut a bus
        operation off."""
        operation = self.operation_on_connection
        if operation is not None:
            raise ValueError(S.OPERATION_ON_CONNECTION.format(operation=operation))

    @property
    def usb_address_busy(self) -> bool:
        """Whether the connected USB interface's individual address is being set."""
        return self.controller.usb_address_busy

    def set_usb_interface_address(self, text: str) -> Future[None]:
        """Set the individual address of the connected KNX USB interface to ``text``: the
        connection is opened again and sets it on the interface, which keeps it. Nothing is written
        when the interface has that address already. Raises ``ValueError`` with the reason when it
        can't start, also while a bus operation uses the connection; the future fails with the
        reason when the address could not be set, and the interface is then connected again as it
        is."""
        return self._start_usb_address_write(text, self._refuse_during_operation)

    def _start_usb_address_write(
        self, text: str, check: Callable[[], None] = lambda: None
    ) -> Future[None]:
        """``set_usb_interface_address``, also as the bus operation that downloads the address to
        the interface's own device; ``check`` may refuse to open the connection again."""
        address = _parse_individual_address(text)
        # the interface refuses these as well, but only after the connection was opened again
        if not address.is_device:
            raise ValueError(S.USB_ADDRESS_COUPLER.format(address=address))
        if address.raw == 0xFFFF:
            raise ValueError(S.USB_ADDRESS_DEFAULT.format(address=address))
        if not self.connected or self._usb_target is None:
            raise ValueError(S.USB_NOT_CONNECTED_HERE)
        if self._usb_address_busy or self.usb_address_checking:
            raise ValueError(S.USB_ADDRESS_BUSY)
        if self._usb_domain_busy:
            raise ValueError(S.USB_DOMAIN_ADDRESS_BUSY)
        if self._usb_local_busy:
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        self.usb_address_error = None
        self.usb_address_free = None
        info = self.usb_info
        if info is not None and info.individual_address == address:
            unchanged: Future[None] = Future()
            unchanged.set_result(None)
            return unchanged
        check()
        self._usb_address_busy = True
        return asyncio.run_coroutine_threadsafe(
            self._write_usb_address(self._session, address), self._ensure_async_loop()
        )

    async def _write_usb_address(
        self, session: int, address: IndividualAddress
    ) -> None:
        """Open the USB connection again with ``address`` set on the interface (see
        ``_usb_address_to_set``); when that fails, open it again without."""
        try:
            self._usb_address_write = address
            error = await self._reopen_usb_writing(session)
            if error is None:
                self._log.info(
                    "USB interface individual address set", address=str(address)
                )
                return
            self.usb_address_error = S.USB_ADDRESS_FAILED.format(error=error)
            raise ConnectionError(self.usb_address_error)
        finally:
            self._usb_address_write = None
            self._usb_address_busy = False

    async def _reopen_usb_writing(self, session: int) -> str | None:
        """Open the USB connection again, writing the individual address ``_usb_address_write``
        holds on connect; ``None`` when it is connected, else the reason it is not, and then it is
        opened again as the interface is, without writing."""
        await self._disconnect_async(reopen=True)
        self._api.connection.dispatch_link_state(False)
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        try:
            await self._connect_async(reopen=True)
        finally:
            self._usb_address_write = None
        if self.connected:
            return None
        if session == self._session:
            self._run_async(self._reopen(session))
        return self._error_message or ""

    def set_usb_local_device(self, local_device: bool) -> Future[None]:
        """Choose local device access for USB connections (kept as the setting is). While a USB
        interface is connected the connection is opened again that way; when that fails, it is
        opened again as it was, the choice unchanged, and the future fails with the reason.
        Raises ``ValueError`` with the reason when it can't start."""
        if (
            self._usb_address_busy
            or self.usb_address_checking
            or self._usb_domain_busy
            or self._usb_local_busy
        ):
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        self.usb_local_error = None
        info = self.usb_info
        if (
            not self.connected
            or self._usb_target is None
            or (info is not None and info.transport_layer == local_device)
        ):
            if local_device != self._usb_local_device:
                self._usb_local_device = local_device
                self.save_settings()
            unchanged: Future[None] = Future()
            unchanged.set_result(None)
            return unchanged
        self._refuse_during_operation()
        self._usb_local_busy = True
        return asyncio.run_coroutine_threadsafe(
            self._switch_usb_local_device(
                self._session, local_device, self._stopping_identification()
            ),
            self._ensure_async_loop(),
        )

    async def _switch_usb_local_device(
        self,
        session: int,
        local_device: bool,
        stopping: Coroutine[Any, Any, None] | None = None,
    ) -> None:
        """Open the USB connection again with local device access on or off, after ``stopping``;
        when that fails, open it again as it was."""
        previous = self._usb_local_device
        try:
            if not await self._still_open_after(stopping, session):
                # Closed meanwhile: the choice counts for the next connection.
                self._usb_local_device = local_device
                self.save_settings()
                return
            self._usb_local_device = local_device
            error = await self._reopen_usb_writing(session)
            if error is None:
                self.save_settings()
                self._log.info("local device access", on=local_device)
                return
            # the reopen started on the failure uses the choice as it was
            self._usb_local_device = previous
            self.usb_local_error = S.USB_LOCAL_DEVICE_FAILED.format(error=error)
            raise ConnectionError(self.usb_local_error)
        finally:
            self._usb_local_busy = False

    @property
    def usb_domain_address_busy(self) -> bool:
        """Whether the connected USB interface's domain address is being set."""
        return self.controller.usb_domain_address_busy

    def set_usb_interface_domain_address(self, text: str) -> Future[None]:
        """Set the domain address of the connected KNX RF USB interface to ``text`` (as lines show
        it, ``0001:23456789``) on the open connection; the interface keeps it, and it applies at
        once. Nothing is written when the interface has that address already. Raises
        ``ValueError`` with the reason when it can't start; the future fails with the reason when
        the address could not be set."""
        try:
            domain_address = parse_rf_domain_address(text)
        except ValueError:
            raise ValueError(
                S.USB_DOMAIN_ADDRESS_INVALID.format(address=text.strip())
            ) from None
        info = self.usb_info
        if not self.connected or self._usb_target is None or info is None:
            raise ValueError(S.USB_NOT_CONNECTED_HERE)
        if info.medium is not KNXMedium.RF:
            raise ValueError(S.USB_NOT_RF)
        if self._usb_address_busy or self.usb_address_checking:
            raise ValueError(S.USB_ADDRESS_BUSY)
        if self._usb_domain_busy:
            raise ValueError(S.USB_DOMAIN_ADDRESS_BUSY)
        if self._usb_local_busy:
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        self.usb_domain_error = None
        if info.rf_domain_address == domain_address:
            unchanged: Future[None] = Future()
            unchanged.set_result(None)
            return unchanged
        self._usb_domain_busy = True
        return asyncio.run_coroutine_threadsafe(
            self._write_usb_domain_address(domain_address), self._ensure_async_loop()
        )

    async def _write_usb_domain_address(self, domain_address: bytes) -> None:
        """Write ``domain_address`` to the connected interface; the reason it could not be set is
        kept for the dialog."""
        try:
            interface = self._interface
            try:
                if not isinstance(interface, ObservableUSBInterfaceThreaded):
                    raise CommunicationError(S.USB_NOT_CONNECTED_HERE)
                await interface.set_rf_domain_address(domain_address)
            except CommunicationError as err:
                self.usb_domain_error = S.USB_DOMAIN_ADDRESS_FAILED.format(error=err)
                raise ConnectionError(self.usb_domain_error) from err
            self._log.info(
                "USB interface domain address set",
                domain_address=rf_domain_address_text(domain_address),
            )
        finally:
            self._usb_domain_busy = False

    def check_usb_interface_address(self, text: str) -> Future[Any]:
        """Check whether a device on the bus answers at the individual address ``text`` (the
        "Address Free?" button), over the open connection; the future's result is whether one
        does. Raises ``ValueError`` with the reason when it can't start."""
        address = _parse_individual_address(text)
        if self._usb_address_busy or self.usb_address_checking:
            raise ValueError(S.USB_ADDRESS_BUSY)
        if self._usb_local_busy:
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        if reason := self._api.connection.local_device_refusal(str(address)):
            raise ValueError(reason)
        future = self._api.connection.individual_address_occupied(str(address))
        if future is None:
            raise ValueError(S.USB_NOT_CONNECTED_HERE)
        self.usb_address_checking = True
        self.usb_address_error = None
        self.usb_address_free = None

        def checked(done: Future[Any]) -> None:
            self.usb_address_checking = False
            try:
                occupied = bool(done.result())
            except Exception as err:
                self._log.warning(
                    "individual address check failed",
                    address=str(address),
                    error=str(err),
                    shown=SHOWN_IN_WINDOW,
                )
                self.usb_address_error = S.USB_ADDRESS_CHECK_FAILED.format(error=err)
                return
            self._log.info(
                "individual address checked", address=str(address), used=occupied
            )
            self.usb_address_free = (str(address), not occupied)

        future.add_done_callback(checked)
        return future

    # --- the KNXnet/IP server ---------------------------------------------------

    @property
    def ip_server_settings(self) -> IpServerSettings:
        """The settings of the KNXnet/IP server, as kept."""
        return self._ip_settings

    @property
    def ip_server_running(self) -> bool:
        return self._ip_server.running

    @property
    def ip_server_port(self) -> int | None:
        """The port the KNXnet/IP server listens on while it runs."""
        return self._ip_server.port

    @property
    def ip_server_error(self) -> str | None:
        """Why the KNXnet/IP server, turned on, does not run (None: it does, or it is off)."""
        return self._ip_server.error if self._ip_settings.enabled else None

    @property
    def ip_server_busy(self) -> bool:
        """Whether the KNXnet/IP server is being started or stopped for new settings."""
        return self._ip_busy

    def ip_server_tunnels(self) -> list[OpenTunnel]:
        """The open tunnels of the KNXnet/IP server."""
        return self._ip_server.tunnels()

    def suggest_ip_server_addresses(self) -> list[str]:
        """Free addresses of the interface's line for the tunnels (none while its individual
        address is unknown)."""
        return suggest_tunnel_addresses(
            self._interface_address(), self._project_device_at
        )

    def configure_ip_server(self, settings: IpServerSettings) -> Future[None]:
        """Keep ``settings`` of the KNXnet/IP server (checked when it is turned on) and, while
        connected, start it again with them or stop it. Raises ``ValueError`` with the reason
        when they can't be used; the future fails with the reason when it does not start."""
        if self._ip_busy:
            raise ValueError(S.IP_SERVER_BUSY)
        if settings.enabled:
            self.check_ip_server_settings(settings)
        elif not valid_port(settings.port):
            raise ValueError(S.IP_SERVER_PORT_INVALID.format(port=settings.port))
        changed = settings != self._ip_settings
        self._ip_settings = settings
        if changed:
            self.save_settings()
            self._log.info(
                "KNXnet/IP server settings",
                enabled=settings.enabled,
                port=settings.port,
                listen=settings.listen,
                discovery=settings.discovery,
                tcp=settings.tcp,
                tunnel_addresses=" ".join(settings.tunnel_addresses),
            )
        if not self.connected or (
            not changed and settings.enabled == self._ip_server.running
        ):
            done: Future[None] = Future()
            done.set_result(None)
            return done
        self._ip_busy = True
        return asyncio.run_coroutine_threadsafe(
            self._restart_ip_server(), self._ensure_async_loop()
        )

    async def _restart_ip_server(self) -> None:
        """Start the KNXnet/IP server again with its settings, or stop it when it is off."""
        try:
            await self._ip_server.stop()
            await self._start_ip_server(asked_for=True)
            if self._ip_settings.enabled and not self._ip_server.running:
                raise ConnectionError(self._ip_server.error or "")
        finally:
            self._ip_busy = False

    def ip_server_refusal(self) -> str | None:
        """Why the KNXnet/IP server can't run with the connection chosen: only in front of a KNX
        USB interface's connection to the bus. None when it can."""
        if self._usb_target is None:
            return S.IP_SERVER_NEEDS_USB
        if self._usb_local_device:
            return S.IP_SERVER_NOT_LOCAL
        return None

    def _project_device_at(self, address: str) -> str | None:
        """The name of the open project's device at ``address``, None for none."""
        project = self._api.project
        if not project.is_open:
            return None
        device = project.find_device_by_address(address)
        return device.name if device is not None else None

    def _interface_address(self) -> IndividualAddress | None:
        info = self.usb_info
        return info.individual_address if info is not None else None

    def check_ip_server_settings(
        self, settings: IpServerSettings
    ) -> list[IndividualAddress]:
        """The tunnel addresses of ``settings``. Raises ``ValueError`` with the reason for a port
        that is none, or tunnel addresses that can't be used (see ``check_tunnel_addresses``)."""
        if not valid_port(settings.port):
            raise ValueError(S.IP_SERVER_PORT_INVALID.format(port=settings.port))
        return check_tunnel_addresses(
            settings.tunnel_addresses,
            self._interface_address(),
            self._project_device_at,
        )

    async def _start_ip_server(self, *, asked_for: bool = False) -> None:
        """Start the KNXnet/IP server on the open connection, when it is on and can run; why it
        does not is its ``error``, told to the user unless it was ``asked_for`` just now, where
        the caller shows it."""

        def failed(log: Callable[..., None], reason: str) -> None:
            event = "KNXnet/IP server not started"
            if asked_for:
                log(event, reason=reason, shown=SHOWN_IN_WINDOW)
            else:
                self.tell(log, event, reason, reason=reason)

        settings = self._ip_settings
        xknx = self._xknx
        if not settings.enabled or xknx is None:
            return
        if (reason := self.ip_server_refusal()) is not None:
            self._ip_server.fail(reason)
            failed(self._log.warning, reason)
            return
        try:
            addresses = await self._on_main_thread(
                lambda: self.check_ip_server_settings(settings)
            )
        except ValueError as err:
            self._ip_server.fail(str(err))
            failed(self._log.warning, str(err))
            return
        if await self._ip_server.start(xknx, settings, addresses):
            self._log.info(
                "KNXnet/IP server started",
                port=self._ip_server.port,
                listen=settings.local_ip,
                tunnel_addresses=" ".join(str(a) for a in addresses),
            )
        else:
            failed(self._log.error, self._ip_server.error or "")

    def _usb_address_to_set(self, usb: UsbTarget) -> IndividualAddress | None:
        """The individual address the next connect sets on ``usb``: the one being set, else for an
        interface that forgets its address the one it had (``None``: only read it)."""
        if self._usb_address_write is not None:
            return self._usb_address_write
        kept = None if usb.keeps_address else self._usb_addresses.get(usb.key)
        if kept is None:
            return None
        try:
            return IndividualAddress(kept)
        except CouldNotParseAddress:
            return None

    def _keep_usb_address(self) -> None:
        """Keep the individual address of a connected USB interface that forgets it when
        unplugged, to set it again on the next connect, and where any is plugged in, to find
        that one again among identical ones."""
        usb, info = self._usb_opened, self.usb_info
        if usb is None or info is None:
            return
        if self._usb_target is usb:
            self._usb_target = self._usb_opened = replace(usb, path=info.device.path)
        if usb.keeps_address or info.individual_address is None:
            return
        address = str(info.individual_address)
        if self._usb_addresses.get(usb.key) != address:
            self._usb_addresses[usb.key] = address
            self.save_settings()

    def switch_connection_type(
        self, connection_type: ConnectionType, *, interrupt: bool = False
    ) -> None:
        """Reconnect the live connection over a different type (same gateway/IP). No-op when not
        connected or already on it, and, without ``interrupt``, while that would cut a bus
        operation off."""
        if (
            self._state != ConnectionState.CONNECTED
            or connection_type == self._connection_type
            or self.is_usb
        ):
            return
        if self._busmonitor_blocks("switch connection type"):
            return
        if not interrupt and self._operation_blocks("switch connection type"):
            return
        stopping = self._stopping_identification()
        self._choose_connection_type(connection_type)
        self.save_settings()
        self._session += 1
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self._run_async(self._reopen(self._session, retry=False, stopping=stopping))

    @property
    def connection_target(self) -> str:
        if self._usb_target is not None:
            return self._usb_target.label
        if self._connection_type == ConnectionType.ROUTING:
            return f"{self._multicast_group} (routing)"
        return without_credentials(self._controller_ip)

    @property
    def _has_target(self) -> bool:
        """Whether the next connection has something to connect to: a USB interface, routing or
        a gateway address."""
        if self._usb_target is not None and not self._ip_after_usb:
            return True
        return self._connection_type == ConnectionType.ROUTING or bool(
            self._controller_ip.strip()
        )

    async def _connect_async(self, reopen: bool = False) -> None:
        """Open the connection, after closing the one that is open or being opened; ``reopen``
        replaces a lost or outdated one, so the open recordings go on. Ends early, without a
        failure, when the connection is closed meanwhile (:meth:`_disconnect_async`)."""
        if self._opening is not None or self._interface is not None:
            await self._disconnect_async(reopen=True)
        opening = asyncio.ensure_future(self._open_connection(reopen))
        self._opening = opening
        try:
            await opening
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            # Not of interest for the next connection.
            self._startup_connect = False
        finally:
            if self._opening is opening:
                self._opening = None

    async def _open_connection(self, reopen: bool) -> None:
        if not self._has_target:
            # An empty host would be this computer.
            self.tell(
                self._log.warning,
                "not connected: no gateway address is set",
                S.NO_GATEWAY_ADDRESS,
            )
            self._state = ConnectionState.DISCONNECTED
            return
        session = self._session
        usb = self._usb_opened = self._usb_target
        self._attempt = self._current_attempt()
        self._unsecured_refused = None
        # What an earlier attempt waited for, maybe to another interface.
        self._retry_on_credentials = False
        self._awaiting_credentials = None
        self._credentials_error = None
        if not self._told_failures:
            self._log.info(
                "connecting",
                target=self.connection_target,
                mode=self._mode_name,
            )
        try:
            self._xknx = XKNX()
            gateway: GatewayDescriptor | None = None
            if usb is not None:
                usb_interface = ObservableUSBInterfaceThreaded(
                    self._xknx,
                    usb,
                    raw_cemi_callback=self._api.connection.dispatch_raw_cemi,
                    sent_cemi_callback=self._api.connection.dispatch_sent_cemi,
                    data_secure=await self._on_main_thread(
                        self._api.connection.data_secure
                    ),
                    individual_address=self._usb_address_to_set(usb),
                    writes_blocked=self._api.connection.writes_blocked,
                    transport_layer=self._usb_local_device,
                )
                self._interface = usb_interface
                config = usb_interface.connection_config
            else:
                description = (
                    await self._gateway_description()
                    if self._connection_type in TUNNEL_TYPES
                    else None
                )
                gateway = description or self._selected_gateway
                config = await self._on_main_thread(
                    lambda: self._connection_config(gateway)
                )
                self._interface = ObservableKNXIPInterfaceThreaded(
                    xknx=self._xknx,
                    connection_config=config,
                    raw_cemi_callback=self._api.connection.dispatch_raw_cemi,
                    sent_cemi_callback=self._api.connection.dispatch_sent_cemi,
                    writes_blocked=self._api.connection.writes_blocked,
                )
            attempts = [config]
            if gateway is not None:
                attempts += await self._other_tunnel_users(gateway, config)
            first_refusal: CommunicationError | None = None
            for index, config in enumerate(attempts):
                if index:
                    self._interface = ObservableKNXIPInterfaceThreaded(
                        xknx=self._xknx,
                        connection_config=config,
                        raw_cemi_callback=self._api.connection.dispatch_raw_cemi,
                        sent_cemi_callback=self._api.connection.dispatch_sent_cemi,
                        writes_blocked=self._api.connection.writes_blocked,
                    )
                self._xknx.cemi_handler = DiagnosticCEMIHandler(
                    self._xknx,
                    mode="usb"
                    if usb is not None
                    else config.connection_type.name.lower(),
                    target=self.connection_target,
                    writes_blocked=self._api.connection.writes_blocked,
                )
                # Replace the inert default interface so all internal send paths use ours.
                self._xknx.knxip_interface = self._interface
                try:
                    await self._interface.start()
                except CommunicationError as refused:
                    # Only a Connect request the interface refused with an error status: an
                    # unreachable interface, a timeout or a wrong password fails the same way
                    # for every user.
                    cause = refused.__cause__
                    if not (
                        isinstance(cause, RequestResponseError)
                        and cause.error_code is not None
                    ):
                        failure = first_refusal or refused
                        raise failure from failure.__cause__
                    first_refusal = first_refusal or refused
                    if index == len(attempts) - 1:
                        raise first_refusal from first_refusal.__cause__
                    with contextlib.suppress(Exception):
                        await self._interface.stop()
                    continue
                break
            if gateway is not None:
                self._remember_tunnel_user(gateway, config, attempts[0])
            self._usb_info = (
                self._interface.usb_info()
                if isinstance(self._interface, ObservableUSBInterfaceThreaded)
                else None
            )
            # Secured group communication with the project's (or the keyring's) keys, sent
            # secured where the connection's own line secures it.
            local_address = self._xknx.current_address.raw
            rf_domain = (
                self._usb_info.rf_domain_address if self._usb_info is not None else None
            )
            rf_domain_address = (
                int.from_bytes(rf_domain, "big") if rf_domain is not None else None
            )
            # A project opened after it has the tables built again.
            data_secure, seen = await self._on_main_thread(
                lambda: self._build_data_secure(
                    lambda: self._api.connection.data_secure(
                        local_address, rf_domain_address
                    )
                )
            )
            self._xknx.cemi_handler.data_secure = data_secure
            self._data_secure_seen = seen
            self._gateway_info = gateway
            self._config = config
            self._note_secured(config)
            self._link_up = True
            # A new connection: an outage of the one before it is over.
            self._lost_since = None
            interface_apdu: int | None = None
            try:
                interface_apdu = await self._interface.read_max_apdu_length()
            except Exception as feature_err:
                self._log.debug(
                    "interface max APDU length unavailable",
                    error=f"{type(feature_err).__name__}: {feature_err}",
                )
            if interface_apdu is not None:
                self._log.info("interface max APDU length", length=interface_apdu)
            else:
                interface_apdu = interface_apdu_limit(
                    None,
                    tunnelling=usb is not None or self._connection_type in TUNNEL_TYPES,
                )
                if interface_apdu is not None:
                    self._log.info(
                        "interface max APDU length not reported, using standard frames",
                        length=interface_apdu,
                    )
            self._api.connection.interface_max_apdu_length = interface_apdu
            typed_address = (
                self.connection_target
                if usb is None and self._gateway_info is None
                else None
            )
            self._api.connection.typed_address = typed_address
            self._api.connection.interface_name = (
                self._gateway_info.name
                if self._gateway_info
                else usb.name
                if usb is not None
                else typed_address
            )
            # Before the connection is offered: an operation then finds only the own device.
            self._api.connection.local_device = (
                LocalDevice(
                    str(self._usb_info.individual_address)
                    if self._usb_info.individual_address is not None
                    else None
                )
                if self._usb_info is not None and self._usb_info.transport_layer
                else None
            )
            self._api.connection.set_connection(self._xknx, asyncio.get_running_loop())
            self._api.connection.link_info = self._link_info()
            usb_address = (
                self._usb_info.individual_address
                if self._usb_info is not None
                else None
            )
            interface_address = (
                usb_address
                if usb_address is not None
                else gateway.individual_address
                if gateway is not None
                else None
            )
            self._api.connection.interface_address = (
                str(interface_address) if interface_address is not None else None
            )
            # Lost/re-established events of the open connection (xknx reconnects by itself).
            self._unregister_link_state = (
                self._xknx.connection_manager.register_connection_state_changed_cb(
                    self._on_link_state
                )
            )
            if reopen:
                self._api.connection.dispatch_link_state(True)
            else:
                self._api.connection.dispatch_connected()
            if (
                usb is not None
                and self._xknx.connection_manager.state
                is not XknxConnectionState.CONNECTED
            ):
                # The interface is open but reports no bus connection: the link is down until
                # the bus is back.
                self._on_link_state(XknxConnectionState.DISCONNECTED)
            self._startup_connect = False
            self._log.info(
                "connected",
                target=self.connection_target,
                mode="usb" if usb is not None else config.connection_type.name.lower(),
            )
            if self._usb_info is not None:
                self._log.info(
                    "USB interface info",
                    knx_address=str(usb_address) if usb_address is not None else "",
                    max_apdu_length=self._usb_info.max_apdu_length,
                    bus_connected=self._usb_info.bus_connected,
                    serial_number=self._usb_info.device.serial_number,
                    emi_type=emi_type_name(self._usb_info.emi_type),
                    supported_emi_types=supported_emi_type_names(
                        self._usb_info.supported_emi_types
                    ),
                    mask_version=mask_version_text(self._usb_info.mask_version),
                    medium=medium_name(self._usb_info.medium),
                    domain_address=rf_domain_address_text(
                        self._usb_info.rf_domain_address
                    ),
                    local_device=self._usb_info.transport_layer,
                )
                self._keep_usb_address()
            if self._gateway_info:
                services = [
                    s
                    for s, enabled in [
                        ("tunneling", self._gateway_info.supports_tunnelling),
                        ("tunneling_tcp", self._gateway_info.supports_tunnelling_tcp),
                        ("routing", self._gateway_info.supports_routing),
                        ("secure", self._gateway_info.supports_secure),
                    ]
                    if enabled
                ]
                self._log.info(
                    "gateway info",
                    name=self._gateway_info.name,
                    knx_address=str(self._gateway_info.individual_address or ""),
                    core_version=str(self._gateway_info.core_version),
                    services=",".join(services),
                )
            await self._start_ip_server()
            # The APDU length query can take seconds. Wake callers only once the connection
            # and interface address are in place, unless a disconnect superseded this attempt.
            if session == self._session:
                self._state = ConnectionState.CONNECTED
        except Exception as e:
            startup, self._startup_connect = self._startup_connect, False
            if isinstance(e, MissingCredentialsError):
                self._awaiting_credentials = e.gateway
                self._retry_on_credentials = True
            if isinstance(e, UnsecuredConnectionError | MissingCredentialsError):
                self._unsecured_refused = e.interface
            if self._interface is not None:
                # It may be open already.
                with contextlib.suppress(Exception):
                    await self._interface.stop()
            self._error_message = connect_failure_reason(e) or str(e)
            self._interface = None
            self._gateway_info = None
            self._usb_info = None
            self._xknx = None
            self._report_failure(e, startup=startup)
            if session == self._session:
                self._state = ConnectionState.ERROR

    async def _other_tunnel_users(
        self, gateway: GatewayDescriptor, config: ConnectionConfig
    ) -> list[ConnectionConfig]:
        """For a KNX IP Secure tunnel connection, the same connection with each other tunnel user
        of the interface (ascending), for an interface that refuses the user of the project's
        tunnel (some hand out tunnels shifted against the users)."""
        secure = config.secure_config
        if (
            config.connection_type is not ConnectionType.TUNNELING_TCP_SECURE
            or secure is None
            or gateway.individual_address is None
        ):
            return []
        address = str(gateway.individual_address)
        tunnels = await self._on_main_thread(
            lambda: self._api.connection.secure_tunnels(address)
        )
        others: dict[int, SecureTunnel] = {}
        for tunnel in tunnels:
            if tunnel.user_id != secure.user_id:
                others.setdefault(tunnel.user_id, tunnel)
        alternatives: list[ConnectionConfig] = []
        for user_id in sorted(others):
            alternative = copy.copy(config)
            alternative.secure_config = SecureConfig(
                user_id=user_id,
                user_password=others[user_id].password,
                device_authentication_password=secure.device_authentication_password,
            )
            alternatives.append(alternative)
        return alternatives

    def _remember_tunnel_user(
        self,
        gateway: GatewayDescriptor,
        config: ConnectionConfig,
        chosen: ConnectionConfig,
    ) -> None:
        """Keep the tunnel user the interface accepted for the tunnel address, so a later
        connection (and the check for another one) takes it, and log when it is not the
        chosen one."""
        secure, first = config.secure_config, chosen.secure_config
        if (
            secure is None
            or secure.user_id is None
            or config.individual_address is None
            or gateway.individual_address is None
        ):
            return
        key = (str(gateway.individual_address), str(config.individual_address))
        if (
            secure.device_authentication_password is None
            and key not in self._tunnel_users
        ):
            self._log.warning(
                "connected without checking the interface: its authentication code is "
                "neither in the project nor in the keyring",
                interface=key[0],
                shown=LOG_ONLY,
            )
        self._tunnel_users[key] = secure.user_id
        if first is not None and first.user_id != secure.user_id:
            self._log.info(
                "the interface took another tunnel user than the project's",
                interface=key[0],
                tunnel=key[1],
                project_user=first.user_id,
                user=secure.user_id,
            )

    def _report_failure(self, error: Exception, *, startup: bool) -> None:
        """Log a failed connect as an error (shown as a toast); missing credentials at startup
        only once a project has opened without them (see _connect_with_credentials)."""
        text = connect_failure_reason(error) or f"{type(error).__name__}: {error}"
        if (
            isinstance(error, MissingCredentialsError)
            and startup
            and self._no_project_yet()
        ):
            self._credentials_error = text
            self._log.info(
                "connection waits for a project with the credentials",
                target=self.connection_target,
            )
            return
        told = self._told_failures
        if told is not None:
            if text in told:
                return
            told.add(text)
        self._log_failure(text)

    @property
    def _told_failures(self) -> set[str] | None:
        """The failures logged since the lost connection is opened anew (to the interface chosen
        now), None while it is not.
        It is tried every few seconds for as long as it takes: each failure is logged (and shown
        as a toast) once, not with every attempt."""
        failures = self._reopen_failures
        if failures is None or failures[0] != self._session:
            return None
        return failures[1].setdefault(self.connection_target, set())

    def _log_failure(self, error: str) -> None:
        target = self.connection_target
        self.tell(
            self._log.error,
            "connection failed",
            S.CONNECT_FAILED.format(target=target, error=error),
            target=target,
            mode=self._mode_name,
            error=without_credentials(error),
        )

    @property
    def _mode_name(self) -> str:
        """The kind of connection, as logged."""
        if self._usb_target is not None:
            return "usb"
        return self._connection_type.name.lower()

    def _no_project_yet(self) -> bool:
        """Whether no project has opened yet, or one is still opening."""
        project = self._api.project
        return project.loading or not project.is_open

    async def _on_main_thread[T](self, fn: Callable[[], T]) -> T:
        """``fn`` run on the main thread, where the project's data is read (its reads elsewhere
        find nothing while the main thread reads it)."""
        executor = getattr(self._api, "main_thread", None)
        if executor is None:
            return fn()
        return await asyncio.wrap_future(executor.request(fn))

    async def _gateway_description(self) -> GatewayDescriptor | None:
        """The tunnelling interface's description as it is now: its download changes the services
        it secures."""
        host, port = self._endpoint()
        try:
            return await request_description(host, port)
        except Exception as err:
            if not self._told_failures:
                self._log.debug(
                    "gateway description unavailable",
                    ip=self._controller_ip,
                    error=f"{type(err).__name__}: {err}",
                )
            return None

    def _connection_config(
        self,
        gateway: GatewayDescriptor | None,
        *,
        active_tunnel: IndividualAddress | None = None,
    ) -> ConnectionConfig:
        """The connection to open to ``gateway``: KNX IP Secure tunnelling (over TCP) when the
        interface requires it, KNX IP Secure routing when the backbone does, with the credentials
        of the project or the loaded keyring; plain otherwise, but not to an interface that was
        secured before (see ``check_unsecured``)."""

        connection = self._api.connection
        if self._connection_type == ConnectionType.ROUTING:
            backbone = connection.secure_backbone()
            if backbone is not None and (
                gateway is None or gateway.routing_requires_secure is not False
            ):
                key, latency = backbone
                return ConnectionConfig(
                    connection_type=ConnectionType.ROUTING_SECURE,
                    multicast_group=self._multicast_group,
                    secure_config=SecureConfig(
                        backbone_key=key.hex(), latency_ms=latency
                    ),
                    threaded=True,
                )
            if gateway is not None and gateway.routing_requires_secure:
                raise MissingCredentialsError(gateway)
            # Another installation in the same group may not be secured: the user says so.
            group = routing_key(self._multicast_group)
            group_secured = self._secured_interfaces.get(group, False)
            if backbone is not None:
                check_unsecured(
                    routing_key(self._multicast_group, backbone[0]),
                    self._secured_interfaces,
                    expected=group_secured or connection.backbone_must_be_secured(),
                )
            elif group_secured:
                raise MissingCredentialsError(
                    gateway,
                    group,
                    None if self._no_project_yet() else S.CONNECT_SECURED_BEFORE,
                )
            return ConnectionConfig(
                connection_type=ConnectionType.ROUTING,
                multicast_group=self._multicast_group,
                threaded=True,
            )
        host, port = self._endpoint()
        if gateway is not None and gateway.tunnelling_requires_secure:
            # UDP discovery cannot authorize a secure tunnel. The gateway checks the selected
            # credentials when establishing the secure session.
            candidates = [
                str(address)
                for address, slot in gateway.tunnelling_slots.items()
                if slot.usable and slot.free
            ]
            if active_tunnel is not None:
                active_slot = gateway.tunnelling_slots.get(active_tunnel)
                if active_slot is not None and active_slot.usable:
                    # Our open tunnel is reported occupied. Compare its credentials first.
                    candidates = [str(active_tunnel)]
            tunnel = (
                connection.secure_tunnel(str(gateway.individual_address), candidates)
                if gateway.individual_address is not None
                else None
            )
            if tunnel is None:
                raise MissingCredentialsError(gateway)
            remembered = self._tunnel_users.get(
                (str(gateway.individual_address), tunnel.individual_address)
            )
            if remembered is not None and remembered != tunnel.user_id:
                # The user the interface took for this tunnel, while its credentials exist.
                tunnel = next(
                    (
                        replace(t, individual_address=tunnel.individual_address)
                        for t in connection.secure_tunnels(
                            str(gateway.individual_address)
                        )
                        if t.user_id == remembered
                    ),
                    tunnel,
                )
            return ConnectionConfig(
                connection_type=ConnectionType.TUNNELING_TCP_SECURE,
                gateway_ip=host,
                gateway_port=port,
                individual_address=tunnel.individual_address,
                secure_config=SecureConfig(
                    user_id=tunnel.user_id,
                    user_password=tunnel.password,
                    device_authentication_password=tunnel.authentication,
                ),
                threaded=True,
            )
        interface = tunnel_key(self._controller_ip)
        if gateway is not None and interface == self._downloaded_unsecured:
            self._forget_secured(interface)
        check_unsecured(interface, self._secured_interfaces)
        tcp = self._connection_type == ConnectionType.TUNNELING_TCP
        return ConnectionConfig(
            connection_type=(
                ConnectionType.TUNNELING_TCP if tcp else ConnectionType.TUNNELING
            ),
            gateway_ip=host,
            gateway_port=port,
            route_back=not tcp and self._uses_nat(host, port),
            threaded=True,
        )

    def _connect_with_credentials(self) -> None:
        """Connect once the project or a keyring has the credentials the interface requires, e.g.
        after the project opened that the startup connection came too early for."""
        if (
            not self._retry_on_credentials
            or self._state != ConnectionState.ERROR
            or self.busmonitor_active
        ):
            return
        attempt = self._attempt
        if attempt is None or not attempt.same_target(self._current_attempt()):
            return  # set to another interface since: only the user connects to that
        now = time.monotonic()
        if now < self._credentials_check_at:
            return
        self._credentials_check_at = now + _CREDENTIALS_CHECK_SECONDS
        try:
            config = self._connection_config(self._awaiting_credentials)
        except ConnectionError:
            # The project opened at startup has no credentials either: now it is an error.
            if self._credentials_error is not None and not self._no_project_yet():
                self._log_failure(self._credentials_error)
                self._credentials_error = None
            return
        if config.connection_type not in SECURED_TYPES:
            return  # changed since to a connection only the user opens
        # Not without them, should the interface no longer require them.
        self._note_secured(config)
        self._credentials_error = None
        self._retry_on_credentials = False
        self._session += 1  # ends the attempts of a connection that opens anew
        self._log.info("the credentials the interface requires are available now")
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self._run_async(self._connect_async())

    def _data_secure_stamp(self) -> tuple[int, ...] | None:
        """What the Data Secure tables of the open connection depend on: the project and the
        loaded keyring; None while another thread has the project."""
        project = self._api.project.data_secure_stamp()
        keyring = self._api.connection.keyring
        if project is None:
            return None
        return (*project, keyring.changes if keyring is not None else 0)

    def _build_data_secure[T](
        self, build: Callable[[], T]
    ) -> tuple[T, tuple[int, ...] | None]:
        """What ``build`` gives for the Data Secure tables, with the stamp they stand for. It is
        taken after them, as they store the key a secured group address does not have yet; the
        keyring can be loaded by another thread meanwhile."""
        before = self._data_secure_stamp()
        with self._api.project.reading() as held:
            tables = build()
            after = self._data_secure_stamp() if held else None
        if before is None or after is None:
            return tables, None
        return tables, (*after[:-1], before[-1])

    def _refresh_data_secure(self) -> None:
        """Hand the open connection the current Data Secure tables with another project or
        keyring, or after an edit that can change them: building them reads much of the project,
        too much for every edit."""
        if self._xknx is None:
            return
        # Not while a background task holds the project (an open, a language switch): reading the
        # tables would wait for it on the UI thread. A frame after it tries again.
        seen = self._data_secure_stamp()
        if seen is None or seen == self._data_secure_seen:
            return
        if self._api.connection.busy_operation is not None:
            return
        self._data_secure_seen = seen
        try:
            _, seen = self._build_data_secure(self._api.connection.refresh_data_secure)
        except Exception:
            # Not again in every frame, which would leave out what is drawn after this: the next
            # edit that matters tries again. What failed may have counted as a write.
            self._data_secure_seen = self._data_secure_stamp()
            raise
        self._data_secure_seen = seen

    # --- connections for online operations --------------------------------------------

    @property
    def opened_for_operations(self) -> bool:
        """Whether the open connection was opened for online operations (it closes after the
        last of them), also while it closes: an operation started then gets another one."""
        return self._operation_open

    def on_main_thread(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the main thread (at once without one, e.g. in tests)."""
        executor = getattr(self._api, "main_thread", None)
        if executor is None:
            fn()
        else:
            executor.submit(fn)

    def open_for_operation(self) -> Future[None]:
        """A connection for one more online operation: the open one, or the one being opened
        now, else one through the backbone's Bus Connection; when there is none or it fails, the
        user selects one. Done once a connection is open, whoever opened it, canceled when the
        user canceled the selection. Each call is balanced by ``release_operation``."""
        self._operation_users += 1
        if self._state == ConnectionState.CONNECTED:
            done: Future[None] = Future()
            done.set_result(None)
            return done
        if self._operation_pending is not None:
            return self._operation_pending
        pending: Future[None] = Future()
        self._operation_pending = pending
        self._operation_asked = False
        self.select_failures = []
        self.select_unsecured_refused = False
        self._serve_waiting_operations()
        return pending

    @property
    def _connecting_for_operation(self) -> bool:
        """Whether a connection for operations is being opened (``_operation_connected`` follows)."""
        return self._operation_restore is not None and not self._operation_open

    @property
    def _outcome_due(self) -> bool:
        """Whether the connection is about to be open, failed or closed. Not when it was lost or
        has failed already: then it is opened anew for as long as it takes."""
        if self._state != ConnectionState.CONNECTING:
            return self._state == ConnectionState.DISCONNECTING
        told = self._told_failures
        return told is None or (not told and self._lost_since is None)

    def _serve_waiting_operations(self) -> None:
        """Give the waiting operations the connection that is open by now, whoever opened it.
        Without one, and with none about to open, connect through the backbone's Bus Connection
        or ask the user, once (every frame)."""
        if self._operation_pending is None or self._connecting_for_operation:
            return
        if self._state == ConnectionState.CONNECTED:
            self._end_operation_wait()
            return
        if self._operation_asked or self._outcome_due:
            return
        if not self._operation_users:
            self.cancel_select_connection()
            return
        project = self._api.project
        with project.reading() as held:
            if not held:
                return  # it would seem to have no Bus Connection
            bus = project.backbone_bus_connection() if project.is_open else None
        self._operation_asked = True
        if bus is None or self.busmonitor_active:
            self._select_connection()
            return
        parameter, name = bus
        tunnel = parse_parameter(parameter)
        if tunnel is None:
            self.select_failures.append((name, S.BUS_CONNECTION_UNSUPPORTED))
            self._select_connection()
        else:
            self.connect_for_operation(
                name,
                tunnel.endpoint,
                None,
                connection_type=self.tunnel_type_of(tunnel),
            )

    def _end_operation_wait(self) -> None:
        pending, self._operation_pending = self._operation_pending, None
        self.select_open = False
        if pending is not None:
            pending.set_result(None)

    def release_operation(self) -> None:
        """An online operation has ended: the connection opened for operations closes after
        the last one, and the connection settings it replaced return."""
        self._operation_users = max(0, self._operation_users - 1)
        self._close_when_unused()

    def _close_when_unused(self) -> None:
        if (
            self._operation_users
            or not self._operation_open
            or self._state == ConnectionState.DISCONNECTING
        ):
            return
        self._restore_connection_settings()
        self._session += 1
        self._state = ConnectionState.DISCONNECTING
        self._log.info("closing the connection opened for the operations")
        self._run_async(self._close_for_operations())

    async def _close_for_operations(self) -> None:
        try:
            await self._disconnect_async()
        finally:
            self._operation_open = False

    def connect_for_operation(
        self,
        name: str,
        host: str,
        gateway: GatewayDescriptor | None,
        *,
        connection_type: ConnectionType = ConnectionType.TUNNELING,
    ) -> None:
        """Connect to ``host`` (or the discovered ``gateway``) for the waiting operations, without
        making it the connection the user chose (its settings return when it closes); tunnelled
        to over ``connection_type``. A connection that is open by now is used instead."""
        if not self._begin_operation_connect():
            return
        self._usb_target = None
        if gateway is not None and not gateway.supports_tunnelling:
            self._connection_type = ConnectionType.ROUTING
            self._multicast_group = gateway.multicast_address or DEFAULT_MCAST_GRP
        else:
            self._connection_type = connection_type
            self._controller_ip = host
        self._selected_gateway = gateway
        self._operation_name = name
        self._session += 1
        self._retry_on_credentials = False
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self._log.info("connecting for an operation", connection=name)
        self._run_async(self._connect_for_operation_async())

    def connect_usb_for_operation(self, name: str, device: USBDeviceInfo) -> None:
        """Connect through the KNX USB interface ``device`` for the waiting operations, without
        making it the connection the user chose. A connection that is open by now is used
        instead."""
        if not self._begin_operation_connect():
            return
        self._usb_target = UsbTarget.of(device)
        self._selected_gateway = None
        self._operation_name = name
        self._session += 1
        self._retry_on_credentials = False
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        self._log.info("connecting for an operation", connection=name)
        self._run_async(self._connect_for_operation_async())

    def _begin_operation_connect(self) -> bool:
        """Keep the connection settings a connection for operations replaces, to restore them
        when it closes. ``False`` when none can be opened now: one is open, or being opened for
        operations or closed, or the bus monitor runs."""
        if self._state == ConnectionState.CONNECTED:
            self._serve_waiting_operations()
            return False
        if (
            self._connecting_for_operation
            or self._state == ConnectionState.DISCONNECTING
            or self._busmonitor_blocks("connect")
        ):
            return False
        self._operation_open = False
        if self._operation_restore is None:
            self._operation_restore = (
                self._controller_ip,
                self._connection_type,
                self._selected_gateway,
                self._multicast_group,
                self._usb_target,
            )
        return True

    async def _connect_for_operation_async(self) -> None:
        await self._connect_async()
        # Not retried later on: the operation asks for another connection instead.
        self._retry_on_credentials = False
        await self._on_main_thread(self._operation_connected)

    def _operation_connected(self) -> None:
        if self._state == ConnectionState.CONNECTED:
            self._operation_open = True
            self._end_operation_wait()
            # The selection or the operations were canceled while it connected: it closes
            # unless used.
            self._close_when_unused()
            return
        self.select_failures.append(
            (self._operation_name, self._error_message or S.STATUS_CONNECTION_FAILED)
        )
        self.select_unsecured_refused |= self.unsecured_refused
        self._restore_connection_settings()
        if self._state == ConnectionState.ERROR:
            self._state = ConnectionState.DISCONNECTED
            self._error_message = None
        if not self._operation_users:
            self.cancel_select_connection()
        elif self._operation_pending is not None and self._operation_asked:
            self._select_connection()

    def _restore_connection_settings(self) -> None:
        restore, self._operation_restore = self._operation_restore, None
        if restore is not None:
            (
                self._controller_ip,
                self._connection_type,
                self._selected_gateway,
                self._multicast_group,
                self._usb_target,
            ) = restore

    def _select_connection(self) -> None:
        """A host without a selection dialog cannot ask for another connection."""
        self.cancel_select_connection()

    @property
    def selection_cancelled(self) -> bool:
        return (
            self._operation_pending is not None
            and not self._operation_users
            and self._state != ConnectionState.CONNECTING
        )

    def cancel_select_connection(self) -> None:
        pending, self._operation_pending = self._operation_pending, None
        self.select_open = False
        if pending is not None:
            pending.cancel()

    def disconnect(self, *, interrupt: bool = False) -> None:
        """Close the connection. While that would cut bus operations off, the user is asked first
        (the window observes ``disconnect_asked``); not with ``interrupt``."""
        if self._api.connection.busmonitor_state is BusmonitorState.RUNNING:
            self.stop_busmonitor(restore=False)
            return
        if self._state in (ConnectionState.DISCONNECTED, ConnectionState.DISCONNECTING):
            return
        self.disconnect_asked = (
            not interrupt and self.operation_on_connection is not None
        )
        if self.disconnect_asked:
            return
        if self._operation_open:
            # Closed by the user: the operations using it fail, and it is not closed again.
            self._operation_open = False
            self._restore_connection_settings()
        self._api.connection.dispatch_disconnect_requested()
        stopping = self._stopping_identification()
        self._session += 1
        self._retry_on_credentials = False
        self._credentials_error = None
        self._state = ConnectionState.DISCONNECTING
        if stopping is None:
            self._run_async(self._disconnect_async())
        else:
            self._run_async(self._disconnect_after(stopping))

    def _stopping_identification(self) -> Coroutine[Any, Any, None] | None:
        """What to await before the open connection closes, to stop what the editor made blink;
        None when there is nothing to stop on it. Asked for before the connection's state
        changes: an interrupted connection is only known as such while it is connected."""
        operations = getattr(self._api, "operations", None)
        if operations is None or self._state != ConnectionState.CONNECTED:
            return None
        return operations.stop_identifying_first(self._on_main_thread)

    async def _disconnect_after(self, stopping: Coroutine[Any, Any, None]) -> None:
        """Close the connection once ``stopping`` has ended."""
        with self._api.connection.queue_held():
            await stopping
            await self._disconnect_async()

    async def _still_open_after(
        self, stopping: Coroutine[Any, Any, None] | None, session: int
    ) -> bool:
        """Await ``stopping``; whether the connection is still the one of ``session`` then, not
        one the user closed or replaced meanwhile."""
        if stopping is None:
            return True
        with self._api.connection.queue_held():
            await stopping
        return session == self._session

    async def _disconnect_async(self, reopen: bool = False) -> None:
        """Close the connection, also one that is still being opened; ``reopen`` closes it for
        a new one, so the open recordings go on. Once at a time: whoever ends last would clear a
        connection opened since."""
        async with self._closing:
            await self._close_connection(reopen)

    async def _close_connection(self, reopen: bool) -> None:
        opening, self._opening = self._opening, None
        if opening is not None:
            # Ended first: it would go on opening its interface, beside the next connection.
            opening.cancel()
            await asyncio.wait([opening])
        if self._unregister_link_state is not None:
            self._unregister_link_state()
            self._unregister_link_state = None
        was_connected = self._xknx is not None
        self._keep_usb_address()
        try:
            # its clients first, while the connection they use is still open
            await self._ip_server.stop()
            if self._interface is not None:
                await self._interface.stop()
        except Exception:
            # Closed all the same, only not acknowledged: the new one opens.
            if not reopen:
                raise
        finally:
            self._interface = None
            self._gateway_info = None
            self._usb_info = None
            self._xknx = None
            self._config = None
            if self._ip_after_usb and not reopen:
                self._usb_target = None
                self._ip_after_usb = False
            self._link_up = False
            if not (
                reopen
                and self._state
                in (ConnectionState.CONNECTING, ConnectionState.DISCONNECTING)
            ):
                # Else who waits for the new connection would take this for its end, and who
                # disconnected meanwhile still closes it.
                self._state = ConnectionState.DISCONNECTED
            self._api.connection.set_connection(None, None)
            if was_connected and not reopen:
                self._api.connection.dispatch_disconnected()
            self._log.info("disconnected")

    def _on_link_state(self, state: XknxConnectionState) -> None:
        if state is XknxConnectionState.CONNECTED:
            self._link_up = True
            self._lost_since = (
                None  # the outage ended; the next loss starts a fresh grace
            )
            self._api.connection.dispatch_link_state(True)
        elif state is XknxConnectionState.DISCONNECTED:
            self._link_up = False
            if self._lost_since is None:
                self._lost_since = time.monotonic()
            self._api.connection.dispatch_link_state(False)
            self._run_async(self._reopen_while_lost(self._session))

    def reopen(self) -> None:
        """Open the connection anew when the interface, just downloaded, now requires another
        one, e.g. secure tunnelling."""
        if self._state == ConnectionState.CONNECTED:
            self._run_async(self._reopen_when_answered(self._session))

    async def _reopen_when_answered(self, session: int) -> None:
        """Check the connection once the interface answers again (it may still restart)."""
        await self._on_main_thread(lambda: self._note_downloaded(session))
        for _ in range(_REOPEN_ATTEMPTS):
            if await self._reopen_if_changed(session):
                return
            await asyncio.sleep(_REOPEN_SECONDS)

    async def _reopen_if_changed(self, session: int) -> bool:
        """Replace the open connection when the interface now requires another configuration
        (secure or plain, other credentials). Without the credentials it requires, the connection
        is tried once and shows why it fails; one that would no longer be secured is kept while
        its link is up. ``False`` when the interface did not answer."""
        current = self._open_config(session)
        if current is None:
            return True
        if self._usb_target is not None:
            # A USB interface takes no other connection; it is reopened when plugged in again.
            return True
        gateway = self._selected_gateway
        if self._connection_type in TUNNEL_TYPES:
            gateway = await self._gateway_description()
            if gateway is None:
                return False
        active_tunnel = (
            current.individual_address
            if self._link_up
            and current.connection_type is ConnectionType.TUNNELING_TCP_SECURE
            else None
        )
        try:
            config = await self._on_main_thread(
                lambda: self._connection_config(gateway, active_tunnel=active_tunnel)
            )
        except ConnectionError as err:
            config = None
            unsecured = isinstance(err, UnsecuredConnectionError)
        else:
            unsecured = False
        current = self._open_config(session)
        if current is None or (unsecured and self._link_up):
            return True
        if config is not None and _config_key(config) == _config_key(current):
            return True
        self._log.info("the interface requires another connection, reconnecting")
        # The interface may be secured again later on.
        await self._reopen(session, retry=config is not None or unsecured)
        return True

    def _open_config(self, session: int) -> ConnectionConfig | None:
        """The configuration of the open connection while it is the one of ``session``."""
        return self._config if session == self._session else None

    async def _reopen_while_lost(self, session: int) -> None:
        """While the connection is lost, let xknx's own auto-reconnect restore it; replace a
        connection the interface no longer accepts. When xknx has not recovered the link within
        the grace period (a wedged tunnel after a heartbeat timeout never does), force a full
        teardown and reconnect, the same recovery a manual disconnect/connect performs."""
        if self._watching_lost:
            return
        self._watching_lost = True
        try:
            while (
                session == self._session
                and not self._link_up
                and self._config is not None
            ):
                await self._reopen_if_changed(session)
                # Re-check after the await: the link may be back, the session may have moved on,
                # or the config may be gone (a failed credentialed reopen, or bus monitor mode
                # taking over the connection) — in any case stop rather than force a reconnect.
                if self._link_up or self._open_config(session) is None:
                    break
                if (
                    self._usb_target is None
                    and self._lost_since is not None
                    and time.monotonic() - self._lost_since >= _RECONNECT_GRACE_SECONDS
                ):
                    self._log.info(
                        "connection still lost, forcing a reconnect",
                        target=self.connection_target,
                    )
                    await self._reopen(session)
                    return
                await asyncio.sleep(_REOPEN_SECONDS)
        finally:
            self._watching_lost = False

    async def _reopen(
        self,
        session: int,
        retry: bool = True,
        *,
        stopping: Coroutine[Any, Any, None] | None = None,
    ) -> None:
        """Close the connection, after ``stopping``, and open it anew; with ``retry`` until it is
        open or the user connects or disconnects otherwise."""
        if not await self._still_open_after(stopping, session):
            return
        await self._disconnect_async(reopen=True)
        self._api.connection.dispatch_link_state(False)
        failures = self._reopen_failures = (session, dict[str, set[str]]())
        try:
            while session == self._session:
                self._state = ConnectionState.CONNECTING
                self._error_message = None
                await self._connect_async(reopen=True)
                if self.connected:
                    return
                if not retry or not self._has_target:
                    break
                await asyncio.sleep(_REOPEN_SECONDS)
        finally:
            if self._reopen_failures is failures:
                self._reopen_failures = None
        if not self.connected:
            # Not reopened: the recordings of the connection end.
            self._api.connection.dispatch_disconnected()

    def _link_info(self) -> LinkInfo:
        """How the open connection is described in recordings."""
        return self.controller.link_info()

    def _endpoint(self) -> tuple[str, int]:
        """The host and port of the tunnelling interface: the controller address as entered,
        ``host`` (port 3671) or ``host:port``."""
        return self.controller.endpoint()

    # --- bus monitor mode -----------------------------------------------------

    @property
    def busmonitor_active(self) -> bool:
        return self._api.connection.busmonitor_active

    def _busmonitor_blocks(self, op: str) -> bool:
        """Refuse ``op`` while the bus monitor connection runs."""
        if not self.busmonitor_active:
            return False
        self.tell(
            self._log.warning,
            f"{op} refused: the bus monitor is running",
            S.STATUS_BUSMONITOR_BLOCKED,
        )
        return True

    def _operation_blocks(self, op: str) -> bool:
        """Refuse ``op`` while it would cut a bus operation off."""
        operation = self.operation_on_connection
        if operation is None:
            return False
        self.tell(
            self._log.warning,
            f"{op} refused: a bus operation uses the connection",
            S.OPERATION_ON_CONNECTION.format(operation=operation),
            operation=operation,
        )
        return True

    def start_busmonitor(self) -> None:
        """Close the normal connection and connect the gateway in bus monitor mode."""
        service = self._api.connection
        if service.busmonitor_active:
            return
        if self.is_routing:
            service.set_busmonitor_state(BusmonitorState.OFF, error="routing")
            return
        if self.local_device_chosen:
            # The interface's own device is all the connection reaches.
            service.set_busmonitor_state(BusmonitorState.OFF, error="local_device")
            return
        if not self._has_target:
            service.set_busmonitor_state(BusmonitorState.OFF, error="no_address")
            return
        if self._operation_blocks("start bus monitor"):
            return
        if self._usb_target is None:
            try:
                check_unsecured(
                    tunnel_key(self._controller_ip), self._secured_interfaces
                )
            except UnsecuredConnectionError:
                self._log.error(
                    "bus monitor refused",
                    target=without_credentials(self.busmonitor_target),
                    error="the bus monitor does not support KNX IP Secure",
                    shown=SHOWN_IN_WINDOW,
                )
                service.busmonitor_error_detail = None
                service.set_busmonitor_state(BusmonitorState.OFF, error="secured")
                return
        # Asked for while the connection's state is still the one it had.
        stopping = self._stopping_identification()
        # Afterwards it is as it is now: a connection the user had closed is not opened.
        self._busmonitor_restores = self._state not in (
            ConnectionState.DISCONNECTED,
            ConnectionState.DISCONNECTING,
        )
        # What still opens the normal connection again (a lost one, changed settings) ends.
        self._session += 1
        service.set_busmonitor_state(BusmonitorState.STARTING)
        self._run_async(self._start_busmonitor_async(stopping))

    async def _start_busmonitor_async(
        self, stopping: Coroutine[Any, Any, None] | None = None
    ) -> None:
        self._busmonitor_task = asyncio.current_task()
        service = self._api.connection
        await self._still_open_after(stopping, self._session)
        gateway_ip, port = self._endpoint()
        link = self._link_info()
        target = without_credentials(self.busmonitor_target)
        self._log.info("starting bus monitor", target=target, port=port)
        if (
            self._interface is not None
            or self._xknx is not None
            # An attempt that has opened nothing yet.
            or self._state is ConnectionState.CONNECTING
        ):
            try:
                await self._disconnect_async()
            except Exception as err:
                # Closed all the same, only not acknowledged.
                self._log.warning(
                    "disconnect before the bus monitor failed",
                    error=f"{type(err).__name__}: {err}",
                    shown=LOG_ONLY,
                )
        monitor: BusmonitorConnection | UsbBusmonitorConnection
        if self._usb_target is not None:
            monitor = UsbBusmonitorConnection(
                self._usb_target,
                on_frame=service.dispatch_busmonitor_cemi,
                on_state=service.dispatch_link_state,
            )
        else:
            monitor = BusmonitorConnection(
                gateway_ip,
                port,
                on_frame=service.dispatch_busmonitor_cemi,
                on_state=service.dispatch_link_state,
            )
        try:
            await monitor.connect()
        except Exception as err:
            status = err.error_code if isinstance(err, RequestResponseError) else None
            reason = rejection_reason(status) or "failed"
            service.busmonitor_error_detail = str(err)
            self._log.error(
                "bus monitor connection rejected",
                target=target,
                error=without_credentials(f"{type(err).__name__}: {err}"),
                shown=SHOWN_IN_WINDOW,
            )
            service.set_busmonitor_state(BusmonitorState.OFF, error=reason)
            await self._restore_connection()
            return
        self._busmonitor = monitor
        service.busmonitor_link = link
        service.set_busmonitor_state(BusmonitorState.RUNNING)
        self._log.info("bus monitor running", target=target)

    @property
    def busmonitor_target(self) -> str:
        """The interface the bus monitor connects to, as shown."""
        if self._usb_target is not None:
            return self._usb_target.label
        return self._controller_ip

    def stop_busmonitor(self, restore: bool = True) -> None:
        """Close the bus monitor connection; ``restore`` reconnects the normal connection."""
        service = self._api.connection
        if service.busmonitor_state is not BusmonitorState.RUNNING:
            return
        service.set_busmonitor_state(BusmonitorState.STOPPING)
        self._run_async(self._stop_busmonitor_async(restore))

    async def _stop_busmonitor_async(self, restore: bool) -> None:
        self._busmonitor_task = asyncio.current_task()
        service = self._api.connection
        monitor, self._busmonitor = self._busmonitor, None
        if monitor is not None:
            try:
                await monitor.disconnect()
            except Exception as err:
                # Closed all the same, only not acknowledged.
                self._log.warning(
                    "bus monitor disconnect failed", error=str(err), shown=LOG_ONLY
                )
        service.busmonitor_link = None
        service.set_busmonitor_state(BusmonitorState.OFF)
        self._log.info("bus monitor stopped")
        if restore:
            await self._restore_connection()

    async def _restore_connection(self) -> None:
        """Reconnect the normal connection to the same gateway, if there was one before the bus
        monitor."""
        if (
            not self._state.can_connect
            or not self._busmonitor_restores
            or self._shutting_down
        ):
            return
        self._state = ConnectionState.CONNECTING
        self._error_message = None
        await self._connect_async()

    @property
    def _discovery_context(self) -> tuple[int, int]:
        """A new connection or a new gateway choice supersedes startup discovery."""
        return self.controller.discovery_context

    def autostart(self) -> None:
        """Discover gateways at startup and connect to the preferred (last-used) or first one,
        unless the connection at startup is turned off (the setting, or ``--no-connect``): then
        nothing is searched or connected until the user asks. On the first start the user is asked
        first."""
        return self.controller.autostart()

    @property
    def startup_question_open(self) -> bool:
        """Whether the user still has to answer if the editor connects at startup: on the first
        start, and on later ones until it is answered. Not with ``--no-connect``."""
        return self.controller.startup_question_open

    def answer_startup_question(
        self, connect: bool, block_bus_writes: bool | None = None
    ) -> None:
        """Store the answer as Connect at Startup and Block Bus Writes (None: as it is; kept on
        by ``--no-bus-writes``, it is not stored), and connect right away on a yes."""
        self._startup_question_due = False
        self._connect_at_startup = connect
        if block_bus_writes is not None and not self.block_bus_writes_forced:
            self._block_bus_writes_setting = block_bus_writes
        self.save_settings()
        # Before anything connects.
        self._apply_block_bus_writes()
        if not connect:
            return
        if self._state == ConnectionState.ERROR:
            # A connect that failed before the answer does not keep it from connecting.
            self._state = ConnectionState.DISCONNECTED
            self._error_message = None
        if self._scanning:
            self.begin_startup_search()
            self._run_async(self._autostart_after_scan(self._discovery_context))
        else:
            self.autostart()

    async def _autostart_after_scan(self, context: tuple[int, int]) -> None:
        """Connect once the search that runs already has ended, unless the user chose another
        connection meanwhile."""
        return await self.controller.autostart_after_scan(context)

    async def _scan_async(
        self,
        auto_connect: bool = False,
        *,
        connect_from: ConnectionState = ConnectionState.DISCONNECTED,
    ) -> None:
        """See :meth:`ConnectionController.scan_async`."""
        return await self.controller.scan_async(auto_connect, connect_from=connect_from)

    def shutdown(self) -> None:
        if self._shutting_down:
            return
        # Its last telegrams, while the project and the connection are still open.
        operations = getattr(self._api, "operations", None)
        if operations is not None:
            operations.stop_identifying()
        self._shutting_down = True
        self._session += 1
        loop = self._async_loop
        if loop is not None and loop.is_running():
            closing = asyncio.run_coroutine_threadsafe(self._close_connections(), loop)
            try:
                closing.result(_SHUTDOWN_SECONDS)
            except TimeoutError:
                self._log.warning(
                    "the interface did not confirm the disconnect in time"
                )
            except Exception as err:
                self._log.warning(
                    "disconnect failed", error=f"{type(err).__name__}: {err}"
                )
            loop.call_soon_threadsafe(loop.stop)
        # hidapi crashes on quit if its exit-time teardown runs after the GUI run loop is gone.
        cancel_hidapi_atexit()

    async def _close_connections(self) -> None:
        """Close what is open when the editor ends. The interface would keep a tunnel it is not
        told about, and take no other one until it notices."""
        if self._opening is not None:
            await self._disconnect_async()
        task = self._busmonitor_task
        if task is not None:
            # A bus monitor being started is known only once it is open.
            await asyncio.wait([task])
        if self._busmonitor is not None:
            await self._stop_busmonitor_async(restore=False)
        if self._interface is not None:
            await self._disconnect_async()

    def tick(self) -> None:
        self._refresh_data_secure()
        # First: the project's connection takes the place of one that waits for the project.
        self._follow_project_bus_connection()
        self._connect_with_credentials()
        self._reopen_once_idle()
        self._serve_waiting_operations()

    @property
    def _can_reopen(self) -> bool:
        # A settings change must not undo a disconnect.
        return self._state in (ConnectionState.CONNECTING, ConnectionState.CONNECTED)

    def _reopen_with_settings(self) -> None:
        """The settings of the open gateway connection changed: it opens anew with them, at once
        or once the running bus operation has ended. Not a connection through a USB interface or
        the bus monitor, nor one opened for operations."""
        if (
            not self._can_reopen
            or self._usb_target is not None
            or self._operation_open
            or self._connecting_for_operation
            or self.busmonitor_active
        ):
            self._reopen_when_idle = False
            return
        if self._api.connection.busy_operation is not None:
            self._reopen_when_idle = True
            return
        self._reopen_when_idle = False
        stopping = self._stopping_identification()
        self._session += 1
        self._log.info("the connection settings changed, connecting again")
        self._run_async(self._reopen(self._session, stopping=stopping))

    def _reopen_once_idle(self) -> None:
        """Open the connection anew with changed settings once the bus operation that held it
        back has ended (every frame)."""
        if self._reopen_when_idle and self._api.connection.busy_operation is None:
            self._reopen_with_settings()

    def set_use_project_bus(self, value: object) -> None:
        if bool(value) == self._use_project_bus:
            return
        self._use_project_bus = bool(value)
        self._project_bus_seen = None
        self.save_settings()

    def _wanted_project_bus(self) -> tuple[str, ConnectionType] | None:
        """The tunnel of the open project's backbone Bus Connection to connect through (host,
        connection type), with the setting on; None otherwise."""
        project = self._api.project
        if not self._use_project_bus or not project.is_open:
            return None
        bus = project.backbone_bus_connection()
        if bus is None:
            return None
        parameter, _name = bus
        tunnel = parse_parameter(parameter)
        if tunnel is None:
            return None
        return tunnel.endpoint, self.tunnel_type_of(tunnel)

    def _follow_project_bus_connection(self) -> None:
        """Connect through the open project's Bus Connection with "Use the Project's Bus
        Connection" on, and through the gateway set here again once the project has none (closed,
        another project, set to Automatic, the setting off). Looked at again when the project
        changed (every frame); an open connection opens anew, not while a bus operation, the bus
        monitor or a connection opened for operations holds it, nor while another thread holds the
        project, which then seems to have none. While the start still searches for an interface,
        or a connection waits for its credentials, the project's connection is opened in its place,
        unless the user connected during the search."""
        project = self._api.project
        if project.loading:
            return
        seen = (project.generation, project.revision) if project.is_open else (-1, -1)
        if seen == self._project_bus_seen:
            if not self._scanning:
                self._chosen_during_startup = False
            return
        if (
            self._api.connection.busy_operation is not None
            or self.busmonitor_active
            or self._operation_open
            or self._operation_pending is not None
        ):
            return
        self._project_bus_seen = seen
        wanted = self._wanted_project_bus()
        if wanted is None and self._project_restore is None:
            # The connection is the one set here, or the user chose it after the project was
            # opened: it stays as it is.
            self._project_bus = None
            return
        if wanted is not None and wanted == self._project_bus:
            return
        if wanted is not None and self._chosen_during_startup:
            # As if chosen after the project was opened: kept until its connection changes.
            self._chosen_during_startup = False
            self._project_bus = wanted
            return
        waiting = self._state == ConnectionState.ERROR and self._retry_on_credentials
        starting = wanted is not None and (self._startup_searching or waiting)
        self._discovery_session += 1
        if self._project_restore is None and wanted is not None:
            self._project_restore = (
                self._controller_ip,
                self._connection_type,
                self._selected_gateway,
                self._multicast_group,
                self._usb_target,
            )
        if wanted is not None:
            host, connection_type = wanted
            self._controller_ip = host
            self._connection_type = connection_type
            self._selected_gateway = None
            self._usb_target = None
            self._project_configured = self.project_connection()
            self._log.info("connecting through the project's Bus Connection", host=host)
        else:
            restore, self._project_restore = self._project_restore, None
            if restore is not None:
                (
                    self._controller_ip,
                    self._connection_type,
                    self._selected_gateway,
                    self._multicast_group,
                    self._usb_target,
                ) = restore
            self._log.info("connecting through the gateway set in the settings again")
        self._project_bus = wanted
        if starting:
            self._retry_on_credentials = False
            self._credentials_error = None
            self._state = ConnectionState.CONNECTING
        if self._can_reopen:
            if self._usb_target is not None or wanted is None:
                # back to a USB interface, or anywhere else: closed and opened anew
                stopping = self._stopping_identification()
                self._session += 1
                self._run_async(self._reopen(self._session, stopping=stopping))
            else:
                self._reopen_with_settings()

    def _chosen_connection(self, startup: bool) -> None:
        """A connect to an interface: the user's choice ends the connection through the project's
        Bus Connection (what it chose is kept as set here) until the project changes; at startup
        the project's Bus Connection, if any, takes over again once connected."""
        self._ip_after_usb = False
        self._chosen_configured = None
        if startup:
            self._project_bus_seen = None
            self._project_bus = None
        else:
            self._project_restore = None
            if self._startup_searching:
                self._chosen_during_startup = True

    # --- the interface the user chose last --------------------------------------------------

    def note_chosen_interface(self) -> None:
        """The user chose the interface set: the next start connects to it. An address set while
        routing is used is only for a later change to tunnelling."""
        self._note_chosen(self._controller_ip, self._connection_type)

    def _note_chosen(self, address: str, connection_type: ConnectionType) -> None:
        self._start_restore = None
        if connection_type in TUNNEL_TYPES and address.strip():
            self._last_interface = address.strip()

    def note_configured(self, address: str) -> None:
        """The user changed the settings: ``address`` is the interface chosen now. Without one the
        address stays, and only the other settings are the user's."""
        kept = self._start_restore
        if address.strip():
            self.note_chosen_interface()
        elif kept is not None:
            self._start_restore = (
                kept[0],
                self._connection_type,
                kept[2],
                self._multicast_group,
                None,
            )

    def _choose_connection_type(self, connection_type: ConnectionType) -> None:
        """Use ``connection_type``, also for the interface chosen last while the start has taken
        another one."""
        self._connection_type = connection_type
        self._change_chosen_type(connection_type)

    def _change_chosen_type(self, connection_type: ConnectionType) -> None:
        kept = self._start_restore
        if kept is not None:
            self._start_restore = (kept[0], connection_type, *kept[2:])

    def _keep_chosen_settings(self) -> None:
        """The start connects to another interface than the one chosen last, which did not
        answer: what the user chose stays saved."""
        if self._start_restore is None:
            self._start_restore = (
                self._controller_ip,
                self._connection_type,
                self._selected_gateway,
                self._multicast_group,
                self._usb_target,
            )

    def _take_back_chosen_settings(self) -> None:
        """The settings the user chose, in place of those of an interface the start took."""
        restore, self._start_restore = self._start_restore, None
        if restore is not None:
            (
                self._controller_ip,
                self._connection_type,
                self._selected_gateway,
                self._multicast_group,
                self._usb_target,
            ) = restore

    def _is_projects_interface(self, address: str) -> bool:
        """Whether ``address`` is the interface of the project's Bus Connection, while that is in
        use: a tunnel to it is no choice of the user's own, whose settings stay kept."""
        project = self._project_configured
        return (
            self._project_restore is not None
            and project is not None
            and split_endpoint(address) == split_endpoint(project.endpoint)
        )

    def note_own_settings(self, address: str, multicast_group: str) -> None:
        """The user set these (empty: unchanged) while the project's Bus Connection may be in use.
        An address is their own choice, also when it is the project's. A multicast group is kept
        with their own settings."""
        if address.strip():
            self._project_configured = None
        kept = self._project_restore
        if kept is not None and multicast_group.strip():
            self._project_restore = (*kept[:3], multicast_group.strip(), kept[4])

    def _apply_block_bus_writes(self) -> None:
        blocked = self._block_bus_writes_setting or self.block_bus_writes_forced
        if blocked != self._api.connection.block_bus_writes:
            self._log.info("bus writes blocked" if blocked else "bus writes allowed")
        self._api.connection.block_bus_writes = blocked


def _config_key(config: ConnectionConfig) -> tuple[object, ...]:
    """What tells two connection configurations apart for the interface."""
    secure = config.secure_config
    return (
        config.connection_type,
        config.individual_address,
        None
        if secure is None
        else (
            secure.user_id,
            secure.user_password,
            secure.device_authentication_password,
            secure.backbone_key,
        ),
    )


def _parse_individual_address(text: str) -> IndividualAddress:
    """``text`` as an individual address (area.line.device). Raises ``ValueError`` with the
    message shown when it is none."""
    try:
        return IndividualAddress(text.strip())
    except CouldNotParseAddress:
        raise ValueError(S.USB_ADDRESS_INVALID.format(address=text.strip())) from None
