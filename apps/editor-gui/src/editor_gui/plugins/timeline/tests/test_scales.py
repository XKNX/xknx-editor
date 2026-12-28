"""Which group addresses of the Timeline share a scale, its numbers, and how high each is."""

from __future__ import annotations

import pytest

from editor_gui.plugins.timeline import scales as timeline_scales
from editor_gui.plugins.timeline.scales import Scale, heights, scales
from xknxeditor.app.regional import RegionalFormat


@pytest.fixture(autouse=True)
def german(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        timeline_scales, "regional_format", lambda: RegionalFormat(decimal=",")
    )


def _grouped(*dpts: str) -> list[list[str]]:
    by_raw = dict(enumerate(dpts))
    ranges = dict.fromkeys(by_raw, (0.0, 1.0))
    return [
        [by_raw[raw] for raw in part.addresses]
        for part in scales(ranges, by_raw, by_raw)
    ]


def test_only_the_same_unit_shares_a_scale() -> None:
    assert _grouped("DPST-9-1", "DPST-9-4", "DPST-14-68", "DPST-9-1") == [
        ["DPST-9-1", "DPST-14-68", "DPST-9-1"],
        ["DPST-9-4"],
    ]


def test_without_a_unit_only_the_same_main_type_shares_a_scale() -> None:
    # xknx has no unit for DPT-9 and "counter pulses" for the counters.
    assert _grouped("DPT-9", "DPT-14", "DPST-5-10", "DPST-13-1", "DPT-5") == [
        ["DPT-9"],
        ["DPT-14"],
        ["DPST-5-10", "DPT-5"],
        ["DPST-13-1"],
    ]


def test_each_switched_address_has_a_strip_after_the_measured_ones() -> None:
    dpts = {1: "DPST-1-1", 2: "DPST-5-10", 3: "DPT-1"}
    # By the type, not the values: a counter at 0 and 1 is no light.
    parts = scales({1: (1.0, 1.0), 2: (0.0, 1.0), 3: (0.0, 1.0)}, dpts, dpts)
    assert [(part.addresses, part.switched) for part in parts] == [
        ([2], False),
        ([1], True),
        ([3], True),
    ]
    # A light that stays on is at the top.
    assert (parts[1].lowest, parts[1].highest) == (0.0, 1.0)
    assert (parts[1].low_text, parts[1].high_text) == ("1", "1")


@pytest.mark.parametrize(
    ("dpt", "low", "high", "texts"),
    [
        ("DPST-13-10", 1234567.0, 1234640.0, ("1234567 Wh", "1234640 Wh")),
        ("DPST-14-76", 1234567.125, 1234640.5, ("1234567,125 m³", "1234640,500 m³")),
        ("DPST-9-1", -0.5, 21.299999, ("-0,50 °C", "21,30 °C")),
        ("DPST-5-1", 0.0, 100.0, ("0%", "100%")),
        ("DPST-8-10", 12.34, 20.0, ("12,34%", "20%")),
        ("DPST-13-1", 0.0, 2147483647.0, ("0", "2147483647")),
    ],
)
def test_the_numbers_have_all_digits_and_the_unit(
    dpt: str, low: float, high: float, texts: tuple[str, str]
) -> None:
    [part] = scales({1: (low, high)}, [1], {1: dpt})
    assert (part.low_text, part.high_text) == texts
    assert (part.lowest, part.highest) == (low, high)


def _parts(measured: int, switched: int) -> list[Scale]:
    return [Scale([1], i >= measured, 0, 1, "", "") for i in range(measured + switched)]


def test_strips_are_narrow_and_the_measured_values_share_the_rest() -> None:
    assert heights(_parts(1, 0), 200, 16, 6) == [200]
    assert heights(_parts(0, 1), 200, 16, 6) == [200]
    assert heights(_parts(0, 2), 206, 16, 6) == [100, 100]
    assert heights(_parts(1, 1), 206, 16, 6) == [176, 24]
    assert heights(_parts(2, 1), 212, 16, 6) == [88, 88, 24]


def test_too_many_scales_are_higher_than_the_room_instead_of_unreadable() -> None:
    assert heights(_parts(4, 1), 240, 16, 6) == [48, 48, 48, 48, 24]
    assert heights(_parts(0, 20), 240, 16, 6) == [24] * 20
