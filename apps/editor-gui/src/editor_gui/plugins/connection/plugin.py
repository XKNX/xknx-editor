import asyncio
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui
from xknx.exceptions import (
    CommunicationError,
    ConfirmationError,
    CouldNotParseAddress,
)
from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor
from xknx.knxip.knxip_enum import KNXMedium
from xknx.telegram import IndividualAddress

from editor_gui import host
from editor_gui.color import color_u32
from editor_gui.device_info import application_version_text
from editor_gui.plugins.base import Logger, PanelDefinition, PluginAPI
from editor_gui.plugins.connection import settings_store
from editor_gui.plugins.connection.configured import (
    ConfiguredConnection,
    parse_fields,
    parse_parameter,
)
from editor_gui.plugins.connection.configured_ui import (
    ConfiguredConnectionsDialog,
)
from editor_gui.plugins.connection.controller import (
    TUNNEL_TYPES,
    connection_label,
    gateway_label,
    gateway_services,
    join_endpoint,
    parse_connection_type,
    usb_target_label,
)
from editor_gui.plugins.connection.controller import (
    connection_type_name as connection_type_name,
)
from editor_gui.plugins.connection.controller import (
    split_endpoint as split_endpoint,
)
from editor_gui.plugins.connection.discovery import (
    find_by_serial,
)
from editor_gui.plugins.connection.ip_server import (
    IpServerSettings,
    OpenTunnel,
    parse_tunnel_addresses,
    suggest_tunnel_addresses,
    valid_port,
)
from editor_gui.plugins.connection.local_network import local_network_hint
from editor_gui.plugins.connection.service import (
    SHOWN_IN_WINDOW,
    BusmonitorState,
    refusals_shown,
)
from editor_gui.plugins.connection.service import (
    ConnectionState as ConnectionState,
)
from editor_gui.plugins.connection.session import ConnectionSession
from editor_gui.plugins.connection.session import default_transport as default_transport
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.connection.usb import (
    ObservableUSBInterfaceThreaded,
    UsbTarget,
    emi_type_name,
    mask_version_text,
    medium_name,
    parse_rf_domain_address,
    rf_domain_address_text,
    supported_emi_type_names,
    usb_device_name,
)
from editor_gui.plugins.connection.write_guard import (
    parse_protected,
    parse_protected_entry,
    protected_patterns,
    set_protected,
)
from editor_gui.plugins.connection.xknx_usb import (
    USBDeviceInfo,
)
from editor_gui.programming import (
    DEFAULT_INDIVIDUAL_ADDRESS,
    DeviceOverview,
    ScannedDevice,
)
from editor_gui.settings_model import Setting
from editor_gui.strings import S as app_strings
from editor_gui.theme import status_color
from editor_gui.widgets.animation import animation_time
from editor_gui.widgets.checkbox import checkbox, radio_button, wrapped_checkbox
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    begin_tool_window,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import label_column_width, px, px_vec2
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.spinner import loading, spinner
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
)
from editor_gui.widgets.text_util import (
    control_hint,
    text_clipped_tooltip,
)
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.download.timeouts import bus_timeouts, set_bus_timeouts
from xknxeditor.prod.app_id import parse_app_id
from xknxeditor.proj.core.medium import MEDIUM_RF, format_domain_address

if TYPE_CHECKING:
    from editor_gui.plugins.project.program_queue import ProgramQueue
    from xknxeditor.catalog import ProductSummary

# The page of the Settings window with the connection settings.
SETTINGS_PAGE = "connection"
# How far the connected gateway's details are indented in the Gateway menu (unscaled pixels).
_DETAILS_INDENT = 10.0


# How long a connection has to be lost before the status bar and the Gateway menu show it. xknx
# tries to reconnect a tunnel at once and then every 3 seconds, so an interruption the first
# attempt ends does not make them flicker, and one that lasts shows before the second attempt.
_SHOW_LOST_SECONDS = 2.0


def _render_no_gateways() -> None:
    imgui.text_disabled(S.NO_GATEWAYS_FOUND)
    if (hint := local_network_hint()) is not None:
        imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(320))
        imgui.text_disabled(hint)
        imgui.pop_text_wrap_pos()


def _progmode_label_width() -> float:
    return label_column_width(
        S.PROGMODE_STATUS,
        S.PROGMODE_MANUFACTURER,
        S.PROGMODE_PRODUCT,
        S.PROGMODE_APPLICATION,
        S.PROGMODE_APP_VERSION,
        S.PROGMODE_MASK,
        S.PROGMODE_SERIAL,
        S.PROGMODE_ORDER,
        S.PROGMODE_HARDWARE,
        minimum=160.0,
    )


def _row_button(label: str) -> bool:
    """A button beside the previous item, or below it where the row has no room (a narrow
    screen); returns whether it was clicked."""
    width = imgui.calc_text_size(label.split("##")[0]).x + 2 * (
        imgui.get_style().frame_padding.x
    )
    imgui.same_line()
    if imgui.get_content_region_avail().x < width:
        imgui.new_line()
    return bool(imgui.button(label))


def tunnel_host(parameter: str) -> str | None:
    """The address a Bus Connection (a ``<BusAccess>`` ``Parameter``) tunnels to, for a
    KNXnet/IP tunnelling one (``Type=IpTunneling;HostAddress=…;IpPort=…``): its host, with
    ``:port`` when not 3671; None for any other kind."""
    tunnel = parse_parameter(parameter)
    return join_endpoint(tunnel.host, tunnel.port) if tunnel is not None else None


def tunnel_type(parameter: str) -> ConnectionType:
    """The tunnelling a Bus Connection (a ``<BusAccess>`` ``Parameter``) asks for: over TCP for
    ``ProtocolType=Tcp``, else over UDP."""
    if parse_fields(parameter).get("protocoltype", "").lower() == "tcp":
        return ConnectionType.TUNNELING_TCP
    return ConnectionType.TUNNELING


class _OperationConnector:
    """The connection plugin as the connection service's ``OperationConnector``."""

    def __init__(self, plugin: "ConnectionPlugin") -> None:
        self._plugin = plugin

    def open(self) -> Future[None]:
        return self._plugin.open_for_operation()

    def release(self) -> None:
        self._plugin.release_operation()

    def opened_for_operations(self) -> bool:
        return self._plugin.opened_for_operations

    def submit(self, fn: Callable[[], None]) -> None:
        self._plugin.on_main_thread(fn)


class ConnectionPlugin(ConnectionSession):
    name = "connection"
    _configured_dialog: ConfiguredConnectionsDialog | None = None
    # The project the dialog was opened for (its session, see ProjectService.download_generation).
    _configured_project = -1
    _configured_in_settings = False

    def __init__(self, api: PluginAPI) -> None:
        super().__init__(api)
        api.connection.set_logger(Logger(api.log, "connection"))

        # The USB Interface dialog, its address field and the result of the last check.
        self._usb_interface_open = False
        self._usb_interface_shown = False
        self._usb_address_text = ""
        self._usb_address_checking = False
        self._usb_address_error: str | None = None
        self._usb_address_free: tuple[str, bool] | None = None
        # The same for the domain address of a KNX RF interface (set_usb_interface_domain_address).
        self._usb_domain_text = ""
        self._usb_domain_error: str | None = None
        # Local device access (Settings > Connection, the Gateway menu, the USB Interface
        # dialog): a USB connection reaches the interface's own device through its cEMI
        # Transport Layer instead of the bus; whether the dialog switches it, and why it failed.
        self._usb_local_error: str | None = None
        # KNXnet/IP server fields in the USB Interface dialog until applied.
        self._ip_busy = False
        self._ip_port_text = ""
        self._ip_addresses_text = ""
        self._ip_name_text = ""
        self._ip_draft: IpServerSettings | None = None
        self._ip_error: str | None = None
        # Block Bus Writes as ticked in the startup question (None: untouched).
        self._startup_question_block: bool | None = None
        # Protected Group Addresses as typed in the Settings window, until applied.
        self._protected_draft: str | None = None
        self._panels: list[PanelDefinition] = []
        self._load_saved_settings()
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

        # "Devices in programming mode" window state (opened from the Diagnostics menu).
        self._progmode_open = False
        # Opens the Settings window on a page (set by the app).
        self.open_settings: Callable[[str], None] | None = None
        self._progmode_scanning = False
        self._progmode_scanned = (
            False  # a scan has completed at least once (empty vs. not-yet-run)
        )
        self._progmode_results: list[ScannedDevice] = []
        self._progmode_error: str | None = (
            None  # last scan's failure, shown in the window
        )

        self._select_shown = False
        self._select_ip = ""
        # Configured Connections (read with the saved settings above): their dialog, and whether
        # it was opened from the Settings window (it is drawn there).
        self._configured_dialog = ConfiguredConnectionsDialog(
            self._apply_configured,
            notify=api.notify or (lambda _text: None),
            warn=api.tell_refused,
            stored=self._stored_configured,
        )
        self._configured_in_settings = False
        api.connection.operation_connector = _OperationConnector(self)

    def save_settings(self) -> None:
        self._save_current_settings()

    def discovery_runner(self) -> Callable[[Coroutine[Any, Any, None]], None]:
        return self._run_async

    def open_configured_connections(self, *, in_settings: bool = False) -> None:
        """Open the Configured Connections dialog (``in_settings``: from the Settings window,
        which then draws it)."""
        dialog = self._configured_dialog
        if dialog is None or dialog.is_open:
            return
        self._configured_in_settings = in_settings
        self._configured_project = self._api.project.download_generation
        dialog.open(
            self._configured,
            self.project_connection(),
            project_open=self._api.project.is_open,
        )

    def _stored_configured(
        self,
    ) -> tuple[list[ConfiguredConnection], ConfiguredConnection | None]:
        """What the Configured Connections dialog's OK has to keep: the connections, and the
        project's connection. With another project open, that of the project it was opened for."""
        dialog = self._configured_dialog
        if (
            dialog is not None
            and self._api.project.download_generation != self._configured_project
        ):
            return self.configured_connections, dialog.project_before
        return self.configured_connections, self.project_connection()

    def _apply_configured(
        self,
        connections: list[ConfiguredConnection],
        project: ConfiguredConnection | None,
        changed: bool,
    ) -> None:
        """The Configured Connections dialog's OK: the connections, and the project's
        connection when its marking changed. Not that of another project opened meanwhile (over
        MCP)."""
        self.set_configured_connections(connections)
        if not changed:
            return
        if self._api.project.download_generation != self._configured_project:
            self._api.tell_refused(S.CONFIGURED_PROJECT_CHANGED)
            return
        self.set_project_connection(project)

    def _load_saved_settings(self) -> None:
        settings = settings_store.load()
        self._controller_ip = settings.controller_ip
        self._multicast_group = settings.multicast_group
        self._connection_type = settings.connection_type
        self._preferred_gateway_ip = settings.preferred_gateway_ip
        self._usb_target = settings.usb_target
        self._usb_addresses = settings.usb_addresses
        self._usb_local_device = settings.usb_local_device
        self._ip_settings = settings.ip_settings
        self._api.connection.use_serial_number = settings.use_serial_number
        self._connect_at_startup = settings.connect_at_startup
        if self._connect_at_startup is None and host.home_assistant():
            self._connect_at_startup = True  # not asked there
        self._use_project_bus = settings.use_project_bus
        self._configured = settings.configured
        self._block_bus_writes_setting = settings.block_bus_writes
        self._apply_block_bus_writes()
        self._load_protected(settings.protected_group_addresses)
        set_bus_timeouts(settings.timeouts)

    def _save_current_settings(self) -> None:
        # The settings of their own, not those a connection through the project's Bus
        # Connection or one opened for operations puts in place while it is open.
        kept = self._project_restore or self._operation_restore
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
                preferred_gateway_ip=self._preferred_gateway_ip,
                usb_target=usb_target,
                usb_addresses=self._usb_addresses,
                usb_local_device=self._usb_local_device,
                ip_settings=self._ip_settings,
                use_serial_number=self._api.connection.use_serial_number,
                connect_at_startup=self._connect_at_startup,
                use_project_bus=self._use_project_bus,
                configured=self._configured,
                block_bus_writes=self._block_bus_writes_setting,
                protected_group_addresses=" ".join(protected_patterns()),
                timeouts=bus_timeouts(),
            )
        )

    def _operation_status(self, queue: "ProgramQueue") -> str:
        from editor_gui.plugins.project.ui.program_queue import operation_status

        return operation_status(queue, self._api.connection)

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
        if self._usb_address_busy or self._usb_address_checking:
            raise ValueError(S.USB_ADDRESS_BUSY)
        if self._usb_domain_busy:
            raise ValueError(S.USB_DOMAIN_ADDRESS_BUSY)
        if self._usb_local_busy:
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        self._usb_address_error = None
        self._usb_address_free = None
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
            self._usb_address_error = S.USB_ADDRESS_FAILED.format(error=error)
            raise ConnectionError(self._usb_address_error)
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
            or self._usb_address_checking
            or self._usb_domain_busy
            or self._usb_local_busy
        ):
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        self._usb_local_error = None
        info = self.usb_info
        if (
            not self.connected
            or self._usb_target is None
            or (info is not None and info.transport_layer == local_device)
        ):
            if local_device != self._usb_local_device:
                self._usb_local_device = local_device
                self._save_current_settings()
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
                self._save_current_settings()
                return
            self._usb_local_device = local_device
            error = await self._reopen_usb_writing(session)
            if error is None:
                self._save_current_settings()
                self._log.info("local device access", on=local_device)
                return
            # the reopen started on the failure uses the choice as it was
            self._usb_local_device = previous
            self._usb_local_error = S.USB_LOCAL_DEVICE_FAILED.format(error=error)
            raise ConnectionError(self._usb_local_error)
        finally:
            self._usb_local_busy = False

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
            self._save_current_settings()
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

    def ip_server_status_text(self) -> str | None:
        """The KNXnet/IP server as the status bar and the Gateway menu show it while it runs."""
        port = self._ip_server.port
        if port is None:
            return None
        count = len(self._ip_server.tunnels())
        return S.IP_SERVER_RUNNING(count).format(port=port, count=count)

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
        if self._usb_address_busy or self._usb_address_checking:
            raise ValueError(S.USB_ADDRESS_BUSY)
        if self._usb_domain_busy:
            raise ValueError(S.USB_DOMAIN_ADDRESS_BUSY)
        if self._usb_local_busy:
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        self._usb_domain_error = None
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
                self._usb_domain_error = S.USB_DOMAIN_ADDRESS_FAILED.format(error=err)
                raise ConnectionError(self._usb_domain_error) from err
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
        if self._usb_address_busy or self._usb_address_checking:
            raise ValueError(S.USB_ADDRESS_BUSY)
        if self._usb_local_busy:
            raise ValueError(S.USB_LOCAL_DEVICE_BUSY)
        if reason := self._api.connection.local_device_refusal(str(address)):
            raise ValueError(reason)
        future = self._api.connection.individual_address_occupied(str(address))
        if future is None:
            raise ValueError(S.USB_NOT_CONNECTED_HERE)
        self._usb_address_checking = True
        self._usb_address_error = None
        self._usb_address_free = None

        def checked(done: Future[Any]) -> None:
            self._usb_address_checking = False
            try:
                occupied = bool(done.result())
            except Exception as err:
                self._log.warning(
                    "individual address check failed",
                    address=str(address),
                    error=str(err),
                    shown=SHOWN_IN_WINDOW,
                )
                self._usb_address_error = S.USB_ADDRESS_CHECK_FAILED.format(error=err)
                return
            self._log.info(
                "individual address checked", address=str(address), used=occupied
            )
            self._usb_address_free = (str(address), not occupied)

        future.add_done_callback(checked)
        return future

    @property
    def shown_target(self) -> str:
        """The connection target as the status bar and the Gateway menu show it: with local
        device access through a USB interface, also that and the device's address."""
        target = self._connection_target
        if not self.local_device_connected:
            return target
        info = self.usb_info
        address = (
            str(info.individual_address)
            if info is not None and info.individual_address is not None
            else S.LOCAL_DEVICE_ADDRESS_UNKNOWN
        )
        return S.STATUS_LOCAL_DEVICE.format(target=target, address=address)

    @property
    def _shown_as_lost(self) -> bool:
        """Whether the open connection is shown as lost: once it is for a moment."""
        lost_for = self._api.connection.interrupted_for
        return lost_for is not None and lost_for >= _SHOW_LOST_SECONDS

    def _open_select_connection(self) -> None:
        """Ask the user for the connection of the waiting operations ("Select Connection")."""
        self._select_open = True
        self._select_ip = self._controller_ip
        if not self._scanning:
            self.scan()

    def _render_select_connection(self) -> None:
        """The "Select Connection" dialog: why no connection could be opened (the attempts that
        failed) and the interfaces found, or one entered, to use instead."""
        if (
            self._operation_pending is not None
            and not self._operation_users
            and self._state != ConnectionState.CONNECTING
        ):
            # The operations that waited were canceled, e.g. by an MCP client. Looked at here, so
            # the dialog stays for one that took their place meanwhile.
            self._cancel_select_connection()
        title = f"{S.SELECT_CONNECTION_TITLE}###select_connection"
        if closed_by_error(title):
            self._select_shown = False
            self._cancel_select_connection()
        if self._select_open and not self._select_shown:
            imgui.open_popup(title)
            self._select_shown = True
        if not self._select_shown:
            return
        if not begin_dialog(title, width=460.0):
            self._select_shown = False
            return
        if not self._select_open:
            imgui.close_current_popup()
            end_dialog()
            return
        failures = self._select_failures
        imgui.text_wrapped(
            S.SELECT_CONNECTION_SPECIFIC.format(name=failures[0][0])
            if failures
            else S.SELECT_CONNECTION_AUTOMATIC
        )
        for name, error in failures:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(
                S.SELECT_CONNECTION_FAILED.format(name=name, error=error)
            )
            imgui.pop_style_color()
        imgui.text_wrapped(S.SELECT_CONNECTION_INSTEAD)
        imgui.separator()
        connecting = self._state == ConnectionState.CONNECTING
        imgui.begin_disabled(connecting)
        imgui.text_disabled(S.SECTION_DISCOVERED)
        if self._scanning or connecting:
            imgui.same_line()
            spinner("##select-spinner")
        for gateway in self._gateways:
            label = gateway_label(gateway)
            if imgui.selectable(f"{label}##select_{gateway.ip_addr}", False)[0]:
                self._connect_for_operation(
                    label, join_endpoint(gateway.ip_addr, gateway.port), gateway
                )
        if not self._gateways and not self._scanning:
            _render_no_gateways()
        if self._configured:
            imgui.text_disabled(S.CONFIGURED_TITLE)
            for index, connection in enumerate(self._configured):
                label = connection_label(connection)
                if imgui.selectable(f"{label}##select_configured_{index}", False)[0]:
                    self._connect_for_operation(
                        label,
                        connection.endpoint,
                        None,
                        connection_type=self.tunnel_type_of(connection),
                    )
        imgui.text_disabled(S.SECTION_USB)
        for device in self._usb_devices:
            label = self._usb_option_label(device)
            if imgui.selectable(label, False)[0]:
                self._connect_usb_for_operation(label.split("##")[0], device)
        if not self._usb_devices and not self._scanning:
            imgui.text_disabled(S.NO_USB_INTERFACES)
        imgui.text_disabled(S.SECTION_MANUAL)
        imgui.set_next_item_width(px(180))
        _, self._select_ip = imgui.input_text("IP##select_ip", self._select_ip)
        imgui.same_line()
        host = self._select_ip.strip()
        imgui.begin_disabled(not host)
        if imgui.button(f"{S.MENU_CONNECT}##select_connect"):
            self._connect_for_operation(host, host, None)
        imgui.end_disabled()
        imgui.end_disabled()
        if dialog_buttons(S.SELECT_CONNECTION_CANCEL) == 0:
            self._cancel_select_connection()
            imgui.close_current_popup()
        end_dialog()

    def _render_disconnect_question(self) -> None:
        """The question before a disconnect that would cut bus operations off, until it is
        answered, the last operation has ended or the connection is closed otherwise. It waits for
        an open menu or dialog to close."""
        title = f"{app_strings.EXIT_PENDING_TITLE}###disconnect-pending"
        if closed_by_error(title):
            self._disconnect_asked = False
        operation = self.operation_on_connection if self._disconnect_asked else None
        self._disconnect_asked = operation is not None
        if self._disconnect_asked and not imgui.is_popup_open(
            "", imgui.PopupFlags_.any_popup
        ):
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if operation is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.DISCONNECT_PENDING_TEXT)
        imgui.spacing()
        imgui.text_wrapped(operation)
        clicked = dialog_buttons(S.DISCONNECT_ANYWAY, app_strings.EXIT_KEEP_WORKING)
        if clicked is not None:
            self._disconnect_asked = False
            imgui.close_current_popup()
            if clicked == 0:
                self.disconnect(interrupt=True)
        end_dialog()

    def _render_startup_question(self) -> None:
        """The first start's question whether to connect at startup. Closed without an answer it
        comes again on the next start; closed by another dialog (the progress of opening the
        project given at the start), once that one is gone."""
        title = f"{S.STARTUP_QUESTION_TITLE}###startup_question"
        if closed_by_error(title):
            self._startup_question_due = False
        if self._startup_question_due and not imgui.is_popup_open(
            "", imgui.PopupFlags_.any_popup_id
        ):
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if not self._startup_question_due:
            # Answered by an MCP client, with the setting.
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.STARTUP_QUESTION_TEXT)
        imgui.spacing()
        chosen = self._startup_question_block
        imgui.begin_disabled(self._block_bus_writes_forced)
        changed, block = wrapped_checkbox(
            f"{S.SETTING_BLOCK_BUS_WRITES}##startup_question_block",
            self._api.connection.block_bus_writes if chosen is None else chosen,
        )
        imgui.end_disabled()
        if changed:
            self._startup_question_block = block
        control_hint(S.SETTING_BLOCK_BUS_WRITES_HINT)
        closed = 2
        clicked = dialog_buttons(
            S.MENU_CONNECT, S.BTN_DONT_CONNECT, close_result=closed
        )
        if clicked is not None:
            imgui.close_current_popup()
            self._startup_question_due = False
            if clicked != closed:
                self._answer_startup_question(
                    clicked == 0, self._startup_question_block
                )
        end_dialog()

    def render_status_indicator(self) -> None:
        draw_list = imgui.get_window_draw_list()
        cursor = imgui.get_cursor_screen_pos()
        text_height = imgui.get_text_line_height()
        center = imgui.ImVec2(cursor.x + px(5), cursor.y + text_height / 2)

        if self._shown_as_lost:
            draw_list.add_circle_filled(center, px(4), color_u32(0.95, 0.6, 0.15, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            imgui.text_colored(status_color("warning"), app_strings.WEB_RECONNECTING)
        elif self.busmonitor_active:
            draw_list.add_circle_filled(center, px(4), color_u32(0.95, 0.6, 0.15, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            imgui.text_colored(
                status_color("warning"),
                S.STATUS_BUSMONITOR.format(ip=self._busmonitor_target),
            )
            if imgui.is_item_hovered():
                imgui.set_tooltip(S.STATUS_BUSMONITOR_HINT)
        elif self._state == ConnectionState.CONNECTED:
            # A steady dot: a connection that lasts is no reason to redraw the status bar (in the
            # browser view, to send it again) all the time.
            draw_list.add_circle_filled(center, px(4), color_u32(0.2, 0.8, 0.3, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            target = self.shown_target
            if self._gateway_info and self._gateway_info.name:
                name = "".join(
                    c for c in self._gateway_info.name if c.isprintable()
                ).strip()
                if name:
                    target = f"{name} @ {target}"
            imgui.text(S.STATUS_CONNECTED.format(ip=target))
            if (server := self.ip_server_status_text()) is not None:
                imgui.same_line()
                imgui.text_disabled(f"|  {server}")
        elif self._state == ConnectionState.CONNECTING:
            spin = (animation_time() * 4) % 1.0
            draw_list.add_circle_filled(
                center, px(4), color_u32(0.8, 0.7, 0.2, 0.5 + 0.5 * spin)
            )
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            imgui.text_disabled(S.STATUS_CONNECTING)
        elif self._state == ConnectionState.ERROR:
            draw_list.add_circle_filled(center, px(4), color_u32(0.8, 0.2, 0.2, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            error_short = (
                self._error_message[:60]
                if self._error_message
                else S.STATUS_UNKNOWN_ERROR
            )
            imgui.text_colored(
                status_color("error"),
                S.STATUS_ERROR.format(error=error_short),
            )
            if self._error_message and imgui.is_item_hovered():
                imgui.set_tooltip(self._error_message)
        else:
            draw_list.add_circle_filled(center, px(4), color_u32(0.5, 0.5, 0.5, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            imgui.text_disabled(S.STATUS_DISCONNECTED)
        if self._api.connection.block_bus_writes:
            # Clickable (touch has no hover): opens the setting.
            imgui.same_line()
            imgui.text_colored(status_color("warning"), S.STATUS_WRITES_BLOCKED)
            if imgui.is_item_hovered():
                imgui.set_tooltip(S.STATUS_WRITES_BLOCKED_HINT)
            if imgui.is_item_clicked() and self.open_settings is not None:
                self.open_settings(SETTINGS_PAGE)

    def _open_progmode_window(self) -> None:
        """Open the 'Devices in programming mode' window and kick off a first scan."""
        self._progmode_open = True
        self._scan_progmode()

    def _scan_progmode(self) -> None:
        """Broadcast for devices in programming mode and read each one's dossier. Results and the
        scanning flag are updated from the async done-callback and read by ``render_window`` each
        frame (the same direct cross-thread assignment the gateway scan uses)."""
        if self._progmode_scanning:
            return
        connection = self._api.connection
        with refusals_shown():  # in the window
            future = connection.scan_programming_mode()
        if future is None:
            self._progmode_results = []
            self._progmode_error = connection.take_refusal(common=True)
            return
        self._progmode_scanning = True
        self._progmode_error = None

        def _done(f: "Future[Any]") -> None:
            self._progmode_scanning = False
            self._progmode_scanned = True
            try:
                self._progmode_results = f.result()
            except ConfirmationError as e:  # interface did not ack the broadcast
                self._log.error(
                    "programming-mode scan failed", error=str(e), shown=SHOWN_IN_WINDOW
                )
                self._progmode_results = []
                self._progmode_error = S.PROGMODE_NO_CONFIRM
            except (
                Exception
            ) as e:  # bus timeout / xknx error (also logged by the service)
                self._log.error(
                    "programming-mode scan failed", error=str(e), shown=SHOWN_IN_WINDOW
                )
                self._progmode_results = []
                self._progmode_error = S.PROGMODE_SCAN_FAILED.format(error=str(e))

        future.add_done_callback(_done)

    def render_window(self) -> None:
        """The 'Devices in programming mode' window, the "Select Connection" dialog, the first
        start's question and the question before a disconnect; called from the overlay pass."""
        self._render_startup_question()
        self._render_disconnect_question()
        self._render_select_connection()
        self._render_usb_interface()
        if not self._configured_in_settings:
            self._render_configured_dialog()
        if not self._progmode_open:
            return
        expanded, open_state = begin_tool_window(
            f"{S.PROGMODE_TITLE}###progmode_window", True, width=30 * 16, height=24 * 16
        )
        self._progmode_open = bool(open_state)
        if expanded:
            self._render_progmode_contents()
        imgui.end()

    def open_usb_interface(self) -> None:
        """Open the USB Interface dialog of the connected USB interface."""
        info = self.usb_info
        address = info.individual_address if info is not None else None
        self._usb_address_text = str(address) if address is not None else ""
        self._usb_address_error = None
        self._usb_address_free = None
        self._usb_domain_text = rf_domain_address_text(
            info.rf_domain_address if info is not None else None
        )
        self._usb_domain_error = None
        self._reset_ip_server_fields()
        self._usb_interface_open = True

    def _reset_ip_server_fields(self) -> None:
        """The fields of the KNXnet/IP Server section as kept; free addresses of the interface's
        line suggested while none are."""
        settings = self._ip_settings
        self._ip_draft = settings
        self._ip_port_text = str(settings.port)
        self._ip_addresses_text = " ".join(
            settings.tunnel_addresses or self.suggest_ip_server_addresses()
        )
        self._ip_name_text = settings.name
        self._ip_error = None

    def _ip_server_draft(self) -> IpServerSettings | None:
        """The settings of the KNXnet/IP Server section as entered; None when the port is no
        number."""
        draft = self._ip_draft or self._ip_settings
        try:
            port = int(self._ip_port_text.strip())
        except ValueError:
            return None
        return replace(
            draft,
            port=port,
            tunnel_addresses=tuple(parse_tunnel_addresses(self._ip_addresses_text)),
            name=self._ip_name_text.strip() or draft.name,
        )

    def _render_ip_server(self) -> None:
        """The "KNXnet/IP Server" section of the USB Interface dialog: its settings, applied
        with Apply (which starts or stops it while connected), its state and its tunnels."""
        imgui.push_id("ip_server")
        if not collapsing_header(f"{S.IP_SERVER_HEADER}###ip_server"):
            imgui.pop_id()
            return
        draft = self._ip_draft or self._ip_settings
        imgui.begin_disabled(self._ip_busy)
        changed, enabled = wrapped_checkbox(
            f"{S.IP_SERVER_ENABLED}##ip_enabled", draft.enabled
        )
        if changed:
            draft = replace(draft, enabled=enabled)
        control_hint(S.IP_SERVER_HINT)
        imgui.align_text_to_frame_padding()
        imgui.text(S.IP_SERVER_PORT)
        imgui.same_line()
        imgui.set_next_item_width(px(70))
        _, self._ip_port_text = imgui.input_text("##ip_port", self._ip_port_text)
        same_line_if_fits(px(190) + imgui.calc_text_size(S.IP_SERVER_LISTEN).x)
        imgui.align_text_to_frame_padding()
        imgui.text(S.IP_SERVER_LISTEN)
        imgui.same_line()
        listen_names = {
            "all": S.IP_SERVER_LISTEN_ALL,
            "localhost": S.IP_SERVER_LISTEN_LOCAL,
        }
        imgui.set_next_item_width(px(180))
        if begin_combo("##ip_listen", listen_names[draft.listen]):
            for key, name in listen_names.items():
                if imgui.selectable(f"{name}##ip_listen_{key}", key == draft.listen)[0]:
                    draft = replace(
                        draft, listen="localhost" if key == "localhost" else "all"
                    )
            end_combo()
        changed, discovery = checkbox(
            f"{S.IP_SERVER_DISCOVERY}##ip_discovery", draft.discovery
        )
        if changed:
            draft = replace(draft, discovery=discovery)
        same_line_if_fits(button_width(S.IP_SERVER_TCP) + px(24))
        changed, tcp = checkbox(f"{S.IP_SERVER_TCP}##ip_tcp", draft.tcp)
        if changed:
            draft = replace(draft, tcp=tcp)
        imgui.align_text_to_frame_padding()
        imgui.text(S.IP_SERVER_ADDRESSES)
        imgui.same_line()
        imgui.set_next_item_width(
            max(
                px(120),
                imgui.get_content_region_avail().x
                - button_width(S.IP_SERVER_SUGGEST)
                - imgui.get_style().item_spacing.x,
            )
        )
        _, self._ip_addresses_text = imgui.input_text(
            "##ip_addresses", self._ip_addresses_text
        )
        if _row_button(f"{S.IP_SERVER_SUGGEST}##ip_suggest"):
            suggested = self.suggest_ip_server_addresses()
            if suggested:
                self._ip_addresses_text = " ".join(suggested)
        imgui.align_text_to_frame_padding()
        imgui.text(S.IP_SERVER_NAME)
        imgui.same_line()
        imgui.set_next_item_width(px(200))
        _, self._ip_name_text = imgui.input_text("##ip_name", self._ip_name_text)
        self._ip_draft = draft
        entered = self._ip_server_draft()
        imgui.begin_disabled(entered is None or entered == self._ip_settings)
        applied = imgui.button(f"{S.IP_SERVER_APPLY}##ip_apply")
        imgui.end_disabled()
        imgui.end_disabled()
        if applied and entered is not None:
            self._apply_ip_server(entered)
        error = (
            S.IP_SERVER_PORT_INVALID.format(port=self._ip_port_text.strip())
            if entered is None
            else self._ip_error
        )
        if self._ip_busy:
            loading("##ip_spinner", S.IP_SERVER_BUSY)
        elif error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(error)
            imgui.pop_style_color()
        self._render_ip_server_state()
        imgui.pop_id()

    def _apply_ip_server(self, settings: IpServerSettings) -> None:
        """Apply the section's settings; a reason they can't be is shown below them."""
        self._ip_error = None
        try:
            future = self.configure_ip_server(settings)
        except ValueError as err:
            self._ip_error = str(err)
            return

        def done(result: Future[None]) -> None:
            error = result.exception() if not result.cancelled() else None
            if error is not None:
                self._ip_error = str(error)

        future.add_done_callback(done)

    def _render_ip_server_state(self) -> None:
        """Whether the KNXnet/IP server runs, on which port, and its open tunnels."""
        status = self.ip_server_status_text()
        if status is None:
            error = self.ip_server_error
            if error and not self._ip_error:
                imgui.push_style_color(imgui.Col_.text, status_color("error"))
                imgui.text_wrapped(error)
                imgui.pop_style_color()
            else:
                imgui.text_disabled(S.IP_SERVER_STOPPED)
            return
        imgui.text_colored(status_color("success"), status)
        tunnels = self.ip_server_tunnels()
        if not tunnels:
            imgui.text_disabled(S.IP_SERVER_NO_TUNNELS)
            return
        flags = (
            imgui.TableFlags_.borders_inner_v
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
        )
        if not begin_data_table("##ip_tunnels", 4, flags):
            return
        fixed = imgui.TableColumnFlags_.width_fixed
        imgui.table_setup_column(S.IP_SERVER_CHANNEL, fixed)
        imgui.table_setup_column(
            S.IP_SERVER_CLIENT, imgui.TableColumnFlags_.width_stretch
        )
        imgui.table_setup_column(S.IP_SERVER_PROTOCOL, fixed)
        imgui.table_setup_column(S.IP_SERVER_ADDRESS, fixed)
        data_table_headers()
        for tunnel in tunnels:
            imgui.table_next_row()
            imgui.table_set_column_index(0)
            imgui.text(str(tunnel.channel))
            imgui.table_set_column_index(1)
            text_clipped_tooltip(tunnel.client)
            imgui.table_set_column_index(2)
            imgui.text(tunnel.protocol)
            imgui.table_set_column_index(3)
            imgui.text(tunnel.address)
        imgui.end_table()

    def _render_usb_interface(self) -> None:
        """The "USB Interface" dialog: what the connected USB interface reported, and its
        individual address, set on the interface with Apply (or Enter in the field), with a check
        whether a device on the bus uses an address; a KNX RF interface's domain address the
        same way, also taken from one of the project's RF lines."""
        title = f"{S.USB_INTERFACE_TITLE}###usb_interface"
        if self._usb_interface_open and not self._usb_interface_shown:
            imgui.open_popup(title)
            self._usb_interface_shown = True
        if not self._usb_interface_shown:
            return
        # wide enough for the frames and tunnel tables (data tables need 560 not to scroll sideways)
        if not begin_dialog(title, width=640.0):
            self._usb_interface_shown = False
            self._usb_interface_open = False
            return
        target = self._usb_target
        if not self._usb_interface_open or target is None:
            self._usb_interface_open = False
            imgui.close_current_popup()
            end_dialog()
            return
        info = self.usb_info
        imgui.text(S.GATEWAY_NAME.format(name=target.name))
        if target.serial_number:
            imgui.text(S.USB_SERIAL_NUMBER.format(serial=target.serial_number))
        if info is not None:
            imgui.text(S.USB_MAX_APDU_LENGTH.format(length=info.max_apdu_length))
            imgui.text(S.USB_EMI_TYPE.format(emi=emi_type_name(info.emi_type)))
            imgui.text(
                S.USB_SUPPORTED_EMI_TYPES.format(
                    types=", ".join(supported_emi_type_names(info.supported_emi_types))
                )
            )
            if info.mask_version is not None:
                imgui.text(
                    S.USB_MASK_VERSION.format(mask=mask_version_text(info.mask_version))
                )
            if info.medium is not None:
                imgui.text(S.USB_MEDIUM.format(medium=medium_name(info.medium)))
        busy = (
            self._usb_address_busy
            or self._usb_address_checking
            or self._usb_domain_busy
            or self._usb_local_busy
        )
        imgui.separator()
        self._render_usb_local_device(busy)
        local = info is not None and info.transport_layer
        imgui.separator()
        imgui.begin_disabled(busy or not self.connected)
        imgui.align_text_to_frame_padding()
        imgui.text(S.USB_ADDRESS_LABEL)
        imgui.same_line()
        imgui.set_next_item_width(px(110))
        entered, self._usb_address_text = imgui.input_text(
            "##usb_address",
            self._usb_address_text,
            imgui.InputTextFlags_.enter_returns_true,
        )
        current = (
            str(info.individual_address)
            if info is not None and info.individual_address is not None
            else ""
        )
        # The address the interface has: nothing to apply, and the interface uses it (a check
        # could be answered by the interface itself).
        changed = self._usb_address_text.strip() != current
        imgui.begin_disabled(not changed)
        applied = _row_button(f"{S.USB_ADDRESS_APPLY}##usb_address_apply")
        # the own device is all the connection reaches: no other one can be asked
        checked = not local and _row_button(f"{S.USB_ADDRESS_FREE}##usb_address_free")
        imgui.end_disabled()
        # Enter in the field applies it too
        if applied or (entered and changed):
            self._start_usb_address(self.set_usb_interface_address)
        if checked:
            self._start_usb_address(self.check_usb_interface_address)
        imgui.end_disabled()
        if self._usb_local_busy:
            pass  # shown at the local device access
        elif busy or (self._state == ConnectionState.CONNECTING):
            loading(
                "##usb_address_spinner",
                S.USB_ADDRESS_CHECKING
                if self._usb_address_checking
                else S.USB_ADDRESS_SETTING,
            )
        elif self._usb_address_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self._usb_address_error)
            imgui.pop_style_color()
        elif self._usb_address_free is not None:
            address, free = self._usb_address_free
            imgui.push_style_color(
                imgui.Col_.text, status_color("success" if free else "warning")
            )
            imgui.text_wrapped(
                (S.USB_ADDRESS_IS_FREE if free else S.USB_ADDRESS_NOT_FREE).format(
                    address=address
                )
            )
            imgui.pop_style_color()
        if not target.keeps_address:
            # wrapped: a line of its own would widen the dialog past a narrow screen
            imgui.push_style_color(
                imgui.Col_.text, imgui.get_style().color_(imgui.Col_.text_disabled)
            )
            imgui.text_wrapped(S.USB_ADDRESS_HINT_VOLATILE)
            imgui.pop_style_color()
        if info is not None and info.medium is KNXMedium.RF:
            self._render_usb_domain_address(info.rf_domain_address, busy)
        imgui.separator()
        self._render_ip_server()
        if dialog_buttons(S.USB_INTERFACE_CLOSE) == 0:
            self._usb_interface_open = False
            imgui.close_current_popup()
        end_dialog()

    def _render_usb_domain_address(self, current: bytes | None, busy: bool) -> None:
        """The domain address row of the USB Interface dialog, for a KNX RF interface."""
        imgui.separator()
        imgui.begin_disabled(busy or not self.connected)
        imgui.align_text_to_frame_padding()
        imgui.text(S.USB_DOMAIN_ADDRESS_LABEL)
        imgui.same_line()
        imgui.set_next_item_width(px(130))
        entered, self._usb_domain_text = imgui.input_text(
            "##usb_domain",
            self._usb_domain_text,
            imgui.InputTextFlags_.enter_returns_true,
        )
        changed = self._usb_domain_text.strip().upper() != rf_domain_address_text(
            current
        )
        imgui.begin_disabled(not changed)
        applied = _row_button(f"{S.USB_ADDRESS_APPLY}##usb_domain_apply")
        imgui.end_disabled()
        if applied or (entered and changed):
            self._start_usb_domain_address()
        lines = self.project_rf_domain_addresses()
        if lines:
            imgui.align_text_to_frame_padding()
            imgui.text(S.USB_DOMAIN_ADDRESS_FROM_LINE)
            imgui.same_line()
            imgui.set_next_item_width(min(px(260), imgui.get_content_region_avail().x))
            if begin_combo("##usb_domain_line", ""):
                for index, (label, text) in enumerate(lines):
                    item = f"{label}  ({text})##usb_domain_line_{index}"
                    if imgui.selectable(item, text == self._usb_domain_text)[0]:
                        self._usb_domain_text = text
                end_combo()
        imgui.end_disabled()
        if self._usb_domain_busy:
            loading("##usb_domain_spinner", S.USB_DOMAIN_ADDRESS_SETTING)
        elif self._usb_domain_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self._usb_domain_error)
            imgui.pop_style_color()
        control_hint(S.USB_DOMAIN_ADDRESS_HINT)

    def _start_usb_domain_address(self) -> None:
        """Set the domain address in the dialog's field; a reason it can't is shown there."""
        try:
            self.set_usb_interface_domain_address(self._usb_domain_text)
        except ValueError as err:
            self._usb_domain_error = str(err)

    def project_rf_domain_addresses(self) -> list[tuple[str, str]]:
        """The RF lines of the open project with a domain address, as (line, domain address)
        pairs: the line's address and name, and its domain address as lines show it."""
        project = self._api.project
        result: list[tuple[str, str]] = []
        for area in project.get_areas():
            for line in project.get_lines(area.id):
                if line.medium_type != MEDIUM_RF or line.domain_address is None:
                    continue
                address = f"{area.area_number}.{line.line_number}"
                label = f"{address} {line.name}".strip()
                result.append(
                    (label, format_domain_address(MEDIUM_RF, line.domain_address))
                )
        return result

    def _start_usb_address(self, start: Callable[[str], Future[Any]]) -> None:
        """Set or check the address in the dialog's field; a reason it can't is shown there."""
        try:
            start(self._usb_address_text)
        except ValueError as err:
            self._usb_address_error = str(err)

    def _render_usb_local_device(self, busy: bool) -> None:
        """The local device access row of the USB Interface dialog: switches the open
        connection between the bus and the interface's own device."""
        info = self.usb_info
        connected_local = info is not None and info.transport_layer
        imgui.begin_disabled(busy or not self.connected)
        changed, local_device = wrapped_checkbox(
            f"{S.USB_LOCAL_DEVICE_OPTION}##usb_interface_local", connected_local
        )
        imgui.end_disabled()
        if changed:
            try:
                self.set_usb_local_device(local_device)
            except ValueError as err:
                self._usb_local_error = str(err)
        if self._usb_local_busy:
            loading("##usb_local_spinner", S.USB_LOCAL_DEVICE_SWITCHING)
        elif self._usb_local_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self._usb_local_error)
            imgui.pop_style_color()
        control_hint(S.SETTING_USB_LOCAL_DEVICE_HINT)

    def _render_progmode_contents(self) -> None:
        imgui.begin_disabled(self._progmode_scanning)
        if imgui.button(S.PROGMODE_RESCAN):
            self._scan_progmode()
        imgui.end_disabled()
        if self._progmode_scanning:
            imgui.same_line()
            loading("##progmode-spinner", S.PROGMODE_SEARCHING)
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(S.PROGMODE_HINT)
        imgui.pop_text_wrap_pos()
        imgui.separator()

        if not self._progmode_results:
            if self._progmode_error is not None:
                imgui.push_text_wrap_pos(0.0)
                imgui.text_colored(status_color("error"), self._progmode_error)
                imgui.pop_text_wrap_pos()
            elif self._progmode_scanned and not self._progmode_scanning:
                imgui.text_disabled(S.PROGMODE_NONE)
            return
        count = len(self._progmode_results)
        imgui.text_disabled(S.PROGMODE_COUNT(count).format(count=count))
        imgui.spacing()
        for index, found in enumerate(self._progmode_results):
            self._render_progmode_device(index, found)

    def _render_progmode_device(self, index: int, found: ScannedDevice) -> None:
        # A factory-fresh device that was never programmed answers with the default address; it is
        # not a project device, so it gets its own label rather than a "not in this project" note.
        unprogrammed = found.address == DEFAULT_INDIVIDUAL_ADDRESS
        device = (
            None
            if unprogrammed
            else self._api.project.find_device_by_address(found.address)
        )
        header = found.address
        if device is not None:
            header = f"{found.address}  —  {device.name}"
        imgui.set_next_item_open(True, imgui.Cond_.first_use_ever)
        if not collapsing_header(f"{header}###progmode_{index}"):
            return
        imgui.indent()
        if unprogrammed:
            imgui.text_colored(status_color("warning"), S.PROGMODE_UNPROGRAMMED)
        elif device is not None:
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(S.PROGMODE_IN_PROJECT.format(name=device.name))
            imgui.same_line()
            if imgui.button(f"{S.PROGMODE_SELECT}##progmode_sel_{index}"):
                self._api.project.selected_device = device
                self._api.project.focus_editor()
        else:
            imgui.text_disabled(S.PROGMODE_NOT_IN_PROJECT)

        overview = found.overview
        if overview is None:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(
                status_color("error"),
                S.PROGMODE_READ_FAILED.format(error=found.error or ""),
            )
            imgui.pop_text_wrap_pos()
            imgui.unindent()
            return

        self._render_progmode_status(overview)
        mask = (
            f"{overview.mask_version:#06x}" if overview.mask_version is not None else ""
        )
        app_v = (
            application_version_text(overview.application_version)
            if overview.application_version is not None
            else ""
        )
        app_no = (
            f"{overview.application_number:#06x}"
            if overview.application_number is not None
            else ""
        )
        product = self._catalog_product(overview)
        rows: list[tuple[str, str]] = [
            (S.PROGMODE_MANUFACTURER, self._manufacturer_label(overview.manufacturer)),
        ]
        if product is not None:
            rows.append((S.PROGMODE_PRODUCT, self._product_label(product)))
        rows += [
            (S.PROGMODE_APPLICATION, app_no),
            (S.PROGMODE_APP_VERSION, app_v),
            (S.PROGMODE_MASK, mask),
            (S.PROGMODE_SERIAL, overview.serial_number or ""),
            (S.PROGMODE_ORDER, overview.order_info or ""),
            (S.PROGMODE_HARDWARE, overview.hardware_type or ""),
        ]
        label_w = _progmode_label_width()
        for label, value in rows:
            imgui.text_disabled(label)
            imgui.same_line(label_w)
            imgui.text(value or "-")
        imgui.unindent()

    def _manufacturer_label(self, manufacturer_id: str | None) -> str:
        """Resolve the raw ``M-xxxx`` manufacturer id to its name (from the global master data) if
        available, e.g. ``Robert Bosch (M-0002)``; fall back to the bare id."""
        if not manufacturer_id:
            return ""
        master = self._api.connection.master
        name = master.manufacturers.get(manufacturer_id) if master is not None else None
        return f"{name} ({manufacturer_id})" if name else manufacturer_id

    def _catalog_product(self, overview: DeviceOverview) -> "ProductSummary | None":
        """Match the device read off the bus to a product in the local catalog by manufacturer +
        application number (the parts of the application-program id that identify the product's
        application, independent of the concrete version). ``None`` if the catalog has no match."""
        manufacturer = overview.manufacturer
        app_number = overview.application_number
        if not manufacturer or app_number is None:
            return None
        manufacturer = manufacturer.upper()
        for product in self._api.catalog.get_products():
            if not product.application_id:
                continue
            parsed = parse_app_id(product.application_id)
            if (
                parsed is not None
                and parsed.manufacturer_id == manufacturer
                and parsed.application_number == app_number
            ):
                return product
        return None

    def _product_label(self, product: "ProductSummary") -> str:
        name = product.name or product.product_ref_id
        if product.order_number:
            return f"{name}  ({product.order_number})"
        return name

    def _render_progmode_status(self, overview: DeviceOverview) -> None:
        """Programming-mode flag + device error class, coloured like the editor's diagnosis."""
        imgui.text_disabled(S.PROGMODE_STATUS)
        imgui.same_line(_progmode_label_width())
        if overview.error_code is None or overview.error_code == 0:
            imgui.text_colored(status_color("success"), S.PROGMODE_STATUS_OK)
        else:
            imgui.text_colored(status_color("error"), overview.error_text or "")
        if overview.programming_mode:
            imgui.same_line()
            imgui.text_colored(status_color("warning"), S.PROGMODE_FLAG_ON)

    @property
    def menu_label(self) -> str:
        return S.MENU_GATEWAY

    @property
    def disconnect_label(self) -> str:
        return S.MENU_DISCONNECT

    def render_menu(self) -> None:
        """The Gateway menu's content (the app draws the menu itself, see ``menu_label``)."""
        lost = self._shown_as_lost
        if lost:
            imgui.text_colored(status_color("warning"), app_strings.WEB_RECONNECTING)
        if self.busmonitor_active:
            imgui.text(S.STATUS_BUSMONITOR.format(ip=self._busmonitor_target))
            imgui.text_disabled(S.STATUS_BUSMONITOR_HINT)
            imgui.separator()
            running = self._api.connection.busmonitor_state is BusmonitorState.RUNNING
            if imgui.menu_item(S.MENU_STOP_BUSMONITOR, "", False, running)[0]:
                self.stop_busmonitor()
        elif self._state == ConnectionState.CONNECTED:
            # The gateway connected to: its address as the heading, what it is below it, and the
            # connection types it offers to switch between.
            imgui.text(
                self.shown_target
                if lost
                else S.STATUS_CONNECTED_TO.format(ip=self.shown_target)
            )
            imgui.indent(px(_DETAILS_INDENT))
            self._render_gateway_details()
            self._render_connected_transport()
            imgui.unindent(px(_DETAILS_INDENT))
            imgui.separator()
            if self.is_usb and imgui.menu_item(S.MENU_USB_INTERFACE, "", False)[0]:
                self.open_usb_interface()
            if imgui.menu_item(S.MENU_READ_PROGMODE, "", self._progmode_open)[0]:
                self._open_progmode_window()
            imgui.separator()
            if imgui.menu_item(S.MENU_DISCONNECT, "", False)[0]:
                self.disconnect()
        elif self._state == ConnectionState.CONNECTING:
            imgui.text_disabled(S.STATUS_CONNECTING)
            imgui.separator()
            if imgui.menu_item(S.SELECT_CONNECTION_CANCEL, "", False)[0]:
                self.disconnect()
        elif self._state == ConnectionState.ERROR:
            imgui.text_colored(status_color("error"), S.STATUS_CONNECTION_FAILED)
            if self._error_message:
                imgui.text_wrapped(self._error_message)
            self._render_retry()
            imgui.separator()
            self._render_gateway_picker()
        elif self._state.can_connect:
            self._render_gateway_picker()
        imgui.separator()
        if imgui.menu_item(S.MENU_CONFIGURED_CONNECTIONS, "", False)[0]:
            self.open_configured_connections()
        if (
            self.open_settings is not None
            and imgui.menu_item(app_strings.MENU_SETTINGS, "", False)[0]
        ):
            self.open_settings(SETTINGS_PAGE)

    def _render_retry(self) -> None:
        """Retry, with what it connects to; when that is gone, why it cannot."""
        target = self.retry_target
        if target is None:
            return
        refusal = self.retry_refusal
        label = S.MENU_RETRY.format(target=target)
        if imgui.menu_item(label, "", False, refusal is None)[0]:
            self.retry()
        if refusal is not None:
            imgui.text_wrapped(refusal)

    def _render_gateway_details(self) -> None:
        """The connected gateway's name, individual address, KNXnet/IP version and services; for
        a USB interface its individual address, serial number and bus connection."""
        usb = self.usb_info
        if usb is not None:
            if usb.individual_address is not None:
                imgui.text(S.GATEWAY_ADDRESS.format(address=usb.individual_address))
            if usb.device.serial_number:
                imgui.text(S.USB_SERIAL_NUMBER.format(serial=usb.device.serial_number))
            if usb.transport_layer:
                # the bus connection doesn't matter then
                imgui.text_colored(status_color("warning"), S.USB_LOCAL_DEVICE_DETAILS)
            elif not usb.bus_connected:
                imgui.text_colored(status_color("warning"), S.USB_NOT_ON_BUS)
            if (server := self.ip_server_status_text()) is not None:
                imgui.text(server)
            elif (error := self.ip_server_error) is not None:
                imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(320))
                imgui.text_colored(status_color("error"), error)
                imgui.pop_text_wrap_pos()
            return
        gateway = self._gateway_info
        if gateway is None:
            return
        if gateway.name.strip():
            imgui.text(S.GATEWAY_NAME.format(name=gateway.name))
        if gateway.individual_address:
            imgui.text(S.GATEWAY_ADDRESS.format(address=gateway.individual_address))
        imgui.text(S.GATEWAY_CORE_VERSION.format(version=gateway.core_version))
        services = gateway_services(gateway)
        if services:
            imgui.text(S.GATEWAY_SERVICES.format(services=", ".join(services)))

    def settings(self) -> list[Setting]:
        """The connection settings, for the Connection page of the Settings window (and MCP)."""
        return [
            Setting(
                "connection_type",
                lambda: S.SETTING_CONNECTION_TYPE,
                "choice",
                get=lambda: self.connection_type,
                set=self._set_connection_type_name,
                choices=self._connection_type_choices,
                hint=lambda: S.SETTING_CONNECTION_TYPE_HINT,
                # the connection open through the USB interface is no gateway to switch to
                read_only=lambda: (
                    self._usb_target is not None and self._connection_open
                ),
            ),
            Setting(
                "usb_interface",
                lambda: S.SETTING_USB_INTERFACE,
                "choice",
                get=lambda: (
                    self._usb_target.key if self._usb_target is not None else ""
                ),
                set=self._set_usb_interface_key,
                choices=lambda: [
                    (target.key, usb_target_label(target))
                    for target in self._usb_interface_targets()
                ],
                shown=lambda: self._usb_target is not None,
                read_only=lambda: self._connection_open,
            ),
            Setting(
                "usb_local_device",
                lambda: S.SETTING_USB_LOCAL_DEVICE,
                "bool",
                get=lambda: self._usb_local_device,
                set=self._set_usb_local_device,
                hint=lambda: S.SETTING_USB_LOCAL_DEVICE_HINT,
                shown=lambda: self._usb_target is not None,
                # switched on the open connection in the USB Interface dialog
                read_only=lambda: self._connection_open,
            ),
            Setting(
                "gateway_ip",
                lambda: S.SETTING_GATEWAY_IP,
                "text",
                get=self._gateway_ip_setting,
                set=self._set_controller_ip,
                hint=lambda: S.SETTING_GATEWAY_IP_HINT,
                shown=lambda: self._usb_target is None,
                applied_when_done=True,
            ),
            Setting(
                "use_project_bus_connection",
                lambda: S.SETTING_USE_PROJECT_BUS_CONNECTION,
                "bool",
                get=lambda: self._use_project_bus,
                set=self._set_use_project_bus,
                hint=lambda: S.SETTING_USE_PROJECT_BUS_CONNECTION_HINT,
            ),
            Setting(
                "configured_connections",
                lambda: S.CONFIGURED_TITLE,
                "custom",
                get=lambda: [c.to_parameter() for c in self._configured],
                hint=lambda: S.SETTING_CONFIGURED_CONNECTIONS_HINT,
                render=self._render_configured_setting,
            ),
            Setting(
                "connect_at_startup",
                lambda: S.SETTING_CONNECT_AT_STARTUP,
                "bool",
                # Off while the question is open: nothing connects until it is answered.
                get=lambda: bool(self._connect_at_startup),
                set=self._set_connect_at_startup,
                hint=lambda: S.SETTING_CONNECT_AT_STARTUP_HINT,
            ),
            Setting(
                "block_bus_writes",
                lambda: S.SETTING_BLOCK_BUS_WRITES,
                "bool",
                get=lambda: self._api.connection.block_bus_writes,
                set=self._set_block_bus_writes,
                hint=lambda: S.SETTING_BLOCK_BUS_WRITES_HINT,
                read_only=lambda: self._block_bus_writes_forced,
                # An MCP client may turn it on, never off.
                mcp_may_set=bool,
            ),
            Setting(
                "protected_group_addresses",
                lambda: S.SETTING_PROTECTED_GAS,
                "custom",
                get=lambda: " ".join(protected_patterns()),
                set=self._set_protected,
                hint=lambda: S.SETTING_PROTECTED_GAS_HINT,
                render=self._render_protected,
                # An MCP client may add to the list, never take anything out of it.
                mcp_may_set=_only_adds_protected,
            ),
            Setting(
                "use_serial_number",
                lambda: S.SETTING_USE_SERIAL_NUMBER,
                "bool",
                get=lambda: self._api.connection.use_serial_number,
                set=self._set_use_serial_number,
                hint=lambda: S.SETTING_USE_SERIAL_NUMBER_HINT,
            ),
            self._timeout_setting(
                "confirmation",
                lambda: S.SETTING_CONFIRMATION_TIMEOUT,
                lambda: S.SETTING_CONFIRMATION_TIMEOUT_HINT,
            ),
            self._timeout_setting(
                "acknowledgement",
                lambda: S.SETTING_ACKNOWLEDGEMENT_TIMEOUT,
                lambda: S.SETTING_ACKNOWLEDGEMENT_TIMEOUT_HINT,
            ),
            self._timeout_setting(
                "response",
                lambda: S.SETTING_RESPONSE_TIMEOUT,
                lambda: S.SETTING_RESPONSE_TIMEOUT_HINT,
            ),
        ]

    def _render_configured_dialog(self) -> None:
        if self._configured_dialog is not None:
            self._configured_dialog.render()
            if not self._configured_dialog.is_open:
                self._configured_in_settings = False

    def _render_configured_setting(self) -> None:
        """How many connections are configured, and the button opening their dialog, which the
        Settings window then draws (a dialog opened from it stays above it)."""
        imgui.align_text_to_frame_padding()
        imgui.text(S.SETTING_CONFIGURED_COUNT(len(self._configured)))
        same_line_if_fits(button_width(S.MENU_CONFIGURED_CONNECTIONS))
        if imgui.button(f"{S.MENU_CONFIGURED_CONNECTIONS}##configured_setting"):
            self.open_configured_connections(in_settings=True)
        if self._configured_in_settings:
            self._render_configured_dialog()

    def _timeout_setting(
        self, name: str, label: Callable[[], str], hint: Callable[[], str]
    ) -> Setting:
        """A wait of the bus exchanges (``BusTimeouts``) in whole seconds."""
        return Setting(
            f"{name}_timeout",
            label,
            "int",
            get=lambda: round(getattr(bus_timeouts(), name)),
            set=lambda value: self._set_timeout(name, value),
            bounds=settings_store.TIMEOUT_BOUNDS,
            hint=hint,
        )

    def _set_timeout(self, name: str, value: object) -> None:
        seconds = settings_store.timeout_seconds(value, getattr(bus_timeouts(), name))
        set_bus_timeouts(replace(bus_timeouts(), **{name: seconds}))
        self._save_current_settings()

    @property
    def _connection_open(self) -> bool:
        """See :attr:`ConnectionController.connection_open`."""
        return self.controller.connection_open

    def _connection_type_choices(self) -> list[tuple[str, str]]:
        """The transports the Connection Type setting offers: the gateway's, and "USB" while a
        KNX USB interface is stored or was found (not while a gateway connection is open, which
        would then go through another interface)."""
        choices = [
            ("tunneling", S.CONN_TYPE_TUNNELING),
            ("tunneling_tcp", S.CONN_TYPE_TCP_TUNNELING),
            ("routing", S.CONN_TYPE_ROUTING),
        ]
        usb_known = self._usb_target is not None or bool(self._usb_devices)
        if usb_known and not (self._connection_open and self._usb_target is None):
            choices.append(("usb", S.CONN_TYPE_USB))
        return choices

    def _set_connection_type_name(self, value: object) -> None:
        """Set the stored transport from an MCP name ("tunneling"/"tunneling_tcp"/"routing" or
        "usb": the stored KNX USB interface, else the first one found). An open gateway connection
        opens anew with it (see ``_reopen_with_settings``); the USB interface takes effect on the
        next connect. Nothing changes while the connection is open through another kind of
        interface."""
        name = str(value).strip().lower()
        if name == "usb":
            if self._usb_target is not None or self._connection_open:
                return
            if not self._usb_devices:
                return
            self._usb_target = UsbTarget.of(self._usb_devices[0])
            self._save_current_settings()
            return
        connection_type = parse_connection_type(name)
        if connection_type is None:
            return
        if self._usb_target is not None:
            if self._connection_open:
                return
            self._usb_target = None
        elif connection_type == self._connection_type:
            return
        self._connection_type = connection_type
        self._save_current_settings()
        self._reopen_with_settings()

    def _usb_interface_targets(self) -> list[UsbTarget]:
        """The KNX USB interfaces the USB Interface setting offers: the stored one, then those the
        last scan found."""
        targets: list[UsbTarget] = []
        if self._usb_target is not None:
            targets.append(self._usb_target)
        for device in self._usb_devices:
            target = UsbTarget.of(device)
            if all(target.key != known.key for known in targets):
                targets.append(target)
        return targets

    def _set_usb_interface_key(self, value: object) -> None:
        """Store the KNX USB interface with the key ``value`` (see ``UsbTarget.key``) for the
        next connect; nothing changes while a connection is open."""
        if self._connection_open:
            return
        key = str(value).strip()
        target = next(
            (t for t in self._usb_interface_targets() if t.key == key),
            None,
        )
        if target is not None and target != self._usb_target:
            self._usb_target = target
            self._save_current_settings()

    def _set_usb_local_device(self, value: object) -> None:
        """Store the choice of local device access for the next connect; nothing changes while
        a connection is open (the USB Interface dialog switches that one)."""
        if self._connection_open or bool(value) == self._usb_local_device:
            return
        self._usb_local_device = bool(value)
        self._save_current_settings()

    def _gateway_ip_setting(self) -> str:
        """The gateway's address as set here (not the one of the project's Bus Connection or of a
        connection opened for operations, in use for a while)."""
        kept = self._project_restore or self._operation_restore
        return kept[0] if kept is not None else self._controller_ip

    def _set_controller_ip(self, value: object) -> None:
        """Set the gateway's address; an open tunnelling connection opens anew with it (see
        ``_reopen_with_settings``). While the project's Bus Connection or a connection opened for
        operations is in use, the address is kept for afterwards."""
        address = str(value).strip()
        if not address or address == self._gateway_ip_setting():
            return
        self._discovery_session += 1
        kept = self._project_restore or self._operation_restore
        if kept is not None:
            changed = (address, *kept[1:])
            if self._project_restore is not None:
                self._project_restore = changed
            else:
                self._operation_restore = changed
            self._save_current_settings()
            return
        self._controller_ip = address
        self._selected_gateway = None
        self._save_current_settings()
        if self._connection_type != ConnectionType.ROUTING:
            self._reopen_with_settings()

    def block_bus_writes_this_start(self) -> None:
        """``--no-bus-writes``: Block Bus Writes stays on until the editor ends, whatever the
        setting says (the setting itself is kept as it is)."""
        self._block_bus_writes_forced = True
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

    def _render_protected(self) -> None:
        """The list as a text field with Apply: an entry that is no group address or group is
        named below it, and Apply stays off until every entry is one."""
        current = " ".join(protected_patterns())
        draft = current if self._protected_draft is None else self._protected_draft
        imgui.set_next_item_width(px(260.0))
        changed, draft = imgui.input_text("##protected_gas", draft)
        if changed:
            self._protected_draft = draft
        try:
            patterns = parse_protected(draft)
            error = ""
        except ValueError:
            patterns = []
            invalid = [
                item for item in draft.replace(",", " ").split() if not _parses(item)
            ]
            error = S.SETTING_PROTECTED_GAS_INVALID.format(entries=", ".join(invalid))
        same_line_if_fits(button_width(S.SETTING_PROTECTED_GAS_APPLY))
        imgui.begin_disabled(bool(error) or patterns == protected_patterns())
        if imgui.button(f"{S.SETTING_PROTECTED_GAS_APPLY}##protected_gas_apply"):
            self._set_protected(" ".join(patterns))
            self._protected_draft = None
        imgui.end_disabled()
        if error:
            imgui.text_colored(status_color("error"), error)

    def _set_protected(self, value: object) -> None:
        """Raises :class:`ValueError` naming the entries that are no group address or group."""
        patterns = parse_protected(str(value))
        if patterns != protected_patterns():
            self._log.info("protected group addresses", patterns=" ".join(patterns))
        set_protected(patterns)
        self._save_current_settings()

    def _set_block_bus_writes(self, value: object) -> None:
        self._block_bus_writes_setting = bool(value)
        self._save_current_settings()
        self._apply_block_bus_writes()

    def _set_connect_at_startup(self, value: object) -> None:
        # Answers the first start's question too.
        self._startup_question_due = False
        self._connect_at_startup = bool(value)
        self._save_current_settings()

    def _set_use_serial_number(self, value: object) -> None:
        self._api.connection.use_serial_number = bool(value)
        self._save_current_settings()

    def _render_gateway_picker(self) -> None:
        if imgui.is_window_appearing() and not self._scanning:
            self.scan()

        imgui.text_disabled(S.SECTION_DISCOVERED)
        if self._scanning:
            imgui.same_line()
            spinner("##scan-spinner")
        if self._gateways:
            for gw in self._gateways:
                self._render_gateway_option(gw)
        elif not self._scanning:
            _render_no_gateways()

        if self._configured:
            imgui.separator()
            imgui.text_disabled(S.CONFIGURED_TITLE)
            for index, connection in enumerate(self._configured):
                label = f"{connection_label(connection)}##configured_{index}"
                if imgui.menu_item(label, "", False)[0]:
                    self.connect_to_configured(connection)

        imgui.separator()
        imgui.text_disabled(S.SECTION_USB)
        for device in self._usb_devices:
            if imgui.menu_item(self._usb_option_label(device), "", False)[0]:
                self.connect_to_usb(device)
        if not self._usb_devices and not self._scanning:
            imgui.text_disabled(S.NO_USB_INTERFACES)

        imgui.separator()
        imgui.text_disabled(S.SECTION_MANUAL)
        imgui.set_next_item_width(px(180))
        _, self._controller_ip = imgui.input_text("IP##manual", self._controller_ip)
        self._maybe_probe_manual(editing=imgui.is_item_active())
        tcp_support = self._manual_tcp_support()
        manual_type = (
            self._connection_type
            if self._connection_type in TUNNEL_TYPES
            else ConnectionType.TUNNELING
        )
        if tcp_support is False and manual_type == ConnectionType.TUNNELING_TCP:
            manual_type = ConnectionType.TUNNELING
        # TCP first, as a discovered gateway offers it; unless the interface is known not to
        # support it (a KNXnet/IP v1 device).
        if tcp_support is not False:
            if radio_button(
                f"{S.CONN_TYPE_TCP_TUNNELING}##manual_tcp",
                manual_type == ConnectionType.TUNNELING_TCP,
            ):
                self._connection_type = ConnectionType.TUNNELING_TCP
            imgui.same_line()
        if radio_button(
            f"{S.CONN_TYPE_TUNNELING}##manual_udp",
            manual_type == ConnectionType.TUNNELING,
        ):
            self._connection_type = ConnectionType.TUNNELING
        has_address = bool(self._controller_ip.strip())
        if imgui.menu_item(S.MENU_CONNECT, "", False, has_address)[0]:
            self.connect(connection_type=manual_type)

    def _usb_option_label(self, device: USBDeviceInfo) -> str:
        """A plugged-in USB interface as offered: its name, and its serial number to tell
        several apart."""
        name = usb_device_name(device)
        serial = f"  ({device.serial_number})" if device.serial_number else ""
        return f"{name}{serial}##usb_{device.path.hex()}"

    def _manual_tcp_support(self) -> bool | None:
        """Whether the manually entered interface supports TCP tunnelling: True/False from a
        matching discovered gateway or a finished probe, None while unknown (not yet probed or the
        device did not answer)."""
        return self.controller.manual_tcp_support()

    def _maybe_probe_manual(self, editing: bool) -> None:
        """Probe the manually entered interface's capabilities once it is settled (not mid-edit),
        so the TCP option can hide for a v1 device. Discovered gateways are authoritative and need
        no probe."""
        return self.controller.maybe_probe_manual(editing)

    def _render_connected_transport(self) -> None:
        """While connected: a radio per connection type the interface offers, side by side, so
        the type in use is visible and switchable. Picking a different one reconnects over it,
        so not while a bus operation uses the connection. Shown only when the interface offers
        more than one."""
        transports = self.offered_transports()
        if len(transports) < 2:
            return
        operation = self.operation_on_connection
        imgui.begin_disabled(operation is not None)
        for index, (ctype, label) in enumerate(transports):
            if index:
                imgui.same_line()
            if radio_button(
                f"{label}##connected_{ctype.name}",
                self._connection_type == ctype,
            ):
                self.switch_connection_type(ctype)
        imgui.end_disabled()
        if operation is not None:
            imgui.text_disabled(S.OPERATION_ON_CONNECTION.format(operation=operation))

    def offered_transports(self) -> list[tuple[ConnectionType, str]]:
        """The connection types the connected gateway offers, with their labels."""
        return self.controller.offered_transports()

    @property
    def gateway_info(self) -> GatewayDescriptor | None:
        """The description of the gateway connected to, while connected over KNXnet/IP."""
        return self.controller.gateway_info

    def _render_gateway_option(self, gw: GatewayDescriptor) -> None:
        """A discovered gateway: its name, then below it a radio for each connection type it
        offers, side by side and not indented, as in the manual connection. Picking one connects
        to the gateway over that type (the picker shows only while not connected, so a pick
        always starts a fresh connection)."""
        imgui.text(gateway_label(gw))
        transports: list[tuple[ConnectionType, str]] = []
        if gw.supports_tunnelling_tcp:
            transports.append((ConnectionType.TUNNELING_TCP, S.CONN_TYPE_TCP_TUNNELING))
        if gw.supports_tunnelling:
            transports.append((ConnectionType.TUNNELING, S.CONN_TYPE_TUNNELING))
        if gw.supports_routing:
            transports.append((ConnectionType.ROUTING, S.CONN_TYPE_ROUTING))
        preferred = gw.ip_addr == self._preferred_gateway_ip
        for index, (ctype, label) in enumerate(transports):
            if index:
                imgui.same_line()
            if radio_button(
                f"{label}##gw_{gw.ip_addr}_{ctype.name}",
                preferred and self._connection_type == ctype,
            ):
                self.connect_to_gateway(gw, connection_type=ctype)

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        self.shutdown()


def _parse_individual_address(text: str) -> IndividualAddress:
    """``text`` as an individual address (area.line.device). Raises ``ValueError`` with the
    message shown when it is none."""
    try:
        return IndividualAddress(text.strip())
    except CouldNotParseAddress:
        raise ValueError(S.USB_ADDRESS_INVALID.format(address=text.strip())) from None


def _parses(item: str) -> bool:
    try:
        parse_protected_entry(item)
    except ValueError:
        return False
    return True


def _only_adds_protected(value: object) -> bool:
    """Whether an MCP client may set Protected Group Addresses to ``value``: only when it keeps
    every entry (it may add, never take out). A list with an entry that is no group address
    passes here, so the setting refuses it with the entries named."""
    try:
        new = set(parse_protected(str(value)))
    except ValueError:
        return True
    return new >= set(protected_patterns())
