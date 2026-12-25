"""Telling an operation that ended because the connection to the interface was lost or closed from
one whose device did not respond."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from xknx.core.connection_state import XknxConnectionState
from xknx.exceptions import CommunicationError, ConfirmationError

if TYPE_CHECKING:
    from xknx import XKNX


class InterfaceConnectionLost(CommunicationError):
    """A telegram was not sent, or not confirmed, because the connection to the interface was
    lost or closed."""


class UnconfirmedConnectionLost(InterfaceConnectionLost, ConfirmationError):
    """The interface got the telegram, or may have, but the connection was lost before its
    confirmation. Still a ``ConfirmationError``: whoever repeats a telegram that was not confirmed
    does so here as well, since the connection may come back."""


@contextmanager
def tells_lost_connection(xknx: XKNX) -> Generator[None]:
    """Raise :class:`InterfaceConnectionLost` for a telegram that fails while the connection is
    down. One that an open interface refuses or does not confirm keeps its error."""
    try:
        yield
    except CommunicationError as exc:
        if xknx.connection_manager.state is XknxConnectionState.CONNECTED:
            raise
        lost = (
            UnconfirmedConnectionLost
            if isinstance(exc, ConfirmationError)
            else InterfaceConnectionLost
        )
        raise lost(str(exc), exc.should_log) from exc


def connection_lost(error: BaseException) -> bool:
    """Whether ``error`` comes from a lost or closed connection to the interface, directly or
    through the errors it caused (xknx reports it as a failed connection to the device)."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        if isinstance(current, InterfaceConnectionLost):
            return True
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return False
