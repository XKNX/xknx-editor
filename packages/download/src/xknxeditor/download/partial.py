"""Whether a device holds the application a partial download needs.

A partial download (parameters and/or group communication) only fits a device that
runs the projected application. Before such a download the device's mask version,
application load state, application id and PEI program state are compared with the
application, using the locations the mask version's resources define. So are the load states of
the group tables the partial download leaves as they are.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING

from xknx.exceptions import ManagementConnectionError

from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

from .errors import DownloadError, PropertyAccessRejected, UnknownLoadState
from .load_state import LoadState
from .mask_check import DeviceMaskCheck
from .mask_check import IncompatibleMaskVersion as IncompatibleMaskVersion
from .preflight import LoadablePart
from .resources import bundled_mask_resources, property_mapped_lsms
from .scope import DownloadScope, scoped_controls, target_object_type

if TYPE_CHECKING:
    from xknxeditor.prod import Application

    from .programmer import DeviceProgrammer
    from .resources import MaskResources

logger = logging.getLogger(__name__)

# Load state value of a loaded application or PEI program.
_LOADED = 1
_UNLOADED = 0
# The group tables by their object type, with the status a mask without load states in
# properties keeps in memory.
_GROUP_TABLES: Mapping[int, tuple[LoadablePart, ResourceName]] = MappingProxyType(
    {
        1: (LoadablePart.ADDRESS_TABLE, ResourceName.GROUP_ADDRESS_TABLE_LOAD_STATUS),
        2: (
            LoadablePart.ASSOCIATION_TABLE,
            ResourceName.GROUP_ASSOCIATION_TABLE_LOAD_STATUS,
        ),
    }
)
# Manufacturer id the legacy task segment patch accepts on the device.
PATCHED_MANUFACTURER = 0x0002


class DifferentProgramLoaded(DownloadError):
    """The device does not run the projected application, so a partial download is
    not possible."""

    def __init__(self, reason: str, message: str | None = None) -> None:
        super().__init__(
            message
            or "The application program currently loaded in the device does not comply "
            "with the projected application program. You may try a full instead of a "
            "partial download."
        )
        # What was found, for the log.
        self.reason = reason


class ProgramNotLoaded(DifferentProgramLoaded):
    """The device tells that its application program, or with ``pei_program`` its PEI program,
    is not completely loaded. Which program it is was not read. ``state`` is a
    :class:`LoadState`, or the number the device gave when it is none of them."""

    def __init__(self, reason: str, state: int, *, pei_program: bool = False) -> None:
        known = state in LoadState
        super().__init__(
            reason,
            f"The {'PEI' if pei_program else 'application'} program in the device is not "
            "completely loaded (load state: "
            f"{LoadState(state).name if known else f'unknown, {state}'}). Nothing was "
            "written. Load the whole application.",
        )
        self.state = LoadState(state) if known else state
        self.pei_program = pei_program


class GroupTablesNotLoaded(DownloadError):
    """Group tables the partial download does not load itself are not loaded in the device, so
    it would not react to its group addresses afterwards. Nothing was written."""

    def __init__(self, tables: Sequence[tuple[LoadablePart, LoadState]]) -> None:
        super().__init__(
            "Partial download not possible because of the load state of "
            + ", ".join(f"the {part.label} ({state.name})" for part, state in tables)
            + ". Nothing was written. Load the whole application."
        )
        self.tables = tuple(part for part, _ in tables)


class FullDownloadDeclined(DownloadError):
    """The user declined the full download a partial one had to become."""


def program_manufacturer(application: Application) -> int:
    """The manufacturer of the program id ``application`` loads: the application's own, also
    for an application another manufacturer developed (``OriginalManufacturer``, the
    ``-Oxxxx`` of its id), e.g. 0004 for a Jung ``M-0004_A-1152-12-F55A-O000A``."""
    return int(application.manufacturer_id.split("-")[-1], 16)


def application_id(application: Application, length: int = 5) -> bytes:
    """The application id as the device stores it: manufacturer, number and version,
    with a one-octet manufacturer in the four-octet form."""
    manufacturer = program_manufacturer(application)
    program = application.program
    head = (
        manufacturer.to_bytes(2, "big") if length >= 5 else bytes([manufacturer & 0xFF])
    )
    return (
        head
        + program.application_number.to_bytes(2, "big")
        + bytes([program.application_version & 0xFF])
    )


async def read_resource(
    programmer: DeviceProgrammer, resources: MaskResources, name: ResourceName
) -> bytes | None:
    """The resource's value, or ``None`` when the mask or the device does not have it
    (e.g. a device without a PEI program object)."""
    location = resources.location(name)
    if location is None or location.address_space == ResourceAddrSpace.NONE:
        return None
    reference = resources.property_ref(name)
    if reference is not None:
        try:
            data = await programmer.read_property(*reference)
        except PropertyAccessRejected:
            logger.debug("partial download: device has no %s", name.value)
            return None
        return data or None
    address = resources.memory_address(name)
    length = resources.length(name)
    if address is None or not length:
        return None
    return await programmer.read_memory(address, length)


async def require_fitting_mask(
    programmer: DeviceProgrammer, mask_check: DeviceMaskCheck
) -> None:
    """Raise :class:`IncompatibleMaskVersion` unless the device's mask version fits, which is
    read unless ``mask_check`` has done so already."""
    if mask_check.descriptor is None:
        mask_check.check(await programmer.read_device_descriptor())
    # Also a device that does not tell its mask is no device for a partial download.
    if mask_check.descriptor is not None and not mask_check.fits(mask_check.descriptor):
        raise mask_check.error(mask_check.descriptor)


async def partial_download_refusal(
    programmer: DeviceProgrammer,
    application: Application,
    resources: MaskResources | None,
    application2: Application | None = None,
    mask_check: DeviceMaskCheck | None = None,
) -> DifferentProgramLoaded | None:
    """The error of a partial download of ``application`` the device cannot take, or ``None``.

    ``application2`` is the product's second application program (its PEI program), which the
    device has to run as well. Raises :class:`IncompatibleMaskVersion` when the device's mask
    version does not fit; that error stops any download. ``mask_check`` is the download's own
    check: a mask it has read already is not read again.
    """
    program = application.program
    if mask_check is None:
        mask_check = DeviceMaskCheck(application)
    await require_fitting_mask(programmer, mask_check)
    if resources is None:
        return None
    status = await read_resource(
        programmer, resources, ResourceName.APPLICATION_LOAD_STATUS
    )
    if status is not None and status[:1] != bytes([_LOADED]):
        return _not_loaded(
            "Partial download not possible because application program not loaded: ",
            status,
        )
    loaded = await read_resource(programmer, resources, ResourceName.APPLICATION_ID)
    if loaded is not None:
        found, expected = program_id(loaded), program_id_of(application)
        options = program.static.options
        if found != expected:
            if (
                options is not None
                and options.legacy_patch_manufacturer_id_in_task_segment
                and found is not None
                and found[0] == PATCHED_MANUFACTURER
                and found[1:] == expected[1:]
            ):
                logger.info(
                    "Partial download: Different application program: %s instead of %s "
                    "accepted because of LegacyDoNotPatchManufacturerId",
                    _program_text(found),
                    _program_text(expected),
                )
            else:
                return DifferentProgramLoaded(
                    "Partial download not possible because different application program: "
                    f"{_program_text(found)} instead of {_program_text(expected)}"
                )
    options = program.static.options
    if options is not None and options.legacy_allow_partial_download_if_ap2_mismatch:
        return None
    pei = await read_resource(programmer, resources, ResourceName.PEIPROG_LOAD_STATUS)
    if application2 is not None:
        if pei is not None and pei[:1] != bytes([_LOADED]):
            return _not_loaded(
                "Partial download not possible because PEI program not loaded: ",
                pei,
                pei_program=True,
            )
        pei_id = await read_resource(programmer, resources, ResourceName.PEIPROG_ID)
        if pei_id is not None:
            found, expected = program_id(pei_id), program_id_of(application2)
            if found != expected:
                return DifferentProgramLoaded(
                    "Partial download not possible because different PEI program: "
                    f"{_program_text(found)} instead of {_program_text(expected)}"
                )
        return None
    if pei is None or pei[:1] == bytes([_UNLOADED]):
        return None
    if pei[:1] == bytes([_LOADED]):
        logger.warning(
            "Partial download without PEI program, but PEI program in device is loaded"
        )
        return None
    reason = (
        "Partial download without PEI program, but PEI program in device is not unloaded: "
        f"load status={pei[0] if pei else None}"
    )
    pei_id = await read_resource(programmer, resources, ResourceName.PEIPROG_ID)
    if pei_id is not None and program_id(pei_id) == (0, 0, 0):
        logger.warning(reason)
        logger.warning("Accepted because loaded PEI program is 00 0000 00")
        return None
    return DifferentProgramLoaded(reason)


def _not_loaded(
    reason: str, status: bytes, *, pei_program: bool = False
) -> DifferentProgramLoaded:
    """The error for a program with the load status ``status``, which may be empty."""
    if not status:
        return DifferentProgramLoaded(f"{reason}load status=None")
    return ProgramNotLoaded(
        f"{reason}load status={status[0]}", status[0], pei_program=pei_program
    )


def unknown_state_refusal(
    error: UnknownLoadState,
    resources: MaskResources | None,
    application2: Application | None = None,
) -> DifferentProgramLoaded | None:
    """The error of a partial download :func:`partial_download_refusal` could not check, as the
    device gave a load state that does not exist; ``None`` when no program of the product is
    concerned."""
    for name, pei_program in (
        (ResourceName.APPLICATION_LOAD_STATUS, False),
        (ResourceName.PEIPROG_LOAD_STATUS, True),
    ):
        if pei_program and application2 is None:
            continue
        reference = resources.property_ref(name) if resources is not None else None
        if reference is not None and reference[0] == error.object_index:
            kind = "PEI" if pei_program else "application"
            return _not_loaded(
                f"Partial download not possible because {kind} program not loaded: ",
                bytes([error.state]),
                pei_program=pei_program,
            )
    return None


async def partial_download_mismatch(
    programmer: DeviceProgrammer,
    application: Application,
    resources: MaskResources | None,
    application2: Application | None = None,
    mask_check: DeviceMaskCheck | None = None,
) -> str | None:
    """The reason of :func:`partial_download_refusal` as text for the log, or ``None``."""
    refusal = await partial_download_refusal(
        programmer, application, resources, application2, mask_check
    )
    return None if refusal is None else refusal.reason


@dataclass(frozen=True, slots=True)
class TableState:
    """Where a device tells the load state of a group table: property 5 of the object
    ``object_index``, or the octet at ``address`` in memory."""

    part: LoadablePart
    object_index: int
    address: int | None = None

    async def read(self, programmer: DeviceProgrammer) -> LoadState:
        if self.address is None:
            return await programmer.read_load_state(self.object_index)
        return await programmer.read_memory_load_state(self.address, self.object_index)


def tables_left_out(
    full: Sequence[object],
    partial: Sequence[object],
    object_types: Mapping[int, int],
    mask_version: str,
) -> tuple[TableState, ...]:
    """The group tables the application's ``full`` procedure loads and ``partial``, the controls
    of a partial download, does not. Their states are where the full download has them
    confirmed; a table for which that is not known is left out."""
    resources = bundled_mask_resources(mask_version)
    if resources is None:
        return ()
    in_properties = property_mapped_lsms(mask_version)
    loaded = _loaded_tables(partial, object_types)
    result: list[TableState] = []
    complete = scoped_controls(full, DownloadScope.FULL, object_types)
    for object_type, control in sorted(_loaded_tables(complete, object_types).items()):
        if object_type in loaded:
            continue
        part, status = _GROUP_TABLES[object_type]
        if control.obj_type is None:
            index = control.lsm_idx
            if index is not None:
                index = resources.lsm_object(index)
        else:
            # Found without asking the device for its objects.
            indices = [i for i, kind in object_types.items() if kind == object_type]
            index = indices[0] if len(indices) == 1 else None
        if index is None:
            continue
        address = None if in_properties else resources.memory_address(status)
        if in_properties or address is not None:
            result.append(TableState(part, index, address))
    return tuple(result)


def _loaded_tables(
    controls: Sequence[object], object_types: Mapping[int, int]
) -> dict[int, LdCtrlLoadCompleted]:
    """The object types of the group tables that are loaded once ``controls`` have run, with
    the control that completes each."""
    result: dict[int, LdCtrlLoadCompleted] = {}
    for control in controls:
        if not isinstance(control, (LdCtrlUnload, LdCtrlLoad, LdCtrlLoadCompleted)):
            continue
        object_type = target_object_type(control, object_types)
        if (
            object_type is None
            or object_type not in _GROUP_TABLES
            or control.occurrence
        ):
            continue
        if isinstance(control, LdCtrlLoadCompleted):
            result[object_type] = control
        else:
            result.pop(object_type, None)
    return result


async def check_group_tables(
    programmer: DeviceProgrammer, tables: Sequence[TableState]
) -> None:
    """Raise :class:`GroupTablesNotLoaded` when the device tells that one of ``tables`` is not
    loaded. A state it does not tell stops nothing."""
    not_loaded: list[tuple[LoadablePart, LoadState]] = []
    for table in tables:
        try:
            state = await table.read(programmer)
        except DownloadError as exc:
            logger.info("partial download: no state of %s: %s", table.part.label, exc)
        except ManagementConnectionError as exc:
            # The connection may have ended, and the download opens a new one: not asked on.
            logger.info("partial download: no state of %s: %s", table.part.label, exc)
            break
        else:
            if state is not LoadState.LOADED:
                not_loaded.append((table.part, state))
    if not_loaded:
        raise GroupTablesNotLoaded(not_loaded)


def program_id(data: bytes) -> tuple[int, int, int] | None:
    """The (manufacturer, number, version) of a program id as a device stores it: five octets,
    or four with a one-octet manufacturer; ``None`` for another length."""
    if len(data) == 5:
        return (
            int.from_bytes(data[:2], "big"),
            int.from_bytes(data[2:4], "big"),
            data[4],
        )
    if len(data) == 4:
        return data[0], int.from_bytes(data[1:3], "big"), data[3]
    return None


def program_id_of(application: Application) -> tuple[int, int, int]:
    """The (manufacturer, number, version) of ``application``."""
    program = application.program
    return (
        program_manufacturer(application),
        program.application_number,
        program.application_version & 0xFF,
    )


def _program_text(program: tuple[int, int, int] | None) -> str:
    if program is None:
        return "?"
    manufacturer, number, version = program
    return f"{manufacturer} {number:04X} {version:02X}"
