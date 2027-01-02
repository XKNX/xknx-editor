"""Which groups hold group addresses: the lowest level of the style, in the Free style any."""

from __future__ import annotations

import pytest

from xknxeditor.proj.core.addressing import GroupAddressStyle, holds_group_addresses


@pytest.mark.parametrize(
    ("style", "main_group", "group_below"),
    [
        (GroupAddressStyle.THREE_LEVEL, False, True),
        (GroupAddressStyle.TWO_LEVEL, True, False),
        (GroupAddressStyle.FREE, True, True),
    ],
)
def test_the_level_that_holds_group_addresses(
    style: GroupAddressStyle, main_group: bool, group_below: bool
) -> None:
    assert holds_group_addresses(style, main=True) is main_group
    assert holds_group_addresses(style, main=False) is group_below
