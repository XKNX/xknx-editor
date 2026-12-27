"""The window for linking a group object draws only the rows in view: the others keep their room,
the keyboard still reaches them, and a search leaves the open groups as they were. Each address
shows its datapoint type, and is gray when its size is not that of the object."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
from imgui_bundle import imgui

from editor_gui.widgets import group_objects_widgets as widgets
from editor_gui.widgets.tests.link_window_rows_support import (
    _LONG,
    _OBJECT,
    _TYPES,
    _WIDTH,
    _tree,
    _Window,
)
from editor_gui.widgets.tests.link_window_rows_support import _context as _context
from xknxeditor.app.dpt_formats import TypeNames

# As high as every row of _tree(_FEW) together.
_ALL = 8000
_FEW = 200


@pytest.mark.parametrize("search", ["", "/"], ids=["groups opened", "search"])
def test_as_many_rows_are_drawn_with_many_addresses(
    monkeypatch: pytest.MonkeyPatch, search: str
) -> None:
    counts: list[int] = []
    for count in (200, 5000):
        with monkeypatch.context() as patch:
            window = _Window(patch, count)
            if search:
                window.search(search)
            else:
                window.open_all()
            window.scroll(1000)
            counts.append(len(window.drawn))
    assert counts[0] == pytest.approx(counts[1], abs=2)
    assert 10 < counts[0] < 60


def test_a_list_without_groups_draws_the_rows_in_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 5000, folders=False)
    assert 10 < len(window.drawn) < 60
    window.scroll(1e9)
    assert max(window.drawn) == 4999
    assert len(window.drawn) < 60
    window.click(4998)
    assert window.linked == [(_OBJECT, 4998)]
    window.search("light 4998")
    assert not window.drawn
    window.links.clear()
    window.frames()
    assert list(window.drawn) == [4998]


@pytest.mark.parametrize("scale", [1.0, 1.1, 1.25])
@pytest.mark.parametrize("closed", [False, True])
def test_every_row_is_where_it_is_with_all_of_them_drawn(
    monkeypatch: pytest.MonkeyPatch, scale: float, closed: bool
) -> None:
    style = imgui.get_style()
    style.font_scale_main = scale
    # Heights with a fraction, as at most scalings.
    style.item_spacing = imgui.ImVec2(8 * scale, 4 * scale + 0.3)
    # Every other middle group stays closed.
    groups = [10_000, *(20_000 + n for n in range(0, 4, 2 if closed else 1))]
    with monkeypatch.context() as patch:
        whole = _Window(patch, _FEW, height=_ALL)
        whole.open_groups(groups)
        assert whole.list.scroll_max.y == 0
        expected, size = dict(whole.drawn), whole.list.content_size.y
    assert len(expected) == 5 + (100 if closed else 200)

    part = _Window(monkeypatch, _FEW)
    part.open_groups(groups)
    seen: set[int] = set()
    y = 0.0
    while True:
        part.scroll(y)
        assert part.list.content_size.y == pytest.approx(size, abs=1)
        for row, place in part.drawn.items():
            assert place == expected[row]
        # No row in view is left out.
        low, high = y, y + part.list.inner_rect.get_height()
        assert {
            row for row, (_x, top) in expected.items() if low <= top <= high
        } <= part.drawn.keys()
        seen |= part.drawn.keys()
        if y >= part.list.scroll_max.y:
            break
        y = min(y + 150, part.list.scroll_max.y)
    assert seen == expected.keys()


def test_the_arrow_keys_reach_every_row(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 100)
    window.open_all()
    rows = [10_000, 20_000, *range(50), 20_001, *range(50, 100)]
    window.click(20_000)
    window.click(20_000)
    window.key(imgui.Key.up_arrow)
    assert window.focused == 10_000
    for row in rows[1:]:
        window.key(imgui.Key.down_arrow)
        assert window.focused == row
        assert window.in_view(row)
    for row in reversed(rows[:-1]):
        window.key(imgui.Key.up_arrow)
        assert window.focused == row


def test_home_end_page_and_tab_go_through_the_whole_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000)
    window.open_all()
    window.click(3)
    window.key(imgui.Key.end)
    assert window.focused == 999 and window.in_view(999)
    window.key(imgui.Key.page_up)
    window.key(imgui.Key.page_up)
    page = window.focused
    assert page is not None and 930 < page < 990 and window.in_view(page)
    window.key(imgui.Key.home)
    assert window.focused == 10_000 and window.in_view(10_000)
    # Tab goes round the list.
    window.key(imgui.Key.tab, imgui.Key.mod_shift)
    assert window.focused == 999 and window.in_view(999)
    window.key(imgui.Key.tab)
    assert window.focused == 10_000 and window.in_view(10_000)


def test_the_row_in_focus_keeps_it_out_of_view(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 1000)
    window.open_all()
    window.click(3)
    assert window.linked == [(_OBJECT, 3)]
    window.key(imgui.Key.down_arrow)
    focused = window.focused
    assert focused is not None
    window.scroll(8000)
    assert not window.in_view(focused)
    assert window.focused == focused
    # Enter links it, wherever the list is.
    window.key(imgui.Key.enter)
    assert window.linked[-1] == (_OBJECT, focused)
    assert len(window.linked) == 2


def test_a_group_opens_and_closes_far_down(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 1000)
    window.open_all()
    window.scroll(1e9)
    window.click(998)
    before = window.list.content_size.y
    window.key(imgui.Key.end)
    target = 20_019
    for _ in range(60):
        if window.focused == target:
            break
        window.key(imgui.Key.up_arrow)
    assert window.focused == target
    window.key(imgui.Key.left_arrow)
    assert window.open[target] is False
    assert 999 not in window.drawn
    assert window.list.content_size.y < before
    window.scroll(0.0)
    window.scroll(1e9)
    assert window.open[target] is False
    # Closing the main group from the top hides what is in it.
    window.scroll(0.0)
    window.click(10_000)
    assert window.open[10_000] is False
    assert not window.drawn.keys() & {0, 20_000}


def test_a_search_leaves_the_groups_open_as_they_were(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000)
    window.click(10_000)
    window.click(20_002)
    before, was_open = dict(window.drawn), dict(window.open)
    assert was_open[10_000] and was_open[20_002] and not was_open[20_001]
    window.search("light 1")
    assert all(window.open.values())
    assert {1, 10, 100} & window.drawn.keys()
    window.search("")
    assert window.drawn == before
    assert window.open == was_open
    # Also when cleared after another part was looked at.
    window.search("light 9")
    window.scroll(1e9)
    window.search("")
    window.scroll(0.0)
    assert window.open == was_open


def test_a_search_shows_only_what_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 1000)
    window.search("LIGHT 0/1/2")
    found = [52, *range(70, 80)]
    assert list(window.drawn) == [10_000, 20_001, *found]
    window.click(77)
    assert window.linked == [(_OBJECT, 77)]
    # Its groups stay: what is linked already matches too, as before.
    window.links.extend(found)
    window.frames()
    assert list(window.drawn) == [10_000, 20_001]


def test_a_search_finds_words_of_the_groups_above_in_any_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000)
    window.tree[1].name = "Upstairs"
    window.tree[1].children[2].name = "Kitchen\nand hall"
    window.tree[1].children[2].group_addresses[5].name = "Spot"
    window.tree[0].children[0].group_addresses[5].name = "Spot"
    # The service returns another tree after a change.
    window.tree = list(window.tree)
    path = [10_001, 20_012]
    for text in (
        "spot kitchen",
        "KITCHEN spot",
        "upstairs spot",
        "spot hall upstairs",
    ):
        window.search(text)
        assert list(window.drawn) == [*path, 605], text
    # A group that has every word shows what is in it.
    window.search("kitchen upstairs")
    assert list(window.drawn)[:4] == [*path, 600, 601]
    assert not window.drawn.keys() & {10_000, 20_010}
    window.search("kitchen garage")
    assert not window.drawn


def test_a_search_in_a_list_without_groups_finds_words_in_any_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 1000, folders=False)
    window.search("0/7/28 light")
    assert list(window.drawn) == [378]
    window.search("light 0/7/28")
    assert list(window.drawn) == [378]
    window.search("light garage")
    assert not window.drawn


def test_the_list_follows_the_project(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _Window(monkeypatch, 100)
    window.open_all()
    height = window.list.content_size.y
    window.click(1)
    assert 1 not in window.drawn and 2 in window.drawn
    window.links.clear()
    window.frames()
    assert 1 in window.drawn
    # The service returns another tree after a change.
    window.tree = _tree(100)
    window.tree[0].children[0].group_addresses[0].name = "Light\nin the hall"
    del window.tree[0].children[1]
    window.frames(2)
    assert 20_001 not in window.drawn
    assert window.list.content_size.y < height
    # A name with a line break takes one row like the others.
    assert window.drawn[2][1] - window.drawn[1][1] == pytest.approx(
        window.drawn[1][1] - window.drawn[0][1]
    )


# A fitting type, another subtype and another main type of that size, two other sizes, no type, and
# types of variable and of unknown size.
_ALL_TYPES = set(range(len(_TYPES)))


def _with_types(
    monkeypatch: pytest.MonkeyPatch, size: str, *, width: int = _WIDTH
) -> _Window:
    window = _Window(monkeypatch, 50, size=size, height=1500, width=width)
    window.set_types(*_TYPES)
    window.open_all()
    return window


@pytest.mark.parametrize(
    ("size", "gray"),
    [
        ("1 Bit", {3, 4}),
        ("1 Byte", {0, 1, 2, 4}),
        ("2 Bytes", {0, 1, 2, 3}),
        # No type has this size.
        ("10 Bytes", {0, 1, 2, 3, 4}),
        # Not known, or variable.
        ("", set[int]()),
        ("LegacyVarData", set[int]()),
    ],
)
def test_addresses_of_another_size_are_gray_and_can_be_hidden(
    monkeypatch: pytest.MonkeyPatch, size: str, gray: set[int]
) -> None:
    window = _with_types(monkeypatch, size)
    assert {row for row in range(50) if window.gray(row)} == gray
    window.click_fitting()
    assert set(range(50)) - window.drawn.keys() == gray
    window.click_fitting()
    assert set(range(50)) <= window.drawn.keys()


def test_a_gray_address_says_why_and_can_be_linked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _with_types(monkeypatch, "1 Bit")
    assert window.hover(3) == "1 Byte, the object has 1 Bit"
    assert window.hover(0) == window.hover(5) == window.hover(6) == ""
    window.click(3)
    assert window.linked == [(_OBJECT, 3)]


def test_the_type_is_dimmed_behind_the_name(monkeypatch: pytest.MonkeyPatch) -> None:
    window = _with_types(monkeypatch, "1 Bit")
    dimmed = imgui.get_color_u32(imgui.Col_.text_disabled)
    (name, place, color), (type_text, behind, type_color) = window.texts[1]
    assert (name, type_text) == ("0/0/1  Light 1", "1.011 State")
    assert (color, type_color) == (imgui.get_color_u32(imgui.Col_.text), dimmed)
    assert behind.y == place.y
    assert behind.x > place.x + imgui.calc_text_size(name).x
    # Without a type only number and name.
    assert [text for text, *_ in window.texts[5]] == ["0/0/5  Light 5"]


@pytest.mark.parametrize("width", [_WIDTH, 320], ids=["computer", "phone"])
def test_a_long_name_leaves_room_for_the_type(
    monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    window = _with_types(monkeypatch, "2 Bytes", width=width)
    # Address 4 has the long name.
    (name, _place, _), (type_text, behind, _) = window.texts[4]
    assert name.startswith("0/0/4  Living") and name.endswith("…")
    assert type_text.startswith("9.001 ")
    right = behind.x + imgui.calc_text_size(type_text).x
    assert right <= window.list.inner_rect.max.x
    assert window.hover(4) == f"0/0/4  {_LONG}  9.001 Temperature"
    # A name that fits keeps its type whole.
    assert [text for text, *_ in window.texts[0]] == ["0/0/0  Light 0", "1.001 Switch"]


def test_a_long_type_is_cut_and_told_with_the_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _with_types(monkeypatch, "1 Byte", width=320)
    window.names = {"DPST-9-1": "temperature of the room " * 4}
    window.frames()
    (name, _place, _), (type_text, behind, _) = window.texts[4]
    assert name.startswith("0/0/4  Living") and name.endswith("…")
    assert type_text.startswith("9.001 T") and type_text.endswith("…")
    right = behind.x + imgui.calc_text_size(type_text).x
    assert right <= window.list.inner_rect.max.x
    whole, reason = window.hover(4).split("\n")
    assert whole.startswith("0/0/4  Living") and whole.endswith("Room")
    assert reason == "2 Bytes, the object has 1 Byte"


def test_the_checkbox_keeps_its_state_for_the_next_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _with_types(monkeypatch, "1 Bit")
    window.click_fitting()
    assert _ALL_TYPES - window.drawn.keys() == {3, 4}
    window.add("1 Byte")
    window.frames(2)
    assert _ALL_TYPES - window.drawn.keys() == {0, 1, 2, 4}


def test_groups_without_a_fitting_address_are_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 100, size="1 Byte", height=3000)
    for address in window.tree[0].children[1].group_addresses:
        address.datapoint_type = "DPT-1"
    window.tree = list(window.tree)
    window.open_all()
    assert {20_000, 20_001} <= window.drawn.keys()
    window.click_fitting()
    window.scroll(1e9)
    assert 49 in window.drawn and 20_001 not in window.drawn
    # The search looks through the fitting ones only.
    window.search("0/1/")
    assert not window.drawn


def test_a_search_finds_the_type_by_number_and_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _with_types(monkeypatch, "1 Bit")
    path = {10_000, 20_000}
    for text, found in (
        ("5.001", {3}),
        ("light temperature", {4}),
        ("9.001 0/0/4", {4}),
        ("middle STATE", {1}),
        ("1.xxx", {2}),
    ):
        window.search(text)
        assert window.drawn.keys() == path | found, text
    # With the names of the master data, once they are loaded.
    window.search("scaling")
    assert not window.drawn.keys() & _ALL_TYPES
    window.names = {"DPST-5-1": "scaling by percent"}
    window.frames(2)
    assert window.drawn.keys() == path | {3}
    assert window.texts[3][1][0] == "5.001 Scaling by Percent"


def test_the_texts_are_made_once_per_project_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _Window(monkeypatch, 100)
    asked: list[str | None] = []
    label = widgets.dpt_label

    def count(token: str | None, names: Mapping[str, str]) -> str:
        asked.append(token)
        return label(token, names)

    monkeypatch.setattr(widgets, "dpt_label", count)
    window.set_types("DPT-1", "DPT-1", "DPT-5")
    assert sorted(asked, key=str) == ["DPT-1", "DPT-5", None]
    # Neither another frame (without master data the names are another empty dict each time) nor
    # a search or the checkbox makes them again.
    for text in ("light", "light 1", ""):
        window.names = {}
        window.search(text)
    window.click_fitting()
    assert len(asked) == 3


def test_a_translated_type_is_found_by_both_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = _with_types(monkeypatch, "1 Bit")
    path = {10_000, 20_000}
    window.search("prozent")
    assert not window.drawn.keys() & _ALL_TYPES
    window.names = TypeNames({"DPST-5-1": "percentage"}, {"DPST-5-1": "Prozent"})
    window.frames(2)
    assert window.drawn.keys() == path | {3}
    assert window.texts[3][1][0] == "5.001 Prozent"
    for text in ("percentage", "5.001"):
        window.search(text)
        assert window.drawn.keys() == path | {3}, text
