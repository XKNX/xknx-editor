"""The setting "Show the description of a device before its name": what the device rows of the
Topology and Buildings trees show with it on and off, and that nothing but the row takes the
description for the name."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import (
    add_dialog,
    name_focus,
    spaces,
    topology,
    tree_drag,
)
from editor_gui.plugins.project.ui.spaces import SpacesPanel
from editor_gui.plugins.project.ui.topology import Area, Line, TopologyPanel
from editor_gui.widgets import description
from editor_gui.widgets.tests._tree_input import TreeInput, input_context
from xknxeditor.app.device import Device, UnloadedDevice
from xknxeditor.app.plugins.project.service import BuildingsView
from xknxeditor.proj.core.service import (
    SpaceDeviceInfo,
    SpaceInfo,
    TradeDeviceInfo,
    TradeInfo,
)

from ._clicks import Clicks

_LONG = "Beside the window on the left, above the radiator and below the shelf"
_LINES = "Left\nBeside the door"
# A description, what the row shows before the name, and what is behind the icon.
_DESCRIPTIONS = [
    ("Window left", "1.1.5  Window left  Sensor", None),
    ("Window on the left side", "1.1.5  Window on the left side  Sensor", None),
    (_LONG, f"1.1.5  {_LONG[:59]}…  Sensor", _LONG),
    (_LINES, "1.1.5  Left  Sensor", _LINES),
    ("", "1.1.5  Sensor", None),
    ("  \n ", "1.1.5  Sensor", None),
    ("A ## B ### C", "1.1.5  A ## B ### C  Sensor", None),
]
_IDENT = re.compile("##(sp)?dev(t2)?7$")


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    with input_context():
        clipboard = [""]

        def set_text(_context: Any, text: str) -> None:
            clipboard[0] = text

        platform = imgui.get_platform_io()
        platform.platform_set_clipboard_text_fn = set_text
        platform.platform_get_clipboard_text_fn = lambda _context: clipboard[0]
        yield


class _Shown:
    """The device rows drawn (their labels, ids and places), what follows them, and the texts of
    questions and of what is dragged. All nodes of the trees are open."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.labels: list[str] = []
        self.ids: set[int] = set()
        self.heights: set[float] = set()
        self.place = (0.0, 0.0)
        self.inline: list[str] = []
        self.icons: list[str] = []
        self.said: list[str] = []
        real_icon = description.description_icon

        def watch(module: Any, name: str) -> None:
            real = getattr(module, name)

            def row(label: str, *args: Any) -> Any:
                if name == "tree_node":
                    imgui.set_next_item_open(True)
                result = real(label, *args)
                if _IDENT.search(label):
                    self.labels.append(label)
                    self.ids.add(imgui.get_item_id())
                    self.heights.add(imgui.get_item_rect_size().y)
                    low, window = imgui.get_item_rect_min(), imgui.get_window_pos()
                    self.place = (low.x - window.x + 40, low.y - window.y + 8)
                return result

            monkeypatch.setattr(module, name, row)

        def record(name: str, into: list[str]) -> None:
            real = getattr(imgui, name)

            def said(text: str) -> None:
                into.append(text)
                real(text)

            monkeypatch.setattr(imgui, name, said)

        def icon(text: str, **kwargs: Any) -> bool:
            self.icons.append(text)
            return real_icon(text, **kwargs)

        watch(topology, "tree_node")
        watch(spaces, "tree_node")
        watch(spaces, "row_selectable")
        record("text_disabled", self.inline)
        record("text_wrapped", self.said)
        record("text_unformatted", self.said)
        monkeypatch.setattr(description, "description_icon", icon)

    def after_the_name(self) -> set[str]:
        """The descriptions shown in the row after its label (not the note in a tree without
        building parts)."""
        return set(self.inline) - {S.SPACES_EMPTY}

    def texts(self) -> set[str]:
        """What the rows show: imgui ends a label at "##"."""
        return {
            label.split("##", 1)[0].replace("\u2060", "").rstrip()
            for label in self.labels
        }

    def clear(self) -> None:
        for seen in (self.labels, self.ids, self.heights, self.inline, self.icons):
            seen.clear()


class _Tree:
    """The tree ``where`` with one device, whose row is clicked and typed on as by a user."""

    def __init__(self, where: str, device: Any, first: Callable[[], bool]) -> None:
        self.selected: list[int] = []
        self.deleted: list[int] = []
        self.first = first
        in_topology = where.startswith("topology")
        panel = (
            self._topology(device) if in_topology else self._buildings(where, device)
        )
        self.input = TreeInput(
            panel.render, "topology_tree" if in_topology else "spaces_tree"
        )

    def _topology(self, device: Device | UnloadedDevice) -> TopologyPanel:
        loaded = [device] if isinstance(device, Device) else []
        unloaded = [device] if isinstance(device, UnloadedDevice) else []
        return TopologyPanel(
            get_devices=lambda: loaded,
            get_unloaded_devices=lambda: unloaded,
            get_areas=lambda: [Area(1, 1, "House")],
            get_lines=lambda _a: [
                Line(3, 1, 0, "", main_segment_id=30),
                Line(1, 1, 1, "Office", main_segment_id=10),
            ],
            on_select_device=lambda d: self.selected.append(d.node_id),
            on_select_devices=lambda d, _ids: self.selected.append(d.node_id),
            get_selected_node_ids=lambda: set(self.selected),
            on_move_device=lambda *_a: None,
            on_create_area=lambda *_a: None,
            on_remove_area=lambda _a: None,
            on_create_line=lambda *_a: None,
            on_remove_line=lambda _l: None,
            on_delete_device=lambda d: self.deleted.append(d.node_id),
            get_device_segments=lambda: {7: 10},
            description_first=self.first,
        )

    def _buildings(self, where: str, device: SpaceDeviceInfo) -> SpacesPanel:
        view = {
            "room": BuildingsView(
                [SpaceInfo(1, "Kitchen", "Room", "", "", "", [], [device], [])]
            ),
            "trade": BuildingsView(
                trades=[TradeInfo(2, "Light", "", "", [], [TradeDeviceInfo(1, device)])]
            ),
            "without a room": BuildingsView(unassigned=[device]),
        }[where]
        return SpacesPanel(
            lambda: view,
            self.selected.append,
            on_set_device_space=lambda _d, _s: None,
            get_selected_node_id=lambda: self.selected[-1] if self.selected else None,
            get_space_devices=lambda: [device],
            on_delete_device=self.deleted.append,
            description_first=self.first,
        )


def _device(where: str, text: str, address: str = "1.1.5") -> Any:
    if where == "topology":
        return Device(7, "Sensor", None, address, description=text)
    if where == "topology without product data":
        return UnloadedDevice(7, "Sensor", "Product", address, None, text)
    return SpaceDeviceInfo(7, "Sensor", address, text, "Product", "Hardware", "Maker")


_PLACES = [
    "topology",
    "topology without product data",
    "room",
    "trade",
    "without a room",
]


@pytest.mark.parametrize("where", _PLACES)
@pytest.mark.parametrize(("text", "row", "icon"), _DESCRIPTIONS)
def test_a_device_row_shows_the_description_before_the_name(
    monkeypatch: pytest.MonkeyPatch, where: str, text: str, row: str, icon: str | None
) -> None:
    on = [False]
    shown = _Shown(monkeypatch)
    tree = _Tree(where, _device(where, text), lambda: on[0])
    # Off: the label and what follows it as without the setting.
    assert shown.texts() == {"1.1.5  Sensor"}
    assert all(re.match("1.1.5  Sensor##(sp)?dev", label) for label in shown.labels)
    behind_icon = len(text) > 20 or bool(text.strip() and "\n" in text)
    assert set(shown.icons) == ({text} if behind_icon else set())
    assert shown.after_the_name() == (
        {text.strip()} - {""} if not behind_icon else set()
    )
    heights = set(shown.heights)
    # On, at once.
    on[0] = True
    shown.clear()
    tree.input.frames(2)
    assert shown.texts() == {row}
    assert shown.after_the_name() == set()
    assert set(shown.icons) == ({icon} if icon else set())
    # One line high, as the rows out of view take their room by it.
    assert shown.heights == heights
    # The id of the row does not depend on the description.
    ids = set(shown.ids)
    shown.clear()
    _Tree(where, _device(where, "Another"), lambda: True)
    assert len(ids) == 1
    assert shown.ids == ids


@pytest.mark.parametrize("where", ["room", "without a room"])
def test_a_device_without_a_number_shows_its_line_first(
    monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    shown = _Shown(monkeypatch)
    _Tree(where, _device(where, "Left", ""), lambda: True)
    assert shown.texts() == {"Left  Sensor"}


def test_a_device_without_a_number_shows_its_line_first_in_topology(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown = _Shown(monkeypatch)
    _Tree("topology", _device("topology", "Left", ""), lambda: True)
    assert shown.texts() == {"1.1.-  Left  Sensor"}


@pytest.mark.parametrize("where", _PLACES)
def test_the_description_is_not_taken_for_the_name(
    monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    clicks = Clicks(monkeypatch, topology, spaces, add_dialog)
    shown = _Shown(monkeypatch)
    tree = _Tree(where, _device(where, "Left ## side"), lambda: True)
    menu = {"trade": "##spdev_ctx_t27"}.get(
        where, "##dev_ctx_7" if where.startswith("topology") else "##spdev_ctx_7"
    )

    def choose(item: str) -> str:
        imgui.set_clipboard_text("")
        clicks.context = menu
        clicks.items.add(item)
        tree.input.frames(3)
        assert not clicks.items
        return imgui.get_clipboard_text()

    assert choose(S.CONTEXT_COPY_NAME) == "Sensor"
    # A trade and the devices without a room have no path to copy.
    if where not in ("trade", "without a room"):
        path = choose(S.CONTEXT_COPY_PATH)
        assert path.split("/")[-1] == "Sensor"
        assert "Left" not in path
    # The question before deleting.
    shown.said.clear()
    choose(S.CONTEXT_DELETE)
    assert any("1.1.5  Sensor" in text for text in shown.said)
    assert not any("Left" in text for text in shown.said)
    clicks.button = S.CONTEXT_DELETE
    tree.input.frames(3)
    assert tree.deleted == [7]


@pytest.mark.parametrize("where", [p for p in _PLACES if "product data" not in p])
def test_a_described_row_is_selected_dragged_and_renamed(
    monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    shown = _Shown(monkeypatch)
    tree = _Tree(where, _device(where, "Left ## side"), lambda: True)
    x, y = shown.place
    tree.input.click(x, y)
    assert set(tree.selected) == {7}
    # F2 asks for the name in the details, whose field holds the name alone.
    name_focus.take_tab_request()
    tree.input.key(imgui.Key.f2)
    assert name_focus.take_tab_request()
    shown.said.clear()
    tree.input.move(x, y)
    tree.input.button(True)
    tree.input.move(x + 20, y + 5)
    tree.input.frames(2)
    dragged = tree_drag.dragging()
    assert dragged is not None
    assert (dragged.kind, dragged.ids) == ("device", (7,))
    assert any("Sensor" in text for text in shown.said)
    assert not any("Left" in text for text in shown.said)
    tree.input.button(False)


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("where", ["topology", "topology without product data"])
@pytest.mark.parametrize(
    ("address", "end"), [("1.1.5", "1.1.5  Product"), ("", "1.1.-  Product")]
)
def test_the_path_of_a_device_without_a_name_ends_in_what_its_row_shows(
    monkeypatch: pytest.MonkeyPatch, where: str, address: str, end: str, first: bool
) -> None:
    clicks = Clicks(monkeypatch, topology, add_dialog)
    device = (
        Device(7, "", None, address, product_name="Product", description="Left")
        if where == "topology"
        else UnloadedDevice(7, "", "Product", address, None, "Left")
    )
    shown = _Shown(monkeypatch)
    tree = _Tree(where, device, lambda: first)
    assert shown.texts() == {end.replace("  ", "  Left  ") if first else end}
    imgui.set_clipboard_text("")
    clicks.context = "##dev_ctx_7"
    clicks.items.add(S.CONTEXT_COPY_PATH)
    tree.input.frames(3)
    assert not clicks.items
    # Without the id of the row, and without the description also when the row shows it.
    assert imgui.get_clipboard_text() == f"House/Office/{end}"
