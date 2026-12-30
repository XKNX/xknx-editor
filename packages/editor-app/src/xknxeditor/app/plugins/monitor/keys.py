"""Removing keys from recorded telegrams, for what leaves the monitors (export, copy, print, MCP):
users attach it to public reports, as they do with the log. What counts as a key is decided by
:mod:`xknxeditor.download.log_text`.

It works on the octets, so that frames that are cut or that xknx cannot parse lose their keys too.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Final, NamedTuple

from xknx.telegram.apci import (
    AuthorizeRequest,
    FunctionPropertyCommand,
    FunctionPropertyExtCommand,
    FunctionPropertyExtStateRead,
    FunctionPropertyExtStateResponse,
    FunctionPropertyStateRead,
    FunctionPropertyStateResponse,
    KeyWrite,
    PropertyExtValueInfoReport,
    PropertyExtValueResponse,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteUnCon,
    PropertyValueResponse,
    PropertyValueWrite,
    SecureAPDU,
)

from xknxeditor.app.plugins.connection.busmonitor import (
    L_BUSMON_IND,
    RF_C_FIELD,
    RF_ESC_FIELD,
    is_rf_frame,
    rf_block_sizes,
    rf_crc,
    tp1_checksum,
)
from xknxeditor.app.plugins.monitor.frames import L_DATA_CON, L_DATA_IND, L_DATA_REQ
from xknxeditor.app.plugins.monitor.records import MonitorRecord
from xknxeditor.download.log_text import FREE_ACCESS_KEY, key_octets

# Where the octets of the key are in A_Authorize_Request (after a reserved octet) and A_Key_Write
# (after the level).
_ACCESS_KEY: Final = range(3, 7)
_FREE_ACCESS_KEY: Final = FREE_ACCESS_KEY.to_bytes(4, "big")
_ACCESS_KEY_SERVICES: Final = frozenset(
    service.CODE.value for service in (AuthorizeRequest, KeyWrite)
)
# Services with a property's data -> where the data starts in the APDU. The object index and the
# property id come first in these ...
_PROPERTY_SERVICES: Final[dict[int, int]] = {
    PropertyValueWrite.CODE.value: 6,
    PropertyValueResponse.CODE.value: 6,
    FunctionPropertyCommand.CODE.value: 4,
    FunctionPropertyStateRead.CODE.value: 4,
    FunctionPropertyStateResponse.CODE.value: 5,
}
# ... and the object type, the instance and the property id (12 bits each) in these.
_EXTENDED_PROPERTY_SERVICES: Final[dict[int, int]] = {
    PropertyExtValueWriteCon.CODE.value: 10,
    PropertyExtValueWriteUnCon.CODE.value: 10,
    PropertyExtValueResponse.CODE.value: 10,
    PropertyExtValueInfoReport.CODE.value: 10,
    FunctionPropertyExtCommand.CODE.value: 7,
    FunctionPropertyExtStateRead.CODE.value: 7,
    FunctionPropertyExtStateResponse.CODE.value: 8,
}
# A_SecureService: the APDU inside follows the security control field and the sequence number; the
# message authentication code follows it.
_SECURED_APDU: Final = 9
_MAC_LENGTH: Final = 4
# The algorithm (authentication only is 0) and the service (S-A_Data is 0) of the control field.
_SCF_NOT_READABLE: Final = 0b0111_0111


# The octets before a key that tell its place in a text; every service has as many before it.
_BEFORE_KEY: Final = 2


class _Tpdu(NamedTuple):
    # Where its octets are in the frame, as far as they were received.
    positions: Sequence[int]
    # How many octets it has according to the frame.
    length: int


def without_key(raw: bytes) -> bytes:
    """The recorded frame ``raw`` with the octets of a key it holds replaced by zeros; ``raw``
    itself when it holds none.

    The check octets of a bus monitor frame follow the change, as the key, or a part of it, could
    be found out from them. A frame received with a wrong one still has a wrong one."""
    positions = _key_positions(raw)
    if not any(raw[position] for position in positions):
        return raw
    clean = bytearray(raw)
    for position in positions:
        clean[position] = 0
    if raw[0] == L_BUSMON_IND:
        _adjust_checks(raw, clean)
    return bytes(clean)


def key_removed(raw: bytes) -> bool:
    """Whether the key ``raw`` is meant to hold was replaced by zeros."""
    positions = _key_positions(raw)
    return bool(positions) and not any(raw[position] for position in positions)


def text_without_key(text: str, raw: bytes) -> str:
    """``text``, which may show the frame ``raw`` as hex, with the octets of the key it holds as
    zeros: in the whole frame, in a part of it and in the packet it came in."""
    positions = _key_positions(raw)
    for index, position in enumerate(positions):
        if index and positions[index - 1] == position - 1:
            continue
        length = 1
        while positions[index + length : index + length + 1] == [position + length]:
            length += 1
        # With the octets before the key: a frame that was cut may have a single one of the key.
        before = raw[position - _BEFORE_KEY : position].hex()
        key = raw[position : position + length].hex()
        text = text.replace(before + key, before + "0" * len(key))
    return text


def record_without_key(record: MonitorRecord) -> MonitorRecord:
    """``record`` as it may leave the monitors; ``record`` itself when it holds no key."""
    raw = without_key(record.raw)
    if raw is record.raw:
        return record
    return replace(
        record,
        raw=raw,
        _frame=None,
        _decoded=False,
        _tried=None,
        cells=None,
        cells_key=None,
    )


def _key_positions(raw: bytes) -> Sequence[int]:
    """Where the octets of a key are in ``raw``; empty when it holds none."""
    tpdu = _find_tpdu(raw)
    if tpdu is None:
        return ()
    apdu = bytes([raw[position] for position in tpdu.positions])
    if not apdu or apdu[0] & 0x80:  # a control TPDU
        return ()
    # A frame that was cut can end within the key.
    return [
        tpdu.positions[octet]
        for octet in _key_in_apdu(apdu, tpdu.length)
        if octet < len(apdu)
    ]


def _key_in_apdu(apdu: bytes, length: int) -> Sequence[int]:
    """Which octets of ``apdu``, which has ``length`` of them when it is complete, are a key."""
    if len(apdu) < 3:
        return ()
    service = (apdu[0] & 0x03) << 8 | apdu[1]
    if service in _ACCESS_KEY_SERVICES:
        free = bytes(apdu[octet] for octet in _ACCESS_KEY if octet < len(apdu))
        return () if free == _FREE_ACCESS_KEY else _ACCESS_KEY
    if (start := _PROPERTY_SERVICES.get(service)) is not None:
        property_id = apdu[3] if len(apdu) > 3 else 0
        return [start + octet for octet in key_octets(property_id, length - start)]
    if (start := _EXTENDED_PROPERTY_SERVICES.get(service)) is not None:
        property_id = int.from_bytes(apdu[5:7], "big") & 0x0FFF
        return [start + octet for octet in key_octets(property_id, length - start)]
    if service == SecureAPDU.CODE.value and not apdu[2] & _SCF_NOT_READABLE:
        # Only authenticated, so everyone can read it.
        end = length - _MAC_LENGTH
        inner = _key_in_apdu(apdu[_SECURED_APDU:end], end - _SECURED_APDU)
        return [_SECURED_APDU + octet for octet in inner]
    return ()


def _find_tpdu(raw: bytes) -> _Tpdu | None:
    if len(raw) < 2:
        return None
    start = 2 + raw[1]
    if raw[0] in (L_DATA_REQ, L_DATA_CON, L_DATA_IND):
        tpdu = _tpdu_after(raw, start + 6, 0xFF)
        if tpdu is None:
            return None
        # All that was received: a frame mapped from KNX RF has 0 as its length, and the length of
        # a damaged one may be too small.
        received = range(start + 7, len(raw))
        return _Tpdu(received, max(tpdu.length, len(received)))
    if raw[0] != L_BUSMON_IND or start >= len(raw):
        return None
    if _is_rf(raw[start:]):
        # The first block, then KNX-Ctrl, addresses and L/NPCI; a CRC after each block.
        data = [
            position
            for block, size in _rf_blocks(raw, start)
            for position in range(block, block + size)
        ]
        received = [position for position in data[16:] if position < len(raw)]
        return _Tpdu(received, max(len(data) - 16, 0))
    if not _has_tp1_control_field(raw[start:]):
        return None
    if raw[start] & 0x80:
        return _tpdu_after(raw, start + 5, 0x0F)
    return _tpdu_after(raw, start + 6, 0xFF)


def _tpdu_after(raw: bytes, length_position: int, mask: int) -> _Tpdu | None:
    """The TPDU that follows the octet with its length."""
    if length_position >= len(raw):
        return None
    start = length_position + 1
    length = (raw[length_position] & mask) + 1
    return _Tpdu(range(start, min(start + length, len(raw))), length)


def _has_tp1_control_field(frame: bytes) -> bool:
    return frame[0] & 0x53 == 0x10


def _is_rf(frame: bytes) -> bool:
    """Whether a bus monitor frame is a KNX RF frame, also one that was cut. A TP1 frame from 4.4.255
    begins like one, but not with the CRC of an RF frame's first block."""
    if is_rf_frame(frame):
        return True
    if frame[1:3] != bytes((RF_C_FIELD, RF_ESC_FIELD)):
        return False
    size = rf_block_sizes(frame[0])[0]
    crc = rf_crc(frame[:size]).to_bytes(2, "big")
    return frame[size : size + 2] == crc or not _has_tp1_control_field(frame)


def _rf_blocks(raw: bytes, start: int) -> list[tuple[int, int]]:
    """The position and size of each block of the RF frame that begins at ``start``."""
    blocks: list[tuple[int, int]] = []
    for size in rf_block_sizes(raw[start]):
        blocks.append((start, size))
        start += size + 2
    return blocks


def _adjust_checks(raw: bytes, clean: bytearray) -> None:
    """Change the check octets of the bus monitor frame ``clean`` as its data changed from
    ``raw``."""
    start = 2 + raw[1]
    if _is_rf(raw[start:]):
        for block, size in _rf_blocks(raw, start):
            end = block + size
            change = rf_crc(raw[block:end]) ^ rf_crc(bytes(clean[block:end]))
            for position, octet in enumerate(change.to_bytes(2, "big"), end):
                if position < len(clean):
                    clean[position] ^= octet
        return
    tpdu = _find_tpdu(raw)
    end = tpdu.positions[0] + tpdu.length if tpdu is not None else len(raw)
    if end < len(raw):
        clean[end] ^= tp1_checksum(raw[start:end]) ^ tp1_checksum(
            bytes(clean[start:end])
        )
