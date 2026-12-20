"""ABB Power Supplies with Diagnosis SV/S 30.640.5.1 and SV/S 30.320.2.1.

The diagnosis values are plain properties of the device object 5, read one by one. Voltages
and currents are big endian IEEE floats, the operating times two big endian 32-bit counters of
seconds.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping

from xknxeditor.vendor.ibus import ABB, BUSCH_JAEGER
from xknxeditor.vendor.ibus.bus import Bus
from xknxeditor.vendor.ibus.model import (
    Device,
    Edits,
    Field,
    Page,
    PageState,
    ParamValue,
    Product,
    Value,
    Values,
)

OBJECT_INDEX = 5

_BUS_VOLTAGE, _BUS_CURRENT, _CURRENT_I2, _TOTAL_CURRENT = 201, 202, 203, 204
_OPERATING_TIME, _START_UPS, _STATUS = 208, 209, 210

_OVERLOAD, _CURRENT_EXCEEDED, _SUPPLY_VOLTAGE_OK = 0x01, 0x02, 0x04


def _float(answer: bytes) -> float | None:
    if len(answer) != 4:
        return None
    return round(struct.unpack(">f", answer)[0], 2)


def _hours(seconds: bytes) -> int:
    return int.from_bytes(seconds) // 3600


class PowerSupply(Device):
    """An SV/S; the 640 mA version also measures the current of its output without choke."""

    def __init__(self, product: Product, version: int, *, auxiliary: bool) -> None:
        super().__init__(product, version)
        self.auxiliary = auxiliary
        self._page = Page(
            "status",
            "Status",
            (
                Values(
                    "status",
                    "Device Status",
                    (
                        Field("supply_voltage_ok", "Supply Voltage Us OK"),
                        Field("overload", "Overload I > Imax"),
                        Field(
                            "current_exceeded",
                            "Total Current I > Nominal Current In"
                            if auxiliary
                            else "Bus Current > Nominal Current In",
                        ),
                        Field("bus_voltage", "Bus Voltage Un", "V"),
                        Field(
                            "bus_current",
                            "Bus Current I1" if auxiliary else "Bus Current I",
                            "A",
                        ),
                        *(
                            (
                                Field(
                                    "current_i2",
                                    "Current I2 (Voltage Output Without Choke)",
                                    "A",
                                ),
                                Field(
                                    "total_current", "Total Current I = I1 + I2", "A"
                                ),
                            )
                            if auxiliary
                            else ()
                        ),
                        Field("operating_hours", "Operating Hours", "h"),
                        Field(
                            "operating_hours_since_start_up",
                            "Operating Hours Since Last Start-Up",
                            "h",
                        ),
                        Field("start_ups", "Number of Start-Ups"),
                    ),
                ),
            ),
        )

    def pages(self) -> tuple[Page, ...]:
        return (self._page,)

    async def read(
        self, bus: Bus, page: str, channel: int, *, item: ParamValue | None = None
    ) -> PageState:
        self.page(page)
        self.check_channel(channel)
        values: dict[str, Value] = {}
        values["bus_voltage"] = _float(await bus.read(OBJECT_INDEX, _BUS_VOLTAGE))
        values["bus_current"] = _float(await bus.read(OBJECT_INDEX, _BUS_CURRENT))
        times = await bus.read(OBJECT_INDEX, _OPERATING_TIME, count=2)
        if len(times) == 8:
            values["operating_hours_since_start_up"] = _hours(times[:4])
            values["operating_hours"] = _hours(times[4:])
        else:
            values["operating_hours_since_start_up"] = values["operating_hours"] = None
        start_ups = await bus.read(OBJECT_INDEX, _START_UPS)
        values["start_ups"] = int.from_bytes(start_ups) if len(start_ups) == 2 else None
        status = await bus.read(OBJECT_INDEX, _STATUS)
        if len(status) == 1:
            values["supply_voltage_ok"] = bool(status[0] & _SUPPLY_VOLTAGE_OK)
            values["overload"] = bool(status[0] & _OVERLOAD)
            values["current_exceeded"] = bool(status[0] & _CURRENT_EXCEEDED)
        else:
            values |= dict.fromkeys(
                ("supply_voltage_ok", "overload", "current_exceeded"), None
            )
        if self.auxiliary:
            values["current_i2"] = _float(await bus.read(OBJECT_INDEX, _CURRENT_I2))
            values["total_current"] = _float(
                await bus.read(OBJECT_INDEX, _TOTAL_CURRENT)
            )
        return PageState(values={"status": values})

    async def run(
        self,
        bus: Bus,
        page: str,
        action: str,
        channel: int,
        args: Mapping[str, ParamValue],
        *,
        row: str | None = None,
        edits: Edits | None = None,
        item: ParamValue | None = None,
    ) -> PageState | None:
        self.page(page).action(action)
        return None


_PRODUCTS = {
    0xA084: (Product("SV/S 30.640.5.1"), True),
    0xA085: (Product("SV/S 30.320.2.1"), False),
}


def device(manufacturer: int, number: int, version: int) -> Device | None:
    """The SV/S power supplies of ABB and Busch-Jaeger (6180/19, 6180/18)."""
    known = _PRODUCTS.get(number)
    if known is None or manufacturer not in (ABB, BUSCH_JAEGER):
        return None
    product, auxiliary = known
    return PowerSupply(product, version, auxiliary=auxiliary)


def examples() -> tuple[Device, ...]:
    """Both power supplies, for the labels and the tests."""
    return tuple(
        found
        for number in _PRODUCTS
        if (found := device(ABB, number, 0x10)) is not None
    )
