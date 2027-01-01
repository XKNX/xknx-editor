"""A device that names its serial number, and downloads to it."""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.telegram import IndividualAddress
from xknx.telegram.apci import PropertyValueRead

from xknxeditor.download.download import DownloadResult
from xknxeditor.download.scope import DownloadScope
from xknxeditor.prod import MasterData

from .wire_audit_support import CaptureDevice, capture_application, capture_master

dl = importlib.import_module("xknxeditor.download.download")

_SERIAL = bytes.fromhex("00FA12345678")
_STORED = bytes.fromhex("00FA0A0B0C0D")
_KEY = bytes(range(16))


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

    def connected(self) -> None:
        """A new connection to the device was opened."""


class _User:
    """Answers the question whether to load the device that answered."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[tuple[bytes, bytes]] = []

    async def __call__(self, found: bytes, stored: bytes) -> bool:
        self.asked.append((found, stored))
        return self.answer


async def _download(
    monkeypatch: pytest.MonkeyPatch,
    device: _Device,
    scope: DownloadScope = DownloadScope.FULL,
    **options: Any,
) -> DownloadResult:
    app, image = capture_application()

    async def open_() -> CaptureDevice:
        device.connected()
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
        cast(XKNX, SimpleNamespace(current_address=IndividualAddress("1.1.250"))),
        "1.1.5",
        app,
        image=image,
        master=cast(
            MasterData, SimpleNamespace(raw=capture_master(), manufacturers={})
        ),
        scope=scope,
        commission=True,
        **{"max_apdu_length": 15, **options},
    )
