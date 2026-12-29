"""From a building function to its devices, with a real mouse: the details of a function and of a
group address below it list the linked group objects, and the menu of the address shows it in the
Group Addresses tree."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests import _tree_user
from editor_gui.plugins.project.tests._tree_user import (
    TreeUser,
    build_project,
    tree_user,
)
from editor_gui.plugins.project.ui import linked_object_rows
from editor_gui.plugins.project.ui.linked_object_rows import (
    MOST_ROWS,
    LinkedObjectRows,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import LinkedGroupObject


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("project")
    build_project(folder)
    return folder


@pytest.fixture
def drawn(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The wrapped texts of the rows, as the last frames drew them."""
    texts: list[str] = []
    real = linked_object_rows.wrapped_text

    def wrapped(text: str, width: float) -> None:
        texts.append(text)
        real(text, width)

    monkeypatch.setattr(linked_object_rows, "wrapped_text", wrapped)
    return texts


@pytest.fixture
def user(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drawn: list[str]
) -> Iterator[TreeUser]:
    """The Buildings and the Group Addresses, and the details of what is selected. The function
    Light has 1/1/1 One (to switch), linked with an output of Alpha and an input of Beta, and
    1/1/2 Two, linked with nothing."""
    monkeypatch.setitem(_tree_user._AREAS, "details", ("_shown_details", "details"))  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        "editor_gui.plugins.project.plugin.ProjectPlugin._shown_details",
        SimpleNamespace(render=lambda: None),
        raising=False,
    )
    trees = ("buildings", "group addresses", "details")
    with tree_user(monkeypatch, files, tmp_path, *trees) as made:
        real_link = imgui.text_link

        def text_link(label: str) -> bool:
            clicked = real_link(label)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            made.drawn[label] = (low, high)
            return clicked

        monkeypatch.setattr(imgui, "text_link", text_link)

        def details() -> None:
            drawn.clear()
            kind, key = made.plugin._details_target()
            if kind == "element":
                made.plugin._render_details((kind, key))

        made.plugin._shown_details = SimpleNamespace(render=details)
        project = made.project
        light = _light(made)
        project.remove_function_group_address(light.group_addresses[0].id)
        project.add_function_group_address(light.id, _ga(made, "One"), "SwitchOnOff")
        project.add_function_group_address(light.id, _ga(made, "Two"))
        _link(made, "Beta", 254)
        _link(made, "Alpha", 253)
        project.request_building_element("function", light.id)
        made.frames(3)
        made.arrow(f"###fn{light.id}")
        yield made


def _light(user: TreeUser) -> Any:
    stack = list(user.project.get_space_tree())
    while stack:
        space = stack.pop()
        if space.functions:
            return space.functions[0]
        stack.extend(space.children)
    raise AssertionError("the function Light is gone")


def _ga(user: TreeUser, name: str) -> int:
    return next(ga.id for ga in user.project.group_addresses if ga.name == name)


def _object(user: TreeUser, device: str, number: int) -> int:
    found = user.project.find_device_by_node_id(user.id(device))
    assert found is not None
    return next(
        co.db_id
        for co in found.com_objects
        if co.number == number and co.db_id is not None
    )


def _link(user: TreeUser, device: str, number: int, address: str = "One") -> int:
    link = user.project.link_com_object_to_ga(
        _object(user, device, number), _ga(user, address)
    )
    assert link is not None
    return link


def _row(user: TreeUser, address: str) -> str:
    """The row of a group address below the function."""
    light = _light(user)
    ref = next(ref for ref in light.group_addresses if ref.name == address)
    return f"##fnga{ref.id}"


def _devices(user: TreeUser) -> list[str]:
    """The devices listed in the details, in order."""
    user.frames(2)
    return [
        label.split("###")[0].split()[-1]
        for label in user.drawn
        if "###linked" in label
    ]


def test_a_function_lists_its_devices(user: TreeUser, drawn: list[str]) -> None:
    assert _devices(user) == ["Alpha", "Beta"]
    one, alpha, beta, two, nothing = drawn
    assert one == f"1/1/1  One  ({M.FUNCTION_ROLE('SwitchOnOff')})"
    assert alpha.startswith("253  ")
    assert alpha.endswith(f"\n{S.LINKED_SENDS_AND_RECEIVES}")
    # 1/1/1 is the sending address of the input, which has no Transmit flag.
    assert beta.startswith("254  ") and beta.endswith(f"\n{S.LINKED_RECEIVES}")
    assert (two, nothing) == ("1/1/2  Two", S.NO_LINKED_GROUP_OBJECT)


def test_the_entries_follow_the_links(user: TreeUser) -> None:
    link = _link(user, "Gamma", 253)
    assert _devices(user) == ["Alpha", "Beta", "Gamma"]
    user.project.remove_links([link])
    assert _devices(user) == ["Alpha", "Beta"]
    user.project.undo()
    assert _devices(user) == ["Alpha", "Beta", "Gamma"]


def test_a_click_opens_the_device(user: TreeUser) -> None:
    user.press(f"###linked{_object(user, 'Beta', 254)}")
    device = user.project.selected_device
    assert device is not None and device.name == "Beta"
    assert user.project.take_focus_editor()
    assert user.project.requested_group_object is None


def test_the_menu_shows_the_object_in_its_table(user: TreeUser) -> None:
    com_object = _object(user, "Beta", 254)
    user.menu(f"###linked{com_object}", S.GA_LINK_SHOW_OBJECT)
    requested = user.project.requested_group_object
    assert requested is not None
    assert (requested.node_id, requested.com_object_id) == (user.id("Beta"), com_object)


def test_an_address_below_a_function_lists_them_too(
    user: TreeUser, drawn: list[str]
) -> None:
    user.press(_row(user, "One"))
    assert _devices(user) == ["Alpha", "Beta"]
    # The list below the Group Addresses tree has the same names in the same order.
    panel = user.panel("group addresses")
    names = panel._com_object_names()
    links = panel._linked_objects.sorted_links(_ga(user, "One"))
    listed = [names[link.com_object_id] for link in links]
    assert [n.device.split()[-1] for n in listed] == ["Alpha", "Beta"]
    assert [d.split("\n")[0] for d in drawn] == [
        f"{n.order[1]}  {n.name}" for n in listed
    ]
    user.press(_row(user, "Two"))
    assert _devices(user) == []
    assert drawn == [S.NO_LINKED_GROUP_OBJECT]


@pytest.mark.parametrize("text", ["", "Three", "One"])
def test_an_address_is_shown_in_its_tree(user: TreeUser, text: str) -> None:
    panel = user.panel("group addresses")
    user.filter("group addresses", text)
    user.press(_row(user, "One"))
    user.menu(_row(user, "One"), S.SHOW_IN_GROUP_ADDRESSES)
    assert user.project.take_focus_group_addresses()
    # A text that matches it stays.
    assert panel._filter_text == ("One" if text == "One" else "")
    row = f"##ga{_ga(user, 'One')}"
    assert any(label.endswith(row) for label in user.selected)
    low, high = user.drawn[user.label(row)]
    window = user_window(user)
    assert window.clip_rect.min.y <= low.y and high.y <= window.clip_rect.max.y
    # Its objects are below that tree now, and not listed twice.
    assert _devices(user) == []


def user_window(user: TreeUser) -> Any:
    return next(
        window
        for window in imgui.get_current_context().windows
        if "ga_tree" in window.name and window.active
    )


def test_a_jump_waits_while_the_project_is_held(user: TreeUser) -> None:
    user.filter("group addresses", "Three")
    user.project.request_group_address(_ga(user, "One"))
    user.frames_while_busy()
    panel = user.panel("group addresses")
    assert panel._filter_text == ""
    assert panel._selection.lead == _ga(user, "One")


def _linked(number: int, *, sends: bool = False, loaded: bool = True) -> Any:
    return LinkedGroupObject(
        node_id=number,
        individual_address=f"1.1.{number}",
        device_name="Push button at the door to the terrace",
        device_text=f"1.1.{number}  Push button at the door to the terrace",
        loaded=loaded,
        com_object_id=number,
        number=number if loaded else None,
        name="Rocker 1" if loaded else "",
        sends=sends,
        receives=False,
        is_sending=True,
    )


class _Rows:
    """The rows of a group address alone, in a window as narrow as on a phone."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, objects: list[Any]) -> None:
        self.links: dict[str, float] = {}
        self.click = ""
        self.shown: list[int] = []
        self.right = 0.0
        real = imgui.text_link

        def text_link(label: str) -> bool:
            real(label)
            self.links[label] = imgui.get_item_rect_max().x
            return bool(self.click) and label.endswith(self.click)

        monkeypatch.setattr(imgui, "text_link", text_link)
        self.rows = LinkedObjectRows(
            of_function=lambda _i: None,
            of_address=lambda _i: objects,
            beside_list=lambda _i: False,
            open_device=lambda _i: None,
            show_object=lambda _i: None,
            show_address=self.shown.append,
        )

    def draw(self) -> None:
        self.links.clear()
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(200, 700))
        imgui.begin("Rows")
        cursor = imgui.get_cursor_screen_pos().x
        self.right = cursor + imgui.get_content_region_avail().x
        self.rows.render("group_address", 7)
        self.rows.render("group_range", 7)
        imgui.end()
        imgui.end_frame()


@pytest.fixture
def context() -> Iterator[None]:
    with _tree_user.input_context():
        yield


@pytest.mark.usefixtures("context")
def test_many_objects_lead_to_the_full_list(monkeypatch: pytest.MonkeyPatch) -> None:
    objects = [_linked(n, sends=True) for n in range(1, MOST_ROWS + 4)]
    rows = _Rows(monkeypatch, objects)
    rows.draw()
    assert len(rows.links) == MOST_ROWS + 1
    more = S.MORE_IN_GROUP_ADDRESSES(3).format(count=3)
    last = list(rows.links)[-1]
    assert "".join(last.split("###")[0].split()) == "".join(more.split())
    rows.click = "###more"
    rows.draw()
    assert rows.shown == [7]


@pytest.mark.usefixtures("context")
def test_long_names_wrap_in_a_narrow_panel(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _Rows(monkeypatch, [_linked(1)])
    rows.draw()
    ((label, right),) = rows.links.items()
    assert "\n" in label and right <= rows.right + 1


@pytest.mark.usefixtures("context")
def test_what_an_object_does_without_a_direction_or_product_data(
    monkeypatch: pytest.MonkeyPatch, drawn: list[str]
) -> None:
    rows = _Rows(monkeypatch, [_linked(1), _linked(2, loaded=False)])
    rows.draw()
    # A device that cannot be opened is no link.
    assert len(rows.links) == 1
    assert drawn == [
        f"1  Rocker 1\n{S.LINKED_NO_DIRECTION}",
        "1.1.2  Push button at the door to the terrace",
        S.LINKED_WITHOUT_PRODUCT_DATA,
    ]
