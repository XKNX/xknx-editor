""" "Suggest Functions…" of the Buildings view with a real mouse and keyboard: what is created is
what the list shows, and the project is searched beside the window."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import function_suggestions
from xknxeditor.app.plugins.project import function_search
from xknxeditor.app.plugins.project.function_search import FunctionSearcher
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.product_data import BuildCancelled
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.proj.models import (
    ComObject,
    ComObjectLink,
    Device,
    GroupAddress,
    Segment,
)

from ._tree_user import CTRL, KEY, SHIFT, TreeUser, build_project, tree_user

# pyright: reportPrivateUsage=false

# The channels of the actuator: the name of the light's group address, and the rooms whose push
# buttons command it.
_LIGHTS = {
    "CH-1": ("Lamp 10", ("Kitchen",)),
    "CH-2": ("Lamp 2", ("Hall", "Kitchen")),
    "CH-3": ("Socket", ()),
    "CH-4": ("Fan", ()),
}


def _object(device: Device, number: int, channel: str, *, sends: bool) -> ComObject:
    row = ComObject(
        ref_id=f"M-1_A-1_O-{number}_R-1",
        channel_id=channel,
        communication_flag=True,
        read_flag=False,
        write_flag=not sends,
        transmit_flag=sends,
        datapoint_type_override="DPST-1-1",
    )
    device.com_objects.append(row)
    return row


def _add_lights(project: ProjectService) -> None:
    """An imported actuator with :data:`_LIGHTS`, and a push button in each of their rooms."""
    session = project._svc._state(project._pid or "").session
    segment = session.query(Segment).first()
    assert segment is not None
    rooms = {
        name: project.create_space(project.get_space_tree()[0].id, "Room", name)
        for name in ("Bath", "Attic")
    }
    assert None not in rooms.values()

    def device(name: str, address: int, space_id: int | None) -> Device:
        made = Device(
            segment_id=segment.id,
            address=address,
            product_ref_id="x",
            space_id=space_id,
            name=name,
        )
        session.add(made)
        return made

    actuator = device("Actuator", 100, None)
    buttons = {
        name: device(f"Button {name}", 101 + index, _space(project, name).id)
        for index, name in enumerate(("Kitchen", "Hall"))
    }
    for number, (channel, (name, senders)) in enumerate(_LIGHTS.items(), 1):
        ga_id = project.create_group_address(f"3/0/{number}", name)
        assert ga_id is not None
        objects = [_object(actuator, number, channel, sends=False)]
        objects += [
            _object(buttons[room], number, f"B-{number}", sends=True)
            for room in senders
        ]
        session.flush()
        session.add_all(
            ComObjectLink(com_object_id=o.id, group_address_id=ga_id, is_sending=True)
            for o in objects
        )
    session.commit()
    project._bump()


def _space(project: ProjectService, name: str) -> Any:
    def walk(spaces: list[Any]) -> Any:
        for space in spaces:
            found = space if space.name == name else walk(space.children)
            if found is not None:
                return found
        return None

    return walk(project.get_space_tree())


class _Search:
    """Counts the searches, and holds them until ``go``."""

    def __init__(self) -> None:
        self._find = ProjectModelSnapshot.function_candidates
        self.threads: list[threading.Thread] = []
        self.cancelled = 0
        self.fail: Exception | None = None
        self.go = threading.Event()
        self.go.set()

    def __call__(self, snapshot: ProjectModelSnapshot, cancel: Any) -> Any:
        self.threads.append(threading.current_thread())
        while not self.go.wait(0.01):
            if cancel.is_set():
                self.cancelled += 1
                raise BuildCancelled
        if self.fail is not None:
            raise self.fail
        return self._find(snapshot, cancel)


class _User(TreeUser):
    """The user of the Buildings tree, who also has the checkboxes and drop-downs of the dialog."""

    search: _Search

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super()._record(monkeypatch)
        module: Any = function_suggestions

        def record(name: str) -> None:
            real = getattr(module, name)

            def item(label: str, *args: Any, **kwargs: Any) -> Any:
                result = real(label, *args, **kwargs)
                if label == "##create":
                    # Drawn before the row it belongs to.
                    self._checkbox = (
                        (imgui.get_item_rect_min(), imgui.get_item_rect_max()),
                        args[0],
                    )
                elif name == "checkbox" or not result:
                    key = label
                    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                    self.drawn[key] = (low, high)
                    self.values[key] = args[0]
                return result

            monkeypatch.setattr(module, name, item)

        self.values: dict[str, Any] = {}
        self.cells: dict[str, list[str]] = {}
        self.buttons: list[bool] = []
        self._row = ""
        self._checkbox: Any = None
        record("checkbox")
        record("begin_combo")
        real_row = module.row_selectable

        def row_selectable(label: str, *args: Any, **kwargs: Any) -> Any:
            result = real_row(label, *args, **kwargs)
            self._row = label.split(":")[-1]
            self.cells[self._row] = []
            key = f"##create{self._row}"
            self.drawn[key], self.values[key] = self._checkbox
            return result

        monkeypatch.setattr(module, "row_selectable", row_selectable)
        real_text = module.text_clipped_tooltip

        def text_clipped_tooltip(text: str) -> None:
            self.cells[self._row].append(text)
            real_text(text)

        monkeypatch.setattr(module, "text_clipped_tooltip", text_clipped_tooltip)
        real_buttons = module.dialog_buttons

        def dialog_buttons(*labels: str, enabled: list[bool]) -> int | None:
            self.buttons = enabled
            return real_buttons(*labels, enabled=enabled)

        monkeypatch.setattr(module, "dialog_buttons", dialog_buttons)

    def _render_trees(self) -> None:
        self.values.clear()
        self.cells.clear()
        self.buttons = []
        super()._render_trees()

    @property
    def dialog_open(self) -> bool:
        return bool(self.buttons)

    def until(self, reached: Callable[[], bool]) -> None:
        """Draw frames until the search has done that."""
        end = time.monotonic() + 10
        while not reached():
            assert time.monotonic() < end
            time.sleep(0.005)
            self.frames()
        self.frames(3)

    def suggest(self) -> None:
        self.menu("##spaces_root", S.SUGGEST_FUNCTIONS)
        self.until(lambda: self.buttons[0])

    def row(self, channel: str, *held: imgui.Key) -> None:
        """Click the row of the suggestion for ``channel``, right of its checkbox."""
        self.press(f":{channel}", *held)

    def toggle(self, channel: str) -> None:
        self.press(f"##create{channel}")

    def pick(self, combo: str, entry: str) -> None:
        self.press(combo)
        self.press(entry)

    def type_name(self, name: str) -> None:
        """Type ``name`` over that of the selected suggestion."""
        low, high = self.name_field
        imgui.get_io().add_mouse_pos_event(low.x + 20, (low.y + high.y) / 2)
        self.frames(2)
        self.button(True)
        self.button(False)
        self.key(KEY.a, CTRL)
        imgui.get_io().add_input_characters_utf8(name)
        self.frames(2)

    @property
    def name_field(self) -> tuple[imgui.ImVec2, imgui.ImVec2]:
        return self.drawn["##name"]

    def functions(self) -> dict[str, tuple[str, str]]:
        """The functions of the project but the one it had: their room and type."""
        found: dict[str, tuple[str, str]] = {}

        def walk(spaces: list[Any]) -> None:
            for space in spaces:
                for function in space.functions:
                    found[function.name] = (space.name, function.function_type)
                walk(space.children)

        walk(self.project.get_space_tree())
        found.pop("Light")
        return found


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def search(monkeypatch: pytest.MonkeyPatch) -> _Search:
    made = _Search()
    monkeypatch.setattr(
        ProjectModelSnapshot,
        "function_candidates",
        lambda snapshot, cancel: made(snapshot, cancel),
    )
    return made


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, search: _Search
) -> Iterator[_User]:
    monkeypatch.setattr("editor_gui.plugins.project.tests._tree_user.TreeUser", _User)
    real_input = function_suggestions.limited_input

    def limited_input(label: str, *args: Any) -> Any:
        result = real_input(label, *args)
        made.drawn["##name"] = (imgui.get_item_rect_min(), imgui.get_item_rect_max())
        return result

    monkeypatch.setattr(function_suggestions, "limited_input", limited_input)
    with tree_user(monkeypatch, files, tmp_path, "buildings") as opened:
        assert isinstance(opened, _User)
        made = opened
        made.search = search
        _add_lights(made.project)
        made.frames(3)
        yield made
        search.go.set()


def test_the_list_shows_what_apply_creates(user: _User) -> None:
    steps, revision = user.steps(), user.project.revision
    user.suggest()
    assert user.cells == {
        "CH-1": ["Kitchen", "Lamp 10", M.SPACES_FN_TYPE_SWITCH, "Lamp 10 (3/0/1)"],
        "CH-2": [
            S.SUGGEST_FUNCTIONS_CHOOSE_ROOM_OF.format(rooms="Hall, Kitchen"),
            "Lamp 2",
            M.SPACES_FN_TYPE_SWITCH,
            "Lamp 2 (3/0/2)",
        ],
        "CH-3": [
            S.SUGGEST_FUNCTIONS_CHOOSE_ROOM,
            "Socket",
            M.SPACES_FN_TYPE_SWITCH,
            "Socket (3/0/3)",
        ],
        "CH-4": [
            S.SUGGEST_FUNCTIONS_CHOOSE_ROOM,
            "Fan",
            M.SPACES_FN_TYPE_SWITCH,
            "Fan (3/0/4)",
        ],
    }
    # Without a room it is not created, and cannot be ticked.
    assert [user.values[f"##createCH-{n}"] for n in (1, 2, 3, 4)] == [
        True,
        False,
        False,
        False,
    ]
    user.toggle("CH-3")
    assert not user.values["##createCH-3"]
    assert (user.steps(), user.project.revision) == (steps, revision)

    user.press(S.TUNNEL_GAS_APPLY)
    assert not user.dialog_open
    assert user.functions() == {"Lamp 10": ("Kitchen", "FT-1")}
    assert user.steps() == steps + 1


def test_type_and_room_change_for_all_selected(user: _User) -> None:
    steps = user.steps()
    user.suggest()
    user.row("CH-3")
    user.row("CH-4", CTRL)
    user.pick("##type", "##typeFT-10")
    user.pick("##room", f"##room{_space(user.project, 'Bath').id}")
    for channel in ("CH-3", "CH-4"):
        assert user.cells[channel][0] == "Bath"
        assert user.cells[channel][2] == M.SPACES_FN_TYPE_SOCKET
        assert user.values[f"##create{channel}"]
    assert user.cells["CH-1"][0] == "Kitchen"
    assert user.steps() == steps

    user.press(S.TUNNEL_GAS_APPLY)
    # One undo step for all.
    assert user.functions() == {
        "Lamp 10": ("Kitchen", "FT-1"),
        "Socket": ("Bath", "FT-10"),
        "Fan": ("Bath", "FT-10"),
    }
    assert user.steps() == steps + 1
    assert user.project.undo()
    assert user.functions() == {}


def test_the_possible_rooms_are_listed_first(user: _User) -> None:
    user.suggest()
    user.row("CH-2")
    user.press("##room")
    hall, kitchen, bath = (
        _space(user.project, name).id for name in ("Hall", "Kitchen", "Bath")
    )
    tops = {
        label.split("##")[1]: low.y
        for label, (low, _high) in user.drawn.items()
        if "##possible" in label or ("##room" in label and label != "##room")
    }
    assert sorted(k for k in tops if k.startswith("possible")) == sorted(
        [f"possible{hall}", f"possible{kitchen}"]
    )
    assert max(tops[f"possible{i}"] for i in (hall, kitchen)) < min(
        top for key, top in tops.items() if key.startswith("room")
    )
    assert f"room{bath}" in tops
    user.press(f"##possible{hall}")
    assert user.cells["CH-2"][0] == "Hall"
    # None is suggested for one that nothing tells the room of.
    user.row("CH-3")
    user.press("##room")
    assert not any("##possible" in label for label in user.drawn)


def test_the_name_of_one_is_typed_and_enter_does_not_apply(user: _User) -> None:
    user.suggest()
    user.row("CH-1")
    user.type_name("Ceiling")
    user.key(KEY.enter)
    assert user.dialog_open
    assert user.cells["CH-1"][1] == "Ceiling"
    # The field of another one has its own name; several have none to type.
    user.row("CH-2")
    assert [user.cells[c][1] for c in ("CH-1", "CH-2")] == ["Ceiling", "Lamp 2"]
    user.row("CH-1", CTRL)
    assert "##name" not in user.drawn
    # An empty name is the suggested one.
    user.row("CH-1")
    user.type_name(" ")
    user.key(KEY.enter)
    assert user.cells["CH-1"][1] == "Lamp 10"
    user.type_name("Ceiling")
    user.key(KEY.enter)
    user.press(S.TUNNEL_GAS_APPLY)
    assert user.functions() == {"Ceiling": ("Kitchen", "FT-1")}


def test_suggestions_are_left_out(user: _User) -> None:
    user.suggest()
    user.toggle("CH-1")
    assert not user.values["##createCH-1"]
    # Nothing is left to create.
    assert user.buttons == [False, True]
    # All of the selected ones at once, a row without a room excepted.
    user.press("##suggest_functions_all")
    user.press(f"{S.SUGGEST_FUNCTIONS_CREATE}##selected")
    assert [user.values[f"##createCH-{n}"] for n in (1, 2, 3, 4)] == [
        True,
        False,
        False,
        False,
    ]
    user.press(f"{S.SUGGEST_FUNCTIONS_CREATE}##selected")
    assert not user.values["##createCH-1"]


def test_only_the_shown_ones_are_changed(user: _User) -> None:
    user.suggest()
    user.press("##suggest_functions_all")
    suggestions = user.panel("buildings")._suggestions
    suggestions._filter = "lamp"
    user.frames(3)
    assert list(user.cells) == ["CH-1", "CH-2"]
    user.pick("##type", "##typeFT-10")
    suggestions._filter = ""
    user.frames(3)
    assert [user.cells[f"CH-{n}"][2] for n in (1, 2, 3, 4)] == [
        M.SPACES_FN_TYPE_SOCKET,
        M.SPACES_FN_TYPE_SOCKET,
        M.SPACES_FN_TYPE_SWITCH,
        M.SPACES_FN_TYPE_SWITCH,
    ]
    user.press("##suggest_functions_none")
    assert not any("##suggestion" in label for label in user.selected)


def _selected(user: _User) -> list[str]:
    return sorted(
        label.split(":")[-1] for label in user.selected if "##suggestion" in label
    )


def test_a_click_selects_one_shift_a_range_and_touch_several(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    user.suggest()
    user.row("CH-2")
    user.row("CH-4", SHIFT)
    assert _selected(user) == ["CH-2", "CH-3", "CH-4"]
    user.row("CH-3", CTRL)
    assert _selected(user) == ["CH-2", "CH-4"]
    user.row("CH-1")
    assert _selected(user) == ["CH-1"]
    # A finger has no Ctrl key.
    monkeypatch.setattr(web, "_touch", [True])
    user.row("CH-3")
    assert _selected(user) == ["CH-1", "CH-3"]
    user.row("CH-1")
    assert _selected(user) == ["CH-3"]


def test_a_tap_selects_without_the_mouse_on_the_row_before(user: _User) -> None:
    user.suggest()
    low, high = user.drawn[user.label(":CH-3")]
    io = imgui.get_io()
    io.add_mouse_pos_event(low.x + 50, (low.y + high.y) / 2)
    io.add_mouse_button_event(0, True)
    user.frames()
    io.add_mouse_button_event(0, False)
    user.frames(3)
    assert _selected(user) == ["CH-3"]
    # The checkbox of a row is not the row.
    user.toggle("CH-1")
    assert not user.values["##createCH-1"]
    assert _selected(user) == ["CH-3"]


def test_sorted_by_a_column_a_changed_row_stays_in_its_place(user: _User) -> None:
    user.suggest()
    suggestions = user.panel("buildings")._suggestions

    def sort(column: int, descending: bool = False) -> list[str]:
        suggestions._sort = (column, descending)
        suggestions._order = []
        suggestions._changes += 1
        user.frames(2)
        return list(user.cells)

    # "Lamp 2" before "Lamp 10".
    assert sort(2) == ["CH-4", "CH-2", "CH-1", "CH-3"]
    assert sort(2, True) == ["CH-3", "CH-1", "CH-2", "CH-4"]
    assert sort(0)[0] == "CH-1"
    order = sort(1)
    user.row(order[0])
    user.pick("##room", f"##room{_space(user.project, 'Kitchen').id}")
    assert list(user.cells) == order


def test_the_window_goes_on_while_the_project_is_searched(user: _User) -> None:
    user.search.go.clear()
    wake = threading.Event()
    user.project.wake_ui = wake.set
    user.menu("##spaces_root", S.SUGGEST_FUNCTIONS)
    user.until(lambda: bool(user.search.threads))
    user.frames(20)
    assert user.dialog_open and not user.cells
    assert user.buttons == [False, True]
    assert threading.current_thread() not in user.search.threads
    assert not wake.is_set()
    user.search.go.set()
    user.until(lambda: wake.is_set() and user.buttons[0])
    assert len(user.search.threads) == 1
    # Opened again without a change it is there at once.
    user.press(S.BTN_CANCEL)
    assert not user.dialog_open and user.functions() == {}
    user.suggest()
    assert len(user.search.threads) == 1


def test_cancel_ends_the_search(user: _User) -> None:
    user.search.go.clear()
    user.menu("##spaces_root", S.SUGGEST_FUNCTIONS)
    user.until(lambda: bool(user.search.threads))
    user.press(S.BTN_CANCEL)
    assert not user.dialog_open
    user.search.threads[0].join(10)
    assert user.search.cancelled == 1
    user.search.go.set()
    user.suggest()
    assert len(user.cells) == 4


def test_a_change_meanwhile_is_searched_again_and_keeps_the_choices(
    user: _User,
) -> None:
    user.suggest()
    user.row("CH-3")
    bath, attic = (_space(user.project, name).id for name in ("Bath", "Attic"))
    user.pick("##room", f"##room{bath}")
    user.row("CH-4")
    user.pick("##room", f"##room{attic}")
    # Elsewhere (over MCP) one gets a function, and a room is deleted.
    user.search.go.clear()
    lamp = next(g.id for g in user.project.group_addresses if g.name == "Lamp 10")
    function = user.project.create_function(attic, "FT-1", "Done")
    assert function is not None
    user.project.add_function_group_address(function, lamp)
    user.project.remove_space(attic)
    user.project.create_function(bath, "FT-1", "Done")
    user.frames(5)
    # What it shows may be outdated: it cannot be created.
    assert user.buttons == [False, True]
    user.search.go.set()
    user.until(lambda: user.buttons[0])
    assert user.cells["CH-3"][0] == "Bath"
    assert user.cells["CH-4"][0] == S.SUGGEST_FUNCTIONS_CHOOSE_ROOM
    assert not user.values["##createCH-4"]


def test_one_in_a_function_meanwhile_is_not_listed_any_more(user: _User) -> None:
    user.suggest()
    lamp = next(g.id for g in user.project.group_addresses if g.name == "Lamp 10")
    function = user.project.create_function(
        _space(user.project, "Bath").id, "FT-1", "Done"
    )
    assert function is not None
    user.project.add_function_group_address(function, lamp)
    user.until(lambda: "CH-1" not in user.cells)
    assert list(user.cells) == ["CH-2", "CH-3", "CH-4"]


def test_a_failed_search_is_told_and_not_repeated(user: _User) -> None:
    user.search.fail = OSError("disk full")
    user.menu("##spaces_root", S.SUGGEST_FUNCTIONS)
    message = S.SUGGEST_FUNCTIONS_FAILED.format(error="disk full")
    user.until(lambda: message in user.texts)
    user.frames(10)
    assert user.buttons == [False, True]
    assert len(user.search.threads) == 1
    # Opened again it is searched again.
    user.search.fail = None
    user.press(S.BTN_CANCEL)
    user.suggest()
    assert len(user.cells) == 4


def test_a_busy_project_keeps_the_list(user: _User) -> None:
    user.suggest()
    cells = dict(user.cells)
    # The harness draws frames while another thread holds the project.
    seen: list[tuple[dict[str, list[str]], list[bool]]] = []
    frames = user.frames

    def watched(count: int = 1) -> None:
        frames(count)
        if user.project.loading:
            seen.append((dict(user.cells), user.buttons))

    user.frames = watched  # type: ignore[method-assign]
    user.frames_while_busy()
    assert seen == [(cells, [False, True])]
    assert user.buttons == [True, True]


def test_another_project_closes_the_dialog(user: _User, tmp_path: Path) -> None:
    user.suggest()
    user.project.new(tmp_path / "other.xknx")
    user.frames(5)
    assert not user.dialog_open
    # It has a building, and nothing to suggest.
    user.menu("##spaces_root", S.SUGGEST_FUNCTIONS)
    user.until(lambda: S.SUGGEST_FUNCTIONS_NONE in user.texts)
    assert not user.cells and user.buttons == [False, True]


def test_without_a_building_there_is_nothing_to_open(user: _User) -> None:
    for space in user.project.get_space_tree():
        user.project.remove_space(space.id)
    user.menu("##spaces_root")
    assert user.enabled[S.SUGGEST_FUNCTIONS] is False


def test_rooms_of_the_same_name_are_told_apart(user: _User) -> None:
    upper = _space(user.project, "Upper").id
    assert user.project.create_space(upper, "Room", "Kitchen") is not None
    user.suggest()
    building = user.project.get_space_tree()[0].name
    assert user.cells["CH-1"][0] == f"{building} / Ground / Kitchen"


def test_the_result_of_a_search_is_only_taken_for_the_same_project(
    user: _User,
) -> None:
    project = user.project
    search = project.capture_function_search()
    assert search is not None and search.known is None
    found = search.find(threading.Event())
    assert found == project.function_candidates()
    assert project.take_function_candidates(search, found)
    # Known now: nothing is searched for it.
    again = project.capture_function_search()
    assert again is not None and again.known is found
    project.create_group_address("5/0/1", "Other")
    assert not project.take_function_candidates(search, found)
    changed = project.capture_function_search()
    assert changed is not None and changed.known is None


def test_a_search_stops_when_it_is_cancelled(user: _User) -> None:
    user.project.build_cancelled = lambda: True
    with pytest.raises(BuildCancelled):
        user.project._read_channels(user.id("Alpha"))
    user.project.build_cancelled = None
    # Between the parts of the copy as well.
    snapshot = user.project.capture_model_snapshot()
    assert snapshot is not None
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ImportCancelled):
        user.search._find(snapshot, cancel)


def test_the_searcher_waits_for_a_closed_project(user: _User) -> None:
    searcher = FunctionSearcher(user.project, function_search._start_worker)
    user.project.close()
    assert not searcher.update()
    assert searcher.found is None and user.project.capture_function_search() is None
    # A leftover of the closed project is not taken.
    searcher.forget()
    assert not user.search.threads


def test_the_functions_get_the_group_addresses_with_their_role(user: _User) -> None:
    user.suggest()
    user.press(S.TUNNEL_GAS_APPLY)
    kitchen = _space(user.project, "Kitchen")
    made = next(f for f in kitchen.functions if f.name == "Lamp 10")
    session = user.project._svc._state(user.project._pid or "").session
    assert [(g.group_address_id, g.role) for g in made.group_addresses] == [
        (
            session.query(GroupAddress).filter_by(name="Lamp 10").one().id,
            "SwitchOnOff",
        )
    ]


def test_the_selected_one_tells_its_actuator_as_the_device_lists_do(
    user: _User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also one without a name of its own, which the lists show with its product."""
    label = "1.1.100  Switch Actuator"
    monkeypatch.setattr(
        user.panel("buildings")._suggestions, "_device_text", lambda _id: label
    )
    told: list[str] = []
    real = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        told.append(text)
        real(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    user.suggest()
    user.row("CH-1")
    assert any(text.startswith(f"{label}: Lamp 10 (3/0/1)") for text in told)
    user.panel("buildings")._suggestions._filter = "switch actuator"
    user.frames(2)
    assert set(user.cells) == {"CH-1", "CH-2", "CH-3", "CH-4"}
