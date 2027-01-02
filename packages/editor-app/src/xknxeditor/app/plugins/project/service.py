"""GUI project facade: lazy device view over ProjectService with selection and pub/sub."""

import base64
import contextlib
import hashlib
import secrets
import threading
import xml.etree.ElementTree as ET
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Mapping,
)
from pathlib import Path
from typing import TYPE_CHECKING, Any

from xknxeditor.app.concurrency import (
    io_guarded,
    raise_on_refusal,
)
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.device import (
    ComObject,
    Device,
    UnloadedDevice,
)
from xknxeditor.app.device_plugins import ConfigurationApp
from xknxeditor.app.plugins.project.applications_ahead import (
    ApplicationsAhead,
)
from xknxeditor.app.plugins.project.device_loading import DeviceLoader
from xknxeditor.app.plugins.project.local_copy import (
    WriteBack,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins import ParamMode as ParamMode
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    AppChangeMixin,
    ApplicationUpdateResult,
)
from xknxeditor.app.plugins.project.service_mixins.app_change import (
    UpdateApplicationResult as UpdateApplicationResult,
)
from xknxeditor.app.plugins.project.service_mixins.beg_dali import BegDaliMixin
from xknxeditor.app.plugins.project.service_mixins.buildings import BuildingsMixin
from xknxeditor.app.plugins.project.service_mixins.buildings import (
    format_bus_access as format_bus_access,
)
from xknxeditor.app.plugins.project.service_mixins.buildings import (
    interface_bus_access as interface_bus_access,
)
from xknxeditor.app.plugins.project.service_mixins.carel import CarelMixin
from xknxeditor.app.plugins.project.service_mixins.carry_over import (
    CarryOverMixin,
)
from xknxeditor.app.plugins.project.service_mixins.com_objects import (
    ComObjectsMixin,
)
from xknxeditor.app.plugins.project.service_mixins.com_objects import (
    object_history_target as object_history_target,
)
from xknxeditor.app.plugins.project.service_mixins.config_app import ConfigAppMixin
from xknxeditor.app.plugins.project.service_mixins.dali import DaliMixin
from xknxeditor.app.plugins.project.service_mixins.device_compute import (
    _Recheck,
)
from xknxeditor.app.plugins.project.service_mixins.device_restore import (
    DeviceRestoreMixin,
)
from xknxeditor.app.plugins.project.service_mixins.device_views import (
    DeviceViewsMixin,
)
from xknxeditor.app.plugins.project.service_mixins.devices import DevicesMixin
from xknxeditor.app.plugins.project.service_mixins.downloads import (
    DownloadsMixin,
)
from xknxeditor.app.plugins.project.service_mixins.downloads import (
    IpSettings as IpSettings,
)
from xknxeditor.app.plugins.project.service_mixins.functions import FunctionsMixin
from xknxeditor.app.plugins.project.service_mixins.griesser import GriesserMixin
from xknxeditor.app.plugins.project.service_mixins.griesser_jax import (
    GriesserJaxMixin,
)
from xknxeditor.app.plugins.project.service_mixins.group_addresses import (
    GroupAddressesMixin,
    _addresses_in,
    _find_range,
)
from xknxeditor.app.plugins.project.service_mixins.group_links import (
    GroupLinksMixin,
)
from xknxeditor.app.plugins.project.service_mixins.history_labels import (
    _History,
    _uses_project_code_page,
)
from xknxeditor.app.plugins.project.service_mixins.linked_objects import (
    FunctionAddress as FunctionAddress,
)
from xknxeditor.app.plugins.project.service_mixins.linked_objects import (
    LinkedGroupObject as LinkedGroupObject,
)
from xknxeditor.app.plugins.project.service_mixins.linked_objects import (
    LinkedObjectsMixin,
)
from xknxeditor.app.plugins.project.service_mixins.mdt import MdtMixin
from xknxeditor.app.plugins.project.service_mixins.navigation import (
    NavigationMixin,
    _NavigationState,
)
from xknxeditor.app.plugins.project.service_mixins.parameter_reset import (
    ParameterReset as ParameterReset,
)
from xknxeditor.app.plugins.project.service_mixins.parameter_reset import (
    ParameterResetMixin,
)
from xknxeditor.app.plugins.project.service_mixins.parameters import ParametersMixin
from xknxeditor.app.plugins.project.service_mixins.parameters import (
    rejection_text as rejection_text,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_config import (
    MissingGroupAddresses as MissingGroupAddresses,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_config import (
    PluginConfigMixin,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import (
    PluginCopyMixin,
)
from xknxeditor.app.plugins.project.service_mixins.product_data import (
    BuildCancelled as BuildCancelled,
)
from xknxeditor.app.plugins.project.service_mixins.product_data import (
    ProductDataMixin,
    _ProductJob,
)
from xknxeditor.app.plugins.project.service_mixins.project_file import (
    ProjectFileMixin,
    _with_save_as,
    _write_error_text,
)
from xknxeditor.app.plugins.project.service_mixins.project_info import (
    ProjectInfoMixin,
)
from xknxeditor.app.plugins.project.service_mixins.security import (
    FACTORY_RESET as FACTORY_RESET,
)
from xknxeditor.app.plugins.project.service_mixins.security import (
    SecurityAnswers,
    SecurityMixin,
)
from xknxeditor.app.plugins.project.service_mixins.security import (
    SecurityTablesFull as SecurityTablesFull,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    IpSecureInterface as IpSecureInterface,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    IpSecureSettings as IpSecureSettings,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    ip_secure_users as ip_secure_users,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    tunnelling_users as tunnelling_users,
)
from xknxeditor.app.plugins.project.service_mixins.smarttouch import SmartTouchMixin
from xknxeditor.app.plugins.project.service_mixins.topology import (
    TopologyMixin,
    _Area,
    _Line,
)
from xknxeditor.app.plugins.project.service_mixins.topology import (
    additional_address_error_text as additional_address_error_text,
)
from xknxeditor.app.plugins.project.service_mixins.topology import (
    line_display_name as line_display_name,
)
from xknxeditor.app.plugins.project.service_mixins.undo_paste import UndoPasteMixin
from xknxeditor.app.plugins.project.service_mixins.views import (
    AddedDevices as AddedDevices,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    Assignment as Assignment,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    BuildingsView as BuildingsView,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    BusInterfaceInfo as BusInterfaceInfo,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    ChannelEdit as ChannelEdit,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    CouplerFilterTable as CouplerFilterTable,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    CouplerRouting as CouplerRouting,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    DeviceConfigClipboard as DeviceConfigClipboard,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    DeviceProduct as DeviceProduct,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    ElementDetails as ElementDetails,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    FilterTableEntry as FilterTableEntry,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    FunctionOfGroupAddress as FunctionOfGroupAddress,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    GroupAddressInfo as GroupAddressInfo,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    MissingLinks as MissingLinks,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    ProjectInfo as ProjectInfo,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    ProjectTrace as ProjectTrace,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    RemovedLink as RemovedLink,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    RemovesLinks as RemovesLinks,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    RouteCoupler as RouteCoupler,
)
from xknxeditor.app.plugins.project.service_mixins.views import (
    SuggestedGroupAddresses as SuggestedGroupAddresses,
)
from xknxeditor.prod import Application
from xknxeditor.proj import ProjectService as _ProjectService
from xknxeditor.proj.core.addressing import (
    RangeNames,
)
from xknxeditor.proj.core.event_store import StepRefused
from xknxeditor.proj.core.medium import (
    format_domain_address as format_domain_address,
)
from xknxeditor.proj.core.product_data import Row

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.app.programming_mdt import FirmwareReadTarget
    from xknxeditor.dali.report import DiagnosticReport
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.proj.core.service import (
        GroupAddressInfo as CoreGroupAddressInfo,
    )
    from xknxeditor.proj.core.service import (
        GroupRangeInfo,
    )
    from xknxeditor.vendor.mdt.firmware import FirmwareInfo


_PROJECT_NONCE = secrets.token_hex(16)


class ProjectService(
    ConfigAppMixin,
    CarelMixin,
    GriesserMixin,
    GriesserJaxMixin,
    BegDaliMixin,
    DaliMixin,
    MdtMixin,
    SmartTouchMixin,
    PluginConfigMixin,
    ProductDataMixin,
    AppChangeMixin,
    CarryOverMixin,
    PluginCopyMixin,
    DeviceRestoreMixin,
    DownloadsMixin,
    SecurityMixin,
    ProjectInfoMixin,
    GroupLinksMixin,
    FunctionsMixin,
    LinkedObjectsMixin,
    TopologyMixin,
    NavigationMixin,
    GroupAddressesMixin,
    ComObjectsMixin,
    BuildingsMixin,
    DevicesMixin,
    ParameterResetMixin,
    ParametersMixin,
    DeviceViewsMixin,
    ProjectFileMixin,
    UndoPasteMixin,
    Declared,
):
    def __init__(self, catalog: "CatalogService") -> None:
        self._catalog = catalog
        # Share the catalog's re-entrant lock: a background import holds it while writing both stores.
        self._io_lock = catalog.io_lock
        self._programming: Callable[[int | None], str | None] = lambda _node: None
        self._reserved_certificate: (
            Callable[[bytes, Collection[int]], str | None] | None
        ) = None
        self._refused: Callable[[str], None] | None = None
        # Whether the edits made now are checked together at their end (see whole_copy).
        self._tables_checked_later = False
        # What the running linking step has asked about KNX Secure (see asking_security_once).
        self._security_answers: SecurityAnswers | None = None
        self._svc = _ProjectService()
        # The main and middle groups made for a new group address are named in the UI language.
        self._svc.range_names = lambda: RangeNames(
            S.GA_AUTO_MAIN_GROUP, S.GA_AUTO_MIDDLE_GROUP, S.GA_AUTO_GROUP_RANGE
        )
        self._svc.write_error_text = lambda problem, path: _write_error_text(
            problem, self._named_file(path)
        )
        self._pid: str | None = None
        self._model_snapshot = False
        # The open project's CodePage, read on the UI thread whenever it can change (open, edit,
        # undo/redo) so devices encoding text on other threads never read the database for it.
        self._code_page: str | None = None
        # Bumped on every new/open/close so a long-running bus operation can tell its originating
        # project from whatever is open when its deferred writes finally run (see persist_script_changes).
        self._generation = 0
        self._change_lock = threading.Lock()
        self._switching_project = False
        self._change_listeners: list[Callable[[], None]] = []
        self._download_generation = 0
        # The session Save As is going on with: it closes and opens the project meanwhile, which
        # the window sees while Save As runs on a worker.
        self._saved_session: int | None = None
        # What the application updates did since the project was opened, newest first.
        self._update_results: tuple[ApplicationUpdateResult, ...] = ()
        self._dali_reports: dict[
            tuple[int, int], tuple[str, str, DiagnosticReport]
        ] = {}
        # A new one for every project, so an operation of the last one changes nothing here.
        self.dali_lamps = LampNumbers()
        self._mdt_firmware_reads: dict[
            int, tuple[FirmwareReadTarget, FirmwareInfo, str]
        ] = {}
        # ``_path`` is the user-facing "home" (may be on a network share). ``_working_path`` is the
        # local file the SQLite engine actually uses; equal to ``_path`` for a normal local project.
        # They differ only in the SMB/network fallback: the engine works on a local mirror and the
        # file is written back to ``_path`` on close/switch/exit (see _teardown_current).
        self._path: Path | None = None
        self._working_path: Path | None = None
        # Whether the open project's file is write-protected (see read_only_notice).
        self._read_only = False
        self._log: Logger
        self._listeners: dict[str, list[Callable[..., Any]]] = {}
        # Messages about the local copy of a project on a network drive: (level, text).
        self._notices: list[tuple[str, str]] = []
        # Saves the project in a file as a backup before another one takes its place (see
        # BackupService.back_up_replaced, which sets it), and where the last one was saved.
        self.back_up_replaced: Callable[[Path, Path, bool], Path | None] | None = None
        self.replaced_backups: tuple[Path, ...] = ()
        # Whether the open project is closing because an import or a new project replaces it.
        self.being_replaced = False
        # The group addresses edits put in the clear, not told yet (see noticing_unsecured), and
        # whether the running edit looks for them.
        self._unsecured: set[int] = set()
        self._noticing_unsecured = False
        # Those secured before the first such edit of the running undo step; None outside one.
        self._secured_before_step: set[int] | None = None
        # The devices whose security tables edits have made too large, not told yet, with the
        # sizes from before (see noticing_outgrown), and whether the running edit looks for them.
        self._outgrown_before: dict[int, tuple[int, int]] = {}
        self._noticing_outgrown = False
        # The group addresses edits gave another data point type, not told yet when it does not fit
        # their group objects, and those of the running edit that asks for them (see
        # noticing_size_mismatches), each with that type.
        self._types_set: dict[int, str] = {}
        self._types_set_inside: dict[int, str] | None = None
        # Where the running edit collects the links it removes (see collect_removed_links).
        self._removed_links_seen: list[RemovedLink] | None = None
        self._refuse_removed_links = False
        # The warnings about the edits tried in as_one_event, while it runs.
        self._warnings_of_attempt: list[Callable[[], None]] | None = None
        # The links made to a group address of another data point type, not told yet, by the ids of
        # the group object and the group address: whether the object was made to send on it. Told
        # once no action that makes several is running (see _other_types_notice).
        self._other_types: dict[tuple[int, int], bool] = {}
        self._linking_actions: list[None] = []
        # The names of the data point types in the language of the user interface, by token.
        self.type_names: Callable[[], Mapping[str, str]] = dict
        # Whether the user was told that the changes of the open project stay in the local copy.
        self._told_unwritable = False
        # What became of the local copy of the project closed last; None without one.
        self.last_write_back: WriteBack | None = None
        # Why, when that failed.
        self.last_write_back_error = ""
        self._app_cache: dict[str, Application] = {}
        # Whether a download of the application writes a filter table, by its id.
        self._filter_table_writers: dict[str, bool] = {}
        # missing_program_refs() of a revision: it is polled every frame, and every device without
        # an application would otherwise be looked up in the catalog (and logged) again each time.
        self._missing_refs: tuple[int, list[str]] | None = None
        self._plugin_cache: dict[str, bool] = {}
        self._configuration_app_cache: tuple[str, list[ConfigurationApp]] | None = None
        # The effective steps of the history at open — the baseline for the read-only pre-flight,
        # so opening a previously-edited project is not itself "modified".
        self._opened_history = _History({}, {})
        # The last state key and key of the undone steps (see state_key and undone_key), and the
        # (generation, revision) they were taken at.
        self._history_keys: tuple[tuple[int, int], str, str, str] = (
            (-1, -1),
            "",
            "",
            "",
        )
        # Optional (i_done, total) callback invoked while (re)building the device views — lets the
        # GUI show a determinate "opening project" progress bar sized to the project's device count.
        self.build_progress: Callable[[int, int, str], None] | None = None
        # Hears the import of the project's product data into the catalog, when a project is opened
        # or a .knxproj imported: the application programs parsed, out of how many (it can take
        # minutes for a large project, once).
        self.product_import_progress: Callable[[int, int], None] | None = None
        # Hears the share (0 to 1) of their XML parsed, while it is parsed.
        self.product_import_share: Callable[[float], None] | None = None
        # Optional check between devices while (re)building them: ``True`` stops the build with
        # BuildCancelled (see refresh_catalog_resolution).
        self.build_cancelled: Callable[[], bool] | None = None
        self._devices_cache: list[Device] | None = None
        self._object_index: dict[int, tuple[Device, ComObject]] | None = None
        self._unloaded_devices: list[UnloadedDevice] = []
        # Per device, the stored data it was last built from (see _device_source_key).
        self._build_keys: dict[int, tuple[Any, ...]] = {}
        # The stored device snapshots (device id -> key, data), read once per open, and the ones
        # made since, to be stored.
        self._snapshots: dict[int, tuple[str, str]] | None = None
        self._new_snapshots: dict[int, tuple[str, str]] = {}
        # What each application id is read from (see CatalogService.application_source).
        self._source_cache: dict[str, str | None] = {}
        # The hardware programs the imported product data declares (None until read), and those no
        # product file of the catalog has, asked for again once the catalog changed (its
        # generation). One background sync at a time; another round is due when the project changed
        # while it ran (see _sync_product_data).
        self._imported_programs: frozenset[str] | None = None
        self._imported_products: frozenset[str] = frozenset()
        self._undeclared_products: set[tuple[str, str]] = set()
        self._checked_programs: set[str] = set()
        self._unavailable_products: set[tuple[str, str]] = set()
        self._unavailable_generation = -1
        self._product_lock = threading.Lock()
        self._product_running = False
        self._product_again = False
        self._product_results: list[tuple[_ProductJob, dict[str, Row]]] = []
        # Loads and evaluates the devices shown, and the applications that failed to load (their
        # devices are then built without a snapshot, which shows them as not loadable).
        self._device_loader = DeviceLoader(
            lambda: self._selected_node_id, lambda: self.wake_ui()
        )
        self._loading_lock = threading.Lock()
        self._failed_loads: set[str] = set()
        self._handled_failures: set[str] = set()
        # Bumped whenever the project changes (_reset); a background load started for an earlier
        # project ignores its result so it cannot contaminate the current project's state.
        self._load_generation = 0
        # Devices opened from a snapshot of other code (another editor version), evaluated again in
        # the background: queued, and evaluated for the main thread to take over; the generation
        # whose devices the background thread evaluates (-1 while none).
        self._recheck_lock = threading.Lock()
        self._recheck_queue: dict[int, _Recheck] = {}
        self._rechecked: list[tuple[_Recheck, Device]] = []
        self._recheck_generation = -1
        # The devices calculated anew since the project opened (see Device.calculate_anew), and
        # the values those calculations changed, to be stored (any thread evaluates a device,
        # the project is written where it is written anyway, see _store_calculated); how many
        # values were stored so.
        self._calculated_lock = threading.Lock()
        self._calculated_anew: set[int] = set()
        self._calculated_pending: dict[int, tuple[Device, ChangeSet, set[str]]] = {}
        self._calculated_stored = 0
        # Whether the user works in the app just now (set by the app): the evaluation in the
        # background waits for a pause, its Python code would slow every frame down.
        self.ui_busy: Callable[[], bool] = lambda: False
        # Starts the next frame at once (any thread; set by the app).
        self.wake_ui: Callable[[], None] = lambda: None
        self._areas_cache: list[_Area] | None = None
        self._lines_cache: dict[int, list[_Line]] | None = None
        # The products it was last decided with what is secured (see _products_for_security).
        self._security_products: tuple[int, int] | None = None
        self._sender_changes = 0  # see _note_senders
        # All group addresses with what they were read at (see _grouped_addresses), and the list
        # and the tree made of them, each with the read it was made of.
        self._grouped: (
            tuple[tuple[int, int, int], list[tuple[int, CoreGroupAddressInfo]]] | None
        ) = None
        self._ga_cache: (
            tuple[list[tuple[int, CoreGroupAddressInfo]], list[GroupAddressInfo]] | None
        ) = None
        self._ga_tree_cache: (
            tuple[list[tuple[int, CoreGroupAddressInfo]], list[GroupRangeInfo]] | None
        ) = None
        # Per-frame tree reads for visible panels (Buildings, "Without space", GA view) are cached by
        # revision via the @revision_cached decorator, keyed by method name in this dict, so a static
        # panel does not re-query SQLite and rebuild the ORM tree every frame (that kept the app off
        # idling and churned the GC). Cleared on _reset so one project's cache is never reused for the
        # next. Adding a new per-frame read is now just the decorator, no bespoke cache fields.
        self._revision_cache: dict[str, tuple[int, object]] = {}
        self._labelled_history = None
        self._address_import = None
        # Reads per device that depend on the catalog too (see _device_read).
        self._device_reads: dict[tuple[str, int], tuple[tuple[int, int], object]] = {}
        self._plugin_reads: dict[tuple[str, int], tuple[Device, object]] = {}
        self._plugin_read_stamp: tuple[int, int, int, str, str, str] | None = None
        # Each lazy cache tracks the project version it was built at, independently. A single shared
        # counter is wrong: after an edit only the first cache read would rebuild (and stamp the
        # shared version), leaving the others returning stale data until the next edit.
        self._devices_cache_version: int = -1
        self._topology_cache_version: int = -1
        self._version: int = 0
        # Counts the structural changes among them (see _bump).
        self._structure: int = 0
        # node id -> ((node id, revision), its KNX IP Secure settings); see ip_secure_settings.
        self._ip_secure_cache: dict[
            int, tuple[tuple[int, int], IpSecureSettings | None]
        ] = {}
        # The loaded keyring a download takes the keys and passwords from that the project lacks.
        self.keyring: KeyringService | None = None
        self._selected_node_id: int | None = None
        # A space selected in the Buildings tree: its details replace the device's until a device
        # is selected again.
        self._selected_space_id: int | None = None
        # An area or a line selected in the Topology tree, or a group range or group address in the
        # Group Addresses tree: (kind, id). Its details replace the device's until a device or a
        # space is selected.
        self._selected_element: tuple[str, int] | None = None
        # The element the Comment panel shows: (kind, id) of what was selected last in a tree; the
        # kinds are those of the project's comments (device, space, area, line, group_address, ...).
        self._comment_target: tuple[str, int] | None = None
        # (kind, id, field) -> (revision, stored comment or None without such an element).
        self._comment_cache: dict[tuple[str, int, str], tuple[int, str | None]] = {}
        # (kind, id) -> (revision, stored status or None without such an element).
        self._status_cache: dict[tuple[str, int], tuple[int, str | None]] = {}
        # Multi-selection: the full set of selected device node ids (the primary above is
        # the last-clicked one, kept for all single-device consumers). Empty = single/none.
        self._selected_node_ids: set[int] = set()
        # Recently-viewed devices whose heavy DynamicUI we keep resident (MRU first), so toggling
        # between a few devices is instant instead of re-parsing each time. Older ones are released.
        self._dynui_lru: list[int] = []
        self._dynui_keep = 3
        # Devices whose evaluated parameters were used since the last frame ended, and those used
        # before and not released yet (see release_unused_dynamic_ui), by their object's identity.
        self._dynui_used: dict[int, Device] = {}
        self._dynui_idle: dict[int, Device] = {}
        self._navigation = _NavigationState()
        # Loads the project's applications while the user pauses, and the project it did so for
        # (its load generation).
        self._applications_ahead = ApplicationsAhead(lambda: self.ui_busy())
        self._ahead_generation = -1
        # Re-instantiate a device's persisted com-objects on a function/mode parameter change, scoped
        # to exactly the objects that parameter controls (its ChooseWhenNode branches). Only the
        # objects the parameter governs are added/removed; channels and globals stay as configured.
        # (An earlier blanket before/after diff of the whole unpruned set was destructive — it
        # over-activated all channels and removed real objects; the scoped diff in
        # _reconcile_com_objects avoids that.)
        self._co_reconcile_enabled = True

    def set_programming_guard(
        self,
        programming: Callable[[int | None], str | None],
        refused: Callable[[str], None] | None = None,
        *,
        certificate: Callable[[bytes, Collection[int]], str | None] | None = None,
    ) -> None:
        """Check the session's active queue at the point of mutation, including waiting jobs."""
        self._programming = programming
        self._reserved_certificate = certificate
        self._refused = refused

    @property
    def catalog(self) -> "CatalogService":
        """The catalog the project's devices are loaded from."""
        return self._catalog

    def programming_conflict(self, node_id: int | None) -> str | None:
        return self._programming(node_id)

    def _edit_blocked(self, node_id: int) -> bool:
        return self._refuse_edit(self._programming(node_id))

    def _step_conflict(self, step: Callable[[], object]) -> str | None:
        """Why ``step`` (an edit, undo or redo in the core service) has to wait: a device being
        programmed is among those whose group communication it changes. The step is tried out and
        taken back. One that is refused for another reason is not told here."""
        if self._pid is None or self.programming_conflict(None) is None:
            return None
        with self._io_lock, self._svc.trial(self._pid) as affected:
            try:
                step()
            except (KeyError, ValueError):
                return None
        return self._devices_conflict(affected)

    def _devices_conflict(self, nodes: Collection[int]) -> str | None:
        for node in sorted(nodes):
            if reason := self.programming_conflict(node):
                return reason
        return None

    def _checked_steps[T](self, edits: Callable[[], T], refused: T) -> T:
        """Make ``edits``, which are more than one step or need what the step before made, so
        that they cannot be tried out like those of ``_step_blocked``. The first one that would
        change the group communication of a device being programmed is not made and ends them:
        the user is told, and the result is ``refused``."""
        if (
            self._pid is None
            or self.programming_conflict(None) is None
            # Inside others: these end as a whole.
            or self._svc.checks_steps(self._pid)
        ):
            return edits()
        try:
            with self._svc.check_steps(self._pid, self._devices_conflict):
                return edits()
        except StepRefused as exc:
            self._refuse_edit(str(exc))
            return refused

    def _step_blocked(self, step: Callable[[], object]) -> bool:
        return self._refuse_edit(self._step_conflict(step))

    def _refuse_edit(self, reason: str | None) -> bool:
        if reason is None:
            return False
        if self._refused is None or raise_on_refusal.get():
            raise ValueError(reason)
        self._refused(reason)
        return True

    def commissioning_conflict(self, node_id: int, *, activating: bool) -> str | None:
        """Check the device and peers whose security tables could change with it."""
        if self._pid is None or self.programming_conflict(None) is None:
            return None
        for node in self._svc.devices_affected_by_commissioning(
            self._pid, node_id, activating=activating
        ):
            if reason := self.programming_conflict(node):
                return reason
        return None

    def _address_change_blocked(self, node_id: int) -> bool:
        # A secure peer's Security Individual Address Table lists this sender.
        return self._refuse_edit(self.commissioning_conflict(node_id, activating=False))

    def group_address_conflict(self, ga_ids: Collection[int]) -> str | None:
        """Preflight a whole address selection before its first edit."""
        if not ga_ids or self.programming_conflict(None) is None:
            return None
        for link in self.device_links():
            if link.group_address_id in ga_ids and (
                reason := self.programming_conflict(link.device_id)
            ):
                return reason
        return None

    def _object_blocked(self, object_id: int) -> bool:
        if self.programming_conflict(None) is None:
            return False
        entry = self._objects_by_id().get(object_id)
        return entry is not None and self._edit_blocked(entry[0].node_id)

    def _link_blocked(self, object_id: int, ga_id: int) -> bool:
        return (
            self._pid is not None
            and self.programming_conflict(None) is not None
            and any(
                self._edit_blocked(node)
                for node in self._svc.devices_affected_by_link(
                    self._pid, object_id, ga_id
                )
            )
        )

    def _address_blocked(self, ga_id: int) -> bool:
        return self.programming_conflict(None) is not None and any(
            self._object_blocked(link.com_object_id)
            for link in self.get_assignments_for_ga(ga_id)
        )

    def _range_blocked(self, range_id: int) -> bool:
        if self.programming_conflict(None) is None:
            return False
        found = _find_range(self.get_group_range_tree(), range_id, 0)
        if found is None:
            return False
        ids = {ga.id for ga in _addresses_in(found[0])}
        return self._refuse_edit(self.group_address_conflict(ids))

    def _topology_blocked(
        self, kind: str, element_id: int, *, changes_addresses: bool = False
    ) -> bool:
        if self.programming_conflict(None) is None:
            return False
        if kind == "segment":
            segments = {element_id}
        else:
            lines = (
                self.get_lines(element_id)
                if kind == "area"
                else [self.find_line(element_id)]
            )
            segments = {
                segment_id
                for line in lines
                if line is not None
                for segment_id in (line.main_segment_id, *(s.id for s in line.segments))
                if segment_id is not None
            }
        # Only removing or changing sender addresses affects secure peers elsewhere.
        blocked = (
            self._address_change_blocked if changes_addresses else self._edit_blocked
        )
        return any(
            blocked(node)
            for node, segment in self.device_segments().items()
            if segment in segments
        )

    def _segment_settings_blocked(self, segment_id: int) -> bool:
        # The main segment holds the settings of the whole line.
        found = self._line_of_segment(segment_id)
        if found is not None and found[1].main_segment_id == segment_id:
            return self._topology_blocked("line", found[1].id)
        return self._topology_blocked("segment", segment_id)

    def _routing_conflict(self) -> str | None:
        """IP settings feed both the device configuration and address commissioning."""
        if self._pid is None or self.programming_conflict(None) is None:
            return None
        for device in self.devices:
            if reason := self.programming_conflict(device.node_id):
                ref = self._svc.device(
                    self._pid, device.node_id
                ).hardware2program_ref_id
                if (
                    ref and self._catalog.hardware_is_ip_enabled(ref)
                ) or self.device_ip_domain_address(device)[0] is not None:
                    return reason
        return None

    def _certificate_conflict(self, serial: bytes) -> str | None:
        from xknxeditor.app.device_info import serial_from_project

        if self._pid is None or self.programming_conflict(None) is None:
            return None
        unknown: set[int] = set()
        owned = False
        for row in self._svc.devices(self._pid):
            stored = serial_from_project(row.serial_number)
            if stored is None:
                if self.programming_conflict(row.id) is None:
                    continue
                device = self.find_device_by_node_id(row.id)
                if device is not None and self.secure_commissioning(device) is not None:
                    unknown.add(row.id)
            elif stored == serial:
                owned = True
                if reason := self.programming_conflict(row.id):
                    return reason
        if self._reserved_certificate is not None:
            # An unassigned certificate might belong to a target whose serial
            # has yet to be determined. Known owners rule out that ambiguity.
            return self._reserved_certificate(serial, () if owned else unknown)
        return None

    def _code_page_conflict(self) -> str | None:
        if self.programming_conflict(None) is None:
            return None
        for device in self.devices:
            reason = self.programming_conflict(device.node_id)
            if reason is not None and _uses_project_code_page(device):
                return reason
        return None

    def _history_blocked(self, kind: str, data: dict[str, Any]) -> bool:
        if self.programming_conflict(None) is None:
            return False
        if any(self._edit_blocked(int(n)) for n in data.get("cleared") or ()):
            return True
        if kind == "Composite":
            return any(
                self._history_blocked(e["type"], e["data"]) for e in data["events"]
            )
        if kind == "SetProjectCodePage":
            return self._refuse_edit(self._code_page_conflict())
        if kind == "SetInstallationAttribute" and data["name"].startswith("IPRouting"):
            return self._refuse_edit(self._routing_conflict())
        if kind == "SetDeviceCertificates":
            # The event stores the whole list. Only changed certificates affect a download.
            def entries(xml: str | None) -> set[tuple[str, str]]:
                return (
                    {
                        (e.attrib["SerialNumber"], e.attrib["FDSK"])
                        for e in ET.fromstring(xml).iter("DeviceCertificate")
                        if e.get("SerialNumber") and e.get("FDSK")
                    }
                    if xml
                    else set()
                )

            changed_entries = entries(data["old_certificates"]) ^ entries(
                data["certificates"]
            )
            return any(
                self._refuse_edit(self._certificate_conflict(base64.b64decode(serial)))
                for serial, _ in changed_entries
            )
        if kind == "AddDevice" and data.get("device_id") is not None:
            return self._address_change_blocked(data["device_id"])
        if kind in {
            "RemoveDevice",
            "RemoveArea",
            "RemoveLine",
            "RemoveSegment",
            "RemoveGroupRange",
            "RemoveGroupAddress",
            "UnlinkComObject",
        }:
            # On undo the deleted sender and its links only exist in the snapshot.
            if any(
                self._link_blocked(row["com_object_id"], row["group_address_id"])
                for row in data["rows"]
                if "com_object_id" in row and "group_address_id" in row
            ):
                return True
            if kind == "RemoveDevice":
                return self._address_change_blocked(data["target_id"])
            if kind in {"RemoveArea", "RemoveLine", "RemoveSegment"}:
                return self._topology_blocked(
                    kind.removeprefix("Remove").lower(),
                    data["target_id"],
                    changes_addresses=True,
                )
            return False
        if kind == "MoveDevice" and (
            data["address"] != data.get("old_address")
            or data["segment_id"] != data.get("old_segment_id")
        ):
            return self._address_change_blocked(data["device_id"])
        if kind == "SetDeviceSecureCommissioning":
            # The cleared flags only include peers that were loaded at the time.
            return self._refuse_edit(
                self.commissioning_conflict(
                    data["device_id"],
                    activating=bool(data["tool_key"] or data.get("old_tool_key")),
                )
            )
        if kind == "ImportGroupAddresses":
            changed = {
                ga_id
                for ga_id, old in zip(data["ga_ids"], data["old_values"], strict=True)
                if old
            }
            return self._refuse_edit(self.group_address_conflict(changed)) or any(
                self._range_blocked(group) for group, _old in data.get("resecured", ())
            )
        if kind == "SetTopologyAddress":
            return self._topology_blocked(
                data["kind"], data["element_id"], changes_addresses=True
            )
        if kind in {"MoveLine", "MoveSegment"}:
            field = "line" if kind == "MoveLine" else "segment"
            return self._topology_blocked(
                field, data[field + "_id"], changes_addresses=True
            )
        if kind in {"SetSegmentMedium", "SetSegmentDomainAddress"}:
            return self._segment_settings_blocked(data["segment_id"])
        if kind in {"SetGroupRangeAddress", "MoveGroupRange"}:
            return self._range_blocked(data["range_id"])
        if kind == "SetGroupRangeSecurity":
            return self._range_blocked(data["group_range_id"])
        if kind == "SetFields":
            return any(
                (k == "device" and self._edit_blocked(key))
                or (k == "com_object" and self._object_blocked(key))
                for k, key, _ in data["rows"]
            )
        if kind == "LinkComObject":
            return self._link_blocked(data["com_object_id"], data["group_address_id"])
        if kind == "SetComObjectSending" and self._pid is not None:
            obj = self._svc.com_object_of_link(self._pid, data["link_id"])
            return obj is not None and self._object_blocked(obj)
        # References alone do not imply a write to the image (names, descriptions,
        # room assignments and trade membership also reference devices and objects).
        if kind == "SetDeviceAdditionalAddresses":
            if [e.get("address") for e in data["entries"]] == [
                e.get("address") for e in data["old_entries"] or ()
            ]:
                return False
            return self._edit_blocked(data["device_id"])
        if (
            kind
            in {
                "UpdateDeviceApplication",
                "ChangeDeviceApplication",
                "SyncDeviceComObjects",
                "SyncDeviceModuleInstances",
                "SetParameter",
                "EditDeviceInstances",
                "ResetDeviceParameters",
                "SetDeviceIpConfig",
                "SetDeviceCommissioning",
                "UpsertDeviceBinaryData",
                "RemoveDeviceBinaryData",
                "SetDeviceAddinData",
                "RebindDeviceComObjects",
            }
            and data.get("device_id") is not None
        ):
            return self._edit_blocked(data["device_id"])
        if kind in {
            "SetComObjectFlag",
            "SetComObjectDatapointType",
            "SetComObjectPriority",
        }:
            return self._object_blocked(data["com_object_id"])
        if kind in {
            "SetGroupAddressAddress",
            "SetGroupAddressSecurity",
            "SetGroupAddressDatapointType",
        }:
            return self._address_blocked(data["group_address_id"])
        return False

    def set_logger(self, log: "Logger") -> None:
        self._log = log

    @contextlib.contextmanager
    def adding_listeners(self) -> Generator[None]:
        """Restore project event subscriptions if a plugin fails during startup."""
        before = {event: handlers.copy() for event, handlers in self._listeners.items()}
        try:
            yield
        except BaseException:
            self._listeners = before
            raise

    def subscribe(self, event: str, handler: Callable[..., Any]) -> Callable[[], None]:
        self._listeners.setdefault(event, []).append(handler)
        return lambda: self._listeners[event].remove(handler)

    def _emit(self, event: str, *args: Any) -> None:
        for handler in list(self._listeners.get(event, [])):
            handler(*args)

    @property
    def loading(self) -> bool:
        """A background open or import holds the project; reads return placeholders meanwhile."""
        if not self._io_lock.acquire(blocking=False):
            return True
        self._io_lock.release()
        return False

    @contextlib.contextmanager
    def reading(self) -> Generator[bool]:
        """Holds the project for the reads in the block, unless another thread does; whether they
        give the project's data. Otherwise they return placeholders, which say nothing about what
        is in the project."""
        held = self._io_lock.acquire(blocking=False)
        try:
            yield held
        finally:
            if held:
                self._io_lock.release()

    @property
    def io_lock(self) -> threading.RLock:
        """The guard shared with catalog operations and background project opens."""
        return self._io_lock

    @property
    def is_open(self) -> bool:
        return self._pid is not None

    @property
    def pid(self) -> str | None:
        """The open project's id (``P-XXXX``), or ``None`` when no project is open."""
        return self._pid

    @property
    def generation(self) -> int:
        """Identity of the currently open project. Changes on every new/open/close; capture it when
        starting a deferred/background operation and pass it back so a stale write is dropped."""
        return self._generation

    @property
    def download_generation(self) -> int:
        """The project session a download, a copied element or a selection belongs to: the
        database ids mean the same while it lasts. Save As continues that session, even though
        the file and the device views are reopened; opening the same file again does not, as
        the file may have been changed meanwhile."""
        saved = self._saved_session
        return self._download_generation if saved is None else saved

    @property
    def path(self) -> Path | None:
        """The user-facing project location (the "home"; may be on a network share). Use this for
        display, recents and dialogs. To READ the live SQLite file, use :attr:`working_path`."""
        return self._path

    @property
    def file_in_place(self) -> bool:
        """Whether the open project's (working) file is still where it was opened, and no other
        file took its place."""
        return self._pid is not None and self._svc.file_in_place(self._pid)

    @property
    def read_only_notice(self) -> str | None:
        """What to tell the user when the open project's file is write-protected (every change
        would fail), else ``None``. Checked when the project is opened."""
        if not self._read_only or self._working_path is None:
            return None
        return _with_save_as(S.PROJECT_READ_ONLY, self._named_file(self._working_path))

    @property
    def working_path(self) -> Path | None:
        """The local SQLite file the engine uses — equal to :attr:`path` for a local project, or a
        local mirror when the home is on a network share. Consumers that OPEN/READ the db file
        (export) must use this, not :attr:`path`."""
        return self._working_path

    @property
    def mirroring_active(self) -> bool:
        """True when the open project is a network home backed by a local working mirror."""
        return self._working_path is not None and self._working_path != self._path

    @property
    def mirror_home(self) -> Path | None:
        """The network home a mirror is written back to, or ``None`` when not mirroring."""
        return self._path if self.mirroring_active else None

    @io_guarded(lambda: "")
    def state_key(self) -> str:
        """A key of the open project's state: it changes with every edit, undo, redo, new
        password and change of its KNX Secure data, and with every other state that is imported,
        so a backup that has the same key holds the same state. Undone steps are not part of it
        (see :meth:`undone_key`). Empty with no project open, or while a background open or import
        holds the project."""
        if self._pid is None:
            return ""
        key = self._read_history_keys(self._pid)[0]
        # Read every time: a group address key made when first needed is no new version. Without
        # any, the key is that of the origin and the history alone.
        security = self._svc.security_digest(self._pid)
        return (
            hashlib.sha256(f"{key} {security}".encode()).hexdigest()
            if security
            else key
        )

    @io_guarded(lambda: "")
    def undone_key(self) -> str:
        """A key of the undone steps that redo can bring back; empty without any, with no project
        open, or while a background open or import holds the project."""
        return "" if self._pid is None else self._read_history_keys(self._pid)[1]

    @io_guarded(lambda: "")
    def steps_key(self) -> str:
        """A key of all steps of the history, those made and those undone: it stays the same while
        the project goes back and forth between them, and changes with every edit. Empty with no
        project open, or while a background open or import holds the project."""
        return "" if self._pid is None else self._read_history_keys(self._pid)[2]

    def leaves_later_steps(self, event_id: int) -> bool:
        """Whether :meth:`jump_to` ``event_id`` changes the project and leaves undone steps, which
        the next change deletes."""
        if self._pid is None or event_id == self._svc.cursor(self._pid):
            return False
        return any(entry.id > event_id for entry in self._svc.history(self._pid))

    def _read_history_keys(self, pid: str) -> tuple[str, str, str]:
        """The keys of the steps made, of those undone and of all, read again when the project
        changed."""
        at = (self._generation, self._version)
        if self._history_keys[0] != at:
            # The history only tells what changed since the project was made or imported.
            digest = hashlib.sha256(self._svc.origin(pid).encode())
            undone = hashlib.sha256()
            steps = digest.copy()
            any_undone = False
            for entry in self._svc.history(pid):
                step = repr((entry.id, entry.event_type, entry.data)).encode()
                # Undoing a step can change its data; an id is given again, but not at that time.
                steps.update(repr((entry.id, entry.timestamp)).encode())
                if entry.reverted:
                    undone.update(step)
                    any_undone = True
                else:
                    digest.update(step)
            digest.update((self._svc.project(pid).password_check or "").encode())
            if self._calculated_stored:
                # Values stored by calculations anew are no undo step.
                digest.update(f"calculated {self._calculated_stored}".encode())
            self._history_keys = (
                at,
                digest.hexdigest(),
                undone.hexdigest() if any_undone else "",
                steps.hexdigest(),
            )
        return self._history_keys[1:]

    def ensure_guid(self) -> str:
        """The open project's GUID (one is given to a project without one); empty with no
        project open."""
        if self._pid is None:
            return ""
        with self._io_lock:
            return self._svc.ensure_guid(self._pid)

    def _reset(self) -> None:
        self._configuration_app_cache = None
        self._labelled_history = None
        if self._pid is not None:
            self._svc.set_history_listener(self._pid, self._history_changed)
        self._navigation = _NavigationState()
        self._update_results = ()
        self._devices_cache = None
        self._object_index = None
        self._unsecured.clear()
        self._outgrown_before.clear()
        self._types_set.clear()
        self._other_types.clear()
        self._build_keys.clear()
        self._areas_cache = None
        self._lines_cache = None
        self._grouped = None
        self._security_products = None
        self._ga_cache = None
        self._ga_tree_cache = None
        self._revision_cache.clear()
        self._device_reads.clear()
        self._plugin_reads.clear()
        self._plugin_read_stamp = None
        self._devices_cache_version = -1
        self._topology_cache_version = -1
        self._version = 0
        self._structure = 0
        self._ip_secure_cache.clear()
        self._selected_node_id = None
        self._selected_space_id = None
        self._comment_target = None
        self._selected_element = None
        self._comment_cache.clear()
        self._status_cache.clear()
        self._selected_node_ids = set()
        self._dynui_lru.clear()
        self._dynui_used = {}
        self._dynui_idle = {}
        self._app_cache.clear()
        self._filter_table_writers.clear()
        self._missing_refs = None
        self._snapshots = None
        self._new_snapshots.clear()
        self._source_cache.clear()
        self._imported_programs = None
        self._unavailable_products.clear()
        self._device_loader.clear()
        with self._loading_lock:
            self._failed_loads.clear()
            self._load_generation += 1
        with self._recheck_lock:
            self._recheck_queue.clear()
            self._rechecked.clear()
        with self._calculated_lock:
            self._calculated_anew.clear()
            self._calculated_pending.clear()
        self._calculated_stored = 0
        self._applications_ahead.stop()
        self._handled_failures.clear()
        self._read_code_page()

    def _read_code_page(self) -> None:
        self._code_page = (
            self._svc.project_code_page(self._pid) if self._pid is not None else None
        )

    def project_code_page(self) -> str | None:
        """The open project's ``CodePage`` (a ``knx:TextEncoding_t`` value such as
        ``iso-8859-1``), or ``None`` for the system language."""
        return self._code_page

    def set_project_code_page(self, code_page: str | None) -> None:
        """Set the project's ``CodePage`` (one undo step); ``None`` is the system language. Raises
        :class:`ValueError` for an unknown value."""
        if self._pid is None or code_page == self._code_page:
            return
        if self._refuse_edit(self._code_page_conflict()):
            return
        self._svc.set_project_code_page(self._pid, code_page)
        self._read_code_page()
        self._bump(structural=False)

    def _bump(self, *, structural: bool = True) -> None:
        """Advance the revision so views refresh. ``structural=False`` for edits that don't change
        device structure (group-address/link changes): the expensive device cache — each device
        rebuild re-parses its application's dynamic UI — is kept valid instead of being discarded,
        so linking a group address stays instant on large projects."""
        # Only a cache that is current stays current: one outdated by an earlier structural change
        # (a device added and then placed in a room) must still be rebuilt.
        current = (
            self._devices_cache is not None
            and self._devices_cache_version == self._version
        )
        self._version += 1
        if not structural and current:
            self._devices_cache_version = self._version
        if structural:
            self._structure += 1
            # A device may have been added or given another application program.
            self._sync_product_data()

    def subscribe_changes(self, changed: Callable[[], None]) -> Callable[[], None]:
        """Wake a consumer when project_revision changes. Subscribe from any thread.
        The callback must only signal its consumer, never block or call back here."""
        with self._change_lock:
            self._change_listeners.append(changed)

        def unsubscribe() -> None:
            with self._change_lock:
                if changed in self._change_listeners:
                    self._change_listeners.remove(changed)

        return unsubscribe

    @contextlib.contextmanager
    def switching_project(self) -> Generator[None]:
        """Hold the I/O lock across a switch and signal once after the outermost
        operation releases it. Creating or importing a project also calls open()."""
        changed = False
        try:
            with self._io_lock:
                if self._switching_project:
                    yield
                    return
                before = self.project_revision
                self._switching_project = True
                try:
                    yield
                finally:
                    self._switching_project = False
                    changed = self.project_revision != before
        finally:
            if changed:
                self._project_changed()

    def _history_changed(self) -> None:
        if not self._switching_project:
            self._project_changed()

    def _project_changed(self) -> None:
        # Unsubscribe waits for pending wake-ups before the receiver closes its loop.
        with self._change_lock:
            for changed in self._change_listeners:
                try:
                    changed()
                except Exception as exc:
                    self._log.warning("project change listener failed", error=str(exc))

    @property
    def project_name(self) -> str | None:
        return self._svc.project(self._pid).name if self._pid is not None else None

    @property
    def project_revision(self) -> str:
        """Opaque edit token, independent of view refreshes."""
        steps = self._svc.history_steps(self._pid) if self._pid is not None else 0
        return f"{_PROJECT_NONCE}.{self._generation}.{steps}"

    @property
    def revision(self) -> int:
        """Monotonic counter bumped on every edit/undo/redo — for cheap change detection."""
        return self._version
