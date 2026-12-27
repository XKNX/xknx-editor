"""The ABB fan coil actuators FCA/S against a device that answers their requests."""

from __future__ import annotations

import struct

import pytest

from packages.vendor.tests.ibus_analog_support import (
    MALFORMED,
    FakeDevice,
    add_input,
    check_examples,
    check_malformed_edits,
)
from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.analog import DPT9, encode
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.fca import (
    FanCoilActuator,
    binary_value,
    binary_weekday,
    device,
    examples,
    from_percent,
    to_percent,
)
from xknxeditor.vendor.ibus.model import IbusError, Label, PageState

FAN_CONFIG = bytes.fromhex(
    "00 02 00 08 00 08 0a 00 01 00 00 00 00 01 00 45 00 00 0a 00 01 00 00 0a 64 64 05 10"
)
SWITCH_CONFIG = bytes((3, 1, 49, 64, 1, 5, 30, 0, 1, 0))


def fca(number: int = 0xA09F, version: int = 0x11) -> FanCoilActuator:
    found = device(ABB, number, version)
    assert isinstance(found, FanCoilActuator)
    return found


def bus(fake: FakeDevice) -> Bus:
    return Bus(fake, interval=0)


def valve(
    fake: FakeDevice,
    index: int,
    kind: int,
    *,
    raw: int = 128,
    flags: int = 1,
    active: int = 0b101,
    security: bool = True,
    usage: int = 0x41,
    partner: int = 0,
) -> None:
    config = bytearray(53)
    config[0:2] = bytes((index, kind))
    config[8] = 2 * security
    config[9], config[13], config[17] = 1 | 4, 0, 2
    config[23] = 2
    config[24:26] = struct.pack("<H", 40)
    config[28:30] = struct.pack("<H", 150)
    config[31], config[40], config[47], config[48] = 1, 0, usage, 2
    config[49] = partner
    fake.configs[10, 205, index] = bytes(config)
    fake.answers[10, bytes((15, index))] = bytes((0x8F, index, flags, raw))
    fake.answers[10, bytes((16, index))] = bytes((0x90, index, active))


def test_device_matches_the_applications_of_abb_and_busch_jaeger() -> None:
    names = {
        0xA09F: "FCA/S1.1.1.2",
        0xA0A0: "FCA/S1.1.2.2",
        0xA0A1: "FCA/S1.2.1.2",
        0xA0A2: "FCA/S1.2.2.2",
    }
    for number, name in names.items():
        for manufacturer in (ABB, BUSCH_JAEGER):
            found = device(manufacturer, number, 0x12)
            assert isinstance(found, FanCoilActuator)
            assert found.product.name == name
            assert found.zero_ten == (number >= 0xA0A1)
        assert device(VIMAR, number, 0x10) is None
    assert device(ABB, 0xA0A3, 0x10) is None
    assert [c.label for c in fca(0xA0A2).valve_item.choices] == ["Valve A", "Valve C"]
    assert len(fca(0xA0A0).valve_item.choices) == 4
    assert len(examples()) == 8


def test_percent_conversion() -> None:
    assert [from_percent(p) for p in (0, 1, 50, 99, 100)] == [0, 2, 127, 252, 255]
    assert [to_percent(v) for v in (0, 1, 128, 254, 255)] == [0, 1, 51, 99, 100]


def test_binary_values_in_their_value_type() -> None:
    assert binary_value(b"\xff\x00\x00\x00", 4) == 255
    assert binary_value(b"\xff\x00\x00\x00", 7) == -1
    assert binary_value(b"\xfe\xff\x00\x00", 10) == -2
    assert binary_value(b"\xfe\xff\x00\x00", 11) == 65534
    # Both float types are 32-bit floats, low byte first.
    assert binary_value(struct.pack("<f", 21.5), 12) == 21.5
    single = struct.pack("<f", 0.1)
    assert binary_value(single, 13) == struct.unpack("<f", single)[0]
    time = bytes((0xE0 | 13, 5, 9, 0))
    assert binary_value(time, 14) == "13:05:09"
    assert binary_weekday(time, 14) == Label("Sunday")
    assert binary_weekday(bytes((13, 5, 9, 0)), 14) is None
    assert binary_weekday(time, 12) is None
    assert binary_value(struct.pack("<i", -7), 15) == -7
    assert binary_value(struct.pack("<I", 70000), 16) == 70000
    # A type without a meaning shows its bytes.
    assert binary_value(bytes((1, 0xAB, 0, 0x10)), 99) == "0x01,0xAB,0x00,0x10"
    assert binary_value(bytes(4), 0) == "0x00,0x00,0x00,0x00"


async def test_thermoelectric_valve_page() -> None:
    fake = FakeDevice()
    valve(fake, 1, 3)
    state = await fca().read(bus(fake), "valves", 0, item=1)
    assert state.values["valve"] == {
        "type": Label("Thermoelectric (PWM)"),
        "control_value": 51,
        "overwritten": True,
        "heating_cooling": Label("Cooling valve"),
        "monitoring": True,
        "purge": False,
        "curve": True,
        "security": True,
        "control_type": Label("Open/close"),
        "used_as": Label("Byte"),
    }
    rows = state.rows["priorities"]
    assert [(row.key, row.label, dict(row.cells)) for row in rows] == [
        ("1", 1, {"type": Label("Locked"), "object_value": True, "active": True}),
        (
            "3",
            3,
            {"type": Label("Forced value"), "object_value": False, "active": True},
        ),
    ]
    assert fake.writes[:3] == [
        (10, 204, b"\x01"),
        (10, 201, b"\x0f\x01"),
        (10, 201, b"\x10\x01"),
    ]


async def test_valve_page_by_valve_type_and_version() -> None:
    fake = FakeDevice()
    valve(fake, 0, 7, security=False)
    valve(fake, 1, 15)
    valve(fake, 2, 0)
    valve(fake, 3, 3)
    old = fca(version=0x10)
    state = await old.read(bus(fake), "valves", 0, item=0)
    assert state.values["valve"]["type"] == Label("Motor-driven (3-point)")
    assert state.values["valve"]["calibration"] is True
    assert state.values["valve"]["switch_on_time"] == 40
    assert state.values["valve"]["reversing_delay"] == 1000
    assert "overwritten" not in state.values["valve"]
    assert "control_type" not in state.values["valve"]
    assert state.rows["priorities"] == []
    paired = await old.read(bus(fake), "valves", 0, item=1)
    assert paired.notes == [
        Label("The channel drives the 3-point valve of the previous channel")
    ]
    unused = await old.read(bus(fake), "valves", 0, item=2)
    assert unused.notes == [Label("The valve is not used")]
    analog = await fca(0xA0A1).read(bus(fake), "valves", 0, item=2)
    assert analog.notes
    valve(fake, 2, 19)
    analog = await fca(0xA0A1).read(bus(fake), "valves", 0, item=2)
    assert analog.values["valve"]["type"] == Label("Analog (0-10 V)")
    assert "used_as" not in analog.values["valve"]
    # A PWM channel of a 0-10 V actuator drives an analog valve.
    valve(fake, 2, 3)
    analog = await fca(0xA0A1).read(bus(fake), "valves", 0, item=2)
    assert analog.values["valve"]["type"] == Label("Analog (0-10 V)")
    with pytest.raises(ValueError):
        await fca(0xA0A1).read(bus(fake), "valves", 0, item=1)
    valve(fake, 3, 5)
    unknown = await fca().read(bus(fake), "valves", 0, item=3)
    assert unknown.values["valve"]["type"] == 5
    assert unknown.notes == [Label("The valve type is unknown")]


async def test_valve_override_and_restore() -> None:
    fake = FakeDevice()
    valve(fake, 0, 3)
    valve(fake, 1, 3, usage=0x20)
    valve(fake, 2, 0)
    found = fca()
    after = await found.run(bus(fake), "valves", "override_valve", 0, {"value": 50})
    assert isinstance(after, PageState)
    await found.run(bus(fake), "valves", "restore_valve", 0, {})
    assert fake.values(10) == [b"\x32\x0b\x00\x02\x7f", b"\x32\x0b\x00\x00"]
    # A control value received as a bit takes 0 or 1 only.
    with pytest.raises(ValueError, match="0 or 1"):
        await found.run(bus(fake), "valves", "override_valve", 0, {"value": 2}, item=1)
    await found.run(bus(fake), "valves", "override_valve", 0, {"value": 1}, item=1)
    assert fake.values(10)[-1] == b"\x32\x0b\x01\x02\x02"
    # Unused, unknown and paired valves take nothing.
    valve(fake, 3, 7)
    for item in (2, 3):
        for action in ("override_valve", "restore_valve"):
            with pytest.raises(IbusError, match="cannot be overridden"):
                await found.run(bus(fake), "valves", action, 0, {"value": 1}, item=item)
    valve(fake, 2, 5)
    for action in ("override_valve", "restore_valve"):
        with pytest.raises(IbusError, match="cannot be overridden"):
            await found.run(bus(fake), "valves", action, 0, {"value": 1}, item=2)
    assert len(fake.values(10)) == 3


async def test_valve_answers_for_another_valve_are_errors() -> None:
    found = fca()
    fake = FakeDevice()
    valve(fake, 0, 3)
    fake.configs[10, 205, 0] = bytes((1,)) + fake.configs[10, 205, 0][1:]
    for action in ("override_valve", "restore_valve"):
        with pytest.raises(IbusError, match="another channel or item"):
            await found.run(bus(fake), "valves", action, 0, {"value": 1})
    assert fake.values(10) == []
    for request, answer in (
        (b"\x0f\x00", b"\x8f\x01\x01\x80"),
        (b"\x10\x00", b"\x90\x01\x05"),
    ):
        fake = FakeDevice()
        valve(fake, 0, 3)
        fake.answers[10, request] = answer
        with pytest.raises(IbusError, match="another channel or item"):
            await found.read(bus(fake), "valves", 0, item=0)


def outputs(fake: FakeDevice, *, partner: int = 2) -> None:
    fake.configs[6, 203, 0] = bytes((0, 2)) + bytes(8)
    fake.configs[6, 203, 1] = bytes((1, 0)) + bytes(8)
    fake.configs[6, 203, 2] = bytes((2, 2)) + bytes(8)
    fake.configs[6, 203, 3] = SWITCH_CONFIG
    fake.configs[6, 202, 3] = bytes((3, 0b1001, 0x80))
    fake.configs[7, 203, 0] = FAN_CONFIG
    fake.configs[7, 203, 2] = b"\xff" * 28
    fake.configs[7, 202, 0] = bytes((0, 0b1010_0011, 4, 1, 1, 0b001_000))
    valve(fake, 0, 3, partner=partner)


async def test_switch_output_page() -> None:
    fake = FakeDevice()
    outputs(fake)
    state = await fca().read(bus(fake), "outputs", 0, item=3)
    assert state.values == {
        "output": {
            "contact": Label("Open"),
            "reaction": Label("Normally closed"),
            "overwritten": True,
            "staircase": True,
            "staircase_running": True,
            "time_locked": False,
        }
    }
    assert fake.writes == [(6, 200, b"\x03"), (6, 200, b"\x03")]
    fake.configs[6, 202, 3] = bytes((3, 0, 0))
    state = await fca().read(bus(fake), "outputs", 0, item=3)
    assert state.values["output"]["contact"] == Label("Closed")


async def test_fan_output_page() -> None:
    fake = FakeDevice()
    outputs(fake)
    state = await fca().read(bus(fake), "outputs", 0, item=0)
    assert state.values == {
        "fan": {
            "type": Label("One level"),
            "mode": Label("Changeover"),
            "maximum": 1,
            "direct": False,
            "automatic": True,
            "run_on": False,
            "start_up": False,
            "control_value": "B",
            "speed": 1,
            "required": 1,
            "minimum_limit": 0,
            "maximum_limit": 1,
            "automatic_active": True,
            "forced": True,
            "locked": True,
            "limit_1": False,
            "limit_2": True,
            "limit_3": False,
            "limit_4": False,
        }
    }
    assert (7, 200, b"\x00") in fake.writes
    fake.configs[7, 202, 0] = bytes(6)
    state = await fca().read(bus(fake), "outputs", 0, item=0)
    assert state.values["fan"]["control_value"] == "AC"
    outputs(fake, partner=0)
    fake.configs[7, 202, 0] = bytes(6)
    state = await fca().read(bus(fake), "outputs", 0, item=0)
    assert state.values["fan"]["control_value"] == "A"
    # An output without a fan, and an unused output.
    for item in (1, 2):
        state = await fca().read(bus(fake), "outputs", 0, item=item)
        assert state.notes == [Label("The output is not used")]
    # An output that switches a speed of a fan has a configuration of bytes 255.
    fake.configs[6, 203, 0] = b"\xff" * 10
    state = await fca().read(bus(fake), "outputs", 0, item=0)
    assert state.values["fan"]["type"] == Label("One level")


async def test_output_answers_for_another_output_change_nothing() -> None:
    found = fca()
    wrong = (
        ((6, 203, 3), bytes((2,)) + SWITCH_CONFIG[1:], 3, "set_contact"),
        ((7, 203, 0), bytes((1,)) + FAN_CONFIG[1:], 0, "set_speed"),
        ((6, 202, 3), bytes((2, 0, 0)), 3, None),
        ((7, 202, 0), bytes((1,)) + bytes(5), 0, None),
    )
    for key, data, item, action in wrong:
        fake = FakeDevice()
        outputs(fake)
        fake.configs[key] = data
        with pytest.raises(IbusError, match="another channel or item"):
            await found.read(bus(fake), "outputs", 0, item=item)
        if action is not None:
            with pytest.raises(IbusError, match="another channel or item"):
                await found.run(
                    bus(fake),
                    "outputs",
                    action,
                    0,
                    {"contact": 1, "speed": 1},
                    item=item,
                )
        assert not [data for _, p, data in fake.writes if p == 200 and len(data) > 1]


async def test_output_commands() -> None:
    fake = FakeDevice()
    outputs(fake)
    found = fca()
    after = await found.run(
        bus(fake), "outputs", "set_contact", 0, {"contact": 1}, item=3
    )
    assert isinstance(after, PageState)
    await found.run(bus(fake), "outputs", "release_output", 0, {}, item=3)
    commands = [
        data for o, p, data in fake.writes if (o, p) == (6, 200) and len(data) > 1
    ]
    assert commands == [b"\x03\x02\x01", b"\x03\x01\x01", b"\x03\x02\x00"]
    await found.run(bus(fake), "outputs", "set_speed", 0, {"speed": 1}, item=0)
    await found.run(bus(fake), "outputs", "release_fan", 0, {}, item=0)
    commands = [
        data for o, p, data in fake.writes if (o, p) == (7, 200) and len(data) > 1
    ]
    assert commands == [b"\x00\x02\x01", b"\x00\x01\x01", b"\x00\x02\x00"]
    # A one-level fan runs at speed 0 or 1, a multi-level one up to its speeds.
    with pytest.raises(ValueError, match="between 0 and 1"):
        await found.run(bus(fake), "outputs", "set_speed", 0, {"speed": 2}, item=0)
    fake.configs[7, 203, 0] = FAN_CONFIG[:2] + bytes((1, 3 << 3)) + FAN_CONFIG[4:]
    await found.run(bus(fake), "outputs", "set_speed", 0, {"speed": 3}, item=0)
    with pytest.raises(ValueError, match="between 0 and 3"):
        await found.run(bus(fake), "outputs", "set_speed", 0, {"speed": 4}, item=0)
    with pytest.raises(IbusError, match="not a switch output"):
        await found.run(bus(fake), "outputs", "set_contact", 0, {"contact": 0}, item=0)
    with pytest.raises(IbusError, match="drives no fan"):
        await found.run(bus(fake), "outputs", "set_speed", 0, {"speed": 0}, item=3)
    with pytest.raises(IbusError, match="drives no fan"):
        await found.run(bus(fake), "outputs", "release_fan", 0, {}, item=1)
    commands = [data for o, p, data in fake.writes if p == 200 and len(data) > 1]
    assert len(commands) == 8


def inputs(fake: FakeDevice, a: int = 3, b: int = 9, c: int = 0) -> None:
    fake.fixed[9, 203] = bytes((3, a, b, c))
    switch = bytearray(23)
    switch[8] = 2
    switch[15:18] = bytes((8, 0, 8))
    switch[18:21] = bytes((1, 255, 9))
    fake.configs[9, 205, 0] = bytes(switch)
    fake.answers[9, b"\x0f\x00"] = bytes((0x8F, 0, 1, 0b001))
    forced = bytearray(23)
    forced[0] = 1
    forced[13:15] = bytes((12, 14))
    forced[15:19] = struct.pack("<f", 21.5)
    forced[19:23] = bytes((0x40 | 7, 30, 0, 0))
    fake.configs[9, 205, 1] = bytes(forced)
    fake.answers[9, b"\x0f\x01"] = bytes((0x8F, 1, 0, 0b100))
    analog = bytes((2, 9, DPT9, 9, 1, 1, 10, 5, 0, 0, 0, 1))
    add_input(fake, 2, analog, encode(22.5, DPT9), object_index=8)


async def test_binary_input_pages() -> None:
    fake = FakeDevice()
    inputs(fake)
    found = fca()
    state = await found.read(bus(fake), "inputs", 0, item=0)
    assert state.values == {
        "binary": {
            "function": Label("Switch sensor"),
            "input_overwritten": True,
            "contact": Label("Closed"),
            "cyclic": True,
            "switch_1": True,
            "switch_2": False,
            "switch_3": True,
            "wiring_1": "F",
            "wiring_2": None,
            "wiring_3": 9,
        }
    }
    state = await found.read(bus(fake), "inputs", 0, item=1)
    assert state.values == {
        "binary": {
            "function": Label("Value/forced operation"),
            "input_overwritten": False,
            "value": 0,
            "value_1": 21.5,
            "day_1": None,
            "value_2": "07:30:00",
            "day_2": Label("Tuesday"),
        }
    }
    # Answers for another input.
    fake.answers[9, b"\x0f\x01"] = bytes((0x8F, 0, 0, 0b100))
    with pytest.raises(IbusError, match="another channel or item"):
        await found.read(bus(fake), "inputs", 0, item=1)
    fake.configs[9, 205, 1] = bytes((0,)) + fake.configs[9, 205, 1][1:]
    with pytest.raises(IbusError, match="another channel or item"):
        await found.read(bus(fake), "inputs", 0, item=1)
    inputs(fake, a=5, b=1 | 7 << 1)
    state = await found.read(bus(fake), "inputs", 0, item=0)
    assert state.values == {"binary": {"function": Label("Dim sensor")}}
    state = await found.read(bus(fake), "inputs", 0, item=1)
    assert state.notes == [Label("The input is not used")]
    with pytest.raises(ValueError):
        await found.read(bus(fake), "inputs", 0, item=3)


async def test_analog_input_page() -> None:
    fake = FakeDevice()
    inputs(fake)
    found = fca()
    state = await found.read(bus(fake), "inputs", 0, item=2)
    assert state.values["input"] == {
        "sensor": Label("PT100 2-wire"),
        "temperature": 22.5,
        "input_overwritten": False,
        "object_overwritten": False,
        "out_of_range": False,
    }
    assert len(state.rows["thresholds"]) == 2
    assert (8, 204, b"\x02") in fake.writes
    assert (8, 201, b"\x14\x12") in fake.writes
    fake.configs[8, 205, 2] = bytes((2, 1, 0, 8)) + bytes(8)
    contact = await found.read(bus(fake), "inputs", 0, item=2)
    assert contact.values["input"]["sensor"] == Label("Contact (level detection)")
    assert "thresholds" not in contact.rows
    fake.configs[8, 205, 2] = bytes((2, 0, 5, 0)) + bytes(8)
    unused = await found.read(bus(fake), "inputs", 0, item=2)
    assert unused.notes == [Label("The input is not used")]


async def test_three_wire_sensor_on_input_b_shows_a_resistance() -> None:
    fake = FakeDevice()
    inputs(fake, b=0)
    add_input(
        fake, 1, bytes((1, 1, DPT9, 16)) + bytes(8), encode(110.4, DPT9), object_index=8
    )
    found = fca()
    state = await found.read(bus(fake), "inputs", 0, item=1)
    assert state.values["input"]["sensor"] == Label("PT100 3-wire")
    assert state.values["input"]["resistance"] == 110.4
    assert "temperature" not in state.values["input"]
    assert len(state.rows["thresholds"]) == 2
    # The value ranges stay those of a temperature.
    await found.run(bus(fake), "inputs", "override", 0, {"value": 120.0}, item=1)
    with pytest.raises(ValueError, match="between -50 and 150"):
        await found.run(bus(fake), "inputs", "override", 0, {"value": 151.0}, item=1)
    assert fake.values(8) == [b"\x32\x0b\x01\x02" + struct.pack("<f", 120.0)]


async def test_input_commands() -> None:
    fake = FakeDevice()
    inputs(fake)
    found = fca()
    await found.run(bus(fake), "inputs", "set_input", 0, {"value": 1}, item=0)
    await found.run(bus(fake), "inputs", "restore_input", 0, {}, item=1)
    assert fake.values(9) == [b"\x32\x0a\x00\x02\x01", b"\x32\x0a\x01\x00"]
    after = await found.run(bus(fake), "inputs", "override", 0, {"value": 21.0}, item=2)
    assert isinstance(after, PageState)
    await found.run(bus(fake), "inputs", "restore", 0, {}, item=2)
    # A limit goes as a whole number, halves to even.
    edits = {"1": {"lower": 20.5}}
    await found.run(bus(fake), "inputs", "write_thresholds", 0, {}, edits=edits, item=2)
    assert fake.values(8) == [
        b"\x32\x0b\x02\x02" + struct.pack("<f", 21.0),
        b"\x32\x0b\x02\x00" + bytes(4),
        b"\x32\x14\x02\x01" + encode(20, DPT9),
    ]
    with pytest.raises(ValueError, match="between -50 and 150"):
        await found.run(
            bus(fake),
            "inputs",
            "write_thresholds",
            0,
            {},
            edits={"2": {"upper": 150.6}},
            item=2,
        )
    await check_malformed_edits(found, "inputs", MALFORMED, item=2)
    # A configuration of another input takes nothing.
    analog = fake.configs[8, 205, 2]
    fake.configs[8, 205, 2] = bytes((1,)) + analog[1:]
    with pytest.raises(IbusError, match="another channel or item"):
        await found.run(bus(fake), "inputs", "override", 0, {"value": 1.0}, item=2)
    fake.configs[8, 205, 2] = analog
    with pytest.raises(ValueError, match="between -50 and 150"):
        await found.run(bus(fake), "inputs", "override", 0, {"value": 151.0}, item=2)
    with pytest.raises(IbusError, match="not an analog input"):
        await found.run(bus(fake), "inputs", "override", 0, {"value": 1.0}, item=0)
    with pytest.raises(IbusError, match="takes no binary value"):
        await found.run(bus(fake), "inputs", "set_input", 0, {"value": 1}, item=2)
    fake.configs[8, 205, 2] = bytes((2, 1, 0, 8)) + bytes(8)
    with pytest.raises(IbusError, match="has no thresholds"):
        await found.run(
            bus(fake), "inputs", "write_thresholds", 0, {}, edits=edits, item=2
        )
    with pytest.raises(ValueError, match="between 0 and 1"):
        await found.run(bus(fake), "inputs", "override", 0, {"value": 2.0}, item=2)
    await found.run(bus(fake), "inputs", "override", 0, {"value": 1.0}, item=2)
    fake.configs[8, 205, 2] = bytes((2, 0, 5, 0)) + bytes(8)
    with pytest.raises(IbusError, match="not an analog input"):
        await found.run(bus(fake), "inputs", "restore", 0, {}, item=2)
    inputs(fake, a=5)
    with pytest.raises(IbusError, match="takes no binary value"):
        await found.run(bus(fake), "inputs", "set_input", 0, {"value": 1}, item=0)
    assert len(fake.values(8)) + len(fake.values(9)) == 6


async def test_refusals_and_short_answers_are_errors() -> None:
    fake = FakeDevice()
    outputs(fake)
    fake.refused.add(b"\x03\x02\x00")
    with pytest.raises(IbusError, match="refused"):
        await fca().run(bus(fake), "outputs", "release_output", 0, {}, item=3)
    fake.configs[7, 202, 0] = bytes(5)
    with pytest.raises(IbusError, match="did not answer"):
        await fca().read(bus(fake), "outputs", 0, item=0)


async def test_examples_are_consistent() -> None:
    await check_examples(examples())
