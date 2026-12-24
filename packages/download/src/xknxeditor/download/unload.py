"""What an unload does besides its procedure: the device's programming mode, the additional
individual addresses of an IP device and, for an unload of everything, its individual address.

On the device connection, after the procedure, an unload of everything clears the additional
individual addresses (unless the interface in use is one of them) and reads the serial number.
Without one, it switches the programming mode on, so that the address can be written to the
device in programming mode; an unload that did not restart the device switches it off instead.
With the connection closed, the address the mask unloads to is written by serial number, or to
the device in programming mode, which is then restarted and has to leave programming mode. That
device has to be the one that was unloaded.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import TYPE_CHECKING

from xknx.exceptions import CommunicationError, ManagementConnectionError
from xknx.management.procedures.device.dm_restart_r_co import dm_restart_r_co
from xknx.management.procedures.network.nm_individual_address_read import (
    nm_individual_address_read,
)
from xknx.management.procedures.network.nm_individual_address_serial_number_write import (
    nm_individual_address_serial_number_write,
)
from xknx.telegram import apci
from xknx.telegram.address import IndividualAddress

from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName

from .commissioning import set_programming_mode
from .errors import (
    DownloadError,
    LoadStateError,
    NoDeviceInProgrammingMode,
    OtherDeviceInProgrammingMode,
    ProgrammingModeStillOn,
    RestartNotTaken,
)
from .partial import read_resource
from .serial_numbers import SERIAL_NUMBER_LENGTH, suspicious_serial_number
from .xknx_errors import address_by_serial_number, one_device_to_address

if TYPE_CHECKING:
    from xknx import XKNX

    from xknxeditor.namespaces.intermediate.master_data_t import MasterData

    from .programmer import DeviceProgrammer
    from .resources import MaskResources

logger = logging.getLogger(__name__)

# The address an unloaded device has, unless the mask names another.
_DEFAULT_UNLOADED_ADDRESS = 0xFFFF
_UNLOADED_ADDRESS_FEATURE = "UnloadedIndividualAddress"
# The KNXnet/IP parameter object and its additional individual addresses (tunnels).
_KNXNET_IP_OBJECT = 11
_PID_ADDITIONAL_INDIVIDUAL_ADDRESSES = 53
# The pause between closing the device connection and writing the address.
_ADDRESS_WRITE_DELAY_S = 0.25
# How often the device is looked for in programming mode after its restart.
_PROGRAMMING_MODE_CHECKS = 4
# How long to try to end a programming mode the unload switched on.
_SWITCH_OFF_TIMEOUT_S = 15.0


class ProgrammingModeGuard:
    """Ends the programming mode an unload switched on when the unload ends before the device at
    ``address`` got its new address, for whatever reason, a cancellation too: the next address
    download would write to that device. When that fails, the log says so, and the error unless it
    is a cancellation or tells already that the device is out of reach. ``switch_off`` is ``None``
    when the user pressed the button."""

    def __init__(
        self,
        address: IndividualAddress,
        switch_off: Callable[[], Awaitable[None]] | None,
    ) -> None:
        self._address = address
        self._switch_off = switch_off
        self._on = False

    def switching_on(self) -> None:
        self._on = True

    def addressed(self) -> None:
        """The device got its address, at which its restart ends the programming mode."""
        self._on = False

    async def __aenter__(self) -> ProgrammingModeGuard:
        return self

    async def __aexit__(
        self, _type: object, error: BaseException | None, _traceback: object
    ) -> None:
        switch_off = self._switch_off
        if error is None or not self._on or switch_off is None:
            return

        failed = False

        async def end() -> None:
            nonlocal failed
            try:
                async with asyncio.timeout(_SWITCH_OFF_TIMEOUT_S):
                    await switch_off()
            except Exception as exc:
                failed = True
                logger.warning(
                    "unload: could not end the programming mode of %s: %s",
                    self._address,
                    exc,
                )

        await _to_the_end(end())
        if (
            failed
            and isinstance(error, Exception)
            and not isinstance(error, ManagementConnectionError)
        ):
            raise ProgrammingModeStillOn(
                f"{str(error).rstrip('.')}. The device {self._address} may still be in "
                "programming mode: switch its programming mode off.",
                self._address,
            ) from error


async def _to_the_end(work: Coroutine[object, object, None]) -> None:
    """Wait for ``work`` also when canceled meanwhile, which is raised once it is done."""
    task = asyncio.create_task(work)
    canceled: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            canceled = exc
        except Exception:
            break
    if canceled is not None and not task.cancelled():
        # Raised instead of an error of the work.
        task.exception()
        raise canceled
    task.result()


def unloaded_address(
    master_data: MasterData | None, mask_version_id: str
) -> IndividualAddress:
    """The individual address an unload of everything gives the device: the mask's
    ``UnloadedIndividualAddress``, else 15.15.255."""
    if master_data is not None and master_data.mask_versions is not None:
        for mask_version in master_data.mask_versions.mask_version:
            if mask_version.id != mask_version_id:
                continue
            for configuration in mask_version.hawk_configuration_data:
                features = configuration.features
                for feature in features.feature if features is not None else ():
                    name = getattr(feature.name, "value", feature.name)
                    if name == _UNLOADED_ADDRESS_FEATURE:
                        return IndividualAddress(feature.value)
    return IndividualAddress(_DEFAULT_UNLOADED_ADDRESS)


async def on_device_connection(
    programmer: DeviceProgrammer,
    resources: MaskResources | None,
    *,
    unload_address: bool,
    in_programming_mode: bool,
    restarted: bool,
    own_address: IndividualAddress | None,
    guard: ProgrammingModeGuard,
) -> bytes | None:
    """The steps after the procedure on the device connection; returns the serial number to
    unload the address by, if any.

    ``unload_address``: an unload of everything that still has to unload the address.
    ``in_programming_mode``: the user put the device into programming mode. ``restarted``: the
    procedure restarted the device. ``own_address``: the address of the interface in use."""
    serial: bytes | None = None
    if unload_address:
        await clear_additional_addresses(programmer, own_address)
        serial = await read_serial_number(programmer, resources)
    if resources is None:
        return serial
    if unload_address and serial is None and not in_programming_mode:
        logger.info("unload: switching programming mode on to unload the address")
        guard.switching_on()
        await set_programming_mode(programmer, resources, True)
    elif not restarted and (not unload_address or serial is not None):
        logger.info("unload: switching programming mode off (not needed any more)")
        await set_programming_mode(programmer, resources, False)
    return serial


async def clear_additional_addresses(
    programmer: DeviceProgrammer, own_address: IndividualAddress | None
) -> None:
    """Set every additional individual address of an IP device to 15.15.255 (the elements
    stay), unless the interface in use is one of them."""
    try:
        index = await programmer.locate_object(_KNXNET_IP_OBJECT)
    except (LoadStateError, DownloadError, ManagementConnectionError):
        return
    count_data = await programmer.read_property(
        index, _PID_ADDITIONAL_INDIVIDUAL_ADDRESSES, start_index=0
    )
    count = int.from_bytes(count_data[:2], "big") if count_data else 0
    if count == 0:
        return
    data = await programmer.read_property(
        index, _PID_ADDITIONAL_INDIVIDUAL_ADDRESSES, count=count, start_index=1
    )
    addresses = [
        IndividualAddress(int.from_bytes(data[n : n + 2], "big"))
        for n in range(0, len(data) - 1, 2)
    ]
    if own_address is not None and own_address in addresses:
        logger.info(
            "unload: the additional addresses stay: they include %s, the address of the "
            "interface in use",
            own_address,
        )
        return
    logger.info("unload: clearing %d additional individual addresses", count)
    await programmer.write_property(
        index,
        _PID_ADDITIONAL_INDIVIDUAL_ADDRESSES,
        b"\xff\xff" * count,
        count=count,
        start_index=1,
    )


async def read_serial_number(
    programmer: DeviceProgrammer, resources: MaskResources | None
) -> bytes | None:
    """The device's serial number from the mask's ``DeviceSerialNumber`` resource, or
    ``None`` when there is none or it cannot tell the device apart."""
    if resources is None:
        return None
    try:
        serial = await read_resource(
            programmer, resources, ResourceName.DEVICE_SERIAL_NUMBER
        )
    except (DownloadError, ManagementConnectionError) as exc:
        logger.info("unload: no serial number read: %s", exc)
        return None
    if serial is None:
        return None
    serial = serial[:SERIAL_NUMBER_LENGTH]
    if suspicious_serial_number(serial):
        logger.info("unload: ignoring the suspicious serial number %s", serial.hex())
        return None
    logger.info("unload: serial number %s", serial.hex().upper())
    return serial


async def write_unloaded_address(
    xknx: XKNX,
    address: IndividualAddress,
    serial: bytes | None,
    *,
    current: IndividualAddress,
    guard: ProgrammingModeGuard,
) -> None:
    """Write ``address`` (see :func:`unloaded_address`) by ``serial`` number, or to the device
    in programming mode, which is restarted and has to leave programming mode then.

    That device has to be the unloaded one, at its address ``current``: another one, whose
    button somebody pressed, would lose its address. ``guard`` is told once it is written."""
    await asyncio.sleep(_ADDRESS_WRITE_DELAY_S)
    if serial is not None:
        logger.info(
            "unload: writing %s to the device with serial number %s",
            address,
            serial.hex().upper(),
        )
        with address_by_serial_number(serial, address):
            await nm_individual_address_serial_number_write(xknx, serial, address)
        return
    with one_device_to_address():
        devices = await nm_individual_address_read(xknx, raise_if_multiple=True)
    if not devices:
        raise NoDeviceInProgrammingMode
    # One that has the unloaded address already keeps it.
    if devices[0] not in (current, address):
        raise OtherDeviceInProgrammingMode(devices[0], current)
    logger.info("unload: writing %s to the device in programming mode", address)

    async def restart() -> None:
        async with xknx.management.connection(address=address) as connection:
            await dm_restart_r_co(connection)

    async def write_and_restart() -> None:
        try:
            await xknx.management.broadcast.send(
                payload=apci.IndividualAddressWrite(address=address)
            )
        except CommunicationError:
            # The device may have got it all the same.
            with contextlib.suppress(
                ManagementConnectionError, CommunicationError, RestartNotTaken
            ):
                await restart()
                if not await nm_individual_address_read(xknx):
                    guard.addressed()
            raise
        guard.addressed()
        # Whether it left programming mode is checked below.
        with contextlib.suppress(ManagementConnectionError, RestartNotTaken):
            await restart()

    # Without its restart it would stay in programming mode.
    await _to_the_end(write_and_restart())
    for _ in range(_PROGRAMMING_MODE_CHECKS):
        if address not in await nm_individual_address_read(xknx):
            return
    raise ProgrammingModeStillOn(
        f"The device {address} is still in programming mode: switch its programming mode off.",
        address,
    )
