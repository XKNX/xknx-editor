"""A scan of the Recover service over the real xknx, on a bus made up in the test and a clock that
jumps to the next thing to happen: nothing is sent anywhere, no test waits, and the times are the
same in every run."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any

import pytest
from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.core.connection_state import XknxConnectionState
from xknx.exceptions import CommunicationError
from xknx.management import management
from xknx.telegram import IndividualAddress, apci, tpci

from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.service import RecoverService
from xknxeditor.download import management_transport, response_matching

# What is at an address: a device, one that takes the connection and then says nothing, one that
# ends the connection at once, or (not listed) nobody.
DEVICE, MUTE, BUSY = "device", "mute", "busy"
_PROGRAM_VERSION = bytes([0x00, 0x83, 0x00, 0x8A, 0x25])


class _Clock(asyncio.SelectorEventLoop):
    """An event loop whose time passes at once."""

    def __init__(self) -> None:
        self.now = 0.0
        super().__init__()

    def time(self) -> float:
        return self.now

    def _run_once(self) -> None:
        loop: Any = self
        due = [h.when() for h in loop._scheduled if not h.cancelled()]
        if not loop._ready and due:
            self.now = max(self.now, min(due))
        loop_type: Any = super()
        loop_type._run_once()


class ScanBus:
    """The connection of the editor to the bus ``devices`` are on."""

    def __init__(
        self, patch: pytest.MonkeyPatch, devices: dict[str, str], project: Any
    ) -> None:
        self.devices = devices
        self.clock = _Clock()
        self.xknx = XKNX()
        self.interface(True)
        self.xknx.knxip_interface = SimpleNamespace(send_cemi=self._send)  # type: ignore[assignment]
        # Every telegram: when, to whom and what.
        self.sent: list[tuple[float, str, str]] = []
        # Called with each address when its connection is opened.
        self.on_connect: Callable[[str], None] = lambda _address: None
        # Called with each address before a telegram to it is confirmed.
        self.on_send: Callable[[str], None] = lambda _address: None
        self._scan: Any = None
        time = SimpleNamespace(
            time=lambda: 1e9 + self.clock.now, monotonic=lambda: self.clock.now
        )
        for module in (management, management_transport, response_matching):
            patch.setattr(module, "time", time)
        patch.setattr(recover_service, "catalog_candidates", lambda *_a, **_k: [])
        connection = SimpleNamespace(
            xknx=self.xknx,
            master=None,
            local_device_range_refusal=lambda *_: None,
            begin_operation=lambda *_: True,
            end_operation=lambda *_: None,
            run_async=self._start,
        )
        catalog = SimpleNamespace(io_lock=threading.RLock())
        api: Any = SimpleNamespace(
            connection=connection, catalog=catalog, project=project
        )
        self.service = RecoverService(api)
        patch.setattr(self.service, "_start_autofetch", lambda: None)

    def interface(self, connected: bool) -> None:
        """The connection to the interface is there, or lost."""
        self.xknx.connection_manager.connection_state_changed(
            XknxConnectionState.CONNECTED
            if connected
            else XknxConnectionState.DISCONNECTED
        )

    def _start(self, scan: Any) -> Future[Any]:
        self._scan = scan
        self._result: Future[Any] = Future()
        return self._result

    def scan(self, start: str, end: str) -> None:
        """Scan and let the window see how it ended."""
        self.service.start_scan(start, end)
        assert self._scan is not None, self.service.error
        try:
            self._result.set_result(self.clock.run_until_complete(self._scan))
        except Exception as exc:
            self._result.set_exception(exc)
        self.service.advance()

    def close(self) -> None:
        self.clock.close()

    async def _send(self, frame: CEMIFrame) -> None:
        data = frame.data
        assert isinstance(data, CEMILData)
        address = str(data.dst_addr)
        text = type(data.payload or data.tpci).__name__
        self.sent.append((round(self.clock.now, 3), address, text))
        if isinstance(data.tpci, tpci.TConnect):
            self.on_connect(address)
        self.on_send(address)
        if self.xknx.connection_manager.state is not XknxConnectionState.CONNECTED:
            raise CommunicationError("no connection to the interface")
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_CON, data=data)
        )
        kind = self.devices.get(address)
        if kind == BUSY and isinstance(data.tpci, tpci.TConnect):
            self._receive(data, tpci.TDisconnect())
        if kind is None or not isinstance(data.tpci, tpci.TDataConnected):
            return
        self._receive(data, tpci.TAck(data.tpci.sequence_number))
        if kind == DEVICE and (answer := self._answer(data.payload)) is not None:
            self._receive(data, data.tpci, answer)

    def _receive(
        self, request: CEMILData, control: tpci.TPCI, payload: apci.APCI | None = None
    ) -> None:
        assert isinstance(request.dst_addr, IndividualAddress)
        answer = CEMILData(
            flags=request.flags,
            src_addr=request.dst_addr,
            dst_addr=self.xknx.current_address,
            tpci=control,
            payload=payload,
        )
        self.clock.call_soon(
            self.xknx.cemi_handler.handle_cemi_frame,
            CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=answer),
        )

    @staticmethod
    def _answer(request: apci.APCI | None) -> apci.APCI | None:
        if isinstance(request, apci.DeviceDescriptorRead):
            return apci.DeviceDescriptorResponse(descriptor=0, value=0x07B0)
        if isinstance(request, apci.PropertyValueRead):
            # Object 0 is the application program object (type 3).
            data = b"\x00\x03" if request.property_id == 1 else _PROGRAM_VERSION
            return apci.PropertyValueResponse(
                object_index=request.object_index,
                property_id=request.property_id,
                count=1,
                start_index=request.start_index,
                data=data,
            )
        return None
