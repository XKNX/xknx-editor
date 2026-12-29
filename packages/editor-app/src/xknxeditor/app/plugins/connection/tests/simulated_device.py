"""A KNX device behind a simulated interface, for a real ``XKNX``: it takes connections and
restarts, and answers a Master Reset as told, in the clear or secured with its Tool Key."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from xknx import XKNX
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.secure.data_secure_asdu import SecureData
from xknx.telegram import IndividualAddress, Telegram, tpci
from xknx.telegram.apci import (
    APCI,
    PropertyValueRead,
    PropertyValueResponse,
    Restart,
    RestartMasterReset,
    RestartMasterResetResponse,
    SecureAPDU,
)

from xknxeditor.download.data_secure import (
    DATA_SCF,
    SYNC_REQ_SCF,
    SYNC_RES_SCF,
    _BlockFields,  # pyright: ignore[reportPrivateUsage]
    _decrypt,  # pyright: ignore[reportPrivateUsage]
    _encrypt,  # pyright: ignore[reportPrivateUsage]
)

# What the device does with a Master Reset: answer it (``error_code`` and ``process_time``),
# acknowledge it and stay silent, drop the connection at once, or not react at all.
Answer = Literal["response", "ack", "disconnect", "nothing"]
# How the first read of the serial number fails.
SerialFault = Literal["lost", "disconnect"]


class SimulatedDevice:
    """The device at ``address``; ``present`` is whether the interface confirms its frames
    positively, ``tool_key`` the key it is secured with."""

    def __init__(
        self,
        xknx: XKNX,
        address: str,
        *,
        answer: Answer = "response",
        error_code: int = 0,
        process_time: int = 0,
        present: bool = True,
        tool_key: bytes | None = None,
        serial: bytes | None = None,
        serial_fault: SerialFault | None = None,
    ) -> None:
        self.xknx = xknx
        self.address = IndividualAddress(address)
        self.answer = answer
        self.error_code = error_code
        self.process_time = process_time
        self.present = present
        self.tool_key = tool_key
        # Its serial number; a read gets no answer without one.
        self.serial = serial
        self.serial_fault = serial_fault
        self.serial_reads = 0
        # Every frame sent to the device, the erase code of each reset it got, and how many
        # restarts.
        self.frames: list[CEMILData] = []
        self.resets: list[int] = []
        self.restarts = 0
        self._sequence = 0
        self._secure_sequence = 0x100
        xknx.knxip_interface = self  # type: ignore[assignment]

    @property
    def connections(self) -> int:
        """How often a connection to the device was opened."""
        return sum(isinstance(frame.tpci, tpci.TConnect) for frame in self.frames)

    async def send_cemi(self, cemi: CEMIFrame) -> None:
        """The interface's side: confirm the frame, then let the device react to it."""
        data = cemi.data
        assert isinstance(data, CEMILData)
        self.frames.append(data)
        confirmation = CEMIFrame.from_knx(cemi.to_knx())
        confirmation.code = CEMIMessageCode.L_DATA_CON
        assert isinstance(confirmation.data, CEMILData)
        confirmation.data.flags.confirm_error = not self.present
        loop = asyncio.get_running_loop()
        loop.call_soon(self.xknx.cemi_handler.handle_cemi_frame, confirmation)
        if self.present:
            loop.call_soon(self._react, data)

    def _react(self, frame: CEMILData) -> None:
        if isinstance(frame.tpci, tpci.TConnect):
            self._sequence = 0
        if not isinstance(frame.tpci, tpci.TDataConnected):
            return
        payload = frame.payload
        if isinstance(payload, SecureAPDU):
            if payload.scf.service is SYNC_REQ_SCF.service:
                self._send(tpci.TAck(frame.tpci.sequence_number))
                self._answer_sync(frame, payload)
                return
            payload = APCI.from_knx(self._decrypted(frame, payload))
        if isinstance(payload, PropertyValueRead):
            assert (payload.object_index, payload.property_id) == (0, 11)
            self.serial_reads += 1
            fault, self.serial_fault = self.serial_fault, None
            if fault == "disconnect":
                self._send(tpci.TDisconnect())
            elif fault == "lost":
                self._send(tpci.TAck(frame.tpci.sequence_number))
            elif self.serial is not None:
                self._send(tpci.TAck(frame.tpci.sequence_number))
                self._answer(PropertyValueResponse(0, 11, 1, 1, self.serial))
            return
        if isinstance(payload, Restart):
            self.restarts += 1
            return
        if not isinstance(payload, RestartMasterReset):
            return
        self.resets.append(payload.erase_code)
        if self.answer == "disconnect":
            self._send(tpci.TDisconnect())
        elif self.answer != "nothing":
            self._send(tpci.TAck(frame.tpci.sequence_number))
            if self.answer == "response":
                self._answer(
                    RestartMasterResetResponse(self.error_code, self.process_time)
                )

    def _frame(self, control: tpci.TPCI, payload: APCI | None = None) -> CEMILData:
        return CEMILData.init_from_telegram(
            Telegram(
                source_address=self.address,
                destination_address=self.xknx.current_address,
                tpci=control,
                payload=payload,
            ),
            src_addr=self.address,
        )

    def _send(self, control: tpci.TPCI, payload: APCI | None = None) -> None:
        self._receive(self._frame(control, payload))

    def _receive(self, data: CEMILData) -> None:
        self.xknx.cemi_handler.handle_cemi_frame(
            CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data)
        )

    def _numbered(self) -> CEMILData:
        frame = self._frame(tpci.TDataConnected(self._sequence))
        self._sequence = (self._sequence + 1) % 16
        return frame

    def _answer(self, payload: APCI) -> None:
        frame = self._numbered()
        if self.tool_key is None:
            frame.payload = payload
        else:
            nonce = self._secure_sequence.to_bytes(6, "big")
            self._secure_sequence += 1
            self._secure(frame, DATA_SCF, nonce, nonce, bytes(payload.to_knx()))
        self._receive(frame)

    def _secure(
        self, frame: CEMILData, scf: Any, nonce: bytes, sequence: bytes, plain: bytes
    ) -> None:
        assert self.tool_key is not None
        cipher, mac = _encrypt(
            key=self.tool_key,
            fields=_BlockFields(frame),
            nonce=nonce,
            additional_data=scf.to_knx(),
            payload=plain,
        )
        frame.payload = SecureAPDU(
            scf=scf,
            secured_data=SecureData(
                sequence_number_bytes=sequence,
                secured_apdu=cipher,
                message_authentication_code=mac,
            ),
        )

    def _decrypted(self, frame: CEMILData, payload: SecureAPDU) -> bytes:
        assert self.tool_key is not None
        return _decrypt(
            key=self.tool_key,
            fields=_BlockFields(frame),
            nonce=payload.secured_data.sequence_number_bytes,
            additional_data=payload.scf.to_knx(),
            cipher=payload.secured_data.secured_apdu,
            mac=payload.secured_data.message_authentication_code,
        )

    def _answer_sync(self, frame: CEMILData, payload: SecureAPDU) -> None:
        assert self.tool_key is not None
        challenge = _decrypt(
            key=self.tool_key,
            fields=_BlockFields(frame),
            nonce=payload.secured_data.sequence_number_bytes,
            additional_data=payload.scf.to_knx() + bytes(6),
            cipher=payload.secured_data.secured_apdu[6:],
            mac=payload.secured_data.message_authentication_code,
        )
        random = bytes.fromhex("AAAAAAAAAAAA")
        response = self._numbered()
        self._secure(
            response,
            SYNC_RES_SCF,
            random,
            bytes(a ^ b for a, b in zip(challenge, random, strict=True)),
            self._secure_sequence.to_bytes(6, "big") + (0x200).to_bytes(6, "big"),
        )
        self._receive(response)
