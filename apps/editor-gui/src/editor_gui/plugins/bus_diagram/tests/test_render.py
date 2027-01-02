"""The Bus Diagram drawn headless: its three views, the choice of what the Links view shows, Back
and Fit, the group objects of a device and its channels, and a window too narrow for the hint
beside the view buttons."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.bus_diagram import links_view
from editor_gui.plugins.bus_diagram import ui as ui_module
from editor_gui.plugins.bus_diagram.canvas import crisp_zoom
from editor_gui.plugins.bus_diagram.links_view import LinkView
from editor_gui.plugins.bus_diagram.plugin import BusDiagramPlugin
from editor_gui.plugins.bus_diagram.strings import S
from editor_gui.plugins.bus_diagram.ui import BusDiagramPanel
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.tests.bulk_undo_support import _hold_io_lock
from editor_gui.plugins.project.tests.device_reuse_support import _project
from editor_gui.widgets.dpi import px
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.bus_diagram.flow import GroupObject, Hub, Member, Scope
from xknxeditor.app.plugins.project.service import ProjectService

_DEVICES = [
    Device(1, "Dimmer", None, "1.1.1", description="Hall"),
    Device(2, "Switch", None, "1.1.2"),
    Device(3, "Sensor", None, "1.2.1"),
    Device(4, "", None, ""),
]
_HUBS: list[Hub] = [
    Hub(
        10,
        "1/1/1",
        "Light",
        (
            Member(2, True, False, ((201, True, False),)),
            Member(1, False, True, ((101, False, True),)),
        ),
    ),
    Hub(
        11,
        "1/1/2",
        "Dim",
        (
            Member(3, True, False, ((301, True, False),)),
            Member(1, False, True, ((102, False, True),)),
            Member(2, False, True, ((202, False, True),)),
        ),
    ),
    Hub(12, "2/1/1", "Solo", (Member(2, True, True, ((203, True, True),)),)),
]
# The dimmer's two channels.
_OBJECTS = {
    1: {
        101: GroupObject(1, "Switch", "CH-A", "Channel A", 1),
        102: GroupObject(4, "Dim", "CH-B", "Channel B", 2),
    }
}


def _space(space_id: int, name: str, devices: list[int], *children: Any) -> Any:
    return SimpleNamespace(
        id=space_id,
        name=name,
        space_type="Room",
        devices=[
            SimpleNamespace(
                id=d.node_id,
                name=d.name,
                individual_address=d.individual_address,
                description=d.description,
            )
            for d in _DEVICES
            if d.node_id in devices
        ],
        children=list(children),
    )


_TREE = [_space(1, "House", [], _space(2, "Kitchen", [1, 3]), _space(3, "Hall", [2]))]
_NAMES = {"1": "Lights", "1/1": "Hall"}


@pytest.fixture(autouse=True)
def clicks(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clicks]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Clicks(monkeypatch, ui_module, links_view)
    imgui.destroy_context(ctx)


def _panel(
    opened: list[int],
    is_open: bool = True,
    requests: list[tuple[int, str]] | None = None,
    get_devices: Callable[[], list[Device]] | None = None,
    get_space_tree: Callable[[], list[Any]] | None = None,
    hubs: list[Hub] | None = None,
) -> BusDiagramPanel:
    asked = requests if requests is not None else []
    return BusDiagramPanel(
        get_devices=get_devices or (lambda: _DEVICES),
        get_space_tree=get_space_tree or (lambda: _TREE),
        on_select=opened.append,
        is_open=lambda: is_open,
        get_link_graph=lambda: hubs if hubs is not None else _HUBS,
        get_group_names=lambda: _NAMES,
        get_group_objects=lambda node_id: _OBJECTS.get(node_id, {}),
        take_request=lambda: asked.pop(0) if asked else None,
    )


class _Mouse:
    """Points the mouse at a place of the Links diagram, given in its unscaled coordinates, and
    clicks there."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, links: LinkView) -> None:
        self._links = links
        self._origin = imgui.ImVec2(0, 0)
        self._z = 1.0
        real = LinkView._draw  # pyright: ignore[reportPrivateUsage]

        def draw(view: LinkView, *args: Any) -> None:
            self._origin = imgui.get_cursor_screen_pos()
            self._z = crisp_zoom(view._zoom) * px(1.0)  # pyright: ignore[reportPrivateUsage]
            real(view, *args)

        monkeypatch.setattr(LinkView, "_draw", draw)

    def at(self, x: float, y: float) -> None:
        imgui.get_io().add_mouse_pos_event(
            self._origin.x + x * self._z,
            self._origin.y + (links_view._TITLE_H + y) * self._z,  # pyright: ignore[reportPrivateUsage]
        )

    def click(self, panel: BusDiagramPanel, x: float, y: float) -> None:
        """Hover the place for a frame, then click it; the diagram is laid out again in a frame
        after."""
        self.at(x, y)
        _frames(panel, width=1400, count=1)
        drag = self._links._drag  # pyright: ignore[reportPrivateUsage]
        self._links._drag = SimpleNamespace(update=lambda: True)  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
        _frames(panel, width=1400, count=1)
        self._links._drag = drag  # pyright: ignore[reportPrivateUsage]
        _frames(panel, width=1400, count=1)


def _frames(panel: BusDiagramPanel, width: float = 1000, count: int = 2) -> None:
    for _ in range(count):
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(width, 700))
        imgui.begin("Bus Diagram")
        panel.render()
        imgui.end()
        imgui.end_frame()
        imgui.render()


def _choose(monkeypatch: pytest.MonkeyPatch, label: str) -> None:
    """Click the view button ``label`` in the next frame."""
    real = ui_module.radio_button

    def radio_button(text: str, active: bool) -> bool:
        return text == label or real(text, active)

    monkeypatch.setattr(ui_module, "radio_button", radio_button)


def test_every_view_is_drawn(clicks: Clicks, monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _panel([])
    _frames(panel)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_BUILDING)
    _frames(panel)
    assert panel._mode == "building"  # pyright: ignore[reportPrivateUsage]
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    assert panel._mode == "links"  # pyright: ignore[reportPrivateUsage]
    # A phone-wide window: the hint goes on a line of its own.
    _frames(panel, width=300)


def test_the_links_view_shows_a_room_a_main_group_and_goes_back(
    clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = _panel([])
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = panel._links  # pyright: ignore[reportPrivateUsage]
    assert links is not None
    clicks.combos.add("##topo_scope")
    clicks.items.add("House / Kitchen##2")
    _frames(panel, count=1)
    assert links._scope == Scope("room", "2")  # pyright: ignore[reportPrivateUsage]
    clicks.combos.add("##topo_scope")
    clicks.items.add("1/*  Lights")
    _frames(panel, count=1)
    assert links._scope == Scope("main", 1)  # pyright: ignore[reportPrivateUsage]
    # One device and one group address, as a click on them shows them.
    links.show(Scope("device", 2))
    _frames(panel)
    links.show(Scope("ga", 12))
    _frames(panel)
    real_button = imgui.button
    pressed = {S.BUS_DIAGRAM_BACK, S.BUS_DIAGRAM_FIT}

    def button(label: str, *args: Any) -> bool:
        clicked = real_button(label, *args)
        if label in pressed:
            pressed.discard(label)
            return True
        return clicked

    monkeypatch.setattr(imgui, "button", button)
    _frames(panel, count=1)
    assert links._scope == Scope("device", 2)  # pyright: ignore[reportPrivateUsage]
    clicks.combos.add("##topo_scope")
    clicks.items.add(S.BUS_DIAGRAM_SCOPE_ALL)
    _frames(panel, count=1)
    assert links._scope == Scope("all")  # pyright: ignore[reportPrivateUsage]


def test_nothing_linked_and_no_project(
    clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = _panel([])
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    links = panel._links  # pyright: ignore[reportPrivateUsage]
    assert links is not None
    links.show(Scope("main", 9))
    _frames(panel)
    _frames(_panel([], is_open=False))


def _links(panel: BusDiagramPanel) -> LinkView:
    links = panel._links  # pyright: ignore[reportPrivateUsage]
    assert links is not None
    return links


def _addresses(links: LinkView) -> list[str]:
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    return [n.address for n in layout.nodes if n.column == 1]


@pytest.mark.parametrize(
    ("addresses", "offered"),
    [
        (("2563", "10000"), []),
        (("1/2/3", "1/515"), ["1/*  Lights"]),
    ],
)
def test_main_groups_are_offered_only_where_there_are_some(
    clicks: Clicks,
    monkeypatch: pytest.MonkeyPatch,
    addresses: tuple[str, str],
    offered: list[str],
) -> None:
    """Free group addresses are in no main group: the choice has no such section, and the links
    are shown all the same."""
    hubs = [
        Hub(20 + i, address, "", (Member(1, True, False), Member(2, False, True)))
        for i, address in enumerate(addresses)
    ]
    panel = _panel([], hubs=hubs)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    entries: list[str] = []
    sections: list[str] = []
    real_entry, real_section = links_view.combo_entry, imgui.separator_text

    def combo_entry(label: str, *args: Any, **kwargs: Any) -> bool:
        entries.append(label)
        return real_entry(label, *args, **kwargs)

    def separator_text(label: str) -> None:
        sections.append(label)
        real_section(label)

    monkeypatch.setattr(links_view, "combo_entry", combo_entry)
    monkeypatch.setattr(imgui, "separator_text", separator_text)
    clicks.combos.add("##topo_scope")
    _frames(panel, count=1)
    assert S.BUS_DIAGRAM_SCOPE_ALL in entries
    assert [e for e in entries if "/*" in e] == offered
    assert (S.BUS_DIAGRAM_SCOPE_MAINS in sections) is bool(offered)
    assert _addresses(_links(panel)) == list(addresses)


def test_two_rooms_with_the_same_name_show_their_own_devices(
    clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = [
        _space(
            1,
            "House",
            [],
            _space(2, "New room", [1]),
            _space(3, "New room", [2]),
        )
    ]
    hubs = [
        Hub(20, "1/1/1", "First", (Member(1, True, False), Member(4, False, True))),
        Hub(21, "1/1/2", "Second", (Member(2, True, False), Member(4, False, True))),
    ]
    panel = _panel([], get_space_tree=lambda: tree, hubs=hubs)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = _links(panel)
    clicks.combos.add("##topo_scope")
    clicks.items.add("House / New room##2")
    _frames(panel, count=1)
    assert links._scope == Scope("room", "2")  # pyright: ignore[reportPrivateUsage]
    assert _addresses(links) == ["1/1/1"]
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    assert any(n.key == ("s", 1) and n.inside for n in layout.nodes)
    assert not any(n.key[0] == "s" and n.key[1] != 1 for n in layout.nodes)
    clicks.combos.add("##topo_scope")
    clicks.items.add("House / New room##3")
    _frames(panel, count=1)
    assert links._scope == Scope("room", "3")  # pyright: ignore[reportPrivateUsage]
    assert _addresses(links) == ["1/1/2"]
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    assert any(n.key == ("s", 2) and n.inside for n in layout.nodes)
    assert not any(n.key[0] == "s" and n.key[1] != 2 for n in layout.nodes)


def test_a_renamed_or_moved_room_stays_shown_with_its_new_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = [_space(1, "House", [], _space(2, "Kitchen", [1]))]
    panel = _panel([], get_space_tree=lambda: tree)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = _links(panel)
    links.show(Scope("room", "2"))
    _frames(panel)
    assert links._scope_label(links._scope, _HUBS) == "House / Kitchen"  # pyright: ignore[reportPrivateUsage]
    tree = [_space(1, "House", [], _space(2, "Living", [1]))]
    _frames(panel)
    assert links._scope == Scope("room", "2")  # pyright: ignore[reportPrivateUsage]
    assert links._scope_label(links._scope, _HUBS) == "House / Living"  # pyright: ignore[reportPrivateUsage]
    tree = [
        _space(1, "House", []),
        _space(4, "Annex", [], _space(2, "Living", [1])),
    ]
    _frames(panel)
    assert links._scope == Scope("room", "2")  # pyright: ignore[reportPrivateUsage]
    assert links._scope_label(links._scope, _HUBS) == "Annex / Living"  # pyright: ignore[reportPrivateUsage]


def test_a_shown_room_without_devices_stays_chosen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = [_space(1, "House", [], _space(2, "Kitchen", [1]))]
    panel = _panel([], get_space_tree=lambda: tree)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = _links(panel)
    links.show(Scope("room", "2"))
    _frames(panel)
    assert _addresses(links)
    tree = [
        _space(
            1,
            "House",
            [],
            _space(2, "Kitchen", []),
            _space(3, "Hall", [1]),
        )
    ]
    _frames(panel)
    assert links._scope == Scope("room", "2")  # pyright: ignore[reportPrivateUsage]
    assert links._scope_label(links._scope, _HUBS) == "House / Kitchen"  # pyright: ignore[reportPrivateUsage]
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    assert layout.nodes == []


def test_unassigned_stays_chosen_under_its_name_when_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = [_space(1, "House", [], _space(2, "Kitchen", [3]))]
    panel = _panel([], get_space_tree=lambda: tree)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = _links(panel)
    links.show(Scope("room", ""))
    _frames(panel)
    assert _addresses(links)
    assert links._scope_label(links._scope, _HUBS) == S.BUS_DIAGRAM_UNASSIGNED  # pyright: ignore[reportPrivateUsage]
    tree = [
        _space(
            1,
            "House",
            [],
            _space(2, "Kitchen", [3]),
            _space(3, "Hall", [1, 2, 4]),
        )
    ]
    _frames(panel)
    assert links._scope == Scope("room", "")  # pyright: ignore[reportPrivateUsage]
    assert links._scope_label(links._scope, _HUBS) == S.BUS_DIAGRAM_UNASSIGNED  # pyright: ignore[reportPrivateUsage]
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    assert layout.nodes == []


def _scope(panel: BusDiagramPanel) -> Scope:
    return _links(panel)._scope  # pyright: ignore[reportPrivateUsage]


def _scope_labels(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    labels: list[str] = []
    real_begin_combo = links_view.begin_combo

    def begin_combo(label: str, preview: str, *args: Any, **kwargs: Any) -> bool:
        if label == "##topo_scope":
            labels.append(preview)
        return real_begin_combo(label, preview, *args, **kwargs)

    monkeypatch.setattr(links_view, "begin_combo", begin_combo)
    return labels


def test_a_deleted_room_shows_the_whole_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = [_space(1, "House", [], _space(2, "Kitchen", [1]))]
    panel = _panel([], get_space_tree=lambda: tree)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = _links(panel)
    links.show(Scope("room", "2"))
    _frames(panel)
    assert _scope(panel) == Scope("room", "2")
    history = list(links._history)  # pyright: ignore[reportPrivateUsage]
    labels = _scope_labels(monkeypatch)
    tree = [_space(1, "House", [])]
    _frames(panel, count=1)
    assert labels == [S.BUS_DIAGRAM_SCOPE_ALL]
    assert links._scope == Scope("all")  # pyright: ignore[reportPrivateUsage]
    assert links._history == history  # pyright: ignore[reportPrivateUsage]
    assert _addresses(links)


def test_back_to_a_deleted_room_shows_the_whole_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = [_space(1, "House", [], _space(2, "Kitchen", [1]))]
    panel = _panel([], get_space_tree=lambda: tree)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = _links(panel)
    links.show(Scope("room", "2"))
    links.show(Scope("ga", 10))
    _frames(panel)
    tree = [_space(1, "House", [])]
    _frames(panel)
    assert links._scope == Scope("ga", 10)  # pyright: ignore[reportPrivateUsage]
    links.back()
    assert links._scope == Scope("all")  # pyright: ignore[reportPrivateUsage]
    _frames(panel)
    assert _addresses(links)


@pytest.fixture
def shown_room(
    tmp_path: Path, clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[ProjectService, BusDiagramPanel, int]]:
    project, (device, _) = _project(tmp_path)
    try:
        building = project.get_space_tree()[0].id
        project.rename_space(building, "House")
        room = project.create_space(building, "Room", "Kitchen")
        assert room is not None
        project.set_device_space(device, room)
        api = SimpleNamespace(project=project)
        plugin = BusDiagramPlugin(api)  # pyright: ignore[reportArgumentType]
        panel = plugin._panel  # pyright: ignore[reportPrivateUsage]
        _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
        clicks.combos.add("##topo_scope")
        clicks.items.add(f"House / Kitchen##{room}")
        _frames(panel)
        assert _scope(panel) == Scope("room", str(room))
        yield project, panel, room
    finally:
        project.close()


@pytest.mark.parametrize("go_back", [False, True])
def test_a_busy_project_keeps_the_room_and_its_name(
    shown_room: tuple[ProjectService, BusDiagramPanel, int],
    go_back: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, panel, room = shown_room
    links = _links(panel)
    labels = _scope_labels(monkeypatch)
    if go_back:
        links.show(Scope("all"))
    with _hold_io_lock(project):
        if go_back:
            links.back()
        _frames(panel, count=1)
        assert _scope(panel) == Scope("room", str(room))
        assert labels == ["House / Kitchen"]
    _frames(panel, count=1)
    assert _scope(panel) == Scope("room", str(room))
    assert labels[-1] == "House / Kitchen"


def test_a_room_deleted_before_the_project_becomes_busy(
    shown_room: tuple[ProjectService, BusDiagramPanel, int],
) -> None:
    project, panel, room = shown_room
    project.remove_space(room)
    with _hold_io_lock(project):
        _frames(panel, count=1)
        assert _scope(panel) == Scope("room", str(room))
    _frames(panel, count=1)
    assert _scope(panel) == Scope("all")


@pytest.mark.parametrize("release", [False, True])
def test_lock_changes_between_checking_the_room_and_drawing_its_label(
    shown_room: tuple[ProjectService, BusDiagramPanel, int],
    monkeypatch: pytest.MonkeyPatch,
    release: bool,
) -> None:
    project, panel, room = shown_room
    links = _links(panel)
    labels = _scope_labels(monkeypatch)
    with ExitStack() as stack:
        if release:
            project.remove_space(room)
            stack.enter_context(_hold_io_lock(project))
        get_hubs = links._get_hubs  # pyright: ignore[reportPrivateUsage]

        def change_lock() -> list[Hub]:
            monkeypatch.setattr(links, "_get_hubs", get_hubs)
            if release:
                stack.close()
            else:
                stack.enter_context(_hold_io_lock(project))
            return get_hubs()

        monkeypatch.setattr(links, "_get_hubs", change_lock)
        _frames(panel, count=1)
        assert labels == ["House / Kitchen"]
    _frames(panel, count=1)
    expected = Scope("all") if release else Scope("room", str(room))
    assert _scope(panel) == expected


def test_a_busy_new_project_offers_no_rooms_from_the_last_project(
    shown_room: tuple[ProjectService, BusDiagramPanel, int],
    tmp_path: Path,
    clicks: Clicks,
) -> None:
    project, panel, room = shown_room
    project.new(tmp_path / "second.xknx")
    with _hold_io_lock(project):
        clicks.combos.add("##topo_scope")
        clicks.items.add(f"House / Kitchen##{room}")
        _frames(panel, count=1)
        assert _scope(panel) == Scope("all")
        assert clicks.items == {f"House / Kitchen##{room}"}


def test_a_room_change_rebuilds_the_diagram(monkeypatch: pytest.MonkeyPatch) -> None:
    tree = [
        _space(
            1,
            "House",
            [],
            _space(2, "Room", [1]),
            _space(3, "Other", [2]),
        )
    ]
    hubs = [
        Hub(20, "1/1/1", "First", (Member(1, True, False), Member(4, False, True))),
        Hub(21, "1/1/2", "Second", (Member(2, True, False), Member(4, False, True))),
    ]
    panel = _panel([], get_space_tree=lambda: tree, hubs=hubs)
    _choose(monkeypatch, S.BUS_DIAGRAM_MODE_LINKS)
    _frames(panel)
    links = _links(panel)
    links.show(Scope("room", "2"))
    _frames(panel)
    assert _addresses(links) == ["1/1/1"]
    tree = [
        _space(
            1,
            "House",
            [],
            _space(2, "Room", [2]),
            _space(3, "Other", [1]),
        )
    ]
    _frames(panel, count=1)
    assert _addresses(links) == ["1/1/2"]


def test_the_back_keys_go_back(clicks: Clicks) -> None:
    """Backspace and the Back key while the diagram has the focus, and the mouse's back button
    over it, do what Back does."""
    panel = _panel([], requests=[(1, "")])
    _frames(panel, width=1400)
    links = _links(panel)
    for scope in (Scope("ga", 10), Scope("ga", 11), Scope("ga", 12)):
        links.show(scope)
    _frames(panel, width=1400)
    io = imgui.get_io()
    io.add_mouse_pos_event(500, 400)
    _frames(panel, width=1400, count=1)
    shown: list[Scope] = []
    for press, release in (
        (
            lambda: io.add_key_event(imgui.Key.backspace, True),
            lambda: io.add_key_event(imgui.Key.backspace, False),
        ),
        (
            lambda: io.add_key_event(imgui.Key.app_back, True),
            lambda: io.add_key_event(imgui.Key.app_back, False),
        ),
        (
            lambda: io.add_mouse_button_event(3, True),
            lambda: io.add_mouse_button_event(3, False),
        ),
    ):
        press()
        _frames(panel, width=1400, count=1)
        release()
        _frames(panel, width=1400, count=1)
        shown.append(links._scope)  # pyright: ignore[reportPrivateUsage]
    assert shown == [Scope("ga", 11), Scope("ga", 10), Scope("device", 1)]
    # Back to the start, then nothing to go back to: the keys do nothing.
    for _ in range(2):
        io.add_key_event(imgui.Key.backspace, True)
        _frames(panel, width=1400, count=1)
        io.add_key_event(imgui.Key.backspace, False)
        _frames(panel, width=1400, count=1)
    assert links._scope == Scope("all")  # pyright: ignore[reportPrivateUsage]
    links.back()
    assert links._scope == Scope("all")  # pyright: ignore[reportPrivateUsage]


def test_a_device_shown_lists_its_group_objects_and_its_arrow_closes_them(
    clicks: Clicks,
) -> None:
    panel = _panel([], requests=[(1, "")])
    _frames(panel, width=1400)
    # "Show in Bus Diagram" from a device: the Links view with that device.
    assert panel._mode == "links"  # pyright: ignore[reportPrivateUsage]
    links = _links(panel)
    assert links._scope == Scope("device", 1)  # pyright: ignore[reportPrivateUsage]
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    assert {n.key for n in layout.nodes if n.owner == 1} == {("ro", 101), ("ro", 102)}
    assert [c.label for c in layout.channels] == ["Channel A", "Channel B"]


def test_the_arrow_opens_and_closes_a_device(
    clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = _panel([], requests=[(1, "")])
    _frames(panel, width=1400)
    links = _links(panel)
    mouse = _Mouse(monkeypatch, links)
    _frames(panel, width=1400)

    def node(key: tuple[str, int]) -> Any:
        layout = links._layout  # pyright: ignore[reportPrivateUsage]
        assert layout is not None
        return next(n for n in layout.nodes if n.key == key)

    # The arrow of the device shown closes its group objects, a second click opens them again.
    mouse.click(panel, links_view._X[2] + 6, node(("r", 1)).y + 10)  # pyright: ignore[reportPrivateUsage]
    assert not node(("r", 1)).opened
    mouse.click(panel, links_view._X[2] + 6, node(("r", 1)).y + 10)  # pyright: ignore[reportPrivateUsage]
    assert node(("r", 1)).opened
    # Another device opens with its arrow, and stays open in another view.
    switch = node(("s", 2))
    mouse.click(panel, links_view._X[0] + 6, switch.y + 10)  # pyright: ignore[reportPrivateUsage]
    assert node(("s", 2)).opened
    assert {n.key for n in links._layout.nodes if n.owner == 2} >= {("so", 201)}  # pyright: ignore[reportPrivateUsage, reportOptionalMemberAccess]
    links.show(Scope("all"))
    _frames(panel, width=1400)
    assert node(("s", 2)).opened
    # The device shown is open only while it is shown, unless it was opened with its arrow.
    assert node(("r", 1)).opened
    links.show(Scope("device", 3))
    _frames(panel, width=1400)
    mouse.click(panel, links_view._X[0] + 6, node(("s", 3)).y + 10)  # pyright: ignore[reportPrivateUsage]
    links.show(Scope("all"))
    _frames(panel, width=1400)
    assert not node(("s", 3)).opened


def test_a_click_on_a_channel_or_a_group_object_shows_its_channel(
    clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[int] = []
    panel = _panel(opened, requests=[(1, "")])
    _frames(panel, width=1400)
    links = _links(panel)
    mouse = _Mouse(monkeypatch, links)
    _frames(panel, width=1400)
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    heading = next(c for c in layout.channels if c.channel == "CH-B")
    mouse.click(panel, links_view._X[2] + 40, heading.y + 3)  # pyright: ignore[reportPrivateUsage]
    assert links._scope == Scope("channel", 1, "CH-B")  # pyright: ignore[reportPrivateUsage]
    # Only the channel's group address; its device still lists the group object.
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    assert [n.key for n in layout.nodes if n.column == 1] == [("g", 11)]
    links.show(Scope("device", 1))
    _frames(panel, width=1400)
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    switch = next(n for n in layout.nodes if n.key == ("ro", 101))
    mouse.click(panel, links_view._X[2] + 60, switch.y + 10)  # pyright: ignore[reportPrivateUsage]
    assert links._scope == Scope("channel", 1, "CH-A")  # pyright: ignore[reportPrivateUsage]
    # Hovering a group object, a device and a group address shows what they are.
    layout = links._layout  # pyright: ignore[reportPrivateUsage]
    assert layout is not None
    for key in (("ro", 101), ("s", 2), ("g", 10)):
        n = next(n for n in layout.nodes if n.key == key)
        mouse.at(links_view._X[n.column] + 60, n.y + 10)  # pyright: ignore[reportPrivateUsage]
        _frames(panel, width=1400, count=1)
    assert opened == []


def test_the_channels_of_the_device_shown_can_be_chosen(clicks: Clicks) -> None:
    panel = _panel([], requests=[(1, "CH-A")])
    _frames(panel, width=1400)
    links = _links(panel)
    # "Show in Bus Diagram" from a channel page: the Links view with that channel.
    assert links._scope == Scope("channel", 1, "CH-A")  # pyright: ignore[reportPrivateUsage]
    assert links._scope_label(links._scope, _HUBS) == "Channel: Channel A (1.1.1)"  # pyright: ignore[reportPrivateUsage]
    clicks.combos.add("##topo_scope")
    clicks.items.add("Channel B##CH-B")
    _frames(panel, width=1400, count=1)
    assert links._scope == Scope("channel", 1, "CH-B")  # pyright: ignore[reportPrivateUsage]
    # A channel the device does not list is named by its id.
    assert links._channel_label(1, "CH-X") == "CH-X"  # pyright: ignore[reportPrivateUsage]
