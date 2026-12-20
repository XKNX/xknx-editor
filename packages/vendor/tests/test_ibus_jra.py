"""The requests of the ABB blind actuators JRA/S against an actuator that answers them."""

from __future__ import annotations

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.jra import (
    CONTROL4,
    NOT_A_DRIVE,
    OPERATING_MODES,
    REFERENCE_MOVEMENT,
    BlindActuator,
    device,
    dpt9_value,
    dpt9_word,
    examples,
)
from xknxeditor.vendor.ibus.model import Device, IbusError, Label, Page, Table, Values

# Blinds with automatic, heating/cooling, 1-bit forced operation, scenes and block
# enabled; travel detection, positions and a limited travel range by object.
_ENABLED = 0xEC
_EXTENDED = 0x23


def _scene_mask(scenes: set[int]) -> bytes:
    mask = bytearray(8)
    for scene in scenes:
        mask[(scene - 1) // 8] |= 1 << ((scene - 1) % 8)
    return bytes(mask)


class FakeActuator:
    """Answers requests as the JRA/S does: an answer replaces the property's content,
    a command only takes the request."""

    def __init__(self, outputs: int = 8) -> None:
        self.status = {
            n: bytearray((2, n, 0, _ENABLED, 0, 0x4C, 0, 0, 0, _EXTENDED))
            for n in range(outputs)
        }
        self.automatic = {
            n: bytearray((2, n, 0, 0, 0, 0, 0, 0)) for n in range(outputs)
        }
        self.times = {
            n: bytes((2, n, 0, 105, 0, 0x2C, 1, 0x78, 5, 7)) for n in range(outputs)
        }
        self.scenes = {n: _scene_mask({1, 64}) for n in range(outputs)}
        self.scene_code = 2
        self.content = bytes(10)
        self.writes: list[bytes] = []
        self.refused: set[int] = set()
        self.short: set[int] = set()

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
        # A scene command (object 20 of an output) is written from element 2.
        scene = data[0] == 10 and int.from_bytes(data[1:3], "little") % 30 == 20
        assert (object_index, property_id, count, start_index, verify) == (
            5,
            201,
            len(data),
            2 if scene else 1,
            False,
        )
        self.writes.append(data)
        if data[0] in self.refused:
            return b""
        output = data[1]
        if data[0] == 80:
            assert len(data) == 10
            self.content = bytes(self.status[output])
        elif data[0] == 81:
            assert len(data) == 8
            self.content = bytes(self.automatic[output])
        elif data[0] == 82:
            assert len(data) == 10
            self.content = self.times[output]
        elif data[0] == 83:
            assert len(data) == 8 and data[3] in (0, 1)
            half = self.scenes[output][4 * data[3] : 4 * data[3] + 4]
            self.content = bytes((self.scene_code, output, 0, data[3])) + half
        else:
            assert len(data) == 7
        if data[0] in self.short:
            self.content = self.content[:5]
        return data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        assert (object_index, property_id, start_index) == (5, 201, 1)
        assert count == len(self.writes[-1])
        return self.content[:count]

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")

    def commands(self) -> list[bytes]:
        return [w for w in self.writes if w[0] in (10, 11)]


def _actuator(number: int = 0xA061, version: int = 0x12) -> BlindActuator:
    found = device(ABB, number, version)
    assert isinstance(found, BlindActuator)
    return found


def _status_request(output: int) -> bytes:
    return bytes((80, output)) + bytes(8)


@pytest.mark.parametrize(
    ("number", "name", "outputs", "travel_detection", "manual", "motor"),
    [
        (0xA060, "JRA/S 2.230.5.1", 2, True, True, True),
        (0xA061, "JRA/S 4.230.5.1", 4, True, True, True),
        (0xA062, "JRA/S 8.230.5.1", 8, True, True, True),
        (0xA064, "JRA/S 4.24.5.1", 4, True, True, True),
        (0xA065, "JRA/S 2.230.2.1", 2, False, False, False),
        (0xA066, "JRA/S 4.230.2.1", 4, False, True, False),
        (0xA067, "JRA/S 8.230.2.1", 8, False, True, False),
        (0xA077, "JRA/S 2.230.1.1", 2, False, False, False),
        (0xA078, "JRA/S 4.230.1.1", 4, False, False, False),
        (0xA079, "JRA/S 8.230.1.1", 8, False, False, False),
    ],
)
@pytest.mark.parametrize("manufacturer", [ABB, BUSCH_JAEGER])
def test_applications(
    manufacturer: int,
    number: int,
    name: str,
    outputs: int,
    travel_detection: bool,
    manual: bool,
    motor: bool,
) -> None:
    found = device(manufacturer, number, 0x10)
    assert isinstance(found, BlindActuator)
    assert found.product.name == name
    assert found.channels == tuple(str(n) for n in range(1, outputs + 1))
    variant = found.variant
    assert (variant.travel_detection, variant.manual_status, variant.motor_status) == (
        travel_detection,
        manual,
        motor,
    )


@pytest.mark.parametrize(
    ("manufacturer", "number", "known"),
    [
        (VIMAR, 0xA078, True),
        (CONTROL4, 0xA079, True),
        (VIMAR, 0xA077, False),
        (CONTROL4, 0xA061, False),
        (0x0048, 0xA078, False),
        (ABB, 0xA063, False),
        (ABB, 0xA076, False),
    ],
)
def test_other_manufacturers_and_numbers(
    manufacturer: int, number: int, known: bool
) -> None:
    assert (device(manufacturer, number, 0x12) is not None) is known


def test_scenes_come_with_version_1_2() -> None:
    old, new = _actuator(version=0x11), _actuator(version=0x12)
    assert not old.scenes and new.scenes
    assert [b.key for b in old.page("positions").blocks] == ["positions"]
    assert [b.key for b in new.page("positions").blocks] == ["positions", "scenes"]
    labels = {a.label for a in _actuator(0xA065).page("control").actions}
    assert "Trigger Reference Movement" in labels
    assert "Trigger Travel Detection" in {a.label for a in old.page("control").actions}


async def test_status_of_a_blind_output() -> None:
    fake = FakeActuator()
    fake.status[2][3:9] = bytes((_ENABLED, 0x81, 0x03, 0x00, 10, 20))
    state = await _actuator().read(Bus(fake, interval=0), "status", 2)
    assert fake.writes == [_status_request(2)]
    assert state.values["output"] == {
        "operating_mode": OPERATING_MODES[0],
        "weather_safety_alarm": False,
        "manual_operation": True,
        "automatic_sun_protection": True,
        "heating_cooling_active": False,
        "motor_in_motion": True,
        "motor_error": True,
    }


async def test_status_without_manual_and_motor_status() -> None:
    fake = FakeActuator()
    fake.status[0][3] = 0x01
    fake.status[0][6] = 0x40
    state = await _actuator(0xA077).read(Bus(fake, interval=0), "status", 0)
    values = state.values["output"]
    assert values["operating_mode"] == Label(
        "Control without slat adjustment (roller shutter)"
    )
    assert values["weather_safety_alarm"] is True
    assert "manual_operation" not in values and "motor_error" not in values


@pytest.mark.parametrize(
    ("inverted", "height", "open_"),
    [(False, 0, True), (False, 9, False), (True, 9, True)],
)
async def test_status_of_a_ventilation_flap(
    inverted: bool, height: int, open_: bool
) -> None:
    fake = FakeActuator()
    fake.status[1][3] = 0x02
    fake.status[1][7] = height
    fake.status[1][9] = 0x10 if inverted else 0
    state = await _actuator().read(Bus(fake, interval=0), "status", 1)
    assert state.values["output"] == {
        "operating_mode": Label("Ventilation flaps, switching mode"),
        "weather_safety_alarm": False,
        "manual_operation": False,
        "output_inverted": inverted,
        "flap_open": open_,
    }


async def test_control_reads_the_position_and_the_travel_times() -> None:
    fake = FakeActuator()
    fake.status[3][5:9] = bytes((0x2C, 0, 255, 128))
    state = await _actuator().read(Bus(fake, interval=0), "control", 3)
    assert fake.writes == [_status_request(3), bytes((82, 3)) + bytes(8)]
    assert state.values["position"] == {
        "height": 100,
        "height_valid": True,
        "slat": 50,
        "slat_valid": True,
        "upper_end_position": False,
        "lower_end_position": True,
        "limited_travel_range": True,
    }
    assert state.values["times"] == {
        "travel_time_up": 10.5,
        "travel_time_down": 30.0,
        "slat_turn_time": 1400,
        "slat_steps": 7,
    }
    assert not state.notes


async def test_control_of_a_shutter_has_no_slats_and_tells_of_a_reference_movement() -> (
    None
):
    fake = FakeActuator()
    fake.status[0][3] = _ENABLED | 0x01
    fake.status[0][9] = 0
    state = await _actuator().read(Bus(fake, interval=0), "control", 0)
    assert "slat" not in state.values["position"]
    assert set(state.values["times"]) == {"travel_time_up", "travel_time_down"}
    assert state.notes == [REFERENCE_MOVEMENT]
    state = await _actuator(0xA066).read(Bus(fake, interval=0), "control", 0)
    assert not state.notes


@pytest.mark.parametrize("page", ["control", "positions", "automatic"])
@pytest.mark.parametrize("mode", [2, 3])
async def test_pages_of_a_drive_tell_a_flap_or_unused_output(
    page: str, mode: int
) -> None:
    fake = FakeActuator()
    fake.status[0][3] = mode
    state = await _actuator().read(Bus(fake, interval=0), page, 0)
    assert state.notes == [NOT_A_DRIVE] and not state.values and not state.rows
    assert fake.writes == [_status_request(0)]


async def test_positions_read_the_enabled_scenes() -> None:
    fake = FakeActuator()
    fake.scenes[1] = _scene_mask({1, 9, 33, 64})
    state = await _actuator().read(Bus(fake, interval=0), "positions", 1)
    assert state.values["positions"] == {
        "positions_enabled": True,
        "scenes_enabled": True,
    }
    assert [(r.key, r.label) for r in state.rows["scenes"]] == [
        ("1", 1),
        ("9", 9),
        ("33", 33),
        ("64", 64),
    ]
    assert fake.writes[1:] == [
        bytes((83, 1, 0, 0, 0, 0, 0, 0)),
        bytes((83, 1, 0, 1, 0, 0, 0, 0)),
    ]


async def test_positions_without_scenes() -> None:
    fake = FakeActuator()
    fake.status[0][3] = _ENABLED & ~0x40
    state = await _actuator().read(Bus(fake, interval=0), "positions", 0)
    assert state.rows["scenes"] == [] and len(fake.writes) == 1
    state = await _actuator(version=0x11).read(Bus(fake, interval=0), "positions", 0)
    assert state.values["positions"] == {"positions_enabled": True}
    assert "scenes" not in state.rows


async def test_automatic_control_and_heating_cooling() -> None:
    fake = FakeActuator()
    fake.status[2][5] = 0x00
    word = dpt9_word(22.5)
    fake.automatic[2][3:8] = bytes((0x2B, 51, 255)) + word.to_bytes(2, "little")
    state = await _actuator().read(Bus(fake, interval=0), "automatic", 2)
    assert fake.writes[1] == bytes((81, 2, 0, 0, 0, 0, 0, 0))
    assert state.values["automatic"] == {
        "automatic_enabled": True,
        "automatic_control_disabled": True,
        "direct_control_blocked": True,
        "height_for_sun": 20,
        "slat_for_sun": 100,
        "heating_cooling_enabled": True,
        "room_temperature": 22.5,
    }
    assert {r.key: r.cells["active"] for r in state.rows["inputs"]} == {
        "automatic": True,
        "sun": True,
        "presence": False,
        "heating": True,
        "cooling": False,
    }


async def test_alarms_of_an_output() -> None:
    fake = FakeActuator()
    fake.status[0][6] = 0x01 | 0x08 | 0x40
    state = await _actuator().read(Bus(fake, interval=0), "alarms", 0)
    assert {r.key: r.cells["active"] for r in state.rows["safety"]} == {
        "forced_operation": True,
        "block": False,
    }
    assert {r.key: r.cells["active"] for r in state.rows["weather"]} == {
        "wind_alarm_1": True,
        "wind_alarm_2": False,
        "wind_alarm_3": False,
        "rain_alarm": True,
        "frost_alarm": False,
    }
    fake.status[0][3] = 0x00
    state = await _actuator().read(Bus(fake, interval=0), "alarms", 0)
    assert state.rows["safety"] == []


async def test_all_reads_every_output() -> None:
    fake = FakeActuator()
    fake.status[1][3] = 0x02
    state = await _actuator(0xA060).read(Bus(fake, interval=0), "all", 0)
    assert [w[:2] for w in fake.writes] == [
        bytes((code, output)) for output in (0, 1) for code in (80, 82, 81)
    ]
    status, control, automatic = (
        state.rows[table] for table in ("status", "control", "automatic")
    )
    assert [(r.key, r.label) for r in status] == [("0", "1"), ("1", "2")]
    assert status[1].cells["operating_mode"] == OPERATING_MODES[2]
    assert control[0].cells["travel_time_up"] == 10.5 and control[1].cells == {}
    assert automatic[0].cells["sun"] is False and automatic[1].cells == {}
    assert state.rows["alarms"][1].cells["block"] is False


@pytest.mark.parametrize(
    ("action", "args", "row", "sent"),
    [
        ("move_up", {}, None, (10, 40, 0, 0)),
        ("move_down", {}, None, (10, 40, 0, 1)),
        ("step_up", {}, None, (10, 41, 0, 0)),
        ("stop", {}, None, (10, 41, 0, 0)),
        ("step_down", {}, None, (10, 41, 0, 1)),
        ("move_to_height", {"height": 127}, None, (10, 43, 0, 127)),
        ("move_to_slat", {"slat": 255}, None, (10, 44, 0, 255)),
        ("reference", {}, None, (10, 49, 0, 1)),
        ("activate_limited_travel_range", {}, None, (10, 42, 0, 1)),
        ("deactivate_limited_travel_range", {}, None, (10, 42, 0, 0)),
        ("move_to_position", {"position": 3}, None, (10, 46, 0, 0)),
        ("set_position", {"position": 2}, None, (10, 47, 0, 1)),
        ("change_height_for_sun", {"height": 20}, None, (10, 53, 0, 51)),
        ("change_slat_for_sun", {"slat": 0}, None, (10, 54, 0, 0)),
        (
            "simulate_room_temperature",
            {"temperature": 21},
            None,
            (10, 58, 0, 0x1A, 0x0C),
        ),
        ("activate_input", {}, "automatic", (10, 51, 0, 1)),
        ("deactivate_input", {}, "sun", (10, 52, 0, 0)),
        ("activate_input", {}, "cooling", (10, 57, 0, 1)),
        ("activate_safety", {}, "forced_operation", (11, 62, 0, 1)),
        ("deactivate_safety", {}, "block", (11, 61, 0, 0)),
        ("recall_scene", {}, "1", (10, 50, 0, 0)),
        ("store_scene", {}, "64", (10, 50, 0, 0xBF)),
    ],
)
async def test_commands_of_the_second_output(
    action: str, args: dict[str, object], row: str | None, sent: tuple[int, ...]
) -> None:
    fake = FakeActuator()
    actuator = _actuator()
    page = _page_of(actuator, action)
    checked = page.action(action)[0].check(args)
    bus = Bus(fake, interval=0)
    assert await actuator.run(bus, page.key, action, 1, checked, row=row) is None
    assert fake.writes[0] == _status_request(1)
    assert fake.commands() == [bytes(sent).ljust(7, b"\0")]


@pytest.mark.parametrize(
    ("page", "action", "key", "maximum"),
    [
        ("control", "move_to_height", "height", 255),
        ("control", "move_to_slat", "slat", 255),
        ("automatic", "change_height_for_sun", "height", 100),
        ("automatic", "change_slat_for_sun", "slat", 100),
    ],
)
def test_direct_positions_are_raw_and_sun_positions_percent(
    page: str, action: str, key: str, maximum: int
) -> None:
    found = _actuator().page(page).action(action)[0]
    assert found.check({key: maximum}) == {key: maximum}
    with pytest.raises(ValueError):
        found.check({key: maximum + 1})


def _page_of(actuator: BlindActuator, action: str) -> Page:
    for page in actuator.pages():
        if action in {a.key for a in page.actions} or any(
            action in {a.key for a in block.actions}
            for block in page.blocks
            if isinstance(block, Table)
        ):
            return page
    raise AssertionError(action)


async def test_the_last_output_of_an_eightfold_actuator() -> None:
    fake = FakeActuator()
    actuator = _actuator(0xA062)
    bus = Bus(fake, interval=0)
    await actuator.run(bus, "alarms", "activate_safety", 7, {}, row="forced_operation")
    await actuator.run(bus, "positions", "recall_scene", 7, {}, row="1")
    assert fake.commands() == [
        bytes((11, 242, 0, 1, 0, 0, 0)),
        bytes((10, 230, 0, 0, 0, 0, 0)),
    ]
    with pytest.raises(ValueError, match="channel"):
        await actuator.read(bus, "status", 8)


async def test_switching_a_ventilation_flap() -> None:
    fake = FakeActuator()
    fake.status[0][3] = 0x02
    actuator = _actuator()
    bus = Bus(fake, interval=0)
    await actuator.run(bus, "status", "switch_on", 0, {})
    await actuator.run(bus, "status", "switch_off", 0, {})
    assert fake.commands() == [
        bytes((10, 10, 0, 1, 0, 0, 0)),
        bytes((10, 10, 0, 0, 0, 0, 0)),
    ]
    with pytest.raises(IbusError, match="not in blind or roller shutter mode"):
        await actuator.run(bus, "control", "move_up", 0, {})
    fake.status[0][3] = 0x00
    with pytest.raises(IbusError, match="not a ventilation flap"):
        await actuator.run(bus, "status", "switch_on", 0, {})
    assert len(fake.commands()) == 2


@pytest.mark.parametrize(
    ("status", "page", "action", "args", "row", "message"),
    [
        ({3: 0x01}, "control", "move_to_slat", {}, None, "no slats"),
        ({3: 0xED}, "automatic", "change_slat_for_sun", {}, None, "no slats"),
        (
            {9: 0x03},
            "control",
            "activate_limited_travel_range",
            {},
            None,
            "limited travel",
        ),
        (
            {9: 0x21},
            "positions",
            "move_to_position",
            {},
            None,
            "Positions are disabled",
        ),
        ({3: 0xAC}, "positions", "recall_scene", {}, "1", "Scenes are disabled"),
        ({3: 0xE8}, "automatic", "activate_input", {}, "sun", "Automatic control is"),
        (
            {3: 0xE8},
            "automatic",
            "change_height_for_sun",
            {},
            None,
            "Automatic control",
        ),
        ({3: 0xE4}, "automatic", "activate_input", {}, "presence", "Heating/cooling"),
        (
            {3: 0xE4},
            "automatic",
            "simulate_room_temperature",
            {},
            None,
            "Heating/cooling",
        ),
        ({3: 0xFC}, "alarms", "activate_safety", {}, "forced_operation", "not a 1-bit"),
        ({3: 0x6C}, "alarms", "deactivate_safety", {}, "block", "block is disabled"),
    ],
)
async def test_commands_need_what_the_parameters_enable(
    status: dict[int, int],
    page: str,
    action: str,
    args: dict[str, object],
    row: str | None,
    message: str,
) -> None:
    fake = FakeActuator()
    for index, value in status.items():
        fake.status[0][index] = value
    actuator = _actuator()
    checked = actuator.page(page).action(action)[0].check(args)
    with pytest.raises(IbusError, match=message):
        await actuator.run(Bus(fake, interval=0), page, action, 0, checked, row=row)
    assert fake.writes == [_status_request(0)]


async def test_a_scene_must_be_enabled_for_the_output() -> None:
    fake = FakeActuator()
    with pytest.raises(IbusError, match="Scene 2 is not enabled for output 1"):
        await _actuator().run(
            Bus(fake, interval=0), "positions", "store_scene", 0, {}, row="2"
        )
    assert not fake.commands()


async def test_weather_alarms_are_set_for_all_outputs() -> None:
    fake = FakeActuator()
    actuator = _actuator()
    bus = Bus(fake, interval=0)
    await actuator.run(bus, "alarms", "activate_weather", 3, {}, row="wind_alarm_1")
    await actuator.run(bus, "alarms", "deactivate_weather", 0, {}, row="frost_alarm")
    assert fake.writes == [bytes((11, 4, 0, 1, 0, 0, 0)), bytes((11, 8, 0, 0, 0, 0, 0))]


@pytest.mark.parametrize(
    ("page", "action", "row", "message"),
    [
        ("positions", "recall_scene", None, "Unknown scene"),
        ("positions", "recall_scene", "0", "Unknown scene"),
        ("positions", "recall_scene", "65", "Unknown scene"),
        ("positions", "store_scene", "01", "Unknown scene"),
        ("positions", "store_scene", "+1", "Unknown scene"),
        ("automatic", "activate_input", "light", "Unknown input"),
        ("automatic", "deactivate_input", None, "Unknown input"),
        ("alarms", "activate_safety", "wind_alarm_1", "Unknown alarm"),
        ("alarms", "activate_weather", "block", "Unknown weather alarm"),
        ("alarms", "deactivate_weather", None, "Unknown weather alarm"),
    ],
)
async def test_rows_are_checked_before_anything_is_sent(
    page: str, action: str, row: str | None, message: str
) -> None:
    fake = FakeActuator()
    with pytest.raises(ValueError, match=message):
        await _actuator().run(Bus(fake, interval=0), page, action, 0, {}, row=row)
    assert not fake.writes


async def test_a_refused_request_and_a_short_answer_are_errors() -> None:
    fake = FakeActuator()
    fake.refused = {80}
    with pytest.raises(IbusError, match="refused request 80"):
        await _actuator().read(Bus(fake, interval=0), "status", 0)
    fake = FakeActuator()
    fake.short = {82}
    with pytest.raises(IbusError, match="did not answer request 82 for output 2"):
        await _actuator().read(Bus(fake, interval=0), "control", 1)
    fake = FakeActuator()
    fake.refused = {10}
    with pytest.raises(IbusError, match="refused request 10"):
        await _actuator().run(Bus(fake, interval=0), "control", "move_up", 0, {})


@pytest.mark.parametrize(
    ("header", "message"),
    [
        ((1, 1), "is busy and did not answer request 80 for output 2"),
        ((5, 1), "refused request 80 for output 2 with code 5"),
        ((3, 1), "with code 3"),
        ((2, 0), "answered request 80 for output 2 with the data of output 1"),
    ],
)
async def test_no_command_follows_a_busy_failed_or_foreign_answer(
    header: tuple[int, int], message: str
) -> None:
    fake = FakeActuator()
    fake.status[1][:2] = bytes(header)
    actuator = _actuator()
    bus = Bus(fake, interval=0)
    with pytest.raises(IbusError, match=message):
        await actuator.run(bus, "control", "move_up", 1, {})
    assert fake.writes == [_status_request(1)]
    with pytest.raises(IbusError, match=message):
        await actuator.read(bus, "status", 1)


async def test_the_answers_of_times_and_automatic_are_checked() -> None:
    fake = FakeActuator()
    fake.times[0] = bytes((1,)) + fake.times[0][1:]
    with pytest.raises(
        IbusError, match="busy and did not answer request 82 for output 1"
    ):
        await _actuator().read(Bus(fake, interval=0), "all", 0)
    fake = FakeActuator()
    fake.automatic[0][0] = 5
    with pytest.raises(IbusError, match="refused request 81 for output 1 with code 5"):
        await _actuator().read(Bus(fake, interval=0), "automatic", 0)


async def test_no_scene_command_follows_a_busy_scene_answer() -> None:
    fake = FakeActuator()
    fake.scene_code = 1
    with pytest.raises(IbusError, match="busy and did not answer request 83"):
        await _actuator().run(
            Bus(fake, interval=0), "positions", "recall_scene", 0, {}, row="1"
        )
    assert not fake.commands()


async def test_scenes_of_version_1_1_are_unknown_actions() -> None:
    fake = FakeActuator()
    with pytest.raises(ValueError, match="Unknown action"):
        await _actuator(version=0x11).run(
            Bus(fake, interval=0), "positions", "recall_scene", 0, {}, row="1"
        )


@pytest.mark.parametrize(
    ("value", "word"),
    [(0.0, 0x0000), (20.0, 0x07D0), (21.0, 0x0C1A), (40.0, 0x0FD0), (-1.0, 0x879C)],
)
def test_two_byte_floats(value: float, word: int) -> None:
    assert dpt9_word(value) == word
    assert dpt9_value(word) == pytest.approx(value)


def test_two_byte_float_range() -> None:
    assert dpt9_value(dpt9_word(670760.96)) == pytest.approx(670760.96)
    with pytest.raises(ValueError):
        dpt9_word(1e9)


@pytest.mark.parametrize(
    "example", examples(), ids=lambda d: f"{d.product.name} {d.version:x}"
)
async def test_examples_read_every_page_and_run_every_action(example: Device) -> None:
    for page in example.pages():
        fake = FakeActuator()
        bus = Bus(fake, interval=0)
        state = await example.read(bus, page.key, len(example.channels) - 1)
        for block in page.blocks:
            assert block.key in (
                state.rows if isinstance(block, Table) else state.values
            )
            if isinstance(block, Values):
                assert set(state.values[block.key]) <= {f.key for f in block.fields}
            else:
                assert block.apply is None
                for row in state.rows[block.key]:
                    assert set(row.cells) <= {c.key for c in block.columns}
                for action in block.actions:
                    assert page.action(action.key) == (action, block)
                    for row in state.rows[block.key]:
                        await example.run(
                            bus, page.key, action.key, 0, action.check({}), row=row.key
                        )
        for action in page.actions:
            assert page.action(action.key) == (action, None)
            if action.key in ("switch_on", "switch_off"):
                continue
            await example.run(bus, page.key, action.key, 0, action.check({}))
