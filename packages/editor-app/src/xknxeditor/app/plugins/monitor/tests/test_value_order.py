"""What the values of a table are sorted by, and how a table learns that there are new ones."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pytest
from xknx.dpt import DPT2ByteSigned, DPTArray, DPTBinary, DPTString, DPTTemperature

from xknxeditor.app.dpt_formats import NumberFormat
from xknxeditor.app.plugins.connection.service import ConnectionService, LinkInfo
from xknxeditor.app.plugins.monitor.formatting import value_order
from xknxeditor.app.plugins.monitor.service import MonitorService

# Writes of 1 and 0 to 3/0/32.
_ON = bytes.fromhex("2900BCE0102F1820010081")
_OFF = bytes.fromhex("2900BCE0102F1820010080")

_PERCENT = {"DPST-5-1": NumberFormat("%", 100 / 255)}


@pytest.mark.parametrize(
    ("token", "formats", "ascending"),
    [
        (
            "DPST-9-1",
            {},
            [DPTTemperature.to_knx(value) for value in (-20, -1, 0, 9.5, 21, 100)],
        ),
        ("DPT-9", {}, [DPTTemperature.to_knx(value) for value in (-5, 5, 20)]),
        ("DPST-7-1", {}, [DPTArray((0, 9)), DPTArray((0, 80)), DPTArray((1, 0))]),
        ("DPST-8-1", {}, [DPT2ByteSigned.to_knx(value) for value in (-300, -2, 7)]),
        # Rounded to the same percentage by xknx.
        ("DPST-5-1", {}, [DPTArray((value,)) for value in (0, 126, 127, 128, 255)]),
        ("DPST-5-1", _PERCENT, [DPTArray((value,)) for value in (0, 127, 128, 255)]),
        ("DPST-1-1", {}, [DPTBinary(0), DPTBinary(1)]),
        # 31 December 1999, 1 February 2025, 2 January 2026.
        (
            "DPST-11-1",
            {},
            [DPTArray((31, 12, 99)), DPTArray((1, 2, 25)), DPTArray((2, 1, 26))],
        ),
        ("DPST-16-0", {}, [DPTString.to_knx(f"Room {n}") for n in (2, 10, 100)]),
    ],
)
def test_values_of_one_type_are_ordered_by_what_they_are(
    token: str, formats: dict[str, Any], ascending: list[Any]
) -> None:
    orders = [value_order(payload, token, formats) for payload in ascending]
    assert orders == sorted(orders)
    assert len(set(orders)) == len(orders)


def test_a_signed_value_of_a_type_xknx_does_not_know() -> None:
    formats: dict[str, Any] = {"DPST-8-999": NumberFormat("x", 0.5, True, 16)}
    low, high = DPTArray((0xFF, 0xFE)), DPTArray((0, 1))
    assert value_order(low, "DPST-8-999", formats) < value_order(
        high, "DPST-8-999", formats
    )


def test_types_stand_together_and_raw_octets_come_last() -> None:
    warm, on = DPTTemperature.to_knx(21), DPTBinary(1)
    orders = [
        value_order(on, "DPST-1-1", {}),
        value_order(warm, "DPT-9", {}),
        value_order(warm, "DPST-9-1", {}),
        # A wrong length, no type and no value: raw octets.
        value_order(DPTBinary(0), "DPST-9-1", {}),
        value_order(DPTArray((1, 2)), None, {}),
        value_order(DPTArray((255, 255)), "", {}),
    ]
    assert orders == sorted(orders)


def test_a_value_that_is_not_a_number_can_be_compared() -> None:
    orders = [
        value_order(DPTArray(octets), "DPST-14-0", {})
        for octets in ((0x7F, 0xC0, 0, 0), (0x3F, 0x80, 0, 0), (0xBF, 0x80, 0, 0))
    ]
    assert sorted(orders) == [orders[2], orders[1], orders[0]]


# --- the latest values of the service --------------------------------------------------------


def test_the_version_tells_of_every_change_of_the_values() -> None:
    service = MonitorService(ConnectionService())
    seen = [service.values_version]

    def changed() -> bool:
        seen.append(service.values_version)
        return seen[-1] != seen[-2]

    assert not changed()
    service.on_raw_cemi(_ON)
    assert changed()
    service.on_raw_cemi(_ON)
    assert changed()  # the same value, at another time
    now, link = datetime.now(), LinkInfo("Home Assistant", "", 0, "")
    service.on_foreign_cemi(_OFF, now + timedelta(seconds=1), link)
    assert changed()
    # Older than the one known: not taken.
    service.on_foreign_cemi(_ON, now - timedelta(days=1), link)
    assert not changed()
    service.on_connected()
    assert changed() and not service.latest_values()[1]
    service.on_raw_cemi(_ON)
    assert changed()
    service.clear()
    assert changed() and not service.latest_values()[1]


def test_the_latest_values_are_found_by_the_raw_address() -> None:
    service = MonitorService(ConnectionService())
    service.on_raw_cemi(_ON)
    version, values = service.latest_values()
    assert version == service.values_version
    assert values == {service.value_key(0x1820): service.latest("3/0/32")}
    # A copy: what arrives later is not in it.
    service.on_connected()
    assert values
