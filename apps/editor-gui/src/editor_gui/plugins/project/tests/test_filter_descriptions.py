"""The filters above the Group Addresses, Topology and Buildings trees find the names and
descriptions of every element the tree shows, below its parents, and as they are right now."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.device import Device, UnloadedDevice
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.mcp.tests.test_server import (
    _build,  # pyright: ignore[reportPrivateUsage]
    _data,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.project.messages import S
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.ui import group_addresses, spaces, topology
from editor_gui.plugins.project.ui.group_addresses import GroupAddressesPanel
from editor_gui.plugins.project.ui.spaces import SpacesPanel
from editor_gui.plugins.project.ui.topology import Area, Line, Segment, TopologyPanel

Shown = Callable[[str], list[str]]


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    yield proj
    proj.close()


def _shown(monkeypatch: pytest.MonkeyPatch, module: ModuleType, panel: Any) -> Shown:
    """The rows the panel draws with a text in its filter, in tree order."""
    rows: list[str] = []

    def record(name: str) -> None:
        real = getattr(module, name)

        def draw(label: str, *args: Any) -> Any:
            rows.append(label.split("##")[0])
            return real(label, *args)

        monkeypatch.setattr(module, name, draw)

    record("tree_node")
    if hasattr(module, "row_selectable"):
        record("row_selectable")

    def shown(text: str) -> list[str]:
        rows.clear()
        panel._filter_text = text
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Tree")
        panel.render()
        imgui.end()
        imgui.end_frame()
        return list(rows)

    return shown


def _group_addresses(project: ProjectService) -> GroupAddressesPanel:
    return GroupAddressesPanel(
        get_range_tree=project.get_group_range_tree,
        get_assignments_for_ga=project.get_assignments_for_ga,
        get_devices=lambda: [],
        on_create_ga_in=lambda _g, _a, _n: None,
        on_remove_ga=lambda _i: None,
        on_create_range=project.create_group_range,
        group_style=lambda: project.group_address_style,
    )


def _topology(
    devices: list[Device | UnloadedDevice],
    areas: Callable[[], list[Area]],
    lines: Callable[[int], list[Line]],
    segments: dict[int, int] | None = None,
    on_select_devices: Callable[[Device, list[int]], None] | None = None,
) -> TopologyPanel:
    return TopologyPanel(
        get_devices=lambda: [d for d in devices if isinstance(d, Device)],
        get_unloaded_devices=lambda: [
            d for d in devices if isinstance(d, UnloadedDevice)
        ],
        get_areas=areas,
        get_lines=lines,
        on_select_device=lambda _d: None,
        on_select_devices=on_select_devices,
        on_move_device=lambda _d, _a, _l: None,
        on_create_area=lambda _n, _t, _m: None,
        on_remove_area=lambda _a: None,
        on_create_line=lambda _a, _n, _t, _m: None,
        on_remove_line=lambda _l: None,
        get_device_segments=lambda: segments or {},
    )


def test_group_addresses_and_their_groups_are_found_by_description(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    light = project.create_group_address("1/1/1", "Light")
    project.create_group_address("1/1/2", "Socket")
    project.create_group_address("1/2/1", "Blind")
    project.create_group_address("2/1/1", "Fan")
    assert light is not None
    lights, fans = project.get_group_range_tree()
    first, second = lights.children
    for node, name in (
        (lights, "Upstairs"),
        (first, "Lamps"),
        (second, "Windows"),
        (fans, "Air"),
    ):
        project.rename_group_range(node.id, name)
    lights, fans = project.get_group_range_tree()
    first, second = lights.children
    project.set_element_description(
        "group_address", light, "On the Ceiling\nof the hall"
    )
    project.set_element_description("group_range", second.id, "Shading")
    project.set_element_description("group_range", fans.id, "Ventilation")
    shown = _shown(monkeypatch, group_addresses, _group_addresses(project))
    main, other = (f"{g.address}  {g.name}" for g in (lights, fans))
    parents = [main, f"1/1  {first.name}"]

    # A description, also a later line of it, whatever the case; with the parents.
    for text in ("ceiling", "CEILING", " hall "):
        assert shown(text) == [*parents, "1/1/1  Light"]
    # A group found itself shows the group addresses in it, as a building part does.
    assert shown("shading") == [main, f"1/2  {second.name}", "1/2/1  Blind"]
    fan = [other, f"2/1  {fans.children[0].name}", "2/1/1  Fan"]
    assert shown("ventilation") == fan
    # The same by its name, with the groups in it.
    assert shown("WINDOWS") == [main, f"1/2  {second.name}", "1/2/1  Blind"]
    assert shown("lamps") == [*parents, "1/1/1  Light", "1/1/2  Socket"]
    everything = [
        *parents,
        "1/1/1  Light",
        "1/1/2  Socket",
        f"1/2  {second.name}",
        "1/2/1  Blind",
    ]
    assert shown("upstairs") == everything
    # Several words in any order, also those of the groups above.
    for text in ("light lamps", "LAMPS light", "ceiling upstairs", "hall 1/1/1 lamps"):
        assert shown(text) == [*parents, "1/1/1  Light"], text
    assert shown("shading upstairs") == [main, f"1/2  {second.name}", "1/2/1  Blind"]
    assert shown("light windows") == [] and shown("light nothing") == []
    # Names and addresses are found as before.
    assert shown("socket") == [*parents, "1/1/2  Socket"]
    assert shown("2/1/1")[-1] == "2/1/1  Fan"
    assert shown("nothing") == []


def test_devices_areas_lines_and_segments_are_found_by_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    devices: list[Device | UnloadedDevice] = [
        Device(1, "Coupler", None, "1.1.0"),
        Device(2, "Dimmer", None, "1.1.5", description="Above the Ceiling"),
        Device(3, "Sensor", None, "1.1.6"),
        Device(4, "Switch", None, "1.0.1"),
        UnloadedDevice(5, "Lost", "", "1.2.1", None, description="Attic"),
        Device(6, "Spare", None, "", description="In the drawer"),
    ]
    main = Line(10, 1, 0, "Trunk", main_segment_id=100, description="Riser")
    first = Line(
        11,
        1,
        1,
        "Office",
        [Segment(5, "Garden", description="Outside"), Segment(6, "Yard")],
        main_segment_id=110,
        description="First Floor",
    )
    second = Line(12, 1, 2, "Roof", main_segment_id=120)
    panel = _topology(
        devices,
        lambda: [Area(1, 1, "House", "Whole Building"), Area(2, 2, "Barn")],
        lambda area: [main, first, second] if area == 1 else [],
        {1: 110, 2: 110, 3: 5, 4: 100, 5: 120},
    )
    shown = _shown(monkeypatch, topology, panel)

    area, office = "1.0 House", "1.1 Office"
    segment = next(row for row in shown("") if "Garden" in row)
    assert shown("CEILING") == [area, office, "1.1.5  Dimmer"]
    assert shown("attic") == [area, "1.2 Roof", "1.2.1  Lost"]
    assert shown("drawer")[-1].endswith("Spare")
    # An element found itself shows everything in it.
    everything = shown("")
    in_area = everything[: everything.index("1.0.1  Switch") + 1]
    in_office = [area, *in_area[in_area.index(office) : in_area.index("1.2 Roof")]]
    assert len(in_office) == 7
    assert shown("whole building") == in_area
    assert shown("first floor") == in_office
    assert shown("outside") == [area, office, segment, "1.1.6  Sensor"]
    # The same by its name.
    assert shown("HOUSE") == in_area
    assert shown("office") == in_office
    assert shown("garden") == [area, office, segment, "1.1.6  Sensor"]
    # Several words in any order, also those of the area, the line and the segment.
    for text in (
        "dimmer office",
        "OFFICE dimmer",
        "house ceiling",
        "floor 1.1.5 house",
    ):
        assert shown(text) == [area, office, "1.1.5  Dimmer"], text
    assert shown("sensor yard") == [] and shown("sensor roof") == []
    for text in ("sensor garden", "outside office sensor", "house garden"):
        assert shown(text) == [area, office, segment, "1.1.6  Sensor"], text
    assert shown("building switch 1.0.1") == [area, "1.0.1  Switch"]
    assert shown("drawer spare")[-1].endswith("Spare")
    assert shown("dimmer nothing") == [] and shown("house spare") == []
    # The tree shows the area's name and description in place of its main line's.
    assert shown("riser") == [] and shown("trunk") == []
    # Names and addresses are found as before.
    assert shown("sensor") == [area, office, segment, "1.1.6  Sensor"]
    assert shown("1.0.1") == [area, "1.0.1  Switch"]
    assert shown("nothing") == []


def test_an_empty_line_or_segment_is_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = Line(11, 1, 1, "Office", [Segment(5, "Garden", description="Outside")])
    line.description = "First floor"
    panel = _topology([], lambda: [Area(1, 1, "House")], lambda _a: [line])
    shown = _shown(monkeypatch, topology, panel)
    assert shown("house")[:2] == ["1.0 House", "1.1 Office"]
    assert "Garden" in shown("house")[2]
    for text in ("first", "office"):
        rows = shown(text)
        assert rows[:2] == ["1.0 House", "1.1 Office"] and "Garden" in rows[2]
    for text in ("outside", "garden"):
        rows = shown(text)
        assert rows[:2] == ["1.0 House", "1.1 Office"] and "Garden" in rows[2]


def test_an_empty_group_is_found(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    light = project.create_group_address("1/1/1", "Light")
    assert light is not None
    main = project.get_group_range_tree()[0]
    project.rename_group_range(main.id, "Upstairs")
    project.rename_group_range(main.children[0].id, "Lamps")
    project.remove_group_address(light)
    shown = _shown(monkeypatch, group_addresses, _group_addresses(project))
    for text in ("lamps", "lamps upstairs", "UPSTAIRS lamps"):
        assert shown(text) == ["1  Upstairs", "1/1  Lamps"], text
    assert shown("lamps cellar") == []


def test_building_parts_devices_functions_and_trades_are_found_by_description(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    building = project.get_space_tree()[0]
    kitchen = project.create_space(building.id, "Room", "Kitchen")
    hall = project.create_space(building.id, "Room", "Hall")
    trade = project.create_trade(None, "Lighting")
    assert kitchen is not None and hall is not None and trade is not None
    function = project.create_function(hall, "FT-1", "Lamp")
    assert function is not None
    device = _device(project)
    project.set_device_space(device, kitchen)
    project.set_space_description(hall, "Behind the Door")
    project.set_element_description("function", function, "Above the table")
    project.set_element_description("trade", trade, "Electrician")
    project.set_device_description(device, "", "Ceiling")
    panel = SpacesPanel(
        get_buildings_view=project.buildings_view,
        on_select_device_id=lambda _n: None,
        on_create_function=project.create_function,
    )
    shown = _shown(monkeypatch, spaces, panel)

    def found(text: str) -> list[str]:
        """What is shown besides the roots and the building."""
        roots = (S.SPACES_ROOT_BUILDINGS, S.SPACES_ROOT_TRADES)
        rows = [row for row in shown(text) if row not in roots]
        if rows and rows[0] != "Lighting":
            assert building.name in rows.pop(0)
        return rows

    assert [("Kitchen" in row, "D5" in row) for row in found("CEILING")] == [
        (True, False),
        (False, True),
    ]
    hall_rows = found("behind the door")
    assert len(hall_rows) == 2
    assert "Hall" in hall_rows[0] and "Lamp" in hall_rows[1]
    assert found("above the table") == hall_rows
    assert found("electrician") == ["Lighting"]
    # As it is right now, also after an undo.
    project.set_device_description(device, "Ceiling", "Wall")
    assert found("ceiling") == [] and len(found("wall")) == 2
    assert project.undo()
    assert len(found("ceiling")) == 2 and found("wall") == []
    # Names are found as before.
    assert found("lamp") == hall_rows
    assert found("lighting") == ["Lighting"]
    assert found("nothing") == []


def _device(project: ProjectService) -> int:
    svc, pid = project._svc, project._pid  # pyright: ignore[reportPrivateUsage]
    assert pid is not None
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    segment = next(ln for ln in area.lines if ln.address == 1).segments[0]
    device = svc.add_device(pid, segment.id, "M-1_H-1_P-1", address=5, name="D5")
    project._bump()  # pyright: ignore[reportPrivateUsage]
    return device


def test_shift_selects_the_devices_of_a_line_found_by_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Shift range runs over exactly the devices shown."""
    selected: list[list[int]] = []
    devices: list[Device | UnloadedDevice] = [
        Device(1, "A", None, "1.1.1"),
        Device(2, "B", None, "1.1.2"),
        Device(3, "C", None, "1.2.1", description="First floor too"),
        Device(4, "D", None, "1.2.2"),
    ]
    panel = _topology(
        devices,
        lambda: [Area(1, 1, "House")],
        lambda _a: [
            Line(1, 1, 1, "Office", description="First floor"),
            Line(2, 1, 2, ""),
        ],
        on_select_devices=lambda _d, ids: selected.append(ids),
    )
    ordered: list[int] = []
    real = panel._render_device_node  # pyright: ignore[reportPrivateUsage]

    def node(device: Any, leaf: Any, ordered_ids: list[int], path: str) -> None:
        ordered[:] = ordered_ids
        real(device, leaf, ordered_ids, path)

    monkeypatch.setattr(panel, "_render_device_node", node)
    _shown(monkeypatch, topology, panel)("first floor")
    assert ordered == [1, 2, 3]


def test_a_changed_description_is_found_right_away(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    light = project.create_group_address("1/1/1", "Light")
    assert light is not None
    main = project.get_group_range_tree()[0]
    shown = _shown(monkeypatch, group_addresses, _group_addresses(project))
    for kind, ident in (
        ("group_address", light),
        ("group_range", main.id),
        ("group_range", main.children[0].id),
    ):
        assert shown("ceiling") == []
        project.set_element_description(kind, ident, "Ceiling")
        assert shown("ceiling") != []
        project.set_element_description(kind, ident, "Wall")
        assert shown("ceiling") == []
        assert project.undo()
        assert shown("ceiling") != []
        assert project.undo()
        assert shown("ceiling") == []
        assert project.redo()
        assert shown("ceiling") != []
        assert project.undo()


async def test_a_description_changed_by_an_mcp_client_is_found_right_away(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        light = project.create_group_address("1/1/1", "Light")
        building = project.get_space_tree()[0].id
        area = next(a.id for a in project.get_areas() if a.area_number == 1)
        with monkeypatch.context() as patch:
            groups = _shown(patch, group_addresses, _group_addresses(project))
            buildings = _shown(
                patch,
                spaces,
                SpacesPanel(
                    get_buildings_view=project.buildings_view,
                    on_select_device_id=lambda _n: None,
                    on_create_function=project.create_function,
                ),
            )
            tree = _shown(
                patch,
                topology,
                _topology(
                    [],
                    lambda: [
                        Area(a.id, a.area_number, a.name, a.description)
                        for a in project.get_areas()
                    ],
                    lambda _a: [],
                ),
            )
            for shown, kind, ident in (
                (groups, "group_address", light),
                (buildings, "space", building),
                (tree, "area", area),
            ):
                before = shown("ceiling")
                await _data(
                    client,
                    "project_set_description",
                    kind=kind,
                    element_id=ident,
                    description="Ceiling",
                )
                assert len(shown("ceiling")) > len(before)
                assert project.undo()
                assert shown("ceiling") == before
    project.close()
