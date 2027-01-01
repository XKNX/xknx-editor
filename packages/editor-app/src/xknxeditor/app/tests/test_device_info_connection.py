"""Read from Device goes on over a new connection when the device ends the one it is read over, and
fails when it does not keep the new one either."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.exceptions import ManagementConnectionRefused
from xknx.telegram import IndividualAddress, Telegram, apci, tpci

from xknxeditor.app.device_info import DeviceInfo, read_device_info
from xknxeditor.app.plugins.project import messages
from xknxeditor.app.plugins.project.download_error_text import download_error_text
from xknxeditor.download import DeviceProgrammer
from xknxeditor.download.data_secure import (
    DeviceSecurity,
    KeyRequired,
    KeysNotAccepted,
)
from xknxeditor.download.errors import ManagementAckTimeout, MemoryReadNotAnswered
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.session import XknxConnectionManager
from xknxeditor.recover import AppId
from xknxeditor.recover.read_config import RawGroupCommunication

_ADDRESS = IndividualAddress("1.1.5")
_OBJECT_TYPES = (0, 1, 2, 9, 3)
# What the device tells: (object, property) -> its value.
_PROPERTIES = {
    (0, 12): bytes.fromhex("00FA"),
    (0, 15): bytes(range(10)),
    (0, 11): bytes.fromhex("00FA00000001"),
    (0, 78): bytes(6),
    (0, 25): bytes.fromhex("0801"),
    (0, 54): b"\x00",
    (0, 28): b"\x00",
    (4, 13): bytes.fromhex("00FAA01251"),
    (4, 5): b"\x01",
    (1, 5): b"\x01",
    (2, 5): b"\x01",
    (3, 5): b"\x01",
}
_COMPLETE = DeviceInfo(
    individual_address="1.1.5",
    mask_version=0x07B0,
    manufacturer_id=0x00FA,
    order_number=bytes(range(10)),
    serial_number=bytes.fromhex("00FA00000001"),
    hardware_type=bytes(6),
    firmware_version=0x0801,
    programming_mode=False,
    error_code=0,
    application=AppId("M-00FA", 0xA012, 0x51),
    application_load_state=LoadState.LOADED,
    address_table_load_state=LoadState.LOADED,
    association_table_load_state=LoadState.LOADED,
    group_object_table_load_state=LoadState.LOADED,
)


@pytest.fixture
async def clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], float]:
    """Skips every wait of the event loop. Returns the seconds that have passed by its clock."""
    loop = cast(Any, asyncio.get_running_loop())
    selector = loop._selector
    select = selector.select
    now = start = loop.time()

    def skip(timeout: float | None = None) -> Any:
        nonlocal now
        if timeout is None or timeout <= 0:
            return select(timeout)
        events = select(0)
        if not events:
            now += timeout
        return events

    monkeypatch.setattr(selector, "select", skip)
    monkeypatch.setattr(loop, "time", lambda: now)
    return lambda: now - start


class _Device:
    """A device on the bus of a real xknx. It ends the connection when it is asked for a
    property in ``ends_on``, and with ``requests_per_connection`` at the request after those."""

    def __init__(self, *ends_on: tuple[int, int]) -> None:
        self.ends_on = set(ends_on)
        self.requests_per_connection: int | None = None
        # It ends the connection by itself after answering this property, once.
        self.leaves_after: tuple[int, int] | None = None
        # It acknowledges a read of these, or of any property, but does not answer it.
        self.leaves_unanswered: set[tuple[int, int]] = set()
        self.has_properties = True
        self.mask = 0x07B0
        self.object_types = _OBJECT_TYPES
        self.properties = _PROPERTIES
        self.memory: dict[int, bytes] = {}
        self.silent_memory: set[int] = set()
        # It ends the connection over a read of these, once.
        self.ends_on_memory: set[int] = set()
        self.connects = 0
        self.asked: list[apci.APCI] = []
        self._connected = False
        self._requests = self._sent = 0
        self.xknx = XKNX()
        self.xknx.current_address = IndividualAddress("1.1.250")
        self.xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=self._take))

    async def read(
        self,
        *,
        group_communication: bool = False,
        application: object = None,
        coupler: bool = False,
    ) -> DeviceInfo:
        try:
            return await read_device_info(
                self.xknx,
                str(_ADDRESS),
                lambda _application: cast(Any, application),
                group_communication=group_communication,
                coupler=coupler,
            )
        finally:
            assert not self.xknx.management._connections  # pyright: ignore[reportPrivateUsage]

    def _send(
        self, control: tpci.TPCI, payload: apci.APCI | None = None, delay: float = 0.0
    ) -> None:
        data = CEMILData.init_from_telegram(
            Telegram(
                destination_address=self.xknx.current_address,
                tpci=control,
                payload=payload,
            ),
            src_addr=_ADDRESS,
        )
        frame = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data)
        asyncio.get_running_loop().call_later(
            delay, self.xknx.cemi_handler.handle_cemi_frame, frame
        )

    def _end(self, delay: float = 0.0) -> None:
        self._connected = False
        self._send(tpci.TDisconnect(), delay=delay)

    async def _take(self, cemi: CEMIFrame) -> None:
        data = cemi.data
        assert isinstance(data, CEMILData)
        asyncio.get_running_loop().call_soon(
            self.xknx.cemi_handler.handle_cemi_frame,
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data),
        )
        if isinstance(data.tpci, tpci.TConnect):
            self.connects += 1
            self._connected = True
            self._requests = self._sent = 0
        elif isinstance(data.tpci, tpci.TDisconnect):
            self._connected = False
        elif isinstance(data.tpci, tpci.TDataConnected) and self._connected:
            assert data.payload is not None
            self._send(tpci.TAck(data.tpci.sequence_number))
            self._answer(data.payload)

    def _answer(self, request: apci.APCI) -> None:
        self.asked.append(request)
        self._requests += 1
        limit = self.requests_per_connection
        if limit is not None and self._requests > limit:
            self._end()
            return
        answer: apci.APCI
        if isinstance(request, apci.DeviceDescriptorRead):
            answer = apci.DeviceDescriptorResponse(descriptor=0, value=self.mask)
        elif isinstance(request, apci.MemoryRead):
            if request.address in self.silent_memory:
                # It acknowledges the read, but does not answer it.
                return
            if request.address in self.ends_on_memory:
                self.ends_on_memory.discard(request.address)
                self._end()
                return
            answer = apci.MemoryResponse(
                address=request.address, data=self.memory[request.address]
            )
        else:
            assert isinstance(request, apci.PropertyValueRead)
            key = request.object_index, request.property_id
            if key in self.ends_on:
                self._end()
                return
            if not self.has_properties or key in self.leaves_unanswered:
                # Nothing more is heard on the connection for 6 s.
                self._end(6.05)
                return
            value = self.properties.get(key, b"")
            if request.property_id == 1 and request.object_index < len(
                self.object_types
            ):
                value = self.object_types[request.object_index].to_bytes(2, "big")
            answer = apci.PropertyValueResponse(
                object_index=request.object_index,
                property_id=request.property_id,
                count=1 if value else 0,
                start_index=request.start_index,
                data=value,
            )
        self._send(tpci.TDataConnected(self._sent), answer)
        self._sent = self._sent + 1 & 0xF
        if (
            isinstance(request, apci.PropertyValueRead)
            and (request.object_index, request.property_id) == self.leaves_after
        ):
            self.leaves_after = None
            self._end(0.01)


@pytest.mark.parametrize("answers", [True, False])
async def test_a_secured_device_is_asked_nothing_more_without_its_key(
    answers: bool, clock: Callable[[], float]
) -> None:
    """It tells no mask in the clear. Whether it refuses the other reads or leaves them unanswered,
    none is sent."""
    device = _Device()
    device.mask = 0xFFFF
    device.properties = {}
    device.has_properties = answers
    with pytest.raises(KeyRequired) as refused:
        await device.read(group_communication=True)
    assert device.asked == [apci.DeviceDescriptorRead(descriptor=0)]
    assert device.connects == 1
    assert clock() < 1
    assert download_error_text(refused.value) == messages.S.KEY_REQUIRED


async def test_a_device_that_tells_its_mask_is_read_without_its_manufacturer(
    clock: Callable[[], float],
) -> None:
    """A property it refuses does not make it a secured device."""
    device = _Device()
    device.properties = {k: v for k, v in _PROPERTIES.items() if k != (0, 12)}
    assert await device.read() == dataclasses.replace(_COMPLETE, manufacturer_id=None)


async def test_with_a_key_the_mask_does_not_end_the_readout(
    monkeypatch: pytest.MonkeyPatch, clock: Callable[[], float]
) -> None:
    device = _Device()
    device.mask = 0xFFFF
    monkeypatch.setattr(
        "xknxeditor.download.session.management_session",
        lambda xknx, address, _security: XknxConnectionManager(xknx, address),
    )
    info = await read_device_info(
        device.xknx,
        str(_ADDRESS),
        lambda _application: None,
        group_communication=False,
        security=DeviceSecurity(_ADDRESS, bytes(16)),
    )
    assert info.manufacturer_id == 0x00FA


@pytest.mark.parametrize(
    ("ends_on", "field"),
    [
        ((0, 12), "manufacturer_id"),
        ((0, 15), "order_number"),
        ((0, 11), "serial_number"),
        ((0, 78), "hardware_type"),
        ((0, 25), "firmware_version"),
        ((0, 54), "programming_mode"),
        ((0, 28), "error_code"),
        ((4, 13), "application"),
        ((4, 5), "application_load_state"),
        ((1, 5), "address_table_load_state"),
        ((2, 5), "association_table_load_state"),
        ((3, 5), "group_object_table_load_state"),
    ],
)
async def test_a_property_that_ends_the_connection_is_the_only_one_missing(
    clock: Callable[[], float],
    caplog: pytest.LogCaptureFixture,
    ends_on: tuple[int, int],
    field: str,
) -> None:
    device = _Device(ends_on)
    with caplog.at_level(logging.WARNING):
        info = await device.read()
    assert info == dataclasses.replace(_COMPLETE, **{field: None})
    assert device.connects <= 3
    assert clock() < 2 * 2.5 + 3
    assert not caplog.records


@pytest.mark.parametrize(
    ("mask", "object_types", "router"),
    [
        (0x0912, (0, 6), 1),
        (0x091A, (0, 6, 11), 1),
        # A media coupler has a router object for each side: the table is in the second.
        (0x2920, (0, 6, 19, 6), 3),
    ],
)
async def test_the_filter_table_of_a_coupler_tells_its_load_state(
    clock: Callable[[], float],
    mask: int,
    object_types: tuple[int, ...],
    router: int,
) -> None:
    async def read(value: bytes, *, coupler: bool = True) -> tuple[_Device, DeviceInfo]:
        device = _Device()
        device.mask, device.object_types = mask, object_types
        device.properties = {(0, 12): b"\x00\xfa", (0, 28): b"\x00", (router, 5): value}
        return device, await device.read(coupler=coupler)

    device, info = await read(b"\x02")
    assert info.filter_table_load_state is LoadState.LOADING
    # Nothing is written.
    assert {type(request) for request in device.asked} == {
        apci.DeviceDescriptorRead,
        apci.PropertyValueRead,
    }
    assert (await read(b"\x01"))[1].filter_table_load_state is LoadState.LOADED
    # It does not tell it.
    assert (await read(b""))[1].filter_table_load_state is None

    # An interface with the same mask is asked for nothing more.
    interface, info = await read(b"\x02", coupler=False)
    assert info.filter_table_load_state is None
    assert (router, 5) not in {
        (request.object_index, request.property_id)
        for request in interface.asked
        if isinstance(request, apci.PropertyValueRead)
    }


async def test_a_coupler_whose_mask_keeps_no_load_state_is_not_asked_for_it(
    clock: Callable[[], float],
) -> None:
    device, coupler = _Device(), _Device()
    assert await coupler.read(coupler=True) == await device.read() == _COMPLETE
    assert coupler.asked == device.asked


async def test_a_device_that_ends_no_connection_is_read_over_one(
    clock: Callable[[], float],
) -> None:
    device = _Device()
    assert await device.read() == _COMPLETE
    assert device.connects == 1
    assert clock() < 2


async def test_every_optional_property_may_end_the_connection(
    clock: Callable[[], float],
) -> None:
    """Also several in a row: the new connection is kept when the device answers over it."""
    device = _Device((0, 15), (0, 78), (0, 25), (0, 54), (0, 28))
    assert await device.read() == dataclasses.replace(
        _COMPLETE,
        order_number=None,
        hardware_type=None,
        firmware_version=None,
        programming_mode=None,
        error_code=None,
    )
    assert device.connects == 7
    assert clock() < 6 * 2.5 + 3


@pytest.mark.parametrize("after", [(0, 12), (0, 11), (0, 54), (2, 1), (4, 13)])
async def test_a_connection_the_device_ends_between_two_requests_loses_nothing(
    clock: Callable[[], float], after: tuple[int, int]
) -> None:
    device = _Device()
    device.leaves_after = after
    assert await device.read() == _COMPLETE
    assert device.connects == 2


async def test_a_connection_that_drops_after_an_unknown_property_loses_only_that(
    clock: Callable[[], float],
) -> None:
    device = _Device((0, 15))
    device.leaves_after = (2, 1)
    assert await device.read() == dataclasses.replace(_COMPLETE, order_number=None)
    assert device.connects == 4


@pytest.mark.parametrize("requests", [0, 1])
async def test_a_device_that_ends_every_connection_fails_the_readout(
    clock: Callable[[], float], requests: int
) -> None:
    """With one request answered on each: two devices with the same address do that."""
    device = _Device()
    device.requests_per_connection = requests
    with pytest.raises(ManagementConnectionRefused) as error:
        await device.read()
    assert download_error_text(error.value) == messages.S.CONNECTION_ENDED
    assert device.connects == 1 + requests
    assert clock() < 2.5 + 3


@pytest.mark.parametrize("requests", [2, 3, 4])
async def test_a_device_that_ends_one_connection_after_the_other_fails_the_readout(
    clock: Callable[[], float], requests: int
) -> None:
    """Also when each answers a little."""
    device = _Device()
    device.requests_per_connection = requests
    with pytest.raises(ManagementConnectionRefused) as error:
        await device.read()
    assert download_error_text(error.value) == messages.S.CONNECTION_ENDED


async def test_a_device_that_answers_no_property_fails_the_readout(
    clock: Callable[[], float],
) -> None:
    device = _Device()
    device.has_properties = False
    with pytest.raises(ManagementConnectionRefused):
        await device.read()
    assert device.connects == 6
    assert clock() < 60


async def test_a_device_that_refuses_everything_from_some_point_on_fails_the_readout(
    clock: Callable[[], float],
) -> None:
    """Also when it had ended a connection over a property it does not have before."""
    device = _Device((0, 15))
    answer = device._answer  # pyright: ignore[reportPrivateUsage]

    def refuse(request: apci.APCI) -> None:
        if request == apci.PropertyValueRead(1, 1):
            device.requests_per_connection = 0
        answer(request)

    device._answer = refuse  # type: ignore[method-assign]
    with pytest.raises(ManagementConnectionRefused):
        await device.read()


async def test_a_device_that_refuses_the_new_connection_fails_the_readout_at_once(
    clock: Callable[[], float],
) -> None:
    device = _Device((0, 11))
    answer = device._answer  # pyright: ignore[reportPrivateUsage]

    def refuse(request: apci.APCI) -> None:
        if device.connects > 1:
            device.requests_per_connection = 0
        answer(request)

    device._answer = refuse  # type: ignore[method-assign]
    with pytest.raises(ManagementConnectionRefused) as error:
        await device.read()
    assert download_error_text(error.value) == messages.S.CONNECTION_ENDED
    assert device.connects == 2
    assert clock() < 5


async def test_a_device_that_is_gone_fails_the_readout(
    clock: Callable[[], float],
) -> None:
    device = _Device((0, 11))
    take = device._take  # pyright: ignore[reportPrivateUsage]

    async def lose(cemi: CEMIFrame) -> None:
        await take(cemi)
        if isinstance(cast(CEMILData, cemi.data).tpci, tpci.TConnect):
            device._connected = device.connects == 1  # pyright: ignore[reportPrivateUsage]

    device.xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=lose))
    with pytest.raises(ManagementAckTimeout):
        await device.read()
    assert device.connects == 2


async def test_a_property_the_device_leaves_unanswered_is_the_only_one_missing(
    clock: Callable[[], float],
) -> None:
    """It ends the connection it hears nothing on, a moment after the wait for the answer."""
    device = _Device()
    device.leaves_unanswered = {(0, 78)}
    assert await device.read() == dataclasses.replace(_COMPLETE, hardware_type=None)
    assert device.connects == 3
    assert clock() < 2 * (6 + 2.5) + 3


@pytest.mark.parametrize("mask", [0x0012, 0x1012])
async def test_a_bcu1_is_not_asked_for_properties(
    clock: Callable[[], float], monkeypatch: pytest.MonkeyPatch, mask: int
) -> None:
    """It has none, and would end the connection over each."""
    device = _Device()
    device.mask = mask
    device.has_properties = False
    device.memory = {0x0104: bytes.fromhex("01203413")}

    async def read_group_communication(
        *_: object, **__: object
    ) -> RawGroupCommunication:
        return RawGroupCommunication(None, [], [], {})

    monkeypatch.setattr(
        "xknxeditor.recover.read_group_communication", read_group_communication
    )
    info = await device.read(group_communication=True, application=object())
    assert info.mask_version == mask
    assert info.application_unknown is (mask != 0x0012)
    if mask == 0x0012:
        assert info.group_objects_read
        assert info.application == AppId("M-0001", 0x2034, 0x13)
        assert not any(isinstance(r, apci.PropertyValueRead) for r in device.asked)
        assert device.connects == 1


async def test_a_device_that_ends_the_connection_over_its_tables(
    clock: Callable[[], float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was read before stays, and the tables are told as unread."""
    device = _Device((0, 56), (1, 7))

    async def read_group_communication(
        programmer: DeviceProgrammer, *_: object, **__: object
    ) -> object:
        return await programmer.read_property(1, 7)

    monkeypatch.setattr(
        "xknxeditor.recover.read_group_communication", read_group_communication
    )
    info = await device.read(group_communication=True)
    # Asked for over a new connection, as (0, 56) had ended the one before.
    assert device.asked[-1] == apci.PropertyValueRead(1, 7)
    assert info.group_communication_error
    assert dataclasses.replace(info, group_communication_error=None) == _COMPLETE


async def test_a_secured_device_that_ends_every_connection_is_not_told_to_lack_the_key(
    clock: Callable[[], float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The device took the key for the first connection already."""
    device = _Device((0, 15))
    opened = 0
    open_ = XknxConnectionManager.open

    async def open_once(self: XknxConnectionManager) -> Any:
        nonlocal opened
        opened += 1
        if opened > 1:
            raise KeysNotAccepted("no key fits")
        return await open_(self)

    monkeypatch.setattr(XknxConnectionManager, "open", open_once)
    with pytest.raises(ManagementConnectionRefused) as error:
        await device.read()
    assert download_error_text(error.value) == messages.S.CONNECTION_ENDED


async def test_long_frames_that_get_no_answer_are_followed_by_standard_ones(
    clock: Callable[[], float], monkeypatch: pytest.MonkeyPatch
) -> None:
    device = _Device()
    lengths: list[int] = []

    async def read_group_communication(
        programmer: DeviceProgrammer, *_: object, **__: object
    ) -> RawGroupCommunication:
        lengths.append(programmer.max_apdu_length)
        if programmer.max_apdu_length > 15:
            raise MemoryReadNotAnswered("no response to a long read")
        assert await programmer.read_property(0, 11) == _COMPLETE.serial_number
        return RawGroupCommunication(None, [], [], {})

    monkeypatch.setattr(
        "xknxeditor.recover.read_group_communication", read_group_communication
    )
    monkeypatch.setitem(_PROPERTIES, (0, 56), (254).to_bytes(2, "big"))
    info = await device.read(group_communication=True)
    assert info.group_objects_read
    assert len(lengths) == 2
    assert device.connects == 2


# Where mask 0701 keeps the load states of the address table, the association table and the
# application.
_STATES_IN_MEMORY = {
    "address_table_load_state": 0xB6EA,
    "association_table_load_state": 0xB6EB,
    "application_load_state": 0xB6EC,
}


def _m112(mask: int = 0x0701) -> _Device:
    """A loaded device that keeps its load states in memory: it refuses the property."""
    device = _Device()
    device.mask = mask
    device.object_types = (0, 1, 2, 3)
    device.properties = {
        **{key: value for key, value in _PROPERTIES.items() if key[0] == 0},
        (3, 13): _PROPERTIES[4, 13],
    }
    device.memory = dict.fromkeys(_STATES_IN_MEMORY.values(), b"\x01")
    return device


_M112_COMPLETE = dataclasses.replace(
    _COMPLETE, mask_version=0x0701, group_object_table_load_state=None
)


def _memory_reads(device: _Device) -> list[int]:
    return [r.address for r in device.asked if isinstance(r, apci.MemoryRead)]


async def test_mask_0701_tells_its_load_states_from_memory(
    clock: Callable[[], float],
) -> None:
    device = _m112()
    assert await device.read() == _M112_COMPLETE
    # One octet per state, each once, and no load state is asked for as a property.
    assert [r for r in device.asked if isinstance(r, apci.MemoryRead)] == [
        apci.MemoryRead(address=address, count=1)
        for address in (0xB6EC, 0xB6EA, 0xB6EB)
    ]
    assert not [
        r
        for r in device.asked
        if isinstance(r, apci.PropertyValueRead) and r.property_id == 5
    ]
    # Nothing is written.
    assert {type(request) for request in device.asked} == {
        apci.DeviceDescriptorRead,
        apci.PropertyValueRead,
        apci.MemoryRead,
    }
    assert device.connects == 1


@pytest.mark.parametrize("field", _STATES_IN_MEMORY)
@pytest.mark.parametrize(
    ("value", "state"),
    [
        (b"\x00", LoadState.UNLOADED),
        (b"\x02", LoadState.LOADING),
        # No load state, and a refused read: only this one is unknown.
        (b"\xff", None),
        (b"", None),
    ],
)
async def test_mask_0701_tells_the_part_that_is_not_loaded(
    clock: Callable[[], float], field: str, value: bytes, state: LoadState | None
) -> None:
    device = _m112()
    device.memory[_STATES_IN_MEMORY[field]] = value
    assert await device.read() == dataclasses.replace(_M112_COMPLETE, **{field: state})


async def test_mask_0701_is_not_waited_for_once_per_load_state(
    clock: Callable[[], float],
) -> None:
    device = _m112()
    device.silent_memory = set(_STATES_IN_MEMORY.values())
    assert await device.read() == dataclasses.replace(
        _M112_COMPLETE, **dict.fromkeys(_STATES_IN_MEMORY)
    )
    assert set(_memory_reads(device)) == {0xB6EC}


async def test_a_connection_mask_0701_ends_once_loses_no_load_state(
    clock: Callable[[], float],
) -> None:
    device = _m112()
    device.ends_on_memory = {0xB6EC}
    assert await device.read() == _M112_COMPLETE
    assert device.connects == 2


@pytest.mark.parametrize("mask", [0x0700, 0x0705, 0x07B0])
async def test_other_masks_are_asked_for_no_load_state_in_memory(
    clock: Callable[[], float], mask: int
) -> None:
    """Mask 0700 lists the same addresses, but was not tried on a device."""
    device = _m112(mask)
    info = await device.read()
    assert info.mask_version == mask
    assert info.application_load_state is None
    assert _memory_reads(device) == []
    # It tells the state where these masks keep it.
    device.properties = {**device.properties, (3, 5): b"\x00"}
    assert (await device.read()).application_load_state is LoadState.UNLOADED
    assert _memory_reads(device) == []
