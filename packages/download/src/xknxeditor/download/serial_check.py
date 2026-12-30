"""Whether the device at an address is the project's, by its serial number.

Two devices of one type take each other's downloads: neither the mask version nor the loaded
application tells them apart. Everything that writes to a device at its address compares the
serial number first, on the connection it writes over.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

from xknx.exceptions import ManagementConnectionError

from .errors import DownloadError, SerialNumberDiffers
from .serial_numbers import suspicious_serial_number

if TYPE_CHECKING:
    from xknx.telegram.address import IndividualAddress

    from .programmer import DeviceProgrammer

logger = logging.getLogger(__name__)

PID_SERIAL_NUMBER: Final = 11
# How often a serial number to compare is asked for, each time over a new connection: a single
# answer that is lost must not let another device through.
SERIAL_NUMBER_READS: Final = 2


def tells_apart(stored: bytes | None) -> bool:
    """Whether ``stored``, the project's serial number, can tell its device from another one."""
    return stored is not None and not suspicious_serial_number(stored)


def other_device(
    address: IndividualAddress, found: bytes | None, stored: bytes | None
) -> SerialNumberDiffers | None:
    """The error when the device at ``address``, which has the serial number ``found``, is not
    the project's, which has ``stored``; ``None`` when it is, or when one of them is missing or
    cannot tell a device apart."""
    if found is None or stored is None or found == stored:
        return None
    if suspicious_serial_number(found) or suspicious_serial_number(stored):
        return None
    return SerialNumberDiffers(
        f"The device at {address} has the serial number {found.hex().upper()}, the project "
        f"has {stored.hex().upper()} for it. Nothing was written.",
        found,
        stored,
    )


class SerialNumberCheck:
    """Compares the serial number of the device at ``address`` with ``stored``, the project's,
    once for a whole operation. It reads nothing when the project has none that tells a device
    apart, or without ``property_services`` (a BCU 1 has no properties to read it from)."""

    def __init__(
        self,
        address: IndividualAddress,
        stored: bytes | None,
        *,
        property_services: bool = True,
    ) -> None:
        self._address = address
        self._stored = stored
        self._reads_left = (
            SERIAL_NUMBER_READS if property_services and tells_apart(stored) else 0
        )

    @property
    def pending(self) -> bool:
        """Whether the serial number is still to be read."""
        return self._reads_left > 0

    async def compare(self, programmer: DeviceProgrammer) -> bool:
        """Read the serial number over an open connection, unless that was done before. Raises
        :class:`SerialNumberDiffers` for another device. ``False`` when it could not be read:
        this connection may have ended, so the caller opens a new one and calls this again. It
        reads the number once more there; when that fails too, the operation goes on without
        it, over another new connection."""
        if not self.pending:
            return True
        self._reads_left -= 1
        try:
            found = await programmer.read_property(0, PID_SERIAL_NUMBER) or None
        except (ManagementConnectionError, DownloadError) as exc:
            logger.info("serial number of %s not readable: %s", self._address, exc)
            return False
        self._reads_left = 0
        error = other_device(self._address, found, self._stored)
        if error is not None:
            raise error
        return True
