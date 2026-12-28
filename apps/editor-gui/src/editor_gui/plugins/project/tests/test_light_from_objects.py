""" "Function from Group Objects…" of a room with a real mouse and keyboard: what is created is what the
dialog shows."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import light_from_objects
from xknxeditor.app.device import ComObject
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests._light import make_blind, make_dimming
from xknxeditor.app.plugins.project.tests.device_config_copy_paste_support import (
    _com_object,
)
from xknxeditor.proj.core.function_roles import FUNCTION_POINTS

from ._light import DIMMING, STATE, SWITCHING, VALUE_STATE, make_actuator
from ._tree_user import KEY, TreeUser, build_project, tree_user

# pyright: reportPrivateUsage=false


class _User(TreeUser):
    """The user of the Buildings tree, who also has the drop-downs and buttons of the dialog."""

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super()._record(monkeypatch)
        module: Any = light_from_objects
        self.combos: dict[str, str] = {}
        self.buttons: list[bool] = []
        self.lines: list[str] = []
        real_combo = module.begin_combo

        def begin_combo(label: str, preview: str, *args: Any) -> bool:
            opened = real_combo(label, preview, *args)
            if not opened:
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                # Those in the rows have the row's id in imgui only.
                key = label
                while key in self.combos:
                    key += "+"
                self.drawn[key] = (low, high)
                self.combos[key] = preview
            return opened

        monkeypatch.setattr(module, "begin_combo", begin_combo)
        real_buttons = module.dialog_buttons

        def dialog_buttons(*labels: str, enabled: list[bool]) -> int | None:
            self.buttons = enabled
            return real_buttons(*labels, enabled=enabled)

        monkeypatch.setattr(module, "dialog_buttons", dialog_buttons)
        real_text = module.text_clipped_tooltip

        def text_clipped_tooltip(text: str) -> None:
            self.lines.append(text)
            real_text(text)

        monkeypatch.setattr(module, "text_clipped_tooltip", text_clipped_tooltip)
        real_input = module.limited_input

        def limited_input(label: str, *args: Any) -> Any:
            result = real_input(label, *args)
            self.drawn[label] = (imgui.get_item_rect_min(), imgui.get_item_rect_max())
            return result

        monkeypatch.setattr(module, "limited_input", limited_input)
        real_x = module.x_button

        def x_button(label: str, *args: Any) -> Any:
            result = real_x(label, *args)
            self.drawn[f"{label}{len(self.drawn)}"] = (
                imgui.get_item_rect_min(),
                imgui.get_item_rect_max(),
            )
            return result

        monkeypatch.setattr(module, "x_button", x_button)

    def _render_trees(self) -> None:
        self.combos.clear()
        self.lines.clear()
        self.buttons = []
        super()._render_trees()

    def start(self) -> None:
        self.menu("##sp" + str(self.kitchen), S.SPACES_ADD_MENU, S.LIGHT_FROM_OBJECTS)
        assert self.buttons == [False, True]

    def choose(self, com_object_id: int) -> None:
        self.press(f"##light_row{com_object_id}")

    def pick(self, combo: str, entry: str) -> None:
        self.press(combo)
        self.press(entry)

    def type(self, field: str, text: str) -> None:
        self.press(field)
        imgui.get_io().add_input_characters_utf8(text)
        self.frames(3)

    def create(self) -> None:
        assert self.buttons[0]
        self.press(S.SUGGEST_FUNCTIONS_CREATE)

    def room(self, name: str) -> int:
        ground = self.project.get_space_tree()[0].children
        return next(r.id for floor in ground for r in floor.children if r.name == name)

    @property
    def kitchen(self) -> int:
        return self.room("Kitchen")

    def made(self) -> list[tuple[str, list[tuple[str, str, str]]]]:
        """The functions of the kitchen but the one it had."""
        kitchen = self.project.find_space(self.kitchen)
        assert kitchen is not None
        return [
            (f.name, [(g.text, g.name, g.role) for g in f.group_addresses])
            for f in kitchen.functions
            if f.name != "Light"
        ]


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_User]:
    monkeypatch.setattr("editor_gui.plugins.project.tests._tree_user.TreeUser", _User)
    with tree_user(monkeypatch, files, tmp_path, "buildings") as opened:
        assert isinstance(opened, _User)
        make_actuator(opened.project, opened.id("Beta"))
        opened.frames(3)
        yield opened


def _object(user: _User, device: str, number: int) -> int:
    """The output (0) or the input (1) of the first channel of a device."""
    found = _com_object(
        user.project, user.id(device), f"M-100_MI-1_O-2-{number}_R-{number + 1}"
    ).db_id
    assert found is not None
    return found


def test_a_light_of_an_actuator_and_a_push_button(user: _User) -> None:
    command, state = _object(user, "Beta", 0), _object(user, "Beta", 1)
    output = _object(user, "Alpha", 0)
    user.start()
    user.type("##light_name", "Ceiling")
    user.choose(command)
    user.choose(state)
    assert user.buttons == [True, True]
    assert [user.combos["##light_role"], user.combos["##light_role+"]] == [
        M.FUNCTION_ROLE(SWITCHING),
        M.FUNCTION_ROLE(STATE),
    ]
    assert S.LIGHT_FROM_OBJECTS_REASONS["actuator_command"] in user.lines

    # The push button can be read, like a state: the user says what it is for.
    user.choose(output)
    assert user.buttons[0] is False
    assert user.combos["##light_role++"] == S.LIGHT_FROM_OBJECTS_CHOOSE
    assert any(S.LIGHT_FROM_OBJECTS_POINTS["unclear_role"] in t for t in user.texts)
    user.pick("##light_role++", f"##light_role{SWITCHING}")
    assert S.LIGHT_FROM_OBJECTS_REASONS["caller"] in user.lines
    assert "1/1/0  Ceiling" in user.lines
    assert "1/1/3  Ceiling Status" in user.lines
    assert user.lines.count(S.LIGHT_FROM_OBJECTS_LINK_NEW.format(address="1/1/0")) == 2

    steps = user.steps()
    user.create()
    assert not user.buttons
    assert user.steps() == steps + 1
    assert user.made() == [
        (
            "Ceiling",
            [("1/1/0", "Ceiling", SWITCHING), ("1/1/3", "Ceiling Status", STATE)],
        )
    ]
    # The tree shows the new function.
    assert user.shows("Ceiling")
    user.project.undo()
    assert user.made() == []


def test_the_room_the_group_and_the_names(user: _User) -> None:
    hall = user.room("Hall")
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.choose(_object(user, "Beta", 1))
    user.pick("##light_room", f"##light_room{hall}")
    group = next(g.id for g in user.project.get_group_range_tree()[1].children)
    user.pick("##light_group", f"##light_group{group}")
    user.type("##light_state_name", "Is It On")
    user.create()
    space = user.project.find_space(hall)
    assert space is not None
    (function,) = space.functions
    # Without a name it is named after its type.
    assert function.name == M.SPACES_FN_TYPE_SWITCH
    assert [(g.text, g.name) for g in function.group_addresses] == [
        ("2/1/0", M.SPACES_FN_TYPE_SWITCH),
        ("2/1/2", "Is It On"),
    ]
    # The group is kept for the next light.
    user.start()
    assert user.combos["##light_group"].startswith("2/1")


def _groups(user: _User) -> dict[str, int]:
    """The middle groups by their number."""
    tree = user.project.get_group_range_tree()
    return {group.address: group.id for main in tree for group in main.children}


def test_a_group_of_its_own_for_the_state(user: _User) -> None:
    groups = _groups(user)
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.choose(_object(user, "Beta", 1))
    # It is the one for switching until another one is chosen.
    assert user.combos["##light_state_group"] == user.combos["##light_group"]
    user.pick("##light_group", f"##light_group{groups['2/1']}")
    assert user.combos["##light_state_group"].startswith("2/1")
    user.pick("##light_state_group", f"##light_state_group{groups['1/2']}")
    user.pick("##light_group", f"##light_group{groups['1/1']}")
    assert user.combos["##light_state_group"].startswith("1/2")
    name = M.SPACES_FN_TYPE_SWITCH
    state = S.LIGHT_FROM_OBJECTS_STATE_OF.format(name=name)
    assert {f"1/1/0  {name}", f"1/2/0  {state}"} <= set(user.lines)
    user.create()
    assert user.made() == [
        (name, [("1/1/0", name, SWITCHING), ("1/2/0", state, STATE)])
    ]
    # Both are kept for the next light.
    user.start()
    assert user.combos["##light_group"].startswith("1/1")
    assert user.combos["##light_state_group"].startswith("1/2")
    # Choosing the one for switching makes it follow that again.
    user.pick("##light_state_group", f"##light_state_group{groups['1/1']}")
    user.pick("##light_group", f"##light_group{groups['2/1']}")
    assert user.combos["##light_state_group"].startswith("2/1")


def test_the_full_group_is_named(user: _User) -> None:
    group = _groups(user)["1/2"]
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.choose(_object(user, "Beta", 1))
    user.pick("##light_state_group", f"##light_state_group{group}")
    for number in range(256):
        if number != 1:
            user.project.create_group_address(f"1/2/{number}", "")
    user.frames(3)
    assert user.buttons[0] is False
    text = next(
        t
        for t in user.texts
        if t.startswith(S.LIGHT_FROM_OBJECTS_POINTS["no_free_address"])
    )
    assert "(1/2" in text


def test_the_group_of_the_state_that_is_gone(user: _User) -> None:
    group = _groups(user)["1/2"]
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.pick("##light_state_group", f"##light_state_group{group}")
    assert S.LIGHT_FROM_OBJECTS_CHANGED not in user.texts
    user.project.remove_group_range(group)
    user.frames(3)
    assert S.LIGHT_FROM_OBJECTS_CHANGED in user.texts
    assert user.combos["##light_state_group"].startswith("1/1")
    assert user.buttons[0]


def test_choosing_among_the_addresses_that_fit(user: _User) -> None:
    project = user.project
    two, three = (
        next(g.id for g in project.group_addresses if g.name == name)
        for name in ("Two", "Three")
    )
    command, output = _object(user, "Beta", 0), _object(user, "Alpha", 0)
    project.link_com_object_to_ga(command, two)
    project.link_com_object_to_ga(output, three)
    user.frames(2)
    user.start()
    user.choose(command)
    user.choose(_object(user, "Beta", 1))
    user.choose(output)
    user.pick("##light_role++", f"##light_role{SWITCHING}")
    assert user.buttons[0] is False
    combo = f"##light_address{SWITCHING}"
    assert user.combos[combo] == S.LIGHT_FROM_OBJECTS_CHOOSE
    user.pick(combo, f"##light_candidate{two}")
    assert user.combos[combo] == "1/1/2  Two"
    assert S.LIGHT_FROM_OBJECTS_LINK_SENDS.format(address="1/1/2") in user.lines
    user.create()
    links = project.get_links_for_com_object(output)
    assert {link.group_address_id: link.is_sending for link in links} == {
        two: True,
        three: False,
    }


def test_a_project_that_changes_meanwhile(user: _User) -> None:
    user.start()
    user.choose(_object(user, "Beta", 0))
    assert "1/1/0  " + M.SPACES_FN_TYPE_SWITCH in user.lines
    # In the frame of the click, so that the user has not seen what it changes.
    dialog = user.panel("buildings")._light
    shown = dialog._preview
    assert user.project.create_group_address("1/1/0", "Taken") is not None
    assert dialog._create(shown) is False
    assert user.made() == []
    user.frames(3)
    assert S.LIGHT_FROM_OBJECTS_CHANGED in user.texts
    assert "1/1/3  " + M.SPACES_FN_TYPE_SWITCH in user.lines
    user.create()
    assert user.made()[0][1][0][0] == "1/1/3"


def test_a_change_elsewhere_is_no_change(user: _User) -> None:
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.project.create_group_address("2/1/9", "Other")
    user.frames(3)
    assert S.LIGHT_FROM_OBJECTS_CHANGED not in user.texts
    assert user.buttons[0]


def test_what_is_gone_is_not_chosen_any_more(user: _User) -> None:
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.project.remove_space(user.kitchen)
    user.frames(3)
    assert user.combos["##light_room"] == S.SUGGEST_FUNCTIONS_CHOOSE_ROOM
    assert user.buttons[0] is False
    user.project.remove_device(user.id("Beta"))
    user.frames(3)
    assert "##light_role" not in user.combos


def test_chosen_objects_of_one_device_can_be_told_apart(user: _User) -> None:
    """A long device name in front would leave no room for the name of the object."""
    beta = user.project.find_device_by_node_id(user.id("Beta"))
    assert beta is not None
    user.start()
    for number in (0, 1):
        user.choose(_object(user, "Beta", number))
    chosen = [t for t in user.lines if t.startswith(f"{beta.individual_address} · ")]
    assert len(set(chosen)) == 2
    assert not any("Beta" in t for t in chosen)


def test_removing_a_chosen_object_and_cancelling(user: _User) -> None:
    command = _object(user, "Beta", 0)
    user.start()
    user.choose(command)
    assert user.buttons[0]
    remove = next(label for label in user.drawn if label.startswith("##light_remove"))
    user.press(remove)
    assert user.buttons[0] is False
    user.choose(command)
    # A second click on its row takes it out as well.
    user.choose(command)
    assert "##light_role" not in user.combos
    user.choose(command)
    steps = user.steps()
    user.hit(KEY.escape)
    assert not user.buttons
    assert user.steps() == steps
    # Nothing is left of it.
    user.start()
    assert "##light_role" not in user.combos


def test_the_filter_finds_objects_and_the_room_comes_first(user: _User) -> None:
    user.start()
    rows = [label for label in user.drawn if label.startswith("##light_row")]
    # The kitchen has Alpha.
    assert rows[0] == f"##light_row{_object(user, 'Alpha', 0)}"
    dialog = user.panel("buildings")._light
    dialog._filter = "beta 1.001"
    user.frames(3)
    rows = [label for label in user.drawn if label.startswith("##light_row")]
    assert f"##light_row{_object(user, 'Beta', 0)}" in rows
    assert f"##light_row{_object(user, 'Alpha', 0)}" not in rows


def test_a_link_that_is_refused_is_told(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    user.start()
    user.choose(_object(user, "Beta", 0))

    def refuse(*_args: Any, on_refused: Any, **_kwargs: Any) -> None:
        on_refused("KNX Secure")

    monkeypatch.setattr(user.project, "link_com_object_to_ga", refuse)
    steps = user.steps()
    user.create()
    assert "KNX Secure" in user.texts
    assert user.steps() == steps
    assert user.made() == []
    # It is gone with the next change.
    user.choose(_object(user, "Beta", 1))
    assert "KNX Secure" not in user.texts


def test_while_the_project_is_busy(user: _User) -> None:
    user.start()
    user.choose(_object(user, "Beta", 0))
    dialog = user.panel("buildings")._light
    seen: list[list[bool]] = []
    real = dialog.render

    def render(*args: Any) -> None:
        real(*args)
        seen.append(list(user.buttons))

    dialog.render = render
    user.frames_while_busy()
    # It goes on showing the light, which cannot be created meanwhile.
    assert [False, True] in seen
    assert user.buttons[0]


def test_without_groups_the_menu_says_why(user: _User) -> None:
    for node in user.project.get_group_range_tree():
        user.project.remove_group_range(node.id)
    user.frames(3)
    user.press("##sp" + str(user.kitchen), button=1)
    user.press(S.SPACES_ADD_MENU)
    assert user.enabled[S.LIGHT_FROM_OBJECTS] is False


def test_another_project_closes_the_dialog(user: _User, tmp_path: Path) -> None:
    user.start()
    user.project.new(tmp_path / "other.xknx")
    user.frames(5)
    assert not user.buttons


def test_on_a_phone_the_whole_dialog_scrolls(user: _User) -> None:
    def parts() -> list[str]:
        windows = imgui.get_current_context().windows
        return [w.name for w in windows if w.active and "##light_result" in w.name]

    user.start()
    user.choose(_object(user, "Beta", 0))
    assert parts()
    imgui.get_io().display_size = imgui.ImVec2(380, 800)
    user.frames(5)
    assert not parts()
    # Everything is still there.
    assert "##light_role" in user.combos
    assert "1/1/0  " + M.SPACES_FN_TYPE_SWITCH in user.lines
    assert user.buttons[0]


def test_only_groups_that_take_addresses_are_offered(user: _User) -> None:
    """In a three-level project not a main group without a middle group."""
    project = user.project
    empty = project.create_group_range(None, "Empty", 0)
    assert empty is not None
    user.frames(3)
    user.start()
    assert user.combos["##light_group"].startswith("1/1")
    user.choose(_object(user, "Beta", 0))
    assert user.buttons[0]
    user.hit(KEY.escape)
    for node in project.get_group_range_tree():
        if node.id != empty:
            project.remove_group_range(node.id)
    user.frames(3)
    user.press("##sp" + str(user.kitchen), button=1)
    user.press(S.SPACES_ADD_MENU)
    assert user.enabled[S.LIGHT_FROM_OBJECTS] is False


def test_the_user_is_told_when_what_was_chosen_is_gone(user: _User) -> None:
    group = user.project.get_group_range_tree()[1].children[0].id
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.choose(_object(user, "Alpha", 0))
    user.pick("##light_group", f"##light_group{group}")
    assert S.LIGHT_FROM_OBJECTS_CHANGED not in user.texts
    user.project.remove_group_range(group)
    user.frames(3)
    assert S.LIGHT_FROM_OBJECTS_CHANGED in user.texts
    user.type("##light_name", "Lamp")
    assert S.LIGHT_FROM_OBJECTS_CHANGED not in user.texts
    user.project.remove_device(user.id("Alpha"))
    user.frames(3)
    assert S.LIGHT_FROM_OBJECTS_CHANGED in user.texts


def test_typing_does_not_read_the_devices_again(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[int] = []
    real = user.project._read_channels

    def read_channels(node_id: int) -> dict[int, str]:
        read.append(node_id)
        return real(node_id)

    monkeypatch.setattr(user.project, "_read_channels", read_channels)
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.type("##light_name", "Ceiling")
    assert read == [user.id("Beta")]
    user.project.rename_space(user.kitchen, "Galley")
    user.frames(3)
    assert len(read) == 2


def test_the_state_address_is_named_in_the_language_shown(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        type(S), "LIGHT_FROM_OBJECTS_STATE_OF", property(lambda _s: "{name} État")
    )
    user.start()
    user.type("##light_name", "Plafond")
    user.choose(_object(user, "Beta", 0))
    user.choose(_object(user, "Beta", 1))
    assert "1/1/3  Plafond État" in user.lines


def test_enter_in_a_drop_down_does_not_create(user: _User) -> None:
    user.start()
    user.choose(_object(user, "Beta", 0))
    user.press("##light_room")
    user.hit(KEY.down_arrow)
    user.hit(KEY.enter)
    assert user.buttons == [True, True]
    assert user.combos["##light_room"] != "Kitchen"
    assert user.made() == []


# --- a dimmable light ----------------------------------------------------------------------


def _start_dimmable(user: _User) -> tuple[list[int], list[int]]:
    """The dialog for a dimmable light, and the group objects of a dimmer and a push button."""
    imgui.get_io().display_size = imgui.ImVec2(1280, 1100)
    dimmer = make_dimming(user.project, user.id("Beta"), actuator=True)
    button = make_dimming(user.project, user.id("Alpha"))
    user.frames(3)
    user.start()
    user.pick("##light_type", "##light_typeFT-6")
    return list(dimmer), list(button)


def test_a_dimmable_light(user: _User) -> None:
    (switching, steps, shown), (output, dims, _value) = _start_dimmable(user)
    # Each new address has its name and group in the table that shows it.
    assert "##light_state_name" not in user.drawn
    for number in (switching, steps, output, dims):
        user.choose(number)
    role = M.FUNCTION_ROLE
    # The push button can be read, but what dims is no state.
    assert [user.combos["##light_role" + "+" * i] for i in range(4)] == [
        role(SWITCHING),
        role(DIMMING),
        role(SWITCHING),
        role(DIMMING),
    ]
    user.choose(shown)
    assert user.buttons[0] is False
    points = S.LIGHT_FROM_OBJECTS_POINTS_OF_MANY
    assert any(points["unclear_role"] in t for t in user.texts)
    user.press("##light_role++++")
    # Only what a percentage can be for.
    drawn = {label.partition("##light_role")[2] for label in user.drawn}
    offered = drawn & {role for role, _dpt in FUNCTION_POINTS["FT-6"]}
    assert offered == {"DimmingValue", VALUE_STATE}
    user.press(f"##light_role{VALUE_STATE}")
    user.type("##light_name", "Spots")
    group = _groups(user)["1/2"]
    user.pick(f"##light_group{DIMMING}", f"##light_group{DIMMING}{group}")
    user.type(f"##light_name{VALUE_STATE}", "How Bright")

    steps_before = user.steps()
    user.create()
    assert user.steps() == steps_before + 1
    assert user.made() == [
        (
            "Spots",
            [
                ("1/1/0", "Spots", SWITCHING),
                (
                    "1/2/0",
                    S.LIGHT_FROM_OBJECTS_NAMES[DIMMING].format(name="Spots"),
                    DIMMING,
                ),
                ("1/1/3", "How Bright", VALUE_STATE),
            ],
        )
    ]
    user.project.undo()
    assert user.made() == []


def test_the_type_decides_what_can_be_chosen(user: _User) -> None:
    (switching, steps, shown), _button = _start_dimmable(user)
    rows = {label for label in user.drawn if label.startswith("##light_row")}
    assert {f"##light_row{n}" for n in (switching, steps, shown)} <= rows
    user.choose(switching)
    user.choose(steps)
    assert user.buttons[0]
    user.pick("##light_type", "##light_typeFT-1")
    rows = {label for label in user.drawn if label.startswith("##light_row")}
    assert f"##light_row{switching}" in rows
    assert not {f"##light_row{n}" for n in (steps, shown)} & rows
    # What was chosen stays, with what is wrong with it: the user may have picked the wrong type.
    assert user.buttons[0] is False
    assert any(S.LIGHT_FROM_OBJECTS_POINTS["wrong_type"] in t for t in user.texts)
    assert S.LIGHT_FROM_OBJECTS_CHANGED not in user.texts
    user.pick("##light_type", "##light_typeFT-6")
    assert user.buttons[0]


def test_a_use_of_the_other_type_is_not_asked_for(user: _User) -> None:
    (switching, _steps, shown), _button = _start_dimmable(user)
    user.choose(switching)
    user.choose(shown)
    user.pick("##light_role+", f"##light_role{VALUE_STATE}")
    user.pick(f"##light_group{VALUE_STATE}", f"##light_group{VALUE_STATE}{_groups(user)['1/2']}")  # fmt: skip
    user.pick("##light_type", "##light_typeFT-1")
    dialog = user.panel("buildings")._light
    assert dialog._error == ""
    assert dialog._preview.request.group_range_ids == ()
    user.pick("##light_type", "##light_typeFT-6")
    assert dialog._preview.request.group_range_ids == (
        (VALUE_STATE, _groups(user)["1/2"]),
    )


def test_only_switched_objects_make_no_dimmable_light(user: _User) -> None:
    (switching, _steps, _shown), _button = _start_dimmable(user)
    user.choose(switching)
    assert user.buttons[0] is False
    assert any(
        S.LIGHT_FROM_OBJECTS_POINTS_OF_MANY["no_dimming"] in t for t in user.texts
    )


def test_what_is_missing_names_what_it_is_for(user: _User) -> None:
    (switching, steps, _shown), _button = _start_dimmable(user)
    user.choose(switching)
    user.choose(steps)
    role = M.FUNCTION_ROLE
    text = f"{S.LIGHT_FROM_OBJECTS_POINTS['no_state']} ({role(STATE)}, {role(VALUE_STATE)})"
    assert text in user.texts


def test_the_type_is_kept_for_the_next_light(user: _User, tmp_path: Path) -> None:
    _start_dimmable(user)
    user.hit(KEY.escape)
    user.start()
    assert user.combos["##light_type"] == M.SPACES_FN_TYPE_DIM
    # Not for another project.
    user.panel("buildings")._light.forget_project()
    user.frames(3)
    user.start()
    assert user.combos["##light_type"] == M.SPACES_FN_TYPE_SWITCH


@pytest.mark.parametrize("width", [380, 1280])
def test_the_uses_are_not_cut_off(user: _User, width: int) -> None:
    """Those of the brightness and its state begin alike."""
    (_switching, _steps, shown), _button = _start_dimmable(user)
    user.choose(shown)
    user.pick("##light_role", f"##light_role{VALUE_STATE}")
    imgui.get_io().display_size = imgui.ImVec2(width, 1100)
    user.frames(5)
    text = M.FUNCTION_ROLE(VALUE_STATE)
    low, high = user.drawn["##light_role"]
    room = high.x - low.x - (high.y - low.y) - 2 * imgui.get_style().frame_padding.x
    assert room >= imgui.calc_text_size(text).x - 1


def test_what_tells_the_objects_of_a_channel_apart_is_not_cut_off(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The channel has a long name, and only behind it is what the object does."""
    channel = "Channel B: 6.02 Bedroom to the North, Blind of the Window Door"
    does = ("Absolute position", "Absolute position of slats")
    names = {_object(user, "Beta", n): text for n, text in enumerate(does)}

    def name(co: ComObject) -> str:
        return f"{channel}  ·  {names.get(co.db_id or 0, 'Lock')}"

    monkeypatch.setattr(light_from_objects, "com_object_display_name", name)
    user.start()
    for number in names:
        user.choose(number)
    imgui.get_io().display_size = imgui.ImVec2(1280, 1100)
    user.frames(5)
    beta = user.project.find_device_by_node_id(user.id("Beta"))
    assert beta is not None
    for text in does:
        # In the list of all objects, and among the chosen ones with the address of the device.
        cut = [t for t in user.lines if t.endswith(f"…  ·  {text}")]
        assert len(cut) == 2
        assert cut[1].startswith(f"{beta.individual_address} · {cut[0].split()[0][:3]}")


@pytest.mark.parametrize(
    ("text", "room", "shown"),
    [
        ("1.1.1 · 5  Lamp  ·  On/Off", 26, "1.1.1 · 5  Lamp  ·  On/Off"),
        ("1.1.1 · 5  Lamp A of all  ·  On/Off", 27, "1.1.1 · 5  Lamp…  ·  On/Off"),
        ("1.1.1 · 5  Lamp  ·  What it does", 24, "1.1.1 · 5…  ·  What it…"),
        ("5  Without a second part", 10, "5  Withou…"),
    ],
)
def test_a_name_that_is_too_long(
    monkeypatch: pytest.MonkeyPatch, text: str, room: int, shown: str
) -> None:
    """The number of the object stays, and as much as fits of what it does."""
    monkeypatch.setattr(imgui, "calc_text_size", lambda t: imgui.ImVec2(len(t), 1))
    assert light_from_objects.fit_object(text, room) == shown


# --- a blind and a socket ------------------------------------------------------------------


def test_a_blind(user: _User) -> None:
    imgui.get_io().display_size = imgui.ImVec2(1280, 1100)
    move, stop, position = make_blind(user.project, user.id("Beta"), actuator=True)
    up_down, step, _value = make_blind(user.project, user.id("Alpha"))
    user.frames(3)
    user.start()
    user.pick("##light_type", "##light_typeFT-7")
    user.type("##light_name", "Window")
    for number in (move, stop, up_down, step):
        user.choose(number)
    assert user.buttons[0]
    user.choose(position)
    # Nothing tells whether it is the height or the slats.
    assert user.buttons[0] is False
    target = "TargetPositionBlindsPercentage"
    user.pick("##light_role++++", f"##light_role{target}")
    role, points = M.FUNCTION_ROLE, S.LIGHT_FROM_OBJECTS_POINTS_OF_MANY
    assert f"{points['not_in_function']} ({role(target)})" in user.texts
    # Its address is named and placed as the others, that for up/down has the blind's name.
    assert f"##light_group{target}" in user.combos
    assert "##light_groupMoveUpDown" not in user.combos
    user.create()
    assert user.made() == [
        (
            "Window",
            [
                ("1/1/0", "Window", "MoveUpDown"),
                (
                    "1/1/3",
                    S.LIGHT_FROM_OBJECTS_NAMES["StopStepUpDown"].format(name="Window"),
                    "StopStepUpDown",
                ),
            ],
        )
    ]
    (link,) = user.project.get_links_for_com_object(position)
    made = user.project.get_group_address(link.group_address_id)
    assert made is not None
    assert made.name == S.LIGHT_FROM_OBJECTS_NAMES[target].format(name="Window")


def test_a_socket_has_the_fields_of_a_switched_light(user: _User) -> None:
    user.start()
    user.pick("##light_type", "##light_typeFT-10")
    assert "##light_state_name" in user.drawn
    user.choose(_object(user, "Beta", 0))
    user.choose(_object(user, "Beta", 1))
    user.create()
    name = M.SPACES_FN_TYPE_SOCKET
    state = S.LIGHT_FROM_OBJECTS_STATE_OF.format(name=name)
    assert user.made() == [
        (name, [("1/1/0", name, SWITCHING), ("1/1/3", state, STATE)])
    ]
