"""The running number of several devices added at once."""

from __future__ import annotations

import pytest

from xknxeditor.app.plugins.project.device_names import (
    NumberedNameTooLongError,
    numbered_names,
)
from xknxeditor.proj.core.text_limits import MAX_NAME


@pytest.mark.parametrize(
    ("name", "count", "expected"),
    [
        ("", 3, ["", "", ""]),
        ("  ", 2, ["", ""]),
        ("Push Button", 1, ["Push Button"]),
        ("Lamp 08", 1, ["Lamp 08"]),
        ("Push Button", 2, ["Push Button 1", "Push Button 2"]),
        (" Push Button ", 2, ["Push Button 1", "Push Button 2"]),
        ("Lamp 08", 3, ["Lamp 08", "Lamp 09", "Lamp 10"]),
        ("Lamp 9", 2, ["Lamp 9", "Lamp 10"]),
        ("Lamp 099", 2, ["Lamp 099", "Lamp 100"]),
        ("Lamp 00", 2, ["Lamp 00", "Lamp 01"]),
        ("T4.7", 2, ["T4.7", "T4.8"]),
        ("7", 2, ["7", "8"]),
        # Only the digits 0 to 9 count on.
        ("Area m²", 2, ["Area m² 1", "Area m² 2"]),
    ],
)
def test_names(name: str, count: int, expected: list[str]) -> None:
    assert numbered_names(name, count) == expected


@pytest.mark.parametrize(
    ("name", "count"),
    [
        ("x" * (MAX_NAME - 2), 9),  # "… 9" just fits
        ("x" * (MAX_NAME - 1) + "8", 2),
        ("x" * MAX_NAME, 1),
    ],
)
def test_the_longest_name_that_fits(name: str, count: int) -> None:
    names = numbered_names(name, count)
    assert max(map(len, names)) == MAX_NAME
    # The next number needs one more digit, or the name one more character.
    with pytest.raises(NumberedNameTooLongError):
        numbered_names("x" + name, count)
    if count > 1:
        with pytest.raises(NumberedNameTooLongError):
            numbered_names(name, count + 1)
