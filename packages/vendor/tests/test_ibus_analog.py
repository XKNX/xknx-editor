"""The ABB analog sensors AE/S 4.1.1.3, WS/S 4.1.1.2 and WZ/S 1.3.1.2 against a device that
answers their requests."""

from __future__ import annotations

import struct

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.analog import (
    DPT9,
    FLOAT32,
    PERCENT,
    S8,
    S16,
    U8,
    U16,
    AnalogInputs,
    WeatherUnit,
    decode,
    device,
    encode,
    examples,
    pack,
)
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Device,
    Edits,
    IbusError,
    Label,
    PageState,
    Table,
)


class FakeDevice:
    """Answers as the analog devices do: a request written into property 201 decides what
    reading 201 returns next, an index written into 204 (or 200) which configuration the
    other properties return. ``echo`` answers what is not set up with zeros after the
    channel or item asked for."""

    def __init__(self, *, echo: bool = False) -> None:
        self.echo = echo
        self.answers: dict[tuple[int, bytes], bytes] = {}
        self.configs: dict[tuple[int, int, int], bytes] = {}
        self.fixed: dict[tuple[int, int], bytes] = {}
        self.selected: dict[int, int] = {}
        self.content: dict[int, bytes] = {}
        self.writes: list[tuple[int, int, bytes]] = []
        self.reads: list[tuple[int, int, int, int]] = []
        self.refused: set[bytes] = set()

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
        assert (count, start_index, verify) == (len(data), 1, False)
        self.writes.append((object_index, property_id, data))
        if data in self.refused:
            return b""
        if property_id in (200, 204) and len(data) == 1:
            self.selected[object_index] = data[0]
        if property_id == 201:
            answer = self.answers.get((object_index, data), b"")
            if not answer and self.echo:
                head = bytes((0x80 | data[0], *data[1:])) if len(data) > 1 else data
                answer = (b"\0" + head if len(data) == 1 else head) + bytes(32)
            self.content[object_index] = answer
        return data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        assert 1 <= count <= 10
        self.reads.append((object_index, property_id, count, start_index))
        if property_id == 201:
            content = self.content.get(object_index, b"")
        elif (object_index, property_id) in self.fixed:
            content = self.fixed[object_index, property_id]
        else:
            index = self.selected.get(object_index, 0)
            content = self.configs.get((object_index, property_id, index), b"")
            if not content and self.echo:
                content = bytes((index,)) + bytes(63)
        part = content[start_index - 1 : start_index - 1 + count]
        return part if len(part) == count else b""

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")

    def values(self, object_index: int = 5, property_id: int = 202) -> list[bytes]:
        return [d for o, p, d in self.writes if (o, p) == (object_index, property_id)]


def input_config(
    channel: int,
    signal: int,
    data_type: int,
    *,
    use: int = 1,
    outputs: tuple[int, int] = (0, 100),
    exponent: int = 6,
) -> bytes:
    data = bytearray(24)
    data[:4] = bytes((channel, use, data_type, signal))
    data[13:15] = bytes((10, 90))
    data[15:23] = struct.pack("<ii", *outputs)
    data[23] = exponent
    return bytes(data)


def threshold_config(target: int, in_use: bool) -> bytes:
    return bytes((target, int(in_use))) + bytes(30)


def channel_answer(channel: int, flags: int, value: bytes) -> bytes:
    return bytes((0x8F, channel, flags, 0x12, 0x34)) + value


def threshold_answer(target: int, lower: bytes, upper: bytes, state: int) -> bytes:
    return bytes((0x94, target, 1)) + lower + upper + bytes((state,))


def add_input(
    fake: FakeDevice,
    channel: int,
    config: bytes,
    value: bytes,
    *,
    flags: int = 0,
    object_index: int = 5,
    limits: tuple[int, int] = (10, 30),
) -> None:
    fake.configs[object_index, 205, channel] = config
    fake.answers[object_index, bytes((15, channel))] = channel_answer(
        channel, flags, value
    )
    for threshold in range(2):
        target = pack(channel, threshold)
        fake.configs[object_index, 206, target] = threshold_config(
            target, threshold == 0
        )
        fake.answers[object_index, bytes((20, target))] = threshold_answer(
            target,
            encode(limits[0], config[2]),
            encode(limits[1] + threshold, config[2]),
            threshold,
        )


def bus(fake: FakeDevice) -> Bus:
    return Bus(fake, interval=0)


def aes() -> AnalogInputs:
    found = device(ABB, 0xA09B, 0x10)
    assert isinstance(found, AnalogInputs)
    return found


def wss() -> AnalogInputs:
    found = device(BUSCH_JAEGER, 0xA09C, 0x10)
    assert isinstance(found, AnalogInputs)
    return found


def wzs() -> WeatherUnit:
    found = device(ABB, 0xA09A, 0x10)
    assert isinstance(found, WeatherUnit)
    return found


async def check_malformed_edits(
    found: Device, page: str, wrong: list[Edits], *, item: int | None = None
) -> None:
    """Edits that do not fit the table fail before the device is asked anything."""
    for edits in wrong:
        fake = FakeDevice(echo=True)
        with pytest.raises(ValueError):
            await found.run(
                bus(fake), page, "write_thresholds", 0, {}, edits=edits, item=item
            )
        assert (fake.reads, fake.writes) == ([], [])


MALFORMED: list[Edits] = [
    {"3": {"lower": 1.0}},
    {"01": {"lower": 1.0}},
    {"1": {"middle": 1.0}},
    {"1": {"in_use": True}},
    {"1": {"lower": "low"}},
    {"1": {}},
    {},
]


def test_device_matches_the_applications_of_abb_and_busch_jaeger() -> None:
    for manufacturer in (ABB, BUSCH_JAEGER):
        assert isinstance(device(manufacturer, 0xA09B, 0x10), AnalogInputs)
        assert isinstance(device(manufacturer, 0xA09C, 0x12), AnalogInputs)
        assert isinstance(device(manufacturer, 0xA09A, 0x10), WeatherUnit)
    assert aes().product.name == "AE/S 4.1.1.3"
    assert wss().product.name == "WS/S 4.1.1.2"
    assert wzs().product.name == "WZ/S 1.3.1.2"
    assert device(VIMAR, 0xA09B, 0x10) is None
    assert device(0x0083, 0xA09A, 0x10) is None
    assert device(ABB, 0xA09D, 0x10) is None
    assert [d.product.name for d in examples()] == [
        "AE/S 4.1.1.3",
        "WS/S 4.1.1.2",
        "WZ/S 1.3.1.2",
    ]


def test_values_travel_in_their_object_data_type() -> None:
    assert decode(b"\x01\x00\x00\x00", 0) == 1
    assert decode(b"\xff\x00\x00\x00", U8) == 255
    assert decode(b"\xff\x00\x00\x00", S8) == -1
    assert decode(b"\x34\x12\x00\x00", U16) == 0x1234
    assert decode(b"\xfe\xff\x00\x00", S16) == -2
    assert decode(b"\x80\x00\x00\x00", PERCENT) == 50
    # A 16-bit float is stored low byte first.
    assert decode(b"\x33\x0c\x00\x00", DPT9) == 21.5
    assert decode(b"\x0c\x86\x00\x00", DPT9) == -5.0
    single = struct.pack("<f", 21.3)
    assert decode(single, FLOAT32) == struct.unpack("<f", single)[0] != 21.3
    assert decode(bytes(4), 99) is None
    assert encode(21.5, DPT9) == b"\x33\x0c\x00\x00"
    assert encode(-5, DPT9) == b"\x0c\x86\x00\x00"
    assert encode(-20.48, DPT9) == b"\x00\x80\x00\x00"
    # The sign follows the rounded mantissa: what rounds to zero is zero.
    assert encode(-0.001, DPT9) == encode(0.004, DPT9) == bytes(4)
    # A mantissa that rounds out of range takes the next exponent.
    assert decode(encode(20.475, DPT9), DPT9) == 20.48
    assert encode(10.5, U8) == b"\x0a\x00\x00\x00"
    assert encode(11.5, U8) == b"\x0c\x00\x00\x00"
    assert encode(-2, S16) == b"\xfe\xff\x00\x00"
    assert encode(50, PERCENT) == b"\x7f\x00\x00\x00"
    assert encode(100, PERCENT) == b"\xff\x00\x00\x00"
    assert encode(1.5, FLOAT32) == struct.pack("<f", 1.5)
    for value, data_type in ((256, U8), (-129, S8), (2, 0), (101, PERCENT)):
        with pytest.raises(ValueError):
            encode(value, data_type)
    for value, data_type in ((700000, DPT9), (1e39, FLOAT32), (1, 99)):
        with pytest.raises(ValueError):
            encode(value, data_type)
    with pytest.raises(ValueError):
        encode(float("nan"), U8)


async def test_general_page_shows_the_device_state() -> None:
    fake = FakeDevice()
    fake.answers[5, b"\x0b\x00"] = b"\x8b\x06"
    state = await aes().read(bus(fake), "general", 0)
    assert state.values == {
        "device": {
            "mains_failure": False,
            "calibration": True,
            "sensor_failure": True,
        }
    }
    assert fake.writes == [(5, 201, b"\x0b\x00")]


def temperature_input(fake: FakeDevice, channel: int = 0, signal: int = 9) -> None:
    add_input(
        fake,
        channel,
        input_config(channel, signal, DPT9),
        encode(21.5, DPT9),
        flags=0b101,
    )


async def test_input_page_shows_a_temperature_and_its_thresholds() -> None:
    fake = FakeDevice()
    temperature_input(fake)
    state = await aes().read(bus(fake), "input", 0, item=0)
    assert state.values == {
        "input": {
            "sensor": Label("PT100 2-wire"),
            "temperature": 21.5,
            "input_overwritten": True,
            "object_overwritten": False,
            "out_of_range": True,
        }
    }
    rows = state.rows["thresholds"]
    assert [(row.key, dict(row.cells)) for row in rows] == [
        (
            "1",
            {"in_use": True, "lower": 10, "upper": 30, "below": True, "above": False},
        ),
        (
            "2",
            {"in_use": False, "lower": 10, "upper": 31, "below": False, "above": True},
        ),
    ]
    # The configuration of 24 elements is read ten at a time.
    assert fake.reads[:3] == [(5, 205, 10, 1), (5, 205, 10, 11), (5, 205, 4, 21)]
    assert (5, 201, b"\x0f\x00") in fake.writes
    assert (5, 201, b"\x14\x10") in fake.writes


async def test_answers_for_another_channel_are_errors() -> None:
    found = aes()
    fake = FakeDevice()
    temperature_input(fake, 1)
    fake.configs[5, 205, 1] = input_config(2, 9, DPT9)
    for page, action in (("input", None), ("input", "override"), ("input", "restore")):
        with pytest.raises(IbusError, match="another channel or item"):
            if action is None:
                await found.read(bus(fake), page, 0, item=1)
            else:
                await found.run(bus(fake), page, action, 0, {"value": 1.0}, item=1)
    edits = {"1": {"lower": 1.0}}
    with pytest.raises(IbusError):
        await found.run(
            bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=1
        )
    assert fake.values() == []
    # Live values and thresholds of another channel or threshold.
    fake = FakeDevice()
    temperature_input(fake, 1)
    fake.answers[5, b"\x0f\x01"] = channel_answer(0, 0, encode(1, DPT9))
    with pytest.raises(IbusError):
        await found.read(bus(fake), "input", 0, item=1)
    temperature_input(fake, 1)
    fake.answers[5, b"\x14\x11"] = threshold_answer(0x01, bytes(4), bytes(4), 0)
    with pytest.raises(IbusError):
        await found.read(bus(fake), "input", 0, item=1)
    temperature_input(fake, 1)
    fake.configs[5, 206, 0x11] = threshold_config(0x01, True)
    with pytest.raises(IbusError):
        await found.read(bus(fake), "input", 0, item=1)


async def test_second_channel_of_a_three_wire_sensor_shows_a_resistance() -> None:
    fake = FakeDevice()
    temperature_input(fake, 1, 16)
    found = aes()
    state = await found.read(bus(fake), "input", 0, item=1)
    assert state.values["input"]["resistance"] == 21.5
    with pytest.raises(ValueError, match="between 0 and 10"):
        await found.run(bus(fake), "input", "override", 0, {"value": 11.0}, item=1)
    with pytest.raises(ValueError, match="between 0 and 10"):
        edits = {"1": {"upper": 10.6}}
        await found.run(
            bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=1
        )
    assert fake.values() == []


async def test_measuring_input_shows_its_range_and_takes_overrides() -> None:
    fake = FakeDevice()
    config = input_config(1, 6, U8, outputs=(0, 255), exponent=4)
    add_input(fake, 1, config, b"\x80\x00\x00\x00")
    found = aes()
    state = await found.read(bus(fake), "input", 0, item=1)
    assert state.values["input"]["sensor"] == Label("4-20 mA")
    assert state.values["input"]["value"] == 128
    assert state.values["range"] == {
        "lower_limit": 10,
        "upper_limit": 90,
        "lower_output": 0,
        "upper_output": 255,
    }
    with pytest.raises(ValueError, match="between 0 and 255"):
        await found.run(bus(fake), "input", "override", 0, {"value": 300.0}, item=1)
    assert fake.values() == []
    after = await found.run(bus(fake), "input", "override", 0, {"value": 12.5}, item=1)
    assert isinstance(after, PageState)
    assert fake.values() == [b"\x32\x0b\x01\x02" + struct.pack("<f", 12.5)]
    await found.run(bus(fake), "input", "restore", 0, {}, item=1)
    assert fake.values()[-1] == b"\x32\x0b\x01\x00" + bytes(4)


async def test_threshold_limits_are_whole_numbers_in_the_data_type_of_the_input() -> (
    None
):
    fake = FakeDevice()
    add_input(fake, 1, input_config(1, 6, U8, outputs=(0, 255)), bytes(4))
    temperature_input(fake)
    found = aes()
    edits = {"1": {"lower": 10.4}, "2": {"upper": 200.0}}
    await found.run(bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=1)
    assert fake.values() == [
        b"\x32\x14\x01\x01\x0a\x00\x00\x00",
        b"\x32\x15\x11\x01\xc8\x00\x00\x00",
    ]
    # A 16-bit float limit goes as a whole number too, halves to even.
    edits = {"1": {"lower": 21.5}, "2": {"lower": 22.5}}
    await found.run(bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=0)
    assert fake.values()[-2:] == [
        b"\x32\x14\x00\x01" + encode(22, DPT9),
        b"\x32\x14\x10\x01" + encode(22, DPT9),
    ]
    # The whole number has to be in range.
    edits = {"1": {"upper": 150.4}}
    await found.run(bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=0)
    assert fake.values()[-1] == b"\x32\x15\x00\x01" + encode(150, DPT9)
    with pytest.raises(ValueError, match="between -50 and 150"):
        edits = {"1": {"upper": 150.6}}
        await found.run(
            bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=0
        )
    assert len(fake.values()) == 5
    await check_malformed_edits(found, "input", MALFORMED, item=0)


async def test_contact_input_shows_its_value_only() -> None:
    fake = FakeDevice()
    add_input(fake, 3, input_config(3, 8, 0), b"\x01\x00\x00\x00", limits=(0, 0))
    found = aes()
    state = await found.read(bus(fake), "input", 0, item=3)
    assert state.values["input"]["value"] == 1
    assert "thresholds" not in state.rows
    edits = {"1": {"lower": 0.0}}
    for action in ("override", "restore", "write_thresholds"):
        with pytest.raises(ValueError):
            await found.run(
                bus(fake), "input", action, 0, {"value": 1.0}, edits=edits, item=3
            )
    assert fake.values() == []


async def test_input_not_in_use_shows_a_note() -> None:
    fake = FakeDevice()
    fake.configs[5, 205, 2] = input_config(2, 3, U8, use=0)
    found = aes()
    state = await found.read(bus(fake), "input", 0, item=2)
    assert state.notes == [Label("The input is not used")]
    # Contacts and unknown signals are not used on an AE/S either.
    fake.configs[5, 205, 2] = input_config(2, 11, U8)
    assert (await found.read(bus(fake), "input", 0, item=2)).notes
    with pytest.raises(ValueError):
        await found.run(bus(fake), "input", "restore", 0, {}, item=2)
    with pytest.raises(ValueError):
        await found.read(bus(fake), "input", 0, item=4)


def calculation_config(
    index: int,
    in_use: bool,
    inputs: tuple[int, int],
    operation: int,
    data_type: int,
    arithmetic: bool,
    *,
    interval: int = 27001,
) -> bytes:
    data = bytearray(16)
    data[0:5] = bytes((index, int(in_use), *inputs, operation))
    data[5:9] = bytes((1, 2, data_type, 3))
    data[9:13] = struct.pack("<i", interval)
    data[13:16] = bytes((5, int(arithmetic), 7))
    return bytes(data)


async def test_calculator_page_shows_the_calculations_in_use() -> None:
    fake = FakeDevice()
    fake.configs[5, 207, 0] = calculation_config(0, True, (0, 1), 1, DPT9, True)
    fake.configs[5, 207, 1] = calculation_config(
        1, True, (2, 3), 2, U8, False, interval=-1
    )
    fake.configs[5, 207, 2] = calculation_config(2, False, (0, 0), 0, 0, False)
    fake.configs[5, 207, 3] = calculation_config(3, True, (1, 0), 9, 99, True)
    fake.answers[5, b"\x19\x00"] = b"\x99\x00" + encode(21.5, DPT9) + b"\x00"
    fake.answers[5, b"\x19\x01"] = b"\x99\x01" + bytes(4) + b"\x01"
    fake.answers[5, b"\x19\x03"] = b"\x99\x03" + bytes(5)
    state = await wss().read(bus(fake), "calculator", 0)
    rows = {row.key: dict(row.cells) for row in state.rows["calculations"]}
    assert rows["1"] == {
        "in_use": True,
        "function": Label("Arithmetic"),
        "operation": "I1 + I2",
        "input_1": "a",
        "input_2": "b",
        "result": 21.5,
        "send_true": 1,
        "send_false": 2,
        "condition": Label("On change and cyclic"),
        "interval": Label("1 min"),
        "delta": 5,
        "hysteresis": 7,
    }
    assert rows["2"]["function"] == Label("Comparison")
    assert rows["2"]["operation"] == "I1 > I2"
    assert rows["2"]["result"] is True
    assert rows["2"]["interval"] == -1
    assert rows["3"] == {"in_use": False}
    assert rows["4"]["operation"] == "9"
    assert rows["4"]["result"] is None
    assert (5, 201, b"\x19\x02") not in fake.writes
    fake.answers[5, b"\x19\x03"] = b"\x99\x01" + bytes(5)
    with pytest.raises(IbusError):
        await wss().read(bus(fake), "calculator", 0)
    fake.configs[5, 207, 3] = calculation_config(1, True, (1, 0), 9, 99, True)
    with pytest.raises(IbusError):
        await wss().read(bus(fake), "calculator", 0)


def logic_config(
    index: int, in_use: bool, function: int, inputs: bytes, inverted: bool
) -> bytes:
    head = bytes((index, int(in_use), function))
    return head + inputs + bytes((int(inverted),)) + bytes(5)


async def test_logic_page_names_the_inputs_of_the_gates() -> None:
    fake = FakeDevice()
    fake.configs[5, 208, 0] = logic_config(0, True, 1, bytes((1, 6, 17, 26)), True)
    fake.configs[5, 208, 1] = logic_config(1, True, 2, bytes((0, 24, 27, 30)), False)
    for gate in (2, 3):
        fake.configs[5, 208, gate] = logic_config(gate, False, 0, bytes(4), False)
    # The logic request is the gate's index alone.
    fake.answers[5, b"\x00"] = b"\x9e\x00\x01"
    fake.answers[5, b"\x01"] = b"\x9e\x01\x00"
    state = await wss().read(bus(fake), "logic", 0)
    gates = {row.key: dict(row.cells) for row in state.rows["gates"]}
    assert gates["1"] == {
        "in_use": True,
        "function": Label("AND"),
        "inverted": True,
        "result": True,
    }
    assert gates["2"]["function"] == Label("OR")
    assert gates["3"] == {"in_use": False}
    sources = [
        (row.key, row.cells["source"], row.cells["threshold"], row.cells["condition"])
        for row in state.rows["inputs"]
    ]
    assert sources == [
        ("1.1", Label("Input a"), 1, Label("Falls below")),
        ("1.2", Label("Input b"), 1, Label("Exceeded")),
        ("1.3", Label("Calculation 1"), None, Label("Fulfilled")),
        ("1.4", Label("Object input 1"), None, Label("Inverted")),
        ("2.1", Label("Not used"), None, None),
        ("2.2", Label("Calculation 4"), None, Label("Not fulfilled")),
        ("2.3", Label("Object input 2"), None, Label("Normal")),
        ("2.4", 30, None, None),
    ]
    assert (5, 201, b"\x00") in fake.writes
    assert (5, 201, b"\x02") not in fake.writes
    fake.answers[5, b"\x01"] = b"\x9e\x00\x00"
    with pytest.raises(IbusError):
        await wss().read(bus(fake), "logic", 0)


def wss_input(fake: FakeDevice, channel: int, byte1: int, signal: int) -> None:
    config = input_config(channel, signal, DPT9, use=byte1, exponent=4)
    add_input(fake, channel, config, encode(2.5, DPT9))


async def test_weather_station_finds_rain_and_other_sensors() -> None:
    fake = FakeDevice()
    wss_input(fake, 0, 23, 11)
    wss_input(fake, 1, 24, 8)
    wss_input(fake, 2, 29, 3)
    wss_input(fake, 3, 8, 8)
    found = wss()
    gauge = await found.read(bus(fake), "input", 0, item=0)
    assert gauge.values["input"]["sensor"] == Label("Rain gauge")
    assert len(gauge.rows["thresholds"]) == 2
    assert "range" not in gauge.values
    sensor = await found.read(bus(fake), "input", 0, item=1)
    assert sensor.values["input"]["sensor"] == Label("Rain sensor")
    assert "thresholds" not in sensor.rows
    other = await found.read(bus(fake), "input", 0, item=2)
    assert other.values["input"]["sensor"] == Label("0-10 V")
    assert "range" in other.values
    contact = await found.read(bus(fake), "input", 0, item=3)
    assert contact.values["input"]["sensor"] == Label("Contact (level detection)")
    # A rain gauge takes 0 to 10, its limits up to 1000 times its scale.
    with pytest.raises(ValueError, match="between 0 and 10"):
        await found.run(bus(fake), "input", "override", 0, {"value": 10.5}, item=0)
    edits = {"1": {"upper": 10.6}}
    with pytest.raises(ValueError, match="between 0 and 10"):
        await found.run(
            bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=0
        )
    edits = {"1": {"upper": 2.5}}
    await found.run(bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=0)
    assert fake.values() == [b"\x32\x15\x00\x01" + encode(2, DPT9)]
    with pytest.raises(ValueError):
        await found.run(
            bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=1
        )
    # A rain gauge on a contact counts up to its scale.
    wss_input(fake, 3, 23, 8)
    edits = {"2": {"lower": 0.4}}
    await found.run(bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=3)
    assert fake.values()[-1] == b"\x32\x14\x13\x01" + bytes(4)
    with pytest.raises(ValueError, match=r"between 0 and 0\.01"):
        edits = {"2": {"lower": 0.6}}
        await found.run(
            bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=3
        )
    assert len(fake.values()) == 2


async def test_override_and_threshold_ranges_follow_the_sensor() -> None:
    fake = FakeDevice()
    add_input(fake, 0, input_config(0, 13, DPT9), encode(20, DPT9))
    add_input(fake, 1, input_config(1, 1, PERCENT), bytes(4), limits=(0, 0))
    found = aes()
    # A KT/KTY sensor takes its whole measuring range, its limits -50 to 150.
    await found.run(bus(fake), "input", "override", 0, {"value": 220.0}, item=0)
    with pytest.raises(ValueError, match="between -100 and 220"):
        await found.run(bus(fake), "input", "override", 0, {"value": 221.0}, item=0)
    with pytest.raises(ValueError, match="between -50 and 150"):
        edits = {"1": {"upper": 151.0}}
        await found.run(bus(fake), "input", "write_thresholds", 0, {}, edits=edits)
    # An object type without a scale has no output range.
    await found.run(bus(fake), "input", "override", 0, {"value": -1000.0}, item=1)
    with pytest.raises(ValueError, match="between -1000 and 1000"):
        await found.run(bus(fake), "input", "override", 0, {"value": 1001.0}, item=1)
    weather = wss()
    wss_input(fake, 1, 24, 8)
    await weather.run(bus(fake), "input", "override", 0, {"value": 1.0}, item=1)
    with pytest.raises(ValueError, match="between 0 and 1"):
        await weather.run(bus(fake), "input", "override", 0, {"value": 2.0}, item=1)
    # A contact of a weather station is measured with limits of any value.
    wss_input(fake, 2, 1, 10)
    edits = {"1": {"upper": 999.0}}
    await weather.run(
        bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=2
    )
    with pytest.raises(ValueError, match="between -1000 and 1000"):
        edits = {"1": {"upper": 1001.0}}
        await weather.run(
            bus(fake), "input", "write_thresholds", 0, {}, edits=edits, item=2
        )
    assert [data[:3] for data in fake.values()] == [
        b"\x32\x0b\x00",
        b"\x32\x0b\x01",
        b"\x32\x0b\x01",
        b"\x32\x15\x02",
    ]


async def test_short_answers_and_refusals_are_errors() -> None:
    fake = FakeDevice()
    fake.answers[5, b"\x0b\x00"] = b"\x8b"
    with pytest.raises(IbusError, match="did not answer"):
        await aes().read(bus(fake), "general", 0)
    temperature_input(fake)
    fake.refused.add(b"\x32\x0b\x00\x02" + struct.pack("<f", 20.0))
    with pytest.raises(IbusError, match="refused"):
        await aes().run(bus(fake), "input", "override", 0, {"value": 20.0}, item=0)


def wzs_device(fake: FakeDevice, *, sensor: int = 2, utc: int = 1) -> None:
    fake.answers[5, b"\x23\x00"] = bytes((0xA3, 0, 24, 12, 26, 13, 5, 9, 0b0100))
    position = struct.pack("<hhH", -847, 4712, 412)
    fake.answers[5, b"\x24\x00"] = bytes((0xA4, 0, 0x23)) + position
    fake.answers[5, b"\x0b\x00"] = b"\x8b\x04"
    fake.fixed[5, 209] = bytes((0, sensor, 2, utc & 0xFF, 1, 1, 0))
    for channel in range(9):
        config = bytes((channel, 1, DPT9)) + bytes(9)
        fake.configs[5, 205, channel] = config
        fake.answers[5, bytes((15, channel))] = channel_answer(
            channel, 0, encode(3.5, DPT9)
        )
        for threshold in range(2):
            target = pack(channel, threshold)
            fake.configs[5, 206, target] = threshold_config(target, True)
            fake.answers[5, bytes((20, target))] = threshold_answer(
                target, encode(1, DPT9), encode(2, DPT9), 1
            )


async def test_weather_unit_general_page() -> None:
    fake = FakeDevice()
    wzs_device(fake, utc=-2)
    state = await wzs().read(bus(fake), "general", 0)
    assert state.values["date_time"] == {
        "date": "24.12.2026",
        "time": "13:05:09",
        "time_signal": True,
        "time_valid": True,
        "synchronized": False,
        "time_zone": "UTC-02:30",
        "daylight_saving": True,
    }
    assert state.values["position"] == {
        "signal": True,
        "quality": Label("3D fix"),
        "detected_sensor": "WES/A 31",
        "longitude": "8° 28' W",
        "latitude": "47° 07' N",
        "height": 412,
    }
    assert state.values["sensor"] == {"sensor_type": "WES/A 31", "sensor_failure": True}
    fake.answers[5, b"\x24\x00"] = bytes((0xA4, 0, 0x02)) + bytes(6)
    state = await wzs().read(bus(fake), "general", 0)
    assert "height" not in state.values["position"]
    fake.answers[5, b"\x24\x00"] = bytes((0xA4, 0, 0x00)) + bytes(6)
    state = await wzs().read(bus(fake), "general", 0)
    assert state.values["position"] == {"signal": False, "quality": Label("Invalid")}
    fake.answers[5, b"\x24\x00"] = bytes((0xA4, 1, 0x00)) + bytes(6)
    with pytest.raises(IbusError):
        await wzs().read(bus(fake), "general", 0)


async def test_weather_unit_channel_pages() -> None:
    fake = FakeDevice()
    wzs_device(fake, sensor=1)
    found = wzs()
    state = await found.read(bus(fake), "brightness", 0, item=2)
    assert state.values["input"]["value"] == 3.5
    assert (5, 201, b"\x0f\x02") in fake.writes
    assert len(state.rows["thresholds"]) == 2
    day_night = await found.read(bus(fake), "day_night", 0)
    assert "thresholds" not in day_night.rows
    with pytest.raises(ValueError):
        await found.run(bus(fake), "day_night", "write_thresholds", 0, {}, edits={})
    # The wind speed reaches 50 m/s with a WES/A 31 only.
    with pytest.raises(ValueError, match="between 0 and 24"):
        await found.run(bus(fake), "wind", "override", 0, {"value": 30.0})
    fake.fixed[5, 209] = bytes((0, 2, 0, 1, 3, 0, 0))
    await found.run(bus(fake), "wind", "override", 0, {"value": 30.0})
    assert fake.values()[-1] == b"\x32\x0b\x07\x02" + struct.pack("<f", 30.0)
    with pytest.raises(ValueError):
        await found.run(bus(fake), "temperature", "override", 0, {"value": 151.0})
    # Limits are rounded to two decimals, then to a whole number.
    edits = {"2": {"lower": 2.504}}
    await found.run(bus(fake), "pt1000", "write_thresholds", 0, {}, edits=edits)
    assert fake.values()[-1] == b"\x32\x14\x18\x01" + encode(2, DPT9)
    with pytest.raises(ValueError, match=r"between 2\.5 and 24"):
        edits = {"1": {"lower": 2.5}}
        await found.run(bus(fake), "wind", "write_thresholds", 0, {}, edits=edits)
    await check_malformed_edits(found, "temperature", [{"1": {"upper": 60.0}}])
    await check_malformed_edits(found, "pt1000", MALFORMED)
    after = await found.run(bus(fake), "rain", "restore", 0, {})
    assert isinstance(after, PageState)
    assert fake.values()[-1] == b"\x32\x0b\x06\x00" + bytes(4)


async def test_weather_unit_channels_not_in_use_take_nothing() -> None:
    fake = FakeDevice()
    wzs_device(fake)
    fake.configs[5, 205, 5] = bytes((5, 0, DPT9)) + bytes(9)
    found = wzs()
    state = await found.read(bus(fake), "temperature", 0)
    assert state.notes == [Label("The channel is not used")]
    assert state.values == {}
    edits = {"1": {"upper": 20.0}}
    for action in ("override", "restore", "write_thresholds"):
        with pytest.raises(ValueError, match="not used"):
            await found.run(
                bus(fake), "temperature", action, 0, {"value": 1.0}, edits=edits
            )
    # A configuration of another channel takes nothing either.
    fake.configs[5, 205, 5] = bytes((4, 1, DPT9)) + bytes(9)
    with pytest.raises(IbusError):
        await found.run(bus(fake), "temperature", "override", 0, {"value": 1.0})
    assert fake.values() == []


def logger_item(
    memory: int, index: int, valid: bool, weekday: int, value: int
) -> bytes:
    raw = value & 0x7FF
    hours, minutes, seconds = 14, 30, 45
    third = int(valid) | weekday << 1 | (seconds & 0x0F) << 4
    fourth = seconds >> 4 | minutes << 2
    fifth = hours | (raw & 7) << 5
    return bytes((0xA5, memory - 1, index, third, fourth, fifth, raw >> 3))


def logger(fake: FakeDevice, memory: int, config: bytes, **item: int) -> None:
    fake.configs[5, 210, memory - 1] = config
    for index in range(24):
        valid = index < item.get("valid", 1)
        weekday = item.get("weekday", index + 1)
        value = item.get("value", -215 if index else 230)
        fake.answers[5, bytes((37, memory - 1, index))] = logger_item(
            memory, index, valid, weekday, value
        )


async def test_memory_values_page() -> None:
    fake = FakeDevice()
    logger(fake, 2, bytes((1, 1, 5, 2, 30)), valid=2)
    state = await wzs().read(bus(fake), "memory", 0, item=2)
    assert state.values["memory"] == {
        "in_use": True,
        "source": Label("Temperature"),
        "type": Label("Maximum value"),
        "cycle": Label("30 minutes"),
        "count": 2,
        "unit": "°C",
    }
    assert [dict(row.cells) for row in state.rows["values"]] == [
        {"day": Label("Monday"), "time": "14:30:45", "value": 23.0},
        {"day": Label("Tuesday"), "time": "14:30:45", "value": -21.5},
    ]
    logger(fake, 3, bytes((2, 1, 0, 0, 1)), weekday=0, value=5)
    state = await wzs().read(bus(fake), "memory", 0, item=3)
    assert state.values["memory"]["unit"] == "lx"
    assert state.values["memory"]["cycle"] == Label("1 hour")
    assert [dict(row.cells) for row in state.rows["values"]] == [
        {"day": 0, "time": "14:30:45", "value": 5000}
    ]
    logger(fake, 4, bytes((3, 1, 4, 9, 7)), weekday=3, value=1)
    state = await wzs().read(bus(fake), "memory", 0, item=4)
    assert state.values["memory"] == {
        "in_use": True,
        "source": 4,
        "type": 9,
        "cycle": 7,
        "count": 1,
        "unit": "",
    }
    assert state.rows["values"][0].cells["value"] == 1
    logger(fake, 1, bytes((0, 0, 0, 0, 0)))
    state = await wzs().read(bus(fake), "memory", 0, item=1)
    assert state.values["memory"]["cycle"] == Label("External trigger")
    assert state.rows["values"] == []
    assert not any(data[:2] == b"\x25\x00" for _, _, data in fake.writes)
    # A memory is in use when its use byte is 1, not any odd number.
    logger(fake, 1, bytes((0, 3, 0, 0, 10)))
    state = await wzs().read(bus(fake), "memory", 0, item=1)
    assert state.values["memory"]["in_use"] is False
    assert state.values["memory"]["cycle"] == Label("10 minutes")
    with pytest.raises(ValueError):
        await wzs().read(bus(fake), "memory", 0, item=5)


async def test_memory_values_of_another_memory_or_item_are_errors() -> None:
    fake = FakeDevice()
    logger(fake, 3, bytes((2, 1, 5, 0, 1)))
    fake.answers[5, bytes((37, 2, 5))] = logger_item(2, 5, True, 1, 1)
    with pytest.raises(IbusError):
        await wzs().read(bus(fake), "memory", 0, item=3)
    fake.answers[5, bytes((37, 2, 5))] = logger_item(3, 6, True, 1, 1)
    with pytest.raises(IbusError):
        await wzs().read(bus(fake), "memory", 0, item=3)
    fake.configs[5, 210, 2] = bytes((1, 1, 5, 0, 1))
    with pytest.raises(IbusError):
        await wzs().read(bus(fake), "memory", 0, item=3)


async def test_firmware_page_and_logic_names_of_the_weather_unit() -> None:
    fake = FakeDevice()
    fake.fixed[6, 204] = bytes((1, 2, 3, 4, 5, 6, 1))
    fake.fixed[6, 205] = bytes((1, 9, 4, 2, 1, 2, 3, 4, 5))
    state = await wzs().read(bus(fake), "firmware", 0)
    assert state.values["firmware"] == {
        "firmware": "1.2",
        "bootloader": "3.4",
        "hardware": "5.6",
        "state": Label("Application"),
        "year": 2019,
        "week": 42,
        "serial": "12345",
    }
    fake.configs[5, 208, 0] = logic_config(0, True, 1, bytes((5, 36, 39, 41)), False)
    for gate in (1, 2, 3):
        fake.configs[5, 208, gate] = logic_config(gate, False, 0, bytes(4), False)
    fake.answers[5, b"\x00"] = b"\x9e\x00\x00"
    state = await wzs().read(bus(fake), "logic", 0)
    sources = [
        (row.cells["source"], row.cells["threshold"], row.cells["condition"])
        for row in state.rows["inputs"]
    ]
    assert sources == [
        (Label("Brightness center"), 1, Label("Falls below")),
        (Label("PT1000"), 2, Label("Exceeded")),
        (Label("Object input 2"), None, Label("Normal")),
        (41, None, None),
    ]


async def check_examples(found: tuple[Device, ...]) -> None:
    """Every page reads from a device that answers zeros for the channel or item asked
    for, and every action resolves."""
    for example in found:
        for page in example.pages():
            state = await example.read(
                Bus(FakeDevice(echo=True), interval=0), page.key, 0
            )
            assert isinstance(state, PageState)
            keys = [action.key for action in page.actions]
            for block in page.blocks:
                if isinstance(block, Table):
                    keys += [action.key for action in block.actions]
                    if block.apply is not None:
                        keys.append(block.apply.key)
            for key in keys:
                action, _ = page.action(key)
                action.check({})


async def test_examples_are_consistent() -> None:
    await check_examples(examples())
