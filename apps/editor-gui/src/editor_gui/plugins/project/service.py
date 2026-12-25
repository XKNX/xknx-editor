"""GUI project facade: lazy device view over ProjectService with selection and pub/sub."""

import base64
import contextlib
import datetime
import functools
import hashlib
import io
import os
import platform
import re
import secrets
import shutil
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Iterable,
    Iterator,
    Mapping,
)
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from editor_gui.concurrency import (
    io_guarded,
    raise_on_refusal,
    revision_cached,
    revision_cached_by_args,
)
from editor_gui.dali_lamps import LampNumbers
from editor_gui.device import (
    FLAG_LABELS,
    ComObject,
    Device,
    UnloadedDevice,
    address_order,
    device_label,
    flag_letter,
    priority_text,
)
from editor_gui.device_channels import find_parameter
from editor_gui.device_info import device_app_version_text
from editor_gui.device_plugins import ConfigurationApp, configuration_apps
from editor_gui.device_snapshot import (
    SnapshotState,
    decode_snapshot,
    encode_snapshot,
    snapshot_key,
    snapshot_state,
)
from editor_gui.dpt import dpt_from_token
from editor_gui.parameter_search import value_display
from editor_gui.plugin_providers import fixed_priority, native_blob_names
from editor_gui.plugins.connection.strings import S as CONNECTION_S
from editor_gui.plugins.project.applications_ahead import (
    ApplicationsAhead,
    applications_by_use,
)
from editor_gui.plugins.project.code_page import code_page_text
from editor_gui.plugins.project.device_loading import DeviceLoader
from editor_gui.plugins.project.element_status import status_label, usage_label
from editor_gui.plugins.project.extended_copy import (
    ExtendedCopyOptions,
    SourceKind,
    copy_sources,
    copy_targets,
    empty_summary,
    plan_extended_copy,
    plan_summary,
    range_level,
)
from editor_gui.plugins.project.history import HistoryEntry
from editor_gui.plugins.project.local_copy import (
    Choice,
    LocalCopy,
    OpenProblem,
    WriteBack,
    copy_atomic,
    is_damaged,
)
from editor_gui.plugins.project.medium_text import (
    medium_error_text,
    segment_display_name,
)
from editor_gui.plugins.project.object_linking import sending_first
from editor_gui.plugins.project.paste import (
    PasteError,
    PasteKind,
    Paster,
    PasteTarget,
    device_attributes,
    device_row,
    device_texts,
    object_setting_rows,
)
from editor_gui.plugins.project.service_mixins import ParamMode as ParamMode
from editor_gui.plugins.project.service_mixins._declared import Declared
from editor_gui.plugins.project.service_mixins.app_change import AppChangeMixin
from editor_gui.plugins.project.service_mixins.app_change import (
    UpdateApplicationResult as UpdateApplicationResult,
)
from editor_gui.plugins.project.service_mixins.carel import CarelMixin
from editor_gui.plugins.project.service_mixins.carry_over import (
    CarryOverMixin,
    CopiedData,
    ObjectSettings,
    matching_object,
)
from editor_gui.plugins.project.service_mixins.dali import DaliMixin
from editor_gui.plugins.project.service_mixins.downloads import (
    DownloadsMixin,
)
from editor_gui.plugins.project.service_mixins.downloads import IpSettings as IpSettings
from editor_gui.plugins.project.service_mixins.functions import FunctionsMixin
from editor_gui.plugins.project.service_mixins.group_links import (
    Assignment as Assignment,
)
from editor_gui.plugins.project.service_mixins.group_links import (
    BusInterfaceInfo as BusInterfaceInfo,
)
from editor_gui.plugins.project.service_mixins.group_links import (
    CouplerFilterTable as CouplerFilterTable,
)
from editor_gui.plugins.project.service_mixins.group_links import (
    CouplerRouting as CouplerRouting,
)
from editor_gui.plugins.project.service_mixins.group_links import (
    FilterTableEntry as FilterTableEntry,
)
from editor_gui.plugins.project.service_mixins.group_links import (
    GroupAddressInfo as GroupAddressInfo,
)
from editor_gui.plugins.project.service_mixins.group_links import (
    GroupLinksMixin,
    is_powerline,
)
from editor_gui.plugins.project.service_mixins.group_links import (
    SuggestedGroupAddresses as SuggestedGroupAddresses,
)
from editor_gui.plugins.project.service_mixins.mdt import MdtMixin
from editor_gui.plugins.project.service_mixins.navigation import (
    NavigationMixin,
    _NavigationState,
    _stored_kind,
)
from editor_gui.plugins.project.service_mixins.plugin_config import (
    MissingGroupAddresses as MissingGroupAddresses,
)
from editor_gui.plugins.project.service_mixins.plugin_config import (
    PluginConfigMixin,
    _qualified_com_object_ref,
)
from editor_gui.plugins.project.service_mixins.plugin_copy import (
    OnLost,
    PluginCopyMixin,
    PluginData,
)
from editor_gui.plugins.project.service_mixins.product_data import (
    BuildCancelled as BuildCancelled,
)
from editor_gui.plugins.project.service_mixins.product_data import (
    ProductDataMixin,
    _device_source_key,
    _ProductJob,
)
from editor_gui.plugins.project.service_mixins.project_info import (
    _INSTALLATION,
    ProjectInfoMixin,
)
from editor_gui.plugins.project.service_mixins.project_info import (
    BuildingsView as BuildingsView,
)
from editor_gui.plugins.project.service_mixins.project_info import (
    ProjectInfo as ProjectInfo,
)
from editor_gui.plugins.project.service_mixins.project_info import (
    ProjectTrace as ProjectTrace,
)
from editor_gui.plugins.project.service_mixins.security import (
    FACTORY_RESET as FACTORY_RESET,
)
from editor_gui.plugins.project.service_mixins.security import SecurityMixin
from editor_gui.plugins.project.service_mixins.security import (
    SecurityTablesFull as SecurityTablesFull,
)
from editor_gui.plugins.project.service_mixins.security_rules import (
    IpSecureInterface as IpSecureInterface,
)
from editor_gui.plugins.project.service_mixins.security_rules import (
    IpSecureSettings as IpSecureSettings,
)
from editor_gui.plugins.project.service_mixins.security_rules import (
    _int_or,
    _ProductSecurity,
    flags_let_send,
)
from editor_gui.plugins.project.service_mixins.security_rules import (
    ip_secure_users as ip_secure_users,
)
from editor_gui.plugins.project.service_mixins.security_rules import (
    tunnelling_users as tunnelling_users,
)
from editor_gui.plugins.project.service_mixins.smarttouch import SmartTouchMixin
from editor_gui.plugins.project.service_mixins.topology import (
    RouteCoupler as RouteCoupler,
)
from editor_gui.plugins.project.service_mixins.topology import (
    TopologyMixin,
    _Area,
    _Line,
    _Segment,
)
from editor_gui.plugins.project.service_mixins.topology import (
    additional_address_error_text as additional_address_error_text,
)
from editor_gui.plugins.project.service_mixins.topology import (
    line_display_name as line_display_name,
)
from editor_gui.plugins.project.space_text import space_error_text
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.unlisted_edits import (
    UnlistedEdit,
    loaded_devices,
    unlisted_edits,
)
from editor_gui.settings import config_dir
from editor_gui.strings import S as APP_S
from xknxeditor.catalog.core.hardware import FactoryData
from xknxeditor.namespaces.intermediate import (
    ComObjectInstanceRef,
    ParameterInstanceRef,
)
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.namespaces.intermediate.enable_t import Enable
from xknxeditor.prod import Application
from xknxeditor.prod.application import unload_idle_applications
from xknxeditor.prod.errors import ImportCancelled, check_cancelled
from xknxeditor.prod.gc_pause import gc_paused, release_long_lived
from xknxeditor.prod.parser_v2.calculation import VALIDATION_FAILED
from xknxeditor.prod.parser_v2.ui.channel_parameters import (
    ChannelTargets,
    find_channel_targets,
    flatten_parameters,
)
from xknxeditor.proj import (
    AdditionalAddressError,
    IndividualAddressInUseError,
    ProjectStorageError,
    ProjectWriteError,
    ReservedGroupAddressError,
    WriteProblem,
    ensure_sqlite_writable,
)
from xknxeditor.proj import ProjectService as _ProjectService
from xknxeditor.proj import import_ga_export as _import_ga_export
from xknxeditor.proj import is_ga_export as _is_ga_export
from xknxeditor.proj import write_ga_export as _write_ga_export
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    RangeNames,
    format_ga,
    parse_ga,
    parse_ia,
)
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.event_store import StepRefused
from xknxeditor.proj.core.export_inputs import (
    ExportCacheRows,
    TreeRow,
)
from xknxeditor.proj.core.ga_export import GaCsvExport, NewGaProject
from xknxeditor.proj.core.ga_export import write_ga_csv as _write_ga_csv
from xknxeditor.proj.core.medium import (
    MEDIUM_NAMES,
    MEDIUM_TP,
    MediumError,
    device_fits,
    format_domain_address,
    medium_name,
    parse_domain_address,
    sub_segment_media,
)
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions
from xknxeditor.proj.core.product_data import Row
from xknxeditor.proj.core.project_secrets import check_project_password
from xknxeditor.proj.core.service import DEFAULT_MULTICAST_ADDRESS, BinaryDataEntry
from xknxeditor.proj.core.space_rules import SpaceRuleError

if TYPE_CHECKING:
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.keyring.service import KeyringService
    from editor_gui.plugins.project.project_diff import (
        DetailRow,
        DeviceSnap,
    )
    from editor_gui.plugins.project.project_model import ProjectModelSnapshot
    from editor_gui.plugins.project.project_snapshot import ProjectRead
    from editor_gui.programming_mdt import FirmwareReadTarget
    from xknxeditor.catalog import ProductSummary
    from xknxeditor.dali.report import DiagnosticReport
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.ui import UiNode
    from xknxeditor.proj.core.service import (
        AdditionalAddressInfo,
        DeviceInfo,
        ForcedSecurity,
        FunctionInfo,
        GroupRangeInfo,
        LinkAddress,
        SpaceDeviceInfo,
        SpaceInfo,
        TradeInfo,
        WrittenByAnotherProgramFrom,
    )
    from xknxeditor.proj.core.service import (
        GroupAddressInfo as CoreGroupAddressInfo,
    )
    from xknxeditor.proj.models import ComObject as ComObjectRow
    from xknxeditor.proj.models import Device as DeviceRow
    from xknxeditor.vendor.mdt.firmware import FirmwareInfo
# How often the evaluation in the background looks whether the user paused (seconds).
_RECHECK_IDLE_POLL = 0.1
# After each device the evaluation in the background rests this many times as long as the device
# took: it takes at most half of the time, so the editor stays responsive meanwhile.
_RECHECK_REST = 1.0


# The file of a project not saved under a name yet (see ProjectService.new_untitled).
_UNTITLED_NAME = re.compile(r"untitled-\d{4}-\d{2}-\d{2}-\d{6}(-\d+)?\.xknx")


_FLAG_COLUMNS: dict[str, str] = {
    "communication": "communication_flag",
    "read": "read_flag",
    "write": "write_flag",
    "transmit": "transmit_flag",
    "update": "update_flag",
    "read_on_init": "read_on_init_flag",
}


def _preferred_medium(media: set[str]) -> str:
    """The medium a new line for a device supporting ``media`` gets: TP when the device supports
    it, else the first of them in the order lines offer media."""
    if MEDIUM_TP in media:
        return MEDIUM_TP
    return next((medium for medium in MEDIUM_NAMES if medium in media), min(media))


def _parameter_instance_refs(
    parameters: list[tuple[str, str]] | None,
) -> list[ParameterInstanceRef]:
    """Wrap ``(ref_id, value)`` overrides as parameter instance refs for a fresh ``Device``.

    A device built with these resolves its dynamic UI against the given values, so the
    activated (param-driven) com-object set matches the configuration rather than the raw
    application defaults. Empty when there are no overrides (the default set is kept)."""
    if not parameters:
        return []
    return [
        ParameterInstanceRef(ref_id=ref_id, value=value) for ref_id, value in parameters
    ]


def _instance_refs(
    row: Any, app_program_id: str
) -> tuple[list[ParameterInstanceRef], list[Any], list[ComObjectInstanceRef]]:
    """The parameter, module and com-object instance refs a device of ``row`` is built with."""
    from xknxeditor.namespaces.intermediate import ParameterInstanceRef as _PIR
    from xknxeditor.namespaces.intermediate.module_instance_t import (
        ModuleInstance as _MI,
    )

    pirs = [_PIR(ref_id=p.ref_id, value=p.value) for p in row.parameters]
    mis = [_MI(id=mi.instance_id, ref_id=mi.ref_id) for mi in row.module_instances]
    # Every persisted ComObject row is an instantiated object (that is what pins the device's
    # object set against the parser's channel over-activation). Seed one instance ref per row
    # — with its flag overrides where present, else a bare ref — so objects added by a
    # function/mode re-instantiation (default, i.e. all-None, flags) are also counted as
    # instantiated and thus shown/encoded rather than pruned away.
    coirs = [
        _co_instance_ref_from_row(
            co_row, ref_id=_qualified_com_object_ref(co_row, app_program_id)
        )
        or ComObjectInstanceRef(
            ref_id=_qualified_com_object_ref(co_row, app_program_id)
        )
        for co_row in row.com_objects
    ]
    return pirs, mis, coirs


def _module_instance_changes(
    device: Device, app_program_id: str, saved_ids: Iterable[str] | None = None
) -> tuple[list[tuple[str, str]], list[str]]:
    """The device's module instances its saved list lacks (created by a parameter change), and the
    saved ones it no longer has (ended by one), as saved. Saved ids may be relative to the
    application (as an import keeps them), so both are compared qualified. ``saved_ids``: the
    ids the project has saved now (default: those the device was built with)."""

    def qualified(element_id: str) -> str:
        if element_id.startswith(f"{app_program_id}_"):
            return element_id
        return f"{app_program_id}_{element_id}"

    current = device.get_module_instances()
    if saved_ids is None:
        saved_ids = [mi.id for mi in device.module_instances if mi.id]
    saved = {qualified(saved_id): saved_id for saved_id in saved_ids}
    active = {qualified(instance_id) for instance_id, _ in current}
    new = [(i, r) for i, r in current if qualified(i) not in saved]
    ended = [saved_id for key, saved_id in saved.items() if key not in active]
    return new, ended


def _without_objects_of(
    device: Device,
    target: set[str] | None,
    ended_instances: Collection[str],
    app_program_id: str,
    current: set[str] | None = None,
) -> set[str] | None:
    """The com-object set ``target`` (``None``: the device's objects stay as they are) without
    the objects of the module instances a change ended, and of their submodule instances: no
    object of an instance the device no longer has may stay. ``None`` when that leaves the
    device's objects as they are. ``current``: the objects the project has now (default: those
    the device was built with)."""
    if not ended_instances:
        return target
    if current is None:
        current = {co.id for co in device.com_objects}
    prefixes = tuple(
        f"{i if i.startswith(f'{app_program_id}_') else f'{app_program_id}_{i}'}_"
        for i in ended_instances
    )
    kept = {
        ref
        for ref in (current if target is None else target)
        if not ref.startswith(prefixes)
    }
    return None if kept == current else kept


@dataclass(frozen=True)
class RemovedLink:
    """A group address link a parameter change removed with its group object, as shown."""

    group_object: str  # as the history names it, e.g. "1.1.5 #1 Step"
    group_address: str  # e.g. "0/0/1 Light"


class RemovesLinks(ValueError):
    """A parameter change was refused, as it would remove ``links`` (see
    :meth:`ProjectService.refuse_removed_links`)."""

    def __init__(self, links: list[RemovedLink]) -> None:
        super().__init__(
            ", ".join(f"{link.group_object}: {link.group_address}" for link in links)
        )
        self.links = links


@dataclass(frozen=True)
class ChannelEdit[PrimaryResult]:
    """What "Apply Changes to All Channels" did, besides the edit of the parameter itself."""

    result: PrimaryResult
    applied: list[str]  # the same parameter in the other channels that took the value
    skipped: list[str]  # names of the channels that have no such parameter to edit now
    rejected: list[tuple[str, str, str]]  # (parameter, name of its channel, message)

    @property
    def left_out(self) -> list[str]:
        """The names of the channels that keep their value."""
        return [*self.skipped, *(name for _, name, _ in self.rejected)]


@dataclass(frozen=True)
class _ComObjectOverrides:
    """A device's stored com-object row: its id and per-instance overrides."""

    ref: str
    db_id: int
    text: str | None
    function_text: str | None
    description: str | None
    datapoint_type: str | None
    priority: str | None


@dataclass(frozen=True)
class _DeviceInputs:
    """What a device is evaluated from besides its application, read from the project."""

    node_id: int
    name: str
    product_name: str
    description: str
    individual_address: str
    parameter_instance_refs: list[ParameterInstanceRef]
    module_instances: list[Any]
    com_object_instance_refs: list[ComObjectInstanceRef]
    download_plugin_required: bool
    configuration_app: str | None
    com_objects: tuple[_ComObjectOverrides, ...]
    # Raw plug-in blobs attached to the device row (e.g. the Siemens N141/03 DCA
    # ``BLOB_PARA``). Carried through so :func:`_compute_device` can hand the live
    # SQLAlchemy-mapped rows to the ``Device`` without re-querying; copies of them
    # (``BinaryDataEntry``) for an evaluation on another thread.
    binary_data: tuple[Any, ...] = ()
    # Gives the product's factory image (see Device.factory_image).
    factory_image: Callable[[], FactoryData | None] | None = None
    # Gives the product's second application program (see Device.second_application).
    second_application: Callable[[], Application | None] | None = None
    plugin_baggage: Callable[[str], bytes | None] | None = None
    order_number: str = ""
    # Gives the project's codepage (see Device.project_code_page).
    project_code_page: Callable[[], str | None] | None = None


def _compute_device(
    inputs: _DeviceInputs, app: Application, *, release: bool = True
) -> Device:
    """The device evaluated from ``app``; reads nothing from the project, so it runs on any
    thread. ``release``: drop its evaluator, else the caller does that once it has read what it
    needs."""
    device = Device(
        node_id=inputs.node_id,
        name=inputs.name,
        product_name=inputs.product_name,
        app=app,
        individual_address=inputs.individual_address,
        description=inputs.description,
        parameter_instance_refs=inputs.parameter_instance_refs,
        module_instances=inputs.module_instances,
        com_object_instance_refs=inputs.com_object_instance_refs,
        binary_data=list(inputs.binary_data),
        second_application=inputs.second_application,
        plugin_baggage=inputs.plugin_baggage,
        order_number=inputs.order_number,
    )
    device.download_plugin_required = inputs.download_plugin_required
    device.factory_image = inputs.factory_image
    device.project_code_page = inputs.project_code_page
    device.configuration_app = inputs.configuration_app
    fixed = fixed_priority(device)
    for row in inputs.com_objects:
        co = device.find_com_object(row.ref)
        if co is not None:
            co.db_id = row.db_id
            # Carry the stored per-instance overrides so get_visible_com_objects prefers them
            # over the app default, and reflect them on the display object right away for the
            # panels that read device.com_objects directly.
            co.text_override = row.text
            co.function_text_override = row.function_text
            co.description = row.description or ""
            co.datapoint_type_override = row.datapoint_type
            if row.text:
                co.name = row.text
            if row.function_text:
                co.function_text = row.function_text
            if row.datapoint_type:
                co.dpt = dpt_from_token(row.datapoint_type)
            if priority := fixed or row.priority:
                co.priority = priority
    # Warm the lightweight views the panels read for every device, then drop the heavy
    # per-device DynamicUI evaluator (~15 MB each) — it is rebuilt lazily only when a device
    # is inspected or edited. This keeps memory bounded to the active device.
    device.get_visible_com_objects()
    if release:
        device.release_dynamic_ui()
    return device


@dataclass
class _Recheck:
    """A device opened from a snapshot that other code made, to be evaluated again."""

    device: Device
    inputs: _DeviceInputs
    # What the device was built from, its application source and the snapshot's data.
    content: tuple[Any, ...]
    source: str
    data: str
    generation: int


def _co_instance_ref_from_row(
    row: Any, ref_id: str | None = None
) -> ComObjectInstanceRef | None:
    def _e(v: bool | None) -> Enable | None:
        return None if v is None else (Enable.ENABLED if v else Enable.DISABLED)

    from xknxeditor.namespaces.intermediate import ComObjectPriority

    priority = getattr(row, "priority", None)
    datapoint_type = getattr(row, "datapoint_type_override", None)
    if (
        priority is None
        and datapoint_type is None
        and all(
            getattr(row, col) is None
            for col in (
                "communication_flag",
                "read_flag",
                "write_flag",
                "transmit_flag",
                "update_flag",
                "read_on_init_flag",
            )
        )
    ):
        return None
    return ComObjectInstanceRef(
        ref_id=ref_id if ref_id is not None else row.ref_id,
        priority=ComObjectPriority(priority) if priority is not None else None,
        datapoint_type=[datapoint_type] if datapoint_type else [],
        communication_flag=_e(row.communication_flag),
        read_flag=_e(row.read_flag),
        write_flag=_e(row.write_flag),
        transmit_flag=_e(row.transmit_flag),
        update_flag=_e(row.update_flag),
        read_on_init_flag=_e(row.read_on_init_flag),
    )


def _same_file(a: Path, b: Path) -> bool:
    """Whether ``a`` and ``b`` name the same file (also in another spelling or case)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return a.resolve(strict=False) == b.resolve(strict=False)


def _keep_source(source: Path, dest: Path) -> None:
    """Refuse to import ``source`` into a project that would take its place."""
    if _same_file(source, dest):
        raise ProjectStorageError(
            "The new project would replace the file it is imported from. Choose another name."
        )


def _keep_file(path: Path, kept: Path) -> None:
    """Give the file ``path`` the second name ``kept``, so it stays when another file takes its
    place; a copy where the drive has no such names."""
    if not path.is_symlink():
        try:
            os.link(path, kept)
            return
        except OSError:
            pass
    shutil.copy2(path, kept, follow_symlinks=False)


def rejection_text(exc: ValueError) -> str:
    message = str(exc)
    return S.VALIDATION_FAILED if message == VALIDATION_FAILED else message


def _with_save_as(text: str, path: Path | str) -> str:
    """``text`` with the project file ``path`` and the menu command that saves the project
    somewhere else."""
    return text.format(path=path, save_as=f'"{APP_S.MENU_FILE} > {APP_S.MENU_SAVE_AS}"')


def _write_error_text(problem: WriteProblem, path: Path | str) -> str:
    """Why a change was not written to the project file ``path``, and what helps."""
    text = {
        WriteProblem.MOVED: S.WRITE_ERROR_MOVED,
        WriteProblem.READ_ONLY: S.WRITE_ERROR_READ_ONLY,
        WriteProblem.FULL: S.WRITE_ERROR_FULL,
        WriteProblem.IN_USE: S.WRITE_ERROR_IN_USE,
        WriteProblem.FAILED: S.WRITE_ERROR_FAILED,
        WriteProblem.CHANGED: S.WRITE_ERROR_CHANGED,
        WriteProblem.KEY_NOT_STORED: S.WRITE_ERROR_KEY_NOT_STORED,
    }[problem]
    return _with_save_as(text, path)


# Events on one device that still need a full rebuild: they add it, change its address or its
# application.
_STRUCTURAL_EVENTS = frozenset(
    ("AddDevice", "ChangeDeviceApplication", "MoveDevice", "UpdateDeviceApplication")
)


# Events that leave every device as it was built, as the edits that make them do: links, group
# addresses and the names of areas, lines and segments are read from the project on every revision,
# and a device's name or description is set on the device (see ProjectService._devices_kept).
_DEVICES_KEPT_EVENTS = frozenset(
    (
        "LinkComObject",
        "UnlinkComObject",
        "SetComObjectSending",
        "CreateGroupAddress",
        "RenameGroupAddress",
        "RemoveGroupAddress",
        "SetGroupAddressDatapointType",
        "CreateGroupRange",
        "RenameGroupRange",
        "RemoveGroupRange",
        "RenameArea",
        "RenameLine",
        "RenameSegment",
        "SetDeviceName",
        "SetDeviceDescription",
    )
)


# Events that change nothing a device is built from (see _device_source_key), nor its name,
# description or address: what they set is read from the project on every revision.
_NOT_IN_DEVICES_EVENTS = _DEVICES_KEPT_EVENTS - {
    "SetDeviceName",
    "SetDeviceDescription",
} | {
    "SetBusInterfaceGroupAddresses",
    "SetSecureTunnelling",
    "SetDeviceAdditionalAddresses",
    "SetDeviceCommissioning",
    "SetDeviceIpConfig",
    "SetDeviceSpace",
    "AddTradeDevice",
    "RemoveTradeDevice",
    "SetComment",
    "SetCompletionStatus",
    "SetTopologyDescription",
    "SetGroupDescription",
    "SetGroupAddressAddress",
    "SetGroupRangeAddress",
    "MoveGroupRange",
    "SetGroupAddressSecurity",
}


def _single_events(
    event_type: str, data: dict[str, Any]
) -> Iterator[tuple[str, dict[str, Any]]]:
    """The event itself, or for a composite the events in it, in the order they were made."""
    if event_type != "Composite":
        yield event_type, data
        return
    for sub in data.get("events", []):
        yield from _single_events(str(sub.get("type", "")), sub.get("data", {}))


def _changes_application(event_type: str, data: dict[str, Any]) -> bool:
    """Whether an event gives a device another application program."""
    return any(
        kind == "ChangeDeviceApplication"
        for kind, _event in _single_events(event_type, data)
    )


def _parameter_devices(event_type: str, data: dict[str, Any]) -> set[int]:
    """The ids of the devices whose parameter values (or the module instances they make) an
    undone/redone event sets: also those whose application it updates or changes."""
    if event_type in (
        "SetParameter",
        "SyncDeviceModuleInstances",
        "UpdateDeviceApplication",
        "ChangeDeviceApplication",
    ):
        try:
            return {int(data["device_id"])}
        except (KeyError, TypeError, ValueError):
            return set()
    devices: set[int] = set()
    for sub in data.get("events", []):
        devices |= _parameter_devices(str(sub.get("type", "")), sub.get("data", {}))
    return devices


def _changed_devices(event_type: str, data: dict[str, Any]) -> set[int] | None:
    """The ids of the devices to build again after an undone/redone event, when its events name
    all of them; None when they do not (a line's new address is that of all its devices) or a
    device needs the full rebuild."""
    devices: set[int] = set()
    for kind, event in _single_events(event_type, data):
        if kind in _NOT_IN_DEVICES_EVENTS:
            continue
        if kind in _STRUCTURAL_EVENTS:
            return None
        try:
            devices.add(int(event["device_id"]))
        except (KeyError, TypeError, ValueError):
            return None
    return devices


def _quoted(data: dict[str, Any], key: str) -> str:
    return repr(data.get(key, ""))


# The history entries that name what they changed. The event holds the target (and the second
# element of a link) as recorded with the edit; an event stored before, or one with nothing to
# name, keeps the text without it.


def _named(
    plain: str, named: str, *, second: bool = False
) -> Callable[[dict[str, Any]], str]:
    """The label of an event naming its target with the text ``named`` (both are names of
    strings, looked up when shown, so in the current language); ``second``: it names the second
    element too."""

    def label(data: dict[str, Any]) -> str:
        target, detail = data.get("target"), data.get("detail")
        if not target or (second and not detail):
            return str(getattr(S, plain))
        return str(getattr(S, named)).format(target=target, address=detail or "")

    return label


def _renamed(
    plain: str, named: str, key: str = "name"
) -> Callable[[dict[str, Any]], str]:
    """The label of a rename: with the element it renamed when the event names it (``plain`` and
    ``named`` are names of strings, looked up when shown); the new name ``key`` is quoted."""

    def label(data: dict[str, Any]) -> str:
        target = data.get("target")
        name = _quoted(data, key)
        if not target:
            return str(getattr(S, plain)).format(name=name)
        return str(getattr(S, named)).format(target=target, name=name)

    return label


def object_history_target(device: Device, co: ComObject) -> str:
    """A group object as the history names it: the device's individual address (its name
    without one), the object's number and name ("1.1.5 #1 Step")."""
    return " ".join(
        part
        for part in (
            device.individual_address or device.display_name,
            f"#{co.number}",
            co.name,
        )
        if part
    )


def _parameter_as_shown(
    device: Device, ref_id: str, value: str, ui: "list[UiNode]"
) -> tuple[str, str]:
    """A parameter and its value as the history names them, from the parameter view ``ui``:
    "1.1.5 Dimmer: Channel 1 > Function" and the text of the option. A parameter without a text
    there has its name in the application."""
    param, pages = find_parameter(ui, ref_id) or (None, ())
    name = param.label if param is not None else ""
    if not name.strip() and (dyn := device.dynamic_ui) is not None:
        name = dyn.indexer.parameter_name(dyn.local_ref_id(ref_id)) or ref_id
    text = f"{device_label(device)}: {' > '.join((*pages, name))}"
    shown = value if param is None else value_display(param, value)
    # On one line: a label can have line breaks.
    return " ".join(text.split()), shown


def _dpt_text(token: str) -> str:
    """A datapoint type as the history shows it: ``5.001``, a main type alone as ``5``."""
    code = dpt_from_token(token).code
    return code.removesuffix(".000") if code else token


def _flag_label(data: dict[str, Any]) -> str:
    target, flag = data.get("target"), str(data.get("flag", "")).removesuffix("_flag")
    if not target or flag not in {attr for attr, _letter, _name in FLAG_LABELS}:
        return S.HISTORY_EV_SET_FLAG
    value = data.get("value")
    text = (
        S.HISTORY_EV_FLAG_RESET_OF
        if value is None
        else S.HISTORY_EV_FLAG_ON_OF
        if value
        else S.HISTORY_EV_FLAG_OFF_OF
    )
    return text.format(flag=flag_letter(flag), target=target)


def _dpt_label(data: dict[str, Any]) -> str:
    target, token = data.get("target"), data.get("datapoint_type")
    if not target:
        return S.HISTORY_EV_SET_DPT
    if not token:
        return S.HISTORY_EV_RESET_DPT_OF.format(target=target)
    return S.HISTORY_EV_SET_DPT_OF.format(target=target, value=_dpt_text(str(token)))


def _priority_label(data: dict[str, Any]) -> str:
    target, priority = data.get("target"), data.get("priority")
    if not target:
        return S.HISTORY_EV_SET_PRIORITY
    if not priority:
        return S.HISTORY_EV_RESET_PRIORITY_OF.format(target=target)
    return S.HISTORY_EV_SET_PRIORITY_OF.format(
        target=target, value=priority_text(str(priority))
    )


def _move_device_label(data: dict[str, Any]) -> str:
    if data.get("segment_id") is None:
        return _named("HISTORY_EV_UNLINK_DEVICE", "HISTORY_EV_UNLINK_DEVICE_OF")(data)
    if data.get("address") is None:
        return _named("HISTORY_EV_PARK_DEVICE", "HISTORY_EV_PARK_DEVICE_OF")(data)
    return _named("HISTORY_EV_MOVE_DEVICE", "HISTORY_EV_MOVE_DEVICE_OF", second=True)(
        data
    )


# Labels of the events without their own text; each takes the event data.
_HISTORY_LABELS: dict[str, Callable[[dict[str, Any]], str]] = {
    "AddDevice": lambda d: S.HISTORY_EV_ADD_DEVICE.format(name=_quoted(d, "name")),
    "UpsertDeviceBinaryData": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "name")
    ),
    "RemoveDeviceBinaryData": lambda d: S.HISTORY_EV_REMOVE_PLUGIN_DATA.format(
        name=_quoted(d, "name")
    ),
    "SetDeviceAddinData": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "app_id")
    ),
    "SetProjectUserFile": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "filename")
    ),
    "SetParameter": lambda d: S.HISTORY_EV_SET_PARAMETER.format(
        ref=d.get("target") or d.get("ref_id", ""),
        value=_quoted(d, "detail" if d.get("detail") else "value"),
    ),
    "CreateArea": lambda d: S.HISTORY_EV_CREATE_AREA.format(address=d.get("address")),
    "CreateLine": lambda d: S.HISTORY_EV_CREATE_LINE.format(address=d.get("address")),
    "CreateSegment": lambda d: S.HISTORY_EV_ADD_SEGMENT,
    "ImportGroupAddresses": lambda d: str(d.get("label") or S.HISTORY_EV_IMPORT_GAS),
    "LinkComObject": _named("HISTORY_EV_LINK", "HISTORY_EV_LINK_OF", second=True),
    "UnlinkComObject": _named("HISTORY_EV_UNLINK", "HISTORY_EV_UNLINK_OF", second=True),
    "RenameArea": _renamed("HISTORY_EV_RENAME_AREA", "HISTORY_EV_RENAME_AREA_OF"),
    "SetProjectName": lambda d: S.HISTORY_EV_RENAME_PROJECT.format(
        name=_quoted(d, "name")
    ),
    "SetProjectCodePage": lambda d: S.HISTORY_EV_SET_CODE_PAGE.format(
        code_page=code_page_text(d.get("code_page"))
    ),
    "RenameLine": _renamed("HISTORY_EV_RENAME_LINE", "HISTORY_EV_RENAME_LINE_OF"),
    "SetDeviceName": _renamed(
        "HISTORY_EV_RENAME_DEVICE", "HISTORY_EV_RENAME_DEVICE_OF"
    ),
    "MoveDevice": _move_device_label,
    "SetDeviceAdditionalAddresses": lambda d: str(
        d.get("label") or S.HISTORY_ADDITIONAL_ADDRESSES
    ),
    "SetBusInterfaceGroupAddresses": lambda d: S.HISTORY_EV_TUNNEL_GAS_OF.format(
        target=d.get("target", "")
    ),
    "SetSecureTunnelling": lambda d: S.HISTORY_EV_SECURE_TUNNELLING_OFF_OF.format(
        target=d.get("target", "")
    ),
    "SetComObjectFlag": _flag_label,
    "SetComObjectDatapointType": _dpt_label,
    "SetComObjectPriority": _priority_label,
    "SetComObjectDescription": _named(
        "HISTORY_EV_SET_DESCRIPTION", "HISTORY_EV_SET_DESCRIPTION_OF"
    ),
    "SetComObjectSending": _named(
        "HISTORY_EV_SET_SENDING", "HISTORY_EV_SET_SENDING_OF", second=True
    ),
    "SetGroupAddressDatapointType": _dpt_label,
    "AddInstallation": lambda d: S.HISTORY_EV_ADD_INSTALLATION,
    "RemoveDevice": _named("HISTORY_EV_REMOVE_DEVICE", "HISTORY_EV_REMOVE_DEVICE_OF"),
    "RemoveArea": _named("HISTORY_EV_REMOVE_AREA", "HISTORY_EV_REMOVE_AREA_OF"),
    "RemoveLine": _named("HISTORY_EV_REMOVE_LINE", "HISTORY_EV_REMOVE_LINE_OF"),
    "RemoveSegment": _named(
        "HISTORY_EV_REMOVE_SEGMENT", "HISTORY_EV_REMOVE_SEGMENT_OF"
    ),
    "RemoveGroupAddress": _named("HISTORY_EV_REMOVE_GA", "HISTORY_EV_REMOVE_GA_OF"),
    "RemoveFunction": _named(
        "HISTORY_EV_REMOVE_FUNCTION", "HISTORY_EV_REMOVE_FUNCTION_OF"
    ),
    "MoveFunction": lambda d: S.HISTORY_EV_MOVE_FUNCTION,
    # Only inside a paste, the step the history names after the paste.
    "SetFields": lambda d: S.HISTORY_EV_CHANGE,
    "RemoveFunctionGroupAddress": _named(
        "HISTORY_EV_REMOVE_FUNCTION_GA", "HISTORY_EV_REMOVE_FUNCTION_GA_OF", second=True
    ),
    "RemoveSpace": _named("HISTORY_EV_REMOVE_SPACE", "HISTORY_EV_REMOVE_SPACE_OF"),
    "RemoveGroupRange": _named(
        "HISTORY_EV_REMOVE_GROUP_RANGE", "HISTORY_EV_REMOVE_GROUP_RANGE_OF"
    ),
    "UpdateDeviceApplication": lambda d: S.HISTORY_EV_UPDATE_APP,
    "ChangeDeviceApplication": lambda d: S.HISTORY_EV_CHANGE_APP,
    "SetDeviceIpConfig": lambda d: str(d.get("label") or ""),
    "SyncDeviceComObjects": lambda d: S.HISTORY_EV_SYNC_COM_OBJECTS,
    "RebindDeviceComObjects": lambda d: S.HISTORY_EV_SYNC_COM_OBJECTS,
    "SyncDeviceModuleInstances": lambda d: S.HISTORY_EV_SYNC_MODULES,
    "SetGroupAddressSecurity": lambda d: S.HISTORY_EV_SET_GA_SECURITY,
    "SetGroupRangeSecurity": lambda d: S.HISTORY_EV_SET_GROUP_SECURITY,
    "SetGroupAddressCentral": lambda d: (
        S.HISTORY_EV_SET_GA_CENTRAL
        if d.get("central")
        else S.HISTORY_EV_UNSET_GA_CENTRAL
    ),
    "SetGroupAddressWrittenByAnotherProgram": lambda d: (
        S.HISTORY_EV_SET_GA_WRITTEN_ELSEWHERE
        if d.get("written")
        else S.HISTORY_EV_UNSET_GA_WRITTEN_ELSEWHERE
    ),
    "SetGroupRangeWrittenByAnotherProgram": lambda d: (
        S.HISTORY_EV_SET_GROUP_WRITTEN_ELSEWHERE
        if d.get("written")
        else S.HISTORY_EV_UNSET_GROUP_WRITTEN_ELSEWHERE
    ),
    "SetDeviceSecureCommissioning": lambda d: S.HISTORY_EV_SET_SECURE_COMMISSIONING,
    "RenameGroupAddress": _renamed("HISTORY_EV_RENAME_GA", "HISTORY_EV_RENAME_GA_OF"),
    "SetGroupAddressAddress": lambda d: S.HISTORY_EV_SET_GA_ADDRESS,
    "SetDeviceCertificates": lambda d: S.HISTORY_EV_SET_CERTIFICATES,
    "SetDeviceDescription": lambda d: S.HISTORY_EV_SET_DEVICE_DESCRIPTION,
    "SetTopologyDescription": lambda d: (
        S.HISTORY_EV_SET_AREA_DESCRIPTION
        if d.get("kind") == "area"
        else S.HISTORY_EV_SET_LINE_DESCRIPTION
    ),
    "SetTopologyAddress": lambda d: (
        S.HISTORY_EV_SET_AREA_ADDRESS
        if d.get("kind") == "area"
        else S.HISTORY_EV_SET_LINE_ADDRESS
    ),
    "SetGroupDescription": lambda d: (
        S.HISTORY_EV_SET_GA_DESCRIPTION
        if d.get("kind") == "group_address"
        else S.HISTORY_EV_SET_GROUP_RANGE_DESCRIPTION
    ),
    "SetGroupRangeAddress": lambda d: S.HISTORY_EV_SET_GROUP_RANGE_ADDRESS,
    "MoveGroupRange": lambda d: S.HISTORY_EV_MOVE_GROUP_RANGE,
    "SetComment": lambda d: (
        S.HISTORY_EV_SET_INSTALLATION_HINTS
        if d.get("field") == "installation_hints"
        else S.HISTORY_EV_SET_COMMENT
    ),
    "SetCompletionStatus": lambda d: S.HISTORY_EV_SET_STATUS.format(
        status=status_label(str(d.get("status", "")))
    ),
    "SetSpaceUsage": lambda d: S.HISTORY_EV_SET_SPACE_USE,
    "SetSpaceDefaultLine": lambda d: S.HISTORY_EV_SET_CURRENT_LINE,
    "SetInstallationAttribute": lambda d: S.HISTORY_EV_SET_IP_ROUTING,
    "SetSegmentBusAccess": lambda d: S.HISTORY_EV_SET_BUS_CONNECTION,
    "CreateTrade": lambda d: S.HISTORY_EV_CREATE_TRADE.format(name=_quoted(d, "name")),
    "SetTradeField": lambda d: (
        _renamed("HISTORY_EV_RENAME_TRADE", "HISTORY_EV_RENAME_TRADE_OF", "value")(d)
        if d.get("field") == "name"
        else S.HISTORY_EV_SET_TRADE_NUMBER
        if d.get("field") == "number"
        else S.HISTORY_EV_SET_TRADE_DESCRIPTION
    ),
    "MoveTrade": lambda d: S.HISTORY_EV_MOVE_TRADE,
    "MoveLine": lambda d: S.HISTORY_EV_MOVE_LINE,
    "MoveSegment": lambda d: S.HISTORY_EV_MOVE_SEGMENT,
    "RemoveTrade": _named("HISTORY_EV_REMOVE_TRADE", "HISTORY_EV_REMOVE_TRADE_OF"),
    "AddTradeDevice": lambda d: S.HISTORY_EV_ADD_TRADE_DEVICE,
    "RemoveTradeDevice": _named(
        "HISTORY_EV_REMOVE_TRADE_DEVICE",
        "HISTORY_EV_REMOVE_TRADE_DEVICE_OF",
        second=True,
    ),
    "SetSegmentDomainAddress": lambda d: S.HISTORY_EV_SET_DOMAIN_ADDRESS,
    "RenameSegment": _renamed(
        "HISTORY_EV_RENAME_SEGMENT", "HISTORY_EV_RENAME_SEGMENT_OF"
    ),
    "SetSegmentMedium": lambda d: S.HISTORY_EV_SET_MEDIUM.format(
        medium=medium_name(str(d.get("medium_type", "")))
    ),
    "SetFunctionDescription": lambda d: S.HISTORY_EV_SET_FUNCTION_DESCRIPTION,
    "CreateFunction": lambda d: S.HISTORY_EV_CREATE_FUNCTION.format(
        name=_quoted(d, "name")
    ),
    "CreateFunctionWithGroupAddresses": lambda d: S.HISTORY_EV_CREATE_FUNCTION.format(
        name=_quoted(d, "name")
    ),
    "RenameFunction": _renamed(
        "HISTORY_EV_RENAME_FUNCTION", "HISTORY_EV_RENAME_FUNCTION_OF"
    ),
    "SetFunctionType": lambda d: S.HISTORY_EV_SET_FUNCTION_TYPE,
    "AddFunctionGroupAddress": lambda d: S.HISTORY_EV_ADD_FUNCTION_GA,
    "CreateSpace": lambda d: S.HISTORY_EV_CREATE_SPACE.format(name=_quoted(d, "name")),
    "RenameSpace": _renamed("HISTORY_EV_RENAME_SPACE", "HISTORY_EV_RENAME_SPACE_OF"),
    "SetSpaceNumber": lambda d: S.HISTORY_EV_SET_SPACE_NUMBER,
    "SetSpaceDescription": lambda d: S.HISTORY_EV_SET_SPACE_DESCRIPTION,
    "SetSpaceType": lambda d: S.HISTORY_EV_SET_SPACE_TYPE,
    "MoveSpace": lambda d: S.HISTORY_EV_MOVE_SPACE,
    "SetDeviceSpace": lambda d: S.HISTORY_EV_SET_DEVICE_SPACE,
    "SetDeviceCommissioning": lambda d: S.HISTORY_EV_SET_COMMISSIONING,
    "CreateGroupRange": lambda d: S.HISTORY_EV_CREATE_GROUP_RANGE.format(
        name=_quoted(d, "name")
    ),
    "RenameGroupRange": _renamed(
        "HISTORY_EV_RENAME_GROUP_RANGE", "HISTORY_EV_RENAME_GROUP_RANGE_OF"
    ),
}


def _history_label(
    event_type: str,
    data: dict[str, Any],
    style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
) -> str:
    """The text of a step in the history, a new group address in the notation ``style``."""
    if event_type == "Composite":
        # A step named as one event, worded when shown (see CompositeEvent.label_as).
        label_as = cast("dict[str, Any] | None", data.get("label_as"))
        if label_as and label_as.get("type"):
            return _history_label(
                str(label_as["type"]), dict(label_as.get("data") or {}), style
            )
        if data.get("label"):
            return str(data["label"])
        # A composite is a parameter change plus the com-object re-instantiation it triggered; label
        # it by its first sub-event (the SetParameter) so the history reads naturally.
        for sub in data.get("events", []):
            if sub.get("data"):
                return _history_label(str(sub.get("type", "")), sub["data"], style)
        return S.HISTORY_EV_CHANGE
    if event_type == "CreateGroupAddress":
        return S.HISTORY_EV_CREATE_GA.format(
            address=format_ga(int(data.get("address", 0)), style)
        )
    label = _HISTORY_LABELS.get(event_type)
    if label is not None:
        return label(data)
    if event_type.startswith("Remove"):
        return S.HISTORY_EV_REMOVE
    return event_type


@dataclass(frozen=True)
class ElementDetails:
    """What the details of a selected area, line, segment, group range, group address or
    building function show. ``title_kind`` names it in the tab ("area", "line", "segment",
    "main_group", "middle_group", "group_range", "group_address", "function"); a line's address
    shows after its area's (``prefix`` "1."), a middle group's after its main group's ("1/").
    ``status`` is the element's "Status" for the kinds that have one, else None; a segment and a
    function have no address (``has_address``). A line and a segment have a ``medium``, an RF or
    PL one its ``domain_address`` as shown ("" for none). A group address and a main or middle
    group have their own ``security`` ("Auto", "On" or "Off"), with the group above them that
    forces one (``forced_by``); a group address is ``central`` or not."""

    kind: str
    element_id: int
    title_kind: str
    name: str
    description: str
    prefix: str
    address: str
    editable: bool = True
    status: str | None = None
    has_address: bool = True
    medium: str | None = None
    # The media its "Medium" offers but the rules refuse for it, with the reason (a segment on a
    # line that is not IP cannot be IoT).
    refused_media: dict[str, str] = field(default_factory=dict[str, str])
    domain_address: str = ""
    security: str | None = None
    forced_by: "ForcedSecurity | None" = None
    central: bool | None = None
    # A group address's or a main or middle group's own "Written by Another Program" mark (None
    # for other elements), and the group above it that marks it so (None for none).
    written_by_another_program: bool | None = None
    written_by_another_program_from: "WrittenByAnotherProgramFrom | None" = None
    # A group address's data point type ("DPST-16-1", "" for none); None for other elements.
    datapoint_type: str | None = None
    # A trade's number (a free text); None for other elements.
    number: str | None = None
    # The backbone's IP routing: network latency (ms), multicast address, its security ("Auto",
    # "On" or "Off"), and its bus connection: the ``Parameter`` of its ``<BusAccess>`` ("" for
    # "Automatic") and as shown.
    latency: int | None = None
    multicast_address: str = ""
    backbone_security: str | None = None
    bus_access: str = ""
    bus_connection: str = ""


def format_bus_access(bus_access: dict[str, str] | None) -> str:
    """A bus connection kept with a segment, as shown: its name and where it connects to
    ("IP Tunneling (192.168.16.103:3671 Tcp)"); "" for none."""
    from editor_gui.plugins.connection.configured import parse_fields, parse_parameter

    if not bus_access:
        return ""
    parameter = bus_access.get("Parameter", "")
    fields = parse_fields(parameter)
    name = fields.get("name") or bus_access.get("Name", "") or fields.get("type", "")
    tunnel = parse_parameter(parameter)
    if tunnel is None:
        return name
    protocol = "" if tunnel.protocol == "Auto" else tunnel.protocol
    return f"{name} ({tunnel.host}:{tunnel.port} {protocol})".replace(" )", ")")


def interface_bus_access(name: str, host: str, port: int) -> str:
    """The ``Parameter`` of the ``<BusAccess>`` of a KNXnet/IP interface tunnelled to over UDP."""
    from editor_gui.plugins.connection.configured import ConfiguredConnection

    return ConfiguredConnection(name, host, port, "Udp").to_parameter()


def _addresses_in(node: "GroupRangeInfo") -> "list[CoreGroupAddressInfo]":
    """The group addresses of a group and of every group below it."""
    found = list(node.group_addresses)
    for child in node.children:
        found.extend(_addresses_in(child))
    return found


def _find_range(
    nodes: "list[GroupRangeInfo]", range_id: int, depth: int
) -> "tuple[GroupRangeInfo, int] | None":
    for node in nodes:
        if node.id == range_id:
            return node, depth
        found = _find_range(node.children, range_id, depth + 1)
        if found is not None:
            return found
    return None


@dataclass
class DeviceConfigClipboard:
    """A copied device configuration for pasting onto another device of the same application.

    ``params`` are (ref_id, value) parameter overrides. ``links`` are
    (com_object_number, com_object_size, group_address_id, is_sending) tuples, re-attached to a
    target's com-objects matched by number (guarded by object size). Their group addresses are
    ids of the project copied from: they are only linked in its ``session``
    (:attr:`ProjectService.download_generation`). ``objects`` are the flags of the group
    objects, matched like the links: their texts, priority and datapoint type are the target's
    own. Of a Carel gateway ``params`` are all of the configuration, and ``carel_types`` the
    datapoint types of its objects, which belong to its datapoints."""

    app_id: str
    source_label: str
    params: list[tuple[str, str]]
    links: list[tuple[int, str, int, bool]]
    session: int
    addin_data: tuple[tuple[str, str, bytes, str], ...] = ()
    objects: tuple[ObjectSettings, ...] = ()
    plugin_data: PluginData = field(default_factory=PluginData)
    carel_types: tuple[ObjectSettings, ...] = ()


@dataclass(frozen=True)
class DeviceProduct:
    """Display fields of a device's product, stored on the device like an imported one has them."""

    product_name: str = ""
    hardware_name: str = ""
    order_number: str = ""
    manufacturer_name: str = ""

    @classmethod
    def of(
        cls, product: "ProductSummary", product_name: str | None = None
    ) -> "DeviceProduct":
        """The fields of catalog product ``product``; ``product_name`` in place of its own name
        (its name in the product language)."""
        return cls(
            product_name=product_name or product.name or "",
            hardware_name=product.hardware_name or "",
            order_number=product.order_number or "",
            manufacturer_name=product.manufacturer_name or "",
        )


@dataclass(frozen=True)
class AddedDevices:
    """What :meth:`ProjectService.add_same_devices` added, and what kept it from adding more."""

    node_ids: list[int]
    # The line has no free individual address left.
    line_full: bool = False
    # Why the next device was refused, as the user is told; "" when none was.
    refused: str = ""


type _StepKey = tuple[int, str, str]


class _History(NamedTuple):
    """The effective steps of the history, by their key (see ``ProjectService._read_history``)."""

    # The edits, each with what it changes without marking the devices as to be downloaded.
    edits: dict[_StepKey, tuple[UnlistedEdit, ...]]
    # The downloads of a whole application, each with its devices.
    downloads: dict[_StepKey, frozenset[int]]


def _uses_project_code_page(device: Device) -> bool:
    """Whether the device's application has texts it encodes with the project's codepage."""
    from xknxeditor.namespaces.intermediate.application_program_static_t_options_text_parameter_encoding_selector import (
        TextEncodingSelector,
    )
    from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
        ParameterTypeTypeText,
    )

    if device.app is None:
        return False
    options = device.app.program.static.options
    if (
        options is None
        or options.text_parameter_encoding_selector
        is not TextEncodingSelector.USE_PROJECT_CODE_PAGE
    ):
        return False
    idx = device.app.tree_builder().idx
    return any(
        isinstance(idx.type_of(ref), ParameterTypeTypeText)
        for ref in idx.parameter_refs
    )


class ProjectService(
    CarelMixin,
    DaliMixin,
    MdtMixin,
    SmartTouchMixin,
    PluginConfigMixin,
    ProductDataMixin,
    AppChangeMixin,
    CarryOverMixin,
    PluginCopyMixin,
    DownloadsMixin,
    SecurityMixin,
    ProjectInfoMixin,
    GroupLinksMixin,
    FunctionsMixin,
    TopologyMixin,
    NavigationMixin,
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
        self._download_generation = 0
        # The session Save As is going on with: it closes and opens the project meanwhile, which
        # the window sees while Save As runs on a worker.
        self._saved_session: int | None = None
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
        # Where the running edit collects the links it removes (see collect_removed_links).
        self._removed_links_seen: list[RemovedLink] | None = None
        self._refuse_removed_links = False
        # Whether the user was told that the changes of the open project stay in the local copy.
        self._told_unwritable = False
        # What became of the local copy of the project closed last; None without one.
        self.last_write_back: WriteBack | None = None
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
        # The last state key (see state_key) and the (generation, revision) it was taken at.
        self._state_key: tuple[tuple[int, int], str] = ((-1, -1), "")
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
        self._unavailable_products: set[str] = set()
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
        from editor_gui.device_info import serial_from_project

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

    def is_open_at(self, path: Path) -> bool:
        """Whether ``path`` is the file of the open project (or its local copy)."""
        return any(
            own is not None and _same_file(path, own)
            for own in (self._path, self._working_path)
        )

    def copy_to(self, dest: Path) -> None:
        """Write the open project as it is now to the new file ``dest``, also when its own file is
        not in its place any more (raises ``sqlite3.Error`` when that fails). Called where the
        project may be read."""
        if self._pid is None:
            raise ValueError("no project is open")
        with self._io_lock:
            self._svc.copy_to(self._pid, dest)

    @property
    def read_only_notice(self) -> str | None:
        """What to tell the user when the open project's file is write-protected (every change
        would fail), else ``None``. Checked when the project is opened."""
        if not self._read_only or self._working_path is None:
            return None
        return _with_save_as(S.PROJECT_READ_ONLY, self._named_file(self._working_path))

    def _named_file(self, working: Path) -> Path | str:
        """The open project's file ``working`` as a message names it: a local copy by the project
        file it belongs to, as the user does not know its own name."""
        home = self.mirror_home
        return working if home is None else S.LOCAL_COPY_OF.format(path=home)

    def unwritable_notice(self, path: Path) -> str | None:
        """What to tell the user when the folder of the project file ``path`` cannot be written,
        so changes stay in the local copy. ``None`` when a plain file can be written there, as on
        a drive that only SQLite cannot use."""
        probe = path.with_name(f".xknx-writeprobe-{secrets.token_hex(8)}.tmp")
        try:
            probe.write_bytes(b"x")
        except OSError:
            return _with_save_as(S.LOCAL_COPY_STAYS, path.parent)
        finally:
            with contextlib.suppress(OSError):
                probe.unlink(missing_ok=True)
        return None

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

    def location_needs_local_copy(self, path: Path) -> bool:
        """Whether ``path`` is a location SQLite can't run on (network share) and would be mirrored.

        The GUI calls this before open/import to ask the user for consent; the mirroring itself
        happens inside open/import."""
        return self._needs_mirror(path if path.suffix else path.with_suffix(".xknx"))

    def is_on_network_drive(self, path: Path) -> bool:
        """Whether ``path`` is on a network drive, as far as the system tells."""
        return self._is_network_fs(path)

    def can_open(self, path: Path) -> bool:
        """Whether opening ``path`` can succeed — the home file exists, OR a local mirror exists for
        it (a mirrored project whose home was not yet written back, e.g. after a crash)."""
        home = path if path.suffix else path.with_suffix(".xknx")
        return home.is_file() or self._mirror_path(home).exists()

    def why_not_opened(self, path: Path) -> OpenProblem:
        """Why opening ``path`` failed, looked up afterwards. For a project on a network drive it
        is the local copy that was opened, so SQLite never reads the file on the drive here."""
        home = path if path.suffix else path.with_suffix(".xknx")
        opened = self._working_for(home)
        if opened != home and opened.is_file():
            return "damaged copy" if is_damaged(opened) else "other"
        if not home.is_file():
            return "missing"
        return "damaged" if opened == home and is_damaged(home) else "other"

    # Filesystem types that cannot host a reliable live SQLite db (locking is unreliable → hangs or
    # corruption), even when a quick write probe happens to succeed.
    _NETWORK_FS = frozenset(
        {
            "smbfs",
            "cifs",
            "smb3",
            "nfs",
            "nfs4",
            "afpfs",
            "webdav",
            "fusefs.sshfs",
            "osxfuse",
            "macfuse",
            "ftp",
            # Linux reports a FUSE mount as "fuse." and the name the program gives. "fuse" and
            # "fuseblk" alone are left out, because local drives such as NTFS use them too.
            "fuse.sshfs",
            "fuse.rclone",
            "fuse.glusterfs",
            "fuse.curlftpfs",
            "fuse.s3fs",
            "fuse.gvfsd-fuse",  # shares opened in the file manager of GNOME
            "fuse.kio-fuse",  # and of KDE
        }
    )

    def _needs_mirror(self, home: Path) -> bool:
        """True when ``home`` can't host a live SQLite db → work on a local mirror.

        Two independent signals, OR-ed: (1) the location is a network filesystem (SMB/NFS/…), which
        is unreliable for SQLite even when a write probe passes — this is the important one, because
        some SMB mounts accept the probe's create+write but then HANG on real locking; (2) the write
        probe itself fails (read-only dir, or a mount that rejects writes outright)."""
        net = self._is_network_fs(home)
        probe_fail = False
        if not net:
            try:
                ensure_sqlite_writable(home)
            except ProjectStorageError:
                probe_fail = True
        result = net or probe_fail
        log = getattr(self, "_log", None)
        if log is not None:
            log.debug(
                "mirror decision",
                home=str(home),
                network_fs=net,
                probe_failed=probe_fail,
                needs_mirror=result,
            )
        return result

    @classmethod
    def _is_network_fs(cls, home: Path) -> bool:
        """Whether ``home`` lives on a network filesystem. Best-effort per OS; on any error returns
        False (falls back to the write probe)."""
        try:
            target = home if home.exists() else home.parent
            target = target.resolve(strict=False)
        except OSError:
            return False
        system = platform.system()
        try:
            if system == "Windows":
                return cls._is_network_fs_windows(target)
            if system == "Darwin":
                return cls._is_network_fs_darwin(target)
            return cls._is_network_fs_linux(target)
        except Exception:
            return False  # detection is best-effort; the write probe is the fallback

    @staticmethod
    def _is_network_fs_windows(target: Path) -> bool:
        import ctypes

        if str(target).startswith("\\\\"):  # UNC path (\\server\share)
            return True
        drive = os.path.splitdrive(str(target))[0]
        if not drive:
            return False
        DRIVE_REMOTE = 4
        return ctypes.windll.kernel32.GetDriveTypeW(f"{drive}\\") == DRIVE_REMOTE  # type: ignore[attr-defined]

    @classmethod
    def _is_network_fs_darwin(cls, target: Path) -> bool:
        # Parse `mount`: lines look like "//user@host/share on /Volumes/backup (smbfs, nodev, ...)".
        out = subprocess.run(
            ["/sbin/mount"], capture_output=True, text=True, timeout=5
        ).stdout
        best_mp = ""
        best_type = ""
        s = str(target)
        for line in out.splitlines():
            if " on " not in line or "(" not in line:
                continue
            mp = line.split(" on ", 1)[1].rsplit(" (", 1)[0]
            fstype = line.rsplit("(", 1)[1].split(",", 1)[0].strip()
            if (s == mp or s.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(
                best_mp
            ):
                best_mp, best_type = mp, fstype
        return best_type in cls._NETWORK_FS

    @classmethod
    def _is_network_fs_linux(cls, target: Path) -> bool:
        # /proc/self/mountinfo: fstype is after " - "; mountpoint is field 5 (0-based 4).
        # The kernel writes a space, tab, line feed and backslash in it as \040, \011, \012, \134.
        best_mp = ""
        best_type = ""
        s = str(target)
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            for line in f:
                left, _, right = line.partition(" - ")
                fields = left.split()
                if len(fields) < 5 or not right:
                    continue
                mp = re.sub(
                    r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), fields[4]
                )
                fstype = right.split(maxsplit=1)[0]
                if (s == mp or s.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(
                    best_mp
                ):
                    best_mp, best_type = mp, fstype
        return best_type in cls._NETWORK_FS

    @staticmethod
    def _mirror_dir() -> Path:
        d = config_dir() / "mirrors"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _mirror_path(self, home: Path) -> Path:
        """Deterministic local mirror path for a network ``home`` (full resolved path → no collision
        between same-named files on different shares)."""
        key = hashlib.sha1(str(home.resolve(strict=False)).encode("utf-8")).hexdigest()
        return self._mirror_dir() / f"{key}.xknx"

    _copy_atomic = staticmethod(copy_atomic)

    def _local_copy(self, home: Path, working: Path) -> LocalCopy:
        return LocalCopy(home, working, self._is_network_fs)

    def _working_for(self, path: Path) -> Path:
        """The file to open for the project at ``path``: a local copy when ``path`` needs one, and
        also when an earlier one is all there is or has changes that were never written back."""
        mirror = self._mirror_path(path)
        if self._needs_mirror(path) or (
            mirror.is_file()
            and (not path.exists() or self._local_copy(path, mirror).unwritten)
        ):
            return mirror
        return path

    def _as_opened(self, path: Path) -> Path:
        """``path``, or the path of the open project when both name its file on a network drive:
        its local copy is found by the spelling of the path."""
        if (
            self.mirroring_active
            and self._path is not None
            and _same_file(path, self._path)
        ):
            return self._path
        return path

    def _make_room(self, home: Path) -> None:
        """Another project is about to take the place of the one at ``home``: an earlier local copy
        of it must not shadow the new one."""
        mirror = self._mirror_path(home)
        if mirror != self._working_path and (
            mirror.is_file() or self._needs_mirror(home)
        ):
            self._notice_kept(self._local_copy(home, mirror).release())

    def _notice_kept(self, kept: Path | None, damaged_of: Path | None = None) -> None:
        """Tell where the version of the project not opened is ``kept``. ``damaged_of``: it is the
        damaged local copy of that file."""
        if kept is not None and damaged_of is not None:
            self._log.warning(
                "the local copy is damaged: opened the file on the network drive",
                home=str(damaged_of),
                kept=str(kept),
                shown=True,
            )
            self._notices.append(
                ("warning", S.LOCAL_COPY_DAMAGED.format(home=damaged_of, path=kept))
            )
        elif kept is not None:
            self._log.info("kept the other version of the project", path=str(kept))
            self._notices.append(("warning", S.LOCAL_COPY_KEPT.format(path=kept)))

    @property
    def notices(self) -> list[tuple[str, str]]:
        """The messages about local copies not shown yet, as (level, text)."""
        return list(self._notices)

    def take_notices(self) -> list[tuple[str, str]]:
        """The messages since the last call, as (level, text): about local copies, about group
        addresses edits put in the clear, and about devices whose security tables are too small
        after an edit."""
        taken = self.notices
        del self._notices[: len(taken)]
        for text in (self._unsecured_notice(), self._outgrown_notice()):
            if text is not None:
                taken.append(("warning", text))
        return taken

    def _write_back(self, home: Path, working: Path) -> WriteBack:
        """Write the local copy of a closed project back to ``home``, if it changed and ``home`` is
        still the file it came from. The copy stays, so nothing is lost otherwise."""
        try:
            result = self._local_copy(home, working).write_back()
        except OSError as e:
            error = f"{type(e).__name__}: {e}"
            self._log.error(
                "could not write the project back to its network location; your changes are "
                "kept in the local copy",
                home=str(home),
                working=str(working),
                error=error,
                shown=True,
            )
            self._notices.append(
                ("error", S.LOCAL_COPY_NOT_WRITTEN.format(home=home, error=e))
            )
            return "failed"
        if result == "conflict":
            self._log.error(
                "the project was not written back: the file changed meanwhile",
                home=str(home),
                working=str(working),
                shown=True,
            )
            self._notices.append(("error", S.LOCAL_COPY_CONFLICT.format(home=home)))
        else:
            self._log.info("local copy of the project", home=str(home), result=result)
        return result

    def _store_open_edits(self) -> None:
        """Before the project is closed or copied: listeners of ``storing`` store what the user is
        still typing. A failure is logged and does not keep the project open."""
        try:
            self._emit("storing")
        except Exception as e:
            self._log.error(
                "could not store the text being edited",
                error=f"{type(e).__name__}: {e}",
            )

    def _teardown_current(self, *, write_back: bool = True) -> None:
        """End the active project: close the engine, then (if mirroring) write the local working
        file back to the network home (see :meth:`_write_back`; not when it is replaced right
        after or could not be opened, ``write_back`` False). The single place project teardown
        happens, so every switch (open/new/import) and app exit writes the mirror back.

        Listeners hear ``storing`` first (see :meth:`_store_open_edits`), ``closing`` while the
        project is still open and ``closed`` (with the working file, complete and no longer
        written to) once it is closed."""
        if self._pid is None:
            return
        working, home = self._working_path, self._path
        self._log.debug(
            "teardown: closing project",
            home=str(home) if home else None,
            working=str(working) if working else None,
            mirroring=working is not None and home is not None and working != home,
        )
        self._store_open_edits()
        self._finish_product_data()
        self._store_calculated(refresh=False)
        self._emit("closing")
        self._svc.close(self._pid)
        if working is not None:
            self._emit("closed", working)
        self.last_write_back = None
        if write_back and working is not None and home is not None and working != home:
            self.last_write_back = self._write_back(home, working)
        self._dali_reports.clear()
        self.dali_lamps = LampNumbers()
        self._pid = None
        self._path = None
        self._working_path = None
        self._read_only = False
        self._told_unwritable = False
        self._generation += 1
        self._download_generation = self._generation
        self._mdt_firmware_reads.clear()
        self._reset()
        # The project's applications and devices are no longer used. The applications first: the
        # collection of the cycles left then does not have to look at them.
        unload_idle_applications()
        release_long_lived()

    @staticmethod
    def _remove_project_file(path: Path) -> None:
        """Delete a project's SQLite file and its DELETE-mode ``-journal`` sidecar, so a fresh create
        never seeds into a leftover database (a stale sidecar over a new db also corrupts it)."""
        path.unlink(missing_ok=True)
        Path(f"{path}-journal").unlink(missing_ok=True)

    def new(
        self,
        path: Path,
        *,
        name: str | None = None,
        group_address_style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
        building_name: str | None = None,
    ) -> None:
        """Create a new project at ``path`` and open it; without ``name`` it is called "New
        project" in the UI language, without ``building_name`` its building is named after the
        file. A file at ``path`` is replaced, but stays as it was when the new one cannot be
        written."""
        name = name or S.PROJECT_DEFAULT_NAME
        if not path.suffix:
            path = path.with_suffix(".xknx")
        with self._io_lock:
            working = self._mirror_path(path) if self._needs_mirror(path) else path
            # Written beside the destination first, as an import: a failure leaves the file there
            # and the open project as they were.
            tmp = working.with_name(f"{working.name}.new-{os.getpid()}.tmp")
            self._remove_project_file(tmp)
            try:
                # Not with the service of the open project, whose id the new one could have.
                creator = _ProjectService()
                creator.close(
                    creator.create(
                        tmp,
                        name=name,
                        group_address_style=group_address_style,
                        # Not left to create(), which would take the name of ``tmp``.
                        building_name=path.stem
                        if building_name is None
                        else building_name,
                    )
                )
                self._teardown_current()  # close + write back any previous project first
                self._make_room(path)
                os.replace(tmp, working)
                # A journal left by the replaced project must not be replayed into the new file.
                Path(f"{working}-journal").unlink(missing_ok=True)
            finally:
                self._remove_project_file(tmp)
            self._pid = self._svc.open(working)
            self._generation += 1
            self._download_generation = self._generation
            self._path = path
            self._working_path = working
            self._reset()
            self._svc.set_security_context(self._pid, _ProductSecurity(self))
        if self.mirroring_active:
            self._log.info(
                "network location: working on a local copy",
                home=str(path),
                working=str(working),
            )
            if notice := self.unwritable_notice(path):
                self._notices.append(("warning", notice))
                self._told_unwritable = True
        self._log.info("project created", path=str(path))

    @staticmethod
    def _untitled_dir() -> Path:
        return config_dir() / "untitled"

    @property
    def is_untitled(self) -> bool:
        """Whether the open project is one of :meth:`new_untitled`, not saved under a name yet."""
        return (
            self._path is not None
            # Not one the user saved in this folder.
            and _UNTITLED_NAME.fullmatch(self._path.name) is not None
            and _same_file(self._path.parent, self._untitled_dir())
        )

    def new_untitled(self) -> Path:
        """Create and open a project the user has not named yet; returns its file. It lies in the
        app's data folder, which no system cleans up like the temporary one; the time in its name
        tells several apart."""
        folder = self._untitled_dir()
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"untitled-{datetime.datetime.now():%Y-%m-%d-%H%M%S}"
        path, number = folder / f"{stem}.xknx", 1
        while True:
            try:
                # Taken at once, so two editors never use the same file.
                path.touch(exist_ok=False)
                break
            except FileExistsError:
                number += 1
                path = folder / f"{stem}-{number}.xknx"
        self.new(path, building_name=S.PROJECT_DEFAULT_NAME)
        return path

    def save_as(self, new_path: Path) -> Path | None:
        """Save the open project to ``new_path`` and continue there ("Save as").

        The project persists to its .xknx file continuously (event-sourced), so this snapshots the
        current file to the chosen location and re-opens it there — how an untitled project
        (:meth:`new_untitled`) gets a real, user-chosen home. It works also when the project's own
        file was moved or deleted meanwhile. Returns the final path (``.xknx`` suffix ensured), or
        ``None`` when no project is open. When the new file cannot be written, the project stays
        open where it is."""
        if self._pid is None or self._working_path is None:
            return None
        if not new_path.suffix:
            new_path = new_path.with_suffix(".xknx")
        password = self.project_password
        home = self._path
        if home is not None and _same_file(new_path, home) and self.file_in_place:
            # Its own file: already saved, as every change is.
            return new_path
        with self._io_lock:
            # What is stored when a project closes belongs in the copy too.
            self._store_open_edits()
            self._finish_product_data()
            self._store_calculated(refresh=False)
            working = (
                self._mirror_path(new_path)
                if self._needs_mirror(new_path)
                else new_path
            )
            self._make_room(new_path)
            # The new file is complete before the project closes. Written beside the destination
            # first, so a failed copy leaves a file there as it was; then it replaces any stale
            # destination db/mirror (a leftover mirror for this home must not shadow the
            # just-saved data).
            tmp = working.with_name(f"{working.name}.save-as-{os.getpid()}.tmp")
            tmp.unlink(missing_ok=True)
            try:
                self._svc.copy_to(self._pid, tmp)
                if working != new_path:
                    # Also where the user wants it, at once: a folder that cannot be written
                    # at all looks like a network location too.
                    self._copy_atomic(tmp, new_path)
                os.replace(tmp, working)
            finally:
                tmp.unlink(missing_ok=True)
            Path(f"{working}-journal").unlink(missing_ok=True)
            # Save As continues the session: the same project with the same IDs.
            session = self._download_generation
            navigation = self._navigation
            selection = (
                self._selected_node_id,
                self._selected_node_ids,
                self._selected_space_id,
                self._selected_element,
                self._comment_target,
            )
            old = self.mirror_home
            self._saved_session = session
            try:
                if old and self._told_unwritable and self.unwritable_notice(old):
                    # The user knows that the old file stays as it is. The new one has the changes.
                    self._teardown_current(write_back=False)
                self.open(new_path, password, placed=True)
                self._download_generation = session
                self._navigation = navigation
                (
                    self._selected_node_id,
                    self._selected_node_ids,
                    self._selected_space_id,
                    self._selected_element,
                    self._comment_target,
                ) = selection
            finally:
                self._saved_session = None
        self._log.info("project saved as", path=str(new_path))
        return new_path

    def open(
        self,
        path: Path,
        password: str | None = None,
        *,
        on_conflict: Choice | None = None,
        placed: bool = False,
    ) -> None:
        """Open the project at ``path``; a password-protected one needs its ``password`` (raises
        ``ProjectPasswordRequired``/``InvalidProjectPassword``, with the open project kept). It is
        kept too when the file is missing (``FileNotFoundError``).

        For a project on a network drive, the newer one of the file there and its local copy is
        opened. When both changed, ``on_conflict`` names the one to open, and the other is kept as
        a file of its own; without it, ``LocalCopyConflict`` is raised, with the open project
        kept. A damaged local copy is kept as a file of its own too, and the file on the drive
        opened, when that is intact and has not changed. "network" opens the file on the drive also
        when only the copy changed. ``placed``: this editor has just put the project there, so its
        version is the one to open, and its file may not be on the drive before the project is
        closed."""
        if placed:
            on_conflict = "local"
        # Hold the shared lock for the whole open (incl. the device-view build) so per-frame UI reads
        # on other threads bail to empty placeholders instead of racing it — lets a background open
        # run behind a progress spinner. Re-entrant, so our own nested reads still work.
        if not path.suffix:
            path = path.with_suffix(".xknx")
        self._log.debug("project open requested", path=str(path))
        with self._io_lock:
            self._log.debug("opening project", path=str(path))
            # Tear down (and write back) the previous project BEFORE opening the new one. Two
            # different files can carry the same project-id (P-XXXX); the core keys engines by id,
            # so opening-before-closing could collide and then close the just-opened project. The
            # trade-off — a corrupt target leaves nothing open — is acceptable for this fallback.
            # A missing one is found before that.
            path = self._as_opened(path)
            working = self._working_for(path)
            copy = self._local_copy(path, working) if working != path else None
            incoming = copy.fetch(on_conflict) if copy is not None else None
            try:
                replaces = incoming is not None and incoming.replaces
                opened = incoming.file if incoming is not None and replaces else working
                # Check the file and the password before closing the current project, so a mistyped
                # path or a wrong password keeps it.
                if not opened.is_file():
                    raise FileNotFoundError(f"{path} is missing")
                check_project_password(opened, password)
                if copy is not None and incoming is not None and not replaces:
                    self._notice_kept(copy.settle(incoming))
                self._teardown_current(
                    write_back=not (replaces and working == self._working_path)
                )
                if copy is not None and incoming is not None and replaces:
                    self._log.info(
                        "taking the file on the network drive",
                        home=str(path),
                        working=str(working),
                    )
                    self._notice_kept(
                        copy.settle(incoming), path if incoming.damaged else None
                    )
            finally:
                if incoming is not None:
                    incoming.file.unlink(missing_ok=True)
            named = str(path)
            if incoming is not None and not replaces:
                # The file on the drive may be intact.
                named += " (the editor's local copy of it)"
            with gc_paused():
                new_pid = self._svc.open(working, password, copy_of=named)
                self._pid = new_pid
                self._generation += 1
                self._download_generation = self._generation
                self._path = path
                self._working_path = working
                self._read_only = not os.access(working, os.W_OK)
                self._reset()
                self._svc.set_security_context(new_pid, _ProductSecurity(self))
                self._opened_history = self._read_history()
                if self.mirroring_active:
                    self._log.info(
                        "network location: working on a local copy",
                        home=str(path),
                        working=str(working),
                    )
                self._import_product_data()
                self._repair_bus_interfaces()
                self._sync_product_data()
                self._note_loaded_filter_tables()
                self._log.info(
                    "project opened",
                    path=str(path),
                    devices=len(self.devices),
                    group_range_roots=len(self.get_group_range_tree()),
                )
                # Only now, as damage further inside the file is found up to here.
                if copy is not None and copy.home_missing and not placed:
                    self._notices.append(
                        ("warning", S.LOCAL_COPY_ONLY.format(home=path))
                    )
                elif copy is not None and (notice := self.unwritable_notice(path)):
                    self._notices.append(("warning", notice))
                    self._told_unwritable = True

    def open_model_snapshot(
        self, path: Path, password: str | None, calculated_devices: frozenset[int]
    ) -> None:
        """Open a private database copy for reading a project model on its owning thread."""
        self._model_snapshot = True
        self._pid = self._svc.open(path, password)
        self._path = self._working_path = path
        self._reset()
        self._calculated_anew.update(calculated_devices)
        self._svc.set_security_context(self._pid, _ProductSecurity(self))

    def close_model_snapshot(self) -> None:
        """Close the copy without export, backup or product synchronization hooks."""
        if self._pid is not None:
            self._svc.close(self._pid)
            self._pid = None
            applications = list(self._app_cache.values())
            self._reset()
            # Only those of the copy: the open project still uses its own.
            for app in applications:
                app.discard()

    @property
    def model_catalog_stamp(self) -> tuple[int, str]:
        return self._catalog.generation, self._catalog.product_languages()

    @io_guarded(lambda: None)
    def capture_model_snapshot(self) -> "ProjectModelSnapshot | None":
        """Capture the committed project to copy on a worker, without resolving devices."""
        from editor_gui.plugins.project.project_model import ProjectModelSnapshot

        if self._working_path is None or self.loading:
            return None
        # A calculation with unstored values must run again on the committed copy.
        with self._calculated_lock:
            calculated = frozenset(
                self._calculated_anew.difference(self._calculated_pending)
            )
        return ProjectModelSnapshot(
            self._working_path,
            self.project_password,
            self._catalog.snapshot_catalog(),
            self._catalog.product_languages(),
            calculated,
        )

    def model_export_cache(self) -> ExportCacheRows:
        return (
            self._svc.device_export_input_snapshots(self._pid)
            if self._pid is not None
            else {}
        )

    @io_guarded(lambda: None)
    def store_model_export_cache(self, rows: ExportCacheRows) -> None:
        """Keep cache results of a build whose project revision and catalog still match."""
        if self._pid is not None:
            try:
                self._svc.store_device_export_input_snapshots(self._pid, rows)
            except Exception as exc:
                self._log.debug("export inputs not cached", error=str(exc))

    def calculated_devices(self) -> frozenset[int]:
        """The devices whose calculation anew changed values that are not stored yet."""
        with self._calculated_lock:
            return frozenset(self._calculated_pending)

    @io_guarded(lambda: None)
    def calculate_first(self, node_id: int) -> None:
        """Evaluate a device that was not evaluated since the project opened, whose calculation
        anew changes values: they are then stored (see ``take_calculated_values``)."""
        device = self.find_device_by_node_id(node_id)
        if device is not None and device.calculate_anew:
            _ = device.dynamic_ui

    def prepare_views(self) -> None:
        """Read what the views show right after a project opened, on the worker that opened it
        (behind its progress dialog): the first frame then finds it in the caches instead of
        reading it while the app does not respond."""
        if self._pid is None:
            return
        with self._io_lock:
            _ = self.group_addresses
            _ = self.group_address_style
            self.device_links()
            self.device_lines()
            self.has_project_log()
            self.get_project_metadata()
            for device in self.devices:
                self.get_device_info(device.node_id)

    def import_knxproj(
        self,
        source: Path,
        dest: Path,
        *,
        password: str | None = None,
        project_password: str | None = None,
        cancel: threading.Event | None = None,
        committing: Callable[[], None] | None = None,
    ) -> None:
        """Import a ``.knxproj`` into a new project at ``dest`` and open it.

        Setting ``cancel`` stops the import with ``ImportCancelled`` up to the moment the new
        project replaces ``dest``, leaving the open project and ``dest`` unchanged (the catalog keeps
        the embedded product data only when its import had already finished); ``committing`` is
        called right before that moment (from then on it runs to the end).

        A ``.knxproj`` bundles the (unencrypted) manufacturer/application data for the products it
        uses, so we also ingest it into the catalog — without it the device view cannot resolve the
        applications and would skip every imported device.

        The parse-and-write goes into a sibling temp file the live service never references, so the
        whole schema build/DDL happens off to the side; only once it is complete do we close any
        engine on ``dest``, atomically ``os.replace`` the temp into place, and open it. This is what
        keeps a re-import safe: we never rewrite the file under an open SQLite connection, and the UI
        keeps reading the previous project (stable, no schema mutation) until the swap."""
        if not dest.suffix:
            dest = dest.with_suffix(".xknx")
        dest = self._as_opened(dest)
        _keep_source(source, dest)
        self._log.debug(
            "knxproj import requested",
            source=str(source),
            dest=str(dest),
            encrypted=password is not None,
        )
        # When ``dest`` is a network share, SQLite can't run there, so import into a local mirror and
        # write it back to ``dest`` on close (see open/_teardown_current). ``ensure_sqlite_writable``
        # still guards via make_engine if even the local mirror dir were unusable (never, in
        # practice — it is config_dir()).
        working = self._mirror_path(dest) if self._needs_mirror(dest) else dest
        # Hold the shared lock for the whole import so per-frame UI reads on other threads bail to
        # empty placeholders (see editor_gui.concurrency) instead of racing these writes. This method is
        # meant to run on a worker thread; the lock is re-entrant, so our own nested reads still work.
        with self._io_lock:
            self._log.debug(
                "importing knxproj",
                source=str(source),
                dest=str(dest),
                encrypted=password is not None,
            )
            tmp = working.with_name(f"{working.name}.import-{os.getpid()}.tmp")
            try:
                # Parse + write into a sibling temp of the WORKING file (never next to a network
                # dest). On a wrong password this raises before writing, so the currently-open
                # project is left untouched.
                check_cancelled(cancel)
                # Imported here: the importer pulls in xknxproject, which start-up does not need.
                from xknxeditor.proj import import_knxproj as _import_knxproj

                # The import creates many objects that stay until its end; the garbage collector
                # would go through them over and over.
                with (
                    self._parsing_products_ahead(source, password, cancel) as products,
                    gc_paused(),
                ):
                    _import_knxproj(
                        source,
                        tmp,
                        password=password,
                        project_password=project_password,
                    )
                    check_cancelled(cancel)
                    parsed = products()
                check_cancelled(cancel)
                self._log.debug(
                    "knxproj parsed",
                    source=str(source),
                    temp=str(tmp),
                )
                # Enrich the catalog from the embedded product data only AFTER a successful parse
                # (the password is validated above), so a wrong password / failed import never
                # mutates the catalog. Best effort: topology and group addresses load regardless, and
                # any parser bug on odd product data must not block the project import.
                unreadable: set[str] = set()
                try:
                    added = self._catalog.import_project_products(
                        source,
                        cancel=cancel,
                        progress=self.product_import_progress,
                        parsed_share=self.product_import_share,
                        parsed=parsed,
                        unreadable=unreadable.add,
                    )
                    self._log.info("catalog updated from knxproj", added=len(added))
                except ImportCancelled:
                    raise
                except Exception as e:
                    self._log.warning(
                        "could not populate catalog from knxproj",
                        source=str(source),
                        error=f"{type(e).__name__}: {e}",
                    )
                check_cancelled(cancel)
                if committing is not None:
                    committing()
                # The new project is protected with the archive's password, else the one given for it.
                self._place_import(tmp, working, dest, project_password or password)
                self._note_unreadable_products(unreadable)
            finally:
                # Clean up the temp file if it survived a failure (a successful replace consumed it).
                Path(tmp).unlink(missing_ok=True)
            self._note_loaded_filter_tables(imported=True)
        self._log.info("project imported", source=str(source), path=str(dest))

    def _place_import(
        self, tmp: Path, working: Path, dest: Path, password: str | None
    ) -> None:
        """Put the finished import ``tmp`` in the place of ``working``, the file (or local copy) of
        ``dest``, and open it. When that fails, the file there before is put back and the project
        open before is opened again."""
        before, before_password = self._path, self.project_password
        journal = Path(f"{working}-journal")
        kept = tmp.with_suffix(".old")
        kept.unlink(missing_ok=True)
        # If we are overwriting the working file the live service currently has open, tear it down
        # first so no engine holds its inode when we replace it (old-inode/new-file +
        # pooled-connection hazard). A different working file needs no early close: open() tears
        # down the previous project after the swap.
        replaces_open = self._working_path is not None and (
            self._working_path.resolve()
            # Open from its local copy, which the folder no longer needs.
            in (working.resolve(), self._mirror_path(dest).resolve())
        )
        placed = False
        generation = self._generation
        try:
            if replaces_open:
                self._teardown_current()
            generation = self._generation
            self._make_room(dest)
            if working.is_file():
                _keep_file(working, kept)
            os.replace(tmp, working)
            placed = True
            # Move away the journal a crash left for the replaced project, so SQLite can't replay
            # it into the imported file on open (see _copy_atomic).
            if journal.exists():
                os.replace(journal, f"{kept}-journal")
            self._log.debug("import installed", working=str(working))
            self.open(dest, password, placed=True)
        except Exception:
            if placed:
                self._undo_import(working, kept, opened=self._generation != generation)
            else:
                kept.unlink(missing_ok=True)
            if before is not None and not self.is_open:
                self._reopen(before, before_password)
            raise
        self._remove_project_file(kept)

    def _undo_import(self, working: Path, kept: Path, *, opened: bool) -> None:
        """Put the file ``kept`` (None was there without it) back in the place of the import at
        ``working``, which could not be opened, or was only in part (``opened``)."""
        try:
            if opened and self._working_path == working:
                self.close(write_back=False)
            Path(f"{working}-journal").unlink(missing_ok=True)
            if kept.exists():
                os.replace(kept, working)
            else:
                working.unlink(missing_ok=True)
            kept_journal = Path(f"{kept}-journal")
            if kept_journal.exists():
                os.replace(kept_journal, f"{working}-journal")
        except Exception as e:
            self._log.error(
                "could not put back the file the import replaced",
                path=str(working),
                kept=str(kept) if kept.exists() else "",
                error=f"{type(e).__name__}: {e}",
            )

    def _reopen(self, path: Path, password: str | None) -> None:
        """Open the project again that was closed for one which could not take its place."""
        try:
            self.open(path, password)
        except Exception as e:
            self._log.error(
                "could not open the previous project again",
                path=str(path),
                error=f"{type(e).__name__}: {e}",
            )

    @staticmethod
    def is_ga_export(path: Path) -> bool:
        """Whether ``path`` is an ETS group-address export (routed to import_ga_export)."""
        return _is_ga_export(path)

    def import_ga_export(
        self,
        source: Path,
        dest: Path,
        *,
        cancel: threading.Event | None = None,
        committing: Callable[[], None] | None = None,
    ) -> NewGaProject:
        """Import a GA export (XML or CSV) into a new project at ``dest`` and open it. Returns
        how many addresses were taken over and which were not (see the core).

        A GA export carries only the group-address tree (no devices, topology or product
        data), so there is no catalog ingest and no password - unlike import_knxproj. The
        build goes into a sibling temp file and is atomically swapped into place, so the
        currently-open project keeps reading until the import is complete. ``cancel`` and
        ``committing`` work as in :meth:`import_knxproj`."""
        if not dest.suffix:
            dest = dest.with_suffix(".xknx")
        dest = self._as_opened(dest)
        _keep_source(source, dest)
        working = self._mirror_path(dest) if self._needs_mirror(dest) else dest
        with self._io_lock:
            self._log.debug("importing ga export", source=str(source), dest=str(dest))
            tmp = working.with_name(f"{working.name}.import-{os.getpid()}.tmp")
            try:
                # Name the project after the user-chosen dest, not the temp file we build into.
                check_cancelled(cancel)
                made = _import_ga_export(
                    source,
                    tmp,
                    project_name=dest.stem,
                    range_names=self._svc.range_names(),
                )
                check_cancelled(cancel)
                if committing is not None:
                    committing()
                self._place_import(tmp, working, dest, None)
            finally:
                Path(tmp).unlink(missing_ok=True)
        self._log.info("ga export imported", source=str(source), path=str(dest))
        self._log_left_out(source, made.invalid)
        return made

    def _log_left_out(self, source: Path, invalid: Collection[str]) -> None:
        """The result dialog names the first addresses left out, the log has all of them."""
        if invalid:
            self._log.warning(
                "group addresses left out, as they are not valid",
                file=source.name,
                addresses=", ".join(invalid),
                shown=True,
            )

    def export_ga_export(self, dest: Path) -> int:
        """Write the open project's group-address tree to ``dest`` as a ga-export .xml.

        Reads the working copy (current on disk thanks to the per-change commits), so no
        save step is needed first. Returns the number of addresses written."""
        if not dest.suffix:
            dest = dest.with_suffix(".xml")
        source = self._working_path
        if source is None:
            raise RuntimeError("no project open")
        with self._io_lock:
            count = _write_ga_export(source, dest)
        self._log.info("ga export written", path=str(dest), addresses=count)
        return count

    def export_ga_csv(
        self, dest: Path, *, layout: str, separator: str, header: bool
    ) -> GaCsvExport:
        """Write the open project's group-address tree to ``dest`` as CSV (see
        :func:`write_ga_csv`). Returns the number of addresses written, and of the addresses and
        groups that lost characters."""
        if not dest.suffix:
            dest = dest.with_suffix(".csv")
        source = self._working_path
        if source is None:
            raise RuntimeError("no project open")
        with self._io_lock:
            written = _write_ga_csv(
                source, dest, layout=layout, separator=separator, header=header
            )
        self._log.info("ga csv written", path=str(dest), addresses=written.addresses)
        if written.lossy_addresses or written.lossy_groups:
            # The caller tells the user.
            self._log.warning(
                "ga csv: characters outside Windows-1252 became question marks",
                path=str(dest),
                addresses=written.lossy_addresses,
                groups=written.lossy_groups,
                shown="toast",
            )
        return written

    def close(self, *, write_back: bool = True) -> None:
        """Close the open project. ``write_back`` False: its local copy is not written to the
        network drive, as after a failed open, where the copy may be damaged."""
        if self._pid is not None:
            with self._io_lock:
                # Teardown writes the local working file back to a network home (if mirroring).
                self._teardown_current(write_back=write_back)
                self._opened_history = _History({}, {})
                self._log.info("project closed")

    @io_guarded(lambda: "")
    def state_key(self) -> str:
        """A key of the open project's state: it changes with every edit, undo, redo, new
        password and change of its KNX Secure data, so a backup that has the same key holds the
        same state. Empty with no project open, or while a background open or import holds the
        project."""
        if self._pid is None:
            return ""
        at = (self._generation, self._version)
        if self._state_key[0] != at:
            digest = hashlib.sha256()
            for entry in self._svc.history(self._pid):
                if not entry.reverted:
                    digest.update(
                        repr((entry.id, entry.event_type, entry.data)).encode()
                    )
            digest.update((self._svc.project(self._pid).password_check or "").encode())
            if self._calculated_stored:
                # Values stored by calculations anew are no undo step.
                digest.update(f"calculated {self._calculated_stored}".encode())
            self._state_key = (at, digest.hexdigest())
        key = self._state_key[1]
        # Read every time: a group address key made when first needed is no new version. Without
        # any, the key is that of the history alone, as in the backups made before.
        security = self._svc.security_digest(self._pid)
        return (
            hashlib.sha256(f"{key} {security}".encode()).hexdigest()
            if security
            else key
        )

    def ensure_guid(self) -> str:
        """The open project's GUID (one is given to a project without one); empty with no
        project open."""
        if self._pid is None:
            return ""
        with self._io_lock:
            return self._svc.ensure_guid(self._pid)

    def replace_with(self, source: Path, password: str | None) -> None:
        """Replace the open project by the project file ``source`` (a restored backup) at the
        same location, and open it: with ``password`` when it is protected (raises
        ``ProjectPasswordRequired``/``InvalidProjectPassword`` before anything changes). When
        ``source`` cannot be written there, the project as it was is opened again. The selected
        device stays selected when it is the same one there."""
        if self._pid is None or self._path is None or self._working_path is None:
            raise ValueError("no project is open")
        check_project_password(source, password)
        home, working = self._path, self._working_path
        password_before = self.project_password
        with self._io_lock:
            selected = self._selected_node_id
            identity = self._device_identity(selected)
            self._teardown_current(write_back=False)
            try:
                if working == home:
                    self._copy_atomic(source, working)
                else:
                    self._local_copy(home, working).replace(source)
            except OSError:
                self.open(home, password_before, placed=True)
                self._select_same_device(selected, identity)
                raise
            self.open(home, password, placed=True)
            self._select_same_device(selected, identity)
        self._log.info("project replaced", path=str(home), source=str(source))

    def _device_identity(self, node_id: int | None) -> tuple[str | None, ...] | None:
        """What tells, together with its node id, whether a device is the same one in another
        state of the project: the id of a device whose adding was undone is given again. None
        without such a device."""
        device = self.find_device_by_node_id(node_id) if node_id is not None else None
        if device is None:
            return None
        info = self.get_device_info(device.node_id)
        return (
            device.individual_address,
            device.app.id if device.app else None,
            info.product_ref_id if info is not None else None,
        )

    def _select_same_device(
        self, node_id: int | None, identity: tuple[str | None, ...] | None
    ) -> None:
        """Select the device ``node_id`` when it still has ``identity`` (see
        :meth:`_device_identity`)."""
        if (
            node_id is not None
            and identity is not None
            and self._device_identity(node_id) == identity
        ):
            self.selected_device = self.find_device_by_node_id(node_id)

    def _reset(self) -> None:
        self._navigation = _NavigationState()
        self._devices_cache = None
        self._object_index = None
        self._unsecured.clear()
        self._outgrown_before.clear()
        self._build_keys.clear()
        self._areas_cache = None
        self._lines_cache = None
        self._grouped = None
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

    def _refresh_device(self, node_id: int) -> None:
        """Rebuild a single device's cached view in place (its com-objects changed), instead of
        discarding the whole device cache. A full structural rebuild re-evaluates every device's
        DynamicUI (``_build_device`` warms it per device), which is very slow on large projects; a
        function/mode change only affects the one edited device, so refresh just that entry. Caller
        bumps the revision."""
        if self._pid is None or self._devices_cache is None:
            return
        # Built from the stored values: those a calculation anew changed are stored first.
        self._store_calculated(rebuilt=node_id)
        row = self._svc.device_row(self._pid, node_id)
        if row is None:
            return
        rebuilt = self._build_device(row)
        self._store_snapshots()
        if rebuilt is None:
            return
        for i, d in enumerate(self._devices_cache):
            if d.node_id == node_id:
                self._keep_rejected_inputs(d, rebuilt)
                if d.evaluated and self._shown_in_editor(node_id, rebuilt.app):
                    # Restored from its snapshot, as after a refused edit: its pages stay.
                    rebuilt.dynamic_ui  # noqa: B018 - evaluates it
                self._devices_cache[i] = rebuilt
                self._object_index = None
                self._forget_replaced(d)
                return

    def _shown_in_editor(self, node_id: int, app: Application | None) -> bool:
        """Whether the editor shows the device, or did last: the selected one and those edited
        together with it."""
        if node_id in self._dynui_lru:
            return True
        if app is None or node_id not in self._selected_node_ids:
            return False
        return any(
            d.node_id == self._selected_node_id
            and d.app is not None
            and d.app.id == app.id
            for d in self._devices_cache or ()
        )

    @staticmethod
    def _keep_rejected_inputs(replaced: Device, device: Device) -> None:
        """Keep the rejected inputs, which are not stored, on the ``device`` built again. Both
        share them: the edit that built it adds and removes them on the ``replaced`` one."""
        if (
            replaced.app is not None
            and device.app is not None
            and replaced.app.id == device.app.id
        ):
            device.param_errors = replaced.param_errors
            device.param_inputs = replaced.param_inputs

    def _prepare_calculation(self, device: Device) -> None:
        """Have the device calculated anew by its first evaluation since the project opened (or
        since an undo or redo of its parameters, see _calculate_anew), as each evaluation of
        a device whose calculation is not current is, and the values that changes stored."""
        if device.native_objects is not None:
            return
        generation = self._load_generation

        def calculated(
            device: Device, changes: "ChangeSet", active_before: set[str]
        ) -> None:
            with self._calculated_lock:
                if generation != self._load_generation:
                    return
                self._calculated_anew.add(device.node_id)
                if not changes:
                    return
                if device.node_id in self._calculated_pending:
                    _, pending, active_before = self._calculated_pending[device.node_id]
                    for ref, (old, new) in changes.items():
                        pending[ref] = (pending[ref][0] if ref in pending else old, new)
                else:
                    pending = dict(changes)
                self._calculated_pending[device.node_id] = (
                    device,
                    pending,
                    active_before,
                )

        with self._calculated_lock:
            device.calculate_anew = device.node_id not in self._calculated_anew
        device.calculated_anew = calculated
        device.dynamic_ui_used = self._note_dynamic_ui_use

    def _calculate_anew(self, node_ids: Collection[int], *, now: bool = False) -> None:
        """Calculate the devices ``node_ids`` anew, as after an undo or redo of their
        parameters: those in use (evaluated since the project opened; with ``now`` all) at
        once, their values stored, the others at their first use. Called once the step's
        changes are applied (after a structural one, the devices are built again here)."""
        with self._calculated_lock:
            in_use = {n for n in node_ids if n in self._calculated_anew}
            self._calculated_anew.difference_update(node_ids)
        at_once = set(node_ids) if now else in_use
        for device in self.devices if at_once else self._devices_cache or []:
            if device.node_id in node_ids:
                device.calculate_anew = True
                if device.node_id in at_once:
                    device.dynamic_ui  # noqa: B018 - evaluates it
        if at_once:
            self._store_calculated()

    def _store_calculated(
        self, *, rebuilt: int | None = None, refresh: bool = True
    ) -> None:
        """Store the values that calculations anew changed (see Device.calculate_anew), as a
        calculation stores what it writes: not as an undo step. With them, as with an edit,
        the module instances they make or end, and the group objects they activate or
        deactivate; such a device is built again (with ``refresh``, except ``rebuilt``, which its
        caller builds again). Compared with what the project has now: edits may have come
        since."""
        if self._pid is None:
            return
        with self._calculated_lock:
            pending, self._calculated_pending = self._calculated_pending, {}
        stored_any = False
        rebuild: list[int] = []
        rows = {r.id: r for r in self._svc.devices(self._pid)} if pending else {}
        for node_id, (device, changes, active_before) in pending.items():
            values = [
                (ref, old, new)
                for ref, (old, new) in changes.items()
                if new is not None and new != old
            ]
            row = rows.get(node_id)
            if not values or device.app is None or row is None:
                continue
            app_id = device.app.id
            current = {_qualified_com_object_ref(co, app_id) for co in row.com_objects}
            new_instances, ended_instances = _module_instance_changes(
                device, app_id, [mi.instance_id for mi in row.module_instances]
            )
            target = _without_objects_of(
                device,
                self._com_object_target(device, active_before, current),
                ended_instances,
                app_id,
                current,
            )
            try:
                stored = self._svc.store_calculated_parameters(
                    self._pid,
                    node_id,
                    values,
                    com_object_target=None
                    if target is None
                    else [(r, None) for r in sorted(target)],
                    app_program_id=app_id,
                    module_instances=new_instances,
                    removed_module_instances=ended_instances,
                    binary_data=self._synced_binary_data(
                        device, {ref: new for ref, _, new in values}, backup=False
                    ),
                )
            except Exception as e:
                # A copy or a rebuild starts from the values before the calculation.
                with self._calculated_lock:
                    self._calculated_anew.discard(node_id)
                self._log.warning(
                    "calculated values not stored",
                    device_id=node_id,
                    error=f"{type(e).__name__}: {e}",
                )
                continue
            if stored:
                self._log.info(
                    "device calculated anew", device_id=node_id, values=stored
                )
                self._calculated_stored += len(stored)
                stored_any = True
                if (
                    refresh
                    and node_id != rebuilt
                    and (target is not None or new_instances or ended_instances)
                ):
                    rebuild.append(node_id)
        for node_id in rebuild:
            self._refresh_device(node_id)
        if stored_any:
            self._bump(structural=False)

    @io_guarded(lambda: None)
    def take_calculated_values(self) -> None:
        """Store the values that calculations anew changed meanwhile (main thread, every
        frame)."""
        if self._calculated_pending:
            self._store_calculated()

    def _load_ahead_anew(self, dropped: Iterable[Application]) -> None:
        """The devices get other applications (any thread, with the lock held): stop loading the
        ones before ahead, begin again once the devices are built, and no longer keep those in
        ``dropped`` in memory that none uses any more."""
        self._applications_ahead.stop()
        self._ahead_generation = -1
        used = {id(app) for app in self._app_cache.values()}
        for app in dropped:
            if id(app) not in used:
                app.discard()

    @io_guarded(lambda: None)
    def load_applications_ahead(self) -> None:
        """Begin to load the open project's applications ahead, once it is open and the user
        pauses (main thread, every frame; see ApplicationsAhead). Not where so little memory is
        free that only one device stays evaluated (see set_resident_devices)."""
        if (
            self._ahead_generation == self._load_generation
            or not self.is_open
            or self.loading
            or self._devices_cache is None
            or self._devices_cache_version != self._version
            or self._dynui_keep <= 1
            or self.ui_busy()
            # Being evaluated again after an update, which loads them.
            or self._recheck_queue
        ):
            return
        self._ahead_generation = self._load_generation
        self._applications_ahead.start(applications_by_use(self._devices_cache))

    @property
    def revision(self) -> int:
        """Monotonic counter bumped on every edit/undo/redo — for cheap change detection."""
        return self._version

    def _resolve_app(
        self, program_ref: str | None, application_ref: str | None = None
    ) -> Application | None:
        if program_ref is not None:
            cached = self._app_cache.get(program_ref)
            if cached is not None:
                return cached
            # Through the hardware program itself: a program loads its application whether or not a
            # catalog item lists it.
            app_id = self._catalog.get_program_application_id(program_ref)
            if app_id is not None:
                app = self._catalog.get_application(app_id)
                if app is not None:
                    self._app_cache[program_ref] = app
                    return app
                # The program is known but its application could not be loaded (app XML missing from
                # the stored archive, or a parser failure) - see the catalog logs for the cause.
                self._log.debug(
                    "resolve app: application not loadable",
                    program=program_ref,
                    app=app_id,
                )
            else:
                self._log.debug(
                    "resolve app: hardware program not in catalog",
                    program=program_ref,
                    hint=self._catalog.program_resolution_hint(program_ref),
                )
        # Fallback: resolve by the device's exact application-program ref. ETS resolves a device via
        # Hardware2ProgramRef -> ApplicationProgramRef; when the hardware program is not in the
        # catalog (old / reissued ids), the application itself may still be present under its own id.
        if application_ref is not None:
            cached = self._app_cache.get(application_ref)
            if cached is not None:
                return cached
            app = self._catalog.get_application(application_ref)
            if app is not None:
                self._app_cache[application_ref] = app
                self._log.debug(
                    "resolve app: resolved via application ref fallback",
                    program=program_ref,
                    application=application_ref,
                )
                return app
        return None

    def _configuration_apps(self) -> list[ConfigurationApp]:
        """The device configuration apps among the open project's kept files."""
        if self._pid is None:
            return []
        if (
            self._configuration_app_cache is None
            or self._configuration_app_cache[0] != self._pid
        ):
            blob = self._svc.project(self._pid).imported_project_files
            files: dict[str, bytes] = {}
            if blob:
                with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                    files = {
                        name: archive.read(name)
                        for name in archive.namelist()
                        if name.lower().endswith(".etsapp")
                    }
            self._configuration_app_cache = (self._pid, configuration_apps(files))
        return self._configuration_app_cache[1]

    def _requires_download_plugin(self, program_ref: str | None) -> bool:
        if program_ref is None:
            return False
        cached = self._plugin_cache.get(program_ref)
        if cached is None:
            cached = self._catalog.requires_download_plugin(program_ref)
            self._plugin_cache[program_ref] = cached
        return cached

    def _factory_image_source(
        self, program_ref: str | None
    ) -> Callable[[], FactoryData | None] | None:
        """Gives the factory image of the product ``program_ref`` loads, read when needed."""
        if not program_ref:
            return None
        catalog = self._catalog
        return lambda: catalog.factory_image(program_ref)

    def _second_application_source(
        self, program_ref: str | None
    ) -> Callable[[], Application | None] | None:
        """Gives the second application program of the product ``program_ref`` loads, read
        when needed."""
        if not program_ref:
            return None
        catalog = self._catalog
        return lambda: catalog.second_application(program_ref)

    def plugin_baggage_source(
        self, program_ref: str | None
    ) -> Callable[[str], bytes | None] | None:
        """Reads a baggage of the product ``program_ref`` by its id (the archive is opened
        when one is first read); None for a product not in the catalog."""
        from xknxeditor.prod.baggage import Baggages

        source = self._catalog.get_program_source(program_ref) if program_ref else None
        if source is None:
            return None
        baggage: Baggages | None = None

        def read(reference: str) -> bytes | None:
            nonlocal baggage
            if baggage is None:
                baggage = Baggages.from_archive(*source)
            return baggage.file(reference)

        return read

    def _build_device(self, row: Any) -> Device | None:
        """The device of ``row``: from its snapshot when nothing it was derived from changed, else
        evaluated from its application (and a new snapshot made)."""
        content = _device_source_key(row)
        restored = self._restore_device(row, content)
        if restored is not None:
            self._build_keys[row.id] = content
            self._prepare_calculation(restored)
            return restored
        device = self._evaluate_device(row)
        if device is not None:
            self._build_keys[row.id] = content
        if device is not None and device.app is not None:
            source = self._application_source(device.app.id)
            if source is not None:
                self._new_snapshots[row.id] = (
                    snapshot_key(content, source),
                    encode_snapshot(
                        device.app,
                        device.com_objects,
                        device.get_visible_com_objects(),
                        native=device.native_objects is not None,
                    ),
                )
        if device is not None:
            self._prepare_calculation(device)
        return device

    def _application_source(self, application_id: str) -> str | None:
        if application_id not in self._source_cache:
            self._source_cache[application_id] = self._catalog.application_source(
                application_id
            )
        return self._source_cache[application_id]

    def _stored_snapshot(self, device_id: int) -> tuple[str, str] | None:
        if self._pid is None:
            return None
        if self._snapshots is None:
            self._snapshots = self._svc.device_snapshots(self._pid)
        return self._snapshots.get(device_id)

    def _store_snapshots(self) -> None:
        """Store the snapshots made since the last call."""
        if self._pid is None or not self._new_snapshots:
            return
        snapshots, self._new_snapshots = self._new_snapshots, {}
        try:
            self._svc.store_device_snapshots(self._pid, snapshots)
        except ProjectWriteError as e:
            # They only save time at the next opening; an edit tells the user.
            self._log.debug("device snapshots not stored", error=str(e))
            return
        except Exception as e:
            # Only the next open is slower without them.
            self._log.warning(
                "device snapshots not stored", error=f"{type(e).__name__}: {e}"
            )
            return
        if self._snapshots is not None:
            self._snapshots.update(snapshots)

    def _restore_device(self, row: Any, content: tuple[Any, ...]) -> Device | None:
        """The device of ``row`` from its stored snapshot, without loading its application;
        ``None`` when it has none that matches what the device is now built from."""
        if any(
            r.name in native_blob_names() or r.name == "PT2EtsPlugin"
            for r in row.binary_data
        ):
            return None
        stored = self._stored_snapshot(row.id)
        program_ref = row.hardware2program_ref_id
        if stored is None or program_ref is None:
            return None
        cached = self._app_cache.get(program_ref)
        cache_key = program_ref
        app_id = (
            cached.id
            if cached is not None
            else self._catalog.get_program_application_id(program_ref)
        )
        if app_id is None:
            app_id = getattr(row, "application_program_ref_id", None)
            if app_id is None:
                return None
            cache_key = app_id
            cached = self._app_cache.get(app_id)
        with self._loading_lock:
            if app_id in self._failed_loads:
                return None
        source = self._application_source(app_id)
        if source is None:
            return None
        state = snapshot_state(stored[0], content, source)
        if state is SnapshotState.OUTDATED:
            return None
        snapshot = decode_snapshot(stored[1])
        if snapshot is None:
            return None
        if snapshot.native or (
            snapshot.native is None
            and any(r.name == "BLOB_STRING" for r in row.binary_data)
        ):
            return None
        app = cached
        if app is None:
            app = self._catalog.unloaded_application(
                app_id,
                snapshot.application_name,
                snapshot.application_version,
                snapshot.manufacturer_id,
            )
            self._app_cache[cache_key] = app
        assert self._pid is not None
        try:
            pirs, mis, coirs = _instance_refs(row, app.id)
            device = Device(
                node_id=row.id,
                name=row.name,
                product_name=row.product_name or "",
                app=app,
                individual_address=self._svc.individual_address(self._pid, row.id)
                or "",
                description=row.description,
                com_objects=snapshot.com_objects,
                parameter_instance_refs=pirs,
                module_instances=mis,
                com_object_instance_refs=coirs,
                binary_data=list(getattr(row, "binary_data", []) or []),
                visible=snapshot.visible,
                second_application=self._second_application_source(program_ref),
                plugin_baggage=self.plugin_baggage_source(program_ref),
                order_number=getattr(row, "order_number", "") or "",
            )
        except (IndexError, ValueError) as e:
            self._log.debug("device snapshot unusable", device_id=row.id, error=str(e))
            return None
        device.download_plugin_required = self._requires_download_plugin(program_ref)
        device.factory_image = self._factory_image_source(program_ref)
        device.project_code_page = self.project_code_page
        device.configuration_app = next(
            (a.name for a in self._configuration_apps() if a.applies_to(app.id)),
            None,
        )
        if state is SnapshotState.OTHER_CODE:
            with self._recheck_lock:
                self._recheck_queue[row.id] = _Recheck(
                    device=device,
                    # Copies of the rows, which a commit expires: using them on the other thread
                    # would read them again in the main thread's session.
                    inputs=replace(
                        self._device_inputs(row, app.id),
                        binary_data=tuple(
                            BinaryDataEntry.of(entry) for entry in row.binary_data
                        ),
                    ),
                    content=content,
                    source=source,
                    data=stored[1],
                    generation=self._load_generation,
                )
        return device

    def _recheck(self) -> None:
        """Evaluate the devices opened from a snapshot of other code again, in the background."""
        if self._model_snapshot:
            return
        with self._recheck_lock:
            generation = self._load_generation
            if not self._recheck_queue or self._recheck_generation == generation:
                return
            self._recheck_generation = generation
        threading.Thread(
            target=self._recheck_devices,
            args=(generation,),
            name="snapshot-recheck",
            daemon=True,
        ).start()

    def _recheck_devices(self, generation: int) -> None:
        """Evaluate the queued devices of project ``generation`` one after the other, the selected
        device first; the main thread takes the results over (see take_rechecked_devices). Each
        device waits until the user pauses: the devices are shown from their snapshots meanwhile.
        After each device it rests as long as the device took (see _RECHECK_REST)."""
        rest_until = 0.0
        while True:
            while generation == self._load_generation:
                wait = (
                    _RECHECK_IDLE_POLL
                    if self.ui_busy()
                    else min(_RECHECK_IDLE_POLL, rest_until - time.monotonic())
                )
                if wait <= 0:
                    break
                time.sleep(wait)
            with self._recheck_lock:
                if generation != self._load_generation or not self._recheck_queue:
                    if self._recheck_generation == generation:
                        self._recheck_generation = -1
                    return
                selected = self._selected_node_id
                if selected is not None and selected in self._recheck_queue:
                    job = self._recheck_queue.pop(selected)
                else:
                    job = self._recheck_queue.pop(next(iter(self._recheck_queue)))
            app = job.device.app
            assert app is not None
            device: Device | None
            started = time.monotonic()
            try:
                # As the device build: the collector would rescan the many new objects over and over.
                with gc_paused(long_lived=True):
                    device = _compute_device(job.inputs, app)
            except Exception as e:
                # Kept as opened from its snapshot; the next open tries again.
                self._log.warning(
                    "device not evaluated again",
                    device_id=job.inputs.node_id,
                    app=app.id,
                    error=f"{type(e).__name__}: {e}",
                )
                device = None
            finished = time.monotonic()
            rest_until = finished + (finished - started) * _RECHECK_REST
            with self._recheck_lock:
                if generation == self._load_generation and device is not None:
                    self._rechecked.append((job, device))

    @io_guarded(lambda: None)
    def take_rechecked_devices(self) -> None:
        """Take over the devices evaluated again in the background (main thread, every frame): a
        device whose group objects came out different replaces the one opened from its snapshot,
        and every one gets a snapshot of this code."""
        if not self._rechecked:
            return
        with self._recheck_lock:
            results, self._rechecked = self._rechecked, []
        replaced = False
        for job, device in results:
            node_id = job.inputs.node_id
            cache = self._devices_cache
            if (
                job.generation != self._load_generation
                or cache is None
                or job.device.edited_in_place
                or self._build_keys.get(node_id) != job.content
            ):
                # Changed meanwhile, and evaluated again by that change.
                continue
            index = next((i for i, d in enumerate(cache) if d is job.device), None)
            if index is None:
                continue
            assert device.app is not None
            data = encode_snapshot(
                device.app,
                device.com_objects,
                device.get_visible_com_objects(),
                native=device.native_objects is not None,
            )
            self._new_snapshots[node_id] = (snapshot_key(job.content, job.source), data)
            if data != job.data:
                # Evaluated from what was read at open: these may have been edited since, which
                # needs no new evaluation (see _reuse_device).
                device.name = job.device.name
                device.product_name = job.device.product_name
                device.description = job.device.description
                device.individual_address = job.device.individual_address
                # The project's rows in place of their copies.
                device.binary_data = job.device.binary_data
                self._log.info(
                    "device group objects changed by the new version",
                    device_id=node_id,
                    address=device.individual_address,
                )
                self._prepare_calculation(device)
                cache[index] = device
                self._object_index = None
                replaced = True
        self._store_snapshots()
        if replaced:
            self._bump(structural=False)

    def _evaluate_device(self, row: Any) -> Device | None:
        try:
            app = self._resolve_app(
                row.hardware2program_ref_id,
                getattr(row, "application_program_ref_id", None),
            )
        except Exception as e:
            # A broken/unsupported .knxprod (bad application XML) must not abort loading the whole
            # project — report it in the log and skip just this device.
            self._log.error(
                "failed to load device application (broken product data?)",
                device_id=row.id,
                name=row.name,
                program=row.hardware2program_ref_id,
                error=f"{type(e).__name__}: {e}",
            )
            return None
        if app is None:
            if self._without_application(row.hardware2program_ref_id):
                return self._build_device_without_application(row)
            self._log.warning(
                "skipping device: application not found",
                device_id=row.id,
                program=row.hardware2program_ref_id,
            )
            return None
        assert self._pid is not None
        try:
            # A legacy/static application (no <Dynamic> section) resolves fine but has no editable
            # parameter UI - the device shows up, just with an empty parameter tree (issue #51).
            # Accessing app.program here also forces the lazy parse; a failure (e.g. a shared
            # application whose archive is missing) is caught below and reported as this one device
            # being unloadable, not propagated so it aborts the whole project build.
            if getattr(app.program, "dynamic", None) is None:
                self._log.debug(
                    "device application has no dynamic parameter UI (legacy/static application)",
                    device_id=row.id,
                    app=app.id,
                )
            # A device that is shown would be evaluated again at once.
            shown = self._shown_in_editor(row.id, app)
            device = _compute_device(
                self._device_inputs(row, app.id), app, release=not shown
            )
            if shown and device.evaluated:
                self._note_dynamic_ui_use(device)
            self._build_keys[row.id] = _device_source_key(row)
            return device
        except Exception as e:
            # Building the device (evaluating its dynamic UI from the .knxprod) failed — log the
            # product/device and skip it rather than crashing the editor.
            self._log.error(
                "failed to build device from product data",
                device_id=row.id,
                name=row.name,
                program=row.hardware2program_ref_id,
                error=f"{type(e).__name__}: {e}",
            )
            return None

    def _device_inputs(
        self, row: Any, app_program_id: str, individual_address: str | None = None
    ) -> _DeviceInputs:
        """What the device of ``row`` is evaluated from besides its application. With
        ``individual_address`` it is a row read elsewhere (a project compared on another thread):
        nothing is read from the open project or the catalog then, and the product's download
        plugin, factory image and configuration app are left out."""
        pirs, mis, coirs = _instance_refs(row, app_program_id)
        compared = individual_address is not None
        if individual_address is None:
            assert self._pid is not None
            individual_address = self._svc.individual_address(self._pid, row.id) or ""
        program_ref = row.hardware2program_ref_id
        return _DeviceInputs(
            node_id=row.id,
            name=row.name,
            product_name=row.product_name or "",
            description=row.description,
            individual_address=individual_address,
            parameter_instance_refs=pirs,
            module_instances=mis,
            com_object_instance_refs=coirs,
            download_plugin_required=not compared
            and self._requires_download_plugin(program_ref),
            binary_data=tuple(getattr(row, "binary_data", []) or []),
            factory_image=None if compared else self._factory_image_source(program_ref),
            second_application=None
            if compared
            else self._second_application_source(program_ref),
            plugin_baggage=None
            if compared
            else self.plugin_baggage_source(program_ref),
            order_number=getattr(row, "order_number", "") or "",
            project_code_page=None if compared else self.project_code_page,
            configuration_app=None
            if compared
            else next(
                (
                    a.name
                    for a in self._configuration_apps()
                    if a.applies_to(app_program_id)
                ),
                None,
            ),
            com_objects=tuple(
                _ComObjectOverrides(
                    ref=_qualified_com_object_ref(co_row, app_program_id),
                    db_id=co_row.id,
                    text=co_row.text_override,
                    function_text=co_row.function_text_override,
                    description=co_row.description_override,
                    datapoint_type=co_row.datapoint_type_override,
                    priority=co_row.priority,
                )
                for co_row in row.com_objects
            ),
        )

    def _without_application(self, program_ref: str | None) -> bool:
        """Whether the product of ``program_ref`` has no application program at all."""
        return program_ref is not None and self._catalog.is_program_without_application(
            program_ref
        )

    def _build_device_without_application(self, row: Any) -> Device:
        """A device of a product without an application program (e.g. a power supply): no
        parameters and no group objects, only its name, address and description."""
        assert self._pid is not None
        device = Device(
            node_id=row.id,
            name=row.name,
            product_name=row.product_name or "",
            app=None,
            individual_address=self._svc.individual_address(self._pid, row.id) or "",
            description=row.description,
        )
        self._build_keys[row.id] = _device_source_key(row)
        return device

    def _reuse_device(self, row: Any, previous: dict[int, Device]) -> Device | None:
        """The already built device for ``row`` if it was not changed in place and nothing it was
        built from has changed since.

        Only its name, description and individual address are refreshed then. Rebuilding every
        device after e.g. an address change would load every application again."""
        old = previous.get(row.id)
        # Where _resolve_app keeps it.
        app = self._app_cache.get(
            row.hardware2program_ref_id or ""
        ) or self._app_cache.get(row.application_program_ref_id or "")
        if (
            old is None
            or old.edited_in_place
            or old.app is not app
            or self._build_keys.get(row.id) != _device_source_key(row)
            # Rows stored anew by an undo and a redo: the device holds the ones before.
            or list(old.binary_data) != list(row.binary_data)
        ):
            return None
        assert self._pid is not None
        old.name = row.name
        old.product_name = row.product_name or ""
        old.description = row.description
        old.individual_address = self._svc.individual_address(self._pid, row.id) or ""
        return old

    @property
    @io_guarded(list)
    def devices(self) -> list[Device]:
        if self._devices_cache is None or self._devices_cache_version != self._version:
            # Built from the stored values: those a calculation anew changed are stored first.
            self._store_calculated(refresh=False)
            previous = {d.node_id: d for d in self._devices_cache or []}
            devices: list[Device] = []
            unloaded: list[UnloadedDevice] = []
            if self._pid is not None:
                # Grouped by program, so the devices to evaluate need each application loaded once
                # (only the most recently used ones stay in memory).
                rows = sorted(
                    self._svc.devices(self._pid, with_contents=True),
                    key=lambda r: (r.hardware2program_ref_id or "", r.id),
                )
                total = len(rows)
                report = self.build_progress
                cancelled = self.build_cancelled
                started = time.monotonic()
                self._log.debug("building devices", total=total)
                # Building creates millions of long-lived objects; the cyclic garbage collector would
                # rescan all of them over and over, which dominates the load time.
                # Only the first build leaves them out of the later collections: a rebuild after
                # an edit would leave out what it replaces too, whose cycles then stay.
                first_build = self._devices_cache is None
                with gc_paused(long_lived=first_build and not self._model_snapshot):
                    for i, row in enumerate(rows, start=1):
                        if cancelled is not None and cancelled():
                            self._log.info("device build cancelled", built=i - 1)
                            raise BuildCancelled
                        device = self._reuse_device(
                            row, previous
                        ) or self._build_device(row)
                        if device is None:
                            unloaded.append(
                                UnloadedDevice(
                                    node_id=row.id,
                                    name=row.name or "",
                                    product_name=row.product_name or "",
                                    individual_address=self._svc.individual_address(
                                        self._pid, row.id
                                    )
                                    or "",
                                    program_ref=row.hardware2program_ref_id,
                                    description=row.description or "",
                                )
                            )
                        else:
                            if row.id in previous:
                                self._keep_rejected_inputs(previous[row.id], device)
                            devices.append(device)
                            # Verbose per-device trace: the build is otherwise a silent gap
                            # between "opening project" and "project opened".
                            self._log.debug(
                                "built device",
                                index=i,
                                total=total,
                                device_id=row.id,
                                address=device.individual_address,
                                name=device.name,
                            )
                        if report is not None:
                            label = (
                                device_label(device)
                                if device is not None
                                else (row.name or "")
                            )
                            report(i, total, label)
                self._store_snapshots()
                self._recheck()
                self._log.info(
                    "devices built",
                    built=len(devices),
                    skipped=total - len(devices),
                    seconds=round(time.monotonic() - started, 2),
                )
            devices.sort(key=lambda d: (address_order(d.individual_address), d.node_id))
            unloaded.sort(
                key=lambda d: (address_order(d.individual_address), d.node_id)
            )
            self._devices_cache = devices
            self._object_index = None
            reused = {id(d) for d in devices}
            for old in previous.values():
                if id(old) not in reused:
                    self._forget_replaced(old)
            self._unloaded_devices = unloaded
            self._devices_cache_version = self._version
        return self._devices_cache

    @property
    def unloaded_devices(self) -> list[UnloadedDevice]:
        """Project devices whose application could not be loaded, shown without parameters."""
        _ = self.devices
        return self._unloaded_devices

    def application_ready(self, device: Device) -> bool:
        """Whether the parameters of ``device`` can be shown. If not, its application is loaded
        and its parameters are evaluated in the background and this answers ``False`` until they
        are (see DeviceLoader); a device restored from its snapshot loads its application only
        when it is used."""
        app = device.app
        if app is None or device.parameters_ready:
            return True
        with self._loading_lock:
            # Not once another load of it worked: its devices are then shown as any other.
            failed = app.id in self._failed_loads and not app.loaded
            generation = self._load_generation
        if not failed:
            return self._device_loader.ready(
                device, lambda: self._load_application(app, generation)
            )
        if app.id not in self._handled_failures:
            # Build its devices again from their application, which reports them as not
            # loadable, as a project open without snapshots does. Drop every cached wrapper for
            # this application id, not just this instance: two hardware programs can resolve to the
            # same application through separate wrappers, and the sibling would otherwise stay
            # cached and never rebuild (stuck on "Loading application program…").
            self._handled_failures.add(app.id)
            for key, cached in list(self._app_cache.items()):
                if cached.id == app.id:
                    del self._app_cache[key]
            self._bump()
        return False

    def _load_application(self, app: Application, generation: int) -> bool:
        """Load ``app`` (any thread); whether it could be loaded."""
        try:
            app.resolved()
        except Exception as e:
            self._log.error(
                "failed to load device application (broken product data?)",
                app=app.id,
                error=f"{type(e).__name__}: {e}",
            )
            with self._loading_lock:
                # A load started for an earlier project must not write into the current one.
                if generation == self._load_generation:
                    self._failed_loads.add(app.id)
            return False
        return True

    def find_device_by_node_id(self, node_id: int) -> Device | None:
        return next((d for d in self.devices if d.node_id == node_id), None)

    def device_app_version(self, node_id: int) -> str:
        """The device's application program version as ``major.minor``, empty when unknown."""
        device = self.find_device_by_node_id(node_id)
        return device_app_version_text(device) if device is not None else ""

    def device_product(self, node_id: int) -> tuple[str, str, str]:
        """``(manufacturer, product, hardware)`` of a device, empty strings when unknown."""
        device = self.get_device_info(node_id)
        if device is None:
            return ("", "", "")
        return (device.manufacturer_name, device.product_name, device.hardware_name)

    def find_device_by_address(self, address: str) -> Device | None:
        return next((d for d in self.devices if d.individual_address == address), None)

    @io_guarded(list)
    def _grouped_addresses(self) -> list[tuple[int, "CoreGroupAddressInfo"]]:
        """The one read of all group addresses for their list and their tree: the same list until
        a write to the project that can change them (see ``address_writes``), a structural change
        or a change of the catalog, whose products count for what is secured."""
        if self._pid is None:
            return []
        products = (self._structure, self._catalog.generation)
        stamp = (*products, self._svc.address_writes(self._pid))
        if self._grouped is None or self._grouped[0] != stamp:
            if self._grouped is not None and self._grouped[0][:2] != products:
                # What is secured is only decided again after a write, not for other products.
                self._svc.set_security_context(self._pid, _ProductSecurity(self))
            self._grouped = (stamp, self._svc.grouped_addresses(self._pid))
        return self._grouped[1]

    def _device_differences(
        self,
        mine: "tuple[ProjectRead, DeviceSnap]",
        theirs: "tuple[ProjectRead, DeviceSnap]",
        resolve_app: "Callable[[str | None, str | None], Application | None]",
    ) -> "list[DetailRow]":
        """The parameters and group objects in which a device differs between two projects,
        each given as (project, device), as Compare Devices shows them; none when either device
        cannot be built from its application."""
        from editor_gui.plugins.project.device_diff import (
            DeviceSnapshot,
            diff_devices,
            snapshot_device,
        )
        from editor_gui.plugins.project.project_diff import DetailRow

        def snapshot(read: "ProjectRead", snap: "DeviceSnap") -> DeviceSnapshot | None:
            row = read.rows[snap.id]
            app = resolve_app(
                row.hardware2program_ref_id,
                getattr(row, "application_program_ref_id", None),
            )
            if app is None:
                return None
            # Its evaluator is kept for reading the parameters: released, it would be built and
            # evaluated a second time.
            device = _compute_device(
                self._device_inputs(row, app.id, individual_address=snap.ia),
                app,
                release=False,
            )
            try:
                return snapshot_device(device, read.links_of, read.address)
            finally:
                device.release_dynamic_ui()

        a = snapshot(*mine)
        b = snapshot(*theirs)
        if a is None or b is None:
            return []
        result = diff_devices(a, b)
        return [
            DetailRow(section, r.label, r.kind, r.a, r.b)
            for section, section_rows in (
                ("parameter", result.parameters),
                ("group_object", result.com_objects),
            )
            for r in section_rows
            if r.kind != "same"
        ]

    def _committed_device(self, row: Any) -> Device | None:
        """A private device evaluated from ``row``'s stored values, for a reader that must not
        use the live one (its evaluator belongs to a running button script)."""
        try:
            app = self._resolve_app(
                row.hardware2program_ref_id,
                getattr(row, "application_program_ref_id", None),
            )
            if app is None:
                return None
            return _compute_device(self._device_inputs(row, app.id), app)
        except Exception as e:
            self._log.warning(
                "device not evaluated for the export",
                device_id=row.id,
                error=f"{type(e).__name__}: {e}",
            )
            return None

    def _export_tree_rows(self) -> list[TreeRow]:
        with self._io_lock:
            if self._pid is None:
                return []
            return [
                (row.id, row.group_object_tree, list(row.com_objects))
                for row in self._svc.devices(self._pid)
            ]

    def _retain_tree_evaluator(self, device_id: int) -> bool:
        return device_id in self._selected_node_ids or device_id in self._dynui_lru

    def find_or_create_segment_for_address(
        self, individual_address: str, hardware2program_ref_id: str | None = None
    ) -> int | None:
        """Return the segment id for an address' area/line, creating them if absent.

        A fresh project only has area/line ``0.0``; recovering a device at e.g.
        ``1.1.5`` needs that area and line to exist first, otherwise setting the
        address silently fails. Parses ``area.line.device``: the device always goes on
        the line of its address, which is created when missing.

        With ``hardware2program_ref_id``, the segment suits the media the device's
        hardware supports: a new line gets such a medium (TP when the device supports
        it), an empty line of another medium is changed to it, and on a line with
        devices a sub-segment of a suitable medium is used, and added when the line has
        none and allows one. Otherwise it is the line's main segment, and adding a device
        it does not fit is refused as before. Raises ``MediumError`` for a medium the
        rules of the topology refuse."""
        if self._pid is None:
            return None
        try:
            area_num, line_num, _device = (
                int(part) for part in individual_address.split(".")
            )
        except ValueError:
            return None
        media = self._device_media(hardware2program_ref_id)
        preferred = _preferred_medium(media) if media else None
        topo = self._svc.topology(self._pid, _INSTALLATION)
        area = next((a for a in topo.areas if a.address == area_num), None)
        if area is None:
            self._svc.create_area(self._pid, _INSTALLATION, area_num, "")
            topo = self._svc.topology(self._pid, _INSTALLATION)
            area = next((a for a in topo.areas if a.address == area_num), None)
        if area is None:
            return None
        line = next((line for line in area.lines if line.address == line_num), None)
        if line is None:
            self._svc.create_line(
                self._pid, area.id, line_num, "", medium_type=preferred
            )
        elif preferred is not None and line.segments:
            main = min(line.segments, key=lambda s: (s.number, s.id))
            empty = not any(segment.devices for segment in line.segments)
            if empty and not device_fits(main.medium_type, media):
                self.set_line_medium(line.id, preferred)
        topo = self._svc.topology(self._pid, _INSTALLATION)
        area = next((a for a in topo.areas if a.address == area_num), None)
        line = (
            next((line for line in area.lines if line.address == line_num), None)
            if area is not None
            else None
        )
        if line is None or not line.segments:
            return None
        self._bump()
        segments = sorted(line.segments, key=lambda s: (s.number, s.id))
        if media:
            fitting = next(
                (s for s in segments if device_fits(s.medium_type, media)), None
            )
            if fitting is not None:
                return fitting.id
            # A line with devices keeps its medium: a sub-segment of a medium the device
            # supports, where the line allows one (e.g. RF devices behind a media coupler
            # on a TP line).
            allowed = [
                m for m in sub_segment_media(segments[0].medium_type) if m in media
            ]
            if allowed:
                return self.add_segment(
                    line.id, medium_type=_preferred_medium(set(allowed))
                )
        return segments[0].id

    def _device_media(self, hardware2program_ref_id: str | None) -> set[str]:
        """The media a device's hardware supports; empty when the catalog lacks the program,
        lists no media for it, or it is a coupler (whose placement the coupler rules
        decide)."""
        if not hardware2program_ref_id:
            return set()
        profile = self._catalog.program_media(hardware2program_ref_id)
        if profile is None:
            return set()
        media, coupler = profile
        return set() if coupler else set(media)

    def _initial_rows(
        self, name: str, app: Application, parameters: list[tuple[str, str]] | None
    ) -> tuple[list[tuple[str, str]], list[ComObject]]:
        """The module instances and active group objects of a new device of ``app`` with
        ``parameters``."""
        init_device = self._initial_device(name, app, parameters)
        module_instances = init_device.get_module_instances()
        com_objects = list(init_device.com_objects)
        init_device.release_dynamic_ui()
        return module_instances, com_objects

    def _initial_device(
        self, name: str, app: Application, parameters: list[tuple[str, str]] | None
    ) -> Device:
        """A new device of ``app`` with ``parameters``, its module instances materialized."""
        pirs = _parameter_instance_refs(parameters)
        # A module-scoped parameter override (…_M-100_MI-1_P-…) only routes into its module scope
        # once that scope has been materialized — building with parameter_instance_refs alone leaves
        # module channels on their raw application default, so the override is silently ignored and
        # the persisted com-object set is stale (its refs no longer exist once the override applies,
        # so _build_device prunes those channels on reload). Discover the module instances from a
        # first build, then rebuild with them so overrides take effect and the persisted set is
        # symmetric with _build_device. Non-module devices see an empty list and skip the second pass.
        probe = Device(
            node_id=0,
            name=name,
            app=app,
            individual_address="",
            parameter_instance_refs=pirs,
        )
        module_instances = probe.get_module_instances()
        if module_instances and parameters:
            from xknxeditor.namespaces.intermediate.module_instance_t import (
                ModuleInstance as _MI,
            )

            # Drop the probe's heavy DynamicUI before building the second one, so peak memory holds
            # one evaluator, not two.
            probe.release_dynamic_ui()
            init_device = Device(
                node_id=0,
                name=name,
                app=app,
                individual_address="",
                parameter_instance_refs=pirs,
                module_instances=[
                    _MI(id=instance_id, ref_id=ref_id)
                    for instance_id, ref_id in module_instances
                ],
            )
            return init_device
        return probe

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
    ) -> int | None:
        """Add a device. A device that supports KNX Data Secure is commissioned securely by
        default when the project has a password (``secure_commissioning`` ``None``); ``True``
        activates it (the project needs a password, ``ProjectPasswordRequired`` otherwise),
        ``False`` adds it commissioned in the clear. The device gets the additional individual
        addresses its application has (its tunnelling addresses), the highest free ones of the
        line, unless ``with_additional_addresses`` is off; when the line has too few free, it is
        added without them, or with ``require_additional_addresses`` not at all
        (``AdditionalAddressError``). A device added to the space ``space_id`` goes on the
        space's Current Line when no ``segment_id`` is given, in the same undo step. Without
        ``address`` it gets the next free one of the line (a coupler x.y.0 when that is free, see
        :meth:`_starts_at_zero`), none with ``no_address``;
        ``unassigned`` adds it on no line, as does a project without lines. Raises
        ``MediumError`` when the device's hardware does not support the medium of the segment
        (not with ``check_medium`` off).
        ``copied`` is what a copy has from its source. ``app`` is ``None`` for a product without an
        application program (e.g. a power supply): the device has its name and address only.
        Refused (``None``) when the device is a coupler that would make the security tables of
        another one larger than its application allows."""
        if self._pid is None:
            return None
        if app is None or not app.facts.is_secure_enabled:
            secure_commissioning = False
        elif secure_commissioning is None:
            secure_commissioning = self.project_password is not None
        product = product or DeviceProduct()
        copied = copied or CopiedData()
        if unassigned:
            segment_id, address, no_address = None, None, True
        else:
            if segment_id is None and space_id is not None:
                segment_id = self._svc.current_line_segment(self._pid, space_id)
            if segment_id is None:
                segment_id = self._default_device_segment_id()
            if segment_id is None:
                # The project has no line: the device goes on none, as an unassigned one.
                address = None
            elif check_medium:
                self.check_device_medium(
                    hardware2program_ref_id,
                    segment_id,
                    name
                    or product.product_name
                    or (app.name if app is not None else ""),
                )
        if address is None and not no_address and segment_id is not None:
            # Assign the next free individual address on the target line (standard behaviour), instead of
            # leaving the device address-less. Editable afterwards in Configure. If the line is full,
            # fall back to no address rather than failing the add.
            try:
                address = self._svc.next_free_individual_address_for_segment(
                    self._pid,
                    segment_id,
                    coupler=self._starts_at_zero(hardware2program_ref_id, segment_id),
                )
            except ValueError:
                address = None
        module_instances, init_objects = (
            self._initial_rows(name, app, parameters) if app is not None else ([], [])
        )
        com_objects: list[tuple[str, str | None]] = [
            (co.id, None) for co in init_objects
        ]
        pid = self._pid

        def add(additional: int) -> int:
            return self._svc.add_device(
                pid,
                segment_id,
                product_ref_id,
                name=name,
                address=address,
                hardware2program_ref_id=hardware2program_ref_id,
                application_program_ref_id=app.id if app is not None else None,
                addin_data=addin_data,
                parameters=parameters or None,
                com_objects=com_objects,
                module_instances=module_instances if module_instances else None,
                product_name=product.product_name,
                hardware_name=product.hardware_name,
                order_number=product.order_number,
                manufacturer_name=product.manufacturer_name,
                secure_commissioning=secure_commissioning,
                additional_addresses=additional,
                additional_texts=copied.additional_texts,
                channel_instances=copied.channel_instances,
                space_id=space_id,
            )

        additional = (
            app.facts.additional_addresses_count or 0
            if app is not None and with_additional_addresses
            else 0
        )
        has_texts = any(any(texts.values()) for texts in copied.additional_texts)
        # On no line they have no addresses yet: only the texts of a copy are kept.
        if address is None and not (segment_id is None and has_texts):
            additional = 0

        def add_with_addresses() -> int | None:
            try:
                return add(additional)
            except AdditionalAddressError as exc:
                if require_additional_addresses:
                    raise
                self._log.warning(
                    "device added without its additional addresses",
                    count=additional,
                    error=str(exc),
                )
                return add(0)

        def add_with_room() -> int | None:
            # Its additional addresses are in no table: they have no group address yet.
            if self._can_feed_segment(
                hardware2program_ref_id, address
            ) and self._place_full(functools.partial(add, 0)):
                return None
            return add_with_addresses()

        # A new coupler can be the Security Proxy of the devices already on its line.
        device_id = self._checked_steps(add_with_room, None)
        if device_id is None:
            return None
        if copied.ip_config:
            self._svc.set_fields(
                pid, [["device", device_id, {"ip_config": copied.ip_config}]]
            )
        if secure_commissioning and app is not None:
            self._ensure_ip_secrets(device_id, app, hardware2program_ref_id)
        if hardware2program_ref_id is not None and app is not None:
            self._app_cache[hardware2program_ref_id] = app
        self._bump()
        return device_id

    def add_same_devices(
        self,
        count: int,
        label: Callable[[int], str],
        *,
        product_ref_id: str,
        hardware2program_ref_id: str | None,
        app: Application | None,
        product: DeviceProduct,
        secure_commissioning: bool | None = None,
        space_id: int | None = None,
        segment_id: int | None = None,
    ) -> AddedDevices:
        """Add ``count`` devices of one product as :meth:`add_device` adds one, all on the same
        line, in one undo step named ``label(number added)``. The first one that is refused, or
        that would get no individual address as the line is full, ends it; the ones before it
        stay. Raises ``MediumError`` as :meth:`add_device`, nothing is added then."""
        added: list[int] = []
        if self._pid is None:
            return AddedDevices(added)
        segment_id = self._segment_for_new_device(segment_id, space_id)
        # The reason of a refusal is returned with the number, not shown on its own.
        token = raise_on_refusal.set(True)
        try:
            with self.one_undo_step(lambda: label(len(added)), atomic=True):
                for _ in range(count):
                    if self._line_full(segment_id, hardware2program_ref_id):
                        return AddedDevices(added, line_full=True)
                    try:
                        node_id = self.add_device(
                            product_ref_id,
                            hardware2program_ref_id=hardware2program_ref_id,
                            name="",
                            app=app,
                            product=product,
                            secure_commissioning=secure_commissioning,
                            space_id=space_id,
                            segment_id=segment_id,
                        )
                    except MediumError:
                        # The same for every device: the first one is refused already.
                        raise
                    except ValueError as exc:
                        return AddedDevices(added, refused=str(exc))
                    if node_id is None:
                        break
                    added.append(node_id)
        finally:
            raise_on_refusal.reset(token)
        return AddedDevices(added)

    def _segment_for_new_device(
        self, segment_id: int | None, space_id: int | None
    ) -> int | None:
        """The segment :meth:`add_device` puts a device on: the one given, else the Current Line
        of its space, else the default one."""
        if segment_id is None and space_id is not None and self._pid is not None:
            segment_id = self._svc.current_line_segment(self._pid, space_id)
        return self._default_device_segment_id() if segment_id is None else segment_id

    def _line_full(
        self, segment_id: int | None, hardware2program_ref_id: str | None
    ) -> bool:
        """Whether a new device on ``segment_id`` finds no free individual address."""
        if self._pid is None or segment_id is None:
            return False
        try:
            self._svc.next_free_individual_address_for_segment(
                self._pid,
                segment_id,
                coupler=self._starts_at_zero(hardware2program_ref_id, segment_id),
            )
        except ValueError:
            return True
        return False

    def set_param(self, device: Device, param_id: str, value: str) -> None:
        """A user edit of one parameter; raises ``ValueError`` when it is rejected."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        # One undo takes back the edit together with the inputs accepted because of it.
        with self.one_undo_step(structural=False):
            self._submit_input(device, param_id, value)
            self._retry_rejected_inputs(device.node_id)

    def _submit_input(self, device: Device, param_id: str, value: str) -> None:
        """Make a user edit of one parameter, or keep its input for the red field when it is
        rejected (raises ``ValueError``)."""
        # Two fields can change in one frame (typing in one, then clicking the arrow of another):
        # the first edit has built the device again, with the group objects it now has.
        device = self.find_device_by_node_id(device.node_id) or device
        self._log.debug(
            "param clicked",
            device=device.node_id,
            param=param_id,
            old=device.get_param_value(param_id),
            new=value,
        )
        try:
            self.edit_params(device, [(param_id, value)], mode="edit")
        except ValueError as exc:
            from editor_gui.native_pages import NativeConfirmationRequired

            if isinstance(exc, NativeConfirmationRequired):
                raise
            # One of several devices may not show the parameter: it has no field for the input.
            if self._shows_parameter(device, param_id):
                device.param_errors[param_id] = rejection_text(exc)
                device.param_inputs[param_id] = value
            raise
        device.param_errors.pop(param_id, None)
        device.param_inputs.pop(param_id, None)
        self._log_param_tree(device, param_id)

    def set_param_in_channels(
        self, device: Device, param_id: str, value: str
    ) -> ChannelEdit[None] | None:
        """Set a GUI field across its channels and retain per-field rejection feedback. ``None``
        when the device cannot be edited now."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return None
        with self.one_undo_step(atomic=True, structural=False):
            edit = self.edit_param_in_channels(
                device, param_id, value, self._submit_input, self._submit_input
            )
            self._retry_rejected_inputs(device.node_id)
        for target, _, error in edit.rejected:
            self._log.warning(
                "parameter change in another channel rejected",
                device=device.node_id,
                param=target,
                error=error,
            )
        return edit

    def edit_param_in_channels[PrimaryResult](
        self,
        device: Device,
        param_id: str,
        value: str,
        edit_primary: Callable[[Device, str, str], PrimaryResult],
        edit_peer: Callable[[Device, str, str], None],
    ) -> ChannelEdit[PrimaryResult]:
        """Edit the primary field and its original peers in one undo step.

        The peers are the same parameter in the other channels (see ``find_channel_targets``).
        Two or more are set with one edit when they can be edited and take the value.
        ``edit_peer`` edits them one by one otherwise, so it must check no more than that.
        A primary failure or a native confirmation request aborts the whole operation.
        """
        from editor_gui.native_pages import NativeConfirmationRequired

        dyn = device.dynamic_ui
        found = (
            find_channel_targets(device.get_ui(), param_id, dyn)
            if dyn is not None
            else ChannelTargets({}, [])
        )
        applied: list[str] = []
        rejected: list[tuple[str, str, str]] = []
        # Not structural: each edit builds its device again, and no other one changes.
        with self.one_undo_step(atomic=True, structural=False):
            result = edit_primary(device, param_id, value)
            if self._edit_peers_together(device.node_id, list(found.targets), value):
                return ChannelEdit(result, list(found.targets), found.skipped, [])
            for target, channel in found.targets.items():
                # A change of the com-object set rebuilds the device.
                current = self.find_device_by_node_id(device.node_id) or device
                try:
                    edit_peer(current, target, value)
                except NativeConfirmationRequired:
                    raise
                except ValueError as exc:
                    rejected.append((target, channel, str(exc)))
                else:
                    applied.append(target)
        return ChannelEdit(result, applied, found.skipped, rejected)

    def _edit_peers_together(
        self, node_id: int, targets: list[str], value: str
    ) -> bool:
        """Set ``value`` in all ``targets`` of a device with one edit: each edit evaluates and
        builds the whole device again, which adds up to seconds for the channels of a large one.
        ``False`` when that is not possible and nothing was changed, as when one of them does not
        take the value: they are then edited one by one, which tells which."""
        from editor_gui.native_pages import native_pages

        device = self.find_device_by_node_id(node_id)
        if device is None or device.app is None or len(targets) < 2:
            return False
        if native_pages(device.app.id) is not None:
            return False  # its edits have rules of their own and can ask the user
        editable = {
            p.ref_id
            for p in flatten_parameters(device.get_ui())
            if p.access is Access.READ_WRITE
        }
        if not editable.issuperset(targets):
            return False
        edits = [(ref_id, value) for ref_id in targets]
        try:
            self.edit_params(device, edits, mode="edit", together=True)
        except ValueError as exc:
            self._log.debug("channels are edited one by one", reason=str(exc))
            return False
        for ref_id in targets:
            device.param_errors.pop(ref_id, None)
            device.param_inputs.pop(ref_id, None)
        return True

    @staticmethod
    def _shows_parameter(device: Device, ref_id: str) -> bool:
        dyn = device.dynamic_ui
        return dyn is not None and ref_id in dyn.active_parameter_ref_ids()

    def _retry_rejected_inputs(self, node_id: int) -> None:
        """Submit the inputs still shown in rejected fields again, as after every edit."""
        from editor_gui.native_pages import (
            NativeConfirmationRequired,
            unconfirmed_native_changes,
        )

        device = self.find_device_by_node_id(node_id)
        for ref_id, value in list(device.param_inputs.items()) if device else ():
            # Each accepted edit builds the device again, with the group objects it now has.
            device = self.find_device_by_node_id(node_id)
            if device is None or ref_id not in device.param_inputs:
                continue  # an input accepted before it set this parameter
            try:
                if self._shows_parameter(device, ref_id):
                    with unconfirmed_native_changes():
                        self.edit_params(device, [(ref_id, value)], mode="edit")
            except NativeConfirmationRequired:
                pass  # the field cannot ask: its value has to be entered again
            except ValueError as exc:
                device.param_errors[ref_id] = rejection_text(exc)
                continue
            # Accepted, or of a parameter that is no longer shown.
            device.param_errors.pop(ref_id, None)
            device.param_inputs.pop(ref_id, None)

    def _forget_rejected_inputs(self, node_ids: Collection[int]) -> None:
        """Forget the rejected inputs of devices whose parameters an undo, a redo or a jump in
        the history sets: they were entered for other values."""
        for device in self._devices_cache or []:
            if device.node_id in node_ids:
                device.param_errors.clear()
                device.param_inputs.clear()

    @staticmethod
    def _forget_replaced_inputs(device: Device, changes: "ChangeSet") -> None:
        """After stored ``changes``, forget the rejected inputs of the changed parameters, which
        would replace the new values when submitted again, and the messages of buttons."""
        for ref_id in changes:
            device.param_inputs.pop(ref_id, None)
        for ref_id in device.param_errors.keys() - device.param_inputs.keys():
            del device.param_errors[ref_id]

    def param_error(self, node_id: int, param_id: str) -> str | None:
        """The message of the last rejected edit of a parameter, until it is edited again."""
        device = self.find_device_by_node_id(node_id)
        return None if device is None else device.param_errors.get(param_id)

    def edit_params(
        self,
        device: Device,
        edits: list[tuple[str, str]],
        *,
        mode: ParamMode = "edit",
        label: str | None = None,
        skip_invalid: bool = False,
        together: bool = False,
    ) -> "ChangeSet":
        """Apply parameter edits to a live device and persist them, including calculated values
        and the com-object changes they cause, as one undo step. ``together``: edits that do not
        depend on each other, evaluated once (see ``DynamicUI.edit_parameters``)."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return {}
        old_active = (
            device.active_parameter_driven_com_object_ref_ids()
            if self._co_reconcile_enabled
            else set[str]()
        )
        # Read before the edit: a channel that gets another function is not shown until its group
        # objects are stored.
        ui = device.get_ui() if label is None else None
        if mode == "raw":
            changes: ChangeSet = {
                ref_id: (device.get_param_value(ref_id), value)
                for ref_id, value in edits
            }
            device.apply_param_values(dict(edits))
        else:
            changes = device.change_param_values(
                edits,
                validate=mode == "edit",
                skip_invalid=skip_invalid,
                together=together,
            )
        try:
            from editor_gui.native_pages import (
                NativeConfirmationRequired,
                native_changes_confirmed,
                native_pages,
            )

            pages = native_pages(device.app.id if device.app else None)
            if pages is not None and not native_changes_confirmed():
                target = device.active_parameter_driven_com_object_ref_ids()
                assert device.dynamic_ui is not None
                message = pages.change_confirmation(
                    device.dynamic_ui,
                    changes,
                    bool(self._removed_links(device, target)),
                )
                if message:
                    raise NativeConfirmationRequired(message)
            self._persist_param_changes(device, changes, old_active, label=label, ui=ui)
        except Exception:
            device.apply_param_values({ref: old for ref, (old, _) in changes.items()})
            self._refresh_device(device.node_id)
            raise
        return changes

    def recalculate_params(
        self, node_id: int, ref_ids: list[str], *, stored: bool = False
    ) -> "ChangeSet":
        """Run and persist the calculations depending on ``ref_ids`` (``stored``: values read
        from the device, see ``DynamicUI.recalculate``)."""
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None or self._edit_blocked(node_id):
            return {}
        old_active = (
            device.active_parameter_driven_com_object_ref_ids()
            if self._co_reconcile_enabled
            else set[str]()
        )
        changes = device.recalculate_params(ref_ids, stored=stored)
        self.commit_param_changes(device, changes, old_active)
        return changes

    def parameter_driven_com_objects(self, device: Device) -> set[str]:
        """The active com-object set a later :meth:`commit_param_changes` diffs against."""
        if not self._co_reconcile_enabled:
            return set[str]()
        return device.active_parameter_driven_com_object_ref_ids()

    def persist_script_changes(
        self,
        node_id: int,
        changes: "ChangeSet",
        label: str | None,
        *,
        generation: int | None = None,
        app_id: str | None = None,
    ) -> bool:
        """Store values a running parameter script already applied to its locked device; whether
        they are stored now.

        ``generation`` is the project session (:attr:`download_generation`) captured when the
        operation started; a mismatch means the project was closed or replaced while the operation
        ran, so the write is dropped rather than applied to the wrong project. So it is when the
        device was deleted or no longer has the application ``app_id``."""
        if generation is not None and generation != self._download_generation:
            self._log.warning(
                "dropping script changes for a project that is no longer open",
                node_id=node_id,
            )
            return False
        values = [(ref, new) for ref, (_, new) in changes.items() if new is not None]
        if self._pid is None:
            return False
        device = self.find_device_by_node_id(node_id)
        if app_id is not None and (
            device is None or device.app is None or device.app.id != app_id
        ):
            self._log.warning(
                "dropping script changes for a device that was changed meanwhile",
                node_id=node_id,
            )
            return False
        if not values:
            return True
        self._svc.set_parameters(
            self._pid,
            node_id,
            values,
            label=label,
            binary_data=self._synced_binary_data(device, dict(values))
            if device
            else None,
        )
        if device is not None:
            self._forget_replaced_inputs(device, changes)
        self._bump(structural=False)
        return True

    def finish_script_changes(
        self, node_id: int, old_active: set[str], *, generation: int | None = None
    ) -> None:
        """After a parameter script: reconcile com-objects and rebuild the device from the project."""
        if generation is not None and generation != self._download_generation:
            return
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None or device.app is None:
            return
        target, new_instances, ended_instances = self._com_object_changes(
            device, old_active
        )
        if target is not None or new_instances or ended_instances:
            self._svc.set_parameters(
                self._pid,
                node_id,
                [],
                com_object_target=None
                if target is None
                else [(r, None) for r in sorted(target)],
                app_program_id=device.app.id,
                module_instances=new_instances,
                removed_module_instances=ended_instances,
            )
        self._refresh_device(node_id)
        self._bump(structural=False)

    def commit_param_changes(
        self,
        device: Device,
        changes: "ChangeSet",
        old_active: set[str],
        *,
        label: str | None = None,
    ) -> None:
        """Persist changes already applied to the live device as one undo step. Changes that are
        refused (``ValueError``) are taken back from the device."""
        try:
            self._persist_param_changes(device, changes, old_active, label=label)
        except ValueError:
            device.apply_param_values({ref: old for ref, (old, _) in changes.items()})
            self._refresh_device(device.node_id)
            raise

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
    ) -> None:
        """Store ``changes`` as one undo step. Without a ``label`` the history names the first
        parameter as ``ui`` shows it (the parameter view before the edit, else the one now)."""
        device.last_lost_links = []
        values = [(ref, new) for ref, (_, new) in changes.items() if new is not None]
        if self._pid is None or (not values and not binary_data) or device.app is None:
            return
        shown_as = None
        if label is None and values:
            shown_as = _parameter_as_shown(
                device, *values[0], device.get_ui() if ui is None else ui
            )
        binary_data = self._synced_binary_data(
            device, dict(values), binary_data, sync_navigation=sync_navigation
        )
        target, new_instances, ended_instances = self._com_object_changes(
            device, old_active
        )
        step = functools.partial(
            self._svc.set_parameters,
            self._pid,
            device.node_id,
            values,
            com_object_target=None
            if target is None
            else [(r, None) for r in sorted(target)],
            app_program_id=device.app.id,
            label=label,
            module_instances=new_instances,
            removed_module_instances=ended_instances,
            binary_data=binary_data,
            shown_as=shown_as,
        )
        # A group object that goes takes its links with it, also from the tables of others.
        if target is not None and (reason := self._step_conflict(step)):
            raise ValueError(reason)
        if target is not None:
            device.last_lost_links = self._removed_links(device, target)
            if self._refuse_removed_links and device.last_lost_links:
                raise RemovesLinks(self._links_as_shown(device))
        with self.noticing_outgrown():
            step()
        self._report_removed_links(device)
        self._forget_replaced_inputs(device, changes)
        # Rebuild the device so that subsequent reads of ``parameter_instance_refs`` and
        # ``module_instances`` reflect the just-committed state. Without this, panels that
        # drop their caches but re-read the Device's ORM collections (e.g. the Plugin
        # Config view) would see stale values until the next structural change.
        if (
            values
            or target is not None
            or new_instances
            or ended_instances
            or binary_data
        ):
            self._refresh_device(device.node_id)
        self._bump(structural=False)

    def _removed_links(self, device: Device, target: set[str]) -> list[dict[str, Any]]:
        """Links the reconcile is about to drop: group-address links of the com-objects present now
        but not in ``target``. Captured before ``set_parameters`` deletes them, so a caller can report
        what a function/mode change cost. The removed set is small (only the deactivated objects)."""
        removed_ids = {co.id for co in device.com_objects} - target
        lost: list[dict[str, Any]] = []
        for co in device.com_objects:
            if co.id not in removed_ids or co.db_id is None:
                continue
            for a in self.get_links_for_com_object(co.db_id):
                g = self.get_group_address(a.group_address_id)
                lost.append(
                    {
                        "com_object_ref_id": co.id,
                        "group_address_id": a.group_address_id,
                        "address": g.address if g else None,
                    }
                )
        return lost

    @contextlib.contextmanager
    def collect_removed_links(self) -> Generator[list[RemovedLink]]:
        """Collect the group address links that the parameter changes made inside remove, of all
        devices together. After an exception the list says nothing about the project: an atomic
        edit has taken its changes back."""
        outer, collected = self._removed_links_seen, list[RemovedLink]()
        self._removed_links_seen = collected
        try:
            yield collected
        finally:
            self._removed_links_seen = outer

    @contextlib.contextmanager
    def refuse_removed_links(self) -> Generator[None]:
        """Refuse a parameter change made inside that would remove group address links: it raises
        :class:`RemovesLinks` and changes nothing, so that the user can be asked first."""
        outer, self._refuse_removed_links = self._refuse_removed_links, True
        try:
            yield
        finally:
            self._refuse_removed_links = outer

    def _links_as_shown(self, device: Device) -> list[RemovedLink]:
        """The device's ``last_lost_links`` as the user reads them."""
        objects = {co.id: co for co in device.com_objects}
        links: list[RemovedLink] = []
        for link in device.last_lost_links:
            group = self.get_group_address(link["group_address_id"])
            links.append(
                RemovedLink(
                    object_history_target(device, objects[link["com_object_ref_id"]]),
                    f"{group.address} {group.name}".strip() if group else "?",
                )
            )
        return links

    def _report_removed_links(self, device: Device) -> None:
        """Log the links the change just stored removed, and add them to those collected."""
        if not device.last_lost_links:
            return
        removed = self._links_as_shown(device)
        self._log.info(
            "parameter change removed links",
            device=device.node_id,
            links=[f"{link.group_object}: {link.group_address}" for link in removed],
        )
        if self._removed_links_seen is not None:
            self._removed_links_seen.extend(removed)

    def _log_param_tree(self, device: Device, param_id: str) -> None:
        """Debug: dump the (pruned) parameter tree the device now renders — total parameter count and
        the top-level sections with their parameter counts — so a parameter edit's effect on the tree
        (e.g. a section appearing/disappearing) is visible in the log."""
        from xknxeditor.prod.parser_v2.ui import (
            UiComObject,
            UiParameter,
            UiParameterBlock,
            UiTab,
        )

        def count(nodes: list[Any]) -> tuple[int, int]:
            params = cos = 0
            stack: list[Any] = list(nodes)
            while stack:
                n = stack.pop()
                if isinstance(n, UiParameter):
                    params += 1
                elif isinstance(n, UiComObject):
                    cos += 1
                elif isinstance(n, (UiTab, UiParameterBlock)):
                    stack.extend(n.children)
            return params, cos

        ui = device.get_ui()
        total_params, total_cos = count(list(ui))
        sections: list[str] = []
        for node in ui:
            children: list[Any] = (
                list(node.children) if isinstance(node, UiTab) else [node]
            )
            for child in children:
                if isinstance(child, (UiTab, UiParameterBlock)):
                    # Match the renderer, which shows text first (parameter_widgets.py) — so the log
                    # reflects the actual section header the user sees.
                    name = getattr(child, "text", None) or getattr(child, "name", None)
                    if name:
                        p, _ = count([child])
                        sections.append(f"{name}({p})")
        self._log.debug(
            "param tree",
            device=device.node_id,
            param=param_id,
            params=total_params,
            com_objects=total_cos,
            sections=sections[:40],
        )

    def _com_object_changes(
        self, device: Device, old_active: set[str]
    ) -> tuple[set[str] | None, list[tuple[str, str]], list[str]]:
        """What storing the live device's parameters changes beside them: its com-object set
        (``None``: unchanged; see :meth:`_com_object_target`, without the objects of ended
        module instances) and the module instances it starts and ends."""
        assert device.app is not None
        new_instances, ended_instances = _module_instance_changes(device, device.app.id)
        target = _without_objects_of(
            device,
            self._com_object_target(device, old_active),
            ended_instances,
            device.app.id,
        )
        return target, new_instances, ended_instances

    def _com_object_target(
        self, device: Device, old_active: set[str], current: set[str] | None = None
    ) -> set[str] | None:
        """The com-object set after a parameter change, or ``None`` when it is unchanged.

        Reconcile on the DELTA of the parameter-driven active set (chain-AND) across the change —
        never the absolute set: ADD objects that became active (``(new_active - old_active) -
        current``), REMOVE objects that became inactive (``(old_active - new_active) & current``).
        Using the delta cancels any pre-existing mismatch between the configured set and the parser's
        derivation, so an unrelated edit touches nothing. ``current``: the objects the project has
        now (default: those the device was built with)."""
        if not self._co_reconcile_enabled:
            return None
        new_active = device.active_parameter_driven_com_object_ref_ids()
        if current is None:
            current = {co.id for co in device.com_objects}
        add = (new_active - old_active) - current
        remove = (old_active - new_active) & current
        target = (current - remove) | add
        if target == current:
            return None
        self._log.info(
            "sync com-objects",
            device=device.node_id,
            added=sorted(add),
            removed=sorted(remove),
            target=len(target),
        )
        return target

    def set_param_on_matching(
        self,
        device: Device,
        param_id: str,
        value: str,
        *,
        left_out: list[int] | None = None,
    ) -> int:
        """Set a parameter on every device running the same application (multi-fill).

        Same-application devices share parameter ref-ids (they come from the one application
        program), so the same ``param_id`` applies. ``device`` comes first, because the history
        names the step after the first change. Returns how many devices were changed."""
        if self._pid is None:
            return 0
        app_id = getattr(device.app, "id", None)
        targets = [
            d.node_id for d in self.devices if getattr(d.app, "id", None) == app_id
        ]
        targets.sort(key=lambda node_id: node_id != device.node_id)
        return self.set_param_on_selected(targets, param_id, value, left_out=left_out)

    def set_param_on_selected(
        self,
        node_ids: list[int],
        param_id: str,
        value: str,
        *,
        left_out: list[int] | None = None,
    ) -> int:
        """Set a parameter on each of the given devices (multi-device edit over a chosen
        subset). Same as :meth:`set_param` per device; returns how many were changed. The
        devices that did not take the value are added to ``left_out``."""
        if self._pid is None or any(self._edit_blocked(n) for n in node_ids):
            return 0
        from editor_gui.native_pages import NativeConfirmationRequired

        count = 0
        with self.one_undo_step(atomic=True):
            for nid in node_ids:
                d = self.find_device_by_node_id(nid)
                if d is None:
                    continue
                try:
                    self.set_param(d, param_id, value)
                except (KeyError, ValueError) as exc:
                    if isinstance(exc, NativeConfirmationRequired):
                        raise
                    self._log.warning(
                        "multi-edit parameter rejected",
                        device=nid,
                        param=param_id,
                        error=str(exc),
                    )
                    if left_out is not None:
                        left_out.append(nid)
                    continue
                count += 1
        return count

    def set_device_name(self, node_id: int, old_name: str, new_name: str) -> None:
        self.set_device_text(node_id, name=new_name, expected_name=old_name)

    def set_device_description(
        self, node_id: int, old_description: str, new_description: str
    ) -> None:
        self.set_device_text(
            node_id, description=new_description, expected_description=old_description
        )

    def set_device_text(
        self,
        node_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        expected_name: str | None = None,
        expected_description: str | None = None,
    ) -> None:
        """Set a device's name, its description or both, as one undo step. Both are checked
        before either is written, so a conflict leaves no partial edit."""
        if self._pid is None:
            return
        current = self._svc.device(self._pid, node_id)
        # Treat an already applied value like an omitted field, even on a stale retry.
        if current.name == name:
            name = None
        if current.description == description:
            description = None
        if name is None and description is None:
            return
        if (
            name is not None
            and expected_name is not None
            and current.name != expected_name
        ):
            raise ValueError(S.DEVICE_NAME_CHANGED)
        if (
            description is not None
            and expected_description is not None
            and current.description != expected_description
        ):
            raise ValueError(S.DEVICE_DESCRIPTION_CHANGED)

        # Both fields are metadata. Update the live device without rebuilding its UI.
        dev = self.find_device_by_node_id(node_id)
        with self.one_undo_step(structural=False):
            if name is not None:
                self._svc.set_device_name(self._pid, node_id, name)
                if dev is not None:
                    dev.name = name
                self._bump(structural=False)
            if description is not None:
                self._svc.set_device_description(self._pid, node_id, description)
                if dev is not None:
                    dev.description = description
                self._bump(structural=False)

    def remove_device(self, node_id: int) -> None:
        """Delete a device (and its com-objects/links) from the project."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        step = functools.partial(self._svc.remove_device, self._pid, node_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump()

    def clone_device(
        self,
        node_id: int,
        count: int = 1,
        *,
        include_params: bool = True,
        include_links: bool = False,
        include_objects: bool = True,
        segment_id: int | None = None,
        address: int | None = None,
        require_additional_addresses: bool = False,
        unassigned: bool = False,
        on_lost: OnLost | None = None,
        link_plugin_groups: bool = True,
        include_place: bool = True,
    ) -> list[int]:
        """Create ``count`` copies of a device, as one undo step.

        Copies keep the source product/application and the device's texts and status; parameter
        values and the data of configuration plug-ins (see :meth:`copy_plugin_data`, ``on_lost``
        is told what they do not get; without ``link_plugin_groups`` the caller links the copy and
        calls :meth:`copy_plugin_groups` itself) are carried over when ``include_params`` (default), the
        settings of the group
        objects (flags, priority, datapoint type, texts) when ``include_objects`` (default; the
        flags and datapoint types of a Carel gateway come with its parameters), and
        group-address links when ``include_links``. They have its IP settings, channel names and
        texts of the additional addresses (see :meth:`copied_data`, ``on_lost`` is told what is
        missing), except without ``include_place``: a replacement has those of the device it
        replaces. They go to
        the segment ``segment_id`` (see :meth:`_segment_or_main`), else where
        :meth:`_segment_for_copy` says, with the device number ``address``, else the next free
        one; with ``unassigned`` on no line. ``require_additional_addresses``: see :meth:`add_device`. Raises ``MediumError``
        when the device may not go there, ``IndividualAddressInUseError`` for a taken
        ``address``. Refused, with nothing changed, when the security tables of a device have
        no room for the copies or the device's product data is missing (not when its product has
        no application, such as a power supply). Returns the new device node ids."""
        if self._pid is None:
            return []
        row = next((r for r in self._svc.devices(self._pid) if r.id == node_id), None)
        if row is None:
            return []
        app = self._resolve_app(
            row.hardware2program_ref_id, row.application_program_ref_id
        )
        if app is None and not self._without_application(row.hardware2program_ref_id):
            self._log.warning("cannot clone: application not resolved", device=node_id)
            self._refuse_edit(S.DEVICE_PRODUCT_DATA_MISSING)
            return []
        params = (
            [(p.ref_id, p.value) for p in row.parameters] if include_params else None
        )
        source = self.find_device_by_node_id(node_id)
        source_links = (
            self._capture_links(source) if include_links and source is not None else []
        )
        # By number: without its parameters a copy can have other objects of the same number.
        settings = self.object_settings(source) if source is not None else []
        early_flags = (
            self._svc.com_object_flags_set(self._pid) if include_objects else {}
        )
        carel_objects = self.carel_object_settings(source) if source is not None else ()
        plugin_data = self.plugin_data(node_id) if include_params else PluginData()
        secure = self._svc.secure_commissioning(self._pid, node_id)
        label = row.name or row.product_name or (app.name if app is not None else "")
        program = row.hardware2program_ref_id
        if unassigned:
            target = None
        elif segment_id is None:
            target = self._segment_for_copy(node_id, program, label)
        else:
            target = self._segment_or_main(segment_id, program, label)

        def copy(suffix: str) -> int | None:
            assert self._pid is not None
            # Read for each copy: the one before has taken an IP address.
            copied = (
                self.copied_data(row, include_active=include_params)
                if include_place
                else CopiedData()
            )
            new_id = self.add_device(
                row.product_ref_id,
                row.hardware2program_ref_id,
                f"{row.name}{suffix}" if row.name else "",
                app,
                segment_id=target,
                address=address,
                unassigned=target is None,
                require_additional_addresses=require_additional_addresses,
                check_medium=segment_id is None,
                parameters=params,
                addin_data=tuple(
                    (r.app_id, r.suffix, r.data, r.metadata_xml) for r in row.addin_data
                )
                if include_params
                else (),
                product=DeviceProduct(
                    product_name=row.product_name,
                    hardware_name=row.hardware_name,
                    order_number=row.order_number,
                    manufacturer_name=row.manufacturer_name,
                ),
                secure_commissioning=secure,
                copied=copied,
            )
            new_row = self._device_row(new_id) if new_id is not None else None
            if new_id is None or new_row is None:
                return None
            if on_lost is not None:
                self.tell_not_copied(row, new_row, copied, on_lost)
            self.copy_plugin_data(new_id, plugin_data, on_lost)
            fields = [device_row(new_row, device_texts(row), device_attributes(row))]
            if include_objects:
                fields += object_setting_rows(row, new_row, early_flags)
            self._svc.set_fields(self._pid, fields)
            self._bump()
            if include_objects and not include_params:
                self.apply_object_settings(new_id, settings, reset=False)
            if include_params and not include_objects:
                self.apply_carel_objects(new_id, carel_objects)
            new_dev = self.find_device_by_node_id(new_id) if source_links else None
            if new_dev is not None:
                self._apply_links(new_dev, source_links, replace_matching=False)
                objects = new_dev.get_visible_com_objects()
                for wanted in settings:
                    copied = matching_object(objects, wanted.number, wanted.size)
                    if wanted.acknowledges and copied is not None and copied.db_id:
                        self.set_acknowledged(copied.db_id, wanted.acknowledges)
            if link_plugin_groups:
                kept = plugin_data.groups if include_links else ()
                self.copy_plugin_groups(
                    new_id, {ga: ga for ga in kept}, plugin_data, on_lost
                )
            return new_id

        def copies() -> list[int]:
            # All or nothing when a device being programmed can end it in the middle.
            atomic = self.programming_conflict(None) is not None
            # Without links too: a coupler can send as Security Proxy.
            with self.whole_copy(), self.one_undo_step(atomic=atomic):
                made = [
                    copy(" (copy)" if count <= 1 else f" (copy {i + 1})")
                    for i in range(max(1, count))
                ]
            return [new_id for new_id in made if new_id is not None]

        try:
            created = self._checked_steps(copies, [])
        except SecurityTablesFull as exc:
            self._refuse_edit(str(exc))
            return []
        self._log.info("device cloned", source=node_id, copies=len(created))
        return created

    def _segment_for_copy(
        self, node_id: int, hardware2program_ref_id: str | None, label: str
    ) -> int | None:
        """Where a copy of a device goes: where any new device does, or when it may not go there
        (an RF device next to a TP line) beside the device itself; None for on no line, also when
        the project has none. Raises ``MediumError`` (naming the device ``label``) when it may not
        go there either."""
        segment_id = self._default_device_segment_id()
        if segment_id is None:
            return None
        try:
            self.check_device_medium(hardware2program_ref_id, segment_id, label)
        except MediumError:
            own = self.device_segments().get(node_id)
            if own is not None:
                self.check_device_medium(hardware2program_ref_id, own, label)
            return own
        return segment_id

    def _segment_or_main(
        self, segment_id: int, hardware2program_ref_id: str | None, label: str
    ) -> int:
        """The segment ``segment_id``, or the main segment of its line when the device
        ``label`` does not suit a sub-segment's medium. As for an edited address, the coupler
        rules do not count. Raises ``MediumError`` when it suits neither."""
        try:
            self.check_device_medium(
                hardware2program_ref_id, segment_id, label, check_couplers=False
            )
        except MediumError:
            segment = self.find_segment(segment_id)
            line = self.find_line(segment.line_id) if segment is not None else None
            if line is None or line.main_segment_id is None:
                raise
            self.check_device_medium(
                hardware2program_ref_id,
                line.main_segment_id,
                label,
                check_couplers=False,
            )
            return line.main_segment_id
        return segment_id

    def copy_device_config(self, node_id: int) -> DeviceConfigClipboard | None:
        """Snapshot a device's parameter values, group object flags and group-address links for
        pasting onto another device of the same application."""
        if self._pid is None:
            return None
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return None
        app_id = getattr(device.app, "id", None)
        if not app_id:
            return None
        row = next((r for r in self._svc.devices(self._pid) if r.id == node_id), None)
        params = {p.ref_id: p.value for p in row.parameters} if row else {}
        if self.is_carel(device):
            params |= self.carel_values(device)
        return DeviceConfigClipboard(
            app_id=app_id,
            source_label=device.name or getattr(device.app, "name", "") or "",
            params=list(params.items()),
            links=self._capture_links(device),
            session=self.download_generation,
            addin_data=tuple(
                (r.app_id, r.suffix, r.data, r.metadata_xml) for r in row.addin_data
            )
            if row
            else (),
            objects=tuple(s.flags_only() for s in self.object_settings(device)),
            plugin_data=self.plugin_data(node_id),
            carel_types=tuple(
                replace(s, flags={}) for s in self.carel_object_settings(device)
            ),
        )

    def paste_device_config(
        self,
        node_id: int,
        clip: DeviceConfigClipboard,
        *,
        include_params: bool = True,
        include_links: bool = True,
        include_objects: bool = True,
        refused: list[str] | None = None,
        on_lost: OnLost | None = None,
    ) -> tuple[bool, int, int]:
        """Apply a copied configuration onto a device running the same application: its parameter
        values with the data of its configuration plug-ins (see :meth:`copy_plugin_data`,
        ``on_lost`` is told what the device does not get), the flags of its group objects (see
        :meth:`apply_object_settings`) and its links, as one undo step. Returns
        (ok, params_changed, links_mapped); ``ok`` is False when the target's application differs,
        when a device being programmed does not allow it, or when the security tables of a device
        have no room for it; nothing is changed then. ``refused`` gets the names of the
        group objects that do not take all of their flags.
        The links of a configuration copied in another project are left out: their ids are other
        group addresses here."""
        if self._pid is None or self._edit_blocked(node_id):
            return (False, 0, 0)
        device = self.find_device_by_node_id(node_id)
        if device is None or getattr(device.app, "id", None) != clip.app_id:
            return (False, 0, 0)
        include_links = include_links and clip.session == self.download_generation
        pid = self._pid
        kept: list[ObjectSettings] = []
        own = self.own_object_settings(device) if include_params else None
        carel = include_params and self.is_carel(device)
        carel_objects = self.object_settings(device) if carel else []

        def paste() -> tuple[bool, int, int]:
            # All or nothing when a device being programmed can end it in the middle.
            atomic = self.programming_conflict(None) is not None
            # Its flags can let objects send that are linked already.
            with self.whole_copy(), self.one_undo_step(atomic=atomic):
                params_changed = (
                    self._apply_params(node_id, clip.params) if include_params else 0
                )
                if carel:
                    self.keep_resized_objects(node_id, carel_objects)
                    self.apply_carel_objects(node_id, clip.carel_types)
                plugin_copied = include_params and self.copy_plugin_data(
                    node_id, clip.plugin_data, on_lost, links=include_links
                )
                if include_objects:
                    kept.extend(
                        self.apply_object_settings(node_id, clip.objects, reset=True)
                    )
                links_mapped = 0
                if include_links:
                    device = self.find_device_by_node_id(node_id)
                    # The panel has lost its own links already: a refused one ends the paste.
                    ends = plugin_copied and clip.plugin_data.holds_links
                    token = raise_on_refusal.set(ends or raise_on_refusal.get())
                    try:
                        if device is not None:
                            links_mapped = self._apply_links(
                                device, clip.links, replace_matching=True
                            )
                    finally:
                        raise_on_refusal.reset(token)
                if plugin_copied:
                    self.copy_plugin_groups(
                        node_id,
                        {ga: ga for ga in clip.plugin_data.groups}
                        if include_links
                        else {},
                        clip.plugin_data,
                        on_lost,
                    )
                    if own is not None:
                        self.keep_own_object_settings(node_id, own)
                if include_params:
                    row = next(r for r in self._svc.devices(pid) if r.id == node_id)
                    apps = {r.app_id for r in row.addin_data} | {
                        a for a, _, _, _ in clip.addin_data
                    }
                    for app_id in apps:
                        entries: dict[str, bytes | None] = {
                            r.suffix: None for r in row.addin_data if r.app_id == app_id
                        }
                        entries.update(
                            {
                                key: data
                                for app, key, data, _ in clip.addin_data
                                if app == app_id
                            }
                        )
                        self._svc.set_device_addin_data(
                            pid,
                            node_id,
                            app_id,
                            entries,
                            metadata={
                                key: xml
                                for app, key, _, xml in clip.addin_data
                                if app == app_id
                            },
                        )
            return (True, params_changed, links_mapped)

        try:
            done, params_changed, links_mapped = self._checked_steps(
                paste, (False, 0, 0)
            )
        except SecurityTablesFull as exc:
            self._refuse_edit(str(exc))
            return (False, 0, 0)
        if not done:
            return (False, 0, 0)
        if refused is not None:
            refused.extend(settings.label for settings in kept)
        self._bump(structural=False)
        self._log.info(
            "paste device config",
            target=node_id,
            params=params_changed,
            links=links_mapped,
        )
        return (True, params_changed, links_mapped)

    def _capture_links(self, device: Device) -> list[tuple[int, str, int, bool]]:
        """Snapshot a device's group-address links as
        (com_object_number, com_object_size, group_address_id, is_sending)."""
        out: list[tuple[int, str, int, bool]] = []
        for co in device.get_visible_com_objects():
            if co.db_id is None:
                continue
            for link in self.get_links_for_com_object(co.db_id):
                out.append(
                    (co.number, co.object_size, link.group_address_id, link.is_sending)
                )
        return out

    def _apply_links(
        self,
        device: Device,
        links: list[tuple[int, str, int, bool]],
        *,
        replace_matching: bool,
    ) -> int:
        """Attach captured links to a device's com-objects, matched by number (guarded by object
        size). When ``replace_matching``, a matched com-object's existing links are removed first.
        Returns how many com-objects were (re)linked."""
        by_number = {
            co.number: co
            for co in device.get_visible_com_objects()
            if co.db_id is not None
        }
        grouped: dict[int, tuple[str, list[tuple[int, bool]]]] = {}
        for number, size, ga_id, is_sending in links:
            grouped.setdefault(number, (size, []))[1].append((ga_id, is_sending))
        mapped = 0
        for number, (size, gas) in grouped.items():
            nco = by_number.get(number)
            if nco is None or nco.db_id is None:
                continue
            if size and nco.object_size and size != nco.object_size:
                continue
            if replace_matching:
                mapped += self.replace_com_object_links(nco.db_id, gas)
                continue
            for ga_id, is_sending in sending_first(gas):
                self.link_com_object_to_ga(nco.db_id, ga_id, is_sending=is_sending)
            mapped += 1
        return mapped

    def replace_com_object_links(
        self, com_object_id: int, links: list[tuple[int, bool]]
    ) -> bool:
        """Link a group object to the group addresses ``links`` (each with whether it sends on
        it) in place of those it has, as one undo step. When one of them is refused, which is
        told as usual, it keeps the links it has. Returns whether it was done."""

        class Refused(Exception):
            pass

        try:
            with (
                self.noticing_unsecured(),
                self.one_undo_step(atomic=True, structural=False),
            ):
                for assignment in self.get_links_for_com_object(com_object_id):
                    self.unlink_com_object_from_ga(assignment.id)
                if self.get_links_for_com_object(com_object_id):
                    raise Refused
                for ga_id, is_sending in sending_first(links):
                    if (
                        self.link_com_object_to_ga(
                            com_object_id, ga_id, is_sending=is_sending
                        )
                        is None
                    ):
                        raise Refused
        except Refused:
            return False
        return True

    def _apply_params(self, node_id: int, params: list[tuple[str, str]]) -> int:
        """Transfer (ref_id, value) overrides to a single device: calculations run, validations do
        not, and values the device rejects are skipped. A Carel gateway, which shows the
        parameters of at most one datapoint, gets them as they are. Returns the number of values
        changed."""
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return 0
        edits = [
            (ref, value)
            for ref, value in params
            if device.get_param_value(ref) != value
        ]
        changes = self.edit_params(
            device,
            edits,
            mode="raw" if self.is_carel(device) else "transfer",
            skip_invalid=True,
        )
        return sum(1 for ref, _ in edits if ref in changes)

    def set_device_individual_address(
        self,
        node_id: int,
        old_address: str,
        new_address: str,
    ) -> bool:
        """Persist a new individual address. Returns ``True`` on success, ``False`` when rejected
        (e.g. the address is already used), after the user was told why (an MCP call gets a
        ``ValueError`` with the reason instead), so the caller can avoid mutating its live device
        object with an address the project never accepted. Raises ``MediumError`` when the address
        moves the device to a line whose medium its hardware does not support."""
        if (
            self._pid is None
            or old_address == new_address
            or self._address_change_blocked(node_id)
        ):
            return False
        self._check_line_medium(node_id, new_address)
        step = functools.partial(
            self._svc.set_individual_address,
            self._pid,
            node_id,
            new_address,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step) or (
            not self._only_renumbers(node_id, new_address) and self._place_full(step)
        ):
            return False
        try:
            step()
        except (KeyError, ValueError) as e:
            # shown: the user gets the reason below instead of a toast of this record.
            self._log.warning(
                "could not set individual address",
                address=new_address,
                error=str(e),
                shown=True,
            )
            self._refuse_edit(self._address_refusal(new_address, e))
            return False
        self._bump()
        return True

    def _only_renumbers(self, node_id: int, address: str) -> bool:
        """Whether ``address`` gives the device only another device number on its line, which makes
        no security table larger. Not from or to 0, the number of the coupler that feeds a line,
        and not away from an address another device has too (an imported project can have that):
        the tables hold such an address only once."""
        try:
            area, line, number = parse_ia(address)
            old = self._svc.device_placement(cast(str, self._pid), node_id).address
        except (KeyError, ValueError):
            return False
        place = f"{area}.{line}"
        if not (old and number) or self.device_lines().get(node_id) != place:
            return False
        devices: list[Device | UnloadedDevice] = [
            *self.devices,
            *self.unloaded_devices,
        ]
        return not any(
            device.individual_address == f"{place}.{old}" and device.node_id != node_id
            for device in devices
        )

    def _address_refusal(self, address: str, error: Exception) -> str:
        """The message for an individual address the project did not accept."""
        if isinstance(error, IndividualAddressInUseError):
            devices = (*self.devices, *self.unloaded_devices)
            used = (device_label(d) for d in devices if d.individual_address == address)
            return S.TOPOLOGY_ADDRESS_IN_USE.format(address=next(used, address))
        if isinstance(error, AdditionalAddressError):
            return additional_address_error_text(error)
        if isinstance(error, KeyError):
            return S.ADDRESS_NO_LINE.format(line=address.rpartition(".")[0])
        # In quotes, as the text can be empty.
        return CONNECTION_S.USB_ADDRESS_INVALID.format(address=f"'{address}'")

    def next_free_device_number(self, area_number: int, line_number: int) -> int | None:
        """The lowest device number of the line ``area_number.line_number`` that no device and no
        additional address uses; ``None`` when the line does not exist or is full."""
        if self._pid is None:
            return None
        line = next(
            (
                line
                for area in self._svc.topology(self._pid, _INSTALLATION).areas
                if area.address == area_number
                for line in area.lines
                if line.address == line_number
            ),
            None,
        )
        if line is None:
            return None
        try:
            return self._svc.next_free_individual_address(self._pid, line.id)
        except ValueError:
            return None

    def additional_address_count(self, device: Device) -> int:
        """How many additional individual addresses the device's application has (its tunnelling
        addresses), or 0 for a device without an application."""
        if device.app is None:
            return 0
        return device.app.facts.additional_addresses_count or 0

    @io_guarded(dict)
    def get_device_infos(self) -> "dict[int, DeviceInfo]":
        """What :meth:`get_device_info` tells of every device, by node id, read together. Not
        cached: for a view that shows all devices and keeps what it made of them."""
        if self._pid is None:
            return {}
        return self._svc.device_infos(self._pid)

    @io_guarded(dict)
    def additional_addresses_in_use(self) -> dict[int, dict[int, str]]:
        """The additional individual addresses of every device that are set, by node id and by
        their index, read together. Not cached."""
        if self._pid is None:
            return {}
        return self._svc.additional_addresses_in_use(self._pid)

    def additional_addresses(self, node_id: int) -> "list[AdditionalAddressInfo]":
        """The device's additional individual addresses, every entry in order."""
        info = self.get_device_info(node_id)
        return list(info.additional_addresses) if info is not None else []

    def assign_additional_addresses(
        self, device: Device, count: int | None = None
    ) -> "list[AdditionalAddressInfo]":
        """Give the device's additional addresses without one an address, adding entries up to
        ``count`` (the application's number by default): the highest free device numbers of its
        line. Undoable. Raises ``AdditionalAddressError`` when the line has too few free."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return []
        step = functools.partial(
            self._svc.assign_additional_addresses,
            self._pid,
            device.node_id,
            self.additional_address_count(device) if count is None else count,
            label=S.HISTORY_ASSIGN_ADDITIONAL_ADDRESSES,
        )
        # A tunnel sends on the group addresses assigned to it.
        if self._step_blocked(step):
            return []
        entries = step()
        self._bump(structural=False)
        return entries

    def set_additional_address(
        self, node_id: int, index: int, address: str | None
    ) -> None:
        """Set the address of the device's additional address ``index`` (1-based): a device number
        or a full ``a.l.d`` in its line, empty or ``None`` to clear it. Undoable. Raises
        ``AdditionalAddressError`` when the address is invalid, outside the line or in use."""
        if self._pid is None or self._edit_blocked(node_id):
            return
        new = self._svc.additional_address_text(self._pid, node_id, address) or ""
        old = next(
            (e.address for e in self.additional_addresses(node_id) if e.index == index),
            None,
        )
        if (old or "") == new:
            return
        step = functools.partial(
            self._svc.set_additional_address,
            self._pid,
            node_id,
            index,
            address,
            label=S.HISTORY_ADDITIONAL_ADDRESS_CHANGED.format(
                self._device_history_name(node_id), old or "", new
            ),
        )
        if self._step_blocked(step):
            return
        step()
        self._bump(structural=False)

    def set_additional_address_name(self, node_id: int, index: int, name: str) -> None:
        """Set the name of the device's additional address ``index`` (1-based). Undoable."""
        if self._pid is None:
            return
        self._svc.set_additional_address_name(
            self._pid, node_id, index, name, label=S.HISTORY_ADDITIONAL_ADDRESS_NAMES
        )
        self._bump(structural=False)

    def set_additional_address_description(
        self, node_id: int, index: int, description: str
    ) -> None:
        """Set the description of the device's additional address ``index`` (1-based).
        Undoable."""
        if self._pid is None:
            return
        self._svc.set_additional_address_description(
            self._pid,
            node_id,
            index,
            description,
            label=S.HISTORY_ADDITIONAL_ADDRESS_DESCRIPTIONS,
        )
        self._bump(structural=False)

    def _device_history_name(self, node_id: int) -> str:
        """The device's name as the history names it: its own, else its default one."""
        device = self.find_device_by_node_id(node_id)
        if device is not None:
            return device.display_name
        info = self.get_device_info(node_id)
        return info.name if info is not None else ""

    def set_flag(self, device: Device, co_id: str, flag_name: str, value: bool) -> None:
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        co = device.find_com_object(co_id)
        column = _FLAG_COLUMNS.get(flag_name)
        if co is None or co.db_id is None or column is None:
            return
        row = self._find_com_object_row(co.db_id)
        if row is None or (
            getattr(row, column) == value
            and getattr(row, column + "_override") == value
        ):
            return
        target = object_history_target(device, co)
        if self._set_native_object_fields(
            device,
            co_id,
            {column: value, column + "_override": value},
            S.HISTORY_EV_SET_FLAG,
            {
                "type": "SetComObjectFlag",
                "data": {"target": target, "flag": column, "value": value},
            },
        ):
            return
        step = functools.partial(
            self._svc.set_com_object_flag,
            self._pid,
            co.db_id,
            column,
            value,
            target=target,
        )
        # Once it can send, the object takes a place in the tables of the devices that hear it.
        starts_sending = not flags_let_send(co.flags) and flags_let_send(
            replace(co.flags, **{flag_name: value})
        )
        if (
            self._step_blocked(step)
            or (starts_sending and self._tables_full(step))
            or not step()
        ):
            return
        # In place instead of a full rebuild (which would reset the Configure panel's tree/edit
        # state): reflect on the live com-object and push the com-object's full override set into the
        # live dynamic UI — exactly what a rebuild reconstructs from the DB — then bump non-structurally
        # so revision-keyed panels (Health/Cockpit) refresh.
        setattr(co.flags, flag_name, value)
        device.edited_in_place = True
        row = self._find_com_object_row(co.db_id)
        if row is not None:
            coir = _co_instance_ref_from_row(row, ref_id=co_id) or ComObjectInstanceRef(
                ref_id=co_id
            )
            device.set_com_obj_instance_ref(co_id, coir)
        self._bump(structural=False)

    def set_com_object_datapoint_type(
        self, device: Device, co_id: str, value: str | None
    ) -> None:
        """Pin (or clear with an empty/``None`` ``value``) the per-instance DatapointType of a group
        object. ``value`` is a dotted code (``5.001``) or ETS token (``DPST-5-1``); clearing inherits
        the application/product default again."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        co = device.find_com_object(co_id)
        if co is None or co.db_id is None:
            return
        token = normalize_datapoint_type(value) if value else None
        if not self._svc.set_com_object_datapoint_type(
            self._pid, co.db_id, token, target=object_history_target(device, co)
        ):
            return
        # Reflect on the live com-object. With a value, update the override and the resolved display
        # DPT in place (non-structural bump keeps the Configure tree/edit state). On a clear, the
        # default DPT is only known after a rebuild, so bump structurally to pull it from the catalog.
        co.datapoint_type_override = token
        row = self._find_com_object_row(co.db_id)
        if row is not None:
            device.set_com_obj_instance_ref(
                co_id,
                _co_instance_ref_from_row(row, co_id)
                or ComObjectInstanceRef(ref_id=co_id),
            )
        if token:
            co.dpt = dpt_from_token(token)
        device.edited_in_place = True
        self._bump(structural=token is None)

    def set_com_object_priority(
        self, device: Device, co_id: str, value: str | None
    ) -> None:
        """Set (or clear with ``None``, inherit the default) the per-instance Priority of a group
        object."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        co = device.find_com_object(co_id)
        if co is None or co.db_id is None:
            return
        from xknxeditor.proj.core.events import COM_OBJECT_PRIORITIES

        if value is not None and value not in COM_OBJECT_PRIORITIES:
            raise ValueError(f"Unknown com-object priority {value!r}")
        row = self._find_com_object_row(co.db_id)
        if row is None:
            return
        # The value stored already is no edit, unless the device cannot get it: then it is
        # refused below like any other.
        if row.priority == value and (
            value is None or fixed_priority(device) in (None, value)
        ):
            return
        target = object_history_target(device, co)
        if self._set_native_object_fields(
            device,
            co_id,
            {"priority": value},
            S.HISTORY_EV_SET_PRIORITY,
            {
                "type": "SetComObjectPriority",
                "data": {"target": target, "priority": value},
            },
        ):
            return
        if not self._svc.set_com_object_priority(
            self._pid, co.db_id, value, target=target
        ):
            return
        row = self._find_com_object_row(co.db_id)
        if row is not None:
            device.set_com_obj_instance_ref(
                co_id,
                _co_instance_ref_from_row(row, co_id)
                or ComObjectInstanceRef(ref_id=co_id),
            )
        # Set: reflect in place (non-structural). Clear: the default is only known after a rebuild.
        if value:
            co.priority = value
        device.edited_in_place = True
        self._bump(structural=value is None)

    def _set_native_object_fields(
        self,
        device: Device,
        reference: str,
        fields: Mapping[str, Any],
        label: str,
        label_as: Mapping[str, Any] | None = None,
    ) -> bool:
        """Change a group object of a device configured through a plug-in; ``label_as`` names
        the step in the history as that event (worded when shown)."""
        from editor_gui.plugin_providers import NativeObjectEditValidator, provider_for

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = provider_for(current)
            if provider is None:
                return False
            if hasattr(provider, "validate_object_edit"):
                cast(NativeObjectEditValidator, provider).validate_object_edit(
                    current, fields
                )
            state = provider.read(current)
            sources = (
                state.objects if state.source_objects is None else state.source_objects
            )
            source = next((obj for obj in sources if obj.reference == reference), None)
            if source is None:
                raise ValueError("Group object has no unique compatible native role")
            target = next(obj for obj in state.objects if obj.key == source.key)
            self._configure_plugin(
                current,
                provider,
                state,
                label=label,
                object_changes={target.reference: fields},
                label_as=label_as,
            )
            return True

    def set_com_object_description(
        self, device: Device, co_id: str, value: str | None
    ) -> None:
        """Set (or clear with an empty/``None`` value) the per-instance Description of a group
        object. The description is shown as a tooltip; it has no application default to fall back to,
        so a clear just empties it."""
        if self._pid is None:
            return
        co = device.find_com_object(co_id)
        if co is None or co.db_id is None:
            return
        normalized = value or None
        if not self._svc.set_com_object_description(
            self._pid, co.db_id, normalized, target=object_history_target(device, co)
        ):
            return
        co.description = normalized or ""
        device.edited_in_place = True
        self._bump(structural=False)

    def _find_com_object_row(self, co_db_id: int) -> "ComObjectRow | None":
        """The core ComObject ORM row for ``co_db_id`` (to rebuild its instance-ref overrides)."""
        if self._pid is None:
            return None
        from xknxeditor.proj.models import ComObject as ComObjectRow

        return self._svc.row(self._pid, ComObjectRow, co_db_id)

    @property
    @io_guarded(lambda: GroupAddressStyle.THREE_LEVEL)
    @revision_cached
    def group_address_style(self) -> GroupAddressStyle:
        """The project's group-address style (three-level, two-level, free).

        Read every frame by several panels (the Group Addresses tree once per row), so it is cached
        by revision and IO-guarded: during a background import (which rewrites the schema on a
        worker thread) it returns the default instead of querying the DB mid-DDL, which would raise
        "malformed database schema"."""
        if self._pid is None:
            return GroupAddressStyle.THREE_LEVEL
        return GroupAddressStyle(self._svc.project(self._pid).group_address_style)

    def create_group_address(
        self, address: str | None = None, name: str = "", dpt: str | None = None
    ) -> int | None:
        """Create a group address. ``address`` is a style-formatted string (e.g. ``"1/2/3"``); when
        omitted, the next free address is allocated. Returns ``None`` on an invalid address and
        raises ``GroupAddressInUseError`` (a ``ValueError``) for one the project has.
        ``dpt`` (``"1.001"`` or ``"DPST-1-1"``) sets its data point type in the same undo step;
        one that cannot be parsed raises ``ValueError`` before anything is created."""
        if self._pid is None:
            return None
        if dpt:
            normalize_datapoint_type(dpt)
            with self.one_undo_step():
                ga_id = self.create_group_address(address, name)
                if ga_id is not None:
                    self.set_group_address_dpt(ga_id, dpt)
            return ga_id
        if address:
            style = GroupAddressStyle(self._svc.project(self._pid).group_address_style)
            try:
                value = parse_ga(address, style)
            except (ValueError, IndexError):
                self._log.warning("invalid group address", address=address)
                return None
        else:
            value = self._svc.next_free_group_address(self._pid, _INSTALLATION)
        ga_id = self._svc.create_group_address(self._pid, _INSTALLATION, value, name)
        self._bump(structural=False)
        return ga_id

    def create_group_address_value(self, value: int, name: str = "") -> int | None:
        """Return the id of the group address with this raw value, creating it if absent.

        Idempotent by value so recovering into a project that already contains a
        group address does not create duplicate rows (as a plain create would)."""
        if self._pid is None:
            return None
        existing = self._svc.find_group_address(self._pid, value)
        if existing is not None:
            return existing
        ga_id = self._svc.create_group_address(self._pid, _INSTALLATION, value, name)
        self._bump(structural=False)
        return ga_id

    def rename_group_address(self, ga_id: int, name: str) -> None:
        if self._pid is None:
            return
        with self._native_group_edit():
            self._svc.rename_group_address(self._pid, ga_id, name)
        self._bump(structural=False)

    def set_group_address_address(self, ga_id: int, address: str) -> bool:
        """Renumber a group address (ETS-style change-address): its com-object links move with it.
        ``address`` is a style-formatted string (e.g. ``"1/2/3"``). Returns False on an invalid
        address or when another group address already uses it; raises
        ``GroupAddressSecurityError``, with the reason to show, when a linked device cannot take
        the Security of the group it would be in, or has no room for it in its security tables."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None or self._address_blocked(ga_id):
            return False
        style = GroupAddressStyle(self._svc.project(self._pid).group_address_style)
        try:
            value = parse_ga(address, style)
        except (ValueError, IndexError):
            self._log.warning("invalid group address", address=address)
            return False
        # parse_ga composes bits leniently (e.g. "1/8/1" silently becomes "1/0/1", "32/0/1"
        # overflows). Reject anything that does not round-trip back to the typed string, so a
        # malformed address is refused rather than quietly stored as a different one.
        if format_ga(value, style) != address.strip():
            self._log.warning("malformed group address", address=address)
            return False
        step = functools.partial(
            self._svc.set_group_address_address,
            self._pid,
            ga_id,
            value,
            requires_security=self.com_object_requires_security,
        )
        if self._step_blocked(step):
            return False
        if (reason := self._group_place_full(step)) is not None:
            raise GroupAddressSecurityError(reason)
        try:
            with self._native_group_edit():
                step()
        except GroupAddressSecurityError as exc:
            raise GroupAddressSecurityError(
                self._new_place_refused(exc), mode=exc.mode
            ) from exc
        except ValueError:
            return False
        self._bump(structural=True)
        return True

    def move_group_address(self, ga_id: int, range_id: int) -> str | None:
        """Put a group address into another group ("Move to"): it keeps its number within the
        group when free, else gets the lowest free one; undoable. The reason it cannot be, or
        None."""
        moved, reason = self._place_group_address(
            ga_id, range_id, self._native_group_edit
        )
        if moved:
            self._bump()
        return reason

    def _place_group_address(
        self,
        ga_id: int,
        range_id: int,
        around: Callable[[], contextlib.AbstractContextManager[None]],
    ) -> tuple[bool, str | None]:
        """Move a group address (see :meth:`move_group_address`) without refreshing the views,
        the edit made inside ``around()``: whether it was, and the reason it cannot be."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None or self._address_blocked(ga_id):
            return False, None
        try:
            step = functools.partial(
                self._svc.move_group_address,
                self._pid,
                ga_id,
                range_id,
                requires_security=self.com_object_requires_security,
            )
            if self._step_blocked(step):
                return False, None
            if (reason := self._group_place_full(step)) is not None:
                return False, reason
            with around():
                step()
        except KeyError as exc:
            return False, str(exc.args[0])
        except GroupAddressSecurityError as exc:
            return False, self._new_place_refused(exc)
        except ValueError as exc:
            # The menu offers only groups that hold group addresses; others come from MCP.
            return False, S.GA_MOVE_NO_FREE if "no free" in str(exc) else str(exc)
        return True, None

    def move_group_range(self, range_id: int, parent_id: int | None) -> str | None:
        """Put a middle group with its group addresses below another main group ("Move to"):
        it keeps its number when free, else gets the lowest free one. A Free style range goes
        into the range ``parent_id`` (None: to the top), keeping its addresses when they fit
        there. Undoable. The reason it cannot be, or None."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._range_blocked(range_id):
            return
        if self._pid is None:
            return None
        try:
            step = functools.partial(
                self._svc.move_group_range,
                self._pid,
                range_id,
                parent_id,
                requires_security=self.com_object_requires_security,
            )
            if self._step_blocked(step):
                return None
            if (reason := self._group_place_full(step)) is not None:
                return reason
            with self._native_group_edit():
                step()
        except KeyError as exc:
            return str(exc.args[0])
        except GroupAddressSecurityError as exc:
            return self._new_place_refused(exc)
        except ValueError as exc:
            # The menu offers only the places it may go; others come from MCP.
            text = str(exc)
            if "no free" in text:
                return S.GROUP_MOVE_NO_FREE
            if "does not fit" in text:
                return S.GROUP_MOVE_NO_ROOM
            if "into itself" in text:
                return S.GROUP_MOVE_INTO_ITSELF
            if "is taken" in text:
                return S.GROUP_MOVE_ADDRESS_TAKEN
            return text
        self._bump()
        return None

    def set_group_address_dpt(self, ga_id: int, dpt: str | None) -> None:
        if self._address_blocked(ga_id):
            return
        if self._pid is None:
            return
        if self._svc.set_group_address_datapoint_type(self._pid, ga_id, dpt or None):
            self._bump(structural=False)

    def set_element_dpt(self, ga_id: int, dpt: str) -> str | None:
        """Set a group address's data point type ("" for none); the reason it cannot be, or
        None."""
        try:
            self.set_group_address_dpt(ga_id, dpt.strip())
        except ValueError as exc:
            return str(exc)
        return None

    def set_group_address_security(self, ga_id: int, mode: str) -> None:
        """Set a group address's Security mode (``"Auto"``/``"On"``/``"Off"``). ``"On"`` secures it
        (a key is generated, so the project needs a password), ``"Off"`` does not, and ``"Auto"``
        secures it while every linked device is commissioned securely (see the core
        ``ga_security``). Raises ``GroupAddressSecurityError`` for ``"On"`` while a linked device
        is not commissioned securely or the group address is assigned to a tunnel that is not
        secured, or for ``"Off"`` while a linked group object requires security."""
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None or self._address_blocked(ga_id):
            return
        if mode == "Off":
            try:
                links = self._svc.group_address(self._pid, ga_id).links
            except KeyError:
                links = []
            if any(self.com_object_requires_security(link) for link in links):
                raise GroupAddressSecurityError(
                    "a group object on the group address requires secure communication"
                )
        with self._io_lock:
            step = functools.partial(
                self._svc.set_group_address_security, self._pid, ga_id, mode
            )
            if self._step_blocked(step) or self._tables_full(step):
                return
            self._make_secured(step)
        self._bump(structural=False)

    def set_group_range_security(self, range_id: int, mode: str) -> None:
        """Set a main or middle group's Security mode (``"Auto"``/``"On"``/``"Off"``): ``"On"`` and
        ``"Off"`` force it on every group address below it. Raises
        ``GroupAddressSecurityError`` for ``"On"`` while a device linked below it is not
        commissioned securely or a group address below it is assigned to a tunnel that is not
        secured, or for ``"Off"`` while a group object linked below it requires
        security; ``ProjectPasswordRequired`` when it secures an address without a key."""
        if self._range_blocked(range_id):
            return
        from xknxeditor.proj import GroupAddressSecurityError

        if self._pid is None:
            return
        if mode == "Off":
            found = _find_range(self.get_group_range_tree(), range_id, 0)
            links = (
                [link for ga in _addresses_in(found[0]) for link in ga.links]
                if found is not None
                else []
            )
            if any(self.com_object_requires_security(link) for link in links):
                raise GroupAddressSecurityError(
                    "a group object below the group requires secure communication"
                )
        with self._io_lock:
            step = functools.partial(
                self._svc.set_group_range_security, self._pid, range_id, mode
            )
            if self._step_blocked(step) or self._tables_full(step):
                return
            self._make_secured(step)
        self._bump(structural=False)

    def set_group_address_central(self, ga_id: int, central: bool) -> None:
        """Mark a group address as central or not; undoable."""
        if self._pid is None:
            return
        self._svc.set_group_address_central(self._pid, ga_id, central)
        self._bump(structural=False)

    def set_group_address_written_by_another_program(
        self, ga_id: int, written: bool
    ) -> None:
        """Mark a group address as written by another program (a visualisation, Home Assistant)
        or not: Health then counts it as having a value source. Editor data, not exported;
        undoable."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_group_address_written_by_another_program(
                self._pid, ga_id, written
            )
        self._bump(structural=False)

    def set_group_range_written_by_another_program(
        self, range_id: int, written: bool
    ) -> None:
        """Mark a main or middle group as written by another program or not: every group address
        below it, also one added later, counts so. Editor data, not exported; undoable."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_group_range_written_by_another_program(
                self._pid, range_id, written
            )
        self._bump(structural=False)

    def set_element_written_by_another_program(
        self, kind: str, element_id: int, written: bool
    ) -> None:
        """The "Written by Another Program" checkbox of a group address or a main or middle
        group."""
        if kind == "group_address":
            self.set_group_address_written_by_another_program(element_id, written)
        elif kind == "group_range":
            self.set_group_range_written_by_another_program(element_id, written)

    def set_element_security(self, kind: str, element_id: int, mode: str) -> str | None:
        """Set the Security of a group address or a main or middle group; the reason it cannot
        be, or None."""
        from xknxeditor.proj import GroupAddressSecurityError, ProjectPasswordRequired

        try:
            if kind == "group_address":
                self.set_group_address_security(element_id, mode)
            elif kind == "group_range":
                self.set_group_range_security(element_id, mode)
        except ProjectPasswordRequired:
            return S.SECURE_DOWNLOAD_PASSWORD_REQUIRED
        except GroupAddressSecurityError as exc:
            if exc.bus_interface:
                return str(exc)
            if mode != "On":
                return S.GA_SECURE_REQUIRED
            return (
                S.GA_SECURE_ON_REFUSED
                if kind == "group_address"
                else S.GROUP_SECURE_ON_REFUSED
            )
        return None

    def remove_group_address(
        self, ga_id: int, address: str = "", name: str = ""
    ) -> None:
        if self._pid is None or self._address_blocked(ga_id):
            return
        step = functools.partial(self._svc.remove_group_address, self._pid, ga_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown(), self._native_group_edit():
            step()
        self._bump(structural=False)

    def create_group_range(
        self, parent_id: int | None, name: str, number: int | None = None
    ) -> int | None:
        """Create an empty group-range folder (main group when ``parent_id`` is ``None``, else a
        middle group under it), numbered ``number`` (None: the next free one). Returns ``None``
        when the style has no such folder, it is full or ``number`` is taken."""
        if self._pid is None:
            return None
        rid = self._svc.create_group_range(
            self._pid, _INSTALLATION, parent_id, name, number
        )
        self._bump(structural=False)
        return rid

    def create_group_address_in(
        self, range_id: int, address: int, name: str
    ) -> int | None:
        """Create the group address ``address`` in the group ``range_id``. Raises
        ``ValueError`` when the address is outside it or in use (``GroupAddressInUseError``)."""
        if self._pid is None:
            return None
        ga_id = self._svc.create_group_address_in(self._pid, range_id, address, name)
        self._bump(structural=False)
        return ga_id

    def create_free_group_range(
        self, parent_id: int | None, name: str, start: int, end: int
    ) -> int | None:
        """Create a group range of the Free style spanning ``start`` to ``end``, at the top or
        in ``parent_id``. Raises ``ValueError`` when it does not fit there (see the core)."""
        if self._pid is None:
            return None
        rid = self._svc.create_free_group_range(
            self._pid, _INSTALLATION, parent_id, name, start, end
        )
        self._bump(structural=False)
        return rid

    def rename_group_range(self, range_id: int, name: str) -> None:
        if self._pid is None:
            return
        self._svc.rename_group_range(self._pid, range_id, name)
        self._bump(structural=False)

    def import_group_addresses(
        self, path: Path
    ) -> tuple[int, int, int, list[str], list[str]]:
        """Import a group address export (XML or CSV) into the open project as one undo step.

        Returns ``(added, updated, skipped, invalid, repeated)``: three counts, the addresses left
        out because they are not valid, and the addresses that are in the file more than once.
        Raises ``ValueError`` for a file that cannot be read or uses another address style than the
        project, and for one whose Security the devices linked to its group addresses cannot take:
        nothing of it is imported then."""
        from xknxeditor.proj import GroupAddressSecurityError
        from xknxeditor.proj.core.ga_export import (
            read_group_address_file,
            repeated_addresses,
        )

        if self._pid is None:
            raise ValueError("No project is open.")
        try:
            export = read_group_address_file(path)
        except (OSError, ET.ParseError) as exc:
            raise ValueError(str(exc)) from exc
        if self.programming_conflict(None) is not None:
            incoming = {ga.address for ga in export.addresses}
            affected = {ga.id for ga in self.group_addresses if ga.raw in incoming}
            # Changing a folder's security affects even the addresses omitted from the file.
            pending = [(export.ranges, self.get_group_range_tree())]
            while pending:
                ranges, existing = pending.pop()
                by_window = {(r.range_start, r.range_end): r for r in existing}
                for group in ranges:
                    match = by_window.get((group.range_start, group.range_end))
                    if match is None:
                        continue
                    if group.security is not None and group.security != (
                        match.security_mode or "Auto"
                    ):
                        affected.update(ga.id for ga in _addresses_in(match))
                    pending.append((group.children, match.children))
            if reason := self.group_address_conflict(affected):
                raise ValueError(reason)
        step = functools.partial(
            self._svc.import_group_addresses,
            self._pid,
            _INSTALLATION,
            export,
            label=S.HISTORY_EV_IMPORT_GAS_FROM.format(file=path.name),
            requires_security=self.com_object_requires_security,
        )
        if reason := self._step_conflict(step) or self._tables_full_reason(step):
            raise ValueError(reason)
        try:
            with self._native_group_edit():
                event = step()
        except GroupAddressSecurityError as exc:
            if exc.mode != "On":
                raise ValueError(S.GA_SECURE_REQUIRED) from exc
            if exc.bus_interface:
                raise ValueError(self._new_place_refused(exc)) from exc
            raise ValueError(
                S.GROUP_SECURE_ON_REFUSED if exc.by_group else S.GA_SECURE_ON_REFUSED
            ) from exc
        self._bump(structural=False)
        self._log_left_out(path, export.invalid)
        return (
            event.added,
            event.updated,
            event.skipped,
            list(export.invalid),
            repeated_addresses(export),
        )

    def remove_group_range(self, range_id: int) -> None:
        if self._range_blocked(range_id):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_group_range, self._pid, range_id)
        if self._step_blocked(step):
            return
        with self.noticing_outgrown(), self._native_group_edit():
            step()
        self._bump(structural=False)

    @contextlib.contextmanager
    def _native_group_edit(self) -> Generator[None]:
        """Keep embedded address records in the same undo step as project addresses."""
        from editor_gui.plugin_providers import (
            NativeGroupProvider,
            provider_for,
            providers,
        )

        # A target holds data under one of these names, and so does a device provider_for
        # refuses. It is not asked about the others: it would load their application programs.
        names = native_blob_names() | {
            p.blob_name for p in providers() if hasattr(p, "update_groups")
        }
        targets = [
            (device, provider)
            for device in self.devices
            if any(row.name in names for row in device.binary_data)
            and (provider := provider_for(device)) is not None
            and hasattr(provider, "update_groups")
            and self.device_binary_data(device, provider.blob_name) is not None
        ]
        if not targets or self._pid is None:
            yield
            return
        before = self._svc.group_address_labels(self._pid)
        with self.one_undo_step(atomic=True):
            yield
            after = self._svc.group_address_labels(self._pid)
            changes = {
                old[0]: after.get(key)
                for key, old in before.items()
                if old != after.get(key)
            }
            if changes:
                for device, provider in targets:
                    data = cast(NativeGroupProvider, provider).update_groups(
                        device, changes
                    )
                    if data is not None:
                        self.persist_device_blob(device, provider.blob_name, data)

    def link_com_object_to_ga(
        self,
        com_object_id: int,
        group_address_id: int,
        is_sending: bool = False,
        *,
        on_refused: Callable[[str], None] | None = None,
    ) -> int | None:
        """Link a group object to a group address; the id of the link, or None when it was
        refused. ``on_refused`` gets the reason when KNX Secure does not allow the link."""
        if self._pid is None or self._link_blocked(com_object_id, group_address_id):
            return None
        from xknxeditor.proj import GroupAddressSecurityError

        def refuse(reason: str) -> None:
            self._log.error(reason)
            if on_refused is not None:
                on_refused(reason)

        with self._svc.address_for_link(
            self._pid, group_address_id, com_object_id
        ) as ga:
            if ga is None:
                return None
            if self._link_would_unsecure(com_object_id, ga):
                refuse(S.GA_SECURE_REQUIRED)
                return None
            full = self._security_tables_overflow(
                com_object_id, ga, is_sending=is_sending
            )
            if full is not None:
                refuse(S.GA_SECURE_TABLES_FULL.format(device=full))
                return None
            derive = self._dpt_to_derive_on_link(com_object_id, ga)
            step = functools.partial(
                self._svc.link_com_object,
                self._pid,
                com_object_id,
                group_address_id,
                sending=is_sending,
                derive_datapoint_type=derive,
                target=self._object_history_target_of(com_object_id),
            )
            if self._step_blocked(step):
                return None
            try:
                with self.noticing_unsecured():
                    link_id = step()
            except GroupAddressSecurityError:
                refuse(S.GA_SECURE_LINK_REFUSED)
                return None
        self._bump(structural=False)
        return link_id

    def set_com_object_sending(self, com_object_id: int, group_address_id: int) -> bool:
        """Let a group object send on this one of the group addresses it is linked to, in place
        of the one it sent on, as one undo step. Checked like a new link; refused also when the
        device's plug-in configuration decides on it. Returns whether the object sends on the
        group address now; raises ``ValueError`` when it is not linked to it."""
        if self._pid is None:
            return False
        link = next(
            (
                link
                for link in self.get_links_for_com_object(com_object_id)
                if link.group_address_id == group_address_id
            ),
            None,
        )
        if link is None:
            raise ValueError("The group object is not linked to this group address")
        if link.is_sending:
            return True
        if self._plugin_decides_sending(com_object_id):
            self._refuse_edit(S.PLUGIN_DECIDES_SENDING)
            return False
        with self._svc.address_for_link(
            self._pid, group_address_id, com_object_id
        ) as ga:
            if ga is None:
                return False
            full = self._security_tables_overflow(com_object_id, ga, link.id)
            if full is not None:
                self._refuse_edit(S.GA_SECURE_TABLES_FULL.format(device=full))
                return False
            step = functools.partial(
                self._svc.set_com_object_sending,
                self._pid,
                link.id,
                target=self._object_history_target_of(com_object_id),
            )
            if self._step_blocked(step):
                return False
            # A type that differs is told, as on linking. The address keeps the one it has.
            self._dpt_to_derive_on_link(com_object_id, ga)
            step()
        self._bump(structural=False)
        return True

    def _plugin_decides_sending(self, com_object_id: int) -> bool:
        """Whether the plug-in configuration of the group object's device decides on which
        address the object sends, so that the project's choice would not reach the device."""
        from editor_gui.plugin_providers import SendingAddressProvider, provider_for

        entry = self._objects_by_id().get(com_object_id)
        if entry is None:
            return False
        device, co = entry
        provider = provider_for(device)
        return isinstance(
            provider, SendingAddressProvider
        ) and provider.decides_sending(device, co.id)

    def _object_history_target_of(self, co_db_id: int) -> str:
        """The group object with the database id ``co_db_id`` as the history names it ("" when
        it is not shown)."""
        entry = self._objects_by_id().get(co_db_id)
        return object_history_target(*entry) if entry else ""

    def _com_object_dpt_token(self, co_db_id: int) -> str | None:
        """The ETS DPT token of a com-object (resolved via the cached device view-models)."""
        entry = self._objects_by_id().get(co_db_id)
        return entry[1].dpt.token if entry else None

    def _dpt_to_derive_on_link(
        self, com_object_id: int, ga: "LinkAddress"
    ) -> str | None:
        """DPT token to type the group address with on link, or ``None`` to leave it.

        Only an empty group-address DPT is filled; a differing existing one is kept (and logged),
        never overwritten.
        """
        token = self._com_object_dpt_token(com_object_id)
        if not token:
            return None
        if not ga.datapoint_type:
            return token
        if ga.datapoint_type != token:
            self._log.warning(
                "linked com-object DPT differs from group address DPT; keeping existing",
                group_address=format_ga(ga.address, self.group_address_style),
                existing=ga.datapoint_type,
                com_object=token,
            )
        return None

    def unlink_com_object_from_ga(
        self,
        assignment_id: int,
        com_object_id: int = 0,
        group_address_id: int = 0,
        is_sending: bool = False,
    ) -> None:
        if self._pid is None:
            return
        co_db_id = com_object_id or self._svc.com_object_of_link(
            self._pid, assignment_id
        )
        if self.programming_conflict(None) is not None and any(
            self._edit_blocked(node)
            for node in self._svc.devices_affected_by_unlink(self._pid, assignment_id)
        ):
            return
        step = functools.partial(
            self._svc.unlink_com_object,
            self._pid,
            assignment_id,
            target=self._object_history_target_of(co_db_id) if co_db_id else "",
        )
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump(structural=False)

    def create_function(
        self, space_id: int, function_type: str, name: str
    ) -> int | None:
        if self._pid is None:
            return None
        fid = self._svc.create_function(self._pid, space_id, function_type, name)
        self._bump(structural=False)
        return fid

    def remove_function(self, function_id: int) -> None:
        if self._pid is None:
            return
        self._svc.remove_function(self._pid, function_id)
        self._bump(structural=False)

    def move_function(self, function_id: int, space_id: int) -> None:
        """Put a building function into another space ("Move to"), after its functions;
        undoable."""
        if self._pid is None:
            return
        self._svc.move_function(self._pid, function_id, space_id)
        self._bump(structural=False)

    def rename_function(self, function_id: int, name: str) -> None:
        if self._pid is None:
            return
        self._svc.rename_function(self._pid, function_id, name)
        self._bump(structural=False)

    def set_function_type(self, function_id: int, function_type: str) -> None:
        if self._pid is None:
            return
        self._svc.set_function_type(self._pid, function_id, function_type)
        self._bump(structural=False)

    def add_function_group_address(
        self, function_id: int, group_address_id: int, role: str = ""
    ) -> int | None:
        if self._pid is None:
            return None
        link_id = self._svc.add_function_group_address(
            self._pid, function_id, group_address_id, role
        )
        self._bump(structural=False)
        return link_id

    def remove_function_group_address(self, link_id: int) -> None:
        if self._pid is None:
            return
        self._svc.remove_function_group_address(self._pid, link_id)
        self._bump(structural=False)

    @io_guarded(list)
    @revision_cached
    def get_unassigned_devices(self) -> "list[SpaceDeviceInfo]":
        # Per-frame read (Spaces panel "Without space" section): guard it like the other tree reads
        # so it bails to an empty list while a background import holds the IO lock and rewrites the
        # schema — an unguarded query races the DDL and SQLite raises "malformed database schema".
        if self._pid is None:
            return []
        return self._svc.unassigned_devices(self._pid, _INSTALLATION)

    def create_space(
        self, parent_id: int | None, space_type: str, name: str, usage: str = ""
    ) -> int | None:
        """A new space; a room with its ``usage`` (a SpaceUsage id, "" for none). Raises
        ``SpaceRuleError`` when its parent cannot hold its type (see ``space_rules``)."""
        if self._pid is None:
            return None
        sid = self._svc.create_space(
            self._pid,
            _INSTALLATION,
            space_type,
            name,
            parent_id,
            usage=usage,
            usage_text=usage_label(usage) if usage else "",
        )
        self._bump(structural=False)
        return sid

    def rename_space(self, space_id: int, name: str) -> None:
        if self._pid is None:
            return
        self._svc.rename_space(self._pid, space_id, name)
        self._bump(structural=False)

    def _main_line(self, area_id: int) -> _Line | None:
        """The main line (address 0) of the area ``area_id``."""
        return next((ln for ln in self.get_lines(area_id) if ln.line_number == 0), None)

    def find_topology(self, kind: str, element_id: int) -> "_Area | _Line | None":
        """The area or line ``element_id``; None when it does not exist (any more)."""
        if kind == "area":
            return next((a for a in self.get_areas() if a.id == element_id), None)
        self._ensure_topology_cache()
        return next(
            (
                ln
                for lines in (self._lines_cache or {}).values()
                for ln in lines
                if ln.id == element_id
            ),
            None,
        )

    def _backbone_details(self, area_id: int) -> "ElementDetails | None":
        """The backbone (area 0 with its line 0.0) and the IP routing of the installation."""
        area = self.find_topology("area", area_id)
        if self._pid is None or not isinstance(area, _Area) or area.area_number != 0:
            return None
        main = self._main_line(area_id)
        attributes = self._svc.installation_attributes(self._pid)
        return ElementDetails(
            "backbone",
            area_id,
            "backbone",
            area.name,
            area.description,
            "",
            "",
            status=self.completion_status("area", area_id),
            has_address=False,
            medium=main.medium_type if main is not None else None,
            latency=_int_or(attributes.get("IPRoutingLatencyTolerance"), 2000),
            multicast_address=attributes.get("IPRoutingMulticastAddress")
            or DEFAULT_MULTICAST_ADDRESS,
            backbone_security=attributes.get("IPRoutingBackboneSecurity") or "Auto",
            bus_access=((main.bus_access or {}).get("Parameter", "") if main else ""),
            bus_connection=format_bus_access(main.bus_access if main else None),
        )

    def backbone_bus_connection(self) -> tuple[str, str] | None:
        """The backbone's bus connection: its ``Parameter`` and its name as shown; None for
        "Automatic" (or without a project). An online operation that finds no open connection
        connects through it."""
        area = next((a for a in self.get_areas() if a.area_number == 0), None)
        main = self._main_line(area.id) if area is not None else None
        access = main.bus_access if main is not None else None
        if not access or not access.get("Parameter"):
            return None
        return access["Parameter"], format_bus_access(access)

    def set_backbone_bus_connection(self, parameter: str) -> None:
        """Set the backbone's bus connection: the ``Parameter`` of its ``<BusAccess>``, "" for
        "Automatic"; undoable."""
        area = next((a for a in self.get_areas() if a.area_number == 0), None)
        main = self._main_line(area.id) if area is not None else None
        if self._pid is None or main is None or main.main_segment_id is None:
            return
        self._svc.set_segment_bus_access(
            self._pid, main.main_segment_id, parameter or None
        )
        self._bump(structural=False)

    def set_element_backbone_security(self, mode: str) -> str | None:
        """Set the security of the backbone's IP routing ("Auto", "On" or "Off"); the reason it
        cannot be, or None."""
        from xknxeditor.proj import ProjectPasswordRequired

        try:
            self.set_backbone_security(None if mode == "Auto" else mode)
        except ProjectPasswordRequired:
            return S.SECURE_DOWNLOAD_PASSWORD_REQUIRED
        return None

    def set_ip_routing(
        self, *, latency: int | None = None, multicast_address: str | None = None
    ) -> str | None:
        """Set the backbone's network latency (ms) or routing multicast address; the reason it
        cannot be, or None. The devices whose download writes it have to be downloaded."""
        if self._pid is None:
            return None
        if self._refuse_edit(self._routing_conflict()):
            return None
        try:
            self._svc.set_ip_routing(
                self._pid,
                latency=latency,
                multicast_address=multicast_address,
                latency_devices=self.latency_devices() if latency is not None else (),
                multicast_devices=self.multicast_address_devices()
                if multicast_address is not None
                else (),
            )
        except ValueError:
            return (
                S.MULTICAST_ADDRESS_INVALID
                if multicast_address is not None
                else S.LATENCY_INVALID
            )
        self._bump(structural=False)
        return None

    def _element_segment(self, kind: str, element_id: int) -> int | None:
        """The segment whose medium an area, the backbone, a line or a segment shows: the main
        segment of the main line, of the line, or the segment itself."""
        if kind == "segment":
            return element_id
        if kind in ("area", "backbone"):
            main = self._main_line(element_id)
            return main.main_segment_id if main is not None else None
        line = self.find_line(element_id) if kind == "line" else None
        return line.main_segment_id if line is not None else None

    def set_element_domain_address(
        self, kind: str, element_id: int, text: str | None
    ) -> str | None:
        """Set the domain address of an RF, PL or IoT line or segment as entered (``text``), or
        generate a new one (None); undoable. The reason it cannot be, or None."""
        segment_id = self._element_segment(kind, element_id)
        if segment_id is not None and self._segment_settings_blocked(segment_id):
            return None
        found = self.segment_medium(segment_id) if segment_id is not None else None
        if self._pid is None or segment_id is None or found is None:
            return None
        try:
            address = None if text is None else parse_domain_address(found[0], text)
            self._svc.set_domain_address(self._pid, segment_id, address)
        except MediumError as error:
            return medium_error_text(error)
        self._bump()
        return None

    def _refused_segment_media(self, segment: _Segment) -> dict[str, str]:
        """The media a sub-segment may not be changed to, with the reason: IoT on a line that
        is not IP (or IoT)."""
        from xknxeditor.proj.core.medium import MEDIUM_IOT, MEDIUM_IP

        line = self.find_line(segment.line_id)
        if line is None or line.medium_type in (MEDIUM_IP, MEDIUM_IOT):
            return {}
        area = next((a for a in self.get_areas() if a.id == line.area_id), None)
        prefix = f"{area.area_number}.{line.line_number}" if area is not None else ""
        name = line_display_name(area.area_number if area else 0, line)
        return {
            MEDIUM_IOT: S.MEDIUM_ERROR_SUB_SEGMENT_IOT.format(
                segment=segment_display_name(segment.name, segment.medium_type),
                line=f"{prefix} {name}".strip(),
            )
        }

    def element_details(self, kind: str, element_id: int) -> "ElementDetails | None":
        """What the details of an area, line, segment, group range, group address or building
        function show; None when it does not exist (any more)."""
        if kind == "segment":
            segment = self.find_segment(element_id)
            if segment is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "segment",
                segment.name,
                segment.description,
                "",
                "",
                status=self.completion_status(kind, element_id),
                has_address=False,
                medium=segment.medium_type,
                refused_media=self._refused_segment_media(segment),
                domain_address=format_domain_address(
                    segment.medium_type, segment.domain_address
                ),
            )
        if kind == "backbone":
            return self._backbone_details(element_id)
        if kind in ("area", "line"):
            element = self.find_topology(kind, element_id)
            status = self.completion_status(kind, element_id)
            if isinstance(element, _Area):
                main = self._main_line(element.id)
                return ElementDetails(
                    kind,
                    element_id,
                    "area",
                    element.name,
                    element.description,
                    "",
                    str(element.area_number),
                    status=status,
                    medium=main.medium_type if main is not None else None,
                    domain_address=format_domain_address(
                        main.medium_type, main.domain_address
                    )
                    if main is not None
                    else "",
                )
            if isinstance(element, _Line):
                area = self.find_topology("area", element.area_id)
                prefix = f"{area.area_number}." if isinstance(area, _Area) else ""
                return ElementDetails(
                    kind,
                    element_id,
                    "line",
                    element.name,
                    element.description,
                    prefix,
                    str(element.line_number),
                    status=status,
                    medium=element.medium_type,
                    domain_address=format_domain_address(
                        element.medium_type, element.domain_address
                    ),
                )
            return None
        if kind == "function":
            function = self.find_function(element_id)
            if function is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "function",
                function.name,
                function.description,
                "",
                "",
                status=self.completion_status(kind, element_id),
                has_address=False,
            )
        if kind == "trade":
            trade = self.find_trade(element_id)
            if trade is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "trade",
                trade.name,
                trade.description,
                "",
                "",
                status=self.completion_status(kind, element_id),
                has_address=False,
                number=trade.number,
            )
        if kind == "group_address":
            ga = self.get_group_address(element_id)
            if ga is None:
                return None
            return ElementDetails(
                kind,
                element_id,
                "group_address",
                ga.name,
                ga.description,
                "",
                ga.address,
                security=ga.security_mode or "Auto",
                forced_by=ga.forced_by,
                central=ga.central,
                datapoint_type=ga.datapoint_type or "",
                written_by_another_program=ga.written_by_another_program,
                written_by_another_program_from=ga.written_by_another_program_from,
            )
        if kind == "group_range":
            found = _find_range(self.get_group_range_tree(), element_id, 0)
            if found is None:
                return None
            node, depth = found
            security = node.security_mode or "Auto"
            if not node.address:  # Free style: groups without a number
                return ElementDetails(
                    kind,
                    element_id,
                    "group_range",
                    node.name,
                    node.description,
                    "",
                    f"{node.range_start}\u2013{node.range_end}",
                    editable=False,
                    security=security,
                    forced_by=node.forced_by,
                    written_by_another_program=node.written_by_another_program,
                    written_by_another_program_from=node.written_by_another_program_from,
                )
            prefix, _, number = node.address.rpartition("/")
            return ElementDetails(
                kind,
                element_id,
                "middle_group" if depth else "main_group",
                node.name,
                node.description,
                f"{prefix}/" if prefix else "",
                number,
                security=security,
                forced_by=node.forced_by,
                written_by_another_program=node.written_by_another_program,
                written_by_another_program_from=node.written_by_another_program_from,
            )
        return None

    def rename_element(self, kind: str, element_id: int, name: str) -> None:
        details = self.element_details(kind, element_id)
        if details is None or details.name == name:
            return
        if kind in ("area", "backbone"):
            self.rename_area(element_id, details.name, name)
        elif kind == "line":
            self.rename_line(element_id, details.name, name)
        elif kind == "segment":
            self.rename_segment(element_id, name)
        elif kind == "group_range":
            self.rename_group_range(element_id, name)
        elif kind == "group_address":
            self.rename_group_address(element_id, name)
        elif kind == "function" and name:
            self.rename_function(element_id, name)
        elif kind == "trade":
            self.set_trade_field(element_id, "name", name)

    def set_element_description(
        self, kind: str, element_id: int, description: str
    ) -> None:
        if kind in ("area", "line", "backbone"):
            self.set_topology_description(_stored_kind(kind), element_id, description)
            return
        details = self.element_details(kind, element_id)
        if self._pid is None or details is None or details.description == description:
            return
        if kind == "segment":
            self._svc.set_topology_description(self._pid, kind, element_id, description)
        elif kind == "trade":
            self._svc.set_trade_field(self._pid, element_id, "description", description)
        elif kind == "function":
            self._svc.set_function_description(self._pid, element_id, description)
        else:
            self._svc.set_group_description(self._pid, kind, element_id, description)
        self._bump(structural=False)

    def set_element_medium(
        self, kind: str, element_id: int, medium_type: str
    ) -> str | None:
        """Change the medium of a line or a segment, of an area's main line (the backbone's
        for the backbone); the reason it cannot be, or None."""
        try:
            if kind in ("area", "backbone"):
                main = self._main_line(element_id)
                if main is not None:
                    self.set_line_medium(main.id, medium_type)
            elif kind == "line":
                self.set_line_medium(element_id, medium_type)
            elif kind == "segment":
                self.set_segment_medium(element_id, medium_type)
        except MediumError as error:
            return medium_error_text(error)
        return None

    def set_element_address(self, kind: str, element_id: int, text: str) -> str | None:
        """Give the element another address; the reason it cannot be, or None."""
        from xknxeditor.proj import GroupAddressSecurityError

        if kind in ("area", "line"):
            return self.set_topology_address(kind, element_id, text)
        details = self.element_details(kind, element_id)
        if self._pid is None or details is None or details.address == text.strip():
            return None
        if kind == "group_address":
            try:
                ok = self.set_group_address_address(element_id, text.strip())
            except GroupAddressSecurityError as error:
                return str(error)
            return None if ok else S.GA_RENUMBER_FAILED
        if self._range_blocked(element_id):
            return None
        middle = details.title_kind == "middle_group"
        invalid = (
            S.GROUP_MIDDLE_NUMBER_INVALID if middle else S.GROUP_MAIN_NUMBER_INVALID
        )
        try:
            number = int(text.strip())
        except ValueError:
            return invalid
        if not 0 <= number <= (7 if middle else 31):
            return invalid
        step = functools.partial(
            self._svc.set_group_range_number, self._pid, element_id, number
        )
        # Also a coupler used as Security Proxy, which is linked to none of the addresses.
        if self._step_blocked(step):
            return None
        reason = S.TOPOLOGY_ADDRESS_IN_USE.format(address=f"{details.prefix}{number}")
        try:
            with self._native_group_edit():
                step()
                # What fails now is a panel that cannot take the new addresses.
                reason = S.GA_RENUMBER_FAILED
        except ReservedGroupAddressError as error:
            return S.GROUP_NUMBER_RESERVED.format(
                address=error.address, reserved=error.reserved
            )
        except ValueError as error:
            # A group that holds a group address or a group beside its own.
            if "is taken" in str(error):
                return S.GROUP_MOVE_ADDRESS_TAKEN
            return reason
        self._bump()
        return None

    def set_topology_description(
        self, kind: str, element_id: int, description: str
    ) -> None:
        element = self.find_topology(kind, element_id)
        if self._pid is None or element is None or element.description == description:
            return
        self._svc.set_topology_description(self._pid, kind, element_id, description)
        self._bump(structural=False)

    def set_topology_address(self, kind: str, element_id: int, text: str) -> str | None:
        """Give an area or a line another address (its devices' addresses change with it); the
        reason it cannot be, or None."""
        if self._topology_blocked(kind, element_id, changes_addresses=True):
            return
        if self._pid is None:
            return None
        try:
            address = int(text.strip())
        except ValueError:
            return S.TOPOLOGY_ADDRESS_INVALID
        if not 0 <= address <= 15:
            return S.TOPOLOGY_ADDRESS_INVALID
        element = self.find_topology(kind, element_id)
        current = (
            None
            if element is None
            else element.area_number
            if isinstance(element, _Area)
            else element.line_number
        )
        if current is None or current == address:
            return None
        step = functools.partial(
            self._svc.set_topology_address,
            self._pid,
            kind,
            element_id,
            address,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step) or self._place_full(step):
            return None
        try:
            step()
        except ValueError:
            return S.TOPOLOGY_ADDRESS_IN_USE.format(address=address)
        self._bump()
        return None

    def find_space(self, space_id: int) -> "SpaceInfo | None":
        """The space ``space_id`` of the building tree."""

        def search(spaces: "list[SpaceInfo]") -> "SpaceInfo | None":
            for space in spaces:
                if space.id == space_id:
                    return space
                found = search(space.children)
                if found is not None:
                    return found
            return None

        return search(self.get_space_tree())

    def find_function(self, function_id: int) -> "FunctionInfo | None":
        """The building function ``function_id``."""

        def search(spaces: "list[SpaceInfo]") -> "FunctionInfo | None":
            for space in spaces:
                for function in space.functions:
                    if function.id == function_id:
                        return function
                found = search(space.children)
                if found is not None:
                    return found
            return None

        return search(self.get_space_tree())

    def set_space_number(self, space_id: int, number: str) -> None:
        if self._pid is None:
            return
        self._svc.set_space_number(self._pid, space_id, number)
        self._bump(structural=False)

    def set_space_description(self, space_id: int, description: str) -> None:
        if self._pid is None:
            return
        self._svc.set_space_description(self._pid, space_id, description)
        self._bump(structural=False)

    def set_space_usage(self, space_id: int, usage: str) -> None:
        """Set a room's use: a SpaceUsage id of the master data, "" for none."""
        space = self.find_space(space_id)
        if self._pid is None or space is None or space.usage == usage:
            return
        self._svc.set_space_usage(
            self._pid, space_id, usage, usage_label(usage) if usage else ""
        )
        self._bump(structural=False)

    def current_line(self, space_id: int) -> "tuple[int, SpaceInfo] | None":
        """The Current Line of a space: the line's id and the space that sets it, the space itself
        or the nearest one above it that has one; None when none has."""

        def path(spaces: "list[SpaceInfo]") -> "list[SpaceInfo] | None":
            for space in spaces:
                if space.id == space_id:
                    return [space]
                below = path(space.children)
                if below is not None:
                    return [space, *below]
            return None

        for space in reversed(path(self.get_space_tree()) or []):
            if space.default_line_id is not None:
                return space.default_line_id, space
        return None

    def line_choices(self) -> list[tuple[int, str]]:
        """Every line of the topology as its id and its text ("1.1 Name"), in address order; a
        backbone or main line without a name is called after its medium ("1.0 TP main line")."""
        return [
            (
                line.id,
                f"{area.area_number}.{line.line_number} {line_display_name(area.area_number, line)}".rstrip(),
            )
            for area in sorted(self.get_areas(), key=lambda a: a.area_number)
            for line in sorted(self.get_lines(area.id), key=lambda ln: ln.line_number)
        ]

    def set_space_default_line(self, space_id: int, line_id: int | None) -> None:
        """Set a space's own Current Line, or clear it with ``line_id`` None; undoable."""
        space = self.find_space(space_id)
        if self._pid is None or space is None or space.default_line_id == line_id:
            return
        self._svc.set_space_default_line(self._pid, space_id, line_id)
        self._bump(structural=False)

    def move_space(self, space_id: int, new_parent_id: int | None) -> str | None:
        """Put a space below another one (None: at the top level); undoable. The reason it
        cannot go there, or None."""
        if self._pid is None:
            return None
        try:
            self._svc.move_space(self._pid, space_id, new_parent_id)
        except SpaceRuleError as error:
            return space_error_text(error)
        self._bump(structural=False)
        return None

    def remove_space(self, space_id: int) -> None:
        if self._pid is None:
            return
        self._svc.remove_space(self._pid, space_id)
        self._bump(structural=False)

    # --- trades ---------------------------------------------------------------------------

    @io_guarded(list)
    @revision_cached
    def get_space_devices(self) -> "list[SpaceDeviceInfo]":
        """Every device of the project, as the Buildings view lists them (to put into a
        trade)."""
        if self._pid is None:
            return []
        return self._svc.space_devices(self._pid, _INSTALLATION)

    @io_guarded(list)
    @revision_cached
    def get_trade_tree(self) -> list["TradeInfo"]:
        """The trades of the Buildings view, each with its sub-trades and devices."""
        if self._pid is None:
            return []
        return self._svc.trade_tree(self._pid, _INSTALLATION)

    def find_trade(self, trade_id: int) -> "TradeInfo | None":
        """The trade ``trade_id``; None when it does not exist (any more)."""

        def search(trades: "list[TradeInfo]") -> "TradeInfo | None":
            for trade in trades:
                if trade.id == trade_id:
                    return trade
                found = search(trade.children)
                if found is not None:
                    return found
            return None

        return search(self.get_trade_tree())

    def create_trade(self, parent_id: int | None, name: str) -> int | None:
        """A new trade below ``parent_id`` (at the top level for None); undoable."""
        if self._pid is None:
            return None
        trade_id = self._svc.create_trade(self._pid, _INSTALLATION, name, parent_id)
        self._bump(structural=False)
        return trade_id

    def set_trade_field(self, trade_id: int, field: str, value: str) -> None:
        """Set a trade's name, number or description; undoable."""
        if self._pid is None:
            return
        self._svc.set_trade_field(self._pid, trade_id, field, value)
        self._bump(structural=False)

    def move_trade(self, trade_id: int, new_parent_id: int | None) -> None:
        """Put a trade below another one (None: at the top level); undoable. Raises
        ``ValueError`` for a move into itself or below itself."""
        if self._pid is None:
            return
        self._svc.move_trade(self._pid, trade_id, new_parent_id)
        self._bump(structural=False)

    def remove_trade(self, trade_id: int) -> None:
        """Delete a trade with its sub-trades (the devices stay); undoable."""
        if self._pid is None:
            return
        self._svc.remove_trade(self._pid, trade_id)
        self._bump(structural=False)

    def add_trade_device(self, trade_id: int, node_id: int) -> None:
        """Put a device into a trade; undoable."""
        if self._pid is None:
            return
        self._svc.add_trade_device(self._pid, trade_id, node_id)
        self._bump(structural=False)

    def remove_trade_device(self, trade_id: int, node_id: int) -> None:
        """Take a device out of a trade (it stays in the project); undoable."""
        if self._pid is None:
            return
        self._svc.remove_trade_device(self._pid, trade_id, node_id)
        self._bump(structural=False)

    def set_device_space(self, device_id: int, space_id: int | None) -> str | None:
        """Put a device into a space (None: into none); undoable. The reason it cannot go
        there (a space that holds no devices), or None."""
        if self._pid is None:
            return None
        try:
            self._svc.set_device_space(self._pid, device_id, space_id)
        except SpaceRuleError as error:
            return space_error_text(error)
        self._bump(structural=False)
        return None

    def undo(self) -> bool:
        if self._pid is None:
            return False
        # Before the step's values are set back: what a calculation anew wrote is stored.
        self._store_calculated()
        peek = self._svc.peek_undo(self._pid)
        pid = self._pid
        if peek is not None and (
            self._history_blocked(*peek)
            or self._step_blocked(lambda: self._svc.undo(pid))
        ):
            return False
        result = self._svc.undo(self._pid)
        if result:
            self._read_code_page()
            if peek is not None and _changes_application(*peek):
                self._repair_bus_interfaces()
            self._refresh_after_history(peek, undo=True)
        return result

    def redo(self) -> bool:
        if self._pid is None:
            return False
        self._store_calculated()
        peek = self._svc.peek_redo(self._pid)
        pid = self._pid
        if peek is not None and (
            self._history_blocked(*peek)
            or self._step_blocked(lambda: self._svc.redo(pid))
        ):
            return False
        result = self._svc.redo(self._pid)
        if result:
            self._read_code_page()
            if peek is not None and _changes_application(*peek):
                self._repair_bus_interfaces()
            self._refresh_after_history(peek, undo=False)
        return result

    def _refresh_after_history(
        self, peek: "tuple[str, dict[str, Any]] | None", *, undo: bool
    ) -> None:
        """Refresh views after an undo/redo. A plain parameter change is applied *in place* on the
        affected device (like a live edit); a composite param+com-object change rebuilds only that one
        device (its com-object rows changed in the DB) — both instant, instead of discarding and
        re-parsing every device's dynamic UI. Links, group addresses and device names leave the
        devices as they are. Anything else falls back to a full structural rebuild, also a step
        that changes several devices or the address of a line or an area.

        A device whose parameter values the step sets is calculated anew from them (every Assign
        that applies writes its target, see Device.calculate_anew): at once when it is the only
        one or in use, else at its first use."""
        if peek is None:
            self._bump(structural=True)
            return
        event_type, data = peek
        calculated = _parameter_devices(event_type, data)
        self._forget_rejected_inputs(calculated)
        if self._devices_cache is not None:
            if self._devices_kept(event_type, data, undo=undo):
                self._bump(structural=False)
                return
            if event_type == "SetParameter":
                value = data.get("old_value") if undo else data.get("value")
                device = self.find_device_by_node_id(int(data["device_id"]))
                if device is not None:
                    device.apply_param_values(
                        {str(data["ref_id"]): None if value is None else str(value)}
                    )
                    self._calculate_anew(calculated, now=True)
                    self._bump(structural=False)
                    return
            elif event_type in _NOT_IN_DEVICES_EVENTS:
                self._bump(structural=False)
                return
            elif event_type in ("Composite", "SyncDeviceComObjects"):
                changed = _changed_devices(event_type, data)
                built = {device.node_id for device in self._devices_cache}
                # Several devices: a full rebuild, which builds only the changed ones again.
                # Also one whose application is missing: only that lists it anew.
                if changed is not None and len(changed) <= 1 and changed <= built:
                    for node_id in changed:
                        self._refresh_device(node_id)
                    self._calculate_anew(calculated, now=True)
                    self._bump(structural=False)
                    return
        self._bump(structural=True)
        self._calculate_anew(calculated)

    def _devices_kept(
        self, event_type: str, data: dict[str, Any], *, undo: bool
    ) -> bool:
        """Whether an undone/redone step leaves the built devices valid, each of its events being
        one of ``_DEVICES_KEPT_EVENTS``. The names and descriptions it sets are then set on the
        devices, as the edits do; a device that is not built (its application is missing) is
        only listed anew by a full rebuild."""
        events = list(_single_events(event_type, data))
        if any(kind not in _DEVICES_KEPT_EVENTS for kind, _ in events):
            return False
        texts: dict[tuple[int, str], Any] = {}
        for kind, event in reversed(events) if undo else events:
            if kind in ("SetDeviceName", "SetDeviceDescription"):
                text = "name" if kind == "SetDeviceName" else "description"
                value = event.get(f"old_{text}" if undo else text)
                texts[int(event["device_id"]), text] = value
        if texts:
            devices = {d.node_id: d for d in self.devices}
            if any(
                value is None or node_id not in devices
                for (node_id, _), value in texts.items()
            ):
                return False
            for (node_id, text), value in texts.items():
                setattr(devices[node_id], text, str(value))
        return True

    @io_guarded(lambda: False)
    def can_undo(self) -> bool:
        return self._pid is not None and self._svc.can_undo(self._pid)

    @io_guarded(lambda: False)
    def can_redo(self) -> bool:
        return self._pid is not None and self._svc.can_redo(self._pid)

    @property
    @io_guarded(lambda: 0)
    def cursor(self) -> int:
        return self._svc.cursor(self._pid) if self._pid is not None else 0

    def require_unchanged(self) -> None:
        """Raise a ``ProjectWriteError`` when another editor has changed the project since it was
        opened here. Asked before a device is written: it would get what is out of date, and the
        project could not record it."""
        if self._pid is not None:
            self._svc.require_unchanged(self._pid)

    @contextlib.contextmanager
    def keep_used_addresses(self) -> Generator[None]:
        """For many edits in a row that are not :meth:`one_undo_step`: finding the next free group
        address reads those in use only once."""
        if self._pid is None:
            yield
            return
        with self._svc.keep_used_addresses(self._pid):
            yield

    @contextlib.contextmanager
    def rollback_on_error(
        self, *, enabled: bool = True, group: bool = False
    ) -> Generator[None]:
        """On an exception, undo the edits made inside and restore the prior redo history.

        Group the edits before undo when the caller intended them as one step.
        Otherwise, undo each separately so every step gets its usual view refresh.
        """
        pid = self._pid
        if not enabled or pid is None:
            yield
            return
        # The GUI cursor can report zero while another thread holds the I/O lock.
        start = self._svc.cursor(pid)
        # The first edit inside drops the undone steps; a failure puts them back.
        redo = self._svc.redo_branch(pid)
        try:
            yield
        except Exception as exc:
            if self._pid == pid and self._svc.cursor(pid) > start:
                if group:
                    self._svc.group_since(pid, start)
                while self._svc.cursor(pid) > start:
                    if not self.undo():
                        raise RuntimeError("Could not roll back project edits") from exc
                self._svc.restore_redo(pid, redo)
            raise

    @contextlib.contextmanager
    def whole_copy(self, replaced: Device | None = None) -> Generator[None]:
        """For copies made in many edits: either all of them or none. The security tables are
        not checked for each edit inside but once all are made, when it is clear which group
        addresses are secured. When a device has no room there, ``SecurityTablesFull`` names it.
        ``replaced``: the copy takes the place of this device, whose tables may have been too
        large already. On an exception the edits made inside are undone and the history is left
        as it was."""
        if self._pid is None or self._tables_checked_later:
            yield
            return
        pid = self._pid
        with (
            self.noticing_unsecured(),
            self._svc.keep_security_tables(pid),
            self.rollback_on_error(group=True),
        ):
            before = self._svc.security_table_sizes(pid)
            existing = {device.id for device in self._svc.devices(pid)}
            self._tables_checked_later = True
            try:
                yield
            finally:
                self._tables_checked_later = False
            # A device that is not commissioned securely has no copies that are.
            if before and (
                reason := self._copies_full_reason(before, existing, replaced)
            ):
                raise SecurityTablesFull(reason)

    @contextlib.contextmanager
    def one_undo_step(
        self,
        label: str | Callable[[], str] | None = None,
        *,
        atomic: bool = False,
        structural: bool = True,
    ) -> Generator[None]:
        """The edits made inside as one undo step (``label`` naming it in the history, or giving
        the name once they are made), as one drop of several elements is. ``atomic``: when an
        edit inside fails, the edits made before it are undone and the history is left as it
        was, its undone steps included. Use ``structural=False`` when the edits leave
        the device structure intact, as with group-address links."""
        if self._pid is None:
            yield
            return
        pid, start = self._pid, self._svc.cursor(self._pid)
        # Once for all edits: one can fill a table that a later one empties, and each look at
        # what is secured evaluates the whole project.
        with self.noticing_outgrown(), self._noticing_unsecured_once():
            try:
                with (
                    self._svc.keep_security_tables(pid),
                    self._svc.keep_used_addresses(pid),
                    self.rollback_on_error(enabled=atomic, group=True),
                ):
                    yield
            finally:
                if self._pid == pid and self._svc.cursor(pid) > start:
                    self._svc.group_since(
                        pid, start, label() if callable(label) else label
                    )
                    self._bump(structural=structural)

    def _paster(self, on_lost: OnLost | None = None) -> Paster | None:
        if self._pid is None:
            return None
        # Read once per source.
        plugin_data = functools.cache(self.plugin_data)
        return Paster(
            self._svc,
            self._pid,
            _INSTALLATION,
            self._copy_starts_at_zero,
            self.group_address_style,
            functools.partial(
                self._paste_device, plugin_data=plugin_data, on_lost=on_lost
            ),
            lambda source, node_id, targets: self.copy_plugin_groups(
                node_id, targets, plugin_data(source.id), on_lost
            ),
            self._has_product_data,
            self.placement_rules,
            lambda: self._device_roles()[1],
        )

    def paste(
        self,
        kind: PasteKind,
        ids: list[int],
        target: PasteTarget,
        options: PasteOptions,
        on_lost: OnLost | None = None,
    ) -> list[int]:
        """Paste Special: ``options.count`` copies of the elements ``ids`` of ``kind`` in
        ``target`` (see :mod:`.paste`), one undo step named after them; the ids of the copies.
        A group typed for new group addresses that does not exist yet is made first, an undo
        step of its own. ``on_lost`` is told what copied devices do not get (see
        :meth:`copy_plugin_data`). Raises ``PasteError`` when the paste cannot be made and
        ``SecurityTablesFull`` when the security tables of a device have no room for it.
        Whatever ends it, nothing is changed then."""
        paster = self._paster(on_lost)
        if paster is None or not ids:
            return []

        def paste() -> list[int]:
            with self.whole_copy():
                if options.group_addresses is GroupAddressCopy.CREATE_NEW:
                    with self.one_undo_step():
                        paster.target_range(options, create=True)
                with self.one_undo_step(paster.label(kind, ids, target)):
                    return paster.paste(kind, ids, target, options)

        created = self._checked_steps(paste, [])
        self._log.info("pasted", kind=kind, sources=len(ids), copies=len(created))
        return created

    def extended_copy_preview(
        self, ids: list[int], options: ExtendedCopyOptions
    ) -> dict[str, Any]:
        """What :meth:`extended_copy` would create, changing nothing (see
        :func:`.extended_copy.plan_summary`). Raises ``CopyOptionsError`` for options that
        cannot be used, ``KeyError`` for an unknown element or target, ``MediumError`` when the
        medium rules refuse the copy."""
        paster = self._paster()
        if paster is None or not ids:
            options.validated()
            return empty_summary()
        return plan_summary(plan_extended_copy(paster, ids, options), paster)

    def extended_copy(
        self,
        ids: list[int],
        options: ExtendedCopyOptions,
        *,
        accept_losses: bool = False,
        on_lost: OnLost | None = None,
    ) -> list[int]:
        """Extended Copy (Tools): ``options.count`` copies of the elements ``ids`` of
        ``options.source`` (devices by node id) with what is in them and their group addresses
        as ``options`` say (see :mod:`.extended_copy`). One undo step; the ids of the copies.
        Raises ``PasteError`` ("lost_group_addresses", "lost_devices", "lost_segments",
        "lost_lines", "lost_areas", "lost_product_data", "group_ranges") when not everything can
        be created and ``accept_losses`` is not set (nothing is changed then),
        ``CopyOptionsError`` for options that cannot be used, ``KeyError`` for an unknown element or target, ``MediumError`` when the medium
        rules refuse a copy and ``SecurityTablesFull`` when the security tables of a device
        have no room for it (nothing is changed then). ``on_lost`` is told what the copied
        devices do not get (see :meth:`copy_plugin_data`)."""
        paster = self._paster(on_lost)
        if paster is None or not ids:
            return []
        plan = plan_extended_copy(paster, ids, options)
        if not accept_losses:
            # What holds the others first: a lost line loses its devices too.
            for reason, lost in (
                ("lost_areas", plan.lost_areas),
                ("lost_lines", plan.lost_lines),
                ("lost_segments", plan.lost_segments),
                ("lost_devices", plan.lost_devices),
                ("lost_product_data", plan.lost_product_data),
                ("lost_group_addresses", plan.lost_group_addresses),
                ("group_ranges", plan.lost_group_ranges),
            ):
                if lost:
                    raise PasteError(reason)
        created: list[int] = []

        def label() -> str:
            return S.TOOLS_COPY_DONE(len(created)).format(count=len(created))

        def copy() -> list[int]:
            nonlocal created
            with self.whole_copy(), self.one_undo_step(label):
                created = paster.copy_planned(plan)
            return created

        created = self._checked_steps(copy, [])
        self._log.info(
            "extended copy",
            kind=options.source.value,
            sources=len(ids),
            copies=len(created),
        )
        return created

    @io_guarded(list)
    @revision_cached_by_args
    def extended_copy_sources(self, kind: SourceKind) -> list[tuple[int, str]]:
        """What Extended Copy can copy as ``kind`` (see :func:`.extended_copy.copy_sources`).
        The Tools window reads it several times in every frame."""
        if self._pid is None:
            return []
        return copy_sources(self._installation(), kind, self.group_address_style)

    def extended_copy_targets(
        self, kind: SourceKind, ids: list[int]
    ) -> list[tuple[int, str]]:
        """Where Extended Copy can put copies of the elements ``ids`` of ``kind`` (see
        :func:`.extended_copy.copy_targets`)."""
        return self._copy_targets(kind, self.extended_copy_level(kind, ids))

    @io_guarded(list)
    @revision_cached_by_args
    def _copy_targets(
        self, kind: SourceKind, level: str | None
    ) -> list[tuple[int, str]]:
        if self._pid is None:
            return []
        return copy_targets(self._installation(), kind, self.group_address_style, level)

    def extended_copy_level(self, kind: SourceKind, ids: list[int]) -> str | None:
        """For group ranges, the level copies are made at: "main" when ``ids`` hold a main
        group (middle groups then go along in copies of their main groups), else "middle" or
        (free style) "free"; None for none."""
        if kind is not SourceKind.GROUP_RANGES or not ids:
            return None
        by_id = self._copy_range_levels()
        levels = {by_id.get(i) for i in ids}
        for level in ("main", "free", "middle"):
            if level in levels:
                return level
        return None

    @io_guarded(dict)
    @revision_cached
    def _copy_range_levels(self) -> dict[int, str]:
        """The level of every group range (see :func:`.extended_copy.range_level`) by its id."""
        if self._pid is None:
            return {}
        style = self.group_address_style
        return {r.id: range_level(r, style) for r in self._installation().group_ranges}

    def move_pasted(
        self, kind: PasteKind, ids: list[int], target: PasteTarget
    ) -> str | None:
        """Paste what "Cut" took: move the elements ``ids`` of ``kind`` to ``target`` as their
        "Move to" or a drop does, all in one undo step; the reason it cannot be (what moved
        before stays moved, except that of several group addresses none is moved then), or
        None."""
        if self._pid is None:
            return None
        if not self.paste_exists(kind, tuple(ids)):
            return S.ELEMENT_DELETED
        if (
            kind == "group_address"
            and target.kind == "group_range"
            and target.element_id
            and len(ids) > 1
        ):
            return self.move_group_addresses(ids, target.element_id)
        # What is refused is a reason here too, not told on its own.
        token = raise_on_refusal.set(True)
        try:
            with self.one_undo_step():
                for ident in ids:
                    reason = self._move_to(kind, ident, target)
                    if reason:
                        return reason
        finally:
            raise_on_refusal.reset(token)
        return None

    def _move_to(self, kind: PasteKind, ident: int, target: PasteTarget) -> str | None:
        """Move one element (see :meth:`move_pasted`)."""
        place = target.element_id
        try:
            if kind == "device":
                return self._move_device_to(ident, target)
            if kind == "space" and target.kind == "space":
                return self.move_space(ident, place)
            if kind == "trade" and target.kind == "trade":
                self.move_trade(ident, place)
                return None
            if kind == "function" and target.kind == "space" and place is not None:
                self.move_function(ident, place)
                return None
            if kind == "line" and target.kind == "area" and place is not None:
                return self.move_line(ident, place)
            if kind == "segment" and place is not None:
                line = self._line_of_target(target)
                if line is not None:
                    return self.move_segment(ident, line)
            if kind == "group_address" and target.kind == "group_range" and place:
                return self.move_group_address(ident, place)
            # A Free style range also goes to the top (no place).
            free = self.group_address_style is GroupAddressStyle.FREE
            if (
                kind == "group_range"
                and target.kind == "group_range"
                and (place or free)
            ):
                return self.move_group_range(ident, place)
        except MediumError as error:
            return medium_error_text(error)
        except KeyError:
            return S.ELEMENT_DELETED
        except ValueError as error:
            return str(error)
        return S.PASTE_CANNOT_MOVE

    def _line_of_target(self, target: PasteTarget) -> int | None:
        """The line a segment pasted on ``target`` goes to: the line itself, a segment's line,
        an area's main line."""
        if target.element_id is None:
            return None
        if target.kind == "line":
            return target.element_id
        if target.kind == "segment":
            segment = self.find_segment(target.element_id)
            if segment is not None:
                return segment.line_id
            line = next(
                (
                    ln
                    for lines in (self._lines_cache or {}).values()
                    for ln in lines
                    if ln.main_segment_id == target.element_id
                ),
                None,
            )
            return line.id if line is not None else None
        if target.kind == "area":
            main = self._main_line(target.element_id)
            return main.id if main is not None else None
        return None

    def _move_device_to(self, node_id: int, target: PasteTarget) -> str | None:
        """A cut device pasted on ``target``: onto a segment, into a building part, or into a
        trade (out of the trades it was in)."""
        place = target.element_id
        if target.kind == "segment" and place is not None:
            self.move_device_to_segment(node_id, place)
            return None
        if target.kind == "space":
            return self.set_device_space(node_id, place)
        if target.kind == "trade" and place is not None:
            stack = list(self.get_trade_tree())
            while stack:
                trade = stack.pop()
                stack.extend(trade.children)
                if trade.id != place and any(
                    d.device.id == node_id for d in trade.devices
                ):
                    self.remove_trade_device(trade.id, node_id)
            self.add_trade_device(place, node_id)
            return None
        return S.PASTE_CANNOT_MOVE

    @io_guarded(lambda: True)
    @revision_cached_by_args
    def paste_exists(self, kind: PasteKind, ids: tuple[int, ...]) -> bool:
        """Whether all the elements ``ids`` of ``kind`` are (still) in the project. Asked in every
        frame while something is on the trees' clipboard."""
        paster = self._paster()
        if paster is None:
            return False
        try:
            paster.names(kind, ids)
        except KeyError:
            return False
        return True

    def paste_names(self, kind: PasteKind, ids: list[int]) -> list[str]:
        """The names of the elements a paste copies, as the Paste Special dialog lists them."""
        paster = self._paster()
        return paster.names(kind, ids) if paster is not None else []

    def paste_target_name(self, target: PasteTarget) -> str:
        """The name of the place a paste copies to."""
        paster = self._paster()
        return paster.target_name(target) if paster is not None else ""

    def _has_product_data(self, source: "DeviceRow") -> bool:
        """Whether :meth:`_paste_device` can copy ``source``: its application is loaded, or its
        product has none."""
        return all(source.id != device.node_id for device in self.unloaded_devices)

    def _paste_device(
        self,
        source: "DeviceRow",
        segment_id: int | None,
        number: int | None,
        space_id: int | None,
        *,
        plugin_data: Callable[[int], PluginData],
        on_lost: OnLost | None,
    ) -> int | None:
        """A device like ``source`` (its product, application, parameter values, plug-in data
        and :meth:`copied_data`) in the segment (None: on no line) with the device number (None: none), in the building part
        ``space_id``."""
        if self._pid is None:
            return None
        app = self._resolve_app(
            source.hardware2program_ref_id, source.application_program_ref_id
        )
        if app is None and not self._without_application(
            source.hardware2program_ref_id
        ):
            self._log.warning("cannot copy: application not resolved", device=source.id)
            return None
        copied = self.copied_data(source, include_active=True)
        new_id = self.add_device(
            source.product_ref_id,
            source.hardware2program_ref_id,
            source.name,
            app,
            segment_id=segment_id,
            address=number,
            no_address=number is None,
            unassigned=segment_id is None,
            parameters=[(p.ref_id, p.value) for p in source.parameters],
            addin_data=tuple(
                (r.app_id, r.suffix, r.data, r.metadata_xml) for r in source.addin_data
            ),
            product=DeviceProduct(
                product_name=source.product_name,
                hardware_name=source.hardware_name,
                order_number=source.order_number,
                manufacturer_name=source.manufacturer_name,
            ),
            secure_commissioning=self._svc.secure_commissioning(self._pid, source.id),
            space_id=space_id,
            copied=copied,
        )
        copy = self._device_row(new_id) if new_id is not None else None
        if copy is not None and on_lost is not None:
            self.tell_not_copied(source, copy, copied, on_lost)
        if new_id is not None:
            self.copy_plugin_data(new_id, plugin_data(source.id), on_lost)
        return new_id

    def jump_to(self, event_id: int) -> None:
        """Undo or redo the steps up to ``event_id``; each device whose parameters they set is
        calculated anew as after an undo or redo: at once when it is in use, else at its first
        use."""
        if self._pid is None:
            return
        self._store_calculated()
        low, high = sorted((self._svc.cursor(self._pid), event_id))
        calculated: set[int] = set()
        application = False
        for entry in self._svc.history(self._pid):
            if low < entry.id <= high:
                if self._history_blocked(entry.event_type, entry.data):
                    return
                calculated |= _parameter_devices(entry.event_type, entry.data)
                application |= _changes_application(entry.event_type, entry.data)
        pid = self._pid
        if self._step_blocked(lambda: self._svc.jump_to(pid, event_id)):
            return
        self._svc.jump_to(self._pid, event_id)
        if application:
            self._repair_bus_interfaces()
        self._forget_rejected_inputs(calculated)
        self._read_code_page()
        self._bump()
        self._calculate_anew(calculated)

    @io_guarded(list)
    @revision_cached
    def history(self) -> list[HistoryEntry]:
        # The History panel reads this every frame. Cache it by revision like the other per-frame
        # panel reads (see get_device_info): an uncached 60 Hz SELECT contends with a background
        # writer's connection — during an export it blocks the render loop (the "not responding"
        # stall) and can raise "database is locked" straight out of the frame.
        if self._pid is None:
            return []
        style = self.group_address_style
        return [
            HistoryEntry(
                id=entry.id,
                display_text=_history_label(entry.event_type, entry.data, style),
                reverted=entry.reverted,
                timestamp=entry.timestamp,
            )
            for entry in self._svc.history(self._pid)
        ]

    def _read_history(self) -> _History:
        """The currently-effective (non-reverted) steps.

        Their key includes the event type and a repr of its data, not just the id: a store that
        deletes events on branch (undo + new command) can reuse an id, which an id-only set would
        miss.

        Commissioning bookkeeping (recorded right after a successful program) is no edit: it
        never affects the generated image, so it must not count as "edited" and lock out the
        read-only pre-flight self-test on a device that was only re-programmed."""
        history = _History({}, {})
        if self._pid is None:
            return history
        for entry in self._svc.history(self._pid):
            if entry.reverted:
                continue
            key = (entry.id, entry.event_type, repr(entry.data))
            if entry.event_type != "SetDeviceCommissioning":
                history.edits[key] = unlisted_edits(entry.event_type, entry.data)
            if loaded := loaded_devices(entry.event_type, entry.data):
                history.downloads[key] = loaded
        return history

    @io_guarded(frozenset)
    def edits(self) -> frozenset[_StepKey]:
        """The edits in effect, to compare with those of another time: an undone one is none."""
        return frozenset(self._read_history().edits)

    @io_guarded(lambda: False)
    def edited_since_open(self) -> bool:
        """Whether the effective edit set changed since the project was opened.

        Opening a previously-edited project is not "modified"; only edits (or undo/redo) made in
        this session since the open count."""
        return self._read_history().edits.keys() != self._opened_history.edits.keys()

    @io_guarded(lambda: None)
    def test_programming_refusal(self, node_id: int) -> str | None:
        """Why "Test Programming" would mislead for the device: it compares the device with what
        the project would program, so an edit the device does not hold yet shows as a difference.
        None when it can run: in a project not edited since it was opened (also a saved one with
        edits of before), or when nothing is to be downloaded for this device. An edit
        :meth:`pending_downloads` does not know (see :mod:`.unlisted_edits`) counts until the
        application is downloaded after it."""
        history, opened = self._read_history(), self._opened_history
        if history.edits.keys() == opened.edits.keys():
            return None
        if node_id in self.pending_downloads():
            return S.PREFLIGHT_NOT_DOWNLOADED
        downloads = [k for k, nodes in history.downloads.items() if node_id in nodes]
        last = max((step for step, _kind, _data in downloads), default=0)
        open_edits = {
            edit
            for key, found in history.edits.items()
            if key not in opened.edits and key[0] > last
            for edit in found
        }
        # An undone step is not in the history any more. A download of this session that still
        # is was made after it: to undo a step, those after it are undone first.
        if all(key in opened.downloads for key in downloads):
            open_edits |= {
                edit
                for key, found in opened.edits.items()
                if key not in history.edits
                for edit in found
            }
        if any(self._concerns(edit, node_id) for edit in open_edits):
            return S.PREFLIGHT_EDIT_NOT_LISTED
        return None

    def _concerns(self, edit: UnlistedEdit, node_id: int) -> bool:
        """Whether the edit can change what the device would be programmed with."""
        from editor_gui.plugin_providers import provider_for

        device = self.find_device_by_node_id(node_id)
        row = self._svc.device_row(self._pid, node_id) if self._pid else None
        if device is None or row is None:
            return False
        if edit.device_id not in (None, node_id):
            return False
        if edit.com_object_id is not None and all(
            co.id != edit.com_object_id for co in row.com_objects
        ):
            return False
        match edit.concern:
            case "name":
                return self._is_ip_device_on_line(row)
            case "code_page":
                return _uses_project_code_page(device)
            case "plugin":
                try:
                    return provider_for(device) is not None
                except ValueError:
                    return True
            case "powerline":
                return is_powerline(device)
            case "any":
                return True
