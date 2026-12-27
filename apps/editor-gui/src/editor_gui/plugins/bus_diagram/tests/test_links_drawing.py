"""The Links view of a large made-up project: drawing only what is in the visible part, and finding
the highlighted links without a search, leaves the picture exactly as it is."""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.bus_diagram import links_view
from editor_gui.plugins.bus_diagram.canvas import crisp_zoom
from editor_gui.plugins.bus_diagram.links_view import LinkView
from editor_gui.widgets.dpi import px
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.bus_diagram.flow import (
    FlowLayout,
    FlowNode,
    GroupObject,
    Hub,
    Member,
    NodeKey,
)

# pyright: reportPrivateUsage=false

_Link = tuple[NodeKey, NodeKey, int]
_DEVICES = 24
_OPENED = 3
_WIDTH, _HEIGHT = 2300, 500


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(2400, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _hubs(count: int) -> list[Hub]:
    """Each group address links a sending device with a receiving one near it and one anywhere."""
    hubs: list[Hub] = []
    for i in range(count):
        sender, first, second = (
            1 + i * _DEVICES // count,
            1 + (i * _DEVICES // count + i % 3) % _DEVICES,
            1 + (i * 5 + 11) % _DEVICES,
        )
        members = {
            sender: (True, False),
            first: (first == sender, True),
            second: (second == sender, True),
        }
        hubs.append(
            Hub(
                1000 + i,
                f"{i // 100}/{i // 10 % 10}/{i % 10}",
                f"Light {i}",
                tuple(
                    Member(d, s, r, ((d * 100 + i % 4, s, r),))
                    for d, (s, r) in members.items()
                ),
            )
        )
    return hubs


def _view(count: int) -> LinkView:
    """The whole project, with one device opened, which lists its group objects in two channels."""
    devices = [
        Device(d, f"Device {d}", None, f"1.1.{d}") for d in range(1, _DEVICES + 1)
    ]
    hubs = _hubs(count)
    objects = {
        d * 100 + i: GroupObject(i, f"Object {i}", f"CH-{i // 2}", f"Channel {i // 2}")
        for d in range(1, _DEVICES + 1)
        for i in range(4)
    }
    names: dict[str, str] = {"0": "Lights"}
    tree: list[Any] = []
    view = LinkView(
        get_devices=lambda: devices,
        get_space_tree=lambda: tree,
        get_hubs=lambda: hubs,
        get_group_names=lambda: names,
        on_open=lambda _n: None,
        device_tooltip=lambda d: d.name,
        get_group_objects=lambda _n: objects,
    )
    view._opened.add(_OPENED)
    view._fit_pending = False
    # The mouse only points; it moves nothing.
    view._drag = SimpleNamespace(update=lambda: False)  # pyright: ignore[reportAttributeAccessIssue]
    return view


class _Canvas:
    """Draws a view in a window scrolled to a place, and reads what was drawn."""

    def __init__(self, view: LinkView) -> None:
        self._view = view
        self._origin = (0.0, 0.0)
        self._scroll = 0.0
        self.vertices: list[tuple[float, float, int]] = []
        self.indices: list[int] = []

    def frame(self) -> None:
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(20, 30))
        imgui.set_next_window_size(imgui.ImVec2(_WIDTH, _HEIGHT))
        imgui.begin("canvas")
        imgui.set_scroll_y(min(self._scroll, imgui.get_scroll_max_y()))
        origin = imgui.get_cursor_screen_pos()
        self._origin = (origin.x, origin.y)
        self._view.render_canvas()
        dl = imgui.get_window_draw_list()
        self.vertices = [(v.pos.x, v.pos.y, v.col) for v in dl.vtx_buffer]
        self.indices = list(dl.idx_buffer)
        imgui.end()
        imgui.end_frame()
        imgui.render()

    def middle_y(self) -> float:
        """What is in the middle of the window, at zoom 1."""
        return (self._scroll + _HEIGHT / 2) / px(1.0) - links_view._TITLE_H

    def show(self, kind: str, zoom: float, place: float, point: bool = True) -> None:
        """Scroll until the middle one of the nodes of ``kind`` (or of the channels, ``"channel"``)
        is at ``place`` of the window's height (0 to 1), and point the mouse at it."""
        self._view._zoom = zoom
        imgui.get_io().add_mouse_pos_event(-100, -100)
        self.frame()
        layout = self._view._layout
        assert layout is not None
        spots = (
            [(links_view._left(c), c.y + 5) for c in layout.channels]
            if kind == "channel"
            else [
                (links_view._left(n), n.y + 10)
                for n in layout.nodes
                if n.key[0] == kind
            ]
        )
        spots.sort(key=lambda spot: spot[1])
        x, y = spots[len(spots) // 2]
        z = crisp_zoom(zoom) * px(1.0)
        self._scroll = max(0.0, (links_view._TITLE_H + y) * z - place * _HEIGHT)
        for _ in range(3):
            self.frame()
        if point:
            imgui.get_io().add_mouse_pos_event(
                self._origin[0] + (x + 60) * z,
                self._origin[1] + (links_view._TITLE_H + y) * z,
            )
            self.frame()
            self.frame()


def _plain_links(
    layout: FlowLayout,
    nodes: Mapping[NodeKey, FlowNode],
    focus: set[NodeKey],
    first_y: float,
    last_y: float,
) -> list[_Link]:
    """Every link, wherever it is, the highlighted ones last."""
    lit = [e for e in layout.edges if e[0] in focus and e[1] in focus]
    return [e for e in layout.edges if e not in lit] + lit


@pytest.mark.parametrize("zoom", [0.4, 0.7, 1.0, 1.7])
@pytest.mark.parametrize("place", [0.1, 0.5, 0.95])
@pytest.mark.parametrize("kind", ["s", "r", "g", "so", "ro", "channel"])
def test_the_picture_is_the_same_as_when_everything_is_gone_through(
    monkeypatch: pytest.MonkeyPatch, kind: str, place: float, zoom: float
) -> None:
    """With nothing highlighted, and with a device, a group address, a group object or a channel,
    near the top, in the middle and near the bottom of the window."""
    canvas = _Canvas(_view(120))
    pictures: list[list[tuple[float, float, int]]] = []
    for point in (False, True):
        canvas.show(kind, zoom, place, point)
        drawn = (canvas.vertices, canvas.indices)
        with monkeypatch.context() as plain:
            plain.setattr(links_view, "_links_to_draw", _plain_links)
            plain.setattr(
                links_view, "_y_in_view", lambda *_args: (-math.inf, math.inf)
            )
            canvas.frame()
        assert drawn[0]
        assert drawn == (canvas.vertices, canvas.indices)
        pictures.append(drawn[0])
    # Something was highlighted.
    assert pictures[0] != pictures[1]


class _CountedLink(tuple[Any, ...]):
    """A link that counts how often it is compared with another one."""

    compared = 0
    __hash__ = tuple.__hash__

    def __eq__(self, other: object) -> bool:
        _CountedLink.compared += 1
        return tuple.__eq__(self, other)


def _highlighted_device(count: int) -> tuple[_Canvas, FlowLayout]:
    """``count`` group addresses, the mouse on a device in the middle of them."""
    view = _view(count)
    canvas = _Canvas(view)
    canvas.show("s", 1.0, 0.5)
    assert view._layout is not None
    return canvas, view._layout


def test_the_highlighted_links_are_drawn_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canvas, layout = _highlighted_device(120)
    handed_over: list[tuple[set[NodeKey], list[_Link]]] = []
    real = links_view._links_to_draw

    def links_to_draw(
        layout: FlowLayout, nodes: Any, focus: set[NodeKey], *view: float
    ) -> list[_Link]:
        links = real(layout, nodes, focus, *view)
        handed_over.append((focus, links))
        return links

    monkeypatch.setattr(links_view, "_links_to_draw", links_to_draw)
    canvas.frame()
    [(focus, links)] = handed_over
    lit = [source in focus and target in focus for source, target, _main in links]
    assert True in lit
    assert False in lit
    assert lit == sorted(lit)
    # Otherwise in the order of the layout.
    order = {link: i for i, link in enumerate(layout.edges)}
    for part in (True, False):
        places = [
            order[link] for link, on in zip(links, lit, strict=True) if on is part
        ]
        assert places == sorted(places)


def test_links_outside_the_visible_part_cost_no_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Counted, not timed: no link is searched for among the highlighted ones, and no place on the
    screen is calculated for links and boxes that cannot be seen."""
    canvas, layout = _highlighted_device(600)
    layout.edges = [_CountedLink(e) for e in layout.edges]  # pyright: ignore[reportAttributeAccessIssue]
    real = imgui.ImVec2
    places = 0

    def counted_place(*args: float) -> imgui.ImVec2:
        nonlocal places
        places += 1
        return real(*args)

    def work() -> int:
        nonlocal places
        places = 0
        with monkeypatch.context() as counting:
            counting.setattr(imgui, "ImVec2", counted_place)
            canvas.frame()
        return places

    whole = work()
    assert _CountedLink.compared == 0
    # The same frame without the links and the group addresses that are far outside.
    y = {n.key: n.y for n in layout.nodes}
    middle = canvas.middle_y()
    top, bottom = middle - _HEIGHT, middle + _HEIGHT
    near = [
        e
        for e in layout.edges
        if not (max(y[e[0]], y[e[1]]) < top or min(y[e[0]], y[e[1]]) > bottom)
    ]
    ends = {key for link in near for key in link[:2]}
    boxes = [
        n
        for n in layout.nodes
        if n.column != 1 or top <= n.y <= bottom or n.key in ends
    ]
    left_out = len(layout.nodes) - len(boxes)
    assert len(layout.edges) - len(near) > 500
    assert left_out > 100
    layout.edges, layout.nodes = near, boxes
    # Each box costs one place, to find the one under the mouse, and nothing for drawing it.
    assert whole - work() == left_out
