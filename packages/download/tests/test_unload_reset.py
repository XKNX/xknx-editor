"""An unload of a device with KNX Data Secure is a Master Reset: the result tells whether the
device confirmed it."""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionRefused, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import DeviceDescriptorRead, RestartMasterReset

from xknxeditor.download.data_secure import DeviceSecurity
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import (
    ConnectionNotTaken,
    FrameNotSent,
    MasterResetRefused,
    PartialDownloadError,
)
from xknxeditor.download.factory_image import FactoryImage
from xknxeditor.download.image import DownloadImage
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_disconnect_t import LdCtrlDisconnect
from xknxeditor.namespaces.intermediate.ld_ctrl_master_reset_t import LdCtrlMasterReset
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.prod import MasterData

from .test_factory_optimization import (
    _FACTORY,  # pyright: ignore[reportPrivateUsage]
    _PRODUCT_STAMP,  # pyright: ignore[reportPrivateUsage]
)
from .test_secure_config import _tables  # pyright: ignore[reportPrivateUsage]
from .test_wire_audit import CaptureDevice, capture_application, capture_master


class _HeldDevice(CaptureDevice):
    """Stops at the step ``held``: ``"descriptor"`` (before the reset), ``"reset"`` (it got the
    reset and has not answered), ``"closing"`` (the connection, after the reset) or
    ``"reopening"`` (the connection, for what follows the reset)."""

    def __init__(self, held: str) -> None:
        super().__init__()
        self.held = held
        self.reached = asyncio.Event()

    async def hold(self, step: str) -> None:
        if step == self.held and not self.reached.is_set():
            self.reached.set()
            await asyncio.Event().wait()

    async def request(self, payload: Any, expected: Any) -> Any:
        if isinstance(payload, DeviceDescriptorRead):
            await self.hold("descriptor")
        try:
            return await super().request(payload, expected)
        finally:
            if isinstance(payload, RestartMasterReset):
                await self.hold("reset")


async def _download(
    monkeypatch: pytest.MonkeyPatch,
    device: CaptureDevice,
    scope: DownloadScope,
    *,
    secure: bool = True,
    prepare: Callable[[DownloadImage], DownloadImage] = lambda image: image,
    **options: Any,
) -> DownloadResult:
    """Download to ``device``, which is gone from its address once it has got a reset that
    takes the address (erase code 2)."""
    dl = importlib.import_module("xknxeditor.download.download")
    app, image = capture_application()
    monkeypatch.setattr(app.program, "is_secure_enabled", secure)

    async def open_() -> CaptureDevice:
        if isinstance(device, _HeldDevice) and device.master_reset is not None:
            await device.hold("reopening")
        if device.master_reset == (2, 0):
            raise ManagementConnectionTimeout("no device at the old address")
        return device

    async def close() -> None:
        if isinstance(device, _HeldDevice):
            await device.hold("closing")

    monkeypatch.setattr(
        dl,
        "_connection_manager",
        lambda *_: SimpleNamespace(open=open_, close=close),
    )
    return await dl.download(
        cast(XKNX, object()),
        "1.1.5",
        app,
        image=prepare(image),
        master=cast(MasterData, SimpleNamespace(raw=capture_master())),
        scope=scope,
        max_apdu_length=15,
        expected_descriptor=0x07B0,
        **options,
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
    result = await _download(monkeypatch, device, scope)
    assert device.master_reset == (erase_code, 0)
    assert result.factory_reset is factory_reset
    assert not result.reset_unconfirmed


@pytest.mark.parametrize(
    "unanswered", [ManagementConnectionRefused, ManagementConnectionTimeout]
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
    result = await _download(monkeypatch, device, scope)
    assert device.master_reset == (erase_code, 0)
    assert not result.factory_reset
    assert result.reset_unconfirmed


@pytest.mark.parametrize("unsent", [ConnectionNotTaken, FrameNotSent])
@pytest.mark.parametrize("scope", [DownloadScope.UNLOAD_ALL, DownloadScope.UNLOAD])
async def test_a_reset_that_could_not_be_sent_fails_the_unload(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, unsent: type[Exception]
) -> None:
    # Nothing follows it that would find the device not reset.
    device = CaptureDevice()
    device.master_reset_unanswered = unsent
    with pytest.raises(unsent):
        await _download(monkeypatch, device, scope)


async def test_a_refused_reset_fails_the_unload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = CaptureDevice()
    device.master_reset_error_code = 1
    with pytest.raises(MasterResetRefused, match="access denied"):
        await _download(monkeypatch, device, DownloadScope.UNLOAD_ALL)


@pytest.mark.usefixtures("no_pauses")
async def test_a_download_goes_on_after_a_reset_that_is_not_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Some devices (Hager, mask 07B0, #130) restart without answering it. What follows in the
    # download finds a device that was not reset, so its result is not in doubt.
    dl = importlib.import_module("xknxeditor.download.download")
    resolve = dl._resolve_controls

    def with_reset(*args: Any) -> list[object]:
        return [LdCtrlMasterReset(erase_code=5, channel_number=0), *resolve(*args)]

    monkeypatch.setattr(dl, "_resolve_controls", with_reset)
    device = CaptureDevice()
    device.master_reset_unanswered = ManagementConnectionTimeout
    result = await _download(monkeypatch, device, DownloadScope.APPLICATION)
    assert device.master_reset == (5, 0)
    assert LoadState.LOADED in device.load_states.values()
    assert not result.reset_unconfirmed
    assert not result.factory_reset


@pytest.fixture
def no_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    async def sleep(_seconds: float) -> None:
        pass

    monkeypatch.setattr("xknxeditor.download.procedure.asyncio.sleep", sleep)


def _with_secured_groups(image: DownloadImage) -> DownloadImage:
    return replace(image, security_tables=_tables())


def _with_factory_stamp(image: DownloadImage) -> DownloadImage:
    return replace(image, factory_image=FactoryImage(_FACTORY, _PRODUCT_STAMP))


_SECURITY: dict[str, Any] = {
    "security": DeviceSecurity(IndividualAddress("1.1.5"), bytes(range(16)))
}


@pytest.mark.usefixtures("no_pauses")
@pytest.mark.parametrize(
    ("prepare", "options"),
    [
        (_with_secured_groups, {"tool_key": bytes(range(16))}),
        (lambda image: image, {"disable_security": True}),
        (lambda image: image, {"routing_blocking": True}),
        (_with_factory_stamp, {}),
    ],
    ids=["secured groups", "security deactivated", "coupler", "factory stamp"],
)
@pytest.mark.parametrize("scope", [DownloadScope.UNLOAD_ALL, DownloadScope.UNLOAD])
async def test_the_reset_of_an_unload_is_all_the_device_gets(
    monkeypatch: pytest.MonkeyPatch,
    scope: DownloadScope,
    prepare: Callable[[DownloadImage], DownloadImage],
    options: dict[str, Any],
) -> None:
    # Whatever followed it would go to an address the device no longer has, or into the device
    # that was just emptied.
    device = CaptureDevice()
    result = await _download(
        monkeypatch, device, scope, prepare=prepare, **_SECURITY, **options
    )
    assert result.factory_reset is (scope is DownloadScope.UNLOAD_ALL)
    assert isinstance(device.sent[-1], RestartMasterReset)

    device = CaptureDevice()
    device.master_reset_unanswered = FrameNotSent
    with pytest.raises(FrameNotSent):
        await _download(
            monkeypatch, device, scope, prepare=prepare, **_SECURITY, **options
        )


@pytest.mark.usefixtures("no_pauses")
async def test_an_unload_procedure_with_a_reset_tells_whether_it_was_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # That of a TP/RF media coupler (mask 2920), without KNX Data Secure.
    dl = importlib.import_module("xknxeditor.download.download")
    monkeypatch.setattr(
        dl,
        "resolve_download_controls",
        lambda *_args, **_kwargs: [
            LdCtrlConnect(),
            LdCtrlMasterReset(erase_code=7, channel_number=0),
            LdCtrlDisconnect(),
        ],
    )
    for unanswered in (None, ManagementConnectionTimeout):
        device = CaptureDevice()
        device.master_reset_unanswered = unanswered
        result = await _download(
            monkeypatch, device, DownloadScope.UNLOAD, secure=False
        )
        assert result.reset_unconfirmed is (unanswered is not None)
        assert not result.factory_reset
    device = CaptureDevice()
    device.master_reset_unanswered = FrameNotSent
    with pytest.raises(FrameNotSent):
        await _download(monkeypatch, device, DownloadScope.UNLOAD, secure=False)
    # A refused one changed nothing either: the device is still loaded.
    device = CaptureDevice()
    device.master_reset_error_code = 1
    with pytest.raises(MasterResetRefused):
        await _download(monkeypatch, device, DownloadScope.UNLOAD, secure=False)


async def _canceled(
    monkeypatch: pytest.MonkeyPatch,
    device: _HeldDevice,
    scope: DownloadScope,
    **options: Any,
) -> DownloadResult:
    """The download canceled once it has reached the step the device is held at."""
    task = asyncio.create_task(_download(monkeypatch, device, scope, **options))
    async with asyncio.timeout(50):
        await device.reached.wait()
        task.cancel()
        return await task


_UNLOADS = [DownloadScope.UNLOAD_ALL, DownloadScope.UNLOAD]


@pytest.mark.parametrize("scope", _UNLOADS)
async def test_an_unload_canceled_while_the_reset_is_unanswered_is_not_confirmed(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    # The reset can't be called back: the device may have been reset.
    device = _HeldDevice("reset")
    result = await _canceled(monkeypatch, device, scope)
    assert device.master_reset is not None
    assert result.reset_unconfirmed
    assert not result.factory_reset


@pytest.mark.parametrize("scope", _UNLOADS)
async def test_an_unload_canceled_before_the_reset_is_canceled(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope
) -> None:
    device = _HeldDevice("descriptor")
    with pytest.raises(asyncio.CancelledError):
        await _canceled(monkeypatch, device, scope)
    assert device.master_reset is None


@pytest.mark.parametrize("scope", _UNLOADS)
@pytest.mark.parametrize("confirmed", [True, False])
async def test_an_unload_canceled_while_the_connection_closes_keeps_its_result(
    monkeypatch: pytest.MonkeyPatch, scope: DownloadScope, confirmed: bool
) -> None:
    device = _HeldDevice("closing")
    if not confirmed:
        device.master_reset_unanswered = ManagementConnectionTimeout
    result = await _canceled(monkeypatch, device, scope)
    assert result.reset_unconfirmed is not confirmed
    assert result.factory_reset is (confirmed and scope is DownloadScope.UNLOAD_ALL)


@pytest.mark.usefixtures("no_pauses")
@pytest.mark.parametrize("held", ["reset", "closing"])
async def test_a_download_canceled_in_a_reset_in_its_middle_ends(
    monkeypatch: pytest.MonkeyPatch, held: str
) -> None:
    dl = importlib.import_module("xknxeditor.download.download")
    resolve = dl._resolve_controls
    monkeypatch.setattr(
        dl,
        "_resolve_controls",
        lambda *args: [
            LdCtrlMasterReset(erase_code=5, channel_number=0),
            *resolve(*args),
        ],
    )
    device = _HeldDevice(held)
    with pytest.raises(PartialDownloadError, match="was canceled"):
        await _canceled(monkeypatch, device, DownloadScope.APPLICATION)
    assert isinstance(device.sent[-1], RestartMasterReset)


@pytest.mark.usefixtures("no_pauses")
@pytest.mark.parametrize("held", ["reset", "closing", "reopening"])
@pytest.mark.parametrize(
    ("scope", "after_reset"),
    [
        # That of a TP/RF media coupler (mask 2920); the address is written after it.
        (DownloadScope.UNLOAD_ALL, LdCtrlDisconnect()),
        (DownloadScope.UNLOAD, LdCtrlUnload(lsm_idx=1)),
    ],
    ids=["address", "control"],
)
async def test_canceling_an_unload_leaves_out_what_follows_its_reset(
    monkeypatch: pytest.MonkeyPatch,
    scope: DownloadScope,
    after_reset: object,
    held: str,
) -> None:
    dl = importlib.import_module("xknxeditor.download.download")
    monkeypatch.setattr(
        dl,
        "resolve_download_controls",
        lambda *_args, **_kwargs: [
            LdCtrlConnect(),
            LdCtrlMasterReset(erase_code=7, channel_number=0),
            after_reset,
        ],
    )
    device = _HeldDevice(held)
    result = await _canceled(monkeypatch, device, scope, secure=False)
    assert isinstance(device.sent[-1], RestartMasterReset)
    # The reset was sent, but the unload is not complete.
    assert result.reset_unconfirmed


async def test_canceling_an_unload_twice_keeps_its_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device = _HeldDevice("reset")
    closing = asyncio.Event()
    hold = device.hold

    async def held(step: str) -> None:
        if step == "closing" and not closing.is_set():
            closing.set()
            await asyncio.Event().wait()
        await hold(step)

    monkeypatch.setattr(device, "hold", held)
    task = asyncio.create_task(_download(monkeypatch, device, DownloadScope.UNLOAD_ALL))
    async with asyncio.timeout(50):
        await device.reached.wait()
        task.cancel()
        await closing.wait()
        task.cancel()
        assert (await task).reset_unconfirmed
