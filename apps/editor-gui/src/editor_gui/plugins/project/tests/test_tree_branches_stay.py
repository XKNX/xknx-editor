"""The branches of the project trees stay open or closed as the user left them, whatever happens to
their names and counts, and are as before once a filter is cleared."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Protocol

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import mass_linker

from ._mass_linker_window import MassLinkerWindow
from ._tree_user import TreeUser, build_project, tree_user


class _Users(Protocol):
    def __call__(self, *trees: str) -> TreeUser: ...


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def at(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Users]:
    """The user at the trees named."""
    entered: list[AbstractContextManager[TreeUser]] = []

    def enter(*trees: str) -> TreeUser:
        entered.append(tree_user(monkeypatch, files, tmp_path, *trees))
        return entered[-1].__enter__()

    yield enter
    for context in entered:
        context.__exit__(None, None, None)


def _rows(user: TreeUser) -> list[str]:
    """What the tree shows, by the ids of the rows: the names and counts may change."""
    user.frames(3)
    return [label.rsplit("#", 1)[1] for label in user.drawn if "##" in label]


# The branches to open or close first (by default those of Group Addresses, the trades, the
# functions and Unassigned in Buildings are closed, all others open), then what is renamed.
_RENAMED = [
    ("group addresses", ("##gr1", "##gr2"), "group_range", 1),
    ("group addresses", ("##gr1", "##gr2"), "group_range", 2),
    ("buildings", (), "space", 1),
    ("buildings", ("##sp4", "##sp5"), "space", 1),
    ("buildings", ("##fn1", "##sp5"), "space", 2),
    ("buildings", ("##fn1",), "space", 4),
    ("buildings", ("##sp4",), "space", 4),
    ("buildings", ("##trade1",), "trade", 1),
    ("buildings", ("##fn1",), "function", 1),
    ("topology", ("##line_4",), "area", 2),
    ("topology", ("##area_2",), "area", 2),
    ("topology", ("##line_4",), "line", 4),
    ("topology", ("##segment_5",), "line", 4),
    ("topology", ("##segment_5",), "segment", 5),
]


@pytest.mark.parametrize(("tree", "toggled", "kind", "ident"), _RENAMED)
# A name may end with the character that starts an id, or hold an id.
@pytest.mark.parametrize("name", ["Another Name", "Another #", "No. ###4"])
def test_renaming_leaves_the_branches_as_they_are(
    at: _Users, tree: str, toggled: tuple[str, ...], kind: str, ident: int, name: str
) -> None:
    user = at(tree)
    for row in toggled:
        user.arrow(row)
    # Building parts are sorted by name.
    rows = sorted(_rows(user))
    steps = user.steps()
    if kind == "space":
        user.project.rename_space(ident, name)
    else:
        user.project.rename_element(kind, ident, name)
    assert user.steps() == steps + 1
    assert sorted(_rows(user)) == rows
    assert user.project.undo()
    assert sorted(_rows(user)) == rows
    assert user.project.redo()
    assert sorted(_rows(user)) == rows


@pytest.mark.parametrize("opened", [True, False])
def test_unassigned_stays_while_devices_are_sorted_into_rooms(
    at: _Users, opened: bool
) -> None:
    user = at("buildings")
    others = ("Delta", "Echo", "Foxtrot")
    if opened:
        user.arrow("##unassigned")
        user.drag("Gamma", "Hall")
    else:
        user.project.set_device_space(user.id("Gamma"), 5)
        user.frames(3)

    def shown() -> list[bool]:
        user.frames(3)
        return [user.shows(name) for name in others]

    assert user.label("##unassigned").startswith(f"{S.SPACES_UNASSIGNED_TITLE} (3)")
    assert user.shows("Gamma")
    assert shown() == [opened] * 3
    assert user.project.undo()
    assert shown() == [opened] * 3
    assert user.label("##unassigned").startswith(f"{S.SPACES_UNASSIGNED_TITLE} (4)")
    assert user.shows("Gamma") is opened
    assert user.project.redo()
    assert shown() == [opened] * 3


@pytest.mark.parametrize("opened", [True, False])
def test_devices_on_no_line_stay_as_they_are(at: _Users, opened: bool) -> None:
    user = at("topology")
    if not opened:
        user.arrow("##unassigned")
    assert user.shows("Golf") is opened
    user.project.unlink_device(user.id("Echo"))
    user.frames(3)
    assert user.label("##unassigned").startswith(S.DEVICE_UNASSIGNED.format(count=2))
    assert user.shows("Golf") is user.shows("Echo") is opened
    assert user.project.undo()
    user.frames(3)
    assert user.shows("Golf") is opened
    assert user.shows("Echo")


# The branches to open or close first, and texts that find something in some of them.
_FILTERED = [
    ("group addresses", ("##gr1", "##gr2"), ("three", "four", "o")),
    ("group addresses", (), ("one",)),
    ("buildings", ("##sp5", "##trade1"), ("beta", "kitchen", "alpha")),
    ("buildings", ("##sp2",), ("beta",)),
    ("buildings", (), ("foxtrot", "g")),
    ("buildings", ("##unassigned",), ("foxtrot", "beta")),
    ("topology", ("##line_4", "##unassigned"), ("golf", "foxtrot", "a")),
    ("topology", ("##segment_5", "##area_2"), ("foxtrot", "delta")),
    ("topology", (), ("golf",)),
]


@pytest.mark.parametrize(("tree", "toggled", "texts"), _FILTERED)
def test_clearing_the_filter_brings_back_the_branches(
    at: _Users, tree: str, toggled: tuple[str, ...], texts: tuple[str, ...]
) -> None:
    user = at(tree)
    for row in toggled:
        user.arrow(row)
    rows = _rows(user)
    # One text after the other, and each on its own.
    for text in (*texts, "", *(part for each in texts for part in (each, ""))):
        user.filter(tree, text)
        if text:
            word = text if len(text) == 1 else text.capitalize()
            assert len(word) == 1 or user.shows(word)
        else:
            assert _rows(user) == rows
    # They open and close as ever.
    if toggled:
        user.arrow(toggled[-1])
        assert _rows(user) != rows
        user.arrow(toggled[-1])
        assert _rows(user) == rows


def test_what_is_shown_while_filtering_stays_shown(at: _Users) -> None:
    """A room asked for from elsewhere, which the filter shows too."""
    user = at("buildings")
    user.arrow("##sp2")
    assert not user.shows("Kitchen")
    user.filter("buildings", "Kitchen")
    user.project.request_building_element("space", 4)
    user.frames(3)
    user.filter("buildings", "")
    assert user.shows("Kitchen") and user.shows("Hall")


@pytest.mark.parametrize(
    ("tree", "rows", "kind", "inside"),
    [
        ("group addresses", ("##gr2", "##gr3"), "group_range", ("One", "Three")),
        ("buildings", ("##sp4", "##sp5"), "space", ("Alpha", "Beta")),
        ("topology", ("##line_3", "##line_4"), "line", ("Alpha", "Delta")),
    ],
)
def test_the_same_name_does_not_open_both(
    at: _Users, tree: str, rows: tuple[str, str], kind: str, inside: tuple[str, str]
) -> None:
    user = at(tree)
    if tree == "group addresses":
        for row in ("##gr1", *rows):
            user.arrow(row)
    for row in rows:
        ident = int("".join(filter(str.isdigit, row)))
        if kind == "space":
            user.project.rename_space(ident, "Same")
        else:
            user.project.rename_element(kind, ident, "Same")
    user.frames(3)
    assert [user.shows(name) for name in inside] == [True, True]
    user.arrow(rows[0])
    assert [user.shows(name) for name in inside] == [False, True]
    user.arrow(rows[1])
    user.arrow(rows[0])
    assert [user.shows(name) for name in inside] == [True, False]


def test_the_groups_to_link_a_function_with_stay_open(at: _Users) -> None:
    user = at("buildings")
    user.menu("##fn1", S.SPACES_FN_LINK)
    user.arrow("##fngr1")
    user.arrow("##fngr2")
    rows = _rows(user)
    assert any(row.startswith("fngapick") for row in rows)
    for ident in (1, 2):
        user.project.rename_group_range(ident, "Another Name")
        assert _rows(user) == rows
    panel = user.panel("buildings")
    panel._link_filter = "four"
    assert _rows(user) != rows
    panel._link_filter = ""
    assert _rows(user) == rows


def test_the_devices_to_pick_objects_from_stay_closed(
    at: _Users, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = at("topology").project
    window = MassLinkerWindow(monkeypatch, project)
    real: Any = mass_linker.tree_node
    open_nodes: dict[str, bool] = {}

    def tree_node(label: str, *args: Any) -> bool:
        opened = real(label, *args)
        low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
        # On its arrow.
        window._places[label.rsplit("#", 1)[1]] = low.x + 9, (low.y + high.y) / 2
        open_nodes[label.rsplit("#", 1)[1]] = opened
        return opened

    monkeypatch.setattr(mass_linker, "tree_node", tree_node)
    window.click(S.ML_ADD_OBJECTS)
    first = f"dev{project.devices[0].node_id}"
    window.click(first)
    assert [node for node, opened in open_nodes.items() if not opened] == [first]
    project.set_device_name(project.devices[0].node_id, "Alpha", "Another Name")
    window.frame(3)
    assert [node for node, opened in open_nodes.items() if not opened] == [first]
