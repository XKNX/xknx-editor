from __future__ import annotations

import asyncio
import importlib
from collections.abc import Callable
from enum import StrEnum
from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import Telegram
from xknx.telegram.apci import APCI, PropertyExtValueWriteCon, PropertyValueWrite

from xknxeditor.download.crc import segment_crc
from xknxeditor.download.data_secure import DeviceSecurity, SecureProgrammingError
from xknxeditor.download.errors import ManagementAckTimeout
from xknxeditor.download.secure_config import SECURITY_OBJECT

from .conftest import FakeDevice
from .extended_properties_support import ExtendedDevice
from .wire_audit_support import WIRE, CaptureDevice

_PID_DEVICE_CONTROL = 14
_PID_TOOL_KEY = 56
_FDSK = bytes(range(48, 64))

_download = importlib.import_module("xknxeditor.download.download")


class _Disturbance(StrEnum):
    # The connection is lost and does not come back.
    GONE = "gone"
    # The device takes the telegram, its answer (or its acknowledgement) is lost.
    ANSWER_LOST = "answer lost"
    # The telegram is lost however often it is repeated, which ends the connection.
    TELEGRAM_LOST = "telegram lost"
    CANCELED = "canceled"
    # Canceled once the device has taken the telegram, waiting for its answer.
    CANCELED_WAITING = "canceled waiting"
    # The device does not do what the telegram asks for and says so where it can.
    REFUSED = "refused"


class _Disturbed(FakeDevice):
    """Is disturbed once, at the telegram numbered ``step`` (from 1)."""

    count = 0
    gone = closed = False
    disturbed: APCI | None = None
    cancel: Callable[[], object] = staticmethod(lambda: None)
    _step: int | None = None
    _disturbance: _Disturbance | None = None

    def disturb(self, step: int | None, disturbance: _Disturbance | None) -> None:
        self._step, self._disturbance = step, disturbance

    def connected(self) -> None:
        self.closed = False

    def recover(self) -> None:
        self.gone = self.restarted = False
        self._step = None

    def state(self) -> tuple[object, ...]:
        """What the device holds; not whether it is in verify mode, which its restart ends."""
        properties = {
            key: value
            for key, value in self.properties.items()
            if key != (0, _PID_DEVICE_CONTROL)
        }
        return dict(self.memory), properties, dict(self.load_states), self.restarted

    async def _exchange(self, payload: APCI, send: Callable[[], Any]) -> Any:
        self.count += 1
        if self.gone or self.closed:
            raise ManagementConnectionError("no connection")
        disturbance = None
        if self.count == self._step:
            disturbance, self.disturbed = self._disturbance, payload
        if disturbance is _Disturbance.GONE:
            self.gone = True
            raise ManagementConnectionError("device gone")
        if disturbance is _Disturbance.TELEGRAM_LOST:
            self.closed = True
            raise ManagementAckTimeout("no acknowledgement")
        if disturbance is _Disturbance.CANCELED:
            self.cancel()
            await asyncio.sleep(0)
        if disturbance is _Disturbance.REFUSED:
            return self.refusal(payload)
        answer = await send()
        if disturbance is _Disturbance.CANCELED_WAITING:
            self.cancel()
            await asyncio.sleep(0)
        if disturbance is _Disturbance.ANSWER_LOST:
            if answer is None:  # sent without waiting for more than the acknowledgement
                self.closed = True
                raise ManagementAckTimeout("no acknowledgement")
            raise ManagementConnectionTimeout("no answer")
        return answer

    def refusal(self, payload: APCI) -> Telegram | None:
        """The answer to a ``payload`` that is not carried out, none where there is none."""
        raise NotImplementedError

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        await self._exchange(payload, lambda: self.take(payload, wait_for_ack))

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        return await self._exchange(payload, lambda: self.answer(payload, expected))

    async def take(self, payload: APCI, wait_for_ack: bool) -> None:
        await super().send_data(payload, wait_for_ack)

    async def answer(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        return await super().request(payload, expected)


class _Device(_Disturbed, CaptureDevice):
    """It was loaded with other parameters and group addresses before."""

    def __init__(
        self, step: int | None = None, disturbance: _Disturbance | None = None
    ) -> None:
        super().__init__()
        for index, row in WIRE.items():
            data = bytes(octet ^ 0xFF for octet in bytes.fromhex(row["data"]))
            self.memory.update({row["base"] + n: octet for n, octet in enumerate(data)})
            block = bytes.fromhex(row["mcb"])
            self.properties[int(index), 27] = block[:-2] + segment_crc(data).to_bytes(
                2, "big"
            )
        self.disturb(step, disturbance)


class _SecureDevice(_Device):
    """Answers only the key it holds, and takes a new Tool Key."""

    def __init__(
        self, step: int | None = None, disturbance: _Disturbance | None = None
    ) -> None:
        super().__init__(step, disturbance)
        self.key = _FDSK
        self.object_types = {0: 0, **self.object_types}
        self.object_types[max(self.object_types) + 1] = SECURITY_OBJECT
        self._extended = ExtendedDevice()

    def _handle_property_write(self, payload: PropertyValueWrite) -> None:
        if self.object_types.get(payload.object_index) == SECURITY_OBJECT:
            # Its tables are properties: it has no memory with a checksum to tell.
            FakeDevice._handle_property_write(self, payload)
            return
        super()._handle_property_write(payload)

    async def take(self, payload: APCI, wait_for_ack: bool) -> None:
        # Without the length limit of the recorded download: a key does not fit in it.
        await FakeDevice.send_data(self, payload, wait_for_ack)

    async def answer(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if isinstance(payload, PropertyExtValueWriteCon):
            if payload.property_id == _PID_TOOL_KEY:
                self.key = payload.data
            return await self._extended.request(payload, expected)
        return await FakeDevice.request(self, payload, expected)


class _Connection:
    def __init__(self, device: _Disturbed, security: DeviceSecurity | None) -> None:
        self.device = device
        self._keys = security.keys if security is not None else []
        self.active_key = security.tool_key if security is not None else None
        self.device_sequence_number = None

    async def open(self) -> _Disturbed:
        if self.device.gone:
            raise ManagementConnectionError("device gone")
        self.device.connected()
        if isinstance(self.device, _SecureDevice):
            if self.device.key not in self._keys:
                raise SecureProgrammingError("the device answered none of the keys")
            self.active_key = self.device.key
        return self.device

    async def close(self) -> None:
        pass

    def change_tool_key(self, key: bytes) -> None:
        self.active_key = key


@pytest.fixture(autouse=True)
def _connect(monkeypatch: pytest.MonkeyPatch) -> None:
    # The device is passed as the xknx instance.
    monkeypatch.setattr(
        _download,
        "_connection_manager",
        lambda device, _address, security: _Connection(device, security),
    )
    monkeypatch.setattr("xknxeditor.download.programmer._TRANSIENT_RETRY_DELAY", 0.0)
