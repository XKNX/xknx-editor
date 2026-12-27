"""xknx as XKNX/xknx#2026 changes it, for the tests to run with the xknx used today."""

from __future__ import annotations

import pytest
from xknx.management import management
from xknx.management.management import P2PConnection
from xknx.telegram import Telegram, tpci

from xknxeditor.download import management_transport


class _AwaitingConnection(P2PConnection):
    __slots__ = ("_sequence_awaiting_ack",)

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # pyright: ignore[reportArgumentType]
        self._sequence_awaiting_ack: int | None = None

    def takes(self, control: tpci.TAck | tpci.TNak) -> bool:
        if control.sequence_number != self._sequence_awaiting_ack:
            return False
        if isinstance(control, tpci.TAck):
            self._sequence_awaiting_ack = None
        return True


def take_only_awaited_acks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let connections ignore each T_ACK and T_NAK but the one of the frame that is noted in
    ``_sequence_awaiting_ack``, and each frame takes one T_ACK. An xknx that does so itself
    stays as it is."""
    if "_sequence_awaiting_ack" in P2PConnection.__slots__:
        return
    transport = management_transport._TransportP2PConnection  # pyright: ignore[reportPrivateUsage]
    xknx_process = transport.xknx_process

    def process(self: P2PConnection, telegram: Telegram) -> None:
        assert isinstance(self, _AwaitingConnection)
        control = telegram.tpci
        if isinstance(control, tpci.TAck | tpci.TNak) and not self.takes(control):
            return
        xknx_process(self, telegram)

    monkeypatch.setattr(management, "P2PConnection", _AwaitingConnection)
    monkeypatch.setattr(transport, "xknx_process", process)
