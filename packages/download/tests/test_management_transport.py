"""Transport retries preserve sequence numbers and stop when the connection fails."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest
from xknx import XKNX
from xknx.exceptions import (
    CommunicationError,
    ConfirmationError,
    ManagementConnectionError,
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.management import management
from xknx.management.management import P2PConnection
from xknx.telegram import IndividualAddress, Telegram, TelegramDirection, apci, tpci

from xknxeditor.download import management_transport
from xknxeditor.download.errors import (
    ConnectionDisturbed,
    ConnectionEndedUnanswered,
    FrameNotSent,
    ManagementAckTimeout,
    MemoryWriteNotAcknowledged,
)
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.session import XknxBusConnection, XknxConnectionManager

from .awaited_ack import take_only_awaited_acks

_ADDRESS = IndividualAddress("1.3.39")
_WRITE = apci.MemoryWrite(address=0x54, data=bytes(13))


@pytest.fixture(autouse=True)
def _short_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.005)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.01)
    monkeypatch.setattr(management, "MANAGEMENT_MAX_REPETITIONS", 3)
    monkeypatch.setattr("xknxeditor.download.programmer._TRANSIENT_RETRY_DELAY", 0.0)
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)


class _Peer:
    def __init__(self) -> None:
        self.xknx = XKNX()
        self.sent: list[Telegram] = []
        self.on_data: Callable[[Telegram], None] = lambda _: None
        self.xknx.cemi_handler = AsyncMock(send_telegram=self.send)

    async def connect(self) -> P2PConnection:
        return await self.xknx.management.connect(_ADDRESS, rate_limit=0)

    async def send(self, telegram: Telegram) -> None:
        self.sent.append(telegram)
        if isinstance(telegram.tpci, tpci.TDataConnected):
            self.on_data(telegram)

    def receive(self, control: tpci.TPCI, payload: apci.APCI | None = None) -> None:
        self.xknx.management.process(
            Telegram(
                source_address=_ADDRESS,
                destination_address=self.xknx.current_address,
                direction=TelegramDirection.INCOMING,
                tpci=control,
                payload=payload,
            )
        )

    def ack(self, telegram: Telegram) -> None:
        assert isinstance(telegram.tpci, tpci.TDataConnected)
        self.receive(tpci.TAck(telegram.tpci.sequence_number))

    @property
    def sequences(self) -> list[int]:
        return [
            telegram.tpci.sequence_number
            for telegram in self.sent
            if isinstance(telegram.tpci, tpci.TDataConnected)
        ]


async def _assert_closed(
    peer: _Peer, connection: P2PConnection, *, by_peer: bool = False
) -> None:
    before = len(peer.sent)
    with pytest.raises(ManagementConnectionRefused):
        await connection.send_data(_WRITE)
    assert len(peer.sent) == before
    if by_peer:
        # as xknx: closing a connection the peer closed is refused
        with pytest.raises(ManagementConnectionRefused):
            await peer.xknx.management.disconnect(_ADDRESS)
    else:
        # closed here already: closing it ends it quietly, without another T_Disconnect
        await peer.xknx.management.disconnect(_ADDRESS)
    assert len(peer.sent) == before
    fresh = await peer.connect()
    peer.on_data = peer.ack
    await fresh.send_data(_WRITE)
    assert peer.sequences[-1] == 0
    await fresh.disconnect()


@pytest.mark.parametrize("negative_ack", [False, True])
async def test_one_missing_or_negative_ack_repeats_the_same_frame(
    negative_ack: bool,
) -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        if len(peer.sequences) == 1:
            if negative_ack:
                peer.receive(tpci.TNak(0))
            return
        peer.ack(telegram)

    peer.on_data = respond
    await connection.send_data(_WRITE)
    await connection.send_data(_WRITE)
    assert peer.sequences == [0, 0, 1]
    data = [t for t in peer.sent if isinstance(t.tpci, tpci.TDataConnected)]
    assert data[0] is data[1]
    assert not any(isinstance(t.tpci, tpci.TDisconnect) for t in peer.sent)
    await connection.disconnect()


async def test_an_xknx_that_takes_only_the_awaited_ack_gets_its_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    take_only_awaited_acks(monkeypatch)
    peer = _Peer()
    connection = await peer.connect()
    peer.on_data = peer.ack
    await connection.send_data(_WRITE)
    await connection.send_data(_WRITE)
    assert peer.sequences == [0, 1]
    await connection.disconnect()


@pytest.mark.parametrize("use_request", [False, True])
async def test_exhausted_ack_retries_close_without_advancing(use_request: bool) -> None:
    peer = _Peer()
    connection = await peer.connect()
    with pytest.raises(ManagementAckTimeout, match="sequence 0 after 4 transmissions"):
        if use_request:
            await connection.request(_WRITE)
        else:
            await connection.send_data(_WRITE)
    assert peer.sequences == [0, 0, 0, 0]
    assert isinstance(peer.sent[-1].tpci, tpci.TDisconnect)
    await _assert_closed(peer, connection)


async def test_a_disconnect_in_the_moment_the_wait_ends_is_no_timeout() -> None:
    """A device that refuses the connection is there: a timeout would mean its address is free."""
    peer = _Peer()
    connection = await peer.connect()

    def respond(_telegram: Telegram) -> None:
        loop = asyncio.get_running_loop()
        # Both are due once the event loop goes on: the disconnect, then the end of the wait.
        loop.call_later(0.001, peer.receive, tpci.TDisconnect())
        loop.call_soon(time.sleep, 0.02)

    peer.on_data = respond
    with pytest.raises(ManagementConnectionRefused):
        await connection.request(_WRITE)
    assert peer.sequences == [0]


async def test_wrong_ack_sequence_alone_is_no_acknowledgement() -> None:
    peer = _Peer()
    connection = await peer.connect()
    peer.on_data = lambda _: peer.receive(tpci.TAck(7))
    with pytest.raises(ManagementAckTimeout, match="sequence 0 after 4 transmissions"):
        await connection.request(_WRITE)
    assert peer.sequences == [0, 0, 0, 0]
    assert isinstance(peer.sent[-1].tpci, tpci.TDisconnect)
    await _assert_closed(peer, connection)


@pytest.mark.parametrize("later", [False, True])
@pytest.mark.parametrize("acknowledged", [False, True])
async def test_a_disconnect_tells_whether_the_frame_was_acknowledged(
    acknowledged: bool, later: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the acknowledgement the device is busy, with it it has no answer."""
    # A timer may fire 16 ms late on Windows: the disconnect has to come before the wait ends.
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 1.0)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 1.0)
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        if acknowledged:
            peer.ack(telegram)
        if later:
            asyncio.get_running_loop().call_later(
                0.002, peer.receive, tpci.TDisconnect()
            )
        else:
            peer.receive(tpci.TDisconnect())

    peer.on_data = respond
    with pytest.raises(ManagementConnectionRefused) as error:
        await connection.request(apci.DeviceDescriptorRead(descriptor=0))
    assert isinstance(error.value, ConnectionEndedUnanswered) is acknowledged


async def test_a_disconnect_right_after_a_nak_is_no_acknowledgement() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(_telegram: Telegram) -> None:
        peer.receive(tpci.TNak(0))
        peer.receive(tpci.TDisconnect())

    peer.on_data = respond
    with pytest.raises(ManagementConnectionRefused) as error:
        await connection.request(apci.DeviceDescriptorRead(descriptor=0))
    assert not isinstance(error.value, ConnectionEndedUnanswered)


async def test_repeated_ack_of_the_previous_frame_is_ignored() -> None:
    # Issue #242: the interface repeats a frame whose layer-2 acknowledgement it missed,
    # and the device acknowledges it again while the next frame waits for its own ACK.
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        sequence = telegram.tpci.sequence_number
        if sequence:
            peer.receive(tpci.TAck(sequence - 1))
        peer.ack(telegram)

    peer.on_data = respond
    await connection.send_data(_WRITE)
    await connection.send_data(_WRITE)
    await connection.send_data(_WRITE)
    assert peer.sequences == [0, 1, 2]
    assert not any(isinstance(t.tpci, tpci.TDisconnect) for t in peer.sent)
    await connection.disconnect()


async def test_ack_left_from_a_previous_connection_is_ignored() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        peer.receive(tpci.TAck(11))
        peer.ack(telegram)

    peer.on_data = respond
    await connection.send_data(_WRITE)
    assert peer.sequences == [0]
    await connection.disconnect()


async def test_wrong_nak_sequence_is_ignored_while_waiting_for_ack() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        peer.receive(tpci.TNak(7))
        peer.ack(telegram)

    peer.on_data = respond
    await connection.send_data(_WRITE)
    assert peer.sequences == [0]
    await connection.disconnect()


async def test_reconnect_waits_only_after_failure_on_the_same_bus_and_peer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    peer = _Peer()
    connection = await peer.connect()
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 2.5)
    peer.on_data = lambda _: peer.receive(tpci.TDisconnect())
    with pytest.raises(ManagementConnectionRefused):
        await connection.send_data(_WRITE)
    with pytest.raises(ManagementConnectionRefused):
        await peer.xknx.management.disconnect(_ADDRESS)
    sleep = AsyncMock()
    monkeypatch.setattr(management_transport.asyncio, "sleep", sleep)
    other_peer = await peer.xknx.management.connect(IndividualAddress("1.3.40"))
    await other_peer.disconnect()
    other_bus = _Peer()
    other_connection = await other_bus.connect()
    await other_connection.disconnect()
    sleep.assert_not_called()
    fresh = await peer.connect()
    sleep.assert_awaited_once()
    assert 0 < sleep.await_args.args[0] <= 2.5
    await fresh.disconnect()
    clean = await peer.connect()
    assert sleep.await_count == 1
    await clean.disconnect()


async def test_repeated_nak_exhausts_the_same_transport_budget() -> None:
    peer = _Peer()
    connection = await peer.connect()
    peer.on_data = lambda _: peer.receive(tpci.TNak(0))
    with pytest.raises(ConnectionDisturbed, match="repeated NAK"):
        await connection.send_data(_WRITE)
    assert peer.sequences == [0, 0, 0, 0]
    await _assert_closed(peer, connection)


async def test_a_key_that_did_not_arrive_is_not_in_the_error() -> None:
    """The errors reach the window and the log."""
    key = bytes(range(16))
    write = apci.PropertyValueWrite(object_index=5, property_id=56, data=key)
    texts: list[str] = []

    async def fails(answer: Callable[[Telegram], None]) -> None:
        peer = _Peer()
        connection = await peer.connect()
        peer.on_data = answer.__get__(peer)
        with pytest.raises(ManagementConnectionError) as caught:
            await connection.send_data(write)
        texts.append(str(caught.value))

    def refuse(peer: _Peer, _telegram: Telegram) -> None:
        peer.receive(tpci.TNak(0))

    def ignore(_peer: _Peer, _telegram: Telegram) -> None: ...

    def lose(_peer: _Peer, telegram: Telegram) -> None:
        raise ConfirmationError(f"timed out for {telegram}")

    def break_off(_peer: _Peer, telegram: Telegram) -> None:
        raise CommunicationError(f"could not send {telegram}")

    for answer in (refuse, ignore, lose, break_off):
        await fails(answer)
    for text in texts:
        assert 'property_id="56"' in text
        assert key.hex() not in text


@pytest.mark.parametrize("before_disconnect", ["nothing", "ack", "response", "both"])
async def test_peer_disconnect_stops_pending_send_even_with_completed_waiters(
    before_disconnect: str,
) -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        if before_disconnect in ("ack", "both"):
            peer.ack(telegram)
        if before_disconnect in ("response", "both"):
            peer.receive(
                tpci.TDataConnected(0),
                apci.MemoryResponse(address=_WRITE.address, data=_WRITE.data),
            )
        peer.receive(tpci.TDisconnect())

    peer.on_data = respond
    with pytest.raises(ManagementConnectionRefused):
        await connection.request(_WRITE)
    assert peer.sequences == [0]
    await _assert_closed(peer, connection, by_peer=True)


class _ConfirmingBus:
    """A real xknx whose interface confirms every frame: the T_Connect negatively when
    ``negative`` (no device on the bus took it)."""

    def __init__(self, *, negative: bool) -> None:
        from types import SimpleNamespace

        self.xknx = XKNX()
        self.negative = negative
        self.sent: list[object] = []
        self.xknx.knxip_interface = SimpleNamespace(send_cemi=self._send_cemi)  # type: ignore[assignment]

    async def _send_cemi(self, cemi: object) -> None:
        from dataclasses import replace

        from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode

        assert isinstance(cemi, CEMIFrame) and isinstance(cemi.data, CEMILData)
        self.sent.append(cemi.data.tpci)
        negative = self.negative and isinstance(cemi.data.tpci, tpci.TConnect)
        data = CEMILData(
            flags=replace(cemi.data.flags, confirm_error=negative),
            src_addr=cemi.data.src_addr,
            dst_addr=cemi.data.dst_addr,
            tpci=cemi.data.tpci,
            payload=cemi.data.payload,
        )
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )


async def test_a_connection_no_device_took_fails_at_its_first_exchange() -> None:
    bus = _ConfirmingBus(negative=True)
    connection = await bus.xknx.management.connect(_ADDRESS, rate_limit=0)
    # At once, as unanswered: without sending the frame and waiting for its ACKs.
    with pytest.raises(ManagementAckTimeout, match="no device on the bus took"):
        await connection.request(apci.DeviceDescriptorRead(descriptor=0))
    await bus.xknx.management.disconnect(_ADDRESS)
    # Nor a T_Disconnect: nobody has the connection.
    assert [type(sent).__name__ for sent in bus.sent] == ["TConnect"]
    assert not management_transport._UNCONFIRMED
    assert id(connection) not in management_transport._CLOSED_HERE
    assert _ADDRESS not in bus.xknx.management._connections


@pytest.mark.parametrize("negative", [False, True])
async def test_the_address_check_takes_an_unconfirmed_connection_for_a_free_address(
    negative: bool,
) -> None:
    from xknx.management.procedures.network.nm_individual_address_check import (
        nm_individual_address_check,
    )

    bus = _ConfirmingBus(negative=negative)
    assert await nm_individual_address_check(bus.xknx, _ADDRESS) is False
    # Without the negative confirmation the frame went out and was repeated unacknowledged.
    frames = [sent for sent in bus.sent if isinstance(sent, tpci.TDataConnected)]
    assert len(frames) == (0 if negative else 4)


async def test_devices_that_take_a_connection_without_confirming_it() -> None:
    bus = _ConfirmingBus(negative=True)
    with management_transport.negative_connect_confirmations(
        bus.xknx, _ADDRESS, "M-0009_A-2077-11-1234"
    ):
        connection = await bus.xknx.management.connect(_ADDRESS, rate_limit=0)
        # The frame goes out (and, unanswered here, is repeated).
        with pytest.raises(ManagementAckTimeout):
            await connection.send_data(_WRITE)
    assert any(isinstance(sent, tpci.TDataConnected) for sent in bus.sent)
    assert not management_transport._ACCEPTING
    # Not for other applications, nor without one.
    for application in ("M-0009_A-2079-11-1234", None):
        with management_transport.negative_connect_confirmations(
            bus.xknx, _ADDRESS, application
        ):
            assert not management_transport._ACCEPTING


async def test_the_t_disconnect_of_a_failed_exchange_goes_before_a_new_t_connect() -> (
    None
):
    # through xknx's real cEMI handler: its send lock orders the frames as they are awaited
    bus = _ConfirmingBus(negative=False)
    connection = await bus.xknx.management.connect(_ADDRESS, rate_limit=0)
    with pytest.raises(ManagementAckTimeout):
        await connection.request(apci.DeviceDescriptorRead(descriptor=0))
    await bus.xknx.management.disconnect(_ADDRESS)
    await bus.xknx.management.connect(_ADDRESS, rate_limit=0)
    assert [type(sent).__name__ for sent in bus.sent] == [
        "TConnect",
        *["TDataConnected"] * (management.MANAGEMENT_MAX_REPETITIONS + 1),
        "TDisconnect",
        "TConnect",
    ]
    await bus.xknx.management.disconnect(_ADDRESS)


async def test_a_t_connect_from_the_connected_device_is_ignored() -> None:
    from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode

    bus = _ConfirmingBus(negative=False)
    connection = await bus.xknx.management.connect(_ADDRESS, rate_limit=0)

    def t_connect(source: IndividualAddress) -> CEMIFrame:
        return CEMIFrame(
            code=CEMIMessageCode.L_DATA_IND,
            data=CEMILData.init_from_telegram(
                Telegram(
                    destination_address=bus.xknx.current_address,
                    tpci=tpci.TConnect(),
                ),
                src_addr=source,
            ),
        )

    bus.sent.clear()
    bus.xknx.cemi_handler.handle_cemi_frame(t_connect(_ADDRESS))
    await asyncio.sleep(0.01)
    # neither refused with a T_Disconnect nor closed
    assert not bus.sent
    assert connection._connected
    assert bus.xknx.connection_manager.cemi_count_incoming == 1
    # one from another device is refused, as xknx does
    bus.xknx.cemi_handler.handle_cemi_frame(t_connect(IndividualAddress("1.3.40")))
    await asyncio.sleep(0.01)
    assert bus.sent == [tpci.TDisconnect()]
    await bus.xknx.management.disconnect(_ADDRESS)


@pytest.mark.parametrize("answers", [False, True])
async def test_individual_address_check(answers: bool) -> None:
    """NM_IndividualAddress_Check: an address nothing answers at is free, also after the
    connection was closed here for the missing ACKs."""
    from xknx.management.procedures.network.nm_individual_address_check import (
        nm_individual_address_check,
    )

    peer = _Peer()

    def respond(telegram: Telegram) -> None:
        if not answers:
            return
        peer.ack(telegram)
        peer.receive(
            tpci.TDataConnected(0),
            apci.DeviceDescriptorResponse(descriptor=0, value=0x07B0),
        )

    peer.on_data = respond
    assert await nm_individual_address_check(peer.xknx, _ADDRESS) is answers
    disconnects = [t for t in peer.sent if isinstance(t.tpci, tpci.TDisconnect)]
    assert len(disconnects) == 1
    # its connection is forgotten once it is closed
    assert not any(
        connection.xknx is peer.xknx
        for connection in management_transport._CLOSED_HERE.values()
    )


async def test_the_address_of_a_device_that_ends_the_connection_is_occupied() -> None:
    """NM_IndividualAddress_Check takes the refusal, also the one on closing, for an answer."""
    from xknx.management.procedures.network.nm_individual_address_check import (
        nm_individual_address_check,
    )

    peer = _Peer()
    peer.on_data = lambda _: peer.receive(tpci.TDisconnect())
    assert await nm_individual_address_check(peer.xknx, _ADDRESS) is True
    assert not peer.xknx.management._connections


async def test_closing_a_connection_the_device_ended_is_no_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    peer = _Peer()
    manager = XknxConnectionManager(peer.xknx, _ADDRESS)
    with caplog.at_level(logging.INFO, "xknx.management"):
        await manager.open()
        peer.receive(tpci.TDisconnect())
        await manager.close()
    # That the device ended it is told once.
    assert [(r.levelname, r.message) for r in caplog.records] == [
        ("INFO", "1.3.39 disconnected management session.")
    ]
    assert not peer.xknx.management._connections
    # The device has no connection any more.
    assert not any(isinstance(t.tpci, tpci.TDisconnect) for t in peer.sent)


async def test_closing_a_connection_that_does_not_exist_is_still_told(
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _Peer().xknx.management.disconnect(_ADDRESS)
    assert "connection does not exist" in caplog.text


@pytest.mark.parametrize("control", [tpci.TAck, tpci.TNak])
async def test_an_ack_after_the_exchange_is_ignored(
    control: type[tpci.TAck | tpci.TNak], caplog: pytest.LogCaptureFixture
) -> None:
    peer = _Peer()
    connection = await peer.connect()
    peer.on_data = peer.ack
    await connection.send_data(_WRITE)
    with caplog.at_level(logging.DEBUG, "xknx.management"):
        peer.receive(control(0))
    assert [r.levelname for r in caplog.records] == ["DEBUG"]
    await connection.send_data(_WRITE)
    assert peer.sequences == [0, 1]
    await connection.disconnect()


async def test_duplicate_ack_does_not_break_the_request() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        peer.ack(telegram)
        peer.ack(telegram)
        peer.receive(
            tpci.TDataConnected(0),
            apci.MemoryResponse(address=_WRITE.address, data=_WRITE.data),
        )

    peer.on_data = respond
    response = await connection.request(_WRITE)
    assert response.payload == apci.MemoryResponse(
        address=_WRITE.address, data=_WRITE.data
    )
    await connection.disconnect()


async def test_lost_response_can_be_retried_on_the_acknowledged_connection(
    caplog: pytest.LogCaptureFixture,
) -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        peer.ack(telegram)
        if len(peer.sequences) == 2:
            peer.receive(tpci.TDataConnected(0), apci.MemoryResponse(0x54, b"\x12"))

    peer.on_data = respond
    programmer = DeviceProgrammer(XknxBusConnection(connection))
    with caplog.at_level(logging.DEBUG):
        assert await programmer.read_memory(0x54, 1) == b"\x12"
    assert peer.sequences == [0, 1]
    assert "Cause: Timeout while waiting for" in caplog.text
    await connection.disconnect()


@pytest.mark.parametrize("wait_for_ack", [False, True])
async def test_send_failure_closes_connection(wait_for_ack: bool) -> None:
    peer = _Peer()
    connection = await peer.connect()

    def fail(_: Telegram) -> None:
        raise CommunicationError("interface unavailable")

    peer.on_data = fail
    with pytest.raises(FrameNotSent, match="interface unavailable"):
        await connection.send_data(_WRITE, wait_for_ack=wait_for_ack)
    await _assert_closed(peer, connection)


async def test_a_frame_the_interface_did_not_confirm_is_repeated() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        if len(peer.sequences) == 1:
            # lost by the interface: no L_Data.con, so no ACK either
            raise ConfirmationError("L_DATA_CON Data Link Layer confirmation timed out")
        peer.ack(telegram)

    peer.on_data = respond
    await connection.send_data(_WRITE)
    await connection.send_data(_WRITE)
    assert peer.sequences == [0, 0, 1]
    assert not any(isinstance(t.tpci, tpci.TDisconnect) for t in peer.sent)
    await connection.disconnect()


async def test_an_ack_of_a_frame_without_confirmation_is_taken() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        # the device took it, only the interface's confirmation got lost
        peer.ack(telegram)
        raise ConfirmationError("L_DATA_CON Data Link Layer confirmation timed out")

    peer.on_data = respond
    await connection.send_data(_WRITE)
    assert peer.sequences == [0]
    await connection.disconnect()


@pytest.mark.parametrize("error", [ConfirmationError, CommunicationError])
async def test_a_restart_the_device_acked_without_confirmation_is_sent(
    caplog: pytest.LogCaptureFixture, error: type[Exception]
) -> None:
    """#390: the interface the connection runs through acknowledges its restart and restarts
    before its L_Data.con; the ACK shows the restart arrived. The connection may be known to be
    lost by then."""
    peer = _Peer()
    connection = await peer.connect()

    def respond(telegram: Telegram) -> None:
        peer.ack(telegram)
        raise error("L_DATA_CON Data Link Layer confirmation timed out")

    peer.on_data = respond
    programmer = DeviceProgrammer(XknxBusConnection(connection))
    with caplog.at_level(logging.INFO):
        await programmer.restart()
    assert peer.sequences == [0]
    assert "unexpected ACK" not in caplog.text
    assert "the device acknowledged it" in caplog.text
    await connection.disconnect()


async def test_an_unconfirmed_frame_sent_without_ack_fails_without_an_ack() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def fail(_: Telegram) -> None:
        raise ConfirmationError("L_DATA_CON Data Link Layer confirmation timed out")

    peer.on_data = fail
    with pytest.raises(
        ManagementConnectionError, match=r"sequence 0 .*confirmation timed out"
    ):
        await connection.send_data(apci.Restart(), wait_for_ack=False)
    assert peer.sequences == [0]
    await _assert_closed(peer, connection)


async def test_a_nak_does_not_stand_for_a_confirmation() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def nak(telegram: Telegram) -> None:
        assert isinstance(telegram.tpci, tpci.TDataConnected)
        peer.receive(tpci.TNak(telegram.tpci.sequence_number))
        raise ConfirmationError("L_DATA_CON Data Link Layer confirmation timed out")

    peer.on_data = nak
    with pytest.raises(ManagementConnectionError, match="confirmation timed out"):
        await connection.send_data(apci.Restart(), wait_for_ack=False)
    await _assert_closed(peer, connection)


async def test_a_frame_sent_without_ack_takes_its_ack_quietly(
    caplog: pytest.LogCaptureFixture,
) -> None:
    peer = _Peer()
    connection = await peer.connect()
    peer.on_data = peer.ack
    with caplog.at_level(logging.WARNING):
        await connection.send_data(apci.Restart(), wait_for_ack=False)
    assert "unexpected ACK" not in caplog.text
    await connection.disconnect()


async def test_a_frame_never_confirmed_closes_the_connection() -> None:
    peer = _Peer()
    connection = await peer.connect()

    def fail(_: Telegram) -> None:
        raise ConfirmationError("L_DATA_CON Data Link Layer confirmation timed out")

    peer.on_data = fail
    with pytest.raises(
        ManagementConnectionError, match=r"sequence 0 .*confirmation timed out"
    ):
        await connection.send_data(_WRITE)
    assert peer.sequences == [0, 0, 0, 0]
    await _assert_closed(peer, connection)


async def test_cancelled_send_closes_connection() -> None:
    peer = _Peer()
    connection = await peer.connect()
    sent = asyncio.Event()
    peer.on_data = lambda _: sent.set()
    task = asyncio.create_task(connection.request(_WRITE))
    await sent.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await _assert_closed(peer, connection)


@pytest.mark.parametrize("failure", ["timeout", "wrong_ack", "nak", "disconnect"])
async def test_memory_failure_allows_smaller_blocks_on_a_fresh_connection(
    failure: str,
) -> None:
    peer = _Peer()
    manager = XknxConnectionManager(peer.xknx, _ADDRESS)
    counts: list[int] = []

    def respond(telegram: Telegram) -> None:
        payload = telegram.payload
        if isinstance(payload, apci.PropertyValueRead):
            peer.ack(telegram)
            peer.receive(
                tpci.TDataConnected(0),
                apci.PropertyValueResponse(
                    object_index=0, property_id=14, count=1, start_index=1, data=b"\x02"
                ),
            )
        elif isinstance(payload, apci.MemoryWrite):
            counts.append(len(payload.data))
            if len(payload.data) <= 12:
                peer.ack(telegram)
            elif failure == "wrong_ack":
                peer.receive(tpci.TAck(15))
            elif failure == "nak":
                assert isinstance(telegram.tpci, tpci.TDataConnected)
                peer.receive(tpci.TNak(telegram.tpci.sequence_number))
            elif failure == "disconnect":
                peer.receive(tpci.TDisconnect())

    peer.on_data = respond
    connection = await manager.open()
    programmer = DeviceProgrammer(connection, max_apdu_length=55)
    with pytest.raises(MemoryWriteNotAcknowledged):
        await programmer.write_memory(_WRITE.address, _WRITE.data)
    repetitions = 1 if failure == "disconnect" else 4
    assert counts == [13] * repetitions
    await manager.close()
    connection = await manager.open()
    programmer = DeviceProgrammer(connection, max_apdu_length=55)
    programmer.max_memory_service_count = 12
    await programmer.write_memory(_WRITE.address, _WRITE.data)
    assert counts[-2:] == [12, 1]
    assert peer.sequences == [0, *([1] * repetitions), 0, 1, 2]
    await manager.close()


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        ("silent", ManagementAckTimeout),
        ("no answer", ManagementConnectionTimeout),
        ("ended", ConnectionEndedUnanswered),
        ("refused frame", FrameNotSent),
    ],
)
async def test_a_failed_property_write_keeps_the_kind_of_error(
    failure: str, kind: type[ManagementConnectionError]
) -> None:
    peer = _Peer()

    def respond(telegram: Telegram) -> None:
        if failure == "refused frame":
            raise CommunicationError("interface unavailable")
        if failure != "silent":
            peer.ack(telegram)
        if failure == "ended":
            peer.receive(tpci.TDisconnect())

    peer.on_data = respond
    manager = XknxConnectionManager(peer.xknx, _ADDRESS)
    programmer = DeviceProgrammer(await manager.open())
    with pytest.raises(
        ManagementConnectionError,
        match=r"while writing object 1 property 60 \(1 byte\(s\), 1 element\(s\)\)",
    ) as caught:
        await programmer.write_property(1, 60, b"\1")
    assert type(caught.value) is kind
    await manager.close()
