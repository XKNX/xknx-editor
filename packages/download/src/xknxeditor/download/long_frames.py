"""Notes which long frames of a download get through to the device and back.

An interface or a coupler on the way may pass less than the device takes: a longer frame is lost
without a word, the device's answer as well as the request (issues #245 and #215)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknx.exceptions import ManagementConnectionError
from xknx.telegram.apci import (
    MemoryExtendedRead,
    MemoryExtendedWrite,
    MemoryRead,
    MemoryWrite,
    PropertyExtValueRead,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteUnCon,
    PropertyValueRead,
    PropertyValueWrite,
    UserMemoryRead,
    UserMemoryWrite,
)

from .programmer import (
    DEFAULT_MAX_APDU_LENGTH,
    EXTENDED_MEMORY_OVERHEAD,
    MEMORY_OVERHEAD,
    USER_MEMORY_OVERHEAD,
)

if TYPE_CHECKING:
    from xknx.telegram import Telegram
    from xknx.telegram.apci import APCI

    from .programmer import BusConnection


# Stands for the answer with several elements of a property: the request does not name their size,
# so it may have been as long as any.
_ANY_LENGTH = 0xFF


def _answer_length(payload: APCI) -> int:
    """The length of the answer to ``payload``, as far as the request tells it."""
    match payload:
        case MemoryRead():
            return MEMORY_OVERHEAD + payload.count
        case UserMemoryRead():
            return USER_MEMORY_OVERHEAD + payload.count
        case MemoryExtendedRead():
            return EXTENDED_MEMORY_OVERHEAD + payload.count
        case PropertyValueRead() if payload.count > 1:
            return _ANY_LENGTH
        case PropertyExtValueRead() if payload.nr_of_elem > 1:
            return _ANY_LENGTH
        case _:
            return 0


def _splits(payload: APCI) -> bool:
    """Whether shorter frames carry the same in more of them: memory, and several elements of
    a property."""
    match payload:
        case PropertyValueRead() | PropertyValueWrite():
            return payload.count > 1
        case (
            PropertyExtValueRead()
            | PropertyExtValueWriteCon()
            | PropertyExtValueWriteUnCon()
        ):
            return payload.nr_of_elem > 1
        case _:
            return isinstance(
                payload,
                MemoryRead
                | MemoryWrite
                | UserMemoryRead
                | UserMemoryWrite
                | MemoryExtendedRead
                | MemoryExtendedWrite,
            )


class LongFrames:
    """The long frames of a download, over all its connections."""

    def __init__(self, overhead: int = 0) -> None:
        """``overhead``: the octets a secured session adds to each APDU."""
        self._overhead = overhead
        # The longest APDU that got through, in either direction.
        self.longest = 0
        # The longest frame of the exchanges that got no answer since one got through, when it
        # is a long one and shorter ones carry the same, else 0. The loss may only show in the
        # exchange after it: a device that hears nothing ends the connection.
        self.lost = 0
        # The longest frame a device only acknowledged since its last answer: it may have ended
        # the connection over it, which the next exchange finds out.
        self._acknowledged = 0
        # Whether any of these was lost, also when the download went on with shorter ones.
        self.ever_lost = False

    def watch(self, connection: BusConnection) -> BusConnection:
        """``connection``, with its frames noted here."""
        self.lost = self._acknowledged = 0
        return _WatchedConnection(connection, self)

    def passed(self, *payloads: object) -> None:
        self.lost = self._acknowledged = 0
        for payload in payloads:
            length = getattr(payload, "calculated_length", None)
            if length is not None:
                self.longest = max(self.longest, length() + self._overhead)

    def acknowledged(self, payload: APCI) -> None:
        """``payload`` was sent, and the device acknowledged it on the transport layer."""
        self.passed(payload)
        self._acknowledged = self._long(payload, 0)

    def failed(self, payload: APCI) -> None:
        self.lost = max(
            self.lost, self._acknowledged, self._long(payload, _answer_length(payload))
        )
        self.ever_lost = self.ever_lost or self.lost > 0

    def _long(self, payload: APCI, answer: int) -> int:
        """The length of ``payload`` or of an answer of ``answer`` octets to it, 0 when that is
        no long frame or shorter ones do not carry the same."""
        length = max(payload.calculated_length(), answer) + self._overhead
        return length if length > DEFAULT_MAX_APDU_LENGTH and _splits(payload) else 0


class _WatchedConnection:
    def __init__(self, connection: BusConnection, frames: LongFrames) -> None:
        self._connection = connection
        self._frames = frames

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        try:
            await self._connection.send_data(payload, wait_for_ack)
        except ManagementConnectionError:
            self._frames.failed(payload)
            raise
        if wait_for_ack:
            self._frames.acknowledged(payload)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        try:
            telegram = await self._connection.request(payload, expected)
        except ManagementConnectionError:
            self._frames.failed(payload)
            raise
        self._frames.passed(payload, telegram.payload)
        return telegram
