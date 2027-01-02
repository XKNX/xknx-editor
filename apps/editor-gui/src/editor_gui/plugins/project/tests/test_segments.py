"""Segments and the media of lines and segments as the editor shows and changes them: the
details of a line and a segment, the reasons a medium cannot change, the check of a device's
medium, and a line's devices split onto its segments in the Topology tree."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.element_details import (
    ElementDetailsPanel,
    latency_options,
)
from editor_gui.plugins.project.ui.topology import (
    Area,
    Line,
    Segment,
    TopologyPanel,
    _split_line,
)
from editor_gui.plugins.project.ui.tree_drag import Dragged
from editor_gui.strings import get_locale, set_locale
from xknxeditor.app.device import UnloadedDevice
from xknxeditor.app.hardware_text import bus_current_text, current_text
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.medium_text import (
    backbone_media,
    line_media,
    medium_error_text,
    segment_media,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service import (
    ProjectService,
    format_bus_access,
    format_domain_address,
    interface_bus_access,
)
from xknxeditor.catalog import ProductSummary
from xknxeditor.proj.core.medium import (
    MEDIUM_IOT,
    MEDIUM_IP,
    MEDIUM_RF,
    MEDIUM_TP,
    MediumError,
)

from ._drops import drop_on


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    proj = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    proj.set_logger(Logger(LogService(), "project"))
    proj.new(tmp_path / "p.xknx")
    yield proj
    proj.close()


@pytest.fixture
def german() -> Iterator[None]:
    before = get_locale()
    set_locale("de")
    yield
    set_locale(before)


def _line_1_1(project: ProjectService) -> int:
    area = next(a for a in project.get_areas() if a.area_number == 1)
    return next(ln.id for ln in project.get_lines(area.id) if ln.line_number == 1)


def test_the_media_offered() -> None:
    assert [name for _id, name in line_media()] == ["TP", "PL", "RF", "IP", "IoT"]
    assert [name for _id, name in segment_media()] == ["TP", "RF", "IoT"]
    # TP first, as everywhere.
    assert [name for _id, name in backbone_media()] == ["TP", "IP"]
    assert format_domain_address(MEDIUM_RF, 0x0001_2345_6789) == "0001:23456789"
    assert format_domain_address("MT-1", 7) == "7"
    assert format_domain_address(MEDIUM_RF, None) == ""


def test_a_segment_shows_its_details(project: ProjectService) -> None:
    line_id = _line_1_1(project)
    segment_id = project.add_segment(line_id)
    assert segment_id is not None
    line = project.find_line(line_id)
    assert line is not None
    # Stored without a name, shown after its medium (as the catalog lists it).
    assert [s.name for s in line.segments] == [""]
    assert f"  1.1 {M.SEGMENT_NAME.format(medium='TP')}" in dict(
        project.segment_choices()
    ).get(segment_id, "")
    assert line.main_segment_id is not None
    assert project.segment_medium(line.main_segment_id) == (MEDIUM_TP, True)
    assert project.segment_medium(segment_id) == (MEDIUM_TP, False)
    assert project.segment_medium(-1) is None
    # On a TP line it cannot be IoT: grayed out in its "Medium", with the reason.
    details = project.element_details("segment", segment_id)
    assert details is not None and list(details.refused_media) == [MEDIUM_IOT]

    project.rename_element("segment", segment_id, "Garden")
    project.set_element_description("segment", segment_id, "RF sensors")
    assert project.set_element_medium("segment", segment_id, MEDIUM_RF) is None
    project.set_completion_status("segment", segment_id, "Tested")
    details = project.element_details("segment", segment_id)
    assert details is not None
    assert (details.title_kind, details.name, details.description) == (
        "segment",
        "Garden",
        "RF sensors",
    )
    assert (details.medium, details.status, details.has_address) == (
        MEDIUM_RF,
        "Tested",
        False,
    )
    assert ":" in details.domain_address
    assert project.history()[0].display_text == "Set status to Tested"
    assert project.history()[1].display_text == "Set medium to RF"
    assert project.selected_topology is None
    project.select_element("segment", segment_id)
    assert project.selected_topology == ("segment", segment_id)
    project.remove_segment(segment_id)
    assert project.element_details("segment", segment_id) is None


def test_a_line_shows_its_medium(project: ProjectService) -> None:
    line_id = _line_1_1(project)
    details = project.element_details("line", line_id)
    assert details is not None and details.medium == MEDIUM_TP
    assert project.set_element_medium("line", line_id, "MT-1") is None
    details = project.element_details("line", line_id)
    assert details is not None
    assert (details.medium, details.domain_address) == ("MT-1", "1")
    assert project.history()[0].display_text == "Set medium to PL"


def test_a_medium_the_rules_refuse_tells_why(
    project: ProjectService, german: None
) -> None:
    line_id = _line_1_1(project)
    project.add_segment(line_id)
    reason = project.set_element_medium("line", line_id, MEDIUM_RF)
    assert reason == (
        "Unter einem Hauptsegment mit dem Medientyp RF sind keine Segmente erlaubt."
    )
    # An unnamed main line is called as the tree shows it.
    main = next(
        line.id
        for area in project.get_areas()
        if area.area_number == 1
        for line in project.get_lines(area.id)
        if line.line_number == 0
    )
    reason = project.set_element_medium("line", main, "MT-1")
    assert reason is not None and "'IP Hauptlinie'" in reason
    error = MediumError("device_segment_medium", device="Taster")
    assert medium_error_text(error) == (
        "Das Gerät 'Taster' ist nicht kompatibel zu dem Medientyp des Segmentes."
    )
    unknown = MediumError("unknown_medium", medium="MT-9")
    assert medium_error_text(unknown) == "Unknown medium 'MT-9'."


def test_a_device_fits_the_media_of_its_hardware(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    line_id = _line_1_1(project)
    line = project.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    rf = project.add_segment(line_id)
    assert rf is not None
    project.set_segment_medium(rf, MEDIUM_RF)
    media: dict[str, tuple[set[str], bool] | None] = {
        "TP": ({MEDIUM_TP}, False),
        "coupler": ({MEDIUM_TP}, True),
        "unknown": None,
        "no media": (set(), False),
    }
    monkeypatch.setattr(project._catalog, "program_media", media.get)
    project.check_device_medium("TP", line.main_segment_id, "Taster")
    for program in ("coupler", "unknown", "no media", None):
        project.check_device_medium(program, rf, "Taster")
    with pytest.raises(MediumError) as error:
        project.check_device_medium("TP", rf, "Taster")
    assert error.value.reason == "device_segment_medium"
    ip_main = next(
        ln.main_segment_id
        for ln in project.get_lines(
            next(a.id for a in project.get_areas() if a.area_number == 1)
        )
        if ln.line_number == 0
    )
    assert ip_main is not None
    with pytest.raises(MediumError) as error:
        project.check_device_medium("TP", ip_main, "Taster")
    assert error.value.reason == "device_line_medium"


def test_couplers_and_ip_routers_come_from_the_catalog(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    area = next(a for a in project.get_areas() if a.area_number == 1)
    main = next(ln for ln in project.get_lines(area.id) if ln.line_number == 0)
    line_id = _line_1_1(project)
    line = project.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    pid = project._pid
    assert pid is not None
    router = project._svc.add_device(
        pid, line.main_segment_id, "P-R", address=0, hardware2program_ref_id="R"
    )
    project._bump()
    roles = {"R": (True, "MV-091A")}
    monkeypatch.setattr(project._catalog, "program_roles", lambda ids: roles)
    assert project._device_roles() == ({router}, {router})
    # A coupler below keeps the medium of the main line.
    reason = project.set_element_medium("line", main.id, MEDIUM_TP)
    assert reason is not None and "coupler" in reason
    # A KNXnet/IP router (at device number 0) in the area keeps it IP.
    roles["R"] = (False, "MV-091A")
    assert project._device_roles() == (set(), {router})
    reason = project.set_element_medium("line", main.id, MEDIUM_TP)
    assert reason is not None and "KNXnet/IP" in reason
    monkeypatch.setattr(project._catalog, "program_roles", lambda ids: {})
    assert project._device_roles() == (set(), set())
    assert project.set_element_medium("line", main.id, MEDIUM_TP) is None


def test_the_backbone_details(project: ProjectService) -> None:
    backbone = next(a for a in project.get_areas() if a.area_number == 0)
    details = project.element_details("backbone", backbone.id)
    assert details is not None
    assert (details.medium, details.latency, details.multicast_address) == (
        "MT-5",
        2000,
        "224.0.23.12",
    )
    assert (details.backbone_security, details.bus_access) == ("Auto", "")
    assert project.set_ip_routing(latency=400) is None
    assert project.set_ip_routing(multicast_address="10.0.0.1") is not None
    assert project.set_ip_routing(multicast_address="239.0.0.9") is None
    parameter = interface_bus_access("IP-Interface", "192.168.16.88", 3671)
    project.set_backbone_bus_connection(parameter)
    details = project.element_details("backbone", backbone.id)
    assert details is not None
    assert (details.latency, details.multicast_address) == (400, "239.0.0.9")
    assert details.bus_access == parameter
    assert details.bus_connection == "IP-Interface (192.168.16.88:3671 Udp)"
    assert project.history()[0].display_text == "Set bus connection of the backbone"
    assert project.history()[1].display_text == "Set IP routing of the backbone"
    project.set_backbone_bus_connection("")
    details = project.element_details("backbone", backbone.id)
    assert details is not None and details.bus_access == ""
    # The backbone offers IP and TP; TP refused while an IP main line is below it.
    reason = project.set_element_medium("backbone", backbone.id, MEDIUM_TP)
    assert reason is not None


def test_a_domain_address_is_entered_or_generated(
    project: ProjectService, german: None
) -> None:
    line_id = _line_1_1(project)
    segment = project.add_segment(line_id)
    assert segment is not None
    assert project.set_element_medium("segment", segment, MEDIUM_RF) is None
    assert (
        project.set_element_domain_address("segment", segment, "0002:00000001") is None
    )
    details = project.element_details("segment", segment)
    assert details is not None and details.domain_address == "0002:00000001"
    assert project.set_element_domain_address("segment", segment, None) is None
    details = project.element_details("segment", segment)
    assert details is not None and details.domain_address != "0002:00000001"
    assert project.set_element_domain_address("segment", segment, "12") == (
        "Die angegebene Domänenadresse ist ungültig."
    )
    assert project.set_element_medium("line", line_id, "MT-1") is not None
    project.remove_segment(segment)
    assert project.set_element_medium("line", line_id, "MT-1") is None
    assert project.set_element_domain_address("line", line_id, "0") == (
        "Die Domänenadresse ist ungültig. Gültige Werte sind 1 bis 255."
    )
    assert project.set_element_domain_address("line", line_id, "17") is None
    details = project.element_details("line", line_id)
    assert details is not None and details.domain_address == "17"
    assert project.history()[0].display_text == "Domänenadresse festlegen"
    # A TP or IP element has none to set.
    assert project.set_element_domain_address("line", -1, "1") is None


@pytest.mark.usefixtures("context")
def test_the_details_render_the_domain_address(project: ProjectService) -> None:
    line_id = _line_1_1(project)
    project.set_element_medium("line", line_id, "MT-1")
    calls: list[str | None] = []
    panel = ElementDetailsPanel(
        on_rename=project.rename_element,
        on_set_description=project.set_element_description,
        on_set_address=project.set_element_address,
        on_set_domain_address=lambda _k, _i, text: calls.append(text) or None,
    )
    details = project.element_details("line", line_id)
    assert details is not None
    for _frame in range(2):
        imgui.new_frame()
        imgui.begin("Details")
        panel.render(details)
        imgui.end()
        imgui.end_frame()
    assert panel._domain == "1" and calls == []


def test_bus_connections_as_shown() -> None:
    assert format_bus_access(None) == ""
    assert (
        format_bus_access(
            {
                "Name": "",
                "Parameter": "Type=IpTunneling;HostAddress=192.168.16.104;"
                'ProtocolType=Udp;Name="IP Tunneling UDP"',
            }
        )
        == "IP Tunneling UDP (192.168.16.104:3671 Udp)"
    )
    # The older notation of ETS 5; the name also from the element's own attribute.
    old = "Name=Example;IpAddr=192.0.2.10;Port=3671;"
    assert format_bus_access({"Name": "", "Parameter": old}) == (
        "Example (192.0.2.10:3671)"
    )
    assert format_bus_access(
        {"Name": "Example", "Parameter": "IpAddr=192.0.2.10;Port=3700"}
    ) == ("Example (192.0.2.10:3700)")
    assert format_bus_access({"Name": "USB", "Parameter": "Type=Usb"}) == "USB"
    assert interface_bus_access("X", "10.0.0.1", 3700) == (
        "Type=IpTunneling;HostAddress=10.0.0.1;IpPort=3700;ProtocolType=Udp;Name=X"
    )
    assert latency_options()[0] == (400, "LAN (< 400ms)")
    assert [value for value, _text in latency_options()] == [
        400,
        1000,
        2000,
        4000,
        8000,
    ]


def _device(node_id: int, address: str) -> UnloadedDevice:
    return UnloadedDevice(node_id, "", "Product", address, None)


def test_a_line_s_devices_split_onto_its_segments() -> None:
    line = Line(1, 1, 1, "L", [Segment(5, "Garden"), Segment(6, "Cellar")])
    devices = [_device(1, "1.1.1"), _device(2, "1.1.2"), _device(3, "1.1.3")]
    segments, main = _split_line(line, list(devices), {1: 4, 2: 6, 3: 9})
    assert [(s.id, [d.node_id for d in ds]) for s, ds in segments] == [
        (5, []),
        (6, [2]),
    ]
    # A device on the main segment, or on a segment the line does not list, shows under the line.
    assert [d.node_id for d in main] == [1, 3]


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
def test_the_tree_shows_the_backbone_the_areas_and_the_segments() -> None:
    line = Line(1, 1, 1, "L", [Segment(5, "Garden"), Segment(6, "")])
    backbone = Line(2, 0, 0, "", medium_type="MT-5")
    main = Line(3, 1, 0, "")
    lines = {0: [backbone], 1: [main, line]}
    devices = [_device(1, "1.1.1"), _device(2, "1.1.2"), _device(3, "1.0.1")]
    panel = TopologyPanel(
        get_devices=list,
        get_areas=lambda: [Area(0, 0, ""), Area(1, 1, "Hauptlinie")],
        get_lines=lambda area_id: lines[area_id],
        on_select_device=lambda _d: None,
        on_move_device=lambda _d, _a, _l: None,
        on_create_area=lambda _n, _s, _m: None,
        on_remove_area=lambda _a: None,
        on_create_line=lambda _a, _n, _s, _m: None,
        on_remove_line=lambda _l: None,
        get_unloaded_devices=lambda: devices,
        get_selected_topology=lambda: ("segment", 5),
        get_device_segments=lambda: {2: 5},
    )
    for _frame in range(2):
        imgui.new_frame()
        imgui.begin("Topology")
        panel.render()
        imgui.end()
        imgui.end_frame()
    area = Area(1, 1, "A")
    assert panel._format_segment_label(area, line, line.segments[0]) == "1.1 Garden"
    # One without a name is called after its medium.
    assert panel._format_segment_label(
        area, line, line.segments[1]
    ) == "1.1 " + M.SEGMENT_NAME.format(medium="TP")
    assert panel._format_line_label(area, line) == "1.1 L"
    # A line without a name is called after its medium.
    unnamed = Line(5, 1, 3, "")
    assert panel._format_line_label(area, unnamed) == "1.3 " + M.LINE_NAME.format(
        medium="TP"
    )
    # An area shows as its main line; one without a name is called after its medium.
    assert panel._format_area_label(Area(0, 0, ""), backbone) == "0.0 IP backbone line"
    assert panel._format_area_label(Area(1, 1, "Hauptlinie"), main) == "1.0 Hauptlinie"
    assert panel._format_area_label(Area(2, 2, ""), main) == "2.0 TP main line"


@pytest.mark.usefixtures("context")
def test_segments_are_added_and_deleted_from_the_tree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from editor_gui.plugins.project.ui import add_dialog
    from editor_gui.plugins.project.ui import topology as topology_ui

    from ._clicks import Clicks

    clicks = Clicks(monkeypatch, topology_ui, add_dialog)
    line = Line(1, 1, 1, "L", [Segment(5, "Garden")])
    main = Line(3, 1, 0, "")
    rf = Line(4, 1, 2, "Radio", medium_type="MT-2")
    added: list[tuple[int, str, str]] = []
    removed: list[int] = []
    notes: list[str] = []
    panel = TopologyPanel(
        get_devices=list,
        get_areas=lambda: [Area(1, 1, "Hauptlinie")],
        get_lines=lambda _area_id: [main, line, rf],
        on_select_device=lambda _d: None,
        on_move_device=lambda _d, _a, _l: None,
        on_create_area=lambda _n, _s, _m: None,
        on_remove_area=lambda _a: None,
        on_create_line=lambda _a, _n, _s, _m: None,
        on_remove_line=lambda _l: None,
        on_add_segment=lambda ln, name, medium: added.append((ln.id, name, medium)),
        on_remove_segment=lambda s: removed.append(s.id),
        get_unloaded_devices=list,
        get_device_segments=dict,
        notify=notes.append,
    )
    clicks.open.add("1.0 Hauptlinie###area_1")

    def frames() -> None:
        for _frame in range(2):
            imgui.new_frame()
            imgui.begin("Devices")
            panel.render()
            imgui.end()
            imgui.end_frame()

    frames()
    # "Add Segments" of an area adds to its main line, of a line to that line: as many as
    # the rows ask for, TP by default.
    clicks.context = "##area_ctx_1"
    clicks.menus.add(S.SPACES_ADD_MENU)
    clicks.items.add(S.TOPOLOGY_ADD_SEGMENTS)
    frames()
    panel._adder.request.rows[0].count = 2  # pyright: ignore[reportPrivateUsage]
    clicks.button = S.BTN_OK
    frames()
    clicks.context = "##line_ctx_1"
    clicks.menus.add(S.SPACES_ADD_MENU)
    clicks.items.add(S.TOPOLOGY_ADD_SEGMENTS)
    frames()
    panel._adder.request.rows[0].name = "Garage"  # pyright: ignore[reportPrivateUsage]
    panel._adder.request.rows[0].choice = "MT-2"  # pyright: ignore[reportPrivateUsage]
    clicks.button = S.BTN_OK
    frames()
    # Without a name typed, a new segment has none.
    assert added == [(3, "", "MT-0"), (3, "", "MT-0"), (1, "Garage", "MT-2")]
    # An RF line takes no sub-segment: the item is grayed out, telling why, and no dialog opens.
    tips: list[str] = []
    with monkeypatch.context() as hovered:
        hovered.setattr(imgui, "is_item_hovered", lambda *_a: True)
        hovered.setattr(imgui, "set_tooltip", tips.append)
        clicks.context = "##line_ctx_4"
        clicks.menus.add(S.SPACES_ADD_MENU)
        clicks.items.add(S.TOPOLOGY_ADD_SEGMENTS)
        frames()
    why = topology_ui._no_segment(topology_ui.Line(4, 1, 2, "", medium_type="MT-2"))  # pyright: ignore[reportPrivateUsage]
    assert why and why in tips
    assert notes == [] and len(added) == 3
    clicks.context = "##segment_ctx_5"
    clicks.items.add(S.CONTEXT_DELETE)
    frames()
    assert removed == [5]


@pytest.mark.usefixtures("context")
def test_the_tree_selects_filters_takes_drops_and_compares(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from editor_gui.plugins.project.ui import add_dialog
    from editor_gui.plugins.project.ui import topology as topology_ui
    from xknxeditor.app.device import Device
    from xknxeditor.proj.core.paste import Allocation

    from ._clicks import Clicks

    clicks = Clicks(monkeypatch, topology_ui)
    backbone = Line(2, 0, 0, "", medium_type="MT-5", main_segment_id=20)
    main = Line(3, 1, 0, "", main_segment_id=30)
    line = Line(
        1, 1, 1, "L", [Segment(5, "Garden"), Segment(6, "")], main_segment_id=10
    )
    lines = {0: [backbone], 1: [main, line]}
    dimmer = Device(7, "Dimmer", None, "1.1.5")
    selected: list[tuple[str, int]] = []
    dropped: list[tuple[int, int]] = []
    compared: list[int] = []
    areas_added: list[tuple[int, str]] = []
    lines_added: list[tuple[int, int, str]] = []
    panel = TopologyPanel(
        get_devices=lambda: [dimmer],
        get_areas=lambda: [Area(0, 0, ""), Area(1, 1, "Hauptlinie")],
        get_lines=lambda area_id: lines[area_id],
        on_select_device=lambda _d: None,
        on_move_device=lambda _d, _a, _l: None,
        on_create_area=lambda number, _s, medium: areas_added.append((number, medium)),
        on_remove_area=lambda _a: None,
        on_create_line=lambda area, number, _s, medium: lines_added.append(
            (area, number, medium)
        ),
        on_remove_line=lambda _l: None,
        on_compare=compared.append,
        on_select_element=lambda kind, i: selected.append((kind, i)),
        get_selected_topology=lambda: ("segment", 5),
        get_device_segments=lambda: {7: 5},
        on_move_device_to_segment=lambda d, s: dropped.append((d.node_id, s.id)),
    )

    def frames(count: int = 2) -> None:
        for _frame in range(count):
            imgui.new_frame()
            # Large enough to show every row: those out of view are not drawn.
            imgui.set_next_window_size(imgui.ImVec2(900, 700))
            imgui.begin("Topology")
            panel.render()
            imgui.end()
            imgui.end_frame()

    frames()
    # A click on a node selects its area, line or segment.
    monkeypatch.setattr(imgui, "is_item_clicked", lambda *_a: True)
    monkeypatch.setattr(imgui, "is_item_toggled_open", lambda: False)
    frames(1)
    assert {("area", 1), ("line", 1), ("segment", 5)} <= set(selected)
    monkeypatch.undo()
    clicks = Clicks(monkeypatch, topology_ui)
    # A device dropped on another segment moves there; the segment it is on does not take it.
    offered = drop_on(
        monkeypatch, topology_ui, "##segment_6", Dragged("device", (dimmer.node_id,))
    )
    frames(1)
    assert dropped == [(7, 6)] and offered[0]
    monkeypatch.undo()
    offered = drop_on(
        monkeypatch, topology_ui, "##segment_5", Dragged("device", (dimmer.node_id,))
    )
    frames(1)
    assert dropped == [(7, 6)] and offered == [False]
    monkeypatch.undo()
    clicks = Clicks(monkeypatch, topology_ui)
    # Filtering hides the segments without a match and opens the rest.
    panel._filter_text = "dimmer"
    frames()
    panel._filter_text = ""
    clicks.context = "##dev_ctx_7"
    clicks.items.add(S.CONTEXT_COMPARE_DEVICE)
    frames()
    assert compared == [7]
    # The backbone adds areas: the free numbers from "Start with" on.
    monkeypatch.undo()
    clicks = Clicks(monkeypatch, topology_ui, add_dialog)
    clicks.context = "##area_ctx_0"
    clicks.menus.add(S.SPACES_ADD_MENU)
    clicks.items.add(S.TOPOLOGY_ADD_AREAS)
    frames()
    request = panel._adder.request
    request.rows[0].count = 2
    request.allocation = Allocation.START_WITH
    panel._adder.start_text = "5"
    clicks.button = S.BTN_OK
    frames()
    assert areas_added == [(5, "MT-0"), (6, "MT-0")]
    # An area adds lines after its highest one ("Append").
    clicks.context = "##area_ctx_1"
    clicks.menus.add(S.SPACES_ADD_MENU)
    clicks.items.add(S.TOPOLOGY_ADD_LINES)
    frames()
    panel._adder.request.allocation = Allocation.APPEND
    clicks.button = S.BTN_OK
    frames()
    assert lines_added == [(1, 2, "MT-0")]


def test_lines_and_segments_show_their_devices_and_bus_current(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    line_id = _line_1_1(project)
    line = project.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    pid = project._pid
    assert pid is not None
    sensor = project._svc.add_device(
        pid, line.main_segment_id, "P-1", address=1, hardware2program_ref_id="H-1"
    )
    project._svc.add_device(
        pid, line.main_segment_id, "P-2", address=2, hardware2program_ref_id="H-2"
    )
    project._bump()
    power = {"H-1": (12.0, False, False), "H-2": (None, True, False)}
    monkeypatch.setattr(
        project._catalog, "program_power", lambda ids: {i: power[i] for i in ids}
    )
    unknown = "(current of the power supply unknown)"
    shown = (2, f"12 mA {unknown}")
    assert project.bus_load_texts("line", line_id) == shown
    assert project.bus_load_texts("segment", line.main_segment_id) == shown
    area = next(a for a in project.get_areas() if a.area_number == 1)
    assert project.bus_load_texts("area", area.id) == (0, "-")
    assert project.bus_load_texts("group_range", 1) is None
    assert project.device_bus_current_text(sensor) == "12 mA"
    power["H-1"] = (None, False, False)
    project._bump()
    assert project.bus_load_texts("line", line_id) == (
        2,
        f"10 mA (estimated) {unknown}",
    )
    power["H-2"] = (640.0, True, False)
    project._bump()
    assert project.bus_load_texts("line", line_id) == (
        2,
        "10 mA (estimated) of 640 mA",
    )
    assert project.device_bus_current_text(sensor) == "10 mA (estimated)"
    assert project.device_bus_current_text(999) == "-"


def test_couplers_are_checked_where_they_go(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = project._catalog
    monkeypatch.setattr(catalog, "program_media", lambda _p: ({"MT-0", "MT-5"}, True))
    monkeypatch.setattr(
        catalog, "program_roles", lambda ids: dict.fromkeys(ids, (True, "MV-091A"))
    )
    monkeypatch.setattr(catalog, "coupler_capabilities", lambda _p: set[str]())
    monkeypatch.setattr(catalog, "hardware_is_ip_enabled", lambda _p: True)
    line = project.find_line(_line_1_1(project))
    assert line is not None and line.main_segment_id is not None
    # An IP router couples the IP main line 1.0 to the TP line 1.1 ...
    project.check_device_medium("H-router", line.main_segment_id, "Router")
    # ... but does not go onto the IP backbone itself.
    backbone = next(a for a in project.get_areas() if a.area_number == 0)
    main = project._main_line(backbone.id)
    assert main is not None and main.main_segment_id is not None
    with pytest.raises(MediumError) as error:
        project.check_device_medium("H-router", main.main_segment_id, "Router")
    assert error.value.reason == "world_coupler_tp_backbone"
    assert medium_error_text(error.value) == (
        "A world coupler can only be used, when the medium type of the backbone is TP."
    )
    # An individual address does not check couplers.
    project.check_device_medium(
        "H-router", main.main_segment_id, "Router", check_couplers=False
    )


def test_ip_router_needs_the_ip_configuration_by_the_tool(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A KNXnet/IP router is an IP coupler whose IP configuration the tool sets; one whose
    # application sets it itself ("Custom") is checked as a coupler only.
    catalog = project._catalog
    monkeypatch.setattr(catalog, "program_media", lambda _p: ({"MT-0", "MT-5"}, True))
    monkeypatch.setattr(
        catalog, "program_roles", lambda ids: dict.fromkeys(ids, (True, "MV-091A"))
    )
    monkeypatch.setattr(catalog, "coupler_capabilities", lambda _p: set[str]())
    ip_enabled = [True]
    monkeypatch.setattr(catalog, "hardware_is_ip_enabled", lambda _p: ip_enabled[0])
    ip_config: list[str | None] = ["Tool"]
    monkeypatch.setattr(catalog, "ip_config", lambda _p: ip_config[0])
    checked: list[bool] = []
    monkeypatch.setattr(
        project._svc,
        "check_coupler",
        lambda _pid, _segment, device, *_a, **_k: checked.append(device.ip_router),
    )
    line = project.find_line(_line_1_1(project))
    assert line is not None and line.main_segment_id is not None
    for config in ("Tool", None, "Custom"):
        ip_config[0] = config
        project.check_device_medium("H-router", line.main_segment_id, "Router")
    ip_enabled[0] = False
    ip_config[0] = "Tool"
    project.check_device_medium("H-router", line.main_segment_id, "Router")
    assert checked == [True, True, False, False]


def test_bus_current_texts() -> None:
    product = ProductSummary("P", "H", "Name", None, None, "M-1", None)
    assert bus_current_text(None, "(estimated)") == "-"
    assert bus_current_text(product, "(estimated)") == "10 mA (estimated)"
    product.is_power_supply = True
    assert bus_current_text(product, "(est)") == "320 mA (est)"
    product.bus_current = 640.0
    assert bus_current_text(product, "(est)") == "640 mA"
    assert current_text(0.0, True, "(est)") == "-"


def test_the_domain_address_of_a_device_on_an_rf_line(project: ProjectService) -> None:
    from types import SimpleNamespace

    def domain(node_id: int) -> bytes | None:
        return project.device_rf_domain_address(SimpleNamespace(node_id=node_id))  # type: ignore[arg-type]

    pid = project._pid
    assert pid is not None
    line_id = _line_1_1(project)
    line = project.find_line(line_id)
    assert line is not None and line.main_segment_id is not None
    tp_device = project._svc.add_device(pid, line.main_segment_id, "P-1", address=1)
    # an RF sub-segment of the TP line, with its own domain address
    segment = project.add_segment(line_id)
    assert segment is not None
    assert project.set_element_medium("segment", segment, MEDIUM_RF) is None
    assert (
        project.set_element_domain_address("segment", segment, "0002:00000001") is None
    )
    segment_device = project._svc.add_device(pid, segment, "P-2", address=2)
    # an RF line
    area = next(a for a in project.get_areas() if a.area_number == 1)
    rf_line = project.create_line(area.id, 5, "Garden", MEDIUM_RF)
    assert rf_line is not None
    assert project.set_element_domain_address("line", rf_line, "00FA:12345678") is None
    rf = project.find_line(rf_line)
    assert rf is not None and rf.main_segment_id is not None
    rf_device = project._svc.add_device(pid, rf.main_segment_id, "P-3", address=3)
    project._bump()
    assert domain(tp_device) is None
    assert domain(segment_device) == bytes.fromhex("000200000001")
    assert domain(rf_device) == bytes.fromhex("00fa12345678")
    assert domain(999) is None


def test_the_couplers_on_the_routes(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    pid = project._pid
    assert pid is not None
    area = next(a for a in project.get_areas() if a.area_number == 1)
    garden = project.create_line(area.id, 5, "Garden", MEDIUM_RF)
    pond = project.create_line(area.id, 6, "Pond", MEDIUM_RF)
    assert garden is not None and pond is not None
    garden_line, pond_line = project.find_line(garden), project.find_line(pond)
    assert garden_line is not None and garden_line.main_segment_id is not None
    assert pond_line is not None and pond_line.main_segment_id is not None
    project._svc.add_device(pid, garden_line.main_segment_id, "P-C", address=0)
    project._svc.add_device(pid, garden_line.main_segment_id, "P-S", address=3)
    pond_coupler = project._svc.add_device(
        pid, pond_line.main_segment_id, "P-C", address=0
    )
    # the area coupler, on the area's main line
    project._ensure_topology_cache()
    main = next(
        line for line in (project._lines_cache or {})[area.id] if line.line_number == 0
    )
    assert main.main_segment_id is not None
    project._svc.add_device(pid, main.main_segment_id, "P-A", address=0)
    project._bump()
    monkeypatch.setattr(
        project,
        "find_device_by_node_id",
        lambda node_id: SimpleNamespace(node_id=node_id, app=None),
    )
    monkeypatch.setattr(
        project,
        "download_routing_blocking",
        lambda device: True if device.node_id == pond_coupler else None,
    )
    couplers = project.route_couplers()
    # the line 1.1 has no coupler in the project; the RF lines hang on the IP main line, the
    # main line on the IP backbone
    assert [tuple(coupler[:4]) for coupler in couplers] == [
        ("1.0.0", MEDIUM_IP, MEDIUM_IP, False),
        ("1.5.0", MEDIUM_IP, MEDIUM_RF, False),
        ("1.6.0", MEDIUM_IP, MEDIUM_RF, True),
    ]
    # without a product in the catalog: no IP routing, security or RF Multi
    assert not any(coupler[4:] != (False, False, False) for coupler in couplers)


def _app(*, secure: bool = False, ip_system_broadcast: bool = False) -> object:
    from types import SimpleNamespace

    return SimpleNamespace(
        facts=SimpleNamespace(is_secure_enabled=secure, mask_version="MV-57B0"),
        program=SimpleNamespace(
            static=SimpleNamespace(
                options=SimpleNamespace(
                    supports_ip_system_broadcast=ip_system_broadcast
                )
            ),
        ),
    )


def test_what_the_couplers_on_the_routes_support(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    pid = project._pid
    assert pid is not None
    area = next(a for a in project.get_areas() if a.area_number == 1)
    garden = project.create_line(area.id, 5, "Garden", MEDIUM_RF)
    assert garden is not None
    garden_line = project.find_line(garden)
    assert garden_line is not None and garden_line.main_segment_id is not None
    coupler = project._svc.add_device(
        pid, garden_line.main_segment_id, "P-C", address=0, hardware2program_ref_id="C"
    )
    project._bump()
    monkeypatch.setattr(
        project,
        "find_device_by_node_id",
        lambda node_id: SimpleNamespace(
            node_id=node_id, app=_app(secure=True, ip_system_broadcast=True)
        ),
    )
    monkeypatch.setattr(project, "download_routing_blocking", lambda device: None)
    monkeypatch.setattr(
        project._catalog,
        "rf_capabilities",
        lambda ref: ("ReadyFastSlow", "ReadyFastSlow") if ref == "C" else (None, None),
    )
    (route,) = [c for c in project.route_couplers() if c.address == "1.5.0"]
    assert (
        route.ip_system_broadcast and route.secure_system_broadcast and route.rf_multi
    )
    # the hardware program of a device that is gone
    monkeypatch.setattr(
        project._svc,
        "device",
        lambda pid, node_id: (_ for _ in ()).throw(KeyError(node_id)),
    )
    assert project._rf_capabilities(coupler) == (None, None)


def test_the_rf_modes_of_rf_multi_devices(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = project._pid
    assert pid is not None
    area = next(a for a in project.get_areas() if a.area_number == 1)
    garden = project.create_line(area.id, 5, "Garden", MEDIUM_RF)
    assert garden is not None
    line = project.find_line(garden)
    assert line is not None and line.main_segment_id is not None
    for address, ref in ((3, "FAST"), (4, "READY"), (5, "MULTI"), (6, "")):
        project._svc.add_device(
            pid,
            line.main_segment_id,
            "P-S",
            address=address,
            hardware2program_ref_id=ref,
        )
    project._bump()
    capabilities = {
        "FAST": ("ReadyFastSlow", "ReadyFast"),
        "READY": ("Ready", "Ready"),
        "MULTI": ("ReadyFastSlow", "Ready"),
    }
    monkeypatch.setattr(
        project._catalog,
        "rf_capabilities",
        lambda ref: capabilities.get(ref, (None, None)),
    )
    # KNX RF Ready devices are left out
    assert project.rf_device_modes() == {"1.5.3": "MultiFast", "1.5.5": "Ready"}


def test_the_domain_address_of_an_ip_device(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    pid = project._pid
    assert pid is not None
    line = project.find_line(_line_1_1(project))
    assert line is not None and line.main_segment_id is not None
    node = project._svc.add_device(
        pid, line.main_segment_id, "P-I", address=9, hardware2program_ref_id="IP"
    )
    project._bump()
    monkeypatch.setattr(
        project._catalog, "hardware_is_ip_enabled", lambda ref: ref == "IP"
    )
    monkeypatch.setattr(project._catalog, "ip_config", lambda ref: "Tool")
    monkeypatch.setattr(project, "secure_backbone", lambda: (bytes(range(16)), 2000))

    def device(app: object | None, node_id: int = node) -> Any:
        return SimpleNamespace(node_id=node_id, app=app)

    # the default routing multicast address
    assert project.device_ip_domain_address(device(_app())) == (
        bytes((224, 0, 23, 12)),
        False,
    )
    # a secure device gets the backbone key, and takes system broadcasts
    assert project.device_ip_domain_address(device(_app(secure=True))) == (
        bytes((224, 0, 23, 12, 1)) + bytes(range(16)),
        True,
    )
    assert project.device_ip_domain_address(device(_app(ip_system_broadcast=True)))[1]
    # the IP configuration set by the device itself, a device without an application or
    # one that is gone, and a broken multicast address
    monkeypatch.setattr(project._catalog, "ip_config", lambda ref: "Custom")
    assert project.device_ip_domain_address(device(_app())) == (None, False)
    monkeypatch.setattr(project._catalog, "ip_config", lambda ref: "Tool")
    assert project.device_ip_domain_address(device(None)) == (None, False)
    assert project.device_ip_domain_address(device(_app(), 99999)) == (None, False)
    monkeypatch.setattr(
        project._svc,
        "installation_attributes",
        lambda pid: {"IPRoutingMulticastAddress": "not an address"},
    )
    assert project.device_ip_domain_address(device(_app())) == (None, False)
    # not an IP device
    monkeypatch.setattr(project._catalog, "hardware_is_ip_enabled", lambda ref: False)
    tp = SimpleNamespace(
        node_id=node,
        app=SimpleNamespace(facts=SimpleNamespace(mask_version="MV-07B0")),
    )
    assert project.device_ip_domain_address(cast(Any, tp)) == (None, False)
