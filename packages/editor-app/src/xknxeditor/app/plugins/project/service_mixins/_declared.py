from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import contextlib
    import threading
    from collections.abc import (
        Callable,
        Collection,
        Generator,
        Iterable,
        Mapping,
        Sequence,
    )
    from contextlib import contextmanager
    from pathlib import Path
    from typing import Any

    from xknxeditor.app.concurrency import (
        io_guarded,
        revision_cached,
        revision_cached_by_args,
    )
    from xknxeditor.app.dali_lamps import LampNumbers
    from xknxeditor.app.device import (
        ComObject,
        Device,
        UnloadedDevice,
    )
    from xknxeditor.app.device_plugins import ConfigurationApp
    from xknxeditor.app.plugin_providers import (
        NativeConfiguration,
        NativeObject,
        PluginCapabilities,
        PluginProvider,
    )
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.health.type_sizes import SizeMismatch
    from xknxeditor.app.plugins.keyring.service import KeyringService
    from xknxeditor.app.plugins.project.applications_ahead import (
        ApplicationsAhead,
    )
    from xknxeditor.app.plugins.project.device_loading import DeviceLoader
    from xknxeditor.app.plugins.project.history import HistoryEntry
    from xknxeditor.app.plugins.project.local_copy import (
        WriteBack,
    )
    from xknxeditor.app.plugins.project.manufacturer_tool import ManufacturerTool
    from xknxeditor.app.plugins.project.paste import Shortfall
    from xknxeditor.app.plugins.project.project_diff import DetailRow, DeviceSnap
    from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot
    from xknxeditor.app.plugins.project.project_snapshot import ProjectRead
    from xknxeditor.app.plugins.project.service_mixins import ParamMode
    from xknxeditor.app.plugins.project.service_mixins.app_change import (
        ApplicationUpdateResult,
    )
    from xknxeditor.app.plugins.project.service_mixins.carry_over import (
        CopiedData,
        ObjectSettings,
    )
    from xknxeditor.app.plugins.project.service_mixins.device_compute import (
        _Recheck,
    )
    from xknxeditor.app.plugins.project.service_mixins.downloads import IpSettings
    from xknxeditor.app.plugins.project.service_mixins.group_links import (
        Assignment,
        GroupAddressInfo,
        GroupAddressUse,
        OutgrownGroupTables,
        PassThrough,
    )
    from xknxeditor.app.plugins.project.service_mixins.history_labels import (
        _History,
    )
    from xknxeditor.app.plugins.project.service_mixins.navigation import (
        _NavigationState,
    )
    from xknxeditor.app.plugins.project.service_mixins.plugin_copy import (
        CopiedParameters,
        OnLost,
        OwnSettings,
        PluginData,
    )
    from xknxeditor.app.plugins.project.service_mixins.product_data import (
        _ProductJob,
    )
    from xknxeditor.app.plugins.project.service_mixins.project_info import (
        ProjectInfo,
    )
    from xknxeditor.app.plugins.project.service_mixins.security import (
        OutgrownTables,
        SecurityAnswers,
    )
    from xknxeditor.app.plugins.project.service_mixins.security_rules import (
        IpSecureSettings,
    )
    from xknxeditor.app.plugins.project.service_mixins.topology import (
        _Area,
        _Line,
        _Segment,
    )
    from xknxeditor.app.plugins.project.service_mixins.views import (
        DeviceProduct,
        RemovedLink,
    )
    from xknxeditor.app.programming_mdt import FirmwareReadTarget
    from xknxeditor.dali.report import DiagnosticReport
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.download.project_data import GroupObjectLink
    from xknxeditor.download.scope import DownloadScope, PartialDownload
    from xknxeditor.download.secure_config import GroupSecurity
    from xknxeditor.prod import Application
    from xknxeditor.prod.loader import ParsedMembers
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.ui import UiNode
    from xknxeditor.proj import ProjectService as _ProjectService
    from xknxeditor.proj.core.addressing import (
        GroupAddressStyle,
    )
    from xknxeditor.proj.core.coupler_rules import CouplerDevice, PlacementRules
    from xknxeditor.proj.core.export_inputs import ExportInputs, TreeRow
    from xknxeditor.proj.core.ga_export import GaExport, NewGaProject
    from xknxeditor.proj.core.product_data import Row
    from xknxeditor.proj.core.service import (
        DeviceInfo,
        DeviceKeys,
        DeviceLinkInfo,
        FunctionInfo,
        GroupAddressSecurityError,
        GroupRangeInfo,
        LinkAddress,
        SpaceDeviceInfo,
        SpaceInfo,
        TradeInfo,
    )
    from xknxeditor.proj.core.service import (
        GroupAddressInfo as CoreGroupAddressInfo,
    )
    from xknxeditor.proj.models import ComObject as ComObjectRow
    from xknxeditor.proj.models import ComObject as ObjectRow
    from xknxeditor.proj.models import Device as DeviceRow
    from xknxeditor.vendor.mdt.firmware import FirmwareInfo


class Declared:
    if TYPE_CHECKING:
        _ahead_generation: int
        _app_cache: dict[str, Application]
        _applications_ahead: ApplicationsAhead
        _areas_cache: list[_Area] | None
        _build_keys: dict[int, tuple[Any, ...]]
        _calculated_anew: set[int]
        _calculated_lock: threading.Lock
        _calculated_pending: dict[int, tuple[Device, ChangeSet, set[str]]]
        _calculated_stored: int
        _catalog: CatalogService
        _co_reconcile_enabled: bool
        _code_page: str | None
        _comment_cache: dict[tuple[str, int, str], tuple[int, str | None]]
        _comment_target: tuple[str, int] | None
        _configuration_app_cache: tuple[str, list[ConfigurationApp]] | None
        _dali_reports: dict[tuple[int, int], tuple[str, str, DiagnosticReport]]
        _device_loader: DeviceLoader
        _device_reads: dict[tuple[str, int], tuple[tuple[int, int], object]]
        _devices_cache: list[Device] | None
        _devices_cache_version: int
        _download_generation: int
        _dynui_idle: dict[int, Device]
        _dynui_keep: int
        _dynui_lru: list[int]
        _dynui_used: dict[int, Device]
        _failed_loads: set[str]
        _filter_table_writers: dict[str, bool]
        _ga_cache: (
            tuple[list[tuple[int, CoreGroupAddressInfo]], list[GroupAddressInfo]] | None
        )
        _ga_tree_cache: (
            tuple[list[tuple[int, CoreGroupAddressInfo]], list[GroupRangeInfo]] | None
        )
        _generation: int
        _grouped: (
            tuple[tuple[int, int, int], list[tuple[int, CoreGroupAddressInfo]]] | None
        )
        _handled_failures: set[str]
        _checked_programs: set[str]
        _imported_products: frozenset[str]
        _imported_programs: frozenset[str] | None
        _io_lock: threading.RLock
        _ip_secure_cache: dict[int, tuple[tuple[int, int], IpSecureSettings | None]]
        _lines_cache: dict[int, list[_Line]] | None
        _load_generation: int
        _loading_lock: threading.Lock
        _log: Logger
        _mdt_firmware_reads: dict[int, tuple[FirmwareReadTarget, FirmwareInfo, str]]
        _missing_refs: tuple[int, list[str]] | None
        _model_snapshot: bool
        _navigation: _NavigationState
        _new_snapshots: dict[int, tuple[str, str]]
        _notices: list[tuple[str, str]]
        back_up_replaced: Callable[[Path, Path, bool], Path | None] | None
        replaced_backups: tuple[Path, ...]
        being_replaced: bool
        _noticing_outgrown: bool
        _noticing_unsecured: bool
        _object_index: dict[int, tuple[Device, ComObject]] | None
        _opened_history: _History
        _outgrown_before: dict[int, tuple[int, int]]
        _path: Path | None
        _pid: str | None
        _plugin_cache: dict[str, bool]
        _plugin_read_stamp: tuple[int, int, int, str, str, str] | None
        _plugin_reads: dict[tuple[str, int], tuple[Device, object]]
        _product_again: bool
        _product_lock: threading.Lock
        _product_results: list[tuple[_ProductJob, dict[str, Row]]]
        _product_running: bool
        _read_only: bool
        _recheck_generation: int
        _recheck_lock: threading.Lock
        _recheck_queue: dict[int, _Recheck]
        _rechecked: list[tuple[_Recheck, Device]]
        _refuse_removed_links: bool
        _warnings_of_attempt: list[Callable[[], None]] | None
        _other_types: dict[tuple[int, int], bool]
        _linking_actions: list[None]
        type_names: Callable[[], Mapping[str, str]]
        _removed_links_seen: list[RemovedLink] | None
        _revision_cache: dict[str, tuple[int, object]]
        _labelled_history: tuple[object, list[HistoryEntry]] | None
        # The group address file imported last, and where the history was right after it.
        _address_import: tuple[Path, tuple[int, int, str]] | None
        _saved_session: int | None
        _update_results: tuple[ApplicationUpdateResult, ...]
        _secured_before_step: set[int] | None
        _types_set: dict[int, str]
        _types_set_inside: dict[int, str] | None
        _security_products: tuple[int, int] | None
        _selected_element: tuple[str, int] | None
        _selected_node_id: int | None
        _selected_node_ids: set[int]
        _selected_space_id: int | None
        _sender_changes: int
        _snapshots: dict[int, tuple[str, str]] | None
        _source_cache: dict[str, str | None]
        _status_cache: dict[tuple[str, int], tuple[int, str | None]]
        _structure: int
        _svc: _ProjectService
        # Whether the edits made now are checked together (see ``ProjectService.whole_copy``).
        _tables_checked_later: bool
        _security_answers: SecurityAnswers | None
        _told_unwritable: bool
        _topology_cache_version: int
        _unavailable_generation: int
        _unavailable_products: set[tuple[str, str]]
        _undeclared_products: set[tuple[str, str]]
        _unloaded_devices: list[UnloadedDevice]
        _unsecured: set[int]
        _version: int
        _working_path: Path | None
        build_cancelled: Callable[[], bool] | None
        build_progress: Callable[[int, int, str], None] | None
        dali_lamps: LampNumbers
        keyring: KeyringService | None
        last_write_back: WriteBack | None
        last_write_back_error: str
        product_import_progress: Callable[[int, int], None] | None
        product_import_share: Callable[[float], None] | None
        ui_busy: Callable[[], bool]

        def download_tool_key(self, device: Device) -> bytes | None: ...
        def programming_conflict(self, node_id: int | None) -> str | None: ...
        def undo(self) -> bool: ...
        def redo(self) -> bool: ...
        @io_guarded(lambda: "")
        def steps_key(self) -> str: ...
        def _edit_blocked(self, node_id: int) -> bool: ...
        def _step_conflict(self, step: Callable[[], object]) -> str | None: ...
        def _checked_steps[T](self, edits: Callable[[], T], refused: T) -> T: ...
        def _step_blocked(self, step: Callable[[], object]) -> bool: ...
        def _refuse_edit(self, reason: str | None) -> bool: ...
        def commissioning_conflict(
            self, node_id: int, *, activating: bool
        ) -> str | None: ...
        def _address_change_blocked(self, node_id: int) -> bool: ...
        def group_address_conflict(self, ga_ids: Collection[int]) -> str | None: ...
        def _object_blocked(self, object_id: int) -> bool: ...
        def _link_blocked(self, object_id: int, ga_id: int) -> bool: ...
        def _address_blocked(self, ga_id: int) -> bool: ...
        def _range_blocked(self, range_id: int) -> bool: ...
        def _topology_blocked(
            self, kind: str, element_id: int, *, changes_addresses: bool = False
        ) -> bool: ...
        def _segment_settings_blocked(self, segment_id: int) -> bool: ...
        def _routing_conflict(self) -> str | None: ...
        def _certificate_conflict(self, serial: bytes) -> str | None: ...
        def _history_blocked(self, kind: str, data: dict[str, Any]) -> bool: ...
        def _emit(self, event: str, *args: Any) -> None: ...
        @property
        def loading(self) -> bool: ...
        @property
        def is_open(self) -> bool: ...
        @property
        def generation(self) -> int: ...
        @property
        def project_revision(self) -> str: ...
        def require_unchanged(self) -> None: ...
        def _dpt_to_derive_on_link(
            self, com_object_id: int, ga: "LinkAddress"
        ) -> str | None: ...
        @property
        def download_generation(self) -> int: ...
        @property
        def file_in_place(self) -> bool: ...
        def _named_file(self, working: Path) -> Path | str: ...
        @property
        def mirroring_active(self) -> bool: ...
        @property
        def mirror_home(self) -> Path | None: ...
        @property
        def model_catalog_stamp(self) -> tuple[int, str]: ...
        @io_guarded(lambda: None)
        def capture_model_snapshot(
            self, copy: Path | None = None, *, scratch: Path | None = None
        ) -> "ProjectModelSnapshot | None": ...
        def _log_left_out(
            self, source: Path, result: GaExport | NewGaProject
        ) -> None: ...
        @contextlib.contextmanager
        def switching_project(self) -> Generator[None]: ...
        def _reset(self) -> None: ...
        def _read_code_page(self) -> None: ...
        def project_code_page(self) -> str | None: ...
        def _bump(self, *, structural: bool = True) -> None: ...
        @property
        def revision(self) -> int: ...
        def _device_history_name(self, node_id: int) -> str: ...
        @contextlib.contextmanager
        def whole_copy(self, replaced: Device | None = None) -> Generator[None]: ...
        def _tell_when_made(self, tell: Callable[[], None]) -> None: ...
        def _warn_of_edit(self, event: str, **fields: Any) -> None: ...
        @contextlib.contextmanager
        def rollback_on_error(
            self, *, enabled: bool = True, group: bool = False
        ) -> Generator[None]: ...
        def as_one_event[T](
            self, edits: Callable[[], T], *, label_as: str | None = None
        ) -> T | None: ...
        @contextlib.contextmanager
        def one_undo_step(
            self,
            label: str | Callable[[], str | None] | None = None,
            *,
            atomic: bool = False,
            structural: bool = True,
        ) -> Generator[None]: ...
        @contextlib.contextmanager
        def grouped_steps(
            self,
            label: str | Callable[[], str | None] | None = None,
            *,
            structural: bool = True,
        ) -> Generator[None]: ...
        def _read_history(self) -> _History: ...
        def history(self) -> list[HistoryEntry]: ...
        def without_beg_binding(
            self, device: Device, params: Iterable[tuple[str, str]]
        ) -> list[tuple[str, str]]: ...
        @staticmethod
        def is_carel(device: Device | None) -> bool: ...
        def carel_values(self, device: Device) -> dict[str, str]: ...
        def carel_object_settings(
            self, device: Device
        ) -> tuple[ObjectSettings, ...]: ...
        def keep_resized_objects(
            self, node_id: int, before: Sequence[ObjectSettings]
        ) -> None: ...
        def apply_carel_objects(
            self, node_id: int, settings: Sequence[ObjectSettings]
        ) -> None: ...
        def _object_roles(
            self, device: Device
        ) -> dict[str, tuple[NativeObject, tuple[str, ...]]] | None: ...
        def carel_object_roles(
            self, device: Device
        ) -> dict[str, tuple[NativeObject, tuple[str, ...]]]: ...
        def _plugin_read[T](
            self, name: str, device: Device, read: Callable[[], T]
        ) -> T: ...
        def persist_device_blob(
            self, device: Device, name: str, data: bytes, *, label: str | None = None
        ) -> None: ...
        @staticmethod
        def is_smarttouch(device: Device | None) -> bool: ...
        def _smarttouch_blob(
            self, device: Device, existing: bytes | None
        ) -> bytes | None: ...
        def _synced_binary_data(
            self,
            device: Device,
            values: Mapping[str, str],
            binary_data: dict[str, bytes] | None = None,
            *,
            backup: bool = True,
            sync_navigation: bool = True,
        ) -> dict[str, bytes] | None: ...
        def device_binary_data(self, device: Device, name: str) -> bytes | None: ...
        def _configure_plugin(
            self,
            device: Device,
            provider: "PluginProvider",
            config: "NativeConfiguration",
            *,
            label: str | None = None,
            object_changes: Mapping[str, Mapping[str, Any]] | None = None,
            label_as: Mapping[str, Any] | None = None,
        ) -> list[dict[str, Any]]: ...
        def _set_native_objects_fields(
            self,
            device: Device,
            references: Sequence[str],
            fields: Mapping[str, object],
            label: str,
        ) -> bool: ...
        def export_inputs(
            self, before_each: Callable[[Device], None] | None = None
        ) -> ExportInputs: ...
        @contextmanager
        def _parsing_products_ahead(
            self, source: Path, password: str | None, cancel: threading.Event | None
        ) -> Generator["Callable[[], ParsedMembers | None]"]: ...
        def _note_unreadable_products(self, programs: Collection[str]) -> None: ...
        def _import_product_data(self) -> None: ...
        def _sync_product_data(self) -> None: ...
        def _finish_product_data(self) -> None: ...
        def _device_read[T](
            self, name: str, node_id: int, read: Callable[[], T]
        ) -> T: ...
        def _device_row(self, node_id: int) -> DeviceRow | None: ...
        def _links_of_objects(
            self, device: Device, objects: Sequence[ComObjectRow]
        ) -> list[RemovedLink]: ...
        def manufacturer_tool(self, device: Device) -> ManufacturerTool: ...
        def _report_removed_links(
            self, device: Device, removed: list[RemovedLink]
        ) -> None: ...
        def object_settings(self, device: Device) -> list[ObjectSettings]: ...
        def apply_object_settings(
            self, node_id: int, settings: Sequence[ObjectSettings], *, reset: bool
        ) -> list[ObjectSettings]: ...
        def _set_plugin_object(
            self, node_id: int, reference: str, wanted: ObjectSettings
        ) -> list[str]: ...
        def _set_object_fields(
            self, stored: ObjectRow, values: Mapping[str, Any]
        ) -> None: ...
        def set_acknowledged(self, com_object_id: int, acknowledges: str) -> None: ...
        def copied_data(
            self, source: DeviceRow, *, include_active: bool
        ) -> CopiedData: ...
        def tell_shortfall(
            self,
            source: DeviceRow,
            shortfall: Shortfall,
            *,
            on_lost: "OnLost | None",
        ) -> None: ...
        def tell_not_copied(
            self,
            source: DeviceRow,
            copy: DeviceRow,
            data: CopiedData,
            on_lost: "OnLost",
        ) -> None: ...
        def _source_label(self, source: DeviceRow) -> str: ...
        def parameters_to_copy(self, node_id: int) -> CopiedParameters | None: ...
        def plugin_data(self, node_id: int) -> PluginData: ...
        def prepared_download(self, device: Device) -> PreparedDownload | None: ...
        def own_object_settings(self, device: Device) -> OwnSettings | None: ...
        def keep_own_object_settings(self, node_id: int, own: OwnSettings) -> None: ...
        def copy_plugin_data(
            self,
            node_id: int,
            data: PluginData,
            on_lost: OnLost | None,
            *,
            links: bool = True,
        ) -> bool: ...
        def copy_plugin_groups(
            self,
            node_id: int,
            targets: Mapping[int, int],
            data: PluginData,
            on_lost: OnLost | None,
        ) -> None: ...
        @io_guarded(lambda: None)
        def ip_settings(self, node_id: int) -> IpSettings | None: ...
        def set_ip_settings(
            self,
            node_id: int,
            *,
            assign: str | None = None,
            ip_address: str | None = None,
            subnet_mask: str | None = None,
            default_gateway: str | None = None,
        ) -> str | None: ...
        def multicast_address_devices(self) -> list[int]: ...
        def latency_devices(self) -> list[int]: ...
        def backbone_key_devices(self) -> list[int]: ...
        @io_guarded(dict)
        @revision_cached
        def pending_downloads(self) -> dict[int, tuple[str, ...]]: ...
        @io_guarded(frozenset)
        @revision_cached
        def couplers_needing_download(self) -> frozenset[int]: ...
        def _note_loaded_filter_tables(self, *, imported: bool = False) -> None: ...
        def download_parts(
            self, node_id: int, scope: "DownloadScope"
        ) -> "PartialDownload": ...
        def allows_scope(self, device: Device, scope: "DownloadScope") -> bool: ...
        def plugin_capabilities(
            self, device: Device
        ) -> "PluginCapabilities | None": ...
        def _record_downloads_cut_off(self) -> None: ...
        def _is_ip_device_on_line(self, row: "DeviceRow") -> bool: ...
        def set_device_commissioning(
            self,
            node_id: int,
            *,
            serial_number: str | None = None,
            last_download: str | None = None,
            individual_address_loaded: bool | None = None,
            application_program_loaded: bool | None = None,
            communication_part_loaded: bool | None = None,
            medium_config_loaded: bool | None = None,
            parameters_loaded: bool | None = None,
            mac_address: str | None = None,
            download: bool = False,
            from_device: bool = False,
            ip_address: str | None = None,
            clear_load_data: bool = False,
            clear_network: bool = False,
            binary_updates: Mapping[str, tuple[bytes, bytes]] | None = None,
            filter_table_digest: str | None = None,
            same_device: bool = False,
        ) -> None: ...
        def _group_security(self, device: Device) -> "GroupSecurity | None": ...
        @io_guarded(dict)
        def _objects_by_id(self) -> dict[int, tuple[Device, ComObject]]: ...
        def com_object_requires_security(self, com_object_id: int) -> bool: ...
        def _security_tables_overflow(
            self,
            com_object_id: int,
            ga: "LinkAddress",
            sending_link: int | None = None,
            *,
            is_sending: bool = False,
        ) -> str | None: ...
        @contextlib.contextmanager
        def noticing_unsecured(self) -> Generator[set[int]]: ...
        @contextlib.contextmanager
        def _noticing_unsecured_once(self) -> Generator[None]: ...
        def _unsecured_notice(self) -> str | None: ...
        @contextlib.contextmanager
        def noticing_outgrown(self) -> Generator[list[OutgrownTables]]: ...
        def _outgrown_notice(self) -> str | None: ...
        def _note_types_set(self, ga_ids: Iterable[int], dpt: str | None) -> None: ...
        def size_mismatches(self, types: Mapping[int, str]) -> list[SizeMismatch]: ...
        def _size_mismatch_notice(self) -> str | None: ...
        @contextlib.contextmanager
        def _one_message_for_links(self) -> Generator[None]: ...
        def _other_types_notice(self) -> str | None: ...
        def _tables_full(self, step: Callable[[], object]) -> bool: ...
        def _place_full(self, step: Callable[[], object]) -> bool: ...
        def _group_place_full(self, step: Callable[[], object]) -> str | None: ...
        def _secured_tables_full(self, step: Callable[[], object]) -> str | None: ...
        def _tables_full_reason(self, step: Callable[[], object]) -> str | None: ...
        def _copies_full_reason(
            self,
            before: Mapping[int, tuple[int, int]],
            existing: Collection[int],
            replaced: Device | None = None,
        ) -> str | None: ...
        def _new_place_refused(self, error: "GroupAddressSecurityError") -> str: ...
        def _make_secured(self, step: Callable[[], object]) -> None: ...
        def _bump_linked(self) -> None: ...
        def _link_would_unsecure(
            self, com_object_id: int, ga: "LinkAddress"
        ) -> bool: ...
        def _interface_would_unsecure(
            self, device: Device, ref_id: str, group_address_ids: Collection[int]
        ) -> str | None: ...
        def secure_commissioning(self, device: Device) -> bool | None: ...
        @io_guarded(frozenset)
        @revision_cached
        def secure_device_ids(self) -> frozenset[int]: ...
        def secure_commissioning_of(self, node_id: int) -> bool: ...
        def secure_backbone(self) -> tuple[bytes, int] | None: ...
        def _project_name_for_keyring(self) -> str: ...
        def _ip_secure_application(
            self, app: Application, hardware_ref: str | None
        ) -> bool: ...
        def _secures_routing(
            self, app: Application | None, hardware_ref: str | None
        ) -> bool: ...
        def _ensure_ip_secrets(
            self, node_id: int, app: Application | None, hardware_ref: str | None
        ) -> None: ...
        def _bus_interface_names(
            self, refs: Iterable[str], app: Application, *known: Application
        ) -> dict[str, str]: ...
        def _repair_bus_interfaces(self) -> None: ...
        def _changed_bus_interfaces(
            self, device: Device, new_app: Application
        ) -> dict[str, str]: ...
        def refresh_catalog_resolution(
            self,
            *,
            rebuild: bool = False,
            cancelled: Callable[[], bool] | None = None,
        ) -> bool: ...
        def _complete_ip_secrets(
            self, node_id: int, app: Application, hardware_ref: str | None
        ) -> None: ...
        def set_backbone_security(self, mode: str | None) -> None: ...
        def prepare_backbone_key(self) -> None: ...
        def download_routing_blocking(self, device: Device) -> bool | None: ...
        def set_tool_key_loaded(self, device: Device, tool_key: bytes) -> None: ...
        def set_tool_key_unconfirmed(self, device: Device, tool_key: bytes) -> None: ...
        @property
        def project_password(self) -> str | None: ...
        def device_keys(
            self, device: Device | UnloadedDevice
        ) -> "DeviceKeys | None": ...
        @io_guarded(list)
        def get_group_range_tree(self) -> list["GroupRangeInfo"]: ...
        @io_guarded(list)
        @revision_cached
        def get_space_tree(self) -> list["SpaceInfo"]: ...
        @io_guarded(lambda: None)
        @revision_cached
        def get_project_metadata(self) -> ProjectInfo | None: ...
        @io_guarded(lambda: None)
        def has_project_log(self) -> bool | None: ...
        @io_guarded(lambda: None)
        def get_device_info(self, node_id: int) -> "DeviceInfo | None": ...
        def _ensure_topology_cache(self) -> None: ...
        @io_guarded(list)
        def get_areas(self) -> list[_Area]: ...
        @io_guarded(list)
        def get_lines(self, area_id: int) -> list[_Line]: ...
        @property
        @io_guarded(list)
        def group_addresses(self) -> list[GroupAddressInfo]: ...
        @io_guarded(lambda: None)
        @revision_cached_by_args
        def get_group_address(self, ga_id: int) -> GroupAddressInfo | None: ...
        @io_guarded(lambda: None)
        @revision_cached_by_args
        def linked_group_address(
            self, com_object_db_id: int, ga_id: int
        ) -> tuple[str, str] | None: ...
        def move_group_addresses(
            self, ga_ids: Sequence[int], range_id: int
        ) -> str | None: ...
        @io_guarded(list)
        @revision_cached_by_args
        def get_assignments_for_ga(self, ga_id: int) -> list[Assignment]: ...
        def group_address_link_count(self, ga_ids: Collection[int]) -> int: ...
        def group_address_uses(
            self,
        ) -> Mapping[int, tuple[GroupAddressUse, ...]]: ...
        @io_guarded(list)
        @revision_cached
        def device_links(self) -> list["DeviceLinkInfo"]: ...
        @contextlib.contextmanager
        def reading(self) -> Generator[bool]: ...
        @io_guarded(lambda: False)
        def has_group_address(self, ga_id: int) -> bool: ...
        @io_guarded(list)
        @revision_cached_by_args
        def get_links_for_com_object(
            self, com_object_db_id: int
        ) -> list[Assignment]: ...
        def _outgrown_group_tables(
            self, devices: Iterable[Device]
        ) -> list[OutgrownGroupTables]: ...
        def group_communication_for(
            self, device: Device
        ) -> "GroupCommunication | None": ...
        def group_links_for(
            self, device: Device, speakers: Collection[tuple[str, int]] = ()
        ) -> "list[GroupObjectLink]": ...
        def _filter_table_for(
            self,
            device: Device,
            device_address: int,
            links: dict[int, set[int]] | None = None,
            pass_through: PassThrough | None = None,
        ) -> bytes | None: ...
        def _routed_group_addresses_for(
            self,
            device: Device,
            device_address: int,
            links: dict[int, set[int]] | None = None,
            pass_through: PassThrough | None = None,
        ) -> list[int] | None: ...
        @revision_cached
        def _coupler_node_ids(self) -> frozenset[int]: ...
        def _coupler_sides(
            self,
            device: Device,
            device_address: int,
            links: dict[int, set[int]] | None = None,
        ) -> tuple[set[int], set[int], int | None] | None: ...
        def _pass_through_of(self, node_ids: Iterable[int]) -> PassThrough: ...
        @io_guarded(dict)
        def _all_device_group_addresses(
            self, changed: tuple[int, dict[str, list[int]]] | None = None
        ) -> dict[int, set[int]]: ...
        def rename_area(self, area_id: int, old_name: str, new_name: str) -> None: ...
        def rename_line(self, line_id: int, old_name: str, new_name: str) -> None: ...
        @io_guarded(dict)
        @revision_cached
        def device_segments(self) -> dict[int, int]: ...
        def _rf_capabilities(self, node_id: int) -> tuple[str | None, str | None]: ...
        def device_ip_domain_address(
            self, device: Device
        ) -> tuple[bytes | None, bool]: ...
        def _line_of_segment(
            self, segment_id: int | None
        ) -> tuple[int, _Line] | None: ...
        def find_line(self, line_id: int) -> _Line | None: ...
        def find_segment(self, segment_id: int) -> _Segment | None: ...
        def add_segment(
            self, line_id: int, name: str | None = None, medium_type: str | None = None
        ) -> int | None: ...
        def rename_segment(self, segment_id: int, name: str) -> None: ...
        def set_line_medium(self, line_id: int, medium_type: str) -> None: ...
        def _device_roles(self) -> tuple[set[int], set[int]]: ...
        def _line_couplers(self) -> set[int]: ...
        def set_segment_medium(self, segment_id: int, medium_type: str) -> None: ...
        def segment_medium(self, segment_id: int) -> tuple[str, bool] | None: ...
        def _coupler_device(
            self, hardware2program_ref_id: str | None
        ) -> CouplerDevice | None: ...
        def _can_feed_segment(
            self, hardware2program_ref_id: str | None, number: int | None
        ) -> bool: ...
        def _placed_as_coupler(
            self, hardware2program_ref_id: str | None, segment_id: int
        ) -> bool: ...
        def _needs_filter_table(self, app: Any) -> bool | None: ...
        def _repeats_line(
            self, hardware2program_ref_id: str | None, segment_id: int
        ) -> bool | None: ...
        def _starts_at_zero(
            self, hardware2program_ref_id: str | None, segment_id: int
        ) -> bool: ...
        def _copy_starts_at_zero(
            self, source: "DeviceRow", segment_id: int
        ) -> bool: ...
        def move_line(self, line_id: int, area_id: int) -> str | None: ...
        def move_segment(self, segment_id: int, line_id: int) -> str | None: ...
        def check_device_medium(
            self,
            hardware2program_ref_id: str | None,
            segment_id: int,
            label: str | Callable[[], str],
            *,
            moving: Collection[int] = (),
            check_couplers: bool = True,
        ) -> None: ...
        def placement_rules(
            self, hardware2program_ref_id: str | None
        ) -> PlacementRules: ...
        def _check_line_medium(self, node_id: int, address: str) -> None: ...
        @io_guarded(dict)
        @revision_cached
        def device_lines(self) -> dict[int, str]: ...
        def move_device_to_segment(self, node_id: int, segment_id: int) -> None: ...
        @property
        def selected_device(self) -> Device | None: ...
        @selected_device.setter
        def selected_device(self, device: Device | None) -> None: ...
        def _note_dynamic_ui_use(self, device: Device) -> None: ...
        def _forget_replaced(self, device: Device) -> None: ...
        def _deselect_deleted(self, existing: Collection[int]) -> None: ...
        def _installation(self) -> Any: ...
        def _default_device_segment_id(self) -> int | None: ...
        def completion_status(self, kind: str, element_id: int) -> str | None: ...
        @property
        @io_guarded(lambda: GroupAddressStyle.THREE_LEVEL)
        @revision_cached
        def group_address_style(self) -> GroupAddressStyle: ...
        def create_group_address_value(
            self, value: int, name: str = ""
        ) -> int | None: ...
        def create_group_address_in(
            self, range_id: int, address: int, name: str
        ) -> int | None: ...
        def set_group_address_dpt(self, ga_id: int, dpt: str | None) -> None: ...
        def rename_group_address(self, ga_id: int, name: str) -> None: ...
        def set_group_address_address(self, ga_id: int, address: str) -> bool: ...
        def _typed_group_addresses(self, addresses: Iterable[str]) -> list[int]: ...
        def _renumber_group_address(
            self,
            ga_id: int,
            address: str,
            around: Callable[[], contextlib.AbstractContextManager[None]],
        ) -> bool: ...
        def move_group_address(self, ga_id: int, range_id: int) -> str | None: ...
        def _place_group_address(
            self,
            ga_id: int,
            range_id: int,
            around: Callable[[], contextlib.AbstractContextManager[None]],
        ) -> tuple[bool, str | None]: ...
        def move_group_range(
            self, range_id: int, parent_id: int | None
        ) -> str | None: ...
        def rename_group_range(self, range_id: int, name: str) -> None: ...
        @contextlib.contextmanager
        def _native_group_edit(self) -> Generator[None]: ...
        def set_flag(
            self, device: Device, co_id: str, flag_name: str, value: bool
        ) -> None: ...
        def set_com_object_datapoint_type(
            self, device: Device, co_id: str, value: str | None
        ) -> None: ...
        def set_com_object_priority(
            self, device: Device, co_id: str, value: str | None
        ) -> None: ...
        def _find_com_object_row(self, co_db_id: int) -> "ComObjectRow | None": ...
        def link_com_object_to_ga(
            self,
            com_object_id: int,
            group_address_id: int,
            is_sending: bool = False,
            *,
            on_refused: Callable[[str], None] | None = None,
        ) -> int | None: ...
        def set_com_object_sending(
            self, com_object_id: int, group_address_id: int
        ) -> bool: ...
        def _plugin_decides_sending(self, com_object_id: int) -> bool: ...
        def _object_history_target_of(self, co_db_id: int) -> str: ...
        def unlink_com_object_from_ga(
            self,
            assignment_id: int,
            com_object_id: int = 0,
            group_address_id: int = 0,
            is_sending: bool = False,
        ) -> None: ...
        def move_function(self, function_id: int, space_id: int) -> None: ...
        @io_guarded(list)
        @revision_cached
        def get_unassigned_devices(self) -> "list[SpaceDeviceInfo]": ...
        def _main_line(self, area_id: int) -> _Line | None: ...
        def find_topology(
            self, kind: str, element_id: int
        ) -> "_Area | _Line | None": ...
        def find_space(self, space_id: int) -> "SpaceInfo | None": ...
        def find_function(self, function_id: int) -> "FunctionInfo | None": ...
        def move_space(
            self, space_id: int, new_parent_id: int | None
        ) -> str | None: ...
        @io_guarded(list)
        @revision_cached
        def get_trade_tree(self) -> list["TradeInfo"]: ...
        def move_trade(self, trade_id: int, new_parent_id: int | None) -> None: ...
        def add_trade_device(self, trade_id: int, node_id: int) -> None: ...
        def remove_trade_device(self, trade_id: int, node_id: int) -> None: ...
        def set_device_space(
            self, device_id: int, space_id: int | None
        ) -> str | None: ...
        def _device_media(self, hardware2program_ref_id: str | None) -> set[str]: ...
        def _initial_rows(
            self, name: str, app: Application, parameters: list[tuple[str, str]] | None
        ) -> tuple[list[tuple[str, str]], list[ComObject], list[tuple[str, str]]]: ...
        def _initial_device(
            self, name: str, app: Application, parameters: list[tuple[str, str]] | None
        ) -> Device: ...
        def add_device(
            self,
            product_ref_id: str,
            hardware2program_ref_id: str | None,
            name: str,
            app: Application | None,
            *,
            segment_id: int | None = None,
            address: int | None = None,
            parameters: list[tuple[str, str]] | None = None,
            addin_data: tuple[tuple[str, str, bytes, str], ...] = (),
            product: DeviceProduct | None = None,
            secure_commissioning: bool | None = None,
            with_additional_addresses: bool = True,
            require_additional_addresses: bool = False,
            space_id: int | None = None,
            no_address: bool = False,
            unassigned: bool = False,
            check_medium: bool = True,
            copied: CopiedData | None = None,
        ) -> int | None: ...
        def additional_address_count(self, device: Device) -> int: ...
        def _forget_rejected_inputs(self, node_ids: Collection[int]) -> None: ...
        def edit_params(
            self,
            device: Device,
            edits: list[tuple[str, str]],
            *,
            mode: ParamMode = "edit",
            label: str | None = None,
            skip_invalid: bool = False,
            together: bool = False,
        ) -> "ChangeSet": ...
        def recalculate_params(
            self, node_id: int, ref_ids: list[str], *, stored: bool = False
        ) -> "ChangeSet": ...
        def parameter_driven_com_objects(self, device: Device) -> set[str]: ...
        def commit_param_changes(
            self,
            device: Device,
            changes: "ChangeSet",
            old_active: set[str],
            *,
            label: str | None = None,
        ) -> None: ...
        def _persist_param_changes(
            self,
            device: Device,
            changes: "ChangeSet",
            old_active: set[str],
            *,
            label: str | None = None,
            binary_data: dict[str, bytes] | None = None,
            sync_navigation: bool = True,
            ui: "list[UiNode] | None" = None,
        ) -> None: ...
        def _com_object_changes(
            self, device: Device, old_active: set[str]
        ) -> tuple[set[str] | None, list[tuple[str, str]], list[str]]: ...
        def _com_object_target(
            self, device: Device, old_active: set[str], current: set[str] | None = None
        ) -> set[str] | None: ...
        def calculated_devices(self) -> frozenset[int]: ...
        def _refresh_device(self, node_id: int) -> bool: ...
        def _bump_device(self, node_id: int) -> None: ...
        def _calculate_anew(
            self, node_ids: Collection[int], *, now: bool = False
        ) -> None: ...
        def _store_calculated(
            self,
            *,
            rebuilt: int | None = None,
            edited: Device | None = None,
            refresh: bool = True,
        ) -> None: ...
        def _load_ahead_anew(self, dropped: Iterable[Application]) -> None: ...
        def _resolve_app(
            self, program_ref: str | None, application_ref: str | None = None
        ) -> Application | None: ...
        def _without_application(self, program_ref: str | None) -> bool: ...
        def plugin_baggage_source(
            self, program_ref: str | None
        ) -> Callable[[str], bytes | None] | None: ...
        @property
        @io_guarded(list)
        def devices(self) -> list[Device]: ...
        @property
        def unloaded_devices(self) -> list[UnloadedDevice]: ...
        def find_device_by_node_id(self, node_id: int) -> Device | None: ...
        def _products_for_security(self, pid: str) -> tuple[int, int]: ...
        @io_guarded(list)
        def _grouped_addresses(self) -> list[tuple[int, "CoreGroupAddressInfo"]]: ...
        def _device_differences(
            self,
            mine: "tuple[ProjectRead, DeviceSnap]",
            theirs: "tuple[ProjectRead, DeviceSnap]",
            resolve_app: "Callable[[str | None, str | None], Application | None]",
            names: Mapping[str, str],
        ) -> "list[DetailRow] | None": ...
        def _committed_device(self, row: Any) -> Device | None: ...
        def _export_tree_rows(self) -> list[TreeRow]: ...
        def _retain_tree_evaluator(self, device_id: int) -> bool: ...
