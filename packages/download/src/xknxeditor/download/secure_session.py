"""Open a Tool-Key secured point-to-point session for a download.

Wraps a point-to-point connection so that all its management traffic is KNX
Data Secure protected with the device's Tool Key: it installs
:class:`ToolKeyCemiSecure` on ``xknx.cemi_handler.data_secure`` (the same hook
xknx uses for group Data Secure, where each frame's transport-layer sequence
number is already assigned), opens the connection and runs the S-A_Sync
exchange, then restores the previous hook when the connection closes.

The :class:`DeviceProgrammer` sees a plain :class:`BusConnection`; securing and
unwrapping happen transparently on the CEMI path underneath it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final

from xknx.exceptions import (
    ManagementConnectionError,
    ManagementConnectionTimeout,
)
from xknx.telegram.apci import (
    APCIRequest,
    APCIService,
    DeviceDescriptorRead,
    SecureAPDU,
)

from .data_secure import (
    CemiSecurer,
    DeviceSecurity,
    KeysNotAccepted,
    SecureManagement,
    ToolKeyCemiSecure,
    remove_securer,
)
from .errors import (
    ConnectionEndedUnanswered,
    DeviceStoppedAnswering,
    ManagementAckTimeout,
)
from .session import connect

if TYPE_CHECKING:
    from xknx import XKNX
    from xknx.telegram.address import IndividualAddress

    from .programmer import BusConnection, ConnectionManager

logger = logging.getLogger(__name__)

# The S-AL user starts a 6 s timeout for the S-A_Sync response, and the device
# will not answer two requests within 1 s of each other (3/3/7 5.3.2).
_SYNC_RETRY_DELAY: Final = 1.0
# How often the keys are tried in turn at least; the first one always twice, and without a
# transport connection, where a telegram gets lost more easily, each one that often.
_SYNC_ATTEMPTS: Final = 3
# That holds across connections too: a download opens a few short sessions to the same device in
# a row, so each S-A_Sync waits until the device's last S-A_Sync response is that long ago.
_SYNC_INTERVAL: Final = 1.2
# Raw individual address -> time.monotonic() of the device's last S-A_Sync response.
_last_sync_response: dict[int, float] = {}


# The armed hook replaces this outgoing APDU with the S-A_Sync request, so the
# device never sees it - it is only a vehicle to drive one connection-oriented
# request/response over the transport layer.
@dataclass(slots=True)
class _SyncTrigger(APCIRequest[SecureAPDU]):
    """An A_DeviceDescriptor_Read of descriptor 0, answered by the S-A_Sync response."""

    CODE: ClassVar = APCIService.DEVICE_DESCRIPTOR_READ

    def calculated_length(self) -> int:
        """Get length of APCI payload."""
        return DeviceDescriptorRead(descriptor=0).calculated_length()

    @classmethod
    def from_knx(cls, raw: bytes) -> _SyncTrigger:
        """Parse/deserialize from KNX raw data."""
        DeviceDescriptorRead.from_knx(raw)
        return cls()

    def to_knx(self) -> bytearray:
        """Serialize to KNX raw data."""
        return DeviceDescriptorRead(descriptor=0).to_knx()


_SYNC_TRIGGER: Final = _SyncTrigger()


class SecureConnectionManager:
    """Open/close a Tool-Key secured connection to one device via ``xknx``.

    Implements the same open/close contract as the plain connection manager, so
    a Load Procedure runner can use it unchanged.
    """

    def __init__(
        self,
        xknx: XKNX,
        address: IndividualAddress,
        security: DeviceSecurity,
        *,
        transport: ConnectionManager | None = None,
    ) -> None:
        """Initialize for a target address and its Tool Key security material.

        ``transport`` opens the underlying channel; by default a connection-oriented
        xknx management connection."""
        self._xknx = xknx
        self._transport = transport
        self._address = address
        self._security = security
        self._management = SecureManagement(
            device=security, tool_address=xknx.current_address
        )
        self._connection: BusConnection | None = None
        self._previous_secure: CemiSecurer | None = None
        self._hook: ToolKeyCemiSecure | None = None

    async def open(self) -> BusConnection:
        """Install the securer, open the connection and run S-A_Sync. When that fails nothing
        stays open, as for a plain connection: the caller need not close it."""
        self._install()
        try:
            if self._transport is not None:
                self._connection = await self._transport.open()
            else:
                self._connection = await connect(self._xknx, self._address)
            await self._synchronize()
        except BaseException:
            # What the closing raises does not hide why it did not open.
            with contextlib.suppress(Exception):
                await self.close()
            raise
        assert self._connection is not None
        return self._connection

    async def close(self) -> None:
        """Close the connection and restore the previous CEMI securer."""
        try:
            if self._connection is not None:
                self._connection = None
                if self._transport is not None:
                    await self._transport.close()
                else:
                    with contextlib.suppress(ManagementConnectionError):
                        await self._xknx.management.disconnect(self._address)
        finally:
            self._restore()

    def _install(self) -> None:
        self._previous_secure = self._xknx.cemi_handler.data_secure
        hook = ToolKeyCemiSecure(
            self._management, self._address, previous=self._previous_secure
        )
        self._xknx.cemi_handler.data_secure = hook  # type: ignore[assignment]
        self._hook = hook

    def _restore(self) -> None:
        if self._hook is not None:
            remove_securer(self._xknx.cemi_handler, self._hook)
            self._hook = None

    @property
    def active_key(self) -> bytes:
        """The key the device answered with (the Tool Key or one of its alternatives)."""
        return self._management.active_key

    @property
    def device_sequence_number(self) -> int | None:
        """The device's next Sequence Number Sending; see :class:`SecureManagement`."""
        return self._management.device_sequence_number

    def change_tool_key(self, key: bytes) -> None:
        """The next request writes the Tool Key ``key``; see :meth:`SecureManagement.change_tool_key`."""
        self._management.change_tool_key(key)

    async def _synchronize(self) -> None:
        """Run the S-A_Sync exchange with the keys the device may have: the one that worked last
        first, then the Tool Key and its alternatives (3/5/2 4.1, Note 18). Each is tried once,
        and again in turn up to ``_SYNC_ATTEMPTS`` tries in all, the first one always twice: an
        answer may get lost. Without a transport connection, which repeats a lost telegram, each
        gets ``_SYNC_ATTEMPTS`` tries.

        The first try tells whether a device is there (:class:`ManagementAckTimeout` when not). One
        that is lost later is there all the same: nobody else may get its address."""
        keys = [self._management.active_key]
        keys += [key for key in self._security.keys if key not in keys]
        tries = max(_SYNC_ATTEMPTS, len(keys) + 1)
        if self._transport is not None:
            tries = _SYNC_ATTEMPTS * len(keys)
        for count in range(tries):
            number = count % len(keys)
            self._management.use_key(keys[number])
            try:
                if count:
                    await asyncio.sleep(_SYNC_RETRY_DELAY)
                    await self._reconnect()
                if await self._synchronize_once():
                    return
            except ManagementAckTimeout as exc:
                if not count:
                    raise
                raise DeviceStoppedAnswering(
                    f"The device at {self._address} stopped responding while its key was looked "
                    f"for: {exc}",
                    self._address,
                ) from exc
            logger.warning(
                "S-A_Sync response not received from %s (key %d of %d, attempt %d/%d)",
                self._address,
                number + 1,
                len(keys),
                count + 1,
                tries,
            )
        raise KeysNotAccepted(
            "no S-A_Sync response received - the device answered none of the known keys "
            "(Tool Key, FDSK); check the device address and the device certificate"
        )

    async def _synchronize_once(self) -> bool:
        """Whether the device answers an S-A_Sync request secured with the current key. One that
        has not the key acknowledges it and says nothing. It ends the connection it hears nothing
        more on after 6 s (3/3/4), about when the wait for the response ends. One that ends it
        without an acknowledgement is busy, which is raised."""
        assert self._connection is not None
        await self._wait_for_sync_interval()
        self._management.arm_sync()
        try:
            await self._connection.request(_SYNC_TRIGGER, SecureAPDU)
        except ManagementAckTimeout:
            raise
        except (ManagementConnectionTimeout, ConnectionEndedUnanswered):
            return False
        if self._management.synchronized:
            _last_sync_response[self._address.raw] = time.monotonic()
        return self._management.synchronized

    async def _reconnect(self) -> None:
        """Open the connection again for another try: the device has ended the one it did not
        answer on. Without a transport connection there is none to end."""
        if self._transport is not None:
            return
        self._connection = None
        with contextlib.suppress(ManagementConnectionError):
            await self._xknx.management.disconnect(self._address)
        self._connection = await connect(self._xknx, self._address)

    async def _wait_for_sync_interval(self) -> None:
        """Wait until the device's last S-A_Sync response is long enough ago for it to answer a
        new request (3/3/7: it ignores one within 1 s of its last response)."""
        last = _last_sync_response.get(self._address.raw)
        if last is None:
            return
        wait = last + _SYNC_INTERVAL - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
