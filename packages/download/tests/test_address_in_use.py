"""A full download gives the address to a new device only when no device uses it yet: one that
is busy, uses another key or fails to answer keeps the address to itself."""

from __future__ import annotations

import asyncio
import functools
import importlib
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from xknx import XKNX
from xknx.exceptions import (
    CommunicationError,
    ConfirmationError,
    ManagementConnectionError,
)
from xknx.management import management
from xknx.telegram import IndividualAddress, Telegram, TelegramDirection, apci, tpci

from xknxeditor.download import commissioning, management_transport, secure_session
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.errors import (
    AddressInUseError,
    AddressUsedByOtherDevice,
    ConnectionDisturbed,
    DeviceBusyError,
    ImageError,
    InterfaceNotConfirming,
    SerialNumberDeclined,
    SerialNumberTakenOver,
)
from xknxeditor.download.mask_check import IncompatibleMaskVersion
from xknxeditor.namespaces.intermediate.ld_ctrl_mem_addr_space_t import (
    LdCtrlMemAddrSpace,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.prod import MasterData

from .wire_audit_support import capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_ADDRESS = IndividualAddress("1.1.5")
_COUPLER = IndividualAddress("1.1.0")
_NEW = IndividualAddress("15.15.255")
_KEY = bytes(range(16))


class _AddressWritten(Exception):
    """An address went out to the device in programming mode: the end of the test."""


@pytest.fixture(autouse=True)
def _short_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.2)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.2)
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_RETRY_DELAY", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_ATTEMPTS", 1)
    monkeypatch.setattr(commissioning, "_PROGRAMMING_MODE_POLL_S", 0.2)
    monkeypatch.setattr(
        commissioning,
        "nm_individual_address_read",
        functools.partial(commissioning.nm_individual_address_read, timeout=0.2),
    )


class _Bus:
    """The real management of xknx on a simulated bus: ``device`` answers what is sent to
    1.1.5, and a device at ``in_programming_mode`` waits for its address."""

    def __init__(
        self,
        device: Callable[[_Bus, Telegram], None] = lambda _bus, _telegram: None,
        in_programming_mode: IndividualAddress = _NEW,
    ) -> None:
        self.xknx = XKNX()
        self.xknx.cemi_handler = AsyncMock(send_telegram=self._send, data_secure=None)
        self._device = device
        self._in_programming_mode = in_programming_mode

    async def _send(self, telegram: Telegram) -> None:
        if isinstance(telegram.payload, apci.IndividualAddressWrite):
            assert telegram.payload.address == _ADDRESS
            raise _AddressWritten
        if isinstance(telegram.payload, apci.IndividualAddressRead):
            self.answer(
                tpci.TDataBroadcast(),
                apci.IndividualAddressResponse(),
                self._in_programming_mode,
            )
        elif telegram.destination_address == _ADDRESS:
            self._device(self, telegram)

    def answer(
        self,
        control: tpci.TPCI,
        payload: apci.APCI | None = None,
        source: IndividualAddress = _ADDRESS,
    ) -> None:
        # Once the frame it answers is sent, as on the bus.
        asyncio.get_running_loop().call_soon(
            self.xknx.management.process,
            Telegram(
                source_address=source,
                destination_address=self.xknx.current_address,
                direction=TelegramDirection.INCOMING,
                tpci=control,
                payload=payload,
            ),
        )


def _acknowledge(bus: _Bus, telegram: Telegram) -> bool:
    if isinstance(telegram.tpci, tpci.TDataConnected):
        bus.answer(tpci.TAck(telegram.tpci.sequence_number))
        return True
    return False


async def _download(bus: _Bus, *, secured: bool = False, **options: object) -> None:
    app, image = capture_application()
    await dl.download(
        bus.xknx,
        _ADDRESS,
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=capture_master())),
        commission=True,
        security=DeviceSecurity(_ADDRESS, _KEY) if secured else None,
        **options,
    )


# The address goes to the new device


@pytest.mark.parametrize("secured", [False, True])
async def test_a_new_device_gets_an_address_nobody_answers_at(secured: bool) -> None:
    with pytest.raises(_AddressWritten):
        await _download(_Bus(), secured=secured)


async def test_a_new_device_gets_an_address_the_interface_reaches_nobody_at() -> None:
    """The interface reports that no device took the connection (a negative L_Data.con)."""

    def not_taken(bus: _Bus, telegram: Telegram) -> None:
        if isinstance(telegram.tpci, tpci.TConnect):
            (connect,) = management_transport._CONFIRMATION_WATCHES[  # pyright: ignore[reportPrivateUsage]
                id(bus.xknx.cemi_handler)
            ]
            connect.negative = True

    with pytest.raises(_AddressWritten):
        await _download(_Bus(not_taken))


async def test_a_coupler_that_disconnects_for_itself_is_no_device_at_the_address() -> (
    None
):
    def coupler(bus: _Bus, telegram: Telegram) -> None:
        if isinstance(telegram.tpci, tpci.TConnect | tpci.TDataConnected):
            bus.answer(tpci.TDisconnect(), source=_COUPLER)

    with pytest.raises(_AddressWritten):
        await _download(_Bus(coupler))


# The address is in use


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("on", [tpci.TConnect, tpci.TDataConnected])
async def test_a_busy_device_keeps_its_address(
    on: type[tpci.TPCI], secured: bool
) -> None:
    def busy(bus: _Bus, telegram: Telegram) -> None:
        if isinstance(telegram.tpci, on):
            bus.answer(tpci.TDisconnect())

    with pytest.raises(DeviceBusyError, match=r"1\.1\.5") as error:
        await _download(_Bus(busy), secured=secured)
    assert error.value.address == _ADDRESS


@pytest.mark.parametrize("not_taken", [False, True])
async def test_a_device_that_took_the_keys_and_then_says_nothing_keeps_its_address(
    monkeypatch: pytest.MonkeyPatch, not_taken: bool
) -> None:
    """It acknowledged them, so it is there: it restarts, or a frame to it got lost."""
    monkeypatch.setattr(secure_session, "_SYNC_ATTEMPTS", 3)
    tries = 0

    def silent(bus: _Bus, telegram: Telegram) -> None:
        nonlocal tries
        if tries == 3:
            if not_taken and isinstance(telegram.tpci, tpci.TConnect):
                (connect,) = management_transport._CONFIRMATION_WATCHES[  # pyright: ignore[reportPrivateUsage]
                    id(bus.xknx.cemi_handler)
                ]
                connect.negative = True
        elif _acknowledge(bus, telegram):
            tries += 1
            # The end of its connection timeout.
            bus.answer(tpci.TDisconnect())

    with pytest.raises(AddressUsedByOtherDevice, match="none of the known keys"):
        await _download(_Bus(silent), secured=True)
    assert tries == 3


async def test_a_device_that_answered_to_its_key_and_then_says_nothing_keeps_its_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def answered(_manager: object) -> None:
        pass

    monkeypatch.setattr(
        secure_session.SecureConnectionManager, "_synchronize", answered
    )
    with pytest.raises(AddressUsedByOtherDevice, match="no ACK"):
        await _download(_Bus(), secured=True)


async def test_a_secured_device_that_ends_the_connection_in_the_clear_is_not_busy() -> (
    None
):
    """It acknowledges what it does not answer. A busy one does not."""

    def refuses(bus: _Bus, telegram: Telegram) -> None:
        if _acknowledge(bus, telegram):
            bus.answer(tpci.TDisconnect())

    with pytest.raises(AddressUsedByOtherDevice, match="none of the known keys"):
        await _download(_Bus(refuses), secured=True)
    with pytest.raises(AddressUsedByOtherDevice, match="disconnected by the peer"):
        await _download(_Bus(refuses))


def _other_key(bus: _Bus, telegram: Telegram) -> None:
    """A device that does not know the key, but tells its mask in the clear."""
    if _acknowledge(bus, telegram) and type(telegram.payload) is (
        apci.DeviceDescriptorRead
    ):
        bus.answer(
            tpci.TDataConnected(0),
            apci.DeviceDescriptorResponse(descriptor=0, value=0x07B0),
        )


@pytest.mark.parametrize("answer", [False, True])
async def test_a_secured_replacement_in_programming_mode_is_asked_about_first(
    monkeypatch: pytest.MonkeyPatch, answer: bool
) -> None:
    """Nobody is at the address, and the download is not told to go by serial number."""
    found, stored = bytes.fromhex("00FA12345678"), bytes.fromhex("00FA0A0B0C0D")
    asked: list[tuple[bytes, bytes]] = []

    async def confirm(*numbers: bytes) -> bool:
        asked.append(numbers)  # type: ignore[arg-type]
        return answer

    async def tell(*_: object, **__: object) -> dict[bytes, IndividualAddress]:
        return {found: _NEW}

    monkeypatch.setattr(commissioning, "serial_numbers_in_programming_mode", tell)
    with pytest.raises(SerialNumberTakenOver if answer else SerialNumberDeclined):
        await _download(
            _Bus(),
            secured=True,
            project_serial_number=stored,
            confirm_serial_number=confirm,
        )
    assert asked == [(found, stored)]
    # In the clear the button alone says which device is meant.
    with pytest.raises(_AddressWritten):
        await _download(
            _Bus(), project_serial_number=stored, confirm_serial_number=confirm
        )
    assert len(asked) == 1


async def test_a_device_with_another_key_keeps_its_address() -> None:
    with pytest.raises(AddressUsedByOtherDevice, match="none of the known keys") as e:
        await _download(_Bus(_other_key), secured=True)
    assert e.value.address == _ADDRESS


async def test_the_device_with_another_key_that_is_in_programming_mode_is_programmed() -> (
    None
):
    """A replacement that has the address already: nobody else can get it."""
    with pytest.raises(_AddressWritten):
        await _download(_Bus(_other_key, in_programming_mode=_ADDRESS), secured=True)


def _other_device(
    serial: bytes, mask: int = 0x07B0
) -> Callable[[_Bus, Telegram], None]:
    """A device that does not know the key, but tells its mask and ``serial`` in the clear."""

    def respond(bus: _Bus, telegram: Telegram) -> None:
        if not _acknowledge(bus, telegram):
            return
        payload = telegram.payload
        if type(payload) is apci.DeviceDescriptorRead:
            bus.answer(
                tpci.TDataConnected(0),
                apci.DeviceDescriptorResponse(descriptor=0, value=mask),
            )
        elif isinstance(payload, apci.PropertyValueRead):
            bus.answer(
                tpci.TDataConnected(0),
                apci.PropertyValueResponse(
                    object_index=payload.object_index,
                    property_id=payload.property_id,
                    count=1,
                    start_index=1,
                    data=serial,
                ),
            )

    return respond


@pytest.mark.parametrize("in_programming_mode", [_NEW, _ADDRESS])
@pytest.mark.parametrize("answer", [False, True])
async def test_a_replacement_with_a_key_of_its_own_can_be_taken_over(
    answer: bool, in_programming_mode: IndividualAddress
) -> None:
    """It has the address already, and the project still the key of the device before."""
    asked: list[tuple[bytes, bytes]] = []

    async def confirm(found: bytes, stored: bytes) -> bool:
        asked.append((found, stored))
        return answer

    found, stored = bytes.fromhex("00FA12345678"), bytes.fromhex("00FA0A0B0C0D")
    with pytest.raises(
        SerialNumberTakenOver if answer else SerialNumberDeclined
    ) as error:
        await _download(
            _Bus(_other_device(found), in_programming_mode),
            secured=True,
            project_serial_number=stored,
            confirm_other_device=confirm,
        )
    assert asked == [(found, stored)]
    if isinstance(error.value, SerialNumberTakenOver):
        assert error.value.serial_number == found
        assert error.value.has_address
        # The project's key did not open it.
        assert error.value.key is None


async def test_the_projects_own_device_with_another_key_is_not_asked_about() -> None:
    async def confirm(_found: bytes, _stored: bytes) -> bool:
        raise AssertionError("nothing to ask")

    serial = bytes.fromhex("00FA12345678")
    with pytest.raises(AddressUsedByOtherDevice, match="none of the known keys"):
        await _download(
            _Bus(_other_device(serial)),
            secured=True,
            project_serial_number=serial,
            confirm_other_device=confirm,
        )


async def test_a_device_of_another_type_with_another_key_is_refused() -> None:
    async def confirm(_found: bytes, _stored: bytes) -> bool:
        raise AssertionError("nothing to ask")

    with pytest.raises(IncompatibleMaskVersion):
        await _download(
            _Bus(_other_device(bytes.fromhex("00FA12345678"), 0x0701)),
            secured=True,
            project_serial_number=bytes.fromhex("00FA0A0B0C0D"),
            confirm_other_device=confirm,
        )


@pytest.mark.parametrize("secured", [False, True])
async def test_a_device_that_only_acknowledges_keeps_its_address(secured: bool) -> None:
    with pytest.raises(AddressUsedByOtherDevice):
        await _download(
            _Bus(lambda bus, sent: _acknowledge(bus, sent) and None), secured=secured
        )


async def test_a_device_that_refuses_every_frame_keeps_its_address() -> None:
    def refuse(bus: _Bus, telegram: Telegram) -> None:
        if isinstance(telegram.tpci, tpci.TDataConnected):
            bus.answer(tpci.TNak(telegram.tpci.sequence_number))

    with pytest.raises(ConnectionDisturbed, match="repeated NAK"):
        await _download(_Bus(refuse))


# Nothing is known about the address


@pytest.mark.parametrize("on", [tpci.TConnect, tpci.TDataConnected])
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (ConfirmationError("no L_Data.con"), InterfaceNotConfirming),
        (CommunicationError("tunnel lost"), ManagementConnectionError),
    ],
)
async def test_a_broken_connection_says_nothing_about_the_address(
    on: type[tpci.TPCI], failure: Exception, expected: type[Exception]
) -> None:
    def broken(_bus: _Bus, telegram: Telegram) -> None:
        if isinstance(telegram.tpci, on):
            raise failure

    with pytest.raises(expected) as error:
        await _download(_Bus(broken))
    assert not isinstance(error.value, AddressInUseError)


# A procedure that cannot run


async def test_a_procedure_that_cannot_run_gives_no_address() -> None:
    """The coupler's filter table is missing: found before the address is written."""
    app, image = capture_application(
        LdCtrlWriteMem(
            address_space=LdCtrlMemAddrSpace.LC_FILTER, address=0, size=8, verify=False
        )
    )
    with pytest.raises(ImageError, match="no filter table"):
        await dl.download(
            _Bus().xknx,
            _ADDRESS,
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=capture_master())),
            commission=True,
        )
