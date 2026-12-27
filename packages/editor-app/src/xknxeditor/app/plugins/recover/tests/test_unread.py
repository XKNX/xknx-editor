"""The parts of a device that could not be read, in words of the window."""

from __future__ import annotations

import pytest

from xknxeditor.app.plugins.recover.unread import unread_text

_APP = "M-00FA_A-00E1-01-0000"


@pytest.mark.parametrize(
    ("part", "text"),
    [
        ("group address table", "group addresses"),
        ("association table", "links of the group objects"),
        ("group object table", "flags of the group objects"),
        (f"memory segment {_APP}_RS-04-00000", "settings in memory area RS-04-00000"),
        ("memory segment SEGMENT", "settings in memory area SEGMENT"),
        ("property 201 of object 4", "settings in property 201 of object 4"),
        (
            "property 201 of object 4 after octet 3",
            "settings in property 201 of object 4 (in part)",
        ),
        (
            "property 51 of object type 50001 (occurrence 0)",
            "settings in property 51 of object type 50001, no. 1",
        ),
        (
            "property 51 of object type 50001 (occurrence 1) after octet 12",
            "settings in property 51 of object type 50001, no. 2 (in part)",
        ),
        # From the snapshot of another version.
        ("something else", "something else"),
    ],
)
def test_a_part_is_named_in_words(part: str, text: str) -> None:
    assert unread_text([part]) == f"Could not be read: {text}"


def test_a_long_list_is_shortened_with_the_number_of_the_others() -> None:
    parts = [f"part {n}" for n in range(1, 8)]
    assert unread_text([]) == ""
    assert unread_text(parts[:5]) == (
        "Could not be read: part 1, part 2, part 3, part 4, part 5"
    )
    assert unread_text(parts[:6]) == (
        "Could not be read: part 1, part 2, part 3, part 4, 2 more parts"
    )
    assert unread_text(parts).endswith("part 4, 3 more parts")
