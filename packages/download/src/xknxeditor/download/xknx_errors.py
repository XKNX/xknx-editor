"""The plain ``ManagementConnectionError`` of xknx's address procedures, which tells what went
wrong only in its text, as the errors that say it with their class and fields. Its subclasses (a
timeout, a refused connection) are errors of the connection itself and stay as they are."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from xknx.exceptions import ManagementConnectionError
from xknx.telegram import apci

from .errors import AddressNotTaken, SeveralDevicesToAddress

if TYPE_CHECKING:
    from collections.abc import Generator

    from xknx import XKNX
    from xknx.telegram.address import IndividualAddress


async def nm_individual_address_read(
    xknx: XKNX, timeout: float | None = 3, raise_if_multiple: bool = False
) -> list[IndividualAddress]:
    """xknx's procedure of this name, but with ``raise_if_multiple`` the error, which ends it at
    the second answer as there, names the devices that answered."""
    addresses: list[IndividualAddress] = []
    async with contextlib.aclosing(
        xknx.management.broadcast.request(apci.IndividualAddressRead(), timeout=timeout)
    ) as answers:
        async for answer in answers:
            addresses.append(answer.source_address)
            if raise_if_multiple and len(addresses) > 1:
                raise SeveralDevicesToAddress(addresses)
    return addresses


@contextlib.contextmanager
def address_by_serial_number(
    serial_number: bytes, address: IndividualAddress
) -> Generator[None]:
    """Around ``nm_individual_address_serial_number_write``."""
    try:
        yield
    except ManagementConnectionError as exc:
        if type(exc) is not ManagementConnectionError:
            raise
        raise AddressNotTaken(str(exc), serial_number, address) from exc
