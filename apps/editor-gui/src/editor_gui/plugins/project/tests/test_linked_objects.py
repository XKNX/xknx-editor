"""The list of the group objects linked with a group address, with a real mouse and keyboard: its
menu removes links, chooses the sending address and shows the object; several links are removed in
one undo step, or none."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._tree_user import (
    CTRL,
    KEY,
    SHIFT,
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tests._tree_input import RIGHT
from xknxeditor.app.device import ObjectDirection, com_object_display_name
from xknxeditor.app.plugins.project.messages import S as M

_DEVICES = ("Alpha", "Beta", "Gamma", "Delta")


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    """The first object of each of ``_DEVICES`` is linked with 1/1/1 One, which is selected."""
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as made:
        for name in _DEVICES:
            _link(made, name, "One")
        made.arrow("##gr1")
        made.arrow("##gr2")
        made.press("One")
        yield made


def _ga(user: TreeUser, name: str) -> int:
    return next(ga.id for ga in user.project.group_addresses if ga.name == name)


def _object(user: TreeUser, device: str, index: int = 0) -> int:
    found = user.project.find_device_by_node_id(user.id(device))
    assert found is not None
    return [co.db_id for co in found.com_objects if co.db_id is not None][index]


def _link(user: TreeUser, device: str, address: str) -> None:
    assert user.project.link_com_object_to_ga(_object(user, device), _ga(user, address))


def _row(user: TreeUser, device: str) -> str:
    return f"##ga_asg{_object(user, device)}"


def _linked(user: TreeUser, address: str = "One") -> list[str]:
    """The devices with a group object linked with the address."""
    objects = {_object(user, name): name for name in _DEVICES}
    links = user.project.get_assignments_for_ga(_ga(user, address))
    return sorted(objects[link.com_object_id] for link in links)


def _marked(user: TreeUser) -> list[str]:
    """The devices of the rows shown as selected."""
    return [
        name for name in _DEVICES if any(_row(user, name) in s for s in user.selected)
    ]


def _guard(user: TreeUser, *devices: str) -> None:
    """These devices are being programmed."""
    nodes = {user.id(name): name for name in devices}
    user.project.set_programming_guard(
        lambda node: (
            (f"busy {nodes[node]}" if node in nodes else None) if node else "busy"
        ),
        user.told.append,
    )


# -- one link ----------------------------------------------------------------------------------


def test_a_click_opens_the_device(user: TreeUser) -> None:
    user.press(_row(user, "Beta"))
    device = user.project.selected_device
    assert device is not None and device.name == "Beta"
    assert user.project.take_focus_editor()
    assert _marked(user) == ["Beta"]
    # Nothing asks for the object.
    assert user.project.requested_group_object is None


def test_the_list_shows_the_number_of_the_object(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from imgui_bundle import imgui

    drawn: list[str] = []
    real = imgui.text_disabled

    def text(value: str) -> None:
        drawn.append(value)
        real(value)

    monkeypatch.setattr(imgui, "text_disabled", text)
    device = user.project.find_device_by_node_id(user.id("Alpha"))
    assert device is not None
    com_object = next(
        c for c in device.com_objects if c.db_id == _object(user, "Alpha")
    )
    user.frames()
    first = drawn.index(com_object_display_name(com_object))
    assert drawn[first - 1] == str(com_object.number)


def test_the_arrow_shows_the_direction_of_the_object(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.plugins.project.ui import linked_objects

    shown: list[ObjectDirection] = []
    real = linked_objects.direction_icon

    def icon(direction: ObjectDirection) -> None:
        shown.append(direction)
        real(direction)

    monkeypatch.setattr(linked_objects, "direction_icon", icon)
    device = user.project.find_device_by_node_id(user.id("Alpha"))
    assert device is not None
    com_object = next(
        c for c in device.com_objects if c.db_id == _object(user, "Alpha")
    )

    def first() -> ObjectDirection:
        shown.clear()
        user.frames()
        assert len(shown) % len(_DEVICES) == 0
        return shown[0]

    for flags, direction in (
        ({"write": True, "transmit": False}, ObjectDirection.INPUT),
        ({"write": False, "transmit": True}, ObjectDirection.OUTPUT),
        ({"write": True}, ObjectDirection.INPUT_OUTPUT),
        ({"communication": False}, ObjectDirection.NONE),
    ):
        for flag, value in {"read": False, "update": False, **flags}.items():
            user.project.set_flag(device, com_object.id, flag, value)
        assert first() is direction
    # By the flags of the object alone: the address need not be the sending one.
    assert user.project.undo()
    assert first() is ObjectDirection.INPUT_OUTPUT
    # An object without product data has none.
    panel = user.panel("group addresses")
    names = dict(panel._com_object_names())
    del names[_object(user, "Beta")]
    monkeypatch.setattr(panel._linked_objects, "_get_names", lambda: names)
    shown.clear()
    user.frames()
    assert shown and len(shown) % (len(_DEVICES) - 1) == 0


def test_the_menu_removes_a_link(user: TreeUser) -> None:
    steps = user.steps()
    user.menu(_row(user, "Beta"), S.GA_LINK_REMOVE)
    assert _linked(user) == ["Alpha", "Delta", "Gamma"]
    assert user.steps() == steps + 1
    assert user.told == []
    assert user.project.undo()
    assert _linked(user) == sorted(_DEVICES)


def test_the_menu_makes_the_address_the_sending_one(user: TreeUser) -> None:
    _link(user, "Alpha", "Two")
    user.press("Two")
    link = user.project.get_assignments_for_ga(_ga(user, "Two"))[0]
    assert not link.is_sending
    steps = user.steps()
    user.menu(_row(user, "Alpha"), WIDGET_S.GA_SENDING)
    assert user.project.get_assignments_for_ga(_ga(user, "Two"))[0].is_sending
    assert user.steps() == steps + 1
    # Grayed out where it sends already.
    user.press(_row(user, "Alpha"), button=RIGHT)
    assert not user.enabled[WIDGET_S.GA_SENDING]


def test_sending_is_grayed_out_where_the_plug_in_decides(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(user, "Alpha", "Two")
    user.press("Two")
    user.press(_row(user, "Alpha"), button=RIGHT)
    assert user.enabled[WIDGET_S.GA_SENDING]
    user.hit(KEY.escape)
    monkeypatch.setattr(user.project, "_plugin_decides_sending", lambda _id: True)
    user.project._bump(structural=False)
    user.press(_row(user, "Alpha"), button=RIGHT)
    assert not user.enabled[WIDGET_S.GA_SENDING]


def test_a_refused_removal_is_told_once(user: TreeUser) -> None:
    _guard(user, "Beta")
    steps = user.steps()
    user.menu(_row(user, "Beta"), S.GA_LINK_REMOVE)
    assert user.told == ["busy Beta"]
    assert (_linked(user), user.steps()) == (sorted(_DEVICES), steps)


def test_an_object_without_product_data_can_only_lose_its_link(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = user.panel("group addresses")
    names = {i: n for i, n in panel._com_object_names().items()}
    del names[_object(user, "Beta")]
    monkeypatch.setattr(panel._linked_objects, "_get_names", lambda: names)
    user.press(_row(user, "Beta"))
    assert user.project.selected_device is None
    user.press(_row(user, "Beta"), button=RIGHT)
    assert not user.enabled[S.GA_LINK_SHOW_OBJECT]
    user.press(S.GA_LINK_REMOVE)
    assert _linked(user) == ["Alpha", "Delta", "Gamma"]


# -- several links -----------------------------------------------------------------------------


def test_ctrl_and_shift_select_several(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"))
    user.project.selected_device = None
    user.press(_row(user, "Gamma"), CTRL)
    assert _marked(user) == ["Alpha", "Gamma"]
    user.press(_row(user, "Alpha"), CTRL)
    assert _marked(user) == ["Gamma"]
    # The range starts at the one chosen last without Shift.
    user.press(_row(user, "Gamma"), SHIFT)
    assert _marked(user) == ["Alpha", "Beta", "Gamma"]
    user.press(_row(user, "Delta"), CTRL)
    user.press(_row(user, "Gamma"), SHIFT)
    assert _marked(user) == ["Gamma", "Delta"]
    user.press(_row(user, "Alpha"), CTRL)
    user.press(_row(user, "Beta"), CTRL, SHIFT)
    assert _marked(user) == list(_DEVICES)
    # Only a click alone opens the device.
    assert user.project.selected_device is None


def test_the_menu_selects_several_without_keys(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"), button=RIGHT)
    assert not user.enabled[S.GA_SELECT_UP_TO_HERE]
    user.press(S.GA_ADD_TO_SELECTION)
    user.menu(_row(user, "Gamma"), S.GA_SELECT_UP_TO_HERE)
    assert _marked(user) == ["Alpha", "Beta", "Gamma"]
    user.menu(_row(user, "Beta"), S.GA_REMOVE_FROM_SELECTION)
    assert _marked(user) == ["Alpha", "Gamma"]


def test_the_keyboard_selects_without_opening_a_device(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"))
    user.project.selected_device = None
    user.key(KEY.down_arrow)
    assert _marked(user) == ["Beta"]
    user.key(KEY.down_arrow, SHIFT)
    assert _marked(user) == ["Beta", "Gamma"]
    assert user.project.selected_device is None


@pytest.mark.parametrize("keyboard", [False, True])
def test_several_are_removed_in_one_step_after_a_question(
    user: TreeUser, keyboard: bool
) -> None:
    steps = user.steps()
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Gamma"), SHIFT)

    def ask() -> None:
        if keyboard:
            user.hit(KEY.delete)
        else:
            user.menu(_row(user, "Beta"), S.GA_LINKS_REMOVE)

    ask()
    assert S.GA_LINKS_REMOVE_CONFIRM(3).format(count=3) in user.texts
    user.press(S.BTN_CANCEL)
    assert _linked(user) == sorted(_DEVICES)
    ask()
    user.press(S.ML_REMOVE)
    assert _linked(user) == ["Delta"]
    assert user.steps() == steps + 1
    assert _marked(user) == []
    assert user.project.undo()
    assert _linked(user) == sorted(_DEVICES)
    assert user.project.redo()
    assert _linked(user) == ["Delta"]


def test_the_menu_of_several_holds_only_what_acts_on_all(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Beta"), CTRL)
    user.press(_row(user, "Alpha"), button=RIGHT)
    assert S.GA_LINKS_REMOVE in user.drawn
    assert S.GA_LINK_SHOW_OBJECT not in user.drawn
    assert WIDGET_S.GA_SENDING not in user.drawn
    user.hit(KEY.escape)
    # That of another row takes only this one.
    user.menu(_row(user, "Delta"), S.GA_LINK_REMOVE)
    assert _linked(user) == ["Alpha", "Beta", "Gamma"]


def test_none_is_removed_when_one_is_refused(user: TreeUser) -> None:
    _guard(user, "Beta", "Delta")
    steps = user.steps()
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Delta"), SHIFT)
    user.hit(KEY.delete)
    user.press(S.ML_REMOVE)
    assert (_linked(user), user.steps()) == (sorted(_DEVICES), steps)
    (told,) = user.told
    lines = told.splitlines()
    assert lines[0] == M.GA_NONE_REMOVED(2).format(count=2)
    assert [line.rsplit(": ", 1)[1] for line in lines[1:]] == [
        "busy Beta",
        "busy Delta",
    ]
    assert "Beta, " in lines[1] and "Delta, " in lines[2]


def test_the_step_is_named_with_the_number(user: TreeUser) -> None:
    links = [link.id for link in user.project.get_assignments_for_ga(_ga(user, "One"))]
    assert user.project.remove_links([*links[:2], links[0]]) is None
    newest = max(user.project.history(), key=lambda entry: entry.id)
    assert newest.display_text == M.HISTORY_EV_REMOVE_LINKS(2).format(count=2)


def test_the_object_sends_on_its_other_address_after_undo_too(user: TreeUser) -> None:
    project = user.project
    for name in ("Alpha", "Beta"):
        _link(user, name, "Two")

    def sending(address: str) -> list[bool]:
        links = project.get_assignments_for_ga(_ga(user, address))
        return [link.is_sending for link in links]

    before = sending("One"), sending("Two")
    links = project.get_assignments_for_ga(_ga(user, "One"))
    assert project.remove_links([link.id for link in links]) is None
    assert sending("Two") == [True, True]
    assert project.undo()
    assert (sending("One"), sending("Two")) == before


# -- changed elsewhere meanwhile ---------------------------------------------------------------


def test_a_link_that_is_gone_removes_none(user: TreeUser) -> None:
    links = [link.id for link in user.project.get_assignments_for_ga(_ga(user, "One"))]
    steps = user.steps()
    assert user.project.remove_links([links[0], 9999]) == M.ELEMENT_DELETED
    assert (_linked(user), user.steps()) == (sorted(_DEVICES), steps)
    assert user.project.remove_links([]) is None


def test_the_question_leaves_out_a_device_deleted_elsewhere(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Gamma"), SHIFT)
    user.hit(KEY.delete)
    user.project.remove_device(user.id("Beta"))
    user.frames(2)
    assert S.GA_LINKS_REMOVE_CONFIRM(2).format(count=2) in user.texts
    user.press(S.ML_REMOVE)
    links = user.project.get_assignments_for_ga(_ga(user, "One"))
    assert [link.com_object_id for link in links] == [_object(user, "Delta")]
    assert user.told == []


def test_the_question_closes_when_all_are_gone(user: TreeUser) -> None:
    from imgui_bundle import imgui

    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Beta"), CTRL)
    user.hit(KEY.delete)
    user.project.remove_group_address(_ga(user, "One"))
    user.frames(3)
    assert S.ML_REMOVE not in user.drawn
    assert not imgui.get_current_context().open_popup_stack


def test_a_removed_link_is_no_longer_selected(user: TreeUser) -> None:
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Beta"), CTRL)
    links = user.project.get_assignments_for_ga(_ga(user, "One"))
    beta = next(k.id for k in links if k.com_object_id == _object(user, "Beta"))
    assert user.project.remove_links([beta]) is None
    user.frames(2)
    # Nor is it when it comes back.
    assert user.project.undo()
    user.frames(2)
    assert _marked(user) == ["Alpha"]


def test_another_address_or_project_starts_without_a_selection(
    user: TreeUser, tmp_path: Path
) -> None:
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Beta"), CTRL)
    user.press("Two")
    user.press("One")
    assert _marked(user) == []
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Beta"), CTRL)
    user.hit(KEY.delete)
    assert S.ML_REMOVE in user.drawn
    user.project.new(tmp_path / "other.xknx")
    user.frames(3)
    assert S.ML_REMOVE not in user.drawn


def test_the_question_does_not_go_on_in_another_project(
    user: TreeUser, tmp_path: Path
) -> None:
    """A copy of the project has the same ids."""
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Beta"), CTRL)
    path = tmp_path / "p.xknx"
    links = [link.id for link in user.project.get_assignments_for_ga(_ga(user, "One"))]
    # Asked for right before.
    user.panel("group addresses")._linked_objects._remove(tuple(links[:2]))
    user.project.close()
    user.project.open(path)
    assert _linked(user) == sorted(_DEVICES)
    user.frames(3)
    assert S.ML_REMOVE not in user.drawn


def test_a_new_link_with_the_id_of_a_removed_one_is_not_selected(
    user: TreeUser,
) -> None:
    project, one = user.project, _ga(user, "One")
    user.press(_row(user, "Delta"))
    old = project.get_assignments_for_ga(one)[-1].id
    assert project.remove_links([old]) is None
    new = project.link_com_object_to_ga(_object(user, "Delta", 1), one)
    assert new == old
    user.frames(2)
    assert user.selected == {
        label for label in user.selected if "##ga_asg" not in label
    }


def test_all_stays_while_the_project_is_busy(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user.press(_row(user, "Alpha"))
    user.press(_row(user, "Beta"), CTRL)
    user.frames_while_busy()
    assert _marked(user) == ["Alpha", "Beta"]
    # Also when another thread takes the project between the tree and the list.
    linked = user.panel("group addresses")._linked_objects
    with monkeypatch.context() as patch:
        patch.setattr(linked, "_reading", lambda: contextlib.nullcontext(False))
        patch.setattr(linked, "_get_links", lambda _ga: [])
        user.frames(2)
        assert _marked(user) == []
    user.frames()
    assert _marked(user) == ["Alpha", "Beta"]
    user.menu(_row(user, "Beta"), S.GA_LINKS_REMOVE)
    user.frames_while_busy()
    assert S.GA_LINKS_REMOVE_CONFIRM(2).format(count=2) in user.texts
