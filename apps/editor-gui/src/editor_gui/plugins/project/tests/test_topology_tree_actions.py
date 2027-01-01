"""The Topology tree as a user has it, with a real mouse and keyboard: dragging, copying, marking,
the menus and the keys act on exactly the elements marked, also when the tree is filtered, when
branches are closed and when the project changed elsewhere meanwhile."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import name_focus
from xknxeditor.app.plugins.project.messages import S as M

from ._tree_user import CTRL, KEY, SHIFT, TreeUser, build_project, tree_user


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, "topology") as made:
        yield made


@pytest.fixture
def both(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, "topology", "buildings") as made:
        yield made


def _changed(user: TreeUser, before: dict[str, str]) -> dict[str, str]:
    """The devices whose place changed since ``before``."""
    return {n: at for n, at in user.devices().items() if before.get(n) != at}


# -- dragging ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("marked", "dragged", "to", "moved"),
    [
        ([], "Alpha", "Garage", {"Alpha": "1.2.4"}),
        ([], "Alpha", "##segment_5", {"Alpha": "1.2.4/Annex"}),
        ([], "Alpha", "Second", {"Alpha": "2.0.1"}),
        ([], "Golf", "##line_3", {"Golf": "1.1.4"}),
        (["Alpha", "Beta"], "Beta", "Garage", {"Alpha": "1.2.4", "Beta": "1.2.5"}),
        # One of them is there already: it stays as it is.
        (["Alpha", "Delta"], "Alpha", "Garage", {"Alpha": "1.2.4"}),
        # One that is not marked goes alone.
        (["Alpha", "Beta"], "Gamma", "Garage", {"Gamma": "1.2.4"}),
        # Off the sub-segment, onto the main segment of the same line: it keeps its address.
        ([], "Foxtrot", "Garage", {"Foxtrot": "1.2.3"}),
        (["Echo", "Foxtrot"], "Foxtrot", "Garage", {"Foxtrot": "1.2.3"}),
        # Not onto its own line, a device, the devices on no line, or outside.
        ([], "Alpha", "##line_3", {}),
        (["Alpha", "Beta"], "Alpha", "##line_3", {}),
        ([], "Alpha", "Delta", {}),
        ([], "Alpha", "Unassigned", {}),
        ([], "Alpha", None, {}),
        (["Alpha", "Beta"], "Alpha", None, {}),
    ],
)
def test_devices_are_dragged(
    user: TreeUser,
    marked: list[str],
    dragged: str,
    to: str | None,
    moved: dict[str, str],
) -> None:
    user.mark(*marked)
    before, state, steps = user.devices(), user.state(), user.steps()
    user.drag(dragged, to)
    assert _changed(user, before) == moved
    assert user.told == []
    # The devices' own line tells that they do not go there.
    assert user.refused == (to == "##line_3" and not moved)
    # One undo step, and none when nothing moved.
    assert user.steps() == steps + bool(moved)
    if moved:
        assert user.project.undo()
        assert user.state() == state


@pytest.mark.parametrize(
    ("dragged", "to", "topology"),
    [
        (
            "Garage",
            "Second",
            {"0.0": [], "1.0": [], "1.1": [], "2.0": [], "2.2 Garage": ["Annex"]},
        ),
        (
            "##segment_5",
            "##line_3",
            {"0.0": [], "1.0": [], "1.1": ["Annex"], "1.2 Garage": [], "2.0": []},
        ),
        ("Garage", "##area_2", None),
        ("Garage", "##line_3", None),
        ("Garage", None, None),
        ("##segment_5", "Garage", None),
        ("##segment_5", None, None),
    ],
)
def test_lines_and_segments_are_dragged(
    user: TreeUser, dragged: str, to: str | None, topology: dict[str, list[str]] | None
) -> None:
    state, steps = user.state(), user.steps()
    user.drag(dragged, to)
    assert dict(user.topology()) == (topology or dict(state[1]))
    assert user.steps() == steps + (topology is not None)
    if topology is not None:
        assert user.project.undo()
    assert user.state() == state


@pytest.mark.parametrize("held", [CTRL, SHIFT])
@pytest.mark.parametrize(
    ("marked", "dragged", "to", "copies"),
    [
        ([], "Alpha", "Garage", {"Alpha'": "1.2.4"}),
        # Also where it is.
        ([], "Alpha", "##line_3", {"Alpha'": "1.1.4"}),
        ([], "Alpha", "##segment_5", {"Alpha'": "1.2.4/Annex"}),
        (
            ["Alpha", "Delta"],
            "Delta",
            "Second",
            {"Alpha'": "2.0.1", "Delta'": "2.0.2"},
        ),
        ([], "Alpha", "Beta", {}),
        ([], "Alpha", None, {}),
    ],
)
def test_devices_are_dragged_with_ctrl_to_copy_them(
    user: TreeUser,
    held: Any,
    marked: list[str],
    dragged: str,
    to: str | None,
    copies: dict[str, str],
) -> None:
    user.mark(*marked)
    before, state, steps = user.devices(), user.state(), user.steps()
    user.drag(dragged, to, held)
    assert user.steps() == steps
    if not copies:
        assert not user.shows(S.BTN_OK)
        return
    user.press(S.BTN_OK)
    assert _changed(user, before) == copies
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.state() == state


def test_lines_and_segments_are_dragged_with_ctrl_to_copy_them(user: TreeUser) -> None:
    steps = user.steps()
    user.drag("Garage", "Second", CTRL)
    user.press(S.BTN_OK)
    assert user.topology()[-1] == ("2.2 Garage", ["Annex"])
    user.drag("##segment_5", "##line_3", CTRL)
    user.press(S.BTN_OK)
    assert user.topology()[2] == ("1.1", ["Annex"])
    assert user.steps() == steps + 2
    # A line goes into an area only.
    user.drag("##line_4", "##line_3", CTRL)
    assert not user.shows(S.BTN_OK)


# -- marking -----------------------------------------------------------------------------------


def test_ctrl_and_shift_mark_devices(user: TreeUser) -> None:
    user.press("Alpha")
    user.press("Gamma", CTRL)
    assert user.marked() == {"Alpha", "Gamma"}
    user.press("Alpha", CTRL)
    assert user.marked() == {"Gamma"}
    # Shift: from the device chosen last without Shift, however often.
    user.press("Beta")
    user.press("Delta", SHIFT)
    assert user.marked() == {"Beta", "Gamma", "Foxtrot", "Delta"}
    user.press("Alpha", SHIFT)
    assert user.marked() == {"Alpha", "Beta"}
    # Added with Ctrl.
    user.press("Delta", CTRL)
    user.press("Echo", CTRL, SHIFT)
    assert user.marked() == {"Alpha", "Beta", "Delta", "Echo"}
    # A click without a drag leaves the one clicked.
    user.press("Beta")
    assert user.marked() == {"Beta"}


def test_the_keyboard_marks_devices(user: TreeUser) -> None:
    user.press("Alpha")
    user.key(KEY.down_arrow)
    assert user.marked() == {"Beta"}
    # Every Shift+Down takes one more, Shift+Up gives it back.
    user.key(KEY.down_arrow, SHIFT)
    assert user.marked() == {"Beta", "Gamma"}
    user.key(KEY.up_arrow, SHIFT)
    assert user.marked() == {"Beta"}
    user.key(KEY.up_arrow, SHIFT)
    assert user.marked() == {"Alpha", "Beta"}


def test_a_closed_branch_between_is_marked_and_shown_before_it_is_deleted(
    user: TreeUser,
) -> None:
    user.arrow("Garage")
    assert not user.shows("Delta")
    user.press("Gamma")
    user.press("Golf", SHIFT)
    assert user.marked() == {"Gamma", "Golf"}
    before = set(user.devices())
    user.hit(KEY.delete)
    # The question shows what it is about: the line is open.
    assert user.marked() == {"Gamma", "Foxtrot", "Delta", "Echo", "Golf"}
    assert S.DEVICE_DELETE_CONFIRM_SEVERAL(5).format(count=5) in user.texts
    user.press(S.CONTEXT_DELETE)
    assert before - set(user.devices()) == {
        "Gamma",
        "Foxtrot",
        "Delta",
        "Echo",
        "Golf",
    }


# -- what is not shown is not touched ----------------------------------------------------------


def test_devices_the_filter_hides_are_left_alone(user: TreeUser) -> None:
    user.mark("Alpha", "Beta", "Delta")
    user.filter("topology", "a")
    user.filter("topology", "Alpha")
    # The menu is that of one device, and so is what the key and the drag do.
    user.press("Alpha", button=1)
    assert user.shows("Duplicate…") or S.CONTEXT_DUPLICATE in user.drawn
    user.press(S.CONTEXT_DELETE)
    user.frames(12)
    assert S.DEVICE_DELETE_CONFIRM.format(name="1.1.1  Alpha") in user.texts
    user.press(S.BTN_CANCEL)
    user.hit(KEY.delete)
    assert S.DEVICE_DELETE_CONFIRM.format(name="1.1.1  Alpha") in user.texts
    user.press(S.BTN_CANCEL)
    # The line 1.2 shows with its own name only.
    user.filter("topology", "alph")
    before = user.devices()
    user.hit(KEY.x, CTRL)
    user.filter("topology", "")
    user.menu("Garage", S.CONTEXT_PASTE)
    assert _changed(user, before) == {"Alpha": "1.2.4"}


def test_devices_hidden_by_a_word_of_their_line_are_left_alone(user: TreeUser) -> None:
    user.mark("Beta", "Delta", "Echo")
    # Echo is on the line Garage too, Beta is not.
    user.filter("topology", "garage delta")
    assert user.shows("Delta") and not user.shows("Echo") and not user.shows("Beta")
    before = user.devices()
    user.hit(KEY.delete)
    assert S.DEVICE_DELETE_CONFIRM.format(name="1.2.1  Delta") in user.texts
    user.press(S.CONTEXT_DELETE)
    assert before.keys() - user.devices().keys() == {"Delta"}


def test_marking_goes_on_after_filtering(user: TreeUser) -> None:
    user.press("Alpha")
    user.filter("topology", "Delta")
    user.press("Delta", CTRL)
    user.filter("topology", "")
    assert user.marked() == {"Alpha", "Delta"}


@pytest.mark.parametrize("hide", ["filter", "close"])
@pytest.mark.parametrize("row", ["Alpha", "##line_4", "##segment_5"])
def test_the_keys_do_nothing_when_the_selected_row_is_not_shown(
    user: TreeUser, row: str, hide: str
) -> None:
    user.press(row)
    if hide == "filter":
        user.filter("topology", "Golf")
    else:
        user.arrow("##area_2")
    state, steps = user.state(), user.steps()
    for keys in ((KEY.delete,), (KEY.f2,), (KEY.x, CTRL), (KEY.v, CTRL)):
        user.hit(*keys)
        assert not user.shows(S.CONTEXT_DELETE)
    assert not name_focus.take_tab_request()
    assert (user.state(), user.steps()) == (state, steps)


def test_devices_marked_before_a_line_are_not_meant_any_more(user: TreeUser) -> None:
    user.mark("Alpha", "Beta")
    user.press("Garage")
    assert user.marked() == {"Garage"}
    user.menu("Beta", S.CONTEXT_DELETE)
    assert S.DEVICE_DELETE_CONFIRM.format(name="1.1.2  Beta") in user.texts
    user.press(S.CONTEXT_DELETE)
    assert "Alpha" in user.devices() and "Beta" not in user.devices()
    # Ctrl+click starts anew, too.
    user.mark("Alpha", "Gamma")
    user.press("Garage")
    user.press("Delta", CTRL)
    assert user.marked() == {"Delta"}


# -- the menus ---------------------------------------------------------------------------------


@pytest.mark.parametrize("filtered", [False, True])
@pytest.mark.parametrize(
    ("item", "callback"),
    [
        ("CONTEXT_COPY_CONFIG", "_on_copy_config"),
        ("BTN_READ_DEVICE_INFO", "_on_device_info"),
        ("CONTEXT_COMPARE_DEVICE", "_on_compare"),
        ("CONTEXT_SHOW_IN_BUS_DIAGRAM", "_on_show_links"),
        ("CONTEXT_PARK", "_on_park_device"),
        ("CONTEXT_UNLINK_LINE", "_on_unlink_device"),
    ],
)
def test_a_devices_menu_acts_on_the_device_clicked(
    user: TreeUser, item: str, callback: str, filtered: bool
) -> None:
    user.mark("Alpha", "Beta")
    if filtered:
        user.filter("topology", "Delta")
    asked: list[int] = []
    setattr(user.panel("topology"), callback, asked.append)
    user.menu("Delta", getattr(S, item))
    assert asked == [user.id("Delta")]


def test_a_devices_menu_duplicates_moves_and_copies_the_one_clicked(
    user: TreeUser,
) -> None:
    from imgui_bundle import imgui

    # Not the clipboard of the machine the tests run on: other processes use it too.
    clipboard = [""]

    def set_text(_context: Any, text: str) -> None:
        clipboard[0] = text

    platform = imgui.get_platform_io()
    platform.platform_set_clipboard_text_fn = set_text
    platform.platform_get_clipboard_text_fn = lambda _context: clipboard[0]
    user.mark("Alpha", "Beta")
    before = user.devices()
    user.menu("Delta", S.CONTEXT_DUPLICATE)
    user.press(S.CONFIG_DUPLICATE_BTN)
    assert [name for name in user.devices() if name not in before] == ["Delta (copy)"]
    before = user.devices()
    user.menu("Echo", S.SPACES_MOVE_TO, "##mvdev3")
    assert _changed(user, before) == {"Echo": "1.1.5"}
    user.menu("Foxtrot", S.CONTEXT_COPY_DEVICE_ADDRESS)
    assert imgui.get_clipboard_text() == "1.2.3"
    user.menu("Foxtrot", S.CONTEXT_COPY_NAME)
    assert imgui.get_clipboard_text() == "Foxtrot"
    user.menu("Foxtrot", S.CONTEXT_COPY_PATH)
    assert imgui.get_clipboard_text().endswith("/Garage/Annex/Foxtrot")


def test_a_configuration_is_pasted_into_the_devices_marked(user: TreeUser) -> None:
    into: list[int] = []
    user.project.paste_device_config = lambda node, *_a, **_o: (  # pyright: ignore[reportAttributeAccessIssue]
        into.append(node) or (True, 0, 0)
    )
    user.menu("Gamma", S.CONTEXT_COPY_CONFIG)
    user.mark("Alpha", "Beta", "Delta")
    for hidden, row, names in (
        ("", "Beta", ("Alpha", "Beta", "Delta")),
        ("", "Echo", ("Echo",)),
        ("Beta", "Beta", ("Beta",)),
    ):
        user.filter("topology", hidden)
        user.menu(row, S.CONTEXT_PASTE_CONFIG)
        user.press(S.CONFIG_PASTE_BTN)
        assert sorted(into) == [user.id(name) for name in names]
        into.clear()


@pytest.mark.parametrize("filtered", [False, True])
def test_the_menus_of_lines_areas_and_segments_act_on_the_one_clicked(
    user: TreeUser, filtered: bool
) -> None:
    # Another line is selected, or devices are marked.
    user.press("##line_3")
    if filtered:
        user.filter("topology", "Annex")
    user.menu("##segment_5", S.SPACES_MOVE_TO, "##mvseg5_3")
    assert ("1.1", ["Annex"]) in user.topology()
    assert user.project.undo()
    user.menu("##segment_5", S.CONTEXT_DELETE)
    assert ("1.2 Garage", []) in user.topology()
    assert user.project.undo()
    user.filter("topology", "Garage" if filtered else "")
    user.menu("##line_4", S.SPACES_MOVE_TO, "##mvline4_3")
    assert ("2.2 Garage", ["Annex"]) in user.topology()
    assert user.project.undo()
    user.menu("##line_4", S.CONTEXT_DELETE)
    assert [name for name, _ in user.topology()] == ["0.0", "1.0", "1.1", "2.0"]
    assert user.project.undo()
    user.filter("topology", "Second" if filtered else "")
    user.menu("##area_3", S.CONTEXT_DELETE)
    assert "2.0" not in dict(user.topology())
    # Added to the one clicked.
    user.filter("topology", "Garage" if filtered else "")
    user.menu("##line_4", S.SPACES_ADD_MENU, S.TOPOLOGY_ADD_SEGMENTS)
    user.press(S.BTN_OK)
    assert len(dict(user.topology())["1.2 Garage"]) == 2
    user.menu("##area_2", S.SPACES_ADD_MENU, S.TOPOLOGY_ADD_LINES)
    user.press(S.BTN_OK)
    assert "1.3" in dict(user.topology())


# -- changed elsewhere meanwhile ---------------------------------------------------------------


def test_a_device_deleted_elsewhere_is_not_deleted_again(user: TreeUser) -> None:
    user.mark("Alpha", "Beta")
    user.hit(KEY.delete)
    user.project.remove_device(user.id("Alpha"))
    user.frames(3)
    assert S.DEVICE_DELETE_CONFIRM.format(name="1.1.2  Beta") in user.texts
    steps = user.steps()
    user.press(S.CONTEXT_DELETE)
    assert "Beta" not in user.devices() and user.steps() == steps + 1
    # Nothing is left to ask about.
    user.press("Gamma")
    user.hit(KEY.delete)
    user.project.remove_device(user.id("Gamma"))
    steps = user.steps()
    user.frames(3)
    assert S.CONTEXT_DELETE not in user.drawn and user.steps() == steps
    # The tree takes clicks again.
    user.press("Delta")
    assert user.marked() == {"Delta"}


@pytest.mark.parametrize(
    ("row", "path", "remove"),
    [
        ("##line_4", S.TOPOLOGY_ADD_SEGMENTS, "remove_line"),
        ("##area_3", S.TOPOLOGY_ADD_LINES, "remove_area"),
    ],
)
def test_nothing_is_added_to_what_was_deleted_elsewhere(
    user: TreeUser, row: str, path: str, remove: str
) -> None:
    user.menu(row, S.SPACES_ADD_MENU, path)
    getattr(user.project, remove)(int(row[-1]))
    state, steps = user.state(), user.steps()
    user.press(S.BTN_OK)
    assert user.told == [M.ELEMENT_DELETED]
    assert (user.state(), user.steps()) == (state, steps)


@pytest.mark.parametrize("cut", [False, True])
@pytest.mark.parametrize(
    ("row", "remove", "target", "replaced"),
    [
        ("Golf", "remove_device", "Garage", False),
        ("Golf", "remove_device", "Garage", True),
        ("##line_4", "remove_line", "##area_3", False),
        ("##segment_5", "remove_segment", "##line_3", False),
    ],
)
def test_what_was_deleted_is_not_pasted(
    user: TreeUser, row: str, remove: str, target: str, replaced: bool, cut: bool
) -> None:
    ident = user.id(row) if row == "Golf" else int(row[-1])
    user.press(row)
    user.hit(KEY.x if cut else KEY.c, CTRL)
    getattr(user.project, remove)(ident)
    user.frames()
    if replaced:
        # Another device, with the id that is free again.
        assert user.project.clone_device(user.id("Alpha")) == [ident]
        user.frames()
    state, steps = user.state(), user.steps()
    user.press(target)
    user.hit(KEY.v, CTRL)
    assert user.told == [M.ELEMENT_DELETED]
    # Its menu does not offer it.
    user.menu(target)
    assert not user.enabled[S.CONTEXT_PASTE]
    assert not user.enabled[S.CONTEXT_PASTE_SPECIAL]
    assert (user.state(), user.steps()) == (state, steps)


@pytest.mark.parametrize("gone", ["Alpha", "Garage"])
def test_paste_special_notices_what_was_deleted(user: TreeUser, gone: str) -> None:
    user.drag("Alpha", "Garage", CTRL)
    if gone == "Alpha":
        user.project.remove_device(user.id("Alpha"))
    else:
        user.project.remove_line(4)
    state, steps = user.state(), user.steps()
    user.frames(3)
    if gone == "Garage":
        user.press(S.BTN_OK)
    assert S.BTN_OK not in user.drawn
    assert user.told == [M.ELEMENT_DELETED]
    assert (user.state(), user.steps()) == (state, steps)


# -- from one tree to another ------------------------------------------------------------------


def test_devices_are_dragged_into_the_buildings(both: TreeUser) -> None:
    both.mark("##dev3", "##dev4")
    steps = both.steps()
    both.drag("##dev4", "Hall")
    hall = both.buildings()[0][3][0]
    assert hall[:2] == ("Hall", ["Beta", "Gamma", "Delta"])
    both.drag("##dev5", "Heating")
    assert both.trades()[1][:2] == ("Heating", ["Echo"])
    assert both.steps() == steps + 2
    # A floor holds no devices.
    both.drag("##dev6", "Upper")
    assert both.steps() == steps + 2


def test_devices_are_copied_and_cut_from_tree_to_tree(both: TreeUser) -> None:
    before = both.devices()
    both.press("##dev3")
    both.hit(KEY.x, CTRL)
    both.press("Hall")
    both.hit(KEY.v, CTRL)
    # It is in the room now, and still on its line.
    assert both.buildings()[0][3][0][1] == ["Beta", "Gamma"]
    assert both.devices() == before
    # Copied in the Buildings and pasted onto a line.
    both.menu("##spdev2", S.CONTEXT_COPY)
    both.menu("Garage", S.CONTEXT_PASTE)
    assert _changed(both, before) == {"Beta'": "1.2.4"}
    # Not a line into a room.
    both.press("Garage")
    both.hit(KEY.c, CTRL)
    steps = both.steps()
    both.press("Hall")
    both.hit(KEY.v, CTRL)
    assert both.steps() == steps


def test_the_buildings_paste_a_configuration_into_the_devices_marked(
    both: TreeUser,
) -> None:
    """Those marked in the Topology tree show as marked there too."""
    into: list[int] = []
    both.project.paste_device_config = lambda node, *_a, **_o: (  # pyright: ignore[reportAttributeAccessIssue]
        into.append(node) or (True, 0, 0)
    )
    both.menu("##dev3", S.CONTEXT_COPY_CONFIG)
    both.mark("##dev1", "##dev2")
    both.menu("##spdev2", S.CONTEXT_PASTE_CONFIG)
    assert S.CONFIG_PASTE_INTO_MULTI(2).format(count=2) in both.texts
    both.press(S.CONFIG_PASTE_BTN)
    assert into == [both.id("Alpha"), both.id("Beta")]


@pytest.mark.parametrize("filtered", [False, True])
def test_an_open_menu_of_a_device_deleted_elsewhere_closes(
    user: TreeUser, filtered: bool
) -> None:
    user.mark("Alpha", "Beta")
    if filtered:
        user.filter("topology", "a")
    user.menu("Delta")
    assert S.CONTEXT_DELETE in user.drawn
    user.project.remove_device(user.id("Delta"))
    state, steps = user.state(), user.steps()
    # No row takes its place.
    user.frames(3)
    assert S.CONTEXT_DELETE not in user.drawn
    user.press("Gamma")
    assert user.marked() == {"Gamma"}
    assert (user.state(), user.steps()) == (state, steps)


def test_an_open_menu_closes_when_its_device_goes_to_another_line(
    user: TreeUser,
) -> None:
    user.menu("Delta")
    user.project.move_device_to_segment(user.id("Delta"), 3)
    user.frames(3)
    assert S.CONTEXT_DELETE not in user.drawn


# -- while another thread holds the project ----------------------------------------------------


def test_the_question_about_devices_stays_open_while_the_project_is_busy(
    user: TreeUser,
) -> None:
    user.mark("Alpha", "Beta")
    user.hit(KEY.delete)
    user.frames_while_busy()
    before = set(user.devices())
    user.press(S.CONTEXT_DELETE)
    assert before - set(user.devices()) == {"Alpha", "Beta"}


@pytest.mark.parametrize(
    ("row", "path"),
    [("##line_4", S.TOPOLOGY_ADD_SEGMENTS), ("##area_3", S.TOPOLOGY_ADD_LINES)],
)
def test_adding_goes_on_after_the_project_was_busy(
    user: TreeUser, row: str, path: str
) -> None:
    user.menu(row, S.SPACES_ADD_MENU, path)
    user.frames_while_busy()
    steps = user.steps()
    user.press(S.BTN_OK)
    assert user.told == [] and user.steps() == steps + 1


# -- selecting several without a mouse, and without keys ---------------------------------------


def _all_ids(user: TreeUser, *names: str) -> set[int]:
    return {user.id(name) for name in names}


def test_the_menu_selects_several_devices_without_keys(user: TreeUser) -> None:
    user.menu("Alpha", S.GA_ADD_TO_SELECTION)
    assert user.marked() == {"Alpha"}
    user.menu("Delta", S.GA_ADD_TO_SELECTION)
    assert user.marked() == {"Alpha", "Delta"}
    # The one selection of the project.
    assert user.project.selected_node_ids == _all_ids(user, "Alpha", "Delta")
    user.menu("Delta", S.GA_REMOVE_FROM_SELECTION)
    assert user.marked() == {"Alpha"}
    # The last one stays, as in Group Addresses.
    user.press("Alpha", button=1)
    assert not user.enabled[S.GA_REMOVE_FROM_SELECTION]
    user.hit(KEY.escape)
    user.press("Beta")
    user.menu("Delta", S.GA_SELECT_UP_TO_HERE)
    # In tree order: a line's segments come before its own devices.
    assert user.marked() == {"Beta", "Gamma", "Foxtrot", "Delta"}
    # Always from the same device, also upwards.
    user.menu("Alpha", S.GA_SELECT_UP_TO_HERE)
    assert user.marked() == {"Alpha", "Beta"}


def test_the_menu_selects_a_range_only_from_a_device_shown(user: TreeUser) -> None:
    user.press("Alpha", button=1)
    assert not user.enabled[S.GA_SELECT_UP_TO_HERE]
    user.hit(KEY.escape)
    user.press("Alpha")
    user.filter("topology", "Delta")
    user.press("Delta", button=1)
    assert not user.enabled[S.GA_SELECT_UP_TO_HERE]


def test_the_menu_adds_to_no_selected_line(user: TreeUser) -> None:
    user.mark("Alpha", "Beta")
    user.press("##line_4")
    user.menu("Delta", S.GA_ADD_TO_SELECTION)
    assert user.marked() == {"Delta"}


def test_a_range_of_the_menu_takes_closed_branches_and_follows_the_filter(
    user: TreeUser,
) -> None:
    user.press("Alpha")
    user.arrow("##line_4")
    assert not user.shows("Delta")
    user.menu("Golf", S.GA_SELECT_UP_TO_HERE)
    everything = _all_ids(
        user, "Alpha", "Beta", "Gamma", "Delta", "Echo", "Foxtrot", "Golf"
    )
    assert user.project.selected_node_ids == everything
    user.press("Alpha")
    # Beta, Gamma, Echo and Foxtrot lack the letter.
    user.filter("topology", "l")
    user.menu("Golf", S.GA_SELECT_UP_TO_HERE)
    user.filter("topology", "")
    assert user.project.selected_node_ids == _all_ids(user, "Alpha", "Delta", "Golf")


def test_the_keyboard_selects_several_devices(user: TreeUser) -> None:
    user.press("Alpha")
    user.key(KEY.down_arrow, SHIFT)
    assert user.marked() == {"Alpha", "Beta"}
    user.key(KEY.up_arrow, SHIFT)
    assert user.marked() == {"Alpha"}
    # With Ctrl the focus moves alone, and Space adds the device it is on or takes it out.
    user.key(KEY.down_arrow, CTRL)
    user.key(KEY.down_arrow, CTRL)
    assert user.marked() == {"Alpha"}
    user.key(KEY.space, CTRL)
    assert user.marked() == {"Alpha", "Gamma"}
    user.key(KEY.space, CTRL)
    assert user.marked() == {"Alpha"}
    # Space alone does nothing, as before.
    user.key(KEY.space)
    assert user.marked() == {"Alpha"}
    # The next range starts at the device chosen last, and an arrow key alone selects one.
    user.key(KEY.up_arrow, SHIFT)
    assert user.marked() == {"Beta", "Gamma"}
    user.key(KEY.up_arrow)
    assert user.marked() == {"Alpha"}


def test_a_right_click_on_a_selected_device_keeps_the_selection(user: TreeUser) -> None:
    """A long press sends the right button only (see ``web/touch.py``)."""
    user.mark("Alpha", "Beta", "Delta")
    user.press("Beta", button=1)
    assert S.GA_REMOVE_FROM_SELECTION in user.drawn
    user.hit(KEY.escape)
    assert user.marked() == {"Alpha", "Beta", "Delta"}


@pytest.mark.parametrize("way", ["menu", "keyboard"])
@pytest.mark.parametrize("action", ["move", "drag", "park", "delete"])
def test_devices_selected_without_ctrl_click_are_taken_together(
    user: TreeUser, way: str, action: str
) -> None:
    user.press("Alpha")
    if way == "menu":
        user.menu("Gamma", S.GA_ADD_TO_SELECTION)
    else:
        user.key(KEY.down_arrow, CTRL)
        user.key(KEY.down_arrow, CTRL)
        user.key(KEY.space, CTRL)
    before, steps = user.devices(), user.steps()
    if action == "move":
        user.menu("Gamma", S.SPACES_MOVE_TO, "##mvdev4")
    elif action == "drag":
        user.drag("Alpha", "Garage")
    elif action == "park":
        user.menu("Alpha", S.CONTEXT_PARK)
    else:
        user.hit(KEY.delete)
        user.press(S.CONTEXT_DELETE)
    now = user.devices()
    assert {n for n in before if now.get(n) != before[n]} == {"Alpha", "Gamma"}
    assert user.steps() == steps + 1


def test_a_device_without_product_data_has_no_items_to_select_it(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ctrl+click does not select it either."""
    from xknxeditor.app.device import UnloadedDevice

    missing = UnloadedDevice(99, "Missing", "", "1.1.9", None)
    monkeypatch.setattr(
        user.panel("topology"), "_get_unloaded_devices", lambda: [missing]
    )
    user.press("Alpha")
    user.press("Missing", CTRL)
    assert user.marked() == {"Alpha"}
    user.press("Missing", button=1)
    assert S.CONTEXT_DELETE in user.drawn
    assert S.GA_ADD_TO_SELECTION not in user.drawn
