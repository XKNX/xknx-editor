from __future__ import annotations

from xknx.cemi.cemi_frame import CEMILData
from xknx.secure.data_secure_asdu import SecureData
from xknx.telegram import Telegram
from xknx.telegram.address import IndividualAddress
from xknx.telegram.apci import SecureAPDU
from xknx.telegram.tpci import TDataConnected

from xknxeditor.download.data_secure import (
    SYNC_RES_SCF,
    _BlockFields,
    _decrypt,
    _encrypt,
)

TOOL_KEY = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
DEVICE = IndividualAddress("15.15.0")  # FF00h
TOOL = IndividualAddress("15.15.103")  # FF67h


def _cemi(
    source: IndividualAddress,
    destination: IndividualAddress,
    *,
    sequence_number: int = 0,
    payload: object = None,
) -> CEMILData:
    """Build a connection-oriented CEMILData, like the transport layer would."""
    return CEMILData.init_from_telegram(
        telegram=Telegram(
            source_address=source,
            destination_address=destination,
            tpci=TDataConnected(sequence_number=sequence_number),
            payload=payload,  # type: ignore[arg-type]
        ),
        src_addr=source,
    )


def _device_sync_response(
    sync_request: CEMILData, *, sending: int, tool_expected: int
) -> CEMILData:
    """Emulate a device answering an S-A_Sync request with the same Tool Key.

    Verifies the request, then builds the S-A_Sync response frame the tool must
    accept, so a passing round trip proves both directions are consistent.
    """
    payload = sync_request.payload
    assert isinstance(payload, SecureAPDU)
    challenge = _decrypt(
        key=TOOL_KEY,
        fields=_BlockFields(sync_request),
        nonce=payload.secured_data.sequence_number_bytes,
        additional_data=payload.scf.to_knx() + b"\x00" * 6,
        cipher=payload.secured_data.secured_apdu[6:],
        mac=payload.secured_data.message_authentication_code,
    )
    random = bytes.fromhex("AAAAAAAAAAAA")
    response = _cemi(DEVICE, TOOL, sequence_number=0)
    cipher, mac = _encrypt(
        key=TOOL_KEY,
        fields=_BlockFields(response),
        nonce=random,
        additional_data=SYNC_RES_SCF.to_knx(),
        payload=sending.to_bytes(6, "big") + tool_expected.to_bytes(6, "big"),
    )
    challenge_xor_random = bytes(a ^ b for a, b in zip(challenge, random, strict=True))
    response.payload = SecureAPDU(
        scf=SYNC_RES_SCF,
        secured_data=SecureData(
            sequence_number_bytes=challenge_xor_random,
            secured_apdu=cipher,
            message_authentication_code=mac,
        ),
    )
    return response
