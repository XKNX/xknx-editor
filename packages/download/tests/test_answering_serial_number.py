"""A full download reads the serial number of the device that already has the address, before it
writes anything, so that the project can note it, and asks when it is not the project's."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import PropertyValueRead

from xknxeditor.download import commissioning
from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    SerialNumberDeclined,
    SerialNumberDiffers,
    SerialNumberTakenOver,
)
from xknxeditor.download.mask_check import IncompatibleMaskVersion
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData

from .test_device_mask import (
    _writes,  # pyright: ignore[reportPrivateUsage]
)
from .test_wire_audit import CaptureDevice, capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_SERIAL = bytes.fromhex("00FA12345678")


def _reads_serial_number(payload: object) -> bool:
    return isinstance(payload, PropertyValueRead) and (
        payload.object_index,
        payload.property_id,
    ) == (0, 11)


class _Device(CaptureDevice):
    """Notes what it was sent before its serial number was read."""

    def __init__(self, serial: bytes | None = _SERIAL) -> None:
        super().__init__()
        self.sent_before: list[object] | None = None
        if serial is not None:
            self.properties[0, 11] = serial

    async def request(self, payload: Any, expected: Any) -> Any:
        if _reads_serial_number(payload):
            self.sent_before = list(self.sent)
        return await super().request(payload, expected)


async def _download(
    monkeypatch: pytest.MonkeyPatch,
    device: CaptureDevice,
    scope: DownloadScope = DownloadScope.FULL,
    **options: Any,
) -> DownloadResult:
    app, image = capture_application()

    async def open_() -> CaptureDevice:
        return device

    async def close() -> None:
        return None

    monkeypatch.setattr(
        dl,
        "_connection_manager",
        lambda _xknx, _address, security: SimpleNamespace(
            open=open_, close=close, active_key=security and security.tool_key
        ),
    )
    return await dl.download(
        cast(XKNX, object()),
        "1.1.5",
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=capture_master())),
        scope=scope,
        commission=True,
        max_apdu_length=15,
        **options,
    )


@pytest.mark.usefixtures("no_programming_mode")
async def test_the_serial_number_is_read_before_anything_is_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _Device()
    result = await _download(monkeypatch, device)
    assert result.answering_serial_number == _SERIAL
    # That is not the one of a device that got its address in programming mode.
    assert result.serial_number is None
    assert device.sent_before is not None
    assert not any(payload in device.sent_before for payload in _writes(device))


@pytest.mark.usefixtures("no_programming_mode")
async def test_a_device_that_does_not_tell_it_is_downloaded_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Silent(_Device):
        async def request(self, payload: Any, expected: Any) -> Any:
            if _reads_serial_number(payload):
                raise ManagementConnectionTimeout("no response")
            return await super().request(payload, expected)

    for device in Silent(), _Device(b""):
        result = await _download(monkeypatch, device)
        assert result.answering_serial_number is None
        assert _writes(device)


@pytest.mark.usefixtures("no_programming_mode")
async def test_it_is_only_read_where_it_exists_and_for_a_full_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _Device()
    result = await _download(monkeypatch, device, DownloadScope.APPLICATION)
    assert result.answering_serial_number is None
    # A BCU 1 has no properties to read it from.
    monkeypatch.setattr(dl, "_property_services", lambda *_: False)
    result = await _download(monkeypatch, device)
    assert result.answering_serial_number is None
    assert device.sent_before is None


async def test_a_new_device_reports_the_one_read_in_programming_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def absent(*_: Any) -> None:
        return None

    async def program(*_: Any, **__: Any) -> bytes:
        return _SERIAL

    monkeypatch.setattr(dl, "_device_descriptor", absent)
    monkeypatch.setattr(commissioning, "program_individual_address", program)
    device = _Device()
    result = await _download(monkeypatch, device)
    assert result.serial_number == _SERIAL
    assert result.answering_serial_number is None
    assert device.sent_before is None


# Another device than the project's

_STORED = bytes.fromhex("00FA0A0B0C0D")
_KEY = bytes(range(16))


class _User:
    """Answers the question whether to load the device that answered."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[tuple[bytes, bytes]] = []

    async def __call__(self, found: bytes, stored: bytes) -> bool:
        self.asked.append((found, stored))
        return self.answer


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("answer", [False, True])
async def test_another_device_is_only_loaded_after_a_yes(
    monkeypatch: pytest.MonkeyPatch, answer: bool, secured: bool
) -> None:
    device, user = _Device(), _User(answer)
    security = DeviceSecurity(IndividualAddress("1.1.5"), _KEY)
    with pytest.raises(
        SerialNumberTakenOver if answer else SerialNumberDeclined
    ) as error:
        await _download(
            monkeypatch,
            device,
            project_serial_number=_STORED,
            confirm_other_device=user,
            security=security if secured else None,
        )
    assert user.asked == [(_SERIAL, _STORED)]
    # Also after a yes: the download starts again with the serial number taken over.
    assert _writes(device) == []
    if isinstance(error.value, SerialNumberTakenOver):
        assert error.value.serial_number == _SERIAL
        assert error.value.has_address
        # The key it was reached with tells whose it is.
        assert error.value.key == (_KEY if secured else None)


async def test_another_device_stops_the_download_without_anyone_to_ask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _Device()
    with pytest.raises(SerialNumberDiffers) as error:
        await _download(monkeypatch, device, project_serial_number=_STORED)
    assert error.value.found == bytes.fromhex("00FA12345678")
    assert error.value.stored == bytes.fromhex("00FA0A0B0C0D")
    assert "00FA12345678" in str(error.value) and "00FA0A0B0C0D" in str(error.value)
    assert _writes(device) == []


@pytest.mark.usefixtures("no_programming_mode")
@pytest.mark.parametrize(
    ("found", "stored"),
    [
        (_SERIAL, _SERIAL),
        (_SERIAL, None),
        (b"", _STORED),
        # Numbers that cannot tell a device apart.
        (bytes(6), _STORED),
        (_SERIAL, bytes(6)),
    ],
)
async def test_nobody_is_asked_without_two_different_serial_numbers(
    monkeypatch: pytest.MonkeyPatch, found: bytes, stored: bytes | None
) -> None:
    device, user = _Device(found), _User(False)
    await _download(
        monkeypatch, device, project_serial_number=stored, confirm_other_device=user
    )
    assert user.asked == []
    assert _writes(device)


async def test_a_device_of_another_type_is_refused_without_a_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device, user = _Device(), _User(True)
    device.descriptor = 0x0701
    with pytest.raises(IncompatibleMaskVersion):
        await _download(
            monkeypatch,
            device,
            project_serial_number=_STORED,
            confirm_other_device=user,
        )
    assert user.asked == []
