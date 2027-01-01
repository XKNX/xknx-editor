import pytest

from editor_gui.widgets.group_text import group_text
from xknxeditor.proj.core.service import GroupRangeInfo


@pytest.mark.parametrize(
    ("name", "address", "span", "shown"),
    [
        ("Lights", "1", (2048, 4095), "1  Lights"),
        ("Lights", "1/2", (2560, 2815), "1/2  Lights"),
        ("", "1/2", (2560, 2815), "1/2  [7]"),
        # A Free style range has no number: its addresses tell it from one of the same name.
        ("Lights", "", (1, 100), "1-100  Lights"),
        ("Lights", "", (101, 200), "101-200  Lights"),
        ("", "", (1, 100), "1-100  [7]"),
        # Neither a number nor addresses.
        ("Lights", "", (0, 0), "Lights"),
        ("", "", (0, 0), "[7]"),
    ],
)
def test_a_group_is_shown_with_its_number_or_its_addresses(
    name: str, address: str, span: tuple[int, int], shown: str
) -> None:
    node = GroupRangeInfo(7, name, *span, [], [], address=address)
    assert group_text(node) == shown
