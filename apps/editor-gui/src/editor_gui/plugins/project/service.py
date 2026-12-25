"""GUI project facade: lazy device view over ProjectService with selection and pub/sub."""

import base64
import contextlib
import datetime
import functools
import hashlib
import os
import platform
import re
import secrets
import shutil
import subprocess
import threading
import xml.etree.ElementTree as ET
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Iterator,
)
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
    flag_letter,
    priority_text,
)
from editor_gui.device_plugins import ConfigurationApp
from editor_gui.dpt import dpt_from_token
from editor_gui.plugins.project.applications_ahead import (
    ApplicationsAhead,
)
from editor_gui.plugins.project.code_page import code_page_text
from editor_gui.plugins.project.device_loading import DeviceLoader
from editor_gui.plugins.project.element_status import status_label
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
from editor_gui.plugins.project.group_address_files import (
    csv_headings,
    explaining_csv,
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
)
from editor_gui.plugins.project.paste import (
    PasteError,
    PasteKind,
    Paster,
    PasteTarget,
)
from editor_gui.plugins.project.service_mixins import ParamMode as ParamMode
from editor_gui.plugins.project.service_mixins._declared import Declared
from editor_gui.plugins.project.service_mixins.app_change import AppChangeMixin
from editor_gui.plugins.project.service_mixins.app_change import (
    UpdateApplicationResult as UpdateApplicationResult,
)
from editor_gui.plugins.project.service_mixins.buildings import BuildingsMixin
from editor_gui.plugins.project.service_mixins.buildings import (
    ElementDetails as ElementDetails,
)
from editor_gui.plugins.project.service_mixins.buildings import (
    format_bus_access as format_bus_access,
)
from editor_gui.plugins.project.service_mixins.buildings import (
    interface_bus_access as interface_bus_access,
)
from editor_gui.plugins.project.service_mixins.carel import CarelMixin
from editor_gui.plugins.project.service_mixins.carry_over import (
    CarryOverMixin,
)
from editor_gui.plugins.project.service_mixins.com_objects import (
    ComObjectsMixin,
)
from editor_gui.plugins.project.service_mixins.com_objects import (
    object_history_target as object_history_target,
)
from editor_gui.plugins.project.service_mixins.dali import DaliMixin
from editor_gui.plugins.project.service_mixins.device_compute import (
    _Recheck,
)
from editor_gui.plugins.project.service_mixins.device_views import (
    DeviceViewsMixin,
)
from editor_gui.plugins.project.service_mixins.devices import DevicesMixin
from editor_gui.plugins.project.service_mixins.downloads import (
    DownloadsMixin,
)
from editor_gui.plugins.project.service_mixins.downloads import IpSettings as IpSettings
from editor_gui.plugins.project.service_mixins.functions import FunctionsMixin
from editor_gui.plugins.project.service_mixins.group_addresses import (
    GroupAddressesMixin,
    _addresses_in,
    _find_range,
)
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
)
from editor_gui.plugins.project.service_mixins.parameters import ParametersMixin
from editor_gui.plugins.project.service_mixins.parameters import (
    rejection_text as rejection_text,
)
from editor_gui.plugins.project.service_mixins.plugin_config import (
    MissingGroupAddresses as MissingGroupAddresses,
)
from editor_gui.plugins.project.service_mixins.plugin_config import (
    PluginConfigMixin,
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
    _ProductSecurity,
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
)
from editor_gui.plugins.project.service_mixins.topology import (
    additional_address_error_text as additional_address_error_text,
)
from editor_gui.plugins.project.service_mixins.topology import (
    line_display_name as line_display_name,
)
from editor_gui.plugins.project.service_mixins.views import AddedDevices as AddedDevices
from editor_gui.plugins.project.service_mixins.views import ChannelEdit as ChannelEdit
from editor_gui.plugins.project.service_mixins.views import (
    DeviceConfigClipboard as DeviceConfigClipboard,
)
from editor_gui.plugins.project.service_mixins.views import (
    DeviceProduct as DeviceProduct,
)
from editor_gui.plugins.project.service_mixins.views import RemovedLink as RemovedLink
from editor_gui.plugins.project.service_mixins.views import RemovesLinks as RemovesLinks
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.unlisted_edits import (
    UnlistedEdit,
    loaded_devices,
    unlisted_edits,
)
from editor_gui.settings import config_dir
from editor_gui.strings import S as APP_S
from xknxeditor.prod import Application
from xknxeditor.prod.application import unload_idle_applications
from xknxeditor.prod.errors import ImportCancelled, check_cancelled
from xknxeditor.prod.gc_pause import gc_paused, release_long_lived
from xknxeditor.proj import ProjectService as _ProjectService
from xknxeditor.proj import (
    ProjectStorageError,
    WriteProblem,
    ensure_sqlite_writable,
)
from xknxeditor.proj import import_ga_export as _import_ga_export
from xknxeditor.proj import is_ga_export as _is_ga_export
from xknxeditor.proj import write_ga_export as _write_ga_export
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    RangeNames,
    format_ga,
)
from xknxeditor.proj.core.event_store import StepRefused
from xknxeditor.proj.core.export_inputs import (
    ExportCacheRows,
)
from xknxeditor.proj.core.ga_export import GaCsvExport, NewGaProject
from xknxeditor.proj.core.ga_export import write_ga_csv as _write_ga_csv
from xknxeditor.proj.core.medium import (
    MediumError,
    medium_name,
)
from xknxeditor.proj.core.medium import (
    format_domain_address as format_domain_address,
)
from xknxeditor.proj.core.paste import GroupAddressCopy, PasteOptions
from xknxeditor.proj.core.product_data import Row
from xknxeditor.proj.core.project_secrets import check_project_password

if TYPE_CHECKING:
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.keyring.service import KeyringService
    from editor_gui.plugins.project.project_model import ProjectModelSnapshot
    from editor_gui.programming_mdt import FirmwareReadTarget
    from xknxeditor.dali.report import DiagnosticReport
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.proj.core.service import (
        GroupAddressInfo as CoreGroupAddressInfo,
    )
    from xknxeditor.proj.core.service import (
        GroupRangeInfo,
    )
    from xknxeditor.proj.models import Device as DeviceRow
    from xknxeditor.vendor.mdt.firmware import FirmwareInfo


# The file of a project not saved under a name yet (see ProjectService.new_untitled).
_UNTITLED_NAME = re.compile(r"untitled-\d{4}-\d{2}-\d{2}-\d{6}(-\d+)?\.xknx")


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
    GroupAddressesMixin,
    ComObjectsMixin,
    BuildingsMixin,
    DevicesMixin,
    ParametersMixin,
    DeviceViewsMixin,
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
                with explaining_csv():
                    made = _import_ga_export(
                        source,
                        tmp,
                        project_name=dest.stem,
                        range_names=self._svc.range_names(),
                        headings=csv_headings(),
                    )
                check_cancelled(cancel)
                if committing is not None:
                    committing()
                self._place_import(tmp, working, dest, None)
            finally:
                Path(tmp).unlink(missing_ok=True)
        self._log.info("ga export imported", source=str(source), path=str(dest))
        self._log_left_out(source, made.invalid, made.left_out, made.unknown_types)
        return made

    def _log_left_out(
        self,
        source: Path,
        invalid: Collection[str],
        columns: Collection[str],
        unknown_types: Collection[str],
    ) -> None:
        """The result dialog names the first of what was left out, the log has all of it."""
        if invalid:
            self._log.warning(
                "group addresses left out, as they are not valid",
                file=source.name,
                addresses=", ".join(invalid),
                shown=True,
            )
        if columns:
            self._log.warning(
                "columns left out",
                file=source.name,
                columns=", ".join(columns),
                shown=True,
            )
        if unknown_types:
            self._log.warning(
                "data types left out, as they are not valid",
                file=source.name,
                data_types=", ".join(unknown_types),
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

    @property
    def revision(self) -> int:
        """Monotonic counter bumped on every edit/undo/redo — for cheap change detection."""
        return self._version

    def _device_history_name(self, node_id: int) -> str:
        """The device's name as the history names it: its own, else its default one."""
        device = self.find_device_by_node_id(node_id)
        if device is not None:
            return device.display_name
        info = self.get_device_info(node_id)
        return info.name if info is not None else ""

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
