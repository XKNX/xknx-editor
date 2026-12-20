"""The diagnosis reads of the ABB power supplies SV/S against a device that answers them."""

from __future__ import annotations

import struct

import pytest

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER, VIMAR
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import Device, Values
from xknxeditor.vendor.ibus.svs import PowerSupply, device, examples


def _float(value: float) -> bytes:
    return struct.pack(">f", value)


class FakePowerSupply:
    """Answers property reads of object 5 as the SV/S does."""

    def __init__(self) -> None:
        self.properties: dict[int, bytes] = {
            201: _float(29.876),
            202: _float(0.3149),
            203: _float(0.12),
            204: _float(0.4349),
            208: (7200 + 59).to_bytes(4) + (100 * 3600 + 3599).to_bytes(4),
            209: (300).to_bytes(2),
            210: bytes((0x04,)),
        }
        self.reads: list[tuple[int, int, int, int]] = []

    async def read_property(
        self,
        object_index: int,
        property_id: int,
        *,
        count: int = 1,
        start_index: int = 1,
    ) -> bytes:
        self.reads.append((object_index, property_id, count, start_index))
        return self.properties.get(property_id, b"")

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
        raise AssertionError("the SV/S is only read")

    async def invoke_function_property(
        self, object_index: int, property_id: int, data: bytes
    ) -> bytes:
        raise AssertionError("no function property")


def _supply(number: int) -> PowerSupply:
    found = device(ABB, number, 0x10)
    assert isinstance(found, PowerSupply)
    return found


@pytest.mark.parametrize(
    ("manufacturer", "number", "name", "auxiliary"),
    [
        (ABB, 0xA084, "SV/S 30.640.5.1", True),
        (BUSCH_JAEGER, 0xA084, "SV/S 30.640.5.1", True),
        (ABB, 0xA085, "SV/S 30.320.2.1", False),
        (BUSCH_JAEGER, 0xA085, "SV/S 30.320.2.1", False),
    ],
)
def test_applications(
    manufacturer: int, number: int, name: str, auxiliary: bool
) -> None:
    found = device(manufacturer, number, 0x11)
    assert isinstance(found, PowerSupply)
    assert found.product.name == name and found.channels == ()
    assert found.auxiliary is auxiliary and found.version == 0x11


@pytest.mark.parametrize(
    ("manufacturer", "number"), [(VIMAR, 0xA084), (0x0048, 0xA085), (ABB, 0xA086)]
)
def test_other_applications(manufacturer: int, number: int) -> None:
    assert device(manufacturer, number, 0x10) is None


async def test_the_640_ma_supply_reads_every_value() -> None:
    fake = FakePowerSupply()
    state = await _supply(0xA084).read(Bus(fake, interval=0), "status", 0)
    assert state.values["status"] == {
        "bus_voltage": 29.88,
        "bus_current": 0.31,
        "operating_hours_since_start_up": 2,
        "operating_hours": 100,
        "start_ups": 300,
        "supply_voltage_ok": True,
        "overload": False,
        "current_exceeded": False,
        "current_i2": 0.12,
        "total_current": 0.43,
    }
    assert fake.reads == [
        (5, 201, 1, 1),
        (5, 202, 1, 1),
        (5, 208, 2, 1),
        (5, 209, 1, 1),
        (5, 210, 1, 1),
        (5, 203, 1, 1),
        (5, 204, 1, 1),
    ]


async def test_the_320_ma_supply_reads_no_second_current() -> None:
    fake = FakePowerSupply()
    fake.properties[210] = bytes((0x03,))
    state = await _supply(0xA085).read(Bus(fake, interval=0), "status", 0)
    values = state.values["status"]
    assert "current_i2" not in values and "total_current" not in values
    assert values["supply_voltage_ok"] is False
    assert values["overload"] is True and values["current_exceeded"] is True
    assert {r[1] for r in fake.reads} == {201, 202, 208, 209, 210}


async def test_answers_of_another_length_are_no_values() -> None:
    fake = FakePowerSupply()
    fake.properties = {201: b"\x01\x02", 208: bytes(4), 209: b"\x01", 210: b""}
    state = await _supply(0xA084).read(Bus(fake, interval=0), "status", 0)
    assert set(state.values["status"].values()) == {None}


def test_the_labels_name_the_currents_of_each_supply() -> None:
    labels = {
        number: {
            f.key: f.label
            for block in _supply(number).page("status").blocks
            if isinstance(block, Values)
            for f in block.fields
        }
        for number in (0xA084, 0xA085)
    }
    assert labels[0xA084]["bus_current"] == "Bus Current I1"
    assert labels[0xA085]["bus_current"] == "Bus Current I"
    assert labels[0xA084]["current_exceeded"].startswith("Total Current")
    assert "current_i2" not in labels[0xA085]


async def test_the_page_has_no_actions_and_no_channels() -> None:
    supply = _supply(0xA084)
    bus = Bus(FakePowerSupply(), interval=0)
    with pytest.raises(ValueError, match="Unknown action"):
        await supply.run(bus, "status", "reset", 0, {})
    with pytest.raises(ValueError, match="channel"):
        await supply.read(bus, "status", 1)
    with pytest.raises(ValueError, match="Unknown page"):
        await supply.read(bus, "diagnosis", 0)


@pytest.mark.parametrize("example", examples(), ids=lambda d: d.product.name)
async def test_examples_read_every_page(example: Device) -> None:
    bus = Bus(FakePowerSupply(), interval=0)
    for page in example.pages():
        assert not page.actions
        state = await example.read(bus, page.key, 0)
        for block in page.blocks:
            assert isinstance(block, Values)
            assert set(state.values[block.key]) == {f.key for f in block.fields}
