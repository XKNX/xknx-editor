"""What was added to the Group Addresses tree is seen in it: the groups above it are open and it
is in view, with real key presses and clicks. Nothing else of the tree changes."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.group_addresses import TOOLBAR_ID
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.paste import Allocation

from ._tree_user import KEY, SHIFT, TreeUser, build_project, tree_user

# The rows: main groups 1 and 2 with the middle groups 1/1, 1/2 and 2/1, all closed.
_MAIN_1, _MAIN_2 = "##gr1", "##gr4"
_MIDDLE_11, _MIDDLE_12, _MIDDLE_21 = "##gr2", "##gr3", "##gr5"


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as made:
        yield made


def _in_view(user: TreeUser, name: str) -> bool:
    """Whether all of the row ``name`` is in the visible part of the tree."""
    label = name if name in user.drawn else user.label(name)
    low, high = user.drawn[label]
    clip = user.window.inner_clip_rect
    return clip.min.y <= low.y and high.y <= clip.max.y


def _enter_name(user: TreeUser, name: str) -> None:
    imgui.get_io().add_input_characters_utf8(name)
    user.frames(2)
    user.hit(KEY.enter)


def _fill(user: TreeUser, count: int) -> None:
    """``count`` more group addresses in 1/1, from 1/1/100 on."""
    for number in range(count):
        user.project.create_group_address(f"1/1/{100 + number}", f"Old{number}")
    user.frames(3)


def test_a_middle_group_added_to_a_closed_main_group_shows(user: TreeUser) -> None:
    assert not user.shows("1/1")
    user.menu(_MAIN_1, S.GA_ADD_MIDDLE_GROUPS)
    _enter_name(user, "Blinds")
    assert _in_view(user, "Blinds")
    # Only the main group opened, not what is beside the new one or the other main group.
    assert user.shows("1/1") and not user.shows("One") and not user.shows("2/1")
    # From then on it can be closed.
    user.arrow(_MAIN_1)
    assert not user.shows("Blinds")


def test_group_addresses_show_in_all_groups_they_went_to(user: TreeUser) -> None:
    _fill(user, 60)
    panel = user.panel("group addresses")
    user.press(f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}")
    rows = panel._adder.request.rows
    user.press(S.ADD_ROW)
    rows[0].name, rows[0].choice, rows[0].count = "First", "2", 2
    rows[1].choice = "5"
    _enter_name(user, "Last")
    # Their numbers are free ones before those of the others.
    first = [label for label in user.drawn if "First" in label.split("##")[0].split()]
    assert len(first) == 2
    # Both groups are open; the first new one is in view, the other below.
    assert _in_view(user, first[0])
    assert not user.shows("Three")
    user.scroll(100_000)
    assert _in_view(user, "Last")


def test_the_tree_scrolls_to_an_element_out_of_view(user: TreeUser) -> None:
    _fill(user, 90)
    user.arrow(_MAIN_1)
    user.arrow(_MIDDLE_11)
    assert user.window.scroll.y == 0
    # Into the closed 2/1, far below.
    user.press(f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}")
    user.panel("group addresses")._adder.request.rows[0].choice = "5"
    _enter_name(user, "Up")
    assert _in_view(user, "Up")
    assert user.window.scroll.y > 0


def test_the_tree_stays_where_it_is_when_the_element_is_in_view(
    user: TreeUser,
) -> None:
    _fill(user, 90)
    user.arrow(_MAIN_1)
    user.arrow(_MIDDLE_11)
    user.scroll(20)
    at = user.window.scroll.y
    assert at == 20
    user.press(f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}")
    user.panel("group addresses")._adder.request.rows[0].choice = "2"
    _enter_name(user, "Near")
    assert _in_view(user, "Near")
    assert user.window.scroll.y == at


def test_the_selection_stays(user: TreeUser) -> None:
    user.arrow(_MAIN_2)
    user.arrow(_MIDDLE_21)
    user.press("Four")
    panel = user.panel("group addresses")
    lead = panel._selection.lead
    user.menu(_MAIN_1, S.GA_ADD_MIDDLE_GROUPS)
    # A right click selects nothing.
    assert user.marked() == {"Four"}
    _enter_name(user, "Blinds")
    assert _in_view(user, "Blinds")
    assert user.marked() == {"Four"}
    assert panel._selection.lead == lead


def test_undo_does_no_harm(user: TreeUser) -> None:
    state = user.state()
    panel = user.panel("group addresses")
    # Before the tree showed it, and after.
    for frames in (0, 5):
        user.menu(_MAIN_1, S.GA_ADD_MIDDLE_GROUPS)
        panel._adder.request.rows[0].name = "Blinds"
        panel._adder._on_add(panel._adder.request)
        user.frames(frames)
        assert "Blinds" in str(user.state())
        assert user.project.undo()
        user.hit(KEY.escape)
        user.hit(KEY.escape)
        assert user.state() == state
        assert not user.shows("Blinds")
        assert user.open_menus == 0
        # Nothing is left to show later.
        assert panel._added == []
    assert user.shows("1/1")
    user.arrow(_MAIN_1)
    assert user.project.redo()
    user.frames(5)
    assert not user.shows("Blinds")
    assert user.told == []


def test_a_main_group_shows(user: TreeUser) -> None:
    for number in range(3, 31):
        user.project.create_group_range(None, f"Main{number}", number)
    user.frames(3)
    user.arrow(_MAIN_1)
    user.arrow(_MIDDLE_11)
    _fill(user, 40)
    user.press(f"{S.GA_ADD_MAIN_GROUPS}{TOOLBAR_ID}")
    # The number after the highest: below all others.
    user.panel("group addresses")._adder.request.allocation = Allocation.APPEND
    _enter_name(user, "Outside")
    assert _in_view(user, "Outside")


def test_shift_click_shows_what_it_added(user: TreeUser) -> None:
    user.menu(_MAIN_1)
    user.press(S.GA_ADD_MIDDLE_GROUPS, SHIFT)
    user.frames(5)
    assert any(M.GA_DEFAULT_MIDDLE_GROUP in label for label in user.drawn)


def test_a_range_of_the_free_style_and_its_addresses_show(
    user: TreeUser, tmp_path: Path
) -> None:
    user.project.new(tmp_path / "free.xknx", group_address_style=GroupAddressStyle.FREE)
    parent = user.project.create_free_group_range(None, "House", 20000, 29999)
    assert parent is not None
    user.frames(3)
    user.menu(f"##gr{parent}", S.GA_ADD_GROUP_RANGES)
    _enter_name(user, "Cellar")
    assert _in_view(user, "Cellar")
    user.arrow(f"##gr{parent}")
    assert not user.shows("Cellar")
    # Into the closed range in the closed range, from the toolbar.
    house = next(n for n in user.project.get_group_range_tree() if n.id == parent)
    user.press(f"{S.GA_ADD_GROUP_ADDRESSES}{TOOLBAR_ID}")
    rows = user.panel("group addresses")._adder.request.rows
    rows[0].choice = str(house.children[0].id)
    _enter_name(user, "Lamp")
    assert _in_view(user, "Lamp")


def test_a_filter_goes_only_when_it_hides_the_new_element(user: TreeUser) -> None:
    panel = user.panel("group addresses")
    user.filter("group addresses", "one")
    assert user.shows("One") and not user.shows("Two")
    user.menu(_MIDDLE_11, S.GA_ADD_GROUP_ADDRESSES)
    _enter_name(user, "Phone")
    assert _in_view(user, "Phone")
    assert panel._filter_text == "one" and not user.shows("Two")
    user.menu(_MIDDLE_11, S.GA_ADD_GROUP_ADDRESSES)
    _enter_name(user, "Lamp")
    assert _in_view(user, "Lamp")
    assert panel._filter_text == "" and user.shows("Two")


def test_only_without_a_link_goes_for_a_new_group(user: TreeUser) -> None:
    panel = user.panel("group addresses")
    panel._only_without_link = True
    user.frames(3)
    # A new group address has no link: it shows.
    user.menu(_MIDDLE_11, S.GA_ADD_GROUP_ADDRESSES)
    _enter_name(user, "Lamp")
    assert _in_view(user, "Lamp") and panel._only_without_link
    # A new group has no group address to show.
    user.menu(_MAIN_1, S.GA_ADD_MIDDLE_GROUPS)
    _enter_name(user, "Blinds")
    assert _in_view(user, "Blinds") and not panel._only_without_link


def test_it_shows_once_another_thread_lets_the_project_go(user: TreeUser) -> None:
    user.menu(_MAIN_1, S.GA_ADD_MIDDLE_GROUPS)
    panel = user.panel("group addresses")
    panel._adder.request.rows[0].name = "Blinds"
    panel._adder._on_add(panel._adder.request)
    panel._adder.cancel()
    user.frames_while_busy()
    user.hit(KEY.escape)
    user.hit(KEY.escape)
    assert _in_view(user, "Blinds")


def test_what_was_added_to_one_project_is_not_looked_for_in_the_next(
    user: TreeUser, tmp_path: Path
) -> None:
    panel = user.panel("group addresses")
    # The id of a middle group there too.
    panel._added = [("group_range", 2)]
    user.project.new(tmp_path / "next.xknx")
    user.project.create_group_address("1/1/1", "Other")
    user.frames(3)
    assert user.shows("1") and not user.shows("1/1")
    user.arrow("##gr1")
    assert user.shows("1/1")
