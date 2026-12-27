from __future__ import annotations

from typing import Any

import pytest
from xknx import XKNX
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import IndividualAddress

import xknxeditor.download.session as session

from .conftest import FakeDevice


def _couplers(
    monkeypatch: pytest.MonkeyPatch, devices: dict[IndividualAddress, FakeDevice | None]
) -> list[tuple[IndividualAddress, Any]]:
    """Fake sessions to the couplers: ``None`` for one that does not answer. Returns the
    sessions opened, with the security they were opened with."""
    opened: list[tuple[IndividualAddress, Any]] = []

    class _Manager:
        def __init__(self, address: IndividualAddress) -> None:
            self.address = address

        async def open(self) -> FakeDevice:
            device = devices[self.address]
            if device is None:
                raise ManagementConnectionError("no answer")
            return device

        async def close(self) -> None:
            pass

    def fake_session(
        xknx: XKNX,
        address: IndividualAddress,
        security: object,
        *,
        connectionless: bool = False,
        routed: bool = True,
    ) -> _Manager:
        assert not routed
        opened.append((address, security))
        return _Manager(address)

    monkeypatch.setattr(session, "management_session", fake_session)
    return opened
