"""From a telegram, a group object or a line of the statistics to the group address and the device
in the project: with a real mouse, a real project and its Group Addresses tree."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.telegram import GroupAddress, IndividualAddress

from editor_gui.plugins.monitor import statistics_view, ui
from editor_gui.plugins.monitor.address_menu import Address, ProjectPlaces
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.telegram_table_support import (
    SHIFT,
    Filtered,
    sent,
)
from editor_gui.plugins.monitor.tests.telegram_view_support import NotedPlaces
from editor_gui.plugins.monitor.ui import MonitorPanel
from editor_gui.plugins.project.tests._tree_user import (
    TreeUser,
    build_project,
    tree_user,
)
from xknxeditor.app.plugins.monitor.address_filter import AddressKind
from xknxeditor.app.plugins.monitor.project_places import devices_at
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.project.messages import S as P

# pyright: reportPrivateUsage=false


def ga(address: str) -> Address:
    return Address(AddressKind.GROUP_ADDRESS, GroupAddress(address).raw)


def dev(address: str) -> Address:
    return Address(AddressKind.DEVICE, IndividualAddress(address).raw)


# --- the project ----------------------------------------------------------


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
        yield made


def _places(user: TreeUser) -> ProjectPlaces:
    return ProjectPlaces(user.plugin._api)


def _address(user: TreeUser, name: str) -> Address:
    device = user.project.find_device_by_node_id(user.id(name))
    assert device is not None and device.individual_address
    return dev(device.individual_address)


@pytest.mark.parametrize("text", ["", "Three", "One"])
def test_a_group_address_is_selected_also_when_a_filter_hides_it(
    user: TreeUser, text: str
) -> None:
    user.filter("group addresses", text)
    assert _places(user).why_not(ga("1/1/1")) == ""
    _places(user).show(ga("1/1/1"))
    assert user.project.take_focus_group_addresses()
    user.frames(3)
    assert user.marked() == {"One"}
    # A text that matches it stays.
    panel = user.panel("group addresses")
    assert panel._filter_text == ("One" if text == "One" else "")
    assert user.project.selected_element is not None
    assert user.told == []


def test_the_switch_that_hides_a_group_address_goes_off(user: TreeUser) -> None:
    device = user.project.find_device_by_node_id(user.id("Alpha"))
    assert device is not None
    com_object = next(co.db_id for co in device.com_objects if co.db_id is not None)
    two = next(g.id for g in user.project.group_addresses if g.name == "Two")
    assert user.project.link_com_object_to_ga(com_object, two) is not None
    user.press("###ga_only_without_link")
    _places(user).show(ga("1/1/2"))
    user.frames(3)
    assert user.marked() == {"Two"}


def test_a_device_is_opened(user: TreeUser) -> None:
    places, alpha = _places(user), _address(user, "Alpha")
    assert places.why_not(alpha) == ""
    places.show(alpha)
    device = user.project.selected_device
    assert device is not None and device.node_id == user.id("Alpha")
    assert user.project.take_focus_editor()
    assert user.told == []


def test_the_project_is_looked_up_at_the_click(user: TreeUser) -> None:
    """The menu was opened before the edit."""
    places, alpha = _places(user), _address(user, "Alpha")
    assert places.why_not(alpha) == places.why_not(ga("2/1/1")) == ""
    user.project.remove_device(user.id("Alpha"))
    four = next(g.id for g in user.project.group_addresses if g.name == "Four")
    user.project.remove_group_address(four)
    places.show(alpha)
    places.show(ga("2/1/1"))
    assert user.told == [S.SHOW_NO_DEVICE, S.SHOW_NO_GROUP_ADDRESS]
    assert not user.project.take_focus_editor()
    assert not user.project.take_focus_group_addresses()


def test_nothing_is_said_to_be_missing_while_the_project_is_busy(
    user: TreeUser,
) -> None:
    places, alpha = _places(user), _address(user, "Alpha")
    said: list[str] = []
    render = user.panel("group addresses").render

    def draw() -> None:
        render()
        said.append(places.why_not(alpha))
        places.show(alpha)

    user.panel("group addresses").render = draw
    user.frames_while_busy(1)
    assert said[0] == "" and user.told[0] == S.SHOW_BUSY


def _project(
    loaded: dict[int, str],
    unloaded: dict[int, str],
    additional: dict[int, dict[int, str]] | None = None,
) -> Any:
    def devices(addresses: dict[int, str]) -> list[Any]:
        return [
            SimpleNamespace(node_id=node, individual_address=address)
            for node, address in addresses.items()
        ]

    return SimpleNamespace(
        devices=devices(loaded),
        unloaded_devices=devices(unloaded),
        additional_addresses_in_use=lambda: additional or {},
    )


@pytest.mark.parametrize(
    ("project", "found"),
    [
        (_project({1: "1.1.1", 2: ""}, {3: "1.1.10"}), [1]),
        (_project({}, {3: "1.1.1"}), [3]),
        (_project({1: "1.1.1"}, {3: "1.1.1"}), [1, 3]),
        (_project({1: "1.1.1", 2: "1.1.1"}, {}), [1, 2]),
        (_project({1: "1.1.2"}, {}), []),
        # The tunnel of an interface, which has the address itself too in the second case.
        (_project({1: "1.1.2"}, {}, {1: {1: "1.1.1"}}), [1]),
        (_project({1: "1.1.1"}, {}, {1: {1: "1.1.1"}}), [1]),
        (_project({1: "1.1.1", 2: "1.1.2"}, {}, {2: {1: "1.1.1"}}), [1, 2]),
    ],
)
def test_all_devices_at_an_address_count(project: Any, found: list[int]) -> None:
    assert devices_at(project, IndividualAddress("1.1.1").raw) == found


def test_an_address_of_several_devices_opens_none(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    places, alpha = _places(user), _address(user, "Alpha")
    missing = SimpleNamespace(
        node_id=9999,
        individual_address=str(IndividualAddress(alpha.raw)),
        display_name="Old",
    )
    monkeypatch.setattr(
        type(user.project), "unloaded_devices", property(lambda _self: [missing])
    )
    assert places.why_not(alpha) == S.SHOW_SEVERAL_DEVICES
    places.show(alpha)
    assert user.told == [S.SHOW_SEVERAL_DEVICES]
    assert user.project.selected_device is None


def test_a_device_without_product_data_says_so(
    user: TreeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = SimpleNamespace(
        node_id=9999, individual_address="5.5.5", display_name="Old"
    )
    monkeypatch.setattr(
        type(user.project), "unloaded_devices", property(lambda _self: [missing])
    )
    places = _places(user)
    assert places.why_not(dev("5.5.5")) == ""
    places.show(dev("5.5.5"))
    (told,) = user.told
    assert told.endswith(P.DEVICE_PRODUCT_DATA_MISSING)


# --- the menus ------------------------------------------------------------


@pytest.fixture
def new_monitor(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Filtered]]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    io.config_mac_osx_behaviors = False

    def made(kind: MonitorKind = MonitorKind.GROUP) -> Filtered:
        monitor = Filtered(monkeypatch, kind)
        monitor.view._places = NotedPlaces()
        return monitor

    yield made
    imgui.destroy_context(context)


def _shown(monitor: Filtered) -> list[Address]:
    places = monitor.view._places
    assert isinstance(places, NotedPlaces)
    return places.shown


@pytest.mark.parametrize("kind", list(MonitorKind))
def test_a_telegram_leads_to_its_addresses(
    new_monitor: Callable[..., Filtered], kind: MonitorKind
) -> None:
    monitor = new_monitor(kind)
    lamp, to_device = sent("1.1.1", "1/1/1"), sent("1.1.1", "1.1.2")
    broadcast, itself = sent("1.1.1", "0/0/0"), sent("1.1.1", "1.1.1")
    monitor.record(lamp, to_device, broadcast, itself)
    for record, items in (
        (lamp, ["Show Group Address 1/1/1", "Show Device 1.1.1"]),
        (to_device, ["Show Device 1.1.1", "Show Device 1.1.2"]),
        (broadcast, ["Show Device 1.1.1"]),
        (itself, ["Show Device 1.1.1"]),
    ):
        menu = monitor.right_click(record)
        assert menu[: len(items)] == items
        assert not any(item.startswith("Show") for item in menu[len(items) :])
    monitor.choose(lamp, "Show Group Address 1/1/1")
    monitor.choose(to_device, "Show Device 1.1.2")
    assert _shown(monitor) == [ga("1/1/1"), dev("1.1.2")]


def test_what_cannot_be_shown_is_gray(new_monitor: Callable[..., Filtered]) -> None:
    monitor = new_monitor()
    places = cast(NotedPlaces, monitor.view._places)
    places.missing = {dev("1.1.1"): S.SHOW_SEVERAL_DEVICES}
    lamp = sent("1.1.1", "1/1/1")
    monitor.record(lamp)
    monitor.right_click(lamp)
    assert monitor.enabled["Show Group Address 1/1/1"]
    assert not monitor.enabled["Show Device 1.1.1"]


def test_the_monitor_stays_as_it_is(new_monitor: Callable[..., Filtered]) -> None:
    monitor = new_monitor()
    records = [sent("1.1.1", f"1/1/{1 + n % 2}", n) for n in range(200)]
    monitor.record(*records)
    monitor.view.filter = "1.1.1"
    for _ in range(4):
        monitor.frame()
    monitor.click(records[-3])
    monitor.click(records[-5], SHIFT)
    before = (monitor.marked, monitor.view.view, monitor.view._scroll)
    assert before[0] == records[-5:-2]
    monitor.choose(records[-3], "Show Group Address 1/1/2")
    monitor.choose(records[-5], "Show Device 1.1.1")
    assert _shown(monitor) == [ga("1/1/2"), dev("1.1.1")]
    after = (monitor.marked, monitor.view.view, monitor.view._scroll)
    assert after == before and before[2] > 0
    assert monitor.view.filter == "1.1.1" and not monitor.view.address_filters
    assert len(monitor.log) == len(records)


class Rows:
    """The Group Objects or the Statistics tab, with the rows clicked where they are drawn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, monitor: Filtered) -> None:
        self.monitor = monitor
        self.places = NotedPlaces()
        addresses = [
            SimpleNamespace(
                id=n,
                address=f"1/1/{n}",
                name=f"Lamp {n}",
                datapoint_type="DPST-1-1",
                raw=GroupAddress(f"1/1/{n}").raw,
            )
            for n in range(1, 4)
        ]
        self.panel = MonitorPanel(
            monitor.service,
            monitor.connection,
            lambda: cast(Any, addresses),
            lambda: monitor.index,
            places=self.places,
        )
        self.rows: dict[str, tuple[float, float]] = {}
        for module in (ui, statistics_view):
            real = module.row_selectable

            def note(label: str, *args: Any, _real: Any = real) -> Any:
                result = _real(label, *args)
                low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                self.rows[label] = (low.x + 300, (low.y + high.y) / 2)
                return result

            monkeypatch.setattr(module, "row_selectable", note)

    def open(self, tab: str) -> None:
        self.monitor.screen.draw = self.panel.render
        self.panel.open_tab(tab)
        for _ in range(4):
            self.frame()

    def frame(self) -> None:
        self.rows.clear()
        self.monitor.frame()

    def button(self, button: int, down: bool) -> None:
        imgui.get_io().add_mouse_button_event(button, down)
        self.frame()

    def move(self, position: tuple[float, float]) -> None:
        imgui.get_io().add_mouse_pos_event(*position)
        self.frame()

    def menu(self, row: str) -> list[str]:
        self.move(self.rows[row])
        self.button(1, True)
        self.button(1, False)
        self.frame()
        return list(self.monitor.menu)

    def choose(self, item: str) -> None:
        self.move(self.monitor.menu[item])
        self.button(0, True)
        self.button(0, False)
        self.frame()
        assert not self.monitor.menu


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch, new_monitor: Callable[..., Filtered]) -> Rows:
    return Rows(monkeypatch, new_monitor())


def test_a_group_object_leads_to_its_group_address(rows: Rows) -> None:
    rows.open("objects")
    assert rows.menu("1/1/2##mon2") == ["Show Group Address 1/1/2"]
    # Another row while the menu is open.
    assert rows.menu("1/1/3##mon3") == ["Show Group Address 1/1/3"]
    rows.choose("Show Group Address 1/1/3")
    assert rows.places.shown == [ga("1/1/3")]
    # The address the bar above writes to stays.
    assert rows.panel._selected is None


def test_the_statistics_lead_to_devices_and_group_addresses(rows: Rows) -> None:
    rows.monitor.record(sent("1.1.1", "1/1/1"), sent("1.1.2", "1/1/1"))
    rows.places.missing = {dev("1.1.2"): S.SHOW_NO_DEVICE}
    rows.open("statistics")
    lamp, button, other = (
        f"##{address.raw}" for address in (ga("1/1/1"), dev("1.1.1"), dev("1.1.2"))
    )
    assert rows.menu(lamp) == ["Show Group Address 1/1/1"]
    rows.choose("Show Group Address 1/1/1")
    assert rows.menu(button) == ["Show Device 1.1.1"]
    rows.choose("Show Device 1.1.1")
    assert rows.menu(other) == ["Show Device 1.1.2"]
    assert rows.monitor.enabled == {"Show Device 1.1.2": False}
    assert rows.places.shown == [ga("1/1/1"), dev("1.1.1")]


def test_the_menu_is_of_the_row_pressed(rows: Rows) -> None:
    """The order of the statistics changes with every telegram."""
    first, second = dev("1.1.1"), dev("1.1.2")
    rows.monitor.record(sent("1.1.1", "1/1/1"), sent("1.1.1", "1/1/1"))
    rows.monitor.record(sent("1.1.2", "1/1/1"))
    rows.open("statistics")
    place = rows.rows[f"##{first.raw}"]
    rows.move(place)
    rows.button(1, True)
    rows.monitor.record(*(sent("1.1.2", "1/1/1") for _ in range(5)))
    rows.frame()
    assert rows.rows[f"##{second.raw}"] == place
    rows.button(1, False)
    rows.frame()
    assert list(rows.monitor.menu) == ["Show Device 1.1.1"]


def test_a_click_beside_the_rows_opens_no_menu(rows: Rows) -> None:
    rows.open("objects")
    x, y = rows.rows["1/1/3##mon3"]
    rows.move((x, y + 200))
    rows.button(1, True)
    rows.button(1, False)
    rows.frame()
    assert not rows.monitor.menu
