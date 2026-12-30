"""Several group addresses selected in the Group Addresses tree, with a real mouse and keyboard:
what Ctrl, Shift and the menu select, and that dragging, the menus and the keys take all of them
in one undo step, or none."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._tree_user import (
    CTRL,
    KEY,
    SHIFT,
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.plugins.project.ui import group_address_dialogs
from xknxeditor.app.plugins.project.messages import S as M

# The rows: main groups 1 and 2 with the middle groups 1/1 (One, Two), 1/2 (Three), 2/1 (Four).
_MAIN_1, _MAIN_2 = "##gr1", "##gr4"
_MIDDLE_11, _MIDDLE_12, _MIDDLE_21 = "##gr2", "##gr3", "##gr5"
_ALL = {"One", "Two", "Three", "Four"}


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


def _types(user: TreeUser) -> dict[str, str | None]:
    return {ga.name: ga.datapoint_type for ga in user.project.group_addresses}


def _ga(user: TreeUser, name: str) -> int:
    return next(ga.id for ga in user.project.group_addresses if ga.name == name)


def _link(user: TreeUser, *names: str) -> None:
    """Link a group object of Alpha with each of the group addresses ``names``."""
    device = user.project.find_device_by_node_id(user.id("Alpha"))
    assert device is not None
    objects = [co.db_id for co in device.com_objects if co.db_id is not None]
    for name, object_id in zip(names, objects, strict=False):
        assert user.project.link_com_object_to_ga(object_id, _ga(user, name))


# -- selecting ---------------------------------------------------------------------------------


def test_ctrl_adds_and_takes_out(user: TreeUser) -> None:
    user.press("One")
    user.press("Four", CTRL)
    assert user.marked() == {"One", "Four"}
    assert user.project.selected_element == ("group_address", _ga(user, "Four"))
    user.press("Four", CTRL)
    assert user.marked() == {"One"}
    # The details show one that is still selected.
    assert user.project.selected_element == ("group_address", _ga(user, "One"))
    user.press("One", CTRL)
    assert user.marked() == set()
    user.hit(KEY.delete)
    assert set(_addresses(user)) == _ALL


def test_shift_selects_the_range_shown(user: TreeUser) -> None:
    user.press("Two")
    user.press("Four", SHIFT)
    assert user.marked() == {"Two", "Three", "Four"}
    # Always from the one clicked without it, also upwards.
    user.press("One", SHIFT)
    assert user.marked() == {"One", "Two"}
    user.press("Four", CTRL)
    user.press("Three", CTRL, SHIFT)
    assert user.marked() == _ALL
    user.press("Three")
    assert user.marked() == {"Three"}


def test_a_filtered_range_skips_the_rows_between(user: TreeUser) -> None:
    for name in ("One", "Four"):
        user.project.set_element_description("group_address", _ga(user, name), "lamp")
    user.filter("group addresses", "lamp")
    user.press("One")
    user.press("Four", SHIFT)
    user.filter("group addresses", "")
    assert user.marked() == {"One", "Four"}


def test_the_keyboard_selects_several(user: TreeUser) -> None:
    user.press("One")
    user.key(KEY.down_arrow, SHIFT)
    assert user.marked() == {"One", "Two"}
    user.key(KEY.up_arrow, SHIFT)
    assert user.marked() == {"One"}
    # With Ctrl the focus moves alone, and Space adds the row it is on.
    user.key(KEY.down_arrow, CTRL)
    assert user.marked() == {"One"}
    user.key(KEY.down_arrow, CTRL)
    user.key(KEY.down_arrow, CTRL)
    user.key(KEY.space, CTRL)
    assert user.marked() == {"One", "Three"}


def test_the_menu_selects_several_without_keys(user: TreeUser) -> None:
    user.menu("One", S.GA_ADD_TO_SELECTION)
    assert user.marked() == {"One"}
    user.menu("Three", S.GA_ADD_TO_SELECTION)
    assert user.marked() == {"One", "Three"}
    user.menu("Three", S.GA_REMOVE_FROM_SELECTION)
    assert user.marked() == {"One"}
    user.press("Two")
    user.menu("Four", S.GA_SELECT_UP_TO_HERE)
    assert user.marked() == {"Two", "Three", "Four"}


def test_a_group_and_group_addresses_are_not_selected_together(user: TreeUser) -> None:
    user.mark("One", "Two")
    user.press(_MIDDLE_21)
    assert len(user.selected) == 1
    user.press("Three", CTRL)
    assert user.marked() == {"Three"}


# -- acting on all of them ---------------------------------------------------------------------


@pytest.mark.parametrize("way", ["drag", "menu", "cut", "keys"])
def test_all_selected_are_moved_in_one_step(user: TreeUser, way: str) -> None:
    state, steps = user.state(), user.steps()
    user.mark("One", "Three")
    if way == "drag":
        user.drag("One", _MIDDLE_21)
    elif way == "menu":
        user.menu("Three", S.SPACES_MOVE_TO, "##mvgr5")
    elif way == "cut":
        user.menu("One", S.CONTEXT_CUT)
        user.menu(_MIDDLE_21, S.CONTEXT_PASTE)
    else:
        user.hit(KEY.x, CTRL)
        user.press(_MIDDLE_21)
        user.hit(KEY.v, CTRL)
    moved = _addresses(user)
    assert {moved["One"], moved["Three"]} == {"2/1/0", "2/1/2"}
    assert (moved["Two"], moved["Four"]) == ("1/1/2", "2/1/1")
    assert user.steps() == steps + 1
    if way in ("drag", "menu"):
        # What the user moved stays selected.
        assert user.marked() == {"One", "Three"}
    assert user.project.undo()
    assert user.state() == state


def test_dragging_several_shows_how_many(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    real = imgui.text_unformatted

    def text(value: str) -> None:
        shown.append(value)
        real(value)

    monkeypatch.setattr(imgui, "text_unformatted", text)
    user.mark("One", "Three")
    user.drag("One", _MIDDLE_21)
    assert S.GA_SEVERAL(2).format(count=2) in shown


@pytest.mark.parametrize("way", ["drag", "keys"])
def test_all_selected_are_copied_in_one_step(user: TreeUser, way: str) -> None:
    before, steps = user.groups(), user.steps()
    user.mark("One", "Three")
    if way == "drag":
        user.drag("Three", _MIDDLE_21, CTRL)
        user.press(S.BTN_OK)
    else:
        user.hit(KEY.c, CTRL)
        user.press(_MIDDLE_21)
        user.hit(KEY.v, CTRL)
    new = [text.split()[-1] for text in user.groups() if text not in before]
    assert sorted(new) == ["One", "Three"]
    assert user.steps() == steps + 1


@pytest.mark.parametrize("keyboard", [False, True])
def test_all_selected_are_deleted_after_a_question(
    user: TreeUser, keyboard: bool
) -> None:
    _link(user, "One", "Three")
    state, steps = user.state(), user.steps()
    user.mark("One", "Two", "Three")
    if keyboard:
        user.hit(KEY.delete)
    else:
        user.menu("Two", S.CONTEXT_DELETE)
    assert S.GA_DELETE_SEVERAL_CONFIRM(3).format(count=3) in user.texts
    assert S.GA_DELETE_SEVERAL_LINKS(2).format(count=2) in user.texts
    assert user.state() == state
    user.press(S.BTN_CANCEL)
    assert user.state() == state
    user.hit(KEY.delete)
    user.press(S.CONTEXT_DELETE)
    assert set(_addresses(user)) == {"Four"}
    assert user.steps() == steps + 1
    assert user.marked() == set()
    assert user.project.undo()
    assert user.state() == state


def test_the_question_says_when_no_links_are_lost(user: TreeUser) -> None:
    user.mark("One", "Two")
    user.hit(KEY.delete)
    assert S.GA_DELETE_SEVERAL_NO_LINKS in user.texts
    # Also a link made elsewhere while it is open.
    _link(user, "Two")
    user.frames(2)
    assert S.GA_DELETE_SEVERAL_LINKS(1).format(count=1) in user.texts


def test_the_menu_of_another_address_takes_only_that_one(user: TreeUser) -> None:
    user.mark("One", "Two")
    user.menu("Four", S.CONTEXT_DELETE)
    assert set(_addresses(user)) == {"One", "Two", "Three"}
    assert user.marked() == {"One", "Two"}
    user.drag("Three", _MIDDLE_21)
    assert _addresses(user)["Three"].startswith("2/1/")
    assert _addresses(user)["One"] == "1/1/1"


def test_the_menu_of_several_holds_only_what_acts_on_all(user: TreeUser) -> None:
    user.press("One", button=1)
    assert S.CONTEXT_COPY_GROUP_ADDRESS in user.drawn
    user.hit(KEY.escape)
    user.mark("One", "Two")
    user.press("One", button=1)
    assert S.GA_SET_DATA_TYPE in user.drawn
    assert S.CONTEXT_COPY_GROUP_ADDRESS not in user.drawn
    assert S.CONTEXT_COPY_NAME not in user.drawn


@pytest.mark.parametrize("action", ["delete", "cut", "menu"])
def test_what_the_filter_hides_is_left_alone(user: TreeUser, action: str) -> None:
    user.mark("One", "Two", "Three")
    for name in ("One", "Three"):
        user.project.set_element_description("group_address", _ga(user, name), "lamp")
    user.filter("group addresses", "lamp")
    assert user.marked() == {"One", "Three"}
    if action == "delete":
        user.hit(KEY.delete)
        assert S.GA_DELETE_SEVERAL_CONFIRM(2).format(count=2) in user.texts
        user.press(S.CONTEXT_DELETE)
        assert set(_addresses(user)) == {"Two", "Four"}
        return
    if action == "cut":
        user.hit(KEY.x, CTRL)
        user.filter("group addresses", "")
        user.menu(_MIDDLE_21, S.CONTEXT_PASTE)
    else:
        user.menu("One", S.SPACES_MOVE_TO, "##mvgr5")
    assert _addresses(user)["Two"] == "1/1/2"
    assert _addresses(user)["One"].startswith("2/1/")
    assert _addresses(user)["Three"].startswith("2/1/")


def test_the_data_type_is_set_for_all_selected(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, token in (
        ("One", "DPST-5-1"),
        ("Two", "DPST-7-1"),
        ("Three", "DPST-9-1"),
    ):
        user.project.set_group_address_dpt(_ga(user, name), token)
    names = {"DPT-1": "1.xxx", "DPST-1-1": "switch", "DPST-5-1": "percentage"}
    panel = user.panel("group addresses")
    monkeypatch.setattr(panel._data_type_question, "_dpt_names", lambda: names)
    shown: list[Any] = []
    choice: list[str] = []

    def combo(_id: str, token: str, _names: Any, _hint: str) -> tuple[bool, str]:
        shown.append(token)
        imgui.button("type")
        return (True, choice.pop()) if choice else (False, token)

    monkeypatch.setattr(group_address_dialogs, "dpt_combo", combo)
    steps = user.steps()
    user.mark("One", "Two", "Three")
    user.menu("Two", S.GA_SET_DATA_TYPE)
    # They have different types: OK would clear them, so one has to be chosen first.
    assert shown[-1] == ""
    user.press(S.BTN_OK)
    assert _types(user)["One"] == "DPST-5-1"
    choice.append("DPST-1-1")
    user.frames(2)
    user.press(S.BTN_OK)
    assert _types(user) == {
        "One": "DPST-1-1",
        "Two": "DPST-1-1",
        "Three": "DPST-1-1",
        "Four": None,
    }
    assert user.steps() == steps + 1
    # Of the same type, it is shown.
    user.menu("Two", S.GA_SET_DATA_TYPE)
    assert shown[-1] == "DPST-1-1"


# -- all or none -------------------------------------------------------------------------------


@pytest.mark.parametrize("cut", [False, True])
def test_none_is_moved_when_the_group_has_no_room(user: TreeUser, cut: bool) -> None:
    project = user.project
    with project.one_undo_step():
        for number in (0, *range(2, 255)):
            project.create_group_address(f"2/1/{number}", f"Full{number}")
    state, steps = user.state(), user.steps()
    user.mark("One", "Two", "Three")
    # One place is left: 2/1/255.
    if cut:
        user.menu("One", S.CONTEXT_CUT)
        user.menu(_MIDDLE_21, S.CONTEXT_PASTE)
    else:
        user.menu("One", S.SPACES_MOVE_TO, "##mvgr5")
    assert (user.state(), user.steps()) == (state, steps)
    (told,) = user.told
    assert told.splitlines() == [
        M.GA_NONE_MOVED(2).format(count=2),
        f"1/1/2 Two: {M.GA_MOVE_NO_FREE}",
        f"1/2/1 Three: {M.GA_MOVE_NO_FREE}",
    ]
    assert user.marked() == {"One", "Two", "Three"}


# -- the details -------------------------------------------------------------------------------


def test_the_details_say_how_many_are_selected(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn: list[str] = []
    real = imgui.text_disabled

    def text(value: str) -> None:
        drawn.append(value)
        real(value)

    monkeypatch.setattr(imgui, "text_disabled", text)
    details: list[int] = []
    monkeypatch.setattr(
        user.plugin._element_details, "render", lambda e: details.append(e.element_id)
    )

    def device_tab() -> list[str]:
        user.texts.clear()
        details.clear()
        imgui.new_frame()
        imgui.begin("Device")
        user.plugin._render_details(user.plugin._details_target())
        imgui.end()
        imgui.end_frame()
        return list(user.texts)

    several = S.GA_SELECTED(2).format(count=2)
    user.press("One")
    assert "1/1/1  One" in drawn and several not in drawn
    assert device_tab() == [] and details == [_ga(user, "One")]
    user.press("Two", CTRL)
    drawn.clear()
    user.frames()
    assert several in drawn and "1/1/2  Two" not in drawn
    assert device_tab() == [several] and details == []
    # Also when the one chosen last is moved elsewhere, and two others are left.
    user.press("Three", CTRL)
    user.project.move_group_address(_ga(user, "Three"), 5)
    assert device_tab() == [several] and details == []


def test_the_details_name_an_address_whose_group_is_closed(user: TreeUser) -> None:
    user.mark("One", "Four")
    user.arrow(_MIDDLE_11)
    user.press("Four", CTRL)
    panel = user.panel("group addresses")
    assert panel._selected_ga_text == "1/1/1  One"


# -- changed elsewhere meanwhile ---------------------------------------------------------------


def test_what_was_deleted_or_moved_elsewhere_is_no_longer_selected(
    user: TreeUser,
) -> None:
    user.mark("One", "Two", "Three", "Four")
    user.project.remove_group_address(_ga(user, "Four"))
    user.project.move_group_address(_ga(user, "One"), 5)
    user.frames(2)
    assert user.marked() == {"Two", "Three"}
    # Nor is one that gets its id.
    user.project.create_group_address("2/1/9", "New")
    user.frames(2)
    assert user.marked() == {"Two", "Three"}


def test_a_single_deleted_one_is_no_longer_selected(user: TreeUser) -> None:
    user.press("Four")
    user.project.remove_group_address(_ga(user, "Four"))
    user.frames(2)
    user.project.create_group_address("2/1/9", "New")
    user.frames(2)
    assert user.marked() == set()


def test_the_question_leaves_out_what_was_deleted_or_moved_elsewhere(
    user: TreeUser,
) -> None:
    user.mark("One", "Two", "Three")
    user.hit(KEY.delete)
    user.project.move_group_address(_ga(user, "One"), 5)
    user.frames(2)
    assert S.GA_DELETE_SEVERAL_CONFIRM(2).format(count=2) in user.texts
    user.press(S.CONTEXT_DELETE)
    assert set(_addresses(user)) == {"One", "Four"}


def test_the_question_closes_when_all_are_gone(user: TreeUser) -> None:
    user.mark("One", "Two")
    user.hit(KEY.delete)
    user.project.remove_group_range(2)
    user.frames(3)
    assert S.CONTEXT_DELETE not in user.drawn
    # Nor does it stay open unseen, taking every click.
    assert not imgui.get_current_context().open_popup_stack


def test_another_project_starts_without_a_selection(
    user: TreeUser, tmp_path: Path
) -> None:
    user.mark("One", "Two")
    # Asked for right before: the ids and places are the same in the other project.
    user.panel("group addresses")._delete_gas((_ga(user, "One"), _ga(user, "Two")))
    user.project.new(tmp_path / "other.xknx")
    for number in (1, 2):
        user.project.create_group_address(f"1/1/{number}", f"Other{number}")
    user.frames(3)
    assert S.CONTEXT_DELETE not in user.drawn
    # Its groups are closed, whatever was open in the project before.
    assert not user.shows("Other1")
    user.arrow("##gr1")
    user.arrow("##gr2")
    assert user.shows("Other1") and user.marked() == set()


def test_the_selection_stays_while_the_project_is_busy(user: TreeUser) -> None:
    user.mark("One", "Two")
    user.frames_while_busy()
    assert user.marked() == {"One", "Two"}
