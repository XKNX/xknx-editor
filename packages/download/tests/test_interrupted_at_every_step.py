"""A download disturbed at each of its steps. It never reports success for a device that differs,
says when the device may be partially loaded, and a full download afterwards restores the device.
A secure one tells which Tool Key the device can hold, so it is still reached with another key in
the project."""

from __future__ import annotations

import asyncio
import functools
import importlib
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import APCI, PropertyExtValueWriteCon

from xknxeditor.download.crc import segment_crc
from xknxeditor.download.data_secure import DeviceSecurity, SecureProgrammingError
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import ManagementAckTimeout, PartialDownloadError
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData, load
from xknxeditor.prod.application import parse_application_xml

from .conftest import FakeDevice
from .test_extended_properties import ExtendedDevice
from .test_parameters_download_tables import _XML as _BCU2_XML
from .test_parameters_download_tables import _image as _bcu2_image
from .test_wire_audit import (
    WIRE,
    CaptureDevice,
    capture_application,
    capture_master,
)

_ADDRESS = "1.1.5"
_PID_DEVICE_CONTROL = 14
_PID_TOOL_KEY = 56
_FDSK = bytes(range(48, 64))
_FIRST_KEY = bytes(range(16))
_SECOND_KEY = bytes(range(16, 32))

# Read once for all tests: they only read them.
_application = functools.cache(capture_application)
_master = functools.cache(capture_master)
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


# What the System B device goes through.
_LOST_OR_CANCELED = [d for d in _Disturbance if d is not _Disturbance.REFUSED]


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
        self.object_types[max(self.object_types) + 1] = 17
        self._extended = ExtendedDevice()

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
    monkeypatch.setattr(_download, "_memory_cap_ladder", lambda *_: (None, 12))
    monkeypatch.setattr("xknxeditor.download.programmer._TRANSIENT_RETRY_DELAY", 0.0)


async def _run(device: _Device, scope: DownloadScope, **options: Any) -> DownloadResult:
    app, image = _application()
    task = asyncio.create_task(
        _download.download(
            cast(XKNX, device),
            _ADDRESS,
            app,
            image=image,
            master=cast(MasterData, SimpleNamespace(raw=_master())),
            scope=scope,
            **{"max_apdu_length": 15, "expected_descriptor": 0x07B0, **options},
        )
    )
    device.cancel = task.cancel
    try:
        return await task
    except Exception as error:
        error.add_note(f"disturbed at telegram {device.count}: {device.disturbed}")
        raise


@pytest.mark.parametrize("disturbance", _LOST_OR_CANCELED)
@pytest.mark.parametrize("scope", [DownloadScope.FULL, DownloadScope.PARAMETERS])
async def test_a_disturbed_download_is_told_and_can_be_repeated(
    scope: DownloadScope, disturbance: _Disturbance
) -> None:
    undisturbed, full = _Device(), _Device()
    before = undisturbed.state()
    await _run(undisturbed, scope)
    await _run(full, DownloadScope.FULL)
    # Else a write that gets lost would not show.
    assert undisturbed.state() != before
    for row in WIRE.values():
        data = bytes.fromhex(row["data"])
        assert [full.memory[row["base"] + n] for n in range(len(data))] == list(data)
    wrong: list[str] = []
    for step in range(1, undisturbed.count + 1):
        device = _Device(step, disturbance)
        said = ""
        try:
            await _run(device, scope)
        except PartialDownloadError:
            pass
        except (ManagementConnectionError, asyncio.CancelledError):
            if device.state() != before:
                said = "did not say that it had begun to write"
        else:
            if device.state() != undisturbed.state():
                said = "reported success for another content"
        if said:
            wrong.append(f"step {step} ({device.disturbed}): {said}")
        device.recover()
        await _run(device, DownloadScope.FULL)
        if device.state() != full.state():
            wrong.append(f"step {step} ({device.disturbed}): not restored afterwards")
    assert wrong == []


class _Bcu2Device(_Disturbed):
    """It holds the product's parameters and group addresses, except for one parameter."""

    ADDRESS_TABLE_LENGTH = 0x0116
    PARAMETER = 0x0168

    def __init__(
        self, step: int | None = None, disturbance: _Disturbance | None = None
    ) -> None:
        super().__init__(descriptor=0x0020)
        self.load_states[3] = LoadState.LOADED
        self.properties[3, 13] = bytes.fromhex("00FA200010")
        self.memory.update(dict.fromkeys(range(0x00C8, 0x0500), 0))
        # The device's address and two group addresses.
        for offset, octet in enumerate(bytes.fromhex("03110508010802")):
            self.memory[self.ADDRESS_TABLE_LENGTH + offset] = octet
        self.disturb(step, disturbance)


_PRODUCT = (
    Path(__file__).parents[2]
    / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


@pytest.mark.parametrize(
    "disturbance", [_Disturbance.ANSWER_LOST, _Disturbance.TELEGRAM_LOST]
)
async def test_a_repeated_parameter_download_keeps_the_group_addresses(
    disturbance: _Disturbance,
) -> None:
    """The procedure of the mask sets the length of the address table to 1 while it loads: the
    repetition after a lost answer must not take that for the length to write back."""
    master = load(_PRODUCT).master
    xml = _BCU2_XML.replace("ProductProcedure", "DefaultProcedure")
    app = parse_application_xml(xml.encode(), "M-00FA")[0]
    image = _bcu2_image(app)

    async def run(device: _Bcu2Device) -> DownloadResult:
        return await _download.download(
            cast(XKNX, device),
            _ADDRESS,
            app,
            image=image,
            master=master,
            scope=DownloadScope.PARAMETERS,
            max_apdu_length=15,
        )

    undisturbed = _Bcu2Device()
    await run(undisturbed)
    assert undisturbed.memory[undisturbed.PARAMETER] == 42
    assert undisturbed.memory[undisturbed.ADDRESS_TABLE_LENGTH] == 3
    repeated = 0
    wrong: list[str] = []
    for step in range(1, undisturbed.count + 1):
        device = _Bcu2Device(step, disturbance)
        try:
            await run(device)
        except (PartialDownloadError, ManagementConnectionError):
            continue
        repeated += device.count > undisturbed.count
        if device.memory != undisturbed.memory:
            length = device.memory[device.ADDRESS_TABLE_LENGTH]
            wrong.append(f"step {step} ({device.disturbed}): length {length}")
    assert repeated > 1
    assert wrong == []


async def _secure(
    device: _Device, tool_key: bytes, held: bytes | None
) -> DownloadResult:
    """Download as the editor does: with the key the project noted for the device, else its FDSK,
    then the other keys it knows."""
    keys = [key for key in (tool_key, _FDSK, held) if key is not None]
    security = DeviceSecurity(IndividualAddress(_ADDRESS), held or _FDSK, keys)
    return await _run(
        device,
        DownloadScope.FULL,
        security=security,
        tool_key=tool_key,
        max_apdu_length=50,
        expected_descriptor=None,
    )


@pytest.mark.parametrize("disturbance", _LOST_OR_CANCELED)
async def test_a_device_is_reached_after_a_disturbed_secure_commissioning(
    disturbance: _Disturbance,
) -> None:
    undisturbed = _SecureDevice()
    result = await _secure(undisturbed, _FIRST_KEY, None)
    assert result.tool_key_loaded
    assert undisturbed.key == result.answered_key == _FIRST_KEY
    # The result may be logged.
    assert repr(_FIRST_KEY) not in repr(result)
    locked_out: list[str] = []
    for step in range(1, undisturbed.count + 1):
        device = _SecureDevice(step, disturbance)
        # The project notes the key as the device's when the device can hold it.
        try:
            noted = (await _secure(device, _FIRST_KEY, None)).tool_key_loaded
        except PartialDownloadError as error:
            noted = error.tool_key_sent
        except (ManagementConnectionError, asyncio.CancelledError):
            noted = False
        device.recover()
        # Secure commissioning switched off and on again gives the project another Tool Key.
        try:
            await _secure(device, _SECOND_KEY, _FIRST_KEY if noted else None)
        except SecureProgrammingError:
            locked_out.append(f"step {step} ({device.disturbed})")
        else:
            assert device.key == _SECOND_KEY, f"step {step} ({device.disturbed})"
    assert locked_out == []
