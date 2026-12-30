"""Tests for the low level device programmer."""

from __future__ import annotations

from typing import Any, cast

import pytest
from xknx.telegram.apci import (
    FilterTableOpen,
    FilterTableRead,
    FilterTableWrite,
    MemoryRead,
    MemoryWrite,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
)

from xknxeditor.download.errors import (
    CompareMismatch,
    InsufficientApduLength,
    LoadStateError,
    PropertyAccessRejected,
    UnexpectedAnswer,
    VerificationError,
)
from xknxeditor.download.load_state import (
    PID_LOAD_STATE_CONTROL,
    LoadEvent,
    LoadState,
    SegmentType,
    alloc_absolute_segment,
    start_loading,
    unload,
)
from xknxeditor.download.programmer import (
    PID_IO_LIST,
    PID_OBJECT_TYPE,
    PID_TABLE,
    DeviceProgrammer,
    swapped_key,
)

from .conftest import FakeDevice


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The load state polling's clock, moved on by each sleep instead of waiting: the
    seconds slept, one entry per sleep (their sum is the time)."""
    import asyncio
    import types

    from xknxeditor.download import programmer as programmer_module

    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(
        programmer_module, "time", types.SimpleNamespace(monotonic=lambda: sum(slept))
    )
    monkeypatch.setattr(asyncio, "sleep", sleep)
    return slept


class _KeyedDevice(FakeDevice):
    """A device granting an access level by the key presented (15, no access, for others)."""

    def __init__(self, levels: dict[int, int]) -> None:
        super().__init__()
        self.levels = levels

    async def request(self, payload: Any, expected: Any) -> Any:
        from xknx.telegram.apci import AuthorizeRequest

        if isinstance(payload, AuthorizeRequest):
            self.authorize_level = self.levels.get(payload.key, 15)
        return await super().request(payload, expected)


class _CappingConnection:
    """A connection that answers A_Memory_Read with at most ``cap`` octets.

    Models a device that limits its memory-read reply below the negotiated APDU.
    """

    def __init__(self, memory: bytes, cap: int) -> None:
        self._memory = memory
        self._cap = cap
        self.request_counts: list[int] = []

    async def send_data(self, payload: object, wait_for_ack: bool = True) -> None:
        raise AssertionError("unexpected send_data")

    async def request(self, payload: object, expected: object) -> object:
        from xknx.telegram import IndividualAddress, Telegram
        from xknx.telegram.apci import MemoryResponse

        assert isinstance(payload, MemoryRead)
        n = min(payload.count, self._cap)
        self.request_counts.append(payload.count)
        data = self._memory[payload.address : payload.address + n]
        return Telegram(
            destination_address=IndividualAddress("1.1.1"),
            payload=MemoryResponse(address=payload.address, data=data),
        )


async def test_read_memory_tolerates_short_replies() -> None:
    memory = bytes(range(20))
    connection = _CappingConnection(memory, cap=4)
    programmer = DeviceProgrammer(connection, max_apdu_length=55)  # asks up to 52
    result = await programmer.read_memory(0, 20)
    assert result == memory  # reassembled from 4-octet replies
    # A short reply costs no extra request: each one asks for the rest, never fewer.
    assert connection.request_counts == [20, 16, 12, 8, 4]


async def test_read_memory_raises_on_empty_reply() -> None:
    connection = _CappingConnection(b"", cap=0)
    programmer = DeviceProgrammer(connection, max_apdu_length=15)
    with pytest.raises(UnexpectedAnswer, match="no memory response"):
        await programmer.read_memory(0, 8)


async def test_read_until_refused_stops_where_the_device_does() -> None:
    device = FakeDevice()
    for i in range(20):
        device.memory[0x2000 + i] = i
    device.readable_end = 0x2000 + 14
    programmer = DeviceProgrammer(device, max_apdu_length=15)  # 12-octet blocks
    with pytest.raises(
        VerificationError, match="no memory response for address 0x200e"
    ):
        await programmer.read_memory(0x2000, 20)
    assert await programmer.read_memory_until_refused(0x2000, 20) == bytes(range(14))
    # the end of the table does not shrink the block size of later reads
    device.readable_end = None
    device.sent.clear()
    assert await programmer.read_memory(0x2000, 20) == bytes(range(20))
    reads = [p for p in device.sent if isinstance(p, MemoryRead)]
    assert [r.count for r in reads] == [12, 8]


async def test_read_until_refused_of_nothing_readable_is_empty() -> None:
    device = FakeDevice()
    device.readable_end = 0x2000
    programmer = DeviceProgrammer(device, max_apdu_length=15)
    assert await programmer.read_memory_until_refused(0x2000, 8) == b""


def test_memory_chunk_size_follows_apdu_by_default() -> None:
    # By default the classic memory chunk follows the negotiated APDU; a device that
    # cannot accept the full amount is handled by the no-ACK fallback, not a flat cap.
    assert DeviceProgrammer(FakeDevice(), max_apdu_length=15).memory_chunk_size == 12
    assert DeviceProgrammer(FakeDevice(), max_apdu_length=55).memory_chunk_size == 52


def test_memory_chunk_size_honours_lowered_cap() -> None:
    # The no-ACK fallback lowers the cap; the chunk then follows the smaller of the
    # cap and the APDU budget.
    programmer = DeviceProgrammer(FakeDevice(), max_apdu_length=55)
    programmer.max_memory_service_count = 15
    assert programmer.memory_chunk_size == 15


def test_memory_chunk_size_accounts_for_secure_overhead() -> None:
    # A Data Secure session adds 13 octets, so the plaintext ceiling shrinks by
    # 13 before the memory overhead is applied: 55 - 13 - 3 = 39.
    programmer = DeviceProgrammer(FakeDevice(), max_apdu_length=55, apdu_overhead=13)
    assert programmer.memory_chunk_size == 39
    with pytest.raises(InsufficientApduLength):
        _ = DeviceProgrammer(
            FakeDevice(), max_apdu_length=15, apdu_overhead=13
        ).memory_chunk_size


async def test_write_memory_is_chunked() -> None:
    device = FakeDevice()
    programmer = DeviceProgrammer(device, max_apdu_length=15)
    data = bytes(range(30))

    await programmer.write_memory(0x4000, data)

    writes = [p for p in device.sent if isinstance(p, MemoryWrite)]
    assert [len(w.data) for w in writes] == [12, 12, 6]
    assert [w.address for w in writes] == [0x4000, 0x400C, 0x4018]
    read_back = bytes(device.memory[0x4000 + i] for i in range(30))
    assert read_back == data


async def test_read_memory_reassembles_chunks() -> None:
    device = FakeDevice()
    device.memory.update({0x100 + i: i for i in range(20)})
    programmer = DeviceProgrammer(device, max_apdu_length=15)

    assert await programmer.read_memory(0x100, 20) == bytes(range(20))


async def test_write_memory_verify_success() -> None:
    device = FakeDevice()
    programmer = DeviceProgrammer(device)
    await programmer.write_memory(0x10, b"\x01\x02\x03", verify=True)


async def test_write_memory_verify_detects_mismatch() -> None:
    class DroppingDevice(FakeDevice):
        async def send_data(self, payload: object, wait_for_ack: bool = True) -> None:
            if isinstance(payload, MemoryWrite):
                return  # silently drop the write
            await super().send_data(payload, wait_for_ack)  # type: ignore[arg-type]

    programmer = DeviceProgrammer(DroppingDevice())
    with pytest.raises(VerificationError, match="verification failed"):
        await programmer.write_memory(0x10, b"\x01\x02\x03", verify=True)


async def test_memory_write_no_ack_names_operation_and_context() -> None:
    # A lost acknowledgement must surface as the typed MemoryWriteNotAcknowledged and
    # name the exact write (address and length) plus the active diagnostic context.
    from xknxeditor.download.errors import (
        ManagementAckTimeout,
        MemoryWriteNotAcknowledged,
    )

    class NoAckDevice(FakeDevice):
        async def send_data(self, payload: object, wait_for_ack: bool = True) -> None:
            if isinstance(payload, MemoryWrite):
                raise ManagementAckTimeout("No ACK received for repeated telegram")
            await super().send_data(payload, wait_for_ack)  # type: ignore[arg-type]

    programmer = DeviceProgrammer(NoAckDevice())
    programmer.diagnostic_context = "control=(5, 48) target-index=4 target-type=3"
    with pytest.raises(MemoryWriteNotAcknowledged) as excinfo:
        await programmer.write_memory(0x45C0, bytes(10))
    message = str(excinfo.value)
    assert "No ACK received for repeated telegram" in message
    assert "writing memory 0x45c0" in message
    assert "10 byte" in message
    assert "control=(5, 48)" in message


async def test_property_round_trip() -> None:
    device = FakeDevice()
    programmer = DeviceProgrammer(device)
    await programmer.write_property(5, 0x33, b"\xaa\xbb")
    assert await programmer.read_property(5, 0x33) == b"\xaa\xbb"


async def test_element_zero_sets_the_number_of_elements() -> None:
    device = FakeDevice()
    programmer = DeviceProgrammer(device)
    await programmer.write_property(1, 53, b"\x00\x03", start_index=0)
    assert await programmer.read_property(1, 53, start_index=0) == b"\x00\x03"
    await programmer.write_property(1, 53, b"\x01\x02\x03", count=3)
    await programmer.write_property(1, 53, b"\x00\x02", start_index=0)
    assert await programmer.read_property(1, 53, count=2) == b"\x01\x02"


async def test_unverified_property_write_tolerates_empty_response() -> None:
    # An empty (0-element) ordinary write confirmation is a rejection when
    # the write is verified; an unverified write accepts it as done. A device may
    # confirm a property write (e.g. the MCB table) with 0 elements.
    device = FakeDevice()
    device.absent_objects = {4}
    programmer = DeviceProgrammer(device)
    assert await programmer.write_property(4, 27, bytes(10), verify=False) == b""


async def test_verified_property_write_rejects_empty_response() -> None:
    device = FakeDevice()
    device.absent_objects = {4}
    programmer = DeviceProgrammer(device)
    with pytest.raises(PropertyAccessRejected):
        await programmer.write_property(4, 27, bytes(10), verify=True)


async def test_write_property_chunks_large_value() -> None:
    device = FakeDevice()
    programmer = DeviceProgrammer(device, max_apdu_length=15)
    # 20 one-byte elements, 10 data octets fit a frame -> two frames of 10
    await programmer.write_property(5, 0x10, bytes(20), count=20)
    writes = [p for p in device.sent if isinstance(p, PropertyValueWrite)]
    assert [w.count for w in writes] == [10, 10]
    assert [w.start_index for w in writes] == [1, 11]


async def test_write_memory_verify_reads_back_each_block() -> None:
    device = FakeDevice()
    programmer = DeviceProgrammer(device, max_apdu_length=15)  # 12 byte chunks
    await programmer.write_memory(0x10, bytes(20), verify=True)
    reads = [p for p in device.sent if isinstance(p, MemoryRead)]
    assert len(reads) == 2  # one read-back per written block


async def test_read_table_reference() -> None:
    device = FakeDevice()
    device.table_references[2] = 0x1234
    assert await DeviceProgrammer(device).read_table_reference(2) == 0x1234


def test_memory_chunk_size_rejects_impossible_budget() -> None:
    with pytest.raises(InsufficientApduLength):
        _ = DeviceProgrammer(FakeDevice(), max_apdu_length=2).memory_chunk_size


async def test_locate_object_by_type_and_occurrence() -> None:
    device = FakeDevice(object_types={0: 0, 1: 0x0100, 2: 0x0100})
    programmer = DeviceProgrammer(device)

    # occurrence is zero-based: 0 == first instance, 1 == second
    assert await programmer.locate_object(0x0100, occurrence=0) == 1
    assert await programmer.locate_object(0x0100, occurrence=1) == 2
    # second lookup is served from the cache without further reads
    reads_before = len(device.sent)
    assert await programmer.locate_object(0x0100, occurrence=0) == 1
    assert len(device.sent) == reads_before


async def test_locate_object_reads_object_type_property() -> None:
    device = FakeDevice(object_types={0: 0x0000, 1: 0x0007})
    programmer = DeviceProgrammer(device)
    await programmer.locate_object(0x0007)
    assert any(getattr(p, "property_id", None) == PID_OBJECT_TYPE for p in device.sent)


async def test_locate_object_missing_raises() -> None:
    device = FakeDevice(object_types={0: 0x0000})
    programmer = DeviceProgrammer(device)
    with pytest.raises(LoadStateError, match="not found"):
        await programmer.locate_object(0x9999)


async def test_send_load_event_reaches_expected_state() -> None:
    device = FakeDevice()
    programmer = DeviceProgrammer(device)
    await programmer.send_load_event(3, start_loading(), LoadState.LOADING)
    assert device.load_states[3] == LoadState.LOADING


async def test_send_load_event_error_state_raises() -> None:
    class ErrorDevice(FakeDevice):
        def _handle_property_write(self, payload: object) -> None:
            self.load_states[payload.object_index] = LoadState.ERROR  # type: ignore[attr-defined]

    programmer = DeviceProgrammer(ErrorDevice())
    with pytest.raises(LoadStateError, match="ERROR"):
        await programmer.send_load_event(3, start_loading(), LoadState.LOADING)


async def test_send_load_event_timeout_raises(clock: list[float]) -> None:
    class StuckDevice(FakeDevice):
        def _handle_property_write(self, payload: object) -> None:
            return  # never changes state, stays UNLOADED

    programmer = DeviceProgrammer(StuckDevice())
    with pytest.raises(LoadStateError, match="did not reach"):
        await programmer.send_load_event(
            3, start_loading(), LoadState.LOADING, timeout=2, poll_interval=1
        )


@pytest.mark.parametrize("timeout", [0.5, 2])
async def test_load_accepts_loaded_from_poll(
    timeout: float, clock: list[float]
) -> None:
    class FastLoadDevice(FakeDevice):
        def _handle_property_write(self, payload: PropertyValueWrite) -> None:
            self.load_states[payload.object_index] = LoadState.UNLOADING

        def _handle_property_read(
            self, payload: PropertyValueRead
        ) -> PropertyValueResponse:
            response = super()._handle_property_read(payload)
            self.load_states[payload.object_index] = LoadState.LOADED
            return response

    device = FastLoadDevice()
    # Write confirms UNLOADING, then the first poll is already LOADED. Check
    # both the last allowed poll and a poll with time remaining.
    await DeviceProgrammer(device).send_load_event(
        1,
        start_loading(),
        LoadState.LOADING,
        also_accept=LoadState.LOADED,
        timeout=timeout,
        poll_interval=1,
    )
    assert sum(isinstance(p, PropertyValueRead) for p in device.sent) == 1


@pytest.mark.parametrize(
    "state", [LoadState.ERROR, LoadState.UNLOADED, LoadState.UNLOADING]
)
async def test_load_alternative_does_not_hide_failure(
    state: LoadState, clock: list[float]
) -> None:
    class StuckDevice(FakeDevice):
        def _handle_property_write(self, payload: PropertyValueWrite) -> None:
            self.load_states[payload.object_index] = state

    device = StuckDevice()
    with pytest.raises(LoadStateError, match=state.name):
        await DeviceProgrammer(device).send_load_event(
            1,
            start_loading(),
            LoadState.LOADING,
            also_accept=LoadState.LOADED,
            timeout=2,
            poll_interval=1,
        )
    reads = [
        p
        for p in device.sent
        if isinstance(p, PropertyValueRead) and p.property_id == PID_LOAD_STATE_CONTROL
    ]
    # Read at once, then after 1 s and 2 s: the deadline has passed after the third.
    assert len(reads) == (0 if state == LoadState.ERROR else 3)


class _CompletingDevice(FakeDevice):
    """Answers LOAD_COMPLETING to the load event and ``reads`` more reads, then LOADED."""

    def __init__(self, reads: int) -> None:
        super().__init__()
        self.reads = reads

    def _handle_property_write(self, payload: PropertyValueWrite) -> None:
        self.load_states[payload.object_index] = LoadState.LOAD_COMPLETING

    def _handle_property_read(
        self, payload: PropertyValueRead
    ) -> PropertyValueResponse:
        response = super()._handle_property_read(payload)
        self.reads -= 1
        if self.reads <= 0:
            self.load_states[payload.object_index] = LoadState.LOADED
        return response


async def test_the_load_state_is_read_at_once_then_every_100_ms(
    clock: list[float],
) -> None:
    device = _CompletingDevice(reads=3)
    await DeviceProgrammer(device).send_load_event(1, start_loading(), LoadState.LOADED)
    reads = [p for p in device.sent if isinstance(p, PropertyValueRead)]
    # LOAD_COMPLETING, read at once, then twice more 100 ms apart: LOADED with the third.
    assert len(reads) == 3
    assert clock == [0.1, 0.1]


async def test_the_load_state_is_waited_for_30_seconds(clock: list[float]) -> None:
    device = _CompletingDevice(reads=10**6)
    with pytest.raises(LoadStateError, match="last state LOAD_COMPLETING"):
        await DeviceProgrammer(device).send_load_event(
            1, start_loading(), LoadState.LOADED
        )
    assert 30 <= sum(clock) < 30.2
    assert set(clock) == {0.1}


async def test_a_memory_load_control_is_given_100_ms_before_its_status_is_read(
    clock: list[float],
) -> None:
    programmer = DeviceProgrammer(FakeDevice())
    states = [LoadState.LOAD_COMPLETING, LoadState.LOAD_COMPLETING, LoadState.LOADED]
    read_after: list[float] = []

    async def write_block(_address: int, _data: bytes) -> None:
        return None

    async def read_state(_address: int, _object_index: int) -> LoadState:
        read_after.append(sum(clock))
        return states.pop(0)

    programmer._write_block = write_block  # type: ignore[method-assign]
    programmer.read_memory_load_state = read_state  # type: ignore[method-assign]
    await programmer.send_memory_load_event(
        1, 0x104, 0xB6EA, start_loading(), LoadState.LOADED
    )
    # The status is read 100 ms after the record, then every 100 ms.
    assert read_after == pytest.approx([0.1, 0.2, 0.3])


async def test_restart() -> None:
    device = FakeDevice()
    await DeviceProgrammer(device).restart()
    assert device.restarted


async def test_authorize_returns_granted_level() -> None:
    device = FakeDevice()
    device.authorize_level = 0
    level = await DeviceProgrammer(device).authorize()
    assert level == 0
    # Free access key is presented when no per-device key is available.
    assert device.authorize_keys == [0xFFFFFFFF]


async def test_authorize_reports_locked_level() -> None:
    device = FakeDevice()
    device.authorize_level = 15  # device locked with an access key
    level = await DeviceProgrammer(device).authorize(key=0x11223344)
    assert level == 15
    assert device.authorize_keys == [0x11223344]


_KEY = 0x11223344
_FREE = 0xFFFFFFFF


def test_a_swapped_key_has_its_octets_reversed() -> None:
    assert swapped_key(_KEY) == 0x44332211
    assert swapped_key(_FREE) == _FREE


@pytest.mark.parametrize(
    ("levels", "swapped", "level", "presented"),
    [
        # The project's key wins; it is presented again, last.
        ({_KEY: 0, _FREE: 3}, False, 0, [_KEY, _FREE, _KEY]),
        # The free key gets more access: it was the last one presented.
        ({_KEY: 15, _FREE: 1}, False, 1, [_KEY, _FREE]),
        # The same level for both: the first one wins.
        ({_KEY: 2, _FREE: 2}, False, 2, [_KEY, _FREE, _KEY]),
        # A device that takes the key with its octets reversed.
        ({0x44332211: 0, _FREE: 3}, True, 0, [_KEY, _FREE, 0x44332211]),
        # Nothing grants access.
        ({}, True, 15, [_KEY, _FREE, 0x44332211, _KEY]),
    ],
)
async def test_authorize_best_takes_the_key_with_the_most_access(
    levels: dict[int, int], swapped: bool, level: int, presented: list[int]
) -> None:
    device = _KeyedDevice(levels)
    assert await DeviceProgrammer(device).authorize_best(_KEY, swapped=swapped) == level
    assert device.authorize_keys == presented


async def test_authorize_best_presents_the_free_key_once() -> None:
    device = _KeyedDevice({_FREE: 0})
    assert await DeviceProgrammer(device).authorize_best(_FREE, swapped=True) == 0
    assert device.authorize_keys == [_FREE]


@pytest.mark.parametrize("operation", ["read", "write"])
@pytest.mark.parametrize(
    ("count", "start", "data", "exception", "message"),
    [
        (0, 1, b"", PropertyAccessRejected, "0 elements"),
        (1, 2, b"\x02", VerificationError, "start index"),
        (2, 1, b"\x02", VerificationError, "element count"),
        (1, 1, b"", LoadStateError, "empty load state"),
        (1, 1, b"\xff", LoadStateError, "unknown load state"),
    ],
)
async def test_load_state_response_validation(
    operation, count, start, data, exception, message
) -> None:
    from xknx.telegram.apci import PropertyValueResponse

    class ResponseDevice(FakeDevice):
        def _handle_property_read(self, payload):
            return PropertyValueResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                count=count,
                start_index=start,
                data=data,
            )

    device = ResponseDevice()
    programmer = DeviceProgrammer(device)
    with pytest.raises(exception, match=message):
        if operation == "write":
            await programmer.send_load_event(1, start_loading(), LoadState.LOADING)
        else:
            await programmer.read_load_state(1)
    assert len(device.sent) == 1  # no fallback read hides a malformed write response


async def test_pid5_is_strict_even_when_verify_false() -> None:
    device = FakeDevice()
    device.absent_objects = {1}
    with pytest.raises(PropertyAccessRejected):
        await DeviceProgrammer(device).write_property(
            1, 5, start_loading(), verify=False
        )


async def test_optional_property_reads_still_tolerate_absence() -> None:
    from xknx.telegram.apci import PropertyValueResponse

    class AbsentDevice(FakeDevice):
        def _handle_property_read(self, payload):
            return PropertyValueResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                count=0,
                start_index=payload.start_index,
                data=b"",
            )

    programmer = DeviceProgrammer(AbsentDevice())
    assert await programmer.read_property(0, 56) == b""
    assert await programmer.read_max_apdu_length() == 15


@pytest.mark.parametrize(
    ("value", "length"),
    [
        (b"\x00\x37", 55),
        (b"\xf8", 248),
        (b"\x00\x0f", 15),
        (b"\x00\xfe", 254),
        (b"\x00\xff", 15),
        (b"\x01\x00", 15),
        (b"\x00\x00", 15),
        (b"\x00\x0e", 15),
    ],
)
async def test_a_max_apdu_length_outside_15_to_254_counts_as_15(
    value: bytes, length: int
) -> None:
    device = FakeDevice()
    device.properties[(0, 56)] = value
    assert await DeviceProgrammer(device).read_max_apdu_length() == length


async def test_loaded_is_not_loading_and_every_poll_is_logged(
    caplog, clock: list[float]
) -> None:
    import logging

    class StuckLoadedDevice(FakeDevice):
        def _handle_property_write(self, payload):
            self.load_states[payload.object_index] = LoadState.LOADED

    device = StuckLoadedDevice()
    programmer = DeviceProgrammer(device)
    programmer.diagnostic_context = "control=(14, 30) target-index=1 target-type=1"
    with (
        caplog.at_level(logging.DEBUG, logger="xknxeditor.download.programmer"),
        pytest.raises(LoadStateError, match="did not reach LOADING, last state LOADED"),
    ):
        await programmer.send_load_event(
            1, start_loading(), LoadState.LOADING, timeout=1, poll_interval=1
        )
    assert "control=(14, 30) target-index=1 target-type=1" in caplog.text
    assert "event=01000000000000000000" in caplog.text
    assert "count=1 start-index=1 data=01" in caplog.text
    assert "poll=1 state=LOADED" in caplog.text
    assert "poll=2 state=LOADED" in caplog.text


async def test_state_is_decoded_from_first_octet() -> None:
    from xknx.telegram.apci import PropertyValueResponse

    class ResponseDevice(FakeDevice):
        def _handle_property_read(self, payload):
            return PropertyValueResponse(
                object_index=payload.object_index,
                property_id=5,
                start_index=1,
                data=b"\x01\x02",
            )

    with pytest.raises(LoadStateError, match="last state LOADED"):
        await DeviceProgrammer(ResponseDevice()).send_load_event(
            1, start_loading(), LoadState.LOADING, timeout=0
        )


class _IoListDevice(FakeDevice):
    """Answers PID_IO_LIST; the association table's PID_OBJECT_TYPE is not readable."""

    io_list = (0x0000, 0x0001, 0x0002, 0x0003, 0x0004, 0x0011, 0x0008, 0x000B, 0xC351)

    def _handle_property_read(
        self, payload: PropertyValueRead
    ) -> PropertyValueResponse:
        if (payload.object_index, payload.property_id) != (0, PID_IO_LIST):
            return super()._handle_property_read(payload)
        if payload.start_index == 0:
            data = len(self.io_list).to_bytes(2, "big")
        else:
            start = payload.start_index - 1
            data = b"".join(
                t.to_bytes(2, "big")
                for t in self.io_list[start : start + payload.count]
            )
        return PropertyValueResponse(
            object_index=0,
            property_id=PID_IO_LIST,
            data=data,
            count=payload.count,
            start_index=payload.start_index,
        )


async def test_locate_object_uses_the_io_list_past_an_unreadable_object() -> None:
    types = dict(enumerate(_IoListDevice.io_list))
    del types[2]
    device = _IoListDevice(object_types=types)
    programmer = DeviceProgrammer(device)
    assert await programmer.locate_object(0x000B) == 7
    assert await programmer.locate_object(0xC351) == 8
    # the objects tell their types up to the unreadable one; the list covers the rest
    assert [
        p.object_index
        for p in device.sent
        if getattr(p, "property_id", None) == PID_OBJECT_TYPE
    ] == [0, 1, 2]
    with pytest.raises(LoadStateError, match="not found"):
        await programmer.locate_object(0x0006)


async def test_locate_object_trusts_the_objects_over_the_io_list() -> None:
    # The list lacks the entry of object 5, so from there on it names the type of the
    # next object; each object still tells its own type.
    types = {0: 0x0000, 1: 0x0001, 2: 0x0002, 3: 0x0003, 4: 0x0004, 5: 0x0005}
    types |= {6: 0x0006, 7: 0x000B}
    device = _IoListDevice(object_types=types)
    device.io_list = (0x0000, 0x0001, 0x0002, 0x0003, 0x0004, 0x0006, 0x000B)
    programmer = DeviceProgrammer(device)
    assert await programmer.locate_object(0x000B) == 7
    assert not any(getattr(p, "property_id", None) == PID_IO_LIST for p in device.sent)


# A System B device without a second application program: nothing at index 5, its own objects from
# index 6 on (``FirstAppObjectIdx`` of the mask).
_WITHOUT_SECOND_PROGRAM = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 6: 11, 7: 17}


def _type_reads(device: FakeDevice) -> list[int]:
    return [
        p.object_index
        for p in device.sent
        if getattr(p, "property_id", None) == PID_OBJECT_TYPE
    ]


@pytest.mark.parametrize("descriptor", [0x07B0, 0x57B0])
async def test_locate_object_past_a_missing_second_application_program(
    descriptor: int,
) -> None:
    device = FakeDevice(object_types=_WITHOUT_SECOND_PROGRAM, descriptor=descriptor)
    programmer = DeviceProgrammer(device)
    assert await programmer.locate_object(11) == 6
    assert await programmer.locate_object(17) == 7
    assert _type_reads(device) == [0, 1, 2, 3, 4, 5, 6, 7]
    # the missing one is not found, and nothing is read a second time
    with pytest.raises(LoadStateError, match="not found"):
        await programmer.locate_object(4)
    assert _type_reads(device) == [0, 1, 2, 3, 4, 5, 6, 7, 8]


async def test_an_io_list_without_the_missing_second_program_names_no_wrong_object() -> (
    None
):
    # The list leaves the missing object out, so its entries are one short from there on.
    types = {**_WITHOUT_SECOND_PROGRAM, 9: 8}
    device = _IoListDevice(object_types=types, descriptor=0x57B0)
    device.io_list = (0, 1, 2, 9, 3, 11, 17, 19, 8)
    programmer = DeviceProgrammer(device)
    assert await programmer.locate_object(11) == 6
    # object 8 does not tell its type, the list does
    assert await programmer.locate_object(19) == 8
    assert await programmer.locate_object(8) == 9


async def test_an_io_list_names_an_unreadable_object_at_the_second_programs_index() -> (
    None
):
    device = _IoListDevice(object_types=_WITHOUT_SECOND_PROGRAM, descriptor=0x07B0)
    device.io_list = (0, 1, 2, 9, 3, 4, 11, 17)
    programmer = DeviceProgrammer(device)
    assert await programmer.locate_object(4) == 5
    assert await programmer.locate_object(11) == 6


async def test_an_io_list_with_a_placeholder_for_the_missing_second_program() -> None:
    types = {index: t for index, t in _WITHOUT_SECOND_PROGRAM.items() if index != 7}
    device = _IoListDevice(object_types=types, descriptor=0x07B0)
    device.io_list = (0, 1, 2, 9, 3, 0xFFFF, 11, 17)
    programmer = DeviceProgrammer(device)
    assert await programmer.locate_object(11) == 6
    assert await programmer.locate_object(17) == 7


async def test_an_io_list_without_the_gap_before_two_objects_of_one_type() -> None:
    types = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 6: 6, 7: 6, 9: 8}
    device = _IoListDevice(object_types=types, descriptor=0x07B0)
    device.io_list = (0, 1, 2, 9, 3, 6, 6, 19, 8)
    programmer = DeviceProgrammer(device)
    assert [await programmer.locate_object(6, n) for n in (0, 1)] == [6, 7]
    assert await programmer.locate_object(19) == 8


@pytest.mark.parametrize("held", [True, False])
async def test_a_second_program_that_hides_its_type_is_not_reported_as_missing(
    held: bool,
) -> None:
    device = FakeDevice(object_types=_WITHOUT_SECOND_PROGRAM, descriptor=0x07B0)
    programmer = DeviceProgrammer(device)
    # Its description tells whether there is an object at its index.
    described: list[int] = []

    async def lacks_property(object_index: int, property_id: int) -> bool:
        assert property_id == PID_OBJECT_TYPE
        described.append(object_index)
        return object_index != 5 or not held

    programmer.lacks_property = lacks_property  # type: ignore[method-assign]
    assert await programmer.lacks_object(4) is not held
    assert 5 in described
    assert not await programmer.lacks_object(11)


async def test_a_gap_ends_the_objects_of_another_mask() -> None:
    device = FakeDevice(object_types=_WITHOUT_SECOND_PROGRAM, descriptor=0x0705)
    with pytest.raises(LoadStateError, match="not found"):
        await DeviceProgrammer(device).locate_object(11)
    assert _type_reads(device) == [0, 1, 2, 3, 4, 5]


async def test_locate_object_reads_each_object_type_once() -> None:
    device = FakeDevice(object_types={0: 0x0000, 1: 0x0001, 2: 0x0002, 3: 0x0009})
    programmer = DeviceProgrammer(device)
    assert await programmer.locate_object(0x0009) == 3
    reads_before = len(device.sent)
    assert await programmer.locate_object(0x0001) == 1
    assert await programmer.locate_object(0x0002) == 2
    assert len(device.sent) == reads_before


async def test_a_silent_device_object_leaves_the_system_b_objects_of_the_mask() -> None:
    # Seen on a touch panel: the device object tells no type and no list, and every other
    # object reports its index as its type, so 3 would be the application program.
    types = {index: index for index in range(1, 8)}
    device = FakeDevice(object_types=types, descriptor=0x07B0)
    device.property_element_sizes[(2, PID_TABLE)] = 4
    programmer = DeviceProgrammer(device)
    assert [await programmer.locate_object(t) for t in (1, 2, 9, 3)] == [1, 2, 3, 4]
    assert await programmer.read_association_table_format()
    with pytest.raises(LoadStateError, match="not found"):
        await programmer.locate_object(6)


async def test_a_silent_device_object_of_another_mask_leaves_no_objects() -> None:
    programmer = DeviceProgrammer(FakeDevice(object_types={1: 1}, descriptor=0x0705))
    with pytest.raises(LoadStateError, match="not found"):
        await programmer.locate_object(1)


async def test_transient_read_timeout_is_retried() -> None:
    # A lost response on a live connection (the reported "Timeout while waiting for
    # MemoryResponse" during a verify read) is retried instead of aborting the download.
    from xknx.exceptions import ManagementConnectionTimeout

    class FlakyRead(FakeDevice):
        def __init__(self) -> None:
            super().__init__()
            self.read_failures = 0

        async def request(self, payload: object, expected: object) -> object:
            if isinstance(payload, MemoryRead) and self.read_failures == 0:
                self.read_failures = 1
                raise ManagementConnectionTimeout(
                    "Timeout while waiting for MemoryResponse"
                )
            return await super().request(payload, expected)  # type: ignore[arg-type]

    device = FlakyRead()
    device.memory.update({0x10 + i: i for i in range(4)})
    programmer = DeviceProgrammer(device)
    assert await programmer.read_memory(0x10, 4) == bytes(range(4))
    assert device.read_failures == 1  # first read raised once and was retried


class _FlakyPropertyWrite(FakeDevice):
    """Loses the answer to the first ``failures`` property writes."""

    def __init__(self, failures: int = 1) -> None:
        super().__init__()
        self.failures = failures
        self.writes: list[PropertyValueWrite] = []

    async def request(self, payload: object, expected: object) -> object:
        from xknx.exceptions import ManagementConnectionTimeout

        if isinstance(payload, PropertyValueWrite):
            self.writes.append(payload)
            if self.failures:
                self.failures -= 1
                raise ManagementConnectionTimeout(
                    "Timeout while waiting for PropertyValueResponse"
                )
        return await super().request(payload, expected)  # type: ignore[arg-type]


async def test_transient_property_write_timeout_is_retried() -> None:
    device = _FlakyPropertyWrite()
    programmer = DeviceProgrammer(device)
    await programmer.write_property(5, 0x33, b"\xaa\xbb")
    assert len(device.writes) == 2
    assert await programmer.read_property(5, 0x33) == b"\xaa\xbb"


async def test_a_load_event_whose_response_got_lost_is_sent_again() -> None:
    # An unload whose response did not arrive within the timeout broke the download off.
    device = _FlakyPropertyWrite()
    programmer = DeviceProgrammer(device)
    await programmer.send_load_event(3, unload(), LoadState.UNLOADED)
    assert [w.data[0] for w in device.writes] == [LoadEvent.UNLOAD] * 2
    assert device.load_states[3] == LoadState.UNLOADED


async def test_a_property_write_lost_every_time_still_fails() -> None:
    from xknx.exceptions import ManagementConnectionError

    device = _FlakyPropertyWrite(failures=10)
    programmer = DeviceProgrammer(device)
    with pytest.raises(ManagementConnectionError, match="writing object 5 property 51"):
        await programmer.write_property(5, 0x33, b"\xaa\xbb")
    assert len(device.writes) == 3  # sent once and retried twice


async def test_an_additional_load_control_is_sent_once() -> None:
    # A second segment allocation would allocate again: a lost answer is not resent.
    from xknx.exceptions import ManagementConnectionError

    device = _FlakyPropertyWrite()
    device.load_states[3] = LoadState.LOADING
    programmer = DeviceProgrammer(device)
    with pytest.raises(ManagementConnectionError):
        await programmer.write_property(
            3,
            PID_LOAD_STATE_CONTROL,
            alloc_absolute_segment(SegmentType.ABS_DATA, 0x4000, 0x100),
        )
    assert len(device.writes) == 1


async def test_a_property_write_not_to_be_resent_is_sent_once() -> None:
    from xknx.exceptions import ManagementConnectionError

    device = _FlakyPropertyWrite()
    with pytest.raises(ManagementConnectionError, match="writing object 5 property 51"):
        await DeviceProgrammer(device).write_property(
            5, 0x33, b"\xaa\xbb", resend=False
        )
    assert len(device.writes) == 1


async def test_a_short_reply_does_not_slow_later_reads() -> None:
    memory = bytes(range(64))

    class _ShortOnce(_CappingConnection):
        """Answers the first read with one octet only, then serves full blocks."""

        short_left = 1

        async def request(self, payload: object, expected: object) -> object:
            self._cap = 1 if self.short_left else 64
            self.short_left = 0
            return await super().request(payload, expected)

    connection = _ShortOnce(memory, cap=1)
    programmer = DeviceProgrammer(connection, max_apdu_length=15)  # 12-octet blocks
    assert (
        await programmer.read_memory(0, 4) == memory[:4]
    )  # first reply short: 1 octet
    connection.request_counts.clear()
    assert await programmer.read_memory(0x10, 24) == memory[0x10:0x28]
    assert connection.request_counts == [12, 12]  # not 24 single octets


class _EmptyAbove(_CappingConnection):
    """Answers a read of more than ``cap`` octets with an empty reply (BIM M112 / mask 0701)."""

    async def request(self, payload: object, expected: object) -> object:
        from xknx.telegram import IndividualAddress, Telegram
        from xknx.telegram.apci import MemoryResponse

        assert isinstance(payload, MemoryRead)
        self.request_counts.append(payload.count)
        n = payload.count if payload.count <= self._cap else 0
        return Telegram(
            destination_address=IndividualAddress("1.1.1"),
            payload=MemoryResponse(
                address=payload.address,
                data=self._memory[payload.address : payload.address + n],
            ),
        )


async def test_the_empty_reply_back_off_carries_over_to_the_next_read() -> None:
    memory = bytes(range(64))
    connection = _EmptyAbove(memory, cap=4)
    programmer = DeviceProgrammer(connection, max_apdu_length=15)  # 12-octet blocks
    assert await programmer.read_memory(0, 6) == memory[:6]
    assert connection.request_counts == [6, 3, 3]  # halved until the device answers
    connection.request_counts.clear()
    assert await programmer.read_memory(0x10, 6) == memory[0x10:0x16]
    assert connection.request_counts == [
        3,
        3,
    ]  # not the empty replies and halving again


async def test_a_short_reply_mid_read_is_followed_by_full_blocks() -> None:
    memory = bytes(range(64))

    class _ShortSecond(_CappingConnection):
        """Answers the second request with one octet only."""

        async def request(self, payload: object, expected: object) -> object:
            self._cap = 1 if len(self.request_counts) == 1 else 64
            return await super().request(payload, expected)

    connection = _ShortSecond(memory, cap=64)
    programmer = DeviceProgrammer(connection, max_apdu_length=15)  # 12-octet blocks
    assert await programmer.read_memory(0, 25) == memory[:25]
    assert connection.request_counts == [
        12,
        12,
        12,
    ]  # not single octets after the short one


class _ExtConnection:
    """A connection that answers every request with ``response``."""

    def __init__(self, response: object) -> None:
        self.response = response
        self.sent: list[object] = []

    async def request(self, payload: object, expected: object) -> object:
        from xknx.telegram import IndividualAddress, Telegram

        self.sent.append(payload)
        return Telegram(
            destination_address=IndividualAddress("1.1.1"),
            payload=cast("Any", self.response),
        )


async def test_a_raw_function_property_of_an_extended_object() -> None:
    from xknx.telegram.apci import (
        FunctionPropertyExtCommand,
        FunctionPropertyExtStateRead,
        FunctionPropertyExtStateResponse,
        ReturnCode,
    )

    from xknxeditor.download.programmer import extended_object_index

    response = FunctionPropertyExtStateResponse(
        interface_object_type=6,
        object_instance=2,
        property_id=84,
        return_code=ReturnCode.E_COMMAND_INVALID,
        data=b"\x01",
    )
    connection = _ExtConnection(response)
    programmer = DeviceProgrammer(cast("Any", connection))
    index = extended_object_index(6, 2)
    # the return code comes first, also when it is a refusal
    assert (
        await programmer.function_property_raw(index, 84, b"\x00\x01\x01", command=True)
        == b"\xf2\x01"
    )
    assert connection.sent[-1] == FunctionPropertyExtCommand(
        interface_object_type=6, object_instance=2, property_id=84, data=b"\x00\x01\x01"
    )
    await programmer.function_property_raw(index, 84, b"\x00\x01", command=False)
    assert connection.sent[-1] == FunctionPropertyExtStateRead(
        interface_object_type=6, object_instance=2, property_id=84, data=b"\x00\x01"
    )
    # the answer of another object is no answer
    with pytest.raises(UnexpectedAnswer, match="object type 6 instance 1"):
        await programmer.function_property_raw(
            extended_object_index(6, 1), 84, b"", command=True
        )


@pytest.mark.parametrize(
    ("code", "text"), [(0xF2, "returned E_COMMAND_INVALID"), (0xA1, "returned 0xa1")]
)
async def test_a_refused_function_property_of_an_extended_object(
    code: int, text: str
) -> None:
    """The error names the return code, also one that only the function itself defines."""
    from xknx.telegram.apci import FunctionPropertyExtStateResponse

    from xknxeditor.download.programmer import extended_object_index

    # as received: object type 6, instance 2, property 84, the return code
    response = FunctionPropertyExtStateResponse.from_knx(
        b"\x01\xd6" + bytes.fromhex("0006002054") + bytes([code])
    )
    programmer = DeviceProgrammer(cast("Any", _ExtConnection(response)))
    index = extended_object_index(6, 2)
    with pytest.raises(LoadStateError, match=text):
        await programmer.invoke_function_property(index, 84, b"\x00")
    with pytest.raises(LoadStateError, match=text):
        await programmer.read_function_property(index, 84)
    raw = await programmer.function_property_raw(index, 84, b"\x00", command=True)
    assert raw == bytes([code])


async def test_the_filter_table_is_opened_and_then_read_in_blocks_of_11() -> None:
    device = FakeDevice()
    table = bytes(range(30))
    device.filter_table = {0x0200 + i: byte for i, byte in enumerate(table)}
    assert await DeviceProgrammer(device).read_filter_table(0x0200, 30) == table
    assert isinstance(device.sent[0], FilterTableOpen)
    reads = [p for p in device.sent if isinstance(p, FilterTableRead)]
    assert [(p.filter_table_address, p.number) for p in reads] == [
        (0x0200, 11),
        (0x020B, 11),
        (0x0216, 8),
    ]
    # No memory service: a coupler answers those with nothing for these addresses.
    assert not any(isinstance(p, MemoryRead) for p in device.sent)


async def test_the_filter_table_is_written_in_blocks_of_11_and_verified() -> None:
    device = FakeDevice()
    table = bytes(range(1, 25))
    await DeviceProgrammer(device).write_filter_table(0x0200, table, verify=True)
    assert bytes(device.filter_table[0x0200 + i] for i in range(24)) == table
    assert sum(isinstance(p, FilterTableOpen) for p in device.sent) == 1
    writes = [p for p in device.sent if isinstance(p, FilterTableWrite)]
    assert [(p.filter_table_address, len(p.data)) for p in writes] == [
        (0x0200, 11),
        (0x020B, 11),
        (0x0216, 2),
    ]
    assert not any(isinstance(p, MemoryWrite) for p in device.sent)


async def test_in_verify_mode_the_filter_table_write_takes_the_echo_and_reads_nothing() -> (
    None
):
    device = FakeDevice()
    programmer = DeviceProgrammer(device)
    await programmer.enable_memory_auto_verify()
    await programmer.read_property(0, 14)
    table = bytes(range(1, 14))
    await programmer.write_filter_table(0x0200, table, verify=True)
    assert bytes(device.filter_table[0x0200 + i] for i in range(13)) == table
    assert not any(isinstance(p, FilterTableRead) for p in device.sent)


async def test_in_verify_mode_a_wrong_filter_table_echo_fails_the_write() -> None:
    class Shut(FakeDevice):
        async def send_data(self, payload: Any, wait_for_ack: bool = True) -> None:
            if not isinstance(payload, FilterTableOpen):  # the open is lost
                await super().send_data(payload, wait_for_ack)

    programmer = DeviceProgrammer(Shut())
    await programmer.enable_memory_auto_verify()
    await programmer.read_property(0, 14)
    with pytest.raises(UnexpectedAnswer, match="filter table write echo mismatch"):
        await programmer.write_filter_table(0x0200, b"\x01", verify=True)


async def test_a_filter_table_read_the_coupler_refuses_is_an_error() -> None:
    class Closed(FakeDevice):
        async def send_data(self, payload: Any, wait_for_ack: bool = True) -> None:
            self.sent.append(payload)  # the open is lost: the table stays closed

    with pytest.raises(UnexpectedAnswer, match="filter table read refused at 0x0200"):
        await DeviceProgrammer(Closed()).read_filter_table(0x0200, 4)


async def test_a_filter_table_write_that_does_not_read_back_fails_the_verify() -> None:
    class Deaf(FakeDevice):
        async def send_data(self, payload: Any, wait_for_ack: bool = True) -> None:
            if isinstance(payload, FilterTableWrite):
                self.sent.append(payload)  # acknowledged, not stored
                return
            await super().send_data(payload, wait_for_ack)

    with pytest.raises(CompareMismatch, match="filter table verification failed"):
        await DeviceProgrammer(Deaf()).write_filter_table(0x0200, b"\x01", verify=True)
