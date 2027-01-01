"""What the copy of xknx.io.server needs and xknx 4.1.1 lacks (``xknx_server.compat``), as the
xknx fork tests it: the raw send and receive of the cEMI handler and how it is put in place, the
frame fixes of ``xknx.knxip`` and the cEMI additions for KNX RF."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from xknx import XKNX
from xknx.cemi import cemi_handler
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.cemi_handler import CEMIHandler
from xknx.cemi.const import CEMIMessageCode
from xknx.dpt import DPTArray, DPTBinary
from xknx.exceptions import (
    ConfirmationError,
    CouldNotParseCEMI,
    CouldNotParseKNXIP,
    IncompleteKNXIPFrame,
)
from xknx.knxip import (
    HPAI,
    ConnectResponseData,
    DIBTunnelingInfo,
    ErrorCode,
    KNXIPFrame,
    SearchRequestExtended,
    SearchRequestParameterType,
    TunnellingFeatureType,
)
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite, ReturnCode

from xknxeditor.app.cemi_diagnostics import DiagnosticCEMIHandler
from xknxeditor.app.plugins.connection.xknx_server import compat
from xknxeditor.app.plugins.connection.xknx_server.compat import (
    CEMIHandlerWithHooks,
    hooked_cemi_handler,
    usb_interface_info,
)
from xknxeditor.download.timeouts import bus_timeouts, set_bus_timeouts

RAW_GROUP_WRITE = bytes.fromhex("2900bce0110a0a03010081")
REQUEST = bytes.fromhex("1100bce0110a0a03010081")
CONFIRMATION = bytes.fromhex("2e00bce0110a0a03010081")


def _xknx() -> tuple[XKNX, CEMIHandlerWithHooks]:
    xknx = XKNX()
    xknx.knxip_interface = AsyncMock()
    return xknx, hooked_cemi_handler(xknx)


async def test_send_cemi_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    """send_cemi_frame returns the raw L_Data.con, which the callbacks don't get."""
    monkeypatch.setattr(cemi_handler, "REQUEST_TO_CONFIRMATION_TIMEOUT", 0.05)
    xknx, handler = _xknx()
    received = MagicMock(return_value=None)
    handler.register_cemi_received_cb(received)
    request = CEMIFrame.from_knx(REQUEST)

    task = asyncio.create_task(handler.send_cemi_frame(request))
    await asyncio.sleep(0)
    cast(Any, xknx.knxip_interface).send_cemi.assert_called_once_with(request)
    # an indication meanwhile is no confirmation
    handler.handle_raw_cemi(RAW_GROUP_WRITE)
    received.assert_called_once_with(RAW_GROUP_WRITE)
    assert not task.done()
    handler.handle_raw_cemi(CONFIRMATION)
    assert await task == CONFIRMATION
    assert received.call_count == 1
    # the confirmation of a telegram xknx sends goes to the callbacks
    handler.handle_raw_cemi(CONFIRMATION)
    received.assert_called_with(CONFIRMATION)

    with pytest.raises(ConfirmationError):
        await handler.send_cemi_frame(request)


async def test_the_confirmation_timeout_set_applies_at_once() -> None:
    """A frame of a client that the bus never confirms waits as long as it is set by then, also
    when the setting changes while the server runs."""
    _, handler = _xknx()
    request = CEMIFrame.from_knx(REQUEST)
    timeouts = bus_timeouts()
    try:
        set_bus_timeouts(replace(timeouts, confirmation=0.05))
        async with asyncio.timeout(2):  # below the default of 3 s
            with pytest.raises(ConfirmationError):
                await handler.send_cemi_frame(request)
        set_bus_timeouts(replace(timeouts, confirmation=60))
        task = asyncio.create_task(handler.send_cemi_frame(request))
        await asyncio.sleep(0.2)
        assert not task.done()
        handler.handle_raw_cemi(CONFIRMATION)
        assert await task == CONFIRMATION
    finally:
        set_bus_timeouts(timeouts)


async def test_sends_share_the_lock_of_send_telegram(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A raw frame waits until the telegram sent before it is confirmed (and vice versa)."""
    xknx, handler = _xknx()
    sent: list[str] = []

    async def send_cemi(cemi: CEMIFrame) -> None:
        sent.append(cemi.to_knx().hex())

    cast(Any, xknx.knxip_interface).send_cemi = send_cemi
    telegram = asyncio.create_task(
        handler.send_telegram(
            Telegram(
                destination_address=GroupAddress("1/2/3"),
                payload=GroupValueWrite(DPTBinary(1)),
            )
        )
    )
    await asyncio.sleep(0)
    raw = asyncio.create_task(handler.send_cemi_frame(CEMIFrame.from_knx(REQUEST)))
    await asyncio.sleep(0.01)
    # the raw frame waits for the telegram's confirmation
    assert len(sent) == 1
    handler.handle_raw_cemi(bytes.fromhex("2e") + bytes.fromhex(sent[0])[1:])
    await telegram
    await asyncio.sleep(0.01)
    assert len(sent) == 2 and sent[1] == REQUEST.hex()
    handler.handle_raw_cemi(CONFIRMATION)
    assert await raw == CONFIRMATION


async def test_cemi_received_callbacks() -> None:
    """Registering and unregistering callbacks; an error in one is logged."""
    _, handler = _xknx()
    failing = MagicMock(side_effect=RuntimeError("bug"))
    received = MagicMock(return_value=None)
    unregister = handler.register_cemi_received_cb(failing)
    handler.register_cemi_received_cb(received)
    with patch("logging.Logger.exception") as mock_exception:
        handler.handle_raw_cemi(RAW_GROUP_WRITE)
    mock_exception.assert_called_once()
    received.assert_called_once_with(RAW_GROUP_WRITE)
    # unparsable frames are passed on as well
    handler.handle_raw_cemi(b"\x00")
    received.assert_called_with(b"\x00")

    unregister()
    unregister()
    handler.unregister_cemi_received_cb(received)
    handler.handle_raw_cemi(RAW_GROUP_WRITE)
    assert failing.call_count == 2
    assert received.call_count == 2


async def test_cemi_received_callback_observes_only() -> None:
    """A callback returning True doesn't take the frame from xknx or later callbacks."""
    xknx, handler = _xknx()
    first = MagicMock(return_value=True)
    later = MagicMock(return_value=None)
    handler.register_cemi_received_cb(first)
    handler.register_cemi_received_cb(later)
    handler.handle_raw_cemi(RAW_GROUP_WRITE)
    first.assert_called_once_with(RAW_GROUP_WRITE)
    later.assert_called_once_with(RAW_GROUP_WRITE)
    assert not xknx.telegrams.empty()


async def test_cemi_consumer_takes_a_frame() -> None:
    """A frame the private consumer takes is not handled, but observed."""
    xknx, handler = _xknx()
    observer = MagicMock(return_value=None)
    consumer = MagicMock(return_value=True)
    failing = MagicMock(side_effect=RuntimeError("bug"))
    handler.register_cemi_received_cb(observer)
    unregister_failing = handler._register_cemi_consumer(failing)
    unregister = handler._register_cemi_consumer(consumer)
    with patch("logging.Logger.exception") as mock_exception:
        handler.handle_raw_cemi(RAW_GROUP_WRITE)
    mock_exception.assert_called_once()
    observer.assert_called_once_with(RAW_GROUP_WRITE)
    consumer.assert_called_once_with(RAW_GROUP_WRITE)
    assert xknx.telegrams.empty()

    consumer.return_value = False
    handler.handle_raw_cemi(RAW_GROUP_WRITE)
    assert not xknx.telegrams.empty()
    xknx.telegrams.get_nowait()

    unregister_failing()
    unregister()
    unregister()
    consumer.return_value = True
    handler.handle_raw_cemi(RAW_GROUP_WRITE)
    assert consumer.call_count == 2
    assert not xknx.telegrams.empty()


def test_put_in_place_of_a_plain_handler() -> None:
    xknx = XKNX()
    plain = xknx.cemi_handler
    assert type(plain) is CEMIHandler
    plain.data_secure = cast(Any, "keys")
    hooked = hooked_cemi_handler(xknx)
    assert xknx.cemi_handler is hooked and hooked is not plain
    assert hooked.data_secure == "keys"
    # once
    assert hooked_cemi_handler(xknx) is hooked


def test_the_editors_handler_has_them() -> None:
    xknx = XKNX()
    diagnostic = DiagnosticCEMIHandler(xknx, mode="usb", target="x")
    xknx.cemi_handler = diagnostic
    assert hooked_cemi_handler(xknx) is diagnostic

    class Other(CEMIHandler):
        __slots__ = ()

    xknx.cemi_handler = Other(xknx)
    with pytest.raises(TypeError, match="no raw send and receive"):
        hooked_cemi_handler(xknx)


def test_usb_interface_info() -> None:
    xknx = XKNX()
    assert usb_interface_info(xknx) is None
    info = object()
    xknx.knxip_interface = cast(Any, SimpleNamespace(usb_info=lambda: info))
    assert usb_interface_info(xknx) is info


# the frame fixes of xknx #2042 the server sends and receives, as the xknx fork tests them


def test_connect_response_refusal() -> None:
    """A refusal is 8 octets: communication channel and status only."""
    raw = bytes.fromhex("06 10 02 06 00 08 00 22")
    refusal = compat.ConnectResponse(status_code=ErrorCode.E_CONNECTION_TYPE)
    assert refusal.calculated_length() == 2
    assert KNXIPFrame.init_from_body(refusal).to_knx() == raw
    # a successful one carries the data endpoint and the CRD
    accepted = compat.ConnectResponse(
        communication_channel=1,
        data_endpoint=HPAI("192.168.42.1", 33941),
        crd=ConnectResponseData(individual_address=IndividualAddress("1.2.3")),
    )
    assert KNXIPFrame.init_from_body(accepted).to_knx() == bytes.fromhex(
        "06 10 02 06 00 14 01 00 08 01 c0 a8 2a 01 84 95 04 04 12 03"
    )


def test_tunneling_slot_status_reserved_bits() -> None:
    """The reserved bits 15 to 3 are sent as 1, and ignored when parsed."""
    dib = DIBTunnelingInfo(
        slots={
            IndividualAddress("4.0.1"): compat.tunneling_slot_status(
                usable=True, authorized=False, free=True
            ),
            IndividualAddress("4.0.2"): compat.tunneling_slot_status(
                usable=True, authorized=True, free=False
            ),
        }
    )
    dib.max_apdu_length = 248
    assert dib.to_knx() == bytes.fromhex("0c07 00f8 4001 fffd 4002 fffe")
    reparsed = DIBTunnelingInfo()
    reparsed.from_knx(dib.to_knx())
    assert reparsed.slots == dib.slots


@pytest.mark.parametrize("mandatory", [False, True])
def test_srp_unknown_type(mandatory: bool) -> None:
    """An unknown type code is kept as int, with its data."""
    raw = bytes((0x04, mandatory << 7 | 0x7F, 0xAB, 0xCD))
    srp = compat.SRP.from_knx(raw)
    assert srp.type == 0x7F
    assert srp.type_code == 0x7F
    assert srp.mandatory is mandatory
    assert srp.data == bytes.fromhex("abcd")
    assert len(srp) == 4
    assert bytes(srp) == raw


def test_srp_known_type() -> None:
    """A known type code is the enum, as in xknx 4.1.1."""
    srp = compat.SRP.from_knx(bytes.fromhex("0281"))
    assert srp.type is SearchRequestParameterType.SELECT_BY_PROGRAMMING_MODE
    assert srp.type_code == 0x01
    assert bytes(compat.SRP(SearchRequestParameterType.SELECT_BY_PROGRAMMING_MODE)) == (
        bytes.fromhex("0281")
    )


def test_search_request_extended_with_an_unknown_srp() -> None:
    """A SEARCH_REQUEST_EXTENDED with an unknown SRP is parsed, the rest as xknx 4.1.1 does."""
    endpoint = HPAI("192.168.42.1", 33941).to_knx()
    raw = bytes.fromhex("0610 020b 0014") + endpoint + bytes.fromhex("047f abcd 0281")
    with pytest.raises(CouldNotParseKNXIP):
        KNXIPFrame.from_knx(raw)
    frame, rest = compat.knxip_frame_from_knx(raw + b"\x06")
    assert rest == b"\x06"
    assert isinstance(frame.body, SearchRequestExtended)
    assert [(srp.type, srp.data) for srp in frame.body.srps] == [
        (0x7F, b"\xab\xcd"),
        (SearchRequestParameterType.SELECT_BY_PROGRAMMING_MODE, b""),
    ]
    with pytest.raises(IncompleteKNXIPFrame):
        compat.knxip_frame_from_knx(raw[:-1])
    # an SRP longer than the frame
    with pytest.raises(CouldNotParseKNXIP):
        compat.knxip_frame_from_knx(
            bytes.fromhex("0610 020b 0010") + endpoint + bytes.fromhex("0802")
        )
    # any other frame as xknx 4.1.1 parses it
    search = bytes.fromhex("0610 0201 000e") + endpoint
    frame, _ = compat.knxip_frame_from_knx(search)
    assert frame == KNXIPFrame.from_knx(search)[0]


def test_tunnelling_feature_response_unknown_feature() -> None:
    """A server's E_ADDRESS_VOID response to an unknown feature carries its id and no value."""
    response = compat.TunnellingFeatureResponse(
        communication_channel_id=1,
        sequence_counter=23,
        feature_type=0x55,
        return_code=ReturnCode.E_ADDRESS_VOID,
    )
    assert response.feature_id == 0x55
    assert KNXIPFrame.init_from_body(response).to_knx() == bytes.fromhex(
        "06 10 04 23 00 0c 04 01 17 00 55 fd"
    )
    known = compat.TunnellingFeatureResponse(
        feature_type=TunnellingFeatureType.MANUFACTURER_CODE, data=b"\x00\xfa"
    )
    assert known.feature_id == TunnellingFeatureType.MANUFACTURER_CODE.value
    assert known.to_knx() == bytes.fromhex("04 01 00 00 04 00 00 fa")


# the cEMI additions of xknx #2043, as the xknx fork tests them

RF_INFO = bytes.fromhex("0208 32 00fa12345678 03")
# a group write 1/2/3 from 1.1.5 mapped from KNX RF: the NPDU length 'L' void (00h)
RF_IND = bytes.fromhex("290a") + RF_INFO + bytes.fromhex("3ce011050a0300 0081")


def test_cemi_info_items() -> None:
    assert not compat.CEMIInfo().items()
    assert compat.CEMIInfo(bytes.fromhex("030100") + RF_INFO).items() == [
        (0x03, b"\x00"),
        (0x02, RF_INFO[2:]),
    ]
    assert compat.CEMIInfo(bytes.fromhex("0400")).items() == [(0x04, b"")]


@pytest.mark.parametrize("raw", ["02", "03010002", "020832"])
def test_cemi_info_malformed(raw: str) -> None:
    with pytest.raises(CouldNotParseCEMI):
        compat.CEMIInfo(bytes.fromhex(raw)).items()


def test_rf_frame_with_void_length() -> None:
    """The NPDU length is taken from the frame when 'L' is void and it has RF medium information."""
    with pytest.raises(CouldNotParseCEMI):
        CEMIFrame.from_knx(RF_IND)
    cemi = compat.CEMIFrame.from_knx(RF_IND)
    assert cemi.code is CEMIMessageCode.L_DATA_IND
    assert isinstance(cemi.data, CEMILData)
    assert cemi.data.src_addr == IndividualAddress("1.1.5")
    assert cemi.data.dst_addr == GroupAddress("1/2/3")
    assert cemi.data.payload == GroupValueWrite(DPTBinary(1))
    # a longer payload, and the real length kept working
    longer = compat.CEMIFrame.from_knx(
        bytes.fromhex("290a") + RF_INFO + bytes.fromhex("3ce011050a0300 0080 1234")
    )
    assert isinstance(longer.data, CEMILData)
    assert longer.data.payload == GroupValueWrite(DPTArray((0x12, 0x34)))
    real = compat.CEMIFrame.from_knx(
        bytes.fromhex("290a") + RF_INFO + bytes.fromhex("bce011050a0301 0081")
    )
    assert isinstance(real.data, CEMILData)
    # other frames as xknx 4.1.1 parses them
    assert compat.CEMIFrame.from_knx(RAW_GROUP_WRITE) == CEMIFrame.from_knx(
        RAW_GROUP_WRITE
    )


def test_void_length_needs_rf() -> None:
    """A frame without RF medium information still needs the NPDU length."""
    with pytest.raises(CouldNotParseCEMI):
        compat.CEMIFrame.from_knx(bytes.fromhex("2900 3ce011050a0300 0081"))
    # a malformed additional information is no RF medium information
    with pytest.raises(CouldNotParseCEMI):
        compat.CEMIFrame.from_knx(bytes.fromhex("2901 02 3ce011050a0300 0081"))
    # nor an L_Data header without TPDU
    with pytest.raises(CouldNotParseCEMI):
        compat.CEMIFrame.from_knx(
            bytes.fromhex("290a") + RF_INFO + bytes.fromhex("3ce011050a0300")
        )
