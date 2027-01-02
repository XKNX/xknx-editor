"""The Buildings tree as a user has it, with a real mouse and keyboard: dragging, copying, the menus
and the keys act on exactly the element marked, also when the tree is filtered, when branches are
closed and when the project changed elsewhere meanwhile."""

from __future__ import annotations

from collections.abc import Callable, Iterator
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
    with tree_user(monkeypatch, files, tmp_path, "buildings") as made:
        yield made


def _space(user: TreeUser, name: str) -> Any:
    def walk(spaces: list[Any]) -> Any:
        for space in spaces:
            found = space if space.name == name else walk(space.children)
            if found is not None:
                return found
        return None

    return walk(user.project.get_space_tree())


def _in(user: TreeUser, name: str) -> tuple[list[str], list[str], list[str]]:
    """The devices, functions and building parts in the building part ``name``."""
    space = _space(user, name)
    return (
        [d.name for d in space.devices],
        [f.name for f in space.functions],
        [c.name for c in space.children],
    )


def _trades(user: TreeUser) -> dict[str, tuple[list[str], list[str]]]:
    """The devices and trades in each trade at the top."""
    return {
        name: (devices, [child[0] for child in children])
        for name, devices, children in user.trades()
    }


# -- dragging ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dragged", "to", "place", "there"),
    [
        ("Kitchen", "Upper", "Upper", ([], [], ["Kitchen"])),
        ("Beta", "Kitchen", "Kitchen", (["Alpha", "Beta"], ["Light"], [])),
        ("Light", "Hall", "Hall", (["Beta"], ["Light"], [])),
        ("Light", "Upper", "Upper", ([], ["Light"], [])),
        # Not where it is, where its type may not go, into itself, or outside.
        ("Kitchen", "Ground", None, None),
        ("Kitchen", "Hall", None, None),
        ("Kitchen", "Buildings", None, None),
        ("Ground", "Kitchen", None, None),
        ("Beta", "Hall", None, None),
        ("Beta", "Upper", None, None),
        ("Beta", "Buildings", None, None),
        ("Light", "Kitchen", None, None),
        ("Light", "Buildings", None, None),
        ("Light", "Lighting", None, None),
        ("Kitchen", "Lighting", None, None),
        ("Lighting", "Kitchen", None, None),
        ("Kitchen", None, None, None),
        ("Beta", None, None, None),
        ("Light", None, None, None),
    ],
)
def test_building_parts_devices_and_functions_are_dragged(
    user: TreeUser, dragged: str, to: str | None, place: str | None, there: Any
) -> None:
    state, steps = user.state(), user.steps()
    user.drag(dragged, to)
    assert user.told == []
    # A place it does not go to shows the not-allowed pointer.
    assert user.refused == (place is None and to is not None)
    assert user.steps() == steps + (place is not None)
    if place is not None:
        assert _in(user, place) == there
        assert user.project.undo()
    assert user.state() == state


@pytest.mark.parametrize(
    ("dragged", "to", "trades"),
    [
        ("Heating", "Lighting", {"Lighting": (["Alpha"], ["Heating"])}),
        ("Beta", "Heating", {"Lighting": (["Alpha"], []), "Heating": (["Beta"], [])}),
        ("Heating", "Trades", None),
        ("Heating", None, None),
        ("Beta", "Trades", None),
    ],
)
def test_trades_and_their_devices_are_dragged(
    user: TreeUser, dragged: str, to: str | None, trades: Any
) -> None:
    state, steps = user.state(), user.steps()
    user.drag(dragged, to)
    assert user.refused == (trades is None and to is not None)
    assert user.steps() == steps + (trades is not None)
    if trades is not None:
        assert _trades(user) == trades
        assert user.project.undo()
    assert user.state() == state


@pytest.mark.parametrize("held", [CTRL, SHIFT])
@pytest.mark.parametrize(
    ("dragged", "to", "copied"),
    [
        ("Kitchen", "Upper", lambda u: _in(u, "Upper")[2] == ["Kitchen"]),
        ("Kitchen", "Ground", lambda u: _in(u, "Ground")[2].count("Kitchen") == 2),
        ("Beta", "Kitchen", lambda u: _in(u, "Kitchen")[0] == ["Alpha", "Beta"]),
        ("Light", "Hall", lambda u: _in(u, "Hall")[1] == ["Light"]),
        ("Lighting", "Heating", lambda u: _trades(u)["Heating"][1] == ["Lighting"]),
        ("Beta", "Heating", lambda u: _trades(u)["Heating"][0] == ["Beta"]),
        ("Kitchen", "Hall", None),
        ("Beta", "Upper", None),
        ("Lighting", "Lighting", None),
        ("Beta", None, None),
    ],
)
def test_dragging_with_ctrl_copies(
    user: TreeUser,
    dragged: str,
    to: str | None,
    copied: Callable[[TreeUser], bool] | None,
    held: Any,
) -> None:
    state, steps = user.state(), user.steps()
    user.drag(dragged, to, held)
    assert (user.state(), user.steps()) == (state, steps)
    if copied is None:
        assert S.BTN_OK not in user.drawn
        return
    user.press(S.BTN_OK)
    assert copied(user)
    assert user.steps() == steps + 1
    # What was dragged is still where it was.
    assert _in(user, "Kitchen")[0][0] == "Alpha" and _in(user, "Hall")[0] == ["Beta"]
    assert user.project.undo()
    assert user.state() == state


# -- copy, cut and paste -----------------------------------------------------------------------


@pytest.mark.parametrize("keyboard", [False, True])
@pytest.mark.parametrize(
    ("row", "target", "moved"),
    [
        ("Kitchen", "Upper", lambda u: _in(u, "Ground")[2] == ["Hall"]),
        ("Light", "Hall", lambda u: _in(u, "Kitchen")[1] == []),
        # On a device or a function: into its building part.
        ("Beta", "Light", lambda u: _in(u, "Kitchen")[0] == ["Alpha", "Beta"]),
        ("Light", "Beta", lambda u: _in(u, "Hall")[1] == ["Light"]),
        ("Heating", "Lighting", lambda u: _trades(u)["Lighting"][1] == ["Heating"]),
    ],
)
def test_what_is_cut_moves_where_it_is_pasted(
    user: TreeUser,
    row: str,
    target: str,
    moved: Callable[[TreeUser], bool],
    keyboard: bool,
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
    assert moved(user)
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.state() == state


def test_a_device_pastes_where_the_row_clicked_is(user: TreeUser) -> None:
    """Alpha is in the kitchen and in a trade, and both rows show as selected."""
    user.arrow("Lighting")
    user.press("Beta")
    user.hit(KEY.c, CTRL)
    user.press("##spdevt11")
    user.hit(KEY.v, CTRL)
    assert _in(user, "Kitchen")[0] == ["Alpha"]
    assert _trades(user)["Lighting"][0] == ["Alpha", "Beta"]
    user.press("##spdev1")
    user.hit(KEY.v, CTRL)
    assert _in(user, "Kitchen")[0] == ["Alpha", "Beta"]


# -- the menus ---------------------------------------------------------------------------------


@pytest.mark.parametrize("filtered", [False, True])
@pytest.mark.parametrize(
    ("item", "callback"),
    [
        ("CONTEXT_COPY_CONFIG", "_on_copy_config"),
        ("BTN_READ_DEVICE_INFO", "_on_device_info"),
        ("CONTEXT_COMPARE_DEVICE", "_on_compare"),
        ("CONTEXT_SHOW_IN_BUS_DIAGRAM", "_on_show_links"),
    ],
)
def test_a_devices_menu_acts_on_the_device_clicked(
    user: TreeUser, item: str, callback: str, filtered: bool
) -> None:
    user.press("Alpha")
    if filtered:
        user.filter("buildings", "Beta")
    asked: list[int] = []
    setattr(user.panel("buildings"), callback, asked.append)
    user.menu("Beta", getattr(S, item))
    assert asked == [user.id("Beta")]


@pytest.mark.parametrize("filtered", [False, True])
def test_the_menus_act_on_the_row_clicked(user: TreeUser, filtered: bool) -> None:
    user.press("Alpha")

    def find(text: str) -> None:
        user.filter("buildings", text if filtered else "")

    find("Beta")
    user.menu("Beta", S.SPACES_UNASSIGN)
    assert _in(user, "Hall")[0] == [] and _in(user, "Kitchen")[0] == ["Alpha"]
    assert user.project.undo()
    user.menu("Beta", S.CONTEXT_DELETE)
    assert S.DEVICE_DELETE_CONFIRM.format(name="1.1.2  Beta") in user.texts
    user.press(S.CONTEXT_DELETE)
    assert "Beta" not in user.devices() and "Alpha" in user.devices()
    assert user.project.undo()
    find("Kitchen")
    user.menu("Kitchen", S.SPACES_MOVE_TO, "##mv4_3")
    assert _in(user, "Upper")[2] == ["Kitchen"]
    assert user.project.undo()
    user.menu("Kitchen", S.SPACES_ADD_MENU, S.SPACES_ADD_FUNCTIONS)
    user.press(S.BTN_OK)
    assert len(_in(user, "Kitchen")[1]) == 2
    assert user.project.undo()
    user.menu("Kitchen", S.SPACES_DELETE)
    user.press(S.SPACES_DELETE)
    assert _in(user, "Ground")[2] == ["Hall"]
    assert user.project.undo()
    find("Light")
    user.menu("##fn1", S.SPACES_MOVE_TO, "##mvfn1_5")
    assert _in(user, "Hall")[1] == ["Light"]
    assert user.project.undo()
    user.menu("##fn1", S.SPACES_FN_DELETE)
    assert _in(user, "Kitchen")[1] == []
    assert user.project.undo()
    find("Heating")
    user.menu("Heating", S.SPACES_MOVE_TO, "##mvtr2_1")
    assert _trades(user) == {"Lighting": (["Alpha"], ["Heating"])}
    assert user.project.undo()
    user.menu("Heating", S.SPACES_DELETE)
    assert list(_trades(user)) == ["Lighting"]
    assert user.project.undo()
    find("Lighting")
    user.arrow("Lighting") if not filtered else None
    find("Alpha")
    user.menu("##spdevt11", S.TRADES_REMOVE_DEVICE)
    assert _trades(user)["Lighting"] == ([], [])
    assert _in(user, "Kitchen")[0] == ["Alpha"]


# -- the keys ----------------------------------------------------------------------------------


@pytest.mark.parametrize("hide", ["filter", "close"])
@pytest.mark.parametrize("row", ["Alpha", "Kitchen", "Light"])
def test_the_keys_do_nothing_when_the_selected_row_is_not_shown(
    user: TreeUser, row: str, hide: str
) -> None:
    user.press(row)
    if hide == "filter":
        user.filter("buildings", "Beta")
    else:
        user.arrow("Ground")
    state, steps = user.state(), user.steps()
    for keys in ((KEY.delete,), (KEY.f2,), (KEY.x, CTRL), (KEY.v, CTRL)):
        user.hit(*keys)
        assert not {S.CONTEXT_DELETE, S.SPACES_DELETE} & user.drawn.keys()
    assert not name_focus.take_tab_request()
    assert (user.state(), user.steps()) == (state, steps)


@pytest.mark.parametrize(
    ("row", "selected"),
    [("##fn1", ("function", 1)), ("Heating", ("trade", 2))],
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


@pytest.mark.parametrize("row", ["##fn1", "Heating"])
def test_after_a_deletion_the_device_shown_is_marked_again(
    user: TreeUser, row: str
) -> None:
    user.press(row)
    user.hit(KEY.delete)
    assert not user.shows(row)
    user.project.selected_device = user.project.find_device_by_node_id(user.id("Beta"))
    user.frames()
    assert user.marked() == {"Beta"}


# -- changed elsewhere meanwhile ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "path", "remove", "ident"),
    [
        ("Kitchen", "SPACES_ADD_FUNCTIONS", "remove_space", 4),
        ("Upper", "Rooms…", "remove_space", 3),
        ("Heating", "TRADES_ADD_TRADES", "remove_trade", 2),
    ],
)
def test_nothing_is_added_to_what_was_deleted_elsewhere(
    user: TreeUser, row: str, path: str, remove: str, ident: int
) -> None:
    user.menu(row, S.SPACES_ADD_MENU, getattr(S, path, path))
    getattr(user.project, remove)(ident)
    state, steps = user.state(), user.steps()
    user.press(S.BTN_OK)
    assert user.told == [M.ELEMENT_DELETED]
    assert (user.state(), user.steps()) == (state, steps)


def test_a_device_deleted_elsewhere_is_not_deleted_again(user: TreeUser) -> None:
    user.press("Beta")
    user.hit(KEY.delete)
    user.project.remove_device(user.id("Beta"))
    steps = user.steps()
    user.frames(3)
    assert S.CONTEXT_DELETE not in user.drawn and user.steps() == steps
    user.press("Kitchen")
    assert user.marked() == {"Kitchen"}


def test_a_building_part_deleted_elsewhere_is_not_asked_about_any_more(
    user: TreeUser,
) -> None:
    user.menu("Kitchen", S.SPACES_DELETE)
    assert S.SPACES_DELETE_CONFIRM in user.texts
    user.project.remove_space(_space(user, "Kitchen").id)
    steps = user.steps()
    user.frames(3)
    assert S.SPACES_DELETE_CONFIRM not in user.texts and user.steps() == steps
    # No dialog takes the clicks.
    user.press("Hall")
    assert user.marked() == {"Hall"}


@pytest.mark.parametrize(
    ("row", "remove", "ident", "to"),
    [
        ("Beta", "remove_device", 2, "Kitchen"),
        ("Beta", "remove_device", 2, "Heating"),
        ("Light", "remove_function", 1, "Hall"),
        ("Heating", "remove_trade", 2, "Lighting"),
        ("Hall", "remove_space", 5, "Upper"),
    ],
)
def test_what_is_deleted_elsewhere_while_dragged_goes_nowhere(
    user: TreeUser, row: str, remove: str, ident: int, to: str
) -> None:
    deleted: list[Any] = []

    def delete() -> None:
        getattr(user.project, remove)(ident)
        deleted.append((user.state(), user.steps()))

    user.drag(row, to, meanwhile=delete)
    assert user.refused
    assert deleted == [(user.state(), user.steps())]


@pytest.mark.parametrize("cut", [False, True])
@pytest.mark.parametrize(
    ("row", "remove", "ident", "target"),
    [
        ("Hall", "remove_space", 5, "Upper"),
        ("Light", "remove_function", 1, "Hall"),
        ("Heating", "remove_trade", 2, "Lighting"),
        ("Beta", "remove_device", 2, "Kitchen"),
    ],
)
def test_what_was_deleted_is_not_pasted(
    user: TreeUser, row: str, remove: str, ident: int, target: str, cut: bool
) -> None:
    user.menu(row, S.CONTEXT_CUT if cut else S.CONTEXT_COPY)
    getattr(user.project, remove)(ident)
    state, steps = user.state(), user.steps()
    user.press(target)
    user.hit(KEY.v, CTRL)
    assert user.told == [M.ELEMENT_DELETED]
    assert (user.state(), user.steps()) == (state, steps)


# -- while another thread holds the project ----------------------------------------------------


def test_the_question_about_a_device_stays_open_while_the_project_is_busy(
    user: TreeUser,
) -> None:
    user.press("Beta")
    user.hit(KEY.delete)
    user.frames_while_busy()
    user.press(S.CONTEXT_DELETE)
    assert "Beta" not in user.devices()


@pytest.mark.parametrize("row", ["Light", "Heating"])
def test_the_selection_stays_while_the_project_is_busy(
    user: TreeUser, row: str
) -> None:
    """Otherwise the Delete key would mean the device the editor shows."""
    user.press("Beta")
    user.press(row)
    marked = user.marked()
    assert len(marked) == 1
    user.frames_while_busy()
    assert user.marked() == marked
    before = user.devices()
    user.hit(KEY.delete)
    if S.CONTEXT_DELETE in user.drawn:
        user.press(S.CONTEXT_DELETE)
    assert user.devices() == before
