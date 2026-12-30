"""The question before a main or middle group is deleted tells what goes with it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.service import ProjectService

from ._tree_user import TreeUser, build_project, tree_user

# Main group 1 with the middle groups 1/1 (One, which the function Light uses, and Two) and 1/2
# (Three); main group 2 with 2/1 (Four).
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


def _ga(user: TreeUser, name: str) -> int:
    return next(ga.id for ga in user.project.group_addresses if ga.name == name)


def _link(user: TreeUser, *names: str) -> None:
    """Link a group object of Alpha of its own with each of the group addresses ``names``."""
    device = user.project.find_device_by_node_id(user.id("Alpha"))
    assert device is not None
    objects = [co.db_id for co in device.com_objects if co.db_id is not None]
    for name, object_id in zip(names, objects, strict=False):
        assert user.project.link_com_object_to_ga(object_id, _ga(user, name))


def _told(user: TreeUser) -> list[str]:
    """What the question says now."""
    user.texts.clear()
    user.frames()
    known = {
        S.GA_FOLDER_DELETE_CONFIRM,
        S.GA_FOLDER_DELETE_EMPTY,
        S.GA_FOLDER_DELETE_NO_ADDRESSES,
        S.GA_DELETE_SEVERAL_NO_LINKS,
        *(
            text(n).format(count=n)
            for n in range(1, 10)
            for text in (
                S.GA_FOLDER_DELETE_GROUPS,
                S.GA_FOLDER_DELETE_ADDRESSES,
                S.GA_DELETE_SEVERAL_LINKS,
                S.GA_DELETE_SEVERAL_USED,
            )
        ),
    }
    return [text for text in user.texts if text in known]


def test_the_groups_below_count_too(user: TreeUser) -> None:
    _link(user, "One", "Three", "Four")
    state, steps = user.state(), user.steps()
    user.menu(_MAIN_1, S.CONTEXT_DELETE)
    assert _told(user) == [
        S.GA_FOLDER_DELETE_CONFIRM,
        S.GA_FOLDER_DELETE_GROUPS(2).format(count=2),
        S.GA_FOLDER_DELETE_ADDRESSES(3).format(count=3),
        S.GA_DELETE_SEVERAL_LINKS(2).format(count=2),
        S.GA_DELETE_SEVERAL_USED(1).format(count=1),
    ]
    assert user.state() == state
    # Deleted in one step, without another question.
    user.press(S.CONTEXT_DELETE)
    assert [ga.name for ga in user.project.group_addresses] == ["Four"]
    assert user.steps() == steps + 1
    assert _told(user) == []
    assert user.project.undo()
    assert user.state() == state


def test_a_group_without_links_or_uses(user: TreeUser) -> None:
    user.menu(_MIDDLE_12, S.CONTEXT_DELETE)
    assert _told(user) == [
        S.GA_FOLDER_DELETE_CONFIRM,
        S.GA_FOLDER_DELETE_ADDRESSES(1).format(count=1),
        S.GA_DELETE_SEVERAL_NO_LINKS,
    ]


def test_an_empty_group_is_called_empty(user: TreeUser) -> None:
    user.project.remove_group_address(_ga(user, "Four"))
    user.frames(2)
    # Only empty groups are in the main group.
    user.menu(_MAIN_2, S.CONTEXT_DELETE)
    assert _told(user) == [
        S.GA_FOLDER_DELETE_CONFIRM,
        S.GA_FOLDER_DELETE_GROUPS(1).format(count=1),
        S.GA_FOLDER_DELETE_NO_ADDRESSES,
    ]
    user.press(S.BTN_CANCEL)
    user.menu(_MIDDLE_21, S.CONTEXT_DELETE)
    assert _told(user) == [S.GA_FOLDER_DELETE_EMPTY]
    user.press(S.CONTEXT_DELETE)
    assert user.project.group_range_contents(5) is None


def test_it_is_counted_again_only_after_a_change(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    counted: list[int] = []
    count = ProjectService.group_address_link_count

    def spy(self: ProjectService, ga_ids: tuple[int, ...]) -> int:
        counted.append(len(ga_ids))
        return count(self, ga_ids)

    monkeypatch.setattr(ProjectService, "group_address_link_count", spy)
    user.menu(_MIDDLE_12, S.CONTEXT_DELETE)
    user.frames(5)
    assert counted == [1]
    # A link made elsewhere (over MCP) while the question is open.
    _link(user, "Three")
    user.frames(5)
    assert counted == [1, 1]
    assert S.GA_DELETE_SEVERAL_LINKS(1).format(count=1) in _told(user)
    # So is a function that uses the group address from now on.
    function = user.project.create_function(
        user.project.get_space_tree()[0].id, "FT-0", "Blinds"
    )
    assert function is not None
    user.project.add_function_group_address(function, _ga(user, "Three"))
    assert S.GA_DELETE_SEVERAL_USED(1).format(count=1) in _told(user)


def test_the_numbers_stay_while_the_project_is_busy(user: TreeUser) -> None:
    user.menu(_MIDDLE_11, S.CONTEXT_DELETE)
    told = _told(user)
    assert S.GA_FOLDER_DELETE_ADDRESSES(2).format(count=2) in told
    user.texts.clear()
    user.frames_while_busy()
    assert S.GA_FOLDER_DELETE_EMPTY not in user.texts
    assert S.GA_FOLDER_DELETE_ADDRESSES(2).format(count=2) in user.texts
    assert _told(user) == told
