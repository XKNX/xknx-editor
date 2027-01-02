"""The raw frame log (``--log-frames``) shows every frame, but no key: it is attached to public
reports."""

from __future__ import annotations

import io
import logging
import sys
from collections.abc import Iterator

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTArray
from xknx.knxip import (
    KNXIPFrame,
    RoutingIndication,
    SecureWrapper,
    SessionAuthenticate,
    SessionRequest,
    SessionResponse,
    TimerNotify,
    TunnellingRequest,
)
from xknx.knxip.body import KNXIPBody
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    GroupValueWrite,
    MemoryWrite,
    PropertyExtValueWriteCon,
    PropertyValueWrite,
)
from xknx.telegram.tpci import TDataConnected

from xknxeditor.app import frame_log, log_file
from xknxeditor.app.frame_log import FrameLogKeys
from xknxeditor.app.log_file import session_log, set_session_log
from xknxeditor.app.plugins.connection.xknx_usb.const import EMIID, ProtocolID
from xknxeditor.app.plugins.connection.xknx_usb.emi import l_data_req_from_cemi
from xknxeditor.app.plugins.connection.xknx_usb.frame import USBTransferFrame
from xknxeditor.app.plugins.logger.service import LogService, log_text
from xknxeditor.download.ip_secure import (
    PID_BACKBONE_KEY,
    PID_DEVICE_AUTHENTICATION_CODE,
    PID_PASSWORD_HASHES,
)
from xknxeditor.download.secure_config import PID_GRP_KEY_TABLE, PID_TOOL_KEY

# pyright: reportPrivateUsage=false

KEY = bytes.fromhex("A1B2C3D4E5F60718293A4B5C6D7E8F90")
ACCESS_KEY = bytes.fromhex("5EC3A7D9")
MAC = bytes.fromhex("C0C1C2C3C4C5C6C7C8C9CACBCCCDCECF")
TCP = "Received via tcp: "
SENT, RECEIVED = "Sending to USB: ", "Received from USB: "


def _cemi(payload: APCI, *, group: bool = False) -> bytes:
    telegram = (
        Telegram(GroupAddress("1/2/3"), payload=payload)
        if group
        else Telegram(
            IndividualAddress("1.1.7"),
            payload=payload,
            tpci=TDataConnected(sequence_number=0),
        )
    )
    data = CEMILData.init_from_telegram(telegram, src_addr=IndividualAddress("1.1.5"))
    return CEMIFrame(code=CEMIMessageCode.L_DATA_REQ, data=data).to_knx()


def _property(property_id: int, data: bytes) -> bytes:
    return _cemi(
        PropertyValueWrite(
            object_index=5, property_id=property_id, count=1, start_index=1, data=data
        )
    )


def _packet(body: KNXIPBody) -> bytes:
    return KNXIPFrame.init_from_body(body).to_knx()


def _tunnel(raw_cemi: bytes) -> bytes:
    return _packet(TunnellingRequest(communication_channel_id=7, raw_cemi=raw_cemi))


def _management(raw_cemi: bytes) -> bytes:
    """A device configuration request, whose body is built like a tunnelling request's."""
    packet = _tunnel(raw_cemi)
    return packet[:2] + b"\x03\x10" + packet[4:]


def _zeroed(raw: bytes, *secrets: bytes) -> bytes:
    for secret in secrets:
        assert secret in raw
        raw = raw.replace(secret, bytes(len(secret)))
    return raw


def _shown(keys: FrameLogKeys, prefix: str, raw: bytes) -> str:
    message = keys.without_keys(prefix + raw.hex())
    assert message.startswith(prefix)
    return message.removeprefix(prefix)


AUTHORIZE = _cemi(AuthorizeRequest(key=int.from_bytes(ACCESS_KEY)))
TOOL_KEY = _property(PID_TOOL_KEY, KEY)
GROUP_KEYS = _cemi(
    PropertyExtValueWriteCon(
        interface_object_type=17,
        object_instance=1,
        property_id=PID_GRP_KEY_TABLE,
        nr_of_elem=3,
        start_index=1,
        data=b"".join(bytes((0x0A, n)) + KEY for n in range(3)),
    )
)

SECRETS = {
    "access key": (_tunnel(AUTHORIZE), ACCESS_KEY),
    "tool key": (_tunnel(TOOL_KEY), KEY),
    "group keys": (_tunnel(GROUP_KEYS), KEY),
    "password hash": (_tunnel(_property(PID_PASSWORD_HASHES, KEY)), KEY),
    "authentication code": (
        _tunnel(_property(PID_DEVICE_AUTHENTICATION_CODE, KEY)),
        KEY,
    ),
    "backbone key": (_tunnel(_property(PID_BACKBONE_KEY, KEY)), KEY),
    "routing": (_packet(RoutingIndication(raw_cemi=TOOL_KEY)), KEY),
    "local write": (
        _management(bytes.fromhex("F6 000B 01 5D 1001") + KEY),
        KEY,
    ),
    "local read": (_management(bytes.fromhex("FB 000B 01 5B 1001") + KEY), KEY),
    "local function": (_management(bytes.fromhex("FA 0011 01 38 00") + KEY), KEY),
    "session response": (
        _packet(
            SessionResponse(
                secure_session_id=5,
                ecdh_server_public_key=bytes(range(32)),
                message_authentication_code=MAC,
            )
        ),
        MAC,
    ),
    "session authenticate": (
        _packet(SessionAuthenticate(user_id=3, message_authentication_code=MAC)),
        MAC,
    ),
    "secure wrapper": (
        _packet(
            SecureWrapper(
                secure_session_id=5,
                sequence_information=bytes.fromhex("000000000102"),
                encrypted_data=bytes(range(1, 21)),
                message_authentication_code=MAC,
            )
        ),
        MAC,
    ),
    "timer notify": (
        _packet(TimerNotify(timer_value=7, message_authentication_code=MAC)),
        MAC,
    ),
}


@pytest.mark.parametrize("name", SECRETS)
def test_a_packet_keeps_everything_but_the_secret(name: str) -> None:
    raw, secret = SECRETS[name]
    clean = _zeroed(raw, secret).hex()
    for prefix in (
        TCP,
        "Received from ('192.0.2.1', 3671): ",
        "Received from ('fe80::1', 3671, 0, 0): ",
        "Incomplete KNX/IP frame. Waiting for rest: ",
    ):
        assert _shown(FrameLogKeys(), prefix, raw) == clean


REGULAR = {
    "group value": _tunnel(_cemi(GroupValueWrite(DPTArray(KEY[:14])), group=True)),
    "memory write": _tunnel(_cemi(MemoryWrite(address=0x4000, count=8, data=KEY[:8]))),
    "other property": _tunnel(_property(78, KEY)),
    "free access": _tunnel(_cemi(AuthorizeRequest(key=0xFFFFFFFF))),
    "local other property": _management(bytes.fromhex("F6 000B 01 4C 1001") + KEY),
    "local error": _management(bytes.fromhex("F5 000B 01 5D 0001 05")),
    "session request": _packet(SessionRequest(ecdh_client_public_key=KEY * 2)),
    "unknown service": bytes.fromhex("0610 0999 0016") + KEY,
}


@pytest.mark.parametrize("name", REGULAR)
def test_a_regular_packet_is_logged_as_it_is(name: str) -> None:
    raw = REGULAR[name]
    keys = FrameLogKeys()
    assert _shown(keys, TCP, raw) == raw.hex()
    assert _shown(keys, "Received from ('192.0.2.1', 3671): ", raw) == raw.hex()


@pytest.mark.parametrize("name", ["access key", "tool key", "group keys"])
def test_a_packet_split_anywhere_over_two_chunks(name: str) -> None:
    raw, secret = SECRETS[name]
    raw = REGULAR["group value"] + raw + REGULAR["memory write"]
    clean = _zeroed(raw, secret).hex()
    for cut in range(1, len(raw)):
        keys = FrameLogKeys()
        first = _shown(keys, TCP, raw[:cut])
        waiting = raw[len(REGULAR["group value"]) : cut]
        if waiting:
            text = "Incomplete KNX/IP frame. Waiting for rest: "
            assert _shown(keys, text, waiting) in clean
        assert first + _shown(keys, TCP, raw[cut:]) == clean, cut
        # The connection goes on as if nothing was split.
        assert _shown(keys, TCP, raw) == clean


def test_a_packet_that_comes_octet_by_octet() -> None:
    raw, secret = SECRETS["group keys"]
    keys = FrameLogKeys()
    shown = "".join(_shown(keys, TCP, raw[i : i + 1]) for i in range(len(raw)))
    assert shown == _zeroed(raw, secret).hex()


def test_the_chunks_of_two_connections_at_once() -> None:
    """Nothing tells which one a chunk is from: the key is not shown in any case."""
    keys = FrameLogKeys()
    key, other = SECRETS["tool key"][0], REGULAR["group value"]
    split = key.index(KEY) + 4
    texts = [
        _shown(keys, TCP, chunk)
        for chunk in (key[:split], other[:12], key[split:], other[12:], key)
    ]
    for part in (KEY[:4], KEY[4:], KEY):
        assert part.hex() not in "|".join(texts)


def test_octets_that_are_no_packet() -> None:
    keys = FrameLogKeys()
    assert _shown(keys, TCP, KEY) == KEY.hex()  # not the rest of one
    assert _shown(keys, TCP, SECRETS["tool key"][0][:-4])
    # What cannot be its rest either could still hold a key.
    assert _shown(keys, TCP, KEY) == "<16 octets>"
    too_small = bytes.fromhex("0610 0420 0002") + KEY
    assert _shown(FrameLogKeys(), "Received from ('::1', 1): ", too_small) == (
        too_small.hex()
    )


def _reports(body: bytes, emi: EMIID = EMIID.CEMI) -> list[bytes]:
    return USBTransferFrame(ProtocolID.KNX_TUNNEL, emi, body).to_reports()


@pytest.mark.parametrize("prefix", [SENT, RECEIVED])
@pytest.mark.parametrize(
    ("raw", "secret"), [(AUTHORIZE, ACCESS_KEY), (TOOL_KEY, KEY), (GROUP_KEYS, KEY)]
)
def test_the_reports_of_a_usb_interface(prefix: str, raw: bytes, secret: bytes) -> None:
    keys = FrameLogKeys()
    reports = _reports(raw)
    expected = _reports(_zeroed(raw, secret))
    assert reports != expected
    for _ in range(2):
        assert [_shown(keys, prefix, r) for r in reports] == [r.hex() for r in expected]


def test_reports_sent_and_received_at_once() -> None:
    keys = FrameLogKeys()
    reports, expected = _reports(GROUP_KEYS), _reports(_zeroed(GROUP_KEYS, KEY))
    assert len(reports) == 2
    for report, clean in zip(reports, expected, strict=True):
        assert _shown(keys, SENT, report) == clean.hex()
        assert _shown(keys, RECEIVED, report) == clean.hex()


def test_a_report_whose_begin_is_not_known() -> None:
    keys = FrameLogKeys()
    _first, last = _reports(GROUP_KEYS)
    assert _shown(keys, RECEIVED, last) == last[:3].hex() + "<61 octets>"
    foreign = b"\x02" + _reports(TOOL_KEY)[0][1:]
    assert _shown(keys, RECEIVED, foreign) == foreign[:3].hex() + "<61 octets>"


def test_the_transport_layer_of_a_usb_interface() -> None:
    """Its messages have an L_Data frame's octets, without the addresses."""
    for code in (0x41, 0x4A, 0x89, 0x94):
        raw = bytes((code, 0)) + bytes(6) + TOOL_KEY[8:]
        (report,) = _reports(raw)
        (clean,) = _reports(_zeroed(raw, KEY))
        assert _shown(FrameLogKeys(), SENT, report) == clean.hex()


@pytest.mark.parametrize("emi", [EMIID.EMI1, EMIID.EMI2])
def test_an_interface_without_cemi(emi: EMIID) -> None:
    sent = l_data_req_from_cemi(emi, AUTHORIZE)
    code = {EMIID.EMI1: 0x49, EMIID.EMI2: 0x29}[emi]
    tp1 = bytes.fromhex("B0 1105 1107 66 43D100") + ACCESS_KEY
    monitored = {EMIID.EMI1: b"\x49", EMIID.EMI2: b"\x2b"}[emi] + bytes(3) + tp1
    for raw in (sent, bytes((code,)) + sent[1:], monitored + b"\x55"):
        (report,) = _reports(raw, emi)
        shown = bytes.fromhex(_shown(FrameLogKeys(), RECEIVED, report))
        start = report.index(ACCESS_KEY)
        assert shown[:start] == report[:start]
        assert shown[start : start + 4] == bytes(4)
    regular = l_data_req_from_cemi(
        emi, _cemi(GroupValueWrite(DPTArray(KEY[:4])), group=True)
    )
    (report,) = _reports(regular, emi)
    assert _shown(FrameLogKeys(), SENT, report) == report.hex()


def test_other_reports_and_messages_stay_as_they_are() -> None:
    keys = FrameLogKeys()
    feature = USBTransferFrame(ProtocolID.BUS_ACCESS_SERVER_FEATURE, 1, b"\1")
    (report,) = feature.to_reports()
    assert _shown(keys, SENT, report) == report.hex()
    for message in ("Discarded echoed datagram", SENT + "0113", TCP, "Error: none"):
        assert keys.without_keys(message) == message


def test_an_error_does_not_show_the_octets(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_raw: bytes) -> bytes:
        raise ValueError("broken")

    monkeypatch.setattr(frame_log, "without_key", fail)
    raw = SECRETS["tool key"][0]
    assert _shown(FrameLogKeys(), TCP, raw) == f"<{len(raw)} octets>"


@pytest.fixture
def written(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[LogService, io.StringIO]]:
    """A log with ``--log-frames``, and all that it writes to the console, which is the log file
    as in the packaged app."""
    disk = io.StringIO()
    monkeypatch.setattr(log_file, "_max_size", log_file._max_size)
    monkeypatch.setattr(sys, "stdout", disk)
    frames = logging.getLogger("xknx.raw_socket")
    level, propagate = frames.level, frames.propagate
    previous = session_log()
    set_session_log(disk)
    try:
        service = LogService()
        service.log_frames()
        yield service, disk
    finally:
        frames.handlers.clear()
        frames.setLevel(level)
        frames.propagate = propagate
        set_session_log(previous)


def test_no_key_reaches_the_log_and_the_log_file(
    written: tuple[LogService, io.StringIO],
) -> None:
    log, disk = written
    logger = logging.getLogger("xknx.raw_socket")
    regular = REGULAR["group value"]
    for raw, _secret in SECRETS.values():
        logger.debug("Received via tcp: %s", raw.hex())
    for report in _reports(GROUP_KEYS):
        logger.debug("Sending to USB: %s", report.hex())
    logger.debug("Received from %s: %s", ("192.0.2.1", 3671), regular.hex())
    assert len(log.get_records()) == len(SECRETS) + 3
    for text in (log_text(log.get_records()), disk.getvalue()):
        for raw, secret in SECRETS.values():
            assert secret.hex() not in text
            assert _zeroed(raw, secret).hex() in text
        assert regular.hex() in text
