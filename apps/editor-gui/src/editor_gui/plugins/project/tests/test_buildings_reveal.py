"""The Buildings tree shows and selects a building part or function another view asks for (the
command palette), wherever it is."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from ._tree_user import TreeUser, build_project, tree_user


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


def _ids(user: TreeUser) -> tuple[int, int]:
    """The room Kitchen and its function Light."""
    ground = user.project.get_space_tree()[0].children[0]
    (kitchen,) = [room for room in ground.children if room.name == "Kitchen"]
    return kitchen.id, kitchen.functions[0].id


def _ask(user: TreeUser, kind: str) -> None:
    user.project.request_building_element(kind, _ids(user)[kind == "function"])
    user.frames(3)


_ROWS = {"space": "Kitchen", "function": "Light]"}


@pytest.mark.parametrize("kind", ["space", "function"])
@pytest.mark.parametrize("closed", ["Kitchen", "Ground", "Buildings"])
def test_what_it_is_in_opens(user: TreeUser, kind: str, closed: str) -> None:
    user.arrow(closed)
    _ask(user, kind)
    assert user.marked() == {_ROWS[kind]}
    space, function = _ids(user)
    if kind == "space":
        assert user.project.selected_space_id == space
    else:
        assert user.project.selected_element == ("function", function)
        assert user.project.selected_space_id is None
    # Once: it can be closed again.
    user.arrow("Buildings")
    user.frames(3)
    assert not user.shows("Ground")


@pytest.mark.parametrize("kind", ["space", "function"])
def test_a_filter_that_hides_it_is_cleared(user: TreeUser, kind: str) -> None:
    user.filter("buildings", "Beta")
    assert not user.shows("Kitchen")
    _ask(user, kind)
    assert user.marked() == {_ROWS[kind]}
    assert user.panel("buildings")._filter_text == ""


@pytest.mark.parametrize(
    ("kind", "text"), [("space", "Alpha"), ("function", "kitch"), ("function", "light")]
)
def test_a_filter_that_shows_it_stays(user: TreeUser, kind: str, text: str) -> None:
    user.filter("buildings", text)
    _ask(user, kind)
    assert user.marked() == {_ROWS[kind]}
    assert user.panel("buildings")._filter_text == text


@pytest.mark.parametrize("kind", ["space", "function"])
def test_it_is_scrolled_to(user: TreeUser, kind: str) -> None:
    building = user.project.get_space_tree()[0].id
    with user.project.one_undo_step():
        for number in range(60):
            floor = user.project.create_space(building, "Floor", f"F{number}")
        room = user.project.create_space(floor, "Room", "Attic")
        assert room is not None
        function = user.project.create_function(room, "FT-0", "Fan")
        for number in range(60):
            user.project.create_space(building, "Floor", f"G{number}")
    assert function is not None
    user.frames(3)
    assert user.window.scroll.y == 0
    user.project.request_building_element(kind, room if kind == "space" else function)
    user.frames(4)
    (row,) = user.selected
    low, high = user.drawn[row]
    inner = user.window.inner_rect
    assert inner.min.y <= low.y and high.y <= inner.max.y


@pytest.mark.parametrize("kind", ["space", "function"])
def test_one_that_is_gone_changes_nothing(user: TreeUser, kind: str) -> None:
    ident = _ids(user)[kind == "function"]
    user.press("Hall")
    user.filter("buildings", "Hall")
    user.project.request_building_element(kind, ident)
    if kind == "space":
        user.project.remove_space(ident)
    else:
        user.project.remove_function(ident)
    user.frames(3)
    assert user.marked() == {"Hall"}
    assert user.panel("buildings")._filter_text == "Hall"


def test_a_request_waits_while_the_project_is_busy(user: TreeUser) -> None:
    space, _function = _ids(user)
    user.project.request_building_element("space", space)
    user.frames_while_busy()
    assert user.marked() == {"Kitchen"}
