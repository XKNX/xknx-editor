"""Topology, Buildings and Group Addresses look after a restart as the user left them, for each
project on its own."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tree_branches
from editor_gui.plugins.project.ui.tree_branches import TreeBranches, branches_file
from xknxeditor.app import settings
from xknxeditor.proj.core.medium import MEDIUM_TP

from ._tree_user import TreeUser, build_project, tree_user

TREES = ("topology", "buildings", "group addresses")
# For each tree: branches to open or close, and one others are in.
_TOGGLED = {
    "topology": ("##area_3", "##line_4", "##unassigned"),
    "buildings": ("##sp4", "##fn1", "##trade1", "##unassigned"),
    "group addresses": ("##gr1", "##gr2"),
}
_ROOTS = {
    "topology": "##area_2",
    "buildings": "##spaces_root",
    "group addresses": "##gr1",
}

Start = Callable[..., TreeUser]


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def start(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Start]:
    """Start the editor with the trees named, ending the one before."""
    running: list[AbstractContextManager[TreeUser]] = []

    def end() -> None:
        while running:
            running.pop().__exit__(None, None, None)

    def begin(*trees: str) -> TreeUser:
        end()
        # Each start draws anew: nothing patched for the one before.
        monkeypatch.undo()
        running.append(tree_user(monkeypatch, files, tmp_path, *trees))
        return running[-1].__enter__()

    yield begin
    end()


def _rows(user: TreeUser) -> list[str]:
    user.frames(3)
    return [label.rsplit("#", 1)[1] for label in user.drawn if "##" in label]


def _toggle(user: TreeUser, tree: str) -> list[str]:
    before = _rows(user)
    for row in _TOGGLED[tree]:
        if any(label.endswith(row) for label in user.drawn):
            user.arrow(row)
    after = _rows(user)
    assert after != before
    return after


def _stored(user: TreeUser) -> dict[str, Any]:
    file = branches_file(user.project.ensure_guid())
    return json.loads(file.read_text("utf-8")) if file.exists() else {}


@pytest.mark.parametrize("tree", TREES)
def test_a_tree_looks_after_a_restart_as_it_was_left(start: Start, tree: str) -> None:
    user = start(tree)
    steps, key = user.steps(), user.project.state_key()
    left = _toggle(user, tree)
    # Nothing of it is in the project.
    assert user.steps() == steps and user.project.state_key() == key
    user = start(tree)
    assert _rows(user) == left
    assert user.project.state_key() == key


@pytest.mark.parametrize("tree", TREES)
def test_a_branch_inside_a_closed_one_is_remembered(start: Start, tree: str) -> None:
    outer, inner = {
        "topology": ("##area_2", "##line_4"),
        "buildings": ("##spaces_root", "##sp4"),
        "group addresses": ("##gr1", "##gr2"),
    }[tree]
    user = start(tree)
    if tree == "group addresses":
        user.arrow(outer)
    user.arrow(inner)
    left = _rows(user)
    user.arrow(outer)
    user = start(tree)
    assert not any(label.endswith(inner) for label in user.drawn)
    user.arrow(outer)
    assert _rows(user) == left


@pytest.mark.parametrize("tree", TREES)
def test_only_what_differs_from_the_first_start_is_stored(
    start: Start, tree: str
) -> None:
    user = start(tree)
    assert _stored(user) == {}
    root = _ROOTS[tree]
    user.arrow(root)
    assert list(_stored(user).values()) == [[root.lstrip("#")]]
    user.arrow(root)
    assert _stored(user) == {}


@pytest.mark.parametrize("tree", TREES)
def test_every_project_has_a_state_of_its_own(
    start: Start, tmp_path: Path, tree: str
) -> None:
    # Two projects with the same ids and different GUIDs.
    other = tmp_path / "other"
    other.mkdir()
    build_project(other)
    user = start(tree)
    first = tmp_path / "p.xknx"
    at_first = _rows(user)
    left = _toggle(user, tree)
    user.project.open(other / "p.xknx")
    assert _rows(user) == at_first
    user.arrow(_ROOTS[tree])
    others = _rows(user)
    assert others not in (at_first, left)
    user.project.open(first)
    assert _rows(user) == left
    user.project.open(other / "p.xknx")
    assert _rows(user) == others


@pytest.mark.parametrize("tree", TREES)
def test_save_as_goes_on_with_the_same_branches(
    start: Start, tmp_path: Path, tree: str
) -> None:
    user = start(tree)
    left = _toggle(user, tree)
    user.project.save_as(tmp_path / "copy.xknx")
    assert _rows(user) == left


def _delete_and_add(user: TreeUser, tree: str) -> str:
    """Delete an element opened or closed and add another one, which gets its id in Topology and
    Group Addresses. The name of what is in the new one."""
    project = user.project
    if tree == "topology":
        area = project.get_areas()[-1]
        project.remove_area(area.id)
        user.frames(3)
        assert project.create_area(5, "New", MEDIUM_TP) == area.id
        project.create_line(area.id, 1, "Inside", MEDIUM_TP)
        return "Inside"
    if tree == "buildings":
        upper = project.create_space(1, "Floor", "Last")
        assert upper is not None
        project.create_space(upper, "Room", "Old")
        user.frames(3)
        user.arrow(f"##sp{upper}")
        assert not user.shows("Old")
        project.remove_space(upper)
        user.frames(3)
        new = project.create_space(1, "Floor", "New")
        assert new is not None
        project.create_space(new, "Room", "Inside")
        return "Inside"
    last = project.create_group_range(None, "Last", 5)
    assert last is not None
    project.create_group_range(last, "Old", 1)
    user.frames(3)
    user.arrow(f"##gr{last}")
    assert user.shows("Old")
    project.remove_group_range(last)
    user.frames(3)
    assert project.create_group_range(None, "New", 5) == last
    project.create_group_range(last, "Inside", 1)
    return "Inside"


@pytest.mark.parametrize("tree", TREES)
def test_a_new_element_does_not_take_over_from_a_deleted_one(
    start: Start, tree: str
) -> None:
    user = start(tree)
    if tree == "topology":
        area = user.project.get_areas()[-1]
        user.project.create_line(area.id, 1, "Old", MEDIUM_TP)
        user.arrow(f"##area_{area.id}")
        assert not user.shows("Old") and _stored(user)
    inside = _delete_and_add(user, tree)
    user.frames(3)
    assert user.shows(inside) is (tree != "group addresses")
    assert _stored(user) == {}


@pytest.mark.parametrize("tree", TREES)
def test_what_was_deleted_elsewhere_is_ignored_and_forgotten(
    start: Start, tree: str
) -> None:
    user = start(tree)
    at_first = _rows(user)
    file = branches_file(user.project.ensure_guid())
    key = tree.replace(" ", "_")
    gone = {"topology": "area_99", "buildings": "sp99", "group addresses": "gr99"}
    settings.save_settings(f"tree_branches/{file.stem}", {key: [gone[tree], 7, None]})
    user = start(tree)
    assert _rows(user) == at_first
    assert _stored(user) == {}


@pytest.mark.parametrize("tree", TREES)
def test_what_only_the_filter_opened_is_not_stored(start: Start, tree: str) -> None:
    closed, text, found = {
        "topology": ("##line_4", "delta", "Delta"),
        "buildings": ("##sp4", "alpha", "Alpha"),
        "group addresses": (None, "three", "Three"),
    }[tree]
    user = start(tree)
    if closed is not None:
        user.arrow(closed)
    left, stored = _rows(user), _stored(user)
    user.filter(tree, text)
    assert user.shows(found)
    # Its arrow does nothing while the filter holds it open.
    user.arrow("##sp2" if tree == "buildings" else _ROOTS[tree])
    assert user.shows(found)
    user.filter(tree, "")
    assert user.shows(found)
    assert _stored(user) == stored
    assert _rows(start(tree)) == left


def test_what_only_a_jump_opened_is_not_stored(start: Start) -> None:
    user = start("group addresses", "buildings")
    user.arrow("##sp2")
    left, stored = _rows(user), _stored(user)
    three = next(g for g in user.project.group_addresses if g.name == "Three")
    user.project.request_group_address(three.id)
    user.frames(3)
    assert user.shows("Three")
    user.project.request_building_element("space", 4)
    user.frames(3)
    assert user.shows("Kitchen")
    assert _stored(user) == stored
    assert _rows(start("group addresses", "buildings")) == left


@pytest.mark.parametrize("tree", TREES)
def test_expand_all_and_collapse_all(start: Start, tree: str) -> None:
    user = start(tree)
    root, steps = _ROOTS[tree], user.steps()
    user.menu(root, S.PLUGIN_PARAMS_EXPAND_ALL)
    expanded = _rows(user)
    inside = {
        "topology": ("Alpha", "Foxtrot", "Golf"),
        "buildings": ("Kitchen", "Light", "One", "Lighting", "Gamma"),
        "group addresses": ("One", "Three", "Four"),
    }[tree]
    assert all(map(user.shows, inside))
    assert _rows(start(tree)) == expanded
    user = start(tree)
    user.menu(root, S.PLUGIN_PARAMS_COLLAPSE_ALL)
    collapsed = _rows(user)
    assert not any(map(user.shows, inside))
    # What is in it is closed too.
    user.arrow(root)
    assert not any(map(user.shows, inside))
    user.arrow(root)
    user = start(tree)
    assert _rows(user) == collapsed
    assert user.steps() == steps
    # In the empty space below the rows too.
    window = user.window
    user.click(300, window.size.y - 30, button=1)
    user.press(S.PLUGIN_PARAMS_EXPAND_ALL)
    assert _rows(user) == expanded


@pytest.mark.parametrize("tree", TREES)
def test_all_are_left_alone_while_a_filter_opens_them(start: Start, tree: str) -> None:
    user = start(tree)
    user.filter(tree, "alpha" if tree != "group addresses" else "one")
    stored = _stored(user)
    user.press(_ROOTS[tree], button=1)
    assert user.enabled[S.PLUGIN_PARAMS_COLLAPSE_ALL] is False
    assert user.enabled[S.PLUGIN_PARAMS_EXPAND_ALL] is False
    assert _stored(user) == stored


@pytest.mark.parametrize("tree", TREES)
@pytest.mark.parametrize(
    "content", [b"", b"{", b"\xff\xfe", b"[]", b'{"topology": 3}', b'{"buildings": {}}']
)
def test_a_damaged_file_leaves_the_trees_as_at_the_first_start(
    start: Start, tree: str, content: bytes
) -> None:
    user = start(tree)
    at_first = _rows(user)
    file = branches_file(user.project.ensure_guid())
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(content)
    user = start(tree)
    assert _rows(user) == at_first
    left = _toggle(user, tree)
    assert _rows(start(tree)) == left


def test_a_folder_in_place_of_the_file_does_no_harm(start: Start) -> None:
    user = start("topology")
    at_first = _rows(user)
    branches_file(user.project.ensure_guid()).mkdir(parents=True)
    user = start("topology")
    assert _rows(user) == at_first
    user.arrow("##line_4")
    assert not user.shows("Delta")


@pytest.mark.parametrize("tree", TREES)
def test_nothing_is_forgotten_while_the_project_is_busy(
    start: Start, tree: str
) -> None:
    user = start(tree)
    left = _toggle(user, tree)
    stored = _stored(user)
    user.project.set_device_name(user.id("Alpha"), "Alpha", "Alpha")
    user.frames_while_busy()
    assert _rows(user) == left
    assert _stored(user) == stored


def test_a_moved_branch_stays_closed(start: Start) -> None:
    user = start("buildings")
    user.arrow("##sp4")
    assert not user.shows("Alpha")
    upper = next(
        s.id for s in user.project.get_space_tree()[0].children if s.name == "Upper"
    )
    user.project.move_space(4, upper)
    user.frames(3)
    assert user.shows("Kitchen") and not user.shows("Alpha")
    assert _stored(user) == {"buildings": ["sp4"]}


class _Window:
    """A tree of another editor with the project ``guid``."""

    def __init__(self, guid: str) -> None:
        self.tree = TreeBranches("topology", get_project=lambda: guid)
        self.tree.begin(lambda: [("area_1", True), ("area_2", True)])

    def collapse(self) -> None:
        self.tree._set_all(False)  # pyright: ignore[reportPrivateUsage]
        self.tree.end()


def _keys(guid: str) -> Any:
    file = branches_file(guid)
    return json.loads(file.read_text("utf-8")) if file.exists() else None


def test_two_editors_with_different_projects_keep_both() -> None:
    first, second = _Window("first"), _Window("second")
    first.collapse()
    second.collapse()
    both = {"topology": ["area_1", "area_2"]}
    assert _keys("first") == _keys("second") == both


def test_the_projects_not_used_for_the_longest_time_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tree_branches, "MAX_PROJECTS", 3)
    shutil.rmtree(branches_file("").parent, ignore_errors=True)
    for age, guid in enumerate(("c", "b", "a")):
        _Window(guid).collapse()
        os.utime(branches_file(guid), (1000 - age, 1000 - age))
    # Opened again, "a" is used now.
    _Window("a")
    _Window("new").collapse()
    kept = {guid for guid in ("a", "b", "c", "new") if _keys(guid) is not None}
    assert kept == {"a", "c", "new"}
