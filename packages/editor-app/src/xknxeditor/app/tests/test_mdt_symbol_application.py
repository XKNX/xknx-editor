"""Programming MDT symbols first checks which application the device at the address runs."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from xknxeditor.app import programming_mdt
from xknxeditor.recover.identify import (
    OBJECT_TYPE_APPLICATION_PROGRAM,
    PID_PROGRAM_VERSION,
)
from xknxeditor.vendor.mdt import encode_symbol, profile_for_application

SMART = "M-0083_A-008A-25-83B3"
SAME = bytes.fromhex("0083008A25")
OTHER_VERSION = bytes.fromhex("0083008A24")
OTHER_APPLICATION = bytes.fromhex("0083004125")
UNPROGRAMMED = bytes(5)


class _Device:
    """A stand-in that answers property reads and records what would change a device."""

    def __init__(self, application: bytes, checksum: bytes) -> None:
        self.application = application
        self.checksum = checksum
        self.calls: list[tuple[Any, ...]] = []
        self.max_apdu_length = 15

    async def read_max_apdu_length(self) -> int:
        return 254

    async def locate_object(self, object_type: int) -> int:
        assert object_type == OBJECT_TYPE_APPLICATION_PROGRAM
        return 3

    async def read_property(
        self, object_index: int, property_id: int, **_: int
    ) -> bytes:
        if (object_index, property_id) == (3, PID_PROGRAM_VERSION):
            self.calls.append(("application",))
            return self.application
        return b"\x02" if property_id == 152 else self.checksum

    async def write_property(
        self, object_index: int, property_id: int, _data: bytes, **_: int
    ) -> bytes:
        self.calls.append(("write", object_index, property_id))
        return b""

    async def restart(self) -> None:
        self.calls.append(("restart",))


def _session(
    monkeypatch: pytest.MonkeyPatch, application: bytes
) -> tuple[_Device, AsyncMock, dict[int, bytes]]:
    profile = profile_for_application(SMART)
    assert profile is not None
    data = encode_symbol(bytes(4096))
    device = _Device(application, data[512:][::-1])
    close = AsyncMock()
    monkeypatch.setattr(
        programming_mdt,
        "management_session",
        lambda *_: SimpleNamespace(open=AsyncMock(), close=close),
    )
    monkeypatch.setattr(programming_mdt, "DeviceProgrammer", lambda *_a, **_k: device)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    return device, close, dict.fromkeys(range(profile.slots), data)


async def _run(
    symbols: dict[int, bytes], *, writes: bool, synchronize: bool
) -> dict[int, bool] | int:
    return await programming_mdt.run_symbols(
        object(),  # type: ignore[arg-type]
        "1.1.76",
        None,
        SMART,
        symbols,
        writes=writes,
        synchronize=synchronize,
    )


@pytest.mark.parametrize(
    "application", [OTHER_VERSION, OTHER_APPLICATION, UNPROGRAMMED, b""]
)
@pytest.mark.parametrize(
    ("writes", "synchronize"), [(True, False), (False, True), (False, False)]
)
async def test_another_application_is_refused_before_any_write_or_restart(
    monkeypatch: pytest.MonkeyPatch,
    application: bytes,
    writes: bool,
    synchronize: bool,
) -> None:
    device, close, symbols = _session(monkeypatch, application)
    if writes:
        symbols = {5: symbols[5]}
    with pytest.raises(
        ValueError, match="Device application does not match the project"
    ):
        await _run(symbols, writes=writes, synchronize=synchronize)
    assert set(device.calls) == {("application",)}
    close.assert_awaited_once()


async def test_the_matching_application_is_read_before_the_symbols_are_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    device, close, symbols = _session(monkeypatch, SAME)
    assert await _run({5: symbols[5]}, writes=True, synchronize=False) == 1
    first_write = device.calls.index(("write", 5, 153))
    assert set(device.calls[:first_write]) == {("application",)}
    assert device.calls[first_write:] == [
        ("write", 5, 153),
        ("write", 5, 150),
        ("write", 5, 153),
        ("write", 5, 153),
        ("restart",),
    ]
    close.assert_awaited_once()
