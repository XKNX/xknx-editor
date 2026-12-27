"""A management session with a stand-in for the device."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest


def _patch_session(
    monkeypatch: pytest.MonkeyPatch, module: Any, device_max: int
) -> list[SimpleNamespace]:
    """Connect ``module``'s sessions to a device reporting ``device_max``; the programmers
    made are returned."""
    programmers: list[SimpleNamespace] = []

    def programmer(*_args: object, **_kwargs: object) -> SimpleNamespace:
        value = SimpleNamespace(
            max_apdu_length=15,
            read_max_apdu_length=AsyncMock(return_value=device_max),
        )
        programmers.append(value)
        return value

    manager = SimpleNamespace(open=AsyncMock(return_value=object()), close=AsyncMock())
    monkeypatch.setattr(module, "management_session", lambda *_args: manager)
    monkeypatch.setattr(module, "DeviceProgrammer", programmer)
    return programmers
