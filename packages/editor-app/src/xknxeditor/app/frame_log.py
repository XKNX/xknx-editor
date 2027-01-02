"""The raw frames in the log (``--log-frames``) without keys: users attach the log to public
reports.

xknx and the USB connection log the octets as they come from and go to the interface, so a frame
can be spread over several log entries: over the chunks of a TCP connection and over HID reports.
What counts as a key in a frame is decided by :mod:`xknxeditor.app.plugins.monitor.keys`. The octets
of a key are shown as zeros, everything else stays as it is.
"""

from __future__ import annotations

import re
import threading
from collections import deque
from typing import Final

from xknx.cemi.const import CEMIMessageCode
from xknx.knxip.knxip_enum import KNXIPServiceType

from xknxeditor.app.plugins.connection.xknx_usb.const import (
    EMIID,
    HID_REPORT_HEADER_LENGTH,
    REPORT_ID,
    TRANSFER_HEADER_LENGTH,
    PacketType,
    ProtocolID,
)
from xknxeditor.app.plugins.connection.xknx_usb.emi import MESSAGE_CODES
from xknxeditor.app.plugins.connection.xknx_usb.transport_layer import (
    T_DATA_CONNECTED_IND,
    T_DATA_CONNECTED_REQ,
    T_DATA_INDIVIDUAL_IND,
    T_DATA_INDIVIDUAL_REQ,
)
from xknxeditor.app.plugins.monitor.keys import without_key
from xknxeditor.download.log_text import key_octets

# How xknx and the USB connection write what they log: a text, then the octets.
_MESSAGE: Final = re.compile(r"(.*: )((?:[0-9a-f]{2})+)", re.DOTALL)
_TCP: Final = "Received via tcp: "
_USB: Final = ("Received from USB: ", "Sending to USB: ")

_IP_HEADER: Final = b"\x06\x10"
_IP_HEADER_LENGTH: Final = 6
# KNXnet/IP services with a cEMI frame -> where it starts, after the header and in some a
# connection header.
_CEMI_SERVICES: Final[dict[int, int]] = {
    KNXIPServiceType.DEVICE_CONFIGURATION_REQUEST.value: 10,
    KNXIPServiceType.TUNNELLING_REQUEST.value: 10,
    KNXIPServiceType.ROUTING_INDICATION.value: 6,
    KNXIPServiceType.ROUTING_SYSTEM_BROADCAST.value: 6,
}
# KNX IP Secure services that end with a message authentication code. Those of a session are made
# from the password and the device authentication code, which could be guessed from them.
_AUTHENTICATED_SERVICES: Final = frozenset(
    {
        KNXIPServiceType.SECURE_WRAPPER.value,
        KNXIPServiceType.SESSION_RESPONSE.value,
        KNXIPServiceType.SESSION_AUTHENTICATE.value,
        KNXIPServiceType.TIMER_NOTIFY.value,
    }
)
_MAC_LENGTH: Final = 16

# Local device management: the property id, and where the data starts.
_PROPERTY_ID: Final = 4
_MANAGEMENT_DATA: Final[dict[int, int]] = {
    CEMIMessageCode.M_PROP_READ_CON.value: 7,
    CEMIMessageCode.M_PROP_WRITE_REQ.value: 7,
    CEMIMessageCode.M_PROP_WRITE_CON.value: 7,
    CEMIMessageCode.M_PROP_INFO_IND.value: 7,
    CEMIMessageCode.M_FUNC_PROP_COMMAND_REQ.value: 5,
    CEMIMessageCode.M_FUNC_PROP_STATE_READ_REQ.value: 5,
    CEMIMessageCode.M_FUNC_PROP_COMMAND_CON.value: 6,
}
# They have the octets of an L_Data frame in the same places, the addresses unused.
_TRANSPORT_LAYER_CODES: Final = frozenset(
    {
        T_DATA_CONNECTED_REQ,
        T_DATA_INDIVIDUAL_REQ,
        T_DATA_CONNECTED_IND,
        T_DATA_INDIVIDUAL_IND,
    }
)
# Before the TPDU of a frame, which starts at octet 7 in EMI1 and EMI2.
_EMI_TPDU: Final = 7
_L_DATA_HEADER: Final = bytes((CEMIMessageCode.L_DATA_IND.value,)) + bytes(8)
# Before the frame of a bus monitor message: code, status and time stamp in EMI1 and EMI2.
_EMI_BUSMON_FRAME: Final = 4
_L_BUSMON_HEADER: Final = bytes((CEMIMessageCode.L_BUSMON_IND.value, 0))

_START: Final = (PacketType.START_AND_END, PacketType.START_AND_PARTIAL)
_END: Final = (PacketType.START_AND_END, PacketType.PARTIAL_AND_END)

# How many frames whose rest has not come yet are kept: the log does not tell which connection a
# chunk belongs to, and a closed one leaves its frame behind.
_MAX_UNFINISHED: Final = 16


class FrameLogKeys:
    """Takes the keys out of the messages of the raw frame log, in the order they are logged."""

    def __init__(self) -> None:
        # The USB connection logs from a thread of its own.
        self._lock = threading.Lock()
        self._unfinished: deque[bytes] = deque(maxlen=_MAX_UNFINISHED)
        self._usb = {direction: _UsbFrame() for direction in _USB}

    def without_keys(self, message: str) -> str:
        """``message`` without the keys in the octets it shows."""
        match = _MESSAGE.fullmatch(message)
        if match is None:
            return message
        prefix, octets = match[1], bytes.fromhex(match[2])
        try:
            with self._lock:
                shown = self._octets_text(prefix, octets)
        except Exception:
            # Rather an entry that says less than a key in the log, or in the error about it.
            shown = _hidden(octets)
        return prefix + shown

    def _octets_text(self, prefix: str, octets: bytes) -> str:
        if (usb := self._usb.get(prefix)) is not None:
            return usb.report_text(octets)
        if prefix == _TCP:
            return self._chunk_text(octets)
        # A datagram, or all that has come of a frame so far.
        clean, _rest = _clean_stream(octets)
        return (clean or octets).hex()

    def _chunk_text(self, chunk: bytes) -> str:
        """A chunk of a TCP connection: it can begin and end within a frame."""
        clean, rest = _clean_stream(chunk)
        # Fewer octets than a header has are rather the rest of a frame.
        if clean is not None and (
            len(chunk) >= _IP_HEADER_LENGTH or not self._unfinished
        ):
            if rest:
                self._unfinished.append(rest)
            return clean.hex()
        if not self._unfinished:
            return chunk.hex()  # no KNXnet/IP frame, and not the rest of one
        # Whichever frame it goes on with: no octet that is a key in one of them is shown.
        shown: bytes | None = None
        for start in list(self._unfinished):
            clean, rest = _clean_stream(start + chunk)
            if clean is None:
                continue
            tail = clean[len(start) :]
            shown = (
                tail
                if shown is None
                else bytes(a if a == b else 0 for a, b in zip(shown, tail, strict=True))
            )
            self._unfinished.remove(start)
            if rest:
                self._unfinished.append(rest)
        return _hidden(chunk) if shown is None else shown.hex()


class _UsbFrame:
    """The KNX USB transfer frame that is being received or sent."""

    def __init__(self) -> None:
        self._data = b""
        self._next_sequence = 0  # 0: none

    def report_text(self, report: bytes) -> str:
        """The HID report as hex without the octets of a key."""
        if len(report) <= HID_REPORT_HEADER_LENGTH:
            return report.hex()
        header, content = (
            report[:HID_REPORT_HEADER_LENGTH],
            report[HID_REPORT_HEADER_LENGTH:],
        )
        sequence, packet_type = header[1] >> 4, header[1] & 0x0F
        if packet_type in _START:
            self._data = b""
        elif not self._next_sequence or sequence != self._next_sequence:
            # The rest of a frame whose begin is not known.
            self._next_sequence = 0
            return header.hex() + _hidden(content)
        if header[0] != REPORT_ID:
            return header.hex() + _hidden(content)
        data, unused = content[: header[2]], content[header[2] :]
        start = len(self._data)
        self._data += data
        self._next_sequence = 0 if packet_type in _END else sequence + 1
        return (header + _clean_transfer(self._data)[start:] + unused).hex()


def _hidden(octets: bytes) -> str:
    return f"<{len(octets)} octets>"


def _clean_stream(data: bytes) -> tuple[bytes | None, bytes]:
    """The KNXnet/IP frames in ``data`` without keys, and the last one of them as it was received
    when its rest is missing. None when ``data`` does not consist of such frames."""
    clean = b""
    while data:
        if data[: len(_IP_HEADER)] != _IP_HEADER[: len(data)]:
            return None, b""
        if len(data) < _IP_HEADER_LENGTH:
            return clean + data, data
        length = int.from_bytes(data[4:6], "big")
        if length < _IP_HEADER_LENGTH:
            return None, b""
        # Complete, so that a key is found by the frame's real length.
        frame = data[:length]
        clean += _clean_ip_frame(frame.ljust(length, b"\0"))[: len(frame)]
        if len(frame) < length:
            return clean, frame
        data = data[length:]
    return clean, b""


def _clean_ip_frame(frame: bytes) -> bytes:
    service = int.from_bytes(frame[2:4], "big")
    if (start := _CEMI_SERVICES.get(service)) is not None:
        return frame[:start] + _clean_cemi(frame[start:])
    if service in _AUTHENTICATED_SERVICES:
        end = max(len(frame) - _MAC_LENGTH, _IP_HEADER_LENGTH)
        return frame[:end] + bytes(len(frame) - end)
    return frame


def _clean_transfer(data: bytes) -> bytes:
    """The begin of a KNX USB transfer frame, or all of it, without keys."""
    if (
        len(data) <= TRANSFER_HEADER_LENGTH
        or data[1] != TRANSFER_HEADER_LENGTH
        or data[4] != ProtocolID.KNX_TUNNEL
    ):
        return data
    header, body = data[:TRANSFER_HEADER_LENGTH], data[TRANSFER_HEADER_LENGTH:]
    complete = body.ljust(int.from_bytes(data[2:4], "big"), b"\0")
    if data[5] == EMIID.CEMI:
        clean = _clean_cemi(complete)
    elif data[5] in (EMIID.EMI1, EMIID.EMI2):
        clean = _clean_emi(EMIID(data[5]), complete)
    else:
        return data
    return header + clean[: len(body)]


def _clean_cemi(raw: bytes) -> bytes:
    if not raw:
        return raw
    if raw[0] in _TRANSPORT_LAYER_CODES:
        return raw[:1] + without_key(_L_DATA_HEADER[:1] + raw[1:])[1:]
    start = _MANAGEMENT_DATA.get(raw[0])
    if start is None:
        return without_key(raw)
    if len(raw) <= start:
        return raw
    clean = bytearray(raw)
    for octet in key_octets(raw[_PROPERTY_ID], len(raw) - start):
        clean[start + octet] = 0
    return bytes(clean)


def _clean_emi(emi: EMIID, raw: bytes) -> bytes:
    if not raw:
        return raw
    codes = MESSAGE_CODES[emi]
    if raw[0] in (codes.l_data_req, codes.l_data_con, codes.l_data_ind):
        raw = _clean_part(raw, _EMI_TPDU, _L_DATA_HEADER)
    # In EMI1 the code is the same as that of a received frame.
    if raw[0] == codes.l_busmon_ind:
        raw = _clean_part(raw, _EMI_BUSMON_FRAME, _L_BUSMON_HEADER)
    return raw


def _clean_part(raw: bytes, start: int, cemi_header: bytes) -> bytes:
    """``raw``, which has from ``start`` on what follows ``cemi_header`` in a cEMI frame."""
    if len(raw) <= start:
        return raw
    return raw[:start] + without_key(cemi_header + raw[start:])[len(cemi_header) :]
