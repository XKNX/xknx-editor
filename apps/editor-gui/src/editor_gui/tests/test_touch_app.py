"""The whole editor on a phone (375 x 667) with one finger: open a project, find a device, change
parameters of every kind, link a group address and undo. Each script runs in the app (see
:mod:`editor_gui.tests._touch_app`), so it only imports what the app has loaded."""

from __future__ import annotations

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from editor_gui.tests._touch_app import VALUES, Phone, Steps, ref, run_app


def _run(folder: Path, script: Any) -> None:
    """In a process of its own: the app leaves too much behind for another test."""
    with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as process:
        process.submit(run_app, folder, script).result()


def _open_project(phone: Phone) -> Steps:
    layout = "the phone's layout"
    yield from phone.until(lambda: phone.app._form == "rows", layout)  # pyright: ignore[reportPrivateUsage]
    yield 20
    yield from phone.tap("Open Project (.knxproj/.xknx)…")
    yield from phone.tap("house.xknx")
    yield from phone.tap("Open")
    yield from phone.until(
        lambda: phone.project.is_open and not phone.app._progress_running,  # pyright: ignore[reportPrivateUsage]
        "the project",
    )
    yield 20


def _find_kitchen(phone: Phone) -> Steps:
    """The second device in the topology, by a part of its name."""
    yield from phone.tap("tab:topology")
    yield from phone.wait("1.1.1  Hall##dev1")
    yield from phone.tap("##device_filter")
    yield from phone.type("kit")
    assert phone.find("1.1.1  Hall##dev1") is None
    yield from phone.tap("1.1.2  Kitchen##dev2")
    yield from phone.wait("Parameters (10)")


def _device(phone: Phone, name: str) -> Any:
    (device,) = [d for d in phone.project.devices if d.name == name]
    return device


def _values(phone: Phone, name: str) -> dict[str, str | None]:
    device = _device(phone, name)
    return {kind: device.get_param_value(ref(kind)) for kind in VALUES}


# What is typed into a field, and what is stored then.
_TYPED = {
    "Text": ("Cellar", "Cellar"),
    "Number": ("42", "42"),
    "Float": ("7", "7"),
    "Time": ("00:02:05", "125"),
    "Color": ("00B050", "#00B050"),
    "Date": ("2028-02-29", "2028-02-29"),
}


def _change(phone: Phone, kind: str) -> Steps:
    """Change the parameter of this kind."""
    field = f"##2_{ref(kind)}"
    yield from phone.scroll_to("Right" if kind == "Radio" else field)
    if kind in _TYPED:
        yield from phone.tap(field)
        yield from phone.type(_TYPED[kind][0])
    elif kind == "Slider":
        yield from phone.swipe(phone.middle(field), 80, 0)
    elif kind == "Choice":
        yield from phone.tap(field)
        yield from phone.tap("Green")
    else:
        yield from phone.tap("Right" if kind == "Radio" else field)


def _undo(phone: Phone) -> Steps:
    yield from phone.tap("Edit")
    yield from phone.wait("Undo")
    yield from phone.tap("Undo")


def _change_parameters(phone: Phone) -> Steps:
    yield from _open_project(phone)
    yield from _find_kitchen(phone)
    expected: dict[str, str | None] = dict(VALUES)
    assert _values(phone, "Kitchen") == expected
    for kind in VALUES:
        yield from _change(phone, kind)
        stored = _values(phone, "Kitchen")
        if kind == "Slider":
            assert 50 < int(stored[kind] or 0) < 100
            expected[kind] = stored[kind]
        else:
            expected[kind] = _TYPED[kind][1] if kind in _TYPED else "1"
        # This one, and no other: a swipe over a field changes nothing.
        assert stored == expected
    assert _values(phone, "Hall") == VALUES
    # Each was one step.
    for kind in reversed(VALUES):
        yield from _undo(phone)
        expected[kind] = VALUES[kind]
        assert _values(phone, "Kitchen") == expected
    assert phone.sent <= {"size", "touch", "key", "text"}


def test_parameters_of_every_kind_are_changed_and_undone(tmp_path: Path) -> None:
    _run(tmp_path, _change_parameters)


def _type_in_a_drop_down(phone: Phone) -> Steps:
    """With a keyboard connected to the phone."""
    yield from _open_project(phone)
    yield from _find_kitchen(phone)
    field = f"##2_{ref('Choice')}"
    yield from phone.scroll_to(field)
    yield from phone.tap(field)
    yield from phone.wait("Blue")
    # The phone's own keyboard stays away: it would cover the list.
    assert not phone.hub.text_input
    phone.send(t="key", code="KeyB", d=True)
    phone.send(t="text", s="b")
    yield 3
    phone.send(t="key", code="KeyB", d=False)
    yield 3
    assert _values(phone, "Kitchen") == VALUES
    phone.send(t="key", code="Enter", d=True)
    yield 2
    phone.send(t="key", code="Enter", d=False)
    yield 8
    assert _values(phone, "Kitchen") == {**VALUES, "Choice": "2"}


def test_typing_in_a_drop_down_finds_its_entry(tmp_path: Path) -> None:
    _run(tmp_path, _type_in_a_drop_down)


def _links(phone: Phone) -> list[str]:
    """The group addresses the group object of the device is linked with."""
    project = phone.project
    (com_object,) = _device(phone, "Kitchen").com_objects
    return [
        project.get_group_address(link.group_address_id).address
        for link in project.get_links_for_com_object(com_object.db_id)
    ]


def _swipe_to_add(phone: Phone, row: float, dx: float, dy: float) -> Steps:
    """Swipe the table until the plus of the group object shows."""
    for _ in range(6):
        if phone.find("##add2") is not None:
            break
        yield from phone.swipe((250, row), dx, dy)


def _link_and_undo(phone: Phone) -> Steps:
    yield from _open_project(phone)
    yield from _find_kitchen(phone)
    yield from phone.tap("Group Objects (1)")
    yield from phone.wait("Lamp  ·  Switch")
    # The column of the group addresses is right of what a phone shows.
    row = phone.middle("Lamp  ·  Switch")[1]
    yield from _swipe_to_add(phone, row, -80, 0)
    assert _links(phone) == []
    yield from phone.tap("##add2")
    # One the project has, chosen in the list of all of them.
    yield from phone.tap("1  Main group 1")
    yield from phone.tap("1/1  Middle group 1/1")
    # Its texts are drawn over the row, so the row is found by its id.
    (com_object,) = _device(phone, "Kitchen").com_objects
    (light,) = phone.project.group_addresses
    yield from phone.tap(f"##pick{com_object.db_id}_{light.id}")
    assert _links(phone) == ["1/1/1"]
    # And a new one. The window closed with the link. The plus is below the link now.
    yield from _swipe_to_add(phone, row, 0, -40)
    yield from phone.tap("##add2")
    yield from phone.tap("Create & Link")
    assert _links(phone) == ["1/1/1", "0/0/1"]
    yield from _undo(phone)
    assert _links(phone) == ["1/1/1"]
    # The new address is left, made in steps of their own.
    for _ in range(5):
        if len(phone.project.group_addresses) == 1:
            break
        yield from _undo(phone)
    assert _links(phone) == ["1/1/1"]
    yield from _undo(phone)
    assert _links(phone) == []
    assert phone.sent <= {"size", "touch", "key", "text"}


def test_a_group_address_is_linked_and_the_link_undone(tmp_path: Path) -> None:
    _run(tmp_path, _link_and_undo)


def _drag_and_lose_the_connection(phone: Phone) -> Steps:
    from imgui_bundle import imgui

    def in_the_room() -> list[str]:
        (building,) = phone.project.get_space_tree()
        return [device.name for device in building.children[0].devices]

    def drag_to_the_room(row: str) -> Steps:
        yield from phone.wait(row)
        x, y = phone.middle(row)
        to_x, to_y = phone.middle("Room")
        phone.finger("down", x, y)
        yield 2
        phone.send(t="touch", p="hold")
        yield 2
        for step in range(1, 11):
            phone.finger("move", x + (to_x - x) * step / 10, y + (to_y - y) * step / 10)
            yield 2
        assert imgui.internal.is_drag_drop_active()
        assert imgui.get_io().mouse_down[0]

    yield from _open_project(phone)
    yield from phone.tap("house###sp1")
    yield from phone.tap("Without Space (2)")
    yield from drag_to_the_room("1.1.1  Hall##spdev1")
    phone.lose_connection()
    yield from phone.until(lambda: not imgui.get_io().mouse_down[0], "the release")
    yield 10
    assert in_the_room() == []
    assert not phone.touching
    assert not imgui.internal.is_drag_drop_active()
    # The next one, whose end comes.
    yield from drag_to_the_room("1.1.2  Kitchen##spdev2")
    phone.finger("up", *phone.middle("Room"))
    yield 10
    assert in_the_room() == ["Kitchen"]


def test_a_lost_connection_drops_nothing_and_leaves_no_button_pressed(
    tmp_path: Path,
) -> None:
    _run(tmp_path, _drag_and_lose_the_connection)


def _find_a_room_in_the_palette(phone: Phone) -> Steps:
    """With the Buildings closed: they show again, in front, with the room selected."""
    from imgui_bundle import hello_imgui

    yield from _open_project(phone)
    docking = hello_imgui.get_runner_params().docking_params
    (buildings,) = [
        w for w in docking.dockable_windows if w.label.endswith("###buildings")
    ]
    buildings.is_visible = False
    yield 10
    assert phone.find("tab:buildings") is None
    phone.app._open_palette()  # pyright: ignore[reportPrivateUsage]
    yield 10
    phone.send(t="text", s="house room")
    yield 10
    yield from phone.tap("Room")
    yield from phone.wait("tab:buildings")
    (building,) = phone.project.get_space_tree()
    room = building.children[0]
    yield from phone.wait(f"Room###sp{room.id}")
    assert phone.project.selected_space_id == room.id


def test_a_room_found_in_the_palette_shows_in_the_buildings(tmp_path: Path) -> None:
    _run(tmp_path, _find_a_room_in_the_palette)


def _filter_the_monitor(phone: Phone) -> Steps:
    from imgui_bundle import hello_imgui

    from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
    from xknxeditor.app.plugins.monitor.service import MonitorKind

    channel = phone.app._monitor_plugin.service.channel(MonitorKind.GROUP)  # pyright: ignore[reportPrivateUsage]
    yield from _open_project(phone)
    # Its tab is further right than a phone shows.
    panels = hello_imgui.get_runner_params().docking_params.dockable_windows
    (panel,) = [w for w in panels if w.label.endswith("###monitor")]
    panel.focus_window_at_next_frame = True
    raw = bytes.fromhex("2900BCE011010901010081")  # 1.1.1 to 1/1/1
    channel.log.append(MonitorRecord(RecordKind.TELEGRAM, 0, raw))
    yield from phone.hold("1/1/1")
    yield from phone.tap("Only Group Address 1/1/1")
    assert [entry.address for entry in channel.address_filters] == [0x0901]
    yield from phone.wait("\uf00d Only: 1/1/1 Light")
    # Another project starts without.
    phone.project.new(phone.project.path.with_name("other.xknx"))
    assert not channel.address_filters


def test_a_long_press_filters_the_monitor_until_the_project_changes(
    tmp_path: Path,
) -> None:
    _run(tmp_path, _filter_the_monitor)
