"""An unload of a device with KNX Data Secure is a Master Reset: the result tells whether the
device confirmed it."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout

from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import ConnectionNotTaken, MasterResetRefused
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData

from .test_wire_audit import CaptureDevice, capture_application, capture_master


async def _unload(
    monkeypatch: pytest.MonkeyPatch, device: CaptureDevice, scope: DownloadScope
) -> DownloadResult:
    dl = importlib.import_module("xknxeditor.download.download")
    app, image = capture_application()
    monkeypatch.setattr(app.program, "is_secure_enabled", True)

    async def open_() -> CaptureDevice:
        return device

    async def close() -> None:
        pass

    monkeypatch.setattr(
        dl,
        "_connection_manager",
        lambda *_: SimpleNamespace(open=open_, close=close),
    )
    return await dl.download(
        cast(XKNX, object()),
        "1.1.5",
        app,
        image=image,
        master=cast(MasterData, SimpleNamespace(raw=capture_master())),
        scope=scope,
        max_apdu_length=15,
        expected_descriptor=0x07B0,
    )


# Erase code 7 leaves the individual address, and with it the Tool Key.
_SCOPES = [(DownloadScope.UNLOAD_ALL, 2, True), (DownloadScope.UNLOAD, 7, False)]


@pytest.mark.parametrize("process_time", [0, 3])
@pytest.mark.parametrize(("scope", "erase_code", "factory_reset"), _SCOPES)
async def test_a_confirmed_reset(
    monkeypatch: pytest.MonkeyPatch,
    scope: DownloadScope,
    erase_code: int,
    factory_reset: bool,
    process_time: int,
) -> None:
    device = CaptureDevice()
    device.master_reset_process_time = process_time
    result = await _unload(monkeypatch, device, scope)
    assert device.master_reset == (erase_code, 0)
    assert result.factory_reset is factory_reset
    assert not result.reset_unconfirmed


@pytest.mark.parametrize(
    "unanswered",
    [ManagementConnectionRefused, ManagementConnectionTimeout, ConnectionNotTaken],
)
@pytest.mark.parametrize(("scope", "erase_code", "_factory_reset"), _SCOPES)
async def test_a_reset_the_device_did_not_confirm(
    monkeypatch: pytest.MonkeyPatch,
    scope: DownloadScope,
    erase_code: int,
    _factory_reset: bool,
    unanswered: type[Exception],
) -> None:
    device = CaptureDevice()
    device.master_reset_unanswered = unanswered
    result = await _unload(monkeypatch, device, scope)
    assert device.master_reset == (erase_code, 0)
    assert not result.factory_reset
    assert result.reset_unconfirmed


async def test_a_refused_reset_fails_the_unload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = CaptureDevice()
    device.master_reset_error_code = 1
    with pytest.raises(MasterResetRefused, match="access denied"):
        await _unload(monkeypatch, device, DownloadScope.UNLOAD_ALL)
