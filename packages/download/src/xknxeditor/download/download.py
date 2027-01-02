"""High level entry point for downloading an application into a device.

Assembles the download image and runs the device's Load Procedure over a
point-to-point connection, following KNX Standard v3.0.0, Chapter 3/5/3
"Configuration Procedures": the complete download procedure (section 3.5.2) and
the partial download procedure (section 3.5.3).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import itertools
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, NamedTuple, NoReturn

from xknx.exceptions import (
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.profile.const import ResourceObjectType
from xknx.telegram import IndividualAddress

from xknxeditor.namespaces.intermediate.ld_ctrl_master_reset_t import LdCtrlMasterReset
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace

from .errors import (
    AddressUsedByOtherDevice,
    ConnectionEndedUnanswered,
    DeviceBusyError,
    DownloadError,
    ImageError,
    ManagementAckTimeout,
    MemoryReadNotAnswered,
    MemoryWriteNotAcknowledged,
    OtherDeviceInProgrammingMode,
    OtherManufacturer,
    PartialDownloadError,
    RestartDoubt,
    SerialNumberDeclined,
    SerialNumberDiffers,
    SerialNumberTakenOver,
    UnknownLoadState,
    UnsupportedProcedureError,
)
from .group_communication import materialize_group_communication_controls
from .image import build_image, with_second_program
from .ip_config import (
    IP_PARAMETER_OBJECT,
    PID_MAC_ADDRESS,
    IpDeviceConfig,
    insert_position,
    with_ip_config_controls,
)
from .ip_config import applies as ip_config_applies
from .ip_secure import IpSecureConfig, ip_plain_controls, ip_secure_controls
from .manufacturer_check import ManufacturerCheck
from .mask_check import DeviceMaskCheck, IncompatibleMaskVersion
from .merge import (
    device_mask_version,
    learn_device_mask,
    legacy_configuration,
    mask_authorize_levels,
    mask_has_property_services,
    resolve_download_controls,
    system300_mask_unresolved,
)
from .prepared import PreparedDownload
from .procedure import (
    LoadProcedureRunner,
    ReadMore,
    memory_services,
    swapped_access_key,
)
from .programmer import (
    DEFAULT_MAX_APDU_LENGTH,
    FREE_ACCESS_KEY,
    MAX_COMMUNICATION_APDU_LENGTH,
    MEMORY_SERVICE_FALLBACKS,
    DeviceProgrammer,
)
from .resources import property_group_tables
from .scope import DownloadScope, mask_configuration, mask_object_types
from .secure_config import (
    SecurityTables,
    commissioning_controls,
    plain_controls,
    routing_control_controls,
    table_controls,
    with_security_proxy,
)
from .serial_check import (
    PID_SERIAL_NUMBER,
    SERIAL_NUMBER_READS,
    SerialNumberCheck,
    other_device,
    tells_apart,
)
from .session import apdu_overhead, management_session

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from xknx import XKNX
    from xknx.telegram.address import IndividualAddressableType

    from xknxeditor.prod import Application, MasterData

    from .data_secure import DeviceSecurity
    from .image import DownloadImage, GroupCommunication
    from .partial import TableState
    from .preflight import PreflightReport
    from .programmer import ConnectionManager
    from .project_data import SeedDevice


def _apdu_settings(
    max_apdu_length: int | None, interface_max_apdu_length: int | None = None
) -> tuple[int, bool]:
    """Resolve the APDU ceiling and whether to negotiate it from the device.

    A negotiated length stays within the interface's maximum APDU length: a frame longer
    than the interface accepts is dropped, even when the device could take it.
    """
    if max_apdu_length is not None:
        return max_apdu_length, False
    ceiling = MAX_COMMUNICATION_APDU_LENGTH
    if interface_max_apdu_length is not None:
        ceiling = max(DEFAULT_MAX_APDU_LENGTH, min(ceiling, interface_max_apdu_length))
    return ceiling, True


def _connection_manager(
    xknx: XKNX, address: IndividualAddress, security: DeviceSecurity | None
) -> ConnectionManager:
    """Return a plain or a Tool-Key secured connection manager for ``address``."""
    return management_session(xknx, address, security)


@dataclass(frozen=True)
class DownloadResult:
    """What a download read from the device."""

    # MAC address of an IP device whose IP settings were written.
    mac_address: bytes | None = None
    # Whether the device uses the Tool Key the download was given, at its end (secure
    # commissioning wrote it, or the device already had it).
    tool_key_loaded: bool = False
    # Whether the device uses its FDSK again at the end of a download that switched it to plain
    # communication: it holds no Tool Key of the project any more.
    factory_key_restored: bool = False
    # The key the device answered to in a secured download. Not in the text of the result, which
    # may be logged.
    answered_key: bytes | None = field(default=None, repr=False)
    # The device's next Sequence Number Sending at the end of a secured download.
    sequence_number: int | None = None
    # Whether the download ran over a secured connection.
    secured: bool = False
    # The memory-service cap the successful run used: None when the default
    # APDU-derived size worked, or the lowered value a fallback settled on. One lost
    # exchange is enough for that, so a caller should see it again before it starts the
    # next download over the same path with it.
    memory_service_count: int | None = None
    # The longest APDU that got through in the successful run, in either direction.
    longest_frame: int = 0
    # Whether an unload reset the device to its factory state with its individual address
    # (a secure device then uses its FDSK again), confirmed by the device.
    factory_reset: bool = False
    # Whether an unload sent the device a reset it did not confirm: it may have been reset or
    # still hold everything, its Tool Key too.
    reset_unconfirmed: bool = False
    # Why the device may still need a restart (None: it does not): everything is written, but it
    # is not known whether the device restarted at the end, or it did not.
    restart_doubt: RestartDoubt | None = None
    property_reads: Mapping[tuple[int, int, int], bytes] = field(
        default_factory=dict[tuple[int, int, int], bytes]
    )
    binary_updates: Mapping[str, tuple[bytes, bytes]] = field(
        default_factory=dict[str, tuple[bytes, bytes]]
    )
    # The serial number of the device that got its individual address in programming mode
    # before the download (None otherwise, or when it could not be read).
    serial_number: bytes | None = None
    # The serial number of the device a full download found at the address, read before
    # anything was written (None otherwise, or when it could not be read). It may be another
    # device than the project's.
    answering_serial_number: bytes | None = None


_IP_CONFIG_SCOPES = frozenset(
    {
        DownloadScope.FULL,
        DownloadScope.APPLICATION,
        DownloadScope.PARAMETERS,
        DownloadScope.GROUP_COMMUNICATION,
        DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
    }
)
_MAC_ADDRESS_LENGTH = 6
# The device object's management descriptor: the configuration of a System 300 device.
_PID_MANAGEMENT_DESCRIPTOR = 72


# A memory write that got no answer, long or short, or a long standard memory read.
_MEMORY_FAILURES = (MemoryWriteNotAcknowledged, MemoryReadNotAnswered)


def _next_memory_cap(
    runner: LoadProcedureRunner,
    error: Exception,
    memory_cap: int | None,
    *,
    repeat: bool,
) -> tuple[int | None] | None:
    """The memory-service cap to repeat ``runner``'s failed procedure with, in a tuple (``None``
    in it: no cap), or ``None`` when repeating does not help.

    A long frame that got no answer may be longer than the path passes, or than the device takes:
    the next attempt keeps to the next length shorter than it. A memory service that no shorter
    one replaces was disturbed: with ``repeat`` the procedure is repeated as it was."""
    shorter = runner.shorter_memory_service_count(runner.lost_frame)
    if shorter is not None:
        return (shorter,)
    return (memory_cap,) if repeat and isinstance(error, _MEMORY_FAILURES) else None


def _resolve_controls(
    application: Application,
    master: MasterData | None,
    image: DownloadImage,
    scope: DownloadScope,
    ip_config: IpDeviceConfig | None = None,
    security: DeviceSecurity | None = None,
    tool_key: bytes | None = None,
    ip_secure: IpSecureConfig | None = None,
    disable_security: bool = False,
    routing_blocking: bool | None = None,
    application2: Application | None = None,
    factory_key: bytes | None = None,
) -> list[object]:
    """Select and materialize the scoped procedure before any device mutation.

    A secured download of a device with secured group addresses writes its security tables
    before the final restart; with ``tool_key`` it starts with the Security Mode and the Tool
    Key, and empties the tables of a device without secured group addresses; with
    ``disable_security`` it ends with emptied tables, the Security Mode off and the
    ``factory_key`` as the Tool Key (see :mod:`.secure_config`). ``application2`` is the product's second application program.
    ``ip_config`` is written by a full or application download and by a partial one it is
    passed to (the medium configuration changed since the device was loaded)."""
    controls = _resolve_procedure(application, master, image, scope, application2)
    if (
        ip_config is not None
        and scope in _IP_CONFIG_SCOPES
        and ip_config_applies(application)
    ):
        controls = with_ip_config_controls(application, controls, ip_config)
    if security is None:
        return controls
    if scope in _UNLOAD_SCOPES and unloads_by_master_reset(application):
        # Nothing goes with the reset: it empties the device, and one that takes the address
        # leaves none to write to.
        return controls
    if disable_security:
        position = insert_position(application, controls)
        p2p = bool(application.program.max_security_p2_pkey_table_entries)
        return [
            *controls[:position],
            *ip_plain_controls(application, factory_key),
            *plain_controls(p2p=p2p, factory_key=factory_key),
            *controls[position:],
        ]
    if routing_blocking is not None:
        position = insert_position(application, controls)
        controls = [
            *controls[:position],
            *routing_control_controls(block=routing_blocking),
            *controls[position:],
        ]
    if image.security_tables is not None:
        position = insert_position(application, controls)
        controls = [
            *controls[:position],
            *table_controls(image.security_tables),
            *controls[position:],
        ]
        proxy = image.security_tables.proxy
        if (
            proxy is not None
            and application.program.max_security_proxy_group_key_table_entries
        ):
            controls = with_security_proxy(controls, proxy)
    elif (
        tool_key is not None
        and scope not in _UNLOAD_SCOPES
        and application.program.max_security_group_key_table_entries
    ):
        # None of its group addresses is secured (any more): without this the device would keep
        # the keys of a former one, and secure the group objects that used it.
        position = insert_position(application, controls)
        controls = [
            *controls[:position],
            *table_controls(
                SecurityTables((), (), b""),
                clear_p2p=bool(application.program.max_security_p2_pkey_table_entries),
            ),
            *controls[position:],
        ]
    if ip_secure is not None:
        extra = ip_secure_controls(ip_secure)
        if extra:
            position = insert_position(application, controls)
            controls = [*controls[:position], *extra, *controls[position:]]
    if tool_key is not None:
        controls = [*commissioning_controls(tool_key), *controls]
    return controls


def _resolve_procedure(
    application: Application,
    master: MasterData | None,
    image: DownloadImage,
    scope: DownloadScope,
    application2: Application | None = None,
) -> list[object]:
    if scope is DownloadScope.PARTIAL:
        raise ValueError(
            "a partial download is resolved to its parts first (partial_scope)"
        )
    master_raw = master.raw if master is not None else None
    if scope in (DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL):
        from xknxeditor.namespaces.intermediate.procedure_type_t import ProcedureType

        if unloads_by_master_reset(application):
            # A factory reset, with the individual address for an unload of everything.
            return [
                LdCtrlMasterReset(
                    erase_code=_FACTORY_RESET
                    if scope is DownloadScope.UNLOAD_ALL
                    else _FACTORY_RESET_KEEP_ADDRESS,
                    channel_number=0,
                )
            ]
        # The mask's Unload procedure unloads the second program too.
        return resolve_download_controls(
            application,
            master_raw,
            procedure_type=ProcedureType.UNLOAD,
            scope=scope,
            parameter_values=image.procedure_parameters,
            module_controls=image.module_load_controls,
        )
    base = resolve_download_controls(
        application,
        master_raw,
        scope=scope,
        parameter_values=image.procedure_parameters,
        application2=application2,
        module_controls=image.module_load_controls,
    )
    return materialize_group_communication_controls(
        image,
        base,
        _object_types(application, master),
        scope,
        property_tables=property_group_tables(device_mask_version(application)),
    )


def _full_procedure(
    application: Application,
    master: MasterData | None,
    image: DownloadImage,
    application2: Application | None,
) -> list[object] | None:
    """The application's full Load procedure, for the group tables a partial one does not load
    and for its preview: a property it writes with different values is a step of the procedure
    even where the partial one writes it once (e.g. a handshake whose start is left out).
    ``None`` when it does not resolve."""
    try:
        return resolve_download_controls(
            application,
            master.raw if master is not None else None,
            scope=DownloadScope.FULL,
            parameter_values=image.procedure_parameters,
            application2=application2,
            module_controls=image.module_load_controls,
        )
    except DownloadError as exc:
        logger.debug("full procedure not resolved: %s", exc)
        return None


_PARTIAL_SCOPES = frozenset(
    {
        DownloadScope.PARAMETERS,
        DownloadScope.GROUP_COMMUNICATION,
        DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
    }
)


class _ScopeCheck(NamedTuple):
    """The scope :func:`_partial_scope` chose, and whether the device has the
    application loaded for a full procedure (see ``LoadProcedureRunner``)."""

    scope: DownloadScope
    application_loaded: bool = False


async def _partial_scope(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    application: Application,
    master: MasterData | None,
    scope: DownloadScope,
    confirm_full_download: Callable[[str], Awaitable[bool]] | None,
    application2: Application | None = None,
    mask_check: DeviceMaskCheck | None = None,
    manufacturer_check: ManufacturerCheck | None = None,
    tables: Sequence[TableState] = (),
) -> _ScopeCheck:
    """The scope to download after checking the device's application (and the product's second
    application program ``application2``), its mask with ``mask_check`` and its manufacturer
    with ``manufacturer_check``. For a partial scope also ``tables``, the group tables it does
    not load."""
    from .partial import (
        FullDownloadDeclined,
        check_group_tables,
        partial_download_refusal,
        require_fitting_mask,
        unknown_state_refusal,
    )
    from .programmer import DeviceProgrammer
    from .resources import bundled_mask_resources, mask_resources

    options = application.program.static.options
    mapped = bundled_mask_resources(device_mask_version(application))
    # BIM M112 product procedures reload by unloading/allocating absolute
    # segments. A "partial" still runs those AbsSegments; skipping Unload of
    # LSM 3 leaves a half-mapped application. They keep the full load, without
    # the code seed the device already holds.
    memory_mapped = mapped is not None and mapped.memory_mapped_lsm() is not None
    prefer = (
        scope in (DownloadScope.FULL, DownloadScope.APPLICATION)
        and options is not None
        and options.prefer_partial_download_if_application_loaded
    )
    if scope not in _PARTIAL_SCOPES and not prefer:
        return _ScopeCheck(scope)
    resources = mask_resources(master, device_mask_version(application))
    mask_check = mask_check or DeviceMaskCheck(application, master)
    while True:
        manager = _connection_manager(xknx, address, security)
        try:
            programmer = DeviceProgrammer(await manager.open())
            memory_services(application, master).apply(programmer)
            await require_fitting_mask(programmer, mask_check)
            if manufacturer_check is not None and not await manufacturer_check.compare(
                programmer
            ):
                # Asked once more over a new connection, then no more.
                continue
            refusal = await partial_download_refusal(
                programmer, application, resources, application2, mask_check
            )
            reason = None if refusal is None else refusal.reason
            if reason is None and scope in _PARTIAL_SCOPES:
                await check_group_tables(programmer, tables)
        except UnknownLoadState as exc:
            refusal = (
                None if prefer else unknown_state_refusal(exc, resources, application2)
            )
            if refusal is None:
                raise
            reason = refusal.reason
        except ManagementConnectionError as exc:
            if not prefer:
                raise
            refusal = None
            reason = f"device not reachable for a partial download: {exc}"
        finally:
            await manager.close()
        break
    if scope in _PARTIAL_SCOPES:
        if refusal is not None:
            logger.warning("download: %s", reason)
            raise refusal
        return _ScopeCheck(scope)
    if reason is None:
        logger.info(
            "download: trying a partial download because of "
            "PreferPartialDownloadIfApplicationLoaded"
        )
        if memory_mapped:
            return _ScopeCheck(scope, application_loaded=True)
        return _ScopeCheck(DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION)
    logger.info("download: %s", reason)
    if (
        options is not None
        and options.prompt_before_full_download
        and confirm_full_download is not None
        and not await confirm_full_download(reason)
    ):
        raise FullDownloadDeclined(
            "Aborting on user request (PromptBeforeFullDownload)"
        )
    return _ScopeCheck(scope)


def _tables_left_out(
    application: Application,
    master: MasterData | None,
    image: DownloadImage,
    scope: DownloadScope,
    controls: Sequence[object],
    application2: Application | None,
) -> tuple[TableState, ...]:
    """The group tables a partial download with ``controls`` relies on being loaded; none for
    another scope."""
    if scope not in _PARTIAL_SCOPES:
        return ()
    from .partial import tables_left_out

    full = _full_procedure(application, master, image, application2)
    if full is None:
        return ()
    return tables_left_out(
        full,
        controls,
        _object_types(application, master),
        device_mask_version(application),
    )


_TABLE_SCOPES = frozenset(
    {
        DownloadScope.FULL,
        DownloadScope.APPLICATION,
        DownloadScope.GROUP_COMMUNICATION,
        DownloadScope.PARAMETERS_AND_GROUP_COMMUNICATION,
    }
)


async def _device_association_format(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    image: DownloadImage,
    scope: DownloadScope,
    *,
    strict: bool = True,
) -> DownloadImage:
    """``image`` with its association table in the format the device reports.

    When the device does not tell the format, ``strict`` raises :class:`ImageError`: the
    table would otherwise be written in a guessed format the device may read wrong. When it
    does not answer, the connection's error is raised. A read-only preview passes
    ``strict=False`` and keeps the image's format in both cases."""
    segment = image.relative_segment(ResourceObjectType.OBJECT_ASSOCIATION_TABLE)
    # An empty table is the same in both formats.
    if scope not in _TABLE_SCOPES or segment is None or not segment.associations:
        return image
    from .programmer import DeviceProgrammer

    manager = _connection_manager(xknx, address, security)
    try:
        programmer = DeviceProgrammer(await manager.open())
        try:
            wide = await programmer.read_association_table_format()
        except (ImageError, ManagementConnectionError) as exc:
            if not strict:
                logger.warning(
                    "preflight: cannot tell which association table format %s uses, the "
                    "preview keeps the image's format: %s",
                    address,
                    exc,
                )
                return image
            if isinstance(exc, ManagementConnectionError):
                logger.warning(
                    "download: cannot tell which association table format %s uses: %s",
                    address,
                    exc,
                )
                raise
            raise ImageError(
                f"Cannot tell which association table format {address} uses, so its "
                f"group links are not written: {exc}"
            ) from exc
    finally:
        await manager.close()
    logger.debug("download: device association table format %d", 1 if wide else 0)
    return image.with_association_table_format(wide)


def prepared_controls(
    application: Application,
    prepared: PreparedDownload,
    master: MasterData | None = None,
    application2: Application | None = None,
) -> list[object]:
    """Materialize a complete offline plan using the download's procedure resolution."""
    return prepared.materialize(
        _resolve_controls(
            application,
            master,
            prepared.image,
            DownloadScope.FULL,
            application2=application2,
        ),
        DownloadScope.FULL,
    )


async def _check_prepared_association_format(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    prepared: PreparedDownload,
) -> None:
    from .programmer import DeviceProgrammer

    manager = _connection_manager(xknx, address, security)
    try:
        programmer = DeviceProgrammer(await manager.open())
        wide = await programmer.read_association_table_wide()
    finally:
        await manager.close()
    if wide is not None and wide != prepared.association_wide:
        raise ImageError(
            f"The device association format differs from the prepared image: {address} "
            f"describes format {1 if wide else 0}, the image has format "
            f"{1 if prepared.association_wide else 0}"
        )


def _object_types(
    application: Application, master: MasterData | None
) -> dict[int, int]:
    return (
        mask_object_types(
            master.raw,
            device_mask_version(application),
            legacy=legacy_configuration(application),
        )
        if master is not None
        else {}
    )


def _apdu_overhead(security: DeviceSecurity | None) -> int:
    """Wire APDU overhead a secure session adds around each plaintext APDU."""
    return apdu_overhead(security)


def _authorize_levels(
    application: Application,
    master: MasterData | None,
    security: DeviceSecurity | None,
) -> int:
    """Access-protection levels to authorize for, or 0 to skip A_Authorize.

    A secure session authenticates with its tool key, so plaintext A_Authorize
    is not used there; otherwise the mask version's ``AuthorizeLevels`` (from the
    master data) decides. Unknown (no master data) means 0: no authorize.
    """
    if security is not None:
        return 0
    if master is None:
        return 0
    return mask_authorize_levels(
        master.raw,
        device_mask_version(application),
        legacy=legacy_configuration(application),
    )


def _property_services(
    application: Application,
    master: MasterData | None,
    security: DeviceSecurity | None,
) -> bool:
    """BCU1 masks have no property services. Unknown masks keep the probes.

    A device reached with ``security`` has them whatever its mask's management model says: its
    keys are properties of its Security Interface Object. That holds for the line couplers
    MV-0912 and MV-091A, which are managed like a BCU 1."""
    if security is not None:
        return True
    program = getattr(application, "program", None)
    mask_version = getattr(program, "mask_version", None)
    if not isinstance(mask_version, str):
        return True
    raw = master.raw if master is not None else None
    return mask_has_property_services(raw, mask_version)


def _with_mask_memory(
    image: DownloadImage, application: Application, master: MasterData | None
) -> DownloadImage:
    """``image`` with the memory segments of the device's mask from the master data."""
    if master is None or getattr(image, "mask_memory", True):
        return image
    configuration = mask_configuration(
        master.raw,
        device_mask_version(application),
        legacy=legacy_configuration(application),
    )
    segments = configuration.memory_segments if configuration is not None else None
    ranges = tuple(
        (segment.location.start_address, segment.length)
        for segment in (segments.memory_segment if segments is not None else ())
        if segment.location is not None
        and segment.location.address_space is ResourceAddrSpace.STANDARD_MEMORY
        and segment.location.start_address is not None
        and segment.length
    )
    return replace(image, mask_memory=ranges) if ranges else image


_UNLOAD_SCOPES = frozenset({DownloadScope.UNLOAD, DownloadScope.UNLOAD_ALL})


async def _after_unload_procedure(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    application: Application,
    master: MasterData | None,
    access_key: int,
    *,
    unload_address: bool,
    in_programming_mode: bool,
    restarted: bool,
) -> None:
    """What an unload does after the Unload procedure (see :mod:`.unload`): on the device
    connection it removes the project's access key, and the programming mode, the additional
    addresses and the serial number are seen to; then the address of an unload of everything
    is written."""
    from .commissioning import set_programming_mode
    from .resources import mask_resources
    from .unload import (
        ProgrammingModeGuard,
        on_device_connection,
        unloaded_address,
        write_unloaded_address,
    )

    mask = device_mask_version(application)
    raw = master.raw if master is not None else None
    levels = _authorize_levels(application, master, security)
    unlock = access_key != FREE_ACCESS_KEY and levels > 0
    serial: bytes | None = None
    resources = mask_resources(master, mask)

    async def authorize(programmer: DeviceProgrammer) -> int:
        if levels == 0:
            return 0
        return await programmer.authorize_best(
            access_key, swapped=swapped_access_key(application)
        )

    async def switch_off() -> None:
        # With the resources it was switched on with.
        assert resources is not None
        manager = _connection_manager(xknx, address, security)
        try:
            programmer = DeviceProgrammer(
                await manager.open(), apdu_overhead=_apdu_overhead(security)
            )
            await authorize(programmer)
            await set_programming_mode(programmer, resources, False)
        finally:
            await manager.close()

    async with ProgrammingModeGuard(
        address, None if in_programming_mode else switch_off
    ) as guard:
        if unload_address or unlock or not restarted:
            manager = _connection_manager(xknx, address, security)
            try:
                programmer = DeviceProgrammer(
                    await manager.open(), apdu_overhead=_apdu_overhead(security)
                )
                level = await authorize(programmer)
                if unlock:
                    logger.info("download: unlocking %s", address)
                    for locked in range(level, levels):
                        await programmer.key_write(locked, FREE_ACCESS_KEY)
                serial = await on_device_connection(
                    programmer,
                    resources,
                    unload_address=unload_address,
                    in_programming_mode=in_programming_mode,
                    restarted=restarted,
                    own_address=xknx.current_address,
                    guard=guard,
                )
            finally:
                await manager.close()
        if unload_address:
            await write_unloaded_address(
                xknx,
                unloaded_address(raw, mask),
                serial,
                current=address,
                guard=guard,
            )


# Erase codes of a Master Reset: the factory state, with and without the individual address.
_FACTORY_RESET = 2
_FACTORY_RESET_KEEP_ADDRESS = 7
# The mask of a device that only takes secured management.
_LOCKED_SECURE_MASK = "MV-FFFF"


def unloads_by_master_reset(application: Application) -> bool:
    """Whether an unload resets the device to its factory state (a Master Reset) instead of
    running the mask's Unload procedure: a device with KNX Data Secure, which has to give up its
    Tool Key."""
    program = application.program
    return bool(getattr(program, "is_secure_enabled", False)) or (
        device_mask_version(application) == _LOCKED_SECURE_MASK
    )


def _with_second_program(
    image: DownloadImage, application2: Application | None
) -> DownloadImage:
    """``image`` with the segments of the second application program ``application2``, which
    the procedure loads with the application."""
    return image if application2 is None else with_second_program(image, application2)


def _interrupted(
    address: IndividualAddress,
    scope: DownloadScope,
    cause: BaseException,
    *,
    tool_key_loaded: bool = False,
    tool_key_sent: bool = False,
) -> PartialDownloadError:
    """The error of a download or unload that ended for ``cause`` after it had begun to write
    the device."""
    unload = scope in _UNLOAD_SCOPES
    canceled = isinstance(cause, asyncio.CancelledError)
    return PartialDownloadError(
        f"{'Unloading' if unload else 'Downloading'} {address} "
        f"{'was canceled' if canceled else 'failed'} after it had started writing the device, "
        "so it may be left in an inconsistent, partially loaded state - "
        f"{'unload it again or ' if unload else ''}re-download it to restore a working state."
        + ("" if canceled else f" Cause: {cause}"),
        tool_key_loaded=tool_key_loaded,
        tool_key_sent=tool_key_sent,
        unload=unload,
    )


def _reject_address_scope(scope: DownloadScope) -> None:
    if scope.individual_address_only:
        raise UnsupportedProcedureError(
            f"scope {scope.name} is downloaded by download_individual_address"
        )


async def _device_descriptor(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    other_key: Callable[[int], Awaitable[None]] | None = None,
) -> int | None:
    """The device descriptor (mask version) of the device at ``address``, or ``None`` when
    a full download may assign the address: no device is there.

    Opens a point-to-point connection (secured when ``security`` is set) and reads
    the device descriptor. Only a device that acknowledges nothing is not there. One that
    refuses the connection (:class:`DeviceBusyError`) or does not answer as expected
    (:class:`AddressUsedByOtherDevice`) uses the address; any other failure is raised as it
    is. A frame the interface did not confirm in time (a slow or broken connection) tells
    nothing about the device and raises :class:`InterfaceNotConfirming`.

    A device that answers none of the keys is asked in the clear, and ``other_key`` called with
    its descriptor, which may raise (its serial number may be taken over). It may also be the one
    in programming mode, with the address already: it can be assigned the address again.
    """
    from .commissioning import devices_in_programming_mode
    from .data_secure import SecureProgrammingError
    from .errors import InterfaceNotConfirming
    from .programmer import DeviceProgrammer
    from .timeouts import bus_timeouts, confirmation_timed_out

    manager = _connection_manager(xknx, address, security)
    # A device that answered to its key is there.
    answered = False
    try:
        connection = await manager.open()
        answered = security is not None
        return await DeviceProgrammer(connection).read_device_descriptor()
    except ManagementAckTimeout as exc:
        if answered:
            raise AddressUsedByOtherDevice(address, str(exc)) from exc
        return None
    except (ManagementConnectionError, DownloadError) as exc:
        if confirmation_timed_out(exc):
            raise InterfaceNotConfirming(
                f"{address}: the interface did not confirm sending to the device within "
                f"{bus_timeouts().confirmation:g} s (L_Data.con), so whether the device "
                "is there is unknown"
            ) from exc
        if isinstance(exc, ManagementConnectionRefused) and not isinstance(
            exc, ConnectionEndedUnanswered
        ):
            raise DeviceBusyError(address) from exc
        if isinstance(exc, ManagementConnectionTimeout | ConnectionEndedUnanswered):
            raise AddressUsedByOtherDevice(address, str(exc)) from exc
        if security is None or not isinstance(exc, SecureProgrammingError):
            raise
        key_error = exc
    finally:
        await manager.close()
    # Asked in the clear for its mask. It acknowledged the requests with the keys, so a device is
    # there also when it says nothing now.
    descriptor: int | None = None
    with contextlib.suppress(AddressUsedByOtherDevice):
        descriptor = await _device_descriptor(xknx, address, None)
    if descriptor is not None and other_key is not None:
        await other_key(descriptor)
    if set(await devices_in_programming_mode(xknx)) == {address}:
        return None
    raise AddressUsedByOtherDevice(address, str(key_error)) from key_error


async def _device_serial_number(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    stored: bytes | None,
    manufacturer_check: ManufacturerCheck | None = None,
) -> tuple[bytes | None, bytes | None]:
    """The serial number of the device at ``address``, or ``None`` when it cannot be read: the
    download goes on without it. On a connection of its own, so a device that does not answer
    disturbs nothing else; on a second one when the first read fails and there is a number to
    compare it with (``stored``, the project's). Also the key the device was reached with (None
    in the clear). ``manufacturer_check`` refuses a device of another manufacturer before, over
    the same connection."""
    reads_left = SERIAL_NUMBER_READS if tells_apart(stored) else 1
    while reads_left > 0:
        manager = _connection_manager(xknx, address, security)
        reads_left -= 1
        try:
            programmer = DeviceProgrammer(await manager.open())
            if manufacturer_check is not None and not await manufacturer_check.compare(
                programmer
            ):
                # The serial number was not asked for yet.
                reads_left += 1
                continue
            serial = await programmer.read_property(0, PID_SERIAL_NUMBER) or None
            key = getattr(manager, "active_key", None) if security is not None else None
            return serial, key
        except OtherManufacturer:
            raise
        except (ManagementConnectionError, DownloadError) as exc:
            logger.info("download: serial number of %s not readable: %s", address, exc)
        finally:
            await manager.close()
    return None, None


async def _check_serial_number(
    address: IndividualAddress,
    found: bytes | None,
    stored: bytes | None,
    confirm: Callable[[bytes, bytes], Awaitable[bool]] | None,
    *,
    key: bytes | None = None,
) -> None:
    """Whether the device at ``address``, which has the serial number ``found``, is the
    project's, which has ``stored``. Unless one of them is missing or cannot tell a device
    apart, ``confirm`` is asked with both when they differ, before anything is written: yes
    raises :class:`SerialNumberTakenOver` (the download starts again with it; ``key`` see
    there), no :class:`SerialNumberDeclined`; without ``confirm``
    :class:`SerialNumberMismatchError`."""
    error = other_device(address, found, stored)
    if error is not None:
        await _ask_about_other_device(address, error, confirm, key=key)


async def _ask_about_other_device(
    address: IndividualAddress,
    error: SerialNumberDiffers,
    confirm: Callable[[bytes, bytes], Awaitable[bool]] | None,
    *,
    key: bytes | None = None,
) -> NoReturn:
    """Ask ``confirm`` whether to take over the serial number of the other device, see
    :func:`_check_serial_number`. With no connection open, as the answer may take long."""
    if confirm is None:
        raise error
    logger.info("download: %s", error)
    if not await confirm(error.found, error.stored):
        raise SerialNumberDeclined(
            f"The serial number {error.found.hex().upper()} of the device at {address} was "
            "not taken over."
        ) from error
    raise SerialNumberTakenOver(error.found, has_address=True, key=key) from error


async def _learn_device_mask(
    xknx: XKNX,
    individual_address: IndividualAddressableType,
    security: DeviceSecurity | None,
    application: Application,
    mask_check: DeviceMaskCheck | None = None,
) -> None:
    """For a System 300 application that does not name its configuration, read the device's
    management descriptor (PID 72), which selects it: the mask's procedures and resources
    are those of the configuration. ``mask_check`` refuses a device of another type first,
    whose descriptor says nothing about the application."""
    if not system300_mask_unresolved(application):
        return
    from .programmer import DeviceProgrammer

    manager = _connection_manager(xknx, IndividualAddress(individual_address), security)
    try:
        programmer = DeviceProgrammer(await manager.open())
        if mask_check is not None:
            await mask_check.read(programmer)
        descriptor = await programmer.read_property(0, _PID_MANAGEMENT_DESCRIPTOR)
    except IncompatibleMaskVersion:
        raise
    except (ManagementConnectionError, DownloadError) as exc:
        logger.debug("download: management descriptor not readable: %s", exc)
        return
    finally:
        await manager.close()
    learn_device_mask(application, descriptor)
    logger.info(
        "download: System 300 configuration %s", device_mask_version(application)
    )


def _for_the_device[**P, T](
    operation: Callable[P, Awaitable[T]],
) -> Callable[P, Awaitable[T]]:
    """Run ``operation`` (``xknx``, ``individual_address``, ``application``, …) with the
    connections to the device opened as its application needs (see
    :func:`.management_transport.negative_connect_confirmations`)."""
    from .management_transport import negative_connect_confirmations

    signature = inspect.signature(operation)

    @functools.wraps(operation)
    async def run(*args: P.args, **kwargs: P.kwargs) -> T:
        bound = signature.bind(*args, **kwargs).arguments
        application: Any = bound["application"]
        with negative_connect_confirmations(
            bound["xknx"],
            IndividualAddress(bound["individual_address"]),
            getattr(application, "id", None),
        ):
            return await operation(*args, **kwargs)

    return run


@_for_the_device
async def download(
    xknx: XKNX,
    individual_address: IndividualAddressableType,
    application: Application,
    *,
    master: MasterData | None = None,
    device: SeedDevice | None = None,
    image: DownloadImage | None = None,
    prepared: PreparedDownload | None = None,
    group_communication: GroupCommunication | None = None,
    scope: DownloadScope = DownloadScope.FULL,
    parameter_values: Mapping[str, str] | None = None,
    max_apdu_length: int | None = None,
    expected_descriptor: int | None = None,
    security: DeviceSecurity | None = None,
    commission: bool = False,
    commission_serial_number: bytes | None = None,
    commission_domain_address: bytes | None = None,
    commission_ip_system_broadcast: bool = False,
    commission_serial_number_known: bool = False,
    confirm_serial_number: Callable[[bytes, bytes], Awaitable[bool]] | None = None,
    project_serial_number: bytes | None = None,
    confirm_shared_serial_number: Callable[[], Awaitable[bool]] | None = None,
    confirm_other_device: Callable[[bytes, bytes], Awaitable[bool]] | None = None,
    progress: Callable[[int, int], None] | None = None,
    confirm_full_download: Callable[[str], Awaitable[bool]] | None = None,
    ip_config: IpDeviceConfig | None = None,
    tool_key: bytes | None = None,
    ip_secure: IpSecureConfig | None = None,
    disable_security: bool = False,
    factory_key: bytes | None = None,
    routing_blocking: bool | None = None,
    memory_service_count: int | None = None,
    interface_max_apdu_length: int | None = None,
    application2: Application | None = None,
    access_key: int = FREE_ACCESS_KEY,
    in_programming_mode: bool = False,
    waiting: Callable[[], None] | None = None,
    memory_progress: Callable[[int, int], None] | None = None,
    product_id: str | None = None,
    long_frame_lost: Callable[[], None] | None = None,
) -> DownloadResult:
    """Download ``application`` into the device at ``individual_address``.

    Assembles the download image (applying ``parameter_values`` on top of the
    application defaults), resolves the Load Procedure (merging the application's
    fragments into the mask version's default procedure from ``master`` for
    default/merged procedure styles) and runs it. The transport connection is
    opened and closed following the procedure's Connect/Disconnect/Restart
    controls. ``scope`` selects a full or partial download.

    ``max_apdu_length`` defaults to ``None``, which negotiates the length from the
    device (reading its maximum APDU length once, for larger and fewer telegrams),
    within ``interface_max_apdu_length`` (the connecting interface's maximum) when
    given; pass a fixed integer to override. A device whose mask version does not fit the
    application (see :mod:`.mask_check`) gets nothing written: the download fails with
    :class:`~.mask_check.IncompatibleMaskVersion`. ``expected_descriptor`` (the device
    descriptor type 0, e.g. ``0x07B0`` for a System B device) is checked against
    the device before any write when given, guarding against programming the wrong
    device.

    Pass a pre-built ``image`` to skip assembly (e.g. one an editor built from its
    live evaluator); otherwise it is built from ``device``/``parameter_values``.
    ``master`` (``registry.master``) is required for applications with a default
    or merged procedure style.

    ``commission`` enables full-download commissioning of a virgin device: for a
    :data:`~.scope.DownloadScope.FULL` download, if no device answers at
    ``individual_address``, the address is written to the single device currently
    in programming mode before the application is downloaded - or, with
    ``commission_serial_number``, to the device with that KNX serial number. A KNX RF
    device gets ``commission_domain_address`` as well (see :mod:`.rf_commissioning`), secured
    with ``security`` when it is addressed by serial number; a KNX IP device its routing
    multicast address (also with the backbone key) by serial number, by system broadcast with
    ``commission_ip_system_broadcast``. A device in programming mode gets the address before
    the one with the serial number, unless ``commission_serial_number_known`` or, with
    ``security``, when it is a new one that is not the project's;
    ``confirm_serial_number`` is asked when the secured device in programming mode has another
    serial number, ``confirm_shared_serial_number`` before the address goes to the device with
    ``commission_serial_number`` (see :func:`.commissioning.program_individual_address`).
    A device that got the address through programming mode, or is in that mode when it has the
    address already or gets it by serial number, is restarted and waited for before its application is loaded, as ETS does; not a
    KNX RF device.
    Without it, the device must already carry ``individual_address`` (a partial
    download always requires that). ``xknx`` has to be started.

    A device of another manufacturer than the application's gets nothing of the application
    written: the download fails with :class:`~.errors.OtherManufacturer`. ``product_id``, the id
    of the product or its hardware, adds manufacturers the device may name (see
    :func:`~.manufacturer_check.accepted_manufacturers`). It is not compared for an unload, nor
    when an application program has ``LegacyDoNotCheckManufacturerId``.

    When a device answers at the address with another serial number than
    ``project_serial_number``, ``confirm_other_device`` is asked with both before anything is
    written (see :func:`_check_serial_number`); an unload asks nobody and fails with
    :class:`~.errors.SerialNumberDiffers`. A partial download asks only about a device that runs
    the application.

    A :data:`~.scope.DownloadScope.UNLOAD_ALL` download runs the Unload procedure
    over the device address and then resets the individual address to the default
    (15.15.255); the single device in programming mode is reset. ``master`` is
    required to resolve the Unload procedure. A device with KNX Data Secure is reset to
    its factory state instead (a Master Reset; with its individual address for
    ``UNLOAD_ALL``, which the result reports as ``factory_reset`` once the device has
    confirmed it, else as ``reset_unconfirmed``). Canceling an unload after such a reset was
    sent ends it with that result, as the reset can't be called back.

    A partial download first checks that the device runs the application and fails with
    :class:`~.partial.DifferentProgramLoaded` otherwise (its subclass
    :class:`~.partial.ProgramNotLoaded` when the program is not completely loaded), and with
    :class:`~.partial.GroupTablesNotLoaded` when the device tells that its address or
    association table is not loaded and the download does not load it. An application that prefers a
    partial download (``PreferPartialDownloadIfApplicationLoaded``) gets one on a full
    download when that check passes; when it does not, the full download asks
    ``confirm_full_download`` with the reason first if the application wants that
    (``PromptBeforeFullDownload``).

    ``tool_key`` is the device's Tool Key from the project, for a secured download (``security``):
    a device that still uses its FDSK (secure commissioning) or the key the session tried first
    gets it written, after the Security Mode is switched on. ``security`` then carries the key
    the device is expected to use and, as alternatives, the others (e.g. the FDSK). The result
    tells whether the device uses ``tool_key`` at the end, and its next Sequence Number.

    ``disable_security`` switches a device whose secure commissioning was deactivated to plain
    communication, over the secured connection with the key it still holds (``security``).
    ``factory_key`` is its FDSK, when it is known: the device gets it back as its Tool Key then,
    and the result tells whether it uses it at the end (``factory_key_restored``).

    ``routing_blocking`` blocks (``True``) or routes (``False``) point-to-point and broadcast
    messages on both sides of a coupler with the security extensions (KNX AN192); ``None``
    leaves them.

    ``application2`` is the product's second application program (the PEI program of a
    Hardware2Program with two ApplicationProgramRefs): a full download loads it with the
    application, a partial one checks that the device runs it.

    ``access_key`` is the project's key a device with access protection is authorized with;
    an unload removes it from the device again. Around the Unload procedure (see
    :mod:`.unload`), an unload of everything writes the mask's unloaded address by the serial
    number read from the device, else to the device in programming mode: with
    ``in_programming_mode`` the user puts it there first (``waiting`` is called while none is,
    and it has to be the device at ``individual_address``), otherwise the unload switches it
    on itself.

    ``progress`` is called ``(done, total)`` in load controls after each control,
    ``memory_progress`` ``(done, total)`` in octets while a control writes memory (see
    :meth:`.procedure.LoadProcedureRunner.run`). ``long_frame_lost`` is called after an attempt
    in which a long frame got no answer: something on the way may pass less than it told.
    """
    if tool_key is not None and security is None:
        raise DownloadError("writing the Tool Key needs a secured download")
    if ip_secure is not None and security is None:
        raise DownloadError("writing IP Secure settings needs a secured download")
    if disable_security and (security is None or tool_key is not None):
        raise DownloadError(
            "switching a device to plain communication needs its key and no new Tool Key"
        )
    if factory_key is not None and not disable_security:
        raise DownloadError(
            "a device only gets its FDSK back when it is switched to plain communication"
        )
    prepared_steps: list[object] = []
    if prepared is not None:
        prepared.check_scope(scope, writing=True)
        if (
            any(
                value is not None
                for value in (security, tool_key, ip_secure, routing_blocking)
            )
            or disable_security
        ):
            raise UnsupportedProcedureError(
                "prepared security configuration is unavailable"
            )
        if image is not None and image != prepared.image:
            raise ImageError("image conflicts with prepared download")
        image = prepared.image
        prepared_steps = prepared.materialize(
            _resolve_controls(
                application, master, image, scope, ip_config, application2=application2
            ),
            scope,
        )
    _reject_address_scope(scope)
    mask_check = DeviceMaskCheck(application, master)
    await _learn_device_mask(
        xknx, individual_address, security, application, mask_check
    )
    if image is None:
        logger.debug("download: assembling image (scope=%s)", scope.name)
        image = build_image(
            application,
            device=device,
            parameter_values=parameter_values,
            group_communication=group_communication,
        )
    else:
        logger.debug("download: using pre-built image (scope=%s)", scope.name)
    if prepared is None:
        image = _with_second_program(
            _with_mask_memory(image, application, master), application2
        )
    controls = _resolve_controls(
        application,
        master,
        image,
        scope,
        ip_config,
        security,
        tool_key,
        ip_secure,
        disable_security,
        routing_blocking if security is not None else None,
        application2,
        factory_key,
    )
    if prepared is not None:
        controls = prepared_steps
    address = IndividualAddress(individual_address)
    apdu_ceiling, negotiate_apdu = _apdu_settings(
        max_apdu_length, interface_max_apdu_length
    )
    object_types = _object_types(application, master)
    authorize_levels = _authorize_levels(application, master, security)
    commissioning = commission and scope is DownloadScope.FULL
    manufacturer_check = (
        None
        if scope in _UNLOAD_SCOPES
        else ManufacturerCheck(
            address,
            application,
            mask_check=mask_check,
            master=master,
            application2=application2,
            product_id=product_id,
            property_services=_property_services(application, master, security),
        )
    )
    # Commissioning compares the serial number before it assigns the address.
    serial_check = SerialNumberCheck(
        address,
        None if commissioning else project_serial_number,
        property_services=_property_services(application, master, security),
    )

    def new_runner(
        image: DownloadImage,
        manager: ConnectionManager,
        memory_cap: int | None,
        application_loaded: bool = False,
    ) -> LoadProcedureRunner:
        """A runner of the procedure as resolved so far."""
        return LoadProcedureRunner(
            application,
            image,
            connection_manager=manager,
            max_apdu_length=apdu_ceiling,
            controls=controls,
            object_types=object_types,
            scope=scope,
            expected_descriptor=expected_descriptor,
            mask_check=mask_check,
            manufacturer_check=manufacturer_check,
            serial_check=serial_check,
            negotiate_apdu=negotiate_apdu,
            apdu_overhead=_apdu_overhead(security),
            authorize_levels=authorize_levels,
            memory_service_count=memory_cap,
            property_services=_property_services(application, master, security),
            application_loaded=application_loaded,
            application2=application2,
            access_key=access_key,
        )

    async def other_key(descriptor: int) -> None:
        """The device at the address accepts none of the keys: a replacement has another
        serial number."""
        mask_check.check(descriptor)
        if not _property_services(application, master, security):
            return
        serial, _ = await _device_serial_number(
            xknx, address, None, project_serial_number
        )
        await _check_serial_number(
            address, serial, project_serial_number, confirm_other_device
        )

    commissioned_serial: bytes | None = None
    found = (
        await _device_descriptor(xknx, address, security, other_key)
        if commissioning
        else None
    )
    answering_serial: bytes | None = None
    if found is not None:
        mask_check.check(found)
        if _property_services(application, master, security):
            answering_serial, key = await _device_serial_number(
                xknx, address, security, project_serial_number, manufacturer_check
            )
            await _check_serial_number(
                address,
                answering_serial,
                project_serial_number,
                confirm_other_device,
                key=key,
            )
        if commission_domain_address is None or len(commission_domain_address) != 6:
            from .commissioning import restart_in_programming_mode

            # Not a KNX RF device: that one is left running, as with a new address.
            await restart_in_programming_mode(xknx, address, security)
    elif commissioning:
        from .commissioning import distinct_serial_number, program_individual_address

        # A procedure that cannot run is found before the device gets the address.
        new_runner(
            image, _connection_manager(xknx, address, security), None
        ).prevalidate()
        serial_number = distinct_serial_number(commission_serial_number)
        logger.info(
            "download: no device answered at %s; assigning the address to the "
            "device %s",
            address,
            "by serial number" if serial_number is not None else "in programming mode",
        )
        commissioned_serial = await program_individual_address(
            xknx,
            address,
            serial_number=serial_number,
            domain_address=commission_domain_address,
            security=security,
            ip_system_broadcast=commission_ip_system_broadcast,
            serial_number_known=commission_serial_number_known,
            confirm_serial_number=confirm_serial_number,
            project_serial_number=project_serial_number,
            confirm_shared_serial_number=confirm_shared_serial_number,
            mask_check=mask_check,
            restart=True,
        )
    if prepared is not None:
        await _check_prepared_association_format(xknx, address, security, prepared)
    master_reset = scope in _UNLOAD_SCOPES and unloads_by_master_reset(application)
    if scope is DownloadScope.UNLOAD_ALL and in_programming_mode and not master_reset:
        from .commissioning import wait_for_programming_mode

        logger.info("download: waiting for the device in programming mode")
        (found,) = await wait_for_programming_mode(xknx, waiting)
        if found != address:
            raise OtherDeviceInProgrammingMode(found, address)
    checked = (
        _ScopeCheck(scope)
        if prepared is not None
        else await _partial_scope(
            xknx,
            address,
            security,
            application,
            master,
            scope,
            confirm_full_download,
            application2,
            mask_check,
            manufacturer_check,
            _tables_left_out(application, master, image, scope, controls, application2),
        )
    )
    application_loaded = checked.application_loaded
    if checked.scope is not scope:
        scope = checked.scope
        controls = _resolve_controls(
            application,
            master,
            image,
            scope,
            ip_config,
            security,
            tool_key,
            ip_secure,
            disable_security,
            routing_blocking if security is not None else None,
            application2,
            factory_key,
        )
    adapted = (
        image
        if prepared is not None
        else await _device_association_format(xknx, address, security, image, scope)
    )
    if adapted is not image:
        image = adapted
        controls = _resolve_controls(
            application,
            master,
            image,
            scope,
            ip_config,
            security,
            tool_key,
            ip_secure,
            disable_security,
            routing_blocking if security is not None else None,
            application2,
            factory_key,
        )
    logger.debug(
        "download: %s -> %d load controls, apdu=%s secure=%s",
        address,
        len(controls),
        f"negotiate (at most {apdu_ceiling})" if negotiate_apdu else apdu_ceiling,
        security is not None,
    )

    # Size the frames from the negotiated APDU first; when a long one gets no answer (the
    # path passes less, or some firmwares advertise more than they accept), retry the whole
    # download with progressively shorter ones. A caller that already learned the limit
    # passes it as ``memory_service_count`` to start there and skip the discovery retry.
    if memory_service_count is not None:
        logger.info(
            "download: %s starting at a learned %d-octet memory-service cap",
            address,
            memory_service_count,
        )
    runner: LoadProcedureRunner | None = None
    manager: ConnectionManager | None = None
    used_memory_cap: int | None = None
    # Whether any attempt began to write: each one starts with a runner of its own.
    writes_begun = False
    # Whether the device took the new Tool Key in any attempt, or it was at least sent.
    key_loaded = False
    key_sent = False
    canceled = False
    different: SerialNumberDiffers | None = None
    different_key: bytes | None = None
    try:
        memory_cap = memory_service_count
        for attempt in itertools.count():
            manager = _connection_manager(xknx, address, security)
            failed = runner
            runner = new_runner(image, manager, memory_cap, application_loaded)
            if failed is not None:
                runner.repeats(failed)
            try:
                await runner.run(progress, memory_progress)
                used_memory_cap = memory_cap if runner.shortened else None
                break
            except (IncompatibleMaskVersion, OtherManufacturer):
                # Found on the first connection, before anything was written.
                raise
            except SerialNumberDiffers as exc:
                # So was this one. Asked about below, once the connection is closed.
                runner.state_mutated = False
                different = exc
                if security is not None:
                    different_key = getattr(manager, "active_key", None)
                break
            except Exception as exc:
                # Four attempts at most when none of them can be shorter.
                again = _next_memory_cap(
                    runner,
                    exc,
                    memory_cap,
                    repeat=attempt < len(MEMORY_SERVICE_FALLBACKS),
                )
                if again is not None:
                    (memory_cap,) = again
                    logger.warning(
                        "download: %s left a frame unanswered; retrying on a fresh connection "
                        "with %s. Cause: %s",
                        address,
                        "the same frame length"
                        if memory_cap is None
                        else f"a {memory_cap}-octet memory-service cap",
                        exc,
                    )
                    continue
                # A failure after the procedure began writing the device may leave it in a
                # partially loaded, inconsistent state. Flag that so the caller can warn the
                # user. The original failure is kept both as the cause and inside the message
                # so it is never lost from any log sink.
                if (
                    writes_begun
                    or runner.state_mutated
                    or isinstance(exc, _MEMORY_FAILURES)
                ):
                    raise _interrupted(
                        address,
                        scope,
                        exc,
                        tool_key_loaded=key_loaded or runner.tool_key_loaded,
                        tool_key_sent=key_sent or runner.tool_key_sent,
                    ) from exc
                raise
            finally:
                writes_begun = writes_begun or runner.state_mutated
                key_loaded = key_loaded or runner.tool_key_loaded
                key_sent = key_sent or runner.tool_key_sent
                if long_frame_lost is not None and runner.lost_long_frames:
                    long_frame_lost()
                # Ensure the connection is closed even if the procedure omits a trailing
                # Disconnect or fails partway through.
                await manager.close()
    except asyncio.CancelledError as exc:
        # A reset that was sent can't be called back: an unload ends with what is known of it.
        if scope not in _UNLOAD_SCOPES or runner is None or not runner.reset_sent:
            # Canceled, also while a connection closes between two attempts: the caller learns
            # from the error that the device may be partially loaded, as after a failure.
            if writes_begun:
                raise _interrupted(
                    address,
                    scope,
                    exc,
                    tool_key_loaded=key_loaded,
                    tool_key_sent=key_sent,
                ) from exc
            raise
        logger.warning("%s: canceled after the reset was sent", address)
        canceled = True

    if different is not None:
        await _ask_about_other_device(
            address,
            different,
            None if scope in _UNLOAD_SCOPES else confirm_other_device,
            key=different_key,
        )

    # The loop only reaches here via a successful run, or an unload canceled after its reset.
    assert runner is not None and manager is not None

    if used_memory_cap is not None:
        logger.info(
            "download: %s completed with a %d-octet memory-service cap "
            "(the device or the path to it lost longer frames)",
            address,
            used_memory_cap,
        )
    # The factory reset of an unload of everything took the individual address too.
    reset_unconfirmed = scope in _UNLOAD_SCOPES and runner.reset_unconfirmed
    factory_reset = (
        scope is DownloadScope.UNLOAD_ALL and master_reset and not reset_unconfirmed
    )
    if scope in _UNLOAD_SCOPES and not master_reset:
        try:
            if not canceled:
                if serial_check.pending:
                    # The procedure had nothing to do on the device.
                    serial, _ = await _device_serial_number(
                        xknx, address, security, project_serial_number
                    )
                    await _check_serial_number(
                        address, serial, project_serial_number, None
                    )
                await _after_unload_procedure(
                    xknx,
                    address,
                    security,
                    application,
                    master,
                    access_key,
                    unload_address=scope is DownloadScope.UNLOAD_ALL,
                    in_programming_mode=in_programming_mode,
                    restarted=runner.restarted,
                )
        except asyncio.CancelledError as exc:
            if not runner.reset_sent:
                if writes_begun:
                    raise _interrupted(address, scope, exc) from exc
                raise
            canceled = True
        except Exception as exc:
            # The procedure has unloaded the application, unless it had nothing to write.
            if writes_begun:
                raise _interrupted(address, scope, exc) from exc
            raise
        # Steps of an Unload procedure with a reset may be left out then.
        reset_unconfirmed = reset_unconfirmed or canceled
    mac = runner.captured_property(IP_PARAMETER_OBJECT, PID_MAC_ADDRESS)
    return DownloadResult(
        mac_address=mac
        if mac is not None and len(mac) == _MAC_ADDRESS_LENGTH
        else None,
        tool_key_loaded=tool_key is not None
        and getattr(manager, "active_key", None) == tool_key,
        factory_key_restored=factory_key is not None
        and getattr(manager, "active_key", None) == factory_key,
        answered_key=getattr(manager, "active_key", None),
        sequence_number=getattr(manager, "device_sequence_number", None),
        secured=security is not None,
        memory_service_count=used_memory_cap,
        longest_frame=runner.longest_frame,
        factory_reset=factory_reset,
        reset_unconfirmed=reset_unconfirmed,
        restart_doubt=runner.restart_doubt,
        property_reads=dict(runner.property_reads),
        serial_number=commissioned_serial,
        answering_serial_number=answering_serial,
    )


@_for_the_device
async def preflight(
    xknx: XKNX,
    individual_address: IndividualAddressableType,
    application: Application,
    *,
    master: MasterData | None = None,
    device: SeedDevice | None = None,
    image: DownloadImage | None = None,
    prepared: PreparedDownload | None = None,
    group_communication: GroupCommunication | None = None,
    scope: DownloadScope = DownloadScope.FULL,
    parameter_values: Mapping[str, str] | None = None,
    max_apdu_length: int | None = None,
    expected_descriptor: int | None = None,
    security: DeviceSecurity | None = None,
    ip_config: IpDeviceConfig | None = None,
    interface_max_apdu_length: int | None = None,
    application2: Application | None = None,
    access_key: int = FREE_ACCESS_KEY,
    read_more: ReadMore | None = None,
    long_frame_lost: Callable[[], None] | None = None,
) -> PreflightReport:
    """Report what :func:`download` would change on the device, changing nothing.

    Assembles the same download image and resolves the same Load Procedure as
    :func:`download` (with the same arguments), then reads the device's current
    bytes at every location a write would target and returns the diff. Nothing is
    written and no load state is changed. Run this before a real download to
    confirm the change set (and to catch a mismatched application via the
    procedure's compare controls). Pass a pre-built ``image`` to skip assembly.
    ``interface_max_apdu_length`` limits the negotiated APDU length as for
    :func:`download`; when a long frame gets no response, the preview is repeated with
    shorter ones. ``xknx`` has to be started. ``application2`` is the product's second
    application program and ``access_key`` the project's access key, as for :func:`download`.
    ``read_more`` gets the finished report and the connection, to read more of the device and
    add it (only to read: a preview writes nothing). ``long_frame_lost`` is called as for
    :func:`download`.
    """
    prepared_steps: list[object] = []
    if prepared is not None:
        prepared.check_scope(scope, writing=False)
        if image is not None and image != prepared.image:
            raise ImageError("image conflicts with prepared download")
        image = prepared.image
        prepared_steps = prepared.materialize(
            _resolve_controls(
                application, master, image, scope, ip_config, application2=application2
            ),
            scope,
        )
    _reject_address_scope(scope)
    await _learn_device_mask(xknx, individual_address, security, application)
    if image is None:
        image = build_image(
            application,
            device=device,
            parameter_values=parameter_values,
            group_communication=group_communication,
        )
    if prepared is None:
        image = _with_second_program(
            _with_mask_memory(image, application, master), application2
        )
    address = IndividualAddress(individual_address)
    application_loaded = False
    if prepared is None and scope not in _PARTIAL_SCOPES:
        # The scope a download would take (PreferPartialDownloadIfApplicationLoaded).
        scope, application_loaded = await _partial_scope(
            xknx, address, security, application, master, scope, None, application2
        )
    if prepared is None:
        image = await _device_association_format(
            xknx, address, security, image, scope, strict=False
        )
    else:
        await _check_prepared_association_format(xknx, address, security, prepared)
    controls = _resolve_controls(
        application, master, image, scope, ip_config, application2=application2
    )
    if prepared is not None:
        controls = prepared_steps
    full_controls = (
        _full_procedure(application, master, image, application2)
        if scope is not DownloadScope.FULL
        else None
    )
    apdu_ceiling, negotiate_apdu = _apdu_settings(
        max_apdu_length, interface_max_apdu_length
    )
    memory_cap: int | None = None
    while True:
        manager = _connection_manager(xknx, address, security)
        runner = LoadProcedureRunner(
            application,
            image,
            connection_manager=manager,
            max_apdu_length=apdu_ceiling,
            controls=controls,
            object_types=_object_types(application, master),
            scope=scope,
            expected_descriptor=expected_descriptor,
            negotiate_apdu=negotiate_apdu,
            apdu_overhead=_apdu_overhead(security),
            authorize_levels=_authorize_levels(application, master, security),
            memory_service_count=memory_cap,
            property_services=_property_services(application, master, security),
            application_loaded=application_loaded,
            application2=application2,
            access_key=access_key,
            full_controls=full_controls,
        )
        try:
            report = await runner.preflight(read_more)
            if prepared is not None:
                report = replace(
                    report,
                    segments=tuple(
                        replace(s, configuration=True) for s in report.segments
                    ),
                )
            return report
        except (DownloadError, ManagementConnectionError) as exc:
            again = _next_memory_cap(runner, exc, memory_cap, repeat=False)
            if again is None:
                raise
            (memory_cap,) = again
            logger.warning(
                "preflight: %s left a long frame unanswered; retrying with a "
                "%d-octet memory-service cap. Cause: %s",
                address,
                memory_cap,
                exc,
            )
        finally:
            if long_frame_lost is not None and runner.lost_long_frames:
                long_frame_lost()
            await manager.close()
