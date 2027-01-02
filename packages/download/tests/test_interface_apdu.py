"""Frames stay within the connecting interface's maximum APDU length, and a long memory read
that gets no response is repeated with standard-size blocks (issue #95: a device reporting a
254-octet APDU behind an interface that drops long frames)."""

from __future__ import annotations

import importlib
from typing import Any, ClassVar, cast

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import MemoryRead, MemoryResponse

from xknxeditor.download.download import (
    _apdu_settings,  # pyright: ignore[reportPrivateUsage]
    preflight,
)
from xknxeditor.download.errors import LoadStateError, MemoryReadNotAnswered
from xknxeditor.download.programmer import (
    ApduRestriction,
    DeviceProgrammer,
    apdu_restriction,
    negotiated_apdu_length,
)

download_module = importlib.import_module("xknxeditor.download.download")


def test_negotiated_apdu_length_caps_at_the_interface() -> None:
    # No interface limit: the device maximum, capped at the communication ceiling.
    assert negotiated_apdu_length(55) == 55
    assert negotiated_apdu_length(254) == 239
    # The interface limit wins when it is the smaller.
    assert negotiated_apdu_length(254, 55) == 55
    assert negotiated_apdu_length(55, 15) == 15
    # Never below the mandatory standard frame, whatever the device or interface reports.
    assert negotiated_apdu_length(8) == 15
    assert negotiated_apdu_length(254, 10) == 15


def test_apdu_restriction_names_what_limits_the_negotiated_length() -> None:
    # A device reporting less than the path carries restricts it.
    assert apdu_restriction(55) is ApduRestriction.DEVICE
    assert apdu_restriction(40, 55) is ApduRestriction.DEVICE
    assert apdu_restriction(8, 15) is ApduRestriction.DEVICE
    # An interface carrying less than the device takes, also a standard-frame one.
    assert apdu_restriction(254, 15) is ApduRestriction.INTERFACE
    assert apdu_restriction(55, 55) is ApduRestriction.INTERFACE
    # Above the interface the communication ceiling of 239 octets.
    assert apdu_restriction(254) is ApduRestriction.SETTINGS
    assert apdu_restriction(254, 254) is ApduRestriction.SETTINGS
    assert DeviceProgrammer(_DroppingConnection(15)).apdu_restricted_by is (
        ApduRestriction.SETTINGS
    )


def test_negotiation_stays_within_the_interface() -> None:
    assert _apdu_settings(None) == (239, True)
    assert _apdu_settings(None, 55) == (55, True)
    assert _apdu_settings(None, 254) == (239, True)
    # An interface reporting less than the standard frame still gets the standard length.
    assert _apdu_settings(None, 10) == (15, True)
    # A fixed length is used as given.
    assert _apdu_settings(60, 55) == (60, False)


class _DroppingConnection:
    """Answers A_Memory_Read up to ``longest`` octets; a longer response never arrives, as
    when the interface drops a frame longer than it accepts."""

    def __init__(self, longest: int) -> None:
        self.longest = longest
        self.counts: list[int] = []

    async def send_data(self, payload: object, wait_for_ack: bool = True) -> None:
        raise AssertionError("unexpected send_data")

    async def request(self, payload: object, expected: object) -> Telegram:
        assert isinstance(payload, MemoryRead)
        self.counts.append(payload.count)
        if payload.count > self.longest:
            raise ManagementConnectionTimeout(
                "Timeout while waiting for <class 'xknx.telegram.apci.MemoryResponse'>"
            )
        return Telegram(
            destination_address=IndividualAddress("1.1.1"),
            payload=MemoryResponse(address=payload.address, data=bytes(payload.count)),
        )


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("xknxeditor.download.programmer._TRANSIENT_RETRY_DELAY", 0.0)


async def test_a_long_read_without_response_is_reported_for_a_retry() -> None:
    connection = _DroppingConnection(longest=26)
    programmer = DeviceProgrammer(connection, max_apdu_length=239)
    with pytest.raises(MemoryReadNotAnswered, match="0x018c"):
        await programmer.read_memory(0x018C, 1990)
    assert connection.counts[0] == 63


async def test_a_short_read_without_response_stays_a_connection_error() -> None:
    connection = _DroppingConnection(longest=0)
    programmer = DeviceProgrammer(connection, max_apdu_length=239)
    with pytest.raises(ManagementConnectionError):
        await programmer.read_memory(0x0100, 8)


async def test_standard_blocks_are_answered() -> None:
    connection = _DroppingConnection(longest=26)
    programmer = DeviceProgrammer(connection, max_apdu_length=239)
    programmer.max_memory_service_count = 12
    data = await programmer.read_memory(0x018C, 1990)
    assert len(data) == 1990
    assert max(connection.counts) == 12


class _Runner:
    """Records how each preflight attempt is set up; the first attempt's long read gets no
    response."""

    attempts: ClassVar[list[dict[str, Any]]] = []
    error: ClassVar[Exception]

    def __init__(self, *args: object, **kwargs: Any) -> None:
        self.kwargs = kwargs
        _Runner.attempts.append(kwargs)

    async def preflight(self, read_more: object = None) -> str:
        if self.kwargs["memory_service_count"] is None:
            raise _Runner.error
        return "report"

    lost_frame = 55

    def shorter_memory_service_count(self, lost: int) -> int | None:
        assert lost == self.lost_frame
        return 15


class _Manager:
    closed = 0

    async def close(self) -> None:
        _Manager.closed += 1


@pytest.mark.parametrize(
    "error",
    [
        MemoryReadNotAnswered("no response to a 52-octet read"),
        ManagementConnectionTimeout("no response to a property read"),
        # The lost answer was the list of the interface objects.
        LoadStateError("interface object type 3 occurrence 0 not found"),
    ],
)
async def test_preflight_retries_with_smaller_blocks_within_the_interface(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    _Runner.attempts = []
    _Runner.error = error
    _Manager.closed = 0

    async def same_image(*args: object, **_kwargs: object) -> object:
        return args[3]

    async def same_scope(*args: Any) -> object:
        return download_module._ScopeCheck(args[5])  # pyright: ignore[reportPrivateUsage]

    monkeypatch.setattr(download_module, "LoadProcedureRunner", _Runner)
    monkeypatch.setattr(download_module, "_connection_manager", lambda *a: _Manager())
    monkeypatch.setattr(download_module, "_device_association_format", same_image)
    monkeypatch.setattr(download_module, "_partial_scope", same_scope)
    monkeypatch.setattr(download_module, "_resolve_controls", lambda *a, **k: [])
    monkeypatch.setattr(download_module, "_object_types", lambda *a: {})
    monkeypatch.setattr(download_module, "_authorize_levels", lambda *a: 0)

    async def report(learned: int | None = None) -> object:
        return await preflight(
            cast(Any, None),
            "1.1.1",
            cast(Any, None),
            image=cast(Any, object()),
            memory_service_count=learned,
            interface_max_apdu_length=55,
        )

    assert await report() == "report"
    assert [a["memory_service_count"] for a in _Runner.attempts] == [None, 15]
    assert all(a["max_apdu_length"] == 55 for a in _Runner.attempts)
    assert _Manager.closed == 2
    # With the limit a download has found, no frame is lost first.
    _Runner.attempts = []
    assert await report(learned=15) == "report"
    assert [a["memory_service_count"] for a in _Runner.attempts] == [15]
