"""A simulated KNX RF device with KNX Data Secure and the bus it is on, for the tests of its secured
addresses."""

from __future__ import annotations

import secrets
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.cemi.flags import CEMIFlags, CEMIPriority
from xknx.secure.data_secure_asdu import (
    SecureData,
    SecurityAlgorithmIdentifier,
    SecurityALService,
    SecurityControlField,
)
from xknx.telegram import GroupAddress, IndividualAddress, apci
from xknx.telegram.tpci import TDataBroadcast

import xknxeditor.download.rf_commissioning as rf
from xknxeditor.download import data_secure
from xknxeditor.download.data_secure import (
    DeviceSecurity,
    SecureProgrammingError,
)

DOMAIN_ADDRESS = bytes.fromhex("00fa12345678")
SERIAL = bytes.fromhex("00837aa2039c")
FDSK = bytes(range(16))
TOOL_KEY = bytes(range(16, 32))
NEW = IndividualAddress("1.2.20")
DEVICE = IndividualAddress("15.15.255")


def system_broadcast_scf(service: SecurityALService) -> SecurityControlField:
    return SecurityControlField(
        tool_access=True,
        algorithm=SecurityAlgorithmIdentifier.CCM_ENCRYPTION,
        system_broadcast=True,
        service=service,
    )


class SecureRFDevice:
    """A KNX RF device with KNX Data Secure, as an interface sees it: it answers a system
    broadcast S-A_Sync with its serial number and decrypts the secured frames to it."""

    def __init__(self, xknx: XKNX, key: bytes) -> None:
        self.xknx = xknx
        self.key = key
        self.answers = True
        self.sequence = 0x1000
        self.received: list[apci.APCI] = []
        self.frames: list[CEMILData] = []

    async def send_cemi(self, cemi: CEMIFrame) -> None:
        data = cemi.data
        assert isinstance(data, CEMILData)
        self.frames.append(data)
        # a system broadcast: the System Broadcast flag 0
        assert data.flags.system_broadcast
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )
        payload = data.payload
        assert isinstance(payload, apci.SecureAPDU)
        assert payload.scf.system_broadcast
        if payload.scf.service is SecurityALService.S_A_SYNC_REQ:
            self._answer_sync(data, payload)
        else:
            self.received.append(self._decrypt(data, payload))

    def _answer_sync(self, request: CEMILData, payload: apci.SecureAPDU) -> None:
        serial, cipher = (
            payload.secured_data.secured_apdu[:6],
            payload.secured_data.secured_apdu[6:],
        )
        assert serial == SERIAL
        try:
            challenge = data_secure._decrypt(  # pyright: ignore[reportPrivateUsage]
                key=self.key,
                fields=data_secure._BlockFields(request),  # pyright: ignore[reportPrivateUsage]
                nonce=payload.secured_data.sequence_number_bytes,
                additional_data=payload.scf.to_knx() + serial,
                cipher=cipher,
                mac=payload.secured_data.message_authentication_code,
            )
        except SecureProgrammingError:
            return  # another key: no answer
        if not self.answers:
            return
        response = CEMILData(
            flags=CEMIFlags(priority=CEMIPriority.SYSTEM, system_broadcast=True),
            src_addr=DEVICE,
            dst_addr=GroupAddress(0),
            tpci=TDataBroadcast(),
            payload=apci.IndividualAddressRead(),
        )
        random = secrets.token_bytes(6)
        scf = system_broadcast_scf(SecurityALService.S_A_SYNC_RES)
        plain = self.sequence.to_bytes(6, "big") + (0x2000).to_bytes(6, "big")
        cipher, mac = data_secure._encrypt(  # pyright: ignore[reportPrivateUsage]
            key=self.key,
            fields=data_secure._BlockFields(response),  # pyright: ignore[reportPrivateUsage]
            nonce=random,
            additional_data=scf.to_knx(),
            payload=plain,
        )
        response.payload = apci.SecureAPDU(
            scf=scf,
            secured_data=SecureData(
                sequence_number_bytes=bytes(
                    a ^ b for a, b in zip(challenge, random, strict=True)
                ),
                secured_apdu=cipher,
                message_authentication_code=mac,
            ),
        )
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=response)
        )

    def _decrypt(self, data: CEMILData, payload: apci.SecureAPDU) -> apci.APCI:
        assert payload.scf.service is SecurityALService.S_A_DATA
        plain = data_secure._decrypt(  # pyright: ignore[reportPrivateUsage]
            key=self.key,
            fields=data_secure._BlockFields(data),  # pyright: ignore[reportPrivateUsage]
            nonce=payload.secured_data.sequence_number_bytes,
            additional_data=payload.scf.to_knx(),
            cipher=payload.secured_data.secured_apdu,
            mac=payload.secured_data.message_authentication_code,
        )
        return apci.APCI.from_knx(plain)


def secure_rf_bus(
    monkeypatch: pytest.MonkeyPatch,
    key: bytes,
    reads: list[IndividualAddress | None],
) -> tuple[XKNX, SecureRFDevice]:
    xknx = XKNX()
    device = SecureRFDevice(xknx, key)
    xknx.knxip_interface = cast(Any, device)
    monkeypatch.setattr(rf, "_SYNC_TIMEOUT_S", 0.2)
    monkeypatch.setattr(rf, "_SERIAL_NUMBER_VERIFY_DELAY_S", 0)
    monkeypatch.setattr(rf, "_ADDRESS_ADOPTION_DELAY_S", 0)

    async def serial_read(xknx: XKNX, serial: bytes) -> IndividualAddress | None:
        assert serial == SERIAL
        return reads.pop(0)

    monkeypatch.setattr(rf, "_serial_number_read", serial_read)
    return xknx, device


def device_security(*keys: bytes) -> DeviceSecurity:
    return DeviceSecurity(DEVICE, keys[0], keys[1:])
