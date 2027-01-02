"""Program a device's individual address before downloading an application.

A virgin device (or one whose address is unknown) has to be given its individual
address first. Two ways are supported, both delegating to ``xknx``'s network
management procedures:

- via programming mode: exactly one device on the bus must be in programming
  mode; its address is written by broadcast.
- via serial number: the target device is addressed by its serial number, so no
  programming mode is required and several devices may be on the bus.

A KNX RF device (``domain_address`` given) gets its domain address the same way, with system
broadcasts (see :mod:`.rf_commissioning`).

:func:`download_individual_address` is the stand-alone address download; it can
also switch a device to programming mode by its current address first, to
overwrite that address without pressing the programming button.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from typing import TYPE_CHECKING, NoReturn

from xknx.exceptions import (
    CommunicationError,
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
    XKNXException,
)
from xknx.management.procedures.network.nm_individual_address_check import (
    nm_individual_address_check_conn,
)
from xknx.management.procedures.network.nm_individual_address_serial_number_read import (
    nm_individual_address_serial_number_read,
)
from xknx.management.procedures.network.nm_individual_address_serial_number_write import (
    nm_individual_address_serial_number_write,
)
from xknx.telegram import apci
from xknx.telegram.address import IndividualAddress

from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

from .communication_path import (
    BroadcastPath,
    KnxMedium,
    SecureSystemBroadcastBlocked,
    broadcast_path,
)
from .errors import (
    AddressInUseError,
    AddressNotAnswering,
    AddressTaken,
    DownloadError,
    ManagementAckTimeout,
    NoAnswerAfterAddressWrite,
    NoAnswerAfterRestart,
    NoDeviceInProgrammingMode,
    NoDeviceToAddress,
    OtherDeviceInProgrammingMode,
    ProgrammingModeError,
    ProgrammingModeLeftOn,
    ProgrammingModeNotSwitchable,
    RestartDoubt,
    RestartNotTaken,
    SerialNumberDeclined,
    SerialNumberDiffers,
    SerialNumberNotCompared,
    SerialNumberNotFoundError,
    SerialNumberNotReadable,
    SerialNumberTakenOver,
    SeveralDevicesInProgrammingMode,
    UnsupportedProcedureError,
    VerificationError,
)
from .management_transport import address_reply_hops
from .mask_check import NO_MASK, IncompatibleMaskVersion
from .rf_commissioning import (
    domain_address_serial_number_write,
    domain_and_individual_address_write2,
    ip_addresses_by_serial_number,
    rf_devices_in_programming_mode,
    secure_addresses_by_serial_number,
    serial_numbers_in_programming_mode,
)
from .serial_numbers import suspicious_serial_number
from .shared_addresses import DEFAULT_INDIVIDUAL_ADDRESS, SHARED_ADDRESSES
from .xknx_errors import address_by_serial_number, nm_individual_address_read

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine
    from typing import Any

    from xknx import XKNX
    from xknx.telegram.address import IndividualAddressableType

    from xknxeditor.prod import MasterData

    from .data_secure import DeviceSecurity
    from .mask_check import DeviceMaskCheck
    from .programmer import DeviceProgrammer
    from .resources import MaskResources

    # Asked whether to take over the serial number of the secured device in programming mode
    # (found, stored for the device): see _serial_number_unless_programming_mode.
    ConfirmSerialNumber = Callable[[bytes, bytes], Awaitable[bool]]

    # Compares the device found in programming mode: see _compared_with_the_project.
    CompareSerialNumber = Callable[[IndividualAddress], Awaitable[bytes | None]]

logger = logging.getLogger(__name__)

# Wait after writing the address before verifying it, so the device has adopted it.
_ADDRESS_ADOPTION_DELAY_S = 1.0

# After its address a device is restarted: seconds until it is asked for again, and how long it
# may take to answer (a KNX IP device boots longer, and may take the tunnel with it).
_RESTART_COOLDOWN_S = 3.0
_RESTART_WAIT_S = 60.0
_RESTART_POLL_S = 1.0

# Seconds each A_IndividualAddress_Read collects responses while waiting for programming mode.
_PROGRAMMING_MODE_POLL_S = 1.0

# How often a device that may have a new address is asked for before it counts as not answering.
_PROGRAMMING_MODE_QUESTIONS = 2

# Device Object PID_SERIAL_NUMBER, read after an address download to record the device.
_PID_SERIAL_NUMBER = 11
# BCU 1 masks (001xh) have no interface objects to read the serial number from.
_BCU1_MASK = 0x0010
# The masks of System B, on each medium (MV-07B0, MV-17B0, …).
_SYSTEM_B_SUFFIX = "7B0"

# Programming mode in memory: prog_mode is bit 0, p_parity bit 7 inverts with every change.
_PROG_MODE_BIT = 0x01
_PROG_MODE_PARITY = 0x80


async def program_individual_address(
    xknx: XKNX,
    individual_address: IndividualAddressableType,
    *,
    serial_number: bytes | None = None,
    domain_address: bytes | None = None,
    security: DeviceSecurity | None = None,
    ip_system_broadcast: bool = False,
    serial_number_known: bool = False,
    confirm_serial_number: ConfirmSerialNumber | None = None,
    project_serial_number: bytes | None = None,
    confirm_shared_serial_number: Callable[[], Awaitable[bool]] | None = None,
    mask_check: DeviceMaskCheck | None = None,
    restart: bool = False,
) -> bytes | None:
    """Program ``individual_address`` into a device. Returns the serial number read from the
    device in programming mode (to record it, also over another one stored for the device), when
    it got the address for that, else None.

    With ``serial_number`` the device is addressed by serial number; otherwise
    the single device currently in programming mode is addressed. A KNX RF device
    gets ``domain_address`` first: by serial number with ``security`` secured with
    KNX Data Secure. A KNX IP device gets its ``domain_address`` (see
    :func:`.rf_commissioning.ip_domain_address`) by serial number only, by system broadcast
    when it takes them (``ip_system_broadcast``). The couplers on the way pass the
    broadcasts meanwhile (see :func:`.communication_path.broadcast_path`). ``xknx`` has to be
    started. A serial number that cannot tell the device apart is not used (see
    :func:`distinct_serial_number`), nor one while a device is in programming mode (see
    :func:`_serial_number_unless_programming_mode`, with ``serial_number_known``,
    ``confirm_serial_number`` and ``project_serial_number``).

    ``confirm_shared_serial_number`` is given when ``serial_number`` may belong to another device:
    it is asked before the address goes to the device with it, not when a programming button tells
    which one is meant. No raises ``SerialNumberDeclined``, and nothing is written.

    ``mask_check`` refuses a device of another type than the application's before its address
    is written, where the device can be asked (see :func:`_refuse_other_type`); a KNX RF or
    KNX IP device is only reached once it has its domain address.

    With ``restart`` a device that got the address through programming mode, or by its serial
    number while its button was pressed as well, is restarted, which ends that mode, and answers
    again when this returns; a KNX RF device is left running.
    """
    address = IndividualAddress(individual_address)
    serial_number = distinct_serial_number(serial_number)
    ip = domain_address is not None
    pressed: list[IndividualAddress] = []

    async def in_programming_mode() -> list[IndividualAddress]:
        pressed.extend(await devices_in_programming_mode(xknx))
        return pressed

    if not _rf_domain(domain_address):
        serial_number = await _serial_number_unless_programming_mode(
            serial_number,
            security,
            in_programming_mode=in_programming_mode,
            read_serial_number=functools.partial(
                _plain_serial_number if ip else _serial_number_in_programming_mode, xknx
            ),
            find=None
            if ip
            else functools.partial(nm_individual_address_serial_number_read, xknx),
            known=serial_number_known,
            confirm=confirm_serial_number,
            project_serial_number=project_serial_number,
            may_replace=functools.partial(
                _may_replace, xknx, mask_check, target=None if ip else address
            ),
        )
        if not pressed:
            await _ask_about_shared(serial_number, confirm_shared_serial_number)
    medium = _domain_medium(domain_address, serial_number)
    async with broadcast_path(
        xknx,
        address,
        system_broadcast=_system_broadcast(medium, ip_system_broadcast),
        medium=medium,
    ) as path:
        if medium is KnxMedium.IP and domain_address is not None:
            assert serial_number is not None
            if serial_number_known and security is not None:
                await _ask_about_replaced_ip_device(
                    xknx, serial_number, path, confirm_serial_number, mask_check
                )
            await _ip_addresses(
                xknx, address, domain_address, serial_number, security, path
            )
        elif domain_address is not None and medium is KnxMedium.RF:
            serial_number = await _rf_serial_number_unless_programming_mode(
                xknx,
                serial_number,
                security,
                path,
                known=serial_number_known,
                confirm=confirm_serial_number,
                project_serial_number=project_serial_number,
            )
            await _ask_about_shared(serial_number, confirm_shared_serial_number)
            return await _program_rf_addresses(
                xknx, address, domain_address, serial_number, security, path
            )
        elif serial_number is not None:
            if mask_check is not None and not mask_check.any_device:
                current = await nm_individual_address_serial_number_read(
                    xknx, serial_number
                )
                if current is not None:
                    await _refuse_other_type(xknx, address, current, mask_check)
            await _write_address_by_serial_number(xknx, serial_number, address)
            if restart and pressed:
                await _restart_in_programming_mode(xknx, address, security)
        else:
            return await _write_address_via_programming_mode(
                xknx, address, mask_check, restart=restart, security=security
            )
    return None


async def _ask_about_shared(
    serial_number: bytes | None, confirm: Callable[[], Awaitable[bool]] | None
) -> None:
    """Ask before the address goes to the device with ``serial_number``, which may be another one's
    (``confirm_shared_serial_number`` of :func:`program_individual_address`)."""
    if serial_number is not None and confirm is not None and not await confirm():
        raise SerialNumberDeclined(
            f"The serial number {serial_number.hex().upper()} may belong to another device; "
            "the address was not written."
        )


async def address_in_use(
    xknx: XKNX, address: IndividualAddress
) -> AddressInUseError | None:
    """The error that refuses ``address`` because a device is there, else ``None``.

    Sends what xknx's ``nm_individual_address_check`` does (a connection and a device descriptor
    read), but only a device that acknowledges nothing is not there: that procedure takes one that
    acknowledges and does not answer in time for nobody as well."""
    try:
        async with xknx.management.connection(address) as connection:
            await connection.request(apci.DeviceDescriptorRead(descriptor=0))
    except ManagementAckTimeout:
        return None
    except ManagementConnectionTimeout:
        return AddressNotAnswering(address)
    except ManagementConnectionRefused:
        # It is there, but busy or without connections.
        pass
    return AddressTaken(address)


def _same_line(first: IndividualAddress, second: IndividualAddress) -> bool:
    return (first.area, first.main) == (second.area, second.main)


async def _refuse_other_type(
    xknx: XKNX,
    address: IndividualAddress,
    current: IndividualAddress,
    mask_check: DeviceMaskCheck,
) -> None:
    """Refuse the device that is about to get ``address`` when it is of another type than the
    application's (:class:`.mask_check.IncompatibleMaskVersion`), asked at its ``current``
    address. When it cannot be asked it gets the address; the download then reads its mask
    before it writes anything else.

    The device is on the line of ``address``. Couplers route by the address, so one with an
    address of another line is only reached from the same line.
    """
    if mask_check.any_device:
        return
    here = _same_line(xknx.current_address, address)
    if not _same_line(current, DEFAULT_INDIVIDUAL_ADDRESS):
        if here or _same_line(current, address):
            descriptor = await _plain_descriptor(xknx, current)
            if descriptor is not None and mask_check.refuses(descriptor):
                raise mask_check.error(descriptor)
        return
    # All new devices have the same address and answer together. One that does not answer
    # connectionless would go unnoticed among them, which only System B applications rule out.
    if not here or not mask_check.expected.endswith(_SYSTEM_B_SUFFIX):
        return
    answers: list[int] = []
    with contextlib.suppress(ManagementConnectionError):
        async with xknx.management.connectionless(current, rate_limit=0) as devices:
            await devices.send(apci.DeviceDescriptorRead(descriptor=0))
            async with contextlib.aclosing(
                devices.receive(
                    apci.DeviceDescriptorResponse, timeout=_PROGRAMMING_MODE_POLL_S
                )
            ) as telegrams:
                async for telegram in telegrams:
                    if not mask_check.refuses(telegram.payload.value):
                        return
                    answers.append(telegram.payload.value)
    if answers:
        raise mask_check.error(answers[0])


async def _plain_descriptor(xknx: XKNX, address: IndividualAddress) -> int | None:
    """The device descriptor of the device at ``address``, read in the clear; None when it
    cannot be read."""
    from .programmer import DeviceProgrammer
    from .session import management_session

    manager = management_session(xknx, address, None)
    try:
        return await DeviceProgrammer(await manager.open()).read_device_descriptor()
    except (ManagementConnectionError, DownloadError):
        return None
    finally:
        await manager.close()


def _rf_domain(domain_address: bytes | None) -> bool:
    """Whether ``domain_address`` is the 6-octet one of a KNX RF device."""
    return domain_address is not None and len(domain_address) == 6


async def _serial_number_unless_programming_mode(
    serial_number: bytes | None,
    security: DeviceSecurity | None,
    *,
    in_programming_mode: Callable[[], Awaitable[list[IndividualAddress]]],
    read_serial_number: Callable[[IndividualAddress], Awaitable[bytes | None]],
    find: Callable[[bytes], Awaitable[IndividualAddress | None]] | None,
    known: bool = False,
    confirm: ConfirmSerialNumber | None = None,
    project_serial_number: bytes | None = None,
    may_replace: Callable[[IndividualAddress], Awaitable[bool]] | None = None,
) -> bytes | None:
    """``serial_number``, unless a device is in programming mode: then None, so the address
    goes to that device.

    The devices in programming mode are looked for first (``in_programming_mode``), and the
    serial number is only used while none is: a serial number stored for the device does not
    keep the device whose programming button was pressed from getting the address. Its serial
    number is read and recorded afterwards. Two devices in programming mode raise
    ``ProgrammingModeError``. A serial number ``known`` to belong to the device (a KNX IP Secure
    device downloaded securely before) is used without looking (see
    :func:`_ask_about_replaced_ip_device`).

    A device secured with ``security`` (its device certificate has the serial number) has to be
    the one with ``serial_number``: when the one in programming mode has another one
    (``read_serial_number``), ``confirm`` is asked with both whether to take the new one over.
    Yes raises ``SerialNumberTakenOver`` (the download starts again with it), No
    ``SerialNumberDeclined``; without ``confirm``, or when its serial number cannot be read,
    ``SerialNumberMismatchError``. Nothing is written to the device before.

    Without ``serial_number`` the address goes to the device in programming mode. A secured one is
    compared with ``project_serial_number`` as well, but gets the address when its number cannot
    be read or when it cannot be the device's replacement (``may_replace``).

    New devices share an address, so that one says nothing about which of them was pressed. When
    the pressed one is new, the address goes to the serial number of the project's device, not to
    whatever is in programming mode. When it does not tell its number, the project's device has to
    be a new one as well (``find`` gives its address), else ``SerialNumberMismatchError``. KNX RF
    and KNX IP devices are not told apart like this (no ``find``): they may only be reached through
    programming mode."""
    if known and serial_number is not None:
        return serial_number
    expected = serial_number
    if expected is None:
        if (
            security is None
            or project_serial_number is None
            or suspicious_serial_number(project_serial_number)
        ):
            return None
        expected = project_serial_number
    devices = await in_programming_mode()
    if serial_number is None:
        devices = list(set(devices))
    if not devices:
        return serial_number
    if len(devices) > 1:
        if serial_number is None:
            return None
        raise SeveralDevicesInProgrammingMode(devices)
    (found,) = devices
    if security is not None:
        number = await read_serial_number(found)
        if find is not None and found in SHARED_ADDRESSES:
            if number is None:
                if await find(expected) != found:
                    raise SerialNumberNotCompared(
                        "The new device in programming mode does not tell its serial number, "
                        f"and the project's device {expected.hex().upper()} is not among the "
                        "new ones. If it was replaced, add the device certificate of the new "
                        "device and program it again.",
                        expected,
                    )
                number = expected
            if number == expected:
                logger.info(
                    "a new device is in programming mode: the address goes to the project's "
                    "device with the serial number %s",
                    expected.hex().upper(),
                )
                return expected
        if number is None and serial_number is not None:
            raise SerialNumberNotCompared(
                f"The serial number of the device {found} in programming mode could not be "
                f"read, to compare it with {expected.hex().upper()} of the device certificate.",
                serial_number,
            )
        if serial_number is not None:
            if number is not None and number != serial_number:
                await _take_over(number, serial_number, confirm)
        elif may_replace is None or await may_replace(found):
            await _ask_about_replacement(number, expected, confirm)
    if serial_number is not None:
        logger.info(
            "device %s is in programming mode: the address goes to it, not to the device "
            "with the serial number %s",
            found,
            serial_number.hex().upper(),
        )
    return None


async def _compared_with_the_project(
    found: IndividualAddress,
    *,
    project_serial_number: bytes,
    security: DeviceSecurity,
    read_serial_number: Callable[[IndividualAddress], Awaitable[bytes | None]],
    find: Callable[[bytes], Awaitable[IndividualAddress | None]] | None,
    confirm: ConfirmSerialNumber | None,
) -> bytes | None:
    """Compare the device ``found`` in programming mode, which an address download waited for, with
    the ``project_serial_number`` of the secured device it is meant for, as
    :func:`_serial_number_unless_programming_mode` does for a download by serial number. Returns
    the serial number to give the address by (a new device was pressed), or None: it goes to the
    device in programming mode."""

    async def in_programming_mode() -> list[IndividualAddress]:
        return [found]

    return await _serial_number_unless_programming_mode(
        project_serial_number,
        security,
        in_programming_mode=in_programming_mode,
        read_serial_number=read_serial_number,
        find=find,
        confirm=confirm,
    )


async def _take_over(
    found: bytes, stored: bytes, confirm: ConfirmSerialNumber | None
) -> NoReturn:
    """Ask whether the device in programming mode with the serial number ``found`` takes the
    place of the one with ``stored``; raises what
    :func:`_serial_number_unless_programming_mode` says."""
    text = found.hex().upper()
    if confirm is None:
        raise SerialNumberDiffers(
            f"The device in programming mode has the serial number {text}, not "
            f"{stored.hex().upper()} as the project's device.",
            found,
            stored,
        )
    if not await confirm(found, stored):
        raise SerialNumberDeclined(
            f"The serial number {text} of the device in programming mode was not taken over."
        )
    raise SerialNumberTakenOver(found)


async def _ask_about_replacement(
    found: bytes | None, stored: bytes, confirm: ConfirmSerialNumber | None
) -> None:
    """:func:`_take_over`, unless the serial number ``found`` (None: not read) is the one
    ``stored``, or one of them cannot tell a device apart."""
    if found is None or found == stored:
        return
    if not suspicious_serial_number(found) and not suspicious_serial_number(stored):
        await _take_over(found, stored, confirm)


async def _ask_about_replaced_ip_device(
    xknx: XKNX,
    serial_number: bytes,
    path: BroadcastPath,
    confirm: ConfirmSerialNumber | None,
    mask_check: DeviceMaskCheck | None = None,
) -> None:
    """A KNX IP Secure device downloaded securely before gets its addresses by its known
    ``serial_number``. The one device in programming mode may be its replacement: then it is
    asked about before anything is written. It may not hear the broadcasts of the
    installation yet (another multicast address, a secured backbone): then it is asked for its
    serial number as ``path`` says, by system broadcast or for the KNXnet/IP router on the way to
    route it on as one. On a connection by KNXnet/IP Routing xknx sends a system broadcast like
    any other telegram, so a device that missed the first question misses this one too."""
    devices = set(await devices_in_programming_mode(xknx))
    found: bytes | None = None
    if len(devices) == 1:
        (device,) = devices
        if await _may_replace(xknx, mask_check, device):
            found = await _plain_serial_number(xknx, device)
    elif not devices:
        numbers = await serial_numbers_in_programming_mode(xknx, path.system_broadcast)
        if len(numbers) == 1:
            (found,) = numbers
    await _ask_about_replacement(found, serial_number, confirm)


async def _may_replace(
    xknx: XKNX,
    mask_check: DeviceMaskCheck | None,
    address: IndividualAddress,
    *,
    target: IndividualAddress | None = None,
) -> bool:
    """Whether the device at ``address`` is of the type the application is for, as far as it can
    be asked. With the ``target`` address it is to get, all new devices are asked that share
    ``address``."""
    if mask_check is None or mask_check.any_device:
        return True
    if target is not None and address in SHARED_ADDRESSES:
        try:
            await _refuse_other_type(xknx, target, address, mask_check)
        except IncompatibleMaskVersion:
            return False
        return True
    descriptor = await _plain_descriptor(xknx, address)
    return descriptor is None or not mask_check.refuses(descriptor)


async def _rf_serial_number_unless_programming_mode(
    xknx: XKNX,
    serial_number: bytes | None,
    security: DeviceSecurity | None,
    path: BroadcastPath,
    *,
    known: bool,
    confirm: ConfirmSerialNumber | None,
    project_serial_number: bytes | None = None,
) -> bytes | None:
    """:func:`_serial_number_unless_programming_mode` for a KNX RF device: the devices in
    programming mode are asked by system broadcast as ``path`` says (behind a media coupler
    that speaks KNX RF Multi in KNX RF Ready, then in KNX RF Multi), and the serial number of
    the device found is read connectionless."""

    async def in_programming_mode() -> list[IndividualAddress]:
        switch = path.switch_rf_mode
        if switch is not None:
            await switch(False)
        devices = await rf_devices_in_programming_mode(xknx, path.system_broadcast)
        if not devices and switch is not None:
            await switch(True)
            devices = await rf_devices_in_programming_mode(xknx, path.system_broadcast)
            await switch(False)
        return devices

    return await _serial_number_unless_programming_mode(
        serial_number,
        security,
        in_programming_mode=in_programming_mode,
        read_serial_number=functools.partial(
            _plain_serial_number, xknx, connectionless=True
        ),
        find=None,
        known=known,
        confirm=confirm,
        project_serial_number=project_serial_number,
    )


async def _write_address_by_serial_number(
    xknx: XKNX, serial_number: bytes, address: IndividualAddress
) -> None:
    """Write ``address`` to the device with ``serial_number``, which has to confirm it
    (:class:`.errors.AddressNotTaken`)."""
    with address_by_serial_number(serial_number, address):
        await nm_individual_address_serial_number_write(xknx, serial_number, address)


async def devices_in_programming_mode(xknx: XKNX) -> list[IndividualAddress]:
    """The individual addresses of the devices in programming mode, asked once."""
    return await nm_individual_address_read(xknx, timeout=_PROGRAMMING_MODE_POLL_S)


async def _serial_number_in_programming_mode(
    xknx: XKNX, address: IndividualAddress
) -> bytes | None:
    """The serial number of the one device in programming mode, which has ``address``; None when
    it is not known. All new devices answer at the address they share, pressed or not: there only a
    broadcast that just the devices in programming mode answer tells it, a service not every
    device has."""
    if address not in SHARED_ADDRESSES:
        return await _plain_serial_number(xknx, address)
    numbers = await serial_numbers_in_programming_mode(xknx, system_broadcast=False)
    if len(numbers) > 1:
        raise SeveralDevicesInProgrammingMode(numbers.values())
    return next(iter(numbers), None)


async def _plain_serial_number(
    xknx: XKNX, address: IndividualAddress, *, connectionless: bool = False
) -> bytes | None:
    """The KNX Serial Number of the device at ``address``, read in the clear; None when it
    cannot be read."""
    from .programmer import DeviceProgrammer
    from .session import management_session

    manager = management_session(xknx, address, None, connectionless=connectionless)
    try:
        connection = await manager.open()
        programmer = DeviceProgrammer(connection)
        return await programmer.read_property(0, _PID_SERIAL_NUMBER) or None
    except (ManagementConnectionError, DownloadError):
        return None
    finally:
        await manager.close()


async def _rf_serial_number_in_programming_mode(
    xknx: XKNX, path: BroadcastPath, address: IndividualAddress
) -> bytes | None:
    """The serial number of the one KNX RF device in programming mode, which has ``address``;
    None when it is not known. One of another domain only hears system broadcasts."""
    number = await _plain_serial_number(xknx, address, connectionless=True)
    if number is not None:
        return number
    numbers = await serial_numbers_in_programming_mode(xknx, path.system_broadcast)
    if len(numbers) > 1:
        raise SeveralDevicesInProgrammingMode(numbers.values())
    return next(iter(numbers), None)


async def _program_rf_addresses(
    xknx: XKNX,
    address: IndividualAddress,
    domain_address: bytes,
    serial_number: bytes | None,
    security: DeviceSecurity | None,
    path: BroadcastPath,
) -> bytes | None:
    """The domain and individual address of a KNX RF device for its first download; the plain
    services as system broadcasts or broadcasts, as ``path`` says. Returns the serial number of
    the device in programming mode (None by serial number, or when it could not be read)."""
    system_broadcast = path.system_broadcast
    if serial_number is not None:
        serial = serial_number

        async def plain() -> None:
            await domain_address_serial_number_write(
                xknx, serial, domain_address, system_broadcast=system_broadcast
            )
            await _write_address_by_serial_number(xknx, serial, address)

        if security is None:
            await plain()
            return None
        await _secured(
            path,
            domain_address,
            secure_addresses_by_serial_number(
                xknx,
                serial,
                address,
                security,
                domain_address=domain_address,
                system_broadcast=system_broadcast,
            ),
            plain,
        )
        return None
    # Left running, as the TP path, so the download can connect right away.
    _, found_serial = await domain_and_individual_address_write2(
        xknx,
        domain_address,
        address,
        restart=False,
        system_broadcast=system_broadcast,
        switch_rf_mode=path.switch_rf_mode,
    )
    return found_serial


def distinct_serial_number(serial_number: bytes | None) -> bytes | None:
    """``serial_number`` to address a device by, or ``None`` when it cannot tell the device
    apart (see :func:`.serial_numbers.suspicious_serial_number`): other devices may have it as
    well and would take the address too, so the address goes through programming mode."""
    if serial_number is None or not suspicious_serial_number(serial_number):
        return serial_number
    logger.warning(
        "the serial number %s cannot tell the device apart; the address is downloaded "
        "through programming mode",
        serial_number.hex().upper(),
    )
    return None


def _domain_medium(
    domain_address: bytes | None, serial_number: bytes | None
) -> KnxMedium:
    """The medium of a device by its domain address: 6 octets KNX RF, 4 or 21 octets KNX IP
    (written by serial number only, so without one the device is commissioned as on TP)."""
    if domain_address is None:
        return KnxMedium.TP
    if len(domain_address) == 6:
        return KnxMedium.RF
    if len(domain_address) in (4, 21) and serial_number is not None:
        return KnxMedium.IP
    return KnxMedium.TP


def _system_broadcast(medium: KnxMedium, ip_system_broadcast: bool) -> bool:
    """Whether the commissioning services are system broadcasts: towards KNX RF, and towards a
    KNX IP device that takes them."""
    if medium is KnxMedium.RF:
        return True
    return medium is KnxMedium.IP and ip_system_broadcast


async def _secured(
    path: BroadcastPath,
    domain_address: bytes | None,
    secured: Coroutine[Any, Any, None],
    plain: Callable[[], Awaitable[None]],
) -> None:
    """Run the ``secured`` commissioning. When the device answers none of its keys because a
    coupler on the way does not pass secured system broadcasts, the addresses are written in
    the clear (``plain``) instead; a domain address with a key (the backbone key of an IP
    device) never is: :class:`SecureSystemBroadcastBlocked` names the coupler."""
    from .data_secure import SecureProgrammingError

    try:
        await secured
    except SecureProgrammingError:
        blocker = path.secure_restriction
        if blocker is None:
            raise
        if domain_address is not None and len(domain_address) == 21:
            raise SecureSystemBroadcastBlocked(blocker) from None
        logger.warning(
            "The coupler %s does not pass secured system broadcasts: the addresses are "
            "written in the clear",
            blocker,
        )
        await plain()


async def _ip_addresses(
    xknx: XKNX,
    address: IndividualAddress,
    domain_address: bytes,
    serial_number: bytes,
    security: DeviceSecurity | None,
    path: BroadcastPath,
    in_use: Callable[[], Awaitable[AddressInUseError | None]] | None = None,
) -> None:
    """The domain and individual address of a KNX IP device by serial number: secured with
    ``security`` when given (the domain address with the backbone key is never written in the
    clear), else in the clear. With ``in_use`` an address another device uses is refused, once
    the device has its domain address."""
    from .data_secure import BackboneKeyNotWritten

    async def plain() -> None:
        await ip_addresses_by_serial_number(
            xknx,
            serial_number,
            address,
            domain_address[:4],
            in_use=in_use,
            system_broadcast=path.system_broadcast,
            close_system_broadcast=path.close_system_broadcast,
        )

    if security is None:
        if len(domain_address) == 21:
            raise BackboneKeyNotWritten(
                "The backbone key is only written to a device secured with its Tool Key."
            )
        await plain()
        return
    await _secured(
        path,
        domain_address,
        secure_addresses_by_serial_number(
            xknx,
            serial_number,
            address,
            security,
            domain_address=domain_address,
            in_use=in_use,
            system_broadcast=path.system_broadcast,
            close_system_broadcast=path.close_system_broadcast,
        ),
        plain,
    )


async def _write_address_via_programming_mode(
    xknx: XKNX,
    address: IndividualAddress,
    mask_check: DeviceMaskCheck | None = None,
    *,
    restart: bool = False,
    security: DeviceSecurity | None = None,
) -> bytes | None:
    """Write ``address`` to the single device in programming mode and return its serial number
    (None when it cannot be read).

    Without ``restart`` the device is left running, in programming mode. With it the device is
    restarted as ETS does before it loads the application, and waited for: right after the
    restart it is briefly unreachable, which raced the download's first point-to-point connect
    ("No ACK received") with xknx's :func:`nm_individual_address_write`. A device in Security Mode
    is restarted with ``security``. Occupancy is not
    re-checked here: commissioning only runs when no device already answers at
    ``address``. ``mask_check`` refuses a device of another type before.
    """
    with address_reply_hops(xknx) as hops:
        devices = await nm_individual_address_read(xknx, raise_if_multiple=True)
        if not devices:
            raise NoDeviceToAddress("No device in programming mode detected.")
        current = devices[0]
        if mask_check is not None:
            try:
                await _refuse_other_type(xknx, address, current, mask_check)
            except IncompatibleMaskVersion:
                # The broadcast can reach a moved device while the descriptor
                # request goes to its old line. Check the mask at the new address
                # before loading, as for a device that did not answer.
                button = hops.get((current.raw, apci.IndividualAddressResponse))
                descriptor = hops.get((current.raw, apci.DeviceDescriptorResponse))
                if (
                    current == address
                    or button is None
                    or descriptor is None
                    or button == descriptor
                ):
                    raise

    await xknx.management.broadcast.send(
        payload=apci.IndividualAddressWrite(address=address),
    )
    logger.debug("Wrote address %s to the device in programming mode.", address)

    # Give the device time to adopt its new address before the verifying connect;
    # connecting too soon races the device and yields "No ACK received".
    await asyncio.sleep(_ADDRESS_ADOPTION_DELAY_S)

    async with xknx.management.connection(address=address) as connection:
        if not await nm_individual_address_check_conn(connection):
            raise NoAnswerAfterAddressWrite(address)
    if not restart:
        return await _plain_serial_number(xknx, address)
    serial_number, restarted = await _send_restart(xknx, address, None)
    if not restarted and security is not None:
        restarted = await _restarted(xknx, address, security)
    if restarted:
        await _wait_after_restart(xknx, address, security)
    return serial_number


async def restart_in_programming_mode(
    xknx: XKNX, address: IndividualAddress, security: DeviceSecurity | None
) -> None:
    """Restart the device at ``address`` when it is in programming mode, to end that, and wait
    for it: one that has its address already, although its button was pressed. Other devices in
    programming mode are left alone. Not for a KNX RF device."""
    async with broadcast_path(
        xknx, address, system_broadcast=False, medium=KnxMedium.TP
    ):
        await _restart_in_programming_mode(xknx, address, security)


async def _restart_in_programming_mode(
    xknx: XKNX, address: IndividualAddress, security: DeviceSecurity | None
) -> None:
    """:func:`restart_in_programming_mode` on a path that is open already."""
    if address in await devices_in_programming_mode(xknx) and await _restarted(
        xknx, address, security
    ):
        await _wait_after_restart(xknx, address, security)


async def _restarted(
    xknx: XKNX, address: IndividualAddress, security: DeviceSecurity | None
) -> bool:
    """:func:`_send_restart`. A device that cannot be restarted stays in programming mode: the
    download can go on, and tells what is wrong with the connection itself."""
    try:
        return (await _send_restart(xknx, address, security))[1]
    except ManagementConnectionError as exc:
        logger.warning("%s could not be restarted: %s", address, exc)
        return False


async def _send_restart(
    xknx: XKNX, address: IndividualAddress, security: DeviceSecurity | None
) -> tuple[bytes | None, bool]:
    """Read the device descriptor at ``address``, then its serial number, and restart it.
    Returns the serial number and whether it was restarted: not one in Security Mode without
    ``security``, which tells no mask in the clear and ignores the restart. Once the restart is
    on its way an error counts as the restart: the device, or the interface it is, went away."""
    from .errors import DownloadError
    from .programmer import DeviceProgrammer
    from .session import apdu_overhead, management_session

    manager = management_session(xknx, address, security)
    serial: bytes | None = None
    restarted = False
    try:
        connection = await manager.open()
        programmer = DeviceProgrammer(connection, apdu_overhead=apdu_overhead(security))
        mask = await programmer.read_device_descriptor()
        if mask & 0xFFF0 != _BCU1_MASK:
            with contextlib.suppress(ManagementConnectionError, DownloadError):
                serial = await programmer.read_property(0, _PID_SERIAL_NUMBER) or None
        if mask != NO_MASK:
            restarted = True
            await programmer.restart()
    except RestartNotTaken as exc:
        # It stays in programming mode, as one that cannot be restarted.
        logger.warning("%s could not be restarted: %s", address, exc)
        restarted = False
    except (CommunicationError, ManagementConnectionError, DownloadError) as exc:
        if not restarted:
            raise NoAnswerAfterAddressWrite(address) from exc
        logger.debug("%s: the restart was not confirmed: %s", address, exc)
    finally:
        with contextlib.suppress(CommunicationError, ManagementConnectionError):
            await manager.close()
    return serial, restarted


async def _wait_after_restart(
    xknx: XKNX, address: IndividualAddress, security: DeviceSecurity | None
) -> None:
    """Wait until the device at ``address`` answers again after its restart. A lost connection
    is waited for as well: the device may be the interface it goes through. One with
    ``security`` may answer nothing in the clear, so it only has to acknowledge."""
    loop = asyncio.get_running_loop()
    until = loop.time() + _RESTART_WAIT_S
    await asyncio.sleep(_RESTART_COOLDOWN_S)
    while True:
        found: AddressInUseError | None = None
        with contextlib.suppress(CommunicationError, ManagementConnectionError):
            found = await address_in_use(xknx, address)
        starting = isinstance(found, AddressNotAnswering) and security is None
        if found is not None and not starting:
            return
        if loop.time() >= until:
            if found is not None:
                return
            raise NoAnswerAfterRestart(address)
        await asyncio.sleep(_RESTART_POLL_S)


async def switch_programming_mode(
    xknx: XKNX,
    individual_address: IndividualAddressableType,
    enable: bool,
    *,
    security: DeviceSecurity | None = None,
    master: MasterData | None = None,
    access_key: int | None = None,
    before_write: Callable[[], None] | None = None,
    verify: bool = False,
) -> None:
    """Switch the programming mode of the device at ``individual_address``, which its programming
    LED shows. While it is on, the device also takes an individual address written by broadcast.

    The mask's ``ProgrammingMode`` resource selects the Device Object property PID_PROGMODE or the
    memory octet at 60h (read, modify, write). ``access_key`` is presented to a device with access
    protection besides the free one. ``before_write`` is called once the device was reached, right
    before it is switched: when that ends early, it may have been switched all the same.

    Raises :class:`.errors.ProgrammingModeNotSwitchable`, with nothing written, when the editor
    does not know how for the mask, and with ``verify``, which reads the mode back,
    :class:`.errors.ProgrammingModeError` when it stayed as it was."""
    from .merge import mask_authorize_levels
    from .programmer import DEFAULT_MAX_APDU_LENGTH, DeviceProgrammer
    from .resources import mask_resources
    from .session import apdu_overhead, management_session

    address = IndividualAddress(individual_address)
    manager = management_session(xknx, address, security)
    connection = await manager.open()
    overhead = apdu_overhead(security)
    try:
        # The services fit a standard frame in the clear. Secured they are longer, as every
        # secured frame, which a device with KNX Data Secure takes.
        programmer = DeviceProgrammer(
            connection,
            max_apdu_length=DEFAULT_MAX_APDU_LENGTH + overhead,
            apdu_overhead=overhead,
        )
        mask_id = f"MV-{await programmer.read_device_descriptor():04X}"
        resources = mask_resources(master, mask_id)
        if resources is None or (
            resources.property_ref(ResourceName.PROGRAMMING_MODE) is None
            and resources.memory_address(ResourceName.PROGRAMMING_MODE) is None
        ):
            raise ProgrammingModeNotSwitchable(str(address), mask_id)
        if security is None and mask_authorize_levels(
            master.raw if master is not None else None, mask_id
        ):
            if access_key is None:
                await programmer.authorize()
            else:
                await programmer.authorize_best(access_key)
        if before_write is not None:
            before_write()
        if verify:
            await _set_and_verify_programming_mode(
                programmer, resources, enable, address
            )
        else:
            await set_programming_mode(programmer, resources, enable)
        logger.debug(
            "Switched programming mode of %s %s.", address, "on" if enable else "off"
        )
    finally:
        await manager.close()


async def _set_and_verify_programming_mode(
    programmer: DeviceProgrammer,
    resources: MaskResources,
    enable: bool,
    address: IndividualAddress,
) -> None:
    """:func:`set_programming_mode`, and read back whether the device did it."""
    not_switched = ProgrammingModeError(
        f"The programming LED of {address} did not switch {'on' if enable else 'off'}."
    )
    prop = resources.property_ref(ResourceName.PROGRAMMING_MODE)
    memory = resources.memory_address(ResourceName.PROGRAMMING_MODE)
    try:
        await set_programming_mode(programmer, resources, enable)
        if prop is not None:
            value = await programmer.read_property(*prop)
        else:
            assert memory is not None
            value = await programmer.read_memory(memory, 1)
    except VerificationError as exc:
        raise not_switched from exc
    if not value or bool(value[0] & _PROG_MODE_BIT) != enable:
        raise not_switched


async def set_programming_mode(
    programmer: DeviceProgrammer, resources: MaskResources, enable: bool
) -> None:
    """Switch the programming mode over an open connection: the mask's ``ProgrammingMode``
    resource is the Device Object property PID_PROGMODE or the memory octet at 60h (read,
    modify, write)."""
    prop = resources.property_ref(ResourceName.PROGRAMMING_MODE)
    memory = resources.memory_address(ResourceName.PROGRAMMING_MODE)
    if prop is not None:
        await programmer.write_property(*prop, bytes([int(enable)]))
    elif memory is not None:
        (current,) = await programmer.read_memory(memory, 1)
        if bool(current & _PROG_MODE_BIT) != enable:
            value = current ^ (_PROG_MODE_BIT | _PROG_MODE_PARITY)
            await programmer.connection.send_data(
                apci.MemoryWrite(address=memory, data=bytes([value]))
            )
    else:
        raise UnsupportedProcedureError("the mask has no programming mode resource")


async def download_individual_address(
    xknx: XKNX,
    individual_address: IndividualAddressableType,
    *,
    current_address: IndividualAddressableType | None = None,
    security: DeviceSecurity | None = None,
    current_security: DeviceSecurity | None = None,
    master: MasterData | None = None,
    waiting: Callable[[], None] | None = None,
    serial_number: bytes | None = None,
    domain_address: bytes | None = None,
    ip_system_broadcast: bool = False,
    serial_number_known: bool = False,
    confirm_serial_number: ConfirmSerialNumber | None = None,
    project_serial_number: bytes | None = None,
    mask_check: DeviceMaskCheck | None = None,
    restart_doubt: Callable[[RestartDoubt], None] | None = None,
) -> bytes | None:
    """Download ``individual_address`` to the single device in programming mode.

    Waits until exactly one device is in programming mode (``waiting`` is called
    once while none is), refuses an address another device uses, writes the
    address, verifies it and restarts the device to end programming mode.

    With ``current_address`` the device at that address is switched to
    programming mode first (secured with ``current_security``), so its address is
    overwritten without pressing the programming button. ``security`` secures the
    verification at the new address.

    With ``serial_number`` the device is addressed by its KNX serial number
    instead, without programming mode; not with one that cannot tell the device apart (see
    :func:`distinct_serial_number`), nor while a device is in programming mode, which then gets the
    address unless it is a new one reached with ``security`` that is not the project's (see
    :func:`_serial_number_unless_programming_mode`, with ``serial_number_known`` and
    ``confirm_serial_number``). With ``security`` it is restarted only when it was found in
    programming mode as well. A device in programming mode that
    ``mask_check`` finds to be of another type is not taken for the replacement of a device whose
    serial number is known.

    Without ``serial_number`` the device in programming mode is compared with
    ``project_serial_number`` when the download uses ``security``, also one whose button is only
    pressed during the wait: another one is asked about in the same way, and one that does not
    tell its serial number is refused (see :func:`_compared_with_the_project`).

    A KNX RF device gets ``domain_address`` as well, and is reached by system
    broadcasts, also with another or no domain address (see :mod:`.rf_commissioning`). By
    serial number with ``security``, and for the overwrite of a device that uses
    ``current_security``, the addresses are written secured with KNX Data Secure. A KNX IP
    device gets its ``domain_address`` (its routing multicast address, also with the backbone
    key) by serial number, also when it is overwritten secured, by system broadcast when it
    takes them (``ip_system_broadcast``). The couplers on the way pass the broadcasts meanwhile
    (see :func:`.communication_path.broadcast_path`).

    When an overwrite ends early, a device that is not a KNX RF one is switched off again;
    ``ProgrammingModeLeftOn`` when it cannot be, also instead of a cancellation.

    ``restart_doubt`` is called when the device has its address, but may still need a restart.
    One that is known to be in programming mode still is ``ProgrammingModeLeftOn``.

    Returns the device's serial number when it could be read, else ``None``.
    """
    restart_doubt = restart_doubt or _ignored
    address = IndividualAddress(individual_address)
    current = IndividualAddress(current_address) if current_address else None
    if current == address:
        raise ValueError(f"the device already has the address {address}")
    if serial_number is not None and current is not None:
        raise ValueError("an overwrite addresses the device by its current address")
    serial_number = distinct_serial_number(serial_number)
    ip = domain_address is not None
    pressed: list[IndividualAddress] = []

    async def in_programming_mode() -> list[IndividualAddress]:
        pressed.extend(await devices_in_programming_mode(xknx))
        return pressed

    if current is None and not _rf_domain(domain_address):
        serial_number = await _serial_number_unless_programming_mode(
            serial_number,
            security,
            in_programming_mode=in_programming_mode,
            read_serial_number=functools.partial(
                _plain_serial_number if ip else _serial_number_in_programming_mode, xknx
            ),
            find=None
            if ip
            else functools.partial(nm_individual_address_serial_number_read, xknx),
            known=serial_number_known,
            confirm=confirm_serial_number,
        )
    by_serial = serial_number is not None or (
        current is not None and current_security is not None
    )
    medium = _domain_medium(domain_address, serial_number if by_serial else None)
    if by_serial and domain_address is not None and len(domain_address) in (4, 21):
        medium = KnxMedium.IP
    async with broadcast_path(
        xknx,
        address,
        system_broadcast=_system_broadcast(medium, ip_system_broadcast),
        medium=medium,
    ) as path:
        compare: CompareSerialNumber | None = None
        if (
            current is None
            and serial_number is None
            and security is not None
            and project_serial_number is not None
            and not suspicious_serial_number(project_serial_number)
        ):
            if _rf_domain(domain_address):
                read = functools.partial(
                    _rf_serial_number_in_programming_mode, xknx, path
                )
            else:
                read = functools.partial(
                    _plain_serial_number if ip else _serial_number_in_programming_mode,
                    xknx,
                )
            compare = functools.partial(
                _compared_with_the_project,
                project_serial_number=project_serial_number,
                security=security,
                read_serial_number=read,
                find=None
                if ip
                else functools.partial(nm_individual_address_serial_number_read, xknx),
                confirm=confirm_serial_number,
            )
        if medium is KnxMedium.IP and domain_address is not None:
            if (
                serial_number is not None
                and serial_number_known
                and security is not None
            ):
                await _ask_about_replaced_ip_device(
                    xknx, serial_number, path, confirm_serial_number, mask_check
                )
            number = await _download_ip(
                xknx,
                address,
                domain_address,
                current=current,
                security=security,
                current_security=current_security,
                serial_number=serial_number,
                path=path,
                restart_doubt=restart_doubt,
            )
        elif medium is KnxMedium.RF and domain_address is not None:
            if current is None:
                serial_number = await _rf_serial_number_unless_programming_mode(
                    xknx,
                    serial_number,
                    security,
                    path,
                    known=serial_number_known,
                    confirm=confirm_serial_number,
                )
            number = await _download_rf(
                xknx,
                address,
                domain_address,
                current=current,
                security=security,
                current_security=current_security,
                master=master,
                waiting=waiting,
                serial_number=serial_number,
                path=path,
                restart_doubt=restart_doubt,
                compare=compare,
            )
        else:
            number = await _download_tp(
                xknx,
                address,
                current=current,
                security=security,
                current_security=current_security,
                master=master,
                waiting=waiting,
                serial_number=serial_number,
                restart_doubt=restart_doubt,
                compare=compare,
            )
        if serial_number is not None and security is not None and pressed:
            await _end_programming_mode(xknx, address, security, restart_doubt)
        return number


async def _end_programming_mode(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    restart_doubt: Callable[[RestartDoubt], None],
) -> None:
    """Restart the device that got ``address`` by its serial number when its programming button was
    pressed as well: the next address would go to it, too."""
    if address in await devices_in_programming_mode(xknx):
        await _verify_and_leave_programming_mode(xknx, address, security, restart_doubt)


def _ignored(_doubt: RestartDoubt) -> None:
    """Nobody asked for it: the log has it."""


async def _download_tp(
    xknx: XKNX,
    address: IndividualAddress,
    *,
    current: IndividualAddress | None,
    security: DeviceSecurity | None,
    current_security: DeviceSecurity | None,
    master: MasterData | None,
    waiting: Callable[[], None] | None,
    serial_number: bytes | None,
    restart_doubt: Callable[[RestartDoubt], None],
    compare: CompareSerialNumber | None = None,
) -> bytes | None:
    """The address download of any other device: by serial number, else through programming
    mode (see :func:`download_individual_address`), once ``compare`` lets the device have it."""
    if serial_number is not None:
        await _write_by_serial_number(xknx, address, serial_number)
        return serial_number
    occupied = await address_in_use(xknx, address)
    if current is not None:
        if occupied is not None:
            raise occupied
        return await _overwrite_tp(
            xknx,
            address,
            current,
            security=security,
            current_security=current_security,
            master=master,
            restart_doubt=restart_doubt,
        )
    (found,) = await wait_for_programming_mode(xknx, waiting)
    if occupied is not None and found != address:
        raise occupied
    serial = await compare(found) if compare is not None else None
    if serial is not None:
        await _write_address_by_serial_number(xknx, serial, address)
        await _end_programming_mode(xknx, address, security, restart_doubt)
        return serial
    if found != address:
        await _write_address(xknx, address, found)
    return await _verify_and_leave_programming_mode(
        xknx, address, security, restart_doubt
    )


async def _verify_and_leave_programming_mode(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    restart_doubt: Callable[[RestartDoubt], None],
) -> bytes | None:
    """:func:`_verify_and_restart` for a device that is in programming mode, which the restart
    ends: ``ProgrammingModeLeftOn`` when it did not restart."""
    serial, doubt = await _verify_and_restart(xknx, address, security)
    if isinstance(doubt, RestartNotTaken):
        raise ProgrammingModeLeftOn(str(doubt), address) from doubt
    if doubt is not None:
        restart_doubt(doubt)
    return serial


async def _write_address(
    xknx: XKNX, address: IndividualAddress, found: IndividualAddress
) -> None:
    """Write ``address`` to the device in programming mode, ``found``."""
    await xknx.management.broadcast.send(
        payload=apci.IndividualAddressWrite(address=address),
    )
    logger.debug("Wrote address %s to device %s.", address, found)
    await asyncio.sleep(_ADDRESS_ADOPTION_DELAY_S)


async def _overwrite_tp(
    xknx: XKNX,
    address: IndividualAddress,
    current: IndividualAddress,
    *,
    security: DeviceSecurity | None,
    current_security: DeviceSecurity | None,
    master: MasterData | None,
    restart_doubt: Callable[[RestartDoubt], None],
) -> bytes | None:
    """Switch the device at ``current`` to programming mode and give it ``address``. When that
    ends early (an error, a cancellation), the device is switched off again: left in programming
    mode, it would take the next address that is downloaded. When it cannot be, or that is
    canceled, ``ProgrammingModeLeftOn`` says so."""
    from .data_secure import DeviceSecurity

    if current_security is not None:
        # It keeps the key it is switched with, whatever is known for the new address.
        security = DeviceSecurity(
            address,
            current_security.tool_key,
            [
                *current_security.alternative_keys,
                *(security.keys if security is not None else ()),
            ],
        )
    # Where the device can be in programming mode because of this, with its security.
    switched: dict[IndividualAddress, DeviceSecurity | None] = {}
    restarted = False

    def switching() -> None:
        switched[current] = current_security

    def restarting() -> None:
        nonlocal restarted
        restarted = True

    try:
        await switch_programming_mode(
            xknx,
            current,
            True,
            security=current_security,
            master=master,
            before_write=switching,
        )
        (found,) = await wait_for_programming_mode(xknx, None)
        if found != current:
            raise OtherDeviceInProgrammingMode(found, current)
        switched[address] = security
        await _write_address(xknx, address, found)
        serial, doubt = await _verify_and_restart(xknx, address, security, restarting)
    except (Exception, asyncio.CancelledError) as exc:
        canceled = isinstance(exc, asyncio.CancelledError)
        # After an error the restart was not confirmed as sent.
        off = restarted and canceled
        if switched and not await _switched_off(xknx, switched, off, master):
            raise ProgrammingModeLeftOn(
                "The address download was canceled" if canceled else str(exc),
                *switched,
            ) from exc
        raise
    # The restart was only to end the programming mode.
    if doubt is None or await _switched_off(xknx, {address: security}, False, master):
        return serial
    if isinstance(doubt, RestartNotTaken):
        raise ProgrammingModeLeftOn(str(doubt), address) from doubt
    restart_doubt(doubt)
    return serial


async def _switched_off(
    xknx: XKNX,
    switched: dict[IndividualAddress, DeviceSecurity | None],
    restarted: bool,
    master: MasterData | None,
) -> bool:
    """End the programming mode of the device at one of the addresses ``switched``. Whether it
    is off, as far as known: False also when this is canceled."""
    try:
        addresses = list(switched)
        if len(addresses) > 1:
            # Whether it took its new address is not known, but in programming mode it answers
            # with the one it has. It may miss the question while it stores the address.
            for _ in range(_PROGRAMMING_MODE_QUESTIONS):
                found = await devices_in_programming_mode(xknx)
                addresses = [address for address in switched if address in found]
                if addresses or restarted:
                    break
            if not addresses:
                # The restart ends the programming mode. Without it, it may still be on.
                return restarted
        for address in addresses:
            await switch_programming_mode(
                xknx, address, False, security=switched[address], master=master
            )
    except (XKNXException, DownloadError, TimeoutError, asyncio.CancelledError) as exc:
        logger.warning("Could not switch the programming mode off again: %r", exc)
        return False
    return True


async def _download_rf(
    xknx: XKNX,
    address: IndividualAddress,
    domain_address: bytes,
    *,
    current: IndividualAddress | None,
    security: DeviceSecurity | None,
    current_security: DeviceSecurity | None,
    master: MasterData | None,
    waiting: Callable[[], None] | None,
    serial_number: bytes | None,
    path: BroadcastPath,
    restart_doubt: Callable[[RestartDoubt], None],
    compare: CompareSerialNumber | None = None,
) -> bytes | None:
    """The address download of a KNX RF device: by serial number (secured with ``security``
    when given), as a secured overwrite of a device that uses ``current_security`` (a device in
    Security Mode takes a new address only secured, 03.05.03 §1.5.4.3.2), else through
    programming mode, once ``compare`` lets the device have it. The plain services go as system
    broadcasts or broadcasts, as ``path`` says."""
    system_broadcast = path.system_broadcast

    in_use = functools.partial(address_in_use, xknx, address)

    def plain(serial: bytes) -> Callable[[], Awaitable[None]]:
        async def write() -> None:
            await domain_address_serial_number_write(
                xknx, serial, domain_address, system_broadcast=system_broadcast
            )
            await _write_by_serial_number(xknx, address, serial)

        return write

    if serial_number is not None:
        if security is None:
            await plain(serial_number)()
            return serial_number
        await _secured(
            path,
            domain_address,
            secure_addresses_by_serial_number(
                xknx,
                serial_number,
                address,
                security,
                domain_address=domain_address,
                in_use=in_use,
                system_broadcast=system_broadcast,
            ),
            plain(serial_number),
        )
        return serial_number
    if current is not None and current_security is not None:
        serial = await _read_serial_number(xknx, current, current_security)
        await _secured(
            path,
            domain_address,
            secure_addresses_by_serial_number(
                xknx,
                serial,
                address,
                current_security,
                domain_address=domain_address,
                in_use=in_use,
                system_broadcast=system_broadcast,
            ),
            plain(serial),
        )
        verified, doubt = await _verify_and_restart(
            xknx, address, security or current_security
        )
        if doubt is not None:
            restart_doubt(doubt)
        return verified
    occupied = await in_use()
    if occupied is not None and current is not None:
        raise occupied
    if current is not None:
        await switch_programming_mode(
            xknx, current, True, security=current_security, master=master
        )
    return await _download_rf_addresses(
        xknx,
        domain_address,
        address,
        current=current,
        occupied=occupied,
        waiting=waiting,
        security=security,
        current_security=current_security,
        master=master,
        path=path,
        compare=compare,
    )


async def _download_ip(
    xknx: XKNX,
    address: IndividualAddress,
    domain_address: bytes,
    *,
    current: IndividualAddress | None,
    security: DeviceSecurity | None,
    current_security: DeviceSecurity | None,
    serial_number: bytes | None,
    path: BroadcastPath,
    restart_doubt: Callable[[RestartDoubt], None],
) -> bytes | None:
    """The address download of a KNX IP device by serial number: the given one, or for the
    overwrite of a device that uses ``current_security`` the one read from it; it is then
    verified at its new address and restarted."""

    in_use = functools.partial(address_in_use, xknx, address)

    if serial_number is not None:
        await _ip_addresses(
            xknx, address, domain_address, serial_number, security, path, in_use
        )
        return serial_number
    assert current is not None and current_security is not None
    serial = await _read_serial_number(xknx, current, current_security)
    await _ip_addresses(
        xknx, address, domain_address, serial, current_security, path, in_use
    )
    verified, doubt = await _verify_and_restart(
        xknx, address, security or current_security
    )
    if doubt is not None:
        restart_doubt(doubt)
    return verified


async def _read_serial_number(
    xknx: XKNX, address: IndividualAddress, security: DeviceSecurity
) -> bytes:
    """The KNX Serial Number of the device at ``address``, read secured."""
    from .programmer import DeviceProgrammer
    from .session import apdu_overhead, management_session

    manager = management_session(xknx, address, security)
    try:
        connection = await manager.open()
        programmer = DeviceProgrammer(connection, apdu_overhead=apdu_overhead(security))
        serial = await programmer.read_property(0, _PID_SERIAL_NUMBER)
    except (ManagementConnectionError, DownloadError) as exc:
        raise SerialNumberNotReadable(
            f"The serial number of the device at {address} could not be read: {exc}",
            address,
        ) from exc
    finally:
        await manager.close()
    if not serial:
        raise SerialNumberNotReadable(
            f"The device at {address} has no serial number to address it by.", address
        )
    return serial


async def _download_rf_addresses(
    xknx: XKNX,
    domain_address: bytes,
    address: IndividualAddress,
    *,
    current: IndividualAddress | None,
    occupied: AddressInUseError | None,
    waiting: Callable[[], None] | None,
    security: DeviceSecurity | None,
    current_security: DeviceSecurity | None,
    master: MasterData | None,
    path: BroadcastPath,
    compare: CompareSerialNumber | None,
) -> bytes | None:
    """The domain and individual address of the KNX RF device in programming mode, with the
    checks of the TP path: the device switched by ``current`` must be the one, a device that
    uses ``address`` must be the one in programming mode, and ``compare`` has to let it have the
    address."""

    async def check(found: IndividualAddress) -> None:
        if current is not None and found != current:
            raise OtherDeviceInProgrammingMode(found, current)
        if occupied is not None and found != address:
            raise occupied
        if compare is not None:
            await compare(found)

    try:
        _, serial = await domain_and_individual_address_write2(
            xknx,
            domain_address,
            address,
            waiting=waiting if current is None else None,
            check=check,
            security=security,
            system_broadcast=path.system_broadcast,
            switch_rf_mode=path.switch_rf_mode,
        )
    except ProgrammingModeError:
        if current is not None:
            with contextlib.suppress(ManagementConnectionError, asyncio.TimeoutError):
                await switch_programming_mode(
                    xknx, current, False, security=current_security, master=master
                )
        raise
    return serial


async def _write_by_serial_number(
    xknx: XKNX, address: IndividualAddress, serial_number: bytes
) -> None:
    """Write ``address`` to the device with ``serial_number`` and verify it."""
    found = await nm_individual_address_serial_number_read(xknx, serial_number)
    if found is None:
        raise SerialNumberNotFoundError(
            f"The device with the serial number {serial_number.hex().upper()} "
            "could not be found.",
            serial_number,
        )
    if found == address:
        logger.debug(
            "Device %s already has the address %s.", serial_number.hex(), address
        )
        return
    occupied = await address_in_use(xknx, address)
    if occupied is not None:
        raise occupied
    await _write_address_by_serial_number(xknx, serial_number, address)


async def wait_for_programming_mode(
    xknx: XKNX, waiting: Callable[[], None] | None
) -> list[IndividualAddress]:
    """Poll until exactly one device is in programming mode; without ``waiting``, poll once."""
    notified = False
    while True:
        devices = await nm_individual_address_read(
            xknx, timeout=_PROGRAMMING_MODE_POLL_S
        )
        if len(devices) > 1:
            raise SeveralDevicesInProgrammingMode(devices)
        if devices:
            return devices
        if waiting is None:
            raise NoDeviceInProgrammingMode
        if not notified:
            waiting()
            notified = True


async def _verify_and_restart(
    xknx: XKNX,
    address: IndividualAddress,
    security: DeviceSecurity | None,
    restarting: Callable[[], None] | None = None,
) -> tuple[bytes | None, RestartDoubt | None]:
    """Read the device descriptor at ``address``, then its serial number, and restart it.
    ``restarting`` is called right before the restart is sent. Returns the serial number, and why
    the device may still need the restart (None when it restarted)."""
    from .programmer import DeviceProgrammer
    from .session import apdu_overhead, management_session

    manager = management_session(xknx, address, security)
    serial: bytes | None = None
    try:
        connection = await manager.open()
        programmer = DeviceProgrammer(connection, apdu_overhead=apdu_overhead(security))
        mask = await programmer.read_device_descriptor()
        if mask & 0xFFF0 != _BCU1_MASK:
            with contextlib.suppress(ManagementConnectionError, DownloadError):
                serial = await programmer.read_property(0, _PID_SERIAL_NUMBER) or None
        if restarting is not None:
            restarting()
        return serial, await programmer.restart()
    except RestartNotTaken as exc:
        return serial, exc
    except (ManagementConnectionError, DownloadError) as exc:
        raise NoAnswerAfterAddressWrite(address) from exc
    finally:
        await manager.close()
