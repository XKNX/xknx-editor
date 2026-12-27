"""The filter above the Buildings tree finds whatever text the tree shows, in the language of the
window, and opens a function found by one of its group addresses for as long as it is found."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import spaces
from editor_gui.plugins.project.ui.building_search import BuildingSearch
from editor_gui.plugins.project.ui.spaces import SpacesPanel
from editor_gui.plugins.project.ui.tree_drag import dragged_ids
from editor_gui.strings import get_locale, set_locale
from editor_gui.widgets.tests._tree_input import TreeInput, input_context
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import BuildingsView
from xknxeditor.proj.core.service import (
    FunctionGroupAddressInfo,
    FunctionInfo,
    SpaceDeviceInfo,
    SpaceInfo,
    TradeDeviceInfo,
    TradeInfo,
)

from ._tree_user import CTRL, KEY, TreeUser, build_project, tree_user


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture(autouse=True)
def language() -> Iterator[None]:
    before = get_locale()
    set_locale("en")
    yield
    set_locale(before)


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TreeUser]:
    with tree_user(monkeypatch, files, tmp_path, "buildings") as made:
        yield made


def _rows(user: TreeUser, text: str) -> list[str]:
    """The rows of the tree below its roots with ``text`` in the filter, in tree order."""
    user.filter("buildings", text)
    roots = {M.SPACES_ROOT_BUILDINGS, M.SPACES_ROOT_TRADES}
    rows = [label for label in user.drawn if "##" in label]
    texts = [
        label.split("##")[0]
        for label in rows
        if any(kind in label for kind in ("##sp", "##f", "##trade", "##unassigned"))
    ]
    return [text for text in texts if text and text not in roots]


def _space(user: TreeUser, name: str) -> Any:
    def walk(spaces: list[Any]) -> Any:
        for space in spaces:
            found = space if space.name == name else walk(space.children)
            if found is not None:
                return found
        return None

    return walk(user.project.get_space_tree())


LINK = "1/1/1  One"


def _function(user: TreeUser) -> str:
    return f"ƒ Light  [{M.SPACES_FN_TYPE_SWITCH}]"


@pytest.mark.parametrize(
    ("locale", "corridor", "light"),
    [("en", "corridor", "switchable light"), ("de", "flur", "licht")],
)
def test_types_are_found_in_the_language_of_the_window(
    user: TreeUser, locale: str, corridor: str, light: str
) -> None:
    ground = _space(user, "Ground").id
    user.project.create_space(ground, "Corridor", "Passage")
    hall = _space(user, "Hall").id
    user.project.create_space(hall, "DistributionBoard", "Panel")
    set_locale(locale)
    assert M.SPACES_TYPE_CORRIDOR.lower() == corridor
    assert light in M.SPACES_FN_TYPE_SWITCH.lower()

    assert _rows(user, corridor) == ["p", "Ground", "Passage"]
    assert _rows(user, corridor.upper()) == ["p", "Ground", "Passage"]
    # The type as the project stores it is found in every language.
    assert _rows(user, "Corridor")[-1] == "Passage"
    assert _rows(user, "distributionboard") == ["p", "Ground", "Hall", "Panel"]
    assert _rows(user, M.SPACES_TYPE_DISTRIBUTION)[-2:] == ["Hall", "Panel"]
    # The type of a function, as shown and as stored.
    for text in (M.SPACES_FN_TYPE_SWITCH, "FT-1"):
        assert _rows(user, text) == ["p", "Ground", "Kitchen", _function(user)]


def test_the_language_can_change_while_a_text_is_typed(user: TreeUser) -> None:
    user.project.create_space(_space(user, "Ground").id, "Corridor", "Passage")
    assert _rows(user, "Flur") == []
    set_locale("de")
    assert _rows(user, "Flur") == ["p", "Ground", "Passage"]
    set_locale("en")
    assert _rows(user, "Flur") == []


def test_the_role_of_a_group_address_shows_in_the_language_of_the_window(
    user: TreeUser,
) -> None:
    function = _space(user, "Kitchen").functions[0]
    two = user.project.create_group_address("1/1/9", "Nine")
    assert two is not None
    user.project.add_function_group_address(function.id, two, "InfoOnOff")
    assert _rows(user, "nine")[-1] == "1/1/9  Nine  (State)"
    set_locale("de")
    for text in ("(Status)", "InfoOnOff"):
        assert _rows(user, text)[-1] == "1/1/9  Nine  (Status)"
    assert _rows(user, "(State)") == []


def test_a_room_is_found_by_its_number(user: TreeUser) -> None:
    hall = _space(user, "Hall").id
    user.project.set_space_number(hall, "0.17")
    for text in ("0.17", "(0.17)", "hall (0.17)"):
        assert _rows(user, text) == ["p", "Ground", "Hall (0.17)", "1.1.2  Beta"]


def test_a_function_is_found_and_opened_by_its_group_addresses(
    user: TreeUser,
) -> None:
    function = _space(user, "Kitchen").functions[0].id
    two = next(
        ga.id
        for main in user.project.get_group_range_tree()
        for middle in main.children
        for ga in middle.group_addresses
        if ga.text == "1/1/2"
    )
    user.project.add_function_group_address(function, two, "SwitchOnOff")
    parents = ["p", "Ground", "Kitchen", _function(user)]
    second = "1/1/2  Two  (Switching)"
    # By the address, the name and the role, also as the row shows them together. The role as the
    # project stores it is found as well.
    for text in ("1/1/2", "two", "switching", "switchonoff", "1/1/2  two  (switch"):
        assert _rows(user, text) == [*parents, second]
    assert _rows(user, "1/1/1") == [*parents, LINK]
    assert _rows(user, "1/1/") == [*parents, LINK, second]
    # Its row acts as ever: unlinking it leaves the other one.
    user.filter("buildings", "Two")
    user.press("##fnga2")
    user.hit(KEY.delete)
    links = _space(user, "Kitchen").functions[0].group_addresses
    assert [ref.text for ref in links] == ["1/1/1"]
    assert not user.shows("Two") and not user.shows("Light")


def test_all_of_a_function_shows_when_it_or_its_room_is_found(user: TreeUser) -> None:
    function = _space(user, "Kitchen").functions[0].id
    kitchen = _space(user, "Kitchen").id
    three = next(
        ga.id
        for main in user.project.get_group_range_tree()
        for middle in main.children
        for ga in middle.group_addresses
        if ga.name == "Three"
    )
    user.project.add_function_group_address(function, three, "")
    links = [LINK, "1/2/1  Three"]
    user.project.set_element_description("function", function, "Number One")
    assert _rows(user, "one")[-2:] == links
    user.project.set_element_description("function", function, "")
    assert _rows(user, "one")[-1:] == links[:1]
    user.project.set_space_description(kitchen, "Zone")
    rows = _rows(user, "one")
    assert rows[-2:] == links and "1.1.1  Alpha" in rows


@pytest.mark.parametrize("opened", [False, True])
def test_clearing_the_filter_leaves_the_function_as_it_was(
    user: TreeUser, opened: bool
) -> None:
    if opened:
        user.arrow("##fn1")
    assert user.shows("One") is opened
    assert LINK in _rows(user, "1/1/1")
    # Found another way, it is not opened for it.
    assert (LINK in _rows(user, "Light")) is opened
    assert LINK in _rows(user, "One")
    _rows(user, "")
    assert user.shows("Light")
    assert user.shows("One") is opened


def test_trades_are_searched_the_same_way(user: TreeUser) -> None:
    trades = {t.name: t.id for t in user.project.get_trade_tree()}
    user.project.set_trade_field(trades["Lighting"], "number", "T7")
    user.project.create_trade(trades["Heating"], "Pumps")
    alpha = "1.1.1  Alpha"
    # A trade found itself shows its devices, as a building part does.
    for text in ("t7", "T7 Light", "lighting"):
        assert _rows(user, text) == ["T7 Lighting", alpha]
    assert _rows(user, "pumps") == ["Heating", "Pumps"]
    assert _rows(user, "alpha") == [
        *("p", "Ground", "Kitchen", alpha),
        "T7 Lighting",
        # Both rows have the same text.
        alpha,
    ]


def test_a_device_without_a_number_is_found_by_its_line(user: TreeUser) -> None:
    delta = user.id("Delta")
    user.project.park_device(delta)
    row = next(r for r in _rows(user, "delta") if "Delta" in r)
    assert row == "1.2.-  Delta"
    assert row in _rows(user, "1.2.-")


def test_the_result_follows_the_project(user: TreeUser) -> None:
    """The same text finds what an edit just made, also after an undo."""
    assert _rows(user, "attic") == []
    user.project.create_space(_space(user, "p").id, "Floor", "Attic")
    assert _rows(user, "attic") == ["p", "Attic"]
    assert user.project.undo()
    assert _rows(user, "attic") == []


def test_devices_the_filter_hides_are_left_alone(user: TreeUser) -> None:
    """The device marked before is hidden when a function is found by its group address."""
    user.press("Beta")
    assert not {"1.1.2  Beta"} & set(_rows(user, "1/1/1"))
    state, steps = user.state(), user.steps()
    for keys in ((KEY.delete,), (KEY.x, CTRL), (KEY.v, CTRL)):
        user.hit(*keys)
        assert S.CONTEXT_DELETE not in user.drawn
    user.drag("##fn1", "Kitchen")
    assert (user.state(), user.steps()) == (state, steps)
    # Dragging a device found takes only that one along.
    _rows(user, "Alpha")
    user.drag("##spdev1", "Ground")
    assert "Beta" in [d.name for d in _space(user, "Hall").devices]


# -- once per text and project state ---------------------------------------------------------


def _device(ident: int, name: str) -> SpaceDeviceInfo:
    return SpaceDeviceInfo(ident, name, f"1.1.{ident}", "", "Dimmer", "HW", "Maker")


def _view() -> BuildingsView:
    link = FunctionGroupAddressInfo(1, 10, "3/2/1", "Hall", "Status")
    function = FunctionInfo(1, "", "FT-6", "Reading\nlamp", [link], "Desk")
    room = SpaceInfo(
        *(2, "", "Room", "7", "", "Sunny  side", []),
        devices=[_device(1, "One")],
        functions=[function],
    )
    house = SpaceInfo(1, "House", "Building", "", "", "", [room], [], [])
    trade = TradeInfo(1, "", "", "", [], [TradeDeviceInfo(1, _device(2, "Two"))])
    return BuildingsView([house], [trade], [_device(3, "Three")])


def test_a_text_is_searched_once_until_something_changes() -> None:
    labels: list[int] = []

    def label(device: SpaceDeviceInfo) -> str:
        labels.append(device.id)
        return device.name

    search = BuildingSearch(label)
    view = _view()
    assert search.find(view, "  ") is None and labels == []
    first = search.find(view, "one")
    assert labels == [1, 2, 3]
    # Another view of the same lists, as in every frame, and the same text written otherwise.
    again = BuildingsView(view.spaces, view.trades, view.unassigned)
    assert search.find(again, " ONE ") is first
    other = search.find(view, "two")
    assert other is not None and other is not first and other.devices == {2}
    assert labels == [1, 2, 3]
    # A change of any of the three.
    for changed in (
        replace(view, spaces=list(view.spaces)),
        replace(view, trades=list(view.trades)),
        replace(view, unassigned=[]),
    ):
        labels.clear()
        assert search.find(changed, "two") is not other
        assert labels
    labels.clear()
    set_locale("de")
    german = search.find(changed, "raum")
    assert german is not None and german.spaces == {2} and labels


@pytest.mark.parametrize(
    "text",
    [
        *("room", "(7)", "sunny side", "reading lamp", "desk", "ft-6", "dimmable"),
        *("3/2/1 status (hall)", "maker", "hw", "dimmer", "1.1.1"),
    ],
)
def test_every_text_shows_the_way_to_it(text: str) -> None:
    found = BuildingSearch(lambda d: d.name).find(_view(), text)
    assert found is not None
    assert found.shown_spaces == {1, 2}


def test_no_text_is_found_across_two_texts() -> None:
    found = BuildingSearch(lambda d: d.name).find(_view(), "room room")
    assert found is not None and not found.shown_spaces


# -- a large project -------------------------------------------------------------------------

_FUNCTIONS = 60


class _Large:
    """The panel with a room of many functions of three group addresses each, all found."""

    def __init__(self) -> None:
        self.selected: list[tuple[str, int]] = []
        functions = [
            FunctionInfo(
                *(number, f"Light {number}", "FT-1", ""),
                [
                    FunctionGroupAddressInfo(
                        *(number * 10 + i, number * 10 + i, f"1/{i}/{number}"),
                        *("", f"Lamp {number}"),
                    )
                    for i in range(3)
                ],
            )
            for number in range(_FUNCTIONS)
        ]
        room = SpaceInfo(1, "Hall", "Room", "", "", "", [], [], functions)
        view = BuildingsView([room])
        self.panel = SpacesPanel(
            get_buildings_view=lambda: view,
            on_select_device_id=lambda _n: None,
            on_select_element=lambda kind, ident: self.selected.append((kind, ident)),
            on_move_function=lambda _f, _s: None,
            on_add_function_ga=lambda _f, _g, _r: None,
            get_ga_range_tree=list,
        )
        self.panel._filter_text = "lamp"  # pyright: ignore[reportPrivateUsage]
        self.input = TreeInput(self.panel.render, "spaces_tree")


class _Drawn:
    """The rows drawn; ``skip`` off draws all of them."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.skip = True
        self.rows: dict[str, float] = {}
        out_of_view = spaces.row_out_of_view
        monkeypatch.setattr(
            spaces,
            "row_out_of_view",
            lambda *, keep=False, rows=1: (
                self.skip and out_of_view(keep=keep, rows=rows)
            ),
        )
        for name in ("tree_node", "row_selectable"):
            self._watch(monkeypatch, name, getattr(spaces, name))

    def _watch(self, monkeypatch: pytest.MonkeyPatch, name: str, real: Any) -> None:
        def draw(label: str, *args: Any) -> Any:
            result = real(label, *args)
            self.rows[label] = imgui.get_item_rect_min().y
            return result

        monkeypatch.setattr(spaces, name, draw)

    def frame(self, large: _Large) -> dict[str, float]:
        self.rows.clear()
        large.input.frames()
        return dict(self.rows)


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Drawn]:
    with input_context():
        yield _Drawn(monkeypatch)


@pytest.mark.parametrize("scale", [1.0, 1.1, 1.25])
def test_only_the_functions_found_near_the_visible_part_are_drawn(
    drawn: _Drawn, scale: float
) -> None:
    imgui.get_style().font_scale_main = scale
    large = _Large()
    for place in (0, 1500, 100_000):
        shown: list[dict[str, float]] = []
        heights: list[float] = []
        for drawn.skip in (False, True):
            large.input.scroll(place)
            shown.append(drawn.frame(large))
            heights.append(large.input.window.content_size.y)
        everything, near = shown
        assert len(everything) > _FUNCTIONS * 4
        assert 20 < len(near) < 80
        # Skipping rows moves none of the others.
        assert near == {label: everything[label] for label in near}
        assert heights[0] == heights[1]


@pytest.mark.parametrize(
    "keys",
    [
        (KEY.down_arrow,) * 7,
        (KEY.page_down, KEY.page_down, KEY.up_arrow),
        (KEY.end, KEY.up_arrow, KEY.home),
    ],
)
def test_the_keyboard_reaches_functions_out_of_view(
    drawn: _Drawn, keys: tuple[imgui.Key, ...]
) -> None:
    reached: list[list[tuple[str, int]]] = []
    for drawn.skip in (False, True):
        large = _Large()
        large.input.scroll(0)
        large.input.click(150, 21 * 2.5)
        assert large.selected == [("function", 0)]
        for key in keys:
            large.input.key(key)
        reached.append(large.selected)
    assert len(reached[0]) > 1 and reached[0] == reached[1]


@pytest.mark.parametrize("row", [2, 3])
def test_what_is_selected_is_drawn_out_of_view(drawn: _Drawn, row: int) -> None:
    """A function (or a group address of it): its keys work wherever the tree is scrolled."""
    large = _Large()
    large.input.click(150, 21 * (row + 0.5))
    assert large.selected == [("function", 0) if row == 2 else ("group_address", 0)]
    large.input.scroll(3000)
    assert any(label.endswith("fn0") for label in drawn.frame(large))
    assert not any(label.endswith("fn1") for label in drawn.frame(large))


def test_a_function_dragged_is_drawn_out_of_view(drawn: _Drawn) -> None:
    """The drag ends when its row is not drawn any more."""
    large = _Large()
    large.input.scroll(0)
    large.input.click(150, 21 * 6.5)
    assert large.selected == [("function", 1)]
    # Another one is selected then.
    large.panel._selected_function = 0  # pyright: ignore[reportPrivateUsage]
    x, y = imgui.get_io().mouse_pos
    large.input.button(True)
    large.panel._selected_function = 0  # pyright: ignore[reportPrivateUsage]
    imgui.get_io().add_mouse_pos_event(x + 20, y + 20)
    large.input.frames(3)
    assert dragged_ids("function") == (1,)
    large.input.scroll(3000)
    assert any(label.endswith("fn1") for label in drawn.frame(large))
    assert dragged_ids("function") == (1,)
    large.input.button(False)


def test_the_dialog_of_a_function_stays_open_when_scrolled_away(drawn: _Drawn) -> None:
    large = _Large()
    dialog = f"{S.SPACES_FN_LINK_TITLE}###linkfn0"
    large.panel._pending_popup_id = dialog  # pyright: ignore[reportPrivateUsage]
    large.input.frames(3)
    assert large.input.open_menus == 1
    large.input.scroll(3000)
    assert not any(label.endswith("fn0") for label in drawn.frame(large))
    assert large.input.open_menus == 1


def test_the_texts_are_ready_when_the_filter_is_clicked(drawn: _Drawn) -> None:
    """The first letter typed does not wait for them."""
    made: list[bool] = []
    large = _Large()
    search = large.panel._search  # pyright: ignore[reportPrivateUsage]
    make = search._make_index  # pyright: ignore[reportPrivateUsage]

    def made_index(view: BuildingsView) -> Any:
        made.append(True)
        return make(view)

    large.panel._filter_text = ""  # pyright: ignore[reportPrivateUsage]
    search._trees = None  # pyright: ignore[reportPrivateUsage]
    search._make_index = made_index  # pyright: ignore[reportPrivateUsage]
    large.input.frames(3)
    assert made == []
    # The field is above the tree.
    top = large.input.window.pos.y
    imgui.get_io().add_mouse_pos_event(100, top - 12)
    large.input.frames(2)
    large.input.button(True)
    large.input.button(False)
    assert made == [True]
    imgui.get_io().add_input_character(ord("l"))
    large.input.frames(2)
    assert large.panel._filter_text == "l"  # pyright: ignore[reportPrivateUsage]
    assert made == [True]
