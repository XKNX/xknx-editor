"""Master Reset of a device (A_Restart with an erase code), and what the device answers."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from xknx.exceptions import ManagementConnectionError
from xknx.telegram.apci import RestartMasterReset, RestartMasterResetResponse

from .errors import (
    ConnectionNotTaken,
    FrameNotSent,
    LoadStateError,
    MasterResetRefused,
)
from .management_transport import hold_connections
from .session import management_session

if TYPE_CHECKING:
    from xknx import XKNX
    from xknx.telegram.address import IndividualAddress

    from .data_secure import DeviceSecurity
    from .programmer import BusConnection
    from .serial_check import SerialNumberCheck

logger = logging.getLogger(__name__)

# How long (seconds) a device may restart after a Master Reset without reporting a Process Time:
# it has to report one only when it needs longer than this (KNX 3/5/2 section 3.7.1.2.2).
UNCONFIRMED_MASTER_RESET_COOLDOWN: Final = 5.0
# The longest a reported Process Time (up to 18 h) keeps the next connection to the device
# waiting; a device still restarting then fails that operation as one that does not respond.
MAX_PROCESS_TIME: Final = 60.0


@dataclass(frozen=True, slots=True)
class MasterResetResult:
    """How a Master Reset that was sent and not refused ended: ``confirmed`` by the device, with
    the ``process_time`` (seconds) it needs until it is reachable again, or sent without a
    confirmation."""

    confirmed: bool
    process_time: int | None = None


async def request_master_reset(
    connection: BusConnection, erase_code: int, channel_number: int = 0
) -> MasterResetResult:
    """Send a Master Reset over an open ``connection`` and wait for the device's answer.

    Raises :class:`MasterResetRefused` when the device refuses it, and the connection's error
    when it could not be sent (no device took the connection, the interface failed).

    Existing implementations may not answer at all, or only perform a Basic Restart (3/5/2
    sections 3.7.2/3.7.3, footnotes 10 and 11): a device that drops the connection or stays
    silent may have been reset or not, so the result is not confirmed.
    """
    try:
        telegram = await connection.request(
            RestartMasterReset(erase_code=erase_code, channel_number=channel_number),
            RestartMasterResetResponse,
        )
    except (ConnectionNotTaken, FrameNotSent):
        raise
    except ManagementConnectionError as exc:
        logger.warning(
            "master reset (erase code %d, channel %d) not confirmed: %s",
            erase_code,
            channel_number,
            exc,
        )
        return MasterResetResult(confirmed=False)
    payload = telegram.payload
    if not isinstance(payload, RestartMasterResetResponse):
        raise LoadStateError("no master reset response received")
    if payload.error_code != 0:
        raise MasterResetRefused(erase_code, channel_number, payload.error_code)
    logger.debug(
        "master reset confirmed: erase_code=%d channel=%d process_time=%d",
        erase_code,
        channel_number,
        payload.process_time,
    )
    return MasterResetResult(confirmed=True, process_time=payload.process_time)


async def master_reset(
    xknx: XKNX,
    address: IndividualAddress,
    erase_code: int,
    security: DeviceSecurity | None = None,
    serial_check: SerialNumberCheck | None = None,
) -> MasterResetResult:
    """Reset the device at ``address`` over a connection of its own, secured with its Tool Key
    when ``security`` is set (3/5/1 section 6.3.10: a secured device rejects a plain one); see
    :func:`request_master_reset`. Canceling it while it waits for the answer ends the wait: the
    reset is on its way then, so the result is not confirmed. The next connection to the device
    waits until it has restarted: for the Process Time it reported, else
    :data:`UNCONFIRMED_MASTER_RESET_COOLDOWN`. With ``serial_check``, another device than the
    project's is not reset (:class:`~.errors.SerialNumberDiffers`); one whose serial number cannot
    be read, also not over a second connection, is."""
    from .programmer import DeviceProgrammer

    manager = management_session(xknx, address, security)
    result: MasterResetResult | None = None
    try:
        connection = await manager.open()
        while (
            serial_check is not None
            and serial_check.pending
            and not await serial_check.compare(DeviceProgrammer(connection))
        ):
            await manager.close()
            connection = await manager.open()
        try:
            result = await request_master_reset(connection, erase_code)
        except asyncio.CancelledError:
            logger.warning("%s: canceled while waiting for the answer", address)
            result = MasterResetResult(confirmed=False)
        hold_connections(
            address,
            min(
                result.process_time or UNCONFIRMED_MASTER_RESET_COOLDOWN,
                MAX_PROCESS_TIME,
            ),
        )
    finally:
        # The device drops the connection while it restarts, so the closing is not checked.
        try:
            with contextlib.suppress(Exception):
                await manager.close()
        except asyncio.CancelledError:
            # The closing of a lost tunnel can take long; what the device did stays known.
            if result is None:
                raise
    assert result is not None  # else it raised
    return result
