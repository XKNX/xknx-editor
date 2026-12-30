"""KNX USB interfaces that are unplugged at any moment, answer badly or can't be opened: what ends,
ends with a message and with everything closed, and the same interface is connected again."""

from __future__ import annotations

import asyncio
import gc
import sys
import threading
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.core.connection_state import XknxConnectionState
from xknx.exceptions import CommunicationError, ManagementConnectionError
from xknx.telegram import IndividualAddress, Telegram, tpci

from editor_gui.plugins.connection.plugin import ConnectionState
from xknxeditor.app import programming
from xknxeditor.app.plugins.connection import usb as usb_module
from xknxeditor.app.plugins.connection.tests.conftest import (
    SPACELOGIC_ENUMERATION,
    FakeHIDModule,
    FakeInterface,
    make_emi_interface,
)
from xknxeditor.app.plugins.connection.usb import (
    ObservableUSBInterfaceThreaded,
    UsbBusmonitorConnection,
    UsbTarget,
)
from xknxeditor.app.plugins.connection.xknx_usb import (
    USBTunnel,
    control_pipe,
    find_usb_interfaces,
    hid_device,
)
from xknxeditor.app.plugins.connection.xknx_usb import tunnel as usb_tunnel
from xknxeditor.app.plugins.connection.xknx_usb.const import (
    EMIID,
    DeviceFeature,
    DeviceFeatureService,
    ProtocolID,
)
from xknxeditor.app.plugins.connection.xknx_usb.frame import (
    USBTransferFrame,
    device_feature_frame,
)
from xknxeditor.app.plugins.connection.xknx_usb.hid_device import HIDDevice
from xknxeditor.app.tests.waiting import until

from .downloading_editor import _BLOCKS, _DEVICE, _write_blocks
from .interrupted_support import _real_service_plugin

CONNECTED = XknxConnectionState.CONNECTED
DISCONNECTED = XknxConnectionState.DISCONNECTED
GROUP_WRITE = bytes.fromhex("2900bce0102f0012030080346a")
# EMI1: PC_Get_Value.req of the "system status"
READ_SYSTEM_STATUS = bytes.fromhex("4c010060")


@pytest.fixture(autouse=True)
def short_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hid_device, "_READ_TIMEOUT_MS", 10)
    monkeypatch.setattr(usb_tunnel, "SUPPORTED_EMI_TYPE_PAUSE", 0)
    monkeypatch.setattr(usb_module, "_RECONNECT_SECONDS", 0.05)


@pytest.fixture
def interface(fake_hid: FakeHIDModule) -> FakeInterface:
    """The simulated interface; a second connection to it is refused, as on macOS."""
    fake_hid.interface.exclusive = True
    return fake_hid.interface


@pytest.fixture
async def xknx() -> AsyncIterator[XKNX]:
    """An XKNX whose event loop had no unhandled error at the end."""
    errors: list[dict[str, Any]] = []
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _loop, context: errors.append(context))
    yield XKNX()
    await asyncio.sleep(0)
    loop.set_exception_handler(None)
    assert errors == []


def _tunnel(xknx: XKNX, **options: Any) -> USBTunnel:
    options = {"auto_reconnect_wait": 0, "cemi_received_callback": Mock(), **options}
    return USBTunnel(xknx, **options)


def _on_request(
    interface: FakeInterface, handler: Callable[[int, USBTransferFrame], bool]
) -> None:
    """Let ``handler`` see each request with its number first; whether it handled it."""
    handle = interface._handle
    count = -1

    def handle_request(frame: USBTransferFrame) -> None:
        nonlocal count
        count += 1
        if not handler(count, frame):
            handle(frame)

    interface._handle = handle_request  # type: ignore[method-assign]


def _state(xknx: XKNX) -> XknxConnectionState:
    return xknx.connection_manager.state


# How an interface is set up: with each kind of messages, in each mode.
KINDS: dict[str, dict[str, Any]] = {
    "cemi": {},
    "rf": {},
    "emi1": {},
    "emi2": {},
    "busmonitor": {"busmonitor": True},
    "transport-layer": {"transport_layer": True},
}


def _make(interface: FakeInterface, kind: str) -> None:
    if kind == "rf":
        interface.features[DeviceFeature.DEVICE_DESCRIPTOR_TYPE_0] = b"\x23\x11"
        interface.properties.update(
            {
                (8, 55): b"\x10",
                (8, 56): b"\x02",
                (19, 56): bytes.fromhex("000123456789"),
                (19, 79): b"\x01",
            }
        )
    elif kind == "emi1":
        make_emi_interface(interface, EMIID.EMI1, 0x0012)
    elif kind == "emi2":
        make_emi_interface(interface, EMIID.EMI2, 0x0021)


async def _requests_of_a_connect(interface: FakeInterface, kind: str) -> int:
    """How many requests it takes to set the interface up."""
    tunnel = _tunnel(XKNX(), **KINDS[kind])
    await tunnel.connect()
    count = len(interface.written)
    await tunnel.disconnect()
    return count


@pytest.mark.parametrize("kind", KINDS)
async def test_unplugged_at_every_step_of_connecting(
    interface: FakeInterface, xknx: XKNX, kind: str
) -> None:
    _make(interface, kind)
    steps = await _requests_of_a_connect(interface, kind)
    assert steps >= 7
    unplug_at = -1

    def unplug(number: int, _frame: USBTransferFrame) -> bool:
        if number != unplug_at:
            return False
        interface.unplugged.set()
        return True

    handle = interface._handle
    for unplug_at in range(steps):
        interface._handle = handle  # type: ignore[method-assign]
        _on_request(interface, unplug)
        tunnel = _tunnel(xknx, **KINDS[kind])
        with pytest.raises(CommunicationError, match="could not be established"):
            await tunnel.connect()
        assert _state(xknx) is DISCONNECTED, unplug_at
        assert interface.handles == 0
        with pytest.raises(CommunicationError, match="not connected"):
            await tunnel.send_cemi(CEMIFrame.from_knx(GROUP_WRITE))
        # plugged in again, the same connection opens
        interface.unplugged.clear()
        await tunnel.connect()
        assert _state(xknx) is CONNECTED
        assert interface.handles == 1
        await tunnel.disconnect()
        assert interface.handles == 0


@pytest.mark.parametrize("kind", KINDS)
async def test_unplugged_again_at_every_step_of_reconnecting(
    interface: FakeInterface, xknx: XKNX, kind: str
) -> None:
    _make(interface, kind)
    steps = await _requests_of_a_connect(interface, kind)
    tunnel = _tunnel(xknx, **KINDS[kind])
    await tunnel.connect()
    handle = interface._handle
    unplug_at = -1
    gone = asyncio.Event()
    loop = asyncio.get_running_loop()

    def unplug(number: int, _frame: USBTransferFrame) -> bool:
        if number != unplug_at:
            return False
        interface.unplugged.set()
        loop.call_soon_threadsafe(gone.set)
        return True

    interface.unplugged.set()
    await until(lambda: _state(xknx) is DISCONNECTED)
    for unplug_at in range(steps):  # noqa: B007 (read in unplug)
        interface._handle = handle  # type: ignore[method-assign]
        _on_request(interface, unplug)
        gone.clear()
        interface.unplugged.clear()
        async with asyncio.timeout(60):
            await gone.wait()
        await until(lambda: interface.handles == 0)
        assert _state(xknx) is not CONNECTED
    interface.unplugged.clear()
    await until(lambda: _state(xknx) is CONNECTED)
    assert interface.handles == 1
    await tunnel.disconnect()
    assert interface.handles == 0


@pytest.mark.parametrize("kind", ["cemi", "rf", "busmonitor", "transport-layer"])
async def test_unplugged_at_every_step_after_a_reset(
    interface: FakeInterface, xknx: XKNX, kind: str
) -> None:
    """An interface that was reset is set up again; unplugged meanwhile, it is lost."""
    _make(interface, kind)
    steps = await _requests_of_a_connect(interface, kind)
    handle = interface._handle
    states: list[XknxConnectionState] = []
    xknx.connection_manager.register_connection_state_changed_cb(states.append)
    for unplug_at in range(steps):
        interface._handle = handle  # type: ignore[method-assign]
        tunnel = _tunnel(xknx, **KINDS[kind])
        await tunnel.connect()

        def unplug(number: int, _frame: USBTransferFrame, at: int = unplug_at) -> bool:
            if number == at:
                interface.unplugged.set()
            return number == at

        _on_request(interface, unplug)
        states.clear()
        interface.reset()
        await until(lambda: interface.unplugged.is_set() and interface.handles == 0)
        assert CONNECTED not in states, unplug_at
        assert _state(xknx) is not CONNECTED
        interface.unplugged.clear()
        await until(lambda: _state(xknx) is CONNECTED)
        await tunnel.disconnect()
        assert interface.handles == 0


async def test_unplugged_while_a_request_after_a_reset_is_sent(
    interface: FakeInterface, xknx: XKNX, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The request fails before it waits for its answer: no error is left unnoticed."""
    tunnel = _tunnel(xknx)
    await tunnel.connect()
    write = HIDDevice.write
    sending = asyncio.Event()

    async def write_until_unplugged(self: HIDDevice, report: bytes) -> None:
        if tunnel._setup_task is not None:
            sending.set()
            await asyncio.Event().wait()
        await write(self, report)

    monkeypatch.setattr(HIDDevice, "write", write_until_unplugged)
    interface.reset()
    async with asyncio.timeout(60):
        await sending.wait()
    interface.unplugged.set()
    await until(lambda: interface.handles == 0)
    interface.unplugged.clear()
    await until(lambda: _state(xknx) is CONNECTED)
    await tunnel.disconnect()
    # an error nobody took is reported when its future is collected
    gc.collect()


async def test_unplugged_while_the_setup_after_a_reset_waits(
    interface: FakeInterface, xknx: XKNX, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Some interfaces need a pause first: the setup does not go on with the next connection."""
    tunnel = _tunnel(xknx)
    await tunnel.connect()
    ids = (SPACELOGIC_ENUMERATION["vendor_id"], SPACELOGIC_ENUMERATION["product_id"])
    monkeypatch.setattr(usb_tunnel, "KNX_USB_INTERFACE_TIMING", {ids: (0.3, 0.0)})
    interface.written.clear()
    interface.reset()
    await until(lambda: tunnel._setup_task is not None)
    interface.unplugged.set()
    await until(lambda: interface.handles == 0)
    interface.unplugged.clear()
    await until(lambda: _state(xknx) is CONNECTED)
    await asyncio.sleep(0.1)
    asked = [
        frame.body
        for frame in interface.written
        if frame.protocol == ProtocolID.BUS_ACCESS_SERVER_FEATURE
        and frame.service == DeviceFeatureService.GET
    ]
    assert asked.count(bytes((DeviceFeature.SUPPORTED_EMI_TYPE,))) == 1
    await tunnel.disconnect()


async def test_lost_in_the_moment_it_is_connected_again(
    interface: FakeInterface, xknx: XKNX, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loss is noticed although the reconnect before it has only just ended."""
    tunnel = _tunnel(xknx)
    await tunnel.connect()
    announce = USBTunnel._announce_connection_state
    announced = 0

    def announce_and_lose(self: USBTunnel) -> None:
        nonlocal announced
        announced += 1
        announce(self)
        if announced == 1:
            asyncio.get_running_loop().call_soon(self._device_lost)

    monkeypatch.setattr(USBTunnel, "_announce_connection_state", announce_and_lose)
    interface.unplugged.set()
    await until(lambda: _state(xknx) is DISCONNECTED)
    interface.unplugged.clear()
    await until(lambda: announced == 2)
    assert _state(xknx) is CONNECTED
    assert interface.handles == 1
    await tunnel.disconnect()


class TestDisconnectMeanwhile:
    """Disconnected while the interface is opened, closed or set up."""

    async def test_while_the_lost_interface_is_closed(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        interface.close_gate.clear()
        interface.unplugged.set()
        await until(lambda: tunnel._device is None)
        disconnecting = asyncio.create_task(tunnel.disconnect())
        await asyncio.sleep(0.15)
        # not taken for closed before it is
        assert not disconnecting.done()
        interface.close_gate.set()
        await disconnecting
        assert interface.handles == 0

    async def test_stopped_before_it_is_disconnected(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        """As the bus monitor does it: the reconnect is canceled twice."""
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        interface.close_gate.clear()
        interface.unplugged.set()
        await until(lambda: tunnel._device is None)
        await tunnel.stop_reconnect()
        disconnecting = asyncio.create_task(tunnel.disconnect())
        await asyncio.sleep(0.15)
        interface.close_gate.set()
        await disconnecting
        assert interface.handles == 0

    async def test_while_it_is_opened_again(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        interface.unplugged.set()
        await until(lambda: interface.handles == 0)
        interface.open_gate.clear()
        interface.unplugged.clear()
        await until(lambda: tunnel._device is not None)
        await asyncio.sleep(0.05)
        await tunnel.disconnect()
        interface.open_gate.set()
        await until(lambda: interface.open_count == 2)
        await until(lambda: interface.handles == 0)
        assert _state(xknx) is DISCONNECTED

    @pytest.mark.parametrize("cancel", [True, False])
    async def test_while_it_is_opened_first(
        self, interface: FakeInterface, xknx: XKNX, cancel: bool
    ) -> None:
        """Also when the connect itself is not canceled, but its interface closed."""
        tunnel = _tunnel(xknx)
        interface.open_gate.clear()
        connecting = asyncio.create_task(tunnel.connect())
        await until(lambda: tunnel._device is not None)
        await asyncio.sleep(0.05)
        if cancel:
            connecting.cancel()
        await tunnel.disconnect()
        interface.open_gate.set()
        with pytest.raises((CommunicationError, asyncio.CancelledError)):
            await connecting
        await until(lambda: interface.open_count == 1)
        await until(lambda: interface.handles == 0)
        # and it opens again
        await tunnel.connect()
        assert interface.handles == 1
        await tunnel.disconnect()

    async def test_while_it_is_set_up_again(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        interface.answers = False
        written = len(interface.written)
        interface.reset()
        await until(lambda: len(interface.written) > written)
        await tunnel.disconnect()
        assert interface.handles == 0
        assert _state(xknx) is DISCONNECTED
        assert tunnel._setup_task is None or tunnel._setup_task.done()


def _identical(fake_hid: FakeHIDModule, *paths: bytes) -> dict[bytes, FakeInterface]:
    """Interfaces of the same type without serial numbers, plugged in at ``paths``."""
    fake_hid.enumeration = [
        {**SPACELOGIC_ENUMERATION, "path": path, "serial_number": ""} for path in paths
    ]
    fake_hid.interfaces = {path: FakeInterface() for path in paths}
    for number, made in enumerate(fake_hid.interfaces.values(), 1):
        made.exclusive = True
        made.properties[(0, 58)] = bytes((number,))
    return fake_hid.interfaces


def _replug(fake_hid: FakeHIDModule, old: bytes, new: bytes) -> FakeInterface:
    """Plug the interface unplugged at ``old`` in at another port."""
    made = fake_hid.interfaces.pop(old)
    fake_hid.enumeration = [e for e in fake_hid.enumeration if e["path"] != old] + [
        {**SPACELOGIC_ENUMERATION, "path": new, "serial_number": ""}
    ]
    fake_hid.interfaces[new] = made
    made.unplugged.clear()
    return made


class TestIdenticalInterfaces:
    """Several interfaces of the same type that have no serial number."""

    async def test_no_other_one_is_taken_while_it_is_unplugged(
        self, fake_hid: FakeHIDModule, xknx: XKNX
    ) -> None:
        both = _identical(fake_hid, b"port-1", b"port-2")
        own, other = both[b"port-1"], both[b"port-2"]
        # an address to set must never reach the other one
        tunnel = _tunnel(xknx, individual_address=IndividualAddress("1.0.1"))
        await tunnel.connect()
        own.unplugged.set()
        await until(lambda: own.handles == 0)
        await asyncio.sleep(0.1)
        assert other.open_count == 0
        assert _state(xknx) is not CONNECTED
        own.unplugged.clear()
        await until(lambda: _state(xknx) is CONNECTED)
        assert (own.handles, other.open_count) == (1, 0)
        # on another port, which comes last in the list
        own.unplugged.set()
        await until(lambda: own.handles == 0)
        _replug(fake_hid, b"port-1", b"port-3")
        await until(lambda: _state(xknx) is CONNECTED)
        assert (own.handles, other.open_count) == (1, 0)
        assert xknx.current_address == IndividualAddress("1.0.1")
        await tunnel.disconnect()

    async def test_the_port_of_one_that_was_unplugged_too(
        self, fake_hid: FakeHIDModule, xknx: XKNX
    ) -> None:
        """Paths are given out again: the other one's is taken once that one is gone."""
        both = _identical(fake_hid, b"port-1", b"port-2")
        own, other = both[b"port-1"], both[b"port-2"]
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        other.unplugged.set()
        own.unplugged.set()
        await until(lambda: own.handles == 0)
        # listed once without the other one
        await until(lambda: not tunnel._other_paths)
        fake_hid.interfaces.pop(b"port-2")
        fake_hid.enumeration = fake_hid.enumeration[:1]
        _replug(fake_hid, b"port-1", b"port-2")
        await until(lambda: _state(xknx) is CONNECTED)
        assert own.handles == 1
        await tunnel.disconnect()

    async def test_the_chosen_one_is_opened(self, fake_hid: FakeHIDModule) -> None:
        both = _identical(fake_hid, b"port-1", b"port-2")
        target = UsbTarget.of(find_usb_interfaces()[1])
        connection = ObservableUSBInterfaceThreaded(XKNX(), target)
        await connection.start()
        assert [made.handles for made in both.values()] == [0, 1]
        await connection.stop()
        monitor = UsbBusmonitorConnection(target, on_frame=Mock())
        await monitor.connect()
        assert [made.handles for made in both.values()] == [0, 1]
        await monitor.disconnect()
        # not at its port any more: the one that is there
        both[b"port-2"].unplugged.set()
        connection = ObservableUSBInterfaceThreaded(XKNX(), target)
        await connection.start()
        assert [made.handles for made in both.values()] == [1, 0]
        await connection.stop()

    async def test_the_editor_stays_with_it(
        self, fake_hid: FakeHIDModule, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Chosen in the menu, moved to another port and connected again by hand."""
        both = _identical(fake_hid, b"port-1", b"port-2")
        other, own = both[b"port-1"], both[b"port-2"]
        plugin = _real_service_plugin()
        plugin._usb_devices = find_usb_interfaces()
        monkeypatch.setattr(plugin, "_run_async", lambda coro: coro.close())
        plugin.connect_to_usb(plugin._usb_devices[1])
        await plugin._connect_async()
        assert plugin._api.connection.interface_address == "1.0.2"
        own.unplugged.set()
        await until(lambda: own.handles == 0)
        _replug(fake_hid, b"port-2", b"port-3")
        await until(lambda: own.handles == 1)
        await until(lambda: _state(plugin._xknx) is CONNECTED)
        await plugin._disconnect_async()
        await plugin._connect_async()
        assert plugin._api.connection.interface_address == "1.0.2"
        await plugin._disconnect_async()
        assert (own.handles, other.open_count) == (0, 0)


class TestAnswers:
    """Answers that come late, twice, cut off or in the wrong order."""

    @pytest.mark.parametrize("kind", KINDS)
    async def test_every_answer_twice(
        self, interface: FakeInterface, xknx: XKNX, kind: str
    ) -> None:
        _make(interface, kind)
        tunnel = _tunnel(xknx, **KINDS[kind])
        await tunnel.connect()
        info = tunnel.info
        await tunnel.disconnect()
        send = interface.send_frame

        def send_twice(frame: USBTransferFrame) -> None:
            send(frame)
            send(frame)

        interface.send_frame = send_twice  # type: ignore[method-assign]
        await tunnel.connect()
        assert tunnel.info == info
        await tunnel.disconnect()

    @pytest.mark.parametrize("busmonitor", [False, True])
    async def test_an_old_answer_when_the_layer_is_read_back(
        self, interface: FakeInterface, xknx: XKNX, busmonitor: bool
    ) -> None:
        """EMI1: the status of before the write is answered again when it is read back."""
        _make(interface, "emi1")
        handle = interface._handle_emi
        reads = 0

        def answer_the_first_again(emi_id: EMIID, raw: bytes) -> None:
            nonlocal reads
            if raw == READ_SYSTEM_STATUS:
                reads += 1
                if reads == 2:
                    current = interface.memory[0x0060]
                    interface.memory[0x0060] = b"\x1e"
                    handle(emi_id, raw)
                    interface.memory[0x0060] = current
            handle(emi_id, raw)

        interface._handle_emi = answer_the_first_again  # type: ignore[method-assign]
        tunnel = _tunnel(xknx, busmonitor=busmonitor)
        await tunnel.connect()
        assert reads == 3
        assert interface.memory[0x0060] == (b"\x90" if busmonitor else b"\x12")
        assert tunnel.info is not None
        assert tunnel.info.individual_address == IndividualAddress("1.1.5")
        await tunnel.disconnect()
        # the status of before
        assert interface.memory[0x0060] == b"\x1e"

    async def test_a_layer_that_is_not_taken(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        """EMI1: read back once more, not again and again."""
        _make(interface, "emi1")
        interface.accepts_memory_writes = False
        with pytest.raises(CommunicationError, match="did not switch"):
            await _tunnel(xknx).connect()
        # before the write, then read back twice
        assert interface.written_cemi().count(READ_SYSTEM_STATUS) == 3
        assert interface.handles == 0

    async def test_a_late_answer(
        self, interface: FakeInterface, xknx: XKNX, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The answer to the first request comes only after it was asked again."""
        monkeypatch.setattr(usb_tunnel, "DEVICE_FEATURE_GET_TIMEOUT", 0.2)
        held: list[USBTransferFrame] = []

        def hold(number: int, frame: USBTransferFrame) -> bool:
            if number == 0:
                held.append(frame)
                return True
            if number == 1:
                for _ in range(2):
                    interface.send_frame(
                        device_feature_frame(
                            DeviceFeatureService.RESPONSE,
                            DeviceFeature.SUPPORTED_EMI_TYPE,
                            b"\x00\x04",
                        )
                    )
                return True
            return False

        _on_request(interface, hold)
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        assert len(held) == 1
        assert tunnel.info is not None and tunnel.info.mask_version == 0x07B0
        await tunnel.disconnect()

    async def test_the_answer_after_the_connect_failed(
        self, interface: FakeInterface, xknx: XKNX, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """What a slow interface still sends does not reach the next connection's requests."""
        monkeypatch.setattr(usb_tunnel, "DEVICE_FEATURE_GET_TIMEOUT", 0.2)
        interface.answers = False
        tunnel = _tunnel(xknx)
        with pytest.raises(CommunicationError, match="did not answer"):
            await tunnel.connect()
        assert interface.handles == 0
        interface.answers = True
        for feature in (
            DeviceFeature.SUPPORTED_EMI_TYPE,
            DeviceFeature.BUS_CONNECTION_STATUS,
        ):
            interface.send_frame(
                device_feature_frame(
                    DeviceFeatureService.RESPONSE, feature, interface.features[feature]
                )
            )
        await tunnel.connect()
        assert _state(xknx) is CONNECTED
        assert tunnel.info is not None and tunnel.info.bus_connected
        await tunnel.disconnect()

    @pytest.mark.parametrize("kind", KINDS)
    async def test_messages_cut_off_anywhere(
        self, interface: FakeInterface, xknx: XKNX, kind: str
    ) -> None:
        """Whatever length a message is cut to, the next one gets through."""
        _make(interface, kind)
        received = Mock()
        tunnel = _tunnel(xknx, cemi_received_callback=received, **KINDS[kind])
        await tunnel.connect()
        emi = {"emi1": EMIID.EMI1, "emi2": EMIID.EMI2}.get(kind, EMIID.CEMI)
        messages = [
            GROUP_WRITE,
            b"\x2e" + GROUP_WRITE[1:],
            # with RF medium information
            bytes.fromhex("290a0208000123456789ff01bce0102f0012030080346a"),
            bytes.fromhex("2b0703010304020300bce0102f0012030080346a"),
            # property confirmations, with a value and with an error
            bytes.fromhex("fb00000139100110"),
            bytes.fromhex("f500083410010007"),
            # an object type nobody knows
            bytes.fromhex("fbfffe0139100110"),
            # cEMI Transport Layer
            bytes.fromhex("890000000000000001034000"),
            bytes.fromhex("940000000000000001034000"),
            # EMI1 and EMI2: L_Data, memory, address
            bytes.fromhex("49bc102f1203e1008100"),
            bytes.fromhex("4b01006012"),
            bytes.fromhex("ab01006012"),
            bytes.fromhex("a8110500c501053fb2"),
        ]
        for message in messages:
            for length in range(len(message) + 1):
                interface.send_frame(
                    USBTransferFrame(
                        ProtocolID.KNX_TUNNEL, service=emi, body=message[:length]
                    )
                )
        for feature in range(12):
            for length in range(3):
                for service in DeviceFeatureService:
                    interface.send_frame(
                        USBTransferFrame(
                            ProtocolID.BUS_ACCESS_SERVER_FEATURE,
                            service=service,
                            body=(bytes((feature, 1)) + b"\x01")[:length],
                        )
                    )
        # a report cut off anywhere
        report = USBTransferFrame(
            ProtocolID.KNX_TUNNEL, service=emi, body=GROUP_WRITE
        ).to_reports()[0]
        for length in range(20):
            interface._incoming.put(report[:length])
        # still there: the bus is reported gone, then back
        for status in (b"\x00", b"\x01"):
            interface.send_frame(
                device_feature_frame(
                    DeviceFeatureService.INFO,
                    DeviceFeature.BUS_CONNECTION_STATUS,
                    status,
                )
            )
        await until(interface._incoming.empty)
        await asyncio.sleep(0.05)
        assert _state(xknx) is CONNECTED
        assert tunnel.info is not None and tunnel.info.bus_connected
        await tunnel.disconnect()

    async def test_a_message_longer_than_one_report(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        received = Mock()
        tunnel = _tunnel(xknx, cemi_received_callback=received)
        await tunnel.connect()

        def long_write(value: int) -> bytes:
            data = bytes((value,)) * 200
            return bytes.fromhex("29003ce0102f1203c90080") + data

        def reports(value: int) -> list[bytes]:
            return USBTransferFrame(
                ProtocolID.KNX_TUNNEL, service=EMIID.CEMI, body=long_write(value)
            ).to_reports()

        assert len(reports(1)) == 4
        first, second, third, last = reports(2)
        broken = [
            [first, second, third],  # its end is missing
            [first, third, last],  # one in the middle is missing
            [first, third, second, last],  # in the wrong order
            [first, second, second, third, last],  # one twice
            [second, third, last],  # its start is missing
        ]
        whole = 0
        for number, parts in enumerate(broken, 10):
            for report in [*parts, *reports(number)]:
                interface.send_report(report)
            whole += 1
        await until(lambda: received.call_count >= whole)
        await asyncio.sleep(0.05)
        # only the complete ones, unchanged
        assert [call.args[0] for call in received.call_args_list] == [
            long_write(number) for number in range(10, 10 + whole)
        ]
        await tunnel.disconnect()


class TestNotOpened:
    """The operating system refuses to open the interface."""

    async def test_no_permission_or_in_use(
        self, fake_hid: FakeHIDModule, interface: FakeInterface
    ) -> None:
        plugin = _real_service_plugin()
        plugin._usb_target = UsbTarget.of(find_usb_interfaces()[0])
        interface.open_error = OSError("anything")
        await plugin._connect_async()
        assert plugin._state is ConnectionState.ERROR
        assert "in use by another program" in plugin._error_message
        assert "no permission" in plugin._error_message
        assert plugin._interface is None and plugin._xknx is None
        interface.open_error = None
        # another program has it
        other = HIDDevice(
            find_usb_interfaces()[0], report_received=Mock(), connection_lost=Mock()
        )
        await other.open()
        await plugin._connect_async()
        assert plugin._state is ConnectionState.ERROR
        assert "in use by another program" in plugin._error_message
        assert interface.handles == 1
        await other.close()
        await plugin._connect_async()
        assert plugin.connected
        assert interface.handles == 1
        await plugin._disconnect_async()
        assert interface.handles == 0

    async def test_taken_by_another_program_while_unplugged(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        interface.unplugged.set()
        await until(lambda: interface.handles == 0)
        interface.open_error = OSError("anything")
        interface.unplugged.clear()
        await asyncio.sleep(0.1)
        assert _state(xknx) is not CONNECTED
        interface.open_error = None
        await until(lambda: _state(xknx) is CONNECTED)
        assert interface.handles == 1
        await tunnel.disconnect()


class TestSystems:
    """Each way the operating systems open an interface, with the system replaced."""

    @pytest.fixture(params=["linux", "windows", "macos"])
    def system(
        self,
        request: pytest.FixtureRequest,
        fake_hid: FakeHIDModule,
        monkeypatch: pytest.MonkeyPatch,
    ) -> tuple[str, list[str]]:
        """The system, and what is open besides hidapi's own handle."""
        name: str = request.param
        opened: list[str] = []
        interface = fake_hid.interface

        def send(report: bytes) -> None:
            if interface.set_output_report(report) < 0:
                raise OSError("not taken")

        class Pipe:
            def __init__(self, path: Any) -> None:
                opened.append(name)

            def send(self, report: bytes) -> None:
                send(report)

            def close(self) -> None:
                opened.remove(name)

        if name == "linux":
            # hidraw finds it, libusb has the same one
            monkeypatch.setattr(hid_device, "_BACKENDS", ("hidraw", "hid"))
            monkeypatch.setitem(sys.modules, "hidraw", fake_hid)
            monkeypatch.setattr(control_pipe, "_HidrawControlPipe", Pipe)
        elif name == "windows":
            monkeypatch.setattr(control_pipe, "_on_windows", lambda: True)
            monkeypatch.setattr(control_pipe, "_WindowsControlPipe", Pipe)
        else:
            monkeypatch.setattr(hid_device, "_on_macos", lambda: True)
        return name, opened

    async def test_unplugged_and_plugged_in(
        self, system: tuple[str, list[str]], interface: FakeInterface, xknx: XKNX
    ) -> None:
        name, opened = system
        if name != "macos":
            # it takes reports over its control pipe only, for which a second handle is opened
            interface.interrupt_out = False
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        assert opened == ([] if name == "macos" else [name])
        assert tunnel.info is not None
        assert tunnel.info.device.backend == ("hidraw" if name == "linux" else "hid")
        interface.unplugged.set()
        await until(lambda: interface.handles == 0)
        assert opened == []
        interface.unplugged.clear()
        await until(lambda: _state(xknx) is CONNECTED)
        assert interface.handles == 1
        await tunnel.disconnect()
        assert (interface.handles, opened) == (0, [])

    async def test_refused(
        self, system: tuple[str, list[str]], interface: FakeInterface, xknx: XKNX
    ) -> None:
        interface.open_error = OSError("anything")
        tunnel = _tunnel(xknx)
        with pytest.raises(CommunicationError, match="in use by another program"):
            await tunnel.connect()
        assert (interface.handles, system[1]) == (0, [])
        interface.open_error = None
        await tunnel.connect()
        await tunnel.disconnect()

    async def test_linux_without_permission_for_hidraw(
        self,
        fake_hid: FakeHIDModule,
        interface: FakeInterface,
        xknx: XKNX,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """libusb is used then, also when it is plugged in again."""
        monkeypatch.setattr(hid_device, "_BACKENDS", ("hidraw", "hid"))
        hidraw = FakeHIDModule()
        hidraw.enumeration = [{**SPACELOGIC_ENUMERATION, "path": b"/dev/hidraw3"}]
        kernel = hidraw.interface
        kernel.open_error = PermissionError("anything")
        # the same interface: both are unplugged together
        kernel.unplugged = interface.unplugged
        hidraw.interfaces = {b"/dev/hidraw3": kernel}
        monkeypatch.setitem(sys.modules, "hidraw", hidraw)
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        assert (interface.handles, kernel.handles) == (1, 0)
        interface.unplugged.set()
        await until(lambda: interface.handles == 0)
        interface.unplugged.clear()
        await until(lambda: _state(xknx) is CONNECTED)
        assert (interface.handles, kernel.handles) == (1, 0)
        await tunnel.disconnect()


class _BusDevice:
    """A device on the bus behind the interface; it acknowledges what it gets."""

    def __init__(self, interface: FakeInterface) -> None:
        self.interface = interface
        self.blocks = 0
        self.unplug_at: int | None = None
        _on_request(interface, self._react)

    def _react(self, _number: int, frame: USBTransferFrame) -> bool:
        if frame.protocol != ProtocolID.KNX_TUNNEL or frame.body[0] != 0x11:
            return False
        self.interface.send_cemi(b"\x2e" + frame.body[1:])
        data = CEMIFrame.from_knx(frame.body).data
        assert isinstance(data, CEMILData)
        if isinstance(data.tpci, tpci.TDataConnected):
            self.blocks += 1
            if self.blocks == self.unplug_at:
                self.interface.unplugged.set()
                return True
            ack = CEMILData.init_from_telegram(
                Telegram(
                    source_address=IndividualAddress(_DEVICE.individual_address),
                    destination_address=data.src_addr,
                    tpci=tpci.TAck(data.tpci.sequence_number),
                ),
                src_addr=IndividualAddress(_DEVICE.individual_address),
            )
            self.interface.send_cemi(
                CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=ack).to_knx()
            )
        return True


class TestEditor:
    """The editor's connection with everything on it."""

    async def test_unplugged_during_a_download(
        self,
        interface: FakeInterface,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(programming, "download_device", _write_blocks)
        plugin = _real_service_plugin()
        service = plugin._api.connection
        plugin._usb_target = UsbTarget.of(find_usb_interfaces()[0])
        device = _BusDevice(interface)
        await plugin._connect_async()
        assert plugin.connected, plugin._error_message
        device.unplug_at = 3
        download = service.program_device(_DEVICE)
        with pytest.raises(ManagementConnectionError, match="not connected"):
            async with asyncio.timeout(60):
                await asyncio.wrap_future(download)
        assert device.blocks == 3
        await until(lambda: service.interrupted)
        # still the open connection, back by itself, and the next download goes through
        assert plugin.connected
        interface.unplugged.clear()
        await until(lambda: not service.interrupted)
        assert interface.handles == 1
        device.unplug_at = None
        download = service.program_device(_DEVICE)
        async with asyncio.timeout(60):
            assert await asyncio.wrap_future(download) == _BLOCKS
        await plugin._disconnect_async()
        assert interface.handles == 0

    async def test_unplugged_in_bus_monitor_mode(
        self, interface: FakeInterface
    ) -> None:
        frames: list[bytes] = []
        states: list[bool] = []
        monitor = UsbBusmonitorConnection(
            UsbTarget.of(find_usb_interfaces()[0]),
            on_frame=frames.append,
            on_state=states.append,
        )
        await monitor.connect()
        interface.unplugged.set()
        await until(lambda: states == [False])
        # the mode is lost without power
        interface.properties[(8, 52)] = b"\xff"
        interface.unplugged.clear()
        await until(lambda: states == [False, True])
        assert interface.properties[(8, 52)] == b"\x01"
        assert interface.handles == 1
        busmon = bytes.fromhex("2b0703010304020300bce0102f0012030080346a")
        interface.send_cemi(busmon)
        await until(lambda: frames == [busmon])
        # stopped while it is unplugged: it is not opened again
        interface.unplugged.set()
        await until(lambda: states[-1] is False)
        await monitor.disconnect()
        opened = interface.open_count
        interface.unplugged.clear()
        await asyncio.sleep(0.15)
        assert (interface.open_count, interface.handles) == (opened, 0)

    async def test_the_window_goes_on_while_a_write_hangs(
        self, interface: FakeInterface, xknx: XKNX
    ) -> None:
        """A write that blocks on a vanished interface blocks its worker thread only."""
        tunnel = _tunnel(xknx)
        await tunnel.connect()
        go = threading.Event()
        write = interface.write

        def blocked(report: bytes) -> int:
            go.wait(60)
            return write(report)

        interface.write = blocked  # type: ignore[method-assign]
        sending = asyncio.create_task(tunnel._send_tunnel_frame(GROUP_WRITE))
        await asyncio.sleep(0.05)
        interface.unplugged.set()
        # the event loop runs on
        await until(lambda: _state(xknx) is DISCONNECTED)
        assert not sending.done()
        go.set()
        with pytest.raises(CommunicationError):
            await sending
        interface.write = write  # type: ignore[method-assign]
        interface.unplugged.clear()
        await until(lambda: _state(xknx) is CONNECTED)
        assert interface.handles == 1
        await tunnel.disconnect()
