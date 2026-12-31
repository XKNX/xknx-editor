"""The filter of the Group Addresses tree finds group addresses by their data type, and the switch
beside it leaves only those that have none, with real key presses and clicks."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._tree_user import (
    KEY,
    SHIFT,
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.plugins.project.ui import group_address_dialogs, group_addresses
from xknxeditor.app.dpt_formats import TypeNames

_SWITCH = "###ga_only_without_type"
_LINK_SWITCH = "###ga_only_without_link"
_NAMES = ("One", "Two", "Three", "Four")
_ENGLISH = {"DPST-9-1": "temperature (°C)", "DPST-1-1": "switch"}
_GERMAN = TypeNames(_ENGLISH, {"DPST-9-1": "Temperatur in Grad"})


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    """1/1/2 Two is a 9.001, 1/2/1 Three a 1 without a subtype; the other two have no type."""
    with tree_user(monkeypatch, files, tmp_path, "group addresses") as made:
        made.project.set_group_address_dpt(_ga(made, "Two"), "DPST-9-1")
        made.project.set_group_address_dpt(_ga(made, "Three"), "DPT-1")
        for row in ("##gr1", "##gr2", "##gr3", "##gr4", "##gr5"):
            made.arrow(row)
        yield made


def _ga(user: TreeUser, name: str) -> int:
    return next(ga.id for ga in user.project.group_addresses if ga.name == name)


def _shown(user: TreeUser) -> list[str]:
    user.frames(2)
    return [name for name in _NAMES if user.shows(name)]


def _found(user: TreeUser, text: str) -> list[str]:
    user.filter("group addresses", text)
    return _shown(user)


def _link(user: TreeUser, name: str) -> None:
    device = user.project.find_device_by_node_id(user.id("Alpha"))
    assert device is not None
    object_id = device.com_objects[0].db_id
    assert object_id is not None
    assert user.project.link_com_object_to_ga(object_id, _ga(user, name)) is not None


def _speak(user: TreeUser, names: dict[str, str]) -> None:
    user.panel("group addresses")._dpt_names = lambda: names


# -- the text ----------------------------------------------------------------------------------


def test_the_number_and_the_name_of_the_type_are_found(user: TreeUser) -> None:
    assert _found(user, "9.001") == ["Two"]
    assert _found(user, "TEMPERATURE") == ["Two"]
    # A main type alone, as the row's tooltip writes it.
    assert _found(user, "1.xxx") == ["Three"]
    # Together with other words, in any order, also with one of the group.
    assert _found(user, "temperature two") == ["Two"]
    assert _found(user, "1/1/2 9.001") == ["Two"]
    assert _found(user, "temperature one") == []
    group = user.project.get_group_range_tree()[0].children[0]
    user.project.rename_element("group_range", group.id, "Hall")
    assert _found(user, "hall 9.001") == ["Two"]


def test_the_name_is_that_of_the_language(user: TreeUser) -> None:
    _speak(user, _GERMAN)
    assert _found(user, "grad") == ["Two"]
    # The English one too, as in the Group Objects tab.
    assert _found(user, "temperature") == ["Two"]
    assert _found(user, "9.001 grad") == ["Two"]
    # Another language, while the text stays.
    assert _found(user, "grad") == ["Two"]
    _speak(user, _ENGLISH)
    assert _shown(user) == []
    _speak(user, _GERMAN)
    assert _shown(user) == ["Two"]


def test_a_type_set_or_taken_away_counts_at_once(user: TreeUser) -> None:
    assert _found(user, "9.001") == ["Two"]
    user.project.set_group_address_dpt(_ga(user, "Four"), "DPST-9-1")
    assert _shown(user) == ["Two", "Four"]
    user.project.set_group_address_dpt(_ga(user, "Two"), None)
    assert _shown(user) == ["Four"]


def test_every_type_of_one_with_several_is_found() -> None:
    text = group_addresses._type_text("DPT-7 DPST-7-6", {})
    assert "7.xxx" in text and "7.006" in text
    assert group_addresses._type_text(None, {}) == ""


def test_a_type_xknx_does_not_know_is_found_by_its_names(user: TreeUser) -> None:
    user.project.set_group_address_dpt(_ga(user, "Four"), "DPST-20-111")
    english = {"DPST-20-111": "fan mode"}
    _speak(user, english)
    assert _found(user, "fan") == ["Four"]
    _speak(user, TypeNames(english, {"DPST-20-111": "Lüfterbetriebsart"}))
    assert _found(user, "lüfter") == ["Four"]
    # The English one too, as for the types xknx knows.
    assert _found(user, "fan mode") == ["Four"]


# -- the switch --------------------------------------------------------------------------------


def test_only_the_addresses_without_a_type_show(user: TreeUser) -> None:
    user.press(_SWITCH)
    assert _shown(user) == ["One", "Four"]
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_DATA_TYPE} (2){_SWITCH}"
    user.press(_SWITCH)
    assert _shown(user) == list(_NAMES)
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_DATA_TYPE}{_SWITCH}"


def test_it_works_together_with_the_text_and_the_other_switch(user: TreeUser) -> None:
    _link(user, "One")
    # The link gave it the type of the group object.
    user.project.set_group_address_dpt(_ga(user, "One"), None)
    user.press(_SWITCH)
    assert _found(user, "one") == ["One"]
    assert _found(user, "9.001") == []
    assert _found(user, "") == ["One", "Four"]
    user.press(_LINK_SWITCH)
    assert _shown(user) == ["Four"]
    assert _found(user, "four") == ["Four"]
    assert _found(user, "one") == []
    user.filter("group addresses", "")
    user.press(_SWITCH)
    assert _shown(user) == ["Two", "Three", "Four"]


def test_it_says_when_every_address_has_a_type(user: TreeUser) -> None:
    user.press(_SWITCH)
    assert S.GA_ALL_WITH_DATA_TYPE not in user.texts
    ids = [_ga(user, name) for name in ("One", "Four")]
    assert user.project.set_group_addresses_dpt(ids, "DPST-1-1") is None
    assert _shown(user) == []
    assert S.GA_ALL_WITH_DATA_TYPE in user.texts


def test_those_shown_get_a_type_and_undo_brings_them_back(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    choice: list[str] = []

    def combo(_id: str, token: str, _names: Any, _hint: str) -> tuple[bool, str]:
        imgui.button("type")
        return (True, choice.pop()) if choice else (False, token)

    monkeypatch.setattr(group_address_dialogs, "dpt_combo", combo)
    question = user.panel("group addresses")._data_type_question
    monkeypatch.setattr(question, "_dpt_names", lambda: _ENGLISH)
    user.press(_SWITCH)
    steps = user.steps()
    user.press("One")
    user.press("Four", SHIFT)
    assert user.marked() == {"One", "Four"}
    user.menu("One", S.GA_SET_DATA_TYPE)
    choice.append("DPST-1-1")
    user.frames(2)
    user.press(S.BTN_OK)
    types = {ga.name: ga.datapoint_type for ga in user.project.group_addresses}
    # Those between them that the switch hides are left alone.
    assert types == {
        "One": "DPST-1-1",
        "Two": "DPST-9-1",
        "Three": "DPT-1",
        "Four": "DPST-1-1",
    }
    assert user.steps() == steps + 1
    assert _shown(user) == []
    assert user.project.undo()
    assert _shown(user) == ["One", "Four"]


def test_an_address_asked_for_from_elsewhere_shows(user: TreeUser) -> None:
    user.press(_SWITCH)
    user.project.request_group_address(_ga(user, "Four"))
    user.frames(2)
    assert _shown(user) == ["One", "Four"]
    user.project.request_group_address(_ga(user, "Two"))
    user.frames(3)
    assert "Two" in _shown(user) and user.marked() == {"Two"}
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_DATA_TYPE}{_SWITCH}"


def test_an_address_asked_for_turns_off_only_the_switch_that_hides_it(
    user: TreeUser,
) -> None:
    user.press(_SWITCH)
    user.press(_LINK_SWITCH)
    user.project.request_group_address(_ga(user, "Two"))
    user.frames(3)
    panel = user.panel("group addresses")
    assert (panel._only_without_type, panel._only_without_link) == (False, True)
    assert "Two" in _shown(user)


def test_a_new_group_turns_it_off(user: TreeUser) -> None:
    panel = user.panel("group addresses")
    user.press(_SWITCH)
    # A new group address has no type: it shows.
    user.menu("##gr2", S.GA_ADD_GROUP_ADDRESSES)
    imgui.get_io().add_input_characters_utf8("Lamp")
    user.frames(2)
    user.hit(KEY.enter)
    assert user.shows("Lamp") and panel._only_without_type
    # A new group has no group address to show.
    user.menu("##gr1", S.GA_ADD_MIDDLE_GROUPS)
    imgui.get_io().add_input_characters_utf8("Blinds")
    user.frames(2)
    user.hit(KEY.enter)
    assert user.shows("Blinds") and not panel._only_without_type


def test_another_project_starts_with_all(user: TreeUser, tmp_path: Path) -> None:
    user.press(_SWITCH)
    user.project.new(tmp_path / "other.xknx")
    user.project.create_group_address("1/1/1", "One")
    user.frames(3)
    assert user.label(_SWITCH) == f"{S.GA_ONLY_WITHOUT_DATA_TYPE}{_SWITCH}"


def test_the_list_stays_while_the_project_is_busy(user: TreeUser) -> None:
    user.press(_SWITCH)
    user.press("One")
    user.press("Four", SHIFT)
    user.frames_while_busy()
    assert _shown(user) == ["One", "Four"]
    assert user.marked() == {"One", "Four"}


def test_nothing_is_worked_out_without_a_change(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[str] = []
    for name in ("search_text", "_type_text", "_without_type"):
        real = getattr(group_addresses, name)

        def counted(*args: Any, _real: Any = real, _name: str = name) -> Any:
            done.append(_name)
            return _real(*args)

        monkeypatch.setattr(group_addresses, name, counted)
    # Nor while the switch is off.
    user.project.rename_element("group_address", _ga(user, "Four"), "Four")
    user.frames(3)
    assert done == []
    user.press(_SWITCH)
    user.filter("group addresses", "9.001")
    assert "_type_text" in done
    done.clear()
    user.frames(5)
    assert done == []
    # Once after a change.
    user.project.set_group_address_dpt(_ga(user, "Four"), "DPST-9-1")
    user.frames(5)
    assert done.count("_without_type") == 1


@pytest.mark.parametrize("width", [260, 420, 900])
def test_the_switches_stay_in_the_panel(user: TreeUser, width: int) -> None:
    """Beside the filter where there is room, else below it, one below the other in a narrow
    one."""
    user.frames()
    for _ in range(3):
        user.drawn.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(width, 700))
        imgui.begin("Other")
        user.panel("group addresses").render()
        right = imgui.get_window_pos().x + width
        imgui.end()
        imgui.end_frame()
    link, dpt = (user.drawn[user.label(name)] for name in (_LINK_SWITCH, _SWITCH))
    field = user.drawn[user.label("##ga_filter_clear")]
    assert max(link[1].x, dpt[1].x) <= right
    assert (link[0].y == dpt[0].y) == (width > 260)
    assert (link[0].y < field[1].y) == (width == 900)
