"""Verify in the Recover window has the outcomes of a programming test, in its details and over MCP:
a device never counts as verified when a part was not compared."""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from xknx.telegram import IndividualAddress

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from editor_mcp.tools.connection import preflight_not_compared
from xknxeditor.app.plugins.recover import service as recover_service
from xknxeditor.app.plugins.recover.messages import S
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.programming import classify_preflight, preflight_verdict
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.preflight import (
    FunctionCall,
    LoadablePart,
    PartLoadState,
    PreflightReport,
    PropertyDiff,
    SegmentDiff,
)
from xknxeditor.recover import RecoveredDevice, RecoveredParameters

_TABLE = frozenset({0, 1})
_SAME = SegmentDiff(0x4400, b"\x01\x02", b"\x01\x02", table_bytes=_TABLE)
_OTHER = SegmentDiff(0x4500, b"\x01\x02", b"\x03\x04", table_bytes=_TABLE)
_SHORT = SegmentDiff(0x4600, b"\x01", b"\x01\x00", table_bytes=_TABLE)
_NOTHING = SegmentDiff(0x4700, b"", b"\x00\x00", table_bytes=_TABLE)
_COUNT = SegmentDiff(0x4800, b"\x9e", b"\x95", corrected_bytes=frozenset({0}))
_UNTOLD = PropertyDiff(object_index=4, property_id=9, current=b"", planned=b"\x00")
_CALL = FunctionCall(70, object_type=11, occurrence=1)
_UNLOADED = (PartLoadState(LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED),)


def _entry() -> RecoverEntry:
    application: Any = SimpleNamespace(id="M-00FA_A-0001-01-0000")
    return RecoverEntry(
        address="1.1.3",
        mask_version=0x07B0,
        application=application,
        recovered=RecoveredDevice(
            address="1.1.3",
            application_id=application.id,
            device_address=None,
            group_addresses=[],
            links=[],
            group_objects={},
            parameters=RecoveredParameters(values={}, unknown=[]),
        ),
    )


def _verify(
    monkeypatch: pytest.MonkeyPatch,
    service: RecoverService,
    outcome: PreflightReport | Exception,
) -> RecoverEntry:
    """The entry after Verify, whose comparison ends with ``outcome``."""

    async def compare(*_args: Any, **_kwargs: Any) -> PreflightReport:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(recover_service, "verify_recovered", compare)
    monkeypatch.setattr(recover_service, "_SETTLE_SECONDS", 0)
    monkeypatch.setattr(
        type(service._api.connection),
        "xknx",
        property(
            lambda _self: SimpleNamespace(current_address=IndividualAddress("1.1.250"))
        ),
    )
    entry = _entry()
    service.entries = [entry]
    asyncio.run(service._verify([entry]))
    return entry


@pytest.fixture
def recover(tmp_path: Path) -> tuple[Any, RecoverService]:
    ctx = _build_ctx(tmp_path)
    assert ctx.recover is not None
    return build_server(ctx), ctx.recover


def _status(mcp: Any) -> dict[str, Any]:
    async def read() -> dict[str, Any]:
        async with Client(mcp) as client:
            return (await _data(client, "recover_status"))["entries"][0]

    return asyncio.run(read())


_VERIFY_TEXTS = (
    "DETAIL_VERIFIED",
    "DETAIL_VERIFIED_BENIGN",
    "DETAIL_VERIFY_NOT_LOADED",
    "DETAIL_VERIFY_INCOMPLETE",
    "DETAIL_VERIFY_NOTHING_COMPARED",
)


@pytest.mark.parametrize(
    ("report", "result", "text"),
    [
        (PreflightReport((_SAME,), ()), "match", "DETAIL_VERIFIED"),
        (PreflightReport((_SAME, _COUNT), ()), "only_benign", "DETAIL_VERIFIED_BENIGN"),
        (PreflightReport((_SAME, _OTHER, _SHORT), ()), "different", None),
        (
            PreflightReport((_SAME,), (), load_states=_UNLOADED),
            "not_loaded",
            "DETAIL_VERIFY_NOT_LOADED",
        ),
        (
            PreflightReport((_SAME, _SHORT), ()),
            "incomplete",
            "DETAIL_VERIFY_INCOMPLETE",
        ),
        (
            PreflightReport((_SAME,), (_UNTOLD,)),
            "incomplete",
            "DETAIL_VERIFY_INCOMPLETE",
        ),
        (
            PreflightReport((_SAME,), (), function_calls=(_CALL,)),
            "incomplete",
            "DETAIL_VERIFY_INCOMPLETE",
        ),
        (
            PreflightReport((_NOTHING,), ()),
            "nothing_compared",
            "DETAIL_VERIFY_NOTHING_COMPARED",
        ),
        (
            PreflightReport((), ()),
            "nothing_compared",
            "DETAIL_VERIFY_NOTHING_COMPARED",
        ),
    ],
)
def test_verify_has_the_outcomes_of_a_programming_test(
    recover: tuple[Any, RecoverService],
    monkeypatch: pytest.MonkeyPatch,
    report: PreflightReport,
    result: str,
    text: str | None,
) -> None:
    mcp, service = recover
    parts = service.entry_detail(_verify(monkeypatch, service, report)).split(" | ")
    assert [n for n in _VERIFY_TEXTS if getattr(S, n) in parts] == (
        [text] if text else []
    )
    assert (S.DETAIL_VERIFY_DIFFERS(2) % {"count": 2} in parts) == (text is None)
    status = _status(mcp)
    assert status["verify_result"] == result
    assert result == preflight_verdict(
        report, classify_preflight(report, frozenset(), {})
    )
    # The same list as connection_evaluate_device returns.
    assert status["verify_not_compared"] == preflight_not_compared(report)
    assert status["verify_error"] is None


def test_what_verify_did_not_compare_is_listed(
    recover: tuple[Any, RecoverService], monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service = recover
    report = PreflightReport((_SAME, _SHORT), (_UNTOLD,), function_calls=(_CALL,))
    _verify(monkeypatch, service, report)
    assert _status(mcp)["verify_not_compared"] == [
        {"memory": "0x4600", "size": 2, "unread_bytes": 1},
        {"object": "4", "property": 9, "size": 1, "unread_bytes": 1},
        {"object": "type 11 #2", "property": 70, "function_property": True},
    ]


@pytest.mark.parametrize(
    ("error", "told"),
    [(ValueError("no answer"), "no answer"), (TimeoutError(), "TimeoutError")],
)
def test_a_verify_that_fails_says_why(
    recover: tuple[Any, RecoverService],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    told: str,
) -> None:
    mcp, service = recover
    entry = _verify(monkeypatch, service, error)
    assert S.DETAIL_VERIFY_FAILED % {"error": told} in service.entry_detail(entry)
    status = _status(mcp)
    assert (status["verify_error"], status["verify_result"]) == (told, None)
    assert (status["verify_changed_bytes"], status["verify_not_compared"]) == (None, [])
    # Another result read off the device: the failure was about the earlier one.
    assert entry.recovered is not None
    recover_service._take_result(entry, dataclasses.replace(entry.recovered))
    assert entry.verify_error is None
