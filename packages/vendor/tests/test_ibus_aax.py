"""The ABB analog actuators AA/A 2.1.2 and AA/S 4.1.2 against a device that answers their
requests."""

from __future__ import annotations

import struct

import pytest

from packages.vendor.tests.ibus_analog_support import FakeDevice, check_examples
from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.aax import AnalogActuator, device, examples
from xknxeditor.vendor.ibus.analog import DPT9, encode
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import IbusError, Label, PageState


def aas() -> AnalogActuator:
    found = device(ABB, 0xA0A6, 0x10)
    assert isinstance(found, AnalogActuator)
    return found


def aaa() -> AnalogActuator:
    found = device(BUSCH_JAEGER, 0xA0A5, 0x10)
    assert isinstance(found, AnalogActuator)
    return found


def bus(fake: FakeDevice) -> Bus:
    return Bus(fake, interval=0)


def output(
    fake: FakeDevice,
    index: int,
    *,
    used: bool = True,
    code: int = 5,
    forced: bool = True,
    state: int = 0x20,
    value: bytes = b"",
    percent: float = 42.5,
    scenes: dict[int, tuple[int, int]] | None = None,
) -> None:
    fake.configs[5, 205, index] = bytes((index, code << 3 | int(used), 8 * forced))
    fake.answers[5, bytes((17, index))] = bytes((0x91, index, state)) + bytes(5)
    raw = value or encode(21.5, DPT9)
    out = struct.pack("<H", round(percent * 100))
    fake.answers[5, bytes((15, index))] = bytes((0x8F, index)) + raw + out
    numbers = bytearray(16)
    for assignment, (scene, level) in (scenes or {}).items():
        numbers[assignment] = scene
        target = index | assignment << 4
        fake.answers[5, bytes((16, target, 0))] = bytes((0x90, target, scene, level, 0))
    fake.configs[5, 206, index] = bytes((index, 0)) + bytes(numbers)


def actuator(fake: FakeDevice, *, count: int = 4, scenes: int = 0b10) -> None:
    fake.fixed[5, 203] = bytes((count, 0x63, 0x10, 0, 0, scenes))
    fake.answers[5, b"\x0b\x00"] = b"\x8b\x01"


def test_device_matches_the_applications_of_abb_and_busch_jaeger() -> None:
    for manufacturer in (ABB, BUSCH_JAEGER):
        assert isinstance(device(manufacturer, 0xA0A5, 0x10), AnalogActuator)
        assert isinstance(device(manufacturer, 0xA0A6, 0x11), AnalogActuator)
    assert aas().product.name == "AA/S 4.1.2"
    assert aaa().product.name == "AA/A 2.1.2"
    assert device(VIMAR, 0xA0A6, 0x10) is None
    assert device(ABB, 0xA0A7, 0x10) is None
    assert [d.product.name for d in examples()] == ["AA/A 2.1.2", "AA/S 4.1.2"]
    assert [c.label for c in aas().item.choices] == [
        "Output A",
        "Output B",
        "Output C",
        "Output D",
    ]
    assert len(aaa().item.choices) == 2


async def test_overview_lists_the_outputs_and_the_supply() -> None:
    fake = FakeDevice()
    actuator(fake)
    output(fake, 0, state=0x20 | 0x40 | 0x04)
    output(fake, 1, state=0x10, percent=100)
    output(fake, 2, used=False)
    output(fake, 3, state=0x08)
    state = await aas().read(bus(fake), "overview", 0)
    assert state.values == {"device": {"supply_failure": True}}
    rows = state.rows["outputs"]
    assert [(row.key, row.label) for row in rows] == [
        ("0", "A"),
        ("1", "B"),
        ("2", "C"),
        ("3", "D"),
    ]
    assert dict(rows[0].cells) == {
        "type": Label("0-10 V"),
        "output": 42.5,
        "failure": Label("Short circuit"),
        "forced": False,
        "monitoring": True,
    }
    assert dict(rows[1].cells) == {
        "type": Label("4-20 mA"),
        "output": 100,
        "failure": Label("No failure"),
        "forced": True,
        "monitoring": None,
    }
    assert dict(rows[2].cells) == {"type": Label("Not used")}
    assert rows[3].cells["failure"] == Label("Open circuit")
    assert (5, 201, b"\x11\x02") not in fake.writes


async def test_overview_of_the_aaa_has_no_supply_and_two_outputs() -> None:
    fake = FakeDevice()
    actuator(fake, count=4)
    for index in range(2):
        output(fake, index)
    state = await aaa().read(bus(fake), "overview", 0)
    assert state.values == {}
    assert len(state.rows["outputs"]) == 2
    assert (5, 201, b"\x0b\x00") not in fake.writes


async def test_output_page_shows_values_and_scenes() -> None:
    fake = FakeDevice()
    actuator(fake, scenes=0b1000)
    output(
        fake,
        1,
        state=0x01 | 0x20,
        percent=50,
        scenes={0: (5, 80), 3: (64, 0), 5: (5, 20)},
    )
    state = await aas().read(bus(fake), "output", 0, item=1)
    assert state.values["output"] == {
        "type": Label("4-20 mA"),
        "input_type": "DPT 9.0xx",
        "scenes": True,
        "failure": Label("No failure"),
        "output_overwritten": True,
        "input_overwritten": False,
        "forced": False,
        "monitoring": False,
    }
    assert state.values["values"] == {"input": 21.5, "output": 50, "current": 12.0}
    # A scene shows once, at its first assignment.
    assert [(row.key, row.label, dict(row.cells)) for row in state.rows["scenes"]] == [
        ("5", 5, {"assignment": 1, "value": 80}),
        ("64", 64, {"assignment": 4, "value": 0}),
    ]
    assert (5, 201, b"\x10\x31\x00") in fake.writes
    assert (5, 201, b"\x10\x51\x00") not in fake.writes
    assert state.notes == []


async def test_output_page_leaves_out_what_is_not_configured() -> None:
    fake = FakeDevice()
    actuator(fake)
    output(
        fake, 0, forced=False, state=0, code=1, value=b"\x80\x00\x00\x00", percent=10
    )
    state = await aas().read(bus(fake), "output", 0, item=0)
    assert "forced" not in state.values["output"]
    assert "monitoring" not in state.values["output"]
    assert state.values["output"]["input_type"] == "DPT 5.001"
    assert state.values["values"] == {"input": 50, "output": 10, "voltage": 1.0}
    assert state.rows["scenes"] == []
    assert not any(data[:1] == b"\x10" for _, _, data in fake.writes)


async def test_output_notes() -> None:
    fake = FakeDevice()
    actuator(fake, count=2)
    output(fake, 1, used=False)
    found = aas()
    state = await found.read(bus(fake), "output", 0, item=1)
    assert state.notes == [Label("The output is not used")]
    assert "values" not in state.values
    state = await found.read(bus(fake), "output", 0, item=2)
    assert state.notes == [Label("The actuator does not report this output")]
    with pytest.raises(ValueError):
        await aaa().read(bus(fake), "output", 0, item=2)
    for action in ("override_output", "restore_input"):
        with pytest.raises(IbusError):
            await found.run(bus(fake), "output", action, 0, {"value": 1.0}, item=1)
        with pytest.raises(IbusError):
            await found.run(bus(fake), "output", action, 0, {"value": 1.0}, item=3)
    assert fake.values() == []


async def test_unknown_input_object_type_is_an_error() -> None:
    fake = FakeDevice()
    actuator(fake)
    output(fake, 0, code=7)
    with pytest.raises(IbusError, match="unknown input object type"):
        await aas().read(bus(fake), "output", 0, item=0)


async def test_overrides_write_the_output_value_and_the_input_object() -> None:
    fake = FakeDevice()
    actuator(fake)
    output(fake, 2)
    found = aas()
    after = await found.run(
        bus(fake), "output", "override_output", 0, {"value": 12.34}, item=2
    )
    assert isinstance(after, PageState)
    await found.run(bus(fake), "output", "restore_output", 0, {}, item=2)
    await found.run(bus(fake), "output", "override_input", 0, {"value": -5.0}, item=2)
    await found.run(bus(fake), "output", "restore_input", 0, {}, item=2)
    assert fake.values() == [
        b"\x32\x0b\x02\x02" + struct.pack("<HH", 1234, 0),
        b"\x32\x0b\x02\x00" + bytes(4),
        b"\x32\x0a\x02\x02" + encode(-5, DPT9),
        b"\x32\x0a\x02\x00" + bytes(4),
    ]
    # The output value travels in whole hundredths of a percent, cut off.
    for percent, sent in ((12.345, 1234), (99.999, 9999), (100.0, 10000), (0.009, 0)):
        await found.run(
            bus(fake), "output", "override_output", 0, {"value": percent}, item=2
        )
        assert fake.values()[-1] == b"\x32\x0b\x02\x02" + struct.pack("<HH", sent, 0)
    with pytest.raises(ValueError, match="between -1000 and 1000"):
        await found.run(
            bus(fake), "output", "override_input", 0, {"value": 1500.0}, item=2
        )
    action, _ = found.page("output").action("override_output")
    with pytest.raises(ValueError):
        action.check({"value": 101.0})
    assert len(fake.values()) == 8


async def test_overrides_exclude_each_other_and_forced_operation() -> None:
    fake = FakeDevice()
    actuator(fake)
    output(fake, 0, state=0x02)
    output(fake, 1, state=0x01)
    output(fake, 2, state=0x10)
    output(fake, 3, state=0x04)
    found = aas()
    with pytest.raises(IbusError, match="input value of output A"):
        await found.run(
            bus(fake), "output", "override_output", 0, {"value": 1.0}, item=0
        )
    with pytest.raises(IbusError, match="output value of output B"):
        await found.run(
            bus(fake), "output", "override_input", 0, {"value": 1.0}, item=1
        )
    # Restoring is held back as the value controls are.
    with pytest.raises(IbusError, match="input value of output A"):
        await found.run(bus(fake), "output", "restore_output", 0, {}, item=0)
    with pytest.raises(IbusError, match="output value of output B"):
        await found.run(bus(fake), "output", "restore_input", 0, {}, item=1)
    for item in (2, 3):
        for action in ("override_output", "restore_output", "restore_input"):
            with pytest.raises(IbusError, match="forced operation or has a failure"):
                await found.run(
                    bus(fake), "output", action, 0, {"value": 1.0}, item=item
                )
    assert fake.values() == []
    await found.run(bus(fake), "output", "restore_input", 0, {}, item=0)
    await found.run(bus(fake), "output", "restore_output", 0, {}, item=1)
    assert fake.values() == [
        b"\x32\x0a\x00\x00" + bytes(4),
        b"\x32\x0b\x01\x00" + bytes(4),
    ]


async def test_scenes_are_recalled_and_stored() -> None:
    fake = FakeDevice()
    actuator(fake, scenes=0b1010)
    output(fake, 1, scenes={2: (7, 30)})
    output(fake, 0, state=0x01, scenes={0: (3, 10)})
    found = aas()
    # A row is a scene number, the action goes to the scene's assignment.
    await found.run(bus(fake), "output", "recall_scene", 0, {}, row="7", item=1)
    assert (5, 201, b"\x10\x21\x01") in fake.writes
    await found.run(bus(fake), "output", "store_scene", 0, {}, row="7", item=1)
    assert fake.values() == [b"\x32\x23\x21\x01"]
    # Storing takes the overridden value, recalling waits for the override to end.
    await found.run(bus(fake), "output", "store_scene", 0, {}, row="3", item=0)
    assert fake.values()[-1] == b"\x32\x23\x00\x01"
    with pytest.raises(IbusError, match="overridden"):
        await found.run(bus(fake), "output", "recall_scene", 0, {}, row="3", item=0)
    with pytest.raises(IbusError, match="Scene 4 is not assigned"):
        await found.run(bus(fake), "output", "recall_scene", 0, {}, row="4", item=1)
    for row in (None, "0", "65", "03", "x"):
        with pytest.raises(ValueError, match="Unknown scene"):
            await found.run(bus(fake), "output", "store_scene", 0, {}, row=row, item=1)
    output(fake, 2, scenes={0: (1, 1)})
    with pytest.raises(IbusError, match="does not use scenes"):
        await found.run(bus(fake), "output", "store_scene", 0, {}, row="1", item=2)
    assert len(fake.values()) == 2
    # The device has to confirm the scene at its assignment.
    count = len(fake.writes)
    fake.answers[5, b"\x10\x21\x00"] = bytes((0x90, 0x21, 8, 30, 0))
    for action in ("recall_scene", "store_scene"):
        with pytest.raises(IbusError, match="another channel or item"):
            await found.run(bus(fake), "output", action, 0, {}, row="7", item=1)
    fake.answers[5, b"\x10\x21\x00"] = bytes((0x90, 0x22, 7, 30, 0))
    with pytest.raises(IbusError, match="another channel or item"):
        await found.run(bus(fake), "output", "recall_scene", 0, {}, row="7", item=1)
    assert len(fake.values()) == 2
    assert (5, 201, b"\x10\x21\x01") not in fake.writes[count:]


async def test_answers_for_another_output_change_nothing() -> None:
    found = aas()
    wrong = (
        (205, bytes((1, 5 << 3 | 1, 8)), ("override_output", "restore_input")),
        (206, bytes((1, 0)) + bytes(16), ("recall_scene", "store_scene")),
    )
    for pid, data, actions in wrong:
        fake = FakeDevice()
        actuator(fake, scenes=0b10)
        output(fake, 0, scenes={0: (3, 10)})
        fake.configs[5, pid, 0] = data
        for action in actions:
            with pytest.raises(IbusError, match="another channel or item"):
                await found.run(
                    bus(fake), "output", action, 0, {"value": 1.0}, row="3", item=0
                )
        assert fake.values() == []
    # The state of output A answered with the channel data of output B.
    for request, answer in (
        (b"\x11\x00", bytes((0x8F, 1)) + bytes(6)),
        (b"\x0f\x00", bytes((0x8F, 1)) + bytes(6)),
    ):
        fake = FakeDevice()
        actuator(fake)
        output(fake, 0, scenes={0: (3, 10)})
        fake.answers[5, request] = answer
        with pytest.raises(IbusError, match="another channel or item"):
            await found.read(bus(fake), "output", 0, item=0)
        if request == b"\x11\x00":
            with pytest.raises(IbusError):
                await found.run(
                    bus(fake), "output", "override_output", 0, {"value": 1.0}, item=0
                )
            with pytest.raises(IbusError):
                await found.run(
                    bus(fake), "output", "recall_scene", 0, {}, row="3", item=0
                )
        assert fake.values() == []
        assert not any(data == b"\x10\x00\x01" for _, _, data in fake.writes)


async def test_refusals_and_short_answers_are_errors() -> None:
    fake = FakeDevice()
    actuator(fake)
    output(fake, 0)
    fake.refused.add(b"\x32\x0b\x00\x00" + bytes(4))
    with pytest.raises(IbusError, match="refused"):
        await aas().run(bus(fake), "output", "restore_output", 0, {}, item=0)
    fake.answers[5, b"\x11\x00"] = b"\x91\x00"
    with pytest.raises(IbusError, match="did not answer"):
        await aas().read(bus(fake), "output", 0, item=0)


async def test_examples_are_consistent() -> None:
    await check_examples(examples())
