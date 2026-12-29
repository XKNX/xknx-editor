"""Tests for Device Object dossier decoding."""

from __future__ import annotations

import pytest
from _fakes import FakeConnection
from xknx.exceptions import ManagementConnectionError
from xknx.telegram.apci import PropertyValueRead, PropertyValueResponse

from xknxeditor.download import DeviceProgrammer
from xknxeditor.download.ip_config import PID_FRIENDLY_NAME, friendly_name
from xknxeditor.recover.dossier import (
    _read,
    friendly_name_text,
    printable_text,
    read_dossier,
    read_friendly_name,
)


def test_ascii_extracts_order_number_stem_from_wrapped_bytes() -> None:
    # Hager AKH-0800: 0x22 '"' prefix, "0800", FFFF, structural tail. The longest
    # printable run (which includes the leading quote) carries the order number.
    assert printable_text(bytes.fromhex("2230383030FFFF020F31")) == '"0800'


def test_ascii_returns_whole_printable_value() -> None:
    assert printable_text(b"ITR524-16A\x00\x00") == "ITR524-16A"


def test_ascii_falls_back_to_hex_without_printable_run() -> None:
    assert printable_text(bytes([0x01, 0xFF, 0x02])) == "01FF02"


def test_ascii_empty_is_none() -> None:
    assert printable_text(b"\x00\x00") is None


class _FakeProgrammer:
    """Records read_property calls and replays a scripted sequence of results/exceptions."""

    def __init__(self, results: list[bytes | Exception]) -> None:
        self._results = results
        self.calls = 0

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        result = self._results[self.calls]
        self.calls += 1
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.asyncio
async def test_read_retries_transient_failure() -> None:
    # A telegram lost on the tunnel raises; the retry gets the real value instead of blanking it.
    programmer = _FakeProgrammer([ManagementConnectionError("lost"), b"\x01\x02"])
    result = await _read(programmer, 11, retry_delay=0.0)  # type: ignore[arg-type]
    assert result == b"\x01\x02"
    assert programmer.calls == 2


@pytest.mark.asyncio
async def test_read_does_not_retry_empty_success() -> None:
    # An absent property answers empty without erroring; that is final, no retry.
    programmer = _FakeProgrammer([b"", b"\xff"])
    result = await _read(programmer, 11, retry_delay=0.0)  # type: ignore[arg-type]
    assert result == b""
    assert programmer.calls == 1


@pytest.mark.asyncio
async def test_read_gives_up_after_attempts() -> None:
    programmer = _FakeProgrammer([ManagementConnectionError("x")] * 3)
    result = await _read(programmer, 11, attempts=3, retry_delay=0.0)  # type: ignore[arg-type]
    assert result == b""
    assert programmer.calls == 3


class _IpDevice(FakeConnection):
    """Answers the friendly name element by element: the property holds one octet each. Past
    ``answered`` octets it answers no elements, or with ``failure`` raises it."""

    answered = 30
    failure: Exception | None = None

    def _read_property(self, payload: PropertyValueRead) -> PropertyValueResponse:
        if payload.property_id != PID_FRIENDLY_NAME:
            return super()._read_property(payload)
        name = self.properties.get((payload.object_index, PID_FRIENDLY_NAME), b"")
        start = payload.start_index - 1
        if start >= self.answered and self.failure is not None:
            raise self.failure
        data = name[start : min(start + payload.count, self.answered)]
        return PropertyValueResponse(
            object_index=payload.object_index,
            property_id=payload.property_id,
            count=payload.count if data else 0,
            start_index=payload.start_index,
            data=data,
        )


def _name_reads(device: FakeConnection) -> list[tuple[int, int]]:
    return [
        (request.start_index, request.count)
        for request in device.requests
        if isinstance(request, PropertyValueRead)
        and request.property_id == PID_FRIENDLY_NAME
    ]


def test_a_friendly_name_is_the_text_up_to_its_end() -> None:
    assert friendly_name_text(friendly_name("Küche Router")) == "Küche Router"
    assert friendly_name_text(b"Router\x00\xff\xff") == "Router"
    assert friendly_name_text(bytes(30)) is None
    assert friendly_name_text(b"\x01\x02") is None


@pytest.mark.asyncio
async def test_an_ip_device_tells_its_name_in_frames_that_fit() -> None:
    name = "Router Küche Erdgeschoss Nord"
    device = _IpDevice(
        object_types={0: 0, 1: 11},
        properties={(1, PID_FRIENDLY_NAME): friendly_name(name)},
    )
    programmer = DeviceProgrammer(device)  # type: ignore[arg-type]

    assert await read_friendly_name(programmer) == name
    reads = _name_reads(device)
    per_frame = programmer.property_chunk_size(1)
    assert len(reads) > 1
    assert all(count <= per_frame for _start, count in reads)
    # One frame after another, up to the frame with the end of the name.
    assert [start for start, _count in reads] == [
        1 + sum(count for _start, count in reads[:i]) for i in range(len(reads))
    ]


@pytest.mark.asyncio
async def test_a_name_ends_with_the_frame_that_ends_it() -> None:
    device = _IpDevice(
        object_types={0: 0, 1: 11},
        properties={(1, PID_FRIENDLY_NAME): friendly_name("Router")},
    )
    programmer = DeviceProgrammer(device)  # type: ignore[arg-type]

    assert await read_friendly_name(programmer) == "Router"
    assert _name_reads(device) == [(1, programmer.property_chunk_size(1))]


@pytest.mark.asyncio
async def test_the_dossier_reads_only_the_device_object() -> None:
    device = _IpDevice(
        object_types={0: 0, 1: 11},
        properties={(1, PID_FRIENDLY_NAME): friendly_name("Router")},
    )

    dossier = await read_dossier(DeviceProgrammer(device))  # type: ignore[arg-type]

    assert dossier.friendly_name is None
    assert [
        (request.object_index, request.property_id)
        for request in device.requests
        if isinstance(request, PropertyValueRead)
    ] == [(0, 11), (0, 12), (0, 15), (0, 78)]


@pytest.mark.asyncio
async def test_an_ip_device_without_its_object_has_no_name() -> None:
    device = _IpDevice(object_types={0: 0})

    assert await read_friendly_name(DeviceProgrammer(device)) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "failure", [None, ManagementConnectionError("no PropertyValueResponse received")]
)
@pytest.mark.asyncio
async def test_a_name_not_told_in_full_is_none(failure: Exception | None) -> None:
    # The first frame alone would make a name cut short.
    device = _IpDevice(
        object_types={0: 0, 1: 11},
        properties={(1, PID_FRIENDLY_NAME): friendly_name("Router Keller Nord")},
    )
    programmer = DeviceProgrammer(device)  # type: ignore[arg-type]
    device.answered = programmer.property_chunk_size(1)
    device.failure = failure

    assert await read_friendly_name(programmer) is None
    assert len(_name_reads(device)) == 2


@pytest.mark.asyncio
async def test_an_object_past_the_index_is_read_in_extended_frames() -> None:
    from xknxeditor.download.programmer import extended_object_index

    stored = friendly_name("Router Keller Nord")
    counts: list[int] = []

    class Programmer:
        async def locate_object(self, _object_type: int) -> int:
            return extended_object_index(11, 1)

        def property_chunk_size(self, _element_size: int) -> int:
            return 10

        def extended_property_chunk_size(self, _element_size: int) -> int:
            return 6

        async def read_property(
            self, _index: int, _property_id: int, *, count: int, start_index: int
        ) -> bytes:
            counts.append(count)
            return stored[start_index - 1 : start_index - 1 + count]

    assert await read_friendly_name(Programmer()) == "Router Keller Nord"  # type: ignore[arg-type]
    assert counts == [6, 6, 6, 6]
