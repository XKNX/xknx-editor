"""Tests for the domain and individual address of a KNX RF device with KNX Data Secure: system
broadcast S-A_Sync with its serial number, then the secured address writes."""

from __future__ import annotations

import pytest
from xknx.cemi.cemi_frame import CEMILData
from xknx.secure.data_secure_asdu import (
    SecureData,
    SecurityALService,
)
from xknx.telegram import GroupAddress, IndividualAddress, apci
from xknx.telegram.tpci import TDataBroadcast

import xknxeditor.download.rf_commissioning as rf
from packages.download.tests.rf_secure_support import (
    DEVICE,
    DOMAIN_ADDRESS,
    FDSK,
    NEW,
    SERIAL,
    TOOL_KEY,
    device_security,
    secure_rf_bus,
    system_broadcast_scf,
)
from xknxeditor.download import data_secure
from xknxeditor.download.data_secure import (
    KeysNotAccepted,
)
from xknxeditor.download.errors import (
    AddressInUseError,
    AddressNotTaken,
    SerialNumberNotFoundError,
)


async def test_the_addresses_are_written_secured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    xknx, device = secure_rf_bus(monkeypatch, FDSK, [DEVICE, NEW])
    previous = xknx.cemi_handler.data_secure
    # the Tool Key does not work, the FDSK does: a device in its factory state
    await rf.secure_addresses_by_serial_number(
        xknx,
        SERIAL,
        NEW,
        device_security(TOOL_KEY, FDSK),
        domain_address=DOMAIN_ADDRESS,
    )
    assert device.received == [
        apci.DomainAddressSerialNumberWrite(
            serial=SERIAL, domain_address=DOMAIN_ADDRESS
        ),
        apci.IndividualAddressSerialWrite(address=NEW, serial=SERIAL),
    ]
    # two synchronisations, one per key, then two secured frames with rising numbers
    assert len(device.frames) == 4
    numbers = [
        int.from_bytes(frame.payload.secured_data.sequence_number_bytes, "big")  # type: ignore[union-attr]
        for frame in device.frames[2:]
    ]
    assert numbers == [0x2000, 0x2001]
    assert xknx.cemi_handler.data_secure is previous


async def test_the_address_it_has_is_not_written_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    xknx, device = secure_rf_bus(monkeypatch, TOOL_KEY, [NEW])
    await rf.secure_addresses_by_serial_number(
        xknx, SERIAL, NEW, device_security(TOOL_KEY)
    )
    # no domain address given: only the synchronisation
    assert device.received == []


async def test_an_address_in_use_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    xknx, device = secure_rf_bus(monkeypatch, TOOL_KEY, [DEVICE])

    async def in_use() -> AddressInUseError:
        return AddressInUseError("in use")

    with pytest.raises(AddressInUseError, match="in use"):
        await rf.secure_addresses_by_serial_number(
            xknx,
            SERIAL,
            NEW,
            device_security(TOOL_KEY),
            domain_address=DOMAIN_ADDRESS,
            in_use=in_use,
        )
    assert device.received == [
        apci.DomainAddressSerialNumberWrite(
            serial=SERIAL, domain_address=DOMAIN_ADDRESS
        )
    ]


async def test_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    # no key the device answers to
    xknx, device = secure_rf_bus(monkeypatch, FDSK, [])
    device.answers = False
    with pytest.raises(KeysNotAccepted, match="Tool Key or FDSK"):
        await rf.secure_addresses_by_serial_number(
            xknx, SERIAL, NEW, device_security(FDSK)
        )
    assert xknx.cemi_handler.data_secure is None
    # not found by serial number after the domain address
    xknx, _ = secure_rf_bus(monkeypatch, FDSK, [None])
    with pytest.raises(SerialNumberNotFoundError) as raised:
        await rf.secure_addresses_by_serial_number(
            xknx, SERIAL, NEW, device_security(FDSK), domain_address=DOMAIN_ADDRESS
        )
    assert raised.value.serial_number == bytes.fromhex("00837AA2039C")
    # the individual address not taken
    xknx, _ = secure_rf_bus(monkeypatch, FDSK, [DEVICE, DEVICE])
    with pytest.raises(AddressNotTaken, match=r"answers at 15\.15\.255") as raised:
        await rf.secure_addresses_by_serial_number(
            xknx, SERIAL, NEW, device_security(FDSK)
        )
    assert raised.value.serial_number == bytes.fromhex("00837AA2039C")
    assert str(raised.value.address) == "1.2.20"


async def test_other_frames_go_to_the_securer_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class _Previous:
        def outgoing_cemi(self, cemi_data: CEMILData) -> CEMILData:
            calls.append("out")
            return cemi_data

        def received_cemi(self, cemi_data: CEMILData) -> CEMILData:
            calls.append("in")
            return cemi_data

    management = data_secure.SecureManagement(
        device=device_security(FDSK),
        tool_address=IndividualAddress(0),
        serial_number=SERIAL,
    )
    securer = rf._BroadcastSecurer(management, _Previous())  # pyright: ignore[reportPrivateUsage]
    group = CEMILData(
        src_addr=DEVICE,
        dst_addr=GroupAddress("1/2/3"),
        tpci=TDataBroadcast(),
        payload=apci.GroupValueRead(),
    )
    assert securer.outgoing_cemi(group) is group
    assert securer.received_cemi(group) is group
    assert calls == ["out", "in"]
    alone = rf._BroadcastSecurer(management, None)  # pyright: ignore[reportPrivateUsage]
    assert alone.outgoing_cemi(group) is group
    assert alone.received_cemi(group) is group
    # a secured frame to the broadcast address the session cannot decrypt
    broken = CEMILData(
        src_addr=DEVICE,
        dst_addr=GroupAddress(0),
        tpci=TDataBroadcast(),
        payload=apci.SecureAPDU(
            scf=system_broadcast_scf(SecurityALService.S_A_DATA),
            secured_data=SecureData(
                sequence_number_bytes=bytes(6),
                secured_apdu=b"\x00",
                message_authentication_code=bytes(4),
            ),
        ),
    )
    from xknx.exceptions import DataSecureError

    with pytest.raises(DataSecureError):
        alone.received_cemi(broken)


async def test_the_secured_domain_address_of_an_ip_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backbone = bytes(range(16))
    domain = rf.ip_domain_address(bytes((224, 0, 23, 12)), backbone)
    xknx, device = secure_rf_bus(monkeypatch, TOOL_KEY, [None, DEVICE])
    monkeypatch.setattr(rf, "_IP_DOMAIN_ADDRESS_DELAY_S", 0)
    monkeypatch.setattr(rf, "_SERIAL_NUMBER_POLL_S", 0)
    closed: list[bool] = []

    async def close() -> None:
        closed.append(True)

    await rf.secure_addresses_by_serial_number(
        xknx,
        SERIAL,
        NEW,
        device_security(TOOL_KEY),
        domain_address=domain,
        close_system_broadcast=close,
    )
    # the multicast address with the routing security version and the backbone key
    assert device.received == [
        apci.DomainAddressSerialNumberWrite(
            serial=SERIAL,
            domain_address=bytes((224, 0, 23, 12)),
            routing_security_version=1,
            backbone_key=backbone,
        ),
        apci.IndividualAddressSerialWrite(address=NEW, serial=SERIAL),
    ]
    # the system broadcast routing is closed, the device waited for until it answers; the
    # individual address is not read back
    assert closed == [True]


async def test_an_ip_device_that_has_its_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    xknx, device = secure_rf_bus(monkeypatch, TOOL_KEY, [NEW])
    monkeypatch.setattr(rf, "_IP_DOMAIN_ADDRESS_DELAY_S", 0)
    await rf.secure_addresses_by_serial_number(
        xknx,
        SERIAL,
        NEW,
        device_security(TOOL_KEY),
        domain_address=bytes((224, 0, 23, 12)),
    )
    assert device.received == [
        apci.DomainAddressSerialNumberWrite(
            serial=SERIAL, domain_address=bytes((224, 0, 23, 12))
        )
    ]
