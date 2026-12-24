"""A Gira DALI gateway in memory, behind the real programmer: it answers KNX telegrams.

How it behaves (the lock is requested before it is active, a command is active before it is
complete) is taken from the code and from what is known of a real gateway, which answers the lock
request ``06000001`` with ``06000003``. It is no recording."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    FunctionPropertyCommand,
    FunctionPropertyStateRead,
    FunctionPropertyStateResponse,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
)

from xknxeditor.dali import gira_commissioning, gira_test
from xknxeditor.download import DeviceProgrammer
from xknxeditor.download import programmer as download_programmer
from xknxeditor.download.programmer import EmptyFunctionPropertyStateResponse

# The element size of each property table, and how many elements it has.
TABLES = {
    210: (3, 64),
    211: (8, 32),
    212: (6, 1),
    214: (10, 64),
    215: (10, 64),
    216: (3, 64),
    217: (1, 64 * 32),
    218: (2, 64 * 32),
}
UNLOCK = bytes.fromhex("06000000")

# Takes the place of the gateway's answer to one telegram; ``None`` leaves the answer as it is.
Fault = Callable[["Gateway", APCI], Awaitable[Telegram | None]]


def telegram(payload: APCI) -> Telegram:
    return Telegram(
        destination_address=IndividualAddress("1.1.8"),
        payload=payload,
    )


def hexed(payload: APCI) -> str:
    """The bytes of a telegram, from its service on."""
    return bytes(payload.to_knx()).hex()


class Gateway:
    """Both DALI lines (interface objects 11 and 12) of a gateway."""

    def __init__(self) -> None:
        self.tables = {
            (index, pid): bytearray(b"\xff" * size * count)
            for index in (11, 12)
            for pid, (size, count) in TABLES.items()
        }
        for index in (11, 12):
            self.tables[index, 211][:] = bytes(256)
            self.tables[index, 212][:] = bytes(6)
        self.register = {11: bytes(4), 12: bytes(4)}
        # What the next reads of the register show, one after the other; the last one stays.
        self.next: dict[int, deque[bytes]] = {11: deque(), 12: deque()}
        self.locked: set[int] = set()
        self.telegrams: list[APCI] = []
        # The commands and tables that arrived while the line was not locked.
        self.unprotected: list[str] = []
        # The end of each command: its two result bytes and its state.
        self.results: dict[int, bytes] = {}
        # The answers to PID 213 state reads by function, one after the other; the last one stays.
        self.replies: dict[int, list[bytes]] = {}
        self.return_code: int | None = None
        self.function = 0
        self.fault: Callable[[int, APCI], Fault | None] = lambda number, payload: None

    @property
    def sent(self) -> list[str]:
        return [hexed(payload) for payload in self.telegrams]

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None:
        raise AssertionError(f"sent without waiting for an answer: {payload}")

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        number = len(self.telegrams)
        self.telegrams.append(payload)
        fault = self.fault(number, payload)
        if fault is not None and (answer := await fault(self, payload)) is not None:
            return answer
        return self.answer(payload)

    def answer(self, payload: APCI) -> Telegram:
        if isinstance(payload, PropertyValueRead | PropertyValueWrite):
            if payload.property_id == 209:
                data = self._command(payload)
            else:
                data = self._table(payload)
            return telegram(
                PropertyValueResponse(
                    object_index=payload.object_index,
                    property_id=payload.property_id,
                    count=payload.count,
                    start_index=payload.start_index,
                    data=data,
                )
            )
        assert isinstance(payload, FunctionPropertyCommand | FunctionPropertyStateRead)
        assert payload.property_id == 213
        if isinstance(payload, FunctionPropertyCommand):
            self.function = payload.data[0]
            code = self.function if self.return_code is None else self.return_code
            reply = bytes([code])
        else:
            replies = self.replies[self.function]
            reply = replies.pop(0) if len(replies) > 1 else replies[0]
        return telegram(
            FunctionPropertyStateResponse(
                object_index=payload.object_index,
                property_id=213,
                return_code=reply[0],
                data=reply[1:],
            )
        )

    def _table(self, payload: PropertyValueRead | PropertyValueWrite) -> bytes:
        index, pid = payload.object_index, payload.property_id
        size, count = TABLES[pid]
        assert 1 <= payload.start_index <= count - payload.count + 1
        part = slice(
            (payload.start_index - 1) * size,
            (payload.start_index - 1 + payload.count) * size,
        )
        if isinstance(payload, PropertyValueWrite):
            assert len(payload.data) == payload.count * size
            self._protected(index, payload)
            self.tables[index, pid][part] = payload.data
        return bytes(self.tables[index, pid][part])

    def _protected(self, index: int, payload: APCI) -> None:
        if index not in self.locked:
            self.unprotected.append(hexed(payload))

    def _command(self, payload: PropertyValueRead | PropertyValueWrite) -> bytes:
        index = payload.object_index
        assert (payload.start_index, payload.count) == (1, 1)
        if isinstance(payload, PropertyValueRead):
            if self.next[index]:
                self.register[index] = self.next[index].popleft()
                if self.register[index] == b"\x06\0\0\x01":
                    self.locked.add(index)
            return self.register[index]
        command = payload.data
        if command == b"\x06\0\0\x01":
            states = [b"\x06\0\0\x03", b"\x06\0\0\x03", command]
        elif command == UNLOCK:
            self.locked.discard(index)
            states = [b"\x06\0\0\x02", b"\x06\0\0\x02", command]
        else:
            self._protected(index, payload)
            end = command[:1] + self.results.get(command[0], b"\0\0\x01")
            states = [command, command, end]
        self.register[index], *later = states
        self.next[index] = deque(later)
        return self.register[index]


# --- what can go wrong with one telegram --------------------------------------------------------


async def no_answer(gateway: Gateway, payload: APCI) -> Telegram | None:
    raise ManagementConnectionTimeout("no answer")


async def disconnected(gateway: Gateway, payload: APCI) -> Telegram | None:
    raise ManagementConnectionError("connection lost")


async def refused(gateway: Gateway, payload: APCI) -> Telegram | None:
    """No element at all, as a gateway answers what it does not accept."""
    assert isinstance(payload, PropertyValueRead | PropertyValueWrite)
    return telegram(
        PropertyValueResponse(
            object_index=payload.object_index,
            property_id=payload.property_id,
            count=0,
            start_index=payload.start_index,
        )
    )


async def empty(gateway: Gateway, payload: APCI) -> Telegram | None:
    """A function property answer without a return code."""
    assert isinstance(payload, FunctionPropertyCommand | FunctionPropertyStateRead)
    return telegram(
        EmptyFunctionPropertyStateResponse(object_index=11, property_id=213)
    )


async def too_short(gateway: Gateway, payload: APCI) -> Telegram | None:
    """The right answer without its last byte."""
    answer = gateway.answer(payload)
    assert isinstance(answer.payload, PropertyValueResponse)
    answer.payload.data = answer.payload.data[:-1]
    return answer


async def cancelled(gateway: Gateway, payload: APCI) -> Telegram | None:
    """The user cancels while the answer is waited for."""
    task = gateway_task[gateway]
    task.cancel()
    # The cancel arrives here, unless the code does not let it end this telegram.
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    return None


gateway_task: dict[Gateway, asyncio.Task[Any]] = {}


async def run(gateway: Gateway, work: Awaitable[Any]) -> Any:
    """Run ``work`` as a task of its own, which :func:`cancelled` cancels."""

    async def start() -> Any:
        return await work

    task = asyncio.ensure_future(start())
    gateway_task[gateway] = task
    try:
        return await task
    finally:
        del gateway_task[gateway]


def programmer(gateway: Gateway, max_apdu_length: int = 55) -> DeviceProgrammer:
    return DeviceProgrammer(gateway, max_apdu_length=max_apdu_length)


class Clock:
    """Stands in for ``asyncio`` in the code tested: its time passes only while it sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def time(self) -> float:
        return self.now

    def get_running_loop(self) -> Clock:
        return self

    async def sleep(self, seconds: float) -> None:
        assert seconds > 0
        self.now += seconds
        assert self.now < 3600, "waits forever"
        await asyncio.sleep(0)

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    made = Clock()
    for module in (gira_commissioning, gira_test):
        monkeypatch.setattr(module, "asyncio", made)
    monkeypatch.setattr(download_programmer, "_TRANSIENT_RETRY_DELAY", 0)
    return made
