"""GUI project facade: lazy device view over ProjectService with selection and pub/sub."""

import base64
import binascii
import contextlib
import datetime
import functools
import hashlib
import io
import os
import platform
import re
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
    Sequence,
)
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, cast

from editor_gui.concurrency import (
    io_guarded,
    raise_on_refusal,
    revision_cached,
    revision_cached_by_args,
)
from editor_gui.device import (
    FLAG_LABELS,
    ComObject,
    ComObjectFlags,
    Device,
    UnloadedDevice,
    address_order,
    device_label,
    flag_letter,
    priority_text,
)
from editor_gui.device_info import device_app_version_text, serial_to_project
from editor_gui.device_plugins import ConfigurationApp, configuration_apps
from editor_gui.device_snapshot import (
    SnapshotState,
    decode_snapshot,
    encode_snapshot,
    snapshot_key,
    snapshot_state,
)
from editor_gui.dpt import dpt_from_token
from editor_gui.hardware_text import current_text
from editor_gui.plugin_providers import fixed_priority, native_blob_names
from editor_gui.plugins.project.code_page import code_page_text
from editor_gui.plugins.project.commissioning import LOADED_PARTS, pending_download_text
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
from editor_gui.plugins.project.medium_text import (
    medium_error_text,
    segment_display_name,
)
from editor_gui.plugins.project.paste import PasteError, PasteKind, Paster, PasteTarget
from editor_gui.plugins.project.space_text import space_error_text
from editor_gui.plugins.project.strings import S
from editor_gui.settings import config_dir
from editor_gui.strings import S as APP_S
from xknxeditor.catalog.core.hardware import FactoryData
from xknxeditor.namespaces.intermediate import (
    ComObjectInstanceRef,
    ParameterInstanceRef,
)
from xknxeditor.namespaces.intermediate.enable_t import Enable
from xknxeditor.prod import Application
from xknxeditor.prod.application import unload_idle_applications
from xknxeditor.prod.errors import ImportCancelled, check_cancelled
from xknxeditor.prod.gc_pause import gc_paused, release_long_lived
from xknxeditor.prod.parser_v2.calculation import VALIDATION_FAILED
from xknxeditor.prod.parser_v2.ui.channel_parameters import channel_apply_targets
from xknxeditor.proj import (
    AdditionalAddressError,
    ProjectStorageError,
    ProjectWriteError,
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
from xknxeditor.proj.core.bus_load import BusLoad, Hardware
from xknxeditor.proj.core.coupler_rules import CouplerDevice
from xknxeditor.proj.core.dpt import normalize_datapoint_type
from xknxeditor.proj.core.event_store import StepRefused
from xknxeditor.proj.core.export_inputs import (
    ExportCacheRows,
    ExportDevice,
    ExportInputCache,
    ExportInputs,
    ModuleArguments,
    TreeRow,
    evaluate_export_inputs,
    export_input_key,
)
from xknxeditor.proj.core.export_inputs import (
    group_object_trees as evaluate_group_object_trees,
)
from xknxeditor.proj.core.export_inputs import (
    module_arguments as evaluate_module_arguments,
)
from xknxeditor.proj.core.ga_export import write_ga_csv as _write_ga_csv
from xknxeditor.proj.core.ga_security import SecurityContext
from xknxeditor.proj.core.identity import qualified_com_object_ref
from xknxeditor.proj.core.ip_secure import PASSWORD_ACCESS_TYPES
from xknxeditor.proj.core.manufacturer_xml import DeviceProduct as ProductRefs
from xknxeditor.proj.core.medium import (
    IP_ROUTER_MASKS,
    MEDIUM_NAMES,
    MEDIUM_RF,
    MEDIUM_TP,
    MediumError,
    device_fits,
    format_domain_address,
    medium_name,
    parse_domain_address,
    sub_segment_media,
)
from xknxeditor.proj.core.modified import project_timestamp
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions
from xknxeditor.proj.core.product_data import Row, missing_programs, product_rows
from xknxeditor.proj.core.project_secrets import check_project_password
from xknxeditor.proj.core.rich_text import parse_rich_text, plain_text
from xknxeditor.proj.core.service import DEFAULT_MULTICAST_ADDRESS
from xknxeditor.proj.core.space_rules import SpaceRuleError, holds_devices
from xknxeditor.vendor.smarttouch import ROOT as SMARTTOUCH_ROOT

if TYPE_CHECKING:
    from editor_gui.manufacturer_help import HelpFile
    from editor_gui.plugin_blob_readers.dali_backup.e64pro import Edit as E64Edit
    from editor_gui.plugin_params import PluginMapping, PluginSectionView
    from editor_gui.plugin_providers import (
        NativeConfiguration,
        NativeObject,
        PluginCapabilities,
        PluginProvider,
    )
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.connection.service import SecureTunnel
    from editor_gui.plugins.keyring.service import KeyringIpSecrets, KeyringService
    from editor_gui.plugins.project.project_diff import (
        DetailRow,
        DeviceSnap,
        DiffProgress,
        DiffResult,
    )
    from editor_gui.plugins.project.project_model import ProjectModelSnapshot
    from editor_gui.plugins.project.smarttouch import Live
    from editor_gui.programming_mdt import FirmwareReadTarget, SymbolReadTarget
    from xknxeditor.catalog import ProductDeletion, ProductSummary, ProgramSummary
    from xknxeditor.dali.report import DiagnosticReport
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.download.ip_config import IpDeviceConfig
    from xknxeditor.download.ip_secure import IpSecureConfig
    from xknxeditor.download.prepared import PreparedDownload
    from xknxeditor.download.project_data import GroupObjectLink
    from xknxeditor.download.scope import DownloadScope, PartialDownload
    from xknxeditor.download.secure_config import GroupSecurity
    from xknxeditor.prod import MasterData
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.prod.parser_v2.ui import UiNode
    from xknxeditor.proj.core.compact import CompactResult
    from xknxeditor.proj.core.fdsk import Fdsk
    from xknxeditor.proj.core.import_notes import ImportLoss
    from xknxeditor.proj.core.product_prune import ProgressCallback
    from xknxeditor.proj.core.service import (
        AdditionalAddressInfo,
        DeviceInfo,
        DeviceKeys,
        DeviceLinkInfo,
        ForcedSecurity,
        FunctionInfo,
        GroupRangeInfo,
        IpSecrets,
        LinkAddress,
        ModelSource,
        SecureCommissioningImpact,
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
    from xknxeditor.vendor.mdt import DcaProfile
    from xknxeditor.vendor.mdt.firmware import FirmwareCatalog, FirmwareInfo
    from xknxeditor.vendor.mdt.layout import Layout
    from xknxeditor.vendor.rcp import Panel
    from xknxeditor.vendor.smarttouch import Edits, SmartTouch
    from xknxeditor.vendor.smarttouch.blob import (
        Favourite,
        GroupObjectRefValue,
        ProjectData,
    )
    from xknxeditor.vendor.triton import DeviceType as TritonDeviceType

_INSTALLATION = 0
# How often the evaluation in the background looks whether the user paused (seconds).
_RECHECK_IDLE_POLL = 0.1
# After each device the evaluation in the background rests this many times as long as the device
# took: it takes at most half of the time, so the editor stays responsive meanwhile.
_RECHECK_REST = 1.0

ParamMode = Literal["edit", "transfer", "raw"]
"""How a parameter change is applied: ``edit`` runs calculations and validations, ``transfer``
calculations only, ``raw`` stores the values as they are."""


# The communication flags of a group object, by its field, as a SmartTouch project file holds
# them.
_STPL_FLAGS = {
    "communication": 0x04,
    "read": 0x08,
    "write": 0x10,
    "read_on_init": 0x20,
    "transmit": 0x40,
    "update": 0x80,
}


def _check_smarttouch_name(name: str) -> None:
    from xknxeditor.vendor.smarttouch import SmartTouchError
    from xknxeditor.vendor.smarttouch.model import NAME_BYTES

    if len(name.encode()) > NAME_BYTES:
        raise SmartTouchError("name_too_long", name=name, limit=NAME_BYTES)


def _navigation_with(
    stored: "ProjectData | None", favourites: "Sequence[Favourite]"
) -> "ProjectData":
    """``stored`` with ``favourites``; without stored data, a fresh one (all expanded)."""
    from xknxeditor.vendor.smarttouch.blob import NavigationItem, ProjectData

    if stored is not None:
        return replace(stored, favourites=tuple(favourites))
    return ProjectData(
        None, home_room=NavigationItem(is_expanded=True), favourites=tuple(favourites)
    )


class MissingGroupAddresses(ValueError):
    """A plug-in configuration links group addresses the project lacks (raw ``addresses``)."""

    def __init__(self, message: str, addresses: Sequence[int]) -> None:
        super().__init__(message)
        self.addresses = tuple(addresses)


class BuildCancelled(Exception):
    """A device build stopped on request (see ``ProjectService.build_cancelled``)."""


@dataclass(frozen=True)
class UpdateApplicationResult:
    """Outcome of an application update: the version updated to and how many parameter/
    com-object rows carried over vs were dropped as incompatible."""

    new_version: int
    kept: int
    dropped: int


# The file of a project not saved under a name yet (see ProjectService.new_untitled).
_UNTITLED_NAME = re.compile(r"untitled-\d{4}-\d{2}-\d{2}-\d{6}(-\d+)?\.xknx")

# Which commissioning "loaded" flags a successful download of each scope sets (keyed by
# DownloadScope.value). FULL/UNLOAD_ALL set all true/false, UNLOAD clears the application's part
# (not the address); partial scopes set only their part. Flags not listed are left unchanged.
_ALL_LOADED = tuple(LOADED_PARTS)
_COMMISSIONING_BY_SCOPE: dict[str, dict[str, bool]] = {
    "full": dict.fromkeys(_ALL_LOADED, True),
    "unload": {
        "application_program_loaded": False,
        "communication_part_loaded": False,
        "parameters_loaded": False,
    },
    "unload_all": dict.fromkeys(_ALL_LOADED, False),
    "ap1": {  # APPLICATION: parameters + application + group communication (not the address)
        "application_program_loaded": True,
        "communication_part_loaded": True,
        "medium_config_loaded": True,
        "parameters_loaded": True,
    },
    "par": {"parameters_loaded": True},  # PARAMETERS
    "grp": {"communication_part_loaded": True},  # GROUP_COMMUNICATION
    "par,grp": {"parameters_loaded": True, "communication_part_loaded": True},
    "ia": {"individual_address_loaded": True},  # INDIVIDUAL_ADDRESS
    "ia_overwrite": {"individual_address_loaded": True},  # OVERWRITE_INDIVIDUAL_ADDRESS
}


# The erase code of a factory reset with the individual address, and the parts of a device a Master
# Reset takes by its erase code (KNX Application Layer, A_Restart): the individual address, the
# application, the parameters, the links, everything but the address.
FACTORY_RESET = 2
_LOST_BY_RESET: dict[int, tuple[str, ...]] = {
    FACTORY_RESET: _ALL_LOADED,
    3: ("individual_address_loaded",),
    4: (
        "application_program_loaded",
        "communication_part_loaded",
        "parameters_loaded",
    ),
    5: ("parameters_loaded",),
    6: ("communication_part_loaded",),
    7: tuple(part for part in _ALL_LOADED if part != "individual_address_loaded"),
}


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


def _parse_individual_address(text: str) -> int | None:
    """Parse ``area.line.device`` into a raw 16-bit individual address."""
    parts = text.split(".")
    if len(parts) != 3:
        return None
    try:
        area, line, device = (int(p) for p in parts)
    except ValueError:
        return None
    if not (0 <= area <= 0xF and 0 <= line <= 0xF and 0 <= device <= 0xFF):
        return None
    return (area << 12) | (line << 8) | device


def _three_level_address(raw: int) -> str:
    """A raw 16-bit group-address value as a three-level string ("1/2/3"); a fallback for a
    routed address the project has no group address for."""
    return f"{(raw >> 11) & 0x1F}/{(raw >> 8) & 0x7}/{raw & 0xFF}"


def _parse_group_address(text: str) -> int | None:
    """Parse a 3-level (``a/b/c``), 2-level (``a/b``) or free group address into a raw value."""
    parts = text.split("/")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 3:
        return (nums[0] << 11) | (nums[1] << 8) | nums[2]
    if len(nums) == 2:
        return (nums[0] << 11) | nums[1]
    if len(nums) == 1:
        return nums[0]
    return None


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


_COLUMN_KEYS: dict[type[Any], tuple[str, ...]] = {}


def _row_values(obj: Any) -> tuple[Any, ...]:
    row_type = cast(type[Any], type(obj))
    keys = _COLUMN_KEYS.get(row_type)
    if keys is None:
        keys = tuple(column.key for column in obj.__table__.columns)
        _COLUMN_KEYS[row_type] = keys
    # The loaded values directly (far cheaper than the mapped attributes), the attributes for
    # a row whose values are not loaded.
    values = obj.__dict__
    try:
        return tuple(values[key] for key in keys)
    except KeyError:
        return tuple(getattr(obj, key) for key in keys)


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


def _device_source_key(row: Any) -> tuple[Any, ...]:
    """Everything a device is built from: its program, parameters, module instances, com objects."""
    return (
        row.hardware2program_ref_id,
        getattr(row, "application_program_ref_id", None),
        tuple(_row_values(p) for p in row.parameters),
        tuple(_row_values(mi) for mi in row.module_instances),
        tuple(_row_values(co) for co in row.com_objects),
        tuple((r.name, bytes(r.data or b"")) for r in getattr(row, "binary_data", ())),
    )


def _qualified_com_object_ref(co_row: Any, app_program_id: str) -> str:
    """The app-prefixed, per-instance-qualified com-object ref that the dynamic UI emits.

    Thin adapter over :func:`xknxeditor.proj.core.identity.qualified_com_object_ref` for callers that
    hold a persisted-row object (ORM ``ComObject`` or a stored-row namespace) rather than the raw
    strings. The single source of truth for the mapping lives in the proj layer so display,
    reconciliation, undo, and application upgrades all resolve instance identity identically.
    """
    return qualified_com_object_ref(
        co_row.ref_id, getattr(co_row, "instance_ref_id", "") or "", app_program_id
    )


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
    # SQLAlchemy-mapped rows to the ``Device`` without re-querying.
    binary_data: tuple[Any, ...] = ()
    # Gives the product's factory image (see Device.factory_image).
    factory_image: Callable[[], FactoryData | None] | None = None
    # Gives the product's second application program (see Device.second_application).
    second_application: Callable[[], Application | None] | None = None
    plugin_baggage: Callable[[str], bytes | None] | None = None
    order_number: str = ""
    # Gives the project's codepage (see Device.project_code_page).
    project_code_page: Callable[[], str | None] | None = None


def _compute_device(inputs: _DeviceInputs, app: Application) -> Device:
    """The device evaluated from ``app``; reads nothing from the project, so it runs on any
    thread."""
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
    device.release_dynamic_ui()
    return device


@dataclass(frozen=True)
class _ProductJob:
    """What the project's product data lacks, read under the shared lock for the background sync:
    the hardware programs that need product data with the devices using them, and the product files
    with the manufacturers needed from them."""

    generation: int
    missing: dict[str, list[ProductRefs]]
    needed: dict[str, set[str]]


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


def _effective_flags(
    link: "DeviceLinkInfo", flags: ComObjectFlags | None
) -> "DeviceLinkInfo":
    """``link`` with the flags its project leaves to the application taken from ``flags`` (the
    group object's effective flags); off when the object is unknown."""

    def pick(stored: bool | None, effective: bool) -> bool:
        if stored is not None:
            return stored
        return effective if flags is not None else False

    default = flags or ComObjectFlags()
    return replace(
        link,
        communication=pick(link.communication, default.communication),
        read=pick(link.read, default.read),
        write=pick(link.write, default.write),
        transmit=pick(link.transmit, default.transmit),
        update=pick(link.update, default.update),
    )


def _same_file(a: Path, b: Path) -> bool:
    """Whether ``a`` and ``b`` name the same file (also in another spelling or case)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return a.resolve(strict=False) == b.resolve(strict=False)


def _rejection_text(exc: ValueError) -> str:
    message = str(exc)
    return S.VALIDATION_FAILED if message == VALIDATION_FAILED else message


def _with_save_as(text: str, path: Path) -> str:
    """``text`` with the project file ``path`` and the menu command that saves the project
    somewhere else."""
    return text.format(path=path, save_as=f'"{APP_S.MENU_FILE} > {APP_S.MENU_SAVE_AS}"')


def _write_error_text(problem: WriteProblem, path: Path) -> str:
    """Why a change was not written to the project file ``path``, and what helps."""
    text = {
        WriteProblem.MOVED: S.WRITE_ERROR_MOVED,
        WriteProblem.READ_ONLY: S.WRITE_ERROR_READ_ONLY,
        WriteProblem.FULL: S.WRITE_ERROR_FULL,
        WriteProblem.IN_USE: S.WRITE_ERROR_IN_USE,
        WriteProblem.FAILED: S.WRITE_ERROR_FAILED,
    }[problem]
    return _with_save_as(text, path)


def additional_address_error_text(exc: AdditionalAddressError) -> str:
    """The message shown for a rejected additional individual address."""
    if exc.kind == AdditionalAddressError.NOT_ENOUGH:
        return S.ADDITIONAL_ADDRESSES_NOT_ENOUGH
    if exc.kind == AdditionalAddressError.OTHER_LINE:
        return S.ADDITIONAL_ADDRESS_OTHER_LINE.format(line=exc.address)
    if exc.kind == AdditionalAddressError.IN_USE:
        return S.ADDITIONAL_ADDRESS_IN_USE.format(address=exc.address)
    if exc.kind == AdditionalAddressError.NO_LINE:
        return S.ADDITIONAL_ADDRESS_NO_LINE
    return S.ADDITIONAL_ADDRESS_INVALID


def _history_device_id(data: dict[str, Any]) -> int | None:
    """The device id an undone/redone event touched — for a ``SyncDeviceComObjects`` (``device_id``)
    or a ``Composite`` (from the first sub-event that carries one), so only that device is rebuilt."""
    if "device_id" in data:
        try:
            return int(data["device_id"])
        except (TypeError, ValueError):
            return None
    for sub in data.get("events", []):
        node_id = _history_device_id(sub.get("data", {}))
        if node_id is not None:
            return node_id
    return None


# Events that, wrapped in a composite with the additional addresses they assign, still need the
# full rebuild they get on their own.
_STRUCTURAL_EVENTS = frozenset(
    ("AddDevice", "ChangeDeviceApplication", "MoveDevice", "UpdateDeviceApplication")
)


# Events that leave every device as it was built, as the edits that make them do: links and group
# addresses are read from the project on every revision, and a name or description is set on the
# device (see ProjectService._devices_kept).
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
        "SetDeviceName",
        "SetDeviceDescription",
    )
)


def _single_events(
    event_type: str, data: dict[str, Any]
) -> Iterator[tuple[str, dict[str, Any]]]:
    """The event itself, or for a composite the events in it, in the order they were made."""
    if event_type != "Composite":
        yield event_type, data
        return
    for sub in data.get("events", []):
        yield from _single_events(str(sub.get("type", "")), sub.get("data", {}))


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


def _changes_structure(data: dict[str, Any]) -> bool:
    """Whether a composite event holds an event that changes the device structure."""
    return any(sub.get("type") in _STRUCTURAL_EVENTS for sub in data.get("events", []))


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


def _object_history_target(device: Device, co: ComObject) -> str:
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
    "SetDeviceAddinData": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "app_id")
    ),
    "SetProjectUserFile": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "filename")
    ),
    "SetParameter": lambda d: S.HISTORY_EV_SET_PARAMETER.format(
        ref=d.get("ref_id", ""), value=_quoted(d, "value")
    ),
    "CreateArea": lambda d: S.HISTORY_EV_CREATE_AREA.format(address=d.get("address")),
    "CreateLine": lambda d: S.HISTORY_EV_CREATE_LINE.format(address=d.get("address")),
    "CreateSegment": lambda d: S.HISTORY_EV_ADD_SEGMENT,
    "CreateGroupAddress": lambda d: S.HISTORY_EV_CREATE_GA.format(
        address=d.get("address")
    ),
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
    "SetComObjectFlag": _flag_label,
    "SetComObjectDatapointType": _dpt_label,
    "SetComObjectPriority": _priority_label,
    "SetComObjectDescription": _named(
        "HISTORY_EV_SET_DESCRIPTION", "HISTORY_EV_SET_DESCRIPTION_OF"
    ),
    "SetComObjectSending": lambda d: S.HISTORY_EV_SET_SENDING,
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


def _history_label(event_type: str, data: dict[str, Any]) -> str:
    if event_type == "Composite":
        # A step named as one event, worded when shown (see CompositeEvent.label_as).
        label_as = cast("dict[str, Any] | None", data.get("label_as"))
        if label_as and label_as.get("type"):
            return _history_label(
                str(label_as["type"]), dict(label_as.get("data") or {})
            )
        if data.get("label"):
            return str(data["label"])
        # A composite is a parameter change plus the com-object re-instantiation it triggered; label
        # it by its first sub-event (the SetParameter) so the history reads naturally.
        for sub in data.get("events", []):
            if sub.get("data"):
                return _history_label(str(sub.get("type", "")), sub["data"])
        return S.HISTORY_EV_CHANGE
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


def line_display_name(area_number: int, line: "_Line") -> str:
    """A line's name; one without a name is called after its medium ("IP backbone line", "TP
    main line", "TP line")."""
    if line.name:
        return line.name
    if line.line_number != 0:
        text = S.LINE_NAME
    else:
        text = S.BACKBONE_LINE_NAME if area_number == 0 else S.MAIN_LINE_NAME
    return text.format(medium=medium_name(line.medium_type)).strip()


def _stored_kind(kind: str) -> str:
    """The kind the project stores an element's status, comment and description under: the
    backbone is area 0."""
    return "area" if kind == "backbone" else kind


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
class _Area:
    id: int
    area_number: int
    name: str
    description: str = ""


def _line_of(line: Any) -> "_Line":
    """A line of the topology (a ``Line`` row) with its medium and its sub-segments."""
    ordered = sorted(line.segments, key=lambda s: (s.number, s.id))
    return _Line(
        id=line.id,
        area_id=line.area_id,
        line_number=line.address,
        name=line.name,
        description=line.description,
        medium_type=ordered[0].medium_type if ordered else MEDIUM_TP,
        domain_address=ordered[0].domain_address if ordered else None,
        bus_access=ordered[0].bus_access if ordered else None,
        segments=[
            _Segment(
                id=s.id,
                line_id=line.id,
                number=s.number,
                name=s.name,
                medium_type=s.medium_type,
                description=s.description,
                domain_address=s.domain_address,
            )
            for s in ordered[1:]
        ],
        main_segment_id=ordered[0].id if ordered else None,
    )


@dataclass
class _Segment:
    id: int
    line_id: int
    number: int
    name: str
    medium_type: str
    description: str = ""
    domain_address: int | None = None


@dataclass(frozen=True)
class IpSettings:
    """The IP settings of an IP device as its details show them."""

    # Whether the application leaves its IP configuration to the tool ("Tool"): only then the
    # assignment and the MAC address are shown and set.
    tool_managed: bool
    # "Auto" or "Fixed".
    assign: str
    ip_address: str | None
    subnet_mask: str | None
    default_gateway: str | None
    mac_address: str | None
    # The installation's routing multicast address, shown for a device on an IP medium (or a
    # line coupler with mask 091A); None otherwise.
    multicast_address: str | None = None


@dataclass
class _Line:
    id: int
    area_id: int
    line_number: int
    name: str
    description: str = ""
    # Its main segment's medium, domain address and bus connection, the line's.
    medium_type: str = MEDIUM_TP
    domain_address: int | None = None
    bus_access: dict[str, str] | None = None
    # Its sub-segments, in their order (the main segment is not among them).
    segments: list[_Segment] = field(default_factory=list[_Segment])
    main_segment_id: int | None = None


@dataclass(frozen=True)
class BuildingsView:
    """The three sections of the Buildings panel at one project revision."""

    spaces: list["SpaceInfo"] = field(default_factory=list["SpaceInfo"])
    trades: list["TradeInfo"] = field(default_factory=list["TradeInfo"])
    unassigned: list["SpaceDeviceInfo"] = field(default_factory=list["SpaceDeviceInfo"])


class RouteCoupler(NamedTuple):
    """A coupler of the project on the routes to devices (see
    :meth:`ProjectService.route_couplers`): its individual address, the medium of its primary
    and of its secondary side (``MT-…``), whether a download makes it block point-to-point and
    broadcast messages; whether it routes system broadcasts onto IP (a KNXnet/IP router whose
    application supports it), passes secured system broadcasts (its application is secure
    enabled), and speaks KNX RF Multi (a TP1/RF Media Coupler)."""

    address: str
    primary: str
    secondary: str
    blocking: bool
    ip_system_broadcast: bool = False
    secure_system_broadcast: bool = False
    rf_multi: bool = False


def _program_options(device: Device | None) -> Any:
    """The ``Static/Options`` of the device's application program, or ``None``."""
    if device is None or device.app is None:
        return None
    static = getattr(device.app.program, "static", None)
    return getattr(static, "options", None)


@dataclass
class GroupAddressInfo:
    id: int
    address: str
    name: str
    datapoint_type: str | None = None
    description: str = ""
    comment: str = ""
    data_secure: bool = False
    raw: int = 0  # raw 16-bit group-address value (style-independent; matches xknx GroupAddress.raw)
    # Its own Security mode (None = default, Auto), the group above it that forces one, and
    # whether it is marked central.
    security_mode: str | None = None
    forced_by: "ForcedSecurity | None" = None
    central: bool = False
    # Marked as written by another program itself, and the main or middle group above it that
    # marks everything below it so (None for none).
    written_by_another_program: bool = False
    written_by_another_program_from: "WrittenByAnotherProgramFrom | None" = None

    @property
    def has_another_program_sender(self) -> bool:
        """Written by another program, marked on itself or on a group above it."""
        return (
            self.written_by_another_program
            or self.written_by_another_program_from is not None
        )


@dataclass(frozen=True)
class FilterTableEntry:
    """One routed group address of a coupler's filter table."""

    raw: int  # raw 16-bit group-address value
    address: str  # the style-formatted address ("1/2/3")
    name: str
    datapoint_type: str | None


@dataclass(frozen=True)
class CouplerFilterTable:
    """A coupler's computed group-address filter table: the addresses it routes."""

    device_address: str
    device_name: str
    entries: list[FilterTableEntry]  # sorted by raw value


@dataclass
class ProjectInfo:
    id: str
    name: str
    group_address_style: str
    guid: str
    created_by: str
    last_modified: str
    schema_version: str
    tool_version: str
    # The installation's own name (an ETS project can hold several named installations); captured
    # from the raw XML on import. Empty for a single, unnamed installation.
    installation_name: str = ""
    # Protection artifacts carried over from the imported .knxproj (shown as presence/size,
    # not raw dumps): the source project id the certificate is bound to, the signed master data,
    # the ".validation" file and the "<pid>.certificate".
    original_project_id: str = ""
    master_data_size: int = 0
    validation_size: int = 0
    certificate_size: int = 0
    # The project is password protected: its exports carry the project folder encrypted.
    password_protected: bool = False
    # The project's CodePage (None: the system language), see ProjectService.project_code_page.
    code_page: str | None = None


@dataclass
class ProjectTrace:
    """One project-log entry. ``comment`` is verbatim from the source (it is encrypted on disk);
    ``comment_plain`` is the decrypted text when a trace key is installed, else ``None``."""

    date: str
    user_name: str
    comment: str
    comment_plain: str | None = None
    # The comment is stored encrypted and cannot be read (no trace key installed).
    encrypted: bool = False


@dataclass
class Assignment:
    id: int
    com_object_id: int
    group_address_id: int
    is_sending: bool


@dataclass
class DeviceConfigClipboard:
    """A copied device configuration for pasting onto another device of the same application.

    ``params`` are (ref_id, value) parameter overrides. ``links`` are
    (com_object_number, com_object_size, group_address_id, is_sending) tuples, re-attached to a
    target's com-objects matched by number (guarded by object size)."""

    app_id: str
    source_label: str
    params: list[tuple[str, str]]
    links: list[tuple[int, str, int, bool]]
    addin_data: tuple[tuple[str, str, bytes, str], ...] = ()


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


def _security_role_masks(device: Device) -> dict[str, int]:
    """The device application's security roles: ``SecurityRole @Id`` -> ``@Mask``."""
    if device.app is None:
        return {}
    roles = device.app.program.static.security_roles
    if roles is None:
        return {}
    return {role.id: role.mask for role in roles.security_role}


@dataclass(frozen=True)
class IpSecureInterface:
    """A bus interface of a KNX IP Secure device as the settings show it: its ``@RefId``, kind
    (``"Tunneling"``/``"Routing"``), user id (``None`` for routing and for a tunnel without a
    user, see :func:`tunnelling_users`), tunnelling address (``None`` for routing) and
    password."""

    ref_id: str
    access: str
    user_id: int | None
    address: str | None
    password: str


@dataclass(frozen=True)
class IpSecureSettings:
    """The KNX IP Secure settings of a device: its authentication code, its commissioning
    password, whether its tunnels are secured and its bus interfaces."""

    authentication_code: str
    commissioning_password: str
    secure_tunnelling: bool
    interfaces: list[IpSecureInterface]


def tunnelling_users(
    management_password: str,
    passwords: Mapping[str, str | None],
    tunnelling_interfaces: Mapping[str, int],
    addresses: Sequence[int | None],
) -> tuple[list[str], dict[str, int], list[tuple[int, int]]]:
    """The users of a KNX IP Secure device's tunnels: ``(the password of each user from user 1
    on, user id by tunnelling bus interface @RefId, tunnelling users as (user id, AddressIndex))``.

    User 1 is the management user (``management_password``). The tunnelling bus interfaces
    (``tunnelling_interfaces``: ``@RefId`` -> ``@AddressIndex``, their ``passwords`` by @RefId)
    follow in the order of their AddressIndex, the device's additional address entry of that
    number (``addresses``: the last octet of each entry, ``None`` without an address). Each
    password is the user it first appears as, so tunnels with the same password share one user.
    A tunnel whose entry has no address takes the user of the first tunnel with one; a tunnel
    without a password has no user. Routing bus interfaces have no user."""
    users = [management_password]
    by_index = {index: ref for ref, index in tunnelling_interfaces.items()}

    def has_address(index: int) -> bool:
        return 0 < index <= len(addresses) and addresses[index - 1] is not None

    first = next((i for i in sorted(by_index) if has_address(i)), None)
    by_ref: dict[str, int] = {}
    tunnelling: list[tuple[int, int]] = []
    for index in sorted(i for i in by_index if i > 0):
        source = index if has_address(index) else first
        if source is None:
            continue
        password = passwords.get(by_index[source])
        if not password:
            continue
        if password not in users:
            users.append(password)
        user_id = users.index(password) + 1
        if source == index:
            by_ref[by_index[index]] = user_id
        tunnelling.append((user_id, index))
    return users, by_ref, tunnelling


def ip_secure_users(
    project: "IpSecrets",
    keyring: "KeyringIpSecrets | None",
    tunnelling_interfaces: dict[str, int],
    addresses: Sequence[int | None],
) -> tuple[str | None, dict[int, str], list[tuple[int, int]]]:
    """``(device authentication code, password by user id, tunnelling users)`` of an IP device,
    from the project's passwords, else the keyring's.

    The project's tunnels are numbered by :func:`tunnelling_users` (``tunnelling_interfaces``:
    ``@RefId`` -> ``@AddressIndex``; ``addresses``: the last octet of each additional address
    entry, ``None`` without an address). A keyring tunnel names its user and its address, the
    entry with that address; it fills in a user and an entry the project leaves free. Without a
    management password no password is returned: the hashes are written as one table, which
    would lock the management access out."""
    from xknx.exceptions import CouldNotParseAddress
    from xknx.telegram import IndividualAddress

    authentication = project.device_authentication_code or (
        keyring.device_authentication_code if keyring else None
    )
    management = project.management_password or (
        keyring.management_password if keyring else None
    )
    if not management:
        return authentication, {}, []
    users, _by_ref, tunnelling = tunnelling_users(
        management,
        {b.ref_id: b.password for b in project.bus_interfaces},
        tunnelling_interfaces,
        addresses,
    )
    passwords = dict(enumerate(users, start=1))
    for user_id, address, password in keyring.tunnels if keyring else []:
        try:
            octet = IndividualAddress(address).raw & 0xFF
        except CouldNotParseAddress:
            continue
        if user_id in passwords or octet not in addresses:
            continue
        index = addresses.index(octet) + 1
        if any(entry == index for _user, entry in tunnelling):
            continue
        passwords[user_id] = password
        tunnelling.append((user_id, index))
    return authentication, passwords, tunnelling


def _secured_families(
    kinds: set[str],
    project: "IpSecrets",
    passwords: dict[int, str],
    backbone: bytes | None,
) -> dict[int, bool]:
    """Which KNXnet/IP service families a secure download makes require security: device
    management and tunnelling once their passwords are written (the tunnels as their bus
    interfaces say, ``@IsSecureEnabled``), routing with the backbone key. A family the
    application has no bus interface for is left alone, as is one without its passwords."""
    from xknxeditor.download.ip_secure import (
        SERVICE_FAMILY_DEVICE_MANAGEMENT,
        SERVICE_FAMILY_ROUTING,
        SERVICE_FAMILY_TUNNELLING,
    )

    families: dict[int, bool] = {}
    if passwords:
        families[SERVICE_FAMILY_DEVICE_MANAGEMENT] = True
        if "Tunneling" in kinds:
            families[SERVICE_FAMILY_TUNNELLING] = all(
                bus_interface.secure for bus_interface in project.bus_interfaces
            )
    if "Routing" in kinds and backbone is not None:
        families[SERVICE_FAMILY_ROUTING] = True
    return families


def _bus_interfaces(device: Device) -> list[tuple[str, str, int]]:
    """The application's bus interfaces as ``(@Id, @AccessType, @AddressIndex)``, in order."""
    return _app_bus_interfaces(device.app) if device.app is not None else []


def _app_bus_interfaces(app: Application) -> list[tuple[str, str, int]]:
    # From the program's digest: once it is cached, without loading the program. Keyed by the
    # language the program is read in, as the project model reads it.
    from xknxeditor.proj.core.application_digest import application_digest

    source = app.source
    digest = application_digest(app, (source.language or "") if source else "")
    return [
        (bus_interface.id, bus_interface.access_type, bus_interface.address_index)
        for bus_interface in digest.bus_interfaces
    ]


def _tunnelling_interfaces(device: Device) -> dict[str, int]:
    """The application's tunnelling bus interfaces: ``@Id`` -> ``@AddressIndex``."""
    return {
        ref: index
        for ref, access, index in _bus_interfaces(device)
        if access == "Tunneling"
    }


class _ProductSecurity(SecurityContext):
    """What the catalog and the application programs tell the project's security domains: which
    devices are couplers used as Security Proxy, on which address a bus interface is, and whether
    an internal bus interface is secured."""

    def __init__(self, service: "ProjectService") -> None:
        self._service = service
        # The flags a group object of an application starts with, by application and object.
        self._flags: dict[tuple[str, str], dict[str, bool]] = {}

    def can_send(self, com_object: "ComObjectRow") -> bool:
        device = com_object.device
        app = self._service._resolve_app(  # pyright: ignore[reportPrivateUsage]
            device.hardware2program_ref_id, device.application_program_ref_id
        )
        default: dict[str, bool] = {}
        if app is not None:
            key = (app.id, com_object.ref_id)
            if key not in self._flags:
                self._flags[key] = _application_flags(app, com_object.ref_id)
            default = self._flags[key]

        def on(flag: str) -> bool:
            stored = cast("bool | None", getattr(com_object, flag))
            # One the application does not tell counts as set, as for an unknown object.
            return default.get(flag, True) if stored is None else stored

        return on("communication_flag") and (
            on("transmit_flag") or on("read_flag") or on("read_on_init_flag")
        )

    def coupler(self, device: "DeviceRow") -> tuple[bool, bool]:
        program = device.hardware2program_ref_id
        found = self._service._coupler_device(program)  # pyright: ignore[reportPrivateUsage]
        if program is None or found is None or not found.is_coupler:
            return False, False
        catalog = self._service._catalog  # pyright: ignore[reportPrivateUsage]
        return True, "SecurityProxy" in catalog.coupler_capabilities(program)

    def interface_index(self, device: "DeviceRow", ref_id: str) -> int:
        app = self._service._resolve_app(  # pyright: ignore[reportPrivateUsage]
            device.hardware2program_ref_id, device.application_program_ref_id
        )
        if app is None:
            return 0
        return next(
            (
                index
                for ref, _access, index in _app_bus_interfaces(app)
                if ref == ref_id
            ),
            0,
        )

    def interface_secure(self, device: "DeviceRow", ref_id: str, stored: bool) -> bool:
        app = self._service._resolve_app(  # pyright: ignore[reportPrivateUsage]
            device.hardware2program_ref_id, device.application_program_ref_id
        )
        if app is None:
            return stored
        access = next(
            (
                access
                for ref, access, _index in _app_bus_interfaces(app)
                if ref == ref_id
            ),
            None,
        )
        if access != "Internal":
            return stored
        return bool(app.facts.is_secure_enabled)


def _application_flags(app: Application, ref_id: str) -> dict[str, bool]:
    """The flags that decide whether a group object sends, as the application sets them; empty
    for an object it does not have."""
    idx = app.tree_builder().idx
    # An object of a module has the module instance in its id when it was made in the editor.
    ref = idx.com_object_refs.get(ref_id) or idx.com_object_refs.get(
        re.sub(r"_M-[^_]+_MI-[^_]+", "", ref_id)
    )
    if ref is None:
        return {}
    base = idx.com_objects.get(ref.ref_id)
    flags: dict[str, bool] = {}
    for name in (
        "communication_flag",
        "transmit_flag",
        "read_flag",
        "read_on_init_flag",
    ):
        value = getattr(ref, name)
        if value is None and base is not None:
            value = getattr(base, name)
        flags[name] = value is Enable.ENABLED
    return flags


def _int_or(value: str | None, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


def _float_or(value: str | None, default: float) -> float:
    try:
        return float(value) if value is not None else default
    except ValueError:
        return default


@dataclass
class _NavigationState:
    """One-shot panel requests and persistent catalog targets for the current project."""

    requested_ga_id: int | None = None
    focus_editor_requested: bool = False
    focus_group_addresses_requested: bool = False
    focus_bus_diagram_requested: bool = False
    bus_diagram_request: tuple[int, str] | None = None
    focus_catalog_requested: bool = False
    device_target_segment: int | None = None
    device_target_space: int | None = None


class ProjectService:
    def __init__(self, catalog: "CatalogService") -> None:
        self._catalog = catalog
        # Share the catalog's re-entrant lock: a background import holds it while writing both stores.
        self._io_lock = catalog.io_lock
        self._programming: Callable[[int | None], str | None] = lambda _node: None
        self._reserved_certificate: (
            Callable[[bytes, Collection[int]], str | None] | None
        ) = None
        self._refused: Callable[[str], None] | None = None
        self._svc = _ProjectService()
        # The main and middle groups made for a new group address are named in the UI language.
        self._svc.range_names = lambda: RangeNames(
            S.GA_AUTO_MAIN_GROUP, S.GA_AUTO_MIDDLE_GROUP, S.GA_AUTO_GROUP_RANGE
        )
        self._svc.write_error_text = _write_error_text
        self._pid: str | None = None
        self._model_snapshot = False
        # The open project's CodePage, read on the UI thread whenever it can change (open, edit,
        # undo/redo) so devices encoding text on other threads never read the database for it.
        self._code_page: str | None = None
        # Bumped on every new/open/close so a long-running bus operation can tell its originating
        # project from whatever is open when its deferred writes finally run (see persist_script_changes).
        self._generation = 0
        self._download_generation = 0
        self._dali_reports: dict[
            tuple[int, int], tuple[str, str, DiagnosticReport]
        ] = {}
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
        self._app_cache: dict[str, Application] = {}
        # missing_program_refs() of a revision: it is polled every frame, and every device without
        # an application would otherwise be looked up in the catalog (and logged) again each time.
        self._missing_refs: tuple[int, list[str]] | None = None
        self._plugin_cache: dict[str, bool] = {}
        self._configuration_app_cache: tuple[str, list[ConfigurationApp]] | None = None
        # Signature of the non-reverted events at open — the baseline the read-only pre-flight
        # compares against, so opening a previously-edited project is not itself "modified".
        self._history_baseline: frozenset[tuple[int, str, str]] = frozenset()
        # The last state key (see state_key) and the (generation, revision) it was taken at.
        self._state_key: tuple[tuple[int, int], str] = ((-1, -1), "")
        # Optional (i_done, total) callback invoked while (re)building the device views — lets the
        # GUI show a determinate "opening project" progress bar sized to the project's device count.
        self.build_progress: Callable[[int, int, str], None] | None = None
        # Hears an open's import of the project's product data into the catalog: the application
        # programs parsed, out of how many (it can take minutes for a large project, once).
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
        # Applications loading in the background, and those that failed to load (their devices
        # are then built without a snapshot, which shows them as not loadable).
        self._loading_lock = threading.Lock()
        self._loading: set[str] = set()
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
        # Devices whose evaluated parameters were used since the last frame ended, and those
        # outside the selection that were used in the frame before (see release_unused_dynamic_ui).
        self._dynui_used: dict[int, Device] = {}
        self._dynui_idle: dict[int, Device] = {}
        self._navigation = _NavigationState()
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
        from xknxeditor.namespaces.intermediate.application_program_static_t_options_text_parameter_encoding_selector import (
            TextEncodingSelector,
        )
        from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
            ParameterTypeTypeText,
        )

        if self.programming_conflict(None) is None:
            return None
        for device in self.devices:
            reason = self.programming_conflict(device.node_id)
            if reason is None or device.app is None:
                continue
            options = device.app.program.static.options
            if (
                options is None
                or options.text_parameter_encoding_selector
                is not TextEncodingSelector.USE_PROJECT_CODE_PAGE
            ):
                continue
            idx = device.app.tree_builder().idx
            if any(
                isinstance(idx.type_of(ref), ParameterTypeTypeText)
                for ref in idx.parameter_refs
            ):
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
        """The project session a download belongs to. Save As continues that session,
        even though the file and the device views are reopened."""
        return self._download_generation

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
        return _with_save_as(S.PROJECT_READ_ONLY, self._working_path)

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

    def can_open(self, path: Path) -> bool:
        """Whether opening ``path`` can succeed — the home file exists, OR a local mirror exists for
        it (a mirrored project whose home was not yet written back, e.g. after a crash)."""
        home = path if path.suffix else path.with_suffix(".xknx")
        return home.is_file() or self._mirror_path(home).exists()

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
        best_mp = ""
        best_type = ""
        s = str(target)
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            for line in f:
                left, _, right = line.partition(" - ")
                fields = left.split()
                if len(fields) < 5 or not right:
                    continue
                mp = fields[4]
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

    @staticmethod
    def _copy_atomic(src: Path, dst: Path) -> None:
        """Copy ``src`` onto ``dst`` without ever truncating ``dst`` in place: write a sibling temp
        then ``os.replace`` (atomic same-dir rename), so an interrupted copy can't leave a torn
        file. Drops a stale ``dst-journal`` so the copied db is never paired with a foreign journal.
        Used for both seeding a mirror (home→mirror) and writing back (working→home)."""
        tmp = dst.with_name(f"{dst.name}.writeback-{os.getpid()}.tmp")
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        finally:
            Path(tmp).unlink(missing_ok=True)
        Path(f"{dst}-journal").unlink(missing_ok=True)

    def _teardown_current(self) -> None:
        """End the active project: close the engine, then (if mirroring) write the local working
        file back to the network home. The single place project teardown happens, so every switch
        (open/new/import) and app exit writes the mirror back. A write-back failure (share gone) is
        logged and KEEPS the local mirror — never loses data.

        Listeners hear ``closing`` while the project is still open and ``closed`` (with the
        working file, complete and no longer written to) once it is closed."""
        if self._pid is None:
            return
        working, home = self._working_path, self._path
        self._log.debug(
            "teardown: closing project",
            home=str(home) if home else None,
            working=str(working) if working else None,
            mirroring=working is not None and home is not None and working != home,
        )
        self._finish_product_data()
        self._store_calculated(refresh=False)
        self._emit("closing")
        self._svc.close(self._pid)
        if working is not None:
            self._emit("closed", working)
        if working is not None and home is not None and working != home:
            self._log.info("writing project back to network location", home=str(home))
            try:
                self._copy_atomic(working, home)
                self._log.info("wrote project back to network location", home=str(home))
            except OSError as e:
                self._log.error(
                    "could not write the project back to its network location; your changes are "
                    "kept in the local copy",
                    home=str(home),
                    working=str(working),
                    error=f"{type(e).__name__}: {e}",
                )
        self._dali_reports.clear()
        self._pid = None
        self._path = None
        self._working_path = None
        self._read_only = False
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
        project" in the UI language."""
        name = name or S.PROJECT_DEFAULT_NAME
        if not path.suffix:
            path = path.with_suffix(".xknx")
        with self._io_lock:
            self._teardown_current()  # close + write back any previous project first
            working = self._mirror_path(path) if self._needs_mirror(path) else path
            # New project = a fresh file. The save dialog lets the user pick an existing path to
            # overwrite; without clearing the WORKING db, create()'s seed collides with the old
            # project's rows ("UNIQUE constraint failed: installations.index").
            self._remove_project_file(working)
            self._pid = self._svc.create(
                working,
                name=name,
                group_address_style=group_address_style,
                building_name=building_name,
            )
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
            self._finish_product_data()
            self._store_calculated(refresh=False)
            working = (
                self._mirror_path(new_path)
                if self._needs_mirror(new_path)
                else new_path
            )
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
            self.open(new_path, password)
            self._download_generation = session
            self._navigation = navigation
        self._log.info("project saved as", path=str(new_path))
        return new_path

    def open(self, path: Path, password: str | None = None) -> None:
        """Open the project at ``path``; a password-protected one needs its ``password`` (raises
        ``ProjectPasswordRequired``/``InvalidProjectPassword``, with the open project kept)."""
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
            working = self._mirror_path(path) if self._needs_mirror(path) else path
            if working.is_file():
                # Check the password before closing the current project, so a wrong one keeps it.
                check_project_password(working, password)
            self._teardown_current()
            # First open of a network home: seed the local mirror from it. If the home is missing
            # but a mirror exists (crash before write-back), reuse the mirror as-is (never lose the
            # unsynced local edits) — that is why we only seed when the mirror is absent.
            if working != path and not working.exists() and path.is_file():
                self._log.info(
                    "seeding local copy from network home",
                    home=str(path),
                    working=str(working),
                )
                self._copy_atomic(path, working)
            with gc_paused():
                new_pid = self._svc.open(working, password)
                self._pid = new_pid
                self._generation += 1
                self._download_generation = self._generation
                self._path = path
                self._working_path = working
                self._read_only = not os.access(working, os.W_OK)
                self._reset()
                self._svc.set_security_context(new_pid, _ProductSecurity(self))
                self._history_baseline = self._history_key()
                if self.mirroring_active:
                    self._log.info(
                        "network location: working on a local copy",
                        home=str(path),
                        working=str(working),
                    )
                self._import_product_data()
                self._sync_product_data()
                self._log.info(
                    "project opened",
                    path=str(path),
                    devices=len(self.devices),
                    group_range_roots=len(self.get_group_range_tree()),
                )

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
                with gc_paused():
                    _import_knxproj(
                        source,
                        tmp,
                        password=password,
                        project_password=project_password,
                    )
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
                try:
                    added = self._catalog.import_project_products(source, cancel=cancel)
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
                # If we are overwriting the working file the live service currently has open, tear it
                # down first so no engine holds its inode when we replace it (old-inode/new-file +
                # pooled-connection hazard). A different working file needs no early close — open()
                # tears down the previous project after the swap.
                if (
                    self._working_path is not None
                    and self._working_path.resolve() == working.resolve()
                ):
                    self._teardown_current()
                os.replace(tmp, working)
                # Drop the journal a crash left for the replaced project, so SQLite can't replay it
                # into the imported file on open (see _copy_atomic).
                Path(f"{working}-journal").unlink(missing_ok=True)
                self._log.debug("knxproj installed", working=str(working))
            finally:
                # Clean up the temp file if it survived a failure (a successful replace consumed it).
                Path(tmp).unlink(missing_ok=True)
            # The new project is protected with the archive's password, else the one given for it.
            self.open(dest, project_password or password)
        self._log.info("project imported", source=str(source), path=str(dest))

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
    ) -> None:
        """Import a GA export (``ga-export/01`` XML) into a new project at ``dest`` and open it.

        A GA export carries only the group-address tree (no devices, topology or product
        data), so there is no catalog ingest and no password - unlike import_knxproj. The
        build goes into a sibling temp file and is atomically swapped into place, so the
        currently-open project keeps reading until the import is complete. ``cancel`` and
        ``committing`` work as in :meth:`import_knxproj`."""
        if not dest.suffix:
            dest = dest.with_suffix(".xknx")
        working = self._mirror_path(dest) if self._needs_mirror(dest) else dest
        with self._io_lock:
            self._log.debug("importing ga export", source=str(source), dest=str(dest))
            tmp = working.with_name(f"{working.name}.import-{os.getpid()}.tmp")
            try:
                # Name the project after the user-chosen dest, not the temp file we build into.
                check_cancelled(cancel)
                _import_ga_export(source, tmp, project_name=dest.stem)
                check_cancelled(cancel)
                if committing is not None:
                    committing()
                if (
                    self._working_path is not None
                    and self._working_path.resolve() == working.resolve()
                ):
                    self._teardown_current()
                os.replace(tmp, working)
                # Drop a stale DELETE-mode journal left by a prior db at this path, so SQLite can't
                # replay a foreign journal into the freshly imported file on open (see _copy_atomic).
                Path(f"{working}-journal").unlink(missing_ok=True)
            finally:
                Path(tmp).unlink(missing_ok=True)
            self.open(dest)
        self._log.info("ga export imported", source=str(source), path=str(dest))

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
    ) -> int:
        """Write the open project's group-address tree to ``dest`` as CSV (see
        :func:`write_ga_csv`). Returns the number of addresses written."""
        if not dest.suffix:
            dest = dest.with_suffix(".csv")
        source = self._working_path
        if source is None:
            raise RuntimeError("no project open")
        with self._io_lock:
            count = _write_ga_csv(
                source, dest, layout=layout, separator=separator, header=header
            )
        self._log.info("ga csv written", path=str(dest), addresses=count)
        return count

    def close(self) -> None:
        if self._pid is not None:
            with self._io_lock:
                # Teardown writes the local working file back to a network home (if mirroring).
                self._teardown_current()
                self._history_baseline = frozenset()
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
        ``ProjectPasswordRequired``/``InvalidProjectPassword`` before anything changes)."""
        if self._pid is None or self._path is None or self._working_path is None:
            raise ValueError("no project is open")
        check_project_password(source, password)
        home, working = self._path, self._working_path
        with self._io_lock:
            self._teardown_current()
            self._copy_atomic(source, working)
            if working != home:
                try:
                    self._copy_atomic(source, home)
                except OSError as e:
                    self._log.error(
                        "could not write the restored project to its network location; it is "
                        "written there when the project is closed",
                        home=str(home),
                        error=f"{type(e).__name__}: {e}",
                    )
            self.open(home, password)
        self._log.info("project replaced", path=str(home), source=str(source))

    def _reset(self) -> None:
        self._navigation = _NavigationState()
        self._devices_cache = None
        self._object_index = None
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
        self._missing_refs = None
        self._snapshots = None
        self._new_snapshots.clear()
        self._source_cache.clear()
        self._imported_programs = None
        self._unavailable_products.clear()
        with self._loading_lock:
            self._loading.clear()
            self._failed_loads.clear()
            self._load_generation += 1
        with self._recheck_lock:
            self._recheck_queue.clear()
            self._rechecked.clear()
        with self._calculated_lock:
            self._calculated_anew.clear()
            self._calculated_pending.clear()
        self._calculated_stored = 0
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
        row = next((r for r in self._svc.devices(self._pid) if r.id == node_id), None)
        if row is None:
            return
        rebuilt = self._build_device(row)
        self._store_snapshots()
        if rebuilt is None:
            return
        for i, d in enumerate(self._devices_cache):
            if d.node_id == node_id:
                self._devices_cache[i] = rebuilt
                self._object_index = None
                return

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
                    inputs=self._device_inputs(row, app.id),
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
            device = _compute_device(self._device_inputs(row, app.id), app)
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
        if (
            old is None
            or old.edited_in_place
            or old.app is not self._app_cache.get(row.hardware2program_ref_id or "")
            or self._build_keys.get(row.id) != _device_source_key(row)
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
            self._unloaded_devices = unloaded
            self._devices_cache_version = self._version
        return self._devices_cache

    @property
    def unloaded_devices(self) -> list[UnloadedDevice]:
        """Project devices whose application could not be loaded, shown without parameters."""
        _ = self.devices
        return self._unloaded_devices

    def application_ready(self, device: Device) -> bool:
        """Whether ``device``'s application is loaded. If not, it is loaded in the background and
        this answers ``False`` until it is; a device restored from its snapshot loads it only
        when it is used."""
        app = device.app
        if app is None or app.loaded or device.evaluated:
            return True
        with self._loading_lock:
            failed = app.id in self._failed_loads
            if not failed and app.id not in self._loading:
                self._loading.add(app.id)
                generation = self._load_generation
                threading.Thread(
                    target=self._load_application,
                    args=(app, generation),
                    name="application-load",
                    daemon=True,
                ).start()
        if failed and app.id not in self._handled_failures:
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

    def _load_application(self, app: Application, generation: int) -> None:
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
        finally:
            with self._loading_lock:
                if generation == self._load_generation:
                    self._loading.discard(app.id)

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

    @property
    def selected_device(self) -> Device | None:
        if self._selected_node_id is None:
            return None
        return self.find_device_by_node_id(self._selected_node_id)

    @selected_device.setter
    def selected_device(self, device: Device | None) -> None:
        new_id = device.node_id if device is not None else None
        # Selecting a device (also the one already selected) shows its details again.
        self._selected_space_id = None
        self._comment_target = ("device", new_id) if new_id is not None else None
        self._selected_element = None
        if new_id != self._selected_node_id:
            self._selected_node_id = new_id
            # Any single-device select (command palette, Health/Cockpit navigate) collapses the
            # multi-selection to just this device; set_multi_selection re-widens it afterwards.
            self._selected_node_ids = {new_id} if new_id is not None else set[int]()
            # Keep the few most-recently-viewed devices' DynamicUI resident (instant toggling);
            # release those that fall out of the small LRU (no-op if they have unsaved edits).
            if new_id is not None:
                if new_id in self._dynui_lru:
                    self._dynui_lru.remove(new_id)
                self._dynui_lru.insert(0, new_id)
                for evicted in self._dynui_lru[self._dynui_keep :]:
                    dev = self.find_device_by_node_id(evicted)
                    if dev is not None:
                        dev.release_dynamic_ui()
                del self._dynui_lru[self._dynui_keep :]
            self._emit("device_selected", device)

    def set_resident_devices(self, count: int) -> None:
        """Keep the evaluated parameters of the ``count`` devices viewed last (at least one);
        those of the others beyond it are dropped now (see Device.release_dynamic_ui)."""
        self._dynui_keep = max(1, count)
        for evicted in self._dynui_lru[self._dynui_keep :]:
            device = self.find_device_by_node_id(evicted)
            if device is not None:
                device.release_dynamic_ui()
        del self._dynui_lru[self._dynui_keep :]

    def _note_dynamic_ui_use(self, device: Device) -> None:
        self._dynui_used[device.node_id] = device

    def release_unused_dynamic_ui(self) -> None:
        """Release the evaluated parameters of the devices outside the selection and its last
        viewed devices that nothing used in a whole frame (call once per frame, on the UI thread).
        Whatever reads a device's parameters outside the selection (MCP, a check, another panel)
        keeps them as long as it uses them every frame, like a panel showing the device; after
        that the next use evaluates them again (see Device.release_dynamic_ui)."""
        used, self._dynui_used = self._dynui_used, {}
        # A background job (a download evaluating a device) may still note a use in the dict
        # just taken: work on a copy, so it never changes size while it is iterated.
        used_items = list(used.items())
        used_ids = {node_id for node_id, _device in used_items}
        keep = {*self._dynui_lru, *self._selected_node_ids}
        for node_id, device in self._dynui_idle.items():
            if node_id not in used_ids and node_id not in keep:
                device.release_dynamic_ui()
        self._dynui_idle = {
            node_id: device for node_id, device in used_items if node_id not in keep
        }

    @property
    def selected_node_ids(self) -> set[int]:
        """The full multi-selection (device node ids); empty when a single/no device is selected."""
        return set(self._selected_node_ids)

    def set_multi_selection(self, primary_id: int | None, node_ids: list[int]) -> None:
        """Set the selection set and its primary (the device the single-device panels track). The
        primary is forced into the set; an empty selection clears everything."""
        ids = set(node_ids)
        if primary_id is not None and primary_id not in ids:
            primary_id = None
        if primary_id is None and ids:
            primary_id = min(ids)
        # Assign the primary first (the setter collapses _selected_node_ids to {primary}), then
        # widen to the full multi-selection set.
        self.selected_device = (
            self.find_device_by_node_id(primary_id) if primary_id is not None else None
        )
        self._selected_node_ids = ids

    def request_group_address(self, ga_id: int) -> None:
        """Ask the Group Addresses panel to select ``ga_id`` (cross-panel navigation, e.g. Health)."""
        self._navigation.requested_ga_id = ga_id

    def take_requested_group_address(self) -> int | None:
        """One-shot: the pending externally-requested group-address selection, then cleared."""
        ga_id = self._navigation.requested_ga_id
        self._navigation.requested_ga_id = None
        return ga_id

    def focus_editor(self) -> None:
        """Ask the editor tab to come to the front (after selecting a device from another view)."""
        self._navigation.focus_editor_requested = True

    def take_focus_editor(self) -> bool:
        """One-shot: whether the editor tab was asked to focus, then cleared."""
        requested = self._navigation.focus_editor_requested
        self._navigation.focus_editor_requested = False
        return requested

    def focus_group_addresses(self) -> None:
        """Ask the Group Addresses tab to come to the front (e.g. clicking a linked GA)."""
        self._navigation.focus_group_addresses_requested = True

    def take_focus_group_addresses(self) -> bool:
        """One-shot: whether the Group Addresses tab was asked to focus, then cleared."""
        requested = self._navigation.focus_group_addresses_requested
        self._navigation.focus_group_addresses_requested = False
        return requested

    def show_in_bus_diagram(self, node_id: int, channel: str = "") -> None:
        """Ask the Bus Diagram to come to the front and show the links of a device, or of its
        channel ``channel`` (the channel's id)."""
        self._navigation.bus_diagram_request = (node_id, channel)
        self._navigation.focus_bus_diagram_requested = True

    def take_focus_bus_diagram(self) -> bool:
        """One-shot: whether the Bus Diagram was asked to focus, then cleared."""
        requested = self._navigation.focus_bus_diagram_requested
        self._navigation.focus_bus_diagram_requested = False
        return requested

    def take_bus_diagram_request(self) -> tuple[int, str] | None:
        """One-shot: the device and channel the Bus Diagram was asked to show, then cleared."""
        request, self._navigation.bus_diagram_request = (
            self._navigation.bus_diagram_request,
            None,
        )
        return request

    def add_devices_to(self, segment_id: int | None) -> None:
        """ "Add → Devices…" in the Topology tree: the catalog comes to the front and adds
        devices to the segment ``segment_id`` (a line's main segment or a sub-segment; None:
        the space's Current Line or the first TP line), into no room."""
        self._navigation.device_target_segment = segment_id
        self._navigation.device_target_space = None
        self._navigation.focus_catalog_requested = True

    def add_devices_into(self, space_id: int) -> None:
        """ "Add → Devices…" in the Buildings tree: the catalog comes to the front and adds
        devices into the space ``space_id``, on its Current Line ("Automatic")."""
        self._navigation.device_target_space = space_id
        self._navigation.device_target_segment = None
        self._navigation.focus_catalog_requested = True

    @property
    def device_target_space(self) -> int | None:
        """The space the catalog adds devices into; None (also when it is gone or holds no
        devices): none."""
        space = self._navigation.device_target_space
        if space is None:
            return None

        def holds(spaces: "list[SpaceInfo]") -> bool:
            return any(
                (s.id == space and holds_devices(s.space_type)) or holds(s.children)
                for s in spaces
            )

        return space if holds(self.get_space_tree()) else None

    @device_target_space.setter
    def device_target_space(self, space_id: int | None) -> None:
        self._navigation.device_target_space = space_id

    def take_focus_catalog(self) -> bool:
        """One-shot: whether the catalog was asked to focus, then cleared."""
        requested, self._navigation.focus_catalog_requested = (
            self._navigation.focus_catalog_requested,
            False,
        )
        return requested

    @property
    def device_target_segment(self) -> int | None:
        """The segment the catalog adds devices to; None (also when it is gone): the space's
        Current Line or the first TP line."""
        segment = self._navigation.device_target_segment
        if segment is None or all(s != segment for s, _text in self.segment_choices()):
            return None
        return segment

    @device_target_segment.setter
    def device_target_segment(self, segment_id: int | None) -> None:
        self._navigation.device_target_segment = segment_id

    def segment_choices(self) -> list[tuple[int, str]]:
        """Every line (as its main segment) and sub-segment devices can go on, as the segment
        id and its text ("1.1 Name", a sub-segment's indented below its line), in address
        order."""
        out: list[tuple[int, str]] = []
        for area in sorted(self.get_areas(), key=lambda a: a.area_number):
            for line in sorted(self.get_lines(area.id), key=lambda ln: ln.line_number):
                prefix = f"{area.area_number}.{line.line_number}"
                if line.main_segment_id is not None:
                    name = line_display_name(area.area_number, line)
                    out.append((line.main_segment_id, f"{prefix} {name}".rstrip()))
                out.extend(
                    (
                        segment.id,
                        f"  {prefix} "
                        + segment_display_name(segment.name, segment.medium_type),
                    )
                    for segment in line.segments
                )
        return out

    def _installation(self) -> Any:
        assert self._pid is not None
        return self._svc.topology(self._pid, _INSTALLATION)

    def _default_device_segment_id(self) -> int:
        """Segment a new device lands on when no line is chosen: the first TP line (end devices
        belong on a TP line, not the IP backbone/main line). Falls back to the very first segment
        if the project has no TP line (e.g. an IP-only setup)."""
        installation = self._installation()
        for area in installation.areas:
            for line in area.lines:
                for segment in line.segments:
                    if segment.medium_type == MEDIUM_TP:
                        return segment.id
        return installation.areas[0].lines[0].segments[0].id

    def _ensure_topology_cache(self) -> None:
        if (
            self._areas_cache is not None
            and self._topology_cache_version == self._version
        ):
            return
        if self._pid is None:
            self._areas_cache = []
            self._lines_cache = {}
            return
        installation = self._svc.topology(self._pid, _INSTALLATION)
        self._areas_cache = [
            _Area(
                id=a.id, area_number=a.address, name=a.name, description=a.description
            )
            for a in installation.areas
        ]
        self._lines_cache = {
            a.id: [_line_of(ln) for ln in a.lines] for a in installation.areas
        }
        self._topology_cache_version = self._version

    @io_guarded(list)
    def get_areas(self) -> list[_Area]:
        if self._pid is None:
            return []
        self._ensure_topology_cache()
        return self._areas_cache or []

    @io_guarded(list)
    def get_lines(self, area_id: int) -> list[_Line]:
        if self._pid is None:
            return []
        self._ensure_topology_cache()
        return (self._lines_cache or {}).get(area_id, [])

    @property
    @io_guarded(list)
    def group_addresses(self) -> list[GroupAddressInfo]:
        if self._pid is None:
            return []
        grouped = self._grouped_addresses()
        if self._ga_cache is None or self._ga_cache[0] is not grouped:
            listed = [
                GroupAddressInfo(
                    id=g.id,
                    address=g.text,
                    name=g.name,
                    datapoint_type=g.datapoint_type,
                    description=g.description,
                    comment=plain_text(parse_rich_text(g.comment)),
                    data_secure=g.data_secure,
                    raw=g.address,
                    security_mode=g.security_mode,
                    forced_by=g.forced_by,
                    central=g.central,
                    written_by_another_program=g.written_by_another_program,
                    written_by_another_program_from=g.written_by_another_program_from,
                )
                for _range_id, g in grouped
            ]
            self._ga_cache = (grouped, listed)
        return self._ga_cache[1]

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

    @io_guarded(lambda: None)
    @revision_cached_by_args
    def get_group_address(self, ga_id: int) -> GroupAddressInfo | None:
        if self._pid is None:
            return None
        try:
            g = self._svc.group_address(self._pid, ga_id)
        except KeyError:
            return None
        return GroupAddressInfo(
            id=g.id,
            address=g.text,
            name=g.name,
            datapoint_type=g.datapoint_type,
            description=g.description,
            comment=plain_text(parse_rich_text(g.comment)),
            data_secure=g.data_secure,
            raw=g.address,
            security_mode=g.security_mode,
            forced_by=g.forced_by,
            central=g.central,
            written_by_another_program=g.written_by_another_program,
            written_by_another_program_from=g.written_by_another_program_from,
        )

    @io_guarded(list)
    def group_address_ids(self, address: str) -> list[int]:
        """The ids of the group addresses shown as ``address``, without reading the others if it
        is a valid one. Several when the project uses an address more than once."""
        if self._pid is None:
            return []
        style = self.group_address_style
        try:
            value = parse_ga(address, style)
        except ValueError:
            value = -1
        if not 0 <= value <= 0xFFFF:
            # A project can contain and show an address beyond the KNX range.
            return [g.id for g in self.group_addresses if g.address == address]
        # parse_ga also reads "1/8/1" or "01/0/1", which no group address is shown as.
        if format_ga(value, style) != address:
            return []
        return self._svc.group_address_ids(self._pid, value)

    @io_guarded(lambda: False)
    def has_group_address(self, ga_id: int) -> bool:
        """Whether there is a group address with this id, without reading its details."""
        return self._pid is not None and self._svc.has_group_address(self._pid, ga_id)

    @io_guarded(list)
    @revision_cached_by_args
    def get_assignments_for_ga(self, ga_id: int) -> list[Assignment]:
        if self._pid is None:
            return []
        return [
            Assignment(
                id=link.id,
                com_object_id=link.com_object_id,
                group_address_id=link.group_address_id,
                is_sending=link.is_sending,
            )
            for link in self._svc.group_address_links(self._pid, ga_id)
        ]

    @io_guarded(list)
    @revision_cached
    def device_links(self) -> list["DeviceLinkInfo"]:
        """Every group-address link with its device (``node_id``) and its com-object's flags, read in
        one query: for views over the whole project, where a read per com-object is far too slow.
        A flag the project leaves to the application comes from the device's group object, as the
        Group Objects view shows it."""
        if self._pid is None:
            return []
        flags = {
            co.db_id: co.flags
            for device in self.devices
            for co in device.com_objects
            if co.db_id is not None
        }
        return [
            _effective_flags(link, flags.get(link.com_object_id))
            for link in self._svc.device_links(self._pid)
        ]

    @io_guarded(list)
    @revision_cached_by_args
    def get_links_for_com_object(self, com_object_db_id: int) -> list[Assignment]:
        """A device com-object's group-address links (the per-com-object direction, for the editor's
        Group Objects view). ``com_object_db_id`` is ``ComObject.db_id``."""
        if self._pid is None:
            return []
        return [
            Assignment(
                id=link.id,
                com_object_id=link.com_object_id,
                group_address_id=link.group_address_id,
                is_sending=link.is_sending,
            )
            for link in self._svc.com_object_links(self._pid, com_object_db_id)
        ]

    def group_address_names(self) -> dict[int, str]:
        """Map of group-address value (16-bit int) -> name, for labelling read-out addresses."""
        out: dict[int, str] = {}
        for ga in self.group_addresses:
            address = _parse_group_address(ga.address)
            if address is not None and ga.name:
                out[address] = ga.name
        return out

    def expected_group_addresses(self, device: Device) -> dict[int, set[int]]:
        """The project's planned group-address values (16-bit ints) per group-object number, for the
        read-out comparison in the device-info view. Mirrors the links used for programming."""
        out: dict[int, set[int]] = {}
        for com_object in device.com_objects:
            if com_object.db_id is None:
                continue
            for assignment in self.get_links_for_com_object(com_object.db_id):
                ga = self.get_group_address(assignment.group_address_id)
                if ga is None:
                    continue
                address = _parse_group_address(ga.address)
                if address is not None:
                    out.setdefault(com_object.number, set()).add(address)
        return out

    def group_communication_for(self, device: Device) -> "GroupCommunication | None":
        """Collect a device's group-address links into a :class:`GroupCommunication` for programming.

        Returns ``None`` when the device has no (parseable) individual address. Used by both the GUI
        download flow and the embedded MCP server so both program identical address/association data.
        """
        from xknxeditor.download import GroupCommunication

        device_address = _parse_individual_address(device.individual_address)
        if device_address is None:
            return None
        domain_address, repeater_present, speakers = self._powerline_communication(
            device
        )
        links = self.group_links_for(device, speakers)
        return GroupCommunication(
            device_address=device_address,
            links=links,
            filter_table=self._filter_table_for(device, device_address),
            security=self._group_security(device),
            domain_address=domain_address,
            repeater_present=repeater_present,
        )

    def group_links_for(
        self, device: Device, speakers: Collection[tuple[str, int]] = ()
    ) -> "list[GroupObjectLink]":
        """The device's group links by ComObjectRef, a sending one per linked object, also of a
        device without an individual address; ``speakers`` are the (reference, address)
        pairs of powerline group speakers."""
        from xknxeditor.download.project_data import (
            GroupObjectLink,
            with_sending_links,
        )

        links: list[GroupObjectLink] = []
        object_rows = [
            (co.id, co.db_id) for co in device.com_objects if co.db_id is not None
        ]
        from editor_gui.plugin_providers import provider_for

        if (
            self._pid is not None
            and device.app is not None
            and provider_for(device) is not None
        ):
            row = next(
                r for r in self._svc.devices(self._pid) if r.id == device.node_id
            )
            object_rows = [
                (_qualified_com_object_ref(co, device.app.id), co.id)
                for co in row.com_objects
            ]
        for reference, object_id in object_rows:
            assert object_id is not None
            for assignment in self.get_links_for_com_object(object_id):
                ga = self.get_group_address(assignment.group_address_id)
                if ga is None:
                    continue
                address = _parse_group_address(ga.address)
                if address is None:
                    continue
                links.append(
                    GroupObjectLink(
                        com_object_ref_id=reference,
                        group_address=address,
                        sending=assignment.is_sending,
                        group_speaker=(reference, address) in speakers,
                    )
                )
        # A linked group object always sends on one of its group addresses.
        return with_sending_links(links)

    def _filter_table_for(self, device: Device, device_address: int) -> bytes | None:
        """The group-address filter table of a coupler, computed from the whole topology (which
        group addresses cross it); None for a device that is no coupler.

        A line/backbone coupler (address x.y.0) filters between its line (or area) and the rest:
        a non-coupler at .0 gets a table too, but its load procedure has no Router-object write,
        so the extra image segment is unused. A segment coupler filters between its own segment
        and the rest. The project's pass-through addresses are included, or the table blocks
        addresses it was configured to always route: group addresses (or whole ranges) flagged
        Unfiltered, and the AdditionalGroupAddresses of the segment the coupler feeds."""
        from xknxeditor.download.filter_table import build_filter_table

        routed = self._routed_group_addresses_for(device, device_address)
        if routed is None:
            return None
        return build_filter_table(routed)

    def _routed_group_addresses_for(
        self,
        device: Device,
        device_address: int,
        links: dict[int, set[int]] | None = None,
    ) -> list[int] | None:
        """The raw group-address values a coupler routes (see :meth:`_filter_table_for`); None
        for a device that is no coupler. ``links`` reuses a prebuilt device→group-address map."""
        from xknxeditor.download.filter_table import routed_group_addresses

        sides = self._coupler_sides(device, device_address, links)
        if sides is None:
            return None
        inside, outside, segment_id = sides
        unfiltered, additional = self._coupler_pass_through(device_address, segment_id)
        return routed_group_addresses(
            inside, outside, unfiltered=unfiltered, additional=additional
        )

    @revision_cached
    def _coupler_node_ids(self) -> frozenset[int]:
        """Node ids of the devices that route group addresses through a filter table: segment
        couplers, and line/area/backbone couplers (address x.y.0) whose application is a coupler;
        a device without a settled address is excluded (its table cannot be computed). Cached per
        revision because the device context menu asks per frame while it is open."""
        from xknxeditor.download.filter_table import is_coupler_address

        if self._pid is None:
            return frozenset()
        programs = self._svc.device_programs(self._pid)
        ids: set[int] = set()
        for device in self.devices:
            address = _parse_individual_address(device.individual_address)
            if address is None:
                continue
            if self._coupled_segment(device) is not None or (
                is_coupler_address(address)
                and self._coupler_device(programs.get(device.node_id)) is not None
            ):
                ids.add(device.node_id)
        return frozenset(ids)

    def is_coupler(self, node_id: int) -> bool:
        """Whether the device routes group addresses through a filter table (a coupler with a
        settled address); see :meth:`_coupler_node_ids`."""
        return node_id in self._coupler_node_ids()

    def coupler_filter_table(self, node_id: int) -> CouplerFilterTable | None:
        """The coupler's computed filter table as the group addresses it routes, in address
        order, each with its name and data type; None for a device that is no coupler (see
        :meth:`is_coupler`). The same set the download writes into the coupler."""
        device = self.find_device_by_node_id(node_id)
        if device is None or not self.is_coupler(node_id):
            return None
        address = _parse_individual_address(device.individual_address)
        if address is None:
            return None
        routed = self._routed_group_addresses_for(device, address)
        if routed is None:
            return None
        by_raw = {g.raw: g for g in self.group_addresses}
        entries: list[FilterTableEntry] = []
        for raw in routed:
            info = by_raw.get(raw)
            if info is not None:
                entries.append(
                    FilterTableEntry(raw, info.address, info.name, info.datapoint_type)
                )
            else:
                entries.append(
                    FilterTableEntry(raw, _three_level_address(raw), "", None)
                )
        return CouplerFilterTable(device.individual_address, device.name, entries)

    def _coupler_sides(
        self,
        device: Device,
        device_address: int,
        links: dict[int, set[int]] | None = None,
    ) -> tuple[set[int], set[int], int | None] | None:
        """The group addresses linked behind a coupler and in front of it, and the segment it
        feeds for a segment coupler; None for a device that is no coupler (see
        :meth:`_filter_table_for`). ``links`` reuses a prebuilt device→group-address map (see
        :meth:`couplers_needing_download`) instead of reading it again."""
        from xknxeditor.download.filter_table import is_behind, is_coupler_address

        segment_id = self._coupled_segment(device)
        if segment_id is None and not is_coupler_address(device_address):
            return None
        if links is None:
            links = self._all_device_group_addresses()
        segments = self.device_segments() if segment_id is not None else {}
        inside: set[int] = set()
        outside: set[int] = set()
        for dev in self.devices:
            ia = _parse_individual_address(dev.individual_address)
            if ia is None:
                continue
            behind = (
                segments.get(dev.node_id) == segment_id
                if segment_id is not None
                else is_behind(ia, device_address)
            )
            (inside if behind else outside).update(links.get(ia, ()))
        return inside, outside, segment_id

    def _coupled_segment(self, device: Device) -> int | None:
        """The segment a segment coupler feeds (the one it sits in, never a line's main segment);
        None for any other device."""
        if self._pid is None:
            return None
        segment_id = self.device_segments().get(device.node_id)
        medium = self.segment_medium(segment_id) if segment_id is not None else None
        if medium is None or medium[1]:
            return None
        program = self._svc.device_programs(self._pid).get(device.node_id)
        coupler = self._coupler_device(program)
        return segment_id if coupler is not None and coupler.segment_coupler else None

    def _powerline_communication(
        self, device: Device
    ) -> tuple[int | None, bool, set[tuple[str, int]]]:
        if (
            self._pid is None
            or device.app is None
            or str(device.app.facts.mask_version).upper().removeprefix("MV-") != "17B0"
        ):
            return None, False, set()
        rows = self._svc.devices(self._pid)
        row = next((r for r in rows if r.id == device.node_id), None)
        if row is None or row.segment is None or row.segment.domain_address is None:
            raise ValueError("Set a Powerline domain address on the device's segment")
        domain = row.segment.domain_address
        repeater = any(
            self._catalog.hardware_is_powerline_repeater(r.hardware2program_ref_id)
            for r in rows
            if r.segment is not None
            and r.segment.medium_type == "MT-1"
            and r.segment.domain_address == domain
            and r.hardware2program_ref_id
        )
        speakers: set[tuple[str, int]] = set()
        from xknxeditor.proj.core.acknowledgements import acknowledges

        for co in row.com_objects:
            for link in co.links:
                ga = link.group_address
                if acknowledges(co, ga):
                    speakers.add(
                        (_qualified_com_object_ref(co, device.app.id), ga.address)
                    )
        return domain, repeater, speakers

    def com_object_acknowledges(
        self, com_object_id: int, group_address_id: int
    ) -> bool | None:
        """Return the link's Powerline acknowledgement, or None for other media."""
        from xknxeditor.proj.core.acknowledgements import acknowledges
        from xknxeditor.proj.models import ComObject as StoredComObject
        from xknxeditor.proj.models import GroupAddress

        if self._pid is None:
            return None
        co = self._svc.row(self._pid, StoredComObject, com_object_id)
        ga = self._svc.row(self._pid, GroupAddress, group_address_id)
        if (
            co is None
            or ga is None
            or co.device.segment is None
            or co.device.segment.medium_type != "MT-1"
        ):
            return None
        return acknowledges(co, ga)

    def set_com_object_acknowledgement(
        self, com_object_id: int, group_address_id: int, enabled: bool
    ) -> None:
        """Change the acknowledging object on a Powerline device, with undo."""
        if self._object_blocked(com_object_id):
            return
        if (
            self._pid is None
            or self.com_object_acknowledges(com_object_id, group_address_id) is None
        ):
            raise ValueError("Acknowledgement requires a Powerline group-address link")
        self._svc.set_com_object_acknowledgement(
            self._pid, com_object_id, group_address_id, enabled
        )
        self._bump(structural=False)

    def _group_security(self, device: Device) -> "GroupSecurity | None":
        """The keys of the device's secured group addresses and their senders, for a device whose
        application supports KNX Data Secure, with the Security Proxy Group Key Table of a coupler
        used as Security Proxy; ``None`` when none of its group addresses is secured and it is no
        such coupler."""
        from xknxeditor.download.secure_config import GroupSecurity, ProxyEntry

        if self._pid is None or device.app is None:
            return None
        if not device.app.facts.is_secure_enabled:
            return None
        keys, senders = self._svc.group_security(
            self._pid,
            device.node_id,
            self._com_object_can_send,
            self._tunnel_senders(),
        )
        p2p = self._svc.p2p_security(
            self._pid, device.node_id, _security_role_masks(device)
        )
        proxy = self._security_proxy(device)
        entries: list[ProxyEntry] | None = None
        if proxy is not None:
            rows, proxy_senders = proxy
            entries = [
                ProxyEntry(address, key, primary) for address, key, primary in rows
            ]
            merged = dict(senders)
            for address, sequence in proxy_senders:
                merged[address] = max(sequence, merged.get(address, 0))
            senders = sorted(merged.items())
        if not keys and not p2p and entries is None:
            return None
        return GroupSecurity(keys=keys, senders=senders, p2p=p2p, proxy=entries)

    @io_guarded(dict)
    def _objects_by_id(self) -> dict[int, tuple[Device, ComObject]]:
        """Look up live objects across link edits. Replacing the list or any device drops
        the index. Security decisions and flags must still be read for each link."""
        devices = self.devices
        if self._object_index is None:
            self._object_index = {
                co.db_id: (device, co)
                for device in devices
                for co in device.com_objects
                if co.db_id is not None
            }
        return self._object_index

    def com_object_requires_security(self, com_object_id: int) -> bool:
        """Whether the application requires KNX Data Secure for a group object (its
        ``SecurityRequired``): it may then only be linked to secured group addresses."""
        from xknxeditor.prod.parser_v2.application_indexer import (
            com_object_security_required,
        )

        entry = self._objects_by_id().get(com_object_id)
        if entry is None:
            return False
        device, co = entry
        if device.app is None:
            return False
        return (
            com_object_security_required(device.app.tree_builder().idx, co.id) != "None"
        )

    def _security_tables_overflow(
        self, com_object_id: int, ga: "LinkAddress"
    ) -> str | None:
        """The device (``address name``) whose security tables the link would make larger than
        its application allows (``MaxSecurityGroupKeyTableEntries``,
        ``MaxSecurityIndividualAddressEntries``), or ``None`` when they fit."""
        if self._pid is None:
            return None
        objects = self._objects_by_id()
        devices: dict[int, Device] = {}
        for co_id in [*ga.links, com_object_id]:
            if co_id not in objects:
                continue
            device, _ = objects[co_id]
            if (
                device.node_id not in devices
                and device.app is not None
                and device.app.facts.is_secure_enabled
                and self._svc.secure_commissioning(self._pid, device.node_id)
            ):
                devices[device.node_id] = device
        if not devices:
            return None
        sizes = self._svc.security_table_sizes(
            self._pid,
            list(devices),
            self._com_object_can_send,
            with_link=(com_object_id, ga.id),
        )
        for node_id, (keys, senders) in sizes.items():
            device = devices[node_id]
            assert device.app is not None
            program = device.app.program
            key_limit = program.max_security_group_key_table_entries or 0
            sender_limit = program.max_security_individual_address_entries or 0
            if (key_limit and keys > key_limit) or (
                sender_limit and senders > sender_limit
            ):
                return (
                    f"{device.individual_address or '-'} {device.display_name}".strip()
                )
        return None

    def _link_would_unsecure(self, com_object_id: int, ga: "LinkAddress") -> bool:
        """Whether linking the group object would put a group object that requires security on a
        group address in the clear: the object requires it and the group address would not be
        secured, or the object's device is commissioned in the clear and a group object on the
        group address requires it (3/5/3 1.5.3)."""
        if self._pid is None:
            return False
        objects = self._objects_by_id()
        if com_object_id not in objects:
            return False
        device, _ = objects[com_object_id]

        def secure(other: Device) -> bool:
            return bool(self._svc.secure_commissioning(self._pid or "", other.node_id))

        # The mode that counts: a group above the address may force it.
        mode = ga.effective_security_mode
        if self.com_object_requires_security(com_object_id):
            if mode == "Off" or not secure(device):
                return True
            if mode != "On" and not all(
                secure(objects[link][0]) for link in ga.links if link in objects
            ):
                return True
        if mode not in ("On", "Off") and not secure(device):
            return any(self.com_object_requires_security(link) for link in ga.links)
        return False

    def _tunnel_senders(self) -> dict[int, list[tuple[int, int]]]:
        """The tunnels of the project's KNX IP Secure interfaces by the group addresses assigned
        to them (raw group address -> ``(raw tunnelling address, device node id)``): a tool sends
        on those secured group addresses through that tunnel, so the devices on them accept it as
        a sender."""
        from xknx.telegram import IndividualAddress

        if self._pid is None:
            return {}
        result: dict[int, list[tuple[int, int]]] = {}
        for device in self.devices:
            settings = self.ip_secure_settings(device)
            if settings is None:
                continue
            assigned = self._svc.bus_interface_group_addresses(
                self._pid, device.node_id
            )
            for interface in settings.interfaces:
                if interface.address is None:
                    continue
                tunnel = IndividualAddress(interface.address).raw
                for group_address in assigned.get(interface.ref_id, []):
                    result.setdefault(group_address, []).append(
                        (tunnel, device.node_id)
                    )
        return result

    def _com_object_can_send(self, com_object_id: int) -> bool:
        """Whether a group object can send on its group addresses: it communicates and transmits,
        answers read requests or requests a read on init. An object not in the cached view-models
        counts as one that can."""
        entry = self._objects_by_id().get(com_object_id)
        if entry is None:
            return True
        flags = entry[1].flags
        return flags.communication and (
            flags.transmit or flags.read or flags.read_on_init
        )

    def download_tool_key(self, device: Device) -> bytes | None:
        """The Tool Key a download gives the device: its own when its secure commissioning is
        activated, else ``None`` (a download in the clear, or with a keyring's key)."""
        if self._pid is None or device.app is None:
            return None
        if not device.app.facts.is_secure_enabled:
            return None
        keys = self.device_keys(device)
        return keys.tool_key if keys is not None else None

    def download_disables_security(self, device: Device) -> bool:
        """Whether a download switches the device to plain communication: its secure
        commissioning is deactivated, but it still holds a Tool Key from an earlier secure
        download, so it is reached with that key once more."""
        if self._pid is None or device.app is None:
            return False
        if not device.app.facts.is_secure_enabled:
            return False
        keys = self.device_keys(device)
        return (
            keys is not None
            and keys.tool_key is None
            and keys.loaded_tool_key is not None
        )

    def secure_commissioning(self, device: Device) -> bool | None:
        """Whether the device is commissioned securely; ``None`` when its application does not
        support KNX Data Secure."""
        if self._pid is None or device.app is None:
            return None
        if not device.app.facts.is_secure_enabled:
            return None
        return self._svc.secure_commissioning(self._pid, device.node_id)

    @io_guarded(frozenset)
    @revision_cached
    def secure_device_ids(self) -> frozenset[int]:
        """The devices commissioned securely (KNX Data Secure), by node id; read once per change
        for the rows that mark them."""
        if self._pid is None:
            return frozenset()
        return frozenset(self._svc.secure_commissioned_devices(self._pid))

    def secure_commissioning_of(self, node_id: int) -> bool:
        """Whether the device with ``node_id`` is commissioned securely."""
        return self._pid is not None and self._svc.secure_commissioning(
            self._pid, node_id
        )

    def secure_commissioning_impact(
        self, device: Device
    ) -> "SecureCommissioningImpact | None":
        """What deactivating the device's secure commissioning would change."""
        if self._pid is None:
            return None
        return self._svc.secure_commissioning_impact(
            self._pid, device.node_id, self.com_object_requires_security
        )

    def set_secure_commissioning(self, device: Device, activated: bool) -> None:
        """Activate or deactivate the device's secure commissioning (one undo step); activating
        needs a project password (``ProjectPasswordRequired``)."""
        if self._pid is None:
            return
        with self._io_lock:
            if self._refuse_edit(
                self.commissioning_conflict(device.node_id, activating=activated)
            ):
                return
            step = functools.partial(
                self._svc.set_secure_commissioning,
                self._pid,
                device.node_id,
                activated,
                self.com_object_requires_security,
                ip_secure=self.ip_secure_device(device),
            )
            if self._step_blocked(step):
                return
            step()
            if activated:
                self._ensure_ip_secrets(
                    device.node_id,
                    device.app,
                    self._svc.device(self._pid, device.node_id).hardware2program_ref_id,
                )
        self._bump(structural=True)

    def ip_secure_device(self, device: Device) -> bool:
        """Whether the device is a KNX IP Secure device: an IP device whose application supports
        KNX Data Secure and has tunnelling or routing bus interfaces."""
        if self._pid is None or device.app is None:
            return False
        try:
            ref = self._svc.device(self._pid, device.node_id).hardware2program_ref_id
        except KeyError:
            return False
        return self._ip_secure_application(device.app, ref)

    def secure_tunnels(self, host_address: str) -> "list[SecureTunnel]":
        """The KNX IP Secure tunnels of the project's interface at ``host_address`` (secure
        commissioning activated), with their passwords."""
        from editor_gui.plugins.connection.service import SecureTunnel

        device = next(
            (d for d in self.devices if d.individual_address == host_address), None
        )
        settings = self.ip_secure_settings(device) if device is not None else None
        if settings is None:
            return []
        return [
            SecureTunnel(
                interface.user_id,
                interface.address,
                interface.password,
                settings.authentication_code or None,
            )
            for interface in settings.interfaces
            if interface.access == "Tunneling"
            and interface.address
            and interface.password
            and interface.user_id is not None
        ]

    def secure_backbone(self) -> tuple[bytes, int] | None:
        """The project's KNX IP Secure routing backbone ``(key, latency ms)``, unless its backbone
        security is switched off."""
        if self._pid is None:
            return None
        installation = self._svc.installation_attributes(self._pid)
        if installation.get("IPRoutingBackboneSecurity") == "Off":
            return None
        key = self._svc.ip_backbone_key(self._pid)
        if key is None:
            return None
        return key, _int_or(installation.get("IPRoutingLatencyTolerance"), 2000)

    def access_key(self) -> int:
        """The project's access key (BCU key) devices with access protection are authorized
        with; the free access key without a project."""
        if self._pid is None:
            return 0xFFFFFFFF
        return self._svc.bcu_key(self._pid)

    def data_secure_tables(
        self, local_address: int | None = None, rf_domain_address: int | None = None
    ) -> tuple[dict[int, bytes], dict[int, int], set[int]] | None:
        """The project's Data Secure tables for a connection whose individual address is
        ``local_address`` (raw; None when unknown), through an RF interface with
        ``rf_domain_address``: the key of every group address that has one,
        every device that can send on a secured group address with its last valid Sequence
        Number, and the group addresses the connection sends secured (see
        ``ProjectService.connection_group_security`` of the core)."""
        from xknxeditor.proj import ProjectPasswordRequired

        if self._pid is None:
            return None
        with self._io_lock:
            try:
                keys, secured = self._svc.connection_group_security(
                    self._pid, local_address, rf_domain_address
                )
            except ProjectPasswordRequired:
                return None
            if not keys:
                return None
            senders = self._svc.secure_senders(self._pid, self._com_object_can_send)
            return keys, senders, secured

    def secure_group_sender(self, group_address: int, *, write: bool) -> Device | None:
        """The device that sends a write (``write``) or read on the group address (raw) for a
        connection that sends it secured (see
        ``xknxeditor.download.group_object_diagnostics``): of the group objects sending on it
        in a security domain where it is secured, the one that suits best (see
        :func:`_secure_sender_score`), the first of equals; None when none suits."""
        if self._pid is None:
            return None
        with self._io_lock:
            candidates = self._svc.secure_sender_candidates(self._pid, group_address)
        flags = {
            co.db_id: co.flags
            for device in self.devices
            for co in device.com_objects
            if co.db_id is not None
        }
        best: tuple[int, int] | None = None
        for candidate in candidates:
            if not candidate.individual_address_loaded:
                continue
            if not candidate.application_program_loaded:
                continue
            co_flags = flags.get(candidate.com_object_id)
            if co_flags is None:
                continue
            tx, rx = (
                self._rf_capabilities(candidate.device_id)
                if candidate.rf
                else (None, None)
            )
            score = _secure_sender_score(
                co_flags,
                write=write,
                transmit_only=candidate.rf and rx is None and tx is not None,
                slow=candidate.rf and rx == "Slow",
            )
            if best is None or score > best[0]:
                best = (score, candidate.device_id)
        return None if best is None else self.find_device_by_node_id(best[1])

    def group_address_security(self, ga_id: int) -> dict[str, Any]:
        """Why a group address is secured or in the clear, per security domain (see
        ``xknxeditor.proj.core.ga_security.group_address_security``). KeyError for an unknown
        id."""
        if self._pid is None:
            raise KeyError("No project is open.")
        with self._io_lock:
            return self._svc.group_address_security(self._pid, ga_id)

    def export_keyring(self, path: Path, password: str) -> int:
        """Write the project's key material as a keyring (``.knxkeys``) to ``path``, encrypted and
        signed with ``password``: the backbone key, every device commissioned securely (with the
        Tool Key it holds, else the one it gets), the tunnels of the KNX IP Secure devices (with
        the group addresses assigned to them that are secured where the device is, and their
        senders there) and the key of every group address that has one. Returns how many
        devices it holds."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.datasecure import (
            KeyringDevice,
            KeyringTunnel,
            create_keyring,
            serialize_keyring,
        )

        if self._pid is None:
            raise ValueError("No project is open.")
        installation = self._svc.installation_attributes(self._pid)
        with self._io_lock:
            group_keys = self._svc.group_keys(self._pid)
        tunnel_senders = self._tunnel_senders()
        devices: list[KeyringDevice] = []
        tunnels: list[KeyringTunnel] = []
        for device in self.devices:
            address = device.individual_address
            keys = self.device_keys(device)
            tool_key = (keys.loaded_tool_key or keys.tool_key) if keys else None
            if not address or tool_key is None:
                continue
            settings = self.ip_secure_settings(device)
            devices.append(
                KeyringDevice(
                    address,
                    tool_key=tool_key,
                    sequence_number=self._svc.device_sequence_number(
                        self._pid, device.node_id
                    ),
                    management_password=settings.commissioning_password or None
                    if settings
                    else None,
                    authentication=settings.authentication_code or None
                    if settings
                    else None,
                )
            )
            if settings is None:
                continue
            assigned = self._svc.bus_interface_group_addresses(
                self._pid, device.node_id
            )
            for interface in settings.interfaces:
                if interface.access != "Tunneling" or not interface.address:
                    continue
                if not interface.password or interface.user_id is None:
                    continue
                tunnel = IndividualAddress(interface.address)
                with self._io_lock:
                    secured = self._svc.tunnel_group_addresses(
                        self._pid,
                        device.node_id,
                        tunnel.raw,
                        assigned.get(interface.ref_id, []),
                        self._com_object_can_send,
                        tunnel_senders,
                    )
                tunnels.append(
                    KeyringTunnel(
                        host=address,
                        individual_address=interface.address,
                        user_id=interface.user_id,
                        password=interface.password,
                        authentication=settings.authentication_code or None,
                        group_addresses={
                            ga: [str(IndividualAddress(raw)) for raw in senders]
                            for ga, senders in secured.items()
                            if ga in group_keys
                        },
                    )
                )
        created = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S")
        keyring = create_keyring(
            self._project_name_for_keyring(),
            password,
            created,
            backbone_key=self._svc.ip_backbone_key(self._pid),
            multicast_address=installation.get("IPRoutingMulticastAddress")
            or "224.0.23.12",
            latency=_int_or(installation.get("IPRoutingLatencyTolerance"), 2000),
            tunnels=tunnels,
            devices=devices,
            group_keys=group_keys,
        )
        path.write_bytes(serialize_keyring(keyring))
        self._log.info("keyring exported", devices=len(devices), tunnels=len(tunnels))
        return len(devices)

    def _project_name_for_keyring(self) -> str:
        info = self.get_project_metadata()
        return (info.name if info is not None else "") or "Project"

    def ip_secure_settings(self, device: Device) -> IpSecureSettings | None:
        """The device's KNX IP Secure settings, for a KNX IP Secure device commissioned securely;
        ``None`` otherwise. Cached per project revision (the settings panel asks every frame)."""
        key = (device.node_id, self._version)
        cached = self._ip_secure_cache.get(device.node_id)
        if cached is not None and cached[0] == key:
            return cached[1]
        settings = self._read_ip_secure_settings(device)
        self._ip_secure_cache[device.node_id] = (key, settings)
        return settings

    def _read_ip_secure_settings(self, device: Device) -> IpSecureSettings | None:
        # The project's secure commissioning first: it rules out nearly every device without
        # loading its application program.
        if self._pid is None or not self._svc.secure_commissioning(
            self._pid, device.node_id
        ):
            return None
        if not self.ip_secure_device(device):
            return None
        secrets = self._svc.ip_secrets(self._pid, device.node_id)
        kinds = {ref: (access, index) for ref, access, index in _bus_interfaces(device)}
        octets = self._svc.device_additional_addresses(self._pid, device.node_id)
        _users, user_ids, _tunnelling = tunnelling_users(
            secrets.management_password or "",
            {b.ref_id: b.password for b in secrets.bus_interfaces},
            _tunnelling_interfaces(device),
            octets,
        )
        prefix = device.individual_address.rsplit(".", 1)[0]
        interfaces: list[IpSecureInterface] = []
        for bus_interface in secrets.bus_interfaces:
            access, index = kinds.get(bus_interface.ref_id, ("", 0))
            if access not in PASSWORD_ACCESS_TYPES:
                continue
            address = None
            octet = octets[index - 1] if 0 < index <= len(octets) else None
            if access == "Tunneling" and octet is not None and prefix:
                address = f"{prefix}.{octet}"
            interfaces.append(
                IpSecureInterface(
                    ref_id=bus_interface.ref_id,
                    access=access,
                    user_id=user_ids.get(bus_interface.ref_id),
                    address=address,
                    password=bus_interface.password or "",
                )
            )
        return IpSecureSettings(
            authentication_code=secrets.device_authentication_code or "",
            commissioning_password=secrets.management_password or "",
            secure_tunnelling=all(b.secure for b in secrets.bus_interfaces),
            interfaces=interfaces,
        )

    def set_ip_secure_settings(
        self,
        device: Device,
        *,
        authentication_code: str | None = None,
        commissioning_password: str | None = None,
        interface_password: tuple[str, str] | None = None,
        secure_tunnelling: bool | None = None,
    ) -> None:
        """Change one of the device's KNX IP Secure settings (see the core ``set_ip_secrets``);
        ``ValueError`` for a password the device cannot take."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        step = functools.partial(
            self._svc.set_ip_secrets,
            self._pid,
            device.node_id,
            authentication_code=authentication_code,
            management_password=commissioning_password,
            bus_interface_passwords=dict([interface_password])
            if interface_password
            else None,
            secure_tunnelling=secure_tunnelling,
        )
        if self._step_blocked(step):
            return
        with self._io_lock:
            step()
        self._bump(structural=False)

    def _ip_secure_application(
        self, app: Application, hardware_ref: str | None
    ) -> bool:
        # The hardware first: the catalog tells it without loading the application program.
        if not hardware_ref or not self._catalog.hardware_is_ip_enabled(hardware_ref):
            return False
        return app.facts.is_secure_enabled and any(
            access in PASSWORD_ACCESS_TYPES
            for _ref, access, _index in _app_bus_interfaces(app)
        )

    def _ensure_ip_secrets(
        self, node_id: int, app: Application | None, hardware_ref: str | None
    ) -> None:
        """Give a KNX IP Secure device its passwords when it has none yet (the caller holds the
        IO lock)."""
        if self._pid is None or app is None:
            return
        if not self._ip_secure_application(app, hardware_ref):
            return
        kinds = _app_bus_interfaces(app)
        refs = [ref for ref, access, _index in kinds if access in PASSWORD_ACCESS_TYPES]
        self._svc.ensure_ip_secrets(self._pid, node_id, refs)
        # A secure IP router routes with the installation's backbone key.
        if any(access == "Routing" for _ref, access, _index in kinds):
            self._svc.ensure_backbone_key(self._pid)

    def backbone_security(self) -> str | None:
        """The installation's KNX IP Secure routing setting (``"On"``/``"Off"``, ``None`` =
        Auto); see the core ``backbone_security``."""
        return self._svc.backbone_security(self._pid) if self._pid is not None else None

    def set_backbone_security(self, mode: str | None) -> None:
        """Set the installation's KNX IP Secure routing; On needs a project password
        (``ProjectPasswordRequired``) for its key."""
        if self._pid is None:
            return
        if self._refuse_edit(self._routing_conflict()):
            return
        with self._io_lock:
            self._svc.set_backbone_security(self._pid, mode)
        self._bump(structural=False)

    def device_certificate_list(self) -> list[tuple[bytes, str]]:
        """The project's device certificates as ``(serial number, the device with it)``, the
        device as ``address name`` or empty when no device has its serial number."""
        if self._pid is None:
            return []
        owners = {
            serial: f"{d.individual_address or '-'} {d.display_name}".strip()
            for d in self.devices
            if (serial := self._device_serial(d.node_id)) is not None
        }
        return [
            (fdsk.serial_number, owners.get(fdsk.serial_number, ""))
            for fdsk in self._svc.device_certificates(self._pid).values()
        ]

    def _device_serial(self, node_id: int) -> bytes | None:
        from editor_gui.device_info import serial_from_project

        info = self.get_device_info(node_id)
        return serial_from_project(info.serial_number) if info is not None else None

    def remove_device_certificate(self, serial_number: bytes) -> None:
        """Remove a device certificate from the project (one undo step)."""
        if self._pid is None:
            return
        if self._refuse_edit(self._certificate_conflict(serial_number)):
            return
        with self._io_lock:
            self._svc.remove_device_certificate(self._pid, serial_number)
        self._bump(structural=False)

    def security_proxy_coupler(self, device: Device) -> bool:
        """Whether the device is a coupler with the security extensions (its hardware program's
        ``CouplerCapabilities`` has ``SecurityProxy``) commissioned securely. Cached (see
        _device_read): the device settings ask every frame."""
        if self._pid is None or device.app is None:
            return False
        return self._device_read(
            "security_proxy_coupler",
            device.node_id,
            lambda: self._security_proxy_coupler(device.node_id),
        )

    def _security_proxy_coupler(self, node_id: int) -> bool:
        assert self._pid is not None
        try:
            ref = self._svc.device(self._pid, node_id).hardware2program_ref_id
        except KeyError:
            return False
        if not ref or "SecurityProxy" not in self._catalog.coupler_capabilities(ref):
            return False
        return self._svc.secure_commissioning(self._pid, node_id)

    def unicast_broadcast_blocking(self, device: Device) -> str | None:
        """The coupler's blocking setting (``"On"``/``"Off"``, ``None`` = Auto)."""
        if self._pid is None:
            return None
        return self._svc.unicast_broadcast_blocking(self._pid, device.node_id)

    def set_unicast_broadcast_blocking(self, device: Device, mode: str | None) -> None:
        if self._edit_blocked(device.node_id):
            return
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_unicast_broadcast_blocking(self._pid, device.node_id, mode)
        self._bump(structural=False)

    def persist_dali_backup(
        self,
        device: Device,
        name: str,
        data: bytes,
        *,
        label: str | None = None,
        strict: bool = False,
    ) -> None:
        """Persist a DALI DCA backup blob into the device's ``BinaryData`` as one undo step.

        ``name`` is the BinaryData entry name (e.g. ``DaliGC16-Backup-Store``); ``data`` the
        raw UTF-16 XML. Refreshes the device so a later read sees the new blob, then bumps the
        revision. Where the application keeps a copy of a changed field in a parameter (the
        Eelectron gateway: descriptions, an ECG's group and type, template modes), the parameter
        is set in the same step. A value the parameter does not take raises ``ValueError`` and
        stores nothing when ``strict`` (an edit by the user); otherwise the blob is stored
        without that parameter and a warning is logged, because the blob then records what a
        run on the bus has already done to the gateway.
        """
        from editor_gui.plugin_blob_readers.dali_backup import gc16

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            edits = gc16.parameter_edits(
                current, name, self.device_binary_data(current, name), data
            )
            self._persist_dali_backup(current, name, data, edits, label, strict)

    def edit_dali_backup(
        self, device: Device, name: str, expected: bytes, ref_id: str, value: str
    ) -> None:
        """Edit the current GC16 backup with its parameter mirrors in the same step."""
        from copy import deepcopy

        from editor_gui.plugin_blob_readers.dali_backup import (
            apply_edit,
            gc16,
            parse_device,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if current is None or self.device_binary_data(current, name) != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            before = parse_device(expected)
            if before is None:
                raise ValueError("payload is not a DALI backup blob")
            updated = deepcopy(before)
            data = apply_edit(expected, ref_id, value, root=updated)
            edits = gc16.parameter_edits(current, name, before, updated)
            self._persist_dali_backup(current, name, data, edits, None, strict=True)

    def _persist_dali_backup(
        self,
        current: Device,
        name: str,
        data: bytes,
        edits: list[tuple[str, str]],
        label: str | None,
        strict: bool,
    ) -> None:
        if self._edit_blocked(current.node_id):
            return
        if not edits:
            self.persist_device_blob(current, name, data, label=label)
            return
        old_active = self.parameter_driven_com_objects(current)
        try:
            changes = current.change_param_values(
                edits, validate=True, skip_invalid=not strict
            )
            refused = [ref for ref, _ in edits if ref not in changes]
            if refused:
                self._log.warning(
                    "dali backup stored without parameters that do not take its values",
                    device=current.node_id,
                    blob=name,
                    parameters=refused,
                )
            self._persist_param_changes(
                current, changes, old_active, label=label, binary_data={name: data}
            )
        except Exception:
            self._refresh_device(current.node_id)
            raise

    def edit_e64pro(
        self, device: Device, expected: bytes, edit: "E64Edit | list[E64Edit]"
    ) -> bytes:
        """Store offline DCA edits as one undo step against the expected revision."""
        from editor_gui.plugin_blob_readers.dali_backup import e64pro

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            entry = e64pro.backup(current) if current is not None else None
            if current is None or entry is None or entry[1] != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            data = expected
            operations = edit if isinstance(edit, list) else (edit,)
            for operation in operations:
                data = e64pro.apply(data, operation)
            self._persist_e64pro(
                current,
                expected,
                data,
                S.E64_HISTORY_EDIT,
                imported_templates=frozenset(
                    op.slot
                    for op in operations
                    if op.action == "import" and op.section == "templates"
                ),
            )
            return data

    def import_e64pro(
        self, device: Device, expected: bytes | None, data: bytes
    ) -> bytes:
        """Replace the offline DCA configuration in one undo step."""
        from editor_gui.plugin_blob_readers.dali_backup import e64pro

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if self._pid is None or current is None or not e64pro.supports(current):
                raise ValueError(S.E64_INVALID_SELECTION)
            entry = e64pro.backup(current)
            if (entry[1] if entry else None) != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            data = e64pro.import_configuration(
                data, current.individual_address or "", self._project_name_for_keyring()
            )
            self._persist_e64pro(
                current, expected, data, S.E64_HISTORY_IMPORT, imported=True
            )
            return data

    def apply_e64pro_readback(
        self, device: Device, expected: bytes, data: bytes
    ) -> None:
        """Save verified gateway readback with parameter mirrors in one undo step."""
        from editor_gui.plugin_blob_readers.dali_backup import e64pro

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            entry = e64pro.backup(current) if current is not None else None
            if current is None or entry is None or entry[1] != expected:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            e64pro.document(data)
            self._persist_e64pro(current, expected, data, S.DALI_PERSIST_LABEL)

    def _persist_e64pro(
        self,
        device: Device,
        before: bytes | None,
        data: bytes,
        label: str,
        *,
        imported: bool = False,
        imported_templates: frozenset[str] = frozenset(),
    ) -> None:
        if self._edit_blocked(device.node_id):
            return
        from editor_gui.plugin_blob_readers.dali_backup import e64pro

        edits = e64pro.description_parameters(
            device, None if imported else before, data
        )
        mode_edits = e64pro.template_mode_parameters(
            device,
            None if imported else before,
            data,
            imported_slots=imported_templates,
        )
        if not edits and not mode_edits:
            self.persist_device_blob(device, e64pro.BACKUP_NAME, data, label=label)
            return
        old_active = self.parameter_driven_com_objects(device)
        try:
            changes = device.change_param_values(edits, validate=True) if edits else {}
            changes.update(
                {ref: (device.get_param_value(ref), value) for ref, value in mode_edits}
            )
            device.apply_param_values(dict(mode_edits))
            for ref, change in device.recalculate_params(
                ref for ref, _ in mode_edits
            ).items():
                changes[ref] = (changes.get(ref, change)[0], change[1])
            self._persist_param_changes(
                device,
                changes,
                old_active,
                label=label,
                binary_data={e64pro.BACKUP_NAME: data},
            )
        except Exception:
            self._refresh_device(device.node_id)
            raise

    def export_e64pro(self, device: Device) -> bytes:
        """Export the current offline DCA configuration as standalone device XML."""
        from editor_gui.plugin_blob_readers.dali_backup import e64pro

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            entry = e64pro.backup(current) if current is not None else None
            if entry is None:
                raise ValueError(S.E64_INVALID_CONFIGURATION)
            return e64pro.export_configuration(entry[1])

    def store_dali_report(
        self, device: Device, channel: int, generation: int, report: "DiagnosticReport"
    ) -> None:
        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if (
                generation != self.generation
                or current is None
                or current.individual_address != device.individual_address
                or current.app is None
                or device.app is None
                or current.app.id != device.app.id
            ):
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            self._dali_reports[device.node_id, channel] = (
                current.individual_address or "",
                current.app.id,
                report,
            )

    def dali_report(
        self, device: Device, channel: int = 0
    ) -> "DiagnosticReport | None":
        with self._io_lock:
            cached = self._dali_reports.get((device.node_id, channel))
            if (
                cached is None
                or device.app is None
                or cached[:2] != (device.individual_address or "", device.app.id)
            ):
                return None
            return cached[2]

    def persist_device_blob(
        self,
        device: Device,
        name: str,
        data: bytes,
        *,
        label: str | None = None,
    ) -> None:
        """Upsert a device ``BinaryData`` entry (by ``name``) as one undo step, then refresh.

        Generic vendor-blob persistence: a DALI DCA backup, a triton LCD display config, etc. A
        later ``.knxproj`` export carries whatever is stored here.
        """
        if self._edit_blocked(device.node_id):
            return
        if self._pid is None:
            return
        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            if self.device_binary_data(current, name) == data:
                return
            previous = next(
                (entry for entry in current.binary_data if entry.name == name), None
            )
            self._svc.upsert_device_binary_data(
                self._pid,
                device.node_id,
                name,
                data,
                label=label,
                ref_id=previous.ref_id if previous else "",
                do_not_copy=previous.do_not_copy if previous else False,
            )
        self._refresh_device(device.node_id)
        self._bump(structural=False)

    @staticmethod
    def has_mdt_firmware(device: Device) -> bool:
        return device.app is not None and device.app.manufacturer_id == "M-0083"

    def prepare_mdt_firmware_read(self, node_id: int) -> "FirmwareReadTarget":
        from editor_gui.programming_mdt import FirmwareReadTarget

        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None or not self.has_mdt_firmware(device):
            raise ValueError("Device is not an MDT device")
        assert device.app is not None
        target = FirmwareReadTarget(
            self.generation,
            node_id,
            device.individual_address or "",
            device.app.id,
            device.order_number,
        )
        stored = self._mdt_firmware_reads.get(node_id)
        if stored is not None and stored[0] != target:
            del self._mdt_firmware_reads[node_id]
        return target

    def apply_mdt_firmware_read(
        self, target: "FirmwareReadTarget", info: "FirmwareInfo"
    ) -> dict[str, Any]:
        """Keep a session readout without changing configuration or history."""
        if self.prepare_mdt_firmware_read(target.node_id) != target:
            raise ValueError("Device changed while reading; read it again")
        self._mdt_firmware_reads[target.node_id] = (
            target,
            info,
            datetime.datetime.now(datetime.UTC).isoformat(),
        )
        return self.mdt_firmware(target.node_id)

    @revision_cached
    def mdt_firmware_catalog(self) -> "FirmwareCatalog":
        from xknxeditor.vendor.mdt.firmware import bundled_catalog, load_catalog

        data = (
            self._svc.project_user_file(self._pid, "MDT-Firmware-Catalog.json")
            if self._pid
            else None
        )
        return load_catalog(data) if data is not None else bundled_catalog()

    def import_mdt_firmware_catalog(self, data: bytes, source: str) -> None:
        """Store release metadata once for the project; never store firmware payloads."""
        from xknxeditor.vendor.mdt.firmware import import_catalog

        if self._pid is None:
            raise ValueError("No project open")
        catalog = import_catalog(data, source)
        with self._io_lock:
            self._svc.set_project_user_file(
                self._pid,
                "MDT-Firmware-Catalog.json",
                catalog.dump(),
                label=S.MDT_FIRMWARE_IMPORT,
            )
        self._bump(structural=False)

    @revision_cached_by_args
    def _mdt_firmware_releases(
        self, product: str, info: "FirmwareInfo | None"
    ) -> dict[str, Any]:
        from dataclasses import asdict

        from xknxeditor.vendor.mdt.firmware import version_key

        catalog = self.mdt_firmware_catalog()
        releases = catalog.compatible_releases(product, info) if info else ()
        latest = releases[-1].version if releases else None
        if info is None or info.hardware_key is None:
            status = "hardware_identity_not_read"
        elif latest is None:
            status = "no_compatible_release"
        elif info.version is None or info.version == "0.0":
            status = "installed_version_unknown"
        elif version_key(info.version) < version_key(latest):
            status = "update_available"
        elif version_key(info.version) > version_key(latest):
            # The catalog may be older than the device's firmware.
            status = "newer_than_catalog"
        else:
            status = "up_to_date"
        return {
            "catalog_source": catalog.source,
            "catalog_latest_modified": catalog.latest_modified,
            "catalog_variants": [
                {"hardware_key": key, "releases": [asdict(r) for r in releases]}
                for key, releases in catalog.variants_for_product(product)
            ],
            "compatible_releases": [asdict(r) for r in releases],
            "latest_compatible_version": latest,
            "compatibility_status": status,
            "hardware_compatibility_verified": bool(releases),
        }

    def mdt_firmware(self, node_id: int) -> dict[str, Any]:
        """Compare read device identity and version with the project's firmware catalog."""
        from dataclasses import asdict

        target = self.prepare_mdt_firmware_read(node_id)
        stored = self._mdt_firmware_reads.get(node_id)
        info = stored[1] if stored is not None and stored[0] == target else None
        bootloader = info.bootloader if info else None
        return {
            "node_id": node_id,
            "address": target.address,
            "product": target.product,
            "installed_version": info.version if info else None,
            "read_at": stored[2] if info is not None and stored else None,
            "order_info_hex": info.order_info.hex()
            if info and info.order_info
            else None,
            "hardware_type_hex": info.hardware_type.hex()
            if info and info.hardware_type
            else None,
            "version_property_hex": info.version_property.hex()
            if info and info.version_property
            else None,
            "hardware_key": info.hardware_key.hex()
            if info and info.hardware_key
            else None,
            "bsl_info_hex": info.bsl_info.hex() if info and info.bsl_info else None,
            "bootloader": asdict(bootloader) if bootloader is not None else None,
            "identity_error": info.identity_error if info else None,
            **self._mdt_firmware_releases(target.product, info),
        }

    @staticmethod
    def mdt_dca_profile(device: Device) -> "DcaProfile | None":
        from xknxeditor.vendor.mdt import profile_for_application

        return (
            profile_for_application(device.app.id) if device.app is not None else None
        )

    def mdt_symbols(self, node_id: int) -> dict[str, Any]:
        """Named symbol slots and the selected library, without changing the project."""
        return self._mdt_symbols(
            node_id,
            tuple(S.MDT_SYMBOL_ROLES.items()),
            tuple(S.MDT_SYMBOL_GROUPS.items()),
            S.MDT_SYMBOL,
        )

    def recover_mdt_dca(
        self, node_id: int, addin_data: Mapping[str, Mapping[str, bytes]]
    ) -> dict[int, str] | None:
        """Apply validated DCA data before the read-back object flags and links.

        The Recover service calls this inside the undo step that adds the device.
        Layouts and VisuControl blobs are already held by recovered parameters.
        """
        from xknxeditor.vendor.mdt.symbols import read_symbols, recovered_symbol_entries

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if device is None or self._pid is None:
            raise ValueError("Recovered device no longer exists")
        if addin_data and (
            profile is None
            or profile.kind != "symbols"
            or set(addin_data) != {profile.app_id}
        ):
            raise ValueError("Recovered DCA data does not match this application")
        if profile is None or profile.kind == "layout":
            return None
        if profile.kind == "symbols":
            entries = addin_data.get(profile.app_id, {})
            symbols = read_symbols(entries, profile)
            expected = recovered_symbol_entries(
                {symbol.slot: symbol.data for symbol in symbols}, profile
            )
            if dict(entries) != expected:
                raise ValueError("Invalid recovered MDT symbol data")
            self._svc.set_device_addin_data(
                self._pid, node_id, profile.app_id, expected
            )
        else:
            self.import_mdt_visucontrol(node_id, self.export_mdt_visucontrol(node_id))
            current = self.find_device_by_node_id(node_id)
            assert current is not None
            return {co.number: co.id for co in current.get_visible_com_objects()}
        self._bump(structural=False)
        return None

    def prepare_mdt_symbol_read(self, node_id: int) -> "SymbolReadTarget":
        from editor_gui.programming_mdt import SymbolReadTarget

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if (
            self._pid is None
            or device is None
            or device.app is None
            or not device.individual_address
            or profile is None
            or profile.kind != "symbols"
        ):
            raise ValueError("Device has no MDT symbol configuration or address")
        return SymbolReadTarget(
            self.generation,
            node_id,
            device.individual_address,
            device.app.id,
            tuple(
                sorted(
                    self._svc.device_addin_data(
                        self._pid, node_id, profile.app_id
                    ).items()
                )
            ),
        )

    def apply_mdt_symbol_read(
        self, target: "SymbolReadTarget", symbols: Mapping[int, bytes]
    ) -> int:
        """Replace device symbols after a complete read, retaining all other configuration."""
        if reason := self.programming_conflict(target.node_id):
            raise ValueError(reason)
        from xknxeditor.vendor.mdt import profile_for_application
        from xknxeditor.vendor.mdt.symbols import recovered_symbol_entries

        with self._io_lock:
            if self.prepare_mdt_symbol_read(target.node_id) != target:
                raise ValueError(
                    "Device or symbols changed while reading; read them again"
                )
            profile = profile_for_application(target.application_id)
            assert profile is not None and self._pid is not None
            entries: dict[str, bytes | None] = dict(
                recovered_symbol_entries(symbols, profile)
            )
            entries["Lib"] = None
            self._svc.set_device_addin_data(
                self._pid,
                target.node_id,
                profile.app_id,
                entries,
                label=f"{target.address}: {S.MDT_READ_SYMBOLS}",
            )
        self._bump(structural=False)
        return len(symbols)

    @revision_cached_by_args
    def _mdt_symbols(
        self,
        node_id: int,
        role_names: tuple[tuple[str, str], ...],
        group_names: tuple[tuple[str, str], ...],
        symbol_name: str,
    ) -> dict[str, Any]:
        from xknxeditor.vendor.mdt.symbols import read_symbols

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        entries = self._svc.device_addin_data(self._pid, node_id, profile.app_id)
        symbols = read_symbols(entries, profile)
        library_unknown = (
            profile.app_id == "M0083-A0041"
            and "Lib" not in entries
            and len(symbols) == profile.slots
        )
        library = self._mdt_symbol_library(node_id)
        names = dict(role_names)
        slot_info: list[dict[str, Any]] = []
        for slot in range(profile.slots):
            role = (
                profile.symbol_roles[slot] if slot < len(profile.symbol_roles) else None
            )
            name = f"{symbol_name} {slot + 1}"
            slot_info.append(
                {
                    "slot": slot,
                    "name": f"{name}: {names[role]}" if role else name,
                    "role": role,
                    "group": "functional" if role else "normal",
                    "editable": slot >= profile.first_custom_slot,
                }
            )
        return {
            "app_id": profile.app_id,
            "slots": profile.slots,
            "first_custom_slot": profile.first_custom_slot,
            "slot_info": slot_info,
            "groups": dict(group_names),
            "new_library": None
            if library_unknown
            else entries.get(
                "Lib",
                b"\x01"
                if device is not None and ".02" in device.order_number
                else b"\x00",
            )
            == b"\x01",
            "symbols": [
                {
                    "slot": symbol.slot,
                    "grayscale_hex": symbol.grayscale.hex(),
                    "data_hex": symbol.data.hex(),
                }
                for symbol in symbols
            ],
            "defaults": library,
            "default_libraries": [
                newer
                for newer in (
                    (False, True) if profile.app_id == "M0083-A0041" else (False,)
                )
                if len(self._mdt_symbol_library(node_id, newer)) == profile.slots
            ],
        }

    @revision_cached_by_args
    def _mdt_symbol_library(
        self, node_id: int, new_library: bool | None = None
    ) -> list[dict[str, Any]]:
        from xknxeditor.vendor.mdt.symbols import read_symbol_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if (
            self._pid is None
            or profile is None
            or profile.kind != "symbols"
            or device is None
        ):
            return []
        entries = self._svc.device_addin_data(self._pid, node_id, profile.app_id)
        if (
            profile.app_id == "M0083-A0041"
            and new_library is None
            and "Lib" not in entries
            and all(f"Symbol_{slot}_data" in entries for slot in range(profile.slots))
        ):
            return []
        second = ".02" in device.order_number
        newer = (
            entries.get("Lib", bytes([second])) == b"\x01"
            if new_library is None
            else new_library
        )
        for filename in (f"{profile.app_id}.etsapp", f"{profile.app_id}-symbols.zip"):
            archive = self._svc.project_user_file(self._pid, filename)
            if archive is None:
                continue
            try:
                if filename.endswith("-symbols.zip"):
                    from xknxeditor.vendor.mdt.symbol_resources import (
                        prepare_default_library,
                    )

                    assert device.app is not None
                    archive = prepare_default_library(archive, device.app.id)
                symbols = read_symbol_library(
                    archive,
                    profile,
                    new_library=newer,
                    second_generation=second,
                )
            except ValueError:
                continue
            return [
                {
                    "slot": s.slot,
                    "grayscale_hex": s.grayscale.hex(),
                    "data_hex": s.data.hex(),
                }
                for s in symbols
            ]
        return []

    def import_mdt_default_library(self, node_id: int, archive: bytes) -> None:
        """Attach validated standard pixels once for matching devices, retaining all overrides."""
        from xknxeditor.vendor.mdt.symbol_resources import prepare_default_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or device is None or device.app is None:
            raise ValueError("Device has no MDT symbol configuration")
        resources = prepare_default_library(archive, device.app.id)
        with self._io_lock:
            self._svc.set_project_user_file(
                self._pid,
                f"{profile.app_id}-symbols.zip",
                resources,
                label=S.MDT_ADD_DEFAULT_LIBRARY,
            )
        self._bump(structural=False)

    def restore_mdt_symbol(self, node_id: int, slot: int) -> None:
        symbol = next(
            (s for s in self._mdt_symbol_library(node_id) if s["slot"] == slot), None
        )
        if symbol is None:
            raise ValueError(
                "The default symbol library is not available in this project"
            )
        self.set_mdt_symbol(node_id, slot, symbol["grayscale_hex"])

    def set_mdt_symbol(
        self, node_id: int, slot: int, grayscale_hex: str | None
    ) -> None:
        """Set a custom symbol, or remove its override; one undo step."""
        if self._edit_blocked(node_id):
            return
        from xknxeditor.vendor.mdt.symbols import Symbol

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        if (
            type(slot) is not int
            or not profile.first_custom_slot <= slot < profile.slots
        ):
            raise ValueError("Symbol slot is outside this device's library")
        assert device is not None
        entries: dict[str, bytes | None] = {
            f"Symbol_{slot}_bmp": None,
            f"Symbol_{slot}_data": None,
        }
        if grayscale_hex is not None:
            entries.update(Symbol(slot, bytes.fromhex(grayscale_hex)).entries(profile))
        self._svc.set_device_addin_data(
            self._pid,
            node_id,
            profile.app_id,
            entries,
            label=f"{device_label(device)}: {S.MDT_SYMBOL} {slot + 1}",
        )
        self._bump(structural=False)

    def set_mdt_symbol_library(self, node_id: int, new_library: bool) -> None:
        if self._edit_blocked(node_id):
            return
        if type(new_library) is not bool:
            raise ValueError("Symbol library selection must be a boolean")
        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.app_id != "M0083-A0041":
            raise ValueError("Device has no selectable MDT symbol library")
        self._svc.set_device_addin_data(
            self._pid, node_id, profile.app_id, {"Lib": bytes([new_library])}
        )
        self._bump(structural=False)

    def mdt_symbol_payload(
        self, node_id: int, *, include_defaults: bool = False
    ) -> dict[int, bytes]:
        """Resolve and validate the exact symbols for a queued bus operation."""
        view = self.mdt_symbols(node_id)
        entries = (
            [*view["defaults"], *view["symbols"]]
            if include_defaults
            else view["symbols"]
        )
        symbols = {s["slot"]: bytes.fromhex(s["data_hex"]) for s in entries}
        if include_defaults and set(symbols) != set(range(view["slots"])):
            raise ValueError(
                "The complete default symbol library is not attached to this project"
            )
        if not symbols:
            raise ValueError("No custom symbols to transfer")
        return symbols

    def load_mdt_default_symbols(
        self, node_id: int, *, new_library: bool = False
    ) -> None:
        """Select a complete default library and remove custom overrides in one undo step."""
        if self._edit_blocked(node_id):
            return
        if type(new_library) is not bool:
            raise ValueError("Symbol library selection must be a boolean")
        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        if new_library and profile.app_id != "M0083-A0041":
            raise ValueError("Device has only one default symbol library")
        if len(self._mdt_symbol_library(node_id, new_library)) != profile.slots:
            raise ValueError(
                "The complete default symbol library is not attached to this project"
            )
        entries: dict[str, bytes | None] = {
            f"Symbol_{slot}_{suffix}": None
            for slot in range(profile.slots)
            for suffix in ("bmp", "data")
        }
        if profile.app_id == "M0083-A0041":
            entries["Lib"] = bytes([new_library])
        assert device is not None
        self._svc.set_device_addin_data(
            self._pid,
            node_id,
            profile.app_id,
            entries,
            label=f"{device_label(device)}: {S.MDT_LOAD_DEFAULTS}",
        )
        self._bump(structural=False)

    def import_mdt_symbol_library(
        self, node_id: int, archive: bytes, *, invert: bool = False
    ) -> None:
        """Replace all editable symbols from a complete ZIP library in one undo step."""
        if self._edit_blocked(node_id):
            return
        from xknxeditor.vendor.mdt.symbols import import_symbol_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if self._pid is None or profile is None or profile.kind != "symbols":
            raise ValueError("Device has no MDT symbol configuration")
        symbols = import_symbol_library(archive, profile, invert=invert)
        entries = {
            key: value for s in symbols for key, value in s.entries(profile).items()
        }
        assert device is not None
        self._svc.set_device_addin_data(
            self._pid,
            node_id,
            profile.app_id,
            entries,
            label=f"{device_label(device)}: {S.MDT_IMPORT_LIBRARY}",
        )
        self._bump(structural=False)

    def export_mdt_symbol_library(self, node_id: int) -> bytes:
        """Export every editable effective symbol as a numbered BMP in a ZIP archive."""
        from xknxeditor.vendor.mdt.symbols import export_symbol_library

        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device is not None else None
        if profile is None:
            raise ValueError("Device has no MDT symbol configuration")
        view = self.mdt_symbols(node_id)
        symbols = {
            s["slot"]: bytes.fromhex(s["data_hex"])
            for s in (*view["defaults"], *view["symbols"])
        }
        return export_symbol_library(symbols, profile)

    def _mdt_layout(self, node_id: int) -> "tuple[Device, Layout]":
        from xknxeditor.vendor.mdt.layout import Layout

        device = self.find_device_by_node_id(node_id)
        if device is None or self.mdt_dca_profile(device) is None:
            raise ValueError("Device has no MDT layout configuration")
        profile = self.mdt_dca_profile(device)
        assert profile is not None
        if profile.kind != "layout" or device.dynamic_ui is None:
            raise ValueError("Device has no MDT layout configuration")
        return device, Layout(
            {
                ref: device.get_param_value(ref)
                for ref in device.dynamic_ui.parameter_ref_ids()
            }
        )

    @revision_cached_by_args
    def mdt_layout(self, node_id: int) -> dict[str, Any]:
        """Read page layouts and function choices from the current parameter state."""
        import re
        from dataclasses import asdict

        _device, layout = self._mdt_layout(node_id)
        orientation = "V"
        functions: dict[int, str] = {}
        status_functions: dict[int, str] = {}
        for ref, value in layout.values.items():
            if ref.endswith("_P-28_R-128"):
                orientation = "H" if value == "1" else "V"
            match = re.search(r"MD-2_M-(\d+)_MI-(\d+)_P-1_R-\d+$", ref)
            if match:
                module, instance = map(int, match.groups())
                number = instance if module == 2 else (module - 5) * 8 + instance
                functions.setdefault(number, str(value or ""))
            status_match = re.search(r"MD-1_M-\d+_MI-(\d+)_P-7_R-\d+$", ref)
            if status_match:
                status_functions[int(status_match[1])] = str(value or "")
        return {
            "orientation": orientation,
            "width": 720,
            "height": layout.height,
            "status_functions": [
                {"number": n, "name": name}
                for n, name in sorted(status_functions.items())
            ],
            "pages": [asdict(page) for page in layout.pages(orientation)],
            "functions": [
                {"number": key, "name": value}
                for key, value in sorted(functions.items())
            ],
        }

    def set_mdt_layout(
        self,
        node_id: int,
        page_number: int,
        name: str,
        orientation: str,
        tiles: list[dict[str, int]],
    ) -> None:
        if self._edit_blocked(node_id):
            return
        from xknxeditor.vendor.mdt.layout import Page, Tile

        if orientation not in ("V", "H"):
            raise ValueError("Orientation must be V or H")
        device, layout = self._mdt_layout(node_id)
        page = Page(
            page_number, name, orientation, tuple(Tile(**tile) for tile in tiles)
        )
        changes = layout.changes(page)
        function_key = "status_functions" if page_number <= 0 else "functions"
        available = {0, *(f["number"] for f in self.mdt_layout(node_id)[function_key])}
        if any(tile.function not in available for tile in page.tiles):
            raise ValueError(
                "Tile function is not available in this device configuration"
            )
        self.edit_params(
            device,
            list(changes.items()),
            mode="transfer",
            label=f"{device_label(device)}: {name or page_number}",
        )

    @staticmethod
    def is_smarttouch(device: Device | None) -> bool:
        """Whether the device is a Busch-Jaeger SmartTouch panel."""
        from editor_gui.plugins.project.smarttouch import is_smarttouch

        return is_smarttouch(device)

    def _smarttouch(self, node_id: int) -> "tuple[Device, DynamicUI, SmartTouch]":
        from editor_gui.plugins.project.smarttouch import touch_of

        device = self.find_device_by_node_id(node_id)
        found = touch_of(device)
        if device is None or found is None:
            raise ValueError(S.SMARTTOUCH_NOT_A_PANEL)
        return device, *found

    @revision_cached_by_args
    def smarttouch(self, node_id: int) -> dict[str, Any]:
        """The SmartTouch panel of a device, read from its parameters (see
        ``smarttouch.panel_dict``), with the favourite controls of its navigation data. Shared
        by every caller: do not change it."""
        from editor_gui.plugins.project.smarttouch import favourites_list, panel_dict

        device, _dyn, touch = self._smarttouch(node_id)
        return {
            **panel_dict(touch),
            "favourites": favourites_list(touch, self._smarttouch_favourites(device)),
        }

    def _apply_smarttouch(
        self,
        node_id: int,
        plan: "Callable[[SmartTouch], tuple[Edits, str]]",
        mode: ParamMode = "transfer",
    ) -> int | None:
        """Apply the edits ``plan`` gives for the panel as one undo step labelled with the text
        it gives; the id of the first item the edits added, if any."""
        from editor_gui.plugins.project.smarttouch import item_ids

        if self._edit_blocked(node_id):
            return None
        _device, _dyn, touch = self._smarttouch(node_id)
        edits, label = plan(touch)
        if not edits:
            return None
        before = set(item_ids(touch.panel))

        def run(live: "Live") -> None:
            if mode == "raw":
                live.set(edits, calculate=False)
            else:
                live.edit(edits)

        self._smarttouch_live(node_id, label, run)
        after = item_ids(self._smarttouch(node_id)[2].panel)
        return next((i for i in after if i not in before), None)

    def _add_smarttouch(
        self, node_id: int, plan: "Callable[[SmartTouch], Edits]", label: str
    ) -> int:
        added = self._apply_smarttouch(node_id, lambda t: (plan(t), label))
        if added is None:
            raise RuntimeError("The SmartTouch operation added no item")
        return added

    def smarttouch_add_main_homepage(self, node_id: int) -> int:
        """Set the panel up with its main homepage; returns its id."""
        return self._add_smarttouch(
            node_id, lambda t: t.add_main_homepage(), S.SMARTTOUCH_ADD_MAIN_HOMEPAGE
        )

    def smarttouch_add_page(
        self, node_id: int, parent_id: int = SMARTTOUCH_ROOT, name: str | None = None
    ) -> int:
        """Add a homepage (``parent_id`` 1000) or a page of the room ``parent_id``."""
        return self._add_smarttouch(
            node_id,
            lambda t: t.add_page(parent_id, name),
            S.SMARTTOUCH_ADD_HOMEPAGE
            if parent_id == SMARTTOUCH_ROOT
            else S.SMARTTOUCH_ADD_ROOM_PAGE,
        )

    def smarttouch_add_floor(self, node_id: int, name: str | None = None) -> int:
        return self._add_smarttouch(
            node_id, lambda t: t.add_floor(name), S.SMARTTOUCH_ADD_FLOOR
        )

    def smarttouch_add_room(
        self, node_id: int, parent_id: int = SMARTTOUCH_ROOT, name: str | None = None
    ) -> int:
        """Add a room on the top level (``parent_id`` 1000) or to the floor ``parent_id``."""
        return self._add_smarttouch(
            node_id, lambda t: t.add_room(parent_id, name), S.SMARTTOUCH_ADD_ROOM
        )

    def smarttouch_add_control(
        self,
        node_id: int,
        page_id: int,
        function_code: int,
        position: int,
        name: str | None = None,
    ) -> int:
        """Add a control of the type ``function_code`` at ``position`` (row * 4 + column)."""
        return self._add_smarttouch(
            node_id,
            lambda t: t.add_control(page_id, function_code, position, name),
            S.SMARTTOUCH_ADD_CONTROL,
        )

    def smarttouch_add_function(
        self, node_id: int, key: str, name: str | None = None
    ) -> int:
        """Add a function to the list ``key`` of the panel (``alarms``, ``logic_functions``,
        ``scene_actuators``, ``time_programs`` or ``rtc_internals``); returns its id."""
        labels = {
            "alarms": S.SMARTTOUCH_ADD_ALARM,
            "logic_functions": S.SMARTTOUCH_ADD_LOGIC_FUNCTION,
            "scene_actuators": S.SMARTTOUCH_ADD_SCENE_ACTUATOR,
            "time_programs": S.SMARTTOUCH_ADD_TIME_PROGRAM,
            "rtc_internals": S.SMARTTOUCH_ADD_RTC,
        }
        if key not in labels:
            raise ValueError(f"Unknown list of functions {key!r}")
        return self._add_smarttouch(
            node_id, lambda t: t.add_function(key, name), labels[key]
        )

    def smarttouch_add_alarm(self, node_id: int, name: str | None = None) -> int:
        return self.smarttouch_add_function(node_id, "alarms", name)

    def smarttouch_add_logic_function(
        self, node_id: int, name: str | None = None
    ) -> int:
        return self.smarttouch_add_function(node_id, "logic_functions", name)

    def smarttouch_add_scene_actuator(
        self, node_id: int, name: str | None = None
    ) -> int:
        return self.smarttouch_add_function(node_id, "scene_actuators", name)

    def smarttouch_rename(self, node_id: int, item_id: int, name: str) -> None:
        """Rename an item of the panel; a function whose name the navigation data keeps (an
        RTC) is renamed there."""
        from xknxeditor.vendor.smarttouch import SmartTouchError
        from xknxeditor.vendor.smarttouch.model import NAME_BYTES

        _device, _dyn, touch = self._smarttouch(node_id)
        if not touch.names_kept(item_id):
            self._apply_smarttouch(
                node_id,
                lambda t: (
                    t.rename(item_id, name),
                    S.SMARTTOUCH_RENAME.format(old=t.item(item_id).name, new=name),
                ),
            )
            return
        old = touch.item(item_id).name
        if len(name.encode()) > NAME_BYTES:
            raise SmartTouchError("name_too_long", name=name, limit=NAME_BYTES)
        if not name or name == old:
            return

        def renamed(stored: "ProjectData | None") -> "ProjectData | None":
            if stored is None:
                return None
            return replace(
                stored,
                rtc_internals=tuple(
                    replace(entry, name=name) if entry.id == item_id else entry
                    for entry in stored.rtc_internals or ()
                ),
            )

        self._store_smarttouch_navigation(
            node_id, renamed, S.SMARTTOUCH_RENAME.format(old=old, new=name)
        )

    def smarttouch_move(
        self, node_id: int, item_id: int, index: int, parent_id: int | None = None
    ) -> None:
        """Move a page, room or floor to ``index`` among its siblings of ``parent_id`` (default:
        its own parent)."""
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.move(item_id, index, parent_id),
                S.SMARTTOUCH_MOVE.format(name=t.item(item_id).name),
            ),
        )

    def smarttouch_move_control(
        self, node_id: int, control_id: int, position: int
    ) -> None:
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.move_control(control_id, position),
                S.SMARTTOUCH_MOVE_CONTROL.format(name=t.item(control_id).name),
            ),
        )

    def smarttouch_resize_control(
        self, node_id: int, control_id: int, columns: int, rows: int | None = None
    ) -> None:
        """Make a control ``columns`` cells wide (and ``rows`` high, where its type offers
        sizes of other heights)."""
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.resize_control(control_id, columns, rows),
                S.SMARTTOUCH_RESIZE_CONTROL.format(name=t.item(control_id).name),
            ),
        )

    def smarttouch_delete(self, node_id: int, item_id: int) -> None:
        """Delete a page, room, floor, control or function with everything in it; its
        parameters go back to their defaults, also those not active now (``SmartTouch.delete``,
        set as they are)."""
        self._apply_smarttouch(
            node_id,
            lambda t: (
                t.delete(item_id),
                S.SMARTTOUCH_DELETE.format(name=t.item(item_id).name),
            ),
            mode="raw",
        )

    def smarttouch_set_mounting(self, node_id: int, vertical: bool) -> None:
        """Mount a RoomTouch upright (``vertical``) or on its side, as one undo step: every
        page is deleted with its controls, the mounting set and the main homepage made
        again. A panel not set up yet is set up so."""
        _device, _dyn, touch = self._smarttouch(node_id)
        if touch.family.vertical is None or touch.orientation_ref is None:
            raise ValueError(S.SMARTTOUCH_NO_MOUNTING)
        if touch.vertical == vertical and touch.is_set_up():
            return

        def run(live: "Live") -> None:
            if live.touch().vertical != vertical:
                while pages := (now := live.touch()).panel.homepages:
                    live.set(now.delete(pages[-1].id), calculate=False)
                ref = live.touch().orientation_ref
                if ref is None:
                    raise ValueError(S.SMARTTOUCH_NO_MOUNTING)
                live.set([(ref, "1" if vertical else "0")])
            if live.touch().main_homepage() is None:
                live.edit(live.touch().add_main_homepage())

        self._smarttouch_live(node_id, S.SMARTTOUCH_CHANGE_MOUNTING, run)

    def smarttouch_set_alarms_enabled(self, node_id: int, enabled: bool) -> None:
        """Switch the fault and alarm messages on or off; the messages stay in the parameters."""
        from xknxeditor.vendor.smarttouch import ALARMS

        device, dyn, touch = self._smarttouch(node_id)
        if touch.panel.alarms_enabled == enabled:
            return
        active = dyn.active_parameter_ref_ids()
        ref = next(
            (r for r in touch.layout.named(ALARMS, "UseAlarmmessages") if r in active),
            None,
        )
        if ref is None:
            raise ValueError(S.SMARTTOUCH_NO_ALARM_SETTING)
        label = S.SMARTTOUCH_ENABLE_ALARMS if enabled else S.SMARTTOUCH_DISABLE_ALARMS
        self.edit_params(
            device,
            [(ref, "1" if enabled else "0")],
            mode="transfer",
            label=f"{device_label(device)}: {label}",
        )

    def smarttouch_set_parameter(
        self, node_id: int, ref_id: str, value: str
    ) -> "ChangeSet":
        """Set one parameter of the panel as the user edits it, as one undo step: refused when
        the configuration keeps it itself or the value breaks a rule of the panel (a name too
        long, a page link to no page, a minimum above its maximum, a control that no longer
        fits its page)."""
        if self._edit_blocked(node_id):
            return {}
        from editor_gui.plugins.project.smarttouch import item_ids, touch_of

        device, _dyn, touch = self._smarttouch(node_id)
        touch.check_edit(ref_id, value)
        found = touch.layout.slot_of(ref_id)
        profile = touch.profile
        page = (
            profile.page_id(found[0].number)
            if found is not None and profile.is_page(found[0].number)
            else None
        )
        old_active = self.parameter_driven_com_objects(device)
        changes = device.change_param_values([(ref_id, value)], validate=True)
        try:
            after = touch_of(device)
            if (
                page is not None
                and after is not None
                and page in item_ids(after[1].panel)
            ):
                after[1].check_grid(page)
            self.commit_param_changes(device, changes, old_active)
        except Exception:
            # Refused or not stored: the device is built again from the project.
            self._refresh_device(device.node_id)
            raise
        return changes

    @revision_cached_by_args
    def smarttouch_item_parameters(self, node_id: int, item_id: int) -> "list[UiNode]":
        """The parameters of a page, room, floor, control or function of the panel as the
        parameter view shows them (see ``smarttouch.item_parameters``). Shared by every caller
        until the next change: do not change it."""
        from editor_gui.plugins.project.smarttouch import item_parameters

        device, _dyn, touch = self._smarttouch(node_id)
        return item_parameters(device.get_ui(), touch, item_id)

    @revision_cached_by_args
    def smarttouch_channel_parameters(
        self, node_id: int, channel: int
    ) -> "list[UiNode]":
        """The parameters of a settings channel of the panel, or the shared ones of its fault
        and alarm messages, logic functions or scene actuators (see
        ``smarttouch.channel_parameters``). Shared by every caller: do not change it."""
        from editor_gui.plugins.project.smarttouch import channel_parameters

        device, _dyn, touch = self._smarttouch(node_id)
        return channel_parameters(device.get_ui(), touch, channel)

    # -- SmartTouch: project files, image file, clear all, repair ---------------------------

    def _smarttouch_live[T](
        self,
        node_id: int,
        label: str,
        run: "Callable[[Live], T]",
        *,
        sync_navigation: bool = True,
    ) -> T:
        """Run ``run``'s steps on the live device and store them as one undo step labelled
        ``label``; refused or failed, the device is built again from the project.
        A caller that stores the final navigation in the same step can skip navigation sync.
        """
        if reason := self.programming_conflict(node_id):
            raise ValueError(reason)
        from editor_gui.plugins.project.smarttouch import Live

        device, _dyn, _touch = self._smarttouch(node_id)
        old_active = self.parameter_driven_com_objects(device)
        live = Live(device, lambda: self._com_object_changes(device, old_active)[0])
        try:
            result = run(live)
            self._persist_param_changes(
                device,
                live.changes,
                old_active,
                label=f"{device_label(device)}: {label}",
                sync_navigation=sync_navigation,
            )
        except Exception:
            self._refresh_device(device.node_id)
            raise
        return result

    def _smarttouch_navigation(self, device: Device) -> "ProjectData | None":
        """The navigation data stored for a panel, None without (or unreadable)."""
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME

        return self._read_smarttouch_navigation(
            device, self.device_binary_data(device, BLOB_NAME)
        )

    def _read_smarttouch_navigation(
        self, device: Device, data: bytes | None
    ) -> "ProjectData | None":
        from editor_gui.plugins.project.smarttouch import stored_navigation

        return stored_navigation(
            data,
            lambda message, error: self._log.warning(
                message, device=device.node_id, error=error
            ),
        )

    def _smarttouch_favourites(self, device: Device) -> "tuple[Favourite, ...]":
        stored = self._smarttouch_navigation(device)
        return stored.favourites if stored is not None else ()

    def _store_smarttouch_navigation(
        self,
        node_id: int,
        previous: "ProjectData | Callable[[ProjectData | None], ProjectData | None] | None",
        label: str | None = None,
    ) -> bool:
        """Store navigation from the panel's parameters and supplied or transformed navigation data."""
        if self._edit_blocked(node_id):
            return False
        from editor_gui.plugins.project.smarttouch import has_main_homepage
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME, write_project_data
        from xknxeditor.vendor.smarttouch.project_data import project_data

        device, dyn, touch = self._smarttouch(node_id)
        if self._pid is None or device.app is None:
            return False
        if not has_main_homepage(touch):
            raise ValueError(S.SMARTTOUCH_NOT_SET_UP)
        existing = self.device_binary_data(device, BLOB_NAME)
        if callable(previous):
            previous = previous(self._read_smarttouch_navigation(device, existing))
        data = write_project_data(
            project_data(
                touch,
                dyn.get_parameter_ref,
                device.app.id,
                previous,
            )
        )
        if data == existing:
            return False
        self._svc.set_parameters(
            self._pid,
            node_id,
            [],
            label=None if label is None else f"{device_label(device)}: {label}",
            binary_data={BLOB_NAME: data},
        )
        self._refresh_device(node_id)
        self._bump(structural=False)
        return True

    def _smarttouch_unlink(self, device: Device) -> None:
        """Remove every group address link of the device's group objects."""
        for co in device.com_objects:
            if co.db_id is None:
                continue
            for link in self.get_links_for_com_object(co.db_id):
                self.unlink_com_object_from_ga(link.id, co.db_id)

    def _smarttouch_group_objects(self, device: Device) -> "list[GroupObjectRefValue]":
        """The device's group objects as a project file lists them: their links, their flags
        where the project sets them and the datapoint subtype where it pins one."""
        from xknxeditor.vendor.smarttouch.blob import Connector, GroupObjectRefValue

        coirs = {r.ref_id: r for r in device.com_object_instance_refs}
        found: list[GroupObjectRefValue] = []
        for co in device.com_objects:
            if co.db_id is None:
                continue
            connectors: list[Connector] = []
            for link in self.get_links_for_com_object(co.db_id):
                ga = self.get_group_address(link.group_address_id)
                if ga is not None:
                    connectors.append(Connector(ga.raw, link.is_sending, ga.name))
            coir = coirs.get(co.id)
            flags: int | None = None
            if coir is not None and any(
                getattr(coir, f"{name}_flag") is not None for name in _STPL_FLAGS
            ):
                flags = sum(
                    bit for name, bit in _STPL_FLAGS.items() if getattr(co.flags, name)
                )
            token = co.datapoint_type_override or ""
            parts = token.split("-")
            subtype = int(parts[2]) if parts[0] == "DPST" and len(parts) == 3 else None
            found.append(
                GroupObjectRefValue(co.id, tuple(connectors), None, flags, subtype)
            )
        return found

    def smarttouch_export_project(self, node_id: int) -> bytes:
        """The panel as a project file of the Busch-Jaeger configuration tool (``.stpl``):
        its navigation data, its parameters, module instances and group objects with their
        links. No change."""
        from xknxeditor.vendor.smarttouch import build_export, write_stpl

        device, dyn, _touch = self._smarttouch(node_id)
        assert device.app is not None
        active = dyn.active_parameter_ref_ids()
        return write_stpl(
            build_export(
                device.app.program,
                dyn.get_parameter_ref,
                active.__contains__,
                self._smarttouch_group_objects(device),
                self._smarttouch_navigation(device),
            )
        )

    def smarttouch_import_project(
        self, node_id: int, data: bytes, assignments: bool = False
    ) -> dict[str, int]:
        """Replace the panel's configuration with a project file (``.stpl``) of the same
        application, not of a newer version of it, as one undo step: every group address link
        of the device is removed and every parameter set back to its default first, then the
        file's parameters, module parameters and navigation data (favourites included) are
        taken. With ``assignments`` its group objects take the file's flags, datapoint
        subtypes and links (missing group addresses are created; a link to a group address
        whose type has another size is left out). Refused before anything changes when the
        file's panel is not set up; a failure on the way stores nothing of it. Returns how
        many links were made, group addresses created and links left out."""
        from xknxeditor.vendor.smarttouch import plan_import, read_stpl

        device, _dyn, _touch = self._smarttouch(node_id)
        assert device.app is not None
        try:
            imported = read_stpl(data)
        except ValueError as exc:
            raise ValueError(S.SMARTTOUCH_INVALID_PROJECT_FILE) from exc
        try:
            plan = plan_import(imported, device.app.program)
        except ValueError as exc:
            raise ValueError(S.SMARTTOUCH_INCOMPATIBLE_PROJECT) from exc
        if not plan.set_up:
            raise ValueError(S.SMARTTOUCH_PROJECT_NOT_SET_UP)
        label = S.SMARTTOUCH_IMPORT_PROJECT_STEP
        result = {"linked": 0, "created_group_addresses": 0, "not_linked": 0}

        def run(live: "Live") -> None:
            live.set(live.touch().clear_all(keep_mounting=False), calculate=False)
            live.set(list(plan.parameters.items()))
            # Module values only take in the instances the application values switched on.
            instances = {i for i, _ in live.device.get_module_instances()}
            live.set(
                [
                    (ref_id, value)
                    for instance, values in plan.modules.items()
                    if instance in instances
                    for ref_id, value in values.items()
                ]
            )

        with self.one_undo_step(f"{device_label(device)}: {label}", atomic=True):
            self._smarttouch_unlink(device)
            self._smarttouch_live(node_id, label, run, sync_navigation=False)
            if assignments:
                result = self._smarttouch_assign(node_id, plan.group_objects)
            navigation = replace(imported, favourites=plan.favourites)
            self._store_smarttouch_navigation(node_id, navigation)
        return result

    def _smarttouch_assign(
        self, node_id: int, group_objects: "Sequence[GroupObjectRefValue]"
    ) -> dict[str, int]:
        from editor_gui.plugins.project.smarttouch import link_fits

        counts = {"linked": 0, "created_group_addresses": 0, "not_linked": 0}
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None:
            return counts
        for entry in group_objects:
            co = device.find_com_object(entry.ref_id or "")
            if co is None or co.db_id is None:
                continue
            if entry.flags is not None:
                for name, bit in _STPL_FLAGS.items():
                    self.set_flag(device, co.id, name, bool(entry.flags & bit))
            if entry.sub_type_number is not None and co.dpt.major:
                self.set_com_object_datapoint_type(
                    device, co.id, f"DPST-{co.dpt.major}-{entry.sub_type_number}"
                )
            for connector in entry.connectors:
                ga_id = self._svc.find_group_address(self._pid, connector.address)
                if ga_id is None:
                    ga_id = self.create_group_address_value(
                        connector.address, connector.name or ""
                    )
                    counts["created_group_addresses"] += 1
                ga = self.get_group_address(ga_id) if ga_id is not None else None
                if (
                    ga_id is None
                    or ga is None
                    or not link_fits(co.object_size, ga.datapoint_type)
                    or self.link_com_object_to_ga(co.db_id, ga_id, connector.send)
                    is None
                ):
                    counts["not_linked"] += 1
                else:
                    counts["linked"] += 1
        return counts

    def smarttouch_pid(self, node_id: int) -> tuple[str, bytes]:
        """The image file (``.pid``) of the panel for its SD card, with the name the
        configuration tool proposes for it (e.g. ``010110.pid`` for 1.1.10): the memory a
        download writes and the properties its load procedure sets. No change."""
        from xknx.exceptions import CouldNotParseAddress
        from xknx.telegram import IndividualAddress

        from editor_gui.programming import download_image
        from xknxeditor.vendor.smarttouch import (
            image_resources,
            load_properties,
            pid_file,
            pid_file_name,
        )

        device, _dyn, _touch = self._smarttouch(node_id)
        assert device.app is not None
        try:
            address = IndividualAddress(device.individual_address).raw
        except CouldNotParseAddress as exc:
            raise ValueError(S.SMARTTOUCH_NO_ADDRESS) from exc
        image = download_image(device, self.group_communication_for(device))
        data = pid_file(
            image_resources(image), load_properties(device.app.program), address
        )
        return pid_file_name(address), data

    def smarttouch_clear_all(self, node_id: int) -> None:
        """Set the panel back to its start, as one undo step: every group address link of the
        device is removed, every parameter set back to its default, the main homepage made
        again and the navigation data made anew; the favourite controls are kept."""
        from editor_gui.plugins.project.smarttouch import has_main_homepage

        device, _dyn, _touch = self._smarttouch(node_id)
        favourites = self._smarttouch_favourites(device)
        label = S.SMARTTOUCH_CLEAR_ALL_STEP

        def run(live: "Live") -> None:
            live.set(live.touch().clear_all(), calculate=False)
            touch = live.touch()
            if not has_main_homepage(touch):
                live.edit(touch.add_main_homepage())

        with self.one_undo_step(f"{device_label(device)}: {label}", atomic=True):
            self._smarttouch_unlink(device)
            self._smarttouch_live(node_id, label, run, sync_navigation=False)
            self._store_smarttouch_navigation(
                node_id, _navigation_with(None, favourites)
            )

    def smarttouch_repair(self, node_id: int) -> bool:
        """Repair the panel as one undo step: the parameters the configuration keeps itself
        get the values the panel reads (``SmartTouch.repair``) and the navigation data is made
        anew from the parameters, keeping its favourite controls and what is expanded;
        whether anything changed."""
        from editor_gui.plugins.project.smarttouch import has_main_homepage

        device, _dyn, touch = self._smarttouch(node_id)
        if not has_main_homepage(touch):
            raise ValueError(S.SMARTTOUCH_NOT_SET_UP)
        label = S.SMARTTOUCH_REPAIR_STEP

        def run(live: "Live") -> int:
            count = 0
            # Rooms and floors switched on first, then their ids.
            for _ in range(2):
                edits = live.touch().repair()
                live.edit(edits)
                count += len(edits)
            return count

        with self.one_undo_step(f"{device_label(device)}: {label}", atomic=True):
            edited = self._smarttouch_live(node_id, label, run)
            stored = self._store_smarttouch_navigation(node_id, lambda data: data)
        return bool(edited) or stored

    # -- SmartTouch: copy, cut and paste, favourite controls, building structure ------------

    def smarttouch_paste(
        self,
        node_id: int,
        item_id: int,
        target_id: int,
        position: int | None = None,
        *,
        cut: bool = False,
    ) -> int:
        """Paste the item ``item_id`` into ``target_id`` as one undo step (see
        ``smarttouch.paste`` and ``smarttouch.cut``): a copy with its parameters, or (``cut``)
        the item itself moved there. The main homepage is neither copied nor cut. Returns the
        id of the pasted item."""
        from editor_gui.plugins.project import smarttouch

        _device, _dyn, touch = self._smarttouch(node_id)
        main = touch.main_homepage()
        if main is not None and item_id == main.id:
            raise ValueError("The main homepage cannot be copied or cut")
        name = touch.item(item_id).name
        if cut:
            return self._smarttouch_live(
                node_id,
                S.SMARTTOUCH_MOVE.format(name=name),
                lambda live: smarttouch.cut(live, item_id, target_id, position),
            )
        return self._smarttouch_live(
            node_id,
            S.SMARTTOUCH_PASTE_STEP.format(name=name),
            lambda live: smarttouch.paste(live, item_id, target_id, position),
        )

    def _smarttouch_favourite(self, device: Device, index: int) -> "Favourite":
        found = next(
            (f for f in self._smarttouch_favourites(device) if f.index == index), None
        )
        if found is None:
            raise ValueError(f"There is no favourite control {index}")
        return found

    def _set_smarttouch_favourites(
        self, node_id: int, favourites: "Sequence[Favourite]", label: str
    ) -> None:
        self._store_smarttouch_navigation(
            node_id, lambda stored: _navigation_with(stored, favourites), label
        )

    def smarttouch_favourite_name(self, node_id: int, control_id: int) -> str:
        """The name a favourite control kept of the control ``control_id`` gets by default:
        "<control> Template <n>", n the index it gets. No change."""
        from editor_gui.plugins.project.smarttouch import fitted
        from xknxeditor.vendor.smarttouch.favourites import free_index

        device, _dyn, touch = self._smarttouch(node_id)
        return fitted(
            S.SMARTTOUCH_FAVOURITE_NAME.format(
                name=touch.item(control_id).name,
                number=free_index(self._smarttouch_favourites(device)),
            )
        )

    def smarttouch_add_favourite(
        self, node_id: int, control_id: int, name: str | None = None
    ) -> int:
        """Keep the control ``control_id`` as a favourite control, its type, size and
        parameters, as one undo step; ``name`` defaults to "<control> Template <n>" (see
        :meth:`smarttouch_favourite_name`). Returns its index."""
        from xknxeditor.vendor.smarttouch.favourites import favourite, free_index

        device, dyn, touch = self._smarttouch(node_id)
        items = list(self._smarttouch_favourites(device))
        index = free_index(items)
        if name is None:
            name = self.smarttouch_favourite_name(node_id, control_id)
        _check_smarttouch_name(name)
        items.insert(
            index - 1, favourite(touch, dyn.get_parameter_ref, control_id, name, index)
        )
        self._set_smarttouch_favourites(
            node_id, items, S.SMARTTOUCH_ADD_FAVOURITE_STEP.format(name=name)
        )
        return index

    def smarttouch_rename_favourite(self, node_id: int, index: int, name: str) -> None:
        device, _dyn, _touch = self._smarttouch(node_id)
        old = self._smarttouch_favourite(device, index)
        _check_smarttouch_name(name)
        self._set_smarttouch_favourites(
            node_id,
            [
                replace(f, name=name) if f.index == index else f
                for f in self._smarttouch_favourites(device)
            ],
            S.SMARTTOUCH_RENAME.format(old=old.name, new=name),
        )

    def smarttouch_delete_favourite(self, node_id: int, index: int) -> None:
        device, _dyn, _touch = self._smarttouch(node_id)
        old = self._smarttouch_favourite(device, index)
        self._set_smarttouch_favourites(
            node_id,
            [f for f in self._smarttouch_favourites(device) if f.index != index],
            S.SMARTTOUCH_DELETE.format(name=old.name),
        )

    def smarttouch_place_favourite(
        self, node_id: int, index: int, page_id: int, position: int
    ) -> int:
        """Add a control from the favourite control ``index`` at ``position`` of the page
        ``page_id``, with the favourite's parameters and name, as one undo step; its id."""
        from xknxeditor.vendor.smarttouch import favourites

        device, _dyn, _touch = self._smarttouch(node_id)
        item = self._smarttouch_favourite(device, index)

        def run(live: "Live") -> int:
            touch = live.touch()
            new = live.add(
                touch.add_control(
                    page_id,
                    item.function_code,
                    position,
                    size=favourites.size(touch, item),
                )
            )
            live.set(favourites.values(live.touch(), live.value, item, new))
            return new

        return self._smarttouch_live(
            node_id, S.SMARTTOUCH_PLACE_FAVOURITE_STEP.format(name=item.name), run
        )

    @revision_cached
    def smarttouch_building_structure(self) -> list[dict[str, Any]]:
        """The floors and rooms of the project's buildings a SmartTouch panel takes (see
        ``smarttouch.building_structure``): ``[{floor: {id, name} | None, rooms: [{id,
        name}]}]``, ``floor`` None for the rooms right in a building."""
        from editor_gui.plugins.project.smarttouch import building_structure

        return [
            {
                "floor": None
                if floor is None
                else {"id": floor.id, "name": floor.name},
                "rooms": [{"id": r.id, "name": r.name} for r in rooms],
            }
            for floor, rooms in building_structure(self.get_space_tree())
        ]

    def smarttouch_import_building(
        self, node_id: int, space_ids: Collection[int] | None = None
    ) -> dict[str, list[Any]]:
        """Add the floors and rooms of the project's buildings to the panel as one undo step
        (see ``smarttouch.import_building``; ``space_ids`` the chosen ones, default all):
        ``{floors, rooms}`` the ids added, ``skipped`` the names a limit left out."""
        from editor_gui.plugins.project.smarttouch import (
            building_structure,
            import_building,
        )

        structure = building_structure(self.get_space_tree())
        return self._smarttouch_live(
            node_id,
            S.SMARTTOUCH_IMPORT_BUILDING_STEP,
            lambda live: import_building(live, structure, space_ids),
        )

    def _smarttouch_blob(self, device: Device, existing: bytes | None) -> bytes | None:
        """The SmartTouch navigation data for the device's parameters as they are now (None:
        it needs none), with what only the ``existing`` data holds."""
        from editor_gui.plugins.project.smarttouch import navigation_blob, touch_of

        found = touch_of(device)
        if found is None or device.app is None:
            return None
        dyn, touch = found
        return navigation_blob(
            touch,
            dyn.get_parameter_ref,
            device.app.id,
            existing,
            lambda message, error: self._log.warning(
                message, device=device.node_id, error=error
            ),
        )

    def _synced_binary_data(
        self,
        device: Device,
        values: Mapping[str, str],
        binary_data: dict[str, bytes] | None = None,
        *,
        backup: bool = True,
        sync_navigation: bool = True,
    ) -> dict[str, bytes] | None:
        """``binary_data`` with the entries that follow the parameters of ``device`` after a
        change of ``values``, where they differ from the stored ones: the backup of an IPAS e64
        Pro gateway and the backups of an Eelectron DALI gateway (unless ``backup`` is false)
        and the navigation data of a SmartTouch panel (unless ``sync_navigation`` is false)."""
        from editor_gui.plugin_blob_readers.dali_backup import e64pro, gc16
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME

        if backup and (not binary_data or e64pro.BACKUP_NAME not in binary_data):
            synced = e64pro.sync_parameters(device, dict(values))
            if synced is not None:
                binary_data = {**(binary_data or {}), e64pro.BACKUP_NAME: synced}
        if backup and any(
            gc16.channel_of(entry.name or "") is not None
            for entry in device.binary_data
        ):
            synced_channels = gc16.sync_parameters(
                device, values, supplied=binary_data or ()
            )
            if synced_channels:
                # A backup stored in this step already holds what its parameters were set from.
                binary_data = {**synced_channels, **(binary_data or {})}
        if sync_navigation and values and self.is_smarttouch(device):
            existing = self.device_binary_data(device, BLOB_NAME)
            navigation = self._smarttouch_blob(device, existing)
            if navigation is not None and navigation != existing:
                binary_data = {**(binary_data or {}), BLOB_NAME: navigation}
        return binary_data

    def sync_binary_data(self, node_id: int, values: Mapping[str, str]) -> None:
        """Store the binary data that follows a device's parameters after ``values`` were
        stored without it (a device added with its parameters, such as one read back from the
        bus), as a parameter change does (see ``_synced_binary_data``, the backup of an IPAS
        e64 Pro left out): a SmartTouch panel gets its navigation data."""
        if self._edit_blocked(node_id):
            return
        device = self.find_device_by_node_id(node_id)
        if self._pid is None or device is None:
            return
        binary_data = self._synced_binary_data(device, values, backup=False)
        if binary_data:
            self._svc.set_parameters(self._pid, node_id, [], binary_data=binary_data)
            self._refresh_device(node_id)
            self._bump(structural=False)

    def _mdt_visucontrol_device(self, node_id: int) -> Device:
        device = self.find_device_by_node_id(node_id)
        profile = self.mdt_dca_profile(device) if device else None
        if self._pid is None or profile is None or profile.kind != "visucontrol":
            raise ValueError("Device has no MDT VisuControl configuration")
        assert device is not None
        return device

    def export_mdt_visucontrol(self, node_id: int) -> bytes:
        import base64

        from xknxeditor.vendor.mdt.visucontrol import create_configuration

        device = self._mdt_visucontrol_device(node_id)
        assert device.app is not None
        blobs = tuple(
            base64.b64decode(
                device.get_param_value(f"{device.app.id}_P-{n}_R-{n}") or "",
                validate=True,
            )
            for n in (2, 3, 4)
        )
        return create_configuration(
            (blobs[0], blobs[1], blobs[2]),
            self.device_binary_data(device, "FunctionTexts") or b"",
            {
                "name": device.name,
                "address": device.individual_address,
                "project": "",
                "location": "",
                "rooms": [],
            },
        ).write()

    def import_mdt_visucontrol(self, node_id: int, data: bytes) -> list[dict[str, Any]]:
        if self._edit_blocked(node_id):
            return []
        import base64
        import re

        from xknx.dpt.dpt import DPTBase
        from xknx.dpt.payload import DPTBinary
        from xknx.telegram import GroupAddress

        from editor_gui.languages import product_language
        from xknxeditor.download import build_image
        from xknxeditor.vendor.mdt.visucontrol import Configuration

        config = Configuration.read(data)
        device = self._mdt_visucontrol_device(node_id)
        assert device.app is not None and self._pid is not None
        app_id = device.app.id
        objects = config.objects((product_language() or "en").split("-")[0])
        sizes = self._mdt_datapoint_sizes()
        rows = {co.id: co for co in self._svc.devices(self._pid) if co.id == node_id}
        row = rows[node_id]
        parameters = {p.ref_id: p.value for p in row.parameters}
        assert device.dynamic_ui is not None
        for ref in device.dynamic_ui.parameter_ref_ids():
            match = re.search(r"_P-(\d+)_R-\d+$", ref)
            if match and int(match[1]) >= 16:
                parameters[ref] = "0"
        parameters[f"{app_id}_P-1_R-1"] = str(config.version)
        for number, blob in enumerate(config.parts[1:4], 2):
            if blob:
                parameters[f"{app_id}_P-{number}_R-{number}"] = base64.b64encode(
                    blob
                ).decode("ascii")
        for obj in objects:
            size = sizes.get(obj.dpt)
            if size is None:
                transcoder = DPTBase.parse_transcoder(f"DPT-{obj.dpt}")
                if transcoder is None:
                    raise ValueError(f"Unsupported data point type: {obj.dpt}")
                size = transcoder.payload_length * (
                    1 if transcoder.payload_type is DPTBinary else 8
                )
            for p, value in (
                (2 * obj.number + 14, size),
                (2 * obj.number + 15, obj.dpt),
            ):
                ref = f"{app_id}_P-{p}_R-{p}"
                if not device.dynamic_ui.has_parameter(ref):
                    raise ValueError(
                        f"Communication object {obj.number} is outside the product capacity"
                    )
                parameters[ref] = str(value)
        probe = self._initial_device(device.name, device.app, list(parameters.items()))
        probe.individual_address = device.individual_address
        assert probe.dynamic_ui is not None
        image = build_image(device.app, ui=probe.dynamic_ui)
        static = device.app.program.static
        assert static is not None and static.code is not None
        memory = {
            segment.id: block.memory.data
            for segment in static.code.relative_segment
            for block in image.application_segments
            if block.object_index == segment.load_state_machine
            and block.memory.address == segment.offset
        }
        decoded = probe.dynamic_ui.decode_memory_parameters(memory)
        for n, blob in enumerate(config.parts[1:4], 2):
            if blob and decoded.get(f"{app_id}_P-{n}") != base64.b64encode(blob).decode(
                "ascii"
            ):
                raise ValueError(
                    f"Configuration part {n - 1} does not fit the product image"
                )
        targets: list[dict[str, Any]] = []
        old = {co.number: co for co in device.get_visible_com_objects()}
        new = {co.number: co for co in probe.get_visible_com_objects()}
        kept: set[int] = set()
        flags = {
            "C": "communication",
            "T": "transmit",
            "U": "update",
            "R": "read",
            "W": "write",
            "I": "read_on_init",
        }
        for obj in objects:
            co = new.get(obj.number)
            if co is None:
                raise ValueError(
                    f"The product cannot activate communication object {obj.number}"
                )
            previous = old.get(obj.number)
            compatible = (
                previous is not None
                and previous.object_size == co.object_size
                and previous.dpt.major in (0, obj.dpt)
                and (
                    obj.subtype is None
                    or not previous.dpt.has_subtype
                    or previous.dpt.minor == obj.subtype
                )
            )
            source_id = previous.db_id if compatible and previous is not None else None
            if source_id is not None:
                kept.add(source_id)
            token = (
                f"DPST-{obj.dpt}-{obj.subtype}"
                if obj.subtype is not None
                else f"DPT-{obj.dpt}"
            )
            fields: dict[str, Any] = {
                "ref_id": co.id,
                "instance_ref_id": "",
                "channel_id": None,
                "text_override": obj.name,
                "function_text_override": obj.function_text,
                "datapoint_type_override": token,
            }
            for flag, name in flags.items():
                fields[name + "_flag"] = fields[name + "_flag_override"] = (
                    flag in obj.flags
                )
            targets.append({"source_id": source_id, "fields": fields})
        lost = [
            {
                "com_object_ref_id": co.ref_id,
                "group_address_id": link.group_address_id,
                "address": str(GroupAddress(link.group_address.address)),
            }
            for co in row.com_objects
            if co.id not in kept
            for link in co.links
        ]
        step = functools.partial(
            self._svc.configure_native_device,
            self._pid,
            node_id,
            "FunctionTexts",
            config.function_texts,
            parameters,
            targets,
            label=f"{device_label(device)}: VisuControl",
        )
        if self._step_blocked(step):
            return []
        step()
        self._refresh_device(node_id)
        self._bump(structural=False)
        current = self.find_device_by_node_id(node_id)
        if current is not None:
            current.last_lost_links = lost
        return lost

    @revision_cached
    def _mdt_datapoint_sizes(self) -> dict[int, int]:
        from xknxeditor.prod import parse_master_xml
        from xknxeditor.proj import master_cache_path

        if self._pid is None:
            return {}
        data = self._svc.project(self._pid).knx_master_xml
        if data is None:
            path = master_cache_path(config_dir(), "23")
            if path.is_file():
                data = path.read_bytes()
        if data is None:
            return {}
        master = parse_master_xml(data).raw
        if master is None or master.datapoint_types is None:
            return {}
        return {
            dpt.number: dpt.size_in_bit for dpt in master.datapoint_types.datapoint_type
        }

    def device_binary_data(self, device: Device, name: str) -> bytes | None:
        """The raw bytes of the device's ``BinaryData`` entry named ``name``, or ``None``."""
        for row in device.binary_data:
            if getattr(row, "name", None) == name:
                return bytes(getattr(row, "data", b"") or b"")
        return None

    def _plugin_read[T](self, name: str, device: Device, read: Callable[[], T]) -> T:
        from editor_gui.languages import plugin_language, product_language
        from editor_gui.strings import get_locale

        stamp = (
            self.generation,
            self.revision,
            self._catalog.generation,
            product_language(),
            plugin_language(),
            get_locale(),
        )
        if stamp != self._plugin_read_stamp:
            self._plugin_reads.clear()
            self._plugin_read_stamp = stamp
        key = (name, device.node_id)
        cached = self._plugin_reads.get(key)
        if cached is not None and cached[0] is device:
            result = cached[1]
        else:
            try:
                result = read()
            except ValueError as exc:
                result = ValueError(str(exc))
            self._plugin_reads[key] = (device, result)
        if isinstance(result, ValueError):
            raise ValueError(str(result))
        return cast("T", result)

    def plugin_mapping(self, device: Device) -> "PluginMapping | None":
        """The display mapping, cached until project or product data changes."""
        from editor_gui.plugin_params import mapping_for_device

        return self._plugin_read("mapping", device, lambda: mapping_for_device(device))

    def plugin_sections(
        self, device: Device, mapping: "PluginMapping"
    ) -> "list[PluginSectionView]":
        """Current parameter rows shared by the GUI and MCP, with the provider's status
        section (computed with the device's group links) last."""
        from editor_gui.plugin_params import collect_from_device
        from editor_gui.plugin_providers import StatusSectionProvider, providers

        def read() -> "list[PluginSectionView]":
            sections = collect_from_device(device, mapping)
            provider = next((p for p in providers() if p.id == mapping.provider), None)
            if isinstance(provider, StatusSectionProvider):
                status = provider.status_section(device, self.group_links_for(device))
                if status is not None:
                    sections.append(status)
            return sections

        return self._plugin_read("sections", device, read)

    def plugin_capabilities(self, device: Device) -> "PluginCapabilities | None":
        """Cached display eligibility; execution still validates the current image."""
        from editor_gui.plugin_providers import provider_for

        def read() -> "PluginCapabilities | None":
            provider = provider_for(device)
            return provider.capabilities(device) if provider is not None else None

        return self._plugin_read("capabilities", device, read)

    def setup_plugin(self, device: Device) -> list[dict[str, Any]]:
        """Explicitly initialize the mapped native provider in one undo step."""
        from editor_gui.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            return self._configure_plugin(current, provider, provider.setup(current))

    def edit_plugin_parameter(
        self, device: Device, ref_id: str, value: str
    ) -> list[dict[str, Any]]:
        """Edit one native parameter through its mapped provider."""
        from editor_gui.plugin_providers import LinkedEditProvider, require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if isinstance(provider, LinkedEditProvider):
                config = provider.edit_linked(
                    current, ref_id, value, self.group_links_for(current)
                )
            else:
                config = provider.edit(current, ref_id, value)
            if provider.read(current).data == config.data:
                return []
            parameter = next(
                (
                    p
                    for section in provider.sections(current)
                    for p in section.parameters
                    if p.ref_id == ref_id
                ),
                None,
            )
            label = S.HISTORY_EV_SET_PARAMETER.format(
                ref=parameter.label if parameter is not None else ref_id,
                value=f'"{dict(parameter.choices).get(value, value) if parameter else value}"',
            )
            return self._configure_plugin(current, provider, config, label=label)

    def export_insta_dgwd(self, device: Device) -> bytes:
        """Export the current typed DALI parameters without changing the project."""
        from editor_gui import insta_dgwd

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if (
                current is None
                or current.app is None
                or device.app is None
                or current.app.id != device.app.id
            ):
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            return insta_dgwd.export_configuration(current)

    def import_insta_dgwd(self, device: Device, revision: str, data: bytes) -> str:
        """Validate all DALI exchange values before persisting them as one undo step."""
        if reason := self.programming_conflict(device.node_id):
            raise ValueError(reason)
        from editor_gui import insta_dgwd

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id)
            if (
                current is None
                or current.app is None
                or device.app is None
                or current.app.id != device.app.id
                or insta_dgwd.revision(current) != revision
            ):
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            edits = insta_dgwd.import_configuration(current, data)
            if edits:
                old_active = self.parameter_driven_com_objects(current)
                changes: ChangeSet = {
                    ref: (current.get_param_value(ref), value) for ref, value in edits
                }
                try:
                    current.apply_param_values(
                        {ref: value for ref, value in edits if "_MI-" not in ref}
                    )
                    current.get_module_instances()
                    current.apply_param_values(dict(edits))
                    self.commit_param_changes(
                        current, changes, old_active, label=S.E64_IMPORT_XML
                    )
                except Exception:
                    self._refresh_device(current.node_id)
                    raise
            current = self.find_device_by_node_id(device.node_id)
            if current is None:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            return insta_dgwd.revision(current)

    def import_plugin_config(self, device: Device, data: bytes) -> list[dict[str, Any]]:
        """Validate and persist a provider's configuration in one undo step."""
        from editor_gui.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            return self._configure_plugin(
                current, provider, provider.decode(current, data)
            )

    def export_plugin_config(self, device: Device) -> bytes:
        """Return the mapped provider's current validated configuration."""
        from editor_gui.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            return require_provider(current).export(current)

    def import_plugin_project(
        self, device: Device, data: bytes, *, group_addresses: str = "link"
    ) -> list[dict[str, Any]]:
        """Import a provider's project file with complete link replacement in one undo step.
        ``group_addresses``: "link" links the objects as the file does and raises
        ``MissingGroupAddresses`` when the project lacks some of its group addresses, "create"
        creates those first, "none" imports the objects without links (only where the
        provider's capabilities have ``import_without_links``)."""
        from editor_gui.plugin_providers import ProjectFileProvider, require_provider

        if group_addresses not in ("link", "create", "none"):
            raise ValueError(f"Unknown group address handling {group_addresses!r}")
        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not isinstance(provider, ProjectFileProvider):
                raise ValueError("This provider does not support project files")
            if (
                group_addresses == "none"
                and not provider.capabilities(current).import_without_links
            ):
                raise ValueError(
                    "This provider imports a project file only with its links"
                )
            config = provider.import_project(current, data)
            invalid = sorted(
                {
                    address
                    for o in config.objects
                    for address, _ in o.links
                    if not 0 < address <= 0xFFFF
                }
            )
            if invalid:
                raise ValueError(f"The file links invalid group addresses {invalid}")
            if group_addresses == "none":
                config = replace(
                    config,
                    objects=tuple(replace(o, links=()) for o in config.objects),
                    replace_links=True,
                )
            if group_addresses != "create":
                return self._configure_plugin(current, provider, config)
            with self.one_undo_step(atomic=True):
                for address in sorted(
                    {address for o in config.objects for address, _ in o.links}
                ):
                    self.create_group_address_value(address)
                return self._configure_plugin(current, provider, config)

    def export_plugin_project(
        self, device: Device, *, require_readable: bool = False
    ) -> bytes:
        """Export the provider's project file without changing the project."""
        from editor_gui.plugin_providers import ProjectFileProvider, require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not isinstance(provider, ProjectFileProvider):
                raise ValueError("This provider does not support project files")
            return provider.export_project(
                current,
                require_readable=require_readable,
                links=self.group_links_for(current),
            )

    def edit_plugin_actions(
        self, device: Device, edits: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Apply native actions atomically, including changed objects and links."""
        from editor_gui.plugin_providers import (
            LinkedEditProvider,
            NativeActionProvider,
            require_provider,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not provider.capabilities(current).action_editor:
                raise ValueError("This provider does not support native action editing")
            if isinstance(provider, LinkedEditProvider):
                config = provider.edit_linked_actions(
                    current, edits, self.group_links_for(current)
                )
            else:
                config = cast(NativeActionProvider, provider).edit_actions(
                    current, edits
                )
            if not config.forced and config.data == provider.read(current).data:
                return []
            return self._configure_plugin(current, provider, config)

    def edit_rcp(
        self, device: Device, edits: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Validate the panel family and apply one list of native edits."""
        self.rcp_panel(device)
        return self.edit_plugin_actions(device, edits)

    def rcp_panel(self, device: Device) -> "Panel":
        """The configuration of a Busch-Jaeger/ABB SMARTtouch (RCP), read-only from its
        stored SystemBDownload data. Raises ValueError for another
        device or unreadable data."""
        from editor_gui.plugin_providers import busch_jaeger_rcp as rcp
        from editor_gui.plugin_providers import provider_for

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            if provider_for(current) is not rcp.PROVIDER:
                raise ValueError(S.RCP_NOT_A_PANEL)
            return rcp.panel(current)

    def export_plugin_image(self, device: Device) -> bytes:
        """Compile a provider's image from current project state without changing it."""
        from editor_gui.plugin_providers import CompiledImageProvider, require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            if not isinstance(provider, CompiledImageProvider):
                raise ValueError("This provider does not support compiled image export")
            return provider.export_image(current, self.group_communication_for(current))

    def refresh_plugin_product_data(self) -> None:
        """Refresh views after imported provider data changes setup or compilation eligibility."""
        with self._io_lock:
            self._plugin_reads.clear()

    def rcp_link_check(self, device: Device) -> list[dict[str, Any]]:
        """Per object size, the group addresses of the SMARTtouch's objects against those its
        group objects of that size are linked to (see ``busch_jaeger_rcp.compare_links``)."""
        from editor_gui.plugin_providers import busch_jaeger_rcp as rcp

        value = self.rcp_panel(device)
        current = self.find_device_by_node_id(device.node_id) or device
        linked: dict[str, set[int]] = {}
        for co in current.com_objects:
            if co.db_id is None or not co.object_size:
                continue
            addresses = linked.setdefault(co.object_size, set())
            for link in self.get_links_for_com_object(co.db_id):
                ga = self.get_group_address(link.group_address_id)
                if ga is not None:
                    addresses.add(ga.raw)
        return rcp.compare_links(value, linked)

    def import_stored_plugin_config(self, device: Device) -> list[dict[str, Any]]:
        """Explicitly convert the provider's supported stored blob as one undo step."""
        from editor_gui.plugin_providers import require_provider

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = require_provider(current)
            name = provider.capabilities(current).importable_blob
            if name is None:
                provider.read(current)
                raise ValueError(
                    "No verified conversion for this stored plugin configuration"
                )
            data = self.device_binary_data(current, name)
            if data is None:
                raise ValueError("Stored plugin configuration is missing")
            return self._configure_plugin(
                current, provider, provider.decode(current, data)
            )

    def _configure_plugin(
        self,
        device: Device,
        provider: "PluginProvider",
        config: "NativeConfiguration",
        *,
        label: str | None = None,
        object_changes: Mapping[str, Mapping[str, Any]] | None = None,
        label_as: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        from xknx.telegram import GroupAddress

        from editor_gui.plugin_providers import compatible_dpt

        if self._pid is None:
            raise ValueError("No project open")
        if self._edit_blocked(device.node_id):
            return []
        current = self.find_device_by_node_id(device.node_id) or device
        previous = self.device_binary_data(current, provider.blob_name)
        try:
            old_state = provider.read(current)
            old_roles = {
                r.key: r
                for r in (
                    old_state.objects
                    if old_state.source_objects is None
                    else old_state.source_objects
                )
            }
        except ValueError:
            old_roles = {}
        row = next(r for r in self._svc.devices(self._pid) if r.id == current.node_id)
        rows = {
            _qualified_com_object_ref(co, current.app.id if current.app else ""): co
            for co in row.com_objects
        }
        targets: list[dict[str, Any]] = []
        effective_objects: list[NativeObject] = []
        preserved: set[int] = set()
        address_ids = self._link_address_ids(config.objects)
        for role in config.objects:
            old = old_roles.get(role.key)
            source = rows.get(old.reference) if old is not None else None
            compatible = (
                old is not None
                and old.size == role.size
                and old.dpt == role.dpt
                and source is not None
                and compatible_dpt(role.dpt, source.datapoint_type_override)
            )
            fields_: dict[str, Any] = {
                "ref_id": role.reference,
                "instance_ref_id": "",
                "channel_id": None,
            }
            if compatible:
                assert source is not None
                preserved.add(source.id)
                if previous is None or config.preserve_project_flags:
                    assert old is not None
                    fields_["priority"] = source.priority or old.priority
                    for name, value in role.flags.items():
                        effective = getattr(source, name + "_flag")
                        fields_[name + "_flag"] = fields_[name + "_flag_override"] = (
                            old.flags.get(name, value)
                            if effective is None
                            else effective
                        )
            else:
                fields_["priority"] = role.priority
                fields_["datapoint_type_override"] = normalize_datapoint_type(role.dpt)
                for name, value in role.flags.items():
                    fields_[name + "_flag"] = value
                    fields_[name + "_flag_override"] = value
            if config.replace_links:
                fields_["priority"] = role.priority
                for name, value in role.flags.items():
                    fields_[name + "_flag"] = fields_[name + "_flag_override"] = value
            if role.text:
                fields_["text_override"] = role.text
            fields_.update((object_changes or {}).get(role.reference, {}))
            effective_objects.append(
                replace(
                    role,
                    priority=role.default_priority
                    if "priority" in fields_ and fields_["priority"] is None
                    else fields_.get("priority")
                    or (
                        source.priority
                        if compatible and source and "priority" not in fields_
                        else None
                    )
                    or role.priority,
                    flags={
                        name: fields_.get(
                            name + "_flag",
                            getattr(source, name + "_flag")
                            if compatible
                            and source
                            and previous is not None
                            and getattr(source, name + "_flag") is not None
                            else value,
                        )
                        for name, value in role.flags.items()
                    },
                )
            )
            target: dict[str, Any] = {
                "source_id": source.id if compatible and source else None,
                "fields": fields_,
            }
            if role.links or config.replace_links:
                target["links"] = [
                    {"group_address_id": address_ids[address], "is_sending": sending}
                    for address, sending in role.links
                ]
                target["replace_links"] = config.replace_links
            targets.append(target)
        replacement_addresses = {
            target["source_id"]: {
                link["group_address_id"] for link in target.get("links", ())
            }
            for target in targets
        }
        lost = [
            {
                "com_object_ref_id": co.ref_id,
                "group_address_id": link.group_address_id,
                "address": str(GroupAddress(link.group_address.address)),
            }
            for co in row.com_objects
            for link in co.links
            if co.id not in preserved
            or (
                config.replace_links
                and link.group_address_id not in replacement_addresses.get(co.id, set())
            )
        ]
        persisted = provider.serialize(current, config, tuple(effective_objects))
        linked = {
            (co.id, link.group_address_id)
            for co in row.com_objects
            for link in co.links
        }
        if (
            previous == persisted.data
            and not object_changes
            and not config.replace_links
            and all(
                (target["source_id"], link["group_address_id"]) in linked
                for target in targets
                for link in target.get("links", ())
            )
            and all(
                self.device_binary_data(current, name) == payload
                for name, payload in persisted.binary_data.items()
            )
        ):
            return []
        step = functools.partial(
            self._svc.configure_native_device,
            self._pid,
            current.node_id,
            provider.blob_name,
            persisted.data,
            persisted.parameters,
            targets,
            binary_data=persisted.binary_data,
            label=f"{device_label(current)}: "
            + (label or S.HISTORY_EV_STORE_PLUGIN_DATA.format(name=provider.id)),
            label_as=label_as,
        )
        if self._step_blocked(step):
            return []
        step()
        self._refresh_device(current.node_id)
        self._bump(structural=False)
        updated = self.find_device_by_node_id(current.node_id)
        if updated is not None:
            updated.last_lost_links = lost
        device.last_lost_links = lost
        return lost

    def _link_address_ids(self, objects: Sequence["NativeObject"]) -> dict[int, int]:
        """The project's group address id for each group address the objects' configuration
        links them to; raises ValueError naming those the project lacks."""
        from xknx.telegram import GroupAddress

        wanted = {address for role in objects for address, _sending in role.links}
        if not wanted or self._pid is None:
            return {}
        found: dict[int, int] = {}
        for ga in self._svc.group_addresses(self._pid):
            if ga.address in wanted:
                found.setdefault(ga.address, ga.id)
        missing = sorted(wanted - found.keys())
        if missing:
            raise MissingGroupAddresses(
                S.PLUGIN_MISSING_GROUP_ADDRESSES.format(
                    addresses=", ".join(
                        str(GroupAddress(address)) for address in missing
                    )
                ),
                missing,
            )
        return found

    def prepared_download(self, device: Device) -> "PreparedDownload | None":
        """Build the mapped provider's complete image for preview and preflight."""
        from editor_gui.plugin_providers import prepared_for

        current = self.find_device_by_node_id(device.node_id) or device
        return prepared_for(current, self.group_communication_for(current))

    def preview_plugin(
        self, device: Device, master: "MasterData | None" = None
    ) -> dict[str, Any]:
        """Return the same complete plan used for read-only preflight."""
        from editor_gui.plugin_providers import preview

        current = self.find_device_by_node_id(device.node_id) or device
        prepared = self.prepared_download(current)
        if prepared is None:
            raise ValueError("Device has no native image provider")
        return preview(current, prepared, master)

    def triton_device_type(self, device: Device) -> "TritonDeviceType | None":
        """Guess the triton LCD display type from the device's app id, else its naming."""
        from xknxeditor.vendor.triton import (
            device_type_from_app_id,
            device_type_from_text,
        )

        app = getattr(device, "app", None)
        from_app = device_type_from_app_id(str(getattr(app, "id", "") or ""))
        if from_app is not None:
            return from_app
        for text in (
            getattr(device, "name", "") or "",
            getattr(device, "order_number", "") or "",
            getattr(device, "hardware_name", "") or "",
            getattr(app, "name", "") or "",
        ):
            found = device_type_from_text(text)
            if found is not None:
                return found
        return None

    def triton_default_blob(
        self, device: Device, device_type: "TritonDeviceType | None" = None
    ) -> bytes | None:
        """Build (but do not persist) a default triton LCD config blob for ``device``.

        Returns ``None`` when the device is not a recognised triton LCD display.
        """
        from xknxeditor.vendor.triton import (
            default_device,
            to_json_bytes,
            validate_device,
        )

        resolved = device_type or self.triton_device_type(device)
        if resolved is None:
            return None
        config = default_device(
            resolved, device.name or "", device.individual_address or ""
        )
        issues = validate_device(config)
        if issues:
            raise ValueError(f"edit would make the config invalid: {issues[0]}")
        return to_json_bytes(config)

    def setup_triton_display(
        self,
        device: Device,
        name: str,
        *,
        force: bool = False,
        device_type: "TritonDeviceType | None" = None,
    ) -> bytes | None:
        """Seed a default triton LCD display config into ``device`` (undoable); return its bytes.

        Does nothing and returns the existing blob when one is already stored, unless ``force``.
        The type is taken from ``device_type`` when given, else guessed from the device naming;
        returns ``None`` when neither yields a recognised triton LCD display.
        """
        from xknxeditor.vendor.triton import from_json_bytes, validate_device

        device = self.find_device_by_node_id(device.node_id) or device
        existing = self.device_binary_data(device, name)
        if existing is not None and not force:
            issues = validate_device(from_json_bytes(existing))
            if issues:
                raise ValueError(f"edit would make the config invalid: {issues[0]}")
            return existing
        blob = self.triton_default_blob(device, device_type)
        if blob is None:
            return None
        self.persist_device_blob(device, name, blob, label="Set up LCD display")
        return blob

    def export_triton_prj(self, device: Device) -> bytes | None:
        """Build a Busch-Jaeger LVS 2 ".prj" from this device's stored LCD config.

        Returns the ".prj" bytes, or ``None`` when the device carries no triton LCD config. The
        file re-reads to the same configuration; every byte the layout analysis left unresolved is
        zero (see :func:`blank_prj`), so it is not a byte-copy of a file LVS itself saved.
        """
        from editor_gui.plugin_blob_readers.triton_lcd import BLOB_NAME
        from xknxeditor.vendor.triton import blank_prj, from_json_bytes

        device = self.find_device_by_node_id(device.node_id) or device
        blob = self.device_binary_data(device, BLOB_NAME)
        if blob is None:
            return None
        return blank_prj([from_json_bytes(blob)])

    def apply_triton_prj_to_device(self, device: Device, data: bytes) -> str | None:
        """Import one display from a Busch-Jaeger LVS 2 ".prj" onto ``device`` (undoable).

        Used by the device's own setup area: picks the display whose physical address equals the
        device's individual address, failing that the sole display in the file, and stores it as
        this device's LCD config blob (one undo step, like the GUI). Returns the source address, or
        ``None`` when the resulting config is byte-identical to the stored one (no undo step).
        Raises :class:`PrjError` on a structurally invalid file, an invalid configuration, or when
        the file holds several displays and none matches this device's address.
        """
        from editor_gui.plugin_blob_readers.triton_lcd import BLOB_NAME
        from xknxeditor.vendor.triton import (
            LineDataType,
            PrjError,
            read_prj,
            to_json_bytes,
            validate_device,
        )

        displays = read_prj(data)
        if not displays:
            raise PrjError("no display in this file")
        address = device.individual_address or ""
        chosen = next((d for d in displays if d.physical_address == address), None)
        if chosen is None:
            if len(displays) != 1:
                raise PrjError(
                    "several displays in this file; none matches this device's address"
                )
            chosen = displays[0]
        detected = self.triton_device_type(device)
        if detected is not None and detected != chosen.device_type:
            raise PrjError(
                f"this file is for a {chosen.device_type.value} display, "
                f"but the device is a {detected.value}"
            )
        extra = chosen.lines[chosen.device_type.max_lines :]
        if any(line.data_type is not LineDataType.FREE for line in extra):
            raise PrjError("no such line: active line beyond the display capacity")
        chosen.lines = chosen.lines[: chosen.device_type.max_lines]
        chosen.physical_address = address
        issues = validate_device(chosen)
        if issues:
            raise PrjError(f"edit would make the config invalid: {issues[0]}")
        blob = to_json_bytes(chosen)
        if self.device_binary_data(device, BLOB_NAME) == blob:
            return None
        self.persist_device_blob(device, BLOB_NAME, blob, label="Import LCD display")
        return chosen.physical_address

    def import_triton_prj(self, data: bytes) -> dict[str, Any]:
        """Import a Busch-Jaeger LVS 2 ".prj" file onto the matching project devices.

        Parses ``data`` and, for each decoded display, finds the project device whose individual
        address equals the display's physical address. A match stores the display's configuration
        as the device's LCD config blob (one undo step per device, like the GUI). A display with no
        device at its address is skipped. Returns ``{"imported": [address, ...], "skipped":
        [{"address": ..., "reason": ...}, ...]}``. Raises :class:`PrjError` on a structurally
        invalid file or configuration; never on a missing device. Only the device's editable line
        slots enter the JSON blob. Repeated source addresses use the last record; ambiguous project
        addresses are skipped. Byte-identical configurations create no undo step and are not reported
        as imported. All configurations are checked before the first write.
        """
        from editor_gui.plugin_blob_readers.triton_lcd import BLOB_NAME
        from xknxeditor.vendor.triton import (
            LineDataType,
            PrjError,
            read_prj,
            to_json_bytes,
            validate_device,
        )

        displays = read_prj(data)
        blobs: dict[str, bytes] = {}
        kinds: dict[str, Any] = {}
        for display in displays:
            extra = display.lines[display.device_type.max_lines :]
            if any(line.data_type is not LineDataType.FREE for line in extra):
                raise PrjError("no such line: active line beyond the display capacity")
            display.lines = display.lines[: display.device_type.max_lines]
            issues = validate_device(display)
            if issues:
                raise PrjError(f"edit would make the config invalid: {issues[0]}")
            blobs[display.physical_address] = to_json_bytes(display)
            kinds[display.physical_address] = display.device_type
        imported: list[str] = []
        skipped: list[dict[str, str]] = []
        for address, blob in blobs.items():
            matches = [d for d in self.devices if d.individual_address == address]
            if len(matches) != 1:
                skipped.append(
                    {
                        "address": address,
                        "reason": "no device at this address"
                        if not matches
                        else "ambiguous device address",
                    }
                )
                continue
            device = matches[0]
            detected = self.triton_device_type(device)
            if detected is not None and detected != kinds[address]:
                skipped.append(
                    {
                        "address": address,
                        "reason": "display type does not match the device",
                    }
                )
                continue
            if self.device_binary_data(device, BLOB_NAME) == blob:
                continue
            self.persist_device_blob(
                device, BLOB_NAME, blob, label="Import LCD display"
            )
            imported.append(address)
        return {"imported": imported, "skipped": skipped}

    def download_routing_blocking(self, device: Device) -> bool | None:
        """Whether a download blocks point-to-point and broadcast messages on both sides of the
        device, a coupler with the security extensions; ``None`` for any other device. Auto
        blocks them while the coupler is used as a Security Proxy (KNX AN192 3.5.2.2): while it
        translates a group address secured on one of its sides only."""
        if not self.security_proxy_coupler(device):
            return None
        mode = self.unicast_broadcast_blocking(device)
        if mode in ("On", "Off"):
            return mode == "On"
        proxy = self._security_proxy(device)
        return bool(proxy and proxy[0])

    def _security_proxy(
        self, device: Device
    ) -> tuple[list[tuple[int, bytes, bool]], list[tuple[int, int]]] | None:
        """The Security Proxy Group Key Table of a coupler with the security extensions
        commissioned securely (see the core ``security_proxy_table``): the group addresses it
        routes, secured on one of its sides only, and their senders on the secured side; None
        for any other device."""
        if self._pid is None or device.app is None:
            return None
        program = device.app.program
        if not program.max_security_proxy_group_key_table_entries:
            return None
        if not self.security_proxy_coupler(device):
            return None
        address = _parse_individual_address(device.individual_address)
        sides = self._coupler_sides(device, address) if address is not None else None
        if sides is None:
            return None
        inside, outside, _segment = sides
        return self._svc.security_proxy_table(
            self._pid,
            device.node_id,
            inside & outside,
            self._com_object_can_send,
            self._tunnel_senders(),
        )

    def record_factory_reset(self, device: Device) -> None:
        """A factory reset (with the individual address) gave the device its FDSK back: it no
        longer holds a Tool Key, so its next secure download needs its device certificate."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_tool_key_unloaded(self._pid, device.node_id)
        self._bump(structural=False)

    def record_master_reset(self, device: Device, erase_code: int) -> None:
        """Record what a Master Reset with ``erase_code`` (an erase code of A_Restart) took from
        the device; a confirmed restart takes nothing."""
        lost = _LOST_BY_RESET.get(erase_code)
        if self._pid is None or lost is None:
            return
        flags: dict[str, Any] = dict.fromkeys(lost, False)
        self.set_device_commissioning(
            device.node_id,
            download=True,
            clear_load_data="application_program_loaded" in lost,
            **flags,
        )
        if erase_code == FACTORY_RESET:
            self.record_factory_reset(device)

    def record_secure_download(self, device: Device, result: object) -> None:
        """Record what a secured download left in the device (its ``DownloadResult``): the Tool
        Key it uses now and its next Sequence Number Sending, or the FDSK again after an
        unload that reset it to its factory state."""
        if self._pid is None:
            return
        if getattr(result, "factory_reset", False):
            self.record_factory_reset(device)
            return
        if getattr(result, "tool_key_loaded", False):
            self.set_tool_key_loaded(device)
        sequence = getattr(result, "sequence_number", None)
        if isinstance(sequence, int):
            with self._io_lock:
                self._svc.set_device_sequence_number(
                    self._pid, device.node_id, sequence
                )
            self._bump(structural=False)

    def set_tool_key_loaded(self, device: Device) -> None:
        """Record that the device uses its Tool Key after a secure download."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_tool_key_loaded(self._pid, device.node_id)
        self._bump(structural=False)

    def add_device_certificate(self, code: str) -> "Fdsk":
        """Add the device certificate (FDSK label code) to the project; see the core method."""
        if self._pid is None:
            raise ValueError("no project is open")
        with self._io_lock:
            from xknxeditor.proj.core.fdsk import parse_fdsk

            if reason := self._certificate_conflict(parse_fdsk(code).serial_number):
                raise ValueError(reason)
            fdsk = self._svc.add_device_certificate(self._pid, code)
        self._bump(structural=False)
        self._log.info("device certificate added")
        return fdsk

    def _coupler_pass_through(
        self, coupler_address: int, segment_id: int | None = None
    ) -> tuple[list[int], list[int]]:
        """``(unfiltered, additional)`` pass-through addresses for a coupler (of the segment
        ``segment_id`` for a segment coupler); empty when unknown."""
        if self._pid is None:
            return [], []
        return self._svc.coupler_pass_through(self._pid, coupler_address, segment_id)

    def _all_device_group_addresses(self) -> dict[int, set[int]]:
        """Map every device's raw individual address to the raw group addresses it links (send or
        receive): those of its group objects and those assigned to its bus interfaces (a
        visualisation reached over a tunnelling connection, for example). The coupler filter-table
        computation uses this to decide which addresses cross a coupler (linked both behind it and
        in front of it)."""
        raw_addresses = {ga.id: ga.raw for ga in self.group_addresses}
        linked: dict[int, set[int]] = {}  # by com object
        for link in self.device_links():
            raw = raw_addresses.get(link.group_address_id)
            if raw is not None:
                linked.setdefault(link.com_object_id, set()).add(raw)
        result: dict[int, set[int]] = {}
        for dev in self.devices:
            ia = _parse_individual_address(dev.individual_address)
            if ia is None:
                continue
            gas = self._bus_interface_group_addresses(dev)
            for co in dev.com_objects:
                if co.db_id is not None:
                    gas |= linked.get(co.db_id, set())
            result[ia] = gas
        return result

    def _bus_interface_group_addresses(self, device: Device) -> set[int]:
        """The raw group addresses assigned to the device's bus interfaces in use: those on the
        device's own address (address index 0) always, those on an additional address only while
        that address is set."""
        if self._pid is None:
            return set()
        assigned = self._svc.bus_interface_group_addresses(self._pid, device.node_id)
        if not assigned:
            return set()
        indices = {ref: index for ref, _access, index in _bus_interfaces(device)}
        addressed = {
            info.index
            for info in self._svc.additional_addresses(self._pid, device.node_id)
            if info.address is not None
        }
        return {
            address
            for ref, addresses in assigned.items()
            if indices.get(ref, 0) == 0 or indices[ref] in addressed
            for address in addresses
        }

    @io_guarded(list)
    def get_group_range_tree(self) -> list["GroupRangeInfo"]:
        """The named group-address range tree (roots → children → GAs) for the GA view."""
        if self._pid is None:
            return []
        grouped = self._grouped_addresses()
        if self._ga_tree_cache is None or self._ga_tree_cache[0] is not grouped:
            tree = self._svc.group_ranges(self._pid, _INSTALLATION, grouped)
            self._ga_tree_cache = (grouped, tree)
        return self._ga_tree_cache[1]

    @io_guarded(BuildingsView)
    def buildings_view(self) -> BuildingsView:
        """Hold the project across all three cached reads, returning an empty view if busy."""
        return BuildingsView(
            self.get_space_tree(), self.get_trade_tree(), self.get_unassigned_devices()
        )

    @io_guarded(list)
    @revision_cached
    def get_space_tree(self) -> list["SpaceInfo"]:
        """The building/location tree (spaces → devices/functions) for the Buildings view."""
        if self._pid is None:
            return []
        return self._svc.space_tree(self._pid, _INSTALLATION)

    @io_guarded(lambda: None)
    def model_source(self) -> "ModelSource | None":
        """The rows of the whole project for a full description of it (``ModelSource``); None
        with no project open or while a background import holds the project."""
        if self._pid is None:
            return None
        return self._svc.model_source(self._pid)

    @io_guarded(lambda: None)
    def model_source_as_exported(self) -> "tuple[ModelSource, ExportInputs] | None":
        """Read model rows and evaluated export inputs in one hold of the project."""
        source = self.model_source()
        if source is None:
            return None
        return source, self.export_inputs(trees_first=True)

    @io_guarded(lambda: None)
    @revision_cached
    def get_project_metadata(self) -> ProjectInfo | None:
        """Project-level metadata (name, author, tool/schema version, …) from the imported project."""
        if self._pid is None:
            return None
        p = self._svc.project(self._pid)
        installations = self._svc.installations(self._pid)
        return ProjectInfo(
            id=p.id,
            name=p.name,
            group_address_style=p.group_address_style,
            guid=p.guid,
            created_by=p.created_by,
            last_modified=p.last_modified,
            schema_version=p.schema_version,
            tool_version=p.tool_version,
            installation_name=installations[0].name if installations else "",
            original_project_id=p.original_project_id,
            master_data_size=len(p.knx_master_xml) if p.knx_master_xml else 0,
            validation_size=len(p.knx_validation),
            certificate_size=len(p.knx_certificate),
            password_protected=self._svc.is_password_protected(self._pid),
            code_page=self._code_page,
        )

    def compare_projects(
        self,
        mine: _ProjectService,
        mine_pid: str,
        other: _ProjectService,
        other_pid: str,
        name: str,
        *,
        resolve_app: "Callable[[str | None, str | None], Application | None] | None" = None,
        progress: "DiffProgress | None" = None,
        canceled: Callable[[], bool] = lambda: False,
    ) -> "DiffResult":
        """How the project ``other_pid`` of ``other`` (another file) differs from ``mine_pid`` of
        ``mine`` (the open project's file on a connection of its own): its devices, with the
        parameters and group objects that differ, and its group addresses.

        It reads nothing of the open project's session, so it runs on any thread: ``resolve_app``
        finds an application (default: here, on this thread), ``progress`` learns how many
        devices are compared, and it stops with ``DiffCanceled`` once ``canceled()``."""
        from editor_gui.plugins.project.project_diff import (
            DiffCanceled,
            diff_projects,
        )
        from editor_gui.plugins.project.project_snapshot import read_project_snapshot

        resolve = resolve_app or self._resolve_app
        base = read_project_snapshot(mine, mine_pid, "current")
        theirs = read_project_snapshot(other, other_pid, name)
        rows: dict[tuple[int, int], Any] = {}

        def row(side: int, svc: _ProjectService, pid: str, device_id: int) -> Any:
            if not any(key[0] == side for key in rows):
                rows.update(
                    ((side, r.id), r) for r in svc.devices(pid, with_contents=True)
                )
            return rows.get((side, device_id))

        def details(a: "DeviceSnap", b: "DeviceSnap") -> "list[DetailRow]":
            if canceled():
                raise DiffCanceled
            try:
                return self._device_differences(
                    (mine, mine_pid, row(0, mine, mine_pid, a.id)),
                    (other, other_pid, row(1, other, other_pid, b.id)),
                    resolve,
                )
            except Exception as e:
                self._log.warning(
                    "device not compared",
                    device=b.ia or b.name,
                    error=f"{type(e).__name__}: {e}",
                )
                return []

        return diff_projects(base, theirs, details, progress)

    def resolve_application(
        self, program_ref: str | None, application_ref: str | None = None
    ) -> Application | None:
        """The application of a device with the hardware program ``program_ref`` (and the
        application ref ``application_ref``), from the catalog; None when it is not there."""
        return self._resolve_app(program_ref, application_ref)

    def _device_differences(
        self,
        mine: tuple[_ProjectService, str, Any],
        theirs: tuple[_ProjectService, str, Any],
        resolve_app: "Callable[[str | None, str | None], Application | None]",
    ) -> "list[DetailRow]":
        """The parameters and group objects in which a device differs between two projects,
        each given as (service, project id, device row), as Compare Devices shows them; none
        when either device cannot be built from its application."""
        from editor_gui.plugins.project.device_diff import (
            DeviceSnapshot,
            diff_devices,
            snapshot_device,
        )
        from editor_gui.plugins.project.project_diff import DetailRow

        def snapshot(svc: _ProjectService, pid: str, row: Any) -> DeviceSnapshot | None:
            if row is None:
                return None
            app = resolve_app(
                row.hardware2program_ref_id,
                getattr(row, "application_program_ref_id", None),
            )
            if app is None:
                return None
            device = _compute_device(
                self._device_inputs(
                    row,
                    app.id,
                    individual_address=svc.individual_address(pid, row.id) or "",
                ),
                app,
            )

            def links(db_id: int) -> list[tuple[int, bool]]:
                return [
                    (link.group_address_id, link.is_sending)
                    for link in svc.com_object_links(pid, db_id)
                ]

            def address(ga_id: int) -> str:
                try:
                    return svc.group_address(pid, ga_id).text
                except KeyError:
                    return ""

            return snapshot_device(device, links, address)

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

    def set_project_name(self, name: str) -> None:
        """Rename the project (one undo step); an empty name keeps the current one."""
        name = name.strip()
        if self._pid is None or not name or name == self._svc.project(self._pid).name:
            return
        self._svc.set_project_name(self._pid, name)
        self._bump(structural=False)

    def set_project_password(self, password: str | None) -> None:
        """Set or change the project password, or remove it with ``None``. The project's secrets
        are encrypted again with it, so this is not an undo step. A project with KNX Secure data
        keeps its password (see :meth:`project_needs_password`)."""
        if self._pid is None:
            return
        if not password and self.project_needs_password():
            raise ValueError("a project with KNX Secure data needs a password")
        with self._io_lock:
            self._svc.set_project_password(self._pid, password or None)
        self._bump(structural=False)
        self._log.info(
            "project password set" if password else "project password removed"
        )

    @property
    def project_password(self) -> str | None:
        """The password of the open project, ``None`` when it is not protected."""
        return self._svc.project_password(self._pid) if self._pid is not None else None

    def needs_password_setup(self) -> bool:
        """Whether the open project holds KNX Secure data but no password protects it yet."""
        return self._pid is not None and self._svc.needs_password(self._pid)

    def reveal(self, data: bytes) -> bytes:
        """Serialized project XML with the project's encrypted secrets in the clear."""
        return self._svc.reveal(self._pid, data) if self._pid is not None else data

    @io_guarded(lambda: False)
    @revision_cached
    def project_needs_password(self) -> bool:
        """Whether the project holds KNX Secure data, whose keys an export protects only with the
        project password."""
        return self._pid is not None and self._svc.has_secure_data(self._pid)

    def device_keys(self, device: Device) -> "DeviceKeys | None":
        """The device's KNX Data Secure tool keys from the project, or ``None`` when it has none."""
        if self._pid is None:
            return None
        return self._svc.device_keys(self._pid, device.node_id)

    def device_certificate_state(self, device: Device) -> tuple[bytes | None, bool]:
        """The serial number the project holds the device's certificate for (``None`` without
        one) and whether the device uses its own Tool Key (the certificate is then needed again
        only after a factory reset). Cached by revision: the device settings read it every
        frame."""
        if self._pid is None:
            return None, False
        cache_key = f"device_certificate_state:{device.node_id}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
            return cast("tuple[bytes | None, bool]", hit[1])
        keys = self.device_keys(device)
        serial = (
            self._device_serial(device.node_id)
            if keys is not None and keys.fdsk is not None
            else None
        )
        state = (serial, keys is not None and keys.loaded_tool_key is not None)
        self._revision_cache[cache_key] = (self.revision, state)
        return state

    @io_guarded(lambda: None)
    def has_project_log(self) -> bool | None:
        """Whether the open project has entries in its log (only an imported project has, the
        editor writes none); None while that cannot be read (an import is running)."""
        return bool(self.get_project_traces())

    def get_project_traces(self) -> list[ProjectTrace]:
        """The project log (ProjectInformation/ProjectTraces), in document order.

        Comments are stored verbatim (they are encrypted on disk); ``comment_plain`` is filled with
        the decrypted text when a trace key has been installed (see :mod:`editor_gui.trace_key`).
        Cached by revision and installed key: the Project Log reads it every frame.
        """
        from xknxeditor.proj import current_marker, decrypt_comment, looks_encrypted

        if self._pid is None:
            return []
        cache_key = f"project_traces:{current_marker()}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
            return cast("list[ProjectTrace]", hit[1])
        traces: list[ProjectTrace] = []
        for date, user_name, comment in self._svc.project_traces(self._pid):
            plain = decrypt_comment(comment)
            traces.append(
                ProjectTrace(
                    date=date,
                    user_name=user_name,
                    comment=comment,
                    comment_plain=plain,
                    encrypted=plain is None and looks_encrypted(comment),
                )
            )
        self._revision_cache[cache_key] = (self.revision, traces)
        return traces

    def get_import_notes(self) -> list["ImportLoss"]:
        """Lossy-import notes recorded when the current project was built from a ``.knxproj``
        (data ETS/xknxproject carried that our store cannot fully represent). Empty when the
        project was not imported or nothing was dropped."""
        if self._pid is None:
            return []
        from xknxeditor.proj.core.import_notes import loads

        p = self._svc.project(self._pid)
        return loads(p.import_notes)

    def next_free_group_address(self) -> str | None:
        """The next unused group address, style-formatted (e.g. ``"0/0/2"``); None if no project."""
        if self._pid is None:
            return None
        from xknxeditor.proj.core.addressing import format_ga

        value = self._svc.next_free_group_address(self._pid, _INSTALLATION)
        return format_ga(value, self.group_address_style)

    def manufacturer_help(
        self, device: Device, filenames: Mapping[str, str], language: str
    ) -> "HelpFile":
        """Cache help from this device's imported product, with language fallback."""
        from editor_gui.manufacturer_help import extract_help

        info = self.get_device_info(device.node_id)
        program = info.hardware2program_ref_id if info is not None else None
        source = self._catalog.get_program_source(program) if program else None
        return extract_help(source, filenames, language)

    @io_guarded(lambda: None)
    def get_device_info(self, node_id: int) -> "DeviceInfo | None":
        """Descriptive device metadata (manufacturer/order number/hardware/description) from the
        imported project, independent of catalog resolution.

        Cached by revision per node id. The Configure panel reads this every frame; an uncached read
        there is a 60 Hz SQLite query that both churns the CPU and, when a background writer (import,
        download) holds the database lock, can raise ``database is locked`` straight out of the render
        loop. @revision_cached only memoises zero-arg reads, so this keys the shared revision cache by
        node id itself; the dict is cleared on project open/close like the other per-frame caches."""
        if self._pid is None:
            return None
        cache_key = f"get_device_info:{node_id}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
            return cast("DeviceInfo | None", hit[1])
        try:
            info = self._svc.device(self._pid, node_id)
        except KeyError:
            info = None
        self._revision_cache[cache_key] = (self.revision, info)
        return info

    @io_guarded(lambda: None)
    def ip_settings(self, node_id: int) -> IpSettings | None:
        """The IP settings of an IP device (its hardware ``IsIPEnabled``), None for any other
        device. Cached by revision, as the device details read it every frame."""
        if self._pid is None:
            return None
        cache_key = f"ip_settings:{node_id}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
            return cast("IpSettings | None", hit[1])
        settings = self._read_ip_settings(node_id)
        self._revision_cache[cache_key] = (self.revision, settings)
        return settings

    def _read_ip_settings(self, node_id: int) -> IpSettings | None:
        from xknxeditor.proj.core.ip_settings import ASSIGN_AUTO
        from xknxeditor.proj.core.medium import MEDIUM_IP

        info = self.get_device_info(node_id)
        program = info.hardware2program_ref_id if info is not None else None
        if (
            self._pid is None
            or info is None
            or not program
            or not self._catalog.hardware_is_ip_enabled(program)
        ):
            return None
        config = info.ip_config or {}
        tool_managed = self._catalog.ip_config(program) != "Custom"
        multicast: str | None = None
        if tool_managed:
            device = self.find_device_by_node_id(node_id)
            segment = self.device_segments().get(node_id)
            medium = self.segment_medium(segment) if segment is not None else None
            coupler = (
                device is not None
                and device.app is not None
                and device.app.facts.mask_version == "MV-091A"
            )
            if coupler or (medium is not None and medium[0] == MEDIUM_IP):
                multicast = (
                    self._svc.installation_attributes(self._pid).get(
                        "IPRoutingMulticastAddress"
                    )
                    or "224.0.23.12"
                )
        return IpSettings(
            tool_managed=tool_managed,
            assign=config.get("Assign") or ASSIGN_AUTO,
            ip_address=config.get("IPAddress"),
            subnet_mask=config.get("SubnetMask"),
            default_gateway=config.get("DefaultGateway"),
            mac_address=config.get("MACAddress"),
            multicast_address=multicast,
        )

    def set_ip_settings(
        self,
        node_id: int,
        *,
        assign: str | None = None,
        ip_address: str | None = None,
        subnet_mask: str | None = None,
        default_gateway: str | None = None,
    ) -> str | None:
        """Change the IP settings of an IP device in one undo step; ``None`` leaves a value. The
        addresses are read like :func:`~xknxeditor.proj.core.ip_settings.parse_ipv4`. Returns
        the message for an address that cannot be read (nothing changes then), else None."""
        from xknxeditor.proj.core.ip_settings import parse_ipv4

        if self._edit_blocked(node_id):
            return None
        settings = self.ip_settings(node_id)
        if self._pid is None or settings is None:
            return None
        name = self._device_history_name(node_id)
        try:
            label = (
                S.HISTORY_IP_ADDRESS_CHANGED.format(name, parse_ipv4(ip_address))
                if ip_address is not None
                else S.HISTORY_IP_CONFIG_CHANGED.format(name)
            )
            changed = self._svc.set_device_ip_config(
                self._pid,
                node_id,
                assign=assign,
                ip_address=ip_address,
                subnet_mask=subnet_mask,
                default_gateway=default_gateway,
                tool_managed=settings.tool_managed,
                label=label,
            )
        except ValueError:
            return S.CONFIGURE_IP_INVALID
        if changed:
            self._bump(structural=False)
        return None

    @io_guarded(lambda: None)
    def ip_download_config(self, device: Device) -> "IpDeviceConfig | None":
        """The project's IP settings a full download writes to ``device``, or ``None`` when its
        hardware is not an IP device."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.download.ip_config import (
            DEFAULT_ROUTING_MULTICAST_ADDRESS,
            IpDeviceConfig,
        )

        if self._pid is None or not device.individual_address:
            return None
        row = next(
            (r for r in self._svc.devices(self._pid) if r.id == device.node_id), None
        )
        if (
            row is None
            or row.segment is None
            or not row.hardware2program_ref_id
            or not self._catalog.hardware_is_ip_enabled(row.hardware2program_ref_id)
        ):
            return None
        ip = row.ip_config or {}
        installation = row.segment.line.area.installation.extra_attributes or {}
        # A device without a name of its own gives its product's text (Product/@Text, e.g.
        # "ABA/S1.2.1 Logic Controller" where the catalog entry says "ABA/S 1.2.1"), else
        # the product name the device has.
        name = row.name or (
            row.product_ref_id
            and self._catalog.product_text(
                row.hardware2program_ref_id, row.product_ref_id
            )
        )
        return IpDeviceConfig(
            individual_address=IndividualAddress(device.individual_address).raw,
            friendly_name=name or row.product_name or "",
            routing_multicast_address=installation.get("IPRoutingMulticastAddress")
            or DEFAULT_ROUTING_MULTICAST_ADDRESS,
            fixed_address=ip.get("Assign") == "Fixed",
            ip_address=ip.get("IPAddress"),
            subnet_mask=ip.get("SubnetMask"),
            default_gateway=ip.get("DefaultGateway"),
            additional_addresses=tuple(a.address for a in row.additional_addresses),
        )

    @io_guarded(dict)
    @revision_cached
    def pending_downloads(self) -> dict[int, tuple[str, ...]]:
        """Devices with unloaded commissioning parts, including missing product data.

        Read the stored flags once per revision, without evaluating applications. Products
        known to have no application program do not need programming.
        """
        if self._pid is None:
            return {}
        pending: dict[int, tuple[str, ...]] = {}
        without_application: dict[str | None, bool] = {}
        for row in self._svc.devices(self._pid):
            program = row.hardware2program_ref_id
            if program not in without_application:
                without_application[program] = self._without_application(program)
            if without_application[program]:
                continue
            parts = tuple(
                part for flag, part in LOADED_PARTS.items() if not getattr(row, flag)
            )
            if parts:
                pending[row.id] = parts
        return pending

    def pending_download_text(self, node_id: int) -> str:
        """The pending parts of a device as shown in the trees, in the current language; for a
        coupler whose filter table is out of date (a device it routes has unsynced group
        communication) the filter-table hint, when the coupler itself has nothing else pending."""
        text = pending_download_text(self.pending_downloads().get(node_id, ()))
        if text:
            return text
        if node_id in self.couplers_needing_download():
            return S.FILTER_TABLE_PENDING
        return ""

    @revision_cached
    def couplers_needing_download(self) -> frozenset[int]:
        """Couplers whose filter table may be out of date: a device whose links cross the coupler
        has group communication that is not loaded yet, so the routed set differs from what the
        coupler holds. A display hint only (it clears once that device is programmed, even if the
        coupler itself has not been re-programmed); the table is recomputed fresh at the next
        coupler download regardless."""
        coupler_ids = self._coupler_node_ids()
        if not coupler_ids:
            return frozenset()
        pending = self.pending_downloads()
        ia_by_node: dict[int, int] = {}
        for device in self.devices:
            ia = _parse_individual_address(device.individual_address)
            if ia is not None:
                ia_by_node[device.node_id] = ia
        pending_comm = {
            ia_by_node[node_id]
            for node_id, parts in pending.items()
            if "group_communication" in parts and node_id in ia_by_node
        }
        if not pending_comm:
            return frozenset()
        links = self._all_device_group_addresses()
        result: set[int] = set()
        for node_id in coupler_ids:
            device = self.find_device_by_node_id(node_id)
            address = ia_by_node.get(node_id)
            if device is None or address is None:
                continue
            routed = set(self._routed_group_addresses_for(device, address, links) or ())
            if routed and any(links.get(ia, set()) & routed for ia in pending_comm):
                result.add(node_id)
        return frozenset(result)

    def download_parts(self, node_id: int, scope: "DownloadScope") -> "PartialDownload":
        """What a download of ``scope`` loads into the device: a partial one
        (``DownloadScope.PARTIAL``) what the device still needs, from its loaded flags (see
        ``partial_scope``); any other scope as it is. During project I/O the queue keeps
        PARTIAL unresolved until it can read the loaded flags under the lock."""
        from xknxeditor.download.scope import (
            DownloadScope,
            PartialDownload,
            partial_scope,
        )

        if scope is not DownloadScope.PARTIAL:
            return PartialDownload(scope)
        if not self._io_lock.acquire(blocking=False):
            return PartialDownload(scope)
        try:
            info = self.get_device_info(node_id)
        finally:
            self._io_lock.release()
        return partial_scope(
            individual_address_loaded=info is not None
            and info.individual_address_loaded,
            application_program_loaded=info is not None
            and info.application_program_loaded,
            parameters_loaded=info is not None and info.parameters_loaded,
            communication_part_loaded=info is not None
            and info.communication_part_loaded,
            medium_config_loaded=info is not None and info.medium_config_loaded,
        )

    def download_ip_config(
        self, device: Device, parts: "PartialDownload"
    ) -> "IpDeviceConfig | None":
        """The IP settings a download of ``parts`` writes to ``device``: those of a full or
        application download, of a partial one only when its medium configuration is loaded
        too (see ``ip_download_config``)."""
        from xknxeditor.download.scope import DownloadScope

        if parts.medium_config or parts.scope in (
            DownloadScope.FULL,
            DownloadScope.APPLICATION,
        ):
            return self.ip_download_config(device)
        return None

    def download_ip_secure(
        self,
        device: Device,
        parts: "PartialDownload",
        keyring: "KeyringService | None" = None,
    ) -> "IpSecureConfig | None":
        """The KNX IP Secure settings a download of ``parts`` writes to ``device`` (see
        :meth:`ip_secure_config`): like its IP settings (:meth:`download_ip_config`), a partial
        download only writes them when they are not loaded."""
        from xknxeditor.download.scope import DownloadScope

        if parts.medium_config or parts.scope in (
            DownloadScope.FULL,
            DownloadScope.APPLICATION,
        ):
            return self.ip_secure_config(device, keyring)
        return None

    def ip_secure_config(
        self, device: Device, keyring: "KeyringService | None" = None
    ) -> "IpSecureConfig | None":
        """The KNX IP Secure settings a secured download writes to ``device``, a secure-enabled IP
        device: the installation's routing backbone key, and the device authentication code, the
        management password and the tunnelling users' passwords from the project (else from the
        loaded ``keyring``). The password hashes are only written with the management password
        known, so the device's management access is never replaced by an unknown one. ``None``
        when the device is not such a device or nothing is known for it."""
        from xknxeditor.download.ip_secure import IpSecureConfig

        if (
            self._pid is None
            or device.app is None
            or not device.app.facts.is_secure_enabled
        ):
            return None
        row = next(
            (r for r in self._svc.devices(self._pid) if r.id == device.node_id), None
        )
        if (
            row is None
            or row.segment is None
            or not row.hardware2program_ref_id
            or not self._catalog.hardware_is_ip_enabled(row.hardware2program_ref_id)
        ):
            return None
        installation = row.segment.line.area.installation.extra_attributes or {}
        kinds = {access for _ref, access, _index in _bus_interfaces(device)}
        # The backbone key is the routing one: only a device that routes takes it, and not while
        # the installation's backbone security is switched off.
        backbone = (
            self._svc.ip_backbone_key(self._pid)
            if "Routing" in kinds
            and installation.get("IPRoutingBackboneSecurity") != "Off"
            else None
        )
        project = self._svc.ip_secrets(self._pid, device.node_id)
        ring = (
            keyring.ip_secrets(device.individual_address)
            if keyring is not None
            else None
        )
        authentication, passwords, tunnelling = ip_secure_users(
            project,
            ring,
            _tunnelling_interfaces(device),
            [a.address for a in row.additional_addresses],
        )
        if backbone is None and authentication is None and not passwords:
            return None
        tolerance = _int_or(installation.get("IPRoutingLatencyTolerance"), 2000)
        fraction = _float_or(installation.get("IPSyncLatencyFraction"), 0.1)
        return IpSecureConfig(
            backbone_key=backbone,
            device_authentication_passphrase=authentication,
            user_passwords=passwords,
            tunnelling_users=tunnelling,
            secured_families=_secured_families(kinds, project, passwords, backbone),
            multicast_latency_tolerance_ms=tolerance,
            # PID_SYNC_LATENCY_FRACTION is a DPT 5.001 scaling: 0..255 for 0..100 %.
            sync_latency_fraction=max(0, min(255, round(fraction * 255))),
        )

    def record_ip_secure_download(
        self, device: Device, config: "IpSecureConfig"
    ) -> None:
        """Record the KNX IP Secure settings a secure download wrote (``config``)."""
        from xknxeditor.download.ip_secure import (
            MANAGEMENT_USER_ID,
            device_authentication_code,
            password_hash,
        )

        if self._pid is None:
            return
        management = config.user_passwords.get(MANAGEMENT_USER_ID)
        authentication = config.device_authentication_passphrase
        with self._io_lock:
            self._svc.set_ip_secure_loaded(
                self._pid,
                device.node_id,
                backbone_key=config.backbone_key,
                authentication_code_hash=device_authentication_code(authentication)
                if authentication is not None
                else None,
                management_password_hash=password_hash(management)
                if management is not None
                else None,
            )
        self._bump(structural=False)

    def record_download(
        self,
        node_id: int,
        scope_value: str,
        serial: bytes | None = None,
        mac_address: bytes | None = None,
        *,
        medium_config: bool = False,
        result: object = None,
    ) -> None:
        """Record a successful download of ``scope_value`` (a DownloadScope value): its loaded
        flags, the serial number and MAC address read and, except for an unload, the time. An
        unload clears the image of the last download, an unload of everything also the serial
        number, MAC and IP address. ``medium_config``: a partial download loaded the medium
        configuration too. A serial number that cannot tell the device apart is not
        recorded. Only the individual address went into the device: with another serial number
        than the project has for it, it is another one, which holds nothing else of it."""
        from xknxeditor.download.serial_numbers import suspicious_serial_number

        flags = _COMMISSIONING_BY_SCOPE.get(scope_value)
        if flags is None:
            return
        if medium_config:
            flags = {**flags, "medium_config_loaded": True}
        unload = scope_value in ("unload", "unload_all")
        other = (
            scope_value in ("ia", "ia_overwrite")
            and serial is not None
            and self._is_another_device(node_id, serial_to_project(serial))
        )
        if other:
            flags = {**dict.fromkeys(_ALL_LOADED, False), **flags}
        recorded = serial is not None and not suspicious_serial_number(serial)
        self.set_device_commissioning(
            node_id,
            serial_number=serial_to_project(serial)
            if serial and recorded and not unload
            else None,
            last_download=None if unload else project_timestamp(),
            mac_address=":".join(f"{b:02X}" for b in mac_address)
            if mac_address and not unload
            else None,
            download=True,
            ip_address=None,
            clear_load_data=unload or other,
            clear_network=scope_value == "unload_all",
            binary_updates=getattr(result, "binary_updates", None),
            **flags,
        )

    def _is_another_device(self, node_id: int, serial_number: str) -> bool:
        """Whether the project has another serial number for the device than ``serial_number``
        (as the project stores it); not when it has none."""
        if self._pid is None:
            return False
        try:
            stored = self._svc.device(self._pid, node_id).serial_number
        except KeyError:
            return False
        return bool(stored) and stored != serial_number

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
    ) -> None:
        """Record a device's commissioning state (loaded ticks / serial / last download / MAC
        address / the IP address it was found at); ``download`` for what a download recorded
        (the device's "Last Modified" stays); ``clear_load_data`` / ``clear_network`` for what an
        unload removed.

        A download can report its own result, as can a device read or a confirmed serial
        takeover (``from_device``). Manual edits must wait until programming ends. A serial number
        read from the device that is not the one the project has is that of another device: what
        the project counts as loaded is not in it, and like a download it is not undone.
        Non-structural: the device's parameter/com-object UI is
        unchanged, so the expensive device cache is preserved (only the revision bumps)."""
        if self._pid is None:
            return
        if not (download or from_device) and self._edit_blocked(node_id):
            return
        if (
            from_device
            and serial_number
            and self._is_another_device(node_id, serial_number)
        ):
            download = clear_load_data = True
            application_program_loaded = communication_part_loaded = False
            medium_config_loaded = parameters_loaded = False
        self._svc.set_device_commissioning(
            self._pid,
            node_id,
            serial_number=serial_number,
            last_download=last_download,
            individual_address_loaded=individual_address_loaded,
            application_program_loaded=application_program_loaded,
            communication_part_loaded=communication_part_loaded,
            medium_config_loaded=medium_config_loaded,
            parameters_loaded=parameters_loaded,
            mac_address=mac_address,
            download=download,
            ip_address=ip_address,
            clear_load_data=clear_load_data,
            clear_network=clear_network,
            binary_updates=binary_updates,
        )
        if binary_updates:
            self._refresh_device(node_id)
        self._bump(structural=False)

    def serial_to_find_ip(self, node_id: int) -> bytes | None:
        """The serial number to find an IP device by on the network after a download: one that
        obtains its address automatically (or whose application sets it) and whose address is
        not known. None for any other device, or one without a serial number."""
        from xknxeditor.proj.core.ip_settings import ASSIGN_AUTO, known_address

        settings = self.ip_settings(node_id)
        info = self.get_device_info(node_id)
        if (
            settings is None
            or info is None
            or not info.serial_number
            or known_address(settings.ip_address) is not None
            or (settings.tool_managed and settings.assign != ASSIGN_AUTO)
        ):
            return None
        try:
            return base64.b64decode(info.serial_number)
        except (ValueError, binascii.Error):
            return None

    def record_found_ip(self, node_id: int, address: str) -> None:
        """Keep the address a download found the IP device at, when the device still needs one
        (see :meth:`serial_to_find_ip`); a known address is never replaced."""
        from xknxeditor.proj.core.ip_settings import NONE_ADDRESS

        if address != NONE_ADDRESS and self.serial_to_find_ip(node_id) is not None:
            self.set_device_commissioning(node_id, ip_address=address, download=True)

    @io_guarded(set)
    def program_refs(self) -> set[str]:
        """Distinct hardware-program refs (fallback product refs) across all project devices.

        Used to collect the manufacturer archives a ``.knxproj`` export needs to bundle.
        """
        if self._pid is None:
            return set()
        refs: set[str] = set()
        for row in self._svc.devices(self._pid):
            ref = row.hardware2program_ref_id or row.product_ref_id
            if ref:
                refs.add(ref)
        return refs

    @io_guarded(dict)
    def module_arguments(self) -> ModuleArguments:
        """The evaluated module arguments and instances for export."""
        return evaluate_module_arguments(self.devices)

    def group_object_trees(self) -> dict[int, str]:
        """The evaluated replacement group object trees for export."""
        return evaluate_group_object_trees(
            self._export_tree_rows(),
            self.find_device_by_node_id,
            self._retain_tree_evaluator,
        )

    def export_inputs(self, *, trees_first: bool = False) -> ExportInputs:
        """Compute the evaluated inputs for the archive or project model under the project guard."""
        with self._io_lock:
            if self._pid is None:
                return ExportInputs()
            pid = self._pid
            rows = {row.id: row for row in self._svc.devices(pid, with_contents=True)}
            language = self._catalog.product_languages()

            def cache_key(device: ExportDevice) -> str | None:
                # Only cache evaluation of committed values. A script or a calculation
                # anew can have live results that the next project open would not see.
                if (
                    not isinstance(device, Device)
                    or device.app is None
                    or device.edited_in_place
                    or device.native_objects is not None
                    or (row := rows.get(device.node_id)) is None
                    or (source := device.app.source) is None
                    or source.language != language
                ):
                    return None
                origin = f"{source.archive_hash}|{device.app.id}|{device.app.version}|{language}"
                return export_input_key(
                    snapshot_key(_device_source_key(row), origin),
                    row.group_object_tree,
                    self._code_page,
                )

            committed: dict[int, Device | None] = {}

            def readable(device: Device | None) -> Device | None:
                # A button script owns its device's evaluator until it ends (see
                # Device.begin_script): the export evaluates the stored values instead.
                if device is None or not device.script_running:
                    return device
                if device.node_id not in committed:
                    row = rows.get(device.node_id)
                    committed[device.node_id] = (
                        None if row is None else self._committed_device(row)
                    )
                return committed[device.node_id]

            def anew(device: ExportDevice) -> bool:
                return isinstance(device, Device) and device.calculate_anew

            def settled(device: ExportDevice, anew: bool) -> bool:
                # Calculating the device anew would change nothing: its application has no
                # Assign, or the evaluation just was that calculation and changed nothing.
                if not isinstance(device, Device):
                    return False
                ui = device.dynamic_ui if device.evaluated else None
                if ui is not None and not ui.has_assigns:
                    return True
                with self._calculated_lock:
                    return (
                        anew
                        and device.node_id in self._calculated_anew
                        and device.node_id not in self._calculated_pending
                    )

            cache = ExportInputCache(
                self._svc.device_export_input_snapshots(pid),
                cache_key,
                anew=anew,
                settled=settled,
            )

            def tree_rows() -> Iterator[TreeRow]:
                for row in rows.values():
                    if self.build_cancelled is not None and self.build_cancelled():
                        raise BuildCancelled
                    yield row.id, row.group_object_tree, list(row.com_objects)

            def devices_for_export() -> Iterator[Device]:
                for device in self.devices:
                    if self.build_cancelled is not None and self.build_cancelled():
                        raise BuildCancelled
                    if (export_device := readable(device)) is not None:
                        yield export_device

            inputs = evaluate_export_inputs(
                tree_rows,
                devices_for_export,
                lambda node_id: readable(self.find_device_by_node_id(node_id)),
                self._retain_tree_evaluator,
                trees_first=trees_first,
                cache=cache,
            )
            try:
                self._svc.store_device_export_input_snapshots(pid, cache.updates())
            except Exception as exc:
                self._log.debug("export inputs not cached", error=str(exc))
            return inputs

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

    @io_guarded(list)
    def missing_program_refs(self) -> list[str]:
        """Hardware-program refs of devices whose application is NOT in the local catalog.

        These are the devices dropped from the view with "application not found"; the refs can be
        fetched from the online catalog (they are a prefix of the online catalog item id).
        Guarded because it is polled every frame and also read from the fetch worker. Kept until
        the next revision: the catalog lookups change only with one (an import or a deleted
        product calls refresh_catalog_resolution / forget_deleted_product, which advance it)."""
        if self._pid is None:
            return []
        if self._missing_refs is not None and self._missing_refs[0] == self._version:
            return list(self._missing_refs[1])
        missing: list[str] = []
        for row in self._svc.devices(self._pid):
            ref = row.hardware2program_ref_id
            if (
                ref
                and ref not in missing
                and self._resolve_app(ref, row.application_program_ref_id) is None
                and not self._without_application(ref)
            ):
                missing.append(ref)
        self._missing_refs = (self._version, missing)
        return list(missing)

    def refresh_catalog_resolution(
        self,
        *,
        rebuild: bool = False,
        cancelled: Callable[[], bool] | None = None,
    ) -> bool:
        """Drop the cached catalog lookups and invalidate the device view — call after new .knxprod
        products were imported (so unresolved apps now resolve) or after a UI-language change (so
        device labels re-parse in the new language).

        With ``rebuild=True`` the device views are rebuilt *now*, while the lock is held — use this
        from a worker thread (behind the progress modal) so the slow re-parse doesn't freeze the UI
        thread on the next frame. Holds the shared lock across clear + rebuild so per-frame UI reads
        (which acquire it non-blocking and bail otherwise) never see a half-cleared cache or trigger
        the rebuild themselves. The lock is re-entrant, so the ``devices`` read below still works.

        ``cancelled`` is asked between devices; once it answers ``True`` the rebuild stops and the
        lookups are back as before, so the next device read reuses every device built before.
        Returns whether the rebuild was not cancelled."""
        with self._io_lock:
            kept_apps, kept_sources = dict(self._app_cache), dict(self._source_cache)
            self._app_cache.clear()
            self._source_cache.clear()
            with self._loading_lock:
                self._failed_loads.clear()
            self._handled_failures.clear()
            self._bump()
            if rebuild:
                self.build_cancelled = cancelled
                try:
                    # Rebuild under the held lock instead of lazily on the UI thread.
                    _ = self.devices
                except BuildCancelled:
                    self._app_cache.clear()
                    self._app_cache.update(kept_apps)
                    self._source_cache.clear()
                    self._source_cache.update(kept_sources)
                    # Snapshots of the devices built so far are of the abandoned rebuild.
                    self._new_snapshots.clear()
                    self._bump()
                    return False
                finally:
                    self.build_cancelled = None
        return True

    def forget_deleted_product(
        self, deletion: "ProductDeletion", *, rebuild: bool = False
    ) -> None:
        """Drop the cached catalog lookups that went through the hardware programs or applications
        of a product deleted from the catalog, and invalidate the device view. Only devices built
        from a dropped lookup are rebuilt; ``rebuild`` as in :meth:`refresh_catalog_resolution`."""
        programs = set(deletion.removed_programs)
        apps = {a for a in deletion.program_applications.values() if a is not None}
        with self._io_lock:
            for key, app in list(self._app_cache.items()):
                if key in programs or key in apps or app.id in apps:
                    del self._app_cache[key]
            for ref in programs:
                self._plugin_cache.pop(ref, None)
            self._source_cache.clear()
            self._bump()
            if rebuild:
                _ = self.devices

    @io_guarded(int)
    def count_devices_losing_product(self, deletion: "ProductDeletion") -> int:
        """How many devices of the open project could no longer be loaded once ``deletion`` is
        applied: they use a removed hardware program or application and nothing else resolves."""
        if self._pid is None:
            return 0
        programs = set(deletion.removed_programs)
        apps = set(deletion.removed_applications)
        count = 0
        for row in self._svc.devices(self._pid):
            program = row.hardware2program_ref_id
            app_ref = row.application_program_ref_id
            if program not in programs and app_ref not in apps:
                continue
            if (
                program is not None
                and program not in programs
                and self._catalog.get_program_application_id(program) is not None
            ):
                continue
            if (
                app_ref is not None
                and app_ref not in apps
                and self._catalog.has_application(app_ref)
            ):
                continue
            count += 1
        return count

    # --- compact project ---------------------------------------------------

    def analyse_compaction(
        self, progress: "ProgressCallback | None" = None
    ) -> "CompactResult | None":
        """What "Compact Project" would remove and the estimated file size (no changes)."""
        if self._pid is None:
            return None
        with self._io_lock:
            return self._svc.analyse_compaction(self._pid, progress)

    # --- product data in the project ------------------------------------

    def _import_product_data(self) -> None:
        """Import the project's product data into the catalog when its devices use hardware programs
        the catalog does not have and the project carries: the project then opens with them
        editable, also on a computer it was not made on. Best effort, as a missing product only
        leaves its devices not editable."""
        if self._pid is None:
            return
        try:
            programs = set(self._svc.device_programs(self._pid).values())
            unknown = {
                p for p in programs if self._catalog.get_program_source(p) is None
            }
            if not unknown:
                return
            carried = unknown & self._svc.product_data_programs(self._pid)
            if not carried:
                return
            from editor_gui.master_data import master_xml_bytes

            # The app's master data only when the project has none of its own (it may download).
            own_master = self._svc.project(self._pid).knx_master_xml is not None
            archives = self._svc.product_archives(
                self._pid, None if own_master else master_xml_bytes()
            )
            if not archives:
                self._log.warning(
                    "product data of the project not imported: no master data",
                    programs=len(carried),
                )
                return
            self._log.info(
                "importing the project's product data into the catalog",
                programs=len(carried),
            )
            report = self.product_import_progress
            if report is not None:
                report(0, 0)
            added = [
                product
                for archive in archives
                for product in self._catalog.import_project_archive(
                    archive, progress=report, parsed_share=self.product_import_share
                )
            ]
            self._log.info(
                "catalog updated from the project's product data",
                programs=len(carried),
                added=len(added),
            )
        except Exception as e:
            self._log.warning(
                "could not import the project's product data",
                error=f"{type(e).__name__}: {e}",
            )

    def _sync_product_data(self) -> None:
        """Add to the project's product data what its devices use and it does not carry yet (a
        device added from the catalog, or given another application program), from the product files
        the catalog has them from, so the project carries the product data of every device. Called
        after each structural change: finding what is missing is cheap, the rest runs in the
        background (it reads and packs megabytes) and the main thread stores the result
        (take_product_data). A change while it runs makes it look again afterwards."""
        with self._product_lock:
            if self._product_running:
                self._product_again = True
                return
        job = self._product_job()
        if job is None:
            return
        with self._product_lock:
            self._product_running = True
            self._product_again = False
        threading.Thread(
            target=self._run_product_sync, args=(job,), name="product-data", daemon=True
        ).start()

    def _product_job(self) -> _ProductJob | None:
        """What the background sync needs (under the shared lock), or ``None`` when the project's
        product data lacks nothing a product file of the catalog has. Best effort."""
        if self._pid is None:
            return None
        try:
            if self._imported_programs is None:
                self._imported_programs = frozenset(
                    self._svc.imported_product_programs(self._pid)
                )
            if self._unavailable_generation != self._catalog.generation:
                self._unavailable_products.clear()
                self._unavailable_generation = self._catalog.generation
            missing = {
                program: users
                for program, users in missing_programs(
                    self._svc.device_products(self._pid),
                    self._imported_programs,
                    self._svc.stored_products(self._pid),
                ).items()
                if program not in self._unavailable_products
            }
            if not missing:
                return None
            from editor_gui.plugins.project.knxproj_manufacturer import program_sources

            needed, skipped = program_sources(missing, self._catalog)
            # What no product file has stays missing until the catalog changes.
            self._unavailable_products |= skipped
            if not needed:
                return None
            return _ProductJob(
                generation=self._load_generation,
                missing={p: u for p, u in missing.items() if p not in skipped},
                needed=needed,
            )
        except Exception as e:
            self._log.warning(
                "could not add product data to the project",
                error=f"{type(e).__name__}: {e}",
            )
            return None

    def _product_rows(self, job: _ProductJob) -> dict[str, Row]:
        """The product data of each program ``job`` lacks (no lock needed)."""
        from editor_gui.plugins.project.knxproj_manufacturer import (
            read_manufacturer_bundle,
        )

        try:
            return product_rows(
                read_manufacturer_bundle(job.needed).extra_files, job.missing
            )
        except Exception as e:
            self._log.warning(
                "could not add product data to the project",
                error=f"{type(e).__name__}: {e}",
            )
            return {}

    def _run_product_sync(self, job: _ProductJob) -> None:
        rows = self._product_rows(job)
        with self._product_lock:
            self._product_results.append((job, rows))
            self._product_running = False

    @io_guarded(lambda: None)
    def take_product_data(self) -> None:
        """Store what the background sync grew (main thread, every frame), and look again when the
        project changed while it ran."""
        with self._product_lock:
            if not self._product_results and not (
                self._product_again and not self._product_running
            ):
                return
            results, self._product_results = self._product_results, []
        for job, rows in results:
            self._store_product_data(job, rows)
        with self._product_lock:
            again = self._product_again and not self._product_running
            if again:
                self._product_again = False
        if again:
            self._sync_product_data()

    def _store_product_data(self, job: _ProductJob, rows: dict[str, Row]) -> None:
        """Store what the sync of ``job`` read (under the shared lock), unless another project is
        open by now."""
        if self._pid is None or job.generation != self._load_generation:
            return
        if rows:
            try:
                self._svc.store_product_rows(self._pid, rows)
            except ProjectWriteError as e:
                # The project can still be closed, or saved somewhere else.
                self._log.warning(
                    "could not add product data to the project", error=str(e)
                )
                return
        unavailable = set(job.missing) - set(rows)
        self._unavailable_products |= unavailable
        self._log.info(
            "product data added to the project",
            programs=len(rows),
            unavailable=len(unavailable),
        )

    def _finish_product_data(self) -> None:
        """Complete a sync still due before the project closes: what a device added just before
        needs is then in the file, not only in the catalog."""
        with self._product_lock:
            results, self._product_results = self._product_results, []
            due = self._product_running or self._product_again
            self._product_again = False
        for job, rows in results:
            self._store_product_data(job, rows)
        if not due:
            return
        job = self._product_job()
        if job is not None:
            self._store_product_data(job, self._product_rows(job))

    def compact(
        self,
        progress: "ProgressCallback | None" = None,
        cancelled: Callable[[], bool] | None = None,
    ) -> "CompactResult | None":
        """Remove stored product data no device uses and compact the project file.

        Not undoable. Holds the shared lock for the whole operation; raises
        :class:`~xknxeditor.proj.CompactCancelled` when ``cancelled`` is set before the write."""
        if self._pid is None:
            return None
        with self._io_lock:
            result = self._svc.compact(self._pid, progress, cancelled)
            self._revision_cache.clear()
            self._imported_programs = None
            self._bump(structural=False)
        self._log.info(
            "project compacted",
            removed_applications=len(result.report.application_programs),
            removed_manufacturers=len(result.report.manufacturers),
            size_before=result.file_size_before,
            size_after=result.file_size_after,
        )
        return result

    # --- application update ("Update Application Program") -------------

    def _device_program(self, node_id: int) -> str | None:
        if self._pid is None:
            return None
        return self._svc.device(self._pid, node_id).hardware2program_ref_id

    @io_guarded(list)
    def application_change_targets(self, device: Device) -> "list[ProgramSummary]":
        """The other application programs of the device's hardware in the local catalog, for
        "Change Application Program": every program that loads an application and is not
        unregistered, older or newer. Cached (see _device_read): the device settings ask every
        frame."""
        return self._device_read(
            "application_change_targets",
            device.node_id,
            lambda: self._application_change_targets(device.node_id),
        )

    def _application_change_targets(self, node_id: int) -> "list[ProgramSummary]":
        current = self._device_program(node_id)
        if current is None or "_HP-" not in current:
            return []
        hardware_id = current.split("_HP-", 1)[0]
        return [
            program
            for program in self._catalog.hardware_programs(hardware_id)
            if program.id != current
            and program.application_id is not None
            and program.application_version is not None
            and program.registration_status != "Unregistered"
        ]

    @io_guarded(lambda: None)
    def local_update_target(self, device: Device) -> "ProgramSummary | None":
        """The local program "Update Application Program Version" switches to: the highest
        version of the same application whose ``ReplacesVersions`` names the current version.
        Cached (see _device_read): the device settings ask every frame."""
        if device.app is None:
            return None
        return self._device_read(
            "local_update_target",
            device.node_id,
            lambda: self._local_update_target(device),
        )

    def _local_update_target(self, device: Device) -> "ProgramSummary | None":
        assert device.app is not None
        current = device.app.program
        candidates = [
            program
            for program in self.application_change_targets(device)
            if program.application_number == current.application_number
            and current.application_version
            in self._catalog.replaces_versions(program.id)
        ]
        return max(
            candidates,
            key=lambda program: program.application_version or 0,
            default=None,
        )

    def _device_read[T](self, name: str, node_id: int, read: Callable[[], T]) -> T:
        """``read()`` for a device, cached until the project or the catalog changes: for reads
        from both that the device settings make every frame. Changing a device's application is
        an edit, importing or removing a product a catalog change."""
        stamp = (self.revision, self._catalog.generation)
        key = (name, node_id)
        hit = self._device_reads.get(key)
        if hit is not None and hit[0] == stamp:
            return cast("T", hit[1])
        value = read()
        self._device_reads[key] = (stamp, value)
        return value

    @io_guarded(lambda: None)
    def newer_application_version(self, device: Device) -> int | None:
        """The application version "Update" switches the device to, or ``None``."""
        target = self.local_update_target(device)
        return target.application_version if target is not None else None

    def update_application(self, device: Device) -> UpdateApplicationResult | None:
        """See :meth:`_update_application`; holds the IO lock so it can run on a worker."""
        with self._io_lock:
            if self._edit_blocked(device.node_id):
                return None
            return self._update_application(device)

    def _update_application(self, device: Device) -> UpdateApplicationResult | None:
        """Update ``device`` to the local application version that replaces its own ("Update
        Application Program Version"). Every parameter of the old device is matched by
        ParameterRef number and set on the new one in the old application's order, its value or,
        without one, its old default, as an edit sets it (see ``carry_values``): a value the new
        version refuses is left out and logged, one whose calculations fail is kept and logged.
        Group objects of the same size carry over by ComObjectRef number with their flags,
        priority, datapoint type and links. Returns the outcome, or ``None`` when there is no
        such version or it cannot be resolved."""
        from editor_gui.plugins.project.application_update import (
            carry_com_objects,
            carry_parameters,
            carry_values,
            in_application_order,
            module_instances,
            unstored_defaults,
            with_argument_values,
        )
        from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer

        if self._pid is None or device.app is None:
            return None
        target = self.local_update_target(device)
        if (
            target is None
            or target.application_id is None
            or target.application_version is None
        ):
            return None
        new_app = self._catalog.get_application(target.application_id)
        row = next(
            (r for r in self._svc.devices(self._pid) if r.id == device.node_id), None
        )
        if new_app is None or row is None:
            return None
        indexer = ApplicationIndexer(new_app.program)
        old_ui = device.dynamic_ui
        old_indexer = (
            old_ui.indexer
            if old_ui is not None
            else ApplicationIndexer(device.app.program)
        )
        stored_rows = in_application_order(
            [(p.ref_id, p.value) for p in row.parameters], old_indexer
        )
        parameters = carry_parameters(stored_rows, device.app.id, new_app.id, indexer)
        values = parameters.values
        stored = {ref for ref, _ in values}
        # Every parameter of the old device in the old application's order: its values and
        # the defaults of the parameters it holds none for, each as the parameter has it (a
        # module parameter that takes the value of an argument has the argument's).
        old_refs = (
            old_ui.parameter_ref_ids()
            if old_ui is not None
            else [
                ref
                for ref in old_indexer.parameter_refs
                if old_indexer.ref_owner.get(ref) is None
            ]
        )
        defaults = unstored_defaults(
            old_refs, (ref for ref, _ in stored_rows), device.app.id, old_indexer
        )
        old_values = in_application_order([*stored_rows, *defaults], old_indexer)
        if old_ui is not None:
            old_values = with_argument_values(old_values, old_ui)
        everything = carry_parameters(
            old_values, device.app.id, new_app.id, indexer
        ).values
        not_taken = 0
        probe = self._initial_device(device.name, new_app, [])
        ui = probe.dynamic_ui
        if ui is not None:

            def refused(ref: str, value: str, message: str) -> None:
                self._log.warning(
                    "application update: value not taken over",
                    device=device.node_id,
                    parameter=ref,
                    value=value,
                    reason=message,
                )

            def failed(ref: str, value: str, message: str) -> None:
                self._log.warning(
                    "application update: calculation of a value taken over failed",
                    device=device.node_id,
                    parameter=ref,
                    value=value,
                    reason=message,
                )

            carried = carry_values(
                ui,
                everything,
                stored,
                module_instances(old_refs, device.app.id, new_app.id),
                refused,
                failed,
            )
            values = carried.values
            not_taken = len(stored & carried.not_taken)
        # The change removes the binary data: what follows the parameters is made anew.
        binary_data = self._updated_binary_data(device, probe)
        probe.release_dynamic_ui()
        instances, new_objects = self._initial_rows(device.name, new_app, values)
        objects = carry_com_objects(
            row.com_objects,
            {co.id: co.object_size for co in device.com_objects},
            device.app.id,
            [(co.id, co.object_size) for co in new_objects],
            new_app.id,
        )
        step = functools.partial(
            self._svc.change_device_application,
            self._pid,
            device.node_id,
            hardware2program_ref_id=target.id,
            new_app_id=new_app.id,
            com_objects=[(co.id, None) for co in new_objects],
            module_instances=instances or None,
            parameters=values,
            com_object_data=objects.data,
            additional_addresses=new_app.facts.additional_addresses_count or 0,
            binary_data=binary_data,
        )
        if self._step_blocked(step):
            return None
        step()
        self._app_cache[target.id] = new_app
        self._bump()
        # Of the new application: calculated anew, as on the project's next open, so the device
        # stays as the update leaves it.
        self._calculate_anew({device.node_id}, now=True)
        # The values the device held that the new one took, and those it did not.
        kept = len(stored) - not_taken + objects.kept
        dropped = parameters.dropped + not_taken + objects.dropped
        self._log.info(
            "application updated",
            device=device.node_id,
            to_version=target.application_version,
            kept=kept,
            dropped=dropped,
        )
        return UpdateApplicationResult(
            new_version=target.application_version, kept=kept, dropped=dropped
        )

    def _updated_binary_data(
        self, device: Device, updated: Device
    ) -> dict[str, bytes] | None:
        """The binary data that follows the parameters of ``updated``, ``device`` after an
        application update: a SmartTouch panel's navigation data, with what only the old one
        holds."""
        from xknxeditor.vendor.smarttouch.blob import BLOB_NAME

        if not self.is_smarttouch(updated):
            return None
        navigation = self._smarttouch_blob(
            updated, self.device_binary_data(device, BLOB_NAME)
        )
        return None if navigation is None else {BLOB_NAME: navigation}

    def change_application(self, device: Device, program: "ProgramSummary") -> bool:
        """See :meth:`_change_application`; holds the IO lock so it can run on a worker."""
        with self._io_lock:
            if self._edit_blocked(device.node_id):
                return False
            return self._change_application(device, program)

    def _change_application(self, device: Device, program: "ProgramSummary") -> bool:
        """Switch ``device`` to another application program of its hardware, starting from that
        application's defaults ("Change Application Program"). Returns whether it changed."""
        if self._pid is None or device.app is None or program.application_id is None:
            return False
        new_app = self._catalog.get_application(program.application_id)
        if new_app is None:
            self._log.warning(
                "change application: application not resolvable",
                device=device.node_id,
                application=program.application_id,
            )
            return False
        module_instances, com_objects = self._initial_rows(device.name, new_app, [])
        step = functools.partial(
            self._svc.change_device_application,
            self._pid,
            device.node_id,
            hardware2program_ref_id=program.id,
            new_app_id=new_app.id,
            com_objects=[(co.id, None) for co in com_objects],
            module_instances=module_instances or None,
            additional_addresses=new_app.facts.additional_addresses_count or 0,
        )
        if self._step_blocked(step):
            return False
        step()
        self._app_cache[program.id] = new_app
        self._bump()
        # Of the new application: calculated anew, as on the project's next open.
        self._calculate_anew({device.node_id}, now=True)
        self._log.info(
            "application changed",
            device=device.node_id,
            old=device.app.id,
            new=new_app.id,
        )
        return True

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
        space_id: int | None = None,
        no_address: bool = False,
        unassigned: bool = False,
    ) -> int | None:
        """Add a device. A device that supports KNX Data Secure is commissioned securely by
        default when the project has a password (``secure_commissioning`` ``None``); ``True``
        activates it (the project needs a password, ``ProjectPasswordRequired`` otherwise),
        ``False`` adds it commissioned in the clear. The device gets the additional individual
        addresses its application has (its tunnelling addresses), the highest free ones of the
        line, unless ``with_additional_addresses`` is off; when the line has too few free, it is
        added without them. A device added to the space ``space_id`` goes on the space's Current
        Line when no ``segment_id`` is given, in the same undo step. Without ``address`` it gets
        the next free one of the line, none with ``no_address``; ``unassigned`` adds it on no
        line. Raises ``MediumError`` when the device's hardware does not support the medium of
        the segment. ``app`` is ``None`` for a product without an application program (e.g. a
        power supply): the device has its name and address only."""
        if self._pid is None:
            return None
        if app is None or not app.facts.is_secure_enabled:
            secure_commissioning = False
        elif secure_commissioning is None:
            secure_commissioning = self.project_password is not None
        product = product or DeviceProduct()
        if unassigned:
            segment_id, address, no_address = None, None, True
        else:
            if segment_id is None and space_id is not None:
                segment_id = self._svc.current_line_segment(self._pid, space_id)
            if segment_id is None:
                segment_id = self._default_device_segment_id()
            self.check_device_medium(
                hardware2program_ref_id,
                segment_id,
                name or product.product_name or (app.name if app is not None else ""),
            )
        if address is None and not no_address and segment_id is not None:
            # Assign the next free individual address on the target line (standard behaviour), instead of
            # leaving the device address-less. Editable afterwards in Configure. If the line is full,
            # fall back to no address rather than failing the add.
            try:
                address = self._svc.next_free_individual_address_for_segment(
                    self._pid, segment_id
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
                space_id=space_id,
            )

        additional = (
            app.facts.additional_addresses_count or 0
            if app is not None and with_additional_addresses and address is not None
            else 0
        )

        def add_with_addresses() -> int | None:
            try:
                return add(additional)
            except AdditionalAddressError as exc:
                self._log.warning(
                    "device added without its additional addresses",
                    count=additional,
                    error=str(exc),
                )
                return add(0)

        # A new coupler can be the Security Proxy of the devices already on its line.
        device_id = self._checked_steps(add_with_addresses, None)
        if device_id is None:
            return None
        if secure_commissioning and app is not None:
            self._ensure_ip_secrets(device_id, app, hardware2program_ref_id)
        if hardware2program_ref_id is not None and app is not None:
            self._app_cache[hardware2program_ref_id] = app
        self._bump()
        return device_id

    def set_param(self, device: Device, param_id: str, value: str) -> None:
        """A user edit of one parameter; raises ``ValueError`` when it is rejected."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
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
            device.param_errors[param_id] = _rejection_text(exc)
            device.param_inputs[param_id] = value
            raise
        device.param_errors.pop(param_id, None)
        device.param_inputs.pop(param_id, None)
        self._retry_rejected_inputs(device)
        self._log_param_tree(device, param_id)

    def set_param_in_channels(
        self, device: Device, param_id: str, value: str
    ) -> list[str]:
        """Set a GUI field across its channels and retain per-field rejection feedback."""
        _, applied, rejected = self.edit_param_in_channels(
            device, param_id, value, self.set_param, self.set_param
        )
        for target, error in rejected:
            self._log.warning(
                "parameter change in another channel rejected",
                device=device.node_id,
                param=target,
                error=error,
            )
        return applied

    def edit_param_in_channels[PrimaryResult](
        self,
        device: Device,
        param_id: str,
        value: str,
        edit_primary: Callable[[Device, str, str], PrimaryResult],
        edit_peer: Callable[[Device, str, str], None],
    ) -> tuple[PrimaryResult, list[str], list[tuple[str, str]]]:
        """Edit the primary field and its original peers in one undo step.

        Return the primary result, successfully edited peer IDs and rejected peer messages.
        A primary failure or a native confirmation request aborts the whole operation.
        """
        from editor_gui.native_pages import NativeConfirmationRequired

        targets = channel_apply_targets(device.get_ui(), param_id)
        applied: list[str] = []
        rejected: list[tuple[str, str]] = []
        with self.one_undo_step(atomic=True):
            result = edit_primary(device, param_id, value)
            for target in targets:
                # A change of the com-object set rebuilds the device.
                current = self.find_device_by_node_id(device.node_id) or device
                try:
                    edit_peer(current, target, value)
                except NativeConfirmationRequired:
                    raise
                except ValueError as exc:
                    rejected.append((target, str(exc)))
                else:
                    applied.append(target)
        return result, applied, rejected

    def _retry_rejected_inputs(self, device: Device) -> None:
        """Submit the inputs still shown in rejected fields again, as after every edit."""
        for ref_id, value in list(device.param_inputs.items()):
            try:
                self.edit_params(device, [(ref_id, value)], mode="edit")
            except ValueError as exc:
                device.param_errors[ref_id] = _rejection_text(exc)
                continue
            device.param_errors.pop(ref_id, None)
            device.param_inputs.pop(ref_id, None)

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
    ) -> "ChangeSet":
        """Apply parameter edits to a live device and persist them, including calculated values
        and the com-object changes they cause, as one undo step."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return {}
        old_active = (
            device.active_parameter_driven_com_object_ref_ids()
            if self._co_reconcile_enabled
            else set[str]()
        )
        if mode == "raw":
            changes: ChangeSet = {
                ref_id: (device.get_param_value(ref_id), value)
                for ref_id, value in edits
            }
            device.apply_param_values(dict(edits))
        else:
            changes = device.change_param_values(
                edits, validate=mode == "edit", skip_invalid=skip_invalid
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
            self._persist_param_changes(device, changes, old_active, label=label)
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
    ) -> None:
        """Store values a running parameter script already applied to its locked device.

        ``generation`` is the project identity captured when the operation started; a mismatch means
        the project was closed or replaced while the operation ran, so the write is dropped rather
        than applied to the wrong project."""
        if generation is not None and generation != self._generation:
            self._log.warning(
                "dropping script changes for a project that is no longer open",
                node_id=node_id,
            )
            return
        values = [(ref, new) for ref, (_, new) in changes.items() if new is not None]
        if self._pid is None or not values:
            return
        device = self.find_device_by_node_id(node_id)
        self._svc.set_parameters(
            self._pid,
            node_id,
            values,
            label=label,
            binary_data=self._synced_binary_data(device, dict(values))
            if device
            else None,
        )
        self._bump(structural=False)

    def finish_script_changes(
        self, node_id: int, old_active: set[str], *, generation: int | None = None
    ) -> None:
        """After a parameter script: reconcile com-objects and rebuild the device from the project."""
        if generation is not None and generation != self._generation:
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
    ) -> None:
        device.last_lost_links = []
        values = [(ref, new) for ref, (_, new) in changes.items() if new is not None]
        if self._pid is None or (not values and not binary_data) or device.app is None:
            return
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
        )
        # A group object that goes takes its links with it, also from the tables of others.
        if target is not None and (reason := self._step_conflict(step)):
            raise ValueError(reason)
        if target is not None:
            device.last_lost_links = self._removed_links(device, target)
        step()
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

    def set_param_on_matching(self, device: Device, param_id: str, value: str) -> int:
        """Set a parameter on every device running the same application (multi-fill).

        Same-application devices share parameter ref-ids (they come from the one application
        program), so the same ``param_id`` applies. Returns how many devices were changed."""
        if self._pid is None:
            return 0
        app_id = getattr(device.app, "id", None)
        targets = [
            d.node_id for d in self.devices if getattr(d.app, "id", None) == app_id
        ]
        return self.set_param_on_selected(targets, param_id, value)

    def set_param_on_selected(
        self, node_ids: list[int], param_id: str, value: str
    ) -> int:
        """Set a parameter on each of the given devices (multi-device edit over a chosen
        subset). Same as :meth:`set_param` per device; returns how many were changed."""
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
        """Check both fields before writing either so a conflict leaves no partial edit."""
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
        step()
        self._bump()

    def clone_device(
        self,
        node_id: int,
        count: int = 1,
        *,
        include_params: bool = True,
        include_links: bool = False,
    ) -> list[int]:
        """Create ``count`` copies of a device.

        Copies keep the source product/application; parameter values are carried over when
        ``include_params`` (default), and group-address links when ``include_links``. The individual
        address is left unset (the copies land in the first segment) so the user assigns fresh
        addresses. Returns the new device node ids."""
        if self._pid is None:
            return []
        row = next((r for r in self._svc.devices(self._pid) if r.id == node_id), None)
        if row is None:
            return []
        app = self._resolve_app(
            row.hardware2program_ref_id, row.application_program_ref_id
        )
        if app is None:
            self._log.warning("cannot clone: application not resolved", device=node_id)
            return []
        params = (
            [(p.ref_id, p.value) for p in row.parameters] if include_params else None
        )
        source = self.find_device_by_node_id(node_id) if include_links else None
        source_links = self._capture_links(source) if source is not None else []
        secure = self._svc.secure_commissioning(self._pid, node_id)
        created: list[int] = []
        for i in range(max(1, count)):
            suffix = " (copy)" if count == 1 else f" (copy {i + 1})"
            new_id = self.add_device(
                row.product_ref_id,
                row.hardware2program_ref_id,
                f"{row.name}{suffix}" if row.name else "",
                app,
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
            )
            if new_id is not None:
                if source_links:
                    new_dev = self.find_device_by_node_id(new_id)
                    if new_dev is not None:
                        self._apply_links(new_dev, source_links, replace_matching=False)
                created.append(new_id)
        self._log.info("device cloned", source=node_id, copies=len(created))
        return created

    def copy_device_config(self, node_id: int) -> DeviceConfigClipboard | None:
        """Snapshot a device's parameter values and group-address links for pasting onto another
        device of the same application."""
        if self._pid is None:
            return None
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return None
        app_id = getattr(device.app, "id", None)
        if not app_id:
            return None
        row = next((r for r in self._svc.devices(self._pid) if r.id == node_id), None)
        params = [(p.ref_id, p.value) for p in row.parameters] if row else []
        return DeviceConfigClipboard(
            app_id=app_id,
            source_label=device.name or getattr(device.app, "name", "") or "",
            params=params,
            links=self._capture_links(device),
            addin_data=tuple(
                (r.app_id, r.suffix, r.data, r.metadata_xml) for r in row.addin_data
            )
            if row
            else (),
        )

    def paste_device_config(
        self,
        node_id: int,
        clip: DeviceConfigClipboard,
        *,
        include_params: bool = True,
        include_links: bool = True,
    ) -> tuple[bool, int, int]:
        """Apply a copied configuration onto a device running the same application. Returns
        (ok, params_changed, links_mapped); ``ok`` is False when the target's application differs."""
        if self._pid is None or self._edit_blocked(node_id):
            return (False, 0, 0)
        device = self.find_device_by_node_id(node_id)
        if device is None or getattr(device.app, "id", None) != clip.app_id:
            return (False, 0, 0)
        with self.one_undo_step():
            params_changed = (
                self._apply_params(node_id, clip.params) if include_params else 0
            )
            links_mapped = 0
            if include_links:
                device = self.find_device_by_node_id(node_id)
                if device is not None:
                    links_mapped = self._apply_links(
                        device, clip.links, replace_matching=True
                    )
            if include_params:
                row = next(r for r in self._svc.devices(self._pid) if r.id == node_id)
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
                        self._pid,
                        node_id,
                        app_id,
                        entries,
                        metadata={
                            key: xml
                            for app, key, _, xml in clip.addin_data
                            if app == app_id
                        },
                    )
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
            for ga_id, is_sending in gas:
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
            with self.one_undo_step(atomic=True, structural=False):
                for assignment in self.get_links_for_com_object(com_object_id):
                    self.unlink_com_object_from_ga(assignment.id)
                if self.get_links_for_com_object(com_object_id):
                    raise Refused
                for ga_id, is_sending in links:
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
        not, and values the device rejects are skipped. Returns the number of values changed."""
        device = self.find_device_by_node_id(node_id)
        if device is None:
            return 0
        edits = [
            (ref, value)
            for ref, value in params
            if device.get_param_value(ref) != value
        ]
        changes = self.edit_params(device, edits, mode="transfer", skip_invalid=True)
        return sum(1 for ref, _ in edits if ref in changes)

    def set_device_individual_address(
        self, node_id: int, old_address: str, new_address: str
    ) -> bool:
        """Persist a new individual address. Returns ``True`` on success, ``False`` when rejected
        (e.g. the address is already used) so the caller can avoid mutating its live device object
        with an address the project never accepted. Raises ``MediumError`` when the address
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
        if self._step_blocked(step):
            return False
        try:
            step()
        except (KeyError, ValueError) as e:
            self._log.warning(
                "could not set individual address", address=new_address, error=str(e)
            )
            return False
        self._bump()
        return True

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
        target = _object_history_target(device, co)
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
        if self._step_blocked(step) or not step():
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
            self._pid, co.db_id, token, target=_object_history_target(device, co)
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
        target = _object_history_target(device, co)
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
            self._pid, co.db_id, normalized, target=_object_history_target(device, co)
        ):
            return
        co.description = normalized or ""
        device.edited_in_place = True
        self._bump(structural=False)

    def _find_com_object_row(self, co_db_id: int) -> Any | None:
        """The core ComObject ORM row for ``co_db_id`` (to rebuild its instance-ref overrides)."""
        if self._pid is None:
            return None
        for d in self._svc.devices(self._pid):
            for c in d.com_objects:
                if c.id == co_db_id:
                    return c
        return None

    def create_area(
        self, area_number: int, name: str = "", medium_type: str | None = None
    ) -> int | None:
        """A new area; with ``medium_type`` also its main line of that medium (one undo
        step). Raises ``ValueError`` for a number in use, ``MediumError`` for a medium the
        rules refuse."""
        if self._pid is None:
            return None
        area_id = self._svc.create_area(
            self._pid, _INSTALLATION, area_number, name, medium_type=medium_type
        )
        self._bump()
        return area_id

    def new_line_media(self, area_number: int, line_number: int) -> list[str]:
        """The media a new line ``line_number`` of the area ``area_number`` can have (line 0
        of an area not there yet: a new area's main line)."""
        if self._pid is None:
            return []
        return self._svc.new_line_media(
            self._pid, _INSTALLATION, area_number, line_number
        )

    def remove_area(self, area_id: int, area_number: int = 0, name: str = "") -> None:
        if self._topology_blocked("area", area_id, changes_addresses=True):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_area, self._pid, area_id)
        if self._step_blocked(step):
            return
        step()
        self._bump()

    def rename_area(self, area_id: int, old_name: str, new_name: str) -> None:
        if self._pid is None or old_name == new_name:
            return
        self._svc.rename_area(self._pid, area_id, new_name)
        self._bump()

    def create_line(
        self,
        area_id: int,
        line_number: int,
        name: str = "",
        medium_type: str | None = None,
    ) -> int | None:
        """A new line of ``medium_type`` (by default the one a new line there gets); one undo
        step. Raises ``ValueError`` for a number in use, ``MediumError`` for a medium the rules
        refuse."""
        if self._pid is None:
            return None
        line_id = self._svc.create_line(
            self._pid, area_id, line_number, name, medium_type=medium_type
        )
        self._bump()
        return line_id

    def remove_line(
        self, line_id: int, area_id: int = 0, line_number: int = 0, name: str = ""
    ) -> None:
        if self._topology_blocked("line", line_id, changes_addresses=True):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_line, self._pid, line_id)
        if self._step_blocked(step):
            return
        step()
        self._bump()

    def rename_line(self, line_id: int, old_name: str, new_name: str) -> None:
        if self._pid is None or old_name == new_name:
            return
        self._svc.rename_line(self._pid, line_id, new_name)
        self._bump()

    @io_guarded(dict)
    @revision_cached
    def device_segments(self) -> dict[int, int]:
        """Every device's segment: ``node id -> segment id``."""
        if self._pid is None:
            return {}
        return self._svc.device_segments(self._pid)

    def device_rf_domain_address(self, device: Device) -> bytes | None:
        """The domain address of the KNX RF line or segment ``device`` is on, as its 6 octets;
        ``None`` on any other medium or without a domain address. A sub-segment without one of its
        own has its RF line's."""
        segment_id = self.device_segments().get(device.node_id)
        if segment_id is None:
            return None
        self._ensure_topology_cache()
        for lines in (self._lines_cache or {}).values():
            for line in lines:
                if line.main_segment_id == segment_id:
                    medium, domain = line.medium_type, line.domain_address
                else:
                    segment = next(
                        (s for s in line.segments if s.id == segment_id), None
                    )
                    if segment is None:
                        continue
                    medium, domain = segment.medium_type, segment.domain_address
                    if domain is None and line.medium_type == MEDIUM_RF:
                        domain = line.domain_address
                if medium != MEDIUM_RF or domain is None:
                    return None
                return domain.to_bytes(6, "big")
        return None

    def route_couplers(self) -> list[RouteCoupler]:
        """The couplers frames to a device can pass, as the project has them: every device at
        a line's coupler address ``a.l.0`` (between the area's main line and the line) and at
        an area's ``a.0.0`` (between the backbone and the main line), with the medium of its
        primary side, of its secondary side, whether a download makes it block point-to-point
        and broadcast messages (see :meth:`download_routing_blocking`), and what its product
        supports (see :class:`RouteCoupler`)."""
        if self._pid is None:
            return []
        self._ensure_topology_cache()
        areas = {area.id: area.area_number for area in self._areas_cache or []}
        media: dict[tuple[int, int], str] = {}
        for area_id, lines in (self._lines_cache or {}).items():
            for line in lines:
                media[(areas.get(area_id, 0), line.line_number)] = line.medium_type
        nodes: dict[str, int] = {}
        for node_id, segment_id in self.device_segments().items():
            address = self._device_address(node_id, segment_id)
            if address is not None:
                nodes.setdefault(address, node_id)
        couplers: list[RouteCoupler] = []
        for (area, line), medium in sorted(media.items()):
            if line:
                address = f"{area}.{line}.0"
                primary = media.get((area, 0), MEDIUM_TP)
            elif area:
                address = f"{area}.0.0"
                primary = media.get((0, 0), MEDIUM_TP)
            else:
                continue
            node_id = nodes.get(address)
            if node_id is None:
                continue
            device = self.find_device_by_node_id(node_id)
            blocking = device is not None and bool(
                self.download_routing_blocking(device)
            )
            options = _program_options(device)
            tx, _rx = self._rf_capabilities(node_id)
            couplers.append(
                RouteCoupler(
                    address,
                    primary,
                    medium,
                    blocking,
                    ip_system_broadcast=bool(
                        options is not None and options.supports_ip_system_broadcast
                    ),
                    secure_system_broadcast=bool(
                        device is not None
                        and device.app is not None
                        and device.app.facts.is_secure_enabled
                    ),
                    rf_multi=tx not in (None, "Ready"),
                )
            )
        return couplers

    def _rf_capabilities(self, node_id: int) -> tuple[str | None, str | None]:
        """The RFTxCapabilities and RFRxCapabilities of the device's hardware program."""
        assert self._pid is not None
        try:
            ref = self._svc.device(self._pid, node_id).hardware2program_ref_id
        except KeyError:
            return None, None
        if not ref:
            return None, None
        return self._catalog.rf_capabilities(ref)

    def rf_device_modes(self) -> dict[str, str]:
        """The project's KNX RF Multi devices (whose hardware program's RF capabilities are
        not Ready), by individual address, with the RF mode a media coupler uses towards them:
        ``MultiFast`` for one that receives fast or slow, else ``Ready``."""
        if self._pid is None:
            return {}
        modes: dict[str, str] = {}
        for node_id, segment_id in self.device_segments().items():
            tx, rx = self._rf_capabilities(node_id)
            if tx in (None, "Ready") and rx in (None, "Ready"):
                continue
            address = self._device_address(node_id, segment_id)
            if address is None:
                continue
            modes[address] = "MultiFast" if rx in ("ReadyFast", "Slow") else "Ready"
        return modes

    def device_ip_domain_address(self, device: Device) -> tuple[bytes | None, bool]:
        """The domain address a KNX IP device gets by serial number with its individual
        address, and whether it takes the commissioning as system broadcasts. The domain
        address is the installation's routing multicast address, with the backbone key when
        the device supports KNX IP Secure and the installation routes secured; ``None`` for a
        device that is no IP device or whose IP configuration is not set by the tool."""
        import ipaddress

        from xknxeditor.download.ip_config import DEFAULT_ROUTING_MULTICAST_ADDRESS
        from xknxeditor.download.rf_commissioning import ip_domain_address

        if self._pid is None or device.app is None:
            return None, False
        try:
            ref = self._svc.device(self._pid, device.node_id).hardware2program_ref_id
        except KeyError:
            return None, False
        facts = device.app.facts
        mask = str(facts.mask_version or "")
        if not ref or not (
            self._catalog.hardware_is_ip_enabled(ref)
            or mask.startswith("MV-5")
            or mask == "MV-091A"
        ):
            return None, False
        if self._catalog.ip_config(ref) == "Custom":
            return None, False
        options = _program_options(device)
        secure = facts.is_secure_enabled
        system_broadcast = secure or bool(
            options is not None and options.supports_ip_system_broadcast
        )
        installation = self._svc.installation_attributes(self._pid)
        text = installation.get("IPRoutingMulticastAddress") or (
            DEFAULT_ROUTING_MULTICAST_ADDRESS
        )
        try:
            multicast = ipaddress.IPv4Address(text).packed
        except ValueError:
            return None, False
        backbone = self.secure_backbone() if secure else None
        key = backbone[0] if backbone is not None else None
        return ip_domain_address(multicast, key), system_broadcast

    def serial_number_known(self, device: Device) -> bool:
        """Whether the serial number stored for ``device`` is known to be its own: a KNX IP
        device with KNX IP Secure that was downloaded securely (it uses its Tool Key). Its address
        then goes to it by serial number without looking for a device in programming mode first."""
        if device.app is None or not device.app.facts.is_secure_enabled:
            return False
        if self.device_ip_domain_address(device)[0] is None:
            return False
        keys = self.device_keys(device)
        return keys is not None and keys.loaded_tool_key is not None

    def _line_of_segment(self, segment_id: int | None) -> tuple[int, _Line] | None:
        """The area number and the line of the segment ``segment_id``."""
        if segment_id is None:
            return None
        self._ensure_topology_cache()
        areas = {area.id: area.area_number for area in self._areas_cache or []}
        for area_id, lines in (self._lines_cache or {}).items():
            for line in lines:
                if segment_id == line.main_segment_id or any(
                    s.id == segment_id for s in line.segments
                ):
                    return areas.get(area_id, 0), line
        return None

    def _device_address(self, node_id: int, segment_id: int | None) -> str | None:
        """The individual address of the device ``node_id`` on ``segment_id``."""
        found = self._line_of_segment(segment_id)
        if found is None or self._pid is None:
            return None
        number = self._svc.device_placement(self._pid, node_id).address
        if number is None:
            return None
        return f"{found[0]}.{found[1].line_number}.{number}"

    def find_line(self, line_id: int) -> _Line | None:
        """The line ``line_id`` with its medium and its sub-segments."""
        found = self.find_topology("line", line_id)
        return found if isinstance(found, _Line) else None

    def find_segment(self, segment_id: int) -> _Segment | None:
        """The sub-segment ``segment_id`` (a line's main segment is the line itself)."""
        self._ensure_topology_cache()
        return next(
            (
                segment
                for lines in (self._lines_cache or {}).values()
                for line in lines
                for segment in line.segments
                if segment.id == segment_id
            ),
            None,
        )

    def add_segment(
        self, line_id: int, name: str | None = None, medium_type: str | None = None
    ) -> int | None:
        """A new sub-segment of the line, of ``medium_type`` (by default the medium a line
        gives a new one); undoable. Raises ``MediumError`` when the line allows none."""
        if self._pid is None:
            return None
        segment_id = self._svc.add_segment(
            self._pid,
            line_id,
            medium_type=medium_type,
            name=name or "",
        )
        self._bump()
        return segment_id

    def remove_segment(self, segment_id: int) -> None:
        """Remove a sub-segment and its devices; undoable."""
        if self._topology_blocked("segment", segment_id, changes_addresses=True):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_segment, self._pid, segment_id)
        if self._step_blocked(step):
            return
        step()
        self._bump()

    def rename_segment(self, segment_id: int, name: str) -> None:
        segment = self.find_segment(segment_id)
        if self._pid is None or segment is None or segment.name == name:
            return
        self._svc.rename_segment(self._pid, segment_id, name)
        self._bump()

    def set_line_medium(self, line_id: int, medium_type: str) -> None:
        """Change a line's medium (its main segment's); undoable. Raises ``MediumError`` when
        the line holds devices or its segments do not allow it."""
        if self._topology_blocked("line", line_id):
            return
        line = self.find_line(line_id)
        if self._pid is None or line is None or line.medium_type == medium_type:
            return
        couplers, ip_routers = self._device_roles()
        self._svc.set_line_medium(
            self._pid,
            line_id,
            medium_type,
            couplers=couplers,
            ip_routers=ip_routers,
            line_names=self._line_names(),
        )
        self._bump()

    def _device_roles(self) -> tuple[set[int], set[int]]:
        """The devices whose hardware is a coupler, and those that are KNXnet/IP routers (by
        their application's mask version), as the catalog knows them."""
        programs = self._svc.device_programs(cast(str, self._pid))
        roles = self._catalog.program_roles(sorted(set(programs.values())))
        couplers = {d for d, p in programs.items() if p in roles and roles[p][0]}
        ip_routers = {
            d
            for d, p in programs.items()
            if p in roles and roles[p][1] in IP_ROUTER_MASKS
        }
        return couplers, ip_routers

    def _line_couplers(self) -> set[int]:
        """The devices whose hardware is a coupler but no segment coupler: a change of their
        individual address takes their group communication's downloaded state too."""
        if self._pid is None:
            return set()
        couplers, _ip_routers = self._device_roles()
        programs = self._svc.device_programs(self._pid)
        return {
            d
            for d in couplers
            if "SegmentCoupler" not in self._catalog.coupler_capabilities(programs[d])
        }

    @io_guarded(lambda: (dict[int, BusLoad](), dict[int, BusLoad]()))
    @revision_cached
    def bus_loads(self) -> "tuple[dict[int, BusLoad], dict[int, BusLoad]]":
        """The devices and the bus current of every line and every segment (by line id and by
        segment id), with the hardware the catalog knows."""
        if self._pid is None:
            return {}, {}
        return self._svc.bus_loads(self._pid, self._hardware())

    def _hardware(self) -> "dict[str, Hardware]":
        """What the catalog tells about the hardware of the project's devices, by program."""
        programs = self._svc.device_programs(cast(str, self._pid))
        power = self._catalog.program_power(sorted(set(programs.values())))
        return {
            program: Hardware(current, power_supply, coupler)
            for program, (current, power_supply, coupler) in power.items()
        }

    def bus_load_texts(self, kind: str, element_id: int) -> tuple[int, str] | None:
        """The number of devices and the bus current of a line, a segment, an area's main line
        or the backbone, as their details show them; None for other elements."""
        lines, segments = self.bus_loads()
        if kind == "segment":
            load = segments.get(element_id)
        elif kind in ("area", "backbone"):
            main = self._main_line(element_id)
            load = lines.get(main.id) if main is not None else None
        elif kind == "line":
            load = lines.get(element_id)
        else:
            return None
        if load is None:
            return None
        return load.devices, current_text(
            load.current, load.estimated, S.BUS_CURRENT_ESTIMATED
        )

    def device_bus_current_text(self, node_id: int) -> str:
        """A device's own bus current as its details show it: its hardware's, else the
        estimate it needs on its line; "-" for neither."""
        if self._pid is None:
            return "-"
        try:
            program = self._svc.device_placement(
                self._pid, node_id
            ).hardware2program_ref_id
            power = self._catalog.program_power([program]) if program else {}
            row = power.get(program or "")
            value, estimated = self._svc.device_bus_current(
                self._pid, node_id, Hardware(*row) if row is not None else None
            )
        except KeyError:
            return "-"
        return current_text(value, estimated, S.BUS_CURRENT_ESTIMATED)

    def _line_names(self) -> dict[int, str]:
        """Every line's name as the tree shows it ("IP main line" for an unnamed main line)."""
        return {
            line.id: line_display_name(area.area_number, line)
            for area in self.get_areas()
            for line in self.get_lines(area.id)
        }

    def set_segment_medium(self, segment_id: int, medium_type: str) -> None:
        """Change a sub-segment's medium; undoable. Raises ``MediumError`` when it holds devices
        or its line does not allow it."""
        if self._topology_blocked("segment", segment_id):
            return
        segment = self.find_segment(segment_id)
        if self._pid is None or segment is None or segment.medium_type == medium_type:
            return
        couplers, ip_routers = self._device_roles()
        self._svc.set_segment_medium(
            self._pid,
            segment_id,
            medium_type,
            couplers=couplers,
            ip_routers=ip_routers,
            line_names=self._line_names(),
        )
        self._bump()

    def segment_medium(self, segment_id: int) -> tuple[str, bool] | None:
        """A segment's medium and whether it is its line's main segment; None for no such
        segment."""
        self._ensure_topology_cache()
        for lines in (self._lines_cache or {}).values():
            for line in lines:
                if line.main_segment_id == segment_id:
                    return line.medium_type, True
                for segment in line.segments:
                    if segment.id == segment_id:
                        return segment.medium_type, False
        return None

    def _coupler_device(
        self, hardware2program_ref_id: str | None
    ) -> CouplerDevice | None:
        """What the coupler rules need of a device's hardware program; None for a device that
        is neither a coupler nor a KNXnet/IP router (or one the catalog lacks)."""
        if not hardware2program_ref_id:
            return None
        profile = self._catalog.program_media(hardware2program_ref_id)
        roles = self._catalog.program_roles([hardware2program_ref_id]).get(
            hardware2program_ref_id
        )
        if profile is None or roles is None:
            return None
        is_coupler, mask = roles
        if not is_coupler and mask not in IP_ROUTER_MASKS:
            return None
        capabilities = self._catalog.coupler_capabilities(hardware2program_ref_id)
        return CouplerDevice(
            media=frozenset(profile[0]),
            mask=mask,
            is_coupler=is_coupler,
            segment_coupler="SegmentCoupler" in capabilities,
            ip_router=is_coupler
            and self._catalog.hardware_is_ip_enabled(hardware2program_ref_id)
            and self._catalog.ip_config(hardware2program_ref_id) != "Custom",
        )

    def _coupler_of(
        self, node_id: int, hardware2program_ref_id: str | None
    ) -> tuple[CouplerDevice, str] | None:
        """A device's coupler data and name for the coupler rules (see ``CouplerOf``)."""
        device = self._coupler_device(hardware2program_ref_id)
        if device is None:
            return None
        found = self.find_device_by_node_id(node_id)
        return device, device_label(found) if found is not None else str(node_id)

    def move_line(self, line_id: int, area_id: int) -> str | None:
        """Put a sub line into another area ("Move to"), one undo step: it keeps its number when
        that is free there, else gets the lowest free one; its devices keep their device
        numbers. The reason it cannot be, or None."""
        if self._topology_blocked("line", line_id, changes_addresses=True):
            return
        if self._pid is None:
            return None
        _couplers, ip_routers = self._device_roles()
        try:
            step = functools.partial(
                self._svc.move_line,
                self._pid,
                line_id,
                area_id,
                coupler_of=self._coupler_of,
                ip_routers=ip_routers,
                line_names=self._line_names(),
                couplers=self._line_couplers(),
            )
            if self._step_blocked(step):
                return None
            step()
        except MediumError as error:
            return medium_error_text(error)
        except KeyError as error:
            return str(error.args[0])
        self._bump()
        return None

    def move_segment(self, segment_id: int, line_id: int) -> str | None:
        """Put a sub-segment onto another line ("Move to"), one undo step: it gets the line's
        lowest free segment number, its devices keep their numbers unless one is taken there.
        The reason it cannot be, or None."""
        if self._topology_blocked("segment", segment_id, changes_addresses=True):
            return
        if self._pid is None:
            return None
        _couplers, ip_routers = self._device_roles()
        try:
            step = functools.partial(
                self._svc.move_segment,
                self._pid,
                segment_id,
                line_id,
                coupler_of=self._coupler_of,
                ip_routers=ip_routers,
                line_names=self._line_names(),
                couplers=self._line_couplers(),
            )
            if self._step_blocked(step):
                return None
            step()
        except MediumError as error:
            return medium_error_text(error)
        except AdditionalAddressError as error:
            return additional_address_error_text(error)
        except KeyError as error:
            return str(error.args[0])
        self._bump()
        return None

    def check_device_medium(
        self,
        hardware2program_ref_id: str | None,
        segment_id: int,
        label: str,
        *,
        moving: Collection[int] = (),
        check_couplers: bool = True,
    ) -> None:
        """Raise a ``MediumError`` naming the device ``label`` when it may not go to the segment:
        a coupler or KNXnet/IP router by the rules of ``coupler_rules`` (unless not
        ``check_couplers``; ``moving`` are the devices being moved there), any other device when
        its hardware does not support the segment's medium. A device whose hardware the catalog
        lacks or lists without media is not checked."""
        if not hardware2program_ref_id:
            return
        profile = self._catalog.program_media(hardware2program_ref_id)
        target = self.segment_medium(segment_id)
        if profile is None or target is None:
            return
        media, coupler = profile
        medium, main = target
        device = (
            self._coupler_device(hardware2program_ref_id) if check_couplers else None
        )
        if device is not None and self._pid is not None:
            _couplers, ip_routers = self._device_roles()
            self._svc.check_coupler(
                self._pid,
                segment_id,
                device,
                label,
                ip_routers=ip_routers,
                moving=moving,
                line_names=self._line_names(),
            )
        if coupler or not media or device_fits(medium, media):
            return
        raise MediumError(
            "device_line_medium" if main else "device_segment_medium", device=label
        )

    def _check_line_medium(self, node_id: int, address: str) -> None:
        """Raise a ``MediumError`` when the individual address ``address`` moves the device to
        another line, onto a main segment whose medium its hardware does not support."""
        try:
            area_number, line_number, _device = parse_ia(address)
            placement = self._svc.device_placement(cast(str, self._pid), node_id)
        except (KeyError, ValueError):
            return
        area = next((a for a in self.get_areas() if a.area_number == area_number), None)
        line = next(
            (
                ln
                for ln in (self.get_lines(area.id) if area is not None else [])
                if ln.line_number == line_number
            ),
            None,
        )
        if line is None or line.id == placement.line_id or line.main_segment_id is None:
            return
        device = self.find_device_by_node_id(node_id)
        self.check_device_medium(
            placement.hardware2program_ref_id,
            line.main_segment_id,
            device_label(device) if device is not None else address,
            check_couplers=False,
        )

    def unlink_device(self, node_id: int) -> None:
        """Take a device off its line ("Unlink"): it is on no line then, without an individual
        address. Undoable; nothing for a device on no line."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        step = functools.partial(
            self._svc.unlink_device,
            self._pid,
            node_id,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step):
            return
        step()
        self._bump()

    def park_device(self, node_id: int) -> None:
        """Clear a device's device number ("Park"): it stays on its line ("1.5.-"). Undoable;
        nothing for a device without one."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        step = functools.partial(
            self._svc.park_device, self._pid, node_id, couplers=self._line_couplers()
        )
        if self._step_blocked(step):
            return
        step()
        self._bump()

    @io_guarded(dict)
    @revision_cached
    def device_lines(self) -> dict[int, str]:
        """The line of every device on one, as its individual address starts: ``node id ->
        "1.5"``; a device without a device number shows as "1.5.-"."""
        place: dict[int, str] = {}
        for area in self.get_areas():
            for line in self.get_lines(area.id):
                text = f"{area.area_number}.{line.line_number}"
                for segment_id in (
                    line.main_segment_id,
                    *(s.id for s in line.segments),
                ):
                    if segment_id is not None:
                        place[segment_id] = text
        return {
            node_id: place[segment_id]
            for node_id, segment_id in self.device_segments().items()
            if segment_id in place
        }

    def parked_address(self, node_id: int) -> str:
        """Its line's address with "-" ("1.5.-") for a device on a line, "" on no line: what
        shows for it while it has no device number."""
        line = self.device_lines().get(node_id)
        return f"{line}.-" if line is not None else ""

    def move_device_to_segment(self, node_id: int, segment_id: int) -> None:
        """Move a device to a segment: within its line it keeps its address, into another line
        it gets that line's lowest free one. Undoable. Raises ``MediumError`` when the device's
        hardware does not support the segment's medium, ``ValueError`` when the line is full."""
        if self._pid is None or self._address_change_blocked(node_id):
            return
        placement = self._svc.device_placement(self._pid, node_id)
        if placement.segment_id == segment_id:
            return
        device = self.find_device_by_node_id(node_id)
        label = device_label(device) if device is not None else str(node_id)
        self.check_device_medium(
            placement.hardware2program_ref_id, segment_id, label, moving={node_id}
        )
        target_line = next(
            (
                line
                for lines in (self._lines_cache or {}).values()
                for line in lines
                if line.main_segment_id == segment_id
                or any(s.id == segment_id for s in line.segments)
            ),
            None,
        )
        if target_line is None:
            raise ValueError(f"no segment with id {segment_id}")
        address = (
            placement.address
            if target_line.id == placement.line_id
            else self._svc.next_free_individual_address(self._pid, target_line.id)
        )
        step = functools.partial(
            self._svc.move_device,
            self._pid,
            node_id,
            segment_id,
            address,
            couplers=self._line_couplers(),
        )
        if self._step_blocked(step):
            return
        step()
        self._bump()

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
        address or when another group address already uses it."""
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
            self._svc.set_group_address_address, self._pid, ga_id, value
        )
        if self._step_blocked(step):
            return False
        try:
            with self._native_group_edit():
                step()
        except ValueError:
            return False
        self._bump(structural=True)
        return True

    def move_group_address(self, ga_id: int, range_id: int) -> str | None:
        """Put a group address into another group ("Move to"): it keeps its number within the
        group when free, else gets the lowest free one; undoable. The reason it cannot be, or
        None."""
        if self._pid is None or self._address_blocked(ga_id):
            return None
        try:
            step = functools.partial(
                self._svc.move_group_address, self._pid, ga_id, range_id
            )
            if self._step_blocked(step):
                return None
            with self._native_group_edit():
                step()
        except KeyError as exc:
            return str(exc.args[0])
        except ValueError as exc:
            # The menu offers only groups that hold group addresses; others come from MCP.
            return S.GA_MOVE_NO_FREE if "no free" in str(exc) else str(exc)
        self._bump()
        return None

    def move_group_range(self, range_id: int, parent_id: int | None) -> str | None:
        """Put a middle group with its group addresses below another main group ("Move to"):
        it keeps its number when free, else gets the lowest free one. A Free style range goes
        into the range ``parent_id`` (None: to the top), keeping its addresses when they fit
        there. Undoable. The reason it cannot be, or None."""
        if self._range_blocked(range_id):
            return
        if self._pid is None:
            return None
        try:
            step = functools.partial(
                self._svc.move_group_range, self._pid, range_id, parent_id
            )
            if self._step_blocked(step):
                return None
            with self._native_group_edit():
                step()
        except KeyError as exc:
            return str(exc.args[0])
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
        is not commissioned securely, or for ``"Off"`` while a linked group object requires
        security."""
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
            if self._step_blocked(step):
                return
            step()
        self._bump(structural=False)

    def set_group_range_security(self, range_id: int, mode: str) -> None:
        """Set a main or middle group's Security mode (``"Auto"``/``"On"``/``"Off"``): ``"On"`` and
        ``"Off"`` force it on every group address below it. Raises
        ``GroupAddressSecurityError`` for ``"On"`` while a device linked below it is not
        commissioned securely, or for ``"Off"`` while a group object linked below it requires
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
            if self._step_blocked(step):
                return
            step()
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
        except GroupAddressSecurityError:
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
        with self._native_group_edit():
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

    def import_group_addresses(self, path: Path) -> tuple[int, int, int]:
        """Import a group address export (XML or CSV) into the open project as one undo step.

        Returns ``(added, updated, skipped)``. Raises ``ValueError`` for a file that cannot be read
        or uses another address style than the project, and for one whose Security the devices
        linked to its group addresses cannot take: nothing of it is imported then."""
        from xknxeditor.proj import GroupAddressSecurityError
        from xknxeditor.proj.core.ga_export import read_group_address_file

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
        if reason := self._step_conflict(step):
            raise ValueError(reason)
        try:
            with self._native_group_edit():
                event = step()
        except GroupAddressSecurityError as exc:
            if exc.mode != "On":
                raise ValueError(S.GA_SECURE_REQUIRED) from exc
            raise ValueError(
                S.GROUP_SECURE_ON_REFUSED if exc.by_group else S.GA_SECURE_ON_REFUSED
            ) from exc
        self._bump(structural=False)
        return event.added, event.updated, event.skipped

    def remove_group_range(self, range_id: int) -> None:
        if self._range_blocked(range_id):
            return
        if self._pid is None:
            return
        step = functools.partial(self._svc.remove_group_range, self._pid, range_id)
        if self._step_blocked(step):
            return
        with self._native_group_edit():
            step()
        self._bump(structural=False)

    @contextlib.contextmanager
    def _native_group_edit(self) -> Generator[None]:
        """Keep embedded address records in the same undo step as project addresses."""
        from editor_gui.plugin_providers import NativeGroupProvider, provider_for

        targets = [
            (device, provider)
            for device in self.devices
            if (provider := provider_for(device)) is not None
            and hasattr(provider, "update_groups")
            and self.device_binary_data(device, provider.blob_name) is not None
        ]
        if not targets or self._pid is None:
            yield
            return
        before = {
            ga.id: (ga.address, ga.name) for ga in self._svc.group_addresses(self._pid)
        }
        with self.one_undo_step(atomic=True):
            yield
            after = {
                ga.id: (ga.address, ga.name)
                for ga in self._svc.group_addresses(self._pid)
            }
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
        self, com_object_id: int, group_address_id: int, is_sending: bool = False
    ) -> int | None:
        if self._pid is None or self._link_blocked(com_object_id, group_address_id):
            return None
        from xknxeditor.proj import GroupAddressSecurityError

        with self._svc.address_for_link(
            self._pid, group_address_id, com_object_id
        ) as ga:
            if ga is None:
                return None
            if self._link_would_unsecure(com_object_id, ga):
                self._log.error(S.GA_SECURE_REQUIRED)
                return None
            full = self._security_tables_overflow(com_object_id, ga)
            if full is not None:
                self._log.error(S.GA_SECURE_TABLES_FULL.format(device=full))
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
                link_id = step()
            except GroupAddressSecurityError:
                self._log.error(S.GA_SECURE_LINK_REFUSED)
                return None
        self._bump(structural=False)
        return link_id

    def _object_history_target_of(self, co_db_id: int) -> str:
        """The group object with the database id ``co_db_id`` as the history names it ("" when
        it is not shown)."""
        entry = self._objects_by_id().get(co_db_id)
        return _object_history_target(*entry) if entry else ""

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

    @property
    def selected_space_id(self) -> int | None:
        """The space selected in the Buildings tree, if a space rather than a device is."""
        return self._selected_space_id

    @selected_space_id.setter
    def selected_space_id(self, space_id: int | None) -> None:
        self._selected_space_id = space_id
        if space_id is not None:
            self._comment_target = ("space", space_id)
            self._selected_element = None

    @property
    def selected_element(self) -> tuple[str, int] | None:
        """``(kind, id)`` of the area, line, group range or group address selected, if one rather
        than a device or a space is."""
        return self._selected_element

    @property
    def selected_topology(self) -> tuple[str, int] | None:
        """The selected element if it is the backbone, an area, a line or a segment."""
        element = self._selected_element
        return (
            element
            if element is not None
            and element[0] in ("backbone", "area", "line", "segment")
            else None
        )

    def select_element(self, kind: str, element_id: int) -> None:
        """An area, line, group range or group address was selected: its details show in place of
        the device's, its comment in the Comment tab. The backbone is area 0 ("backbone")."""
        self._selected_element = (kind, element_id)
        self._selected_space_id = None
        self._comment_target = (_stored_kind(kind), element_id)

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
        cannot be, or None."""
        if self._pid is None:
            return None
        if self._refuse_edit(self._routing_conflict()):
            return None
        try:
            self._svc.set_ip_routing(
                self._pid, latency=latency, multicast_address=multicast_address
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
        if kind in ("area", "line"):
            return self.set_topology_address(kind, element_id, text)
        details = self.element_details(kind, element_id)
        if self._pid is None or details is None or details.address == text.strip():
            return None
        if kind == "group_address":
            ok = self.set_group_address_address(element_id, text.strip())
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
        except ValueError:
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
        if self._step_blocked(step):
            return None
        try:
            step()
        except ValueError:
            return S.TOPOLOGY_ADDRESS_IN_USE.format(address=address)
        self._bump()
        return None

    @property
    def comment_target(self) -> tuple[str, int] | None:
        """``(kind, id)`` of the element selected last in a tree, whose comment the Comment panel
        shows; None when nothing is selected."""
        return self._comment_target

    def select_comment_target(self, kind: str, element_id: int) -> None:
        """An element without its own details panel (area, line, group range, group address,
        function) was selected: the Comment panel shows its comment."""
        self._comment_target = (kind, element_id)

    def comment(self, kind: str, element_id: int, field: str = "comment") -> str | None:
        """An element's comment (RTF as stored) or a device's installation hints (``field``
        "installation_hints"); None when the element does not exist (any more)."""
        if self._pid is None:
            return None
        key = (kind, element_id, field)
        cached = self._comment_cache.get(key)
        if cached is not None and cached[0] == self._version:
            return cached[1]
        value = self._svc.comment(self._pid, kind, element_id, field)
        self._comment_cache[key] = (self._version, value)
        return value

    def set_comment(
        self, kind: str, element_id: int, value: str, field: str = "comment"
    ) -> None:
        """Store an element's comment or a device's installation hints (RTF); undoable."""
        if self._pid is None or self.comment(kind, element_id, field) in (None, value):
            return
        self._svc.set_comment(self._pid, kind, element_id, value, field)
        self._bump(structural=False)

    def completion_status(self, kind: str, element_id: int) -> str | None:
        """The "Status" of the project (``kind`` "project"), an area, a line, a device (its
        database id), a space or a function; None when it does not exist (any more). The
        backbone's is area 0's."""
        if self._pid is None:
            return None
        kind = _stored_kind(kind)
        key = (kind, element_id)
        cached = self._status_cache.get(key)
        if cached is not None and cached[0] == self._version:
            return cached[1]
        value = self._svc.completion_status(self._pid, kind, element_id)
        self._status_cache[key] = (self._version, value)
        return value

    def set_completion_status(self, kind: str, element_id: int, status: str) -> None:
        """Set an element's "Status" (one of ``COMPLETION_STATUSES``); undoable."""
        kind = _stored_kind(kind)
        if self._pid is None or self.completion_status(kind, element_id) in (
            None,
            status,
        ):
            return
        self._svc.set_completion_status(self._pid, kind, element_id, status)
        self._bump(structural=False)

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
            self._refresh_after_history(peek, undo=False)
        return result

    def _refresh_after_history(
        self, peek: "tuple[str, dict[str, Any]] | None", *, undo: bool
    ) -> None:
        """Refresh views after an undo/redo. A plain parameter change is applied *in place* on the
        affected device (like a live edit); a composite param+com-object change rebuilds only that one
        device (its com-object rows changed in the DB) — both instant, instead of discarding and
        re-parsing every device's dynamic UI. Links, group addresses and device names leave the
        devices as they are. Anything else falls back to a full structural rebuild.

        A device whose parameter values the step sets is calculated anew from them (every Assign
        that applies writes its target, see Device.calculate_anew): at once when it is the only
        one or in use, else at its first use."""
        if peek is None:
            self._bump(structural=True)
            return
        event_type, data = peek
        calculated = _parameter_devices(event_type, data)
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
            elif event_type in (
                "SetDeviceAdditionalAddresses",
                "SetDeviceIpConfig",
                "SetComment",
                "SetCompletionStatus",
                "SetTopologyDescription",
                "SetGroupDescription",
            ):
                # Read from the project on every revision; no device structure changes.
                self._bump(structural=False)
                return
            elif event_type in (
                "Composite",
                "SyncDeviceComObjects",
            ) and not _changes_structure(data):
                node_id = _history_device_id(data)
                # The parameters of several devices: each of them is built again (below).
                if node_id is not None and calculated <= {node_id}:
                    self._refresh_device(node_id)  # rebuild only this device (not all)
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
        try:
            with (
                self._svc.keep_security_tables(pid),
                self.rollback_on_error(enabled=atomic, group=True),
            ):
                yield
        finally:
            if self._pid == pid and self._svc.cursor(pid) > start:
                self._svc.group_since(pid, start, label() if callable(label) else label)
                self._bump(structural=structural)

    def _paster(self) -> Paster | None:
        if self._pid is None:
            return None
        return Paster(
            self._svc,
            self._pid,
            _INSTALLATION,
            self.group_address_style,
            self._paste_device,
        )

    def paste(
        self,
        kind: PasteKind,
        ids: list[int],
        target: PasteTarget,
        options: PasteOptions,
    ) -> list[int]:
        """Paste Special: ``options.count`` copies of the elements ``ids`` of ``kind`` in
        ``target`` (see :mod:`.paste`), one undo step named after them; the ids of the copies.
        A group typed for new group addresses that does not exist yet is made first, an undo
        step of its own. Raises ``PasteError`` when the paste cannot be made."""
        paster = self._paster()
        if paster is None or not ids:
            return []
        if options.group_addresses is GroupAddressCopy.CREATE_NEW:
            with self.one_undo_step():
                paster.target_range(options, create=True)

        def paste() -> list[int]:
            # All or nothing when a device being programmed can end it in the middle.
            atomic = self.programming_conflict(None) is not None
            with self.one_undo_step(paster.label(kind, ids, target), atomic=atomic):
                return paster.paste(kind, ids, target, options)

        created = self._checked_steps(paste, [])
        self._log.info("pasted", kind=kind, sources=len(ids), copies=len(created))
        return created

    def extended_copy_preview(
        self, ids: list[int], options: ExtendedCopyOptions
    ) -> dict[str, Any]:
        """What :meth:`extended_copy` would create, changing nothing (see
        :func:`.extended_copy.plan_summary`). Raises ``CopyOptionsError`` for options that
        cannot be used, ``KeyError`` for an unknown element or target."""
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
    ) -> list[int]:
        """Extended Copy (Tools): ``options.count`` copies of the elements ``ids`` of
        ``options.source`` (devices by node id) with what is in them and their group addresses
        as ``options`` say (see :mod:`.extended_copy`). One undo step; the ids of the copies.
        Raises ``PasteError`` ("lost_group_addresses", "lost_devices", "lost_segments",
        "lost_lines", "lost_areas") when not everything can be created and ``accept_losses``
        is not set (nothing is changed then), ``CopyOptionsError`` for options that cannot be
        used, ``KeyError`` for an unknown element or target, ``MediumError`` when the medium
        rules refuse a copy (nothing is changed then)."""
        paster = self._paster()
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
                ("lost_group_addresses", plan.lost_group_addresses),
            ):
                if lost:
                    raise PasteError(reason)
        created: list[int] = []

        def label() -> str:
            return S.TOOLS_COPY_DONE(len(created)).format(count=len(created))

        def copy() -> list[int]:
            nonlocal created
            with self.one_undo_step(label, atomic=True):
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

    def extended_copy_sources(self, kind: SourceKind) -> list[tuple[int, str]]:
        """What Extended Copy can copy as ``kind`` (see :func:`.extended_copy.copy_sources`)."""
        if self._pid is None:
            return []
        return copy_sources(self._installation(), kind, self.group_address_style)

    def extended_copy_targets(
        self, kind: SourceKind, ids: list[int]
    ) -> list[tuple[int, str]]:
        """Where Extended Copy can put copies of the elements ``ids`` of ``kind`` (see
        :func:`.extended_copy.copy_targets`)."""
        if self._pid is None:
            return []
        return copy_targets(
            self._installation(),
            kind,
            self.group_address_style,
            self.extended_copy_level(kind, ids),
        )

    def extended_copy_level(self, kind: SourceKind, ids: list[int]) -> str | None:
        """For group ranges, the level copies are made at: "main" when ``ids`` hold a main
        group (middle groups then go along in copies of their main groups), else "middle" or
        (free style) "free"; None for none."""
        if self._pid is None or kind is not SourceKind.GROUP_RANGES:
            return None
        from xknxeditor.proj.models import GroupRange

        levels = {
            range_level(group, self.group_address_style)
            for group in (self._svc.row(self._pid, GroupRange, i) for i in ids)
            if group is not None
        }
        for level in ("main", "free", "middle"):
            if level in levels:
                return level
        return None

    def move_pasted(
        self, kind: PasteKind, ids: list[int], target: PasteTarget
    ) -> str | None:
        """Paste what "Cut" took: move the elements ``ids`` of ``kind`` to ``target`` as their
        "Move to" or a drop does, all in one undo step; the reason it cannot be (what moved
        before stays moved), or None."""
        if self._pid is None:
            return None
        with self.one_undo_step():
            for ident in ids:
                reason = self._move_to(kind, ident, target)
                if reason:
                    return reason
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

    def paste_names(self, kind: PasteKind, ids: list[int]) -> list[str]:
        """The names of the elements a paste copies, as the Paste Special dialog lists them."""
        paster = self._paster()
        return paster.names(kind, ids) if paster is not None else []

    def paste_target_name(self, target: PasteTarget) -> str:
        """The name of the place a paste copies to."""
        paster = self._paster()
        return paster.target_name(target) if paster is not None else ""

    def _paste_device(
        self,
        source: "DeviceRow",
        segment_id: int | None,
        number: int | None,
        space_id: int | None,
    ) -> int | None:
        """A device like ``source`` (its product, application and parameter values) in the
        segment (None: on no line) with the device number (None: none), in the building part
        ``space_id``."""
        if self._pid is None:
            return None
        app = self._resolve_app(
            source.hardware2program_ref_id, source.application_program_ref_id
        )
        if app is None:
            self._log.warning("cannot copy: application not resolved", device=source.id)
            return None
        return self.add_device(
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
        )

    def jump_to(self, event_id: int) -> None:
        """Undo or redo the steps up to ``event_id``; each device whose parameters they set is
        calculated anew as after an undo or redo: at once when it is in use, else at its first
        use."""
        if self._pid is None:
            return
        self._store_calculated()
        low, high = sorted((self._svc.cursor(self._pid), event_id))
        calculated: set[int] = set()
        for entry in self._svc.history(self._pid):
            if low < entry.id <= high:
                if self._history_blocked(entry.event_type, entry.data):
                    return
                calculated |= _parameter_devices(entry.event_type, entry.data)
        pid = self._pid
        if self._step_blocked(lambda: self._svc.jump_to(pid, event_id)):
            return
        self._svc.jump_to(self._pid, event_id)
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
        return [
            HistoryEntry(
                id=entry.id,
                display_text=_history_label(entry.event_type, entry.data),
                reverted=entry.reverted,
                timestamp=entry.timestamp,
            )
            for entry in self._svc.history(self._pid)
        ]

    def _history_key(self) -> frozenset[tuple[int, str, str]]:
        """Signature of the currently-effective (non-reverted) events.

        Includes the event type and a repr of its data, not just the id: a store that deletes
        events on branch (undo + new command) can reuse an id, which an id-only set would miss.

        Commissioning bookkeeping (recorded right after a successful program) is excluded: it
        never affects the generated image, so it must not count as "edited" and lock out the
        read-only pre-flight self-test on a device that was only re-programmed."""
        if self._pid is None:
            return frozenset()
        return frozenset(
            (entry.id, entry.event_type, repr(entry.data))
            for entry in self._svc.history(self._pid)
            if not entry.reverted and entry.event_type != "SetDeviceCommissioning"
        )

    @io_guarded(lambda: False)
    def edited_since_open(self) -> bool:
        """Whether the effective edit set changed since the project was opened.

        Opening a previously-edited project is not "modified"; only edits (or undo/redo) made in
        this session since the open count. Used to gate the read-only pre-flight self-test."""
        return self._history_key() != self._history_baseline


def _secure_sender_score(
    flags: ComObjectFlags, *, write: bool, transmit_only: bool, slow: bool
) -> int:
    """How well a group object of a device suits for sending a secured group telegram for a
    connection (the higher the better): a write best from one that communicates and transmits,
    a read best from one that communicates and reads on init, then from one that communicates
    and transmits; on RF, a device that only transmits, then one that receives slowly, comes
    after the others."""
    if write:
        scores = (10, 5, 4) if flags.communication and flags.transmit else (3, 2, 1)
    elif flags.communication and flags.read_on_init:
        scores = (10, 6, 4)
    elif flags.communication and flags.transmit:
        scores = (6, 5, 4)
    else:
        scores = (3, 2, 1)
    if transmit_only:
        return scores[2]
    return scores[1] if slow else scores[0]
