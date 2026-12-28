"""The switch beside the filter of the Group Addresses tree that leaves only the group addresses no
group object is linked with, and the marks on those something else uses."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._tree_user import (
    KEY,
    SHIFT,
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.plugins.project.ui import group_addresses
from editor_gui.widgets.tests._tree_input import RIGHT
from xknxeditor.app.integrations import Integration
from xknxeditor.app.integrations.home_assistant.service import (
    GroupAddressUsage,
    HomeAssistantService,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.group_links import GroupAddressUse
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import _FIRST

from .tunnel_group_addresses_support import _Site
from .tunnel_group_addresses_support import site as site

_SWITCH = "###ga_only_without_link"
_NAMES = ("One", "Two", "Three", "Four")


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    """1/1/2 Two is linked with an object; 1/1/1 One is used by the function Light."""
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as made:
        _link(made, "Two")
        yield made


def _ga(project: ProjectService, name: str) -> int:
    return next(ga.id for ga in project.group_addresses if ga.name == name)


def _link(user: TreeUser, name: str, index: int = 0) -> int:
    device = user.project.find_device_by_node_id(user.id("Alpha"))
    assert device is not None
    objects = [co.db_id for co in device.com_objects if co.db_id is not None]
    link = user.project.link_com_object_to_ga(objects[index], _ga(user.project, name))
    assert link is not None
    return link


def _shown(user: TreeUser) -> list[str]:
    user.frames(2)
    return [name for name in _NAMES if user.shows(name)]


# -- the switch --------------------------------------------------------------------------------


def test_only_the_addresses_without_a_link_show(user: TreeUser) -> None:
    assert _shown(user) == []  # The groups are closed.
    user.press(_SWITCH)
    assert _shown(user) == ["One", "Three", "Four"]
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_LINK} (3){_SWITCH}"
    user.press(_SWITCH)
    # The groups stay open.
    assert _shown(user) == list(_NAMES)
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_LINK}{_SWITCH}"


def test_it_follows_the_links(user: TreeUser) -> None:
    user.press(_SWITCH)
    link = _link(user, "Four", 1)
    assert _shown(user) == ["One", "Three"]
    # Nor does the group without any of them.
    assert "##gr4" not in "".join(user.drawn)
    assert user.project.remove_links([link]) is None
    assert _shown(user) == ["One", "Three", "Four"]
    for index, name in enumerate(("One", "Three", "Four")):
        _link(user, name, index + 1)
    assert _shown(user) == []
    assert S.GA_ALL_LINKED in user.texts


def test_it_says_that_other_programs_may_use_them(user: TreeUser) -> None:
    hint = S.GA_WITHOUT_LINK_HINT
    user.frames(2)
    assert hint not in user.texts
    user.press(_SWITCH)
    # Also when the text filter hides all of them, and without pointing at anything.
    for text in ("", "nothing"):
        user.filter("group addresses", text)
        assert hint in user.texts
    user.filter("group addresses", "")
    for index, name in enumerate(("One", "Three", "Four")):
        _link(user, name, index + 1)
    user.frames(2)
    assert hint not in user.texts
    user.project.undo()
    user.frames(2)
    assert hint in user.texts
    user.press(_SWITCH)
    assert hint not in user.texts


def test_it_works_together_with_the_text(user: TreeUser) -> None:
    user.press(_SWITCH)
    for name in ("Two", "Four"):
        user.project.set_element_description(
            "group_address", _ga(user.project, name), "lamp"
        )
    user.filter("group addresses", "lamp")
    assert _shown(user) == ["Four"]
    # A group found by its name shows only those in it without a link.
    group = next(r for r in user.project.get_group_range_tree() if r.id == 1)
    user.project.rename_element("group_range", group.children[0].id, "Hall")
    user.filter("group addresses", "hall")
    assert _shown(user) == ["One"]
    user.press(_SWITCH)
    assert _shown(user) == ["One", "Two"]


def test_an_address_asked_for_from_elsewhere_shows(user: TreeUser) -> None:
    user.press(_SWITCH)
    user.project.request_group_address(_ga(user.project, "Four"))
    user.frames(2)
    assert _shown(user) == ["One", "Three", "Four"]
    user.project.request_group_address(_ga(user.project, "Two"))
    user.frames(3)
    assert "Two" in _shown(user) and user.marked() == {"Two"}
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_LINK}{_SWITCH}"


def test_another_project_starts_with_all(user: TreeUser, tmp_path: Path) -> None:
    user.press(_SWITCH)
    user.project.new(tmp_path / "other.xknx")
    user.project.create_group_address("1/1/1", "One")
    user.frames(3)
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_LINK}{_SWITCH}"


def test_the_list_stays_while_the_project_is_busy(user: TreeUser) -> None:
    user.press(_SWITCH)
    user.press("One")
    user.press("Four", SHIFT)
    user.frames_while_busy()
    assert _shown(user) == ["One", "Three", "Four"]
    assert user.marked() == {"One", "Three", "Four"}
    # One asked for meanwhile is not taken for a linked one.
    user.project.request_group_address(_ga(user.project, "Four"))
    user.frames_while_busy()
    assert _shown(user) == ["One", "Three", "Four"]


def test_nothing_is_worked_out_without_a_change(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[str] = []
    svc: Any = user.project._svc
    for name in ("device_links", "all_bus_interface_group_addresses", "space_tree"):
        real = getattr(svc, name)

        def reading(*args: Any, _real: Any = real, _name: str = name) -> Any:
            read.append(_name)
            return _real(*args)

        monkeypatch.setattr(svc, name, reading)
    built: list[object] = []
    text = group_addresses.search_text
    monkeypatch.setattr(
        group_addresses,
        "search_text",
        lambda parts: (built.append(parts), text(parts))[1],
    )
    # Nor while the switch is off.
    user.project.rename_element("group_address", _ga(user.project, "Four"), "Four")
    user.project._bump(structural=False)
    user.frames(3)
    assert read == []
    user.press(_SWITCH)
    read.clear()
    built.clear()
    user.frames(5)
    assert (read, built) == ([], [])
    # Once after a change, however many group addresses there are. The links only if they changed.
    user.project._bump(structural=False)
    user.frames(5)
    assert sorted(read) == ["all_bus_interface_group_addresses", "space_tree"]
    read.clear()
    _link(user, "Four", 1)
    user.frames(5)
    assert sorted(read) == [
        "all_bus_interface_group_addresses",
        "device_links",
        "space_tree",
    ]


# -- what else uses them -----------------------------------------------------------------------


def test_what_a_function_and_the_mark_use(user: TreeUser) -> None:
    project = user.project
    light = GroupAddressUse("function", "Kitchen / Light")
    assert project.group_address_uses() == {_ga(project, "One"): (light,)}
    project.set_element_written_by_another_program(
        "group_address", _ga(project, "Three"), True
    )
    project.rename_element("group_range", 4, "Weather")
    project.set_element_written_by_another_program("group_range", 4, True)
    assert project.group_address_uses() == {
        _ga(project, "One"): (light,),
        _ga(project, "Three"): (GroupAddressUse("another_program"),),
        _ga(project, "Four"): (GroupAddressUse("another_program", "Weather"),),
    }


def test_what_a_tunnel_uses(site: _Site) -> None:
    project = site.project
    assert project.group_address_uses() == {}
    assert site.change(_FIRST, add=[site.ga("1/0/3")]) is not None
    device = project.find_device_by_node_id(site.lines.inside)
    assert device is not None
    name = f"{device.individual_address} {device.display_name}"
    assert project.group_address_uses() == {
        site.ga("1/0/3"): (GroupAddressUse("tunnel", name),)
    }


def test_integrations_come_before_tunnels_and_functions(site: _Site) -> None:
    project = site.project
    ga_id = site.ga("1/0/3")
    raw = next(ga.raw for ga in project.group_addresses if ga.id == ga_id)
    assert site.change(_FIRST, add=[ga_id]) is not None
    light = project.create_function(project.get_space_tree()[0].id, "FT-1", "Light")
    assert light is not None
    project.add_function_group_address(light, ga_id)

    class Timer(Integration):
        name = "timer"
        label = "Timer"

        def uses(self) -> frozenset[int]:
            return frozenset({raw})

    ha = HomeAssistantService(project, lambda: None, persist=False)
    ha.usage = {raw: GroupAddressUsage(sends=True)}
    project.integrations = (Timer(), ha)
    uses = project.group_address_uses()
    assert [use.kind for use in uses[ga_id]] == [
        "timer",
        "home_assistant",
        "tunnel",
        "function",
    ]
    assert project.group_address_uses() is uses


def test_what_home_assistant_uses(user: TreeUser) -> None:
    project = user.project
    service = HomeAssistantService(project, lambda: None, persist=False)
    project.integrations = (service,)
    raw = {ga.name: ga.raw for ga in project.group_addresses}
    assert _ga(project, "Four") not in project.group_address_uses()
    service.usage = {
        raw["Four"]: GroupAddressUsage(users=({"kind": "entity"},)),
        raw["Three"]: GroupAddressUsage(sends=True),
        raw["Two"]: GroupAddressUsage(),
    }
    uses = project.group_address_uses()
    home_assistant = (GroupAddressUse("home_assistant"),)
    assert uses.pop(_ga(project, "One"))
    assert uses == {
        _ga(project, "Four"): home_assistant,
        _ga(project, "Three"): home_assistant,
    }
    # The same set until it tells of others: a frame does not work it out again.
    assert service.uses() is service.uses()


def test_the_texts_name_the_uses(user: TreeUser) -> None:
    user.project.integrations = (
        HomeAssistantService(user.project, lambda: None, persist=False),
    )
    lines = group_addresses._uses_text(
        [
            GroupAddressUse("home_assistant"),
            GroupAddressUse("tunnel", "1.1.5 Gateway"),
            GroupAddressUse("function", "Hall / Light"),
            GroupAddressUse("another_program"),
            GroupAddressUse("another_program", "Weather"),
            GroupAddressUse("unknown"),
        ],
        user.project.integration_label,
    ).splitlines()
    assert lines == [
        "Home Assistant",
        S.GA_USE_TUNNEL.format(device="1.1.5 Gateway"),
        S.GA_USE_FUNCTION.format(name="Hall / Light"),
        S.GA_WRITTEN_BY_ANOTHER_PROGRAM,
        f"{S.GA_WRITTEN_BY_ANOTHER_PROGRAM} (Weather)",
        "unknown",
    ]


def test_those_used_are_marked_and_say_by_what(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    from imgui_bundle import imgui

    marks: list[imgui.ImVec2] = []
    greyed: list[str] = []
    tips: list[str] = []
    colored, disabled = imgui.text_colored, imgui.text_disabled

    def text_colored(color: Any, text: str) -> None:
        colored(color, text)
        if text == S.GA_USED_ELSEWHERE:
            marks.append(imgui.get_item_rect_min())

    def text_disabled(text: str) -> None:
        greyed.append(text)
        disabled(text)

    monkeypatch.setattr(imgui, "text_colored", text_colored)
    monkeypatch.setattr(imgui, "text_disabled", text_disabled)
    monkeypatch.setattr(imgui, "set_tooltip", tips.append)
    used = S.GA_USE_FUNCTION.format(name="Kitchen / Light")
    user.press(_SWITCH)
    marks.clear()
    user.frames()
    # Only on One, in its row.
    (mark,) = marks
    low, high = user.drawn[user.label("One")]
    assert low.y <= mark.y <= high.y
    imgui.get_io().add_mouse_pos_event(mark.x + 3, mark.y + 3)
    tips.clear()
    user.frames(3)
    assert tips[-1] == used
    # On touch, the menu tells.
    greyed.clear()
    user.press("One", button=RIGHT)
    assert used in greyed
    user.hit(KEY.escape)
    greyed.clear()
    user.press("Three", button=RIGHT)
    assert used not in greyed


def test_the_question_before_deleting_tells_how_many_are_used(user: TreeUser) -> None:
    user.press(_SWITCH)
    user.press("One")
    user.press("Four", SHIFT)
    steps = user.steps()
    user.hit(KEY.delete)
    assert S.GA_DELETE_SEVERAL_CONFIRM(3).format(count=3) in user.texts
    assert S.GA_DELETE_SEVERAL_USED(1).format(count=1) in user.texts
    user.press(S.CONTEXT_DELETE)
    assert [ga.name for ga in user.project.group_addresses] == ["Two"]
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert _shown(user) == ["One", "Three", "Four"]
    # Nothing is said when none is.
    user.press("Three")
    user.press("Four", SHIFT)
    user.hit(KEY.delete)
    assert S.GA_DELETE_SEVERAL_CONFIRM(2).format(count=2) in user.texts
    assert not any("Home Assistant" in text for text in user.texts)
