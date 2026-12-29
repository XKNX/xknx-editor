"""Elements renamed one after the other with the keyboard alone: F2, name, Enter, Down. In the
whole editor (see :mod:`editor_gui.tests._touch_app`), as only there it shows where the keyboard is
and which panel is in front."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from editor_gui.tests._touch_app import APP, Phone, Steps
from editor_gui.tests.layout_app_support import _open_project, _places, _run, _tabs

# pyright: reportPrivateUsage=false


def _key(phone: Phone, code: str, rest: int = 8) -> Steps:
    phone.send(t="key", code=code, d=True)
    yield 2
    phone.send(t="key", code=code, d=False)
    yield rest


def _open(name: str) -> None:
    """Bring a panel to the front of its section."""
    window = _tabs()[name]
    window.is_visible = True
    window.focus_window_at_next_frame = True


def _row(phone: Phone, name: str) -> str:
    """The label of the tree row that shows the element ``name``."""
    (label,) = [
        label
        for label in phone.rects
        if "##" in label
        and label.split("##")[0].split()[-1:] == [name]
        and not label.startswith(("tab:", "menu:"))
    ]
    return label


def _choose(phone: Phone, name: str) -> Steps:
    yield 6
    yield from phone.click(_row(phone, name))


def _type_name(phone: Phone, name: str) -> Steps:
    """F2 and a new name, without leaving the field."""
    yield from _key(phone, "F2")
    phone.send(t="text", s=name)
    yield 4


def _rename(phone: Phone, name: str, then: str = "ArrowDown") -> Steps:
    yield from _type_name(phone, name)
    yield from _key(phone, "Enter")
    if then:
        yield from _key(phone, then)


def _keyboard_in(area: str) -> bool:
    from imgui_bundle import imgui

    context = imgui.get_current_context()
    return (
        context.active_id == 0
        and context.nav_window is not None  # pyright: ignore[reportUnnecessaryComparison]
        and area in context.nav_window.name
    )


def _names(items: Any) -> list[str]:
    return [item.name for item in items]


def _devices(phone: Phone) -> list[str]:
    devices = sorted(phone.project.devices, key=lambda d: d.individual_address)
    return _names(devices)


def _topology(phone: Phone) -> Steps:
    yield from _open_project(phone)
    _open("topology")
    yield 10
    yield from _choose(phone, "Hall")
    yield from _rename(phone, "One")
    yield from _rename(phone, "Two", "")
    assert _devices(phone) == ["One", "Two"]
    assert _keyboard_in("topology_tree")
    # The area, its line and the first device, one after the other: also Up.
    yield from _key(phone, "ArrowUp")
    yield from _rename(phone, "Uno", "")
    assert _devices(phone) == ["Uno", "Two"]
    # A name corrected at once.
    yield from _rename(phone, "Eins")
    yield from _rename(phone, "Zwei", "")
    assert _devices(phone) == ["Eins", "Zwei"]


def _groups(phone: Phone) -> Steps:
    yield from _open_project(phone)
    for address in ("1/1/2", "1/1/3"):
        phone.project.create_group_address(address, f"Lamp{address[-1]}", "1.001")
    middle = phone.project.get_group_range_tree()[0].children[0]
    # Opens its groups.
    phone.project.request_group_address(middle.group_addresses[0].id)
    _open("group_addresses")
    yield 10
    yield from _choose(phone, "Light")
    for name in ("First", "Second"):
        yield from _rename(phone, name)
    yield from _rename(phone, "Third", "")
    middle = phone.project.get_group_range_tree()[0].children[0]
    assert _names(middle.group_addresses) == ["First", "Second", "Third"]
    assert _keyboard_in("ga_tree")


def _buildings(phone: Phone) -> Steps:
    yield from _open_project(phone)
    project = phone.project
    (building,) = project.get_space_tree()
    for name in ("Attic", "Bath", "Cellar"):
        project.create_space(building.id, "Room", name)
    ids = {s.name: s.id for s in project.get_space_tree()[0].children}
    _open("buildings")
    yield 10

    def named() -> dict[str, str]:
        now = {s.id: s.name for s in project.get_space_tree()[0].children}
        return {name: now[ident] for name, ident in ids.items()}

    # "Attic" goes to the end of the list; "Bath" was next, and not the row now below.
    yield from _choose(phone, "Attic")
    yield from _rename(phone, "Yard")
    yield from _rename(phone, "Aisle")
    yield from _rename(phone, "Zoo", "")
    assert named() == {
        "Attic": "Yard",
        "Bath": "Aisle",
        "Cellar": "Zoo",
        "Room": "Room",
    }
    assert _keyboard_in("spaces_tree")
    # Only the first Down: after the one that goes to "Room", the next row in the list is next.
    yield from _choose(phone, "Aisle")
    yield from _rename(phone, "Xylo", "ArrowDown")
    yield from _key(phone, "ArrowDown")
    yield from _rename(phone, "Nook", "")
    assert named() == {
        "Attic": "Yard",
        "Bath": "Nook",
        "Cellar": "Zoo",
        "Room": "Room",
    }
    # Up goes to the one that was before.
    yield from _choose(phone, "Zoo")
    yield from _rename(phone, "Abbey", "ArrowUp")
    yield from _rename(phone, "Patio", "")
    assert named()["Attic"] == "Patio"


def _trades(phone: Phone) -> Steps:
    yield from _open_project(phone)
    project = phone.project
    ids = {n: project.create_trade(None, n) for n in ("Alarm", "Blinds", "Climate")}
    _open("buildings")
    yield 10
    yield from _choose(phone, "Alarm")
    yield from _rename(phone, "Zinc")
    yield from _rename(phone, "Yarn")
    yield from _rename(phone, "Xenon", "")
    now = {t.id: t.name for t in project.get_trade_tree()}
    assert [now[i] for i in ids.values()] == ["Zinc", "Yarn", "Xenon"]
    assert _keyboard_in("spaces_tree")


def _other_ways(phone: Phone) -> Steps:
    """Escape, a refused name, and the field left or entered in another way."""
    from imgui_bundle import imgui

    yield from _open_project(phone)
    _open("topology")
    yield 10
    yield from _choose(phone, "Hall")
    yield from _type_name(phone, "Nothing")
    yield from _key(phone, "Escape")
    assert _devices(phone) == ["Hall", "Kitchen"]
    assert _keyboard_in("topology_tree")
    yield from _key(phone, "ArrowDown")
    yield from _rename(phone, "Cook", "")
    assert _devices(phone) == ["Hall", "Cook"]

    # Refused, as something else renamed it meanwhile: the keyboard stays in the details.
    yield from _choose(phone, "Hall")
    yield from _type_name(phone, "Mine")
    hall = next(d for d in phone.project.devices if d.name == "Hall")
    phone.project.set_device_name(hall.node_id, "Hall", "Theirs")
    yield from _key(phone, "Enter")
    assert _devices(phone) == ["Theirs", "Cook"]
    assert not _keyboard_in("topology_tree")

    # Tab leaves the field; a click enters it again: Enter does not go to the tree.
    yield from _choose(phone, "Theirs")
    yield from _type_name(phone, "Tabbed")
    yield from _key(phone, "Tab")
    assert _devices(phone) == ["Tabbed", "Cook"]
    yield from _key(phone, "Enter")
    assert not _keyboard_in("topology_tree")
    yield from _key(phone, "Escape")
    yield from phone.click("##name")
    assert imgui.get_current_context().active_id != 0
    phone.send(t="text", s="X")
    yield 4
    yield from _key(phone, "Enter")
    assert _devices(phone)[0] != "Tabbed"
    assert not _keyboard_in("topology_tree")

    # Ctrl+S stores the name while it is typed, and the edit goes on.
    yield from _choose(phone, "Cook")
    yield from _type_name(phone, "Chef")
    phone.app._after_open_edit(lambda: None, keep_field=True)
    yield 12
    assert _devices(phone)[1] == "Chef"
    phone.send(t="text", s="s")
    yield 4
    yield from _key(phone, "Enter")
    assert _devices(phone)[1] == "Chefs"
    assert _keyboard_in("topology_tree")


def _filtered(phone: Phone) -> Steps:
    """A new name the filter does not find: Down still goes to the one that was next."""
    yield from _open_project(phone)
    project = phone.project
    (building,) = project.get_space_tree()
    for name in ("Bed1", "Bed2", "Bed3"):
        project.create_space(building.id, "Room", name)
    phone.app._project_plugin._spaces_panel._filter_text = "bed"
    _open("buildings")
    yield 10
    yield from _choose(phone, "Bed1")
    yield from _rename(phone, "Office")
    yield from _rename(phone, "Studio", "")
    names = sorted(_names(project.get_space_tree()[0].children))
    assert names == ["Bed3", "Office", "Room", "Studio"]


def _kitchens(phone: Phone, count: int = 4) -> Steps:
    """The Group Addresses tree filtered for "kitchen": ``count`` addresses in one middle group."""
    yield from _open_project(phone)
    project = phone.project
    for i in range(count):
        project.create_group_address(f"1/1/{i + 2}", f"Kitchen{i}", "1.001")
    phone.app._project_plugin._group_addresses_panel._filter_text = "kitchen"
    _open("group_addresses")
    yield 10


def _group_names(phone: Phone) -> tuple[list[str], list[str]]:
    """The names of the main and middle group, and of the group addresses."""
    (main,) = phone.project.get_group_range_tree()
    (middle,) = main.children
    return [main.name, middle.name], _names(middle.group_addresses)


def _shown_in_details(phone: Phone) -> str:
    """The name of the element selected, which the details show."""
    return phone.app._project_plugin.selected_element().name


def _filtered_groups(phone: Phone) -> Steps:
    """The main group is the first row of this tree: it never gets a name meant for an address."""
    yield from _kitchens(phone)
    groups, _ = _group_names(phone)
    yield from _choose(phone, "Kitchen0")
    for i, name in enumerate(("BathA", "BathB", "BathC")):
        yield from _rename(phone, name)
        assert _shown_in_details(phone) == f"Kitchen{i + 1}"
    addresses = ["Light", "BathA", "BathB", "BathC", "Kitchen3"]
    assert _group_names(phone) == (groups, addresses)


def _filtered_groups_up(phone: Phone) -> Steps:
    yield from _kitchens(phone)
    groups, _ = _group_names(phone)
    yield from _choose(phone, "Kitchen3")
    # Nothing came after the last one, however often Down is pressed. Up still goes back.
    yield from _rename(phone, "BathD")
    yield from _key(phone, "ArrowDown")
    assert _shown_in_details(phone) == "BathD"
    yield from _key(phone, "ArrowUp")
    assert _shown_in_details(phone) == "Kitchen2"
    yield from _rename(phone, "BathC", "ArrowUp")
    assert _shown_in_details(phone) == "Kitchen1"
    yield from _rename(phone, "BathB", "")
    addresses = ["Light", "Kitchen0", "BathB", "BathC", "BathD"]
    assert _group_names(phone) == (groups, addresses)


def _filtered_groups_undone(phone: Phone) -> Steps:
    """Undo brings the renamed one back into the list: Down goes on from it."""
    yield from _kitchens(phone)
    groups, names = _group_names(phone)
    yield from _choose(phone, "Kitchen0")
    yield from _rename(phone, "BathA", "")
    phone.send(t="mods", c=True)
    yield 2
    yield from _key(phone, "KeyZ")
    phone.send(t="mods")
    yield 4
    assert _group_names(phone) == (groups, names)
    yield from _key(phone, "ArrowDown")
    assert _shown_in_details(phone) == "Kitchen1"


def _filtered_groups_scrolled(phone: Phone) -> Steps:
    """Two long middle groups: the first one, with the next address, is scrolled out of view."""
    yield from _kitchens(phone, 100)
    project = phone.project
    for i in range(100):
        project.create_group_address(f"1/2/{i}", f"Kitchen1{i:02}", "1.001")
    yield 10
    yield from _choose(phone, "Kitchen3")
    yield from _rename(phone, "BathA", "")
    x, y = phone.middle(_row(phone, "Kitchen5"))
    phone.send(t="move", x=x, y=y)
    yield 2
    for _ in range(20):
        phone.send(t="wheel", x=0, y=-100)
        yield 4
    # The end of the second group is in view.
    assert _row(phone, "Kitchen199")
    yield from _key(phone, "ArrowDown")
    assert _shown_in_details(phone) == "Kitchen4"
    assert _row(phone, "Kitchen4")


def _halls(phone: Phone) -> Steps:
    """The Topology tree filtered for "hall": four devices in one line."""
    yield from _open_project(phone)
    project = phone.project
    catalog = phone.app._catalog_service
    (entry,) = catalog.get_products()
    for device, name in zip(project.devices, ("Hall1", "Hall2"), strict=True):
        project.set_device_name(device.node_id, device.name, name)
    for name in ("Hall3", "Hall4"):
        project.add_device(
            entry.product_ref_id,
            entry.hardware2program_ref_id,
            name,
            catalog.get_application(APP),
        )
    phone.app._project_plugin._topology_panel._filter_text = "hall"
    _open("topology")
    yield 10


def _line_names(phone: Phone) -> list[str]:
    """The names of the areas, lines and segments."""
    project = phone.project
    areas = project.get_areas()
    lines = [line for area in areas for line in project.get_lines(area.id)]
    segments = [segment for line in lines for segment in line.segments]
    return _names([*areas, *lines, *segments])


def _filtered_devices(phone: Phone) -> Steps:
    yield from _halls(phone)
    lines = _line_names(phone)
    yield from _choose(phone, "Hall1")
    for i, name in enumerate(("BathA", "BathB", "BathC")):
        yield from _rename(phone, name)
        assert phone.project.selected_device.name == f"Hall{i + 2}"
    assert _devices(phone) == ["BathA", "BathB", "BathC", "Hall4"]
    assert _line_names(phone) == lines


def _filtered_devices_up(phone: Phone) -> Steps:
    yield from _halls(phone)
    lines = _line_names(phone)
    yield from _choose(phone, "Hall4")
    for i, name in enumerate(("BathD", "BathC", "BathB")):
        yield from _rename(phone, name, "ArrowUp")
        assert phone.project.selected_device.name == f"Hall{3 - i}"
    assert _devices(phone) == ["Hall1", "BathB", "BathC", "BathD"]
    assert _line_names(phone) == lines


def _far_away(phone: Phone) -> Steps:
    """The new name sorts it far out of view: the element is in view again, and so is the next."""
    yield from _open_project(phone)
    project = phone.project
    (building,) = project.get_space_tree()
    for number in range(80):
        project.create_space(building.id, "Room", f"R{number:02}")
    _open("buildings")
    yield 10
    yield from _choose(phone, "R00")
    yield from _rename(phone, "Zz", "")
    assert _row(phone, "Zz")
    yield from _key(phone, "ArrowDown")
    assert _row(phone, "R01")
    yield from _rename(phone, "Zy", "")
    names = _names(project.get_space_tree()[0].children)
    assert names[-2:] == ["Zy", "Zz"]
    assert "R01" not in names


def _behind_the_device_tab(phone: Phone) -> Steps:
    """The user has moved the Device tab to where the trees are."""
    from imgui_bundle import imgui

    yield from _open_project(phone)
    tabs = _tabs()
    tree = imgui.internal.find_window_by_name(tabs["topology"].label)
    imgui.internal.dock_builder_dock_window(tabs["device"].label, tree.dock_id)
    _open("topology")
    yield 10
    places = _places()
    assert places["topology"] == places["device"], places
    yield from _choose(phone, "Hall")
    yield from _type_name(phone, "One")
    assert tree.hidden or not tree.active  # behind the Device tab
    yield from _key(phone, "Enter")
    assert _keyboard_in("topology_tree")
    yield from _key(phone, "ArrowDown")
    yield from _rename(phone, "Two", "")
    assert _devices(phone) == ["One", "Two"]


def test_devices_are_renamed_one_after_the_other(tmp_path: Path) -> None:
    _run(tmp_path, _topology)


def test_group_addresses_are_renamed_one_after_the_other(tmp_path: Path) -> None:
    _run(tmp_path, _groups)


def test_rooms_are_renamed_in_the_order_they_had(tmp_path: Path) -> None:
    _run(tmp_path, _buildings)


def test_trades_are_renamed_in_the_order_they_had(tmp_path: Path) -> None:
    _run(tmp_path, _trades)


def test_the_tree_takes_the_keyboard_only_after_enter_and_escape(
    tmp_path: Path,
) -> None:
    _run(tmp_path, _other_ways)


def test_a_name_the_filter_does_not_find(tmp_path: Path) -> None:
    _run(tmp_path, _filtered)


@pytest.mark.parametrize(
    "script",
    [
        _filtered_groups,
        _filtered_groups_up,
        _filtered_groups_undone,
        _filtered_groups_scrolled,
        _filtered_devices,
        _filtered_devices_up,
    ],
    ids=lambda script: script.__name__.strip("_"),
)
def test_with_a_filter_only_what_it_finds_is_renamed(
    tmp_path: Path, script: Any
) -> None:
    _run(tmp_path, script)


def test_the_renamed_element_is_in_view(tmp_path: Path) -> None:
    _run(tmp_path, _far_away)


def test_the_tree_comes_to_the_front_again(tmp_path: Path) -> None:
    _run(tmp_path, _behind_the_device_tab)
