import contextlib
import functools
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui import file_dialogs
from editor_gui.os_open import open_url
from editor_gui.plugins.connection.strings import S as CONNECTION_S
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import (
    ConfigurePanel,
    GroupAddressesPanel,
    HistoryPanel,
    MassLinkerPanel,
    ProjectInfoPanel,
    ProjectLogPanel,
    SpacesPanel,
    ToolsPanel,
    TopologyPanel,
    name_focus,
)
from editor_gui.plugins.project.ui.address_users import LinkedAddressUsers
from editor_gui.plugins.project.ui.button_progress import render_button_progress
from editor_gui.plugins.project.ui.comment import CommentPanel, ProjectCommentField
from editor_gui.plugins.project.ui.configure import (
    ProgramRequest,
    edit_being_stored,
    leave_text_field,
)
from editor_gui.plugins.project.ui.device_certificate import (
    CertificateState,
    DeviceCertificateDialog,
)
from editor_gui.plugins.project.ui.device_compare import DeviceComparePanel
from editor_gui.plugins.project.ui.element_details import ElementDetailsPanel
from editor_gui.plugins.project.ui.extended_copy import OnCopied
from editor_gui.plugins.project.ui.function_suggestions import FunctionSuggestions
from editor_gui.plugins.project.ui.generic_plugin_panel import GenericPluginPanel
from editor_gui.plugins.project.ui.group_address_import import (
    GroupAddressImportDialog,
)
from editor_gui.plugins.project.ui.group_value import GroupValueActions
from editor_gui.plugins.project.ui.label_settings import (
    load_label_settings,
    save_label_settings,
)
from editor_gui.plugins.project.ui.light_from_objects import LightFromObjects
from editor_gui.plugins.project.ui.link_objects_dialog import ChosenObject, ObjectKey
from editor_gui.plugins.project.ui.linked_devices_menu import LinkedDownloads
from editor_gui.plugins.project.ui.linked_object_rows import LinkedObjectRows
from editor_gui.plugins.project.ui.linked_objects import LinkActions
from editor_gui.plugins.project.ui.mass_linker import start_address_allowed
from editor_gui.plugins.project.ui.mdt_dca import MdtDcaPanel
from editor_gui.plugins.project.ui.memory_preview import MemoryPreviewWindow
from editor_gui.plugins.project.ui.object_drop import GroupObjectDrop
from editor_gui.plugins.project.ui.operation_device import show_device_action
from editor_gui.plugins.project.ui.parameter_reset import ParameterResetDialog
from editor_gui.plugins.project.ui.paste_special import PasteSpecialDialog
from editor_gui.plugins.project.ui.preflight_result import PreflightResultWindow
from editor_gui.plugins.project.ui.problem_report import ProblemReportDialog
from editor_gui.plugins.project.ui.program_queue import (
    ProgramQueuePanel,
)
from editor_gui.plugins.project.ui.programming_led import ProgrammingLedActions
from editor_gui.plugins.project.ui.read_device_dialog import ReadDeviceDialog
from editor_gui.plugins.project.ui.secure_commissioning import SecureCommissioningDialog
from editor_gui.plugins.project.ui.smarttouch import SmartTouchPanel
from editor_gui.plugins.project.ui.space_details import SpaceDetailsPanel
from editor_gui.plugins.project.ui.topology import Area, Line, Segment
from editor_gui.plugins.project.ui.tree_branches import TreeBranches
from editor_gui.plugins.project.ui.update_loss import (
    UpdateLossDialog,
    UpdateResultsDialog,
    update_summary,
)
from editor_gui.strings import get_locale
from editor_gui.widgets import ButtonActions
from editor_gui.widgets.dpt_value import GroupValueBus
from editor_gui.widgets.group_objects_widgets import CheckedEdits, PasteNotes
from editor_gui.widgets.icons import (
    Icon,
    Picture,
    has_icon,
    has_picture,
    load_icon,
    load_picture,
)
from editor_gui.widgets.object_jump import ObjectJump
from editor_gui.widgets.project_session import SessionWatch
from editor_gui.widgets.strings import S as WIDGET_S
from xknxeditor.app.concurrency import raise_on_refusal
from xknxeditor.app.device import (
    ComObject,
    com_object_display_name,
    device_label,
)
from xknxeditor.app.device_info import (
    serial_from_project,
    serial_text,
)
from xknxeditor.app.dpt_formats import cached_master_formats, shown_master_names
from xknxeditor.app.plugins.base import Logger, PanelDefinition, PluginAPI
from xknxeditor.app.plugins.connection.messages import S as CONNECTION_M
from xknxeditor.app.plugins.health.service import HealthService
from xknxeditor.app.plugins.project.bulk_edits import LinkResult, NotLinked
from xknxeditor.app.plugins.project.extended_copy import (
    ExtendedCopyOptions,
)
from xknxeditor.app.plugins.project.function_search import FunctionSearcher
from xknxeditor.app.plugins.project.ga_name_template import (
    render_name_template,
)
from xknxeditor.app.plugins.project.medium_text import medium_error_text
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operation_text import scope_label
from xknxeditor.app.plugins.project.param_edits import ParamEdits
from xknxeditor.app.plugins.project.paste import (
    PasteError,
    PasteKind,
    PasteTarget,
    paste_error_text,
)
from xknxeditor.app.plugins.project.program_queue import (
    DownloadTarget,
    OperationState,
    ProgramQueue,
    QueueItem,
    operation_progress,
)
from xknxeditor.app.plugins.project.project_diff import DiffEntry, DiffResult
from xknxeditor.app.plugins.project.project_file_diff import start_project_diff
from xknxeditor.app.plugins.project.service import (
    DeviceConfigClipboard,
    ElementDetails,
    MissingLinks,
    RemovedLink,
    SecurityTablesFull,
    additional_address_error_text,
    interface_bus_access,
    object_history_target,
)
from xknxeditor.app.plugins.project.service_mixins.carry_over import shortfall_text
from xknxeditor.app.plugins.project.service_mixins.group_links import ObjectsChanged
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import not_copied_text
from xknxeditor.app.plugins.project.service_mixins.topology import SegmentGone
from xknxeditor.app.plugins.project.space_text import space_type_name
from xknxeditor.proj import (
    AdditionalAddressError,
    GroupAddressInUseError,
    ProjectWriteError,
)
from xknxeditor.proj.core.addressing import parse_ga
from xknxeditor.proj.core.medium import MediumError
from xknxeditor.proj.core.paste import PasteOptions
from xknxeditor.proj.core.text_limits import MAX_NAME
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from concurrent.futures import Future

    from editor_gui.plugins.project.ui.abb_ibus import AbbIbusPanel
    from editor_gui.plugins.project.ui.beg_dali import BegDaliPanel
    from editor_gui.plugins.project.ui.carel import CarelPanel
    from editor_gui.plugins.project.ui.configure import DeviceTab
    from editor_gui.plugins.project.ui.dali_commissioning import DaliCommissioningPanel
    from editor_gui.plugins.project.ui.gira_dali import GiraDaliPanel
    from editor_gui.plugins.project.ui.griesser import GriesserPanel
    from editor_gui.plugins.project.ui.griesser_jax import GriesserJaxPanel
    from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel
    from editor_gui.plugins.project.ui.siemens_dali import SiemensDaliPanel
    from editor_gui.plugins.project.ui.siemens_dali2 import SiemensDali2Panel
    from editor_gui.plugins.project.ui.tunnel_group_addresses import (
        SuggestGroupAddresses,
    )
    from xknxeditor.app.device import ComObject, Device, UnloadedDevice
    from xknxeditor.app.plugins.project.preflight_names import TestedProject
    from xknxeditor.app.plugins.project.service_mixins.app_change import (
        ApplicationUpdates,
    )
    from xknxeditor.app.programming_dali import GatewayTables
    from xknxeditor.catalog import ProgramSummary
    from xknxeditor.dali import DaliBusState, EcgAssignment, Scene
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.prod.parser_v2.ui import UiButton
    from xknxeditor.proj.core.service import SpaceInfo


# BinaryData entry name of the triton LCD display configuration (mirrors the blob reader).
_TRITON_LCD_BLOB = "TritonLcd-Config"
# How many refused group objects (or links) the notice of Create Group Addresses, or of group
# addresses dropped on group objects, lists.
_REFUSED_OBJECTS_SHOWN = 5

# Links pairs of a group object and a group address (by id), as one undo step. The function gets
# the index of each pair refused and the reason.
LinkPairs = Callable[
    [list[tuple[ComObject, int]], Callable[[int, str], None]], LinkResult
]
# How many entries each list of a message about pasted links names.
_MISSING_LINKS_SHOWN = 10

# App settings of KNX Secure (whether adding a secure device asks for its certificate).
_SECURITY_SETTINGS = "security"


class ProjectPlugin(ParamEdits):
    name = "project"
    # How many new IP addresses a message names.
    _MAX_NEW_IPS = 10
    # While copied group objects are pasted: what was not linked (see _paste_whole).
    _pasted_missing: list[MissingLinks] | None = None

    def __init__(
        self,
        api: PluginAPI,
        get_selected_node_ids: Callable[[], list[int]] | None = None,
        export_group_addresses: Callable[[], None] | None = None,
        get_latest_value: Callable[[str, str | None], tuple[str, str, float] | None]
        | None = None,
        get_interfaces: Callable[[], list[tuple[str, str, int, str]]] = list,
        get_configured_interfaces: Callable[[], list[tuple[str, str]]] = list,
        health: HealthService | None = None,
    ) -> None:
        """``get_interfaces`` lists the KNXnet/IP interfaces found on the network, each as
        (name, IP address, port, individual address); ``get_configured_interfaces`` the
        configured connections, each as (connection string, text). ``health`` is the service of
        the Health panel, whose findings Topology Check shows."""
        super().__init__(api)
        self._get_selected_node_ids = get_selected_node_ids
        api.project.set_logger(Logger(api.log, "project"))
        # The unqueued bus operation the Operations panel was last brought to the front for.
        self._shown_bus_operation: tuple[str, str] | None = None

        assert api.operations is not None
        self.operations = api.operations
        self.operations.ask_certificate = self._ask_certificate
        self.operations.on_eval_done = self._on_eval_done
        self.operations.comparison_view = api.generic_views.view
        self.generic_plugin_memory_result = self.operations.generic_plugin_memory_result
        self._program_queue_panel = ProgramQueuePanel(
            get_active=lambda: self.operations.program_queue.active,
            get_history=lambda: self.operations.program_queue.history,
            get_progress=lambda op: operation_progress(api.connection, op),
            on_cancel=self.operations.program_queue.cancel_item,
            on_cancel_all=self.operations.program_queue.cancel_all,
            on_clear_history=self.operations.program_queue.clear_history,
            get_bus_operation=self.operations.unqueued_bus_operation,
            on_report=self._report_problem,
            show_device=functools.partial(show_device_action, api, self.operations),
        )
        self._problem_report_dialog = ProblemReportDialog(self._open_bug_report)
        self._update_loss_dialog = UpdateLossDialog()
        self._update_results_dialog = UpdateResultsDialog(
            api.project.application_update_results
        )

        self._memory_preview = MemoryPreviewWindow(
            get_devices=lambda: api.project.devices,
            prepared_image=api.project.prepared_download,
            read_memory=self.operations.queue_memory_read,
            generation=lambda: api.project.generation,
            tables=api.project.preview_tables,
            get_session=lambda: api.project.download_generation,
        )
        self._preflight_result = PreflightResultWindow()
        self._read_device_dialog = ReadDeviceDialog(self._request_device_info)
        # The device the dialog asks about.
        self._read_device_target: DownloadTarget | None = None
        # The device a certificate is asked for, while the dialog is open.
        self._certificate_device: Device | None = None
        self._certificate_target: DownloadTarget | None = None
        # The project the dialog is open for.
        self._certificate_session = api.project.download_generation
        self._certificate_dialog = DeviceCertificateDialog(
            self._add_certificate, self._remove_certificate
        )
        api.ask_device_certificate = self._ask_certificate_on_add
        self._secure_commissioning_dialog = SecureCommissioningDialog()
        # Live device readouts (read-only "read from device" action), keyed by node id. Written on
        # the async loop thread's done-callback, read on the UI thread -> guarded by a lock.
        # Copied device configuration (params + GA links) for "Paste configuration".
        self._device_config_clipboard: DeviceConfigClipboard | None = None

        self._parameter_reset_dialog = ParameterResetDialog(
            api.project.find_device_by_node_id,
            api.project.parameter_reset,
            self._reset_parameters,
        )
        # Whether the device rows of Topology and Buildings show the description before the name.
        self.description_first = False
        self._topology_panel = TopologyPanel(
            description_first=lambda: self.description_first,
            get_devices=lambda: api.project.devices,
            get_areas=self._get_areas,
            get_lines=self._get_lines,
            on_select_device=self._on_select_device,
            on_move_device=self._on_move_device,
            on_create_area=self._on_create_area,
            on_remove_area=self._on_remove_area,
            on_create_line=self._on_create_line,
            on_remove_line=self._on_remove_line,
            get_selected_node_id=self._selected_node_id,
            on_select_devices=self._on_select_devices,
            get_selected_node_ids=lambda: api.project.selected_node_ids,
            on_delete_device=self._on_delete_device,
            get_loaded_key_ids=api.project.loaded_key_ids,
            on_copy_config=self._on_copy_config,
            get_parameter_reset=api.project.parameter_reset,
            on_reset_parameters=self._parameter_reset_dialog.ask,
            on_paste_config=self._on_paste_config,
            on_duplicate_config=self._on_duplicate_config,
            can_paste_config=self._can_paste_config,
            count_paste_targets=self._count_paste_targets,
            get_unloaded_devices=lambda: api.project.unloaded_devices,
            on_device_info=self._open_read_dialog,
            on_compare=self._open_compare,
            on_show_links=api.project.show_in_bus_diagram,
            on_select_element=api.project.select_element,
            get_selected_topology=lambda: api.project.selected_topology,
            take_requested=api.project.take_requested_topology,
            get_device_segments=api.project.device_segments,
            get_device_product=api.project.device_product,
            get_product_texts=api.project.product_texts,
            on_add_segment=self._on_add_segment,
            on_remove_segment=self._on_remove_segment,
            on_move_device_to_segment=self._on_move_device_to_segment,
            on_unlink_device=api.project.unlink_device,
            on_park_device=api.project.park_device,
            on_add_devices=api.project.add_devices_to,
            get_new_line_media=api.project.new_line_media,
            notify=self._report,
            on_move_line=lambda line, area: self._report(
                api.project.move_line(line, area)
            ),
            on_move_segment=lambda segment, line: self._report(
                api.project.move_segment(segment, line)
            ),
            one_undo_step=api.project.one_undo_step,
            paste_dialog=self._paste_dialog("topology"),
            is_coupler=api.project.is_coupler,
            get_filter_table=api.project.coupler_filter_table,
            dpt_names=lambda: shown_master_names(api.connection.master),
            why_no_pasted_links=self._why_no_pasted_links,
            reading=api.project.reading,
            get_session=lambda: api.project.download_generation,
            branches=self._tree_branches("topology"),
        )
        self._compare_panel = DeviceComparePanel(
            get_devices=lambda: api.project.devices,
            get_links=lambda db_id: [
                (a.group_address_id, a.is_sending)
                for a in api.project.get_links_for_com_object(db_id)
            ],
            get_address=lambda ga_id: (
                ga.address
                if (ga := api.project.get_group_address(ga_id)) is not None
                else ""
            ),
            get_revision=lambda: api.project.revision,
            application_ready=api.project.application_ready,
        )
        self._focus_tools = False
        # Whose details the Device tab showed last (see _render_device).
        self._details_shown: tuple[str, object] | None = None
        # The project session (``ProjectService.download_generation``) it was shown in.
        self._details_session = 0

        group_bus = GroupValueBus(
            connected=api.connection.can_reach_bus,
            cancel_read=api.connection.cancel_operation,
            read=lambda address: api.connection.send_group_value(
                address, GroupValueRead()
            ),
            write=lambda address, payload: api.connection.send_group_value(
                address, GroupValueWrite(payload)
            ),
            formats=lambda: cached_master_formats(api.connection.master),
            names=lambda: shown_master_names(api.connection.master),
            project_type=lambda address: next(
                (
                    ga.datapoint_type
                    for ga in api.project.group_addresses
                    if ga.address == address
                ),
                None,
            ),
            session=lambda: api.project.download_generation,
        )
        self._object_group_value = GroupValueActions(group_bus, "object_write_value")
        self._overlay_session = SessionWatch(lambda: api.project.download_generation)

        self._configure_panel = ConfigurePanel(
            get_devices=lambda: api.project.devices,
            application_ready=api.project.application_ready,
            on_show_links=api.project.show_in_bus_diagram,
            get_parked_address=api.project.parked_address,
            get_selected_device=lambda: api.project.selected_device,
            set_selected_device=self._set_selected_device,
            on_param_change=functools.partial(
                self.handle_param_change, tell_removed_links=True
            ),
            get_selected_node_ids=lambda: api.project.selected_node_ids,
            on_param_change_selected=self._handle_param_change_selected,
            on_param_change_channels=self._handle_param_change_channels,
            on_individual_address_change=self._handle_individual_address_change,
            on_name_change=self._handle_name_change,
            on_description_change=self._handle_description_change,
            set_flag=self._handle_flag_change,
            set_dpt=self._handle_com_object_datapoint_type,
            set_priority=self._handle_com_object_priority,
            checked_object_edits=CheckedEdits(
                self._handle_flag_of_several,
                self._handle_priority_of_several,
                self._handle_remove_links,
            ),
            set_description=self._handle_com_object_description,
            get_links_for_com_object=self._links_for_com_object,
            get_all_group_addresses=self._all_group_addresses,
            on_link_com_object=self._link_com_object,
            on_unlink_com_object=api.project.unlink_com_object_from_ga,
            on_auto_create_gas=self._create_gas_or_tell,
            get_device_info=api.project.get_device_info,
            on_program_device=self._program_device,
            on_eval_device=self._eval_device,
            open_memory_preview=self._memory_preview.open,
            on_param_change_all=self._handle_param_change_all,
            on_param_change_everywhere=self._handle_param_change_everywhere,
            notify=api.notify,
            warn=api.tell_refused,
            on_update_applications=self._update_applications,
            on_show_update_results=self._update_results_dialog.open,
            has_update_results=lambda: self._api.project.has_application_update_results,
            get_devices_with_update=self._api.project.devices_with_update,
            get_devices_of_same_version=self._api.project.devices_of_same_version,
            get_update_version=self._api.project.newer_application_version,
            get_change_targets=self._api.project.application_change_targets,
            on_change_application=self._change_application,
            get_change_loss=self._api.project.application_change_loss,
            on_read_device_info=self._read_device_info,
            on_restart_device=self._restart_device,
            on_master_reset_device=self._master_reset_device,
            programming_led=ProgrammingLedActions(
                current=lambda: api.connection.programming_led.led,
                switch=self._switch_programming_led,
            ),
            suggest_ga=self._suggest_ga_for_object,
            get_name_template=self.ga_name_template,
            set_name_template=self._set_ga_name_template,
            get_keep_link_window=self._keep_link_window,
            set_keep_link_window=self._set_keep_link_window,
            get_address_users=self._address_users,
            get_latest_value=get_latest_value,
            on_create_and_link=self._create_and_link_ga,
            group_style=lambda: api.project.group_address_style,
            next_free_sub=self._next_free_sub,
            get_ga_range_tree=api.project.get_group_range_tree,
            dpt_names=lambda: shown_master_names(api.connection.master),
            object_drop=GroupObjectDrop(
                linked=lambda co_id: [
                    link.group_address_id
                    for link in api.project.get_links_for_com_object(co_id)
                ],
                exists=lambda ga_id: api.project.get_group_address(ga_id) is not None,
                link=self._link_dropped,
            ),
            render_dali=self._render_dali_tab,
            render_gira_dali=self._render_gira_dali_tab,
            render_siemens_dali=self._render_siemens_dali_tab,
            render_abb_ibus=self._render_abb_ibus_tab,
            render_carel=self._render_carel_tab,
            render_griesser=self._render_griesser_tab,
            render_griesser_jax=self._render_griesser_jax_tab,
            render_beg_dali=self._render_beg_dali_tab,
            integration_tabs=lambda device: (
                self.integration_tabs(device)
                if self.integration_tabs is not None
                else ()
            ),
            render_plugin_params=self._render_plugin_params_tab,
            has_plugin_params=lambda d: (
                self._has_plugin_configuration(d) or api.project.has_mdt_firmware(d)
            ),
            plugin_capabilities=api.project.plugin_capabilities,
            get_manufacturer_tool=api.project.manufacturer_tool,
            on_navigate_ga=self._navigate_to_group_address,
            on_paste_links=self._paste_com_object_links,
            paste_whole=self._paste_whole,
            product_flags=api.project.product_flags,
            ga_menu=self._group_object_ga_menu,
            buttons=ButtonActions(
                on_click=self._handle_button,
                state=self.operations.button_state,
                error=lambda device, button: device.param_errors.get(button.id),
            ),
            get_help=self._help_text,
            get_icon=self._icon,
            get_picture=self._picture,
            on_serial_number_change=self.operations.set_serial_number,
            get_status=lambda device: api.project.completion_status(
                "device", device.node_id
            ),
            on_status_change=lambda device, status: api.project.set_completion_status(
                "device", device.node_id, status
            ),
            get_secure_commissioning=api.project.secure_commissioning,
            on_secure_commissioning_change=self._change_secure_commissioning,
            on_add_certificate=self._ask_certificate_for,
            has_certificate=lambda d: (
                api.project.device_certificate_state(d)[0] is not None
            ),
            get_ip_secure=api.project.ip_secure_settings,
            get_routing_blocking=lambda d: (
                api.project.unicast_broadcast_blocking(d)
                if api.project.security_proxy_coupler(d)
                else "-"
            ),
            get_bus_current=api.project.device_bus_current_text,
            on_routing_blocking=api.project.set_unicast_broadcast_blocking,
            on_ip_secure_change=self._change_ip_secure,
            get_additional_address_count=api.project.additional_address_count,
            on_additional_address_change=self._change_additional_address,
            on_assign_additional_addresses=self._assign_additional_addresses,
            get_bus_interfaces=api.project.bus_interfaces,
            on_change_tunnel_group_addresses=self._change_tunnel_group_addresses,
            get_coupler_routing=api.project.coupler_routing,
            suggest_tunnel_group_addresses=lambda interface: (
                self.suggest_tunnel_group_addresses(interface)
                if self.suggest_tunnel_group_addresses is not None
                else None
            ),
            get_ip_settings=api.project.ip_settings,
            on_ip_settings_change=api.project.set_ip_settings,
            use_serial_number_default=lambda: api.connection.use_serial_number,
            find_serial_owner=self._serial_owner,
            is_coupler=api.project.is_coupler,
            get_unloaded_address=self._unloaded_address,
            find_product=api.catalog.find_product,
            get_session=lambda: api.project.download_generation,
            object_jump=ObjectJump(
                lambda: api.project.requested_group_object,
                api.project.group_object_shown,
                api.tell_refused,
            ),
        )
        from editor_gui.plugins.project.ui.mdt_firmware import MdtFirmwarePanel
        from editor_gui.plugins.project.ui.native_plugin import NativePluginPanel

        self._mdt_firmware_panel = MdtFirmwarePanel(self.operations.enqueue_action)
        self._native_plugin_panel = NativePluginPanel()
        self._mdt_dca_panel = MdtDcaPanel(
            self.operations.enqueue_action,
            connected=lambda: api.connection.xknx is not None,
        )
        self._smarttouch_panel = SmartTouchPanel()
        self._generic_plugin_panel = GenericPluginPanel(
            api.generic_views.view,
            api.generic_views.candidates,
            _read_memory=lambda device: self.operations.queue_plugin_memory_read(
                device.node_id
            ),
            _memory_operation=self.operations.generic_plugin_memory_operation,
            _generation=lambda: self._api.project.generation,
        )
        api.project.subscribe("closing", self._memory_preview.release)
        # Pending triton LCD ".prj" import: the open dialog and the device it was started for.
        self._triton_prj_dialog: file_dialogs.OpenFileDialog | None = None
        self._triton_prj_device: Device | None = None
        self._triton_prj_generation = 0
        # Pending triton LCD ".prj" export: the save dialog and the bytes queued for it.
        self._triton_prj_save: file_dialogs.SaveFileDialog | None = None
        self._triton_prj_save_data: bytes | None = None

        self._group_address_import = GroupAddressImportDialog(
            api.project.import_group_addresses,
            api.project.import_group_addresses_again,
            get_session=lambda: api.project.download_generation,
        )
        self._group_addresses_panel = GroupAddressesPanel(
            get_range_tree=api.project.get_group_range_tree,
            on_select_element=self._select_in_group_addresses,
            get_assignments_for_ga=api.project.get_assignments_for_ga,
            get_devices=lambda: api.project.devices,
            on_remove_ga=api.project.remove_group_address,
            take_requested_ga=api.project.take_requested_group_address,
            take_requested_range=api.project.take_requested_group_range,
            on_create_range=api.project.create_group_range,
            on_create_free_range=api.project.create_free_group_range,
            on_create_ga_in=api.project.create_group_address_in,
            on_remove_range=api.project.remove_group_range,
            get_range_contents=api.project.group_range_contents,
            group_style=lambda: api.project.group_address_style,
            on_select_device_id=self._select_device_by_id,
            bus=group_bus,
            on_import=self._group_address_import.start,
            on_export=export_group_addresses,
            get_latest_value=get_latest_value,
            on_move_ga=api.project.move_group_address,
            on_move_range=api.project.move_group_range,
            notify=api.tell_refused,
            one_undo_step=api.project.one_undo_step,
            paste_dialog=self._paste_dialog("group_addresses"),
            get_project_generation=lambda: api.project.generation,
            get_revision=lambda: api.project.revision,
            reading=api.project.reading,
            get_session=lambda: api.project.download_generation,
            is_open=lambda: api.project.is_open,
            on_move_gas=api.project.move_group_addresses,
            on_remove_gas=api.project.remove_group_addresses,
            count_links=api.project.group_address_link_count,
            on_set_dpt=api.project.set_group_addresses_dpt,
            dpt_names=lambda: shown_master_names(api.connection.master),
            link_actions=LinkActions(
                remove=api.project.remove_links,
                send=api.project.set_com_object_sending,
                can_send=api.project.sending_can_be_chosen,
                show=api.project.request_group_object,
            ),
            get_without_link=api.project.group_addresses_without_link,
            get_uses=api.project.group_address_uses,
            integration_label=api.project.integration_label,
            on_link_objects=self._link_chosen,
            branches=self._tree_branches("group_addresses"),
            linked_downloads=LinkedDownloads(
                devices=api.project.linked_devices,
                blocked=self._download_blocked,
                program=self._program_devices,
            ),
        )

        api.project.subscribe("closing", self._group_addresses_panel.cancel_reads)
        api.connection.add_disconnect_requested_listener(
            self._group_addresses_panel.cancel_reads
        )

        # Drawn below a group address's details with its raw address (e.g. what uses it in Home
        # Assistant); set by the app.
        self.group_address_extras: Callable[[int], None] | None = None
        # Goes to a step of the history once the later steps are saved as a backup (set by the
        # app, see ``BackupsPlugin.restore_step``).
        self.restore_step: Callable[[int], None] | None = None
        # The group addresses the program behind a tunnel uses that are not assigned to it (Home
        # Assistant); set by the app.
        self.suggest_tunnel_group_addresses: SuggestGroupAddresses | None = None
        # The tabs integrations add to the device editor for a device (the Gira X1's logic); set
        # by the app.
        self.integration_tabs: Callable[[Device], Sequence[DeviceTab]] | None = None
        # The group address selected last in the Buildings tree, unless one was selected in the
        # Group Addresses tree since: only its details list its group objects, as those are below
        # the other tree.
        self._address_in_buildings: int | None = None
        self._element_details = ElementDetailsPanel(
            on_rename=api.project.rename_element,
            on_set_description=api.project.set_element_description,
            on_set_address=api.project.set_element_address,
            on_set_status=api.project.set_completion_status,
            on_set_medium=api.project.set_element_medium,
            on_set_security=api.project.set_element_security,
            on_set_central=api.project.set_group_address_central,
            on_set_written_by_another_program=(
                api.project.set_element_written_by_another_program
            ),
            on_set_ip_routing=lambda latency, address: api.project.set_ip_routing(
                latency=latency, multicast_address=address
            ),
            on_set_backbone_security=api.project.set_element_backbone_security,
            on_set_bus_connection=api.project.set_backbone_bus_connection,
            found_interfaces=lambda: [
                (
                    interface_bus_access(name, host, port),
                    f"{name} ({host}:{port} Udp - {address})".replace(" - )", ")"),
                )
                for name, host, port, address in get_interfaces()
            ],
            configured_interfaces=get_configured_interfaces,
            on_set_dpt=api.project.set_element_dpt,
            on_set_domain_address=api.project.set_element_domain_address,
            on_set_number=lambda trade_id, number: api.project.set_trade_field(
                trade_id, "number", number
            ),
            get_bus_load=api.project.bus_load_texts,
            get_session=lambda: api.project.download_generation,
            get_functions=api.project.functions_of_group_address,
            on_show_function=self._show_function,
            linked_objects=LinkedObjectRows(
                of_function=api.project.function_group_objects,
                of_address=api.project.linked_group_objects,
                beside_list=lambda ga_id: self._address_in_buildings != ga_id,
                open_device=self._select_device_by_id,
                show_object=api.project.request_group_object,
                show_address=self._navigate_to_group_address,
            ),
            dpt_names=lambda: shown_master_names(api.connection.master),
        )
        self._space_details = SpaceDetailsPanel(
            on_rename=api.project.rename_space,
            on_set_description=api.project.set_space_description,
            on_set_number=api.project.set_space_number,
            on_set_usage=api.project.set_space_usage,
            get_status=lambda space_id: api.project.completion_status(
                "space", space_id
            ),
            on_set_status=lambda space_id, status: api.project.set_completion_status(
                "space", space_id, status
            ),
            line_choices=api.project.line_choices,
            get_current_line=api.project.current_line,
            on_set_current_line=api.project.set_space_default_line,
            get_session=lambda: api.project.download_generation,
        )
        self._spaces_panel = SpacesPanel(
            description_first=lambda: self.description_first,
            get_buildings_view=api.project.buildings_view,
            branches=self._tree_branches("buildings"),
            on_select_device_id=self._select_device_by_id,
            take_requested=api.project.take_requested_building_element,
            on_create_function=api.project.create_function,
            on_remove_function=api.project.remove_function,
            on_move_function=api.project.move_function,
            on_set_function_type=api.project.set_function_type,
            on_add_function_ga=api.project.add_function_group_address,
            on_remove_function_ga=api.project.remove_function_group_address,
            on_set_function_ga_role=api.project.set_function_group_address_role,
            get_ga_range_tree=api.project.get_group_range_tree,
            on_create_space=api.project.create_space,
            get_selected_space_id=lambda: api.project.selected_space_id,
            on_select_space=self._select_space,
            on_move_space=api.project.move_space,
            on_remove_space=api.project.remove_space,
            on_set_device_space=api.project.set_device_space,
            on_assign_devices=api.project.assign_devices_to_space,
            on_copy_config=self._on_copy_config,
            get_parameter_reset=api.project.parameter_reset,
            on_reset_parameters=self._parameter_reset_dialog.ask,
            # This tree marks one device: only that one gets it.
            on_paste_config=self._on_paste_config_alone,
            on_duplicate_config=self._on_duplicate_config,
            can_paste_config=self._can_paste_config,
            on_device_info=self._open_read_dialog,
            on_compare=self._open_compare,
            on_show_links=api.project.show_in_bus_diagram,
            # A function's and a trade's details (name, description, status) show in the Device
            # tab.
            on_select_element=self._select_in_buildings,
            on_show_group_address=self._navigate_to_group_address,
            get_selected_node_id=self._selected_node_id,
            on_create_trade=api.project.create_trade,
            on_move_trade=api.project.move_trade,
            on_remove_trade=api.project.remove_trade,
            on_add_trade_device=api.project.add_trade_device,
            on_remove_trade_device=api.project.remove_trade_device,
            get_space_devices=api.project.get_space_devices,
            get_app_version=api.project.device_app_version,
            get_parked_address=api.project.parked_address,
            notify=api.tell_refused,
            one_undo_step=api.project.one_undo_step,
            paste_dialog=self._paste_dialog("buildings"),
            on_delete_device=self._delete_device,
            get_loaded_key_ids=api.project.loaded_key_ids,
            group_style=lambda: api.project.group_address_style,
            on_create_ga_in=api.project.create_group_address_in,
            get_selected_element=lambda: api.project.selected_element,
            on_add_devices=api.project.add_devices_into,
            why_no_pasted_links=self._why_no_pasted_links,
            reading=api.project.reading,
            get_session=lambda: api.project.download_generation,
            suggestions=FunctionSuggestions(
                FunctionSearcher(api.project),
                api.project.accept_function_candidates,
                self._device_text,
            ),
            light=LightFromObjects(
                api.project,
                lambda function_id: api.project.request_building_element(
                    "function", function_id
                ),
            ),
        )

        self._project_info_panel = ProjectInfoPanel(
            get_project_info=api.project.get_project_metadata,
            on_rename=api.project.set_project_name,
            on_set_password=api.project.set_project_password,
            needs_password=api.project.project_needs_password,
            history_needs_password=api.project.history_needs_password,
            get_certificates=api.project.device_certificate_list,
            on_remove_certificate=api.project.remove_device_certificate,
            on_add_certificate=self._add_project_certificate,
            get_status=lambda: api.project.completion_status("project", 0),
            on_set_status=lambda status: api.project.set_completion_status(
                "project", 0, status
            ),
            get_path=lambda: api.project.path,
            on_set_code_page=api.project.set_project_code_page,
            get_session=lambda: api.project.download_generation,
            comment=ProjectCommentField(api.project),
        )
        self._project_log_panel = ProjectLogPanel(
            get_traces=api.project.get_project_traces,
        )

        self._comment_panel = CommentPanel(api.project)
        self._history_panel = HistoryPanel(
            get_entries=self._get_history_entries,
            get_cursor=lambda: api.project.cursor,
            on_jump_to=self._handle_jump_to,
            get_session=lambda: api.project.download_generation,
        )

        self._mass_linker_panel = MassLinkerPanel(
            get_devices=lambda: api.project.devices,
            get_range_tree=api.project.get_group_range_tree,
            is_open=lambda: api.project.is_open,
            on_link_ga_co=self.mass_link_group_addresses,
            on_link_co_co=self.mass_link_objects,
            get_selected_node_id=self._selected_node_id,
            group_style=lambda: api.project.group_address_style,
            get_links_for_co=api.project.get_links_for_com_object,
            get_session=lambda: api.project.download_generation,
            is_loading=lambda: api.project.loading,
        )

        # The space tree and the language the places of the devices were worked out for, and these.
        self._places: tuple[object, str, dict[int, str]] | None = None
        findings = health if health is not None else HealthService(api.project)
        self._tools_panel = ToolsPanel(
            get_devices=lambda: api.project.devices,
            get_device_info=api.project.get_device_info,
            is_open=lambda: api.project.is_open,
            on_extended_copy=self._on_extended_copy,
            on_shift_addresses=self.tools_shift_addresses,
            on_navigate=api.open_device,
            on_replace_device=self.tools_replace_device,
            get_space_path=lambda node_id: self._device_places().get(node_id, ""),
            get_project_name=self._project_name,
            get_device_gas=self._device_gas,
            get_group_addresses=lambda: api.project.group_addresses,
            get_group_address_style=lambda: api.project.group_address_style,
            on_shift_group_addresses=self.tools_shift_group_addresses,
            on_diff_projects=functools.partial(start_project_diff, api),
            compare=self._compare_panel,
            get_project_generation=lambda: api.project.generation,
            on_extended_copy_preview=self._on_extended_copy_preview,
            keeps_group_addresses=self._api.project.extended_copy_keeps_group_addresses,
            get_segment_choices=api.project.segment_choices,
            get_copy_sources=api.project.extended_copy_sources,
            get_copy_targets=api.project.extended_copy_targets,
            get_copy_level=api.project.extended_copy_level,
            get_loaded_key_ids=api.project.loaded_key_ids,
            get_unloaded_devices=lambda: api.project.unloaded_devices,
            get_address_findings=functools.partial(
                findings.individual_address_findings, late=True
            ),
            load_copy_options=self.extended_copy_options,
            save_copy_options=self.remember_extended_copy_options,
            get_object_meanings=api.project.object_meanings,
            get_differing_links=lambda: self.replaced_differing,
            get_revision=lambda: api.project.revision,
            application_ready=api.project.application_ready,
            on_show_compared=self._show_compared,
            load_label_settings=load_label_settings,
            save_label_settings=save_label_settings,
        )

        self._panels = [
            PanelDefinition(
                name="topology",
                label=M.PANEL_TOPOLOGY,
                dock="LeftSpace",
                render=self._topology_panel.render,
            ),
            PanelDefinition(
                name="buildings",
                label=M.PANEL_BUILDINGS,
                dock="LeftSpace",
                render=self._spaces_panel.render,
            ),
            PanelDefinition(
                name="group_addresses",
                label=M.PANEL_GROUP_ADDRESSES,
                dock="LeftSpace",
                render=self._group_addresses_panel.render,
            ),
            PanelDefinition(
                name="editor",
                label=S.PANEL_EDITOR,
                dock="MainDockSpace",
                render=self._render_configure,
            ),
            PanelDefinition(
                name="device",
                label=M.PANEL_DEVICE,
                dock="DeviceSpace",
                render=self._render_device,
            ),
            PanelDefinition(
                name="manufacturer",
                label=S.PANEL_MANUFACTURER,
                dock="DeviceSpace",
                render=self._render_manufacturer,
            ),
            PanelDefinition(
                name="comment",
                label=S.PANEL_COMMENT,
                dock="DeviceSpace",
                render=self._comment_panel.render,
            ),
            PanelDefinition(
                name="mass_linker",
                label=S.PANEL_MASS_LINKER,
                dock="MainDockSpace",
                render=self._mass_linker_panel.render,
            ),
            PanelDefinition(
                name="tools",
                label=S.PANEL_TOOLS,
                dock="MainDockSpace",
                render=self._tools_panel.render,
            ),
            PanelDefinition(
                name="history",
                label=S.PANEL_HISTORY,
                dock="RightSpace",
                render=self._history_panel.render,
            ),
            PanelDefinition(
                name="project_info",
                label=S.PANEL_PROJECT_INFO,
                dock="BottomSpace",
                render=self._project_info_panel.render,
            ),
            PanelDefinition(
                name="project_log",
                label=S.PANEL_PROJECT_LOG,
                dock="BottomSpace",
                render=self._project_log_panel.render,
            ),
            PanelDefinition(
                name="operations",
                label=S.PANEL_OPERATIONS,
                dock="RightSpace",
                render=self._program_queue_panel.render,
            ),
        ]

    def _tree_branches(self, tree: str) -> TreeBranches:
        """Remembers for each project which branches of the ``tree`` are open."""
        project = self._api.project
        return TreeBranches(
            tree,
            get_project=project.ensure_guid,
            get_state=lambda: (project.download_generation, project.revision),
            reading=project.reading,
        )

    def _get_areas(self) -> list[Area]:
        return [
            Area(id=a.id, number=a.area_number, name=a.name, description=a.description)
            for a in self._api.project.get_areas()
        ]

    def _get_lines(self, area_id: int) -> list[Line]:
        return [
            Line(
                id=ln.id,
                area_id=ln.area_id,
                number=ln.line_number,
                name=ln.name,
                segments=[
                    Segment(
                        id=s.id,
                        name=s.name,
                        description=s.description,
                        medium_type=s.medium_type,
                    )
                    for s in ln.segments
                ],
                medium_type=ln.medium_type,
                main_segment_id=ln.main_segment_id,
                description=ln.description,
            )
            for ln in self._api.project.get_lines(area_id)
        ]

    def _on_add_segment(self, line: Line, name: str, medium: str) -> str | None:
        """Add a sub-segment to the line and select it; the reason it cannot be added, or
        None."""
        try:
            segment_id = self._api.project.add_segment(line.id, name, medium)
        except MediumError as error:
            return self._rejected(error)
        if segment_id is not None:
            self._api.project.select_element("segment", segment_id)
        return None

    def _on_remove_segment(self, segment: Segment) -> None:
        try:
            self._api.project.remove_segment(segment.id)
        except MediumError as error:
            self._medium_error(error)

    def _on_move_device_to_segment(self, device: "Device", segment: Segment) -> None:
        try:
            self._api.project.move_device_to_segment(device.node_id, segment.id)
        except MediumError as error:
            self._medium_error(error)
        except ValueError as error:
            if isinstance(error, AdditionalAddressError):
                reason = additional_address_error_text(error)
            elif isinstance(error, SegmentGone):
                reason = S.REFUSED_SEGMENT_GONE
            else:
                reason = S.REFUSED_LINE_FULL
            self._tell("could not move the device", reason, error=str(error))

    def _on_select_device(self, device: "Device") -> None:
        self._api.project.selected_device = device

    def _on_select_devices(self, primary: "Device", node_ids: list[int]) -> None:
        """Devices-tree multi-selection: set the full set + the primary (last-clicked) device."""
        self._api.project.set_multi_selection(primary.node_id, node_ids)

    def _on_copy_config(self, node_id: int) -> None:
        clip = self._api.project.copy_device_config(node_id)
        if clip is not None:
            self._device_config_clipboard = clip

    def _reset_parameters(self, node_id: int) -> None:
        """Reset all parameters of the device, once the question is confirmed."""

        def reset() -> None:
            try:
                self._api.project.reset_parameters(node_id)
            except ValueError as exc:
                self._api.tell_refused(str(exc))

        self._edit_shortly(S.RESETTING_PARAMETERS, reset)

    def _device_text(self, node_id: int) -> str:
        """The device as the device lists show it; empty when it is not loaded."""
        device = self._api.project.find_device_by_node_id(node_id)
        return device_label(device) if device is not None else ""

    def _can_paste_config(self, node_id: int) -> bool:
        clip = self._device_config_clipboard
        if clip is None:
            return False
        device = self._api.project.find_device_by_node_id(node_id)
        return device is not None and getattr(device.app, "id", None) == clip.app_id

    def _paste_config_targets(self, node_id: int) -> list[int]:
        """Devices a paste onto ``node_id`` in the Topology tree should reach: all devices marked
        there when the clicked one is one of them, otherwise just that device. Filtered to
        devices whose application matches the clipboard (paste_device_config is a no-op for a
        mismatched app)."""
        clip = self._device_config_clipboard
        if clip is None:
            return []
        targets: list[int] = []
        for nid in self._topology_panel.marked_with(node_id):
            device = self._api.project.find_device_by_node_id(nid)
            if device is not None and getattr(device.app, "id", None) == clip.app_id:
                targets.append(nid)
        return targets

    def _why_no_pasted_links(self) -> str:
        """Why pasting the copied configuration leaves its group address links out ("": it does
        not): they are ids of the project it was copied in."""
        clip = self._device_config_clipboard
        if clip is None or clip.session == self._api.project.download_generation:
            return ""
        return S.CONFIG_NO_LINKS_OTHER_PROJECT

    def _count_paste_targets(self, node_id: int) -> int:
        return len(self._paste_config_targets(node_id))

    def _on_paste_config(
        self,
        node_id: int,
        include_params: bool,
        include_links: bool,
        include_objects: bool = True,
    ) -> None:
        """Paste the copied configuration to the devices :meth:`_paste_config_targets` names."""
        targets = self._paste_config_targets(node_id)
        self._edit_shortly(
            S.PASTING,
            lambda: self._paste_config_into(
                targets, include_params, include_links, include_objects
            ),
        )

    def _on_paste_config_alone(
        self,
        node_id: int,
        include_params: bool,
        include_links: bool,
        include_objects: bool = True,
    ) -> None:
        """Paste the copied configuration to the device ``node_id`` only."""
        self._edit_shortly(
            S.PASTING,
            lambda: self._paste_config_into(
                [node_id], include_params, include_links, include_objects
            ),
        )

    def _paste_config_into(
        self,
        node_ids: list[int],
        include_params: bool,
        include_links: bool,
        include_objects: bool,
    ) -> None:
        """Paste the copied configuration to the devices ``node_ids``, as one undo step; one that
        refuses it is told and the others get it. One notice names the links they lost."""
        clip = self._device_config_clipboard
        if clip is None:
            return
        with self._pasting() as possible:
            if possible:
                self._paste_config_clip(
                    clip, node_ids, include_params, include_links, include_objects
                )

    def _paste_config_clip(
        self,
        clip: DeviceConfigClipboard,
        node_ids: list[int],
        include_params: bool,
        include_links: bool,
        include_objects: bool,
    ) -> None:
        refused: list[str] = []
        lost: list[tuple[str, str]] = []
        removed: list[RemovedLink] = []
        gone: list[MissingLinks] = []
        with self._api.project.one_undo_step(
            M.HISTORY_EV_PASTED_CONFIG, structural=False
        ):
            for nid in node_ids:
                device = self._api.project.find_device_by_node_id(nid)
                target = device_label(device) if device is not None else ""
                missing: list[str] = []
                try:
                    ok, _params, _links = self._api.project.paste_device_config(
                        nid,
                        clip,
                        include_params=include_params,
                        include_links=include_links,
                        include_objects=include_objects,
                        refused=refused,
                        on_lost=lambda _source, what, told=missing: told.append(what),
                        removed=removed,
                        missing=gone,
                    )
                    if ok:
                        # Of several targets each gets something else.
                        lost += [(target, what) for what in missing]
                except ValueError as exc:
                    # Parameters that take a link from a device being programmed.
                    self._api.tell_refused(str(exc))
        if refused:
            # The same object of several targets once.
            names = [
                M.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)
                for label in dict.fromkeys(refused)
            ]
            self._api.tell_refused("\n".join([S.TOOLS_REPLACE_LOST, *names]))
        if lost:
            self._report(not_copied_text(lost))
        self._tell_missing_links(gone)
        self._tell_removed_links(removed)

    def _on_duplicate_config(
        self,
        node_id: int,
        include_params: bool,
        include_links: bool,
        include_objects: bool = True,
    ) -> None:
        def duplicate() -> None:
            lost: list[tuple[str, str]] = []
            created: list[int] = []
            before = self._node_ids()
            try:
                created = self._api.project.clone_device(
                    node_id,
                    1,
                    include_params=include_params,
                    include_links=include_links,
                    include_objects=include_objects,
                    on_lost=lambda device, what: lost.append((device, what)),
                )
            except MediumError as error:
                self._medium_error(error)
            if created:
                self._report_copies(lost, before)

        self._edit_shortly(S.DUPLICATING_DEVICE, duplicate)

    def _node_ids(self) -> set[int]:
        return {device.node_id for device in self._api.project.devices}

    def _new_ip_text(self, before: set[int]) -> str:
        """The fixed IP addresses of the devices added since ``before``, for the user; "" for
        none."""
        project = self._api.project
        items: list[str] = []
        for node_id, address in project.new_ip_addresses(before).items():
            device = project.find_device_by_node_id(node_id)
            items.append(f"{address} ({device_label(device)})" if device else address)
        if not items:
            return ""
        shown = items[: self._MAX_NEW_IPS]
        if len(items) > len(shown):
            shown.append("…")
        return S.COPY_NEW_IP.format(items=", ".join(shown))

    def _report_copies(self, lost: list[tuple[str, str]], before: set[int]) -> None:
        """Tell what the copies made since ``before`` lack, and their new IP addresses."""
        texts = filter(None, (not_copied_text(lost), self._new_ip_text(before)))
        if text := "\n".join(texts):
            self._report(text)

    def _on_delete_device(self, device: "Device | UnloadedDevice") -> None:
        self._delete_device(device.node_id)

    def _delete_device(self, node_id: int) -> None:
        """Delete a device from the project (undoable); it is no longer selected."""
        self._api.project.remove_device(node_id)

    def _on_create_area(self, area_number: int, name: str, medium: str) -> str | None:
        """Add an area with its main line of ``medium``; the reason it cannot be added, or
        None."""
        try:
            self._api.project.create_area(area_number, name, medium)
        except MediumError as error:
            return self._rejected(error)
        except ValueError as error:
            return str(error)
        return None

    def _on_remove_area(self, area: Area) -> None:
        self._api.project.remove_area(area.id, area.number, area.name)

    def _on_create_line(
        self, area_id: int, line_number: int, name: str, medium: str
    ) -> str | None:
        """Add a line of ``medium``; the reason it cannot be added, or None."""
        try:
            self._api.project.create_line(area_id, line_number, name, medium)
        except MediumError as error:
            return self._rejected(error)
        except ValueError as error:
            return str(error)
        return None

    def _on_remove_line(self, line: Line) -> None:
        self._api.project.remove_line(line.id, line.area_id, line.number, line.name)

    def _on_move_device(
        self, device: "Device", area_number: int, line_number: int
    ) -> None:
        # The lowest number of the line that neither a device nor an additional address uses,
        # 0 for a coupler.
        project = self._api.project
        device_number = (
            0
            if project.takes_coupler_address(device, area_number, line_number)
            else project.next_free_device_number(area_number, line_number) or 1
        )
        new_address = f"{area_number}.{line_number}.{device_number}"
        self._handle_individual_address_change(device, new_address)

    def _set_selected_device(self, device: "Device") -> None:
        self._api.project.selected_device = device

    def _show_function(self, function_id: int) -> None:
        """Show and select a building function in the Buildings view."""
        self._api.project.request_building_element("function", function_id)
        self._api.project.focus_buildings()

    def _select_in_buildings(self, kind: str, element_id: int) -> None:
        self._address_in_buildings = element_id if kind == "group_address" else None
        self._api.project.select_element(kind, element_id)

    def _select_in_group_addresses(self, kind: str, element_id: int) -> None:
        self._address_in_buildings = None
        self._api.project.select_element(kind, element_id)

    def _select_space(self, space_id: int) -> None:
        self._api.project.selected_space_id = space_id

    def selected_element(self) -> "ElementDetails | None":
        """The area, line, group range or group address selected (its details replace the
        device's), if any."""
        selected = self._api.project.selected_element
        return (
            None if selected is None else self._api.project.element_details(*selected)
        )

    def selected_space(self) -> "SpaceInfo | None":
        """The space selected in the Buildings tree (its details replace the device's), if any."""
        space_id = self._api.project.selected_space_id
        return self._api.project.find_space(space_id) if space_id is not None else None

    def _select_device_by_id(self, node_id: int) -> None:
        device = self._api.project.find_device_by_node_id(node_id)
        if device is not None:
            self._api.project.selected_device = device
            # Bring the editor to the front so the jump target is visible (e.g. from the GA
            # assignment list or a Health finding).
            self._api.project.focus_editor()

    def _selected_node_id(self) -> int | None:
        """Node id of the globally selected device (Tools/Mass Linker 'selected device' scope)."""
        device = self._api.project.selected_device
        return device.node_id if device is not None else None

    def _device_room(self, device: "Device") -> str:
        """Name of the space (room) that contains ``device``, or "" if none — used to suggest a
        group-address name. Walks the building/space tree matching the device id."""

        def walk(spaces: list[Any]) -> str | None:
            for space in spaces:
                if any(d.id == device.node_id for d in space.devices):
                    return space.name
                hit = walk(space.children)
                if hit:
                    return hit
            return None

        return walk(self._api.project.get_space_tree()) or ""

    def _project_name(self) -> str:
        info = self._api.project.get_project_metadata()
        return info.name if info is not None else ""

    def _device_places(self) -> dict[int, str]:
        """The full 'Building / Floor / Room' path of the space each device is in, by its node
        id; an unnamed space shows its type, as in the Buildings tree. Worked out once for each
        state of the tree, as the filter of the Labels tab asks for every device."""
        tree = self._api.project.get_space_tree()
        language = get_locale()
        kept = self._places
        if kept is not None and kept[0] is tree and kept[1] == language:
            return kept[2]
        places: dict[int, str] = {}

        def walk(spaces: list[Any], trail: list[str]) -> None:
            for space in spaces:
                here = [*trail, space.name or space_type_name(space.space_type)]
                for device in space.devices:
                    places.setdefault(device.id, " / ".join(here))
                walk(space.children, here)

        walk(tree, [])
        self._places = (tree, language, places)
        return places

    def _device_gas(self, device: "Device") -> list[str]:
        """Every group address a device links, as 'address name' strings (deduplicated, in order)."""
        seen: set[str] = set()
        result: list[str] = []
        for co in device.com_objects:
            if co.db_id is None:
                continue
            for assignment in self._api.project.get_links_for_com_object(co.db_id):
                ga = self._api.project.get_group_address(assignment.group_address_id)
                if ga is None:
                    continue
                text = f"{ga.address} {ga.name}".strip()
                if text and text not in seen:
                    seen.add(text)
                    result.append(text)
        return result

    def _suggest_ga_for_object(
        self, device: "Device", com_object: Any
    ) -> tuple[str, str]:
        """Recommendation for a new group address for ``com_object``: the next free address and a
        name rendered from the program-wide name template (see :mod:`ga_name_template`), filled with
        the device's building/floor/room, identifiers, and the object's name and function. The
        default template reproduces "Flur-Taster-TW 1-Switch"."""
        address = self._api.project.next_free_group_address() or ""
        values = self._ga_name_values(device, com_object)
        name = render_name_template(self.ga_name_template(), values)
        return address, name[:MAX_NAME]

    def _set_ga_name_template(self, template: str) -> None:
        """Persist the group-address name template program-wide (``app.json``)."""
        from xknxeditor.app.settings import load_settings, save_settings

        data = load_settings("app")
        data["ga_name_template"] = template
        save_settings("app", data)

    def _address_users(self, ga_id: int) -> LinkedAddressUsers | None:
        objects = self._api.project.linked_group_objects(ga_id)
        return LinkedAddressUsers(objects) if objects is not None else None

    def _keep_link_window(self) -> bool:
        """Whether the window for linking a group object stays open after a link
        (``app.json``)."""
        from xknxeditor.app.settings import load_settings

        return load_settings("app").get("keep_link_window") is True

    def _set_keep_link_window(self, keep: bool) -> None:
        from xknxeditor.app.settings import load_settings, save_settings

        data = load_settings("app")
        data["keep_link_window"] = keep
        save_settings("app", data)

    def _next_free_sub(self, main: int, middle: int) -> int:
        """First free sub-group (0..255) within a 3-level main/middle block, so entering "2/1"
        auto-fills the next free third value. Skips 0/0/0."""
        block = (main << 11) | (middle << 8)
        used: set[int] = set()

        def walk(nodes: list[Any]) -> None:
            for node in nodes:
                walk(node.children)
                for ga in node.group_addresses:
                    if block <= ga.address <= block + 255:
                        used.add(ga.address - block)

        walk(self._api.project.get_group_range_tree())
        for sub in range(256):
            if (block | sub) != 0 and sub not in used:
                return sub
        return 0

    def _group_address_in_use(self, error: GroupAddressInUseError) -> str:
        """Tell the user which group address has the address, and return that text."""
        reason = M.TOPOLOGY_ADDRESS_IN_USE.format(
            address=f"{error.address} {error.name}".strip()
        )
        self._api.tell_refused(reason)
        return reason

    def _create_and_link_ga(
        self, device: "Device", com_object: Any, address: str, name: str
    ) -> str | None:
        """Create a single group address (given address or auto) with the object's DPT and link it
        to ``com_object`` (sending when the object has no sending link yet), as one undo step.
        The reason the address or the link was refused, which the user was told, or None; when
        refused, nothing is created."""
        if com_object.db_id is None:
            return None
        project = self._api.project
        ga_id: int | None = None

        def label() -> str:
            ga = project.get_group_address(ga_id) if ga_id is not None else None
            return S.HISTORY_EV_CREATE_AND_LINK_GA.format(
                address=ga.address if ga is not None else address,
                target=object_history_target(device, com_object),
            )

        # A device being programmed refuses the link: told below, like the other reasons.
        token = raise_on_refusal.set(True)
        try:
            with project.one_undo_step(label, atomic=True, structural=False):
                ga_id = project.create_group_address(
                    address.strip() or None,
                    (name.strip() or com_object.name)[:MAX_NAME],
                )
                if ga_id is None:
                    raise NotLinked(M.GA_RENUMBER_FAILED)
                dpt = self._dpt_token(com_object.dpt)
                if dpt is not None:
                    project.set_group_address_dpt(ga_id, dpt)
                existing = project.get_links_for_com_object(com_object.db_id)
                reasons: list[str] = []
                link_id = project.link_com_object_to_ga(
                    com_object.db_id,
                    ga_id,
                    is_sending=not any(link.is_sending for link in existing),
                    on_refused=reasons.append,
                )
                if link_id is None:
                    raise NotLinked(*reasons)
        except GroupAddressInUseError as error:
            return self._group_address_in_use(error)
        except (NotLinked, ValueError) as error:
            self._api.tell_refused(str(error))
            return str(error)
        finally:
            raise_on_refusal.reset(token)
        self._api.log.info(
            "group address created and linked",
            plugin="project",
            device=device.node_id,
            object=com_object.number,
            ga=ga_id,
        )
        return None

    def _in_background(self, text: str, work: Callable[[], None]) -> None:
        """Run ``work`` behind the progress modal, or directly without one."""
        if self._api.run_background is not None:
            self._api.run_background(text, work)
        else:
            work()

    def _edit_shortly(
        self,
        text: str,
        edit: Callable[[], None],
        over: Callable[[], None] | None = None,
    ) -> None:
        """Make ``edit`` on a worker, which shows its progress when it takes a while (directly
        without one). It holds the project, and what the views show is read there too. Nothing
        when another project is open by then: the ids mean other elements there. ``over`` is
        called on the UI thread afterwards, also when ``edit`` failed, but not when another
        project is open by then."""
        project = self._api.project
        session = project.download_generation

        def ended() -> None:
            if over is not None and project.download_generation == session:
                over()

        def work() -> None:
            try:
                with project.io_lock:
                    if project.download_generation == session:
                        edit()
                        project.prepare_views()
            finally:
                if over is not None:
                    self._on_main(ended)

        if self._api.run_short is not None:
            self._api.run_short(text, work)
            return
        try:
            edit()
        finally:
            ended()

    def _update_applications(self, node_ids: list[int]) -> None:
        """Update the devices to the local application versions that replace theirs ("Update
        Application Program Version"), as one undo step. What the new versions did not take over,
        and which of several devices could not be updated, is told in a dialog, else a toast tells
        what was done."""

        def work(
            progress: Callable[[int, int, str], None], canceled: Callable[[], bool]
        ) -> None:
            try:
                made = self._api.project.update_applications(
                    node_ids, progress, canceled
                )
            except ProjectWriteError as exc:
                error = exc
                if self._api.not_saved is None:
                    raise
                tell = self._api.not_saved
                self._on_main(lambda: tell(error))
                return
            self._on_main(lambda: self._tell_updates(made))

        if self._api.run_counted is not None:
            self._api.run_counted(S.UPDATING_APPLICATION, work)
        else:
            work(lambda _done, _total, _label: None, lambda: False)

    def _tell_updates(self, made: "ApplicationUpdates") -> None:
        if made.canceled:
            text = S.UPDATE_APP_CANCELED
        elif len(made.devices) == 1 and not made.updated:
            (device,) = made.devices
            self._api.tell_refused(f"{device.name}: {device.reason}")
            return
        elif made.failed or any(d.result and d.result.lost for d in made.updated):
            self._update_loss_dialog.open(made)
            return
        else:
            text = "\n".join(update_summary(made))
        if text and self._api.notify is not None:
            self._api.notify(text)

    def _change_application(self, device: "Device", program: "ProgramSummary") -> None:
        """Switch the device to another application program of its hardware, from that
        application's defaults ("Change Application Program")."""

        def work() -> None:
            changed = self._api.project.change_application(device, program)
            if not changed:
                self._api.tell_refused(S.CHANGE_APP_FAILED)

        self._in_background(S.CHANGING_APPLICATION, work)

    def _restart_device(self, device: "Device") -> None:
        """Restart (reboot) the device over the bus (non-destructive)."""
        self.operations.enqueue_action(device.node_id, "restart")

    def _switch_programming_led(self, device: "Device", on: bool) -> None:
        if on:
            self.operations.enqueue_action(device.node_id, "programming_mode_on")
        else:
            self.operations.queue_programming_led_off()

    def _master_reset_device(self, device: "Device", erase_code: int) -> None:
        """DESTRUCTIVE: master-reset the device (factory reset etc.) over the bus."""
        self.operations.enqueue_action(device.node_id, "reset", erase_code=erase_code)

    @functools.cached_property
    def _dali_panel(self) -> "DaliCommissioningPanel":
        from editor_gui.plugins.project.ui.dali_commissioning import (
            DaliCommissioningPanel,
        )

        api = self._api
        return DaliCommissioningPanel(
            self._run_dali,
            self._persist_dali_backup,
            self.operations.dali_channel_count,
            _generation=lambda: api.project.generation,
            _project=api.project,
        )

    @functools.cached_property
    def _gira_dali_panel(self) -> "GiraDaliPanel":
        from editor_gui.plugins.project.ui.gira_dali import GiraDaliPanel

        return GiraDaliPanel(self._run_gira_dali, self._api.project)

    def _end_gira_dali_frame(self) -> None:
        """Stop the Gira DALI panel's blinking on devices it did not show; nothing to do before
        the panel was first shown."""
        panel: GiraDaliPanel | None = self.__dict__.get("_gira_dali_panel")
        if panel is not None:
            panel.end_frame(connected=self._api.connection.can_reach_bus())

    @functools.cached_property
    def _siemens_dali_panel(self) -> "SiemensDaliPanel":
        from editor_gui.plugins.project.ui.siemens_dali import SiemensDaliPanel

        api = self._api
        return SiemensDaliPanel(
            self._run_siemens_dali, _generation=lambda: api.project.generation
        )

    @functools.cached_property
    def _siemens_dali2_panel(self) -> "SiemensDali2Panel":
        from editor_gui.plugins.project.ui.siemens_dali2 import SiemensDali2Panel

        api = self._api
        return SiemensDali2Panel(
            self._run_siemens_dali,
            _generation=lambda: api.project.generation,
            _identification=api.connection.siemens_dali2_identification,
            _project=api.project,
        )

    @functools.cached_property
    def _plugin_params_panel(self) -> "PluginParamsPanel":
        from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel

        api = self._api
        return PluginParamsPanel(
            # The panel shows the reason for a refused value; logged, nobody would see it.
            functools.partial(
                self.handle_param_change, raise_on_error=True, tell_removed_links=True
            ),
            functools.partial(self.add_plugin_collection_item, raise_on_error=True),
            functools.partial(self.remove_plugin_collection_item, raise_on_error=True),
            self._handle_program_dca,
            _on_setup_display=self._handle_setup_display,
            _on_import_prj=self._handle_import_prj,
            _on_export_prj=self._handle_export_prj,
            _detect_display_type=self._detect_triton_type,
            _on_action=lambda device, edit: api.project.edit_plugin_actions(
                device, [edit]
            ),
            _generation=lambda: api.project.generation,
            _revision=lambda: api.project.revision,
            _refuse_links=api.project.refuse_removed_links,
            _mapping_for=api.project.plugin_mapping,
            _sections_for=api.project.plugin_sections,
            _e64_write=api.project.edit_e64pro,
            _e64_project=api.project,
            _e64_run=self._run_dali,
            _dgwd_project=api.project,
        )

    def _render_dali_tab(self, device: "Device") -> None:
        """Render the DALI commissioning tab body (MDT DALI devices), passing bus-connected state."""
        self._dali_panel.render(device, connected=self._api.connection.can_reach_bus())

    def _run_dali(
        self,
        device: "Device",
        op: "Any",
        channel: int,
        text: str,
        ended: Callable[[], None],
        writes: bool = True,
    ) -> "QueueItem | None":
        """Queue a DALI commissioning coroutine named ``text``; ``ended`` once it has ended.
        ``writes``: whether it changes something (all but a scan). Returns its entry in the
        queue, ``None`` when the device is not in the project any more."""
        item = self.operations.enqueue_action(
            device.node_id,
            "dali",
            op=op,
            channel=channel,
            text=text,
            ended=ended,
            writes=writes,
        )
        if item is None:
            ended()
        return item

    def _persist_dali_backup(
        self,
        device: "Device",
        scan: "DaliBusState",
        assignments: "list[EcgAssignment]",
        scenes: "list[Scene]",
        channel: int,
        gateway: "GatewayTables | None" = None,
    ) -> bool:
        """Write a DALI channel's state back into the project blob after a bus commissioning
        run (see :func:`xknxeditor.app.programming_dali.persist_dali_backup`)."""
        from xknxeditor.app.programming_dali import persist_dali_backup

        return persist_dali_backup(
            self._api.project,
            device,
            scan,
            assignments,
            scenes,
            channel,
            label=M.DALI_PERSIST_LABEL,
            gateway=gateway,
        )

    def _render_gira_dali_tab(self, device: "Device") -> None:
        """Render the Gira / Insta DALI bus scan, test/identify, project edit, and commissioning tab."""
        self._gira_dali_panel.render(
            device, connected=self._api.connection.can_reach_bus()
        )

    def _run_gira_dali(
        self,
        device: "Device",
        op: "Any",
        text: str,
        ended: Callable[[], None],
        writes: bool = False,
    ) -> "QueueItem | None":
        """Queue a Gira DALI operation; call ``ended`` once it has ended. Returns its entry in
        the queue, ``None`` when the device is not in the project any more."""
        item = self.operations.enqueue_action(
            device.node_id,
            "gira_dali",
            op=op,
            text=text,
            ended=ended,
            writes=writes,
        )
        if item is None:
            ended()
        return item

    def _render_siemens_dali_tab(self, device: "Device") -> None:
        """Render the commissioning panel matching the Siemens application."""
        from xknxeditor.dali.siemens_dali2 import line_count

        if line_count(device.app.id if device.app else None):
            self._siemens_dali2_panel.render(
                device, connected=self._api.connection.can_reach_bus()
            )
            return
        self._siemens_dali_panel.render(
            device, connected=self._api.connection.can_reach_bus()
        )

    @functools.cached_property
    def _abb_ibus_panel(self) -> "AbbIbusPanel":
        from editor_gui.plugins.project.ui.abb_ibus import AbbIbusPanel
        from xknxeditor.app.plugins.project.abb_ibus.session import AbbIbusSessions

        api = self._api
        return AbbIbusPanel(
            AbbIbusSessions(
                self._run_abb_ibus,
                api.project,
                connection_open=lambda: api.connection.xknx is not None,
            )
        )

    def _render_abb_ibus_tab(self, device: "Device") -> None:
        self._abb_ibus_panel.render(
            device, connected=self._api.connection.can_reach_bus()
        )

    @functools.cached_property
    def _carel_panel(self) -> "CarelPanel":
        from editor_gui.plugins.project.ui.carel import CarelPanel

        return CarelPanel()

    def _render_carel_tab(self, device: "Device") -> None:
        api = self._api
        self._carel_panel.render(
            device, api.project, shown_master_names(api.connection.master)
        )

    @functools.cached_property
    def _griesser_panel(self) -> "GriesserPanel":
        from editor_gui.plugins.project.ui.griesser import GriesserPanel

        return GriesserPanel()

    def _render_griesser_tab(self, device: "Device") -> None:
        self._griesser_panel.render(device, self._api.project)

    @functools.cached_property
    def _griesser_jax_panel(self) -> "GriesserJaxPanel":
        from editor_gui.plugins.project.ui.griesser_jax import GriesserJaxPanel

        return GriesserJaxPanel()

    def _render_griesser_jax_tab(self, device: "Device") -> None:
        self._griesser_jax_panel.render(device, self._api.project)

    @functools.cached_property
    def _beg_dali_panel(self) -> "BegDaliPanel":
        from editor_gui.plugins.project.ui.beg_dali import BegDaliPanel

        return BegDaliPanel()

    def _render_beg_dali_tab(self, device: "Device") -> None:
        self._beg_dali_panel.render(device, self._api.project)

    def _run_abb_ibus(
        self,
        device: "Device",
        op: "Any",
        text: str,
        ended: Callable[[], None],
        writes: bool = False,
        background: bool = False,
    ) -> "QueueItem | None":
        """Queue an operation of an ABB i-bus Tool device; call ``ended`` once it has ended, or now when
        the device is gone. A ``background`` one is a periodic refresh. Returns its entry in the
        queue, ``None`` when the device is gone."""
        item = self.operations.enqueue_action(
            device.node_id,
            "abb_ibus",
            op=op,
            text=text,
            ended=ended,
            writes=writes,
            background=background,
        )
        if item is None:
            ended()
        return item

    def _run_siemens_dali(
        self,
        device: "Device",
        op: "Any",
        text: str,
        ended: Callable[[], None],
        writes: bool = False,
    ) -> "QueueItem | None":
        """Queue a Siemens DALI operation; call ``ended`` once it has ended, or now when the device
        is gone. Returns its entry in the queue, ``None`` when the device is gone."""
        item = self.operations.enqueue_action(
            device.node_id,
            "siemens_dali",
            op=op,
            text=text,
            ended=ended,
            writes=writes,
        )
        if item is None:
            ended()
        return item

    def _render_plugin_params_tab(self, device: "Device") -> None:
        """Render configuration actions, optional comparison and editable parameters."""
        self._poll_triton_prj_dialog()
        self._poll_triton_prj_save()
        self._mdt_firmware_panel.render(
            device,
            self._api.project,
            default_open=not self._has_plugin_configuration(device),
        )
        self._mdt_dca_panel.render(device, self._api.project)
        self._smarttouch_panel.render(device, self._api.project)
        self._native_plugin_panel.render(device, self._api.project)
        self._generic_plugin_panel.render_section(device)
        if self._api.project.plugin_mapping(device) is not None:
            self._plugin_params_panel.render(device)

    def _has_plugin_configuration(self, device: "Device") -> bool:
        return (
            self._api.project.plugin_mapping(device) is not None
            or self._has_plugin_comparison(device)
            or self._api.project.mdt_dca_profile(device) is not None
            or self._api.project.is_smarttouch(device)
        )

    def _has_plugin_comparison(self, device: "Device") -> bool:
        return self._api.generic_views.view(device) is not None

    def _detect_triton_type(self, device: "Device") -> str | None:
        """The auto-detected triton LCD display type as its enum value string, or None."""
        detected = self._api.project.triton_device_type(device)
        return detected.value if detected is not None else None

    def _handle_setup_display(self, device: "Device", device_type_value: str) -> None:
        """Seed a default triton LCD display config of the chosen type onto the device, then
        refresh the panel so its blob-reader tree appears."""
        from xknxeditor.vendor.triton import DeviceType

        try:
            self._api.project.setup_triton_display(
                device, _TRITON_LCD_BLOB, device_type=DeviceType(device_type_value)
            )
        except ValueError as exc:
            # e.g. a device name longer than the display allows, or an invalid stored blob.
            text = S.PLUGIN_PARAMS_PRJ_FAILED.format(error=str(exc))
            self._api.log.warning(
                "triton display setup failed",
                plugin="project",
                error=str(exc),
                told=text,
            )
            self._api.tell_refused(text)
            return

    def _handle_import_prj(self, device: "Device") -> None:
        """Open a file picker for a Busch-Jaeger LVS ".prj"; the result is handled on a later
        frame by :meth:`_poll_triton_prj_dialog`."""
        if self._triton_prj_dialog is not None:
            return  # a pick is already in flight; ignore a second trigger
        self._triton_prj_device = device
        self._triton_prj_generation = self._api.project.generation
        self._triton_prj_dialog = file_dialogs.open_file(
            S.PLUGIN_PARAMS_LOAD_PRJ,
            "",
            [S.PLUGIN_PARAMS_PRJ_FILTER, "*.prj", S.MEMORY_ALL_FILES, "*"],
        )

    def _poll_triton_prj_dialog(self) -> None:
        """When the ".prj" file picker has a result, read and import the file."""
        dialog = self._triton_prj_dialog
        if dialog is None or not dialog.ready():
            return
        result = dialog.result()
        device = self._triton_prj_device
        generation = self._triton_prj_generation
        self._triton_prj_dialog = None
        self._triton_prj_device = None
        if not result or device is None:
            return
        if generation != self._api.project.generation:
            # The project was closed or swapped while the picker was open; dropping the stale
            # import keeps it from writing into a different project's device.
            return
        self._import_triton_prj(device, result[0])

    def _import_triton_prj(self, device: "Device", path: str) -> None:
        """Read the LVS ".prj" at ``path`` and set up this device from its matching display."""
        from xknxeditor.vendor.triton import PrjError

        try:
            data = Path(path).read_bytes()
            applied = self._api.project.apply_triton_prj_to_device(device, data)
        except (PrjError, OSError) as exc:
            text = S.PLUGIN_PARAMS_PRJ_FAILED.format(error=str(exc))
            self._api.log.warning(
                "triton .prj import failed", plugin="project", error=str(exc), told=text
            )
            self._api.tell_refused(text)
            return
        self._api.log.info(
            "triton .prj imported",
            plugin="project",
            device=device.individual_address,
            applied=applied is not None,
        )
        if self._api.notify is not None:
            # "applied is None" means the device already held this exact config: the view already
            # shows it, so report it as configured either way.
            self._api.notify(S.PLUGIN_PARAMS_PRJ_DONE(1).format(count=1))

    def _handle_export_prj(self, device: "Device") -> None:
        """Build this device's LCD config as an LVS ".prj" and open a save dialog for it."""
        from xknxeditor.vendor.triton import PrjError

        if self._triton_prj_save is not None:
            return  # a save is already in flight; ignore a second trigger
        try:
            data = self._api.project.export_triton_prj(device)
        except (PrjError, ValueError) as exc:
            text = S.PLUGIN_PARAMS_PRJ_EXPORT_FAILED.format(error=str(exc))
            self._api.log.warning(
                "triton .prj export failed",
                plugin="project",
                error=str(exc),
                told=text,
            )
            self._api.tell_refused(text)
            return
        if data is None:
            return
        stem = (device.individual_address or "display").replace(".", "_")
        self._triton_prj_save_data = data
        self._triton_prj_save = file_dialogs.save_file(
            S.PLUGIN_PARAMS_EXPORT_PRJ,
            f"{stem}.prj",
            [S.PLUGIN_PARAMS_PRJ_FILTER, "*.prj", S.MEMORY_ALL_FILES, "*"],
        )

    def _poll_triton_prj_save(self) -> None:
        """When the ".prj" save dialog has a result, write the queued bytes to it."""
        dialog = self._triton_prj_save
        if dialog is None or not dialog.ready():
            return
        dest = dialog.result()
        data = self._triton_prj_save_data
        self._triton_prj_save = None
        self._triton_prj_save_data = None
        if not dest or data is None:
            return
        try:
            write_whole(dest, data)
        except OSError as exc:
            text = S.PLUGIN_PARAMS_PRJ_EXPORT_FAILED.format(error=str(exc))
            self._api.log.warning(
                "triton .prj export failed",
                plugin="project",
                error=str(exc),
                told=text,
            )
            self._api.tell_refused(text)
            return
        file_dialogs.saved(dest)
        self._api.log.info("triton .prj exported", plugin="project", dest=dest)
        if self._api.notify is not None:
            self._api.notify(S.PLUGIN_PARAMS_PRJ_EXPORTED)

    def _handle_program_dca(self, device: "Device") -> None:
        """Queue the classic Siemens DALI configuration download."""
        entry = next(
            (
                e
                for e in getattr(device, "binary_data", []) or []
                if e.data and e.name == "BLOB_PARA"
            ),
            None,
        )
        if entry is None:
            self._tell(
                "program DCA: no BLOB_PARA on device",
                M.PLUGIN_CONFIG_MISSING.format(device=device_label(device)),
                device=device.individual_address,
            )
            return
        self.operations.enqueue_action(device.node_id, "siemens_dca", data=entry.data)

    def _read_device_info(self, device: "Device") -> None:
        self._open_read_dialog(device.node_id)

    def _open_read_dialog(self, node_id: int) -> None:
        """Ask whether to include the group communication, then queue the read-only readout."""
        device = self._api.project.find_device_by_node_id(node_id)
        if device is None:
            return
        label = f"{device.individual_address or ''} {device.name}".strip()
        self._read_device_target = DownloadTarget.capture(self._api.project, device)
        self._read_device_dialog.open(node_id, label)

    def _open_compare(self, node_id: int) -> None:
        """Show "Compare Devices" in the Tools panel, with ``node_id`` as the first device."""
        self._tools_panel.open_compare(node_id)
        self._focus_tools = True

    def open_project_diff(
        self, path: str, name: str, password: str | None = None
    ) -> None:
        """Show Project Diff in the Tools panel, comparing the open project with the project
        file ``path`` (named ``name`` there; ``password`` opens a protected one)."""
        self._tools_panel.open_diff(path, name, password)
        self._focus_tools = True

    def _show_compared(self, result: DiffResult, entry: DiffEntry) -> None:
        """Show the element of an entry of Project Diff, or say that it is gone."""
        if entry.element is None or result.history is None:
            return
        kind, element_id = entry.element
        there = self._api.project.still_compared(result.history, kind, element_id)
        if there is None:
            self._api.tell_refused(S.TOOLS_DIFF_BUSY)
        elif not there:
            self._api.tell_refused(S.TOOLS_DIFF_GONE)
        elif kind == "device":
            self._api.open_device(element_id)
        else:
            self._api.project.show_in_tree(kind, element_id)

    def set_show_backups(self, show: Callable[[], None]) -> None:
        """Let Project Diff show the project's backups with ``show`` (to compare with one of
        them)."""
        self._tools_panel.show_backups = show

    @property
    def tools_panel(self) -> ToolsPanel:
        """The Tools panel, whose tabs the command palette opens."""
        return self._tools_panel

    def take_focus_tools(self) -> bool:
        """Whether the Tools panel was asked for since the last call (the app brings it to the
        front)."""
        asked, self._focus_tools = self._focus_tools, False
        return asked

    @staticmethod
    def take_focus_device() -> bool:
        """Whether the Device tab was asked for since the last call (F2 on an element in a
        tree: its name there takes the keyboard; the app brings the tab to the front)."""
        return name_focus.take_tab_request()

    @staticmethod
    def take_focus_tree() -> str:
        """The label of the panel whose tree takes the keyboard back since the last call (a name
        was edited with F2; the app brings the panel to the front when it is hidden); "" for
        none."""
        return name_focus.take_panel_request()

    def take_focus_catalog(self) -> bool:
        """Whether the catalog was asked for since the last call ("Add → Devices…" in the
        Topology tree; the app brings it to the front)."""
        return self._api.project.take_focus_catalog()

    def _format_group_address(self, address: int) -> str:
        from xknxeditor.proj.core.addressing import format_ga

        return format_ga(address, self._api.project.group_address_style)

    def _links_for_com_object(
        self, com_object_db_id: int
    ) -> list[tuple[int, int, str, bool]]:
        result: list[tuple[int, int, str, bool]] = []
        for link in self._api.project.get_links_for_com_object(com_object_db_id):
            ga = self._api.project.linked_group_address(
                com_object_db_id, link.group_address_id
            )
            if ga is not None:
                address, name = ga
                text = f"{address}  {name}" if name else address
                result.append((link.id, link.group_address_id, text, link.is_sending))
        return result

    def _group_object_ga_menu(self, ga_id: int, com_object: "ComObject") -> None:
        """The menu of a group address of a group object: whether the object sends on it (checked
        where it does, a click on another one moves it there), Read/Write Value. A group address
        without a data type is written as the object's type."""
        from imgui_bundle import imgui

        ga = self._api.project.get_group_address(ga_id)
        if ga is None:
            return
        if com_object.db_id is not None:
            acknowledged = self._api.project.com_object_acknowledges(
                com_object.db_id, ga_id
            )
            if acknowledged is not None:
                clicked, _ = imgui.menu_item(
                    S.GA_ACKNOWLEDGE, "", acknowledged, not ga.central
                )
                if clicked:
                    self._api.project.set_com_object_acknowledgement(
                        com_object.db_id, ga_id, not acknowledged
                    )
            sending = any(
                link.is_sending and link.group_address_id == ga_id
                for link in self._api.project.get_links_for_com_object(com_object.db_id)
            )
            clicked, _ = imgui.menu_item(WIDGET_S.GA_SENDING, "", sending, not sending)
            if clicked:
                self._api.project.set_com_object_sending(com_object.db_id, ga_id)
        self._object_group_value.render_menu_items(
            ga.address, ga.name, ga.datapoint_type or com_object.dpt.token
        )

    def _navigate_to_group_address(self, ga_id: int) -> None:
        # Select the clicked link's group address in the Group Addresses tree and bring it to front.
        self._api.project.request_group_address(ga_id)
        self._api.project.focus_group_addresses()

    def _all_group_addresses(self) -> list[tuple[int, str]]:
        # Include the name so the link picker shows it and can be filtered by name, not just address.
        return [
            (g.id, f"{g.address}  {g.name}" if g.name else g.address)
            for g in self._api.project.group_addresses
        ]

    def _link_com_object(self, com_object_db_id: int, group_address_id: int) -> None:
        # The first group address a com-object links to becomes its sending address (the
        # project's rule for every link).
        self._api.project.link_com_object_to_ga(com_object_db_id, group_address_id)

    def _link_dropped(
        self, com_objects: Sequence["ComObject"], ga_ids: Sequence[int]
    ) -> None:
        """Link group addresses let go over the Group Objects table: one with each of the group
        objects, or several with the one group object, as one undo step. Links that exist
        already are left out. One link is told as with the "+"; of several, those that are
        refused are named with the reason, and the others are made."""
        pairs: list[tuple[ComObject, int]] = []
        for co in com_objects:
            if co.db_id is None:
                continue
            linked = {
                link.group_address_id
                for link in self._api.project.get_links_for_com_object(co.db_id)
            }
            new = [ga_id for ga_id in ga_ids if ga_id not in linked]
            if len(com_objects) == len(ga_ids) == 1:
                for ga_id in new:
                    self._link_com_object(co.db_id, ga_id)
                return
            pairs += [(co, ga_id) for ga_id in new]
        link = (
            self.mass_link_group_addresses if len(ga_ids) == 1 else self._link_addresses
        )
        refused, errors = self._links_refused(link, pairs)
        if not refused:
            # An error without a refused link is about all of them: none was made.
            self._api.tell_refused("\n".join(errors))
            return
        told: list[tuple[str, str]] = []
        for index, why in refused:
            co, ga_id = pairs[index]
            if len(ga_ids) == 1:
                what = f"#{co.number} {com_object_display_name(co)}"
            else:
                ga = self._api.project.get_group_address(ga_id)
                what = f"{ga.address} {ga.name}".strip() if ga else str(ga_id)
            told.append((what, why))
        self._tell_not_linked(told)

    def _link_chosen(self, ga_id: int, chosen: Sequence[ChosenObject]) -> bool:
        """Link the group objects chosen in "Link Group Objects…" with the group address, as one
        undo step. Those that cannot be are named with the reason, and the others are linked.
        Whether it could be tried: not while another thread has the project."""
        project = self._api.project
        with project.reading() as held:
            if not held:
                self._api.tell_refused(S.GA_LINK_OBJECTS_BUSY)
                return False
            now = {
                ObjectKey(node, co.id, co.db_id): co
                for node in {each.key.node_id for each in chosen}
                if (device := project.find_device_by_node_id(node)) is not None
                for co in device.get_visible_com_objects()
                if co.db_id is not None
            }
            linked = {
                link.com_object_id for link in project.get_assignments_for_ga(ga_id)
            }
            there = [
                each
                for each in chosen
                if each.key in now and each.key.db_id not in linked
            ]
            refused, errors = self._links_refused(
                self.mass_link_group_addresses,
                [(now[each.key], ga_id) for each in there],
            )
        if errors and not refused:
            # About all of them: none was linked.
            self._api.tell_refused("\n".join(errors))
            return True
        gone = [
            (each, S.GA_LINK_OBJECTS_GONE) for each in chosen if each.key not in now
        ]
        self._tell_not_linked(
            [
                (f"{each.device}  {each.text}", why)
                for each, why in [*((there[i], why) for i, why in refused), *gone]
            ]
        )
        return True

    @staticmethod
    def _links_refused(
        link: LinkPairs, pairs: list[tuple[ComObject, int]]
    ) -> tuple[list[tuple[int, str]], list[str]]:
        """Make the links ``pairs`` with ``link``: the index of each one refused with the reason,
        and all errors."""
        refused: list[tuple[int, str]] = []
        if not pairs:
            return refused, []
        # A device being programmed refuses a link with an exception, so that its reason is
        # told with the others.
        token = raise_on_refusal.set(True)
        try:
            _, errors = link(pairs, lambda index, why: refused.append((index, why)))
        finally:
            raise_on_refusal.reset(token)
        return refused, errors

    def _tell_not_linked(self, refused: Sequence[tuple[str, str]]) -> None:
        """Name the links that were not made (what, and why), the first of a long list."""
        count = len(refused)
        if not count:
            return
        lines = [S.GA_DROP_NOT_LINKED(count).format(count=count)]
        lines += [f"{what}: {why}" for what, why in refused[:_REFUSED_OBJECTS_SHOWN]]
        if (more := count - _REFUSED_OBJECTS_SHOWN) > 0:
            lines.append(M.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        self._api.tell_refused("\n".join(lines))

    @contextlib.contextmanager
    def _pasting(self) -> Generator[bool]:
        """Holds the project for a paste; whether it can be done. While another thread has the
        project it cannot, which is told."""
        with self._api.project.reading() as held:
            if not held:
                self._api.tell_refused(WIDGET_S.PASTE_PROJECT_IN_USE)
            yield held

    def _paste_whole(self, paste: Callable[[], PasteNotes]) -> None:
        """Run ``paste``, which pastes copied group objects, as one undo step; none of them when
        the security tables of a device have no room for them, which is told. So are, in one
        message, the copied links left out as their group addresses are deleted and what
        ``paste`` returns."""
        project = self._api.project
        missing: list[MissingLinks] = []
        self._pasted_missing = missing
        try:
            with self._pasting() as possible:
                if not possible:
                    return
                with (
                    project.whole_copy(),
                    project.one_undo_step(
                        S.HISTORY_EV_PASTED_GROUP_OBJECTS, structural=False
                    ),
                ):
                    notes = paste()
        except SecurityTablesFull as exc:
            self._api.tell_refused(str(exc))
        else:
            self._tell_missing_links(missing, notes)
        finally:
            self._pasted_missing = None

    def _paste_com_object_links(
        self,
        target_db_id: int,
        links: list[tuple[int, bool]],
        replace: bool,
        addresses: dict[int, str] | None = None,
    ) -> bool:
        """Link the group object to the copied ``links``, in place of its own or (without
        ``replace``) beside them. ``addresses`` names those deleted since, which are told once
        for a whole paste. Returns whether the object has the links that are left."""
        missing: list[MissingLinks] = []
        with self._pasting() as possible:
            if not possible:
                return False
            done = self._api.project.paste_com_object_links(
                target_db_id, links, addresses or {}, replace=replace, missing=missing
            )
        if self._pasted_missing is not None:
            self._pasted_missing += missing
        else:
            self._tell_missing_links(missing)
        return done

    def _tell_missing_links(
        self, missing: Sequence[MissingLinks], notes: PasteNotes | None = None
    ) -> None:
        """Tell in one message which copied links were not pasted, as their group addresses were
        deleted, and what that means for the group objects; of a paste of copied group objects
        also which were left out for their size, and how many were pasted when not as many were
        copied as there are targets (nothing of it: no message)."""
        lines: list[str] = []
        if notes is not None and notes.copied != notes.targets:
            lines.append(
                WIDGET_S.PASTE_NUMBERS_DIFFER.format(
                    copied=notes.copied, targets=notes.targets, pasted=notes.pasted
                )
            )
        parts = [
            (WIDGET_S.PASTE_SIZES_DIFFER, notes.wrong_size if notes else ()),
            (
                WIDGET_S.PASTE_ADDRESSES_GONE,
                [text for entry in missing for text in entry.group_addresses],
            ),
            (
                WIDGET_S.PASTE_SENDS_ELSEWHERE,
                [f"{e.group_object}: {e.sends_on}" for e in missing if e.sends_on],
            ),
            (WIDGET_S.PASTE_LINKS_KEPT, [e.group_object for e in missing if e.kept]),
        ]
        for headline, items in parts:
            # The same group address missing at several objects once.
            items = list(dict.fromkeys(items))
            if not items:
                continue
            lines.append(headline(len(items)).format(count=len(items)))
            lines += items[:_MISSING_LINKS_SHOWN]
            if (more := len(items) - _MISSING_LINKS_SHOWN) > 0:
                lines.append(M.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        if lines:
            self._api.tell_refused("\n".join(lines))

    def _create_gas_or_tell(
        self,
        device: "Device",
        com_objects: list[Any],
        start_address: str,
        name_template: str,
    ) -> str | None:
        """:meth:`auto_create_gas` for the Group Objects tab, telling the user which objects were
        not linked and why. The text when nothing was created, else None."""
        style = self._api.project.group_address_style
        try:
            if start_address:
                parse_ga(start_address, style)
        except ValueError:
            text = start_address_allowed(WIDGET_S.GROUP_OBJECTS_BATCH_START, style)
            self._api.tell_refused(text)
            return text
        try:
            result = self.auto_create_gas(
                device, com_objects, start_address, name_template
            )
        except GroupAddressInUseError as error:
            return self._group_address_in_use(error)
        if not result.refused:
            return None
        count = len(result.refused)
        lines = [S.GA_CREATE_NOT_LINKED(count).format(count=count)]
        if result.linked:
            done = M.ML_LINK_GA_CO_DONE(result.linked).format(count=result.linked)
            lines.insert(0, done)
        lines += [
            f"#{co.number} {com_object_display_name(co)}: {reason}"
            for co, reason in result.refused[:_REFUSED_OBJECTS_SHOWN]
        ]
        if (more := count - _REFUSED_OBJECTS_SHOWN) > 0:
            lines.append(M.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        text = "\n".join(lines)
        self._api.tell_refused(text)
        return None if result.linked else text

    def _on_extended_copy(
        self,
        ids: list[int],
        options: ExtendedCopyOptions,
        accept_losses: bool,
        on_copied: OnCopied,
    ) -> None:
        """:meth:`tools_extended_copy` for the window, on a worker; ``on_copied`` gets the result
        on the UI thread (None: it failed), also with the group addresses the copies share with
        the source and the new IP addresses."""
        result: LinkResult | None = None

        def copy() -> None:
            nonlocal result
            before = self._node_ids()
            count, notes = self.tools_extended_copy(ids, options, accept_losses)
            shared = self.extended_copy_shared
            texts = [
                M.COPY_SHARED(shared) if shared else "",
                self._new_ip_text(before) if count else "",
            ]
            result = count, [*notes, *(text for text in texts if text)]

        self._edit_shortly(S.COPYING, copy, lambda: on_copied(result))

    def _on_extended_copy_preview(
        self, ids: list[int], options: ExtendedCopyOptions
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """:meth:`tools_extended_copy_preview` for the window, which shows it only as long as
        the project stays as it is."""
        project = self._api.project
        revision = project.revision
        preview, errors = self.tools_extended_copy_preview(ids, options)
        if preview is not None:
            preview["is_current"] = lambda: project.revision == revision
        return preview, errors

    def _help_text(self, device: "Device", context: str) -> str | None:
        """A help page from the ContextHelpFile baggage of the device's source .knxprod."""
        if device.app is None or (facts := device.app.available_facts()) is None:
            return None
        help_file = facts.context_help_file
        if not help_file:
            return None
        baggages = self._device_baggages(device)
        return baggages.help_text(help_file, context) if baggages else None

    def _icon(self, device: "Device", name: str) -> Icon | None:
        """An icon from the IconFile baggage of the device's source .knxprod."""
        if device.app is None or (facts := device.app.available_facts()) is None:
            return None
        icon_file = facts.icon_file
        if not icon_file:
            return None
        key = f"{device.app.id}|{name}"
        baggages = self._device_baggages(device) if not has_icon(key) else None
        return load_icon(key, baggages.icon(icon_file, name) if baggages else None)

    def _picture(self, device: "Device", ref_id: str) -> Picture | None:
        """A TypePicture image from the baggages of the device's source .knxprod."""
        if device.app is None:
            return None
        key = f"{device.app.id}|{ref_id}"
        baggages = self._device_baggages(device) if not has_picture(key) else None
        return load_picture(key, baggages.file(ref_id) if baggages else None)

    def _handle_button(self, device: "Device", button: "UiButton") -> None:
        self.operations.press_button(device, button)

    def _handle_individual_address_change(
        self, device: "Device", new_address: str
    ) -> None:
        old_address = device.individual_address
        if old_address == new_address:
            return
        # Persist first; only mirror onto the live object when the project accepted the address.
        # Otherwise a rejected value (e.g. a collision) would linger on the cached device and could
        # be programmed onto hardware.
        try:
            accepted = self._api.project.set_device_individual_address(
                device.node_id, old_address, new_address
            )
        except MediumError as error:
            self._medium_error(error)
            return
        if accepted:
            device.individual_address = new_address

    def _medium_error(self, error: MediumError) -> None:
        """Tell the user why the media of the topology do not allow a change."""
        self._api.tell_refused(self._rejected(error))

    def _rejected(self, error: MediumError) -> str:
        """Log that the media of the topology do not allow a change; the reason to tell."""
        reason = medium_error_text(error)
        self._api.log.warning(
            "rejected by the medium", plugin="project", error=str(error), told=reason
        )
        return reason

    def _report(self, reason: str | None) -> None:
        """Tell the user why an edit was refused (``reason``; None: it was not)."""
        self._api.tell_refused(reason)

    def _paste_dialog(self, dialog_id: str) -> PasteSpecialDialog:
        """The Paste Special dialog of the tree panel ``dialog_id``."""
        project = self._api.project
        return PasteSpecialDialog(
            dialog_id,
            group_style=lambda: project.group_address_style,
            group_ranges=project.get_group_range_tree,
            names=project.paste_names,
            on_paste=self._start_paste,
            notify=self._report,
            on_move=project.move_pasted,
            get_session=lambda: project.download_generation,
            exists=lambda kind, ids: project.paste_exists(kind, tuple(ids)),
        )

    def _start_paste(
        self,
        kind: PasteKind,
        ids: list[int],
        target: PasteTarget,
        options: PasteOptions,
    ) -> None:
        """Paste the copies the Paste Special dialog asked for on a worker, telling the reason
        when it cannot."""
        self._edit_shortly(
            S.PASTING, lambda: self._report(self._paste(kind, ids, target, options))
        )

    def _paste(
        self,
        kind: PasteKind,
        ids: list[int],
        target: PasteTarget,
        options: PasteOptions,
    ) -> str | None:
        """Paste the copies the Paste Special dialog asked for; the reason when it cannot."""
        lost: list[tuple[str, str]] = []
        before = self._node_ids()
        try:
            created = self._api.project.paste(
                kind,
                ids,
                target,
                options,
                on_lost=lambda device, what: lost.append((device, what)),
            )
        except PasteError as exc:
            return paste_error_text(exc)
        except SecurityTablesFull as exc:
            return str(exc)
        except KeyError:
            # What is copied, or the place it goes to.
            return M.ELEMENT_DELETED
        if not created:
            # Without any copy only a missing one is worth telling.
            missing = shortfall_text("product_data")
            lost = [(device, what) for device, what in lost if what == missing]
        self._report_copies(lost, before)
        return None

    def _handle_name_change(
        self, device: "Device", old_name: str, new_name: str
    ) -> None:
        try:
            self._api.project.set_device_name(device.node_id, old_name, new_name)
        except ValueError as exc:
            name_focus.name_refused()
            self._api.tell_refused(str(exc))

    def _handle_description_change(
        self, device: "Device", old_description: str, new_description: str
    ) -> None:
        try:
            self._api.project.set_device_description(
                device.node_id, old_description, new_description
            )
        except ValueError as exc:
            self._api.tell_refused(str(exc))

    def _handle_flag_change(
        self, device: "Device", co_id: str, flag_name: str, new_value: bool
    ) -> None:
        self._api.project.set_flag(device, co_id, flag_name, new_value)

    def _handle_com_object_datapoint_type(
        self, device: "Device", co_id: str, value: str | None
    ) -> None:
        self._api.project.set_com_object_datapoint_type(device, co_id, value)

    def _handle_com_object_priority(
        self, device: "Device", co_id: str, value: str | None
    ) -> None:
        try:
            self._api.project.set_com_object_priority(device, co_id, value)
        except ValueError as exc:
            self._api.tell_refused(str(exc))

    def _handle_flag_of_several(
        self, device: "Device", co_ids: Sequence[str], flag: str, value: bool
    ) -> None:
        self._tell_objects_changed(
            self._api.project.set_com_object_flags(device, co_ids, flag, value)
        )

    def _handle_priority_of_several(
        self, device: "Device", co_ids: Sequence[str], value: str | None
    ) -> None:
        self._tell_objects_changed(
            self._api.project.set_com_object_priorities(device, co_ids, value)
        )

    def _tell_objects_changed(self, result: ObjectsChanged) -> None:
        """Say why several group objects were not changed, or how many were left out."""
        self._api.tell_refused(result.refused)
        if result.locked and not result.refused and self._api.notify is not None:
            count = result.locked
            self._api.notify(S.FLAGS_LOCKED_SKIPPED(count).format(count=count))

    def _handle_remove_links(self, link_ids: Sequence[int]) -> None:
        self._api.tell_refused(
            self._api.project.remove_links(link_ids, name_refused=False)
        )

    def _handle_com_object_description(
        self, device: "Device", co_id: str, value: str | None
    ) -> None:
        self._api.project.set_com_object_description(device, co_id, value)

    def _program_device(self, device: "Device", request: ProgramRequest) -> None:
        """Program button: enqueue the device. Runs immediately if the bus is free, otherwise it is
        appended to the programming queue (dedupe per device) and drained one at a time."""
        from xknxeditor.download.scope import DownloadScope

        self._api.project.prepare_backbone_key()
        parts = self._api.project.download_parts(device.node_id, request.scope)
        scope = parts.scope
        target = DownloadTarget.capture(self._api.project, device)
        use_serial = request.use_serial_number or (
            scope is DownloadScope.FULL and self._api.connection.use_serial_number
        )
        info = self._api.project.get_device_info(device.node_id) if use_serial else None
        serial = serial_from_project(info.serial_number) if info else None
        read_serial = None
        if request.use_serial_number and serial is None:
            read_serial = "required"
        elif (use_serial and info is None) or (
            scope is DownloadScope.PARTIAL and self._api.connection.use_serial_number
        ):
            read_serial = "preferred"
        self._api.log.debug(
            "program: enqueue device",
            plugin="project",
            device=device.individual_address or device.name,
            scope=getattr(scope, "value", str(scope)),
        )
        self.operations.program_queue.enqueue(
            QueueItem(
                node_id=device.node_id,
                download_target=target,
                address=device.individual_address or "",
                name=device.name,
                scope=scope,
                medium_config=parts.medium_config,
                without_plugin=request.without_plugin,
                current_address=request.current_address,
                serial_number=serial,
                read_serial=read_serial,
            )
        )

    def _program_devices(self, node_ids: Sequence[int], scope: "DownloadScope") -> None:
        """Queue a download of each device, as Program Device does for one. What a device needs a
        question for first (e.g. the manufacturer's plugin) is refused when its turn comes, with
        the reason in the Operations panel."""
        for node_id in node_ids:
            device = self._api.project.find_device_by_node_id(node_id)
            if device is not None:
                self._program_device(device, ProgramRequest(scope))

    def _download_blocked(self) -> str | None:
        """Why no device can be programmed at the moment, None when it can."""
        connection = self._api.connection
        if connection.writes_blocked():
            return CONNECTION_M.REFUSED_WRITES_BLOCKED
        if not connection.can_reach_bus():
            return connection.no_connection_reason() or S.GA_NOT_CONNECTED
        return None

    def _ask_certificate(self, device: "Device", item: QueueItem) -> None:
        """Ask for the device's FDSK; once added, the same download is queued again. "Plain"
        deactivates its secure commissioning and downloads it in the clear."""

        def plain() -> None:
            self._deactivate_secure_commissioning(
                device, then=again, target=item.download_target
            )

        def again() -> None:
            self.operations.program_queue.enqueue(
                QueueItem(
                    node_id=item.node_id,
                    download_target=DownloadTarget.capture(self._api.project, device),
                    address=item.address,
                    name=item.name,
                    scope=item.scope,
                    medium_config=item.medium_config,
                    without_plugin=item.without_plugin,
                    current_address=item.current_address,
                    serial_number=item.serial_number,
                )
            )

        self._on_main(
            functools.partial(
                self._open_certificate_dialog,
                device,
                then=again,
                plain=plain,
                target=item.download_target,
            )
        )

    def _open_certificate_dialog(
        self,
        device: "Device",
        then: Callable[[], None] | None = None,
        plain: Callable[[], None] | None = None,
        on_dont_ask: Callable[[bool], None] | None = None,
        target: DownloadTarget | None = None,
    ) -> None:
        """The certificate dialog for ``device``, with the certificate the project holds for it."""
        # The certificate is only stored for this device of this project.
        target = target or DownloadTarget.capture(self._api.project, device)
        self._certificate_session = self._api.project.download_generation
        if target.generation != self._certificate_session:
            return  # asked for when a download failed, and another project opened meanwhile
        self._certificate_target = target
        self._certificate_device = device
        label = f"{device.individual_address or '-'} {device.display_name}".strip()
        serial, key_in_use = self._api.project.device_certificate_state(device)
        self._certificate_dialog.open(
            label,
            then,
            plain,
            on_dont_ask,
            state=CertificateState(serial, key_in_use),
        )

    def _ask_certificate_on_add(self, node_id: int) -> None:
        """A device was added with secure commissioning: ask for its certificate right away,
        unless the user chose not to be asked ("Later" postpones it to the download)."""
        from xknxeditor.app.settings import load_settings

        if not load_settings(_SECURITY_SETTINGS).get("ask_certificate_on_add", True):
            return
        device = self._api.project.find_device_by_node_id(node_id)
        if device is None:
            return
        self._open_certificate_dialog(device, on_dont_ask=self._dont_ask_certificate)

    @staticmethod
    def _dont_ask_certificate(dont_ask: bool) -> None:
        from xknxeditor.app.settings import load_settings, save_settings

        data = load_settings(_SECURITY_SETTINGS)
        data["ask_certificate_on_add"] = not dont_ask
        save_settings(_SECURITY_SETTINGS, data)

    def _add_project_certificate(self) -> None:
        """ "Add Device Certificate…" from the project's certificate list (no device chosen)."""
        self._certificate_device = self._certificate_target = None
        self._certificate_session = self._api.project.download_generation
        self._certificate_dialog.open(S.PROJECT_CERTIFICATES_TITLE)

    def _ask_certificate_for(self, device: "Device") -> None:
        """ "Add Device Certificate" / "Device Certificate" from the device settings."""
        self._open_certificate_dialog(device)

    def _change_ip_secure(
        self, device: "Device", field: str, value: object
    ) -> str | None:
        """An edit in the device's KNX IP Secure settings; the message to show when rejected."""
        from xknxeditor.proj import ProjectPasswordRequired

        project = self._api.project
        try:
            if field == "secure_tunnelling":
                if value:
                    project.set_ip_secure_settings(device, secure_tunnelling=True)
                else:
                    self._deactivate_secure_tunnelling(device)
            elif field == "interface_password" and isinstance(value, tuple):
                ref, password = cast("tuple[str, str]", value)
                project.set_ip_secure_settings(
                    device, interface_password=(ref, password)
                )
            elif field == "authentication_code" and isinstance(value, str):
                project.set_ip_secure_settings(device, authentication_code=value)
            elif field == "commissioning_password" and isinstance(value, str):
                project.set_ip_secure_settings(device, commissioning_password=value)
        except ProjectPasswordRequired:
            return M.SECURE_DOWNLOAD_PASSWORD_REQUIRED
        except ValueError:
            return S.IP_SECURE_PASSWORD_INVALID
        return None

    def _change_additional_address(
        self, device: "Device", index: int, field: str, value: str
    ) -> str | None:
        """An edit of the device's additional address ``index`` (``field`` ``"address"``,
        ``"name"`` or ``"description"``); the message to show when rejected."""
        project = self._api.project
        try:
            if field == "address":
                project.set_additional_address(device.node_id, index, value)
            elif field == "name":
                project.set_additional_address_name(device.node_id, index, value)
            elif field == "description":
                project.set_additional_address_description(device.node_id, index, value)
        except AdditionalAddressError as exc:
            return additional_address_error_text(exc)
        return None

    def _change_tunnel_group_addresses(
        self, node_id: int, ref_id: str, add: Collection[int], remove: Collection[int]
    ) -> str | None:
        """Assign group addresses to a tunnel of the device and take others from it, in one undo
        step; the message to show where it was changed when refused."""
        token = raise_on_refusal.set(True)
        try:
            self._api.project.change_bus_interface_group_addresses(
                node_id, ref_id, add=add, remove=remove
            )
        except ValueError as exc:
            return str(exc)
        finally:
            raise_on_refusal.reset(token)
        return None

    def _assign_additional_addresses(self, device: "Device") -> str | None:
        """Assign the device's missing additional addresses; the message when the line has too
        few free."""
        try:
            self._api.project.assign_additional_addresses(device)
        except AdditionalAddressError as exc:
            return additional_address_error_text(exc)
        return None

    def _change_secure_commissioning(self, device: "Device", activated: bool) -> None:
        """The device setting "Secure Commissioning"; activating needs a project password."""
        from xknxeditor.proj import ProjectPasswordRequired

        if not activated:
            self._deactivate_secure_commissioning(device)
            return
        try:
            self._api.project.set_secure_commissioning(device, True)
        except ProjectPasswordRequired:
            reason = M.SECURE_DOWNLOAD_PASSWORD_REQUIRED
            self._api.log.error(reason, plugin="project", told=reason)
            self._api.tell_refused(reason)

    def _deactivate_secure_commissioning(
        self,
        device: "Device",
        then: Callable[[], None] | None = None,
        target: DownloadTarget | None = None,
    ) -> None:
        """Deactivate the device's secure commissioning, after confirming what it changes when its
        group addresses are affected; ``then`` runs once it is done."""
        impact = self._api.project.secure_commissioning_impact(device)
        asked_for = target or DownloadTarget.capture(self._api.project, device)

        def deactivate() -> None:
            if not asked_for.matches(self._api.project):
                self._api.log.error(
                    M.DEVICE_CHANGED, plugin="project", told=M.DEVICE_CHANGED
                )
                self._api.tell_refused(M.DEVICE_CHANGED)
                return
            done = self._api.project.set_secure_commissioning(device, False)
            if done and then is not None:
                then()

        if impact is None or not (
            impact.unsecured or impact.removed_from or impact.removed_assignments
        ):
            deactivate()
            return

        def names(ids: list[int]) -> list[str]:
            return [name for ga_id in ids if (name := self._address_label(ga_id))]

        label = f"{device.individual_address or '-'} {device.display_name}".strip()
        self._secure_commissioning_dialog.open(
            label,
            names(impact.unsecured),
            names(impact.removed_from),
            deactivate,
            self._assignment_labels(device, impact.removed_assignments),
        )

    def _deactivate_secure_tunnelling(self, device: "Device") -> None:
        """Take the security from the device's tunnels, after confirming which group addresses
        they lose with it, if any."""
        project = self._api.project
        lost = project.secure_tunnelling_impact(device)
        asked_for = DownloadTarget.capture(project, device)

        def deactivate() -> None:
            if not asked_for.matches(project):
                self._api.log.error(
                    M.DEVICE_CHANGED, plugin="project", told=M.DEVICE_CHANGED
                )
                self._api.tell_refused(M.DEVICE_CHANGED)
                return
            project.set_ip_secure_settings(device, secure_tunnelling=False)

        if not lost:
            project.set_ip_secure_settings(device, secure_tunnelling=False)
            return
        label = f"{device.individual_address or '-'} {device.display_name}".strip()
        self._secure_commissioning_dialog.open(
            label,
            [],
            [],
            deactivate,
            self._assignment_labels(device, lost),
            tunnelling=True,
        )

    def _address_label(self, ga_id: int) -> str:
        """A group address with its name; "" for one the project lacks."""
        ga = self._api.project.get_group_address(ga_id)
        return "" if ga is None else f"{ga.address} {ga.name}".strip()

    def _assignment_labels(
        self, device: "Device", assignments: list[tuple[str, int]]
    ) -> list[str]:
        """Group addresses assigned to tunnels, each with the address of its tunnel."""
        if not assignments:
            return []
        tunnels = {
            interface.ref_id: interface.address
            for interface in self._api.project.bus_interfaces(device.node_id)
        }
        return [
            f"{tunnels.get(ref_id) or '-'}: {self._address_label(ga_id)}"
            for ref_id, ga_id in assignments
        ]

    def _remove_certificate(self, serial: bytes) -> bool:
        """Remove the certificate the dialog shows, only from the project it was opened for."""
        project = self._api.project
        if self._certificate_session != project.download_generation:
            self._api.tell_refused(S.PROJECT_CHANGED_MEANWHILE)
            return False
        return project.remove_device_certificate(serial)

    def _add_certificate(self, code: str) -> str | None:
        """Store the entered FDSK for the device it was asked for; an error message otherwise.
        A device without a serial number takes the one of the certificate."""
        from xknxeditor.proj import ProjectPasswordRequired
        from xknxeditor.proj.core.fdsk import InvalidFdskError, parse_fdsk

        if self._certificate_session != self._api.project.download_generation:
            return S.PROJECT_CHANGED_MEANWHILE
        device = self._certificate_device
        try:
            fdsk = parse_fdsk(code)
        except InvalidFdskError:
            return S.DEVICE_CERTIFICATE_INVALID
        if device is None:
            # Added from the project's list: the certificate names its device by serial number.
            try:
                self._api.project.add_device_certificate(code)
            except ProjectPasswordRequired:
                return M.SECURE_DOWNLOAD_PASSWORD_REQUIRED
            except ValueError as exc:
                return str(exc)
            return None
        if (
            self._certificate_target is not None
            and not self._certificate_target.matches(self._api.project)
        ):
            return M.DEVICE_CHANGED
        if reason := self._api.project.programming_conflict(device.node_id):
            return reason
        serial = self.operations.project_serial(device.node_id)
        if serial is not None and serial != fdsk.serial_number:
            return S.DEVICE_CERTIFICATE_OTHER_DEVICE.format(
                serial=serial_text(fdsk.serial_number) or ""
            )
        # A serial number is that of one device: the code is from another label.
        if serial is None and (owner := self._serial_owner(device, fdsk.serial_number)):
            return M.SERIAL_NUMBER_ALREADY_USED.format(device=owner)
        try:
            with self._api.project.one_undo_step(
                M.HISTORY_EV_SET_CERTIFICATES, structural=False
            ):
                self._api.project.add_device_certificate(code)
                if serial is None:
                    self.operations.set_serial_number(device, fdsk.serial_number)
        except ProjectPasswordRequired:
            return M.SECURE_DOWNLOAD_PASSWORD_REQUIRED
        except ValueError as exc:
            return str(exc)
        self._certificate_device = None
        return None

    def _unloaded_address(self, device: "Device") -> str:
        from xknxeditor.app.programming import unloaded_individual_address

        return unloaded_individual_address(device, self._api.connection.master)

    def _serial_owner(self, device: "Device", serial: bytes) -> str | None:
        """Another project device that already has ``serial``, as ``address name``."""
        return self.operations.serial_owner(device.node_id, serial)

    def _request_device_info(self, node_id: int, group_communication: bool) -> None:
        """Queue a device info readout; its result shows in the Operations panel."""
        target = self._read_device_target
        if target is None or not target.matches(self._api.project):
            self._api.tell_refused(M.DEVICE_CHANGED)
            return
        self.operations.queue_device_info(node_id, group_communication)

    def _on_main(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the UI thread (directly without one)."""
        if self._api.main_thread is not None:
            self._api.main_thread.submit(fn)
        else:
            fn()

    def take_operations_focus(self) -> bool:
        """Whether an operation was queued, or a bus operation without a queue entry started (a
        restart, a scan …), since the last call; selects the Active tab if so."""
        queued = self.operations.program_queue.take_focus_request()
        operation = self.operations.unqueued_bus_operation()
        started = operation is not None and operation != self._shown_bus_operation
        self._shown_bus_operation = operation
        if not (queued or started):
            return False
        self._program_queue_panel.select_active()
        return True

    @property
    def program_queue(self) -> ProgramQueue:
        """The operations the Operations panel lists: running, waiting and ended ones."""
        return self.operations.program_queue

    def _eval_device(self, device: "Device", scope: "DownloadScope") -> None:
        label = device_label(device)
        # The test reads the live device, so it needs a bus connection; without one (and none
        # to open for it) there is nothing to compare against.
        if not self._api.connection.can_reach_bus():
            self._preflight_result.submit_error(
                label,
                scope_label(scope),
                self._api.connection.no_connection_reason()
                or S.PREFLIGHT_NO_CONNECTION.format(menu=CONNECTION_S.MENU_GATEWAY),
            )
            return
        # The test compares the device with what the project would program: an edit the device
        # does not hold yet would show as a difference. Asked again when the test starts.
        if refusal := self._api.project.test_programming_refusal(device.node_id):
            self._preflight_result.submit_error(label, scope_label(scope), refusal)
            return
        # Like a programming it waits in the operations queue while the bus is busy.
        parts = self._api.project.download_parts(device.node_id, scope)
        self.operations.program_queue.enqueue(
            QueueItem(
                node_id=device.node_id,
                address=device.individual_address or "",
                name=device.name,
                scope=parts.scope,
                medium_config=parts.medium_config,
                download_target=DownloadTarget.capture(self._api.project, device),
                test=True,
                on_ended=functools.partial(self._on_test_ended, label),
            )
        )

    def _on_test_ended(self, label: str, item: QueueItem) -> None:
        """A test canceled, or refused before it started, has no result: the window must not go
        on showing an earlier one as if it were this one's."""
        if item.canceled_by_user or item.state is OperationState.CANCELED:
            self._preflight_result.submit_canceled(label, scope_label(item.scope))
        elif item.state is OperationState.FAILED and item.test_view is None:
            self._preflight_result.submit_error(
                label, scope_label(item.scope), item.message or M.OPERATION_FAILED
            )

    def _on_eval_done(
        self,
        label: str,
        scope_name: str,
        runtime: set[int],
        driven: Mapping[int, int],
        future: "Future[Any]",
        powertool: bool = False,
        changed: Callable[[], bool] | None = None,
        project: "TestedProject | None" = None,
    ) -> None:
        """Runs on the async loop thread; only hands the result to the (thread-safe) window."""
        if future.cancelled():
            return
        exc = future.exception()
        if exc is not None:
            # As the operations list words it.
            text = (
                self.operations.program_error_text(exc)
                or str(exc)
                or type(exc).__name__
            )
            self._preflight_result.submit_error(label, scope_name, text)
            return
        self._preflight_result.submit_result(
            label,
            scope_name,
            future.result(),
            runtime,
            driven,
            powertool,
            changed,
            project,
        )

    def _get_history_entries(self):
        return self._api.project.history()

    def _handle_jump_to(self, event_id: int) -> None:
        if self.restore_step is not None:
            self.restore_step(event_id)
        else:
            self._api.project.jump_to(event_id)

    def _render_configure(self) -> None:
        # Focusing this tab when another view selected a device is handled centrally in
        # KnxGuiApp.render_overlays (a background dock tab does not render, so it must be focused
        # from a per-frame global callback, not from here).
        self._sync_selected_device_from_editor()
        self._configure_panel.render()

    def _render_device(self) -> None:
        target = self._details_target()
        session = self._api.project.download_generation
        # In another project the ids are those of other elements: what was typed is dropped.
        shown = self._details_shown if self._details_session == session else None
        self._details_session = session
        # A field of the details stores its edit when it loses the focus, which it learns a
        # frame later. When that happens by selecting another element, the details shown so far
        # stay for that frame, so the edit goes to their element, not the one selected now. When
        # it was selected without a click (MCP, a link in another window), the field still has the
        # focus and is left here.
        if (
            shown is not None
            and shown != target
            and (edit_being_stored() or leave_text_field())
            and self._render_details(shown)
        ):
            return
        self._details_shown = target
        self._render_details(target)

    def _details_target(self) -> tuple[str, object]:
        """Whose details the Device tab shows: a space, an element (kind and id) or the
        device."""
        space_id = self._api.project.selected_space_id
        if space_id is not None and self.selected_space() is not None:
            return ("space", space_id)
        selected = self._api.project.selected_element
        if selected is not None and self.selected_element() is not None:
            return ("element", selected)
        return ("device", None)

    def _render_details(self, target: tuple[str, object]) -> bool:
        """The details of ``target`` (see :meth:`_details_target`); False (and nothing drawn)
        when it is gone."""
        kind, key = target
        if kind == "space":
            space = self._api.project.find_space(cast(int, key))
            if space is None:
                return False
            self._space_details.render(space)
            return True
        if kind == "element":
            element_kind, element_id = cast(tuple[str, int], key)
            if (
                element_kind == "group_address"
                and self._group_addresses_panel.render_several(element_id)
            ):
                return True
            element = self._api.project.element_details(element_kind, element_id)
            if element is None:
                return False
            self._element_details.render(element)
            if (
                self.group_address_extras is not None
                and element.kind == "group_address"
            ):
                ga = self._api.project.get_group_address(element.element_id)
                if ga is not None:
                    self.group_address_extras(ga.raw)
            return True
        self._sync_selected_device_from_editor()
        self._configure_panel.render_device()
        return True

    def _render_manufacturer(self) -> None:
        self._sync_selected_device_from_editor()
        self._configure_panel.render_manufacturer()

    def _sync_selected_device_from_editor(self) -> None:
        if not self._get_selected_node_ids:
            return
        selected_ids = self._get_selected_node_ids()
        if len(selected_ids) != 1:
            return
        node_id = selected_ids[0]
        if (
            self._api.project.selected_device
            and self._api.project.selected_device.node_id == node_id
        ):
            return
        device = self._api.project.find_device_by_node_id(node_id)
        if device:
            self._api.project.selected_device = device

    @property
    def panels(self) -> list[PanelDefinition]:
        return self._panels

    @property
    def show_context_help(self) -> bool:
        return self._configure_panel.show_help

    @show_context_help.setter
    def show_context_help(self, shown: bool) -> None:
        self._configure_panel.show_help = shown

    def _report_problem(self, item: QueueItem) -> None:
        self._problem_report_dialog.open(self.operations.problem_report(item))

    def _open_bug_report(self, url: str) -> None:
        error = "no browser"
        try:
            if open_url(url):
                return
        except Exception as e:
            error = str(e)
        self._api.log.error(
            "could not open the bug report form",
            plugin="project",
            url=url,
            error=error,
            told=S.BUG_REPORT_NOT_OPENED,
        )
        self._api.tell_refused(S.BUG_REPORT_NOT_OPENED)

    def reset_layout(self) -> None:
        """Sizes the user dragged in the panels back to their defaults (Restore Default Layout)."""
        self._configure_panel.reset_help_height()

    def import_group_addresses(self) -> None:
        """Ask for a group address file and import it into the open project."""
        self._group_address_import.start()

    @property
    def group_address_import(self) -> GroupAddressImportDialog:
        """The dialog that tells what a group address file gave."""
        return self._group_address_import

    def render_overlays(self) -> None:
        self._end_gira_dali_frame()
        self._comment_panel.tick()
        self._project_info_panel.tick()
        self._mdt_dca_panel.tick(self._api.project)
        if self._overlay_session.switched():
            self._object_group_value.cancel()
            self._update_loss_dialog.cancel()
            self._update_results_dialog.cancel()
            self._parameter_reset_dialog.cancel()
            self._read_device_dialog.cancel()
            self._certificate_dialog.cancel()
            self._secure_commissioning_dialog.cancel()
        self._group_address_import.render()
        self._read_device_dialog.render()
        self._problem_report_dialog.render()
        self._update_loss_dialog.render()
        self._update_results_dialog.render()
        self._parameter_reset_dialog.render()
        self._certificate_dialog.render()
        self._secure_commissioning_dialog.render()
        self._object_group_value.render()
        render_button_progress(self.operations.button_runner)
        self._memory_preview.render()
        self._preflight_result.render()

    def on_load(self) -> None:
        pass

    def on_unload(self) -> None:
        self._end_gira_dali_frame()
