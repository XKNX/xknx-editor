from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui
from xknx.exceptions import ConfirmationError
from xknx.io.connection import ConnectionType
from xknx.io.gateway_scanner import GatewayDescriptor
from xknx.knxip.knxip_enum import KNXMedium

from editor_gui.color import color_u32
from editor_gui.plugins.connection.configured_ui import (
    ConfiguredConnectionsDialog,
)
from editor_gui.plugins.connection.strings import S
from editor_gui.strings import S as app_strings
from editor_gui.theme import status_color
from editor_gui.widgets.animation import animation_time
from editor_gui.widgets.checkbox import checkbox, radio_button, wrapped_checkbox
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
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
from editor_gui.widgets.menu_action import MenuAction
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
from xknxeditor.app.device_info import application_version_text
from xknxeditor.app.plugins.base import PanelDefinition
from xknxeditor.app.plugins.connection import bus_settings
from xknxeditor.app.plugins.connection.configured import (
    ConfiguredConnection,
    parse_fields,
    parse_parameter,
)
from xknxeditor.app.plugins.connection.controller import (
    TUNNEL_TYPES,
    connection_label,
    gateway_label,
    gateway_services,
    usb_target_label,
)
from xknxeditor.app.plugins.connection.controller import (
    connection_type_name as connection_type_name,
)
from xknxeditor.app.plugins.connection.controller import (
    parse_connection_type as parse_connection_type,
)
from xknxeditor.app.plugins.connection.discovery import (
    default_transport as default_transport,
)
from xknxeditor.app.plugins.connection.discovery import (
    join_endpoint,
)
from xknxeditor.app.plugins.connection.discovery import (
    split_endpoint as split_endpoint,
)
from xknxeditor.app.plugins.connection.ip_server import (
    IpServerSettings,
    parse_tunnel_addresses,
)
from xknxeditor.app.plugins.connection.local_network import local_network_hint
from xknxeditor.app.plugins.connection.messages import S as M
from xknxeditor.app.plugins.connection.service import (
    SHOWN_IN_WINDOW,
    BusmonitorState,
    refusals_shown,
)
from xknxeditor.app.plugins.connection.service import (
    ConnectionState as ConnectionState,
)
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.usb import (
    emi_type_name,
    mask_version_text,
    medium_name,
    rf_domain_address_text,
    supported_emi_type_names,
    usb_device_name,
)
from xknxeditor.app.plugins.connection.write_guard import (
    parse_protected,
    parse_protected_entry,
    protected_patterns,
)
from xknxeditor.app.plugins.connection.xknx_usb import (
    USBDeviceInfo,
)
from xknxeditor.app.programming import (
    DEFAULT_INDIVIDUAL_ADDRESS,
    DeviceOverview,
    ScannedDevice,
)
from xknxeditor.app.settings_model import Setting
from xknxeditor.prod.app_id import parse_app_id
from xknxeditor.proj.core.medium import MEDIUM_RF, format_domain_address

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.program_queue import ProgramQueue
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


class ConnectionPlugin:
    name = "connection"
    _configured_dialog: ConfiguredConnectionsDialog | None = None
    # The project the dialog was opened for (its session, see ProjectService.download_generation).
    _configured_project = -1
    _configured_in_settings = False

    def __init__(self, session: ConnectionSession) -> None:
        self.session = session
        api = session.api
        session.set_dialogs(self._open_select_connection, self._operation_status)

        # The USB Interface dialog and its address fields.
        self._usb_interface_open = False
        self._usb_interface_shown = False
        self._usb_address_text = ""
        self._usb_domain_text = ""
        # KNXnet/IP server fields in the USB Interface dialog until applied.
        self._ip_port_text = ""
        self._ip_addresses_text = ""
        self._ip_name_text = ""
        self._ip_draft: IpServerSettings | None = None
        self._ip_error: str | None = None
        # Block Bus Writes as ticked in the startup question (None: untouched).
        self._startup_question_block: bool | None = None
        # Protected Group Addresses as typed in the Settings window, until applied.
        self._protected_draft: str | None = None
        # The list the draft was made from, as the field showed it.
        self._protected_seen: list[str] = []
        self._panels: list[PanelDefinition] = []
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

    def open_configured_connections(self, *, in_settings: bool = False) -> None:
        """Open the Configured Connections dialog (``in_settings``: from the Settings window,
        which then draws it)."""
        dialog = self._configured_dialog
        if dialog is None or dialog.is_open:
            return
        self._configured_in_settings = in_settings
        self._configured_project = self.session.api.project.download_generation
        dialog.open(
            self.session.configured,
            self.session.project_connection(),
            project_open=self.session.api.project.is_open,
        )

    def _stored_configured(
        self,
    ) -> tuple[list[ConfiguredConnection], ConfiguredConnection | None]:
        """What the Configured Connections dialog's OK has to keep: the connections, and the
        project's connection. With another project open, that of the project it was opened for."""
        dialog = self._configured_dialog
        if (
            dialog is not None
            and self.session.api.project.download_generation != self._configured_project
        ):
            return self.session.configured_connections, dialog.project_before
        return self.session.configured_connections, self.session.project_connection()

    def _apply_configured(
        self,
        connections: list[ConfiguredConnection],
        project: ConfiguredConnection | None,
        changed: bool,
    ) -> None:
        """The Configured Connections dialog's OK: the connections, and the project's
        connection when its marking changed. Not that of another project opened meanwhile (over
        MCP)."""
        self.session.set_configured_connections(connections)
        if not changed:
            return
        if self.session.api.project.download_generation != self._configured_project:
            self.session.api.tell_refused(S.CONFIGURED_PROJECT_CHANGED)
            return
        self.session.set_project_connection(project)

    def _operation_status(self, queue: "ProgramQueue") -> str:
        from editor_gui.plugins.project.ui.program_queue import operation_status

        return operation_status(queue, self.session.api.connection)

    def ip_server_status_text(self) -> str | None:
        """The KNXnet/IP server as the status bar and the Gateway menu show it while it runs."""
        port = self.session.ip_server_port
        if port is None:
            return None
        count = len(self.session.ip_server_tunnels())
        return S.IP_SERVER_RUNNING(count).format(port=port, count=count)

    @property
    def shown_target(self) -> str:
        """The connection target as the status bar and the Gateway menu show it: with local
        device access through a USB interface, also that and the device's address."""
        target = self.session.connection_target
        if not self.session.local_device_connected:
            return target
        info = self.session.usb_info
        address = (
            str(info.individual_address)
            if info is not None and info.individual_address is not None
            else M.LOCAL_DEVICE_ADDRESS_UNKNOWN
        )
        return S.STATUS_LOCAL_DEVICE.format(target=target, address=address)

    @property
    def _shown_as_lost(self) -> bool:
        """Whether the open connection is shown as lost: once it is for a moment."""
        lost_for = self.session.api.connection.interrupted_for
        return lost_for is not None and lost_for >= _SHOW_LOST_SECONDS

    def _open_select_connection(self) -> None:
        """Ask the user for the connection of the waiting operations ("Select Connection")."""
        self.session.select_open = True
        self._select_ip = self.session.target_ip
        if not self.session.scan_running:
            self.session.scan()

    def _render_select_connection(self) -> None:
        """The "Select Connection" dialog: why no connection could be opened (the attempts that
        failed) and the interfaces found, or one entered, to use instead."""
        if self.session.selection_cancelled:
            # The operations that waited were canceled, e.g. by an MCP client. Looked at here, so
            # the dialog stays for one that took their place meanwhile.
            self.session.cancel_select_connection()
        title = f"{S.SELECT_CONNECTION_TITLE}###select_connection"
        if closed_by_error(title):
            self._select_shown = False
            self.session.cancel_select_connection()
        if self.session.select_open and not self._select_shown:
            imgui.open_popup(title)
            self._select_shown = True
        if not self._select_shown:
            return
        if not begin_dialog(title, width=460.0):
            self._select_shown = False
            return
        if not self.session.select_open:
            imgui.close_current_popup()
            end_dialog()
            return
        failures = self.session.select_failures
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
        if self.session.select_unsecured_refused:
            imgui.text_wrapped(
                S.SELECT_CONNECTION_UNSECURED.format(action=S.MENU_CONNECT_UNSECURED)
            )
        imgui.text_wrapped(S.SELECT_CONNECTION_INSTEAD)
        imgui.separator()
        connecting = self.session.state in (
            ConnectionState.CONNECTING,
            ConnectionState.DISCONNECTING,
        )
        imgui.begin_disabled(connecting)
        imgui.text_disabled(S.SECTION_DISCOVERED)
        if self.session.scan_running or connecting:
            imgui.same_line()
            spinner("##select-spinner")
        for gateway in self.session.found_gateways:
            label = gateway_label(gateway)
            if imgui.selectable(f"{label}##select_{gateway.ip_addr}", False)[0]:
                self.session.connect_for_operation(
                    label, join_endpoint(gateway.ip_addr, gateway.port), gateway
                )
        if not self.session.found_gateways and not self.session.scan_running:
            _render_no_gateways()
        if self.session.configured:
            imgui.text_disabled(S.CONFIGURED_TITLE)
            for index, connection in enumerate(self.session.configured):
                label = connection_label(connection)
                if imgui.selectable(f"{label}##select_configured_{index}", False)[0]:
                    self.session.connect_for_operation(
                        label,
                        connection.endpoint,
                        None,
                        connection_type=self.session.tunnel_type_of(connection),
                    )
        imgui.text_disabled(S.SECTION_USB)
        for device in self.session.found_usb:
            label = self._usb_option_label(device)
            if imgui.selectable(label, False)[0]:
                self.session.connect_usb_for_operation(label.split("##")[0], device)
        if not self.session.found_usb and not self.session.scan_running:
            imgui.text_disabled(S.NO_USB_INTERFACES)
        imgui.text_disabled(S.SECTION_MANUAL)
        imgui.set_next_item_width(px(180))
        _, self._select_ip = imgui.input_text("IP##select_ip", self._select_ip)
        imgui.same_line()
        host = self._select_ip.strip()
        imgui.begin_disabled(not host)
        if imgui.button(f"{S.MENU_CONNECT}##select_connect"):
            self.session.connect_for_operation(host, host, None)
        imgui.end_disabled()
        imgui.end_disabled()
        if dialog_buttons(S.SELECT_CONNECTION_CANCEL) == 0:
            self.session.cancel_select_connection()
            imgui.close_current_popup()
        end_dialog()

    def _render_disconnect_question(self) -> None:
        """The question before a disconnect that would cut bus operations off, until it is
        answered, the last operation has ended or the connection is closed otherwise. It waits for
        an open menu or dialog to close."""
        title = f"{app_strings.EXIT_PENDING_TITLE}###disconnect-pending"
        if closed_by_error(title):
            self.session.disconnect_asked = False
        operation = (
            self.session.operation_on_connection
            if self.session.disconnect_asked
            else None
        )
        self.session.disconnect_asked = operation is not None
        if self.session.disconnect_asked and not imgui.is_popup_open(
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
            self.session.disconnect_asked = False
            imgui.close_current_popup()
            if clicked == 0:
                self.session.disconnect(interrupt=True)
        end_dialog()

    def _render_startup_question(self) -> None:
        """The first start's question whether to connect at startup. Closed without an answer it
        comes again on the next start; closed by another dialog (the progress of opening the
        project given at the start), once that one is gone."""
        title = f"{S.STARTUP_QUESTION_TITLE}###startup_question"
        if closed_by_error(title):
            self.session.startup_question_due = False
        if self.session.startup_question_due and not imgui.is_popup_open(
            "", imgui.PopupFlags_.any_popup_id
        ):
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if not self.session.startup_question_due:
            # Answered by an MCP client, with the setting.
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.STARTUP_QUESTION_TEXT)
        imgui.spacing()
        chosen = self._startup_question_block
        imgui.begin_disabled(self.session.block_bus_writes_forced)
        changed, block = wrapped_checkbox(
            f"{S.STARTUP_QUESTION_BLOCK}##startup_question_block",
            self.session.api.connection.block_bus_writes if chosen is None else chosen,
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
            self.session.startup_question_due = False
            if clicked != closed:
                self.session.answer_startup_question(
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
        elif self.session.busmonitor_active:
            draw_list.add_circle_filled(center, px(4), color_u32(0.95, 0.6, 0.15, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            imgui.text_colored(
                status_color("warning"),
                S.STATUS_BUSMONITOR.format(ip=self.session.busmonitor_target),
            )
            if imgui.is_item_hovered():
                imgui.set_tooltip(S.STATUS_BUSMONITOR_HINT)
        elif self.session.state == ConnectionState.CONNECTED:
            # A steady dot: a connection that lasts is no reason to redraw the status bar (in the
            # browser view, to send it again) all the time.
            draw_list.add_circle_filled(center, px(4), color_u32(0.2, 0.8, 0.3, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            target = self.shown_target
            if (
                self.session.gateway_description
                and self.session.gateway_description.name
            ):
                name = "".join(
                    c for c in self.session.gateway_description.name if c.isprintable()
                ).strip()
                if name:
                    target = f"{name} @ {target}"
            imgui.text(S.STATUS_CONNECTED.format(ip=target))
            if (server := self.ip_server_status_text()) is not None:
                imgui.same_line()
                imgui.text_disabled(f"|  {server}")
        elif self.session.state == ConnectionState.CONNECTING:
            spin = (animation_time() * 4) % 1.0
            draw_list.add_circle_filled(
                center, px(4), color_u32(0.8, 0.7, 0.2, 0.5 + 0.5 * spin)
            )
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            imgui.text_disabled(S.STATUS_CONNECTING)
        elif self.session.state == ConnectionState.ERROR:
            draw_list.add_circle_filled(center, px(4), color_u32(0.8, 0.2, 0.2, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            error_short = (
                self.session.error_message[:60]
                if self.session.error_message
                else S.STATUS_UNKNOWN_ERROR
            )
            imgui.text_colored(
                status_color("error"),
                S.STATUS_ERROR.format(error=error_short),
            )
            if self.session.error_message and imgui.is_item_hovered():
                imgui.set_tooltip(self.session.error_message)
        else:
            draw_list.add_circle_filled(center, px(4), color_u32(0.5, 0.5, 0.5, 1.0))
            imgui.dummy(px_vec2(12, 0))
            imgui.same_line()
            imgui.text_disabled(S.STATUS_DISCONNECTED)
        if self.session.api.connection.block_bus_writes:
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
        connection = self.session.api.connection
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
                self.session.log.error(
                    "programming-mode scan failed", error=str(e), shown=SHOWN_IN_WINDOW
                )
                self._progmode_results = []
                self._progmode_error = S.PROGMODE_NO_CONFIRM
            except (
                Exception
            ) as e:  # bus timeout / xknx error (also logged by the service)
                self.session.log.error(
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
        info = self.session.usb_info
        address = info.individual_address if info is not None else None
        self._usb_address_text = str(address) if address is not None else ""
        self.session.usb_address_error = None
        self.session.usb_address_free = None
        self._usb_domain_text = rf_domain_address_text(
            info.rf_domain_address if info is not None else None
        )
        self.session.usb_domain_error = None
        self._reset_ip_server_fields()
        self._usb_interface_open = True

    def _reset_ip_server_fields(self) -> None:
        """The fields of the KNXnet/IP Server section as kept; free addresses of the interface's
        line suggested while none are."""
        settings = self.session.ip_server_settings
        self._ip_draft = settings
        self._ip_port_text = str(settings.port)
        self._ip_addresses_text = " ".join(
            settings.tunnel_addresses or self.session.suggest_ip_server_addresses()
        )
        self._ip_name_text = settings.name
        self._ip_error = None

    def _ip_server_draft(self) -> IpServerSettings | None:
        """The settings of the KNXnet/IP Server section as entered; None when the port is no
        number."""
        draft = self._ip_draft or self.session.ip_server_settings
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
        draft = self._ip_draft or self.session.ip_server_settings
        imgui.begin_disabled(self.session.ip_server_busy)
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
                if combo_entry(f"{name}##ip_listen_{key}", key == draft.listen):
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
            suggested = self.session.suggest_ip_server_addresses()
            if suggested:
                self._ip_addresses_text = " ".join(suggested)
        imgui.align_text_to_frame_padding()
        imgui.text(S.IP_SERVER_NAME)
        imgui.same_line()
        imgui.set_next_item_width(px(200))
        _, self._ip_name_text = imgui.input_text("##ip_name", self._ip_name_text)
        self._ip_draft = draft
        entered = self._ip_server_draft()
        imgui.begin_disabled(
            entered is None or entered == self.session.ip_server_settings
        )
        applied = imgui.button(f"{S.IP_SERVER_APPLY}##ip_apply")
        imgui.end_disabled()
        imgui.end_disabled()
        if applied and entered is not None:
            self._apply_ip_server(entered)
        error = (
            M.IP_SERVER_PORT_INVALID.format(port=self._ip_port_text.strip())
            if entered is None
            else self._ip_error
        )
        if self.session.ip_server_busy:
            loading("##ip_spinner", M.IP_SERVER_BUSY)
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
            future = self.session.configure_ip_server(settings)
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
            error = self.session.ip_server_error
            if error and not self._ip_error:
                imgui.push_style_color(imgui.Col_.text, status_color("error"))
                imgui.text_wrapped(error)
                imgui.pop_style_color()
            else:
                imgui.text_disabled(S.IP_SERVER_STOPPED)
            return
        imgui.text_colored(status_color("success"), status)
        tunnels = self.session.ip_server_tunnels()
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
        target = self.session.selected_usb
        if not self._usb_interface_open or target is None:
            self._usb_interface_open = False
            imgui.close_current_popup()
            end_dialog()
            return
        info = self.session.usb_info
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
            self.session.writing_usb_address
            or self.session.usb_address_checking
            or self.session.writing_usb_domain
            or self.session.switching_local_device
        )
        imgui.separator()
        self._render_usb_local_device(busy)
        local = info is not None and info.transport_layer
        imgui.separator()
        imgui.begin_disabled(busy or not self.session.connected)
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
            self._start_usb_address(self.session.set_usb_interface_address)
        if checked:
            self._start_usb_address(self.session.check_usb_interface_address)
        imgui.end_disabled()
        if self.session.switching_local_device:
            pass  # shown at the local device access
        elif busy or (self.session.state == ConnectionState.CONNECTING):
            loading(
                "##usb_address_spinner",
                S.USB_ADDRESS_CHECKING
                if self.session.usb_address_checking
                else S.USB_ADDRESS_SETTING,
            )
        elif self.session.usb_address_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self.session.usb_address_error)
            imgui.pop_style_color()
        elif self.session.usb_address_free is not None:
            address, free = self.session.usb_address_free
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
        imgui.begin_disabled(busy or not self.session.connected)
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
                    if combo_entry(item, text == self._usb_domain_text):
                        self._usb_domain_text = text
                end_combo()
        imgui.end_disabled()
        if self.session.writing_usb_domain:
            loading("##usb_domain_spinner", S.USB_DOMAIN_ADDRESS_SETTING)
        elif self.session.usb_domain_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self.session.usb_domain_error)
            imgui.pop_style_color()
        control_hint(S.USB_DOMAIN_ADDRESS_HINT)

    def _start_usb_domain_address(self) -> None:
        """Set the domain address in the dialog's field; a reason it can't is shown there."""
        try:
            self.session.set_usb_interface_domain_address(self._usb_domain_text)
        except ValueError as err:
            self.session.usb_domain_error = str(err)

    def project_rf_domain_addresses(self) -> list[tuple[str, str]]:
        """The RF lines of the open project with a domain address, as (line, domain address)
        pairs: the line's address and name, and its domain address as lines show it."""
        project = self.session.api.project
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
            self.session.usb_address_error = str(err)

    def _render_usb_local_device(self, busy: bool) -> None:
        """The local device access row of the USB Interface dialog: switches the open
        connection between the bus and the interface's own device."""
        info = self.session.usb_info
        connected_local = info is not None and info.transport_layer
        imgui.begin_disabled(busy or not self.session.connected)
        changed, local_device = wrapped_checkbox(
            f"{S.USB_LOCAL_DEVICE_OPTION}##usb_interface_local", connected_local
        )
        imgui.end_disabled()
        if changed:
            try:
                self.session.set_usb_local_device(local_device)
            except ValueError as err:
                self.session.usb_local_error = str(err)
        if self.session.switching_local_device:
            loading("##usb_local_spinner", S.USB_LOCAL_DEVICE_SWITCHING)
        elif self.session.usb_local_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self.session.usb_local_error)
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
            else self.session.api.project.find_device_by_address(found.address)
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
                self.session.api.project.selected_device = device
                self.session.api.project.focus_editor()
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
        master = self.session.api.connection.master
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
        for product in self.session.api.catalog.get_products():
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

    def render_menu(self) -> None:
        """The Gateway menu's content (the app draws the menu itself, see ``menu_label``)."""
        lost = self._shown_as_lost
        if lost:
            imgui.text_colored(status_color("warning"), app_strings.WEB_RECONNECTING)
        if self.session.busmonitor_active:
            imgui.text(S.STATUS_BUSMONITOR.format(ip=self.session.busmonitor_target))
            imgui.text_disabled(S.STATUS_BUSMONITOR_HINT)
            imgui.separator()
            running = (
                self.session.api.connection.busmonitor_state is BusmonitorState.RUNNING
            )
            if imgui.menu_item(S.MENU_STOP_BUSMONITOR, "", False, running)[0]:
                self.session.stop_busmonitor()
        elif self.session.state == ConnectionState.CONNECTED:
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
            if (
                self.session.is_usb
                and imgui.menu_item(S.MENU_USB_INTERFACE, "", False)[0]
            ):
                self.open_usb_interface()
            if imgui.menu_item(S.MENU_READ_PROGMODE, "", self._progmode_open)[0]:
                self._open_progmode_window()
            imgui.separator()
            if imgui.menu_item(S.MENU_DISCONNECT, "", False)[0]:
                self.session.disconnect()
        elif self.session.state == ConnectionState.CONNECTING:
            imgui.text_disabled(S.STATUS_CONNECTING)
            imgui.separator()
            if imgui.menu_item(S.SELECT_CONNECTION_CANCEL, "", False)[0]:
                self.session.disconnect()
        elif self.session.state == ConnectionState.ERROR:
            imgui.text_colored(status_color("error"), M.STATUS_CONNECTION_FAILED)
            if self.session.error_message:
                imgui.text_wrapped(self.session.error_message)
            self._render_retry()
            imgui.separator()
            self._render_gateway_picker()
        elif self.session.state.can_connect:
            self._render_gateway_picker()
        imgui.separator()
        if imgui.menu_item(S.MENU_CONFIGURED_CONNECTIONS, "", False)[0]:
            self.open_configured_connections()
        if (
            self.open_settings is not None
            and imgui.menu_item(app_strings.MENU_SETTINGS, "", False)[0]
        ):
            self.open_settings(SETTINGS_PAGE)

    def menu_actions(self) -> list[MenuAction]:
        """What the menu offers now, for the command palette: also the interfaces found and
        configured, to connect to one."""
        session = self.session
        state = session.state
        actions: list[MenuAction] = []
        if session.busmonitor_active:
            running = session.api.connection.busmonitor_state is BusmonitorState.RUNNING
            actions.append(
                MenuAction(S.MENU_STOP_BUSMONITOR, session.stop_busmonitor, running)
            )
        elif state == ConnectionState.CONNECTED:
            if session.is_usb:
                actions.append(
                    MenuAction(S.MENU_USB_INTERFACE, self.open_usb_interface)
                )
            actions.append(MenuAction(S.MENU_READ_PROGMODE, self._open_progmode_window))
            actions.append(MenuAction(S.MENU_DISCONNECT, session.disconnect))
        elif state == ConnectionState.CONNECTING:
            actions.append(MenuAction(S.SELECT_CONNECTION_CANCEL, session.disconnect))
        elif state == ConnectionState.ERROR or state.can_connect:
            target = session.retry_target
            if state == ConnectionState.ERROR and target is not None:
                actions.append(
                    MenuAction(
                        S.MENU_RETRY.format(target=target),
                        session.retry,
                        session.retry_refusal is None,
                    )
                )
            actions += self._connect_actions()
        actions.append(
            MenuAction(S.MENU_CONFIGURED_CONNECTIONS, self.open_configured_connections)
        )
        return actions

    def _connect_actions(self) -> list[MenuAction]:
        """Connecting to each interface the menu offers, over each type a gateway has."""
        session = self.session
        return [
            *(
                MenuAction(
                    f"{gateway_label(gw)}  ({label})",
                    lambda gw=gw, ctype=ctype: session.connect_to_gateway(
                        gw, connection_type=ctype
                    ),
                    section=S.MENU_CONNECT,
                )
                for gw in session.found_gateways
                for ctype, label in _gateway_transports(gw)
            ),
            *(
                MenuAction(
                    connection_label(connection),
                    lambda c=connection: session.connect_to_configured(c),
                    section=S.MENU_CONNECT,
                )
                for connection in session.configured
            ),
            *(
                MenuAction(
                    self._usb_option_label(device).split("##")[0],
                    lambda d=device: session.connect_to_usb(d),
                    section=S.MENU_CONNECT,
                )
                for device in session.found_usb
            ),
        ]

    def _render_retry(self) -> None:
        """Retry, with what it connects to; when that is gone, why it cannot."""
        target = self.session.retry_target
        if target is None:
            return
        refusal = self.session.retry_refusal
        label = S.MENU_RETRY.format(target=target)
        if imgui.menu_item(label, "", False, refusal is None)[0]:
            self.session.retry()
        if refusal is not None:
            imgui.text_wrapped(refusal)
        elif (
            self.session.unsecured_refused
            and imgui.menu_item(S.MENU_CONNECT_UNSECURED, "", False)[0]
        ):
            self.session.connect_unsecured()

    def _render_gateway_details(self) -> None:
        """The connected gateway's name, individual address, KNXnet/IP version and services; for
        a USB interface its individual address, serial number and bus connection."""
        usb = self.session.usb_info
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
            elif (error := self.session.ip_server_error) is not None:
                imgui.push_text_wrap_pos(imgui.get_cursor_pos_x() + px(320))
                imgui.text_colored(status_color("error"), error)
                imgui.pop_text_wrap_pos()
            return
        secured = self.session.secured
        if secured is not None:
            imgui.text(S.GATEWAY_SECURED if secured else S.GATEWAY_NOT_SECURED)
        gateway = self.session.gateway_description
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
                get=lambda: self.session.connection_type,
                set=self.session.set_connection_type_name,
                choices=self._connection_type_choices,
                hint=lambda: S.SETTING_CONNECTION_TYPE_HINT,
                # the connection open through the USB interface is no gateway to switch to
                read_only=lambda: (
                    self.session.selected_usb is not None
                    and self.session.controller.connection_open
                ),
            ),
            Setting(
                "usb_interface",
                lambda: S.SETTING_USB_INTERFACE,
                "choice",
                get=lambda: (
                    self.session.selected_usb.key
                    if self.session.selected_usb is not None
                    else ""
                ),
                set=self.session.set_usb_interface_key,
                choices=lambda: [
                    (target.key, usb_target_label(target))
                    for target in self.session.usb_interface_targets()
                ],
                shown=lambda: self.session.selected_usb is not None,
                read_only=lambda: self.session.controller.connection_open,
            ),
            Setting(
                "usb_local_device",
                lambda: S.SETTING_USB_LOCAL_DEVICE,
                "bool",
                get=lambda: self.session.local_device_requested,
                set=self.session.set_usb_local_device_setting,
                hint=lambda: S.SETTING_USB_LOCAL_DEVICE_HINT,
                shown=lambda: self.session.selected_usb is not None,
                # switched on the open connection in the USB Interface dialog
                read_only=lambda: self.session.controller.connection_open,
            ),
            Setting(
                "gateway_ip",
                lambda: S.SETTING_GATEWAY_IP,
                "text",
                get=self.session.gateway_ip_setting,
                set=self.session.set_controller_ip,
                hint=lambda: S.SETTING_GATEWAY_IP_HINT,
                shown=lambda: self.session.selected_usb is None,
                applied_when_done=True,
            ),
            Setting(
                "use_project_bus_connection",
                lambda: S.SETTING_USE_PROJECT_BUS_CONNECTION,
                "bool",
                get=lambda: self.session.use_project_bus,
                set=self.session.set_use_project_bus,
                hint=lambda: S.SETTING_USE_PROJECT_BUS_CONNECTION_HINT,
            ),
            Setting(
                "configured_connections",
                lambda: S.CONFIGURED_TITLE,
                "custom",
                get=lambda: [c.to_parameter() for c in self.session.configured],
                hint=lambda: S.SETTING_CONFIGURED_CONNECTIONS_HINT,
                render=self._render_configured_setting,
            ),
            Setting(
                "connect_at_startup",
                lambda: S.SETTING_CONNECT_AT_STARTUP,
                "bool",
                # Off while the question is open: nothing connects until it is answered.
                get=lambda: bool(self.session.connect_at_startup),
                set=self.session.set_connect_at_startup,
                hint=lambda: S.SETTING_CONNECT_AT_STARTUP_HINT,
            ),
            Setting(
                "block_bus_writes",
                lambda: S.SETTING_BLOCK_BUS_WRITES,
                "bool",
                get=lambda: self.session.api.connection.block_bus_writes,
                set=self.session.set_block_bus_writes,
                hint=lambda: S.SETTING_BLOCK_BUS_WRITES_HINT,
                read_only=lambda: self.session.block_bus_writes_forced,
                # An MCP client may turn it on, never off.
                mcp_may_set=bool,
            ),
            Setting(
                "protected_group_addresses",
                lambda: S.SETTING_PROTECTED_GAS,
                "custom",
                get=lambda: " ".join(protected_patterns()),
                set=self.session.set_protected,
                hint=lambda: S.SETTING_PROTECTED_GAS_HINT,
                render=self._render_protected,
                # An MCP client may add to the list, never take anything out of it.
                mcp_may_set=bus_settings.only_adds_protected,
            ),
            Setting(
                "use_serial_number",
                lambda: S.SETTING_USE_SERIAL_NUMBER,
                "bool",
                get=lambda: self.session.api.connection.use_serial_number,
                set=self.session.set_use_serial_number,
                hint=lambda: S.SETTING_USE_SERIAL_NUMBER_HINT,
            ),
            bus_settings.timeout_setting(
                self.session.save_settings,
                "confirmation",
                lambda: S.SETTING_CONFIRMATION_TIMEOUT,
                lambda: S.SETTING_CONFIRMATION_TIMEOUT_HINT,
            ),
            bus_settings.timeout_setting(
                self.session.save_settings,
                "acknowledgement",
                lambda: S.SETTING_ACKNOWLEDGEMENT_TIMEOUT,
                lambda: S.SETTING_ACKNOWLEDGEMENT_TIMEOUT_HINT,
            ),
            bus_settings.timeout_setting(
                self.session.save_settings,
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
        imgui.text(S.SETTING_CONFIGURED_COUNT(len(self.session.configured)))
        same_line_if_fits(button_width(S.MENU_CONFIGURED_CONNECTIONS))
        if imgui.button(f"{S.MENU_CONFIGURED_CONNECTIONS}##configured_setting"):
            self.open_configured_connections(in_settings=True)
        if self._configured_in_settings:
            self._render_configured_dialog()

    def _connection_type_choices(self) -> list[tuple[str, str]]:
        """The transports the Connection Type setting offers: the gateway's, and "USB" while a
        KNX USB interface is stored or was found (not while a gateway connection is open, which
        would then go through another interface)."""
        choices = [
            ("tunneling", M.CONN_TYPE_TUNNELING),
            ("tunneling_tcp", M.CONN_TYPE_TCP_TUNNELING),
            ("routing", M.CONN_TYPE_ROUTING),
        ]
        usb_known = self.session.selected_usb is not None or bool(
            self.session.found_usb
        )
        if usb_known and not (
            self.session.controller.connection_open
            and self.session.selected_usb is None
        ):
            choices.append(("usb", S.CONN_TYPE_USB))
        return choices

    def _render_protected(self) -> None:
        """The list as a text field with Apply: an entry that is no group address or group is
        named below it, and Apply stays off until every entry is one. Apply keeps what was added
        elsewhere (by an MCP client) since the user began to type."""
        current = " ".join(protected_patterns())
        draft = current if self._protected_draft is None else self._protected_draft
        imgui.set_next_item_width(px(260.0))
        changed, draft = imgui.input_text("##protected_gas", draft)
        # While it is being edited, the field keeps showing the list it had when that began.
        if self._protected_draft is None and (
            imgui.is_item_activated() or not imgui.is_item_active()
        ):
            self._protected_seen = current.split()
        if changed:
            self._protected_draft = draft
        added = [p for p in current.split() if p not in self._protected_seen]
        try:
            patterns = parse_protected(" ".join([draft, *added]))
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
            self.session.set_protected(" ".join(patterns))
            self._protected_draft = None
        imgui.end_disabled()
        if error:
            imgui.text_colored(status_color("error"), error)

    def _render_gateway_picker(self) -> None:
        if imgui.is_window_appearing() and not self.session.scan_running:
            self.session.scan()

        imgui.text_disabled(S.SECTION_DISCOVERED)
        if self.session.scan_running:
            imgui.same_line()
            spinner("##scan-spinner")
        if self.session.found_gateways:
            for gw in self.session.found_gateways:
                self._render_gateway_option(gw)
        elif not self.session.scan_running:
            _render_no_gateways()

        if self.session.configured:
            imgui.separator()
            imgui.text_disabled(S.CONFIGURED_TITLE)
            for index, connection in enumerate(self.session.configured):
                label = f"{connection_label(connection)}##configured_{index}"
                if imgui.menu_item(label, "", False)[0]:
                    self.session.connect_to_configured(connection)

        imgui.separator()
        imgui.text_disabled(S.SECTION_USB)
        for device in self.session.found_usb:
            if imgui.menu_item(self._usb_option_label(device), "", False)[0]:
                self.session.connect_to_usb(device)
        if not self.session.found_usb and not self.session.scan_running:
            imgui.text_disabled(S.NO_USB_INTERFACES)

        imgui.separator()
        imgui.text_disabled(S.SECTION_MANUAL)
        imgui.set_next_item_width(px(180))
        _, self.session.target_ip = imgui.input_text(
            "IP##manual", self.session.target_ip
        )
        self.session.controller.maybe_probe_manual(editing=imgui.is_item_active())
        tcp_support = self.session.controller.manual_tcp_support()
        manual_type = (
            self.session.transport
            if self.session.transport in TUNNEL_TYPES
            else ConnectionType.TUNNELING
        )
        if tcp_support is False and manual_type == ConnectionType.TUNNELING_TCP:
            manual_type = ConnectionType.TUNNELING
        # TCP first, as a discovered gateway offers it; unless the interface is known not to
        # support it (a KNXnet/IP v1 device).
        if tcp_support is not False:
            if radio_button(
                f"{M.CONN_TYPE_TCP_TUNNELING}##manual_tcp",
                manual_type == ConnectionType.TUNNELING_TCP,
            ):
                self.session.transport = ConnectionType.TUNNELING_TCP
            imgui.same_line()
        if radio_button(
            f"{M.CONN_TYPE_TUNNELING}##manual_udp",
            manual_type == ConnectionType.TUNNELING,
        ):
            self.session.transport = ConnectionType.TUNNELING
        has_address = bool(self.session.target_ip.strip())
        if imgui.menu_item(S.MENU_CONNECT, "", False, has_address)[0]:
            self.session.connect(connection_type=manual_type)

    def _usb_option_label(self, device: USBDeviceInfo) -> str:
        """A plugged-in USB interface as offered: its name, and its serial number to tell
        several apart."""
        name = usb_device_name(device)
        serial = f"  ({device.serial_number})" if device.serial_number else ""
        return f"{name}{serial}##usb_{device.path.hex()}"

    def _render_connected_transport(self) -> None:
        """While connected: a radio per connection type the interface offers, side by side, so
        the type in use is visible and switchable. Picking a different one reconnects over it,
        so not while a bus operation uses the connection. Shown only when the interface offers
        more than one."""
        transports = self.session.controller.offered_transports()
        if len(transports) < 2:
            return
        operation = self.session.operation_on_connection
        imgui.begin_disabled(operation is not None)
        for index, (ctype, label) in enumerate(transports):
            if index:
                imgui.same_line()
            if radio_button(
                f"{label}##connected_{ctype.name}",
                self.session.transport == ctype,
            ):
                self.session.switch_connection_type(ctype)
        imgui.end_disabled()
        if operation is not None:
            imgui.text_disabled(M.OPERATION_ON_CONNECTION.format(operation=operation))

    def _render_gateway_option(self, gw: GatewayDescriptor) -> None:
        """A discovered gateway: its name, then below it a radio for each connection type it
        offers, side by side and not indented, as in the manual connection. Picking one connects
        to the gateway over that type (the picker shows only while not connected, so a pick
        always starts a fresh connection)."""
        imgui.text(gateway_label(gw))
        preferred = join_endpoint(gw.ip_addr, gw.port) == self.session.last_interface
        for index, (ctype, label) in enumerate(_gateway_transports(gw)):
            if index:
                imgui.same_line()
            if radio_button(
                f"{label}##gw_{gw.ip_addr}_{ctype.name}",
                preferred and self.session.transport == ctype,
            ):
                self.session.connect_to_gateway(gw, connection_type=ctype)

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        self.session.shutdown()


def _gateway_transports(gw: GatewayDescriptor) -> list[tuple[ConnectionType, str]]:
    """The connection types a discovered gateway offers, with their names."""
    transports: list[tuple[ConnectionType, str]] = []
    if gw.supports_tunnelling_tcp:
        transports.append((ConnectionType.TUNNELING_TCP, M.CONN_TYPE_TCP_TUNNELING))
    if gw.supports_tunnelling:
        transports.append((ConnectionType.TUNNELING, M.CONN_TYPE_TUNNELING))
    if gw.supports_routing:
        transports.append((ConnectionType.ROUTING, M.CONN_TYPE_ROUTING))
    return transports


def _parses(item: str) -> bool:
    try:
        parse_protected_entry(item)
    except ValueError:
        return False
    return True
