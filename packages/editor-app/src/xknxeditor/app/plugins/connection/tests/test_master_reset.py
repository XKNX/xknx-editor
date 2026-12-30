"""A Master Reset reports what the device made of it: confirmed, refused with its reason, or sent
without a confirmation; in the clear and secured with the Tool Key alike."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx import XKNX
from xknx.exceptions import CommunicationError, ConfirmationError
from xknx.management import management
from xknx.telegram import IndividualAddress

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.connection.service import (
    SHOWN_IN_OPERATIONS,
    ConnectionService,
)
from xknxeditor.app.plugins.connection.tests.simulated_device import (
    Answer,
    SerialFault,
    SimulatedDevice,
)
from xknxeditor.download import management_transport, secure_session
from xknxeditor.download import master_reset as master_reset_module
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import (
    ConnectionNotTaken,
    FrameNotSent,
    MasterResetRefused,
    SerialNumberDiffers,
)
from xknxeditor.download.master_reset import MasterResetResult

_ADDRESS = "1.1.9"
_DEVICE = Device(node_id=1, name="Actuator", app=None, individual_address=_ADDRESS)
_TOOL_KEY = bytes(range(16))
_FACTORY_RESET = 2


@pytest.fixture(autouse=True)
def _no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)
    # Each test starts and ends without a device that restarts.
    monkeypatch.setattr(management_transport, "_RESTARTED_AT", {})


@pytest.fixture(params=[False, True], ids=["plain", "secured"])
def secured(request: pytest.FixtureRequest) -> bool:
    return request.param


class _Setup:
    """A service connected to a bus with one simulated device."""

    def __init__(self, secured: bool, **device: Any) -> None:
        self.xknx = XKNX()
        self.xknx.current_address = IndividualAddress("1.1.250")
        self.device = SimulatedDevice(
            self.xknx, _ADDRESS, tool_key=_TOOL_KEY if secured else None, **device
        )
        # The serial number the project has for the device.
        self.stored: bytes | None = None
        self.log = MagicMock()
        self.service = ConnectionService()
        self.service.set_logger(self.log)
        self.service.set_connection(self.xknx, asyncio.get_running_loop())
        security = (
            DeviceSecurity(IndividualAddress(_ADDRESS), _TOOL_KEY) if secured else None
        )
        self.service._security_for = lambda device: security  # type: ignore[method-assign]

    def start(self) -> Any:
        future = self.service.master_reset_device(
            _DEVICE, _FACTORY_RESET, project_serial_number=self.stored
        )
        assert future is not None
        return future

    async def reset(self) -> MasterResetResult:
        try:
            return await asyncio.wrap_future(self.start())
        finally:
            # the reset has ended, and nothing holds the bus or the connection any more
            assert self.service.busy_operation is None
            assert self.xknx.management._connections == {}  # pyright: ignore[reportPrivateUsage]
            assert self.xknx.cemi_handler.data_secure is None


async def test_a_confirmed_reset(secured: bool) -> None:
    setup = _Setup(secured, process_time=7)
    assert await setup.reset() == MasterResetResult(confirmed=True, process_time=7)
    assert setup.device.resets == [_FACTORY_RESET]
    setup.log.info.assert_called_with(
        "Master reset confirmed by the device", address=_ADDRESS, process_time=7
    )


_SERIAL = bytes.fromhex("00FA12345678")
_STORED = bytes.fromhex("00FA0A0B0C0D")


def _application_payloads(setup: _Setup) -> int:
    """How many frames with a payload the device was sent."""
    return sum(frame.payload is not None for frame in setup.device.frames)


async def test_another_device_is_not_reset(secured: bool) -> None:
    setup = _Setup(secured, serial=_SERIAL)
    setup.stored = _STORED
    with pytest.raises(SerialNumberDiffers) as error:
        await setup.reset()
    assert (error.value.found, error.value.stored) == (_SERIAL, _STORED)
    assert setup.device.resets == []
    # It did not restart: the next connection need not wait.
    assert not management_transport._RESTARTED_AT  # pyright: ignore[reportPrivateUsage]


async def test_the_project_s_device_is_reset_after_one_more_read(secured: bool) -> None:
    before, setup = _Setup(secured), _Setup(secured, serial=_SERIAL)
    await before.reset()
    management_transport._RESTARTED_AT.clear()  # pyright: ignore[reportPrivateUsage]
    setup.stored = _SERIAL
    assert await setup.reset() == MasterResetResult(confirmed=True, process_time=0)
    assert setup.device.resets == [_FACTORY_RESET]
    assert before.device.serial_reads == 0 and setup.device.serial_reads == 1
    assert setup.device.connections == before.device.connections
    assert _application_payloads(setup) == _application_payloads(before) + 1


@pytest.mark.parametrize("fault", ["lost", "disconnect"])
@pytest.mark.parametrize("stored", [_SERIAL, _STORED], ids=["right", "other"])
async def test_a_serial_number_that_got_lost_once_is_read_again(
    secured: bool, monkeypatch: pytest.MonkeyPatch, fault: SerialFault, stored: bytes
) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.1)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.5)
    setup = _Setup(secured, serial=_SERIAL, serial_fault=fault)
    setup.stored = stored
    if stored == _SERIAL:
        assert (await setup.reset()).confirmed
        assert setup.device.resets == [_FACTORY_RESET]
    else:
        with pytest.raises(SerialNumberDiffers):
            await setup.reset()
        assert setup.device.resets == []
    assert setup.device.serial_reads == 2


async def test_a_device_that_does_not_tell_its_serial_number_is_reset(
    secured: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.1)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.5)
    setup = _Setup(secured)
    setup.stored = _STORED
    assert await setup.reset() == MasterResetResult(confirmed=True, process_time=0)
    assert setup.device.serial_reads > 0
    assert setup.device.resets == [_FACTORY_RESET]


async def test_a_bcu_1_is_reset_without_asking_for_its_serial_number(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from xknxeditor.download import merge

    asked: list[str] = []

    def none(_master: object, mask: str) -> bool:
        asked.append(mask)
        return False

    monkeypatch.setattr(merge, "mask_has_property_services", none)
    setup = _Setup(False, serial=_SERIAL)
    app: Any = SimpleNamespace(
        program=SimpleNamespace(mask_version="MV-0012", dynamic=None)
    )
    device = Device(node_id=1, name="Old", app=app, individual_address=_ADDRESS)
    future = setup.service.master_reset_device(
        device, _FACTORY_RESET, project_serial_number=_STORED
    )
    assert future is not None
    assert (await asyncio.wrap_future(future)).confirmed
    assert asked == ["MV-0012"]
    assert setup.device.serial_reads == 0


@pytest.mark.parametrize(
    ("error_code", "reason"),
    [
        (1, "access denied"),
        (2, "unsupported erase code"),
        (3, "invalid channel number"),
        (0x7F, "error code 0x7f"),
    ],
)
async def test_a_refused_reset_fails_with_the_reason(
    secured: bool, error_code: int, reason: str
) -> None:
    setup = _Setup(secured, error_code=error_code)
    with pytest.raises(MasterResetRefused, match=reason) as refused:
        await setup.reset()
    assert refused.value.error_code == error_code
    assert setup.log.error.call_args.args == ("Master reset failed",)
    assert reason in setup.log.error.call_args.kwargs["error"]
    # The device did not restart: the next connection need not wait.
    assert not management_transport._RESTARTED_AT  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize("answer", ["ack", "disconnect", "nothing"])
async def test_a_reset_without_an_answer_is_not_confirmed(
    secured: bool, answer: Answer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.1)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.5)
    # Some devices restart without answering (Hager, mask 07B0): no failure, no confirmation.
    setup = _Setup(secured, answer=answer)
    assert await setup.reset() == MasterResetResult(confirmed=False)
    assert set(setup.device.resets) == {_FACTORY_RESET}
    setup.log.warning.assert_called_with(
        "Master reset sent, but not confirmed by the device",
        address=_ADDRESS,
        shown=SHOWN_IN_OPERATIONS,
    )
    setup.log.error.assert_not_called()


async def test_a_missing_device_fails_without_a_reset(secured: bool) -> None:
    setup = _Setup(secured, present=False)
    with pytest.raises(ConnectionNotTaken, match="no device on the bus"):
        await setup.reset()
    assert setup.device.resets == []


async def test_a_reset_the_interface_could_not_send_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = _Setup(False)
    send = setup.device.send_cemi

    async def fail_after_connect(cemi: Any) -> None:
        if setup.device.connections:
            raise CommunicationError("tunnel lost")
        await send(cemi)

    monkeypatch.setattr(setup.device, "send_cemi", fail_after_connect)
    with pytest.raises(FrameNotSent, match="tunnel lost"):
        await setup.reset()
    assert setup.device.resets == []


@pytest.mark.parametrize("failure", [CommunicationError, ConfirmationError])
async def test_a_reset_that_went_out_once_is_not_confirmed_when_its_repetition_fails(
    monkeypatch: pytest.MonkeyPatch, failure: type[Exception]
) -> None:
    # The interface the connection runs through restarts, and takes the tunnel with it.
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.05)
    setup = _Setup(False, answer="nothing")
    send = setup.xknx.cemi_handler.send_telegram

    async def fail_after_the_reset(self: Any, telegram: Any) -> None:
        if setup.device.resets:
            raise failure("tunnel lost")
        await send(telegram)

    monkeypatch.setattr(
        type(setup.xknx.cemi_handler), "send_telegram", fail_after_the_reset
    )
    assert await setup.reset() == MasterResetResult(confirmed=False)
    assert setup.device.resets == [_FACTORY_RESET]


async def test_canceling_a_sent_reset_ends_the_wait(
    secured: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 60)
    setup = _Setup(secured, answer="ack")
    future = setup.start()
    async with asyncio.timeout(50):
        while not setup.device.resets:
            await asyncio.sleep(0.005)
        setup.service.cancel_operation(future)
        # It can't be called back: the device may have been reset.
        assert await asyncio.wrap_future(future) == MasterResetResult(confirmed=False)
    assert setup.service.busy_operation is None
    assert setup.xknx.management._connections == {}  # pyright: ignore[reportPrivateUsage]


async def test_canceling_while_the_connection_closes_keeps_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = _Setup(False, process_time=3)
    closing = asyncio.Event()

    async def never(self: Any, address: IndividualAddress) -> None:
        # a lost tunnel: the T_Disconnect waits until it is back
        closing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(type(setup.xknx.management), "disconnect", never)
    future = setup.start()
    async with asyncio.timeout(50):
        await closing.wait()
        setup.service.cancel_operation(future)
        assert await asyncio.wrap_future(future) == MasterResetResult(
            confirmed=True, process_time=3
        )


async def test_a_reset_canceled_before_it_is_sent_is_canceled() -> None:
    setup = _Setup(False)
    address = IndividualAddress(_ADDRESS)
    management_transport.hold_connections(address, 3600)
    future = setup.start()
    await asyncio.sleep(0.05)
    setup.service.cancel_operation(future)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wrap_future(future)
    assert setup.device.resets == []
    assert setup.service.busy_operation is None


@pytest.mark.parametrize(
    ("device", "seconds"),
    [
        ({"process_time": 12}, 12),
        # none reported, none confirmed: what a device may take without reporting it
        ({"process_time": 0}, 5),
        ({"answer": "disconnect"}, 5),
        # a nonsensical one does not block the device for hours
        ({"process_time": 0xFFFF}, 60),
    ],
)
async def test_the_device_is_left_alone_while_it_restarts(
    monkeypatch: pytest.MonkeyPatch, device: dict[str, Any], seconds: float
) -> None:
    held: list[tuple[str, float]] = []
    monkeypatch.setattr(
        master_reset_module,
        "hold_connections",
        lambda address, seconds: held.append((str(address), seconds)),
    )
    await _Setup(False, **device).reset()
    assert held == [(_ADDRESS, seconds)]


async def test_only_the_connection_to_the_restarting_device_waits() -> None:
    connections = _Setup(False).xknx.management
    address, other = IndividualAddress(_ADDRESS), IndividualAddress("1.1.10")
    management_transport.hold_connections(address, 3600)
    waiting = asyncio.create_task(connections.connect(address))
    await connections.connect(other)
    await connections.disconnect(other)
    assert not waiting.done()
    waiting.cancel()
    # The next operation may run over another connection, opened just for it.
    reopened = _Setup(False).xknx.management
    waiting = asyncio.create_task(reopened.connect(address))
    await asyncio.sleep(0.05)
    assert not waiting.done()
    waiting.cancel()
    # The device is back: the next one connects.
    management_transport.hold_connections(address, 0.05)
    async with asyncio.timeout(50):
        await reopened.connect(address)
    await reopened.disconnect(address)
