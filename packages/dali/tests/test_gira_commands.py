"""The telegrams of the Gira DALI commands, byte by byte, and what happens when one goes wrong.

The expected bytes are written out here instead of being built with the constants of the code. They
come from the code as it is, not from a recording, except the start of the lock (``06000001``,
answered with ``06000003``), which was seen at a real gateway."""

from __future__ import annotations

import asyncio
import functools
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from _gira_gateway import (
    TABLES,
    UNLOCK,
    Clock,
    Fault,
    Gateway,
    cancelled,
    clock,
    disconnected,
    empty,
    hexed,
    no_answer,
    programmer,
    refused,
    run,
    too_short,
)
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import Telegram
from xknx.telegram.apci import APCI, PropertyValueRead, PropertyValueWrite

from xknxeditor.dali import gira_commissioning as commissioning
from xknxeditor.dali import gira_test
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_codecs import groups_with_ecg_of
from xknxeditor.dali.gira_model import (
    GiraChannelType,
    GiraColourType,
    GiraDimmDirection,
    GiraProjectId,
)
from xknxeditor.download import DeviceProgrammer
from xknxeditor.download.errors import VerificationError

__all__ = ["clock"]

pytestmark = pytest.mark.usefixtures("clock")

# The address table of a gateway without ECGs.
_NO_ECGS = b"\xff" * 192

Command = Callable[[DeviceProgrammer, int], Awaitable[Any]]


def _object(line: int) -> str:
    return ("0b", "0c")[line]


def _read(line: int, pid: str, where: str = "1001") -> str:
    """A_PropertyValue_Read; ``where`` is the number of elements (one digit) and the first one."""
    return f"03d5{_object(line)}{pid}{where}"


def _write(line: int, pid: str, where: str, data: str) -> str:
    return f"03d7{_object(line)}{pid}{where}{data}"


def _state(line: int) -> str:
    return _read(line, "d1")


def _table_reads(
    line: int, pid: str, count: int, per_telegram: int, first: int = 1
) -> list[str]:
    return [
        _read(line, pid, f"{min(per_telegram, first + count - n):x}{n:03x}")
        for n in range(first, first + count, per_telegram)
    ]


def _command(line: int, data: str) -> str:
    """A command and the reads until it is complete."""
    return ",".join([_write(line, "d1", "1001", data), _state(line), _state(line)])


def _in_lock(line: int, *telegrams: str) -> list[str]:
    parts = [_command(line, "06000001"), *telegrams, _command(line, "06000000")]
    return ",".join(parts).split(",")


# --- commands ------------------------------------------------------------------------------------

COMMANDS: dict[str, tuple[Command, str]] = {
    "search all": (lambda p, n: commissioning.search_evgs(p, line=n), "01000000"),
    "search compatible": (
        lambda p, n: commissioning.search_evgs(p, line=n, compatibility=True),
        "01010000",
    ),
    "search new": (
        lambda p, n: commissioning.search_evgs(p, line=n, partial=True),
        "01020000",
    ),
    "search adapting": (
        lambda p, n: commissioning.search_evgs(p, line=n, adapt_brightness=True),
        "01040000",
    ),
    "delete groups": (
        lambda p, n: commissioning.delete_group_assignments(p, line=n),
        "02000000",
    ),
    "groups of all": (
        lambda p, n: commissioning.update_group_assignments(p, line=n),
        "03ff0000",
    ),
    "groups of the first": (
        lambda p, n: commissioning.update_group_assignments(p, line=n, short_address=0),
        "03010000",
    ),
    "groups of the last": (
        lambda p, n: commissioning.update_group_assignments(
            p, line=n, short_address=63
        ),
        "03400000",
    ),
    "addresses of all": (
        lambda p, n: commissioning.update_short_addresses(p, line=n),
        "04ff0000",
    ),
    "address of the last, compatible": (
        lambda p, n: commissioning.update_short_addresses(
            p, line=n, short_address=63, compatibility=True
        ),
        "04400100",
    ),
    "reset lamps": (lambda p, n: commissioning.reset_evgs(p, line=n), "05000000"),
    "search sensors": (
        lambda p, n: commissioning.search_control_devices(p, line=n),
        "09000000",
    ),
    "search new sensors": (
        lambda p, n: commissioning.search_control_devices(p, line=n, partial=True),
        "09010000",
    ),
    "reset sensors": (
        lambda p, n: commissioning.reset_control_devices(p, line=n),
        "0b000000",
    ),
}
# One of each command the gateway knows, with the number of seconds it may take.
_TIMEOUTS = {
    "search all": 180,
    "delete groups": 60,
    "groups of all": 60,
    "addresses of all": 120,
    "reset lamps": 120,
    "search sensors": 180,
    "reset sensors": 120,
}


@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize("name", COMMANDS)
async def test_command_telegrams(name: str, line: int) -> None:
    gateway = Gateway()
    command, data = COMMANDS[name]
    await command(programmer(gateway), line)
    assert gateway.sent == _in_lock(line, _command(line, data))
    assert gateway.unprotected == []
    assert gateway.locked == set()


@pytest.mark.parametrize("name", ["search all", "search sensors"])
async def test_search_result(name: str) -> None:
    gateway = Gateway()
    gateway.results = {1: b"\x40\x05\x01", 9: b"\x40\x05\x01"}
    result = await COMMANDS[name][0](programmer(gateway), 1)
    assert (result.line, result.total_found, result.new_found) == (1, 64, 5)


@pytest.mark.parametrize("name", ["search all", "search sensors"])
@pytest.mark.parametrize("idle", ["00000000", "00050309"])
async def test_search_result_the_gateway_does_not_tell(name: str, idle: str) -> None:
    gateway = Gateway()
    command, data = COMMANDS[name]
    sent = bytes.fromhex(data)
    gateway.fault = _with_state(gateway, sent, [sent, bytes.fromhex(idle)])
    result = await command(programmer(gateway), 0)
    assert (result.total_found, result.new_found, result.state) == (None, None, None)
    assert result.raw.hex() == idle
    # The same telegrams as for a search that tells its numbers.
    assert gateway.sent == _in_lock(0, _command(0, data))


async def test_command_without_a_lock_of_its_own() -> None:
    gateway = Gateway()
    await commissioning.delete_group_assignments(
        programmer(gateway), acquire_lock=False
    )
    assert gateway.sent == _command(0, "02000000").split(",")


def _with_state(
    gateway: Gateway, when: bytes, states: list[bytes]
) -> Callable[[int, APCI], Fault | None]:
    """After the write of ``when`` the register shows ``states``, the last one for good."""

    def fault(number: int, payload: APCI) -> Fault | None:
        if not (
            isinstance(payload, PropertyValueWrite)
            and payload.property_id == 209
            and payload.data == when
        ):
            return None

        async def answer(gateway: Gateway, payload: APCI) -> Any:
            reply = gateway.answer(payload)
            gateway.next[11] = deque(states)
            return reply

        return answer

    return fault


def _writes(gateway: Gateway, start: int = 0) -> list[str]:
    return [
        hexed(p) for p in gateway.telegrams[start:] if isinstance(p, PropertyValueWrite)
    ]


@pytest.mark.parametrize("end", ["error", "0xff", "unknown"])
@pytest.mark.parametrize("name", _TIMEOUTS)
async def test_command_the_gateway_reports_as_failed(name: str, end: str) -> None:
    gateway = Gateway()
    command, data = COMMANDS[name]
    sent = bytes.fromhex(data)
    state = {"error": b"\x02", "0xff": b"\xff", "unknown": b"\x03"}[end]
    gateway.fault = _with_state(gateway, sent, [sent, sent[:1] + b"\0\0" + state])
    reason = {"error": "ERROR state", "0xff": "0xFF|unknown", "unknown": "unknown"}[end]
    with pytest.raises(
        DaliCommissioningError, match=f"command {sent[0]} failed with ({reason})"
    ) as error:
        await command(programmer(gateway), 0)
    assert not commissioning.line_may_be_locked(error.value)
    assert _writes(gateway)[-1] == _write(0, "d1", "1001", "06000000")
    assert len(_writes(gateway)) == 3
    assert gateway.locked == set()


@pytest.mark.parametrize(
    "name", ["search all", "delete groups", "groups of the first", "addresses of all"]
)
@pytest.mark.parametrize("position", [1, 2])
async def test_command_with_the_error_value_in_its_result(
    name: str, position: int
) -> None:
    command, data = COMMANDS[name]
    sent = bytes.fromhex(data)
    end = bytearray(sent[:1] + b"\0\0\x01")
    end[position] = 0xFF
    gateway = Gateway()
    gateway.fault = _with_state(gateway, sent, [bytes(end)])
    if name == "addresses of all" and position == 1:
        # The number that was sent for all devices.
        await command(programmer(gateway), 0)
    else:
        with pytest.raises(DaliCommissioningError, match="0xFF"):
            await command(programmer(gateway), 0)
    assert gateway.locked == set()


@pytest.mark.parametrize("name", _TIMEOUTS)
@pytest.mark.parametrize("shown", ["busy", "the lock", "another command"])
async def test_command_that_does_not_end(name: str, shown: str, clock: Clock) -> None:
    gateway = Gateway()
    command, data = COMMANDS[name]
    sent = bytes.fromhex(data)
    state = {
        "busy": sent[:1] + bytes(3),
        "the lock": b"\x06\0\0\x01",
        "another command": b"\x07\0\0\x01",
    }[shown]
    gateway.fault = _with_state(gateway, sent, [state])
    with pytest.raises(DaliCommissioningError, match="timed out"):
        await command(programmer(gateway), 0)
    assert _TIMEOUTS[name] <= clock.now < _TIMEOUTS[name] + 5
    assert len(_writes(gateway)) == 3
    assert gateway.locked == set()


async def test_command_that_leaves_the_register_idle() -> None:
    gateway = Gateway()
    gateway.fault = _with_state(gateway, b"\x05\0\0\0", [b"\x05\0\0\0", bytes(4)])
    assert (await commissioning.reset_evgs(programmer(gateway))).is_idle


# --- the lock ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("states", "message", "seconds"),
    [
        ([b"\x06\0\0\x03", b"\x06\0\0\x04"], "rejected", 0.2),
        ([b"\x06\0\0\x03"], "Timed out acquiring", 10),
        ([bytes(4)], "Timed out acquiring", 10),
        ([b"\x01\0\0\x01"], "Timed out acquiring", 10),
    ],
    ids=["refused", "requested", "idle", "another command"],
)
async def test_nothing_is_sent_without_the_lock(
    states: list[bytes], message: str, seconds: float, clock: Clock
) -> None:
    gateway = Gateway()
    gateway.fault = _with_state(gateway, b"\x06\0\0\x01", states)
    with pytest.raises(DaliCommissioningError, match=message):
        await commissioning.program_short_addresses(
            programmer(gateway), bytes(192), groups_raw=bytes(256)
        )
    # The request is taken back.
    assert _writes(gateway) == [
        _write(0, "d1", "1001", "06000001"),
        _write(0, "d1", "1001", "06000000"),
    ]
    assert seconds <= clock.now < seconds + 1


@pytest.mark.parametrize(
    ("states", "message", "seconds"),
    [
        ([b"\x06\0\0\x02", b"\x06\0\0\x04"], "failed releasing", 0),
        ([b"\x06\0\0\x02"], "Timed out releasing", 10),
        ([b"\x06\0\0\x01"], "Timed out releasing", 10),
        ([bytes(4)], None, 0),
    ],
    ids=["refused", "releasing", "still locked", "idle"],
)
async def test_lock_that_is_not_released_is_told(
    states: list[bytes], message: str | None, seconds: float, clock: Clock
) -> None:
    gateway = Gateway()
    gateway.fault = _with_state(gateway, UNLOCK, states)
    work = commissioning.delete_group_assignments(programmer(gateway))
    if message is None:
        await work
    else:
        with pytest.raises(DaliCommissioningError, match=message) as error:
            await work
        assert commissioning.line_may_be_locked(error.value)
    assert seconds <= clock.now < seconds + 2


# --- tables --------------------------------------------------------------------------------------

_PROJECT = GiraProjectId(bytes.fromhex("1a0c18110203"))
_ADDRESSES = b"".join((0x112200 + n).to_bytes(3, "big") for n in range(64))
_GROUPS = b"".join((1 << (2 * n) | 1 << 63).to_bytes(8, "big") for n in range(32))
_ADDRESS_TABLES = {
    "empty": b"\xff" * 192,
    "one": b"\x12\x34\x56" + b"\xff" * 189,
    "only the last": b"\xff" * 189 + b"\x12\x34\x56",
    "full": _ADDRESSES,
}
_GROUP_TABLES = {
    "empty": bytes(256),
    "one": bytes(7) + b"\x01" + bytes(248),
    "only the last": bytes(248) + b"\x80" + bytes(7),
    "full": b"\xff" * 256,
    "all different": _GROUPS,
}


def _table_writes(
    line: int, pid: str, size: int, per_telegram: int, data: bytes
) -> str:
    """The writes of a table: ``per_telegram`` elements each, the rest in the last one."""
    count = len(data) // size
    telegrams: list[str] = []
    for first in range(0, count, per_telegram):
        number = min(per_telegram, count - first)
        part = data[first * size : (first + number) * size]
        telegrams.append(_write(line, pid, f"{number:x}{first + 1:03x}", part.hex()))
    return ",".join(telegrams)


# The longest telegram the interface takes: a standard frame, the gateway's own limit, and more
# than the gateway takes. With it, how many addresses, groups and project numbers fit into one.
@pytest.mark.parametrize(
    ("apdu", "addresses", "groups"), [(15, 3, 1), (55, 15, 6), (254, 15, 6)]
)
@pytest.mark.parametrize("line", [0, 1])
async def test_program_short_addresses_telegrams(
    line: int, apdu: int, addresses: int, groups: int
) -> None:
    gateway = Gateway()
    result = await commissioning.program_short_addresses(
        programmer(gateway, apdu),
        _ADDRESSES,
        line=line,
        groups_raw=_GROUPS,
        project_id=_PROJECT,
        compatibility=True,
    )
    expected = _in_lock(
        line,
        _table_writes(line, "d2", 3, addresses, _ADDRESSES),
        _command(line, "04ff0100"),
        _table_writes(line, "d3", 8, groups, _GROUPS),
        _command(line, "03ff0000"),
        _write(line, "d4", "1001", "1a0c18110203"),
    )
    assert gateway.sent[: len(expected)] == expected
    # Then the line is only read.
    assert all(sent.startswith("03d5") for sent in gateway.sent[len(expected) :])
    assert gateway.unprotected == []
    assert gateway.locked == set()
    assert result.long_addresses_raw == _ADDRESSES
    assert result.groups_raw == _GROUPS
    assert result.project_id == _PROJECT
    # The other line is as it was.
    other = 12 - line
    assert gateway.tables[other, 210] == b"\xff" * 192
    assert gateway.tables[other, 211] == bytes(256)


async def test_program_short_addresses_only() -> None:
    gateway = Gateway()
    await commissioning.program_short_addresses(programmer(gateway), _ADDRESSES)
    expected = _in_lock(
        0, _table_writes(0, "d2", 3, 15, _ADDRESSES), _command(0, "04ff0000")
    )
    assert gateway.sent[: len(expected)] == expected
    assert _writes(gateway, len(expected)) == []


@pytest.mark.parametrize(
    ("short_address", "project", "command"),
    [(None, None, "03ff0000"), (63, _PROJECT, "03400000")],
)
async def test_program_groups_telegrams(
    short_address: int | None, project: GiraProjectId | None, command: str
) -> None:
    gateway = Gateway()
    result = await commissioning.program_group_assignments(
        programmer(gateway),
        _GROUPS,
        long_addresses_raw=_NO_ECGS,
        line=1,
        short_address=short_address,
        project_id=project,
    )
    reads = _table_reads(1, "d2", 64, 15)
    written = _GROUPS
    if short_address is not None:
        reads += _table_reads(1, "d3", 32, 6)
        # The gateway had no groups, and only those of this ECG are added.
        written = groups_with_ecg_of(bytes(256), _GROUPS, short_address)
    parts = [*reads, _table_writes(1, "d3", 8, 6, written), _command(1, command)]
    if project is not None:
        parts.append(_write(1, "d4", "1001", "1a0c18110203"))
    expected = _in_lock(1, *parts)
    assert gateway.sent[: len(expected)] == expected
    assert _writes(gateway, len(expected)) == []
    assert gateway.unprotected == []
    assert result.groups_raw == written


@pytest.mark.parametrize("name", _ADDRESS_TABLES)
async def test_address_table_is_written_and_read_completely(name: str) -> None:
    table = _ADDRESS_TABLES[name]
    gateway = Gateway()
    gateway.tables[11, 210][:] = b"\xaa" * 192
    result = await commissioning.program_short_addresses(programmer(gateway), table)
    assert gateway.tables[11, 210] == table
    assert result.long_addresses_raw == table
    used = {"empty": [], "one": [0], "only the last": [63], "full": list(range(64))}
    assert [e.short_address for e in result.ecgs] == used[name]


@pytest.mark.parametrize("name", _GROUP_TABLES)
async def test_group_table_is_written_and_read_completely(name: str) -> None:
    table = _GROUP_TABLES[name]
    gateway = Gateway()
    gateway.tables[11, 211][:] = b"\xaa" * 256
    result = await commissioning.program_group_assignments(
        programmer(gateway), table, long_addresses_raw=_NO_ECGS
    )
    assert gateway.tables[11, 211] == table
    everything = tuple(range(64))
    assert (
        result.groups
        == {
            "empty": {},
            "one": {1: (0,)},
            "only the last": {32: (63,)},
            "full": {n: everything for n in range(1, 33)},
            "all different": {n + 1: tuple(sorted({2 * n, 63})) for n in range(32)},
        }[name]
    )


async def test_scan_reads_every_table_completely() -> None:
    gateway = Gateway()
    line = 1
    for (index, pid), table in gateway.tables.items():
        if index == 12:
            table[:] = bytes((n * 7 + pid) % 251 for n in range(len(table)))
    # The first sensor and the last, none between them.
    sensors = b"\x01\x02\x03" + b"\xff" * 186 + b"\x04\x05\x06"
    gateway.tables[12, 216][:] = sensors
    scan = await commissioning.scan_gira_dali(programmer(gateway), line)

    reads = functools.partial(_table_reads, line)

    assert gateway.sent == [
        _state(line),
        *reads("d4", 1, 1),
        *reads("d2", 64, 15),
        *reads("d3", 32, 6),
        *reads("d6", 64, 5),
        *reads("d7", 64, 5),
        *reads("d8", 64, 15),
        *reads("d9", 32, 15),
        *reads("da", 32, 15),
        *reads("d9", 32, 15, 63 * 32 + 1),
        *reads("da", 32, 15, 63 * 32 + 1),
    ]
    for pid, raw in (
        (210, scan.long_addresses_raw),
        (211, scan.groups_raw),
        (212, scan.project_id.raw),
        (214, scan.device_types_raw),
        (215, scan.device_subinfo_raw),
        (216, scan.control_addresses_raw),
    ):
        assert raw == gateway.tables[12, pid]
    types, subinfo = scan.control_instance_types_raw, scan.control_instance_subinfo_raw
    stored_types, stored_subinfo = gateway.tables[12, 217], gateway.tables[12, 218]
    assert types == stored_types[:32] + b"\xff" * 62 * 32 + stored_types[-32:]
    assert subinfo == stored_subinfo[:64] + bytes(62 * 64) + stored_subinfo[-64:]
    assert [d.short_address for d in scan.control_devices] == [0, 63]


async def test_wrong_sizes_and_numbers_send_nothing() -> None:
    gateway = Gateway()
    device = programmer(gateway)
    calls: list[Callable[[], Awaitable[Any]]] = [
        lambda: commissioning.program_short_addresses(device, bytes(191)),
        lambda: commissioning.program_short_addresses(
            device, bytes(192), groups_raw=bytes(255)
        ),
        lambda: commissioning.program_group_assignments(
            device, bytes(264), long_addresses_raw=_NO_ECGS
        ),
        lambda: commissioning.program_group_assignments(
            device, bytes(256), long_addresses_raw=_NO_ECGS, short_address=64
        ),
        lambda: commissioning.program_group_assignments(
            device, bytes(256), long_addresses_raw=_NO_ECGS, line=2
        ),
        lambda: commissioning.program_group_assignments(
            device, bytes(256), long_addresses_raw=bytes(191)
        ),
        lambda: commissioning.update_group_assignments(device, short_address=-1),
        lambda: commissioning.update_short_addresses(device, short_address=64),
        lambda: commissioning.search_evgs(device, line=-1),
        lambda: commissioning._write_commissioning(device, 11, b"\x05"),  # pyright: ignore[reportPrivateUsage]
    ]
    for call in calls:
        with pytest.raises(ValueError):
            await call()
    assert gateway.sent == []


# --- one telegram goes wrong ---------------------------------------------------------------------

_SEQUENCES: dict[str, Command] = {
    "addresses": lambda p, n: commissioning.program_short_addresses(
        p, _ADDRESSES, line=n, groups_raw=_GROUPS, project_id=_PROJECT
    ),
    "groups": lambda p, n: commissioning.program_group_assignments(
        p,
        _GROUPS,
        long_addresses_raw=_NO_ECGS,
        line=n,
        short_address=5,
        project_id=_PROJECT,
    ),
    **{name: COMMANDS[name][0] for name in _TIMEOUTS},
}
_FAULTS: dict[str, Fault] = {
    "no answer": no_answer,
    "disconnected": disconnected,
    "refused": refused,
    "too short": too_short,
    "cancelled": cancelled,
}


@pytest.mark.parametrize("kind", _FAULTS)
@pytest.mark.parametrize("name", _SEQUENCES)
async def test_a_failure_at_any_telegram(
    name: str, kind: str, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    """Whatever telegram it hits: the error is told, nothing more is sent than what releases the
    lock, and the line is not locked afterwards if the gateway can still be reached."""
    good = Gateway()
    await _SEQUENCES[name](programmer(good), 0)
    release = max(
        number
        for number, payload in enumerate(good.telegrams)
        if isinstance(payload, PropertyValueWrite) and payload.data == UNLOCK
    )
    assert release > 5
    for at in range(len(good.telegrams)):
        gateway = Gateway()

        def fault(
            number: int, payload: APCI, at: int = at, gateway: Gateway = gateway
        ) -> Fault | None:
            if number < at:
                return None
            if kind == "disconnected":
                return disconnected
            # The programmer sends a write again that is not answered: not that one either.
            again = kind == "no answer" and payload == gateway.telegrams[at]
            return _FAULTS[kind] if number == at or again else None

        gateway.fault = fault
        clock.now = 0
        with caplog.at_level(logging.CRITICAL), pytest.raises(BaseException) as told:
            await run(gateway, _SEQUENCES[name](programmer(gateway), 0))
        if kind == "cancelled":
            assert told.type is asyncio.CancelledError
        else:
            assert isinstance(
                told.value,
                DaliCommissioningError
                | ManagementConnectionError
                | VerificationError
                | ValueError,
            ), (at, told.value)
        assert clock.now < 25
        assert gateway.unprotected == []
        assert gateway.sent[: at + 1] == good.sent[: at + 1]
        rest = [p for p in gateway.telegrams[at + 1 :] if p != gateway.telegrams[at]]
        for payload in rest:
            assert (isinstance(payload, PropertyValueRead) and at <= release + 2) or (
                isinstance(payload, PropertyValueWrite)
                and payload.property_id == 209
                and payload.data == UNLOCK
            ), (at, payload)
        reads = {p.property_id for p in rest if isinstance(p, PropertyValueRead)}
        assert reads <= {209}
        if at < release:
            assert _writes(gateway)[-1] == _write(0, "d1", "1001", "06000000")
        # A release that is not answered or not accepted cannot have an effect.
        lost = kind in ("no answer", "refused") and at == release
        if kind != "disconnected" and not lost:
            assert gateway.locked == set(), at


@pytest.mark.parametrize("name", _TIMEOUTS)
async def test_command_whose_answer_got_lost_is_not_sent_again(name: str) -> None:
    """The gateway took the command and only its answer got lost: its register says so."""
    command, data = COMMANDS[name]
    write = _write(0, "d1", "1001", data)
    good = Gateway()
    expected = await command(programmer(good), 0)
    gateway = Gateway()

    async def answer_lost(gateway: Gateway, payload: APCI) -> Telegram | None:
        gateway.answer(payload)
        return await no_answer(gateway, payload)

    gateway.fault = lambda number, payload: (
        answer_lost if hexed(payload) == write else None
    )
    assert await command(programmer(gateway), 0) == expected
    assert gateway.sent == good.sent
    assert gateway.locked == set()


@pytest.mark.parametrize("name", _TIMEOUTS)
async def test_command_the_gateway_did_not_get_is_told(name: str) -> None:
    command, data = COMMANDS[name]
    write = _write(0, "d1", "1001", data)
    gateway = Gateway()
    gateway.fault = lambda number, payload: (
        no_answer if hexed(payload) == write else None
    )
    with pytest.raises(ManagementConnectionTimeout, match="no answer"):
        await command(programmer(gateway), 0)
    assert gateway.sent.count(write) == 1
    assert _writes(gateway)[-1] == _write(0, "d1", "1001", "06000000")
    assert gateway.locked == set()


async def test_cancel_twice_still_releases_the_lock() -> None:
    # The second cancel comes while the lock is released because of the first one.
    good = Gateway()
    await commissioning.reset_evgs(programmer(good))
    command = good.sent.index(_write(0, "d1", "1001", "05000000"))
    for second in (1, 2, 3):
        gateway = Gateway()
        gateway.fault = lambda number, payload, second=second: (
            cancelled if number in (command, command + second) else None
        )
        with pytest.raises(asyncio.CancelledError):
            await run(gateway, commissioning.reset_evgs(programmer(gateway)))
        assert gateway.sent[command + 1 :] == _command(0, "06000000").split(",")
        assert gateway.locked == set()


async def test_cancel_while_the_release_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gateway = Gateway()
    canceled_at = refused_at = -1

    def fault(number: int, payload: APCI) -> Fault | None:
        nonlocal canceled_at, refused_at
        if isinstance(payload, PropertyValueWrite) and payload.data == UNLOCK:
            canceled_at, refused_at = number, number + 1
        if number == canceled_at:
            return cancelled
        return refused if number == refused_at else None

    gateway.fault = fault
    # What ``run`` raises is the cancellation of its task, not the exception raised in it.
    canceled: list[bool] = []

    async def reset() -> None:
        try:
            await commissioning.reset_evgs(programmer(gateway))
        except asyncio.CancelledError as exc:
            canceled.append(commissioning.line_may_be_locked(exc))
            raise

    with pytest.raises(asyncio.CancelledError):
        await run(gateway, reset())
    assert canceled == [True]
    assert len(gateway.telegrams) == refused_at + 1
    assert "Failed to release Gira DALI line 0" in caplog.text


async def test_first_error_is_told_when_the_lock_cannot_be_released_either(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gateway = Gateway()
    gateway.results = {5: b"\0\0\x02"}
    gateway.fault = lambda number, payload: (
        disconnected
        if isinstance(payload, PropertyValueWrite) and payload.data == UNLOCK
        else None
    )
    with pytest.raises(DaliCommissioningError, match="command 5 failed") as error:
        await commissioning.reset_evgs(programmer(gateway))
    assert commissioning.line_may_be_locked(error.value)
    assert "Failed to release Gira DALI line 0" in caplog.text


@pytest.mark.parametrize("fault", [no_answer, disconnected, refused, too_short])
async def test_scan_that_is_interrupted_is_told(fault: Fault) -> None:
    good = Gateway()
    good.tables[11, 216][:3] = b"\x01\x02\x03"
    await commissioning.scan_gira_dali(programmer(good))
    for at, payload in enumerate(good.telegrams):
        assert isinstance(payload, PropertyValueRead)
        if fault is too_short and payload.property_id == 217:
            continue  # an element is one byte: the missing one is read again
        gateway = Gateway()
        gateway.tables[11, 216][:3] = b"\x01\x02\x03"
        gateway.fault = lambda number, payload, at=at: fault if number == at else None
        with pytest.raises((ManagementConnectionError, ValueError)):
            await commissioning.scan_gira_dali(programmer(gateway))
        assert len(gateway.telegrams) == at + 1


async def test_missing_elements_are_read_again() -> None:
    gateway = Gateway()
    gateway.tables[11, 216][:3] = b"\x01\x02\x03"
    gateway.tables[11, 217][:32] = bytes(range(32))
    gateway.fault = lambda number, payload: (
        too_short
        if isinstance(payload, PropertyValueRead)
        and (payload.property_id, payload.start_index) == (217, 1)
        else None
    )
    scan = await commissioning.scan_gira_dali(programmer(gateway))
    assert scan.control_instance_types_raw[:32] == bytes(range(32))
    assert TABLES[217][0] == 1


# --- PID 213: test, blink, read ------------------------------------------------------------------

_ALL = range(64)
_GROUP, _SINGLE = GiraChannelType.GROUP, GiraChannelType.SINGLE_DEVICE

TEST_COMMANDS: dict[str, tuple[Command, str]] = {
    "switch selected on": (
        lambda p, n: gira_test.switch_selected_evgs(p, [0, 63], True, line=n),
        "01800000000000000101",
    ),
    "switch none off": (
        lambda p, n: gira_test.switch_selected_evgs(p, [], False, line=n),
        "01000000000000000000",
    ),
    "emergency on": (
        lambda p, n: gira_test.emergency_ident_selected_evgs(p, _ALL, True, line=n),
        "03ffffffffffffffff01",
    ),
    "emergency off": (
        lambda p, n: gira_test.emergency_ident_selected_evgs(p, [8], False, line=n),
        "03000000000000010000",
    ),
    "switch all on": (
        lambda p, n: gira_test.switch_evg(p, None, True, line=n),
        "0aff01",
    ),
    "switch the last off": (
        lambda p, n: gira_test.switch_evg(p, 63, False, line=n),
        "0a4000",
    ),
    "brightness": (
        lambda p, n: gira_test.set_evg_brightness(p, 0, 254, line=n),
        "0c01fe",
    ),
    "colour temperature": (
        lambda p, n: gira_test.set_evg_colour_temp(p, 63, 20000, 0, line=n),
        "0f404e2000",
    ),
    "colour": (
        lambda p, n: gira_test.set_evg_colour(p, 0, 1, 2, 3, 4, 5, line=n),
        "1101010102030405",
    ),
    "colour without white": (
        lambda p, n: gira_test.set_evg_colour(
            p, 0, 255, 0, 255, 0, 254, colour_type=GiraColourType.RGB, line=n
        ),
        "110100ff00ff00fe",
    ),
    "colour with an unused white": (
        lambda p, n: gira_test.set_evg_colour(
            p, 0, 1, 2, 3, 200, 5, colour_type=GiraColourType.RGB, line=n
        ),
        "1101000102030005",
    ),
    "switch group": (
        lambda p, n: gira_test.switch_channel(p, _GROUP, 32, True, line=n),
        "14002001",
    ),
    "switch single": (
        lambda p, n: gira_test.switch_channel(p, _SINGLE, 64, False, line=n),
        "14014000",
    ),
    "group brightness": (
        lambda p, n: gira_test.set_channel_brightness(p, _GROUP, 1, 0, line=n),
        "16000100",
    ),
    "dim up": (
        lambda p, n: gira_test.dimm_channel(
            p, _GROUP, 1, GiraDimmDirection.UP, True, line=n
        ),
        "18000109",
    ),
    "stop dimming up": (
        lambda p, n: gira_test.dimm_channel(
            p, _GROUP, 1, GiraDimmDirection.UP, False, line=n
        ),
        "18000108",
    ),
    "dim down": (
        lambda p, n: gira_test.dimm_channel(
            p, _SINGLE, 2, GiraDimmDirection.DOWN, True, line=n
        ),
        "18010201",
    ),
    "group colour temperature": (
        lambda p, n: gira_test.set_channel_colour_temp(p, _GROUP, 1, 1000, line=n),
        "19000103e8",
    ),
    "group colour": (
        lambda p, n: gira_test.set_channel_colour(p, _GROUP, 1, 1, 2, 3, 4, line=n),
        "1b00010101020304",
    ),
    "group colour with an unused white": (
        lambda p, n: gira_test.set_channel_colour(
            p, _GROUP, 1, 1, 2, 3, 200, colour_type=GiraColourType.RGB, line=n
        ),
        "1b00010001020300",
    ),
    "scene": (lambda p, n: gira_test.activate_scene(p, 64, line=n), "2840"),
    "learn scene": (lambda p, n: gira_test.learn_scene(p, 1, line=n), "2901"),
}
# With the gateway's answer to the state read (after the function's number).
TEST_READS: dict[str, tuple[Command, str, str]] = {
    "blink": (
        lambda p, n: gira_test.blink_selected_evgs(p, [0, 63], True, line=n),
        "02800000000000000101",
        "800000000000000101",
    ),
    "stop blinking": (
        lambda p, n: gira_test.blink_selected_evgs(p, _ALL, False, line=n),
        "02ffffffffffffffff00",
        "ffffffffffffffff00",
    ),
    "identify sensor": (
        lambda p, n: gira_test.identify_control_devices(p, [1], True, line=n),
        "50000000000000000201",
        "000000000000000201",
    ),
    "state": (
        lambda p, n: gira_test.read_evg_live_state(
            p, line=n, short_address=63, include_brightness=False
        ),
        "0e400000",
        "400401",
    ),
    "colour temperature": (
        lambda p, n: gira_test.read_evg_colour_temp(p, 0, line=n),
        "1001000000",
        "010bb801",
    ),
    "colour": (
        lambda p, n: gira_test.read_evg_colour(p, 0, line=n),
        "1201010000000000",
        "01010102030401",
    ),
    "colour without white": (
        lambda p, n: gira_test.read_evg_colour(
            p, 0, colour_type=GiraColourType.RGB, line=n
        ),
        "1201000000000000",
        "01000102030401",
    ),
    "group brightness": (
        lambda p, n: gira_test.read_channel_brightness(p, _GROUP, 32, line=n),
        "1700200000",
        "0020fe01",
    ),
    "group colour temperature": (
        lambda p, n: gira_test.read_channel_colour_temp(p, _SINGLE, 64, line=n),
        "1a0140000000",
        "01400bb801",
    ),
    "group colour": (
        lambda p, n: gira_test.read_channel_colour(p, _GROUP, 1, line=n),
        "1c0001010000000000",
        "0001010102030401",
    ),
}
_WITH_STATE = [n for n in TEST_READS if "blink" not in n and "identify" not in n]


def _test_command(line: int, data: str) -> str:
    return f"02c7{_object(line)}d5{data}"


def _test_state(line: int) -> str:
    return f"02c8{_object(line)}d500"


@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize("name", TEST_COMMANDS)
async def test_test_command_telegrams(name: str, line: int) -> None:
    gateway = Gateway()
    command, data = TEST_COMMANDS[name]
    await command(programmer(gateway), line)
    assert gateway.sent == [_test_command(line, data)]


@pytest.mark.parametrize("line", [0, 1])
@pytest.mark.parametrize("name", TEST_READS)
async def test_test_read_telegrams(name: str, line: int) -> None:
    gateway = Gateway()
    command, data, reply = TEST_READS[name]
    gateway.replies = {int(data[:2], 16): [bytes.fromhex(data[:2] + reply)]}
    result = await command(programmer(gateway), line)
    assert gateway.sent == [_test_command(line, data), _test_state(line)]
    assert result.line == line


async def test_values_read() -> None:
    results: dict[str, Any] = {}
    for name, (command, data, reply) in TEST_READS.items():
        gateway = Gateway()
        gateway.replies = {int(data[:2], 16): [bytes.fromhex(data[:2] + reply)]}
        results[name] = await command(programmer(gateway), 0)
    assert results["blink"].short_addresses == (0, 63)
    assert results["blink"].active
    assert results["stop blinking"].short_addresses == tuple(range(64))
    assert not results["stop blinking"].active
    assert results["identify sensor"].short_addresses == (1,)
    assert results["state"].status_flags == 4
    assert results["colour temperature"].kelvin == 3000
    for name, kind in (("colour", 1), ("colour without white", 0)):
        colour = results[name]
        assert (colour.red, colour.green, colour.blue, colour.white) == (1, 2, 3, 4)
        assert colour.colour_type == kind
    assert results["group brightness"].brightness == 254
    assert results["group colour temperature"].kelvin == 3000
    assert results["group colour"].colour == (1, 2, 3, 4)


@pytest.mark.parametrize("code", [0xFD, 0xFF, 0x63])
@pytest.mark.parametrize("name", [*TEST_COMMANDS, *TEST_READS])
async def test_refused_test_command_is_told(name: str, code: int) -> None:
    gateway = Gateway()
    gateway.return_code = code
    command = (TEST_COMMANDS.get(name) or TEST_READS[name])[0]
    with pytest.raises(DaliCommissioningError, match=f"return code {code}"):
        await command(programmer(gateway), 0)
    assert len(gateway.telegrams) == 1


@pytest.mark.parametrize("name", TEST_READS)
async def test_failed_test_read_is_told(name: str) -> None:
    command, data, reply = TEST_READS[name]
    function = data[:2]
    wrong = {
        "fd" + reply: "return code 253",
        "ff" + reply: "return code 255",
        "63" + reply: "return code 99",
        "00" + reply: "return code 0",
        function + reply[:-2]: "bytes, expected at least",
        function: "returned 0 bytes",
    }
    for answer, message in wrong.items():
        gateway = Gateway()
        gateway.replies = {int(function, 16): [bytes.fromhex(answer)]}
        with pytest.raises(DaliCommissioningError, match=message):
            await command(programmer(gateway), 0)
        assert len(gateway.telegrams) == 2


@pytest.mark.parametrize("name", TEST_READS)
async def test_test_read_without_any_value_is_told(name: str) -> None:
    for at in (0, 1):
        gateway = Gateway()
        gateway.fault = lambda number, payload, at=at: empty if number == at else None
        with pytest.raises(DaliCommissioningError, match="empty response"):
            await TEST_READS[name][0](programmer(gateway), 0)
        assert len(gateway.telegrams) == at + 1


@pytest.mark.parametrize("name", [*TEST_COMMANDS, *TEST_READS])
async def test_lost_connection_ends_a_test_command(name: str) -> None:
    row = TEST_COMMANDS.get(name) or TEST_READS[name]
    for at in range(len(row) - 1):
        gateway = Gateway()
        gateway.replies = {int(row[1][:2], 16): [bytes.fromhex(row[1][:2] + row[-1])]}
        gateway.fault = lambda number, payload, at=at: (
            disconnected if number >= at else None
        )
        with pytest.raises(ManagementConnectionError):
            await row[0](programmer(gateway), 0)
        assert len(gateway.telegrams) == at + 1


@pytest.mark.parametrize("name", _WITH_STATE)
async def test_test_read_waits_for_its_value(name: str, clock: Clock) -> None:
    command, data, reply = TEST_READS[name]
    function = bytes.fromhex(data[:2])
    done = function + bytes.fromhex(reply)
    busy = done[:-1] + b"\x00"
    # The answer for another device or group, which was asked for before.
    other = done[:1] + bytes(b ^ 0x07 for b in done[1:3]) + done[3:]
    gateway = Gateway()
    gateway.replies = {function[0]: [other, busy, busy, done]}
    result = await command(programmer(gateway), 0)
    assert len(gateway.telegrams) == 5
    assert (result.state_complete if name == "state" else result.complete) is True

    # Never ready: the result says so, and it is no error.
    for state, error in ((b"\x00", False), (b"\x02", True)):
        clock.now = 0
        gateway = Gateway()
        gateway.replies = {function[0]: [done[:-1] + state]}
        result = await command(programmer(gateway), 0)
        if name == "state":
            assert (result.state_complete, result.state_error) == (False, error)
        else:
            assert (result.complete, result.error) == (False, error)
        for value in ("kelvin", "brightness"):
            assert getattr(result, value, None) is None
        assert clock.now < 2.1
        assert (clock.now >= 2) is not error

    clock.now = 0
    gateway = Gateway()
    gateway.replies = {function[0]: [other]}
    with pytest.raises(DaliCommissioningError, match="did not match"):
        await command(programmer(gateway), 0)
    assert 2 <= clock.now < 2.1


async def test_state_and_brightness_of_several_lamps() -> None:
    gateway = Gateway()
    gateway.replies = {
        14: [bytes.fromhex("0e010401"), bytes.fromhex("0e400201")],
        13: [bytes.fromhex("0d01fe01"), bytes.fromhex("0d400002")],
    }
    first, last = await gira_test.read_line_evg_live_states(
        programmer(gateway), line=1, short_addresses=[63, 0, 63]
    )
    assert gateway.sent == [
        sent
        for data in ("0e010000", "0d010000", "0e400000", "0d400000")
        for sent in (_test_command(1, data), _test_state(1))
    ]
    assert (first.short_address, first.brightness, first.lamp_on) == (0, 254, True)
    assert (last.short_address, last.brightness, last.lamp_failure) == (63, None, True)
    assert last.brightness_error


async def test_values_out_of_range_send_nothing() -> None:
    gateway = Gateway()
    p = programmer(gateway)
    calls: list[Callable[[], Awaitable[Any]]] = [
        lambda: gira_test.switch_evg(p, 64, True),
        lambda: gira_test.switch_evg(p, 0, True, line=2),
        lambda: gira_test.blink_selected_evgs(p, [64], True),
        lambda: gira_test.identify_control_devices(p, [-1], True),
        lambda: gira_test.set_evg_brightness(p, 0, 255),
        lambda: gira_test.set_evg_brightness(p, 0, -1),
        lambda: gira_test.set_evg_colour(p, 0, 0, 0, 0, 256, 0),
        lambda: gira_test.set_channel_brightness(p, _GROUP, 1, 255),
        lambda: gira_test.set_channel_colour(p, _GROUP, 1, 0, -1, 0, 0),
        lambda: gira_test.set_channel_colour_temp(p, _GROUP, 1, 999),
        lambda: gira_test.set_channel_colour_temp(p, _GROUP, 0, 3000),
        lambda: gira_test.read_channel_brightness(p, _GROUP, 33),
        lambda: gira_test.read_channel_colour(p, _SINGLE, 65),
        lambda: gira_test.activate_scene(p, 65),
        lambda: gira_test.learn_scene(p, 0),
    ]
    for call in calls:
        with pytest.raises(ValueError):
            await call()
    assert gateway.sent == []
