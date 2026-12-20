"""The reads and writes of the ABB SE/S and EM/S against a device that answers them."""

from __future__ import annotations

import struct

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import Device, IbusError, Label, Table
from xknxeditor.vendor.ibus.ses import EnergyMeter, device, examples

_ON, _OFF = bytes((1, 0, 0, 0)), bytes(4)


def _float(value: float) -> bytes:
    return struct.pack(">f", value)


def _wh(value: int) -> bytes:
    return value.to_bytes(4, signed=True)


def _record(intermediate: bool, start: int, stop: int) -> bytes:
    return bytes((int(intermediate), stop << 4 | start)) + bytes(8)


class FakeMeter:
    """Answers property 206 as the SE/S does: four-byte elements per object, element =
    start index; property 220 holds the meter configuration (total, A, B, C)."""

    def __init__(self) -> None:
        self.configuration = (
            _record(True, 1, 1)
            + _record(True, 2, 2)
            + _record(True, 1, 3)
            + _record(True, 1, 4)
        )
        self.elements: dict[tuple[int, int], bytes] = {}
        self.writes: list[tuple[int, int, bytes, int]] = []
        self.refused: set[tuple[int, int]] = set()
        self.failing: set[tuple[int, int]] = set()

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        if property_id == 220:
            assert (object_index, count, start_index) == (5, 4, 1)
            return self.configuration
        assert property_id == 206 and count == 1
        return self.elements.get((object_index, start_index), b"")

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
        assert (property_id, count, len(data), verify) == (206, 1, 4, False)
        self.writes.append((object_index, property_id, data, start_index))
        target = (object_index, start_index)
        if target in self.failing:
            raise OSError(f"no confirmation of {data.hex()} to element {start_index}")
        if target in self.refused:
            return b""
        self.elements[target] = data
        if object_index in (7, 8, 9) and start_index == 1:
            self.elements[(object_index, 2)] = data
        if target == (5, 13) and self.elements.get((5, 12)) == _ON:
            for key in [(5, 32), (7, 15), (8, 15), (9, 15)]:
                self.elements[key] = bytes(4)
        return data


def _meter(number: int = 0xA072, version: int = 0x12) -> EnergyMeter:
    found = device(ABB, number, version)
    assert isinstance(found, EnergyMeter)
    return found


@pytest.mark.parametrize(
    ("manufacturer", "number", "name", "switches"),
    [
        (ABB, 0xA072, "SE/S 3.16.1", True),
        (BUSCH_JAEGER, 0xA072, "SE/S 3.16.1", True),
        (ABB, 0xA07E, "EM/S 3.16.1", False),
        (BUSCH_JAEGER, 0xA07E, "EM/S 3.16.1", False),
    ],
)
def test_applications(
    manufacturer: int, number: int, name: str, switches: bool
) -> None:
    found = device(manufacturer, number, 0x12)
    assert isinstance(found, EnergyMeter)
    assert found.product.name == name and found.channels == ()
    assert found.switches is switches


@pytest.mark.parametrize(
    ("manufacturer", "number"), [(VIMAR, 0xA072), (0x0048, 0xA07E), (ABB, 0xA073)]
)
def test_other_applications(manufacturer: int, number: int) -> None:
    assert device(manufacturer, number, 0x12) is None


async def test_the_se_s_needs_version_1_2() -> None:
    fake = FakeMeter()
    bus = Bus(fake, interval=0)
    old = _meter(version=0x10)
    with pytest.raises(IbusError, match=r"1\.0 is not supported.*1\.2"):
        await old.read(bus, "values", 0)
    with pytest.raises(IbusError, match="not supported"):
        await old.run(bus, "metering", "reset_meters", 0, {})
    assert not fake.writes
    state = await _meter(0xA07E, 0x10).read(bus, "status", 0)
    assert "switches" not in state.rows


async def test_metering_reads_each_meter_as_configured() -> None:
    fake = FakeMeter()
    fake.configuration = (
        _record(True, 1, 3)
        + _record(True, 2, 4)
        + _record(False, 1, 1)
        + _record(True, 2, 2)
    )
    fake.elements = {
        (5, 32): _wh(1_234_567),
        (5, 33): _wh(1500),
        (5, 34): _ON,
        (5, 36): _wh(2500),
        (7, 15): _wh(-20),
        (7, 16): _wh(10),
        (7, 17): _OFF,
        (7, 18): bytes((3 << 5 | 7, 30, 0, 0)),
        (7, 19): bytes((1, 44, 0, 0)),
        (8, 15): _wh(5),
        (9, 15): _wh(7),
        (9, 16): _wh(0),
        (9, 17): _ON,
        (9, 18): bytes((22, 5, 0, 0)),
        (9, 19): bytes((7 << 5 | 23, 59, 0, 0)),
    }
    state = await _meter().read(Bus(fake, interval=0), "metering", 0)
    rows = {row.key: row for row in state.rows["meters"]}
    assert [row.key for row in state.rows["meters"]] == ["total", "a", "b", "c"]
    assert rows["total"].label == Label("Total")
    assert rows["total"].cells == {
        "meter": 1234.567,
        "intermediate": 1.5,
        "started": True,
        "start": Label("1-bit object"),
        "stop": Label("Limit"),
        "limit": 2.5,
    }
    assert rows["a"].cells == {
        "meter": -0.02,
        "intermediate": 0.01,
        "started": False,
        "start": Label("Time"),
        "start_day": Label("Wednesday"),
        "start_time": "07:30",
        "stop": Label("Duration"),
        "duration": 300,
    }
    assert rows["b"].cells == {"meter": 0.005}
    assert rows["c"].cells["start_day"] == Label("Every day")
    assert rows["c"].cells["stop_day"] == Label("Sunday")
    assert rows["c"].cells["stop_time"] == "23:59"
    assert (state.rows["switches"][0].key, state.rows["switches"][0].cells) == (
        "a",
        {"on": None},
    )


async def test_metering_needs_the_meter_configuration() -> None:
    fake = FakeMeter()
    fake.configuration = bytes(30)
    with pytest.raises(IbusError, match="meter configuration"):
        await _meter().read(Bus(fake, interval=0), "metering", 0)


async def test_values_are_rounded_as_the_tool_shows_them() -> None:
    fake = FakeMeter()
    fake.elements = {
        (5, 38): _float(1234.5678),
        (5, 45): _float(50.0149),
        (7, 23): _float(-12.4),
        (7, 30): _float(1.23456),
        (7, 37): _float(229.87654),
        (7, 44): _float(300.4),
        (7, 46): _float(0.98765),
        (7, 47): _float(1.4142),
        (8, 23): b"\x01",
        (9, 46): bytes((0xFF, 0xFF, 0, 0)),
        (9, 47): bytes((0xFF, 0xFF, 0, 0)),
        (9, 23): _float(float("inf")),
    }
    state = await _meter(0xA07E).read(Bus(fake, interval=0), "values", 0)
    assert state.values["device"] == {
        "active_power_total": 1234.568,
        "frequency": 50.01,
    }
    a, b, c = state.rows["outputs"]
    assert a.cells == {
        "active_power": -12,
        "current": 1.235,
        "voltage": 229.877,
        "apparent_power": 300,
        "power_factor": 0.988,
        "crest_factor": 1.414,
    }
    assert set(b.cells.values()) == {None}
    # Not a number and infinity are no measurement.
    assert c.cells["power_factor"] is None and c.cells["crest_factor"] is None
    assert c.cells["active_power"] is None
    assert "switches" not in state.rows


async def test_status_bits_of_the_se_s_and_the_em_s() -> None:
    fake = FakeMeter()
    fake.elements = {
        (5, 10): _ON,
        (5, 52): bytes((1, 0, 0, 1)),
        (7, 3): bytes((0x29, 0, 0, 0)),
        (8, 3): bytes((0x20, 0, 0, 0)),
        (7, 2): _ON,
        (8, 2): _OFF,
    }
    bus = Bus(fake, interval=0)
    ses = await _meter().read(bus, "status", 0)
    assert ses.values["device"] == {
        "microcontroller_active": True,
        "frequency_error": False,
    }
    a, b, c = ses.rows["status_bytes"]
    assert a.cells == {
        "safety_priority_1": True,
        "safety_priority_2": False,
        "safety_priority_3": False,
        "forced_operation": True,
        "function_time": False,
        "active_power_negative": True,
    }
    assert b.cells["active_power_negative"] is True and c.cells == {}
    assert [r.cells["on"] for r in ses.rows["switches"]] == [True, False, None]
    ems = await _meter(0xA07E).read(bus, "status", 0)
    assert [r.cells for r in ems.rows["status_bytes"]] == [
        {"active_power_negative": True},
        {"active_power_negative": True},
        {},
    ]


@pytest.mark.parametrize(
    ("row", "action", "written"),
    [
        ("total", "start_metering", (5, 35)),
        ("total", "stop_metering", (5, 36)),
        ("b", "start_metering", (8, 18)),
        ("c", "start_metering", (9, 18)),
    ],
)
async def test_meter_actions_write_the_1_bit_object(
    row: str, action: str, written: tuple[int, int]
) -> None:
    fake = FakeMeter()
    bus = Bus(fake, interval=0)
    assert await _meter().run(bus, "metering", action, 0, {}, row=row) is None
    obj, element = written
    assert fake.writes == [(obj, 206, _ON, element)]


@pytest.mark.parametrize(
    ("row", "action", "message"),
    [
        ("a", "start_metering", "does not start by 1-bit object"),
        ("a", "stop_metering", "does not stop by 1-bit object"),
        ("b", "stop_metering", "does not stop by 1-bit object"),
        ("c", "stop_metering", "does not stop by 1-bit object"),
    ],
)
async def test_meter_actions_need_their_start_or_stop_type(
    row: str, action: str, message: str
) -> None:
    fake = FakeMeter()
    with pytest.raises(IbusError, match=message):
        await _meter().run(Bus(fake, interval=0), "metering", action, 0, {}, row=row)
    assert not fake.writes


@pytest.mark.parametrize(
    "action",
    ["write_start_time", "write_stop_time", "write_stop_limit", "write_stop_duration"],
)
async def test_start_and_stop_settings_are_only_read(action: str) -> None:
    fake = FakeMeter()
    with pytest.raises(ValueError, match="Unknown action"):
        await _meter().run(Bus(fake, interval=0), "metering", action, 0, {}, row="a")
    assert not fake.writes


async def test_the_stop_button_follows_the_stop_type_not_the_start_type() -> None:
    fake = FakeMeter()
    fake.configuration = bytes(10) + _record(True, 2, 1) + bytes(20)
    await _meter().run(
        Bus(fake, interval=0), "metering", "stop_metering", 0, {}, row="a"
    )
    assert fake.writes == [(7, 206, _ON, 19)]


async def test_meter_actions_need_the_intermediate_meter() -> None:
    fake = FakeMeter()
    fake.configuration = _record(False, 1, 1) + bytes(30)
    with pytest.raises(IbusError, match="intermediate meter is not enabled"):
        await _meter().run(
            Bus(fake, interval=0), "metering", "start_metering", 0, {}, row="total"
        )


@pytest.mark.parametrize("row", [None, "d", "A", "", "0"])
async def test_meter_and_switch_rows_are_checked_first(row: str | None) -> None:
    fake = FakeMeter()
    bus = Bus(fake, interval=0)
    with pytest.raises(ValueError, match="Unknown meter"):
        await _meter().run(bus, "metering", "start_metering", 0, {}, row=row)
    with pytest.raises(ValueError, match="Unknown output"):
        await _meter().run(bus, "values", "switch_on", 0, {}, row=row)
    with pytest.raises(ValueError, match="Unknown output"):
        await _meter().run(bus, "values", "switch_off", 0, {}, row="total")
    assert not fake.writes


async def test_switching_writes_element_1_and_reads_element_2() -> None:
    fake = FakeMeter()
    meter = _meter()
    bus = Bus(fake, interval=0)
    await meter.run(bus, "status", "switch_on", 0, {}, row="b")
    await meter.run(bus, "metering", "switch_off", 0, {}, row="c")
    assert fake.writes == [(8, 206, _ON, 1), (9, 206, _OFF, 1)]
    state = await meter.read(bus, "values", 0)
    assert [r.cells["on"] for r in state.rows["switches"]] == [None, True, False]
    with pytest.raises(ValueError, match="Unknown action"):
        await _meter(0xA07E).run(bus, "values", "switch_on", 0, {}, row="a")


async def test_reset_enables_resets_and_disables() -> None:
    fake = FakeMeter()
    fake.elements[(7, 15)] = _wh(999)
    meter = _meter(0xA07E)
    bus = Bus(fake, interval=0)
    assert await meter.run(bus, "values", "reset_meters", 0, {}) is None
    assert fake.writes == [(5, 206, _ON, 12), (5, 206, _ON, 13), (5, 206, _OFF, 12)]
    assert fake.elements[(7, 15)] == bytes(4)
    action = meter.page("status").action("reset_meters")[0]
    assert action.changes and action.confirm


@pytest.mark.parametrize("element", [12, 13])
async def test_a_lost_confirmation_still_disables_the_reset_and_keeps_the_error(
    element: int,
) -> None:
    fake = FakeMeter()
    # Of element 12 the enable and the disable are lost.
    fake.failing.add((5, element))
    with pytest.raises(IbusError) as raised:
        await _meter().run(Bus(fake, interval=0), "metering", "reset_meters", 0, {})
    cause = raised.value.__cause__
    assert isinstance(cause, OSError)
    assert str(cause) == f"no confirmation of 01000000 to element {element}"
    assert fake.writes[-1] == (5, 206, _OFF, 12)
    assert len(fake.writes) == (2 if element == 12 else 3)


async def test_a_refused_reset_disables_the_reset_again() -> None:
    fake = FakeMeter()
    fake.refused.add((5, 13))
    with pytest.raises(IbusError, match="refused") as raised:
        await _meter().run(Bus(fake, interval=0), "metering", "reset_meters", 0, {})
    assert raised.value.__cause__ is None
    assert fake.writes[-1] == (5, 206, _OFF, 12)


async def test_a_refused_write_is_an_error() -> None:
    fake = FakeMeter()
    fake.refused = {(7, 1)}
    with pytest.raises(IbusError, match="refused"):
        await _meter().run(Bus(fake, interval=0), "values", "switch_on", 0, {}, row="a")


@pytest.mark.parametrize("example", examples(), ids=lambda d: d.product.name)
async def test_examples_read_every_page_and_run_every_action(example: Device) -> None:
    for page in example.pages():
        fake = FakeMeter()
        bus = Bus(fake, interval=0)
        state = await example.read(bus, page.key, 0)
        for block in page.blocks:
            if isinstance(block, Table):
                assert block.key in state.rows
            else:
                assert block.key in state.values
        for action in page.actions:
            assert page.action(action.key) == (action, None)
            await example.run(bus, page.key, action.key, 0, action.check({}))
        for block in page.blocks:
            if not isinstance(block, Table):
                continue
            assert block.apply is None
            for action in block.actions:
                assert page.action(action.key) == (action, block)
                done = 0
                for row in state.rows[block.key]:
                    try:
                        await example.run(
                            bus, page.key, action.key, 0, action.check({}), row=row.key
                        )
                    except IbusError:
                        continue
                    done += 1
                assert done
