"""The Group Addresses tree as a user has it, with a real mouse and keyboard: dragging, copying,
the menus and the keys act on exactly the row marked, also when the tree is filtered, when branches
are closed and when the project changed elsewhere meanwhile."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.paste import PasteTarget
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import name_focus
from xknxeditor.proj.core.addressing import GroupAddressStyle

from ._tree_user import CTRL, KEY, SHIFT, TreeUser, build_project, tree_user

# The rows: main groups 1 and 2 with the middle groups 1/1, 1/2 and 2/1.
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
        for row in (_MAIN_1, _MIDDLE_11, _MIDDLE_12, _MAIN_2, _MIDDLE_21):
            made.arrow(row)
        yield made


def _addresses(user: TreeUser) -> dict[str, str]:
    return {ga.name: ga.address for ga in user.project.group_addresses}


# -- dragging ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dragged", "to", "address"),
    [
        ("One", _MIDDLE_21, "2/1/0"),
        ("Two", _MIDDLE_12, "1/2/2"),
        # Not into its own group, a main group, onto a group address, or outside.
        ("One", _MIDDLE_11, None),
        ("One", _MAIN_2, None),
        ("One", "Four", None),
        ("One", None, None),
    ],
)
def test_group_addresses_are_dragged(
    user: TreeUser, dragged: str, to: str | None, address: str | None
) -> None:
    before, state, steps = _addresses(user), user.state(), user.steps()
    user.drag(dragged, to)
    assert _addresses(user) == {**before, dragged: address or before[dragged]}
    # A group it does not go to shows the not-allowed pointer.
    assert user.refused == (address is None and to in (_MIDDLE_11, _MAIN_2))
    assert user.steps() == steps + (address is not None)
    if address is not None:
        assert user.project.undo()
    assert user.state() == state


@pytest.mark.parametrize(
    ("dragged", "to", "moved"),
    [
        (_MIDDLE_12, _MAIN_2, True),
        (_MIDDLE_12, _MAIN_1, False),
        (_MIDDLE_12, _MIDDLE_21, False),
        (_MAIN_1, _MAIN_2, False),
        (_MIDDLE_12, None, False),
    ],
)
def test_groups_are_dragged(
    user: TreeUser, dragged: str, to: str | None, moved: bool
) -> None:
    state, steps = user.state(), user.steps()
    user.drag(dragged, to)
    assert user.refused == (not moved and to is not None)
    assert user.steps() == steps + moved
    if moved:
        assert _addresses(user)["Three"] == "2/2/1"
        assert user.project.undo()
    assert user.state() == state


@pytest.mark.parametrize("held", [CTRL, SHIFT])
@pytest.mark.parametrize(
    ("dragged", "to", "new"),
    [
        ("One", _MIDDLE_21, ["2/1/0 One"]),
        ("One", _MIDDLE_11, ["1/1/0 One"]),
        (_MIDDLE_12, _MAIN_2, ["2/0 Middle group 1/2", "2/0/1 Three"]),
        ("One", _MAIN_2, None),
        ("One", None, None),
    ],
)
def test_dragging_with_ctrl_copies(
    user: TreeUser, dragged: str, to: str | None, new: list[str] | None, held: Any
) -> None:
    state, steps, before = user.state(), user.steps(), user.groups()
    user.drag(dragged, to, held)
    if new is None:
        assert S.BTN_OK not in user.drawn
        return
    user.press(S.BTN_OK)
    assert [text for text in user.groups() if text not in before] == new
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.state() == state


def test_a_group_and_a_group_address_may_have_the_same_id(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In the Free style a range holds both: a group address with the id of the range dragged does
    not keep it out."""
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as user:
        project = user.project
        project.new(tmp_path / "free.xknx", group_address_style=GroupAddressStyle.FREE)
        for node in project.get_group_range_tree():
            project.remove_group_range(node.id)
        lights = project.create_free_group_range(None, "Lights", 1, 1000)
        blinds = project.create_free_group_range(None, "Blinds", 2000, 2100)
        assert lights is not None and blinds is not None
        ids = [
            project.create_group_address_in(lights, 10 + n, f"Light{n}")
            for n in range(blinds)
        ]
        assert blinds in ids
        user.drag("Blinds", "Lights")
        (top,) = project.get_group_range_tree()
        assert [child.name for child in top.children] == ["Blinds"]
        # And the other way round: the range is in it now, the group address of that id is not
        # in the range it is dropped on.
        user.arrow("Lights")
        user.drag(f"Light{ids.index(blinds)}", "Blinds")
        (inner,) = project.get_group_range_tree()[0].children
        assert [ga.id for ga in inner.group_addresses] == [blinds]


# -- copy, cut and paste -----------------------------------------------------------------------


@pytest.mark.parametrize("keyboard", [False, True])
@pytest.mark.parametrize(
    ("row", "target", "address"),
    [("One", _MIDDLE_21, "2/1/0"), ("One", "Four", "2/1/0")],
)
def test_what_is_cut_moves_where_it_is_pasted(
    user: TreeUser, row: str, target: str, address: str, keyboard: bool
) -> None:
    state, steps = user.state(), user.steps()
    if keyboard:
        user.press(row)
        user.hit(KEY.x, CTRL)
        user.press(target)
        user.hit(KEY.v, CTRL)
    else:
        user.menu(row, S.CONTEXT_CUT)
        user.menu(target, S.CONTEXT_PASTE)
    assert _addresses(user)[row] == address
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.state() == state


# -- the menus and the keys --------------------------------------------------------------------


@pytest.mark.parametrize("filtered", [False, True])
def test_the_menus_act_on_the_row_clicked(user: TreeUser, filtered: bool) -> None:
    from imgui_bundle import imgui

    user.press("One")
    if filtered:
        user.filter("group addresses", "2/1/1")
    user.menu("Four", S.CONTEXT_COPY_GROUP_ADDRESS)
    assert imgui.get_clipboard_text() == "2/1/1"
    user.menu("Four", S.CONTEXT_COPY_NAME)
    assert imgui.get_clipboard_text() == "Four"
    user.menu("Four", S.SPACES_MOVE_TO, "##mvgr3")
    assert _addresses(user)["Four"].startswith("1/2/")
    assert user.project.undo()
    user.menu("Four", S.CONTEXT_DELETE)
    assert set(_addresses(user)) == {"One", "Two", "Three"}
    assert user.project.undo()
    user.menu(_MIDDLE_21, S.SPACES_MOVE_TO, "##mvgr1")
    assert _addresses(user)["Four"] == "1/0/1"
    assert user.project.undo()
    user.menu(_MIDDLE_21, S.GA_ADD_GROUP_ADDRESSES)
    user.press(S.BTN_OK)
    assert len(_addresses(user)) == 5
    assert user.project.undo()
    user.menu(_MIDDLE_21, S.CONTEXT_DELETE)
    user.press(S.CONTEXT_DELETE)
    assert set(_addresses(user)) == {"One", "Two", "Three"}


def test_an_address_hidden_by_a_word_of_its_group_is_left_alone(user: TreeUser) -> None:
    groups = user.project.get_group_range_tree()
    user.project.rename_group_range(groups[0].children[0].id, "Lamps")
    user.arrow("Lamps")
    user.press("One")
    user.filter("group addresses", "two lamps")
    assert user.shows("Two") and not user.shows("One")
    user.hit(KEY.delete)
    user.hit(KEY.x, CTRL)
    assert set(_addresses(user)) == {"One", "Two", "Three", "Four"}
    # A group that is shown for one address is still moved with all of them.
    user.menu("Lamps", S.CONTEXT_CUT)
    user.filter("group addresses", "")
    user.menu(_MAIN_2, S.CONTEXT_PASTE)
    assert len(_addresses(user)) == 4
    main_1, main_2 = user.project.get_group_range_tree()
    lamps = next(node for node in main_2.children if node.name == "Lamps")
    assert [ga.name for ga in lamps.group_addresses] == ["One", "Two"]
    assert [node.name for node in main_1.children] != ["Lamps"]


@pytest.mark.parametrize("hide", ["filter", "close"])
@pytest.mark.parametrize("row", ["One", _MIDDLE_11])
def test_the_keys_do_nothing_when_the_selected_row_is_not_shown(
    user: TreeUser, row: str, hide: str
) -> None:
    user.press(row)
    if hide == "filter":
        user.filter("group addresses", "Four")
    else:
        user.arrow(_MAIN_1)
    state, steps = user.state(), user.steps()
    for keys in ((KEY.delete,), (KEY.f2,), (KEY.x, CTRL), (KEY.v, CTRL)):
        user.hit(*keys)
        assert S.CONTEXT_DELETE not in user.drawn
    assert not name_focus.take_tab_request()
    assert (user.state(), user.steps()) == (state, steps)


def test_the_keyboard_moves_the_selection_past_closed_groups(user: TreeUser) -> None:
    user.arrow(_MIDDLE_11)
    user.press(_MIDDLE_11)
    user.key(KEY.down_arrow)
    assert user.project.selected_element == ("group_range", 3)
    user.key(KEY.down_arrow)
    user.hit(KEY.delete)
    assert set(_addresses(user)) == {"One", "Two", "Four"}


@pytest.mark.parametrize(
    ("row", "selected"),
    [("Three", ("group_address", 3)), (_MIDDLE_12, ("group_range", 3))],
)
def test_f2_renames_the_row_marked(
    user: TreeUser, row: str, selected: tuple[str, int]
) -> None:
    """Also when a device was selected in another tree since: its details show then."""
    user.press(row)
    user.project.selected_device = user.project.find_device_by_node_id(user.id("Golf"))
    user.hit(KEY.f2)
    assert name_focus.take_tab_request()
    assert user.project.selected_element == selected


# -- changed elsewhere meanwhile ---------------------------------------------------------------


def test_a_group_deleted_elsewhere_is_not_deleted_again(user: TreeUser) -> None:
    user.press(_MIDDLE_21)
    user.hit(KEY.delete)
    user.project.remove_group_range(5)
    steps = user.steps()
    user.frames(3)
    assert S.CONTEXT_DELETE not in user.drawn and user.steps() == steps
    user.press("One")
    assert user.marked() == {"One"}


@pytest.mark.parametrize(
    ("row", "item", "ident"),
    [
        (_MIDDLE_21, "GA_ADD_GROUP_ADDRESSES", 5),
        (_MAIN_2, "GA_ADD_MIDDLE_GROUPS", 4),
    ],
)
def test_nothing_is_added_to_what_was_deleted_elsewhere(
    user: TreeUser, row: str, item: str, ident: int
) -> None:
    user.menu(row, getattr(S, item))
    user.project.remove_group_range(ident)
    state, steps = user.state(), user.steps()
    user.press(S.BTN_OK)
    assert user.told == [M.ELEMENT_DELETED]
    assert (user.state(), user.steps()) == (state, steps)


@pytest.mark.parametrize("cut", [False, True])
@pytest.mark.parametrize("row", ["Four", _MIDDLE_21])
def test_what_was_deleted_is_not_pasted(user: TreeUser, row: str, cut: bool) -> None:
    user.menu(row, S.CONTEXT_CUT if cut else S.CONTEXT_COPY)
    if row == "Four":
        user.project.remove_group_address(4)
    else:
        user.project.remove_group_range(5)
    state, steps = user.state(), user.steps()
    user.press(_MIDDLE_12 if row == "Four" else _MAIN_1)
    user.hit(KEY.v, CTRL)
    assert user.told == [M.ELEMENT_DELETED]
    assert (user.state(), user.steps()) == (state, steps)


def test_the_project_names_what_is_gone_when_it_is_moved(user: TreeUser) -> None:
    project, steps = user.project, user.steps()
    target = PasteTarget("group_range", 3)
    assert project.move_pasted("group_address", [99], target) == M.ELEMENT_DELETED
    room = PasteTarget("space", 4)
    assert project.move_pasted("device", [99], room) == M.ELEMENT_DELETED
    gone = PasteTarget("space", 99)
    assert project.move_pasted("device", [1], gone) == M.ELEMENT_DELETED
    assert project.move_pasted("trade", [1], PasteTarget("trade", 99)) == (
        M.ELEMENT_DELETED
    )
    assert user.steps() == steps


# -- while another thread holds the project ----------------------------------------------------


def test_the_question_about_a_group_stays_open_while_the_project_is_busy(
    user: TreeUser,
) -> None:
    user.press(_MIDDLE_21)
    user.hit(KEY.delete)
    user.frames_while_busy()
    before = user.groups()
    user.press(S.CONTEXT_DELETE)
    assert len(user.groups()) < len(before)
