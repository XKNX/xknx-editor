"""A device with KNX Data Secure behind a simulated interface, telegram by telegram: it answers only
what is secured with the key it has, takes a new Tool Key, and can lose an answer or vanish then."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from xknx import XKNX
from xknx.cemi.cemi_frame import CEMILData
from xknx.telegram import tpci
from xknx.telegram.apci import (
    APCI,
    DeviceDescriptorRead,
    DeviceDescriptorResponse,
    FunctionPropertyCommand,
    FunctionPropertyExtCommand,
    PropertyExtValueWriteCon,
    PropertyValueWrite,
    Restart,
    SecureAPDU,
)

from packages.download.tests.extended_properties_support import ExtendedDevice
from xknxeditor.app.plugins.connection.tests.simulated_device import SimulatedDevice
from xknxeditor.download.data_secure import SYNC_REQ_SCF, SecureProgrammingError

_SECURITY_OBJECT = 17
_PID_SECURITY_MODE = 51
_PID_TOOL_KEY = 56
#: Of the device object.
_PID_MAX_APDU_LENGTH = 56


def _now(coroutine: Coroutine[Any, Any, Any]) -> Any:
    """The result of a coroutine that waits for nothing."""
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    raise AssertionError("it waits")


class SecuredDevice(SimulatedDevice):
    """A System B device in factory state: its key is the FDSK ``fdsk``."""

    def __init__(self, xknx: XKNX, address: str, fdsk: bytes) -> None:
        super().__init__(xknx, address, tool_key=fdsk)
        self.fdsk = fdsk
        self.security_mode = False
        self.contents = ExtendedDevice()
        self.contents.descriptor = 0x07B0
        self.contents.object_types = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: _SECURITY_OBJECT}
        self.contents.table_references = {n: 0x1000 * n for n in range(1, 5)}
        self.contents.properties[0, _PID_MAX_APDU_LENGTH] = (254).to_bytes(2, "big")
        # Called when a Tool Key arrives, before the device takes it: whether it answers.
        self.on_tool_key: Callable[[], bool] = lambda: True
        self.takes_tool_key = True
        # Whether it ends the connection when it does not answer (3/3/4: after 6 s, here at once).
        self.ends_connection = True
        # Whether it answers the device descriptor read in the clear with FFFFh in Security Mode,
        # instead of not at all.
        self.tells_no_mask = False
        # What it was asked in the clear in Security Mode.
        self.asked_in_clear: list[APCI] = []
        # How many telegrams were secured with another key.
        self.unanswered = 0
        # The payloads it acted on.
        self.taken: list[APCI] = []

    def factory_reset(self) -> None:
        self.tool_key, self.security_mode = self.fdsk, False

    def _react(self, frame: CEMILData) -> None:
        if isinstance(frame.tpci, tpci.TConnect):
            self._sequence = 0
        if not self.present or not isinstance(frame.tpci, tpci.TDataConnected):
            return
        self._send(tpci.TAck(frame.tpci.sequence_number))
        payload = frame.payload
        secured = isinstance(payload, SecureAPDU)
        if isinstance(payload, SecureAPDU):
            try:
                if payload.scf.service is SYNC_REQ_SCF.service:
                    self._answer_sync(frame, payload)
                    return
                payload = APCI.from_knx(self._decrypted(frame, payload))
            except SecureProgrammingError:
                self.unanswered += 1  # another key: it says nothing
                self._end_connection()
                return
        elif self.security_mode:
            assert payload is not None
            self.asked_in_clear.append(payload)
            if self.tells_no_mask and isinstance(payload, DeviceDescriptorRead):
                refusal = self._numbered()
                refusal.payload = DeviceDescriptorResponse(descriptor=0, value=0xFFFF)
                self._receive(refusal)
                return
            self._end_connection()
            return
        assert payload is not None
        self.taken.append(payload)
        if self._is_tool_key(payload):
            assert isinstance(payload, PropertyExtValueWriteCon | PropertyValueWrite)
            answers = self.on_tool_key()
            if self.takes_tool_key:
                self.tool_key = payload.data
            if not answers:
                return
        if (
            isinstance(payload, FunctionPropertyCommand | FunctionPropertyExtCommand)
            and payload.property_id == _PID_SECURITY_MODE
        ):
            self.security_mode = payload.data[-1] == 1
        if isinstance(payload, Restart):
            self.restarts += 1
            return
        answer = _now(self.contents.request(payload, None))
        if secured:
            self._answer(answer.payload)
        else:
            plain = self._numbered()
            plain.payload = answer.payload
            self._receive(plain)

    def _end_connection(self) -> None:
        if self.ends_connection:
            self._send(tpci.TDisconnect())

    def _is_tool_key(self, payload: APCI) -> bool:
        if isinstance(payload, PropertyExtValueWriteCon):
            return (payload.interface_object_type, payload.property_id) == (
                _SECURITY_OBJECT,
                _PID_TOOL_KEY,
            )
        return (
            isinstance(payload, PropertyValueWrite)
            and payload.property_id == _PID_TOOL_KEY
            and self.contents.object_types.get(payload.object_index) == _SECURITY_OBJECT
        )
