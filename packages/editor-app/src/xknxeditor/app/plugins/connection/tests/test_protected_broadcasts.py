"""Protecting main group 0 (Settings > Connection) keeps group telegrams from its addresses, while
broadcasts, which go to 0/0/0 too, still reach the bus."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.io.knxip_interface import KNXIPInterface
from xknx.telegram import GroupAddress, IndividualAddress, Telegram, apci

import xknxeditor.download.rf_commissioning as rf
from packages.download.tests import rf_secure_support as rf_secure
from xknxeditor.app import settings as app_settings
from xknxeditor.app.cemi_diagnostics import DiagnosticCEMIHandler
from xknxeditor.app.plugins.connection.interface import ObservableKNXIPInterface
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.tests.led_bus import LedBus, no_pauses
from xknxeditor.app.plugins.connection.write_guard import (
    BusWritesBlocked,
    ProtectedRefused,
    check_frame,
    check_telegram,
    checked_telegram,
    protected_patterns,
    protected_reason,
    set_protected,
)

_ENTRIES = ("0/", "0/0/", "0/0/0")
_DEVICE = IndividualAddress("1.1.30")
_SERIAL = bytes.fromhex("00837aa2039c")

_READS: tuple[apci.APCI, ...] = (
    apci.IndividualAddressRead(),
    apci.IndividualAddressSerialRead(serial=_SERIAL),
    apci.DomainAddressRead(),
    apci.SystemNetworkParameterRead(object_type=0, property_id=11, test_info=b"\x01"),
)
_WRITES: tuple[apci.APCI, ...] = (
    apci.IndividualAddressWrite(address=_DEVICE),
    apci.IndividualAddressSerialWrite(address=_DEVICE, serial=_SERIAL),
    apci.DomainAddressWrite(domain_address=bytes(6)),
    apci.DomainAddressSerialNumberWrite(serial=_SERIAL, domain_address=bytes(6)),
)
_GROUP_VALUES: tuple[apci.APCI, ...] = (
    apci.GroupValueRead(),
    apci.GroupValueWrite(DPTBinary(1)),
    apci.GroupValueResponse(DPTBinary(1)),
)


@pytest.fixture(autouse=True)
def _none_afterwards() -> Iterator[None]:
    yield
    set_protected([])


def _telegram(payload: apci.APCI | None, address: str = "0/0/0") -> Telegram:
    return Telegram(destination_address=GroupAddress(address), payload=payload)


def _frame(payload: apci.APCI | None, address: str = "0/0/0") -> CEMIFrame:
    """As read from the wire, like a raw frame of the Monitor or a replay."""
    frame = CEMIFrame(
        code=CEMIMessageCode.L_DATA_REQ,
        data=CEMILData.init_from_telegram(
            _telegram(payload, address), src_addr=IndividualAddress("1.1.250")
        ),
    )
    return CEMIFrame.from_knx(frame.to_knx())


def _secured(tool_access: bool) -> CEMIFrame:
    from xknx.secure.data_secure_asdu import (
        SecureData,
        SecurityAlgorithmIdentifier,
        SecurityALService,
        SecurityControlField,
    )

    return _frame(
        apci.SecureAPDU(
            scf=SecurityControlField(
                tool_access=tool_access,
                algorithm=SecurityAlgorithmIdentifier.CCM_ENCRYPTION,
                system_broadcast=tool_access,
                service=SecurityALService.S_A_DATA,
            ),
            secured_data=SecureData(
                sequence_number_bytes=bytes(6),
                secured_apdu=b"\x01\x02",
                message_authentication_code=bytes(4),
            ),
        )
    )


def _guarded(
    xknx: XKNX, bus: Any, monkeypatch: pytest.MonkeyPatch, blocked: list[bool]
) -> None:
    """Send through the editor's own handler and interface to ``bus``, instead of a gateway."""

    async def send(_self: object, cemi: CEMIFrame) -> None:
        await bus.send_cemi(cemi)

    monkeypatch.setattr(KNXIPInterface, "send_cemi", send)
    xknx.cemi_handler = DiagnosticCEMIHandler(
        xknx, mode="test", target="", writes_blocked=lambda: blocked[0]
    )
    xknx.knxip_interface = ObservableKNXIPInterface(
        xknx, writes_blocked=lambda: blocked[0]
    )


@pytest.mark.parametrize("entry", _ENTRIES)
@pytest.mark.parametrize("payload", _READS + _WRITES, ids=lambda p: type(p).__name__)
def test_a_broadcast_goes_out(entry: str, payload: apci.APCI) -> None:
    set_protected([entry])
    check_telegram(lambda: False, _telegram(payload))
    check_frame(lambda: False, _frame(payload))


@pytest.mark.parametrize("entry", _ENTRIES)
@pytest.mark.parametrize("payload", _GROUP_VALUES, ids=lambda p: type(p).__name__)
def test_a_group_value_to_the_broadcast_address_is_refused(
    entry: str, payload: apci.APCI
) -> None:
    set_protected([entry])
    with pytest.raises(ProtectedRefused, match="0/0/0 is "):
        check_telegram(lambda: False, _telegram(payload))
    with pytest.raises(ProtectedRefused, match="0/0/0 is "):
        check_frame(lambda: False, _frame(payload))


@pytest.mark.parametrize("entry", _ENTRIES)
def test_what_cannot_be_told_is_refused(entry: str) -> None:
    set_protected([entry])
    # Encrypted already, nothing at all, and a service that is never broadcast.
    for frame in (
        _secured(tool_access=False),
        _secured(tool_access=True),
        _frame(apci.MemoryWrite(address=0x60, data=b"\x01")),
    ):
        with pytest.raises(ProtectedRefused):
            check_frame(lambda: False, frame)
    with pytest.raises(ProtectedRefused):
        check_telegram(lambda: False, _telegram(None))
    # The CEMI handler looked into the telegram before it was encrypted.
    with checked_telegram():
        check_frame(lambda: False, _secured(tool_access=True))


@pytest.mark.parametrize("payload", _GROUP_VALUES + _READS + _WRITES)
def test_the_other_addresses_of_the_group_stay_protected(payload: apci.APCI) -> None:
    set_protected(["0/"])
    for address in ("0/0/1", "0/1/5", "0/261", "1", "0/7/255"):
        assert protected_reason(address).endswith("is in the protected group 0/")
        with pytest.raises(ProtectedRefused):
            check_telegram(lambda: False, _telegram(payload, address))
        with pytest.raises(ProtectedRefused):
            check_frame(lambda: False, _frame(payload, address))


def test_block_bus_writes_still_stops_a_broadcast_that_writes() -> None:
    for entries in ([], ["0/"]):
        set_protected(entries)
        for payload in _READS:
            check_telegram(lambda: True, _telegram(payload))
            check_frame(lambda: True, _frame(payload))
        for payload in _WRITES:
            with pytest.raises(BusWritesBlocked, match="Block Bus Writes is on"):
                check_telegram(lambda: True, _telegram(payload))
            with pytest.raises(BusWritesBlocked, match="Block Bus Writes is on"):
                check_frame(lambda: True, _frame(payload))


def test_without_an_entry_for_group_0_everything_goes_to_0_0_0() -> None:
    set_protected(["1/", "7/0/1"])
    for payload in _READS + _WRITES + _GROUP_VALUES:
        check_telegram(lambda: False, _telegram(payload))
        check_frame(lambda: False, _frame(payload))
    check_frame(lambda: False, _secured(tool_access=False))


@pytest.mark.parametrize("entry", _ENTRIES)
def test_a_stored_entry_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    app_settings.save_settings(
        "connection", {"protected_group_addresses": f"{entry} 7/0/"}
    )
    editor_session(MagicMock())
    assert protected_patterns() == [entry, "7/0/"]


@pytest.mark.parametrize("entry", ["", *_ENTRIES])
async def test_the_devices_in_programming_mode_are_found(
    monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    no_pauses(monkeypatch)
    xknx = XKNX()
    bus = LedBus(xknx)
    bus.add(str(_DEVICE)).lit = True
    bus.add("1.1.31")
    _guarded(xknx, bus, monkeypatch, [False])
    set_protected([entry] if entry else [])
    service = ConnectionService()
    service.set_logger(MagicMock())
    service.set_connection(xknx, asyncio.get_running_loop())
    found = service.read_programming_mode_devices(timeout=0.1)
    assert found is not None
    assert await asyncio.wrap_future(found) == [_DEVICE]
    scan = service.scan_programming_mode(timeout=0.1)
    assert scan is not None
    assert [d.address for d in await asyncio.wrap_future(scan)] == [str(_DEVICE)]


class _Recorder:
    """Confirms every frame and keeps it."""

    def __init__(self, xknx: XKNX) -> None:
        self.xknx = xknx
        self.sent: list[CEMILData] = []

    async def send_cemi(self, cemi: CEMIFrame) -> None:
        data = cemi.data
        assert isinstance(data, CEMILData)
        self.sent.append(data)
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )


async def test_the_procedures_and_system_broadcasts_go_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    xknx = XKNX()
    bus = _Recorder(xknx)
    _guarded(xknx, bus, monkeypatch, [False])
    set_protected(["0/"])
    await xknx.management.broadcast.send(apci.IndividualAddressWrite(address=_DEVICE))
    await rf.send_system_broadcast(xknx, apci.IndividualAddressRead())
    await rf.send_system_broadcast(xknx, apci.DomainAddressWrite(bytes(6)))
    assert [type(data.payload) for data in bus.sent] == [
        apci.IndividualAddressWrite,
        apci.IndividualAddressRead,
        apci.DomainAddressWrite,
    ]
    assert [data.flags.system_broadcast for data in bus.sent] == [False, True, True]


@pytest.mark.parametrize("entry", _ENTRIES)
async def test_secured_broadcasts_of_the_editor_go_out(
    monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    xknx, device = rf_secure.secure_rf_bus(
        monkeypatch, rf_secure.TOOL_KEY, [rf_secure.DEVICE, rf_secure.NEW]
    )
    blocked = [False]
    _guarded(xknx, device, monkeypatch, blocked)
    set_protected([entry])
    await rf.secure_addresses_by_serial_number(
        xknx,
        rf_secure.SERIAL,
        rf_secure.NEW,
        rf_secure.device_security(rf_secure.TOOL_KEY),
        domain_address=rf_secure.DOMAIN_ADDRESS,
    )
    assert [type(payload) for payload in device.received] == [
        apci.DomainAddressSerialNumberWrite,
        apci.IndividualAddressSerialWrite,
    ]
    # The same frames sent again as raw ones are refused: nobody can look into them.
    interface = xknx.knxip_interface
    count = len(device.frames)
    for data in list(device.frames):
        with pytest.raises(ProtectedRefused):
            await interface.send_cemi(
                CEMIFrame(code=CEMIMessageCode.L_DATA_REQ, data=data)
            )
    assert len(device.frames) == count
    # Block Bus Writes stops them as before, also the synchronisation.
    blocked[0] = True
    with pytest.raises(BusWritesBlocked, match="Block Bus Writes is on"):
        await rf.secure_addresses_by_serial_number(
            xknx,
            rf_secure.SERIAL,
            rf_secure.NEW,
            rf_secure.device_security(rf_secure.TOOL_KEY),
        )
    assert len(device.frames) == count
