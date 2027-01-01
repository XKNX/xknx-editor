"""Several devices selected in the Buildings tree, with a real mouse and keyboard: with Ctrl and
Shift, without keys in the menu, and what a drag, the menus and the keys then do with all of them."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.messages import S as M

from ._tree_user import CTRL, KEY, SHIFT, TreeUser, build_project, tree_user

_RIGHT = 1


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    """In tree order: Hall with Beta and Gamma, Kitchen with Alpha and Delta, the open trade
    Lighting with Alpha and Gamma; Echo, Foxtrot and Golf are in no room."""
    with tree_user(monkeypatch, files, tmp_path, "buildings") as made:
        project = made.project
        spaces = {"Delta": 4, "Gamma": 5}
        for name, space in spaces.items():
            assert project.set_device_space(made.id(name), space) is None
        project.add_trade_device(1, made.id("Gamma"))
        made.frames(2)
        made.arrow("Lighting")
        yield made


def _row(user: TreeUser, name: str) -> str:
    """The row of a device in its building part or "Without space", not that in a trade."""
    return f"##spdev{user.id(name)}"


def _trade_row(user: TreeUser, name: str) -> str:
    return f"##spdevt1{user.id(name)}"


def _mark(user: TreeUser, *names: str) -> None:
    user.mark(*(_row(user, name) for name in names))


def _selected(user: TreeUser) -> set[str]:
    ids = user.project.selected_node_ids
    return {d.name for d in user.project.devices if d.node_id in ids}


def _rooms(user: TreeUser) -> dict[str, list[str]]:
    _name, _devices, _functions, parts = user.buildings()[0]
    upper = user.buildings()[1]
    return {part[0]: sorted(part[1]) for part in [*parts, upper]}


def _trades(user: TreeUser) -> dict[str, list[str]]:
    return {name: sorted(devices) for name, devices, _children in user.trades()}


# -- selecting ---------------------------------------------------------------------------------


def test_ctrl_click_adds_a_device_and_takes_it_out(user: TreeUser) -> None:
    _mark(user, "Alpha", "Beta")
    assert _selected(user) == user.marked() == {"Alpha", "Beta"}
    # The one clicked last is the one the editor shows.
    shown = user.project.selected_device
    assert shown is not None and shown.name == "Beta"
    user.press(_row(user, "Beta"), CTRL)
    assert _selected(user) == user.marked() == {"Alpha"}
    _mark(user, "Alpha", "Beta", "Gamma")
    user.press(_row(user, "Beta"))
    assert _selected(user) == user.marked() == {"Beta"}


def test_shift_click_selects_the_rows_between(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Delta"), SHIFT)
    assert _selected(user) == {"Alpha", "Delta"}
    # Always from the same row, also upwards.
    user.press(_row(user, "Beta"), SHIFT)
    assert _selected(user) == {"Beta", "Gamma", "Alpha"}
    user.press(_row(user, "Beta"))
    user.press(_row(user, "Alpha"), CTRL)
    user.press(_row(user, "Delta"), CTRL, SHIFT)
    assert _selected(user) == {"Beta", "Alpha", "Delta"}


def test_a_range_follows_the_row_clicked_of_a_device_shown_twice(
    user: TreeUser,
) -> None:
    """Gamma is in the hall and, below Alpha, in a trade."""
    user.press(_row(user, "Beta"))
    user.press(_row(user, "Gamma"), SHIFT)
    assert _selected(user) == {"Beta", "Gamma"}
    user.press(_trade_row(user, "Alpha"))
    user.press(_trade_row(user, "Gamma"), SHIFT)
    assert _selected(user) == {"Alpha", "Gamma"}
    # Both rows of each show it.
    assert len(user.selected) == 4


def test_a_range_takes_only_the_rows_shown(user: TreeUser) -> None:
    found = {"Beta", "Gamma", "Alpha"}
    user.press(_row(user, "Beta"))
    user.arrow("Kitchen")
    user.press(_trade_row(user, "Alpha"), SHIFT)
    assert _selected(user) == found
    user.arrow("Kitchen")
    user.press(_row(user, "Beta"))
    # Delta is on another line.
    user.filter("buildings", "1.1.")
    user.press(_trade_row(user, "Alpha"), SHIFT)
    user.filter("buildings", "")
    assert _selected(user) == found


@pytest.mark.parametrize("hide", ["filter", "close"])
def test_a_range_starts_only_at_a_row_shown(user: TreeUser, hide: str) -> None:
    user.press(_row(user, "Delta"))
    if hide == "filter":
        user.filter("buildings", "Beta")
    else:
        user.arrow("Kitchen")
    user.press(_row(user, "Beta"), button=_RIGHT)
    assert not user.enabled[S.GA_SELECT_UP_TO_HERE]
    user.hit(KEY.escape)
    user.press(_row(user, "Beta"), SHIFT)
    assert _selected(user) == {"Beta"}


def test_the_menu_selects_several_devices_without_keys(user: TreeUser) -> None:
    alpha, beta, gamma = (_row(user, n) for n in ("Alpha", "Beta", "Gamma"))
    user.menu(alpha, S.GA_ADD_TO_SELECTION)
    user.menu(gamma, S.GA_ADD_TO_SELECTION)
    assert _selected(user) == user.marked() == {"Alpha", "Gamma"}
    user.menu(gamma, S.GA_REMOVE_FROM_SELECTION)
    assert _selected(user) == {"Alpha"}
    user.press(alpha, button=_RIGHT)
    assert not user.enabled[S.GA_REMOVE_FROM_SELECTION]
    user.hit(KEY.escape)
    user.press(beta)
    user.menu(alpha, S.GA_SELECT_UP_TO_HERE)
    assert _selected(user) == {"Beta", "Gamma", "Alpha"}


def test_a_long_press_keeps_the_selection(user: TreeUser) -> None:
    """It sends the right button only (see ``web/touch.py``)."""
    _mark(user, "Alpha", "Beta", "Gamma")
    user.press(_row(user, "Beta"), button=_RIGHT)
    assert S.GA_REMOVE_FROM_SELECTION in user.drawn
    user.hit(KEY.escape)
    assert _selected(user) == user.marked() == {"Alpha", "Beta", "Gamma"}


def test_the_keyboard_selects_several_devices(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"))
    user.key(KEY.down_arrow, SHIFT)
    assert _selected(user) == {"Alpha", "Delta"}
    user.key(KEY.up_arrow, SHIFT)
    assert _selected(user) == {"Alpha"}
    # With Ctrl the focus moves alone, and Space adds the device it is on or takes it out.
    user.key(KEY.down_arrow, CTRL)
    assert _selected(user) == {"Alpha"}
    user.key(KEY.space, CTRL)
    assert _selected(user) == {"Alpha", "Delta"}
    user.key(KEY.space, CTRL)
    assert _selected(user) == {"Alpha"}


@pytest.mark.parametrize("row", ["Kitchen", "Heating", "##fn1"])
def test_other_elements_are_selected_alone(user: TreeUser, row: str) -> None:
    _mark(user, "Alpha", "Beta")
    user.press(row, CTRL)
    assert len(user.selected) == 1 and not user.marked() & {"Alpha", "Beta"}
    # A device is not added to them, nor to the devices marked before.
    user.press(_row(user, "Gamma"), CTRL)
    assert _selected(user) == user.marked() == {"Gamma"}


def test_a_device_without_product_data_is_not_selected_with_others(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = user.id("Gamma")
    # A device that is not loaded is not one the project can show.
    selectable = user.panel("buildings")._can_select_device
    assert selectable(missing) and not selectable(99)
    monkeypatch.setattr(
        user.panel("buildings"), "_can_select_device", lambda ident: ident != missing
    )
    user.press(_row(user, "Beta"))
    user.press(_row(user, "Gamma"), CTRL)
    assert _selected(user) == {"Beta"}
    user.press(_row(user, "Alpha"), SHIFT)
    assert _selected(user) == {"Beta", "Alpha"}
    user.press(_row(user, "Gamma"), button=_RIGHT)
    assert S.CONTEXT_DELETE in user.drawn
    assert S.GA_ADD_TO_SELECTION not in user.drawn


def test_the_selection_is_that_of_the_topology_tree(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with tree_user(monkeypatch, files, tmp_path, "buildings", "topology") as user:
        user.mark("##spdev1", "##spdev2")
        assert _selected(user) == {"Alpha", "Beta"}
        in_topology = [label for label in user.selected if "##spdev" not in label]
        assert len(in_topology) == 2
        user.project.set_multi_selection(user.id("Beta"), [2, 3, user.id("Alpha")])
        user.arrow("Space")
        assert {f"##{label.split('##')[1]}" for label in user.selected} >= {
            "##spdev1",
            "##spdev2",
            "##spdev3",
        }


# -- what is done with them --------------------------------------------------------------------


def _drag(user: TreeUser) -> None:
    user.drag(_row(user, "Alpha"), "Hall")


def _move(user: TreeUser) -> None:
    user.menu(_row(user, "Alpha"), S.SPACES_MOVE_TO, "##mvdev5")


def _cut_keys(user: TreeUser) -> None:
    user.hit(KEY.x, CTRL)
    user.press("Hall")
    user.hit(KEY.v, CTRL)


def _cut_menu(user: TreeUser) -> None:
    user.menu(_row(user, "Alpha"), S.CONTEXT_CUT)
    user.menu("Hall", S.CONTEXT_PASTE)


@pytest.mark.parametrize("move", [_drag, _move, _cut_keys, _cut_menu])
def test_all_of_them_move_in_one_step(
    user: TreeUser, move: Callable[[TreeUser], None]
) -> None:
    """Gamma is in the hall already."""
    _mark(user, "Gamma", "Delta", "Alpha")
    state, steps = user.state(), user.steps()
    move(user)
    assert user.told == []
    assert _rooms(user)["Hall"] == ["Alpha", "Beta", "Delta", "Gamma"]
    assert _rooms(user)["Kitchen"] == []
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.state() == state


def test_a_device_not_among_them_moves_alone(user: TreeUser) -> None:
    _mark(user, "Alpha", "Delta")
    user.drag(_row(user, "Beta"), "Kitchen")
    assert _rooms(user)["Kitchen"] == ["Alpha", "Beta", "Delta"]
    assert _selected(user) == {"Alpha", "Delta"}


def test_a_drag_back_keeps_the_selection(user: TreeUser) -> None:
    _mark(user, "Alpha", "Delta")
    steps = user.steps()
    user.drag(_row(user, "Alpha"), _row(user, "Alpha"))
    user.drag(_row(user, "Alpha"), None)
    assert _selected(user) == {"Alpha", "Delta"} and user.steps() == steps


def test_move_to_grays_out_only_the_room_of_all(user: TreeUser) -> None:
    _mark(user, "Alpha", "Delta")
    user.press(_row(user, "Alpha"), button=_RIGHT)
    user.press(S.SPACES_MOVE_TO)
    assert not user.enabled[user.label("##mvdev4")]
    user.hit(KEY.escape)
    user.hit(KEY.escape)
    _mark(user, "Alpha", "Beta")
    user.press(_row(user, "Alpha"), button=_RIGHT)
    user.press(S.SPACES_MOVE_TO)
    assert user.enabled[user.label("##mvdev4")]
    assert user.enabled[user.label("##mvdev5")]
    # A floor holds no devices.
    assert not user.enabled[user.label("##mvdev3")]


def test_a_refusal_is_told_once(user: TreeUser) -> None:
    _mark(user, "Alpha", "Delta")
    user.panel("buildings")._on_set_device_space = lambda _device, _space: "No."
    user.menu(_row(user, "Alpha"), S.SPACES_MOVE_TO, "##mvdev5")
    assert user.told == ["No."]


@pytest.mark.parametrize("way", ["drag", "menu"])
def test_all_of_them_go_into_another_trade(user: TreeUser, way: str) -> None:
    user.mark(_trade_row(user, "Alpha"), _trade_row(user, "Gamma"))
    steps = user.steps()
    if way == "drag":
        user.drag(_trade_row(user, "Alpha"), "Heating")
    else:
        user.menu(_trade_row(user, "Alpha"), S.SPACES_MOVE_TO, "##mvdtr2")
    assert _trades(user) == {"Lighting": [], "Heating": ["Alpha", "Gamma"]}
    assert _rooms(user)["Kitchen"] == ["Alpha", "Delta"]
    assert user.steps() == steps + 1


def test_they_are_taken_out_of_their_rooms(user: TreeUser) -> None:
    _mark(user, "Alpha", "Beta")
    steps = user.steps()
    user.menu(_row(user, "Beta"), S.SPACES_UNASSIGN)
    assert _rooms(user) == {"Kitchen": ["Delta"], "Hall": ["Gamma"], "Upper": []}
    # They stay in the trade.
    assert _trades(user)["Lighting"] == ["Alpha", "Gamma"]
    assert user.steps() == steps + 1


def test_only_those_in_the_trade_are_taken_out_of_it(user: TreeUser) -> None:
    user.project.add_trade_device(2, user.id("Delta"))
    _mark(user, "Alpha", "Beta", "Delta", "Gamma")
    steps = user.steps()
    user.menu(_trade_row(user, "Gamma"), S.TRADES_REMOVE_DEVICE)
    assert _trades(user) == {"Lighting": [], "Heating": ["Delta"]}
    assert _rooms(user) == {
        "Kitchen": ["Alpha", "Delta"],
        "Hall": ["Beta", "Gamma"],
        "Upper": [],
    }
    assert user.steps() == steps + 1


@pytest.mark.parametrize("way", ["keys", "menu"])
def test_all_of_them_are_deleted_in_one_step(user: TreeUser, way: str) -> None:
    _mark(user, "Alpha", "Beta")
    state, steps = user.state(), user.steps()
    if way == "keys":
        user.hit(KEY.delete)
    else:
        user.menu(_row(user, "Alpha"), S.CONTEXT_DELETE)
    assert S.DEVICE_DELETE_CONFIRM_SEVERAL(2).format(count=2) in user.texts
    user.press(S.CONTEXT_DELETE)
    assert not {"Alpha", "Beta"} & user.devices().keys()
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.state() == state


def test_one_deleted_elsewhere_is_left_out(user: TreeUser) -> None:
    _mark(user, "Alpha", "Beta", "Delta")
    user.hit(KEY.delete)
    user.project.remove_device(user.id("Beta"))
    user.frames(3)
    assert S.DEVICE_DELETE_CONFIRM_SEVERAL(2).format(count=2) in user.texts
    assert user.marked() == {"Alpha", "Delta"}
    user.press(S.CONTEXT_DELETE)
    assert set(user.devices()) == {"Gamma", "Echo", "Foxtrot", "Golf"}


def test_all_of_them_are_copied(user: TreeUser) -> None:
    _mark(user, "Alpha", "Beta")
    user.hit(KEY.c, CTRL)
    user.press(_row(user, "Gamma"))
    user.hit(KEY.v, CTRL)
    assert _rooms(user)["Hall"] == ["Alpha", "Beta", "Beta", "Gamma"]


def test_a_configuration_is_pasted_into_all_of_them(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user.menu(_row(user, "Delta"), S.CONTEXT_COPY_CONFIG)
    _mark(user, "Alpha", "Beta")
    user.menu(_row(user, "Alpha"), S.CONTEXT_PASTE_CONFIG)
    assert S.CONFIG_PASTE_INTO_MULTI(2).format(count=2) in user.texts
    pasted: list[list[int]] = []
    monkeypatch.setattr(
        user.plugin, "_paste_config_into", lambda ids, *_: pasted.append(ids)
    )
    monkeypatch.setattr(user.plugin, "_edit_shortly", lambda _title, edit: edit())
    user.press(S.CONFIG_PASTE_BTN)
    user.menu(_row(user, "Gamma"), S.CONTEXT_PASTE_CONFIG)
    user.press(S.CONFIG_PASTE_BTN)
    assert pasted == [[user.id("Alpha"), user.id("Beta")], [user.id("Gamma")]]


def test_the_menu_of_several_holds_only_what_takes_all(user: TreeUser) -> None:
    alone = (
        S.CONTEXT_DUPLICATE,
        S.CONTEXT_COPY_CONFIG,
        S.BTN_READ_DEVICE_INFO,
        S.CONTEXT_COMPARE_DEVICE,
        S.CONTEXT_SHOW_IN_BUS_DIAGRAM,
    )
    _mark(user, "Alpha", "Beta")
    user.press(_row(user, "Gamma"), button=_RIGHT)
    assert set(alone) <= user.drawn.keys()
    user.hit(KEY.escape)
    user.press(_row(user, "Alpha"), button=_RIGHT)
    assert not set(alone) & user.drawn.keys()
    for item in (
        S.CONTEXT_PASTE_CONFIG,
        S.SPACES_MOVE_TO,
        S.SPACES_UNASSIGN,
        S.GA_REMOVE_FROM_SELECTION,
        S.CONTEXT_COPY,
        S.CONTEXT_CUT,
        S.CONTEXT_DELETE,
    ):
        assert item in user.drawn


# -- hidden ones -------------------------------------------------------------------------------


def test_those_the_filter_hides_are_left_alone(user: TreeUser) -> None:
    _mark(user, "Alpha", "Beta", "Delta")
    user.filter("buildings", "Kitchen")
    user.menu(_row(user, "Alpha"), S.SPACES_UNASSIGN)
    user.filter("buildings", "")
    assert _rooms(user) == {"Kitchen": [], "Hall": ["Beta", "Gamma"], "Upper": []}


def test_those_in_a_closed_room_are_taken_too(user: TreeUser) -> None:
    """They are still selected, as in closed lines of the Topology tree."""
    _mark(user, "Beta", "Alpha")
    user.arrow("Hall")
    user.menu(_row(user, "Alpha"), S.CONTEXT_DELETE)
    assert S.DEVICE_DELETE_CONFIRM_SEVERAL(2).format(count=2) in user.texts


def test_f2_renames_the_row_marked_with_the_others_still_selected(
    user: TreeUser,
) -> None:
    _mark(user, "Alpha", "Beta")
    user.project.set_multi_selection(
        user.id("Alpha"), [user.id("Alpha"), user.id("Beta")]
    )
    user.frames(2)
    user.hit(KEY.f2)
    shown: Any = user.project.selected_device
    assert shown.name == "Beta"
    assert _selected(user) == {"Alpha", "Beta"}


def test_a_drag_names_how_many_are_dragged(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.plugins.project.ui import spaces

    labels: list[str] = []
    monkeypatch.setattr(spaces, "drag_source", lambda _what, text: labels.append(text))
    _mark(user, "Alpha", "Beta")
    user.frames()
    assert M.DRAG_DEVICES(2).format(count=2) in labels
