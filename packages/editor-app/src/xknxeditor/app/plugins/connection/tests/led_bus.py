"""Several simulated devices behind one interface of a real ``XKNX``, each with a programming LED:
in memory (mask 0705h) or as a property (07B0h)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.exceptions import CommunicationError
from xknx.management.management import Management, P2PConnection
from xknx.telegram import GroupAddress, IndividualAddress, Telegram, tpci
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    AuthorizeResponse,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    IndividualAddressRead,
    IndividualAddressResponse,
    IndividualAddressWrite,
    MemoryRead,
    MemoryResponse,
    MemoryWrite,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
    Restart,
    SecureAPDU,
)

from xknxeditor.app.plugins.connection.tests.simulated_device import SimulatedDevice
from xknxeditor.download import management_transport, secure_session
from xknxeditor.download.data_secure import SYNC_REQ_SCF

TOOL = IndividualAddress("1.1.250")


def no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    """Send as fast as the test runs, not as slow as a bus."""
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)
    connect = Management.connect

    async def at_once(
        self: Management, address: IndividualAddress, rate_limit: int = 0
    ) -> P2PConnection:
        return await connect(self, address, 0)

    monkeypatch.setattr(Management, "connect", at_once)


class LedDevice(SimulatedDevice):
    """``silent``: it acknowledges nothing point-to-point, but still hears broadcasts.
    ``stuck``: it confirms that its LED goes off and leaves it on."""

    def __init__(self, bus: LedBus, address: str, mask: int, **options: Any) -> None:
        super().__init__(bus.xknx, address, **options)
        self.bus = bus
        self.mask = mask
        self.lit = False
        self.silent = False
        self.stuck = False

    def switch(self, on: bool) -> None:
        self.lit = on or self.stuck
        self.bus.events.append((str(self.address), on))

    def react(self, frame: CEMILData) -> None:
        if not self.silent:
            self._react(frame)

    def _react(self, frame: CEMILData) -> None:
        payload = frame.payload
        if not isinstance(frame.tpci, tpci.TDataConnected) or payload is None:
            super()._react(frame)
            return
        if isinstance(payload, SecureAPDU):
            if payload.scf.service is SYNC_REQ_SCF.service:
                super()._react(frame)
                return
            payload = APCI.from_knx(self._decrypted(frame, payload))
        elif self.tool_key is not None:
            return
        self._send(tpci.TAck(frame.tpci.sequence_number))
        answer = self._reply(payload)
        if answer is not None:
            self._answer(answer)

    def _reply(self, payload: APCI) -> APCI | None:
        match payload:
            case DeviceDescriptorRead():
                return DeviceDescriptorResponse(descriptor=0, value=self.mask)
            case AuthorizeRequest():
                return AuthorizeResponse(level=0)
            case MemoryRead(address=0x60):
                return MemoryResponse(address=0x60, data=b"\x81" if self.lit else b"\0")
            case MemoryWrite(address=0x60):
                self.switch(bool(payload.data[0] & 1))
                return None
            case PropertyValueWrite(object_index=0, property_id=54):
                self.switch(bool(payload.data[0]))
                return PropertyValueResponse(0, 54, 1, 1, bytes([self.lit]))
            case PropertyValueRead(object_index=0, property_id=54):
                return PropertyValueResponse(0, 54, 1, 1, bytes([self.lit]))
            case PropertyValueRead():
                return PropertyValueResponse(
                    payload.object_index, payload.property_id, 0, 1, b""
                )
            case Restart():
                self.restarts += 1
                self.lit = False
                return None
            case _:
                raise AssertionError(f"unexpected request: {payload}")

    def broadcast(self, payload: APCI | None) -> None:
        if not self.lit:
            return
        if isinstance(payload, IndividualAddressRead):
            self._receive(
                CEMILData.init_from_telegram(
                    Telegram(
                        source_address=self.address,
                        destination_address=GroupAddress(0),
                        tpci=tpci.TDataBroadcast(),
                        payload=IndividualAddressResponse(),
                    ),
                    src_addr=self.address,
                )
            )
        elif isinstance(payload, IndividualAddressWrite):
            self.bus.events.append((str(self.address), str(payload.address)))
            self.address = payload.address


class LedBus:
    """The interface: every frame is confirmed and reaches the devices. ``events`` has each switch
    of an LED (address, on), each address written (old, new) and ``closed``."""

    def __init__(self, xknx: XKNX) -> None:
        self.events: list[object] = []
        self.devices: list[LedDevice] = []
        self.frames = 0
        self.lost = False
        self.attach(xknx)

    def attach(self, xknx: XKNX) -> None:
        """Use another connection to the same devices."""
        self.xknx = xknx
        xknx.current_address = TOOL
        for device in self.devices:
            device.xknx = xknx
        xknx.knxip_interface = self  # type: ignore[assignment]

    def add(self, address: str, mask: int = 0x07B0, **options: Any) -> LedDevice:
        device = LedDevice(self, address, mask, **options)
        self.xknx.knxip_interface = self  # type: ignore[assignment]
        self.devices.append(device)
        return device

    @property
    def lit(self) -> list[str]:
        return [str(device.address) for device in self.devices if device.lit]

    async def stop(self) -> None:
        """The interface's side of a disconnect."""
        self.lost = True
        self.events.append("closed")

    async def send_cemi(self, cemi: CEMIFrame) -> None:
        if self.lost:
            raise CommunicationError("KNX/IP interface not connected")
        self.frames += 1
        # As on the wire, not the objects the editor goes on using.
        data = CEMIFrame.from_knx(cemi.to_knx()).data
        assert isinstance(data, CEMILData)
        there = [device for device in self.devices if device.address == data.dst_addr]
        confirmation = CEMIFrame.from_knx(cemi.to_knx())
        confirmation.code = CEMIMessageCode.L_DATA_CON
        assert isinstance(confirmation.data, CEMILData)
        confirmation.data.flags.confirm_error = (
            isinstance(data.dst_addr, IndividualAddress) and not there
        )
        loop = asyncio.get_running_loop()
        loop.call_soon(self.xknx.cemi_handler.handle_cemi_frame, confirmation)
        if data.dst_addr == GroupAddress(0):
            for device in self.devices:
                loop.call_soon(device.broadcast, data.payload)
        for device in there:
            loop.call_soon(device.react, data)
