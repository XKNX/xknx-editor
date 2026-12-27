"""The requests of the ABB light controllers LR/S and of the light controller part of the DLR
against a controller that answers them."""

from __future__ import annotations

import math

import pytest

from packages.vendor.tests.ibus_dali_support import FakeGateway
from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR, dali, light
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.dali import DlrxDevice, from_percent, to_percent
from xknxeditor.vendor.ibus.light import (
    ACTIVE,
    DISABLED,
    ENABLED,
    FUNCTIONS,
    INACTIVE,
    NOT_AVAILABLE,
    OFF,
    ON,
    DaliLightController,
    LightController,
)
from xknxeditor.vendor.ibus.model import Device, IbusError, ParamValue, Table, Values

# Two bytes per element: the setpoints.
_SIZES = {(9, 220): 2, (9, 221): 2}
# What the vendor tool's simulation files give: functions per output (1 light controller,
# 0 switch/dim actuator, 2 slave, 3 staircase), brightness and sensor values.
_LRS4_FUNCTIONS = (1, 0, 2, 3)
_DLRA_FUNCTIONS = (1, 0, 2, 3, 2, 2, 2, 2)
_DLRX_BRIGHTNESS = (0, 20, 10, 17)


class FakeController:
    """Answers as a light controller: each property holds one element per output (or
    sensor) from element 1; a write replaces the elements it names. Object 5 is the DALI
    part."""

    def __init__(
        self,
        functions: tuple[int, ...],
        sensors: int,
        *,
        brightness: tuple[int, ...] = (),
        sensor_value: int = 0,
    ) -> None:
        outputs = len(functions)
        level = (*brightness, *(0,) * (outputs - len(brightness)))
        zeros = [b"\0"] * outputs
        self.properties: dict[tuple[int, int], list[bytes]] = {
            (6, 217): [bytes((f,)) for f in functions],
            (6, 212): list(zeros),
            (6, 214): [bytes((v,)) for v in level],
            (6, 216): [bytes((sensor_value,))] * sensors,
            (7, 20): list(zeros),
            (8, 20): list(zeros),
            (9, 20): list(zeros),
            (9, 220): [b"\0\0"] * outputs,
            (9, 221): [b"\0\0"] * outputs,
            (9, 222): list(zeros),
            (9, 225): list(zeros),
            (9, 228): list(zeros),
        }
        self.dali = FakeGateway(set(), object_index=5)
        self.reads: list[tuple[int, int, int, int]] = []
        self.writes: list[tuple[int, int, bytes, int, int]] = []
        self.refused: set[tuple[int, int]] = set()

    def set(
        self, object_index: int, property_id: int, output: int, data: bytes
    ) -> None:
        self.properties[(object_index, property_id)][output] = data

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        if object_index == 5:
            return await self.dali.read_property(
                object_index, property_id, count=count, start_index=start_index
            )
        self.reads.append((object_index, property_id, count, start_index))
        elements = self.properties.get((object_index, property_id))
        if elements is None:
            return b""
        return b"".join(elements[start_index - 1 : start_index - 1 + count])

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
        if object_index == 5:
            return await self.dali.write_property(
                object_index,
                property_id,
                data,
                count=count,
                start_index=start_index,
                verify=verify,
            )
        assert not verify
        key = (object_index, property_id)
        self.writes.append((object_index, property_id, data, count, start_index))
        if key in self.refused:
            return b""
        size = _SIZES.get(key, 1)
        assert len(data) == count * size
        elements = self.properties.setdefault(key, [b""] * 16)
        for index in range(count):
            elements[start_index - 1 + index] = data[index * size : (index + 1) * size]
        return data

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")


def _bus(fake: FakeController) -> Bus:
    return Bus(fake, interval=0)


def _lrs4() -> LightController:
    found = light.device(ABB, 0xA050, 0x12)
    assert isinstance(found, LightController)
    return found


def _dlr(number: int = 0xA071) -> DaliLightController:
    found = light.device(ABB, number, 0x14)
    assert isinstance(found, DaliLightController)
    return found


def _lrs4_fake() -> FakeController:
    return FakeController(_LRS4_FUNCTIONS, 4)


def _dlra_fake() -> FakeController:
    return FakeController(
        _DLRA_FUNCTIONS, 4, brightness=_DLRX_BRIGHTNESS, sensor_value=123
    )


@pytest.mark.parametrize(
    ("manufacturer", "number", "name", "kind", "outputs"),
    [
        (ABB, 0xA049, "LR/S 2.16.1", LightController, 2),
        (BUSCH_JAEGER, 0xA049, "LR/S 2.16.1", LightController, 2),
        (ABB, 0xA050, "LR/S 4.16.1", LightController, 4),
        (BUSCH_JAEGER, 0xA050, "LR/S 4.16.1", LightController, 4),
        (ABB, 0xA058, "DLR/S 8.16.1M", DaliLightController, 16),
        (BUSCH_JAEGER, 0xA058, "DLR/S 8.16.1M", DaliLightController, 16),
        (ABB, 0xA071, "DLR/A 4.8.1.1", DaliLightController, 8),
        (BUSCH_JAEGER, 0xA071, "DLR/A 4.8.1.1", DaliLightController, 8),
    ],
)
def test_devices(
    manufacturer: int, number: int, name: str, kind: type[Device], outputs: int
) -> None:
    found = light.device(manufacturer, number, 0x12)
    assert isinstance(found, kind) and found.product.name == name
    assert found.version == 0x12 and found.channels == ()
    item = found.page("output").item
    assert item is not None and len(item.choices) == outputs
    # The application number belongs to this module only.
    assert dali.device(manufacturer, number, 0x14) is None
    if isinstance(found, DaliLightController):
        # One light controller output per DALI group.
        assert found.features.groups == outputs and found.object_index == 5
        ecgs = found.page("dali").blocks[0]
        assert isinstance(ecgs, Table)
        (group,) = [c.edit for c in ecgs.columns if c.key == "group"]
        assert group is not None and len(group.choices) == outputs + 1


@pytest.mark.parametrize(
    ("manufacturer", "number"),
    [
        (0x00C5, 0xA050),  # another manufacturer's gateway with the same number
        (VIMAR, 0xA049),
        (0x0048, 0xA071),
        (ABB, 0xA0AB),
        (ABB, 0xA057),
        (ABB, 0x0000),
    ],
)
def test_other_applications(manufacturer: int, number: int) -> None:
    assert light.device(manufacturer, number, 0x14) is None


def _keys(device: Device, page: str) -> list[str]:
    found = device.page(page)
    return [a.key for a in found.actions] + [
        a.key
        for block in found.blocks
        if isinstance(block, Table)
        for a in (*block.actions, *((block.apply,) if block.apply else ()))
    ]


def test_examples_have_consistent_pages() -> None:
    examples = light.examples()
    assert [(d.product.name, d.version) for d in examples] == [
        ("LR/S 2.16.1", 0x12),
        ("LR/S 4.16.1", 0x12),
        ("DLR/S 8.16.1M", 0x14),
        ("DLR/A 4.8.1.1", 0x14),
    ]
    for device in examples:
        keys = [p.key for p in device.pages()]
        assert len(keys) == len(set(keys))
        for page in device.pages():
            for key in _keys(device, page.key):
                page.action(key)
                if isinstance(device, DlrxDevice) and page.key not in ("all", "output"):
                    handlers = device._handlers  # type: ignore[reportPrivateUsage]
                    assert key in handlers, (device.product.name, page.key, key)


def _outputs(device: Device) -> int:
    item = device.page("output").item
    assert item is not None
    return len(item.choices)


async def test_every_action_writes_once() -> None:
    for device in light.examples():
        functions = (1, *(0,) * (_outputs(device) - 1))
        for page in ("all", "output"):
            for key in _keys(device, page):
                fake = FakeController(functions, 2)
                if key != "enable_calibration":
                    fake.set(9, 228, 0, b"\1")
                bus = _bus(fake)
                if page == "output":
                    await device.run(bus, page, key, 0, {}, item=0)
                elif key == "set_brightness":
                    edits = {"0": {"brightness": 10}}
                    await device.run(bus, page, key, 0, {}, edits=edits)
                else:
                    await device.run(bus, page, key, 0, {}, row="0")
                assert len(fake.writes) == 1, (device.product.name, page, key)


def test_pages_follow_the_product() -> None:
    lrs = _lrs4()
    assert [p.key for p in lrs.pages()] == ["all", "output"]
    (table,) = lrs.page("all").blocks
    assert isinstance(table, Table)
    assert [c.key for c in table.columns] == [
        "function",
        "status",
        "brightness",
        "switch",
        "sensor",
    ]
    assert [a.key for a in table.actions] == [
        "switch_on",
        "switch_off",
        "activate_function",
        "deactivate_function",
    ]
    item = lrs.page("output").item
    assert item is not None
    assert [c.label for c in item.choices] == [
        "Output A",
        "Output B",
        "Output C",
        "Output D",
    ]
    dlrs = _dlr(0xA058)
    assert [p.key for p in dlrs.pages()] == [
        "dali",
        "general",
        "report",
        "all",
        "output",
    ]
    table = dlrs.page("all").blocks[0]
    assert isinstance(table, Table)
    assert [c.key for c in table.columns] == [
        "function",
        "staircase",
        "brightness",
        "switch",
        "sensor",
    ]
    assert [a.key for a in table.actions] == ["switch_on", "switch_off"]
    item = dlrs.page("output").item
    assert item is not None and item.choices[15].label == "Group 16"
    table = _dlr(0xA071).page("all").blocks[0]
    assert isinstance(table, Table)
    assert {"status", "staircase"} <= {c.key for c in table.columns}


async def test_lrs_overview() -> None:
    fake = _lrs4_fake()
    fake.set(6, 214, 1, b"\x80")
    fake.set(6, 216, 2, b"\xff")
    fake.set(7, 20, 3, b"\1")
    state = await _lrs4().read(_bus(fake), "all", 0)
    assert fake.reads == [
        (6, 217, 4, 1),
        (6, 214, 4, 1),
        (6, 216, 4, 1),
        (9, 20, 1, 1),
        (8, 20, 1, 3),
        (7, 20, 1, 4),
    ]
    rows = state.rows["outputs"]
    assert [(r.key, r.label) for r in rows] == [
        ("0", "A"),
        ("1", "B"),
        ("2", "C"),
        ("3", "D"),
    ]
    assert [r.cells["function"] for r in rows] == [
        FUNCTIONS[f] for f in _LRS4_FUNCTIONS
    ]
    assert [r.cells["status"] for r in rows] == [INACTIVE, None, INACTIVE, ACTIVE]
    assert rows[1].cells["brightness"] == 51 and rows[1].cells["switch"] == ON
    assert rows[0].cells["brightness"] == 0 and rows[0].cells["switch"] == OFF
    assert rows[2].cells["sensor"] == 100 and rows[0].cells["sensor"] == 0


async def test_dlr_overview() -> None:
    fake = _dlra_fake()
    fake.dali.properties = {203: b"Hall".ljust(40, b"\0"), 205: bytes(40)}
    fake.set(7, 20, 1, b"\2")
    fake.set(8, 20, 7, b"\1")
    state = await _dlr().read(_bus(fake), "all", 0)
    assert fake.reads[:4] == [
        (6, 217, 8, 1),
        (6, 214, 8, 1),
        (6, 216, 4, 1),
        (7, 20, 8, 1),
    ]
    # The state of each output's function, for every output with one.
    assert fake.reads[4:] == [
        (9, 20, 1, 1),
        (8, 20, 1, 3),
        (7, 20, 1, 4),
        (8, 20, 1, 5),
        (8, 20, 1, 6),
        (8, 20, 1, 7),
        (8, 20, 1, 8),
    ]
    rows = state.rows["outputs"]
    assert [r.label for r in rows] == ["Hall", "G2", "G3", "G4", "G5", "G6", "G7", "G8"]
    assert [r.cells["brightness"] for r in rows[:4]] == [0, 8, 4, 7]
    assert [r.cells["switch"] for r in rows[:2]] == [OFF, ON]
    assert [r.cells["sensor"] for r in rows] == [49] * 4 + [None] * 4
    assert rows[0].cells["staircase"] == INACTIVE
    assert rows[1].cells["staircase"] is None
    assert rows[7].cells["status"] == ACTIVE and rows[1].cells["status"] is None


async def test_dlrs_overview_reads_no_function_states() -> None:
    fake = FakeController((1, 0, 2, 3, *(0,) * 12), 8, brightness=_DLRX_BRIGHTNESS)
    state = await _dlr(0xA058).read(_bus(fake), "all", 0)
    assert fake.reads == [
        (6, 217, 16, 1),
        (6, 214, 16, 1),
        (6, 216, 8, 1),
        (7, 20, 16, 1),
    ]
    rows = state.rows["outputs"]
    assert len(rows) == 16 and "status" not in rows[0].cells
    assert rows[8].cells["sensor"] is None and rows[7].cells["sensor"] == 0


async def test_output_page() -> None:
    fake = _lrs4_fake()
    fake.set(6, 212, 0, b"\1")
    fake.set(6, 214, 0, b"\xff")
    fake.set(6, 216, 1, b"\x80")
    fake.set(9, 20, 0, b"\1")
    fake.set(9, 221, 0, b"\x80\0")
    fake.set(9, 220, 0, b"\xff\2")
    fake.set(9, 222, 0, b"\x66")
    fake.set(9, 225, 0, b"\x19")
    fake.set(9, 228, 0, b"\1")
    state = await _lrs4().read(_bus(fake), "output", 0, item=0)
    assert fake.reads == [
        (6, 217, 4, 1),
        (6, 212, 4, 1),
        (6, 214, 4, 1),
        (6, 216, 4, 1),
        (9, 20, 1, 1),
        (9, 221, 1, 1),
        (9, 220, 1, 1),
        (9, 222, 1, 1),
        (9, 225, 1, 1),
        (9, 228, 1, 1),
    ]
    assert state.values == {
        "switching": {"status": ON},
        "brightness": {"level": 100},
        "function": {"function": FUNCTIONS[1], "status": ACTIVE},
        "calibration": {"calibration": ENABLED},
        "controller": {
            "setpoint": 51,
            "calculated_setpoint": 40,
            "current_level": 100,
            "daylight_factor": 10,
        },
    }
    assert [(r.key, r.label, r.cells) for r in state.rows["sensors"]] == [
        ("0", 1, {"value": 0}),
        ("1", 2, {"value": 51}),
        ("2", 3, {"value": 0}),
        ("3", 4, {"value": 0}),
    ]
    blocks = _lrs4().page("output").blocks
    fields = {f.key for b in blocks if isinstance(b, Values) for f in b.fields}
    assert {k for block in state.values.values() for k in block} <= fields


async def test_output_without_function_and_absent_values() -> None:
    fake = _lrs4_fake()
    fake.set(9, 228, 1, b"\xff")
    del fake.properties[(9, 221)]
    state = await _lrs4().read(_bus(fake), "output", 0, item=1)
    assert (9, 20, 1, 2) not in fake.reads and (9, 228, 1, 2) in fake.reads
    assert state.values["function"] == {"function": FUNCTIONS[0], "status": None}
    assert state.values["calibration"] == {"calibration": NOT_AVAILABLE}
    assert state.values["controller"]["setpoint"] is None
    fake.set(9, 228, 1, b"\0")
    state = await _lrs4().read(_bus(fake), "output", 0, item=1)
    assert state.values["calibration"] == {"calibration": DISABLED}


async def test_an_answer_of_another_length_is_an_error() -> None:
    fake = _lrs4_fake()
    fake.properties[(6, 217)] = fake.properties[(6, 217)][:3]
    with pytest.raises(IbusError, match="3 bytes instead of 4"):
        await _lrs4().read(_bus(fake), "all", 0)
    fake = _lrs4_fake()
    fake.set(9, 221, 0, b"\x80")
    with pytest.raises(IbusError, match="property 221"):
        await _lrs4().read(_bus(fake), "output", 0)
    fake = _lrs4_fake()
    del fake.properties[(6, 217)]
    with pytest.raises(IbusError, match="no functions"):
        await _lrs4().read(_bus(fake), "output", 0)


@pytest.mark.parametrize(
    ("action", "args", "item", "written"),
    [
        ("switch_on", {}, 1, (6, 212, b"\1", 1, 2)),
        ("switch_off", {}, 3, (6, 212, b"\0", 1, 4)),
        ("set_brightness", {}, 0, (6, 214, b"\x7f", 1, 1)),
        ("set_brightness", {"brightness": 40}, 2, (6, 214, b"\x66", 1, 3)),
        ("dim", {}, 0, (6, 213, b"\x09", 1, 1)),
        ("dim", {"step": 0}, 1, (6, 213, b"\0", 1, 2)),
        ("dim", {"step": 1}, 1, (6, 213, b"\1", 1, 2)),
        ("activate_function", {}, 0, (9, 20, b"\1", 1, 1)),
        ("deactivate_function", {}, 2, (8, 20, b"\0", 1, 3)),
        ("activate_function", {}, 3, (7, 20, b"\1", 1, 4)),
        ("write_setpoint", {"setpoint": 40}, 0, (9, 221, b"\x66\0", 1, 1)),
        ("write_daylight_factor", {"factor": 100}, 0, (9, 225, b"\xff", 1, 1)),
    ],
)
async def test_output_actions(
    action: str, args: dict[str, ParamValue], item: int, written: tuple[object, ...]
) -> None:
    fake = _lrs4_fake()
    assert await _lrs4().run(_bus(fake), "output", action, 0, args, item=item) is None
    assert fake.writes == [written]


async def test_calibration() -> None:
    fake = _lrs4_fake()
    bus = _bus(fake)
    device = _lrs4()
    for action in ("disable_calibration", "artificial_light_calibration"):
        with pytest.raises(IbusError, match=r"not enabled|first"):
            await device.run(bus, "output", action, 0, {}, item=1)
    await device.run(bus, "output", "enable_calibration", 0, {}, item=1)
    assert fake.writes == [(9, 228, b"\1", 1, 2)]
    assert fake.reads[-1] == (9, 228, 1, 2)
    with pytest.raises(IbusError, match="enabled already"):
        await device.run(bus, "output", "enable_calibration", 0, {}, item=1)
    await device.run(bus, "output", "artificial_light_calibration", 0, {}, item=1)
    await device.run(bus, "output", "daylight_calibration", 0, {}, item=1)
    await device.run(bus, "output", "disable_calibration", 0, {}, item=1)
    assert fake.writes[1:] == [
        (9, 226, b"\1", 1, 2),
        (9, 227, b"\1", 1, 2),
        (9, 228, b"\0", 1, 2),
    ]
    fake.set(9, 228, 1, b"\xff")
    fake.writes.clear()
    with pytest.raises(IbusError, match="no light calibration"):
        await device.run(bus, "output", "enable_calibration", 0, {}, item=1)
    del fake.properties[(9, 228)]
    with pytest.raises(IbusError, match="no calibration state"):
        await device.run(bus, "output", "daylight_calibration", 0, {}, item=1)
    assert not fake.writes


async def test_function_actions_need_a_function() -> None:
    fake = _lrs4_fake()
    bus = _bus(fake)
    device = _lrs4()
    with pytest.raises(IbusError, match="no function to switch"):
        await device.run(bus, "output", "activate_function", 0, {}, item=1)
    with pytest.raises(IbusError, match="no function to switch"):
        await device.run(bus, "all", "deactivate_function", 0, {}, row="1")
    for action, args in (
        ("write_setpoint", {"setpoint": 10}),
        ("write_daylight_factor", {"factor": 10}),
    ):
        with pytest.raises(IbusError, match="not work as a light controller"):
            await device.run(bus, "output", action, 0, args, item=2)
    fake.set(6, 217, 2, b"\7")
    with pytest.raises(IbusError, match="unknown function 7"):
        await device.run(bus, "output", "activate_function", 0, {}, item=2)
    assert not fake.writes
    state = await device.read(bus, "all", 0)
    assert state.rows["outputs"][2].cells == {
        "function": None,
        "status": None,
        "brightness": 0,
        "switch": OFF,
        "sensor": 0,
    }


async def test_overview_actions() -> None:
    fake = _lrs4_fake()
    bus = _bus(fake)
    device = _lrs4()
    await device.run(bus, "all", "switch_on", 0, {}, row="2")
    await device.run(bus, "all", "activate_function", 0, {}, row="0")
    edits = {"3": {"brightness": 40}, "0": {"brightness": 100}}
    await device.run(bus, "all", "set_brightness", 0, {}, edits=edits)
    assert fake.writes == [
        (6, 212, b"\1", 1, 3),
        (9, 20, b"\1", 1, 1),
        (6, 214, b"\xff", 1, 1),
        (6, 214, b"\x66", 1, 4),
    ]


_NO_EDITS: dict[str, dict[str, ParamValue]] = {}


@pytest.mark.parametrize(
    ("page", "action", "args", "row", "edits", "item", "error"),
    [
        ("all", "switch_on", {}, "4", None, None, "Unknown output"),
        ("all", "switch_on", {}, "01", None, None, "Unknown output"),
        ("all", "switch_on", {}, None, None, None, "Unknown output"),
        ("all", "set_brightness", {}, None, _NO_EDITS, None, "No brightness"),
        ("all", "set_brightness", {}, None, {"4": {"brightness": 1}}, None, "output"),
        (
            "all",
            "set_brightness",
            {},
            None,
            {"0": {"brightness": 101}},
            None,
            "between",
        ),
        ("all", "set_brightness", {}, None, {"0": {"function": 1}}, None, "cannot be"),
        ("all", "set_brightness", {}, "0", _NO_EDITS, None, "does not run on a row"),
        ("all", "switch_on", {}, "0", {"0": {}}, None, "changed cells"),
        ("output", "switch_on", {}, "0", None, None, "does not run on a row"),
        ("output", "switch_on", {}, None, None, 4, "must be one of"),
        ("output", "set_brightness", {"brightness": 101}, None, None, 0, "between"),
        ("output", "dim", {"step": 16}, None, None, 0, "must be one of"),
        ("output", "write_setpoint", {"setpoint": -1}, None, None, 0, "between"),
        ("output", "write_setpoint", {"value": 1}, None, None, 0, "Unknown argument"),
        ("output", "reset", {}, None, None, 0, "Unknown action"),
        ("dali", "switch_on", {}, None, None, None, "Unknown page"),
        ("all", "switch_on", {}, "0", None, 0, "not about one output"),
        ("all", "set_brightness", {}, None, {"0": {"brightness": 1}}, 0, "about one"),
    ],
)
async def test_arguments_are_checked_before_any_request(
    page: str,
    action: str,
    args: dict[str, ParamValue],
    row: str | None,
    edits: dict[str, dict[str, ParamValue]] | None,
    item: int | None,
    error: str,
) -> None:
    fake = _lrs4_fake()
    with pytest.raises(ValueError, match=error):
        await _lrs4().run(
            _bus(fake), page, action, 0, args, row=row, edits=edits, item=item
        )
    assert not fake.reads and not fake.writes


async def test_channel_and_item_are_checked() -> None:
    fake = _lrs4_fake()
    with pytest.raises(ValueError, match="Unknown channel"):
        await _lrs4().read(_bus(fake), "all", 1)
    with pytest.raises(ValueError, match="Unknown channel"):
        await _dlr().run(_bus(fake), "output", "switch_on", 1, {}, item=0)
    with pytest.raises(ValueError, match="must be one of"):
        await _dlr().read(_bus(fake), "output", 0, item=8)
    with pytest.raises(ValueError, match="not about one output"):
        await _lrs4().read(_bus(fake), "all", 0, item=0)
    assert not fake.reads and not fake.writes


async def test_a_refused_write_is_an_error() -> None:
    fake = _lrs4_fake()
    fake.refused.add((6, 212))
    with pytest.raises(IbusError, match="refused"):
        await _lrs4().run(_bus(fake), "output", "switch_on", 0, {}, item=0)


async def test_dlr_output_page_and_actions() -> None:
    fake = _dlra_fake()
    device = _dlr()
    bus = _bus(fake)
    state = await device.read(bus, "output", 0, item=7)
    assert fake.reads[:5] == [
        (6, 217, 8, 1),
        (6, 212, 8, 1),
        (6, 214, 8, 1),
        (6, 216, 4, 1),
        (8, 20, 1, 8),
    ]
    assert state.values["function"] == {"function": FUNCTIONS[2], "status": INACTIVE}
    assert [r.cells["value"] for r in state.rows["sensors"]] == [49] * 4
    await device.run(bus, "output", "deactivate_function", 0, {}, item=7)
    await device.run(bus, "all", "switch_off", 0, {}, row="7")
    assert fake.writes == [(8, 20, b"\0", 1, 8), (6, 212, b"\0", 1, 8)]


async def test_dlr_dali_pages_are_the_dali_part() -> None:
    fake = _dlra_fake()
    fake.dali.ecgs = {0, 1}
    fake.dali.properties = {220: b"\0"}
    device = _dlr()
    bus = _bus(fake)
    general = await device.read(bus, "general", 0)
    assert general.values["gateway"] == {"automatic_addressing": False}
    await device.run(bus, "dali", "identify_ecg", 0, {}, row="1")
    assert bytes((9, 173, 0, 0, 0, 133, 0, 1, 255)) in fake.dali.writes
    assert not fake.reads and not fake.writes
    with pytest.raises(ValueError, match="Unknown page"):
        await device.read(bus, "overview", 0)


def test_percent_conversions_are_the_tools() -> None:
    for percent in range(101):
        assert from_percent(percent) == math.floor(255.0 * (percent / 100.0))
    for value in range(256):
        expected = 100 if value == 255 else min(99, math.ceil(100.0 * value / 255.0))
        assert to_percent(value) == expected
