"""The places a device differs at, in words of the window."""

from __future__ import annotations

from dataclasses import replace

import pytest

from xknxeditor.app.plugins.recover.differences import differences_text
from xknxeditor.recover import DifferingByte, RecoveredParameters

_FOUND = DifferingByte(
    offset=96,
    device=0,
    planned=255,
    segment_id="M-00FA_A-00E1-01-0000_AS-5000",
    address=0x5060,
    parameters=("ETS-Download",),
    setting=False,
)
_PLACE = "offset 96 in memory area AS-5000"


def _text(*differences: DifferingByte, count: int | None = None) -> str:
    return differences_text(
        RecoveredParameters(
            values={},
            unknown=[],
            differing_bytes=len(differences) if count is None else count,
            differences=differences,
        )
    )


@pytest.mark.parametrize(
    ("found", "text"),
    [
        (
            _FOUND,
            f"{_PLACE} (address 0x5060): device 0x00, planned 0xFF, "
            'fixed value of the product "ETS-Download"',
        ),
        (
            replace(_FOUND, address=None, parameters=("Mode", "Delay"), setting=True),
            f'{_PLACE}: device 0x00, planned 0xFF, setting "Mode", "Delay"',
        ),
        (
            replace(
                _FOUND, address=None, parameters=("A", "B", "C"), more_parameters=4
            ),
            f"{_PLACE}: device 0x00, planned 0xFF, "
            'fixed value of the product "A", "B", …',
        ),
        (
            DifferingByte(offset=1, device=2, planned=3, object_index=4, property_id=5),
            "offset 1 in property 5 of object 4: device 0x02, planned 0x03",
        ),
        (
            DifferingByte(
                offset=1,
                device=2,
                planned=3,
                object_type=50001,
                occurrence=1,
                property_id=51,
            ),
            "offset 1 in property 51 of object type 50001, no. 2: "
            "device 0x02, planned 0x03",
        ),
    ],
)
def test_a_place_is_told_with_both_values(found: DifferingByte, text: str) -> None:
    assert _text(found) == text


def test_a_name_with_line_breaks_stays_on_one_line() -> None:
    found = replace(_FOUND, parameters=("Download\r\n  detection", " Mode\t"))
    assert _text(found).endswith(
        'fixed value of the product "Download detection", "Mode"'
    )


def test_a_value_no_settings_give_is_not_told_as_a_difference() -> None:
    found = replace(
        _FOUND, address=None, device=7, planned=7, parameters=(), implausible=True
    )
    assert _text(found) == f"{_PLACE}: 0x07, part of a value that no settings give"


def test_a_byte_of_further_instances_names_the_setting_with_their_number() -> None:
    found = replace(
        _FOUND,
        address=None,
        device=9,
        planned=0,
        parameters=("Scene",),
        setting=True,
        beyond="Number of\n tiles",
    )
    assert _text(found) == (
        f"{_PLACE}: 0x09, not explained by the number found for "
        '"Number of tiles", setting "Scene"'
    )


def test_a_long_list_is_shortened_with_the_number_of_the_others() -> None:
    found = replace(_FOUND, address=None, parameters=())
    one = f"{_PLACE}: device 0x00, planned 0xFF"
    assert _text() == ""
    assert _text(*[found] * 4) == "; ".join([one] * 4)
    assert _text(*[found] * 5) == "; ".join([one] * 3) + "; 2 more bytes"


def test_bytes_without_a_known_place_are_counted() -> None:
    assert _text(count=1) == "the place of 1 byte is not known"
    assert _text(count=3) == "the places of 3 bytes are not known"
    assert _text(_FOUND, count=2).endswith("; the place of 1 byte is not known")
