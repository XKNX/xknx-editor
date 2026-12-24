"""The plain ``ManagementConnectionError`` of xknx's address procedures, which tells what went
wrong only in its text, as the errors that say it with their class and fields. Its subclasses (a
timeout, a refused connection) are errors of the connection itself and stay as they are."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from xknx.exceptions import ManagementConnectionError

from .errors import AddressNotTaken, SeveralDevicesToAddress

if TYPE_CHECKING:
    from collections.abc import Generator

    from xknx.telegram.address import IndividualAddress


@contextlib.contextmanager
def one_device_to_address() -> Generator[None]:
    """Around ``nm_individual_address_read`` with ``raise_if_multiple``."""
    try:
        yield
    except ManagementConnectionError as exc:
        if type(exc) is not ManagementConnectionError:
            raise
        raise SeveralDevicesToAddress(str(exc)) from exc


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
