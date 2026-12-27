"""What the couplers on the way are set to for an operation is put back when it ends.

Where the expected telegrams come from:

- PID_PTP_ROUTING_TEMP (83), the Temporary Unicast White List: ``00``, the service (00 add, 01
  revoke, 02 retrigger), the address of the tool, then for "add" the first partner and the number
  of partners (KNX AN192 2.2.2.5);
- PID_BC_ROUTING_TEMP (84): ``00``, the routing mode meant (00 broadcast, 01 system broadcast),
  on or off (KNX AN192 2.2.2.6). Both end 60 s after they are set;
- PID_RF_SBC_CONTROL (112) of the second Router Object: 0 off, 1 broadcasts, 2 system broadcasts
  (KNX 03.05.01 4.5.15.1); PID_IP_SBC_CONTROL (120) of the first one: ``00 00``, on or off
  (4.5.16.1). The code does not count on these ending by themselves.

The couplers here keep these settings as the services say, so that a test can ask what is left.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any, cast

import pytest
from xknx import XKNX
from xknx.exceptions import (
    ManagementConnectionRefused,
    ManagementConnectionTimeout,
)
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    FunctionPropertyCommand,
    FunctionPropertyExtCommand,
)

import xknxeditor.download.communication_path as communication_path
from xknxeditor.download.communication_path import (
    CommunicationPathError,
    CommunicationPaths,
    Coupler,
    Installation,
    KnxMedium,
    broadcast_path,
    communication_paths,
    set_installation,
)

from .communication_path_support import _couplers  # pyright: ignore[reportPrivateUsage]
from .conftest import FakeDevice

_ADD, _REVOKE, _RETRIGGER = 0, 1, 2


def _ia(text: str) -> IndividualAddress:
    return IndividualAddress(text)


class _Coupler(FakeDevice):
    """A coupler that keeps its temporary and other routing settings, numbers the commands it
    gets and fails the one ``fail_at`` says, the way ``failure`` says:

    - ``ignored``: the command does not arrive, so no answer comes;
    - ``late``: the command is carried out, its answer comes after the editor gave up;
    - ``gone``: the connection is lost, from this command on nothing arrives any more.
    """

    def __init__(self, name: str, log: list[tuple[str, str]], rf: bool = False) -> None:
        # Device Object, then the Router Object of each side; a media coupler (mask 2920) has
        # the RF Medium Object between them
        super().__init__(
            object_types={0: 0, 1: 6, 2: 19, 3: 6} if rf else {0: 0, 1: 6, 2: 6}
        )
        self.name = name
        self.log = log
        self.white_list: set[int] = set()
        self.modes: dict[str, int] = {}
        self.commands = 0
        self.fail_at: int | None = None
        self.failure = ""
        self.gone = False

    @property
    def left(self) -> dict[str, Any]:
        """The settings that are not as they were before."""
        left: dict[str, Any] = {k: v for k, v in self.modes.items() if v}
        if self.white_list:
            left["white list"] = {str(IndividualAddress(a)) for a in self.white_list}
        return left

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        if self.gone:
            raise ManagementConnectionRefused("connection lost")
        if not isinstance(
            payload, FunctionPropertyCommand | FunctionPropertyExtCommand
        ):
            return await super().request(payload, expected)
        self.commands += 1
        failure = self.failure if self.commands == self.fail_at else ""
        if failure == "gone":
            self.gone = True
            raise ManagementConnectionRefused("connection lost")
        if failure == "ignored":
            raise ManagementConnectionTimeout("no answer")
        self._carry_out(payload)
        answer = await super().request(payload, expected)
        if failure == "late":
            raise ManagementConnectionTimeout("no answer")
        return answer

    def _carry_out(
        self, payload: FunctionPropertyCommand | FunctionPropertyExtCommand
    ) -> None:
        data = payload.data
        if isinstance(payload, FunctionPropertyCommand):
            side = f"{payload.property_id}"
        else:
            assert payload.interface_object_type == 6
            side = f"{payload.property_id}/{payload.object_instance}"
        self.log.append((self.name, f"{side} {data.hex()}"))
        if payload.property_id == 112:
            self.modes["RF"] = data[0]
        elif payload.property_id == 120:
            self.modes["IP"] = data[2]
        elif payload.property_id == 84:
            kind = "system broadcast" if data[1] else "broadcast"
            self.modes[f"{kind} {side[-1]}"] = data[2]
        else:
            assert payload.property_id == 83
            if data[1] == _ADD:
                first = int.from_bytes(data[4:6], "big")
                self.white_list |= set(
                    range(first, first + int.from_bytes(data[6:8], "big"))
                )
            elif data[1] == _REVOKE:
                self.white_list.clear()
            else:
                assert data[1] == _RETRIGGER


class _Way:
    """The couplers of ``couplers`` on the way from ``interface``, and what they were sent."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, interface: str, *couplers: Coupler
    ) -> None:
        self.log: list[tuple[str, str]] = []
        self.couplers = {
            str(c.address): _Coupler(
                str(c.address), self.log, rf=c.secondary is KnxMedium.RF
            )
            for c in couplers
        }
        self.opened = _couplers(
            monkeypatch, {_ia(name): c for name, c in self.couplers.items()}
        )
        self.xknx = XKNX()
        self.xknx.current_address = _ia(interface)
        set_installation(self.xknx, Installation({c.address: c for c in couplers}))
        paths = communication_paths(self.xknx)
        assert paths is not None
        self.paths: CommunicationPaths = paths

    @property
    def left(self) -> dict[str, dict[str, Any]]:
        return {name: c.left for name, c in self.couplers.items() if c.left}


def _proxy(address: str, **kwargs: Any) -> Coupler:
    """A coupler with the security extensions that blocks both kinds of messages."""
    return Coupler(_ia(address), block_unicast=True, block_broadcast=True, **kwargs)


def _white_list(service: int, tool: str, *partners: tuple[str, int]) -> str:
    data = bytes([0, service]) + _ia(tool).raw.to_bytes(2, "big")
    for first, count in partners:
        data += _ia(first).raw.to_bytes(2, "big") + count.to_bytes(2, "big")
    return f"83/1 {data.hex()}"


# ---- The number of couplers ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("interface", "device", "set_to"),
    [
        # none: a device on the line of the tool
        ("1.1.250", "1.1.5", []),
        # one line coupler, passed upwards and downwards
        ("1.1.250", "1.0.5", [("1.1.0", [("1.0.5", 1)])]),
        ("1.0.250", "1.2.5", [("1.2.0", [("1.2.5", 1)])]),
        # one area coupler
        ("0.0.250", "2.0.5", [("2.0.0", [("2.0.5", 1)])]),
        # two line couplers; the nearer one passes the settings of the further one too
        (
            "1.1.250",
            "1.2.5",
            [("1.1.0", [("1.2.0", 1), ("1.2.5", 1)]), ("1.2.0", [("1.2.5", 1)])],
        ),
        # two couplers, an area coupler and a line coupler; neighbours are one range
        (
            "0.0.250",
            "2.4.1",
            [("2.0.0", [("2.4.0", 2)]), ("2.4.0", [("2.4.1", 1)])],
        ),
        # three couplers, over the backbone
        (
            "1.1.250",
            "2.0.5",
            [
                ("1.1.0", [("1.0.0", 1), ("2.0.0", 1), ("2.0.5", 1)]),
                ("1.0.0", [("2.0.0", 1), ("2.0.5", 1)]),
                ("2.0.0", [("2.0.5", 1)]),
            ],
        ),
    ],
)
async def test_every_coupler_on_the_way_is_set_and_set_back(
    monkeypatch: pytest.MonkeyPatch,
    interface: str,
    device: str,
    set_to: list[tuple[str, list[tuple[str, int]]]],
) -> None:
    every = ["1.0.0", "1.1.0", "1.2.0", "1.3.0", "2.0.0", "2.4.0"]
    way = _Way(
        monkeypatch, interface, *(Coupler(_ia(a), block_unicast=True) for a in every)
    )
    request = way.paths.unicast(_ia(device))
    if not set_to:
        assert request is None
        return
    assert request is not None
    await way.paths.add(request)
    # the nearest coupler first, as the further ones are reached through it
    assert way.log == [
        (coupler, _white_list(_ADD, interface, partner))
        for coupler, partners in set_to
        for partner in partners
    ]
    way.log.clear()
    await way.paths.remove(request)
    # the furthest first, for the same reason
    assert way.log == [
        (coupler, _white_list(_REVOKE, interface)) for coupler, _ in reversed(set_to)
    ]
    assert way.left == {}


# ---- Every command fails once ----------------------------------------------------------------

_WAYS: dict[str, tuple[str, str, KnxMedium, tuple[Coupler, ...]]] = {
    "one proxy": ("1.0.250", "1.2.5", KnxMedium.TP, (_proxy("1.2.0"),)),
    "three proxies": (
        "1.1.250",
        "2.0.5",
        KnxMedium.TP,
        (_proxy("1.1.0"), _proxy("1.0.0"), _proxy("2.0.0")),
    ),
    "media coupler": (
        "1.1.250",
        "1.2.5",
        KnxMedium.RF,
        (_proxy("1.1.0"), _proxy("1.2.0", secondary=KnxMedium.RF)),
    ),
    "IP router": (
        "1.1.250",
        "0.0.5",
        KnxMedium.IP,
        (
            _proxy("1.1.0"),
            _proxy("1.0.0", primary=KnxMedium.IP, ip_system_broadcast=True),
        ),
    ),
}


async def _broadcast(way: _Way, device: str, medium: KnxMedium) -> None:
    async with broadcast_path(
        way.xknx, _ia(device), system_broadcast=True, medium=medium
    ):
        pass


@pytest.mark.parametrize("name", _WAYS)
@pytest.mark.parametrize("failure", ["ignored", "late", "gone"])
async def test_nothing_is_left_when_a_coupler_can_not_be_set(
    monkeypatch: pytest.MonkeyPatch, name: str, failure: str
) -> None:
    """Each command that sets a coupler fails once. The operation does not start, the error
    names that coupler, and all couplers are as before; only one whose connection is lost keeps
    what it was set to until then."""
    interface, device, medium, couplers = _WAYS[name]
    whole = _Way(monkeypatch, interface, *couplers)
    request = whole.paths.broadcast(_ia(device), system_broadcast=True, medium=medium)
    assert request is not None
    await whole.paths.add(request)
    enabling = {n: c.commands for n, c in whole.couplers.items()}
    await whole.paths.remove(request)
    assert sum(enabling.values()) >= 3
    assert whole.left == {}

    for coupler, count in enabling.items():
        before: dict[str, Any] = {}
        for number in range(1, count + 1):
            way = _Way(monkeypatch, interface, *couplers)
            failing = way.couplers[coupler]
            failing.fail_at, failing.failure = number, failure
            with pytest.raises(CommunicationPathError) as caught:
                await _broadcast(way, device, medium)
            assert caught.value.coupler == _ia(coupler)
            assert caught.value.reason in ("no answer", "connection lost")
            if failure == "gone":
                assert set(way.left) <= {coupler}
                left = way.left.get(coupler, {})
                # one setting more is left with every command that arrived
                assert (left != before) == (number > 1)
                before = left
            else:
                assert way.left == {}, f"command {number} of {coupler}"
            assert way.paths._retrigger is None  # pyright: ignore[reportPrivateUsage]


async def test_what_a_lost_coupler_keeps(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The connection to the coupler is lost during the operation: the operation ends, and the
    log names the coupler that could not be set back. The white list and the broadcast routing
    end after 60 s by themselves, the mode of the RF side stays."""
    interface, device, medium, couplers = _WAYS["media coupler"]
    way = _Way(monkeypatch, interface, *couplers)
    with caplog.at_level(logging.WARNING):
        async with broadcast_path(
            way.xknx, _ia(device), system_broadcast=True, medium=medium
        ):
            way.couplers["1.2.0"].gone = True
    assert way.left == {
        "1.2.0": {
            "RF": 2,
            "broadcast 1": 1,
            "broadcast 2": 1,
            "system broadcast 2": 1,
            "white list": {"1.2.5"},
        }
    }
    assert "coupler 1.2.0 could not be opened: connection lost" in caplog.text


@pytest.mark.parametrize(
    ("number", "left"),
    [
        # the RF side is first: with its command lost, the rest is not sent either
        (
            1,
            {
                "RF": 2,
                "broadcast 1": 1,
                "broadcast 2": 1,
                "system broadcast 2": 1,
                "white list": {"1.2.5"},
            },
        ),
        (
            2,
            {
                "broadcast 1": 1,
                "broadcast 2": 1,
                "system broadcast 2": 1,
                "white list": {"1.2.5"},
            },
        ),
        (3, {"broadcast 1": 1, "broadcast 2": 1, "system broadcast 2": 1}),
        (4, {"broadcast 2": 1, "system broadcast 2": 1}),
        (5, {"system broadcast 2": 1}),
    ],
)
async def test_what_is_left_when_setting_back_fails(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    number: int,
    left: dict[str, Any],
) -> None:
    """A command that sets the coupler back does not arrive: those after it are not sent, the
    log names the coupler, and the couplers before it are set back all the same."""
    interface, device, medium, couplers = _WAYS["media coupler"]
    way = _Way(monkeypatch, interface, *couplers)
    coupler = way.couplers["1.2.0"]
    with caplog.at_level(logging.WARNING):
        async with broadcast_path(
            way.xknx, _ia(device), system_broadcast=True, medium=medium
        ):
            coupler.fail_at, coupler.failure = coupler.commands + number, "ignored"
    assert way.left == {"1.2.0": left}
    assert "coupler 1.2.0 could not be opened: no answer" in caplog.text


@pytest.mark.parametrize("name", _WAYS)
@pytest.mark.parametrize("end", ["success", "failure", "canceled"])
async def test_nothing_is_left_however_the_operation_ends(
    monkeypatch: pytest.MonkeyPatch, name: str, end: str
) -> None:
    interface, device, medium, couplers = _WAYS[name]
    way = _Way(monkeypatch, interface, *couplers)
    started = asyncio.Event()

    async def operation() -> None:
        async with broadcast_path(
            way.xknx, _ia(device), system_broadcast=True, medium=medium
        ):
            assert set(way.left) == {str(c.address) for c in couplers}
            started.set()
            if end == "failure":
                raise ManagementConnectionTimeout("the device does not answer")
            if end == "canceled":
                await asyncio.Event().wait()

    task = asyncio.create_task(operation())
    await started.wait()
    if end == "canceled":
        task.cancel()
    await asyncio.wait({task})
    if end == "success":
        assert task.exception() is None
    elif end == "failure":
        # the error of the operation, not one of the couplers
        assert isinstance(task.exception(), ManagementConnectionTimeout)
    else:
        assert task.cancelled()
    assert way.left == {}


async def test_a_slow_coupler_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    """An answer that comes within the time of the connection counts, however late."""
    way = _Way(monkeypatch, "1.0.250", Coupler(_ia("1.2.0"), block_unicast=True))
    coupler = way.couplers["1.2.0"]
    asked, answer = asyncio.Event(), asyncio.Event()
    at_once = coupler.request

    async def slow(payload: APCI, expected: type[APCI] | None) -> Telegram:
        asked.set()
        await answer.wait()
        return await at_once(payload, expected)

    monkeypatch.setattr(coupler, "request", slow)
    request = way.paths.unicast(_ia("1.2.5"))
    assert request is not None
    adding = asyncio.create_task(way.paths.add(request))
    await asked.wait()
    assert not adding.done()
    answer.set()
    await adding
    assert way.left == {"1.2.0": {"white list": {"1.2.5"}}}
    await way.paths.remove(request)
    assert way.left == {}


# ---- Two operations at a time ----------------------------------------------------------------


@pytest.mark.parametrize("failure", ["ignored", "late"])
async def test_a_second_operation_that_can_not_start_leaves_the_first_its_path(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """The first talks to a device; the second needs broadcasts too, and one of the commands
    for that fails. The first one keeps its white list."""
    for number in range(2, 5):
        way = _Way(monkeypatch, "1.0.250", _proxy("1.2.0"))
        first = way.paths.unicast(_ia("1.2.5"))
        second = way.paths.broadcast(_ia("1.2.9"), system_broadcast=False)
        assert first is not None and second is not None
        await way.paths.add(first)
        coupler = way.couplers["1.2.0"]
        coupler.fail_at, coupler.failure = number, failure
        with pytest.raises(CommunicationPathError):
            await way.paths.add(second)
        assert "1.2.5" in way.left["1.2.0"].pop("white list")
        assert way.left["1.2.0"] == {"white list": coupler.left["white list"]}
        await way.paths.remove(first)
        assert way.left == {}


@pytest.mark.parametrize("name", ["media coupler", "IP router"])
async def test_the_end_of_one_operation_puts_back_what_only_that_one_needed(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    interface, device, medium, couplers = _WAYS[name]
    way = _Way(monkeypatch, interface, *couplers)
    talking = way.paths.unicast(_ia(device))
    searching = way.paths.broadcast(_ia(device), system_broadcast=True, medium=medium)
    assert talking is not None and searching is not None
    await way.paths.add(talking)
    alone = way.left
    await way.paths.add(searching)
    assert way.left != alone
    await way.paths.remove(searching)
    for left in way.left.values():
        assert set(left) == {"white list"}
    await way.paths.remove(talking)
    assert way.left == {}


# ---- Every 30 s ------------------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["ignored", "late"])
async def test_a_repetition_that_fails_leaves_the_path_open(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: str
) -> None:
    """The settings are sent again while the operation runs. One lost answer must not close the
    path under it."""
    repeat = asyncio.Event()
    slept = asyncio.Event()

    async def wait_for_the_test(_seconds: float) -> None:
        slept.set()
        await repeat.wait()
        repeat.clear()

    interface, device, medium, couplers = _WAYS["media coupler"]
    for number in range(1, 6):
        way = _Way(monkeypatch, interface, *couplers)
        coupler = way.couplers["1.2.0"]
        with monkeypatch.context() as patch:
            patch.setattr(
                communication_path,
                "asyncio",
                _Asyncio(sleep=wait_for_the_test),
            )
            async with broadcast_path(
                way.xknx, _ia(device), system_broadcast=True, medium=medium
            ):
                opened = way.left
                await slept.wait()
                coupler.fail_at, coupler.failure = coupler.commands + number, failure
                caplog.clear()
                with caplog.at_level(logging.WARNING):
                    slept.clear()
                    repeat.set()
                    await slept.wait()
                assert "coupler 1.2.0 could not be opened: no answer" in caplog.text
                assert way.left == opened, f"command {number}"
        assert way.left == {}


async def test_a_white_list_that_ended_meanwhile_is_added_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two repetitions are 60 s apart when the one between them fails, so the white list may
    have ended: the next repetition adds the partners instead of only prolonging it."""
    way = _Way(monkeypatch, "1.0.250", Coupler(_ia("1.2.0"), block_unicast=True))
    coupler = way.couplers["1.2.0"]
    rounds: asyncio.Queue[None] = asyncio.Queue()
    slept: asyncio.Queue[None] = asyncio.Queue()

    async def wait_for_the_test(_seconds: float) -> None:
        slept.put_nowait(None)
        await rounds.get()

    async def repeat() -> None:
        rounds.put_nowait(None)
        await slept.get()

    monkeypatch.setattr(
        communication_path, "asyncio", _Asyncio(sleep=wait_for_the_test)
    )
    request = way.paths.unicast(_ia("1.2.5"))
    assert request is not None
    await way.paths.add(request)
    await slept.get()
    way.log.clear()
    await repeat()
    assert way.log == [("1.2.0", _white_list(_RETRIGGER, "1.0.250"))]
    coupler.fail_at, coupler.failure = coupler.commands + 1, "ignored"
    await repeat()
    coupler.white_list.clear()
    way.log.clear()
    await repeat()
    assert way.log == [("1.2.0", _white_list(_ADD, "1.0.250", ("1.2.5", 1)))]
    assert way.left == {"1.2.0": {"white list": {"1.2.5"}}}
    await way.paths.remove(request)
    assert way.left == {}


class _Asyncio:
    """``asyncio`` with some of its functions replaced, for one module only."""

    def __init__(self, **replaced: Callable[..., Any]) -> None:
        self._replaced = replaced

    def __getattr__(self, name: str) -> Any:
        return self._replaced.get(name) or getattr(cast("Any", asyncio), name)


# ---- Closing the system broadcasts early ------------------------------------------------------


@pytest.mark.parametrize("failure", ["ignored", "late"])
@pytest.mark.parametrize("name", ["media coupler", "IP router"])
async def test_closing_that_fails_leaves_nothing_after_the_operation(
    monkeypatch: pytest.MonkeyPatch, name: str, failure: str
) -> None:
    """The routing of system broadcasts is ended before the operation. When a command for it
    fails, the operation goes on with its path open, and the end puts everything back."""
    interface, device, medium, couplers = _WAYS[name]
    for number in range(1, 5):
        way = _Way(monkeypatch, interface, *couplers)
        coupler = way.couplers[str(couplers[-1].address)]
        async with broadcast_path(
            way.xknx, _ia(device), system_broadcast=True, medium=medium
        ) as path:
            coupler.fail_at, coupler.failure = coupler.commands + number, failure
            await path.close_system_broadcast()
            assert coupler.left["white list"] == {device}
            assert coupler.left["broadcast 1"] == coupler.left["broadcast 2"] == 1
        left = way.left.get(coupler.name, {})
        # The temporary system broadcast routing is not sent "off" by an early close; it ends
        # after 60 s.
        assert not [key for key in left if not key.startswith("system broadcast")]
