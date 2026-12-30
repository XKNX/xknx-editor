"""Commands of the older Gira gateways whose answer, or the command itself, gets lost."""

from collections import deque
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionTimeout
from xknx.telegram import Telegram
from xknx.telegram.apci import APCI, PropertyValueRead, PropertyValueWrite

from packages.dali.tests.gira_classic_support import ClassicConnection
from packages.recover.tests._fakes import FakeConnection
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_gateway import GiraGateway
from xknxeditor.dali.gira_gateway_model import GiraGatewayEcg, GiraGatewaySceneValue
from xknxeditor.dali.profiles import GIRA_CLASSIC, GIRA_TW, GiraGatewayProfile
from xknxeditor.download import DeviceProgrammer, programmer

_SIZES = {210: 3, 211: 4, 212: 6, 214: 1}


class Gateway(FakeConnection):
    """A gateway behind the real programmer, with a register that runs its commands.

    ``lost`` tells for a command what does not arrive: the "command" itself, or its "answer"
    once ("late": the next read gets it).
    """

    def __init__(self, profile: GiraGatewayProfile) -> None:
        if profile.classic:
            self.index, app, types = 5, 3, {}
        else:
            self.index, app = 7, 6
            types = {n: n for n in (0, 1, 2, 4, 5)} | {
                3: 9,
                app: 3,
                self.index: profile.object_type,
            }
        super().__init__(
            descriptor=profile.mask_version,
            object_types=types,
            properties={(app, 6): b"\x01", (app, 13): profile.app_info},
        )
        self.profile = profile
        self.lost: dict[bytes, str] = {}
        self.results: dict[int, int] = {}
        self.register: deque[bytes] = deque([self.state()])
        self.commands: list[bytes] = []
        self.trace: list[bytes | None] = []
        self.late: Telegram | None = None
        self.tables = {pid: bytearray(size * 64) for pid, size in _SIZES.items()}
        self.tables[210][:3] = bytes.fromhex("123456")

    def state(self, *data: int) -> bytes:
        return bytes(data).ljust(self.profile.command_size, b"\x00")

    def take(self, command: bytes) -> None:
        function, number = command[:2]
        if function == 1:
            states = [self.state(1, 2, 1), self.state(1, 3, 1), self.state()]
        elif function in (2, 5):
            states = [self.state(function), self.state()]
        elif function in (3, 4):
            result = self.results.get(number, 1)
            states = [
                self.state(function, number),
                self.state(function, number, result),
            ]
        else:
            states = [self.state()]
        self.register = deque(states)

    async def request(
        self, payload: APCI, expected: type[APCI] | None = None
    ) -> Telegram:
        if isinstance(payload, PropertyValueWrite):
            return self.write(payload)
        if isinstance(payload, PropertyValueRead) and payload.object_index == (
            self.index
        ):
            if payload.property_id == 209:
                self.trace.append(None)
                if self.late is not None:
                    late, self.late = self.late, None
                    return late
                state = self.register[0]
                if len(self.register) > 1:
                    self.register.popleft()
                return ClassicConnection.response(payload, state)
            if payload.property_id in _SIZES:
                size = _SIZES[payload.property_id]
                start = (payload.start_index - 1) * size
                table = self.tables[payload.property_id]
                return ClassicConnection.response(
                    payload, bytes(table[start : start + payload.count * size])
                )
        return await super().request(payload, expected)

    def write(self, payload: PropertyValueWrite) -> Telegram:
        answer = ClassicConnection.response(payload, payload.data)
        if payload.property_id != 209:
            start = (payload.start_index - 1) * _SIZES[payload.property_id]
            table = self.tables[payload.property_id]
            table[start : start + len(payload.data)] = payload.data
            return answer
        self.commands.append(payload.data)
        self.trace.append(payload.data)
        lost = self.lost.pop(payload.data, None)
        if lost != "command":
            self.take(payload.data)
        if lost == "late":
            self.late = answer
        if lost is not None:
            raise ManagementConnectionTimeout("no answer")
        return answer


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(programmer, "_TRANSIENT_RETRY_DELAY", 0)


def commissioning(gateway: Gateway) -> GiraGateway:
    return GiraGateway(
        DeviceProgrammer(gateway), profile=gateway.profile, poll_interval=0
    )


def _ecgs(*numbers: int) -> list[GiraGatewayEcg]:
    return [
        GiraGatewayEcg(n, long_address=0x100000 + n, found_type=8, groups=(n,))
        for n in numbers
    ]


Command = Callable[[GiraGateway], Awaitable[Any]]

# What starts something: the operation, its command, and what is sent after it.
STARTS: dict[str, tuple[GiraGatewayProfile, Command, list[int], list[list[int]]]] = {}
for _name, _profile in {"1060": GIRA_CLASSIC, "2108": GIRA_TW}.items():
    STARTS[f"{_name} search"] = _profile, lambda g: g.search(), [1], [[255]]
    STARTS[f"{_name} clear groups"] = _profile, lambda g: g.clear_groups(), [2], []
    STARTS[f"{_name} groups"] = (
        _profile,
        lambda g: g.program(_ecgs(1), addresses=False),
        [3, 1],
        [[255]],
    )
STARTS["2108 addresses"] = (
    GIRA_TW,
    lambda g: g.program(_ecgs(1), addresses=True),
    [4, 1],
    [[255]],
)
STARTS["2108 reset"] = GIRA_TW, lambda g: g.reset(), [5], []

starts = pytest.mark.parametrize("name", STARTS)


@starts
async def test_a_command_whose_answer_got_lost_goes_on(name: str) -> None:
    profile, operation, data, _ = STARTS[name]
    good = Gateway(profile)
    expected = await operation(commissioning(good))
    gateway = Gateway(profile)
    gateway.lost = {gateway.state(*data): "answer"}
    assert await operation(commissioning(gateway)) == expected
    assert not gateway.lost
    assert gateway.commands == good.commands
    assert gateway.commands.count(gateway.state(*data)) == 1
    assert gateway.tables == good.tables


@starts
async def test_a_command_that_got_lost_is_an_error(name: str) -> None:
    profile, operation, data, after = STARTS[name]
    gateway = Gateway(profile)
    gateway.lost = {gateway.state(*data): "command"}
    with pytest.raises(ManagementConnectionTimeout, match="no answer"):
        await operation(commissioning(gateway))
    assert gateway.commands == [gateway.state(*d) for d in (data, *after)]


@starts
async def test_a_lost_answer_of_a_finished_command_is_an_error(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A register at 0 looks the same as before the command."""
    profile, operation, data, after = STARTS[name]
    gateway = Gateway(profile)
    gateway.lost = {gateway.state(*data): "answer"}
    monkeypatch.setattr(
        gateway,
        "take",
        lambda command: setattr(gateway, "register", deque([gateway.state()])),
    )
    with pytest.raises(ManagementConnectionTimeout, match="no answer"):
        await operation(commissioning(gateway))
    assert gateway.commands == [gateway.state(*d) for d in (data, *after)]


@starts
@pytest.mark.parametrize("lost", [None, "answer"])
async def test_a_command_the_gateway_reports_as_failed(
    name: str, lost: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The register shows the error only once here, so it has to be taken when it is read."""
    profile, operation, data, after = STARTS[name]
    gateway = Gateway(profile)
    if lost is not None:
        gateway.lost = {gateway.state(*data): lost}
    monkeypatch.setattr(
        gateway,
        "take",
        lambda command: setattr(
            gateway, "register", deque([gateway.state(100), gateway.state()])
        ),
    )
    with pytest.raises(DaliCommissioningError):
        await operation(commissioning(gateway))
    assert gateway.commands == [gateway.state(*d) for d in (data, *after)]


@pytest.mark.parametrize("profile", [GIRA_CLASSIC, GIRA_TW], ids=["1060", "2108"])
async def test_the_result_of_the_ecg_before_is_not_taken_for_the_next(
    profile: GiraGatewayProfile,
) -> None:
    gateway = Gateway(profile)
    gateway.lost = {gateway.state(3, 2): "command"}
    with pytest.raises(ManagementConnectionTimeout, match="no answer"):
        await commissioning(gateway).program(_ecgs(1, 2, 3), addresses=False)
    assert gateway.commands == [gateway.state(*d) for d in ((3, 1), (3, 2), (255,))]


@pytest.mark.parametrize("profile", [GIRA_CLASSIC, GIRA_TW], ids=["1060", "2108"])
async def test_the_second_ecg_has_its_own_result_after_a_lost_answer(
    profile: GiraGatewayProfile,
) -> None:
    gateway = Gateway(profile)
    gateway.lost = {gateway.state(3, 2): "answer"}
    gateway.results = {2: 7}
    with pytest.raises(DaliCommissioningError, match=r"\n2: .*\(7\)$"):
        await commissioning(gateway).program(_ecgs(1, 2, 3), addresses=False)
    assert gateway.commands == [
        gateway.state(*d) for d in ((3, 1), (3, 2), (3, 3), (255,))
    ]


async def test_a_late_answer_is_not_taken_for_the_result() -> None:
    """It repeats the flags sent, and compatibility mode looks like "assigned"."""
    gateway = Gateway(GIRA_TW)
    gateway.lost = {gateway.state(4, 1, 1): "late"}
    gateway.results = {1: 7}
    with pytest.raises(DaliCommissioningError, match=r"\(7\)$"):
        await commissioning(gateway).program(
            _ecgs(1), addresses=True, compatibility=True
        )
    assert gateway.commands == [gateway.state(4, 1, 1), gateway.state(255)]


_REPEATED: dict[str, tuple[Command, list[int]]] = {
    "abort": (lambda g: g.search(), [255]),
    "abort after assigning": (lambda g: g.program(_ecgs(1), addresses=False), [255]),
    "sign of life": (lambda g: g.keep_test_alive(), [60, 1]),
    "switch": (lambda g: g.switch(1, True), [10, 1, 1]),
    "brightness": (lambda g: g.brightness(1, 9), [12, 1, 9]),
    "scene": (lambda g: g.write_scene(1, [_SCENE]), [31, 1, 1]),
    "scene channel": (lambda g: g.write_scene(1, [_SCENE]), [32, 1, 9]),
    "scene end": (lambda g: g.write_scene(1, [_SCENE]), [31, 1]),
}
_SCENE = GiraGatewaySceneValue(1, 9, 2700, True, False)


@pytest.mark.parametrize("lost", ["answer", "command"])
@pytest.mark.parametrize("name", _REPEATED)
async def test_everything_else_is_sent_again(name: str, lost: str) -> None:
    operation, data = _REPEATED[name]
    gateway = Gateway(GIRA_CLASSIC)
    command = gateway.state(*data)
    gateway.lost = {command: lost}
    if name == "abort":
        gateway.lost[gateway.state(1)] = "command"
        with pytest.raises(ManagementConnectionTimeout):
            await operation(commissioning(gateway))
    else:
        await operation(commissioning(gateway))
    assert not gateway.lost
    assert gateway.commands.count(command) == 2


@pytest.mark.parametrize("profile", [GIRA_CLASSIC, GIRA_TW], ids=["1060", "2108"])
async def test_without_a_loss_the_register_is_read_as_before(
    profile: GiraGatewayProfile,
) -> None:
    gateway = Gateway(profile)
    progress: list[tuple[int, int]] = []
    await commissioning(gateway).search(progress=lambda *n: progress.append(n))
    assert progress == [(2, 1), (3, 1), (0, 0)]
    assert gateway.trace == [None, gateway.state(1), None, None, None]
    gateway.trace.clear()
    await commissioning(gateway).program(_ecgs(1, 2), addresses=False)
    assert gateway.trace == [
        *(None, None),
        *(gateway.state(3, 1), None, None),
        *(gateway.state(3, 2), None, None),
        gateway.state(255),
    ]
    gateway.trace.clear()
    await commissioning(gateway).clear_groups()
    assert gateway.trace == [None, None, gateway.state(2), None, None]
