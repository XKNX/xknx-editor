"""Tests for the Tool-Key secured connection manager wiring.

Drives :class:`SecureConnectionManager` with a fake ``xknx`` whose connection
emulates the device's S-A_Sync answer through the installed CEMI securer, so
the install/restore of the hook and the sync handshake are covered without a
real bus.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from xknx.exceptions import (
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.telegram import Telegram
from xknx.telegram.address import IndividualAddress
from xknx.telegram.apci import APCI
from xknx.telegram.tpci import TDisconnect

from xknxeditor.download import secure_session
from xknxeditor.download.data_secure import (
    DeviceSecurity,
    KeysNotAccepted,
    SecureProgrammingError,
    ToolKeyCemiSecure,
)
from xknxeditor.download.download import _connection_manager
from xknxeditor.download.errors import (
    ConnectionEndedUnanswered,
    ConnectionNotTaken,
    DeviceStoppedAnswering,
    ManagementAckTimeout,
)
from xknxeditor.download.secure_session import SecureConnectionManager

from .address_bus import AddressBus, Device, jump_to_the_next_timer
from .data_secure_support import DEVICE, TOOL, TOOL_KEY, _cemi, _device_sync_response


class _FakeCemiHandler:
    def __init__(self) -> None:
        self.data_secure: object = None


class _FakeConnection:
    """Emulates one connection-oriented request/response through the securer."""

    def __init__(self, cemi_handler: _FakeCemiHandler) -> None:
        self._cemi_handler = cemi_handler
        self.disconnected = False

    async def request(
        self, payload: APCI, expected: type[APCI] | None = None
    ) -> Telegram:
        hook = self._cemi_handler.data_secure
        assert hook is not None
        secured = hook.outgoing_cemi(  # type: ignore[attr-defined]
            _cemi(TOOL, DEVICE, sequence_number=0, payload=payload)
        )
        response = _device_sync_response(secured, sending=0x100, tool_expected=0x200)
        hook.received_cemi(response)  # type: ignore[attr-defined]
        return response.telegram()

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        raise AssertionError("not used in this test")


class _FakeManagement:
    def __init__(self, cemi_handler: _FakeCemiHandler) -> None:
        self._cemi_handler = cemi_handler
        self.connected: list[IndividualAddress] = []
        self.disconnected: list[IndividualAddress] = []

    async def connect(self, address: IndividualAddress) -> _FakeConnection:
        self.connected.append(address)
        return _FakeConnection(self._cemi_handler)

    async def disconnect(self, address: IndividualAddress) -> None:
        self.disconnected.append(address)


class _FakeXKNX:
    def __init__(self) -> None:
        self.cemi_handler = _FakeCemiHandler()
        self.current_address = TOOL
        self.management = _FakeManagement(self.cemi_handler)


async def test_open_installs_hook_syncs_and_close_restores() -> None:
    xknx = _FakeXKNX()
    sentinel = object()
    xknx.cemi_handler.data_secure = sentinel  # a pre-existing (e.g. group) securer

    manager = SecureConnectionManager(xknx, DEVICE, DeviceSecurity(DEVICE, TOOL_KEY))  # type: ignore[arg-type]

    await manager.open()
    # The securer is installed and the session synchronized during open.
    assert isinstance(xknx.cemi_handler.data_secure, ToolKeyCemiSecure)
    assert xknx.management.connected == [DEVICE]

    await manager.close()
    # The previous securer is restored and the connection is disconnected.
    assert xknx.cemi_handler.data_secure is sentinel
    assert xknx.management.disconnected == [DEVICE]


async def test_open_restores_hook_when_sync_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(secure_session, "_SYNC_RETRY_DELAY", 0.0)
    xknx = _FakeXKNX()
    sentinel = object()
    xknx.cemi_handler.data_secure = sentinel

    # A connection whose device never answers the sync request.
    class _SilentConnection(_FakeConnection):
        async def request(
            self, payload: APCI, expected: type[APCI] | None = None
        ) -> Telegram:
            raise ManagementConnectionTimeout("no S-A_Sync response")

    async def connect(address: IndividualAddress) -> _SilentConnection:
        xknx.management.connected.append(address)
        return _SilentConnection(xknx.cemi_handler)

    xknx.management.connect = connect  # type: ignore[assignment]

    manager = SecureConnectionManager(xknx, DEVICE, DeviceSecurity(DEVICE, TOOL_KEY))  # type: ignore[arg-type]

    with pytest.raises(SecureProgrammingError):
        await manager.open()
    # Even on failure the previous securer is restored, and every connection closed (each try
    # has its own): not every caller closes a session that did not open.
    assert xknx.cemi_handler.data_secure is sentinel
    connected = xknx.management.connected
    assert len(connected) == secure_session._SYNC_ATTEMPTS  # pyright: ignore[reportPrivateUsage]
    assert xknx.management.disconnected == connected
    # One that does closes nothing twice.
    await manager.close()
    assert xknx.management.disconnected == connected


@pytest.mark.parametrize("failure", [ManagementAckTimeout, asyncio.CancelledError])
async def test_a_failed_open_keeps_its_error_when_the_closing_fails_too(
    failure: type[BaseException],
) -> None:
    class Transport:
        closed = 0

        async def open(self) -> _FakeConnection:
            return _FailingConnection(xknx.cemi_handler)

        async def close(self) -> None:
            self.closed += 1
            raise RuntimeError("tunnel lost")

    class _FailingConnection(_FakeConnection):
        async def request(
            self, payload: APCI, expected: type[APCI] | None = None
        ) -> Telegram:
            raise failure("no S-A_Sync response")

    xknx = _FakeXKNX()
    transport = Transport()
    manager = SecureConnectionManager(
        xknx,  # type: ignore[arg-type]
        DEVICE,
        DeviceSecurity(DEVICE, TOOL_KEY),
        transport=transport,
    )
    with pytest.raises(failure):
        await manager.open()
    assert transport.closed == 1
    assert xknx.cemi_handler.data_secure is None


def test_connection_manager_rejects_mismatched_security_address() -> None:
    xknx = _FakeXKNX()
    security = DeviceSecurity(IndividualAddress("1.2.3"), TOOL_KEY)
    with pytest.raises(SecureProgrammingError, match="not the download target"):
        _connection_manager(xknx, DEVICE, security)  # type: ignore[arg-type]


async def test_sync_does_not_retry_on_a_closed_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)
    xknx = _FakeXKNX()
    sentinel = object()
    xknx.cemi_handler.data_secure = sentinel
    requests = 0

    class FailedConnection(_FakeConnection):
        async def request(
            self, payload: APCI, expected: type[APCI] | None = None
        ) -> Telegram:
            nonlocal requests
            requests += 1
            raise ManagementAckTimeout("no ACK after transport retries")

    async def connect(address: IndividualAddress) -> FailedConnection:
        return FailedConnection(xknx.cemi_handler)

    xknx.management.connect = connect  # type: ignore[assignment]
    manager = SecureConnectionManager(xknx, DEVICE, DeviceSecurity(DEVICE, TOOL_KEY))  # type: ignore[arg-type]
    with pytest.raises(ManagementAckTimeout, match="no ACK after transport retries"):
        await manager.open()
    assert requests == 1
    assert xknx.cemi_handler.data_secure is sentinel
    await manager.close()
    assert xknx.management.disconnected == [DEVICE]


class _Device:
    """A device with ``TOOL_KEY``. It says nothing to a request secured with another key, and
    ends the connection then: the next request on it is refused."""

    def __init__(self, xknx: _FakeXKNX, silence: type[Exception]) -> None:
        self.tried: list[bytes] = []
        self._xknx = xknx
        self._silence = silence
        xknx.management.connect = self.connect  # type: ignore[method-assign]

    async def connect(self, address: IndividualAddress) -> _FakeConnection:
        device = self
        self._xknx.management.connected.append(address)

        class Connection(_FakeConnection):
            ended = False

            async def request(
                self, payload: APCI, expected: type[APCI] | None = None
            ) -> Telegram:
                if self.ended:
                    raise ManagementConnectionRefused("disconnected by the peer")
                hook: Any = self._cemi_handler.data_secure
                key = hook._management.active_key
                device.tried.append(key)
                if key == TOOL_KEY:
                    return await super().request(payload, expected)
                self.ended = True
                raise device._silence("no S-A_Sync response")

        return Connection(self._xknx.cemi_handler)


_OTHER_KEY, _THIRD_KEY = bytes(16), bytes(range(1, 17))


@pytest.fixture
def _no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(secure_session, "_SYNC_RETRY_DELAY", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)


@pytest.mark.usefixtures("_no_waits")
@pytest.mark.parametrize(
    "silence", [ManagementConnectionTimeout, ConnectionEndedUnanswered]
)
async def test_the_next_key_is_tried_on_a_new_connection(
    silence: type[Exception],
) -> None:
    """After a reset at the device its FDSK is active again. Whether the wait for the answer
    or the device's connection timeout ends first makes no difference."""
    xknx = _FakeXKNX()
    device = _Device(xknx, silence)
    security = DeviceSecurity(DEVICE, _OTHER_KEY, [_THIRD_KEY, TOOL_KEY])
    manager = SecureConnectionManager(xknx, DEVICE, security)  # type: ignore[arg-type]
    await manager.open()
    assert device.tried == [_OTHER_KEY, _THIRD_KEY, TOOL_KEY]
    assert manager.active_key == TOOL_KEY
    assert xknx.management.disconnected == [DEVICE] * 2
    await manager.close()
    assert xknx.management.disconnected == xknx.management.connected


@pytest.mark.usefixtures("_no_waits")
@pytest.mark.parametrize(("keys", "tries"), [(1, 3), (2, 3), (3, 4), (4, 5)])
async def test_the_keys_are_tried_in_turn_and_not_forever(
    keys: int, tries: int
) -> None:
    xknx = _FakeXKNX()
    device = _Device(xknx, ManagementConnectionTimeout)
    first, *others = known = [bytes([n]) * 16 for n in range(keys)]
    security = DeviceSecurity(DEVICE, first, others)
    manager = SecureConnectionManager(xknx, DEVICE, security)  # type: ignore[arg-type]
    with pytest.raises(KeysNotAccepted, match="none of the known keys"):
        await manager.open()
    assert device.tried == (known * 3)[:tries]
    assert xknx.management.connected == [DEVICE] * tries
    assert xknx.management.disconnected == xknx.management.connected


@pytest.mark.usefixtures("_no_waits")
@pytest.mark.parametrize("alternatives", range(4))
async def test_one_lost_answer_does_not_give_up_the_right_key(
    monkeypatch: pytest.MonkeyPatch, alternatives: int
) -> None:
    """However many keys are known: the first one is the one the device had last."""
    xknx = _FakeXKNX()
    device = _Device(xknx, ManagementConnectionTimeout)
    request = _FakeConnection.request

    async def lossy(self: _FakeConnection, *args: Any) -> Telegram:
        if device.tried.count(TOOL_KEY) == 1:
            raise ManagementConnectionTimeout("the answer got lost")
        return await request(self, *args)

    monkeypatch.setattr(_FakeConnection, "request", lossy)
    others = [bytes([n]) * 16 for n in range(alternatives)]
    manager = SecureConnectionManager(
        xknx,  # type: ignore[arg-type]
        DEVICE,
        DeviceSecurity(DEVICE, TOOL_KEY, others),
    )
    await manager.open()
    assert device.tried == [TOOL_KEY, *others, TOOL_KEY]


@pytest.mark.usefixtures("_no_waits")
async def test_each_key_is_tried_often_where_nothing_repeats_a_lost_telegram() -> None:
    xknx = _FakeXKNX()
    device = _Device(xknx, ManagementConnectionTimeout)

    class Channel:
        async def open(self) -> _FakeConnection:
            connection: Any = await device.connect(DEVICE)
            type(connection).ended = property(lambda _self: False, lambda *_: None)
            return connection

        async def close(self) -> None:
            pass

    manager = SecureConnectionManager(
        xknx,  # type: ignore[arg-type]
        DEVICE,
        DeviceSecurity(DEVICE, _OTHER_KEY, [_THIRD_KEY]),
        transport=Channel(),
    )
    with pytest.raises(KeysNotAccepted, match="none of the known keys"):
        await manager.open()
    assert device.tried == [_OTHER_KEY, _THIRD_KEY] * 3


@pytest.mark.usefixtures("_no_waits")
async def test_a_busy_device_is_not_asked_with_every_key() -> None:
    """It ends the connection without an acknowledgement, whatever the key and however late: the
    caller tells that it is busy."""
    xknx = _FakeXKNX()
    device = _Device(xknx, ManagementConnectionRefused)
    security = DeviceSecurity(DEVICE, _OTHER_KEY, [TOOL_KEY])
    manager = SecureConnectionManager(xknx, DEVICE, security)  # type: ignore[arg-type]
    with pytest.raises(ManagementConnectionRefused):
        await manager.open()
    assert device.tried == [_OTHER_KEY]
    assert xknx.management.disconnected == xknx.management.connected == [DEVICE]


@pytest.mark.usefixtures("_no_waits")
async def test_a_device_that_is_gone_ends_the_tries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not as one that never was there: a full download would give its address away."""
    xknx = _FakeXKNX()
    _Device(xknx, ManagementConnectionTimeout)
    connect = xknx.management.connect

    async def once(address: IndividualAddress) -> _FakeConnection:
        if xknx.management.connected:
            raise ConnectionNotTaken("no device on the bus took the connection")
        return await connect(address)

    monkeypatch.setattr(xknx.management, "connect", once)
    security = DeviceSecurity(DEVICE, _OTHER_KEY, [TOOL_KEY])
    manager = SecureConnectionManager(xknx, DEVICE, security)  # type: ignore[arg-type]
    with pytest.raises(DeviceStoppedAnswering, match="stopped responding") as error:
        await manager.open()
    assert str(error.value.address) == "15.15.0"
    assert not isinstance(error.value, ManagementAckTimeout)
    assert xknx.management.disconnected == [DEVICE]
    assert xknx.cemi_handler.data_secure is None


@pytest.mark.usefixtures("_no_waits")
async def test_without_a_transport_connection_the_channel_stays_open() -> None:
    xknx = _FakeXKNX()
    device = _Device(xknx, ManagementConnectionTimeout)

    class Channel:
        opened = closed = 0

        async def open(self) -> _FakeConnection:
            self.opened += 1
            connection: Any = await device.connect(DEVICE)
            # Connectionless there is nothing the device could end.
            type(connection).ended = property(lambda _self: False, lambda *_: None)
            return connection

        async def close(self) -> None:
            self.closed += 1

    channel = Channel()
    security = DeviceSecurity(DEVICE, _OTHER_KEY, [TOOL_KEY])
    manager = SecureConnectionManager(xknx, DEVICE, security, transport=channel)  # type: ignore[arg-type]
    await manager.open()
    assert device.tried == [_OTHER_KEY, TOOL_KEY]
    assert (channel.opened, channel.closed) == (1, 0)
    await manager.close()
    assert channel.closed == 1


async def test_a_new_session_waits_for_the_sync_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A device ignores an S-A_Sync request within 1 s of its last S-A_Sync response, also from
    # a new connection (a download opens several short sessions in a row).
    import time

    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.3)
    xknx = _FakeXKNX()
    security = DeviceSecurity(DEVICE, TOOL_KEY)
    first = SecureConnectionManager(xknx, DEVICE, security)  # type: ignore[arg-type]
    await first.open()
    await first.close()
    started = time.monotonic()
    second = SecureConnectionManager(xknx, DEVICE, security)  # type: ignore[arg-type]
    await second.open()
    await second.close()
    assert time.monotonic() - started >= 0.25


@pytest.mark.usefixtures("_no_waits")
async def test_closing_a_session_the_device_ended_is_no_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """With the real xknx: the device ends the connection it does not know the key on, and the
    next one once the session is open."""
    jump_to_the_next_timer(monkeypatch)
    device = Device(DEVICE, bytes(6), key=TOOL_KEY)
    bus = AddressBus(device)

    def end_the_connection(delay: float = 0.0) -> None:
        bus._send_control(device, TDisconnect(), delay)

    # The first frame opens the connection, the second one asks with the wrong key.
    bus.after = lambda number: end_the_connection(0.1) if number == 2 else None
    security = DeviceSecurity(DEVICE, _OTHER_KEY, [TOOL_KEY])
    manager = SecureConnectionManager(bus.xknx, DEVICE, security)
    with caplog.at_level(logging.INFO, "xknx.management"):
        await manager.open()
        assert manager.active_key == TOOL_KEY
        end_the_connection()
        await asyncio.sleep(0.1)
        await manager.close()
    told = [(r.levelname, r.message) for r in caplog.records if "xknx.m" in r.name]
    assert told == [("INFO", f"{DEVICE} disconnected management session.")] * 2
    await bus.assert_closed()
