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
        self.pending = (
            property_services
            and stored is not None
            and not suspicious_serial_number(stored)
        )

    async def compare(self, programmer: DeviceProgrammer) -> bool:
        """Read the serial number over an open connection, unless that was done before. Raises
        :class:`SerialNumberDiffers` for another device. ``False`` when it could not be read:
        the operation goes on without it, over a new connection, as this one may have ended."""
        if not self.pending:
            return True
        self.pending = False
        try:
            found = await programmer.read_property(0, PID_SERIAL_NUMBER) or None
        except (ManagementConnectionError, DownloadError) as exc:
            logger.info("serial number of %s not readable: %s", self._address, exc)
            return False
        error = other_device(self._address, found, self._stored)
        if error is not None:
            raise error
        return True
