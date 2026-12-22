"""Which decoded group values the timeline can draw as a number."""

from __future__ import annotations

import pytest
from xknx.dpt import DPTArray, DPTBinary

from editor_gui.plugins.timeline.ui import _decode_numeric


@pytest.mark.parametrize("dpt", ["DPST-1-1", "DPST-1-8", "DPST-1-100", "DPT-1"])
@pytest.mark.parametrize("bit", [0, 1])
def test_a_one_bit_value_is_drawn_as_0_or_1(dpt: str, bit: int) -> None:
    assert _decode_numeric(DPTBinary(bit), dpt) == float(bit)


@pytest.mark.parametrize(
    ("dpt", "payload", "expected"),
    [
        ("DPST-5-1", DPTArray(0xFF), 100.0),
        ("DPST-7-1", DPTArray((0x01, 0x02)), 258.0),
        ("DPST-9-1", DPTArray((0x0C, 0x1A)), 21.0),
    ],
)
def test_a_number_is_drawn_as_its_value(
    dpt: str, payload: DPTArray, expected: float
) -> None:
    assert _decode_numeric(payload, dpt) == expected


@pytest.mark.parametrize(
    ("dpt", "payload"),
    [
        ("DPST-20-102", DPTArray(1)),  # HVAC mode: the number only names a mode
        ("DPST-3-7", DPTBinary(9)),  # dimming step: several fields
        ("DPST-16-0", DPTArray(tuple(b"KNX".ljust(14, b"\0")))),  # text
    ],
)
def test_a_value_that_is_no_quantity_is_left_out(
    dpt: str, payload: DPTArray | DPTBinary
) -> None:
    assert _decode_numeric(payload, dpt) is None


@pytest.mark.parametrize(
    ("dpt", "payload"),
    [
        ("DPST-1-1", None),  # a read has no value
        (None, DPTBinary(1)),  # no data type in the project
        ("DPST-1-1", DPTArray((1, 2))),  # payload of another data type
    ],
)
def test_a_telegram_without_a_decodable_value_is_left_out(
    dpt: str | None, payload: DPTArray | DPTBinary | None
) -> None:
    assert _decode_numeric(payload, dpt) is None
