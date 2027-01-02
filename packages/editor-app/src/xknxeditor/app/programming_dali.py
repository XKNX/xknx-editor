"""Glue between the GUI/connection stack and the MDT DALI commissioning library.

Opens a (optionally Tool-Key secured) point-to-point connection to a DALI gateway, builds an
``MdtDaliCommissioner`` on the same ``DeviceProgrammer`` the download flows use, runs one caller
supplied coroutine against it, and always closes the connection. Kept out of the plugins so the
connection service stays thin and this is unit-testable.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal
from xml.etree import ElementTree as ET

from xknx import XKNX
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import IndividualAddress

from xknxeditor.app.canceled_operation import CanceledWithHint, gira_lock_hint
from xknxeditor.app.identifying import Identifies
from xknxeditor.dali import MdtDaliCommissioner, MdtDaliConnection, profile_for
from xknxeditor.dali.connection import Programmer
from xknxeditor.dali.gira_model import (
    is_gira_dali,
    line_count,
    supports_dali2_sensors,
)
from xknxeditor.dali.profiles import is_dali_dca_app, is_read_only
from xknxeditor.dali.siemens import is_siemens_n141_03
from xknxeditor.download import DeviceProgrammer, DeviceSecurity, negotiated_apdu_length

# Reuse the download package's own connection builders (plain or Tool-Key secured) so a DALI session
# gets the same secure handling as a normal download. Repo-internal; intentional cross-module use.
from xknxeditor.download.session import apdu_overhead, management_session
from xknxeditor.namespaces.xml_text import readable_utf16

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.dali import DaliBusState, EcgAssignment, Scene
    from xknxeditor.dali.configuration import Configuration
    from xknxeditor.dali.model import Template
    from xknxeditor.dali.template_comparison import TemplateComparison


logger = logging.getLogger(__name__)


def dali_object_index_base(app_id: str | None) -> int:
    """The KNX object-index base for ``app_id``'s DALI channel 0 (vendor-specific); 6 if unknown."""
    profile = profile_for(app_id)
    return profile.object_index_base if profile is not None else 6


_TWO_CHANNEL_ORDERS = frozenset(
    {"MTN6725-0004", "4940302", "4101-145-21", "EK-BF1-TP-D2", "GRDALI-TW02-KNX"}
)
_TWO_CHANNEL_APP_PREFIXES = (
    "M-0083_A-0154",
    "M-006C_A-C030",
    "M-0064_A-7313",
    "M-0048_A-DA23",
    "M-00EF_A-DA23-11",
    "M-00B6_A-DA23-11",
    "M-019C_A-C030-11",
    "M-019C_A-C030-40",
)


def dali_channel_count(order_number: str | None, *, app_id: str | None = None) -> int:
    """Number of independent DALI bus channels a gateway has (1 if unknown).

    MDT encodes it in the order number: ``SCN-DA641`` is a 1x64 gateway (one bus), ``SCN-DA642``
    a 2x64 (two buses). The digit right after ``DA64`` is the channel count. Eelectron does the
    same with ``IC02D01DAL``, its two-channel gateway: the digits after ``IC``. The numbers of
    the other brands do not tell it: ``_TWO_CHANNEL_ORDERS`` lists their two-channel gateways.
    When the order number is absent, ``app_id`` identifies the known two-channel applications.
    """
    if order_number in _TWO_CHANNEL_ORDERS:
        return 2
    if order_number:
        match = re.search(r"DA64(\d)|IC(\d\d)D\d\dDAL", order_number.upper())
        if match:
            return max(1, int(match.group(1) or match.group(2)))
    elif app_id and app_id.upper().startswith(_TWO_CHANNEL_APP_PREFIXES):
        return 2
    return 1


async def layout_fits(programmer: DeviceProgrammer, app_id: str) -> bool:
    """Whether the gateway can be used with the layout of the application ``app_id``: always,
    unless its profile asks for a check and the gateway runs another application, or none."""
    profile = profile_for(app_id)
    if profile is None or not profile.check_application:
        return True
    return await runs_application(programmer, app_id)


async def runs_application(programmer: DeviceProgrammer, app_id: str) -> bool:
    """Whether the application loaded in the device is ``app_id``. An error of the connection is
    raised, it tells nothing about the application."""
    from xknxeditor.app.device_info import same_application
    from xknxeditor.recover import parse_application_id
    from xknxeditor.recover.identify import (
        OBJECT_TYPE_APPLICATION_PROGRAM,
        PID_PROGRAM_VERSION,
    )

    index = await programmer.locate_object(OBJECT_TYPE_APPLICATION_PROGRAM)
    loaded = parse_application_id(
        await programmer.read_property(index, PID_PROGRAM_VERSION)
    )
    return loaded is not None and same_application(app_id, loaded)


def _other_application() -> Exception:
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.dali.connection import DaliCommissioningError

    return DaliCommissioningError(S.OTHER_APPLICATION_LOADED)


async def run_dali_operation[T](
    xknx: XKNX,
    address: str,
    security: DeviceSecurity | None,
    channel: int,
    op: Callable[[MdtDaliCommissioner], Awaitable[T]],
    *,
    object_index_base: int | None = None,
    app_id: str | None = None,
    interface_max_apdu_length: int | None = None,
) -> T:
    """Open a connection to ``address``, run ``op`` against an ``MdtDaliCommissioner``, then close.

    ``security`` (from the keyring) enables a Tool-Key secured session, matching the download flows.
    ``object_index_base`` is the vendor's DALI object index for channel 0 (see dali profiles).
    ``app_id`` picks the ``DaliProfile`` so the connection applies per-vendor element-size overrides
    (e.g. Theben P64's 10-byte Group_Status); when ``None`` the connection uses MDT defaults.
    ``interface_max_apdu_length`` (the connected interface's maximum) limits the frames.
    Raises ``DaliCommissioningError`` before ``op`` when the profile asks for a check of the
    application and the gateway runs another one than ``app_id``.
    """
    target = IndividualAddress(address)
    manager = management_session(xknx, target, security)
    connection = await manager.open()
    try:
        programmer = DeviceProgrammer(connection, apdu_overhead=apdu_overhead(security))
        # Negotiate the device's real APDU length (defaults to the mandatory 15) within what
        # the interface carries. Multi-byte DALI property writes (and a secure session's
        # overhead) would not fit the 15-octet default.
        programmer.max_apdu_length = negotiated_apdu_length(
            await programmer.read_max_apdu_length(), interface_max_apdu_length
        )
        profile = profile_for(app_id) if app_id is not None else None
        if app_id is not None and not await layout_fits(programmer, app_id):
            raise _other_application()
        commissioner = MdtDaliCommissioner(
            MdtDaliConnection(programmer, channel, object_index_base, profile=profile)
        )
        return await op(commissioner)
    finally:
        with contextlib.suppress(Exception):
            await manager.close()


async def run_siemens_dali_operation[T](
    xknx: XKNX,
    address: str,
    security: DeviceSecurity | None,
    op: Callable[[Programmer], Awaitable[T]],
    *,
    interface_max_apdu_length: int | None = None,
) -> T:
    """Open a connection to ``address``, run ``op`` against a raw ``Programmer``, then close.

    Siemens N141/03 drives DALI through standard A_PropertyValue_Read on interface objects 35/36
    (no vendor-specific commissioner wrapper), so the glue hands the operation the programmer
    directly rather than a vendor-specific commissioner object. ``interface_max_apdu_length``
    (the connected interface's maximum) limits the frames.
    """
    target = IndividualAddress(address)
    manager = management_session(xknx, target, security)
    connection = await manager.open()
    try:
        programmer = DeviceProgrammer(connection, apdu_overhead=apdu_overhead(security))
        programmer.max_apdu_length = negotiated_apdu_length(
            await programmer.read_max_apdu_length(), interface_max_apdu_length
        )
        return await op(programmer)
    finally:
        with contextlib.suppress(Exception):
            await manager.close()


async def run_gira_dali_operation[T](
    xknx: XKNX,
    address: str,
    security: DeviceSecurity | None,
    op: Callable[[DeviceProgrammer], Awaitable[T]],
    *,
    app_id: str | None = None,
    interface_max_apdu_length: int | None = None,
) -> T:
    """Open a connection to ``address``, run ``op`` against a ``DeviceProgrammer``, then close.

    With the ``app_id`` of a gateway of the "DALI (Gira)" tab, raises ``DaliCommissioningError``
    before ``op`` when the gateway runs another application: another device may have something else
    on these objects.
    Negotiates APDU length against both the target device and ``interface_max_apdu_length``
    before running Gira/Insta DALI bus operations (scans, ``PID 213`` test/query commands,
    or ``PID 209`` commissioning) and those of the ABB i-bus Tool devices.
    Raises ``CanceledWithHint`` when it was canceled and a DALI line may still be locked.
    """
    target = IndividualAddress(address)
    manager = management_session(xknx, target, security)
    connection = await manager.open()
    try:
        try:
            programmer = DeviceProgrammer(
                connection, apdu_overhead=apdu_overhead(security)
            )
            programmer.max_apdu_length = negotiated_apdu_length(
                await programmer.read_max_apdu_length(),
                interface_max_apdu_length,
            )
            if (
                app_id is not None
                and is_gira_dali(app_id)
                and not await runs_application(programmer, app_id)
            ):
                raise _other_application()
            return await op(programmer)
        finally:
            with contextlib.suppress(Exception):
                await manager.close()
    except asyncio.CancelledError as exc:
        # Canceled while the connection was closed after an error: that one knows of the lock.
        for error in (exc, exc.__context__):
            if error is not None and (hint := gira_lock_hint(error)):
                raise CanceledWithHint(hint) from exc
        raise


async def devices_to_forget(
    xknx: XKNX,
    device: Device,
    security: DeviceSecurity | None,
    *,
    interface_max_apdu_length: int | None = None,
) -> int | None:
    """How many lamps and sensors the DALI gateway ``device`` knows on its lines and the project
    does not: a download of the parameters writes the project's tables over the gateway's, so it
    would forget them. 0 for another device, one that does not answer or runs another application
    (a new one): the download itself says what is wrong then. None when a table cannot be
    read: the download connects anew, so it may well overwrite it."""
    from xknxeditor.app.gira_dali import read_project_line
    from xknxeditor.dali.gira_commissioning import read_long_addresses

    app_id = device.app.id if device.app is not None else None
    lines = [
        found
        for line in range(line_count(app_id))
        if (found := read_project_line(device, line)) is not None
    ]
    if not lines or not device.individual_address:
        return 0
    sensors = supports_dali2_sensors(app_id)

    unknown: int | None = None

    async def count(programmer: DeviceProgrammer) -> None:
        nonlocal unknown
        unknown = 0  # the gateway answers and runs the application
        for project in lines:
            known = {ecg.long_address for ecg in project.ecgs}
            known.update(sensor.long_address for sensor in project.control_devices)
            held = await read_long_addresses(
                programmer, project.line, include_sensors=sensors
            )
            unknown += len(held - known)

    try:
        await run_gira_dali_operation(
            xknx,
            device.individual_address,
            security,
            count,
            app_id=app_id,
            interface_max_apdu_length=interface_max_apdu_length,
        )
    except Exception as exc:
        logger.info("lamps the gateway knows not read before the download: %s", exc)
        return 0 if unknown is None else None
    return unknown


__all__ = [
    "dali_channel_count",
    "dali_object_index_base",
    "devices_to_forget",
    "is_dali_dca_app",
    "is_gira_dali",
    "is_siemens_n141_03",
    "run_dali_operation",
    "run_gira_dali_operation",
    "run_siemens_dali_operation",
]


@dataclass
class GatewayTables:
    """The scenes and the time control read from a DALI channel for a new gc16 blob; ``None``
    while they were not read."""

    scenes: list[Scene] | None = None
    templates: list[Template] | None = None


def _with_planned_modes(
    device: Device, channel: int, templates: list[Template]
) -> list[Template]:
    """``templates`` as read from the gateway, which keeps a mode only with the actions: those
    without any get the mode of their parameter, as after Recover, or are switched off."""
    from xknxeditor.app.plugin_blob_readers.dali_backup.gc16 import planned_modes

    modes = planned_modes(device, channel)
    return [
        t if t.commands else replace(t, mode=modes.get(t.index, 0)) for t in templates
    ]


def persist_dali_backup(
    project: ProjectService,
    device: Device,
    scan: DaliBusState,
    assignments: list[EcgAssignment],
    scenes: list[Scene],
    channel: int,
    *,
    label: str,
    gateway: GatewayTables | None = None,
) -> bool:
    """Write a DALI channel's state back into the project blob after a bus commissioning run
    (one undo step named ``label``).

    MDT (gc16) blobs are fully modelled: the scan + edits are merged onto the existing
    ``DaliGC16-Backup-Store`` (``.N`` for channel N+1), preserving templates/descriptions.
    Only the supplied group assignments and scene levels are updated. Other scene
    targets, fade times, mappings and colours are preserved. Without a blob yet, a new one
    is made from the scan and ``gateway`` (read by :func:`reading_gateway_tables`), with the
    version of the gateway's profile. Without these tables no blob is made: programming it later
    would clear the gateway's scenes and time control. Returns False when the device has no
    supported backup to update or make.
    """
    from xknxeditor.app.plugins.recover.dali import color_types
    from xknxeditor.dali import merge_commissioning_blob, patch_assignments_in_blob
    from xknxeditor.dali.profiles import backup_blob_name

    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        return False
    device = current
    app_id = device.app.id if device.app is not None else None
    profile = profile_for(app_id)
    if profile is None or profile.read_only:
        return False
    name = backup_blob_name(profile.backup_blob_base, channel)
    existing = project.device_binary_data(device, name)
    if profile.gc16:
        scenes_read = templates_read = None
        if existing is None:
            if gateway is None or gateway.scenes is None or gateway.templates is None:
                return False
            scenes_read = gateway.scenes
            templates_read = _with_planned_modes(device, channel, gateway.templates)
        metadata = project.get_project_metadata()
        blob = merge_commissioning_blob(
            existing=existing,
            state=scan,
            assignments=assignments,
            scenes=[],
            color_types=color_types(device, channel) if existing is None else None,
            individual_address=device.individual_address,
            project_name=metadata.name if metadata is not None else "",
            dca_version=profile.blob_version,
            gateway_scenes=scenes_read,
            gateway_templates=templates_read,
            scene_levels=scenes,
        )
    elif existing is not None:
        blob = patch_assignments_in_blob(existing, assignments, scene_levels=scenes)
    else:
        return False
    project.persist_dali_backup(device, name, blob, label=label)
    return True


@dataclass(frozen=True, slots=True)
class TemplateReadback:
    """The time control read from a DALI channel, beside what the project holds for it."""

    gateway: list[Template]  # as read, to compare them again
    saved: bytes | None  # the project's backup they were compared with
    templates: list[TemplateComparison]
    compared: bool = False
    error: str = ""  # why the saved templates could not be compared
    # The saved descriptions, by index.
    names: dict[int, str] = field(default_factory=dict[int, str])
    group_names: dict[int, str] = field(default_factory=dict[int, str])
    ecg_names: dict[int, str] = field(default_factory=dict[int, str])


def saved_dali_backup(device: Device, channel: int) -> bytes | None:
    """The backup of ``channel`` that the project holds for ``device``."""
    from xknxeditor.dali.profiles import backup_blob_name

    profile = profile_for(device.app.id if device.app is not None else None)
    if profile is None:
        return None
    name = backup_blob_name(profile.backup_blob_base, channel)
    return next((e.data for e in device.binary_data if e.name == name and e.data), None)


def compare_gateway_templates(
    device: Device, channel: int, gateway: list[Template]
) -> TemplateReadback:
    """Compare the templates read from ``channel`` with the device's saved ones."""
    from xknxeditor.dali.configuration import configuration_root, templates_from_xml
    from xknxeditor.dali.connection import DaliCommissioningError
    from xknxeditor.dali.template_comparison import compare_templates

    data = saved_dali_backup(device, channel)
    if data is None:
        return TemplateReadback(gateway, None, compare_templates(gateway, None))

    def names(root: ET.Element, section: str) -> dict[int, str]:
        return {
            int(row.get("index", "")): row.get("description", "")
            for row in root.findall(f"{section}/*")
        }

    try:
        root = configuration_root(bytes(data))
        return TemplateReadback(
            gateway,
            data,
            compare_templates(gateway, templates_from_xml(root, grouped_ecgs=True)),
            compared=True,
            names=names(root, "templates"),
            group_names=names(root, "groups"),
            ecg_names=names(root, "ecgs"),
        )
    except (DaliCommissioningError, ValueError, OverflowError) as exc:
        return TemplateReadback(
            gateway, data, compare_templates(gateway, None), error=str(exc)
        )


def reading_gateway_tables[T](
    project: ProjectService,
    device: Device,
    channel: int,
    op: Callable[[MdtDaliCommissioner], Awaitable[T]],
    sink: GatewayTables,
) -> Callable[[MdtDaliCommissioner], Awaitable[T]]:
    """``op``, followed by a read of the channel's scenes and time control into ``sink`` when the
    project has no gc16 blob for the channel yet: :func:`persist_dali_backup` then makes the new
    blob with them, not with empty ones. ``op`` itself when a blob exists. Tables that cannot be
    read leave ``sink`` empty, as ``op`` has changed the gateway by then."""
    from xknxeditor.dali.connection import DaliCommissioningError
    from xknxeditor.dali.profiles import backup_blob_name
    from xknxeditor.download.errors import DownloadError

    profile = profile_for(device.app.id if device.app is not None else None)
    if profile is None or not profile.gc16:
        return op
    name = backup_blob_name(profile.backup_blob_base, channel)
    if project.device_binary_data(device, name) is not None:
        return op

    async def run(commissioner: MdtDaliCommissioner) -> T:
        result = await op(commissioner)
        with contextlib.suppress(
            DaliCommissioningError, DownloadError, ManagementConnectionError
        ):
            scenes = await commissioner.read_scenes()
            sink.templates = await commissioner.read_templates()
            sink.scenes = scenes
        return result

    return run


@dataclass(frozen=True)
class PreparedDaliConfiguration:
    """The saved backup and the tables derived from it for this download."""

    expected: bytes
    configuration: Configuration
    root: ET.Element


def prepare_dali_configuration(
    device: Device, channel: int = 0
) -> PreparedDaliConfiguration:
    """Validate the saved configuration before any network operation."""
    from xknxeditor.dali.configuration import compile_configuration, configuration_root
    from xknxeditor.dali.profiles import backup_blob_name

    profile = profile_for(device.app.id if device.app else None)
    if profile is None:
        raise ValueError("Unsupported DALI gateway")
    name = backup_blob_name(profile.backup_blob_base, channel)
    data = next(
        (entry.data for entry in device.binary_data if entry.name == name), None
    )
    if data is None:
        raise ValueError("No saved DALI configuration")
    root = configuration_root(data)
    configuration = compile_configuration(root)
    if not profile.supports_extended_templates and any(
        not t.reset_on_midnight or any(c.func == 18 for c in t.commands)
        for t in configuration.templates
    ):
        raise ValueError("Template features are unsupported by this gateway")
    return PreparedDaliConfiguration(bytes(data), configuration, root)


def complete_dali_configuration(
    project: ProjectService,
    device: Device,
    plan: PreparedDaliConfiguration,
    generation: int,
    channel: int = 0,
) -> None:
    """Mark exactly the programmed snapshot synchronized, keeping newer edits untouched."""
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.dali.profiles import backup_blob_name
    from xknxeditor.dali.project_persistence import patch_assignments

    current = project.find_device_by_node_id(device.node_id)
    profile = profile_for(device.app.id if device.app else None)
    if current is None or profile is None or project.generation != generation:
        raise ValueError(S.E64_CONFIGURATION_CHANGED)
    name = backup_blob_name(profile.backup_blob_base, channel)
    actual = next(
        (entry.data for entry in current.binary_data if entry.name == name), None
    )
    if actual != plan.expected:
        raise ValueError(S.E64_CONFIGURATION_CHANGED)
    root = deepcopy(plan.root)
    patch_assignments(root, plan.configuration.assignments)
    for ecg in root.findall("ecgs/ECG"):
        if ecg.get("short-address", "255") == "255" and ecg.get("flags") in (
            "2",
            "3",
            "6",
        ):
            ecg.set("flags", "1")
    for section in ("scenes", "effects", "templates"):
        for slot in root.findall(section + "/*"):
            slot.set("isDirty", "False")
    for section in ("mds", "pbs", "gis"):
        for instance in root.findall(section + "/*/Instances/EtsInstance"):
            reference = int(instance.get("ref-idx", "-1"))
            instance.set("origin", str(reference))
            instance.set("flags", "4" if 0 <= reference < 254 else "1")
    project.persist_dali_backup(
        current,
        name,
        ET.tostring(root, encoding="utf-16le"),
        label=S.DALI_PERSIST_LABEL,
    )


@dataclass(frozen=True)
class PreparedDaliOperation:
    expected: bytes
    execute: Callable[[MdtDaliCommissioner], Awaitable[dict[str, Any]]]
    writes: bool
    identifies: Identifies | None = None


@dataclass(frozen=True)
class GuardedDaliOperation:
    project: ProjectService
    device: Device
    expected: bytes | None
    generation: int
    execute: Callable[[MdtDaliCommissioner], Awaitable[Any]]
    channel: int = 0
    identifies: Identifies | None = None

    def validate_device(self, current: Device) -> None:
        """Reject a queued plan whose project, target or saved configuration changed."""
        from xknxeditor.app.plugins.project.messages import S
        from xknxeditor.dali.profiles import backup_blob_name

        profile = profile_for(self.device.app.id if self.device.app else None)
        if (
            self.project.generation != self.generation
            or current.node_id != self.device.node_id
            or current.individual_address != self.device.individual_address
            or current.app is None
            or self.device.app is None
            or current.app.id != self.device.app.id
            or profile is None
        ):
            raise ValueError(S.E64_CONFIGURATION_CHANGED)
        name = backup_blob_name(profile.backup_blob_base, self.channel)
        if (
            next((b.data for b in current.binary_data if b.name == name), None)
            != self.expected
        ):
            raise ValueError(S.E64_CONFIGURATION_CHANGED)

    async def __call__(self, commissioner: MdtDaliCommissioner) -> Any:
        return await self.execute(commissioner)


@dataclass(frozen=True)
class PreparedDaliReplacement:
    expected: bytes | None
    name: str
    channel: int
    execute: Callable[[MdtDaliCommissioner], Awaitable[tuple[DaliBusState, bytes]]]


def prepare_dali_replacement(
    device: Device, channel: int = 0
) -> PreparedDaliReplacement:
    """Prepare replacement and refresh physical records without changing planned settings."""
    from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
    from xknxeditor.app.plugins.connection.messages import S as connection_messages
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.plugins.recover.dali import color_types
    from xknxeditor.dali.backup_store import backup_store_element
    from xknxeditor.dali.profiles import backup_blob_name
    from xknxeditor.dali.project_persistence import (
        build_backup_store,
        drop_grouped_members,
    )
    from xknxeditor.dali.properties import PropertyType

    profile = profile_for(device.app.id if device.app else None)
    if profile is not None and profile.read_only:
        raise ValueError(connection_messages.REFUSED_READ_ONLY)
    if profile is None or not profile.supports_replacement or channel < 0:
        raise ValueError(S.E64_UNSUPPORTED_OPERATION)
    name = backup_blob_name(profile.backup_blob_base, channel)
    expected = next((bytes(b.data) for b in device.binary_data if b.name == name), None)
    if expected is None and not profile.gc16:
        raise ValueError(S.E64_INCOMPLETE_CONFIGURATION)
    root = None
    if expected is not None:
        root = (
            ET.fromstring(readable_utf16(expected))
            if profile.gc16
            else e64pro.document(expected)
        )
    if root is not None and (
        root.tag != "device"
        or root.get("type") != ("gc16" if profile.gc16 else "e64pro")
        or len(root.findall("devecgs")) != 1
    ):
        raise ValueError(S.E64_INVALID_CONFIGURATION)
    if root is not None:
        indexes = [e.get("index", "") for e in root.findall("devecgs/DevECG")]
        if len(set(indexes)) != len(indexes) or any(
            not i.isascii()
            or not i.isdecimal()
            or str(int(i)) != i
            or not 0 <= int(i) < 64
            for i in indexes
        ):
            raise ValueError(S.E64_INVALID_CONFIGURATION)
    colors = color_types(device, channel) if expected is None else None

    async def execute(commissioner: MdtDaliCommissioner) -> tuple[DaliBusState, bytes]:
        if (
            commissioner.connection.profile != profile
            or commissioner.connection.channel != channel
        ):
            raise ValueError(S.E64_CONFIGURATION_CHANGED)
        scan = await commissioner.replace_ecg()
        scenes = await commissioner.read_scenes() if expected is None else []
        templates: list[Template] = []
        if expected is None:
            read = await commissioner.read_templates()
            templates = _with_planned_modes(device, channel, read)
        store = build_backup_store(
            state=scan,
            scenes=scenes,
            templates=templates,
            individual_address=device.individual_address,
            dca_version=profile.blob_version,
            color_types=colors,
        )
        drop_grouped_members(store)
        fresh = backup_store_element(store)
        physical = fresh.find("devecgs")
        assert physical is not None
        if not profile.gc16:
            gtins = await commissioner.connection.read_table(PropertyType.GTIN, 64)
            for item in physical:
                index = int(item.attrib["index"])
                item.set(
                    "gtin", str(int.from_bytes(gtins[index * 6 : index * 6 + 6], "big"))
                )
        if root is None:
            return scan, ET.tostring(fresh, encoding="utf-16le")
        updated = deepcopy(root)
        target = updated.find("devecgs")
        assert target is not None
        existing = {e.get("index"): e for e in target.findall("DevECG")}
        for item in physical:
            previous = existing.get(item.get("index"))
            if previous is None:
                target.append(item)
            else:
                for attribute in ("min-ctemp", "max-ctemp"):
                    previous.attrib.pop(attribute, None)
                previous.attrib.update(item.attrib)
        return scan, ET.tostring(updated, encoding="utf-16le")

    return PreparedDaliReplacement(expected, name, channel, execute)


def finish_dali_replacement(
    project: ProjectService,
    device: Device,
    plan: PreparedDaliReplacement,
    generation: int,
    data: bytes,
) -> None:
    """Save exactly the replaced gateway's readback as one undo step."""
    from xknxeditor.app.plugins.project.messages import S

    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError(S.E64_CONFIGURATION_CHANGED)
    GuardedDaliOperation(
        project, device, plan.expected, generation, plan.execute, plan.channel
    ).validate_device(current)
    project.persist_dali_backup(current, plan.name, data, label=S.DALI_PERSIST_LABEL)


# What the e64 Pro workspace reads without changing the gateway.
_WORKSPACE_READS = ("read", "read_calibration", "read_names", "read_motion")


def workspace_action_offered(app_id: str | None, action: str, section: str) -> bool:
    """Whether the e64 Pro workspace has ``action`` on ``section`` for the application. A gateway
    that is only read keeps its saved data too, so what is read is only shown: reading scenes,
    effects or time control, which shows nothing, is left out."""
    return not is_read_only(app_id) or (
        action in _WORKSPACE_READS
        and (action != "read" or section not in ("scenes", "effects", "templates"))
    )


def prepare_workspace_operation(
    device: Device,
    action: str,
    section: str,
    index: int = 0,
    row: int = 0,
    value: int = 0,
    secondary: int = 0,
    bank: int = 2,
    lock: bool = False,
    *,
    test_group: int | None = None,
) -> PreparedDaliOperation:
    """Use one validated operation plan for the GUI and MCP workspace. For a gateway that is only
    read, a plan that writes is refused by the connection, and what is read is not saved."""
    from dataclasses import asdict

    from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.dali.configuration import (
        COLOR_FUNCTIONS,
        COLOR_TYPES,
        effects_from_xml,
        input_inventory_from_xml,
        inputs_from_xml,
        scenes_from_xml,
        templates_from_xml,
    )
    from xknxeditor.dali.configuration_readback import (
        merge_effects,
        merge_inputs,
        merge_scenes,
        merge_templates,
    )
    from xknxeditor.dali.connection import DaliCommissioningError
    from xknxeditor.dali.effects import effect_plan
    from xknxeditor.dali.service_operations import (
        NAME_TABLES,
        encode_names,
        validate_maintenance,
    )
    from xknxeditor.dali.verification import verify_scenes, verify_templates

    entry = e64pro.backup(device)
    if entry is None:
        raise ValueError("No saved DALI configuration")
    expected = entry[1]
    if test_group is not None and (
        action != "test" or section != "templates" or not 0 <= test_group < 16
    ):
        raise ValueError(S.E64_INVALID_SELECTION)
    app_id = device.app.id if device.app is not None else None
    read_only = is_read_only(app_id)
    if action in _WORKSPACE_READS and not workspace_action_offered(
        app_id, action, section
    ):
        raise ValueError(S.E64_UNSUPPORTED_OPERATION)
    if action == "replace":
        replacement = prepare_dali_replacement(device)

        async def execute_replacement(
            commissioner: MdtDaliCommissioner,
        ) -> dict[str, Any]:
            _, data = await replacement.execute(commissioner)
            return {"configuration": data}

        return PreparedDaliOperation(expected, execute_replacement, True)
    if action in ("read", "write", "test", "start", "stop"):
        if section not in (
            "scenes",
            "effects",
            "templates",
            "inputs",
        ) or not 0 <= index < (64 if section == "inputs" else 16):
            raise ValueError("Invalid DALI selection")
        if action in ("start", "stop") and section != "effects":
            raise ValueError("Start/stop requires an effect")
        if action == "test" and section not in ("scenes", "templates"):
            raise ValueError("Test requires a scene or template action")
    elif action not in (
        "discover",
        "identify",
        "stop_identify",
        "function",
        "duration",
        "battery",
        "read_calibration",
        "set_calibration",
        "save_calibration",
        "read_memory",
        "write_memory",
        "read_names",
        "write_names",
        "read_motion",
        "inhibit",
        "replace",
        "restore",
    ):
        raise ValueError("Unknown DALI operation")
    if action in ("identify", "stop_identify") and not 0 <= index < 64:
        raise ValueError("Invalid input address")
    if action not in (
        "read",
        "write",
        "test",
        "start",
        "stop",
        "discover",
        "identify",
        "stop_identify",
        "restore",
    ):
        validate_maintenance(action, index, value, secondary, bank, section)
    restore_plan = None
    root = e64pro.document(expected)
    if action == "restore":
        from xknxeditor.dali.restore import prepare_restore

        restore_plan = prepare_restore(root)
    if action in ("set_calibration", "save_calibration"):
        controller = root.find(f"mds/MdInput[@index='{index}']")
        if (
            controller is None
            or controller.get("wclc") != "2"
            or controller.get("wclbct") != "1"
        ):
            raise ValueError(
                "Selected motion controller does not use constant light control"
            )
    scenes = scenes_from_xml(root) if section == "scenes" and action == "write" else []
    effects = (
        effects_from_xml(root) if section == "effects" and action == "write" else []
    )
    templates = (
        templates_from_xml(root)
        if section == "templates" and action in ("write", "test")
        else []
    )
    inputs = (
        inputs_from_xml(root) if section == "inputs" and action == "write" else None
    )
    input_inventory = input_inventory_from_xml(root) if inputs is not None else None
    names = None
    if effects:
        effect_plan(effects)
    if action == "test" and section == "templates":
        template = next(t for t in templates if t.index == index)
        if not 0 <= row < len(template.commands):
            raise ValueError("Invalid template row")
        command = template.commands[row]
        if test_group is not None:
            if command.func in (17, 18):
                raise ValueError(S.E64_UNSUPPORTED_OPERATION)
            groups = root.findall(f"groups/Group[@index='{test_group}']")
            if len(groups) != 1:
                raise ValueError(S.E64_INVALID_SELECTION)
            modes = COLOR_TYPES.get(int(groups[0].get("ctype", "0")), ())
            if (
                modes
                and command.func in COLOR_FUNCTIONS
                and COLOR_FUNCTIONS[command.func] not in modes
            ):
                raise ValueError(S.E64_INVALID_COLOR)
        elif command.func not in (17, 18) and not template.groups and not template.ecgs:
            raise ValueError(S.E64_INVALID_SELECTION)
    if action == "write_names":
        if section not in NAME_TABLES:
            raise ValueError("Invalid name category")
        names = [
            next(
                e.get("description", "")
                for e in root.findall(section + "/*")
                if e.get("index") == str(i)
            )
            for i in range(NAME_TABLES[section][1])
        ]
        encode_names(section, names)

    async def execute(commissioner: MdtDaliCommissioner) -> dict[str, Any]:
        data: bytes | None = None
        result: dict[str, Any] = {}
        if action == "restore" and restore_plan is not None:
            from xknxeditor.dali.restore import restore

            await restore(commissioner, restore_plan)
            updated = deepcopy(root)
            for part in ("scenes", "effects", "templates"):
                for slot in updated.findall(part + "/*"):
                    slot.set("isDirty", "False")
            data = ET.tostring(updated, encoding="utf-16le")
        elif action == "read":
            if section == "scenes":
                rows = await commissioner.read_scenes()
                data = merge_scenes(root, rows)
            elif section == "effects":
                data = merge_effects(root, await commissioner.read_effects())
            elif section == "templates":
                data = merge_templates(root, await commissioner.read_templates())
            else:
                devices = await commissioner.read_inputs()
                data = merge_inputs(root, devices)
                result = {"devices": [asdict(d) for d in devices]}
        elif action == "write":
            if section == "scenes":
                await commissioner.write_scenes(scenes)
                verify_scenes(scenes, await commissioner.read_scenes())
            elif section == "effects":
                await commissioner.write_effects(effects)
                if await commissioner.read_effects() != sorted(
                    effects, key=lambda e: e.index
                ):
                    raise DaliCommissioningError("effect readback does not match")
            elif section == "templates":
                await commissioner.write_templates(templates)
                verify_templates(templates, await commissioner.read_templates())
            elif inputs is not None:
                devices = await commissioner.write_inputs(
                    inputs, expected_inventory=input_inventory
                )
                result = {"devices": [asdict(d) for d in devices]}
                data = merge_inputs(root, devices)
            if section != "inputs":
                updated = deepcopy(root)
                for slot in updated.findall(section + "/*"):
                    slot.set("isDirty", "False")
                data = ET.tostring(updated, encoding="utf-16le")
        elif action == "test":
            if section == "scenes":
                await commissioner.test_scene(index)
            else:
                await commissioner.test_template_command(
                    next(t for t in templates if t.index == index),
                    row,
                    group=test_group,
                )
        elif action in ("start", "stop"):
            await commissioner.set_effect_running(index, action == "start")
        elif action == "discover":
            devices = await commissioner.discover_inputs()
            data = merge_inputs(root, devices)
            result = {"devices": [asdict(d) for d in devices]}
        elif action in ("identify", "stop_identify"):
            await commissioner.identify_input(index, action == "identify")
        else:
            result = await commissioner.maintenance(
                action, index, value, secondary, bank, lock, section, names
            )
            if action in ("read_calibration", "save_calibration"):
                updated = deepcopy(root)
                controller = updated.find(f"mds/MdInput[@index='{index}']")
                if controller is None:
                    raise ValueError("Missing motion controller")
                for prefix, suffix in (("minimum", "min"), ("maximum", "max")):
                    for attribute, key in (
                        ("v", "level"),
                        ("m", "lux"),
                        ("b", "sensor"),
                    ):
                        controller.set(
                            attribute + suffix, str(result[prefix + "_" + key])
                        )
                data = ET.tostring(updated, encoding="utf-16le")
            if action == "read_names":
                updated = deepcopy(root)
                for i, name in enumerate(result["names"]):
                    next(
                        e
                        for e in updated.findall(section + "/*")
                        if e.get("index") == str(i)
                    ).set("description", name)
                data = ET.tostring(updated, encoding="utf-16le")
        if data is not None and not read_only:
            result["configuration"] = data
        return result

    return PreparedDaliOperation(
        expected,
        execute,
        action not in _WORKSPACE_READS,
        _input_identifies(index, action),
    )


def _input_identifies(index: int, action: str) -> Identifies | None:
    """What the e64 Pro workspace's ``action`` on the input device ``index`` leaves blinking."""
    what = ("input", index)
    if action == "identify":
        return Identifies(starts={what: lambda c: c.identify_input(index, False)})
    return Identifies(stops=(what,)) if action == "stop_identify" else None


def blink_identifies(
    what: Literal["ecg", "group"], index: int, start: bool
) -> Identifies:
    """What blinking the ECG (its slot) or the group ``index`` of an MDT or Theben gateway starts
    or stops."""
    name = (what, index)
    if not start:
        return Identifies(stops=(name,))
    if what == "ecg":
        return Identifies(starts={name: lambda c: c.blink_ecg(index, False)})
    return Identifies(starts={name: lambda c: c.blink_group(index, False)})


def finish_workspace_operation(
    project: ProjectService,
    device: Device,
    plan: PreparedDaliOperation,
    generation: int,
    result: dict[str, Any],
) -> dict[str, Any]:
    """Apply readback on the project thread after a successful bus operation."""
    from xknxeditor.app.plugins.project.messages import S

    if project.generation != generation:
        raise ValueError(S.E64_CONFIGURATION_CHANGED)
    current = project.find_device_by_node_id(device.node_id)
    if current is None:
        raise ValueError(S.E64_CONFIGURATION_CHANGED)
    GuardedDaliOperation(
        project, device, plan.expected, generation, plan.execute
    ).validate_device(current)
    result = dict(result)
    data = result.pop("configuration", None)
    if data is not None:
        project.apply_e64pro_readback(device, plan.expected, data)
    return result
