"""The ABB Split Unit Gateway SUG/U 1.1 against a gateway that answers its function property
requests."""

from __future__ import annotations

import asyncio

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR, sugu
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import IbusError, ParamValue
from xknxeditor.vendor.ibus.sugu import (
    ACCESS_MODES,
    ACTIVE,
    FAN_SPEEDS,
    INACTIVE,
    LOCKED_NOTE,
    MODES,
    NOT_SUPPORTED,
    OFF,
    ON,
    READ_ONLY_NOTE,
    SUPPORTED,
    SplitUnitGateway,
    device,
    examples,
    fan_speed_values,
)

_UNCHANGED = 0xF0
CONTROL4 = 0x01D6


def _name(text: str) -> bytes:
    """A name as the gateway gives it in three parts: its length, its text and spaces."""
    return (bytes((len(text),)) + text.encode()).ljust(21, b" ")


class FakeGateway:
    """Answers as the demo gateway of the vendor tool: ``answers`` per (service, function),
    the state of the split unit in ``status``."""

    def __init__(self) -> None:
        manufacturer, remote = _name("AIRWELL"), _name("RC4")
        self.answers: dict[tuple[int, int], bytes] = {
            (3, 2): b"\x1f",
            (3, 3): bytes((51, 5)),
            (3, 4): b"\xff",
            (3, 5): bytes((18,)),
            (3, 6): bytes((36,)),
            (3, 7): b"\x01",
            **{(3, 10 + n): manufacturer[7 * n : 7 * n + 7] for n in range(3)},
            **{(3, 13 + n): remote[7 * n : 7 * n + 7] for n in range(3)},
            (2, 0): bytes((1, 20, 26)),
            (2, 1): b"\x00",
            (2, 2): b"\x01",
            (2, 3): b"\x01",
            (2, 4): b"\x01",
            (2, 5): b"\x01",
            (2, 6): b"\x00",
            (2, 9): b"\x01",
            (2, 10): b"\x00",
            (2, 13): b"\x00",
            (2, 14): b"\x01",
            (2, 17): b"\x01",
            (2, 18): b"\x00",
            (2, 24): b"\x02",
        }
        self.status = bytearray((1, 2, 22, 0, 1, 3, 0))
        self.requests: list[bytes] = []
        self.load_state_reads = 0

    @property
    def writes(self) -> list[bytes]:
        return [r for r in self.requests if r[0] == 1 and r[1] != 0]

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        assert (object_index, property_id) == (7, 201)
        self.requests.append(data)
        if data[:2] == b"\x01\x00":
            return bytes(self.status)
        if data[:2] == b"\x01\x01":
            for index, value in enumerate(data[2:]):
                if value != _UNCHANGED:
                    self.status[index] = value
            return b""
        if data[0] == 1:
            return b""
        return self.answers[(data[0], data[1])]

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        assert (object_index, property_id, count, start_index) == (4, 5, 1, 1)
        self.load_state_reads += 1
        return b"\x01"

    async def write_property(
        self,
        object_index: int,
        property_id: int,
        data: bytes,
        *,
        count: int = 1,
        start_index: int = 1,
        verify: bool = True,
    ) -> bytes:
        raise AssertionError("no property write")


class RecordingBus(Bus):
    """A bus that notes its pauses instead of waiting, on a clock that only its pauses
    advance; ``log`` holds the requests and the pauses in their order, ``sent`` the time
    of each request."""

    def __init__(self, fake: FakeGateway) -> None:
        super().__init__(fake, interval=0)
        self.sleeps: list[float] = []
        self.log: list[bytes | float] = []
        self.sent: list[tuple[float, bytes]] = []
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    async def function(self, object_index: int, property_id: int, data: bytes) -> bytes:
        self.log.append(data)
        self.sent.append((self.now, data))
        return await super().function(object_index, property_id, data)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.log.append(seconds)
        self.now += max(0.0, seconds)


def _gateway() -> SplitUnitGateway:
    found = device(ABB, 0xA0C1, 0x13)
    assert isinstance(found, SplitUnitGateway)
    return found


def _frame(index: int, value: int) -> bytes:
    state = bytearray([_UNCHANGED] * 7)
    state[index] = value
    return b"\x01\x01" + bytes(state)


async def _run(
    fake: FakeGateway, action: str, args: dict[str, ParamValue] | None = None
) -> RecordingBus:
    bus = RecordingBus(fake)
    assert await _gateway().run(bus, "operation", action, 0, args or {}) is None
    return bus


@pytest.mark.parametrize(
    ("manufacturer", "version", "name"),
    [
        (ABB, 0x13, "SUG/U 1.1"),
        (ABB, 0x10, "SUG/U 1.1"),
        (BUSCH_JAEGER, 0x11, "6186/40"),
        (VIMAR, 0x11, "SUG/U 1.1"),
        (CONTROL4, 0x13, "SUG/U 1.41"),
    ],
)
def test_applications(manufacturer: int, version: int, name: str) -> None:
    found = device(manufacturer, 0xA0C1, version)
    assert isinstance(found, SplitUnitGateway)
    assert found.product.name == name and found.channels == ()


@pytest.mark.parametrize(
    ("manufacturer", "number", "version"),
    [
        (0x0048, 0xA0C1, 0x13),  # Theben is not offered
        (CONTROL4, 0xA0C1, 0x0F),
        (CONTROL4, 0xA0C2, 0x11),
        (ABB, 0xA0C1, 0x0F),
        (ABB, 0xA0C2, 0x11),  # the program of the infrared controller
        (ABB, 0xA0C0, 0x13),
    ],
)
def test_other_applications(manufacturer: int, number: int, version: int) -> None:
    assert device(manufacturer, number, version) is None


async def test_overview_reads_the_remote_control_database() -> None:
    fake = FakeGateway()
    bus = RecordingBus(fake)
    state = await _gateway().read(bus, "overview", 0)
    assert state.values == {
        "remote_control": {"manufacturer": "AIRWELL", "remote": "RC4"},
        "split_unit": {
            "setpoint_min": 18,
            "setpoint_max": 36,
            "horizontal_swing": SUPPORTED,
            "vertical_swing": SUPPORTED,
            "silent_mode": SUPPORTED,
        },
        "modes": dict.fromkeys(
            ("automatic", "heating", "cooling", "fan", "dry"), SUPPORTED
        ),
        "fan_speeds": {"automatic": SUPPORTED, "min": 1, "med": 3, "max": 5},
        "gateway": {"access": ACCESS_MODES[2]},
    }
    assert fake.load_state_reads == 1
    assert fake.requests == [
        bytes(r)
        for r in (
            (3, 2),
            (3, 5),
            (3, 6),
            (3, 3),
            (3, 4),
            (3, 7),
            (2, 24),
            (3, 13),
            (3, 14),
            (3, 15),
            (3, 10),
            (3, 11),
            (3, 12),
        )
    ]
    # The names are read in parts with the short pause, the configuration with the long.
    assert bus.log[1::2] == [0.1] * 7 + [0.05] * 6


def _pause(request: bytes) -> float:
    if request[0] == 1 and request[1] != 0:
        return 1.5
    if request[0] == 3:
        return 0.05 if request[1] >= 10 else 0.1
    return 0.05 if request[0] == 1 or request[1] in (1, 6, 10, 14, 18) else 0.1


def _check_pauses(bus: RecordingBus) -> None:
    requests = [r for r in bus.log[::2] if isinstance(r, bytes)]
    assert len(requests) == len(bus.log) // 2
    assert bus.log[1::2] == [_pause(r) for r in requests]


async def test_every_request_is_followed_by_its_pause() -> None:
    fake = FakeGateway()
    for read in ("overview", "operation"):
        bus = RecordingBus(fake)
        await _gateway().read(bus, read, 0)
        _check_pauses(bus)
    for action, args in (
        ("switch_on", {}),
        ("set_mode", {"mode": 2}),
        ("set_setpoint", {"setpoint": 21}),
        ("set_silent_mode", {"state": 1}),
        ("save_scene", {"scene": 3}),
    ):
        _check_pauses(await _run(fake, action, args))


def test_fan_speeds_and_swing_the_split_unit_lacks() -> None:
    assert fan_speed_values(0x0500) == {
        "automatic": NOT_SUPPORTED,
        "min": NOT_SUPPORTED,
        "med": NOT_SUPPORTED,
        "max": 5,
    }


async def test_overview_without_swing_and_an_unknown_access() -> None:
    fake = FakeGateway()
    fake.answers[(3, 4)] = b"\x0f"
    fake.answers[(3, 2)] = b"\x06"
    fake.answers[(2, 24)] = b"\x07"
    state = await _gateway().read(RecordingBus(fake), "overview", 0)
    unit = state.values["split_unit"]
    assert unit["horizontal_swing"] is SUPPORTED
    assert unit["vertical_swing"] is NOT_SUPPORTED
    assert state.values["modes"]["heating"] is SUPPORTED
    assert state.values["modes"]["automatic"] is NOT_SUPPORTED
    assert state.values["gateway"]["access"] == 7


async def test_operation_reads_the_state_and_the_priorities() -> None:
    fake = FakeGateway()
    state = await _gateway().read(RecordingBus(fake), "operation", 0)
    assert state.values == {
        "status": {
            "power": ON,
            "mode": MODES[2],
            "setpoint": 22,
            "fan_speed": FAN_SPEEDS[3],
            "vertical_swing": OFF,
            "horizontal_swing": ON,
            "silent_mode": OFF,
        },
        "setpoint_limit": {"minimum": 20, "maximum": 26, "state": ACTIVE},
        # Presence is not enabled in the parameters.
        "priorities": {
            "forced_operation": INACTIVE,
            "window_contact": INACTIVE,
            # The object of the delayed switch-off is active at 0.
            "delay_switch_off": ACTIVE,
        },
    }
    assert not state.notes
    assert fake.load_state_reads == 1
    assert fake.requests[-6:] == [
        bytes(r) for r in ((1, 0), (2, 6), (2, 10), (2, 14), (2, 18), (2, 1))
    ]


async def test_operation_notes_read_only_access_and_a_lock() -> None:
    fake = FakeGateway()
    fake.answers[(2, 24)] = b"\x01"
    fake.answers[(2, 10)] = b"\x01"
    fake.answers[(2, 0)] = bytes((0, 20, 26))
    fake.status = bytearray((0, 9, _UNCHANGED, 1, 0, 7, 1))
    state = await _gateway().read(RecordingBus(fake), "operation", 0)
    assert state.notes == [READ_ONLY_NOTE, LOCKED_NOTE]
    assert state.values["status"] == {
        "power": OFF,
        "mode": None,
        "setpoint": None,
        "fan_speed": None,
        "vertical_swing": ON,
        "horizontal_swing": OFF,
        "silent_mode": ON,
    }
    assert state.values["setpoint_limit"] == {}
    assert state.values["priorities"]["window_contact"] is ACTIVE
    fake.answers[(2, 18)] = b"\x01"
    state = await _gateway().read(RecordingBus(fake), "operation", 0)
    assert state.values["priorities"]["delay_switch_off"] is INACTIVE


@pytest.mark.parametrize(
    ("answers", "status", "unavailable"),
    [
        ({(3, 2): b"\x06"}, (1, 0, 22, 0, 1, 3, 0), {"mode"}),
        ({(3, 3): bytes((0x31, 5))}, (1, 2, 22, 0, 1, 1, 0), {"fan_speed"}),
        (
            {(2, 3): b"\x00"},
            (1, 2, 22, 1, 1, 3, 0),
            {"vertical_swing", "horizontal_swing"},
        ),
        ({(3, 4): b"\x0f"}, (1, 2, 22, 1, 1, 3, 0), {"vertical_swing"}),
        ({(3, 4): b"\xf0"}, (1, 2, 22, 1, 1, 3, 0), {"horizontal_swing"}),
        ({(3, 7): b"\x00"}, (1, 2, 22, 0, 1, 3, 1), {"silent_mode"}),
        ({(2, 2): b"\x00"}, (1, 2, 22, 0, 1, 3, 1), {"silent_mode"}),
    ],
)
async def test_operation_shows_only_what_is_supported_and_enabled(
    answers: dict[tuple[int, int], bytes],
    status: tuple[int, ...],
    unavailable: set[str],
) -> None:
    fake = FakeGateway()
    fake.answers.update(answers)
    fake.status = bytearray(status)
    shown = (await _gateway().read(RecordingBus(fake), "operation", 0)).values["status"]
    assert {key for key, value in shown.items() if value is None} == unavailable


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (((1, 0), bytes(8)), "no valid state"),
        (((1, 0), bytes(6)), "no answer to request 1.0"),
        (((2, 0), b"\x01"), "no answer to request 2.0"),
    ],
)
async def test_operation_refuses_short_answers(
    answer: tuple[tuple[int, int], bytes], message: str
) -> None:
    fake = FakeGateway()
    key, value = answer
    if key == (1, 0):
        fake.status = bytearray(value)
    else:
        fake.answers[key] = value
    with pytest.raises(IbusError, match=message):
        await _gateway().read(RecordingBus(fake), "operation", 0)


async def test_overview_refuses_bad_fan_speeds_and_an_empty_name() -> None:
    fake = FakeGateway()
    fake.answers[(3, 3)] = bytes(3)
    with pytest.raises(IbusError, match="fan speeds"):
        await _gateway().read(RecordingBus(fake), "overview", 0)
    fake = FakeGateway()
    for function in (13, 14, 15):
        fake.answers[(3, function)] = b""
    with pytest.raises(IbusError, match="no name"):
        await _gateway().read(RecordingBus(fake), "overview", 0)


async def test_switch_on_and_off() -> None:
    fake = FakeGateway()
    bus = await _run(fake, "switch_off")
    assert fake.writes == [_frame(0, 0)]
    assert bus.sleeps[-1] == 1.5
    await _run(fake, "switch_on")
    assert fake.writes[-1] == _frame(0, 1)
    assert fake.status[0] == 1


async def test_changes_need_read_write_access_and_no_lock() -> None:
    fake = FakeGateway()
    fake.answers[(2, 24)] = b"\x01"
    with pytest.raises(IbusError, match="do not allow changes"):
        await _run(fake, "switch_on")
    fake.answers[(2, 24)] = b"\x02"
    for state in ((2, 6), (2, 10)):
        locked = FakeGateway()
        locked.answers[state] = b"\x01"
        with pytest.raises(IbusError, match="locks this function"):
            await _run(locked, "switch_on")
        assert not locked.writes
    assert not fake.writes


async def test_set_mode_only_to_a_mode_of_the_split_unit() -> None:
    fake = FakeGateway()
    await _run(fake, "set_mode", {"mode": 4})
    assert fake.writes == [_frame(1, 4)]
    fake.answers[(3, 2)] = b"\x0f"
    with pytest.raises(ValueError, match="operating mode"):
        await _run(fake, "set_mode", {"mode": 4})
    assert len(fake.writes) == 1


async def test_setpoint_within_the_active_limit_else_the_split_unit_range() -> None:
    fake = FakeGateway()
    await _run(fake, "set_setpoint", {"setpoint": 26})
    assert fake.writes == [_frame(2, 26)]
    with pytest.raises(ValueError, match="between 20 and 26"):
        await _run(fake, "set_setpoint", {"setpoint": 30})
    fake.answers[(2, 1)] = b"\x01"
    await _run(fake, "set_setpoint", {"setpoint": 30})
    fake.answers[(2, 0)] = bytes((0, 20, 26))
    fake.answers[(2, 1)] = b"\x00"
    with pytest.raises(ValueError, match="between 18 and 36"):
        await _run(fake, "set_setpoint", {"setpoint": 17})
    assert fake.writes == [_frame(2, 26), _frame(2, 30)]


async def test_fan_speed_only_a_stage_the_split_unit_has() -> None:
    fake = FakeGateway()
    await _run(fake, "set_fan_speed", {"speed": 0})
    await _run(fake, "set_fan_speed", {"speed": 3})
    assert fake.writes == [_frame(5, 0), _frame(5, 3)]
    fake.answers[(3, 3)] = bytes((0x30, 5))
    with pytest.raises(ValueError, match="fan speed"):
        await _run(fake, "set_fan_speed", {"speed": 1})


@pytest.mark.parametrize(
    ("action", "index"),
    [
        ("set_vertical_swing", 3),
        ("set_horizontal_swing", 4),
        ("set_silent_mode", 6),
    ],
)
async def test_toggles(action: str, index: int) -> None:
    fake = FakeGateway()
    await _run(fake, action, {"state": 1})
    await _run(fake, action, {"state": 0})
    assert fake.writes == [_frame(index, 1), _frame(index, 0)]


@pytest.mark.parametrize(
    ("action", "answer"),
    [
        ("set_vertical_swing", ((3, 4), b"\x0f")),
        ("set_horizontal_swing", ((3, 4), b"\xf0")),
        ("set_horizontal_swing", ((2, 3), b"\x00")),
        ("set_silent_mode", ((3, 7), b"\x00")),
        ("set_silent_mode", ((2, 2), b"\x00")),
    ],
)
async def test_toggles_need_the_parameter_and_the_split_unit(
    action: str, answer: tuple[tuple[int, int], bytes]
) -> None:
    fake = FakeGateway()
    fake.answers[answer[0]] = answer[1]
    with pytest.raises(
        IbusError, match="not enabled in the parameters or not supported"
    ):
        await _run(fake, action, {"state": 1})
    assert not fake.writes


async def test_scenes() -> None:
    fake = FakeGateway()
    await _run(fake, "recall_scene", {"scene": 1})
    bus = await _run(fake, "save_scene", {"scene": 64})
    assert [r for r in fake.requests if r[0] == 1] == [b"\x01\x03\x00", b"\x01\x04\x3f"]
    assert bus.sleeps[-1] == 1.5
    fake.answers[(2, 4)] = b"\x00"
    with pytest.raises(IbusError, match="Scenes are not enabled"):
        await _run(fake, "recall_scene", {"scene": 2})


async def _test_transmitter(
    bus: RecordingBus, monkeypatch: pytest.MonkeyPatch, telegrams: int
) -> None:
    monkeypatch.setattr(sugu, "_clock", bus.clock)
    assert (
        await _gateway().run(
            bus, "operation", "test_transmitter", 0, {"telegrams": telegrams}
        )
        is None
    )


async def test_transmitter_test_alternates_22_and_21_every_4_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeGateway()
    bus = RecordingBus(fake)
    await _test_transmitter(bus, monkeypatch, 3)
    assert fake.writes == [_frame(2, 22), _frame(2, 21), _frame(2, 22)]
    # The checks before each further telegram take 0.2 s; the 4 s steps do not drift.
    times = [t for t, request in bus.sent if request[:2] == b"\x01\x01"]
    assert times == pytest.approx([0.2, 4.4, 8.4])
    checks = [request for _, request in bus.sent if request[0] == 2]
    assert checks == [b"\x02\x18", b"\x02\x06", b"\x02\x0a"] * 3


class LockingGateway(FakeGateway):
    """Opens the window contact with the first state written."""

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        answer = await super().invoke_function_property(object_index, property_id, data)
        if data[:2] == b"\x01\x01":
            self.answers[(2, 10)] = b"\x01"
        return answer


async def test_transmitter_test_stops_when_a_lock_appears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = LockingGateway()
    with pytest.raises(IbusError, match="locks this function"):
        await _test_transmitter(RecordingBus(fake), monkeypatch, 30)
    assert fake.writes == [_frame(2, 22)]


class CancellingBus(RecordingBus):
    """Is cancelled at its pause number ``at``."""

    def __init__(self, fake: FakeGateway, at: int) -> None:
        super().__init__(fake)
        self.at = at

    async def sleep(self, seconds: float) -> None:
        await super().sleep(seconds)
        if len(self.sleeps) == self.at:
            raise asyncio.CancelledError


@pytest.mark.parametrize("at", range(1, 15))
async def test_cancelling_the_transmitter_test_sends_nothing_more(
    monkeypatch: pytest.MonkeyPatch, at: int
) -> None:
    fake = FakeGateway()
    bus = CancellingBus(fake, at)
    with pytest.raises(asyncio.CancelledError):
        await _test_transmitter(bus, monkeypatch, 3)
    # Nothing is sent after the pause the operation was cancelled in.
    assert bus.log[-1] == bus.sleeps[-1] and len(bus.sleeps) == at
    assert all(w in (_frame(2, 22), _frame(2, 21)) for w in fake.writes)


async def test_arguments_are_checked_before_anything_is_sent() -> None:
    fake = FakeGateway()
    for action, args in (
        ("recall_scene", {"scene": 65}),
        ("set_mode", {"mode": 5}),
        ("set_setpoint", {"setpoint": 41}),
        ("test_transmitter", {"telegrams": 31}),
        ("switch_on", {"extra": 1}),
    ):
        with pytest.raises(ValueError):
            await _run(fake, action, args)  # type: ignore[arg-type]
    assert not fake.requests
    with pytest.raises(ValueError, match="Unknown action"):
        await _run(fake, "nothing")
    with pytest.raises(ValueError, match="channel"):
        await _gateway().read(RecordingBus(fake), "overview", 1)


def test_examples_are_consistent() -> None:
    found = examples()
    assert [d.product.name for d in found] == ["SUG/U 1.1", "6186/40"]
    for example in found:
        for page in example.pages():
            for action in page.actions:
                assert page.action(action.key) == (action, None)
                assert set(action.check({})) == {p.key for p in action.params}
            assert page.item is None
