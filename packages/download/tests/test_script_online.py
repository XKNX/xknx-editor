"""Connectionless channel and the ``online`` object of button scripts."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Coroutine, Iterator
from concurrent.futures import Future
from typing import Any
from unittest.mock import AsyncMock

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    FunctionPropertyCommand,
    FunctionPropertyStateRead,
    FunctionPropertyStateResponse,
    PropertyValueRead,
)
from xknx.telegram.tpci import TConnect, TDataIndividual

from xknxeditor.download import script_online
from xknxeditor.download.connectionless import ConnectionlessManager
from xknxeditor.download.script_online import OnlineHost, OnlineSession
from xknxeditor.prod.script import AbortToken, ScriptContext
from xknxeditor.prod.script.errors import (
    COR_E_EXCEPTION,
    COR_E_INVALIDOPERATION,
    E_FAIL,
    E_NOINTERFACE,
    E_NOTIMPL,
    AbortRequested,
    HostError,
)

from .conftest import FakeDevice

DEVICE = IndividualAddress("1.1.5")


def _from_device(payload: APCI, source: IndividualAddress = DEVICE) -> Telegram:
    return Telegram(
        destination_address=IndividualAddress("0.0.1"),
        source_address=source,
        tpci=TDataIndividual(),
        payload=payload,
    )


def _answering_xknx() -> tuple[XKNX, list[Telegram]]:
    """An xknx whose bus answers a device descriptor read of ``DEVICE`` connectionless."""
    xknx = XKNX()
    sent: list[Telegram] = []

    async def send_telegram(telegram: Telegram) -> None:
        sent.append(telegram)
        if isinstance(telegram.payload, DeviceDescriptorRead):
            reply = _from_device(DeviceDescriptorResponse(descriptor=0, value=0x07B0))
            asyncio.get_running_loop().call_soon(xknx.management.process, reply)

    xknx.cemi_handler = AsyncMock(send_telegram=send_telegram)
    return xknx, sent


def test_connectionless_request_uses_individual_data() -> None:
    # A real xknx: its Management has __slots__, so the routing cannot sit on the instance.
    xknx, sent = _answering_xknx()

    async def run() -> int:
        manager = ConnectionlessManager(xknx, DEVICE)
        connection = await manager.open()
        telegram = await connection.request(
            DeviceDescriptorRead(descriptor=0), DeviceDescriptorResponse
        )
        await manager.close()
        assert isinstance(telegram.payload, DeviceDescriptorResponse)
        return telegram.payload.value

    assert asyncio.run(run()) == 0x07B0
    assert all(isinstance(t.tpci, TDataIndividual) for t in sent)
    assert not any(isinstance(t.tpci, TConnect) for t in sent)


def test_connectionless_routes_only_the_devices_frames_while_open(
    caplog: pytest.LogCaptureFixture,
) -> None:
    xknx = XKNX()
    other_device = IndividualAddress("1.1.6")

    async def run() -> list[Telegram]:
        manager = ConnectionlessManager(xknx, DEVICE)
        connection = await manager.open()
        xknx.management.process(_from_device(DeviceDescriptorRead(), other_device))
        xknx.management.process(_from_device(DeviceDescriptorRead()))
        await manager.close()
        await manager.close()  # closing twice is harmless
        xknx.management.process(_from_device(DeviceDescriptorRead()))
        queue = connection._connectionless.queue  # pyright: ignore[reportPrivateUsage]
        received: list[Telegram] = []
        while not queue.empty():
            received.append(queue.get_nowait())
        return received

    with caplog.at_level(logging.DEBUG, logger="xknx.management"):
        received = asyncio.run(run())
    assert [t.source_address for t in received] == [DEVICE]
    # the other device's frame and the one after closing went to xknx as before
    assert caplog.text.count("Unhandled management telegram") == 2


def test_connectionless_channels_of_two_devices() -> None:
    xknx = XKNX()
    second = IndividualAddress("1.1.6")

    async def run() -> tuple[int, int]:
        first_manager = ConnectionlessManager(xknx, DEVICE)
        second_manager = ConnectionlessManager(xknx, second)
        first = await first_manager.open()
        other = await second_manager.open()
        xknx.management.process(_from_device(DeviceDescriptorRead(), second))
        await first_manager.close()
        xknx.management.process(_from_device(DeviceDescriptorRead(), second))
        await second_manager.close()
        return (
            first._connectionless.queue.qsize(),  # pyright: ignore[reportPrivateUsage]
            other._connectionless.queue.qsize(),  # pyright: ignore[reportPrivateUsage]
        )

    assert asyncio.run(run()) == (0, 2)


def test_connectionless_request_without_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    from xknx.management import management

    # The response timeout of Settings > Connection, also for connectionless requests.
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.05)
    xknx = XKNX()
    xknx.cemi_handler = AsyncMock()

    async def run() -> None:
        manager = ConnectionlessManager(xknx, DEVICE)
        connection = await manager.open()
        try:
            with pytest.raises(ManagementConnectionTimeout, match="No response"):
                await connection.request(
                    DeviceDescriptorRead(descriptor=0), DeviceDescriptorResponse
                )
        finally:
            await manager.close()

    asyncio.run(run())


class _Manager:
    def __init__(self, device: FakeDevice) -> None:
        self.device = device
        self.opened = 0
        self.closed = 0

    async def open(self) -> FakeDevice:
        self.opened += 1
        return self.device

    async def close(self) -> None:
        self.closed += 1


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join()
    loop.close()


def _host(
    loop: asyncio.AbstractEventLoop,
    monkeypatch: pytest.MonkeyPatch,
    device: FakeDevice,
    abort: AbortToken | None = None,
    mask: int = 0x07B0,
) -> tuple[OnlineHost, _Manager]:
    manager = _Manager(device)
    monkeypatch.setattr(script_online, "management_session", lambda *a, **k: manager)
    session = OnlineSession(None, DEVICE, mask_version=mask)  # type: ignore[arg-type]

    def run(coro: Coroutine[Any, Any, Any]) -> Future[Any]:
        return asyncio.run_coroutine_threadsafe(coro, loop)

    return OnlineHost(session, run, abort or AbortToken()), manager


def test_calls_need_connect(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    host, _ = _host(loop, monkeypatch, FakeDevice(descriptor=0x07B0))
    with pytest.raises(HostError):
        host.invoke_function_property(160, 3, [1])
    assert host.get_max_apdu_length() == 15


def test_function_property_keeps_status_byte(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = FakeDevice(descriptor=0x07B0)
    device.function_property_return_code = 2
    host, manager = _host(loop, monkeypatch, device)
    host.connect()
    assert host.invoke_function_property(160, 3, [7, 8]) == [2, 7, 8]
    assert host.read_device_descriptor0() == 0x07B0
    host.disconnect()
    assert (manager.opened, manager.closed) == (1, 1)


class _ScanDevice(FakeDevice):
    def _function_property_response(
        self, payload: FunctionPropertyCommand | FunctionPropertyStateRead
    ) -> FunctionPropertyStateResponse:
        result = b"" if isinstance(payload, FunctionPropertyCommand) else b"\x01"
        return FunctionPropertyStateResponse.from_knx(b"\x02\xc9\xa0\x01" + result)


def test_scan_script_can_poll_after_empty_command_response(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    host, manager = _host(loop, monkeypatch, _ScanDevice(descriptor=0x07B0))
    host.connect()
    try:
        assert host.invoke_function_property(160, 1, [3, 1, 0, 0, 0]) == []
        assert host.read_function_property(160, 1, [3]) == [1]
    finally:
        host.disconnect()
    assert (manager.opened, manager.closed) == (1, 1)


def test_connect_identifies_the_device(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    host, manager = _host(loop, monkeypatch, FakeDevice(descriptor=0x0705))
    with pytest.raises(HostError, match="mask version"):
        host.connect()
    assert manager.closed == 1


def test_coap_is_not_implemented(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    host, _ = _host(loop, monkeypatch, FakeDevice(descriptor=0x07B0))
    with pytest.raises(HostError) as err:
        host.coap("x")
    assert err.value.number == -2147467263


class _SlowDevice(FakeDevice):
    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, PropertyValueRead) and self.slow:
            await asyncio.sleep(60)
        return await super().request(payload, expected)


def test_abort_interrupts_a_waiting_call(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = _SlowDevice(descriptor=0x07B0)
    device.slow = False
    abort = AbortToken()
    host, _ = _host(loop, monkeypatch, device, abort)
    host.connect()
    device.slow = True
    threading.Timer(0.2, abort.request).start()
    with pytest.raises(AbortRequested):
        host.read_property(0, 56, 0, 1, 1)


class _TimingOutDevice(FakeDevice):
    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, PropertyValueRead) and self.timing_out:
            raise TimeoutError("no answer")
        return await super().request(payload, expected)


def test_a_call_ending_with_its_own_timeout_raises_it(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = _TimingOutDevice(descriptor=0x07B0)
    device.timing_out = False
    abort = AbortToken()
    host, _ = _host(loop, monkeypatch, device, abort)
    host.connect()
    device.timing_out = True
    # Without the fix the wait spins until this abort.
    timer = threading.Timer(5, abort.request)
    timer.start()
    try:
        with pytest.raises(TimeoutError, match="no answer"):
            host.read_property(0, 56, 0, 1, 1)
    finally:
        timer.cancel()


def test_connect_negotiates_apdu_without_authorize(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = FakeDevice(descriptor=0x07B0)
    device.properties[(0, 56)] = (254).to_bytes(2, "big")
    host, _ = _host(loop, monkeypatch, device)
    host.connect()
    assert host.get_max_apdu_length() == 239
    assert device.authorize_keys == []


def test_interface_limit_applies(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = FakeDevice(descriptor=0x07B0)
    device.properties[(0, 56)] = (254).to_bytes(2, "big")
    manager = _Manager(device)
    monkeypatch.setattr(script_online, "management_session", lambda *a, **k: manager)
    session = OnlineSession(
        None,  # type: ignore[arg-type]
        DEVICE,
        mask_version=0x07B0,
        interface_max_apdu_length=200,
    )
    host = OnlineHost(
        session, lambda c: asyncio.run_coroutine_threadsafe(c, loop), AbortToken()
    )
    assert host.get_max_apdu_length() == 200
    host.connect()
    assert host.get_max_apdu_length() == 200


def test_connect_is_idempotent_and_caches_the_descriptor(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = FakeDevice(descriptor=0x07B0)
    host, manager = _host(loop, monkeypatch, device)
    with pytest.raises(HostError) as err:
        host.read_device_descriptor0()
    assert err.value.number == -2147467261
    with pytest.raises(HostError) as err:
        host.read_property(0, 56, 0, 1, 1)
    assert (err.value.message, err.value.number) == ("Not connected", -2146233079)
    host.connect()
    sent = len(device.sent)
    host.connect()
    assert manager.opened == 1
    assert host.read_device_descriptor0() == 0x07B0
    assert len(device.sent) == sent
    host.disconnect()
    with pytest.raises(HostError):
        host.read_device_descriptor0()


def test_locate_uses_declared_objects_then_scans(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    device = FakeDevice(object_types={0: 0, 1: 1, 6: 4}, descriptor=0x07B0)
    manager = _Manager(device)
    monkeypatch.setattr(script_online, "management_session", lambda *a, **k: manager)
    session = OnlineSession(
        None,  # type: ignore[arg-type]
        DEVICE,
        object_types={0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 6},
        locale="de-DE",
    )
    host = OnlineHost(
        session, lambda c: asyncio.run_coroutine_threadsafe(c, loop), AbortToken()
    )
    host.connect()
    sent = len(device.sent)
    assert host.locate_interface_object(4, 1) == 4
    assert len(device.sent) == sent
    assert host.locate_interface_object(4, 2) == 6
    with pytest.raises(HostError) as err:
        host.locate_interface_object(0, 0)
    assert (
        err.value.message
        == "Die ausgewählte Geräte-Ressource ist zurzeit nicht verfügbar."
    )
    with pytest.raises(HostError) as err:
        host.read_property(99, 1, 0, 1, 1)
    assert err.value.message.endswith(
        "Lesen von Property(99/1, 1, 1) fehlgeschlagen: Empty response"
    )
    with pytest.raises(HostError) as err:
        host.read_function_property(255, 255, 0)
    assert err.value.number == -2147467262
    assert "System.Int32" in err.value.message


class _EncodingDevice(FakeDevice):
    """Encodes each request first, as the bus would: what does not fit is refused there."""

    def __init__(self) -> None:
        super().__init__(object_types={0: 0, 1: 6, 2: 6}, descriptor=0x07B0)
        self.properties[(1, 60)] = b"\x01\x02"
        self.memory.update({0x100: 5, 0x101: 6})

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        payload.to_knx()
        await super().send_data(payload, wait_for_ack)

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        payload.to_knx()
        return await super().request(payload, expected)


def _script(host: OnlineHost, call: str) -> str:
    """What ``call`` gives a script: its result, or the number and text of its error."""
    context = ScriptContext(
        script="function f(online) { try { var r = "
        + call
        + '; return "ok " + r; } catch (e) { return e.number + " " + e.message; } }',
        host=host.functions(),
    )
    return context.invoke("f", [{"$host": "online"}]).value


@pytest.mark.parametrize(
    ("call", "result"),
    [
        ("online.connect()", "ok undefined"),
        ("online.readDeviceDescriptor0()", f"ok {0x07B0}"),
        ("online.getMaxApduLength()", "ok 15"),
        ("online.locateInterfaceObject(6, 2)", "ok 2"),
        ("online.readProperty(1, 60, 0, 1, 1)", "ok 1,2"),
        ('online.readProperty("1", "60", 0, "1", "1")', "ok 1,2"),
        ("online.writeProperty(1, 60, 0, 1, 1, [7, 8], true)", "ok 7,8"),
        ("online.writeProperty(1, 60, 0, 1, 1, [7, 264], false)", "ok 7,8"),
        ("online.readMemory(256, 2)", "ok 5,6"),
        ("online.readMemory(256, 0)", "ok "),
        ("online.writeMemory(256, [9], true)", "ok undefined"),
        ("online.writeMemory(256, [9], false)", "ok undefined"),
        ("online.readUserMemory(256, 2)", "ok 5,6"),
        ("online.writeUserMemory(256, [9], true)", "ok undefined"),
        ("online.writeUserMemory(256, [9], false)", "ok undefined"),
        ("online.readFunctionProperty(160, 1, [3])", "ok 0"),
        ("online.invokeFunctionProperty(160, 1, [3])", "ok 0,3"),
        ("online.invokeFunctionProperty(160, 1, null)", "ok 0"),
        ("online.restart()", "ok undefined"),
        ("online.disconnect()", "ok undefined"),
    ],
)
def test_each_function_of_a_script(
    loop: asyncio.AbstractEventLoop,
    monkeypatch: pytest.MonkeyPatch,
    call: str,
    result: str,
) -> None:
    device = _EncodingDevice()
    host, manager = _host(loop, monkeypatch, device)
    if call != "online.connect()":
        host.connect()
    assert _script(host, call) == result
    assert manager.opened == 1
    if "Memory(256, [9]" in call:
        assert device.memory[0x100] == 9
    if "writeProperty" in call:
        assert device.properties[(1, 60)] == b"\x07\x08"
    if "restart" in call:
        assert device.restarted
    # A restart ends the connection, as the device drops it.
    assert manager.closed == (call in ("online.restart()", "online.disconnect()"))


_CAST = "Unable to cast object of type '{}' to type 'System.Byte[]'."
_NO_COAP = "CoAP Operations can only be performed for IoT Devices."


@pytest.mark.parametrize(
    ("call", "error"),
    [
        ('writeProperty(1, 60, 0, 1, 1, "ab", true)', _CAST.format("System.String")),
        ("writeMemory(256, 5, true)", _CAST.format("System.Int32")),
        ("writeUserMemory(256, true, true)", _CAST.format("System.Boolean")),
        ("readFunctionProperty(160, 1, 1.5)", _CAST.format("System.Double")),
        ("invokeFunctionProperty(160, 1, {})", _CAST.format("System.Object")),
        ('coapReadCollection("a")', _NO_COAP),
        ('coapGet("a")', _NO_COAP),
        ('coapPut("a", 1)', _NO_COAP),
        ('coapPost("a", 1)', _NO_COAP),
        # Only that it is an error a script can catch: no text of the reference tool is known.
        ('readProperty("x", 60, 0, 1, 1)', None),
        ("readProperty(null, 60, 0, 1, 1)", None),
        ("readProperty(1, NaN, 0, 1, 1)", None),
        ("readProperty(1, 300, 0, 1, 1)", None),
        ("writeProperty(1, 60, 0, 1, 0, [1], true)", None),
        ('writeProperty(1, 60, 0, 1, 1, ["x"], true)', None),
        ('locateInterfaceObject("x", 1)', None),
        ("readMemory(-1, 4)", None),
        ("readMemory(256, -4)", None),
        ("readMemory(16777216, 4)", None),
        ("writeMemory(-5, [1], false)", None),
        ("writeMemory(16777216, [1], false)", None),
        ('readUserMemory("x", 1)', None),
        ("writeUserMemory(16777216, [1], true)", None),
        ("readFunctionProperty(160, 300, [1])", None),
        ("invokeFunctionProperty(160, 300, [1])", None),
        # The number of arguments.
        ("readMemory(256)", "Invalid procedure call or argument"),
        (
            "readMemory(256, 1, 2)",
            "Wrong number of arguments or invalid property assignment",
        ),
    ],
)
def test_wrong_arguments_send_nothing(
    loop: asyncio.AbstractEventLoop,
    monkeypatch: pytest.MonkeyPatch,
    call: str,
    error: str | None,
) -> None:
    # The texts of .NET come in the language of the system.
    monkeypatch.setattr(
        "xknxeditor.prod.script.compat.runtime.system_locale", lambda: "en-US"
    )
    device = _EncodingDevice()
    memory, properties = dict(device.memory), dict(device.properties)
    host, _ = _host(loop, monkeypatch, device)
    host.connect()
    sent = len(device.sent)
    result = _script(host, f"online.{call}")
    number, _, message = result.partition(" ")
    if error is None:
        assert (int(number), bool(message)) == (E_FAIL, True)
    else:
        assert message == error
    if error is not None and error.startswith("Unable"):
        assert int(number) == E_NOINTERFACE
    if error == _NO_COAP:
        assert int(number) == E_NOTIMPL
    assert len(device.sent) == sent
    assert (device.memory, device.properties) == (memory, properties)


@pytest.mark.parametrize(
    "call",
    [
        "locateInterfaceObject(6, 1)",
        "readFunctionProperty(160, 1, [])",
        "invokeFunctionProperty(160, 1, [])",
        "readProperty(1, 60, 0, 1, 1)",
        "writeProperty(1, 60, 0, 1, 1, [1], true)",
        "readMemory(256, 1)",
        "writeMemory(256, [1], true)",
        "readUserMemory(256, 1)",
        "writeUserMemory(256, [1], true)",
        "restart()",
    ],
)
def test_after_disconnect_no_function_reaches_the_device(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch, call: str
) -> None:
    device = _EncodingDevice()
    host, _ = _host(loop, monkeypatch, device)
    host.connect()
    host.disconnect()
    sent = len(device.sent)
    assert _script(host, f"online.{call}") == f"{COR_E_INVALIDOPERATION} Not connected"
    assert len(device.sent) == sent


def test_a_missing_object_is_an_error(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    host, _ = _host(loop, monkeypatch, _EncodingDevice())
    host.connect()
    number, _, _text = _script(host, "online.locateInterfaceObject(6, 3)").partition(
        " "
    )
    assert int(number) == COR_E_EXCEPTION


def test_a_call_canceled_elsewhere_has_a_text(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Canceling(_EncodingDevice):
        async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
            if isinstance(payload, PropertyValueRead) and payload.property_id == 60:
                raise asyncio.CancelledError
            return await super().request(payload, expected)

    host, _ = _host(loop, monkeypatch, Canceling())
    host.connect()
    result = _script(host, "online.readProperty(1, 60, 0, 1, 1)")
    assert result == f"{E_FAIL} The operation was canceled."


def test_disconnect_waits_until_a_stopped_connect_has_closed(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next operation starts after disconnect(), so the connection has to be closed then."""
    closing = threading.Event()

    async def run() -> tuple[bool, bool]:
        opened, close = asyncio.Event(), asyncio.Event()
        closed = False

        class Slow(_EncodingDevice):
            async def request(
                self, payload: APCI, expected: type[APCI] | None
            ) -> Telegram:
                opened.set()
                await asyncio.Event().wait()
                raise AssertionError

        class Manager(_Manager):
            async def close(self) -> None:
                nonlocal closed
                closing.set()
                await close.wait()
                closed = True

        manager = Manager(Slow())
        monkeypatch.setattr(
            script_online, "management_session", lambda *a, **k: manager
        )
        session = OnlineSession(None, DEVICE)  # type: ignore[arg-type]
        connecting = asyncio.create_task(session.connect())
        await opened.wait()
        connecting.cancel()
        while not closing.is_set():
            await asyncio.sleep(0)
        ending = asyncio.create_task(session.disconnect())
        for _ in range(5):
            await asyncio.sleep(0)
        early = ending.done()
        close.set()
        await ending
        return early, closed

    result = asyncio.run_coroutine_threadsafe(run(), loop).result(30)
    assert result == (False, True)
