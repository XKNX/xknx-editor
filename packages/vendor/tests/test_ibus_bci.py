"""The requests of the ABB BCI/S1.1.1 against a device that answers them."""

from __future__ import annotations

import struct

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bci import (
    ALARM,
    BINARY_INPUT,
    CLOSED,
    DISABLED,
    EXTERNAL_TEMPERATURE,
    GENERATOR_TYPES,
    INPUT_TYPES,
    NO_ALARM,
    NOT_AVAILABLE,
    OFF,
    ON,
    OPENED,
    REACTIONS,
    RUNNING,
    SENSOR_ERROR,
    SENSOR_TYPES,
    SWITCH_SENSOR,
    TEMPERATURE,
    WINDOW_CONTACT,
    BoilerChillerInterface,
    InputConfiguration,
    device,
    examples,
    parse_configuration,
    read_configuration,
)
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import IbusError, Table

# The parameters of the device the i-bus Tool simulates: inputs c to g are switch sensors reacting with
# off to a 0 and with on to a 1, the generator sets an absolute temperature.
SIMULATED = bytes.fromhex(
    "00020001140214000014320f320f00320f00010001002c01320f01002c012c012c012c0101010500"
    "3c0005fc80011e0000000000010500000000f0410000000000000000000000000000000000000000"
    "00000000000000000000000000000000010500000000f04100000000000000000000000000000000"
    "0000000000000000000000000000000006000000a00a00000000f041000000000000000000000000"
    "000000000000000000000000000000000000000006000000a00a00000000f0410000000000000000"
    "00000000000000000000000000000000000000000000000006000000a00a00000000000000000000"
    "0000000000000000000000000000000000000000000000000000000006000000a00a00000000f041"
    "000000000000000000000000000000000000000000000000000000000000000006000000a00a0000"
    "0000f041000000000000000000000000000000000000000000000000000000000000000001010000"
    "00052c01000040052c012c0100000000000000400000a040000020410000c8410000"
)


def configuration(
    inputs: dict[int, tuple[int, int, int]] | None = None,
    *,
    generator: int = 0,
    routing: int = 0,
    cyclical: bool = False,
) -> bytes:
    """Parameters with input ``index`` of ``(type, property 0, property 1)``."""
    data = bytearray(396)
    data[5] = 2
    data[26] = 2 if cyclical else 0
    for index, (kind, first, second) in (inputs or {}).items():
        data[48 + 44 * index : 48 + 44 * index + 6] = bytes(
            (kind, 0, 0, 0, first, second)
        )
    data[364] = generator
    data[366] = routing
    return bytes(data)


def _req(access: int, function: int, instance: int, task: int = 0) -> bytes:
    return bytes((0, access << 4 | function, instance, 0, task))


class FakeBci:
    """Answers function property commands as the BCI/S does: object 7, property 204 a part
    of the parameters, property 201 states and commands."""

    def __init__(self, parameters: bytes = SIMULATED) -> None:
        self.parameters = parameters
        self.states: dict[bytes, bytes] = {}
        self.requests: list[bytes] = []
        self.parts: list[int] = []
        self.short_part: int | None = None
        self.refused: set[bytes] = set()

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        assert object_index == 7
        if property_id == 204:
            assert len(data) == 1
            self.parts.append(data[0])
            part = self.parameters[9 * data[0] : 9 * data[0] + 9]
            return part[:5] if data[0] == self.short_part else part
        assert property_id == 201
        self.requests.append(data)
        if data in self.refused:
            raise RuntimeError("function property 201 returned error code 0x01")
        return self.states.get(data, b"\x00")

    async def read_property(self, *args: object, **kwargs: object) -> bytes:
        raise AssertionError("no property read")

    async def write_property(self, *args: object, **kwargs: object) -> bytes:
        raise AssertionError("no property write")


class PacedBus(Bus):
    """Records the pauses instead of waiting."""

    def __init__(self, fake: FakeBci) -> None:
        super().__init__(fake, interval=0)
        self.pauses: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)


def _bus(fake: FakeBci) -> PacedBus:
    return PacedBus(fake)


def _device() -> BoilerChillerInterface:
    found = device(ABB, 0xA0BD, 0x10)
    assert isinstance(found, BoilerChillerInterface)
    return found


def _channel_states(fake: FakeBci) -> None:
    fake.states |= {
        _req(4, 14, 0, 0): b"\x00" + struct.pack("<ii", 2150, 512345),
        _req(4, 14, 0, 1): bytes((0, 0b101)),
        _req(4, 12, 0): bytes((0, 1, 0)),
        _req(4, 11, 0): bytes((0, 1, 1)),
    }


@pytest.mark.parametrize("manufacturer", [ABB, BUSCH_JAEGER])
@pytest.mark.parametrize("version", [0x01, 0x10, 0x23])
def test_device_matches_the_bci(manufacturer: int, version: int) -> None:
    found = device(manufacturer, 0xA0BD, version)
    assert isinstance(found, BoilerChillerInterface)
    assert found.product.name == "BCI/S1.1.1" and found.channels == ()
    assert found.version == version


@pytest.mark.parametrize(
    ("manufacturer", "number"),
    [(VIMAR, 0xA0BD), (0x0048, 0xA0BD), (ABB, 0xA0BC), (ABB, 0x0019)],
)
def test_device_refuses_other_applications(manufacturer: int, number: int) -> None:
    assert device(manufacturer, number, 0x10) is None


def test_the_simulated_parameters() -> None:
    assert len(SIMULATED) == 394
    parsed = parse_configuration(SIMULATED)
    assert not parsed.cyclical_monitoring
    assert [i.kind for i in parsed.inputs] == [0, 0, 6, 6, 6, 6, 6]
    sensor = parsed.inputs[2]
    assert (sensor.reaction_0, sensor.reaction_1) == (2, 1)
    assert sensor.on_value() == 1 and sensor.off_value() == 0
    assert parsed.generator_type == 0
    assert not parsed.status_input and not parsed.failure_input


def test_parameters_of_inputs_and_generator() -> None:
    parsed = parse_configuration(
        configuration(
            {0: (TEMPERATURE, 8, 0), 3: (SWITCH_SENSOR, 0, 0x0B)},
            generator=2,
            routing=6,
            cyclical=True,
        )
    )
    assert parsed.cyclical_monitoring
    assert parsed.inputs[0].sensor == 1
    assert (parsed.inputs[3].reaction_0, parsed.inputs[3].reaction_1) == (3, 1)
    assert parsed.generator_type == 2
    assert parsed.status_input and parsed.failure_input
    with pytest.raises(IbusError, match="371 bytes"):
        parse_configuration(bytes(371))


@pytest.mark.parametrize(
    ("reactions", "on", "off", "known"),
    [
        ((1, 2), 0, 1, True),
        ((2, 1), 1, 0, True),
        ((1, 1), 0, 0, True),
        ((3, 2), 1, 1, False),
        ((1, 3), 0, 0, False),
        ((0, 0), 1, 0, False),
    ],
)
def test_switch_sensor_values(
    reactions: tuple[int, int], on: int, off: int, known: bool
) -> None:
    sensor = InputConfiguration(
        SWITCH_SENSOR, reaction_0=reactions[0], reaction_1=reactions[1]
    )
    assert (sensor.on_value(), sensor.off_value(), sensor.state_known) == (
        on,
        off,
        known,
    )
    assert sensor.can_switch(True) is (1 in reactions)
    assert sensor.can_switch(False) is (2 in reactions)
    binary = InputConfiguration(BINARY_INPUT)
    assert (binary.on_value(), binary.off_value(), binary.state_known) == (1, 0, True)
    assert binary.can_switch(True) and binary.can_switch(False)


async def test_the_parameters_are_read_in_44_parts() -> None:
    fake = FakeBci()
    bus = _bus(fake)
    parsed = await read_configuration(bus)
    assert fake.parts == list(range(44))
    # A pause of 100 ms after each command.
    assert bus.pauses == [0.1] * 44
    assert parsed == parse_configuration(SIMULATED)


async def test_a_short_part_of_the_parameters_is_an_error() -> None:
    fake = FakeBci()
    fake.short_part = 7
    with pytest.raises(IbusError, match="part 8 of its parameters with 5 bytes"):
        await read_configuration(_bus(fake))


async def test_channel_page_of_the_simulated_device() -> None:
    fake = FakeBci()
    _channel_states(fake)
    bus = _bus(fake)
    state = await _device().read(bus, "channel", 0)
    assert bus.pauses == [0.1] * (44 + 4)
    assert state.values["status"] == {
        "cyclical_monitoring": False,
        "generator_failure": True,
        "forced_operation": True,
    }
    assert state.values["generator"] == {
        "type": GENERATOR_TYPES[0],
        "control_value": 5123,
        "overwritten": False,
        "setpoint_temperature": 21.5,
    }
    # No input of the boiler or the pump is a binary input or a temperature.
    assert state.values["boiler"] == {"switch": ON, "overwritten": True}
    assert state.values["pump"] == {"state": ON, "overwritten": False}
    assert fake.requests == [
        bytes.fromhex("004e000000"),
        bytes.fromhex("004e000001"),
        bytes.fromhex("004c000000"),
        bytes.fromhex("004b000000"),
    ]


async def test_channel_page_with_every_input() -> None:
    fake = FakeBci(
        configuration(
            {
                0: (TEMPERATURE, 0, 0),
                1: (EXTERNAL_TEMPERATURE, 0, 0),
                2: (BINARY_INPUT, 0, 0),
                3: (BINARY_INPUT, 0, 0),
                4: (BINARY_INPUT, 0, 0),
                5: (BINARY_INPUT, 0, 0),
                6: (BINARY_INPUT, 0, 0),
            },
            generator=1,
            routing=6,
            cyclical=True,
        )
    )
    _channel_states(fake)
    fake.states |= {
        _req(4, 14, 0, 0): b"\x00" + struct.pack("<ii", 0x7FFFFFFF, -250),
        _req(4, 14, 0, 1): bytes((0, 2)),
        _req(4, 12, 0): bytes((0, 0, 1)),
        _req(4, 11, 0): bytes((0, 2, 0)),
        _req(4, 6, 0): b"\x00" + struct.pack("<h", 6525) + b"\x00",
        _req(4, 8, 1, 8): b"\x00" + struct.pack("<hh", -125, 2100) + bytes((1, 1)),
        _req(4, 6, 2): bytes((0, 1, 0)),
        _req(4, 6, 3): bytes((0, 0, 0)),
        _req(4, 6, 4): bytes((0, 5, 1)),
        _req(4, 6, 5): bytes((0, 2, 0)),
        _req(4, 6, 6): bytes((0, 1, 0)),
    }
    state = await _device().read(_bus(fake), "channel", 0)
    assert state.values["status"]["cyclical_monitoring"] is True
    generator = state.values["generator"]
    assert generator["type"] == GENERATOR_TYPES[1]
    assert generator["setpoint_offset"] == NOT_AVAILABLE
    assert generator["control_value"] == -2 and generator["overwritten"] is True
    assert state.values["boiler"] == {
        "input_a": 65.25,
        "input_b": -1.25,
        # Running only for a 1.
        "input_f": OFF,
        "input_g": ALARM,
        "switch": OFF,
        "overwritten": False,
    }
    assert state.values["pump"] == {
        "state": OFF,
        "overwritten": True,
        "input_c": RUNNING,
        "input_d": NO_ALARM,
        "input_e": ON,
    }
    assert bytes.fromhex("0048010008") in fake.requests


@pytest.mark.parametrize(
    ("answer", "shown"),
    [(b"\x00\x00\x00\x00", SENSOR_ERROR), (b"\x00\xff\xff\x00", SENSOR_ERROR)],
)
async def test_a_temperature_sensor_error(answer: bytes, shown: object) -> None:
    fake = FakeBci(configuration({0: (TEMPERATURE, 0, 0)}, generator=2))
    _channel_states(fake)
    fake.states[_req(4, 6, 0)] = answer
    state = await _device().read(_bus(fake), "channel", 0)
    assert state.values["boiler"]["input_a"] == shown
    assert state.values["generator"]["setpoint_power"] == 21.5


async def test_an_external_temperature_not_received() -> None:
    fake = FakeBci(configuration({1: (EXTERNAL_TEMPERATURE, 0, 0)}))
    _channel_states(fake)
    fake.states[_req(4, 8, 1, 8)] = b"\x00\xff\x7f\x00\x00\x00\x00"
    state = await _device().read(_bus(fake), "channel", 0)
    assert state.values["boiler"]["input_b"] == NOT_AVAILABLE


async def test_an_unknown_generator_type_shows_no_setpoint() -> None:
    fake = FakeBci(configuration(generator=7))
    _channel_states(fake)
    generator = (await _device().read(_bus(fake), "channel", 0)).values["generator"]
    assert generator["type"] is None
    assert not {"setpoint_temperature", "setpoint_offset", "setpoint_power"} & set(
        generator
    )


@pytest.mark.parametrize(
    ("request_", "answer", "match"),
    [
        (_req(4, 14, 0, 0), bytes(8), "4e 00 00 00 with 8 bytes"),
        (_req(4, 14, 0, 1), bytes(1), "with 1 bytes"),
        (_req(4, 11, 0), bytes(4), "4b 00 00 00 with 4 bytes"),
        (_req(4, 12, 0), bytes(2), "4c 00 00 00 with 2 bytes"),
    ],
)
async def test_answers_of_another_length_are_errors(
    request_: bytes, answer: bytes, match: str
) -> None:
    fake = FakeBci()
    _channel_states(fake)
    fake.states[request_] = answer
    with pytest.raises(IbusError, match=match):
        await _device().read(_bus(fake), "channel", 0)


@pytest.mark.parametrize("answer", [bytes((0, 1)), bytes((0, 1, 0, 0))])
async def test_pump_inputs_need_two_bytes(answer: bytes) -> None:
    fake = FakeBci(configuration({3: (BINARY_INPUT, 0, 0)}))
    _channel_states(fake)
    fake.states[_req(4, 6, 3)] = answer
    with pytest.raises(IbusError, match=f"46 03 00 00 with {len(answer)} bytes"):
        await _device().read(_bus(fake), "channel", 0)


async def test_generator_inputs_take_two_bytes_or_more() -> None:
    fake = FakeBci(configuration(routing=6))
    _channel_states(fake)
    fake.states[_req(4, 6, 5)] = bytes((0, 1, 0, 0))
    fake.states[_req(4, 6, 6)] = bytes((0, 1))
    with pytest.raises(IbusError, match="46 06 00 00 with 2 bytes"):
        await _device().read(_bus(fake), "channel", 0)
    fake.states[_req(4, 6, 6)] = bytes((0, 0, 1, 1))
    boiler = (await _device().read(_bus(fake), "channel", 0)).values["boiler"]
    assert (boiler["input_f"], boiler["input_g"]) == (RUNNING, NO_ALARM)


async def test_a_binary_input_state_of_one_byte_is_not_overwritten() -> None:
    fake = FakeBci(configuration({3: (BINARY_INPUT, 0, 0), 4: (TEMPERATURE, 0, 0)}))
    fake.states[_req(4, 6, 3)] = bytes((0, 1))
    fake.states[_req(4, 6, 4)] = bytes((0, 1))
    with pytest.raises(IbusError, match="46 04 00 00 with 2 bytes"):
        await _device().read(_bus(fake), "inputs", 0)
    fake.states[_req(4, 6, 4)] = bytes((0, 1, 1))
    rows = (await _device().read(_bus(fake), "inputs", 0)).rows["inputs"]
    assert rows[3].cells["state"] == OPENED and rows[3].cells["overwritten"] is False


async def test_inputs_page() -> None:
    fake = FakeBci(
        configuration(
            {
                0: (TEMPERATURE, 4, 0),
                1: (EXTERNAL_TEMPERATURE, 0, 0),
                2: (WINDOW_CONTACT, 1, 0),
                3: (BINARY_INPUT, 0, 0),
                4: (SWITCH_SENSOR, 0, 0x0A),
                5: (SWITCH_SENSOR, 0, 0x1B),
            }
        )
    )
    fake.states |= {
        _req(4, 6, 0): b"\x00" + struct.pack("<h", 2150) + b"\x00",
        _req(4, 8, 1, 8): b"\x00" + struct.pack("<hh", 1999, 0) + bytes(2),
        _req(4, 6, 3): bytes((0, 1, 1)),
        _req(4, 6, 4): bytes((0, 1, 0)),
        _req(4, 6, 5): bytes((0, 0, 0)),
    }
    state = await _device().read(_bus(fake), "inputs", 0)
    rows = state.rows["inputs"]
    assert [(r.key, r.label) for r in rows] == [
        (str(i), letter) for i, letter in enumerate("abcdefg")
    ]
    cells = [dict(r.cells) for r in rows]
    assert cells[0] == {
        "type": INPUT_TYPES[TEMPERATURE],
        "sensor": SENSOR_TYPES[4],
        "temperature": 21.5,
    }
    assert cells[1] == {"type": INPUT_TYPES[EXTERNAL_TEMPERATURE], "temperature": 19.99}
    # Window contacts, dew point and level sensors only show their type, as disabled inputs.
    assert cells[2] == {"type": INPUT_TYPES[WINDOW_CONTACT]}
    assert cells[3] == {
        "type": INPUT_TYPES[BINARY_INPUT],
        "state": OPENED,
        "overwritten": True,
    }
    assert cells[4] == {
        "type": INPUT_TYPES[SWITCH_SENSOR],
        "reaction_0": REACTIONS[2],
        "reaction_1": REACTIONS[1],
        "state": CLOSED,
        "overwritten": False,
    }
    # Toggle on a 1: the tool cannot tell what the state means.
    assert cells[5] == {
        "type": INPUT_TYPES[SWITCH_SENSOR],
        "reaction_0": REACTIONS[3],
        "reaction_1": REACTIONS[3],
        "overwritten": False,
    }
    assert cells[6] == {"type": INPUT_TYPES[DISABLED]}
    assert fake.requests == [
        bytes.fromhex("0046000000"),
        bytes.fromhex("0048010008"),
        bytes.fromhex("0046030000"),
        bytes.fromhex("0046040000"),
        bytes.fromhex("0046050000"),
    ]


async def test_inputs_page_of_the_simulated_device() -> None:
    fake = FakeBci()
    for index in range(2, 7):
        fake.states[_req(4, 6, index)] = bytes((0, 0, 0))
    rows = (await _device().read(_bus(fake), "inputs", 0)).rows["inputs"]
    assert [r.cells.get("state") for r in rows] == [None, None] + [OPENED] * 5


async def _run(
    fake: FakeBci,
    action: str,
    args: dict[str, object] | None = None,
    row: str | None = None,
) -> object:
    bci = _device()
    page = "inputs" if action.startswith("input_") else "channel"
    target, _ = bci.page(page).action(action)
    return await bci.run(_bus(fake), page, action, 0, target.check(args or {}), row=row)


@pytest.mark.parametrize(
    ("action", "args", "sent"),
    [
        ("set_setpoint", {"value": 21.5}, "000e000002" + "66080000"),
        # Cut toward zero.
        ("set_setpoint", {"value": 21.499}, "000e000002" + "65080000"),
        ("set_setpoint", {"value": -21.499}, "000e000002" + "9bf7ffff"),
        ("set_setpoint", {"value": -0.29}, "000e000002" + "e3ffffff"),
        ("set_setpoint", {"value": 300}, "000e000002" + "30750000"),
        ("reset_setpoint", {}, "001e000002"),
        ("boiler_on", {}, "000b00000001"),
        ("boiler_off", {}, "000b00000000"),
        ("boiler_reset", {}, "001b000000"),
        ("pump_on", {}, "000c00000001"),
        ("pump_off", {}, "000c00000000"),
        ("pump_reset", {}, "001c000000"),
    ],
)
async def test_channel_actions(action: str, args: dict[str, object], sent: str) -> None:
    fake = FakeBci()
    assert await _run(fake, action, args) is None
    assert fake.requests == [bytes.fromhex(sent)]
    assert not fake.parts


@pytest.mark.parametrize("value", [300.01, -301, float("nan")])
async def test_the_setpoint_is_checked_before_sending(value: float) -> None:
    fake = FakeBci()
    with pytest.raises(ValueError, match="value"):
        await _device().run(_bus(fake), "channel", "set_setpoint", 0, {"value": value})
    assert not fake.requests


@pytest.mark.parametrize(
    ("row", "action", "sent"),
    [
        ("3", "input_on", "000603000000000001"),
        ("3", "input_off", "000603000000000000"),
        ("3", "input_reset", "0016030000"),
        # Off on a 0 and on on a 1.
        ("4", "input_on", "000604000000000001"),
        ("4", "input_off", "000604000000000000"),
        # On on a 0 and off on a 1.
        ("5", "input_on", "000605000000000000"),
        ("5", "input_off", "000605000000000001"),
        ("5", "input_reset", "0016050000"),
    ],
)
async def test_input_actions(row: str, action: str, sent: str) -> None:
    fake = FakeBci(
        configuration(
            {
                3: (BINARY_INPUT, 0, 0),
                4: (SWITCH_SENSOR, 0, 0x0A),
                5: (SWITCH_SENSOR, 0, 0x11),
            }
        )
    )
    bus = _bus(fake)
    bci = _device()
    assert await bci.run(bus, "inputs", action, 0, {}, row=row) is None
    assert fake.parts == list(range(44))
    assert fake.requests == [bytes.fromhex(sent)]
    assert bus.pauses == [0.1] * 45


@pytest.mark.parametrize(
    ("row", "action", "sent"),
    [
        # Toggle on a 0, off on a 1.
        ("6", "input_on", None),
        ("6", "input_off", "000606000000000001"),
        ("6", "input_reset", "0016060000"),
        # On on a 0, toggle on a 1.
        ("2", "input_on", "000602000000000000"),
        ("2", "input_off", None),
        ("2", "input_reset", "0016020000"),
    ],
)
async def test_a_switch_sensor_switches_only_as_its_edges_react(
    row: str, action: str, sent: str | None
) -> None:
    fake = FakeBci(
        configuration({2: (SWITCH_SENSOR, 0, 0x19), 6: (SWITCH_SENSOR, 0, 0x13)})
    )
    if sent is None:
        with pytest.raises(ValueError, match=r"No edge of input [cg] switches o"):
            await _run(fake, action, row=row)
        assert fake.parts == list(range(44)) and not fake.requests
    else:
        await _run(fake, action, row=row)
        assert fake.requests == [bytes.fromhex(sent)]


@pytest.mark.parametrize("row", ["0", "2", "6"])
async def test_only_binary_inputs_and_switch_sensors_are_switched(row: str) -> None:
    fake = FakeBci(configuration({0: (TEMPERATURE, 0, 0), 2: (WINDOW_CONTACT, 0, 0)}))
    with pytest.raises(ValueError, match="not a binary input"):
        await _run(fake, "input_on", row=row)
    assert not fake.requests


@pytest.mark.parametrize("row", [None, "7", "-1", "a", "", "03", " 3", "³"])
async def test_an_unknown_input_is_refused_before_sending(row: str | None) -> None:
    fake = FakeBci()
    with pytest.raises(ValueError, match="Unknown input"):
        await _run(fake, "input_reset", row=row)
    assert not fake.parts and not fake.requests


async def test_a_refused_command_is_reported() -> None:
    fake = FakeBci()
    fake.refused = {bytes.fromhex("001b000000")}
    with pytest.raises(IbusError, match="error code") as raised:
        await _run(fake, "boiler_reset")
    assert isinstance(raised.value.__cause__, RuntimeError)


async def test_pages_actions_and_channels_are_checked() -> None:
    bci = _device()
    bus = _bus(FakeBci())
    with pytest.raises(ValueError, match="Unknown page"):
        await bci.read(bus, "nothing", 0)
    with pytest.raises(ValueError, match="channel"):
        await bci.read(bus, "channel", 1)
    with pytest.raises(ValueError, match="Unknown action"):
        await bci.run(bus, "inputs", "pump_on", 0, {})
    with pytest.raises(ValueError, match="channel"):
        await bci.run(bus, "channel", "pump_on", 1, {})


async def test_examples_read_and_run_every_action() -> None:
    (example,) = examples()
    assert isinstance(example, BoilerChillerInterface)
    for page in example.pages():
        fake = FakeBci()
        _channel_states(fake)
        for index in range(7):
            fake.states[_req(4, 6, index)] = bytes((0, 0, 0))
        await example.read(_bus(fake), page.key, 0)
        actions = [(a, None) for a in page.actions] + [
            (a, "4")
            for block in page.blocks
            if isinstance(block, Table)
            for a in block.actions
        ]
        for action, row in actions:
            assert page.action(action.key)[0] is action
            assert action.changes and not action.confirm
            await example.run(
                _bus(fake), page.key, action.key, 0, action.check({}), row=row
            )
    assert {block.key for block in example.page("channel").blocks} == {
        "status",
        "generator",
        "boiler",
        "pump",
    }
