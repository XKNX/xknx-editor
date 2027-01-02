"""The DALI and MDT symbol sessions send frames within what the device and the interface take."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from xknxeditor.app import programming_dali, programming_mdt
from xknxeditor.app.tests.management_session_support import _patch_session
from xknxeditor.recover import identify


@pytest.mark.parametrize(
    ("device_max", "interface_max", "length"),
    [(254, None, 239), (254, 55, 55), (55, 248, 55), (254, 15, 15)],
)
async def test_a_dali_session_stays_within_the_interface(
    monkeypatch: pytest.MonkeyPatch,
    device_max: int,
    interface_max: int | None,
    length: int,
) -> None:
    programmers = _patch_session(monkeypatch, programming_dali, device_max)
    monkeypatch.setattr(
        programming_dali, "MdtDaliConnection", lambda programmer, *_a, **_k: programmer
    )
    monkeypatch.setattr(programming_dali, "MdtDaliCommissioner", lambda conn: conn)

    async def op(programmer: Any) -> int:
        return programmer.max_apdu_length

    assert (
        await programming_dali.run_dali_operation(
            object(),  # type: ignore[arg-type]
            "1.1.5",
            None,
            0,
            op,
            interface_max_apdu_length=interface_max,
        )
        == length
    )
    assert (
        await programming_dali.run_siemens_dali_operation(
            object(),  # type: ignore[arg-type]
            "1.1.5",
            None,
            op,
            interface_max_apdu_length=interface_max,
        )
        == length
    )
    assert len(programmers) == 2


@pytest.mark.parametrize(
    ("interface_max", "length"), [(None, 55), (248, 55), (40, 40), (15, 15)]
)
async def test_an_mdt_symbol_session_stays_within_the_interface(
    monkeypatch: pytest.MonkeyPatch, interface_max: int | None, length: int
) -> None:
    programmers = _patch_session(monkeypatch, programming_mdt, 254)
    seen: list[int] = []

    async def compare(programmer: Any, _profile: object, _symbols: object) -> dict:
        seen.append(programmer.max_apdu_length)
        return {}

    monkeypatch.setattr(
        identify,
        "read_application_id",
        AsyncMock(return_value=identify.AppId("M-0083", 0x008A, 0x25)),
    )
    monkeypatch.setattr(programming_mdt, "compare_symbols", compare)
    monkeypatch.setattr(programming_mdt, "validate_symbols", lambda *_a, **_k: None)
    monkeypatch.setattr(
        programming_mdt, "profile_for_application", lambda _app: object()
    )
    await programming_mdt.run_symbols(
        object(),  # type: ignore[arg-type]
        "1.1.76",
        None,
        "M-0083_A-008A-25-83B3",
        {},
        writes=False,
        interface_max_apdu_length=interface_max,
    )
    assert seen == [length]
    assert len(programmers) == 1
