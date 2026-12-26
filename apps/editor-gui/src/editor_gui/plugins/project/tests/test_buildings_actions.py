"""What the menus and dialogs of the Buildings view do: adding building parts and trades with the
Add dialog, moving and deleting them, putting devices into spaces and trades and taking them out."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from sqlalchemy import event

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.element_status import usage_label
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.space_text import add_item_text
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import add_dialog, spaces
from editor_gui.plugins.project.ui.add_dialog import AddRow
from editor_gui.plugins.project.ui.spaces import SpacesPanel
from xknxeditor.proj.core.service import SpaceDeviceInfo

from ._clicks import Clicks


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    yield proj
    proj.close()


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def clicks(monkeypatch: pytest.MonkeyPatch, context: None) -> Clicks:
    return Clicks(monkeypatch, spaces, add_dialog)


def _rows(panel: SpacesPanel) -> list[AddRow]:
    """The rows of the open "Add …" dialog."""
    return panel._adder.request.rows  # pyright: ignore[reportPrivateUsage]


def _ids(project: ProjectService) -> set[int]:
    """The ids of the project's devices, also those without a product."""
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    return {device.id for device in svc.devices(pid)}


def _panel(project: ProjectService, notes: list[str]) -> SpacesPanel:
    return SpacesPanel(
        get_buildings_view=project.buildings_view,
        on_select_device_id=lambda _n: None,
        on_create_function=project.create_function,
        on_create_space=project.create_space,
        get_selected_space_id=lambda: project.selected_space_id,
        on_move_space=project.move_space,
        on_remove_space=project.remove_space,
        on_set_device_space=project.set_device_space,
        on_create_trade=project.create_trade,
        on_move_trade=project.move_trade,
        on_remove_trade=project.remove_trade,
        on_add_trade_device=project.add_trade_device,
        on_remove_trade_device=project.remove_trade_device,
        get_space_devices=project.get_space_devices,
        notify=notes.append,
        one_undo_step=project.one_undo_step,
        on_add_devices=project.add_devices_into,
        on_show_links=project.show_in_bus_diagram,
    )


def _frames(panel: SpacesPanel, count: int = 3) -> None:
    for _ in range(count):
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Buildings")
        panel.render()
        imgui.end()
        imgui.end_frame()


def _device(project: ProjectService, address: int) -> int:
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    segment = next(
        s.id
        for a in svc.topology(pid, 0).areas
        if a.address == 1
        for ln in a.lines
        if ln.address == 1
        for s in ln.segments
    )
    device = svc.add_device(
        pid, segment, "M-1_H-1_P-1", address=address, name=f"D{address}"
    )
    project._bump()  # pyright: ignore[reportPrivateUsage]
    return device


def _names(project: ProjectService) -> list[object]:
    def walk(items: list[object]) -> list[object]:
        return [
            (s.name, walk(s.children), [d.name for d in s.devices])  # type: ignore[attr-defined]
            for s in items
        ]

    return walk(list(project.get_space_tree()))


def _choose(clicks: Clicks, panel: SpacesPanel, context: str, *path: str) -> None:
    """Open the context menu ``context`` and choose ``path``: its submenus, then the item."""
    clicks.context = context
    clicks.menus.update(path[:-1])
    clicks.items.add(path[-1])
    _frames(panel)


def test_the_add_dialog_adds_building_parts(
    project: ProjectService, clicks: Clicks
) -> None:
    notes: list[str] = []
    panel = _panel(project, notes)
    _frames(panel)
    # Buildings: two with the default name, then one named, one undo step per row.
    _choose(clicks, panel, "##spaces_root_ctx", M.SPACES_ADD_BUILDINGS)
    _rows(panel)[0].count = 2
    _rows(panel).append(AddRow(name="Garage"))
    clicks.button = S.BTN_OK
    _frames(panel)
    assert [s.name for s in project.get_space_tree()] == [
        "Garage",
        "New building",
        "New building",
        "p",
    ]
    assert project.history()[1].display_text == (
        M.HISTORY_EV_ADDED_BUILDING_PARTS(2).format(
            count=2, target=M.SPACES_ROOT_BUILDINGS
        )
    )
    assert project.undo() and len(project.get_space_tree()) == 3
    assert project.redo()
    building = project.get_space_tree()[0].id
    # A room with its use, named in the dialog; one without a name is named after its use.
    _choose(
        clicks, panel, f"##spctx{building}", S.SPACES_ADD_MENU, add_item_text("Room")
    )
    _rows(panel)[0].name = "Kitchen"
    _rows(panel)[0].choice = "SU-1"
    _rows(panel).append(AddRow(choice="SU-1"))
    clicks.button = S.BTN_OK
    _frames(panel)
    room = next(s for s in project.get_space_tree()[0].children if s.name == "Kitchen")
    assert room.space_type == "Room" and room.usage == "SU-1"
    named = [s for s in project.get_space_tree()[0].children if s.id != room.id]
    assert [(s.name, s.usage) for s in named][-1] == (usage_label("SU-1"), "SU-1")
    # Cancel adds nothing.
    _choose(
        clicks,
        panel,
        f"##spctx{room.id}",
        S.SPACES_ADD_MENU,
        add_item_text("DistributionBoard"),
    )
    clicks.button = S.ML_CANCEL
    _frames(panel)
    assert (
        next(
            s for s in project.get_space_tree()[0].children if s.id == room.id
        ).children
        == []
    )
    assert notes == []


def test_building_parts_move_and_are_deleted(
    project: ProjectService, clicks: Clicks
) -> None:
    notes: list[str] = []
    building = project.get_space_tree()[0].id
    floor = project.create_space(building, "Floor", "EG")
    room = project.create_space(building, "Room", "Kitchen")
    other = project.create_space(None, "Building", "Garage")
    assert floor is not None and room is not None and other is not None
    panel = _panel(project, notes)
    _frames(panel)
    # The room goes onto the floor …
    _choose(
        clicks, panel, f"##spctx{room}", S.SPACES_MOVE_TO, f"  EG##mv{room}_{floor}"
    )
    assert _names(project)[1] == ("p", [("EG", [("Kitchen", [], [])], [])], [])
    assert [s.name for s in project.get_space_tree()] == ["Garage", "p"]
    # Deleting asks first.
    _choose(clicks, panel, f"##spctx{other}", S.SPACES_DELETE)
    clicks.button = S.SPACES_DELETE
    _frames(panel)
    assert [s.name for s in project.get_space_tree()] == ["p"]
    _choose(clicks, panel, f"##spctx{floor}", S.SPACES_DELETE)
    clicks.button = S.ML_CANCEL
    _frames(panel)
    assert _names(project)[0] == ("p", [("EG", [("Kitchen", [], [])], [])], [])


def test_devices_go_into_spaces_and_out_again(
    project: ProjectService, clicks: Clicks
) -> None:
    notes: list[str] = []
    building = project.get_space_tree()[0].id
    room = project.create_space(building, "Room", "Kitchen")
    assert room is not None
    first, second = _device(project, 5), _device(project, 6)
    panel = _panel(project, notes)
    _frames(panel)
    # "Add > Devices…" of the room brings the catalog to the front, adding into the room.
    _choose(clicks, panel, f"##spctx{room}", S.SPACES_ADD_MENU, S.SPACES_ADD_DEVICES)
    assert project.take_focus_catalog() and project.device_target_space == room
    # "Add > Existing Devices…" of the room lists the devices without a space.
    _choose(
        clicks,
        panel,
        f"##spctx{room}",
        S.SPACES_ADD_MENU,
        S.SPACES_ADD_EXISTING_DEVICES,
    )
    clicks.items.add(f"1.1.5  D5##assignpick{room}_{first}")
    _frames(panel)
    assert _names(project)[0] == ("p", [("Kitchen", [], ["D5"])], [])
    # A device in the "Without Space" section goes into one by its "Move to" (no button).
    clicks.open.add(f"{S.SPACES_UNASSIGNED_TITLE} (1)###unassigned")
    _frames(panel)
    _choose(
        clicks,
        panel,
        f"##spdev_ctx_{second}",
        S.SPACES_MOVE_TO,
        f"  Kitchen##mvdev{room}",
    )
    assert _names(project)[0] == ("p", [("Kitchen", [], ["D5", "D6"])], [])
    # "Show in Bus Diagram" brings the Bus Diagram to the front, showing the device, once.
    _choose(clicks, panel, f"##spdev_ctx_{second}", S.CONTEXT_SHOW_IN_BUS_DIAGRAM)
    assert project.take_focus_bus_diagram()
    assert not project.take_focus_bus_diagram()
    assert project.take_bus_diagram_request() == (second, "")
    assert project.take_bus_diagram_request() is None
    # A building holds no devices: told why.
    panel._report(project.set_device_space(first, building))  # pyright: ignore[reportPrivateUsage]
    assert notes
    # "Unlink" takes it out again.
    _choose(clicks, panel, f"##spdev_ctx_{first}", S.SPACES_UNASSIGN)
    assert _names(project)[0] == ("p", [("Kitchen", [], ["D6"])], [])
    # "Delete" deletes the device from the project, after asking.
    panel._on_delete_device = project.remove_device  # pyright: ignore[reportPrivateUsage]
    _choose(clicks, panel, f"##spdev_ctx_{second}", S.CONTEXT_DELETE)
    clicks.button = S.BTN_CANCEL
    _frames(panel)
    assert second in _ids(project)
    _choose(clicks, panel, f"##spdev_ctx_{second}", S.CONTEXT_DELETE)
    clicks.button = S.CONTEXT_DELETE
    _frames(panel)
    assert second not in _ids(project)
    assert _names(project)[0] == ("p", [("Kitchen", [], [])], [])


def test_a_device_on_no_line_is_listed_without_a_space(
    project: ProjectService, clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    building = project.get_space_tree()[0].id
    room = project.create_space(building, "Room", "Kitchen")
    assert room is not None
    _device(project, 5)
    loose = _device(project, 6)
    project.unlink_device(loose)
    panel = _panel(project, [])
    drawn: list[str] = []
    real = spaces.row_selectable

    def row_selectable(label: str, *args: Any, **kwargs: Any) -> Any:
        drawn.append(label)
        return real(label, *args, **kwargs)

    monkeypatch.setattr(spaces, "row_selectable", row_selectable)
    # The section counts it and shows it, without an address.
    clicks.open.add(f"{S.SPACES_UNASSIGNED_TITLE} (2)###unassigned")
    _frames(panel)
    assert f"D6##spdev{loose}" in drawn
    # The filter finds it.
    drawn.clear()
    panel._filter_text = "D6"  # pyright: ignore[reportPrivateUsage]
    _frames(panel)
    assert {label for label in drawn if "##spdev" in label} == {f"D6##spdev{loose}"}
    panel._filter_text = ""  # pyright: ignore[reportPrivateUsage]
    # "Add > Existing Devices…" of a room offers it.
    _choose(
        clicks,
        panel,
        f"##spctx{room}",
        S.SPACES_ADD_MENU,
        S.SPACES_ADD_EXISTING_DEVICES,
    )
    clicks.items.add(f"D6##assignpick{room}_{loose}")
    _frames(panel)
    assert _names(project)[0] == ("p", [("Kitchen", [], ["D6"])], [])


def test_functions_are_added_in_a_space(
    project: ProjectService, clicks: Clicks
) -> None:
    building = project.get_space_tree()[0].id
    panel = _panel(project, [])
    _frames(panel)
    _choose(
        clicks, panel, f"##spctx{building}", S.SPACES_ADD_MENU, S.SPACES_ADD_FUNCTIONS
    )
    # One named, two of a type without a name (named after it), a custom one without one.
    # The name has the keyboard.
    imgui.get_io().add_input_characters_utf8("Ceiling light")
    _rows(panel).append(AddRow(count=2, choice="FT-6"))
    _rows(panel).append(AddRow(choice="FT-0"))
    clicks.button = S.BTN_OK
    _frames(panel)
    functions = project.get_space_tree()[0].functions
    assert [(f.name, f.function_type) for f in functions] == [
        ("Ceiling light", "FT-1"),
        (M.SPACES_FN_TYPE_DIM, "FT-6"),
        (M.SPACES_FN_TYPE_DIM, "FT-6"),
        (M.SPACES_DEFAULT_FUNCTION, "FT-0"),
    ]
    assert project.history()[1].display_text == M.HISTORY_EV_ADDED_FUNCTIONS(2).format(
        count=2, target="p"
    )


def test_trades_are_added_moved_and_deleted(
    project: ProjectService, clicks: Clicks
) -> None:
    panel = _panel(project, [])
    _frames(panel)
    _choose(clicks, panel, "##trades_root_ctx", S.TRADES_ADD)
    imgui.get_io().add_input_characters_utf8("Lighting")
    clicks.button = S.BTN_OK
    _frames(panel)
    (light,) = project.get_trade_tree()
    clicks.open.add(f"Lighting###trade{light.id}")
    _choose(
        clicks, panel, f"##tradectx{light.id}", S.SPACES_ADD_MENU, S.TRADES_ADD_TRADES
    )
    _rows(panel)[0].count = 2
    clicks.button = S.BTN_OK
    _frames(panel)
    first, second = project.get_trade_tree()[0].children
    assert (first.name, second.name) == (M.TRADES_DEFAULT, M.TRADES_DEFAULT)
    # A sub-trade moves to the top level and below another trade.
    _choose(
        clicks, panel, f"##tradectx{first.id}", S.SPACES_MOVE_TO, S.SPACES_MOVE_ROOT
    )
    assert len(project.get_trade_tree()) == 2
    _choose(
        clicks,
        panel,
        f"##tradectx{first.id}",
        S.SPACES_MOVE_TO,
        f"  {M.TRADES_DEFAULT}##mvtr{first.id}_{second.id}",
    )
    assert [t.name for t in project.get_trade_tree()] == ["Lighting"]
    _choose(clicks, panel, f"##tradectx{light.id}", S.SPACES_DELETE)
    assert project.get_trade_tree() == []


def test_devices_go_into_trades_and_out_again(
    project: ProjectService, clicks: Clicks
) -> None:
    device = _device(project, 5)
    trade = project.create_trade(None, "Lighting")
    assert trade is not None
    panel = _panel(project, [])
    clicks.open.add(f"Lighting###trade{trade}")
    _frames(panel)
    _choose(
        clicks,
        panel,
        f"##tradectx{trade}",
        S.SPACES_ADD_MENU,
        S.SPACES_ADD_EXISTING_DEVICES,
    )
    clicks.items.add(f"1.1.5  D5##tradepick{trade}_{device}")
    _frames(panel)
    assert [d.device.name for d in project.get_trade_tree()[0].devices] == ["D5"]
    # Its context menu takes it out of the trade.
    _choose(clicks, panel, f"##spdev_ctx_t{trade}{device}", S.TRADES_REMOVE_DEVICE)
    assert project.get_trade_tree()[0].devices == []


def test_the_filter_shows_what_matches(project: ProjectService, context: None) -> None:
    building = project.get_space_tree()[0].id
    room = project.create_space(building, "Room", "Kitchen")
    assert room is not None
    project.create_trade(None, "Lighting")
    panel = _panel(project, [])
    for text in ("kitch", "light", "nothing"):
        panel._filter_text = text  # pyright: ignore[reportPrivateUsage]
        _frames(panel, 2)


def test_the_filter_applies_to_devices_without_space(
    project: ProjectService, context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    _device(project, 5)
    _device(project, 6)
    sections: list[str] = []
    rows: list[str] = []
    real_tree_node = spaces.tree_node
    real_row = spaces.row_selectable

    def tree_node(label: str, *args: object) -> bool:
        if label.endswith("##unassigned"):
            sections.append(label.split("##")[0])
        return real_tree_node(label, *args)  # type: ignore[arg-type]

    def row_selectable(label: str, *args: object) -> object:
        rows.append(label.split("##")[0])
        return real_row(label, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(spaces, "tree_node", tree_node)
    monkeypatch.setattr(spaces, "row_selectable", row_selectable)
    panel = _panel(project, [])

    def shown(text: str) -> tuple[list[str], set[str]]:
        sections.clear()
        rows.clear()
        panel._filter_text = text  # pyright: ignore[reportPrivateUsage]
        _frames(panel, 1)
        return list(sections), set(rows)

    assert shown("") == ([f"{S.SPACES_UNASSIGNED_TITLE} (2)"], set())
    # While filtering, the section is open and lists the matching devices only.
    assert shown("d5") == ([f"{S.SPACES_UNASSIGNED_TITLE} (1)"], {"1.1.5  D5"})
    assert shown("1.1.6") == ([f"{S.SPACES_UNASSIGNED_TITLE} (1)"], {"1.1.6  D6"})
    # Without a matching device it is not shown.
    assert shown("kitchen") == ([], set())


def test_move_to_grays_out_where_it_is_and_hides_without_another_place(
    project: ProjectService, clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    building = project.get_space_tree()[0].id
    floor = project.create_space(building, "Floor", "EG")
    room = project.create_space(floor, "Room", "Kitchen")
    assert floor is not None and room is not None
    shown: list[tuple[str, bool]] = []
    menus: list[str] = []
    real_item = imgui.menu_item
    real_begin = imgui.begin_menu

    def menu_item(label: str, *args: object) -> object:
        if "##mv" in label or label == S.SPACES_MOVE_ROOT:
            shown.append((label.split("##")[0].strip(), bool(args[2])))
        return real_item(label, *args)  # type: ignore[arg-type]

    def begin_menu(label: str, *args: object) -> bool:
        menus.append(label)
        return real_begin(label, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(imgui, "menu_item", menu_item)
    monkeypatch.setattr(imgui, "begin_menu", begin_menu)
    clicks2 = Clicks(monkeypatch, spaces)
    panel = _panel(project, [])
    _frames(panel)
    # The room is on the floor: the floor is grayed out, the building can be chosen.
    clicks2.context = f"##spctx{room}"
    clicks2.menus.add(S.SPACES_MOVE_TO)
    _frames(panel, 1)
    assert ("p", True) in shown and ("EG", False) in shown
    # The only building, at the top level already: no "Move to" at all.
    menus.clear()
    clicks2.context = f"##spctx{building}"
    _frames(panel, 1)
    assert S.SPACES_ADD_MENU in menus and S.SPACES_MOVE_TO not in menus
    # A sub-trade can go to the top level; the trade it is in is grayed out.
    light = project.create_trade(None, "Lighting")
    assert light is not None
    inner = project.create_trade(light, "Inside")
    assert inner is not None
    shown.clear()
    clicks2.open.add(f"Lighting###trade{light}")
    _frames(panel)
    clicks2.context = f"##tradectx{inner}"
    clicks2.menus.add(S.SPACES_MOVE_TO)
    _frames(panel, 1)
    assert shown == [(S.SPACES_MOVE_ROOT, True), ("Lighting", False)]


@pytest.mark.usefixtures("context")
def test_a_device_gives_up_its_highlight_to_what_is_selected_after_it(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    building = project.get_space_tree()[0].id
    room = project.create_space(building, "Room", "Kitchen")
    assert room is not None
    device = _device(project, 5)
    project.set_device_space(device, room)
    selected: dict[str, object] = {"node": device, "space": None, "element": None}
    highlighted: list[bool] = []
    real_selectable = imgui.selectable

    def selectable(label: str, flag: bool = False, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        if label.endswith(f"##spdev{device}"):
            highlighted.append(flag)
        return real_selectable(label, flag, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(imgui, "selectable", selectable)
    panel = SpacesPanel(
        get_buildings_view=project.buildings_view,
        on_select_device_id=lambda _n: None,
        get_selected_node_id=lambda: selected["node"],  # type: ignore[arg-type, return-value]
        get_selected_space_id=lambda: selected["space"],  # type: ignore[arg-type, return-value]
        get_selected_element=lambda: selected["element"],  # type: ignore[arg-type, return-value]
    )
    # The device selected: highlighted.
    _frames(panel, 1)
    assert highlighted[-1] is True
    # Its room selected after it: only the room is (the editor still shows the device).
    selected["space"] = room
    _frames(panel, 1)
    assert highlighted[-1] is False
    # An element of another tree (a group address) selected after it.
    selected["space"] = None
    selected["element"] = ("group_address", 1)
    _frames(panel, 1)
    assert highlighted[-1] is False


@pytest.mark.usefixtures("context")
def test_move_during_render_takes_effect_next_frame(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    room = project.create_space(project.get_space_tree()[0].id, "Room", "Kitchen")
    trade = project.create_trade(None, "Lighting")
    assert room is not None and trade is not None
    device = _device(project, 1)
    project.set_device_space(device, room)
    project.add_trade_device(trade, device)
    panel = _panel(project, [])
    panel._filter_text = "D1"  # Expand every section containing the device.
    rows: list[tuple[int | None, int | None]] = []
    moved = False

    def draw(
        device: SpaceDeviceInfo,
        space_id: int | None = None,
        trade_id: int | None = None,
        path: str = "",
    ) -> None:
        nonlocal moved
        rows.append((space_id, trade_id))
        if space_id == room and not moved:
            moved = True
            with project.one_undo_step():
                project.set_device_space(device.id, None)
                project.remove_trade_device(trade, device.id)

    monkeypatch.setattr(panel, "_render_device", draw)

    def frame() -> list[tuple[int | None, int | None]]:
        rows.clear()
        _frames(panel, 1)
        return rows.copy()

    assigned = [(room, None), (None, trade)]
    assert frame() == assigned
    assert frame() == [(None, None)]
    assert project.undo()
    assert frame() == assigned
    assert project.redo()
    assert frame() == [(None, None)]


def test_buildings_view_when_busy_or_switching_projects(
    project: ProjectService, tmp_path: Path
) -> None:
    def populate(name: str, address: int) -> None:
        building = project.get_space_tree()[0]
        project.rename_space(building.id, name)
        project.create_trade(None, name)
        _device(project, address)

    populate("First", 1)
    first = project.buildings_view()
    generation = project.generation
    with ThreadPoolExecutor(max_workers=1) as worker:
        assert worker.submit(project.io_lock.acquire, timeout=5).result()
        try:
            busy = project.buildings_view()
            assert not busy.spaces and not busy.trades and not busy.unassigned
        finally:
            worker.submit(project.io_lock.release).result()
    assert project.buildings_view() == first

    project.new(tmp_path / "second.xknx")
    populate("Second", 2)
    second = project.buildings_view()
    assert project.generation != generation
    assert second.spaces[0].id == first.spaces[0].id
    assert second.trades[0].id == first.trades[0].id
    assert second.spaces[0].name == second.trades[0].name == "Second"
    assert second.unassigned[0].id == first.unassigned[0].id
    assert second.unassigned[0].name == "D2"


def test_buildings_reads_in_batches_and_caches_by_revision(
    project: ProjectService,
) -> None:
    building = project.get_space_tree()[0].id
    trade = project.create_trade(None, "Lighting")
    assert trade is not None
    for address in range(1, 21):
        room = project.create_space(building, "Room", f"Room {address}")
        assert room is not None
        device = _device(project, address)
        project.set_device_space(device, room)
        project.add_trade_device(trade, device)

    statements = 0

    def count(*args: object) -> None:
        nonlocal statements
        statements += 1

    assert project.pid is not None
    engine = project._svc._state(project.pid).session.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        view = project.buildings_view()
        assert len(view.spaces[0].children) == len(view.trades[0].devices) == 20
        # Fewer statements than rooms, even with a trade link for every device.
        assert 0 < statements < 20
        statements = 0
        assert project.buildings_view() == view
        assert statements == 0
    finally:
        event.remove(engine, "before_cursor_execute", count)
