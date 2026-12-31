"""Reading devices back over a line coupler, on the bus of :mod:`._scan_bus`: a coupler drops every
frame longer than it passes, and nothing is sent anywhere."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.telegram import IndividualAddress, apci, tpci

from packages.recover.tests._read_device import Contents, Device, bim_m112
from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.service import RecoverEntry
from xknxeditor.app.plugins.recover.tests._scan_bus import ScanBus
from xknxeditor.download.route import route_couplers

INTERFACE = "1.0.250"
_PID_MAX_APDU_LENGTH = 56
_PID_MAX_APDU_LENGTH_ROUTER = 58


def push_button(max_apdu_length: int = 254) -> Contents:
    """A device that takes frames of ``max_apdu_length``, with a table of 495 octets."""
    contents = bim_m112(shown=True)
    contents.properties[0, _PID_MAX_APDU_LENGTH] = (
        2,
        max_apdu_length.to_bytes(2, "big"),
    )
    return contents


@dataclass
class LineCoupler:
    """Passes frames of up to ``passes`` octets. It ``tells`` so, or answers nothing after its
    device descriptor; one that is not ``there`` answers nothing at all."""

    passes: int
    tells: bool = True
    there: bool = True

    def answer(self, request: apci.APCI | None) -> apci.APCI | None:
        if isinstance(request, apci.DeviceDescriptorRead):
            return apci.DeviceDescriptorResponse(descriptor=0, value=0x0912)
        if not self.tells or not isinstance(request, apci.PropertyValueRead):
            return None
        values = {
            (0, 1): b"\x00\x00",
            (1, 1): b"\x00\x06",
            (1, _PID_MAX_APDU_LENGTH_ROUTER): self.passes.to_bytes(2, "big"),
        }
        data = values.get((request.object_index, request.property_id), b"")
        return apci.PropertyValueResponse(
            object_index=request.object_index,
            property_id=request.property_id,
            count=1 if data else 0,
            start_index=request.start_index,
            data=data,
        )


@dataclass
class Read:
    """What a run did on the bus."""

    entries: list[RecoverEntry]
    # Every telegram of the editor: to whom and what.
    sent: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    seconds: float = 0.0
    lost: int = 0

    def connections(self, address: str) -> int:
        return sum(1 for to, text in self.sent if (to, text) == (address, "TConnect()"))


class CouplerBus(ScanBus):
    """The editor is on the main line, ``devices`` are behind their line ``couplers``."""

    def __init__(
        self,
        patch: pytest.MonkeyPatch,
        devices: dict[str, Contents],
        couplers: dict[str, LineCoupler],
        *,
        interface_max_apdu_length: int | None = 254,
    ) -> None:
        super().__init__(patch, {}, SimpleNamespace(project_code_page=lambda: None))
        self.contents = {
            address: Device(contents) for address, contents in devices.items()
        }
        self.couplers = couplers
        self.xknx.current_address = IndividualAddress(INTERFACE)
        self.telegrams: list[tuple[str, str]] = []
        self.lost = 0
        # Drops a telegram or its answer when true, whatever its length.
        self.drop: Callable[[str, apci.APCI], bool] = lambda _address, _payload: False
        connection: Any = self.service._api.connection
        connection.interface_max_apdu_length = interface_max_apdu_length
        connection.local_device_refusal = lambda *_addresses: None
        patch.setattr(self.service, "_factory_image", lambda _reference: None)
        patch.setattr(recover_service, "_SETTLE_SECONDS", 0)

    def read(self) -> Read:
        """Read all devices back and let the window see how it ended."""
        self.service.entries = [
            RecoverEntry(
                address,
                device.contents.descriptor,
                application=device.contents.application,
            )
            for address, device in self.contents.items()
        ]
        begin = self.clock.now
        self.service.start_recover()
        assert self._scan is not None, self.service.error
        self._result.set_result(self.clock.run_until_complete(self._scan))
        self.service.advance()
        return Read(
            self.service.entries, self.telegrams, self.clock.now - begin, self.lost
        )

    def verify(self) -> Read:
        """Compare all devices read back with the bus, as the window's Verify does."""
        self.telegrams, self.lost, begin = [], 0, self.clock.now
        for entry in self.service.entries:
            entry.selected = True
        self.service.start_verify()
        self._result.set_result(self.clock.run_until_complete(self._scan))
        self.service.advance()
        return Read(
            self.service.entries, self.telegrams, self.clock.now - begin, self.lost
        )

    def _passes(self, address: str, payload: apci.APCI) -> bool:
        way = route_couplers(self.xknx.current_address, IndividualAddress(address))
        limits = [self.couplers[str(c)].passes for c in way if str(c) in self.couplers]
        return payload.calculated_length() <= min(
            limits, default=254
        ) and not self.drop(address, payload)

    async def _send(self, frame: CEMIFrame) -> None:
        data = frame.data
        assert isinstance(data, CEMILData)
        address = str(data.dst_addr)
        self.telegrams.append((address, str(data.payload or data.tpci)))
        if isinstance(data.tpci, tpci.TConnect):
            self.on_connect(address)
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )
        coupler, device = self.couplers.get(address), self.contents.get(address)
        there = device is not None or (coupler is not None and coupler.there)
        if not there or not isinstance(data.tpci, tpci.TDataConnected):
            return
        assert data.payload is not None
        if not self._passes(address, data.payload):
            self.lost += 1
            return
        self._receive(data, tpci.TAck(data.tpci.sequence_number))
        if device is not None:
            answer = (await device.request(data.payload, None)).payload
        else:
            assert coupler is not None
            answer = coupler.answer(data.payload)
        if answer is None:
            return
        assert isinstance(answer, apci.APCI)
        if self._passes(address, answer):
            self._receive(data, data.tpci, answer)
        else:
            self.lost += 1
