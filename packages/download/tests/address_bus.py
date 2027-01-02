"""A simulated bus for the assignment of individual addresses: the real xknx up to the cEMI
frames, any number of devices that take an address as a KNX device does, and a clock that jumps
to the next timer, so nothing depends on how fast the computer is."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.cemi.flags import CEMIFlags, CEMIPriority
from xknx.exceptions import CommunicationError
from xknx.secure.data_secure_asdu import (
    SecureData,
    SecurityAlgorithmIdentifier,
    SecurityALService,
    SecurityControlField,
)
from xknx.telegram import GroupAddress, IndividualAddress, apci, tpci

from xknxeditor.download import data_secure
from xknxeditor.download.communication_path import (
    Installation,
    KnxMedium,
    set_installation,
)
from xknxeditor.download.data_secure import SecureProgrammingError

TOOL = IndividualAddress("1.1.250")
FACTORY = IndividualAddress("15.15.255")

# What was sent: where to ("broadcast", "system broadcast" or the individual address, with
# "secured" when it was) and what ("connect", "disconnect" or the service).
Sent = tuple[str, object]


def jump_to_the_next_timer(monkeypatch: pytest.MonkeyPatch) -> Callable[[], float]:
    """Let the running event loop skip every wait. Returns its clock (in seconds)."""
    loop = cast(Any, asyncio.get_running_loop())
    selector = loop._selector
    select = selector.select
    now = loop.time()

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
    return lambda: now


@dataclass(eq=False)
class Device:
    """A device on the bus.

    ``key`` is its Tool Key (or FDSK). With ``security_mode`` it is loaded with KNX Data Secure
    and takes management only secured with it: in the clear it tells no mask, only its serial
    number. With ``ignores_plain_addresses`` it takes no address that is not secured. A device
    with another ``domain`` than the installation's only hears system broadcasts. With an
    ``access_key`` it lets nobody write who did not show that key on the connection."""

    address: IndividualAddress
    serial: bytes
    mask: int = 0x07B0
    manufacturer: int = 0x00FA
    programming_mode: bool = False
    domain: bytes | None = None
    key: bytes | None = None
    security_mode: bool = False
    access_key: int | None = None
    access_level: int = 3
    ignores_plain_addresses: bool = False
    # Point-to-point: seconds until it answers; whether it acknowledges, and answers, at all.
    delay: float = 0.0
    acknowledges: bool = True
    answers: bool = True
    # It refuses every connection.
    busy: bool = False
    takes_addresses: bool = True
    # Whether it tells its serial number to the broadcast for the devices in programming mode.
    tells_serial_in_programming_mode: bool = True
    # It answers a read of any serial number, with its own.
    answers_any_serial: bool = False
    restarts: int = 0
    # How many restarts it does not get, as if they were lost on the way.
    lost_restarts: int = 0
    # Seconds it is off the bus after a restart.
    restart_time: float = 0.0
    off_until: float = 0.0
    memory: dict[int, int] = field(default_factory=dict[int, int])
    sequence: int = 0x1000
    answer_number: int = 0

    @property
    def state(self) -> tuple[str, bool]:
        """Its address and whether it is in programming mode."""
        return str(self.address), self.in_programming_mode

    @property
    def in_programming_mode(self) -> bool:
        if self.mask == 0x0705:
            return bool(self.memory.get(0x60, 0) & 1)
        return self.programming_mode

    def press_the_button(self) -> None:
        self.memory[0x60] = 0x81
        self.programming_mode = True

    def release_the_button(self) -> None:
        self.memory[0x60] = 0
        self.programming_mode = False


def _scf(service: SecurityALService, system_broadcast: bool) -> SecurityControlField:
    return SecurityControlField(
        tool_access=True,
        algorithm=SecurityAlgorithmIdentifier.CCM_ENCRYPTION,
        system_broadcast=system_broadcast,
        service=service,
    )


class AddressBus:
    """``devices`` on a line of ``medium`` with the ``domain`` address of the project."""

    def __init__(
        self,
        *devices: Device,
        medium: KnxMedium = KnxMedium.TP,
        domain: bytes | None = None,
    ) -> None:
        self.devices = list(devices)
        self.domain = domain
        self.sent: list[Sent] = []
        # Called with the number of the frame that is sent (from 1), before it goes out and
        # after the devices have got it.
        self.before: Callable[[int], None] = lambda _number: None
        self.after: Callable[[int], None] = lambda _number: None
        self.frames = 0
        self.lost = False
        self.xknx = XKNX()
        self.xknx.current_address = TOOL
        self.xknx.knxip_interface = cast(Any, SimpleNamespace(send_cemi=self._send))
        if medium is not KnxMedium.TP:
            set_installation(self.xknx, Installation(connection_medium=medium))

    def writes(self) -> list[Sent]:
        """The addresses (and domain addresses) sent."""
        services = (
            apci.IndividualAddressWrite,
            apci.IndividualAddressSerialWrite,
            apci.DomainAddressWrite,
            apci.DomainAddressSerialNumberWrite,
        )
        return [sent for sent in self.sent if isinstance(sent[1], services)]

    def lose_the_connection(self) -> None:
        self.lost = True

    async def assert_closed(self) -> None:
        """Nothing of the operation is left on the connection."""
        # xknx ends the wait for an answer it left early in a task of its own.
        await asyncio.sleep(1)
        management = cast(Any, self.xknx.management)
        assert management._connections == {}
        assert management._connectionless == {}
        assert management.broadcast._contexts == set()
        assert self.xknx.cemi_handler.data_secure is None

    # The way to the devices

    async def _send(self, cemi: CEMIFrame) -> None:
        self.frames += 1
        number = self.frames
        self.before(number)
        if self.lost:
            raise CommunicationError("The connection is lost")
        data = cemi.data
        assert isinstance(data, CEMILData)
        # As on the wire, not the objects the tool goes on using.
        data = cast(CEMILData, CEMIFrame.from_knx(cemi.to_knx()).data)
        self._later(
            lambda: self.xknx.cemi_handler.handle_cemi_frame(
                CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
            )
        )
        if data.dst_addr == GroupAddress(0):
            self._broadcast(data)
        else:
            self._to_one_address(data)
        self.after(number)

    def _later(self, call: Callable[[], None], delay: float = 0.0) -> None:
        asyncio.get_running_loop().call_later(delay, call)

    def _note(self, to: str, what: object, secured: bool = False) -> None:
        self.sent.append((f"{to} secured" if secured else to, what))

    def _reached(self, device: Device, system_broadcast: bool = False) -> bool:
        return system_broadcast or device.domain == self.domain

    # Broadcasts

    def _broadcast(self, data: CEMILData) -> None:
        system = data.flags.system_broadcast
        to = "system broadcast" if system else "broadcast"
        payload = data.payload
        assert isinstance(payload, apci.APCI)
        if not isinstance(payload, apci.SecureAPDU):
            self._note(to, payload)
            for device in self.devices:
                if self._reached(device, system):
                    self._take_broadcast(device, payload, system)
            return
        if payload.scf.service is SecurityALService.S_A_SYNC_REQ:
            self._note(to, "sync", secured=True)
            for device in self.devices:
                if self._reached(device, system):
                    self._answer_sync(device, data, payload)
            return
        for device in self.devices:
            plain = self._decrypted(device, data, payload)
            if plain is not None:
                self._note(to, plain, secured=True)
                if self._reached(device, system):
                    self._take_broadcast(device, plain, system, secured=True)
                return
        raise AssertionError("a secured frame no device can read")

    def _take_broadcast(
        self,
        device: Device,
        payload: apci.APCI,
        system: bool,
        *,
        secured: bool = False,
    ) -> None:
        takes = device.takes_addresses and (
            secured or not device.ignores_plain_addresses
        )
        if isinstance(payload, apci.IndividualAddressRead):
            if device.in_programming_mode:
                self._answer_broadcast(device, apci.IndividualAddressResponse(), system)
        elif isinstance(payload, apci.IndividualAddressWrite):
            if device.in_programming_mode and takes:
                device.address = payload.address
        elif isinstance(payload, apci.DomainAddressWrite):
            if device.in_programming_mode and takes:
                device.domain = payload.domain_address
        elif isinstance(payload, apci.SystemNetworkParameterRead):
            if device.in_programming_mode and device.tells_serial_in_programming_mode:
                self._answer_broadcast(
                    device,
                    apci.SystemNetworkParameterResponse(
                        payload.object_type,
                        payload.property_id,
                        payload.test_info + device.serial,
                    ),
                    system,
                )
        elif isinstance(payload, apci.IndividualAddressSerialRead):
            if payload.serial == device.serial or device.answers_any_serial:
                self._answer_broadcast(
                    device,
                    apci.IndividualAddressSerialResponse(
                        serial=device.serial, address=IndividualAddress(0)
                    ),
                    system,
                )
        elif isinstance(payload, apci.IndividualAddressSerialWrite):
            if payload.serial == device.serial and takes:
                device.address = payload.address
        elif isinstance(payload, apci.DomainAddressSerialNumberWrite):
            if payload.serial == device.serial and takes:
                device.domain = payload.domain_address
                if payload.backbone_key is not None:
                    device.domain += b"\x01" + payload.backbone_key
        else:
            raise AssertionError(f"unexpected broadcast: {payload}")

    def _answer_broadcast(
        self, device: Device, payload: apci.APCI, system: bool
    ) -> None:
        self._receive(self._broadcast_frame(device, payload, system))

    @staticmethod
    def _broadcast_frame(
        device: Device, payload: apci.APCI, system: bool = False
    ) -> CEMILData:
        return CEMILData(
            flags=CEMIFlags(priority=CEMIPriority.SYSTEM, system_broadcast=system),
            src_addr=device.address,
            dst_addr=GroupAddress(0),
            tpci=tpci.TDataBroadcast(),
            payload=payload,
        )

    def _receive(self, data: CEMILData, delay: float = 0.0) -> None:
        frame = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data)
        self._later(lambda: self.xknx.cemi_handler.handle_cemi_frame(frame), delay)

    # Point-to-point

    def _to_one_address(self, data: CEMILData) -> None:
        to = str(data.dst_addr)
        there = [
            device
            for device in self.devices
            if device.address == data.dst_addr
            and self._reached(device)
            and asyncio.get_running_loop().time() >= device.off_until
        ]
        control = data.tpci
        if isinstance(control, tpci.TConnect):
            self._note(to, "connect")
            for device in there:
                device.answer_number = 0
                device.access_level = 3
                if device.busy:
                    # A frame takes about 20 ms on the bus.
                    self._send_control(device, tpci.TDisconnect(), 0.02)
        elif isinstance(control, tpci.TDisconnect):
            self._note(to, "disconnect")
        elif isinstance(control, tpci.TDataConnected | tpci.TDataIndividual):
            self._note_payload(to, there, data)
            for device in there:
                if device.busy or self._loses(device, data):
                    continue
                if isinstance(control, tpci.TDataConnected) and device.acknowledges:
                    self._send_control(
                        device, tpci.TAck(control.sequence_number), device.delay
                    )
                if device.answers and device.acknowledges:
                    self._answer(device, data)

    def _loses(self, device: Device, data: CEMILData) -> bool:
        payload = data.payload
        if isinstance(payload, apci.SecureAPDU):
            payload = self._decrypted(device, data, payload)
        if not isinstance(payload, apci.Restart) or not device.lost_restarts:
            return False
        device.lost_restarts -= 1
        return True

    def _note_payload(self, to: str, there: list[Device], data: CEMILData) -> None:
        payload = data.payload
        if not isinstance(payload, apci.SecureAPDU):
            self._note(to, payload)
            return
        if payload.scf.service is SecurityALService.S_A_SYNC_REQ:
            self._note(to, "sync", secured=True)
            return
        (plain,) = (
            read
            for device in there
            if (read := self._decrypted(device, data, payload)) is not None
        )
        self._note(to, plain, secured=True)

    def _send_control(
        self, device: Device, control: tpci.TPCI, delay: float = 0.0
    ) -> None:
        self._receive(self._frame_to_the_tool(device, control, None), delay)

    @staticmethod
    def _frame_to_the_tool(
        device: Device, control: tpci.TPCI, payload: apci.APCI | None
    ) -> CEMILData:
        return CEMILData(
            flags=CEMIFlags(priority=CEMIPriority.SYSTEM),
            src_addr=device.address,
            dst_addr=TOOL,
            tpci=control,
            payload=payload,
        )

    def _answer(self, device: Device, request: CEMILData) -> None:
        payload = request.payload
        assert isinstance(payload, apci.APCI)
        if isinstance(payload, apci.SecureAPDU):
            if payload.scf.service is SecurityALService.S_A_SYNC_REQ:
                self._answer_sync(device, request, payload)
                return
            plain = self._decrypted(device, request, payload)
            if plain is None:
                return
            answer = self._value(device, plain, secured=True)
            if answer is not None:
                self._receive(self._encrypted(device, request, answer), device.delay)
            return
        answer = self._value(device, payload, secured=False)
        if answer is not None:
            self._receive(
                self._frame_to_the_tool(device, self._control(device, request), answer),
                device.delay,
            )

    @staticmethod
    def _control(device: Device, request: CEMILData) -> tpci.TPCI:
        """How the answer to ``request`` goes: over the connection, or without one."""
        if not isinstance(request.tpci, tpci.TDataConnected):
            return tpci.TDataIndividual()
        number = device.answer_number
        device.answer_number = number + 1 & 0xF
        return tpci.TDataConnected(number)

    @staticmethod
    def _value(
        device: Device, payload: apci.APCI, *, secured: bool
    ) -> apci.APCI | None:
        """What the device answers to ``payload``, after it did what it says."""
        in_the_clear = device.security_mode and not secured
        if isinstance(payload, apci.DeviceDescriptorRead):
            return apci.DeviceDescriptorResponse(
                descriptor=0, value=0xFFFF if in_the_clear else device.mask
            )
        if isinstance(payload, apci.PropertyValueRead) and payload.property_id == 11:
            return apci.PropertyValueResponse(
                object_index=0,
                property_id=11,
                count=1,
                start_index=1,
                data=device.serial,
            )
        if in_the_clear:
            return None
        if isinstance(payload, apci.Restart):
            device.restarts += 1
            device.off_until = asyncio.get_running_loop().time() + device.restart_time
            device.release_the_button()
            return None
        if isinstance(payload, apci.AuthorizeRequest):
            right = 0xFFFFFFFF if device.access_key is None else device.access_key
            device.access_level = 0 if payload.key == right else 3
            return apci.AuthorizeResponse(level=device.access_level)
        if device.access_key is not None and device.access_level:
            if isinstance(payload, apci.MemoryWrite):
                return None
            if isinstance(payload, apci.PropertyValueWrite):
                return apci.PropertyValueResponse(
                    object_index=payload.object_index,
                    property_id=payload.property_id,
                    count=0,
                    start_index=payload.start_index,
                    data=b"",
                )
        if isinstance(payload, apci.PropertyValueRead) and payload.property_id == 12:
            return apci.PropertyValueResponse(
                object_index=0,
                property_id=12,
                count=1,
                start_index=1,
                data=device.manufacturer.to_bytes(2, "big"),
            )
        if isinstance(payload, apci.PropertyValueRead):
            assert (payload.object_index, payload.property_id) == (0, 54)
            return apci.PropertyValueResponse(
                object_index=0,
                property_id=54,
                count=1,
                start_index=1,
                data=bytes([device.programming_mode]),
            )
        if isinstance(payload, apci.PropertyValueWrite):
            assert (payload.object_index, payload.property_id) == (0, 54)
            device.programming_mode = bool(payload.data[0])
            return apci.PropertyValueResponse(
                object_index=0,
                property_id=54,
                count=1,
                start_index=1,
                data=payload.data,
            )
        if isinstance(payload, apci.MemoryRead):
            return apci.MemoryResponse(
                address=payload.address,
                data=bytes([device.memory.get(payload.address, 0)]),
            )
        if isinstance(payload, apci.MemoryWrite):
            device.memory[payload.address] = payload.data[0]
            return None
        raise AssertionError(f"unexpected request: {payload}")

    # KNX Data Secure

    @staticmethod
    def _decrypted(
        device: Device, data: CEMILData, payload: apci.SecureAPDU
    ) -> apci.APCI | None:
        if device.key is None:
            return None
        secured = payload.secured_data
        try:
            plain = data_secure._decrypt(  # pyright: ignore[reportPrivateUsage]
                key=device.key,
                fields=data_secure._BlockFields(data),  # pyright: ignore[reportPrivateUsage]
                nonce=secured.sequence_number_bytes,
                additional_data=payload.scf.to_knx(),
                cipher=secured.secured_apdu,
                mac=secured.message_authentication_code,
            )
        except SecureProgrammingError:
            return None
        return apci.APCI.from_knx(plain)

    def _encrypted(
        self, device: Device, request: CEMILData, answer: apci.APCI
    ) -> CEMILData:
        assert device.key is not None
        frame = self._frame_to_the_tool(device, self._control(device, request), answer)
        scf = _scf(SecurityALService.S_A_DATA, system_broadcast=False)
        nonce = device.sequence.to_bytes(6, "big")
        device.sequence += 1
        cipher, mac = data_secure._encrypt(  # pyright: ignore[reportPrivateUsage]
            key=device.key,
            fields=data_secure._BlockFields(frame),  # pyright: ignore[reportPrivateUsage]
            nonce=nonce,
            additional_data=scf.to_knx(),
            payload=bytes(answer.to_knx()),
        )
        frame.payload = apci.SecureAPDU(scf, SecureData(nonce, cipher, mac))
        return frame

    def _answer_sync(
        self, device: Device, request: CEMILData, payload: apci.SecureAPDU
    ) -> None:
        """Answer an S-A_Sync with the device's key and, by broadcast, its serial number."""
        if device.key is None:
            return
        broadcast = request.dst_addr == GroupAddress(0)
        secured = payload.secured_data
        serial, cipher = secured.secured_apdu[:6], secured.secured_apdu[6:]
        if broadcast and serial != device.serial:
            return
        try:
            challenge = data_secure._decrypt(  # pyright: ignore[reportPrivateUsage]
                key=device.key,
                fields=data_secure._BlockFields(request),  # pyright: ignore[reportPrivateUsage]
                nonce=secured.sequence_number_bytes,
                additional_data=payload.scf.to_knx() + serial,
                cipher=cipher,
                mac=secured.message_authentication_code,
            )
        except SecureProgrammingError:
            return
        frame = (
            self._broadcast_frame(device, payload, system=True)
            if broadcast
            else self._frame_to_the_tool(
                device, self._control(device, request), payload
            )
        )
        scf = _scf(SecurityALService.S_A_SYNC_RES, system_broadcast=broadcast)
        random = secrets.token_bytes(6)
        cipher, mac = data_secure._encrypt(  # pyright: ignore[reportPrivateUsage]
            key=device.key,
            fields=data_secure._BlockFields(frame),  # pyright: ignore[reportPrivateUsage]
            nonce=random,
            additional_data=scf.to_knx(),
            payload=device.sequence.to_bytes(6, "big") + (0x2000).to_bytes(6, "big"),
        )
        mixed = bytes(a ^ b for a, b in zip(challenge, random, strict=True))
        frame.payload = apci.SecureAPDU(scf, SecureData(mixed, cipher, mac))
        self._receive(frame, device.delay)
