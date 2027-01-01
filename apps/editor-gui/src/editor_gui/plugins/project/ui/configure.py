import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import structlog
from imgui_bundle import imgui
from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import IndividualAddress

from editor_gui import web
from editor_gui.imgui_context import current_context
from editor_gui.os_open import open_url
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import name_focus
from editor_gui.plugins.project.ui.programming_led import (
    ProgrammingLedActions,
    programming_led_button,
    programming_led_state,
)
from editor_gui.plugins.project.ui.refused_edit import refused
from editor_gui.plugins.project.ui.status_field import status_combo
from editor_gui.plugins.project.ui.tunnel_group_addresses import (
    ChangeGroupAddresses,
    CouplerRoutingPreview,
    SuggestGroupAddresses,
    TunnelGroupAddresses,
)
from editor_gui.widgets.combo import end_combo
from editor_gui.widgets.dpi import label_column_width, px, px_vec2
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.finished_edit import finished_edit
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.fonts import heading, italic
from editor_gui.widgets.icon_button import ICON_COPY, copy_button, icon_button_width
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.spinner import loading
from editor_gui.widgets.tables import begin_data_table, data_table_headers
from editor_gui.widgets.tree import collapsing_header, tree_node
from xknxeditor.app import doc_links
from xknxeditor.app.device import ComObject, Device, device_label
from xknxeditor.app.device_info import (
    application_program_label,
    application_version_text,
    device_app_version,
    parse_serial_text,
    serial_from_project,
    serial_text,
)
from xknxeditor.app.device_plugins import (
    PluginConfirmation,
    device_plugins,
    download_needs_plugin_confirmation,
    parameters_in_plugin,
    plugin_confirmation,
)
from xknxeditor.app.hardware_text import bus_current_text, rail_text
from xknxeditor.app.local_time import stamp_text
from xknxeditor.app.native_pages import native_pages
from xknxeditor.app.plugins.health.type_sizes import datapoint_type_size
from xknxeditor.app.plugins.project.abb_ibus.strings import S as IBUS
from xknxeditor.app.plugins.project.beg_dali.strings import S as BEG_DALI
from xknxeditor.app.plugins.project.carel.strings import S as CAREL
from xknxeditor.app.plugins.project.griesser.strings import S as GRIESSER
from xknxeditor.app.plugins.project.griesser_jax.strings import S as GRIESSER_JAX
from xknxeditor.app.plugins.project.manufacturer_tool import (
    Coverage,
    ManufacturerTool,
    ToolTab,
    manufacturer_tool,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.operation_text import reset_presets
from xknxeditor.app.plugins.project.service_mixins.beg_dali import is_beg_dali
from xknxeditor.app.plugins.project.service_mixins.carel import is_carel
from xknxeditor.app.plugins.project.service_mixins.griesser import is_griesser
from xknxeditor.app.plugins.project.service_mixins.griesser_jax import (
    is_griesser_jax,
)
from xknxeditor.app.plugins.project.smarttouch import is_smarttouch
from xknxeditor.app.programming_abb_ibus import ibus_device
from xknxeditor.dali.gira_model import line_count as gira_dali_line_count
from xknxeditor.dali.profiles import (
    is_dali_dca_app,
    siemens_dali2_line_count,
)
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod.parser_v2.ui import UiNode
from xknxeditor.proj.core.ip_settings import (
    ASSIGN_AUTO,
    ASSIGN_FIXED,
    NO_ADDRESS,
    NONE_ADDRESS,
    known_address,
)
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.application_update import ApplicationChangeLoss
    from xknxeditor.app.plugins.project.service import (
        BusInterfaceInfo,
        IpSecureSettings,
        IpSettings,
    )
    from xknxeditor.catalog import ProductSummary, ProgramSummary
    from xknxeditor.proj.core.addressing import GroupAddressStyle
    from xknxeditor.proj.core.service import AdditionalAddressInfo, DeviceInfo
from editor_gui.theme import status_color
from editor_gui.widgets import (
    ButtonActions,
    GroupObjectsTable,
    count_parameters,
    differing_param_refs,
    render_ui_tree,
    stacked_layout,
    take_selected_help,
)
from editor_gui.widgets.backgrounds import (
    child_background,
    pane_line,
    side_background,
)
from editor_gui.widgets.checkbox import checkbox, radio_button
from editor_gui.widgets.combo import begin_combo, combo, combo_entry
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    close_dialogs_here,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.group_objects_widgets import (
    AddressUsers,
    CheckedEdits,
    GroupAddressCatalog,
    GroupLinkResolver,
    PasteLinks,
    PasteWhole,
    ProductFlags,
    RowDrop,
    paste_untold,
)
from editor_gui.widgets.icons import Icon, Picture
from editor_gui.widgets.markdown import render_markdown
from editor_gui.widgets.module_table import (
    ModuleTable,
    build_module_tables,
    render_module_tables,
)
from editor_gui.widgets.object_jump import ObjectJump
from editor_gui.widgets.parameter_jump import ParameterJump
from editor_gui.widgets.project_session import (
    GetSession,
    SessionWatch,
    drop_active_edit,
    one_session,
)
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.text_selection import TextSelection
from xknxeditor.app.plugin_blob_readers.siemens_dali.layout import (
    line_count as siemens_classic_line_count,
)
from xknxeditor.app.plugin_params import mapping_for_device
from xknxeditor.app.plugin_providers import PluginCapabilities, provider_for
from xknxeditor.app.settings import load_settings, number, save_settings

_log = structlog.get_logger("configure")


def _tool_tab_label(tab: ToolTab) -> str:
    match tab:
        case ToolTab.PLUGIN_CONFIG:
            return S.EDITOR_TAB_PLUGIN_PARAMS
        case ToolTab.DALI:
            return M.EDITOR_TAB_DALI
        case ToolTab.GIRA_DALI:
            return M.EDITOR_TAB_GIRA_DALI
        case ToolTab.SIEMENS_DALI:
            return M.EDITOR_TAB_SIEMENS_DALI
        case ToolTab.CAREL:
            return CAREL.TAB
        case ToolTab.GRIESSER:
            return GRIESSER.TAB
        case ToolTab.GRIESSER_JAX:
            return GRIESSER_JAX.TAB
        case ToolTab.BEG_DALI:
            return BEG_DALI.TAB


def _own_note(tab: ToolTab | None) -> str | None:
    """The note of a tab whose manufacturer's tool is no plug-in of the product data."""
    match tab:
        case ToolTab.GRIESSER_JAX:
            return GRIESSER_JAX.NOTE
        case ToolTab.BEG_DALI:
            return BEG_DALI.NOTE
        case _:
            return None


def _move_cursor_up(distance: float) -> None:
    pos = imgui.get_cursor_screen_pos()
    imgui.set_cursor_screen_pos(imgui.ImVec2(pos.x, pos.y - distance))


# Height of the line above the help that resizes it when dragged, and the thickness of the line.
_HELP_SPLITTER = 7.0
# Its height while the app is used with a finger (the browser UI on a touch screen).
_HELP_SPLITTER_TOUCH = 16.0
_HELP_LINE = 3.0
# The help's height (at 100 % scaling) until the user drags it, and the app setting that keeps
# the dragged one.
_HELP_HEIGHT = 166.0
# More than any window has room for: a broken setting is kept within it.
_HELP_HEIGHT_MAX = 10_000.0
_HELP_HEIGHT_SETTING = "help_height"
# The same where the editor puts its pages above the parameters (a phone): there it is apart.
_HELP_HEIGHT_NARROW = 100.0
_HELP_HEIGHT_NARROW_SETTING = "help_height_narrow"
# Room at 100 % scaling between the help's edges and its text.
_HELP_PADDING = (17.0, 13.0)
# Product ids of OpenKNX devices (manufacturer KNX Association, 0x00FA).
_OPENKNX_PRODUCT_PREFIX = "M-00FA_"


def overwrite_current_address(
    text: str, address: str | None
) -> tuple[str | None, str | None]:
    """The normalised current address entered for an overwrite, or why it cannot be used."""
    text = text.strip()
    try:
        current = IndividualAddress(text)
    except CouldNotParseAddress:
        return None, M.OVERWRITE_ADDRESS_INVALID
    if text.count(".") != 2:
        return None, M.OVERWRITE_ADDRESS_INVALID
    if address and str(current) == address:
        return None, S.OVERWRITE_ADDRESS_SAME.format(address=address)
    return str(current), None


_SCOPE_ORDER = [
    DownloadScope.FULL,
    DownloadScope.PARTIAL,
    DownloadScope.PARAMETERS,
    DownloadScope.GROUP_COMMUNICATION,
    DownloadScope.APPLICATION,
    DownloadScope.INDIVIDUAL_ADDRESS,
    DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS,
    DownloadScope.UNLOAD,
    DownloadScope.UNLOAD_ALL,
]


def _scope_labels() -> list[str]:
    """Labels of ``_SCOPE_ORDER``."""
    return [
        M.SCOPE_FULL,
        M.SCOPE_PARTIAL,
        M.SCOPE_PARAMETERS,
        M.SCOPE_GROUP_COMMUNICATION,
        M.SCOPE_APPLICATION,
        M.SCOPE_INDIVIDUAL_ADDRESS,
        M.SCOPE_OVERWRITE_INDIVIDUAL_ADDRESS,
        M.SCOPE_UNLOAD,
        M.SCOPE_UNLOAD_ALL,
    ]


def _help_splitter_height() -> float:
    """Height of the line above the help that resizes it: larger for a finger."""
    return px(_HELP_SPLITTER_TOUCH if web.touch_used() else _HELP_SPLITTER)


def _same_line_if_fits(label: str) -> None:
    """Put the next button beside the previous item if it fits, else below it."""
    same_line_if_fits(button_width(label))


def change_loss_lines(loss: "ApplicationChangeLoss") -> list[str]:
    """What a change of the application program removes, one line each."""
    return [
        line
        for lost, line in (
            (loss.parameters, S.EDITOR_TAB_PARAMETERS.format(count=loss.parameters)),
            (loss.links, f"{S.GROUP_ADDRESS_LINKS} ({loss.links})"),
            (
                loss.group_objects,
                S.CHANGE_APP_LOSS_OBJECTS.format(count=loss.group_objects),
            ),
            (loss.channels, S.CHANGE_APP_LOSS_CHANNELS.format(count=loss.channels)),
            (loss.plugin_config, S.EDITOR_TAB_PLUGIN_PARAMS),
        )
        if lost
    ]


def _no_application_tooltip(device: Device) -> None:
    """Why the last (disabled) programming button does nothing for this device."""
    if not device.has_application and imgui.is_item_hovered(
        imgui.HoveredFlags_.allow_when_disabled
    ):
        imgui.set_tooltip(S.CONFIGURE_NO_APPLICATION)


def _same_line_if_fits_checkbox(label: str) -> None:
    """Put the next checkbox beside the previous item if it fits, else below it."""
    style = imgui.get_style()
    width = (
        imgui.get_text_line_height()
        + style.frame_padding.y / 2
        + style.item_inner_spacing.x
        + imgui.calc_text_size(label).x
    )
    same_line_if_fits(width, style.item_spacing.x * 2)


def edit_being_stored() -> bool:
    """Whether a field that was edited lost the focus and reports it (to store the edit) in this
    frame or the next."""
    data = current_context().deactivated_item_data
    return (
        data.id_ != 0
        and data.has_been_edited_before
        and data.elapse_frame >= imgui.get_frame_count()
    )


# A tab of an integration for a device: its label, a key no other tab has, and what it shows.
type DeviceTab = tuple[str, str, Callable[[Device], None]]


@dataclass(frozen=True, slots=True)
class _EditTargets:
    """What a parameter edit changes: the devices edited together (none: the shown one), or with
    the shown device all identical ones or its other channels."""

    selected: tuple[int, ...]
    identical: bool
    channels: bool


def leave_text_field() -> bool:
    """End the typing in a text field of the window being drawn, as clicking elsewhere does: the
    field reports its edit when it is drawn next, also in this frame. Whether there was one."""
    context = current_context()
    window = context.active_id_window
    # The bindings type both as non-optional, but they are None without an active text field.
    if (
        context.active_id == 0
        or window is None  # pyright: ignore[reportUnnecessaryComparison]
        or window.root_window.id_ != imgui.internal.get_current_window().root_window.id_
        or imgui.internal.get_input_text_state(context.active_id) is None  # pyright: ignore[reportUnnecessaryComparison]
    ):
        return False
    imgui.internal.clear_active_id()
    return True


# The dialog of a Program press keeps its identity while its title follows the case.
_PROGRAM_DIALOG_ID = "###program_device"
# The memory preview's button: FontAwesome 4 "eye" (the icon font the app loads).
MEMORY_PREVIEW_BUTTON = "###preview_memory"


@dataclass(frozen=True, slots=True)
class ProgramRequest:
    """A Program press: the scope and the choices made in its dialog, if one was needed."""

    scope: DownloadScope
    without_plugin: bool = False
    current_address: str | None = None
    use_serial_number: bool = False
    # The answer when another device of the project has the serial number too: whether to use it
    # all the same. None: not asked.
    shared_serial_number: bool | None = None


def direct_program_request(
    scope: DownloadScope,
    *,
    plugin_required: bool,
    use_serial_number: bool,
    serial_owner: str | None,
) -> ProgramRequest | None:
    """The request a Program press starts right away, or ``None`` when its dialog has to ask
    first: an unload, which leaves the device without a working application, the current
    address to overwrite, the missing download plugin, or a serial number another device of
    the project has already (``serial_owner``). ``use_serial_number`` is the connection's
    setting, for a device whose serial number is known."""
    if scope in (
        DownloadScope.UNLOAD,
        DownloadScope.UNLOAD_ALL,
        DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS,
    ):
        return None
    if plugin_required and not scope.individual_address_only:
        return None
    if use_serial_number and serial_owner is not None:
        return None
    # A full download uses it by itself.
    return ProgramRequest(
        scope=scope,
        use_serial_number=use_serial_number and scope.individual_address_only,
    )


def _timestamp_field(stamp: str | None) -> None:
    imgui.align_text_to_frame_padding()
    imgui.text_unformatted(stamp_text(stamp))


# The ids of the two tabs whose content is known, or follows, while a device loads.
_PARAMETERS_TAB = "###editor_tab_params"
_GROUP_OBJECTS_TAB = "###editor_tab_gos"
# The notice that a device loads is shown after this time (seconds).
_LOADING_NOTICE_AFTER = 0.15


def _render_loading_application() -> None:
    """Shown while the device's application loads in the background."""
    imgui.spacing()
    loading("##application-loading", S.CONFIGURE_LOADING_APPLICATION)


class ConfigurePanel:
    def __init__(
        self,
        get_devices: Callable[[], list[Device]],
        get_selected_device: Callable[[], Device | None],
        set_selected_device: Callable[[Device], None],
        on_param_change: Callable[[Device, str, str], None],
        on_individual_address_change: Callable[[Device, str], None],
        on_name_change: Callable[[Device, str, str], None],
        on_description_change: Callable[[Device, str, str], None],
        set_flag: Callable[[Device, str, str, bool], None],
        get_links_for_com_object: GroupLinkResolver,
        get_all_group_addresses: GroupAddressCatalog,
        on_link_com_object: Callable[[int, int], None],
        on_unlink_com_object: Callable[[int], None],
        on_auto_create_gas: Callable[[Device, list[ComObject], str, str], str | None],
        get_device_info: "Callable[[int], DeviceInfo | None]",
        on_program_device: Callable[[Device, ProgramRequest], None] | None = None,
        on_eval_device: Callable[[Device, DownloadScope], None] | None = None,
        open_memory_preview: Callable[[Device], None] | None = None,
        on_param_change_all: Callable[[Device, str, str], None] | None = None,
        notify: Callable[[str], None] | None = None,
        warn: Callable[[str], None] | None = None,
        set_dpt: Callable[[Device, str, str | None], None] | None = None,
        set_priority: Callable[[Device, str, str | None], None] | None = None,
        set_description: Callable[[Device, str, str | None], None] | None = None,
        on_update_applications: Callable[[list[int]], None] | None = None,
        on_show_update_results: Callable[[], None] | None = None,
        has_update_results: Callable[[], bool] = lambda: False,
        get_devices_with_update: Callable[[Collection[int]], list[int]] | None = None,
        get_devices_of_same_version: Callable[[Device], list[int]] | None = None,
        get_update_version: Callable[[Device], int | None] | None = None,
        get_change_targets: "Callable[[Device], list[ProgramSummary]] | None" = None,
        on_change_application: "Callable[[Device, ProgramSummary], None] | None" = None,
        get_change_loss: "Callable[[Device], ApplicationChangeLoss] | None" = None,
        on_read_device_info: Callable[[Device], None] | None = None,
        on_restart_device: Callable[[Device], None] | None = None,
        on_master_reset_device: Callable[[Device, int], None] | None = None,
        programming_led: ProgrammingLedActions | None = None,
        suggest_ga: Callable[[Device, ComObject], tuple[str, str]] | None = None,
        get_name_template: Callable[[], str] | None = None,
        set_name_template: Callable[[str], None] | None = None,
        get_latest_value: Callable[[str, str | None], tuple[str, str, float] | None]
        | None = None,
        on_create_and_link: Callable[[Device, ComObject, str, str], str | None]
        | None = None,
        group_style: "Callable[[], GroupAddressStyle] | None" = None,
        next_free_sub: Callable[[int, int], int] | None = None,
        get_ga_range_tree: Callable[[], list[Any]] | None = None,
        dpt_names: Callable[[], Mapping[str, str]] = dict,
        object_drop: RowDrop | None = None,
        get_keep_link_window: Callable[[], bool] = lambda: False,
        set_keep_link_window: Callable[[bool], None] = lambda _keep: None,
        get_address_users: Callable[[int], AddressUsers | None] = lambda _ga_id: None,
        checked_object_edits: CheckedEdits | None = None,
        get_selected_node_ids: Callable[[], set[int]] | None = None,
        on_param_change_selected: Callable[[list[int], str, str], None] | None = None,
        on_param_change_channels: Callable[[Device, str, str], None] | None = None,
        on_param_change_everywhere: Callable[[Device, str, str], None] | None = None,
        render_dali: Callable[[Device], None] | None = None,
        render_gira_dali: Callable[[Device], None] | None = None,
        render_siemens_dali: Callable[[Device], None] | None = None,
        render_abb_ibus: Callable[[Device], None] | None = None,
        render_carel: Callable[[Device], None] | None = None,
        render_griesser: Callable[[Device], None] | None = None,
        render_griesser_jax: Callable[[Device], None] | None = None,
        render_beg_dali: Callable[[Device], None] | None = None,
        integration_tabs: Callable[[Device], Sequence[DeviceTab]] = lambda _d: (),
        render_plugin_params: Callable[[Device], None] | None = None,
        has_plugin_params: Callable[[Device], bool] | None = None,
        plugin_capabilities: Callable[[Device], PluginCapabilities | None]
        | None = None,
        get_manufacturer_tool: Callable[[Device], ManufacturerTool] | None = None,
        on_navigate_ga: Callable[[int], None] | None = None,
        on_paste_links: PasteLinks | None = None,
        paste_whole: PasteWhole = paste_untold,
        product_flags: ProductFlags = lambda _device, _ids: {},
        ga_menu: Callable[[int, ComObject], None] | None = None,
        buttons: ButtonActions | None = None,
        get_help: Callable[[Device, str], str | None] | None = None,
        get_icon: Callable[[Device, str], Icon | None] | None = None,
        get_picture: Callable[[Device, str], Picture | None] | None = None,
        on_serial_number_change: Callable[[Device, bytes | None], None] | None = None,
        get_status: Callable[[Device], str | None] | None = None,
        on_status_change: Callable[[Device, str], None] | None = None,
        get_secure_commissioning: Callable[[Device], bool | None] | None = None,
        on_secure_commissioning_change: Callable[[Device, bool], None] | None = None,
        on_add_certificate: Callable[[Device], None] | None = None,
        has_certificate: Callable[[Device], bool] | None = None,
        get_ip_secure: "Callable[[Device], IpSecureSettings | None] | None" = None,
        get_routing_blocking: Callable[[Device], str | None] | None = None,
        get_bus_current: Callable[[int], str] | None = None,
        on_routing_blocking: Callable[[Device, str | None], None] | None = None,
        on_ip_secure_change: Callable[[Device, str, object], str | None] | None = None,
        get_additional_address_count: Callable[[Device], int] | None = None,
        on_additional_address_change: Callable[[Device, int, str, str], str | None]
        | None = None,
        on_assign_additional_addresses: Callable[[Device], str | None] | None = None,
        get_bus_interfaces: "Callable[[int], list[BusInterfaceInfo]]" = lambda _n: [],
        on_change_tunnel_group_addresses: ChangeGroupAddresses | None = None,
        get_coupler_routing: CouplerRoutingPreview = lambda _n, _r, _a, _d: [],
        suggest_tunnel_group_addresses: SuggestGroupAddresses = lambda _i: None,
        get_ip_settings: "Callable[[int], IpSettings | None] | None" = None,
        on_ip_settings_change: Callable[..., str | None] | None = None,
        use_serial_number_default: Callable[[], bool] | None = None,
        find_serial_owner: Callable[[Device, bytes], str | None] | None = None,
        get_program_scope: Callable[[Device, DownloadScope], DownloadScope]
        | None = None,
        is_coupler: Callable[[int], bool] = lambda _n: False,
        get_unloaded_address: Callable[[Device], str] = lambda _d: "15.15.255",
        find_product: "Callable[[str], ProductSummary | None] | None" = None,
        application_ready: Callable[[Device], bool] | None = None,
        get_parked_address: Callable[[int], str] = lambda _n: "",
        on_show_links: Callable[[int, str], None] | None = None,
        get_session: GetSession = one_session,
        object_jump: ObjectJump | None = None,
    ) -> None:
        self._session = SessionWatch(get_session)
        # Each of the panel's windows closes its own dialogs once another project is open.
        self._window_sessions = {
            window: SessionWatch(get_session)
            for window in ("editor", "device", "manufacturer")
        }
        # "1.5.-" for a device (node id) on a line without a device number, else "".
        self._get_parked_address = get_parked_address
        # "Show in Bus Diagram" on a channel page: the device (node id) and the channel's id.
        self._on_show_links = on_show_links
        self._get_devices = get_devices
        # Whether a device's application is loaded (it is loaded in the background otherwise).
        self._application_ready = application_ready
        self._get_selected_device = get_selected_device
        self._set_selected_device = set_selected_device
        self._on_param_change = on_param_change
        # An edit that asks first: device, parameter, value, question and what it changes.
        self._native_confirmation: tuple[Device, str, str, str, _EditTargets] | None = (
            None
        )
        self._buttons = buttons
        self._get_help = get_help
        self._get_icon = get_icon
        self._get_picture = get_picture
        # Dragged heights of the help pane, by the setting that keeps them (see _help_setting).
        self._help_pane_h: dict[str, float] = {}
        self._help: tuple[int, str] | None = None
        # The text selected in the help pane (it can be copied).
        self._help_selection = TextSelection("param_help")
        self.show_help = True
        # "Multi fill": when on, a parameter edit is applied to every device that runs
        # the same application program, not just the selected one.
        self._on_param_change_all = on_param_change_all
        self._apply_all = False
        # "Apply to all channels": mirror a parameter edit to the same parameter in every
        # other repeated channel of a device (PM 1, PM 2, …), for apps that expand channels,
        # through ``on_param_change_channels`` (one undo step).
        self._on_param_change_channels = on_param_change_channels
        self._apply_all_channels = False
        # With both: every channel of every such device (one undo step).
        self._on_param_change_everywhere = on_param_change_everywhere
        # Multi-device edit: when >1 same-application device is selected in the tree, edits
        # apply to all of them and diverging parameters show "<differs>". The differing-ref set is
        # cached (recomputed only when the selection changes / after an edit) — computing it calls
        # get_ui() on every selected device, which is far too costly to redo every frame.
        self._get_selected_node_ids = get_selected_node_ids
        self._on_param_change_selected = on_param_change_selected
        self._diff_refs: frozenset[str] = frozenset()
        self._diff_devices: list[Device] = []
        self._multi_targets: list[int] = []
        # The device shown last with the selection it was shown for, and whether it is still shown
        # for that one although the selection has changed (see _current_device).
        self._shown_device: Device | None = None
        self._shown_selection: set[int] = set()
        self._holding = False
        # The imgui windows the panel's sections were drawn in last, by section.
        self._window_ids: dict[str, int] = {}
        self._on_individual_address_change = on_individual_address_change
        self._on_name_change = on_name_change
        self._on_description_change = on_description_change
        self._on_program_device = on_program_device
        self._on_eval_device = on_eval_device
        self._open_memory_preview = open_memory_preview
        self._get_links = get_links_for_com_object
        self._get_all_gas = get_all_group_addresses
        self._get_device_info = get_device_info
        self._find_product = find_product
        self._notify = notify
        # Why an edit was refused (a toast that stands out); ``notify`` when not given.
        self._warn = warn or notify
        self._on_update_applications = on_update_applications
        self._on_show_update_results = on_show_update_results
        self._has_update_results = has_update_results
        self._get_devices_with_update = get_devices_with_update
        self._get_devices_of_same_version = get_devices_of_same_version
        # The device and its application "Update" was chosen for all devices with, None: only one.
        self._update_all_same: tuple[int, str] | None = None
        self._get_update_version = get_update_version
        self._get_change_targets = get_change_targets
        self._on_change_application = on_change_application
        self._on_read_device_info = on_read_device_info
        self._on_restart_device = on_restart_device
        self._on_master_reset_device = on_master_reset_device
        self._programming_led = programming_led
        # What the change removes from the device; asked about before it is made.
        self._get_change_loss = get_change_loss
        # (node id, program, what is lost) the open "Change Application Program" dialog asks for.
        self._change_request: (
            tuple[int, ProgramSummary, ApplicationChangeLoss] | None
        ) = None
        self._reset_armed = False  # confirm checkbox in the master-reset popup
        self._reset_erase_idx = 0
        # The device (node id) the open master-reset popup is about.
        self._reset_node_id: int | None = None
        self._open_change_confirm = False
        # Parameter count + module ("Channels") tables, derived from the device UI tree every frame
        # otherwise (count_parameters + build_module_tables walk the whole tree with regex). Kept with
        # the list it is derived from: device.get_ui() returns a fresh one when a parameter edit
        # rebuilds the UI. (Not with its id alone, which a new list can get from the old one.)
        self._ui_derived_nodes: list[UiNode] | None = None
        self._ui_derived: tuple[int, list[ModuleTable]] | None = None
        self._manual_busy: bool = False  # a manual lookup thread is running
        self._parameter_jump = ParameterJump()
        self._group_objects_table = GroupObjectsTable(
            set_flag,
            on_link_com_object,
            on_unlink_com_object,
            on_auto_create_gas,
            suggest_ga=suggest_ga,
            get_name_template=get_name_template,
            set_name_template=set_name_template,
            on_create_and_link=on_create_and_link,
            group_style=group_style,
            next_free_sub=next_free_sub,
            get_ga_range_tree=get_ga_range_tree,
            on_navigate_ga=on_navigate_ga,
            on_paste_links=on_paste_links,
            paste_whole=paste_whole,
            product_flags=product_flags,
            get_session=get_session,
            tell=warn or notify,
            on_set_dpt=set_dpt,
            on_set_priority=set_priority,
            on_set_description=set_description,
            ga_menu=ga_menu,
            get_latest_value=get_latest_value,
            dpt_names=dpt_names,
            type_size=datapoint_type_size,
            row_drop=object_drop,
            checked_edits=checked_object_edits,
            jump=object_jump,
            on_show_parameter=lambda device, ref_id: self._parameter_jump.show(
                device.node_id, ref_id
            ),
            get_keep_link_window=get_keep_link_window,
            set_keep_link_window=set_keep_link_window,
            get_address_users=get_address_users,
        )
        self._object_jump = object_jump
        self._name_buffer: str = ""
        self._original_name = ""
        self._original_description = ""
        # The name field was pre-filled with the default name when it was activated.
        self._name_prefilled = False
        self._address_buffer: str = ""
        self._description_buffer: str = ""
        self._buffer_device_id: int | None = None
        self._download_scope: DownloadScope = DownloadScope.PARTIAL
        self._confirm_program_open: bool = False
        # The device (node id) the open question of a Program press is about.
        self._program_node_id: int | None = None
        # Confirmed to program a device whose hardware needs the manufacturer's plugin.
        self._program_without_plugin: bool = False
        # Whether the device being confirmed needs the plugin at all, and why, which decides the
        # warning shown. Captured when the dialog opens so
        # the per-frame render does not re-resolve the application.
        self._program_plugin_required: bool = False
        self._program_plugin_confirmation = PluginConfirmation.HARDWARE
        # Devices whose plugin-dialog warning the user chose to override and edit anyway.
        self._edit_plugin_params_override: set[int] = set()
        # The device whose Plugin Config tab is selected on the next frame.
        self._select_plugin_tab: int | None = None
        self._overwrite_current_address = ""
        self._program_use_serial = False
        # The scope its download resolves to.
        self._program_scope = DownloadScope.FULL
        self._serial_buffer = ""
        self._on_serial_number_change = on_serial_number_change
        self._get_status = get_status
        self._on_status_change = on_status_change
        self._get_secure_commissioning = get_secure_commissioning
        self._on_secure_commissioning_change = on_secure_commissioning_change
        self._on_add_certificate = on_add_certificate
        self._has_certificate = has_certificate
        self._get_ip_secure = get_ip_secure
        self._get_routing_blocking = get_routing_blocking
        # A device's bus current as shown (with the estimate it needs on its line), by node id.
        self._get_bus_current = get_bus_current
        self._on_routing_blocking = on_routing_blocking
        self._on_ip_secure_change = on_ip_secure_change
        # The KNX IP Secure section's edit buffers (field key -> text) and its "show" switch.
        self._ip_secure_buffers: dict[str, str] = {}
        self._ip_secure_device: int | None = None
        self._ip_secure_show = False
        # The additional individual addresses: how many the application has, the edits (index,
        # field "address"/"name"/"description", text -> the message when rejected), the
        # assignment of the missing ones, the edit buffers ("field:index" -> text) and the
        # message of the last rejected edit.
        self._get_additional_address_count = get_additional_address_count
        self._on_additional_address_change = on_additional_address_change
        self._on_assign_additional_addresses = on_assign_additional_addresses
        self._additional_buffers: dict[str, str] = {}
        self._additional_device: int | None = None
        self._additional_error = ""
        # The bus interfaces of a device (by node id) with the group addresses assigned to them.
        self._get_bus_interfaces = get_bus_interfaces
        self._tunnel_group_addresses = (
            TunnelGroupAddresses(
                get_bus_interfaces,
                get_ga_range_tree or (lambda: []),
                on_change_tunnel_group_addresses,
                get_coupler_routing,
                suggest_tunnel_group_addresses,
            )
            if on_change_tunnel_group_addresses is not None
            else None
        )
        # The IP settings of an IP device (by node id), their change (assignment and addresses
        # by keyword -> the message when an address cannot be read), the edit buffers (field ->
        # text) and the field whose text was rejected, with its message.
        self._get_ip_settings = get_ip_settings
        self._on_ip_settings_change = on_ip_settings_change
        self._ip_buffers: dict[str, str] = {}
        self._ip_device: int | None = None
        # The field, the message, and the text that was refused.
        self._ip_error: tuple[str, str, str] | None = None
        self._use_serial_number_default = use_serial_number_default
        self._find_serial_owner = find_serial_owner
        # The scope a partial download resolves to.
        self._get_program_scope = get_program_scope
        self._is_coupler = is_coupler
        # The individual address an unload of everything gives a device.
        self._get_unloaded_address = get_unloaded_address
        self._render_dali = (
            render_dali  # DALI commissioning tab body (MDT DALI devices only)
        )
        self._render_gira_dali = render_gira_dali
        self._render_siemens_dali = render_siemens_dali
        self._render_abb_ibus = render_abb_ibus
        self._render_carel = render_carel
        self._render_griesser = render_griesser
        self._render_griesser_jax = render_griesser_jax
        self._render_beg_dali = render_beg_dali
        self._integration_tabs = integration_tabs
        self._render_plugin_params = render_plugin_params
        self._has_plugin_params = has_plugin_params
        self._plugin_capabilities = plugin_capabilities
        self._get_manufacturer_tool = get_manufacturer_tool
        # The tab open in the editor ("" for another than these two), and the device that is
        # loading with the time it began.
        self._tab = _PARAMETERS_TAB
        self._loading_since: tuple[int, float] | None = None
        self._param_filter: str = ""
        self._module_filter: str = ""  # "Channels" tab (module-instance table) filter
        self._lv_seq: int = 0  # per-frame counter for unique _render_label_value ids
        self._label_w = 0.0  # start of the value column next to field labels

    def _follow_project(self, window: str) -> None:
        """Once another project is open: no dialog of ``window`` stays, and nothing noted for a
        device goes on for the one with its id there."""
        self._window_ids[window] = imgui.internal.get_current_window().root_window.id_
        if self._window_sessions[window].switched():
            close_dialogs_here()
        if not self._session.switched():
            return
        drop_active_edit()
        self._parameter_jump.forget()
        self._confirm_program_open = False
        self._open_change_confirm = False
        self._change_request = None
        self._native_confirmation = None
        self._edit_plugin_params_override.clear()
        self._multi_targets = []
        self._diff_devices = []
        self._ui_derived_nodes = None
        self._ui_derived = None
        self._help = None
        self._shown_device = None
        self._shown_selection = set()
        self._buffer_device_id = None
        self._ip_secure_device = None
        self._additional_device = None
        self._ip_device = None
        if self._tunnel_group_addresses is not None:
            self._tunnel_group_addresses.reset()

    def _current_device(self) -> Device | None:
        """The selected device, defaulting to the first one.

        A field stores its edit when it loses the focus, which is reported to the field a frame
        later. When that happens by changing the selection, the device shown so far stays shown
        until then, with those edited together with it (see _joint_devices), so the edit is
        stored for them and not dropped or given to others. A field that kept the focus (an MCP
        client changes the selection) loses it here."""
        devices = self._get_devices()
        if not devices:
            return None
        device = self._get_selected_device()
        if device is None:
            device = devices[0]
            self._set_selected_device(device)
        shown = self._shown_device
        selection = (
            self._get_selected_node_ids()
            if self._get_selected_node_ids is not None
            else set[int]()
        )
        self._holding = False
        if shown is not None and (
            shown.node_id != device.node_id or self._selected_others(devices, selection)
        ):
            # The current object of that device: storing the edit may have rebuilt it.
            current = next((d for d in devices if d.node_id == shown.node_id), None)
            if self._field_in_use():
                if current is None:
                    drop_active_edit()  # its device was deleted
                else:
                    imgui.internal.clear_active_id()
            if current is not None and edit_being_stored():
                self._holding = True
                self._shown_device = current
                return current
        self._shown_device = device
        self._shown_selection = selection
        return device

    def _selected_others(self, devices: list[Device], selection: set[int]) -> bool:
        """Whether other devices are selected than when the panel was drawn last. Those deleted
        since do not count."""
        changed = selection ^ self._shown_selection
        return bool(changed) and any(d.node_id in changed for d in devices)

    def _field_in_use(self) -> bool:
        """Whether a field of the panel's windows has the focus. The same field of another device
        would take over the text in it."""
        context = current_context()
        window = context.active_id_window
        return (
            context.active_id != 0
            # The bindings type the window as non-optional, but it is None without one.
            and window is not None  # pyright: ignore[reportUnnecessaryComparison]
            and window.root_window.id_ in self._window_ids.values()
        )

    def _begin_details(self) -> None:
        self._lv_seq = 0  # reset per-frame id counter for _render_label_value
        self._label_w = label_column_width(
            M.CONFIGURE_NAME,
            S.CONFIGURE_INDIVIDUAL_ADDRESS,
            S.CONFIGURE_MANUFACTURER,
            M.CONFIGURE_APPLICATION,
            M.CONFIGURE_APP_VERSION,
            S.CONFIGURE_SCHEMA_VERSION,
            S.CONFIGURE_ORDER_NUMBER,
            M.CONFIGURE_HARDWARE,
            S.CONFIGURE_PRODUCT,
            S.CONFIGURE_DESCRIPTION,
            S.CONFIGURE_PRODUCT_REF,
            S.CONFIGURE_PROGRAM_REF,
            S.CONFIGURE_RAIL,
            S.CONFIGURE_BUS_CURRENT,
            S.CONFIGURE_IP_ASSIGNED,
            M.CONFIGURE_IP_ADDRESS,
            S.CONFIGURE_IP_SUBNET,
            S.CONFIGURE_IP_GATEWAY,
            S.CONFIGURE_IP_MAC,
            S.MULTICAST_ADDRESS,
            S.READOUT_MASK,
            S.READOUT_SERIAL,
            S.READOUT_ORDER,
            S.READOUT_HARDWARE,
        )

    def render_device(self) -> None:
        """Device panel: name, address, description and the device actions."""
        self._follow_project("device")
        self._begin_details()
        if self._current_device() is None:
            imgui.text_disabled(S.CONFIGURE_NO_DEVICES)
            return
        self._render_device_section()

    def render_manufacturer(self) -> None:
        """Manufacturer panel: product and application details of the selected device."""
        self._follow_project("manufacturer")
        self._begin_details()
        device = self._current_device()
        if device is None:
            imgui.text_disabled(S.CONFIGURE_NO_DEVICES)
            return
        self._render_manufacturer_section(device)

    def _render_device_section(self) -> None:
        """Name, address, description and actions of the selected device."""
        device = self._current_device()
        if device is None:
            return

        if self._buffer_device_id != device.node_id:
            self._name_buffer = device.name
            self._address_buffer = device.individual_address
            self._description_buffer = device.description
            self._serial_buffer = serial_text(self._project_serial(device)) or ""
            self._buffer_device_id = device.node_id

        self._render_header_fields(device)
        if self._ready(device):
            self._render_plugin_notices(device)
        self._render_device_actions(device)
        # Application program (change/update), the manual, and the from-device read-out follow
        # directly below the "Read from Device" action.
        imgui.spacing()
        self._render_application_program(device)
        imgui.spacing()
        self._render_manual_button(self._get_device_info(device.node_id))
        self._render_ip_config(device)
        self._render_additional_addresses(device)
        if self._tunnel_group_addresses is not None:
            self._tunnel_group_addresses.render_dialog(device.node_id)
        # Whether the device is a KNX IP Secure device comes from its application: shown once it
        # is loaded, so selecting a device never parses its application on the render thread.
        if self._ready(device):
            self._render_ip_secure(device)

    def _ready(self, device: Device) -> bool:
        if self._holding:
            # Still shown for a field to store its edit: that field has to be drawn now.
            return True
        return self._application_ready is None or self._application_ready(device)

    def _channel_menu(self, device: Device) -> Callable[[str], None] | None:
        """The context menu of a channel page: "Show in Bus Diagram"."""
        show = self._on_show_links
        if show is None:
            return None

        def items(channel: str) -> None:
            if imgui.menu_item(S.CONTEXT_SHOW_IN_BUS_DIAGRAM, "", False)[0]:
                show(device.node_id, channel)

        return items

    def _programming_labels(self) -> list[str]:
        labels: list[str] = []
        if self._on_eval_device is not None:
            labels.append(M.BTN_EVAL_DEVICE)
        if self._on_program_device is not None:
            labels.append(S.BTN_PROGRAM_DEVICE)
        if self._open_memory_preview is not None:
            labels.append(MEMORY_PREVIEW_BUTTON)
        return labels

    def _render_title_row(self, device: Device) -> None:
        """The device label, with the download scope and the programming buttons right-aligned
        beside it, or below it when the panel is too narrow."""
        imgui.align_text_to_frame_padding()
        imgui.text(device_label(device))
        buttons = self._programming_labels()
        if not buttons:
            return
        style = imgui.get_style()
        width = (
            imgui.calc_text_size(S.CONFIGURE_DOWNLOAD_SCOPE).x
            + style.item_spacing.x
            + self._scope_combo_width()
            + sum(style.item_spacing.x + button_width(label) for label in buttons)
        )
        imgui.same_line()
        free = imgui.get_content_region_avail().x - width
        if free >= style.item_spacing.x * 2:
            imgui.set_cursor_pos_x(imgui.get_cursor_pos_x() + free)
        else:
            imgui.new_line()
        self._render_programming(device)

    def _render_programming(self, device: Device) -> None:
        self._render_scope_selector(device)
        # Workflow order: dry run (preview changes) → program → preview memory image.
        if self._on_eval_device is not None:
            _same_line_if_fits(M.BTN_EVAL_DEVICE)
            enabled = (
                bool(device.individual_address)
                and device.has_application
                and not self._download_scope.individual_address_only
            )
            imgui.begin_disabled(not enabled)
            if imgui.button(M.BTN_EVAL_DEVICE):
                self._on_eval_device(device, self._download_scope)
            imgui.end_disabled()
            _no_application_tooltip(device)

        if self._on_program_device is not None:
            _same_line_if_fits(S.BTN_PROGRAM_DEVICE)
            try:
                capabilities = self._capabilities(device)
                allowed = capabilities is None or capabilities.programming_error is None
            except ValueError:
                allowed = False
            enabled = (
                bool(device.individual_address)
                and device.has_application
                and (self._download_scope.individual_address_only or allowed)
            )
            imgui.begin_disabled(not enabled)
            if imgui.button(S.BTN_PROGRAM_DEVICE):
                # Programming starts right away; the dialog only opens when it has to ask
                # something first (see direct_program_request).
                request = self._direct_program_request(device)
                if request is None:
                    self._confirm_program_open = True
                elif self._on_program_device is not None:
                    self._on_program_device(device, request)
            imgui.end_disabled()
            _no_application_tooltip(device)
            if self._confirm_program_open:
                self._program_plugin_required = (
                    not self._download_scope.individual_address_only
                    and download_needs_plugin_confirmation(
                        device, read_capabilities=self._plugin_capabilities
                    )
                )
                self._program_plugin_confirmation = plugin_confirmation(device)
                title, _confirm = self._program_dialog(device)
                imgui.open_popup(f"{title}{_PROGRAM_DIALOG_ID}")
                self._confirm_program_open = False
                self._program_node_id = device.node_id
                self._program_scope = self._resolved_scope(device)
                self._program_without_plugin = False
                self._overwrite_current_address = ""
                self._program_use_serial = bool(
                    self._use_serial_number_default
                    and self._use_serial_number_default()
                )

        if self._open_memory_preview is not None:
            _same_line_if_fits(MEMORY_PREVIEW_BUTTON)
            imgui.begin_disabled(not device.has_application)
            if imgui.button(MEMORY_PREVIEW_BUTTON):
                self._open_memory_preview(device)
            imgui.end_disabled()
            imgui.set_item_tooltip(f"{S.BTN_PREVIEW_MEMORY}\n{S.PREVIEW_MEMORY_HINT}")
            _no_application_tooltip(device)

        if self._on_program_device is not None:
            self._render_program_confirm(device)

    def _render_plugin_notices(self, device: Device) -> None:
        """Notes on the manufacturer's plugins the product data asks for and its configuration app in
        the project, which cannot be run: what of them the editor covers, and in which tab."""
        plugins = device_plugins(device)
        overwrites = plugin_confirmation(device) is PluginConfirmation.CONFIGURATION
        # A provider that supports the device shows the plugin's configuration and keeps its
        # data; it programs the device unless it names a reason.
        try:
            capabilities = self._capabilities(device)
        except ValueError:
            capabilities = None
        native = capabilities is not None and capabilities.supported
        programs = capabilities is not None and capabilities.programming_error is None
        tool = (
            self._get_manufacturer_tool(device)
            if self._get_manufacturer_tool is not None
            else manufacturer_tool(device, capabilities)
        )
        covered = tool.coverage is not Coverage.NONE
        # What the one unavailable plugin does: one sentence for a single point, else one note
        # listing them all.
        plugin_points = [
            (sentence, point)
            for shown, sentence, point in (
                (
                    plugins.download_required and not (native and programs),
                    M.PLUGIN_DOWNLOAD_REQUIRED,
                    S.PLUGIN_ITEM_DOWNLOAD_REQUIRED,
                ),
                (
                    plugins.user_interface and not covered,
                    S.PLUGIN_USER_INTERFACE,
                    S.PLUGIN_ITEM_USER_INTERFACE,
                ),
                (
                    plugins.download and not plugins.download_required and not native,
                    M.PLUGIN_DOWNLOAD_OVERWRITES if overwrites else S.PLUGIN_DOWNLOAD,
                    S.PLUGIN_ITEM_DOWNLOAD,
                ),
                (
                    plugins.data_handler
                    and not native
                    and tool.coverage is not Coverage.FULL,
                    S.PLUGIN_DATA_HANDLER,
                    S.PLUGIN_ITEM_DATA_HANDLER,
                ),
            )
            if shown
        ]
        notices: list[str] = []
        if len(plugin_points) == 1:
            notices.append(plugin_points[0][0])
        tab = _tool_tab_label(tool.tab) if tool.tab is not None else ""
        own_note = _own_note(tool.tab)
        if own_note is not None:
            notices.append(own_note.format(tab=tab))
        elif (
            covered
            and plugins.configuration_app is None
            and (
                plugins.download_required
                or plugins.user_interface
                or plugins.download
                or plugins.data_handler
            )
        ):
            template = {
                Coverage.FULL: S.PLUGIN_NATIVE_FULL,
                Coverage.PARTIAL: S.PLUGIN_NATIVE_PARTIAL,
                Coverage.READ_ONLY: S.PLUGIN_NATIVE_READ_ONLY,
            }[tool.coverage]
            notices.append(template.format(tab=tab))
        if plugins.external_software:
            notices.append(S.PLUGIN_EXTERNAL_SOFTWARE)
        if plugins.configuration_app is not None and own_note is None:
            template = {
                Coverage.FULL: S.PLUGIN_CONFIGURATION_APP_FULL,
                Coverage.PARTIAL: S.PLUGIN_CONFIGURATION_APP_PARTIAL,
                Coverage.READ_ONLY: S.PLUGIN_CONFIGURATION_APP_READ_ONLY,
                Coverage.NONE: S.PLUGIN_CONFIGURATION_APP,
            }[tool.coverage]
            notices.append(template.format(name=plugins.configuration_app, tab=tab))
        if not notices and len(plugin_points) < 2:
            return
        imgui.push_style_color(imgui.Col_.text, status_color("warning"))
        if len(plugin_points) > 1:
            imgui.text_wrapped(S.PLUGIN_NOTICES_HEADING)
            for _sentence, point in plugin_points:
                imgui.bullet()
                imgui.same_line()
                imgui.text_wrapped(point)
        for text in notices:
            imgui.text_wrapped(text)
        imgui.pop_style_color()

    def _render_header_fields(self, device: Device) -> None:
        """Name, physical address and description, side by side when the panel is wide enough, else
        stacked. Uses real table columns (``same_line`` is window-relative and would break inside a
        cell)."""
        fields: list[tuple[str, Callable[[], None]]] = [
            (M.CONFIGURE_NAME, lambda: self._name_input(device)),
            (S.CONFIGURE_INDIVIDUAL_ADDRESS, lambda: self._address_input(device)),
            (S.CONFIGURE_DESCRIPTION, lambda: self._description_input(device)),
        ]
        if self._on_serial_number_change is not None:
            fields.append(
                (S.CONFIGURE_SERIAL_NUMBER, lambda: self._serial_input(device))
            )
        status = self._get_status(device) if self._get_status is not None else None
        if status is not None:
            fields.append((S.STATUS, lambda: self._status_input(device, status)))
        info = self._get_device_info(device.node_id)
        for label, stamp in (
            (S.CONFIGURE_LAST_MODIFIED, info.last_modified if info else None),
            (S.CONFIGURE_LAST_DOWNLOADED, info.last_download if info else None),
        ):
            fields.append((label, lambda stamp=stamp: _timestamp_field(stamp)))
        # The secure-commissioning and routing-blocking fields need the parsed application. Only
        # read them once it is loaded: for a snapshot device _ready() starts the background load
        # and returns False, so these fields appear when it is ready instead of parsing the whole
        # application synchronously on the render thread (which would freeze the frame).
        if self._ready(device):
            secure = (
                self._get_secure_commissioning(device)
                if self._get_secure_commissioning is not None
                else None
            )
            if secure is not None:
                fields.append(
                    (
                        M.CONFIGURE_SECURE_COMMISSIONING,
                        lambda: self._secure_commissioning_input(device, secure),
                    )
                )
            # "-": not a coupler with the security extensions commissioned securely.
            blocking = (
                self._get_routing_blocking(device)
                if self._get_routing_blocking is not None
                else "-"
            )
            if blocking != "-":
                fields.append(
                    (
                        S.CONFIGURE_ROUTING_BLOCKING,
                        lambda: self._routing_blocking_input(device, blocking),
                    )
                )
        avail = imgui.get_content_region_avail().x
        group_w = self._label_w + px(120)
        ncols = max(1, min(len(fields), int(avail // group_w) if group_w > 0 else 1))
        # Rebalance so the last row isn't a single lonely field (4 fields in a 3-wide panel become
        # 2x2, not 3+1): keep the minimal row count, then spread fields over the fewest columns.
        rows = -(-len(fields) // ncols)
        ncols = -(-len(fields) // rows)
        # Size each label column to just the labels that land in it (not the global label width,
        # which is sized for the much longer detail labels) so the inputs get the rest of the width.
        pad = px(12)
        col_label_w = [0.0] * ncols
        for idx, (label, _render) in enumerate(fields):
            col = idx % ncols
            col_label_w[col] = max(
                col_label_w[col], imgui.calc_text_size(label).x + pad
            )
        if ncols <= 1:
            for label, render in fields:
                imgui.align_text_to_frame_padding()
                imgui.text_disabled(label)
                imgui.same_line(col_label_w[0])
                render()
            return
        if not imgui.begin_table("##device_header", ncols * 2):
            return
        for i in range(ncols):
            imgui.table_setup_column(
                f"l{i}", imgui.TableColumnFlags_.width_fixed, col_label_w[i]
            )
            imgui.table_setup_column(f"v{i}", imgui.TableColumnFlags_.width_stretch)
        for idx, (label, render) in enumerate(fields):
            if idx % ncols == 0:
                imgui.table_next_row()
            col = (idx % ncols) * 2
            imgui.table_set_column_index(col)
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(label)
            imgui.table_set_column_index(col + 1)
            render()
        imgui.end_table()

    def _status_input(self, device: Device, status: str) -> None:
        chosen = status_combo("##device_status", status)
        if chosen is not None and self._on_status_change is not None:
            self._on_status_change(device, chosen)

    def _name_input(self, device: Device) -> None:
        """The device name. Without a custom name the default one is shown in grey italics and
        filled in when the field is entered; leaving it with the default name keeps no custom
        name."""
        # The name it is shown with without a custom name (not the custom name itself: leaving the
        # field unchanged would drop it).
        default = device.product_name or (device.app.name if device.app else "")
        placeholder = not device.name and not self._name_prefilled
        imgui.set_next_item_width(-1)
        name_focus.focus_name_field()
        with italic() if placeholder else nullcontext():
            _, self._name_buffer = limited_input(
                "##name", self._name_buffer, MAX_NAME, default if placeholder else ""
            )
        if imgui.is_item_activated():
            # MCP can change the live device while the field is active.
            self._original_name = device.name
        if imgui.is_item_activated() and not device.name:
            self._name_buffer = default
            self._name_prefilled = True
            state = imgui.internal.get_input_text_state(imgui.get_item_id())
            # The bindings type the state as non-optional, but it is None without an active edit.
            if state is not None:  # pyright: ignore[reportUnnecessaryComparison]
                state.reload_user_buf_and_move_to_end()
        # F2: the whole name selected (also the default one filled in above).
        name_focus.select_name()
        if imgui.is_item_deactivated():
            # The default name itself is not stored as a custom name.
            name = "" if self._name_buffer.strip() == default else self._name_buffer
            if name != self._original_name and self._name_buffer != self._original_name:
                self._on_name_change(device, self._original_name, name)
            self._name_prefilled = False
        name_focus.give_keyboard_back()
        if not imgui.is_item_active() and self._name_buffer != device.name:
            self._name_buffer = device.name

    def _description_input(self, device: Device) -> None:
        """The device description, two lines high."""
        height = (
            imgui.get_text_line_height() * 2 + imgui.get_style().frame_padding.y * 2
        )
        _, self._description_buffer = imgui.input_text_multiline(
            "##description", self._description_buffer, imgui.ImVec2(-1, height)
        )
        if imgui.is_item_activated():
            self._original_description = device.description
        if (
            imgui.is_item_deactivated_after_edit()
            and self._description_buffer != self._original_description
        ):
            self._on_description_change(
                device, self._original_description, self._description_buffer
            )
        if (
            not imgui.is_item_active()
            and self._description_buffer != device.description
        ):
            self._description_buffer = device.description

    def _address_input(self, device: Device) -> None:
        imgui.set_next_item_width(-1)
        # A device on a line without a device number shows its line ("1.5.-").
        before = self._address_buffer
        _, self._address_buffer = imgui.input_text_with_hint(
            "##individual_address",
            self._get_parked_address(device.node_id),
            self._address_buffer,
        )
        if (
            finished_edit(before, self._address_buffer)
            and self._address_buffer != device.individual_address
        ):
            self._on_individual_address_change(device, self._address_buffer)
        if (
            not imgui.is_item_active()
            and self._address_buffer != device.individual_address
        ):
            self._address_buffer = device.individual_address

    def _project_serial(self, device: Device) -> bytes | None:
        info = self._get_device_info(device.node_id)
        return serial_from_project(info.serial_number) if info is not None else None

    def _serial_input(self, device: Device) -> None:
        stored = serial_text(self._project_serial(device)) or ""
        imgui.set_next_item_width(-1)
        before = self._serial_buffer
        _, self._serial_buffer = imgui.input_text_with_hint(
            "##serial_number", "0000:00000000", self._serial_buffer
        )
        if finished_edit(before, self._serial_buffer) and self._serial_buffer != stored:
            text = self._serial_buffer.strip()
            serial = parse_serial_text(text) if text else None
            if text and serial is None:
                if self._warn is not None:
                    self._warn(S.SERIAL_NUMBER_INVALID)
            elif self._on_serial_number_change is not None:
                self._on_serial_number_change(device, serial)
        if not imgui.is_item_active() and self._serial_buffer != stored:
            self._serial_buffer = stored

    def _secure_commissioning_input(self, device: Device, activated: bool) -> None:
        """The device setting "Secure Commissioning" (Activated/Deactivated) and the button that
        adds the device certificate it is commissioned with, or shows the one stored."""
        style = imgui.get_style()
        # The combo is as wide as its longest choice; the certificate button follows on the same
        # line when it fits, else below.
        combo_w = (
            max(
                imgui.calc_text_size(S.SECURE_COMMISSIONING_ON).x,
                imgui.calc_text_size(S.SECURE_COMMISSIONING_OFF).x,
            )
            + style.frame_padding.x * 2
            + imgui.get_frame_height()
            + style.item_inner_spacing.x
        )
        avail = imgui.get_content_region_avail().x
        stored = self._has_certificate is not None and self._has_certificate(device)
        button = (
            S.CONFIGURE_DEVICE_CERTIFICATE if stored else S.CONFIGURE_ADD_CERTIFICATE
        )
        button_w = imgui.calc_text_size(button).x + style.frame_padding.x * 2
        start_x = imgui.get_cursor_pos_x()
        imgui.set_next_item_width(min(combo_w, avail))
        current = S.SECURE_COMMISSIONING_ON if activated else S.SECURE_COMMISSIONING_OFF
        if begin_combo("##secure_commissioning", current):
            for value, text in (
                (True, S.SECURE_COMMISSIONING_ON),
                (False, S.SECURE_COMMISSIONING_OFF),
            ):
                if (
                    combo_entry(text, value == activated)
                    and value != activated
                    and self._on_secure_commissioning_change is not None
                ):
                    self._on_secure_commissioning_change(device, value)
            end_combo()
        if self._on_add_certificate is not None:
            if combo_w + style.item_spacing.x + button_w <= avail:
                imgui.same_line()
            else:
                imgui.set_cursor_pos_x(start_x)
            if imgui.button(button):
                self._on_add_certificate(device)

    def _routing_blocking_input(self, device: Device, current: str | None) -> None:
        """A coupler's blocking of point-to-point and broadcast messages (Automatic/On/Off)."""
        choices: list[tuple[str | None, str]] = [
            (None, S.ROUTING_BLOCKING_AUTO),
            ("On", S.ROUTING_BLOCKING_ON),
            ("Off", S.ROUTING_BLOCKING_OFF),
        ]
        label = next((text for mode, text in choices if mode == current), choices[0][1])
        imgui.set_next_item_width(-1)
        if begin_combo("##routing_blocking", label):
            for mode, text in choices:
                if (
                    combo_entry(text, mode == current)
                    and mode != current
                    and self._on_routing_blocking is not None
                ):
                    self._on_routing_blocking(device, mode)
            end_combo()

    def _render_device_actions(self, device: Device) -> None:
        """The device's occasional actions (read-out, restart, reset, programming mode) in one row
        that wraps when the panel is narrow."""
        enabled = bool(device.individual_address)
        placed = False

        imgui.separator()
        if self._on_read_device_info is not None:
            imgui.begin_disabled(not enabled)
            if imgui.button(S.BTN_READ_DEVICE_INFO):
                self._on_read_device_info(device)
            imgui.end_disabled()
            if not enabled and imgui.is_item_hovered(
                imgui.HoveredFlags_.allow_when_disabled
            ):
                imgui.set_tooltip(S.READOUT_NEEDS_ADDRESS)
            placed = True
        if self._on_restart_device is not None:
            if placed:
                _same_line_if_fits(M.BTN_RESTART_DEVICE)
            imgui.begin_disabled(not enabled)
            if imgui.button(M.BTN_RESTART_DEVICE):
                self._on_restart_device(device)
            imgui.end_disabled()
            placed = True
        if self._on_master_reset_device is not None:
            if placed:
                _same_line_if_fits(S.BTN_RESET_DEVICE)
            self._render_master_reset(device, enabled)
            placed = True
        if self._programming_led is not None:
            programming_led_button(self._programming_led, device, first=not placed)
            programming_led_state(self._programming_led, device)

    def _render_application_program(self, device: Device) -> None:
        """Change the application program, or update it to the version that replaces it."""
        if device.app is None:
            imgui.text_disabled(S.CONFIGURE_NO_APPLICATION)
            if self._selected_with(device):
                self._render_application_update(device)
            return
        # The change targets and update-version lookups parse the application; defer them until it
        # is loaded so selecting a snapshot device does not parse synchronously on the render thread.
        if not self._ready(device):
            return
        if (
            self._get_change_targets is not None
            and self._on_change_application is not None
        ):
            imgui.text_disabled(S.CHANGE_APPLICATION)
            targets = self._get_change_targets(device)
            # Before the choice: the question opens in the next frame, so the Enter that chose
            # the program does not answer it too.
            self._render_change_confirm(device, targets)
            current = device_app_version(device)
            label = (
                application_program_label(device.app.name, current)
                if current is not None
                else device.app.name
            )
            imgui.set_next_item_width(-1)
            imgui.begin_disabled(not targets)
            if begin_combo("##change_application", label):
                combo_entry(f"{label}##current_application", True)
                for program in targets:
                    assert program.application_version is not None
                    text = application_program_label(
                        program.application_name or program.id,
                        program.application_version,
                    )
                    if combo_entry(f"{text}##{program.id}", False):
                        self._request_application_change(device, program)
                end_combo()
            imgui.end_disabled()
        self._render_application_update(device)

    def _selected_with(self, device: Device) -> set[int]:
        """The devices selected together with the shown one, itself included, whatever their
        application; empty when it is the only one."""
        selected = self._shown_selection
        return selected if len(selected) > 1 and device.node_id in selected else set()

    def _with_update(self, node_ids: list[int]) -> list[int]:
        """Those of the devices whose application program can be updated."""
        find = self._get_devices_with_update
        return find(node_ids) if find is not None else []

    def _render_application_update(self, device: Device) -> None:
        """ "Update Application Program Version": of all selected devices that have an update, or
        with a single one of it or, to choose, of all with the same application and version."""
        if self._on_update_applications is None:
            return
        imgui.text_disabled(S.UPDATE_APPLICATION_VERSION)
        selected = self._selected_with(device)
        # All selected ones go to the update, which tells how many had none.
        targets = sorted(selected) or [device.node_id]
        count = len(self._with_update(targets))
        version = None
        if not selected and count:
            if self._get_update_version is not None:
                version = self._get_update_version(device)
            same = (
                self._with_update(self._get_devices_of_same_version(device))
                if self._get_devices_of_same_version is not None
                else []
            )
            if len(same) > 1 and device.app is not None:
                key = (device.node_id, device.app.id)
                _, chosen = checkbox(
                    S.UPDATE_APP_ALL_SAME(len(same)).format(count=len(same))
                    + "###update_all_same",
                    self._update_all_same == key,
                )
                self._update_all_same = key if chosen else None
                if chosen:
                    targets, count = same, len(same)
        label = (
            S.BTN_UPDATE_DEVICES(count).format(count=count)
            if count and len(targets) > 1
            else S.BTN_UPDATE
        )
        imgui.begin_disabled(not count)
        if imgui.button(f"{label}###update_application"):
            self._on_update_applications(targets)
        imgui.end_disabled()
        if version is not None and imgui.is_item_hovered():
            imgui.set_tooltip(
                S.CONFIGURE_UPDATE_BUTTON.format(
                    version=application_version_text(version)
                )
            )
        self._render_update_results_button()

    def _render_update_results_button(self) -> None:
        """Beside "Update": what the updates since the project was opened did."""
        if self._on_show_update_results is None:
            return
        label = S.BTN_UPDATE_APP_RESULTS
        same_line_if_fits(button_width(label))
        some = self._has_update_results()
        imgui.begin_disabled(not some)
        if imgui.button(f"{label}###update_results"):
            self._on_show_update_results()
        imgui.end_disabled()
        if not some and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
            imgui.set_tooltip(S.UPDATE_APP_RESULTS_NONE)

    def _request_application_change(
        self, device: Device, program: "ProgramSummary"
    ) -> None:
        """Change to ``program``, after a question when the device loses something by it."""
        assert self._on_change_application is not None
        loss = self._get_change_loss(device) if self._get_change_loss else None
        if loss:
            self._change_request = (device.node_id, program, loss)
            self._open_change_confirm = True
        else:
            self._on_change_application(device, program)

    def _render_change_confirm(
        self, device: Device, targets: "list[ProgramSummary]"
    ) -> None:
        """ "Change Application Program": says what the device loses and asks before it."""
        if self._open_change_confirm:
            self._open_change_confirm = False
            imgui.open_popup(S.CHANGE_APPLICATION)
        if not begin_dialog(S.CHANGE_APPLICATION, width=QUESTION_WIDTH):
            self._change_request = None
            return
        request = self._change_request
        if (
            request is None
            or request[0] != device.node_id
            or request[1].id not in {program.id for program in targets}
        ):
            # Another device is shown, or an MCP client changed this one meanwhile.
            imgui.close_current_popup()
            end_dialog()
            return
        _node_id, program, loss = request
        imgui.text_wrapped(
            S.CHANGE_APP_CONFIRM.format(
                name=device_label(device),
                program=application_program_label(
                    program.application_name or program.id,
                    program.application_version or 0,
                ),
            )
        )
        for line in change_loss_lines(loss):
            imgui.bullet()
            imgui.same_line()
            imgui.text_wrapped(line)
        clicked = dialog_buttons(S.CHANGE_APPLICATION, S.BTN_CANCEL)
        if clicked is not None:
            imgui.close_current_popup()
        if clicked == 0 and self._on_change_application is not None:
            self._on_change_application(device, program)
        end_dialog()

    def _render_manufacturer_section(self, device: Device) -> None:
        """Manufacturer, product and application details of the selected device."""
        info = self._get_device_info(device.node_id)
        manufacturer = (
            info.manufacturer_name if info and info.manufacturer_name else None
        )
        app_version = device_app_version(device)
        product = (
            self._find_product(info.product_ref_id)
            if info is not None and self._find_product is not None
            else None
        )
        # Show every field we have, always (empty -> "-"), so device details are complete and every
        # value can be copied. The flat label/value pairs flow into side-by-side columns when the
        # panel is wide; the manual, online versions and read-out follow full width below.
        # device.app.version is the KNX XML schema version (e.g. "20"), NOT the program version above.
        self._render_detail_grid(
            [
                (
                    S.CONFIGURE_MANUFACTURER,
                    manufacturer or (device.app.manufacturer_id if device.app else ""),
                ),
                (M.CONFIGURE_APPLICATION, device.app.id if device.app else ""),
                (
                    M.CONFIGURE_APP_VERSION,
                    application_version_text(app_version)
                    if app_version is not None
                    else "-",
                ),
                (S.CONFIGURE_SCHEMA_VERSION, device.app.version if device.app else ""),
                (S.CONFIGURE_ORDER_NUMBER, info.order_number if info else ""),
                (M.CONFIGURE_HARDWARE, info.hardware_name if info else ""),
                (S.CONFIGURE_RAIL, rail_text(product, S.BTN_YES, S.BTN_NO)),
                (
                    S.CONFIGURE_BUS_CURRENT,
                    self._get_bus_current(device.node_id)
                    if self._get_bus_current is not None
                    else bus_current_text(product, M.BUS_CURRENT_ESTIMATED),
                ),
                (S.CONFIGURE_PRODUCT, info.product_name if info else ""),
                (S.CONFIGURE_PRODUCT_REF, info.product_ref_id if info else ""),
                (
                    S.CONFIGURE_PROGRAM_REF,
                    (info.hardware2program_ref_id or "") if info else "",
                ),
            ]
        )
        self._render_load_procedures(device)

    def render(self) -> None:
        self._follow_project("editor")
        device = self._current_device()
        if device is None:
            imgui.text_disabled(S.CONFIGURE_NO_DEVICES)
            return
        self._begin_details()
        self._render_title_row(device)
        imgui.separator()
        # For every tab with parameters, whichever is open.
        joint = self._joint_devices(device)
        self._multi_targets = [d.node_id for d in joint] if len(joint) > 1 else []
        if self._render_while_loading(device, joint):
            return
        self._render_native_confirmation(device)
        # Each is asked for: those selected together are compared, so all their parameters are
        # needed.
        if not all([self._ready(d) for d in joint]):
            _render_loading_application()
            return

        if begin_tab_bar("##editor_tabs"):
            ui_nodes = device.get_ui()
            param_count, module_tables = self._ui_derived_tables(ui_nodes)
            # Stable "###" ids keep the selected tab (and each panel's expansion state) put when a
            # parameter edit changes a tab's count-bearing label; a bare label folds the count into
            # the ImGui id, so the tab would lose identity and the bar would jump on every change.
            if imgui.begin_tab_item(
                f"{S.EDITOR_TAB_PARAMETERS.format(count=param_count)}{_PARAMETERS_TAB}",
                None,
                self._parameter_jump.tab_flags(device.node_id),
            )[0]:
                self._tab = _PARAMETERS_TAB
                self._render_smarttouch_hint(device)
                if (
                    parameters_in_plugin(device)
                    and device.node_id not in self._edit_plugin_params_override
                ):
                    # The standard pages would let the plugin's settings be edited without it.
                    self._parameter_jump.forget()
                    with heading():
                        imgui.text_wrapped(S.PLUGIN_PARAMETERS_TITLE)
                    imgui.text_wrapped(S.PLUGIN_PARAMETERS_TEXT)
                    if imgui.button(S.PLUGIN_PARAMETERS_EDIT_ANYWAY):
                        self._edit_plugin_params_override.add(device.node_id)
                elif ui_nodes:
                    if self._parameter_jump.wanted(device.node_id) is not None:
                        # A search could hide the parameter.
                        self._param_filter = ""
                    self._param_filter = filter_box(
                        "##param_filter",
                        S.CONFIGURE_PARAM_FILTER_HINT,
                        self._param_filter,
                    )
                    differing = self._render_edit_targets(device, joint)
                    help_text = self._help_text(device) if self.show_help else None
                    imgui.begin_disabled(device.script_running)
                    render_ui_tree(
                        device,
                        ui_nodes,
                        self._dispatch_param,
                        filter_text=self._param_filter,
                        differing_refs=differing,
                        buttons=self._button_actions(multi=len(joint) > 1),
                        get_icon=self._icon_getter(device),
                        get_picture=self._picture_getter(device),
                        footer=(lambda h: self._render_help(help_text, h))
                        if help_text
                        else None,
                        footer_height=self._help_height() if help_text else 0.0,
                        channel_menu=self._channel_menu(device),
                        jump=self._parameter_jump,
                    )
                    imgui.end_disabled()
                elif not device.has_application:
                    imgui.text_disabled(S.CONFIGURE_NO_APPLICATION)
                else:
                    imgui.text_disabled(S.CONFIGURE_NO_DEVICES)
                imgui.end_tab_item()

            visible_cos = device.get_visible_com_objects()
            if imgui.begin_tab_item(
                f"{M.EDITOR_TAB_GROUP_OBJECTS.format(count=len(visible_cos))}{_GROUP_OBJECTS_TAB}",
                None,
                self._object_jump.tab_flags(device) if self._object_jump else 0,
            )[0]:
                self._tab = _GROUP_OBJECTS_TAB
                self._group_objects_table.render(
                    device, visible_cos, self._get_links, self._get_all_gas
                )
                imgui.end_tab_item()

            # "Channels" tab: repeating module instances (e.g. a DALI gateway's ECGs/groups) pivoted
            # into an editable table. Manufacturer-agnostic; only shown when the device has any.
            if module_tables:
                total = sum(len(t.rows) for t in module_tables)
                if imgui.begin_tab_item(
                    f"{S.EDITOR_TAB_MODULES.format(count=total)}###editor_tab_modules"
                )[0]:
                    self._module_filter = filter_box(
                        "##module_filter",
                        S.CONFIGURE_PARAM_FILTER_HINT,
                        self._module_filter,
                    )
                    differing = self._render_edit_targets(device, joint)
                    imgui.begin_disabled(device.script_running)
                    render_module_tables(
                        device,
                        module_tables,
                        self._dispatch_param,
                        filter_text=self._module_filter,
                        get_icon=self._icon_getter(device),
                        differing_refs=differing,
                    )
                    imgui.end_disabled()
                    imgui.end_tab_item()

            # "DALI (Bus)" tab: live commissioning of an MDT DALI gateway (scan/identify/install).
            # Only for MDT DALI apps and only when a renderer is wired (needs a bus connection).
            if (
                self._render_dali is not None
                and device.app is not None
                and is_dali_dca_app(device.app.id)
                and imgui.begin_tab_item(f"{M.EDITOR_TAB_DALI}###editor_tab_dali")[0]
            ):
                self._render_dali(device)
                imgui.end_tab_item()

            if (
                self._render_siemens_dali is not None
                and device.app is not None
                and (
                    siemens_classic_line_count(device.app.id)
                    or siemens_dali2_line_count(device.app.id)
                )
                and imgui.begin_tab_item(
                    f"{M.EDITOR_TAB_SIEMENS_DALI}###editor_tab_siemens_dali"
                )[0]
            ):
                self._render_siemens_dali(device)
                imgui.end_tab_item()

            if (
                self._render_abb_ibus is not None
                and device.app is not None
                and ibus_device(device.app.id) is not None
                and imgui.begin_tab_item(f"{IBUS.TAB}###editor_tab_abb_ibus")[0]
            ):
                self._render_abb_ibus(device)
                imgui.end_tab_item()

            if (
                self._render_carel is not None
                and is_carel(device)
                and imgui.begin_tab_item(f"{CAREL.TAB}###editor_tab_carel")[0]
            ):
                self._render_carel(device)
                imgui.end_tab_item()

            if (
                self._render_griesser is not None
                and is_griesser(device)
                and imgui.begin_tab_item(f"{GRIESSER.TAB}###editor_tab_griesser")[0]
            ):
                self._render_griesser(device)
                imgui.end_tab_item()

            if (
                self._render_griesser_jax is not None
                and is_griesser_jax(device)
                and imgui.begin_tab_item(
                    f"{GRIESSER_JAX.TAB}###editor_tab_griesser_jax"
                )[0]
            ):
                self._render_griesser_jax(device)
                imgui.end_tab_item()

            if (
                self._render_beg_dali is not None
                and is_beg_dali(device)
                and imgui.begin_tab_item(f"{BEG_DALI.TAB}###editor_tab_beg_dali")[0]
            ):
                self._render_beg_dali(device)
                imgui.end_tab_item()

            if (
                self._render_gira_dali is not None
                and device.app is not None
                and (
                    gira_dali_line_count(device.app.id)
                    or native_pages(device.app.id) is not None
                )
                and imgui.begin_tab_item(
                    f"{M.EDITOR_TAB_GIRA_DALI}###editor_tab_gira_dali"
                )[0]
            ):
                self._render_gira_dali(device)
                imgui.end_tab_item()

            for label, key, render in self._integration_tabs(device):
                if imgui.begin_tab_item(f"{label}###editor_tab_integration_{key}")[0]:
                    render(device)
                    imgui.end_tab_item()

            if (
                self._render_plugin_params is not None
                and self._has_plugin_tab(device)
                and imgui.begin_tab_item(
                    f"{S.EDITOR_TAB_PLUGIN_PARAMS}###editor_tab_plugin_params",
                    None,
                    self._plugin_tab_flags(device),
                )[0]
            ):
                self._render_plugin_params(device)
                imgui.end_tab_item()

            imgui.end_tab_bar()

    def _render_while_loading(self, device: Device, joint: list[Device]) -> bool:
        """What is known of a device without its application, while it or one selected with it
        loads: its group objects with their links. Its parameters follow once they are loaded and
        evaluated, in the same tabs. Returns whether that is all to show now: not once they are,
        and with another tab open (which the device may have, too) only for the moment in which
        the notice that it loads would only flash."""
        if all([self._ready(d) for d in joint]):
            self._loading_since = None
            # Set again by the tab that is open.
            self._tab = ""
            return False
        self._render_native_confirmation(device)
        now = time.monotonic()
        if self._loading_since is None or self._loading_since[0] != device.node_id:
            self._loading_since = (device.node_id, now)
        slow = now - self._loading_since[1] >= _LOADING_NOTICE_AFTER
        objects = device.known_com_objects
        if objects is None or self._tab not in (_PARAMETERS_TAB, _GROUP_OBJECTS_TAB):
            return not slow
        if not begin_tab_bar("##editor_tabs"):
            return True
        if imgui.begin_tab_item(
            f"{S.EDITOR_TAB_PARAMETERS.format(count='…')}{_PARAMETERS_TAB}"
        )[0]:
            self._tab = _PARAMETERS_TAB
            if slow:
                _render_loading_application()
            imgui.end_tab_item()
        if imgui.begin_tab_item(
            f"{M.EDITOR_TAB_GROUP_OBJECTS.format(count=len(objects))}{_GROUP_OBJECTS_TAB}"
        )[0]:
            self._tab = _GROUP_OBJECTS_TAB
            self._group_objects_table.render(
                device, objects, self._get_links, self._get_all_gas
            )
            imgui.end_tab_item()
        imgui.end_tab_bar()
        return True

    def _has_plugin_tab(self, device: Device) -> bool:
        return (
            self._render_plugin_params is not None
            and device.app is not None
            and (
                self._has_plugin_params(device)
                if self._has_plugin_params is not None
                else mapping_for_device(device) is not None
            )
        )

    def _render_smarttouch_hint(self, device: Device) -> None:
        """On a SmartTouch panel: where its configuration is, with a button to go there."""
        if not is_smarttouch(device) or not self._has_plugin_tab(device):
            return
        imgui.text_wrapped(
            S.SMARTTOUCH_PARAMETERS_HINT.format(tab=S.EDITOR_TAB_PLUGIN_PARAMS)
        )
        if imgui.button(
            S.SMARTTOUCH_OPEN_PLUGIN_CONFIG.format(tab=S.EDITOR_TAB_PLUGIN_PARAMS)
        ):
            self._select_plugin_tab = device.node_id
        imgui.separator()

    def _plugin_tab_flags(self, device: Device) -> int:
        """Selects the Plugin Config tab once after its button was pressed."""
        if self._select_plugin_tab != device.node_id:
            return int(imgui.TabItemFlags_.none)
        self._select_plugin_tab = None
        return int(imgui.TabItemFlags_.set_selected)

    def _render_manual_button(self, info: "DeviceInfo | None") -> bool:
        """Best-effort: find the device's manual and open it in the browser. Resolves via the KNX
        device database (parsed) and, failing that, a DuckDuckGo ``site:<manufacturer>`` search — see
        xknxeditor.app.doc_links. The lookup does network I/O, so it runs on a daemon thread and the
        browser is opened from there; the button shows a busy state meanwhile. Returns whether a
        button was shown (so the action row can place the next one beside it)."""
        if info is None or not (info.order_number or info.manufacturer_name):
            return False
        # OpenKNX devices (manufacturer KNX Association) have no manufacturer manual to find.
        if info.product_ref_id.startswith(_OPENKNX_PRODUCT_PREFIX):
            return False
        if self._manual_busy:
            imgui.begin_disabled(True)
            imgui.button(S.CONFIGURE_OPEN_MANUAL_BUSY)
            imgui.end_disabled()
            return True
        if imgui.button(S.CONFIGURE_OPEN_MANUAL):
            self._manual_busy = True
            threading.Thread(
                target=self._open_manual,
                args=(
                    info.manufacturer_name,
                    info.order_number,
                    info.product_name,
                    info.product_ref_id.split("_", 1)[0],
                ),
                daemon=True,
            ).start()
        if imgui.is_item_hovered():
            imgui.set_tooltip(S.CONFIGURE_OPEN_MANUAL_HINT)
        return True

    def _open_manual(
        self,
        manufacturer: str,
        order_number: str,
        product_name: str,
        manufacturer_id: str | None = None,
    ) -> None:
        """Resolve and open the manual URL off the UI thread; always opens something (KNX search as
        last resort). Only touches ``open_url`` and a plain bool flag, never imgui."""
        _log.info("open manual", manufacturer=manufacturer, order=order_number)
        try:
            url = doc_links.resolve_manual_url(
                manufacturer,
                order_number,
                product_name,
                manufacturer_id=manufacturer_id,
            ) or doc_links.knx_search_url(order_number, manufacturer)
            open_url(url)
            _log.info("manual opened", url=url)
        except Exception as exc:
            _log.warning("manual lookup failed", order=order_number, error=str(exc))
        finally:
            self._manual_busy = False

    def _ui_derived_tables(
        self, ui_nodes: list[UiNode]
    ) -> tuple[int, list[ModuleTable]]:
        """Parameter count and module ("Channels") tables for the device UI tree, cached for the
        list ``ui_nodes``. Both walk the whole tree (count_parameters, build_module_tables with regex) and
        ran every frame of the Configure panel — build_module_tables even when its tab is inactive,
        only to decide tab visibility. device.get_ui() returns a fresh list after a parameter edit, so
        this recomputes exactly then."""
        if self._ui_derived_nodes is not ui_nodes or self._ui_derived is None:
            self._ui_derived = (
                count_parameters(ui_nodes),
                build_module_tables(ui_nodes),
            )
            self._ui_derived_nodes = ui_nodes
        return self._ui_derived

    def _render_master_reset(self, device: Device, enabled: bool) -> None:
        """Destructive master-reset action: a button opening a confirm popup with an erase-type
        picker; the reset only fires after an explicit acknowledge checkbox + button."""
        if self._on_master_reset_device is None:
            return
        imgui.begin_disabled(not enabled)
        if imgui.button(S.BTN_RESET_DEVICE):
            self._reset_armed = False
            self._reset_erase_idx = 0
            self._reset_node_id = device.node_id
            imgui.open_popup(M.RESET_POPUP_TITLE)
        imgui.end_disabled()
        if not begin_dialog(M.RESET_POPUP_TITLE):
            return
        if self._reset_node_id != device.node_id:
            # Another device is shown, e.g. because an MCP client deleted the one asked about.
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.push_text_wrap_pos(px(360.0))
        imgui.text_colored(status_color("warning"), S.RESET_WARNING)
        imgui.pop_text_wrap_pos()
        presets = reset_presets()
        # The label left of the drop-down, which ends where the warning wraps.
        imgui.align_text_to_frame_padding()
        imgui.text(S.RESET_TYPE)
        value_x = label_column_width(S.RESET_TYPE, minimum=80.0)
        imgui.same_line(value_x)
        imgui.set_next_item_width(px(360.0) - value_x)
        _, self._reset_erase_idx = combo(
            "##reset_type", self._reset_erase_idx, [label for label, _ in presets]
        )
        _, self._reset_armed = checkbox(S.RESET_CONFIRM, self._reset_armed)
        clicked = dialog_buttons(
            S.RESET_EXECUTE, S.BTN_CANCEL, enabled=[self._reset_armed, True]
        )
        if clicked == 0:
            _, code = presets[self._reset_erase_idx]
            self._on_master_reset_device(device, code)
            imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _matching_count(self, device: Device) -> int:
        """Number of devices (incl. this one) running the same application program."""
        app_id = getattr(device.app, "id", None)
        if app_id is None:
            return 1
        return sum(
            1 for d in self._get_devices() if getattr(d.app, "id", None) == app_id
        )

    def _render_edit_targets(
        self, device: Device, joint: list[Device]
    ) -> frozenset[str]:
        """What an edit in the tab changes besides the shown device: the devices selected with it
        or, to choose, all identical ones or all channels. Returns the parameters whose value
        differs between the selected devices."""
        if len(joint) > 1:
            imgui.text_disabled(
                S.CONFIGURE_MULTI_EDIT(len(joint)).format(count=len(joint))
            )
            return self._differing_refs(joint)
        self._diff_devices = []
        if (
            self._render_multi_fill_toggle(device)
            and self._on_param_change_channels is not None
        ):
            _same_line_if_fits_checkbox(S.CONFIGURE_APPLY_ALL_CHANNELS)
        if self._on_param_change_channels is not None:
            _, self._apply_all_channels = checkbox(
                S.CONFIGURE_APPLY_ALL_CHANNELS, self._apply_all_channels
            )
        return frozenset()

    def _render_multi_fill_toggle(self, device: Device) -> bool:
        """Multi-fill toggle: apply parameter edits to all identical devices at once. Returns
        whether it is shown."""
        if self._on_param_change_all is None:
            return False
        count = self._matching_count(device)
        if count <= 1:
            self._apply_all = False
            return False  # nothing to fill into
        _, self._apply_all = checkbox(
            S.CONFIGURE_APPLY_ALL(count).format(count=count), self._apply_all
        )
        return True

    def _joint_devices(self, primary: Device) -> list[Device]:
        """Selected devices (incl. the primary) that share the primary's application. The primary is
        first, because the history names a joint edit after the first device it changes. The others
        keep the order of ``get_devices``. Only these can be jointly edited (ref_ids are app-scoped).
        Returns just ``[primary]`` when multi-select is not wired or the selection is a single row.
        While the device shown before the selection changed stays shown, these are the devices that
        were edited together with it, not those selected now."""
        if (
            self._get_selected_node_ids is None
            or self._on_param_change_selected is None
        ):
            return [primary]
        if self._holding:
            ids = set(self._multi_targets)
            if primary.node_id not in ids:
                return [primary]
        else:
            ids = self._get_selected_node_ids()
        if len(ids) <= 1:
            return [primary]
        app_id = getattr(primary.app, "id", None)
        joint = [
            d
            for d in self._get_devices()
            if d.node_id in ids and getattr(d.app, "id", None) == app_id
        ]
        if all(d.node_id != primary.node_id for d in joint):
            joint.insert(0, primary)
        joint.sort(key=lambda d: d.node_id != primary.node_id)
        return joint

    def _differing_refs(self, joint: list[Device]) -> frozenset[str]:
        """Cached set of ref_ids whose value diverges across ``joint``. Recomputed only when the
        selection changes (computing it builds every device's DynamicUI, far too costly per frame),
        when a device was built again (undo/redo, import, any _bump that recreates Device objects)
        and after an edit of them (see _apply_param). Not for the moment they stay shown after
        the selection changed."""
        if self._holding:
            return self._diff_refs
        kept = self._diff_devices
        if len(kept) != len(joint) or any(
            a is not b for a, b in zip(kept, joint, strict=True)
        ):
            self._diff_devices = joint
            self._diff_refs = differing_param_refs(joint)
        return self._diff_refs

    def _button_actions(self, *, multi: bool) -> ButtonActions | None:
        """Buttons act on one device only, so they are disabled in a multi-device edit."""
        buttons = self._buttons
        if buttons is None or not multi:
            return buttons
        return ButtonActions(
            on_click=buttons.on_click,
            state=lambda _d, _b: (False, None),
            error=buttons.error,
        )

    def _icon_getter(self, device: Device) -> Callable[[str], Icon | None] | None:
        get_icon = self._get_icon
        if get_icon is None:
            return None
        return lambda name: get_icon(device, name)

    def _picture_getter(self, device: Device) -> Callable[[str], Picture | None] | None:
        get_picture = self._get_picture
        if get_picture is None:
            return None
        return lambda ref_id: get_picture(device, ref_id)

    def _help_text(self, device: Device) -> str | None:
        selected = take_selected_help()
        if selected is not None:
            self._help = (device.node_id, selected)
        if self._help is None:
            return None
        node_id, context = self._help
        if node_id != device.node_id:
            return None
        if self._get_help is None:
            return None
        return self._get_help(device, context) or None

    def _help_height(self) -> float:
        """Height of the splitter and pane of the help below the parameters."""
        return _help_splitter_height() + self._help_pane_height()

    @staticmethod
    def _help_setting() -> tuple[str, float]:
        """The setting that keeps the help's height in the current window, and its default."""
        if stacked_layout():
            return _HELP_HEIGHT_NARROW_SETTING, _HELP_HEIGHT_NARROW
        return _HELP_HEIGHT_SETTING, _HELP_HEIGHT

    def _help_pane_height(self) -> float:
        key, default = self._help_setting()
        if key not in self._help_pane_h:
            stored = number(load_settings("app").get(key), 0.0, _HELP_HEIGHT_MAX)
            self._help_pane_h[key] = px(stored or default)
        return self._help_pane_h[key]

    def reset_help_height(self) -> None:
        """The help's height back to its default, in the usual and the narrow editor."""
        self._help_pane_h.clear()
        data = load_settings("app")
        for key in (_HELP_HEIGHT_SETTING, _HELP_HEIGHT_NARROW_SETTING):
            data.pop(key, None)
        save_settings("app", data)

    def _save_help_height(self) -> None:
        key, _ = self._help_setting()
        data = load_settings("app")
        data[key] = round(self._help_pane_height() / px(1.0), 1)
        save_settings("app", data)

    def _render_help_splitter(self) -> None:
        """The line above the help, which resizes the help when dragged."""
        top_left = imgui.get_cursor_screen_pos()
        width = imgui.get_content_region_avail().x
        imgui.invisible_button(
            "##help_splitter", imgui.ImVec2(width, _help_splitter_height())
        )
        hovered = imgui.is_item_hovered()
        active = imgui.is_item_active()
        if hovered or active:
            imgui.set_mouse_cursor(imgui.MouseCursor_.resize_ns)
        if active:
            line = imgui.get_text_line_height_with_spacing()
            height = self._help_pane_height() - imgui.get_io().mouse_delta.y
            self._help_pane_h[self._help_setting()[0]] = min(
                max(height, line * 2), line * 40
            )
        if imgui.is_item_deactivated():
            self._save_help_height()
        # In the color of the line beside the page tree; the theme's while hovered or dragged.
        color = imgui.get_color_u32(
            imgui.Col_.separator_active
            if active
            else imgui.Col_.separator_hovered
            if hovered
            else pane_line()
        )
        # The line right below the parameters, the rest on the help's background.
        line_bottom = top_left.y + px(_HELP_LINE)
        draw_list = imgui.get_window_draw_list()
        draw_list.add_rect_filled(
            top_left, imgui.ImVec2(top_left.x + width, line_bottom), color
        )
        draw_list.add_rect_filled(
            imgui.ImVec2(top_left.x, line_bottom),
            imgui.ImVec2(top_left.x + width, top_left.y + _help_splitter_height()),
            imgui.get_color_u32(side_background()),
        )

    def _render_help(self, text: str, height: float) -> None:
        # The splitter right below the parameters and the help right below it, without the spacing
        # between items.
        spacing = imgui.get_style().item_spacing.y
        _move_cursor_up(spacing)
        height += spacing
        top = imgui.get_cursor_screen_pos().y
        self._render_help_splitter()
        _move_cursor_up(spacing)
        pane = height - (imgui.get_cursor_screen_pos().y - top)
        # No frame of its own: the help text on the page tree's background, with a scrollbar at the
        # right edge when it is longer than the pane.
        imgui.push_style_var(imgui.StyleVar_.window_padding, px_vec2(*_HELP_PADDING))
        with child_background(side_background()):
            help_open = imgui.begin_child(
                "##param_help",
                imgui.ImVec2(0, max(pane, 1.0)),
                imgui.ChildFlags_.always_use_window_padding,
            )
        imgui.pop_style_var()
        if help_open:
            render_markdown(text, selection=self._help_selection)
        imgui.end_child()

    def _dispatch_param(self, device: Device, ref_id: str, value: str) -> None:
        from xknxeditor.app.native_pages import NativeConfirmationRequired

        try:
            self._apply_param(device, ref_id, value)
        except NativeConfirmationRequired as exc:
            self._native_confirmation = (
                device,
                ref_id,
                value,
                str(exc),
                self._edit_targets(),
            )

    def _edit_targets(self) -> _EditTargets:
        return _EditTargets(
            tuple(self._multi_targets), self._apply_all, self._apply_all_channels
        )

    def _render_native_confirmation(self, device: Device) -> None:
        from xknxeditor.app.native_pages import confirmed_native_changes

        pending = self._native_confirmation
        if pending is None:
            return
        source, ref, value, message, targets = pending
        if (
            source.node_id != device.node_id
            or source.app is not device.app
            # It would change other devices or channels than it was asked for.
            or targets != self._edit_targets()
        ):
            self._native_confirmation = None
            return
        imgui.text_wrapped(message)
        if imgui.button(S.BTN_YES + "###native-confirm"):
            self._native_confirmation = None
            with confirmed_native_changes():
                self._dispatch_param(device, ref, value)
        imgui.same_line()
        if imgui.button(S.BTN_CANCEL + "###native-cancel"):
            self._native_confirmation = None

    def _apply_param(self, device: Device, ref_id: str, value: str) -> None:
        """Route a parameter edit: to the whole selected same-app subset (multi mode), to all
        identical devices (multi-fill toggle), to all channels, to both, or to just this device."""
        if self._multi_targets and self._on_param_change_selected is not None:
            self._on_param_change_selected(self._multi_targets, ref_id, value)
            # Compared again: a device may have kept its value.
            self._diff_devices = []
        elif (
            self._apply_all
            and self._apply_all_channels
            and self._on_param_change_everywhere is not None
        ):
            self._on_param_change_everywhere(device, ref_id, value)
        elif self._apply_all and self._on_param_change_all is not None:
            self._on_param_change_all(device, ref_id, value)
        elif self._apply_all_channels and self._on_param_change_channels is not None:
            # The edit and the same edit in every other channel of this device, as one undo step.
            self._on_param_change_channels(device, ref_id, value)
        else:
            self._on_param_change(device, ref_id, value)

    def _render_load_procedures(self, device: Device) -> None:
        if device.app is None:
            return
        lp = device.app.load_procedures
        procedures = getattr(lp, "procedures", None)
        if not procedures:
            return
        total_steps = sum(len(p.steps) for p in procedures)
        if not collapsing_header(S.CONFIGURE_LOAD_PROCEDURES.format(count=total_steps)):
            return
        imgui.text_disabled(getattr(lp, "style", ""))
        for i, proc in enumerate(procedures):
            procedure = S.LOAD_PROCEDURE(len(proc.steps)).format(
                number=i + 1, count=len(proc.steps)
            )
            label = f"{procedure}##lp{i}"
            if tree_node(label):
                _table_flags = (
                    imgui.TableFlags_.borders_outer
                    | imgui.TableFlags_.borders_inner_v
                    | imgui.TableFlags_.sizing_stretch_prop
                    | imgui.TableFlags_.resizable
                    | imgui.TableFlags_.reorderable
                )
                if begin_data_table(f"##lpt{i}", 3, _table_flags):
                    stretch = imgui.TableColumnFlags_.width_stretch
                    imgui.table_setup_column(S.LOAD_COL_KIND, stretch, 0.3)
                    imgui.table_setup_column(S.LOAD_COL_APPLIES_TO, stretch, 0.15)
                    imgui.table_setup_column(S.LOAD_COL_DETAILS, stretch, 0.55)
                    data_table_headers()
                    for step in proc.steps:
                        imgui.table_next_row()
                        imgui.table_set_column_index(0)
                        imgui.text(step.kind)
                        imgui.table_set_column_index(1)
                        imgui.text_disabled(step.applies_to)
                        imgui.table_set_column_index(2)
                        imgui.text_disabled(step.details)
                    imgui.end_table()
                imgui.tree_pop()

    def _render_ip_config(self, device: Device) -> None:
        """The IP settings of an IP device (its hardware is IP-enabled). When its application
        leaves them to the tool: whether it obtains its address automatically or uses a static
        one, and its MAC address. Then the address it was assigned (automatically, or when the
        application sets its IP configuration itself) or the static address, subnet mask and
        default gateway, and on an IP medium the routing multicast address. An address is stored
        when its field is left; one that cannot be read keeps its text and shows why."""
        settings = (
            self._get_ip_settings(device.node_id)
            if self._get_ip_settings is not None
            else None
        )
        if settings is None:
            return
        if self._ip_device != device.node_id:
            self._ip_buffers = {}
            self._ip_error = None
            self._ip_device = device.node_id
        imgui.spacing()
        if not collapsing_header(M.CONFIGURE_IP_CONFIG):
            return
        fixed = settings.tool_managed and settings.assign == ASSIGN_FIXED
        if settings.tool_managed:
            if radio_button(S.CONFIGURE_IP_AUTOMATIC, not fixed) and fixed:
                self._ip_edit(device, "assign", ASSIGN_AUTO)
            if radio_button(S.CONFIGURE_IP_STATIC, fixed) and not fixed:
                self._ip_edit(device, "assign", ASSIGN_FIXED)
        if fixed:
            for label, field, value in (
                (M.CONFIGURE_IP_ADDRESS, "ip_address", settings.ip_address),
                (S.CONFIGURE_IP_SUBNET, "subnet_mask", settings.subnet_mask),
                (S.CONFIGURE_IP_GATEWAY, "default_gateway", settings.default_gateway),
            ):
                self._ip_input(device, label, field, value or NONE_ADDRESS)
        else:
            self._ip_input(
                device,
                S.CONFIGURE_IP_ASSIGNED,
                "assigned",
                known_address(settings.ip_address) or "",
            )
        if settings.tool_managed:
            self._ip_read_only(
                S.CONFIGURE_IP_MAC, settings.mac_address or S.CONFIGURE_IP_UNKNOWN
            )
        if settings.multicast_address:
            self._ip_read_only(S.MULTICAST_ADDRESS, settings.multicast_address)

    def _ip_input(self, device: Device, label: str, field: str, value: str) -> None:
        """An address of the IP settings with its label; stored when the field is left. An
        empty assigned address stores none."""
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(label)
        imgui.same_line(self._label_w)
        before = self._ip_buffers.get(field, value)
        imgui.set_next_item_width(min(px(220), imgui.get_content_region_avail().x))
        _, buffer = imgui.input_text_with_hint(
            f"##ip_{field}",
            S.CONFIGURE_IP_UNKNOWN if field == "assigned" else "",
            before,
        )
        self._ip_buffers[field] = buffer
        left = finished_edit(before, buffer)
        if left and self._ip_error is not None and self._ip_error[0] == field:
            self._ip_error = None
        if left and buffer != value:
            if field != "assigned":
                self._ip_edit(device, field, buffer, buffer)
            elif buffer.strip() or value:
                self._ip_edit(device, field, buffer.strip() or NO_ADDRESS, buffer)
        rejected = self._ip_error is not None and self._ip_error[0] == field
        if not imgui.is_item_active() and buffer != value and not rejected:
            self._ip_buffers[field] = value
        if rejected and self._ip_error is not None:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            _, message, text = self._ip_error
            # Told on as long as the refused text is in the field, not once it is corrected.
            imgui.text_wrapped(refused(message) if buffer == text else message)
            imgui.pop_style_color()

    def _ip_read_only(self, label: str, value: str) -> None:
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(label)
        imgui.same_line(self._label_w)
        imgui.begin_disabled()
        imgui.set_next_item_width(min(px(220), imgui.get_content_region_avail().x))
        imgui.input_text(f"##ip_{label}", value, imgui.InputTextFlags_.read_only)
        imgui.end_disabled()

    def _ip_edit(self, device: Device, field: str, value: str, text: str = "") -> None:
        """Store one change of the IP settings; a rejected address keeps its field's ``text``."""
        if self._on_ip_settings_change is None:
            return
        keyword = "ip_address" if field == "assigned" else field
        error = self._on_ip_settings_change(device.node_id, **{keyword: value})
        self._ip_error = (field, error, text) if error else None

    def _render_additional_addresses(self, device: Device) -> None:
        """The device's additional individual addresses (the tunnelling addresses of an IP
        interface): per entry its address, name and description, all editable, and the button that
        assigns the missing addresses; below them the group addresses assigned to its tunnels and
        other bus interfaces. Shown when the device has entries or its application has some, or
        bus interfaces (a USB interface has only that); a rejected edit shows its message above
        the table."""
        info = self._get_device_info(device.node_id)
        entries = list(info.additional_addresses) if info is not None else []
        # The application's number needs the parsed application: only read it once it is loaded.
        count = (
            self._get_additional_address_count(device)
            if self._get_additional_address_count is not None and self._ready(device)
            else 0
        )
        rows = max(len(entries), count)
        tunnels = self._tunnel_group_addresses
        # As the number: only once the application is loaded.
        if not self._ready(device) or not self._get_bus_interfaces(device.node_id):
            tunnels = None
        if rows == 0:
            if tunnels is not None:
                imgui.spacing()
                if collapsing_header(S.TUNNEL_GAS_SECTION):
                    tunnels.render_list(device.node_id)
            return
        if self._additional_device != device.node_id:
            self._additional_buffers = {}
            self._additional_error = ""
            self._additional_device = device.node_id
        imgui.spacing()
        if not collapsing_header(M.CONFIGURE_ADDITIONAL_ADDRESSES):
            return
        self._render_additional_table(device, entries, rows)
        if tunnels is not None:
            imgui.spacing()
            imgui.separator_text(S.TUNNEL_GAS_SECTION)
            tunnels.render_list(device.node_id)

    def _render_additional_table(
        self, device: Device, entries: "list[AdditionalAddressInfo]", rows: int
    ) -> None:
        """The table of the additional addresses, with the button above it."""
        if self._on_assign_additional_addresses is not None:
            missing = rows > len(entries) or any(e.address is None for e in entries)
            imgui.begin_disabled(not missing)
            if imgui.button(S.BTN_ASSIGN_ADDITIONAL_ADDRESSES):
                self._additional_error = (
                    self._on_assign_additional_addresses(device) or ""
                )
            imgui.end_disabled()
        if self._additional_error:
            imgui.push_style_color(imgui.Col_.text, status_color("error"))
            imgui.text_wrapped(self._additional_error)
            imgui.pop_style_color()
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.resizable
        )
        if not begin_data_table("##additional_addresses", 4, flags):
            return
        imgui.table_setup_column(
            S.ADDITIONAL_ADDRESS_INDEX, imgui.TableColumnFlags_.width_fixed
        )
        imgui.table_setup_column(S.CONFIGURE_ADDITIONAL_ADDRESS)
        imgui.table_setup_column(M.CONFIGURE_NAME)
        imgui.table_setup_column(S.CONFIGURE_DESCRIPTION)
        data_table_headers()
        by_index = {entry.index: entry for entry in entries}
        for index in range(1, rows + 1):
            entry = by_index.get(index)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(str(index))
            for field, value in (
                ("address", (entry.address or "") if entry is not None else ""),
                ("name", entry.name if entry is not None else ""),
                ("description", entry.description if entry is not None else ""),
            ):
                imgui.table_next_column()
                self._additional_input(device, index, field, value)
        imgui.end_table()

    def _additional_input(
        self, device: Device, index: int, field: str, value: str
    ) -> None:
        """One field of an additional address; an edit is stored when the field is left."""
        key = f"{field}:{index}"
        before = self._additional_buffers.get(key, value)
        imgui.set_next_item_width(-1)
        if field == "name":
            _, buffer = limited_input(f"##additional_{key}", before, MAX_NAME)
        else:
            _, buffer = imgui.input_text(f"##additional_{key}", before)
        self._additional_buffers[key] = buffer
        if (
            finished_edit(before, buffer)
            and buffer != value
            and self._on_additional_address_change is not None
        ):
            self._additional_error = refused(
                self._on_additional_address_change(device, index, field, buffer)
            )
        if not imgui.is_item_active() and buffer != value:
            self._additional_buffers[key] = value

    def _render_ip_secure(self, device: Device) -> None:
        """The KNX IP Secure settings of a secure IP device: its commissioning password, its
        authentication code, whether its tunnels are secured and the password of each bus
        interface (with its user id), all editable. The passwords are hidden unless shown."""
        settings = (
            self._get_ip_secure(device) if self._get_ip_secure is not None else None
        )
        if settings is None:
            return
        if self._ip_secure_device != device.node_id:
            self._ip_secure_buffers = {}
            self._ip_secure_device = device.node_id
            self._ip_secure_show = False
        imgui.spacing()
        if not collapsing_header(S.CONFIGURE_IP_SECURE):
            return
        _, self._ip_secure_show = checkbox(
            S.CONFIGURE_IP_SECURE_SHOW, self._ip_secure_show
        )
        changed, secure = checkbox(
            S.CONFIGURE_IP_SECURE_TUNNELLING, settings.secure_tunnelling
        )
        if changed:
            self._ip_secure_edit(device, "secure_tunnelling", secure)
        for key, label, value in (
            (
                "commissioning_password",
                S.CONFIGURE_IP_SECURE_PASSWORD,
                settings.commissioning_password,
            ),
            (
                "authentication_code",
                S.CONFIGURE_IP_SECURE_AUTHENTICATION,
                settings.authentication_code,
            ),
        ):
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(label)
            imgui.same_line(self._label_w)
            self._ip_secure_input(device, key, value, key)
        if not settings.interfaces:
            return
        imgui.spacing()
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.reorderable
        )
        if not begin_data_table("##ip_secure_interfaces", 3, flags):
            return
        imgui.table_setup_column(S.CONFIGURE_IP_SECURE_INTERFACE)
        imgui.table_setup_column(
            S.CONFIGURE_IP_SECURE_USER, imgui.TableColumnFlags_.width_fixed
        )
        imgui.table_setup_column(S.CONFIGURE_IP_SECURE_INTERFACE_PASSWORD)
        data_table_headers()
        for interface in settings.interfaces:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            if interface.access == "Routing":
                imgui.text(S.CONFIGURE_IP_SECURE_ROUTING)
            else:
                imgui.text(
                    S.CONFIGURE_IP_SECURE_TUNNEL.format(
                        address=interface.address or "-"
                    )
                )
            imgui.table_next_column()
            imgui.text("-" if interface.user_id is None else str(interface.user_id))
            imgui.table_next_column()
            self._ip_secure_input(
                device,
                f"interface:{interface.ref_id}",
                interface.password,
                "interface_password",
                interface.ref_id,
            )
        imgui.end_table()

    def _ip_secure_input(
        self, device: Device, key: str, value: str, field: str, ref: str = ""
    ) -> None:
        """A KNX IP Secure password field (hidden unless shown) with a copy button; an edit is
        stored when the field is left."""
        button_w = icon_button_width(ICON_COPY) + imgui.get_style().item_spacing.x
        before = self._ip_secure_buffers.get(key, value)
        imgui.set_next_item_width(
            max(px(80), imgui.get_content_region_avail().x - button_w)
        )
        flags = (
            imgui.InputTextFlags_.none
            if self._ip_secure_show
            else imgui.InputTextFlags_.password
        )
        _, buffer = imgui.input_text(f"##ip_secure_{key}", before, flags)
        self._ip_secure_buffers[key] = buffer
        if finished_edit(before, buffer) and buffer != value:
            self._ip_secure_edit(device, field, (ref, buffer) if ref else buffer)
        if not imgui.is_item_active() and buffer != value:
            self._ip_secure_buffers[key] = value
        imgui.same_line()
        if (
            copy_button(f"ip_secure_{key}", value, S.CONFIGURE_IP_SECURE_COPY)
            and self._notify is not None
        ):
            self._notify(S.CONFIGURE_COPIED)

    def _ip_secure_edit(self, device: Device, field: str, value: object) -> None:
        if self._on_ip_secure_change is None:
            return
        error = self._on_ip_secure_change(device, field, value)
        if error and self._warn is not None:
            self._warn(error)

    def _render_label_value(self, label: str, value: str) -> None:
        imgui.text_disabled(label)
        imgui.same_line(self._label_w)
        self._value_copy(value)

    def _value_copy(self, value: str) -> None:
        """Render a field value as a full-width click-to-copy target (or ``-`` when empty)."""
        if not value:
            imgui.text_disabled("-")
            return
        # The value is a click target: click anywhere on it to copy, with a short "Copied" toast. A
        # per-frame sequence makes the id unique even when the same label+value appears twice (e.g.
        # "Applikationsversion V38" in the catalog and live sections), which would otherwise trigger
        # imgui's conflicting-ID warning.
        self._lv_seq += 1
        if imgui.selectable(f"{value}##copy_{self._lv_seq}", False)[0]:
            imgui.set_clipboard_text(value)
            if self._notify is not None:
                self._notify(S.CONFIGURE_COPIED)
        if imgui.is_item_hovered():
            imgui.set_tooltip(S.CONFIGURE_COPY_HINT)

    def _render_detail_grid(self, pairs: list[tuple[str, str]]) -> None:
        """Lay out label/value detail pairs in as many side-by-side columns as the panel width
        allows (1-3), so a long list of fields stays compact instead of one tall stack. Falls back
        to a single column on a narrow panel."""
        if not pairs:
            return
        avail = imgui.get_content_region_avail().x
        # Each column group needs the shared label width plus a readable value column.
        group_w = self._label_w + px(160)
        ncols = max(1, min(3, len(pairs), int(avail // group_w) if group_w > 0 else 1))
        if ncols <= 1:
            for label, value in pairs:
                self._render_label_value(label, value)
            return
        if not imgui.begin_table("##detail_grid", ncols * 2):
            return
        for i in range(ncols):
            imgui.table_setup_column(
                f"l{i}", imgui.TableColumnFlags_.width_fixed, self._label_w
            )
            imgui.table_setup_column(f"v{i}", imgui.TableColumnFlags_.width_stretch)
        for idx, (label, value) in enumerate(pairs):
            if idx % ncols == 0:
                imgui.table_next_row()
            col = (idx % ncols) * 2
            imgui.table_set_column_index(col)
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(label)
            imgui.table_set_column_index(col + 1)
            self._value_copy(value)
        imgui.end_table()

    def _resolved_scope(self, device: Device) -> DownloadScope:
        scope = self._download_scope
        if self._get_program_scope is None:
            return scope
        return self._get_program_scope(device, scope)

    def _program_serial(
        self, device: Device, scope: DownloadScope
    ) -> tuple[bytes | None, str | None]:
        """The serial number a download of ``scope`` can write the individual address by, and the
        other device of the project that has it too. A full download uses it by itself: there it
        is only told when another device has it."""
        if scope not in (DownloadScope.INDIVIDUAL_ADDRESS, DownloadScope.FULL):
            return None, None
        if scope is DownloadScope.FULL and not (
            self._use_serial_number_default and self._use_serial_number_default()
        ):
            return None, None
        serial = self._project_serial(device)
        owner = (
            self._find_serial_owner(device, serial)
            if serial is not None and self._find_serial_owner is not None
            else None
        )
        if scope is DownloadScope.FULL and owner is None:
            return None, None
        return serial, owner

    def _direct_program_request(self, device: Device) -> ProgramRequest | None:
        scope = self._download_scope
        serial, owner = self._program_serial(device, self._resolved_scope(device))
        use_serial = bool(
            serial is not None
            and self._use_serial_number_default
            and self._use_serial_number_default()
        )
        return direct_program_request(
            scope,
            plugin_required=(
                not scope.individual_address_only
                and download_needs_plugin_confirmation(
                    device, read_capabilities=self._plugin_capabilities
                )
            ),
            use_serial_number=use_serial,
            serial_owner=owner,
        )

    def _program_dialog(self, device: Device) -> tuple[str, str]:
        """Title and confirm button of the dialog a Program press opens when it has to ask
        something first (see direct_program_request)."""
        scope = self._download_scope
        if scope is DownloadScope.UNLOAD:
            return S.PROGRAM_UNLOAD_TITLE, M.SCOPE_UNLOAD
        if scope is DownloadScope.UNLOAD_ALL:
            return M.SCOPE_UNLOAD_ALL, M.SCOPE_UNLOAD
        if scope is DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS:
            return M.SCOPE_OVERWRITE_INDIVIDUAL_ADDRESS, S.BTN_OVERWRITE_ADDRESS
        if self._program_plugin_required and not scope.individual_address_only:
            return S.PROGRAM_PLUGIN_TITLE, S.BTN_PROGRAM_DEVICE
        return S.PROGRAM_SERIAL_USED_TITLE, S.BTN_PROGRAM_DEVICE

    def _render_program_confirm(self, device: Device) -> None:
        title, confirm = self._program_dialog(device)
        if not begin_dialog(f"{title}{_PROGRAM_DIALOG_ID}"):
            return
        if self._program_node_id != device.node_id:
            # Another device is shown meanwhile, e.g. because an MCP client deleted the one
            # asked about.
            imgui.close_current_popup()
            end_dialog()
            return
        scope = self._download_scope
        address = device.individual_address or "?"
        serial, owner = self._program_serial(device, self._program_scope)
        use_serial = serial is not None and self._program_use_serial
        plugin_required = (
            self._program_plugin_required and not scope.individual_address_only
        )
        imgui.push_text_wrap_pos(px(420.0))
        imgui.text_wrapped(device_label(device))
        imgui.spacing()
        if scope is DownloadScope.UNLOAD:
            imgui.text_wrapped(S.PROGRAM_UNLOAD_TEXT.format(address=address))
        elif scope is DownloadScope.UNLOAD_ALL:
            imgui.text_wrapped(
                S.PROGRAM_UNLOAD_ALL_TEXT.format(
                    address=address, unloaded=self._get_unloaded_address(device)
                )
            )
        elif scope is DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS:
            imgui.text_wrapped(S.PROGRAM_OVERWRITE_TEXT.format(address=address))
        elif use_serial and serial is not None:
            imgui.text_wrapped(
                S.PROGRAM_ADDRESS_SERIAL_TEXT.format(
                    address=address, serial=serial_text(serial)
                )
            )
        elif scope is DownloadScope.INDIVIDUAL_ADDRESS or serial is not None:
            imgui.text_wrapped(S.PROGRAM_ADDRESS_TEXT.format(address=address))
        if scope in (
            DownloadScope.UNLOAD,
            DownloadScope.UNLOAD_ALL,
        ) and self._is_coupler(device.node_id):
            imgui.spacing()
            imgui.text_wrapped(S.PROGRAM_UNLOAD_COUPLER_TEXT)
        imgui.pop_text_wrap_pos()
        imgui.spacing()
        if serial is not None:
            _, self._program_use_serial = checkbox(
                S.PROGRAM_USE_SERIAL_NUMBER, self._program_use_serial
            )
            if use_serial and owner is not None:
                imgui.text_colored(
                    status_color("warning"),
                    M.SERIAL_NUMBER_ALREADY_USED.format(device=owner),
                )
            imgui.spacing()
        address_error: str | None = None
        current_address: str | None = None
        if scope is DownloadScope.OVERWRITE_INDIVIDUAL_ADDRESS:
            imgui.align_text_to_frame_padding()
            imgui.text(S.OVERWRITE_CURRENT_ADDRESS)
            imgui.same_line()
            imgui.set_next_item_width(px(120.0))
            if imgui.is_window_appearing():
                imgui.set_keyboard_focus_here()
            _, self._overwrite_current_address = imgui.input_text(
                "##overwrite_current_address", self._overwrite_current_address
            )
            current_address, address_error = overwrite_current_address(
                self._overwrite_current_address, device.individual_address
            )
            if address_error is not None and self._overwrite_current_address.strip():
                imgui.text_colored(status_color("error"), address_error)
            imgui.spacing()
        if plugin_required:
            imgui.push_text_wrap_pos(px(420.0))
            warning = {
                PluginConfirmation.HARDWARE: S.PLUGIN_DOWNLOAD_WARNING,
                PluginConfirmation.CONFIGURATION: M.PLUGIN_DOWNLOAD_OVERWRITES,
                PluginConfirmation.INCOMPLETE: M.PLUGIN_DOWNLOAD_INCOMPLETE,
            }[self._program_plugin_confirmation]
            imgui.text_colored(status_color("warning"), warning)
            imgui.pop_text_wrap_pos()
            _, self._program_without_plugin = checkbox(
                S.PLUGIN_DOWNLOAD_CONFIRM, self._program_without_plugin
            )
            imgui.spacing()
        can_program = (
            not plugin_required or self._program_without_plugin
        ) and address_error is None
        clicked = dialog_buttons(confirm, S.BTN_CANCEL, enabled=[can_program, True])
        if clicked == 0:
            if self._on_program_device is not None:
                self._on_program_device(
                    device,
                    ProgramRequest(
                        scope=scope,
                        without_plugin=plugin_required,
                        current_address=current_address,
                        use_serial_number=use_serial and scope.individual_address_only,
                        shared_serial_number=use_serial if owner is not None else None,
                    ),
                )
            imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _scope_combo_width(self) -> float:
        style = imgui.get_style()
        return (
            max(imgui.calc_text_size(label).x for label in _scope_labels())
            + style.frame_padding.x * 2
            + imgui.get_frame_height()
        )

    def _capabilities(self, device: Device) -> PluginCapabilities | None:
        """What the device's plug-in allows; ValueError when it cannot be used, and also while
        the device's application loads in the background (it may name the plug-in): the
        application is not loaded on the UI thread for this."""
        if not self._ready(device):
            raise ValueError("Application program is loading")
        if self._plugin_capabilities is not None:
            return self._plugin_capabilities(device)
        provider = provider_for(device)
        return provider.capabilities(device) if provider is not None else None

    def _render_scope_selector(self, device: Device | None = None) -> None:
        """Select what a download/eval covers: full, parameters, or group comm."""
        scopes = _SCOPE_ORDER
        if device is not None:
            try:
                capabilities = self._capabilities(device)
                allowed = (
                    capabilities.download_scopes if capabilities is not None else ()
                )
            except ValueError:
                allowed = ()
            if allowed:
                scopes = [scope for scope in _SCOPE_ORDER if scope in allowed]
        if self._download_scope not in scopes:
            self._download_scope = scopes[0]
        current = scopes.index(self._download_scope)
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(S.CONFIGURE_DOWNLOAD_SCOPE)
        imgui.same_line()
        imgui.set_next_item_width(self._scope_combo_width())
        labels = [_scope_labels()[_SCOPE_ORDER.index(scope)] for scope in scopes]
        changed, new_idx = combo("##download_scope", current, labels)
        if changed:
            self._download_scope = scopes[new_idx]
