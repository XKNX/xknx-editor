"""A user at the panels of the project plugin (Topology, Buildings, Group Addresses, Tools): real mouse and
keyboard input on the panels of a real :class:`ProjectPlugin` with a small project, so that what a
click, a drag, a menu or a key does is what it does in the editor.

Rows, menu items and buttons are named by their label or its end (``"##line_4"``); a test asks the
project what became of its elements.
"""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.ui import name_focus, paste_special
from editor_gui.widgets.tests._tree_input import (
    LEFT,
    RIGHT,
    TreeInput,
    input_context,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.medium import MEDIUM_TP

from .device_config_copy_paste_support import _add, _fixture

KEY = imgui.Key
CTRL = KEY.mod_ctrl
SHIFT = KEY.mod_shift

# How many frames a dialog takes at most until it shows and takes clicks.
_DIALOG_FRAMES = 12

_AREAS = {
    "topology": ("_topology_panel", "topology_tree"),
    "buildings": ("_spaces_panel", "spaces_tree"),
    "group addresses": ("_group_addresses_panel", "ga_tree"),
    "editor": ("_configure_panel", "group_objects"),
    "tools": ("_tools_panel", "tools"),
}


def build_project(folder: Path) -> None:
    """The project ``p.xknx`` and its catalog in ``folder``:

    - 1.1 with Alpha, Beta and Gamma; 1.2 Garage with Delta and Echo, and Foxtrot on its
      segment Annex; area 2; Golf on no line
    - a building with the floors Ground (Kitchen with Alpha and the function Light, Hall with
      Beta) and Upper; the trades Lighting (Alpha) and Heating
    - the group addresses 1/1/1 One (linked with Light), 1/1/2 Two, 1/2/1 Three, 2/1/1 Four
    """
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    project.new(folder / "p.xknx")
    names = ("Alpha", "Beta", "Gamma", "Delta", "Echo", "Foxtrot", "Golf")
    ids = {name: _add(project, catalog, name) for name in names}
    area = next(a.id for a in project.get_areas() if a.area_number == 1)
    garage = project.create_line(area, 2, "Garage", MEDIUM_TP)
    assert garage is not None
    main = next(ln.main_segment_id for ln in project.get_lines(area) if ln.id == garage)
    annex = project.add_segment(garage, "Annex", MEDIUM_TP)
    assert main is not None and annex is not None
    for name in ("Delta", "Echo"):
        project.move_device_to_segment(ids[name], main)
    project.move_device_to_segment(ids["Foxtrot"], annex)
    project.unlink_device(ids["Golf"])
    project.create_area(2, "Second", MEDIUM_TP)
    building = project.get_space_tree()[0].id
    ground = project.create_space(building, "Floor", "Ground")
    project.create_space(building, "Floor", "Upper")
    kitchen = project.create_space(ground, "Room", "Kitchen")
    hall = project.create_space(ground, "Room", "Hall")
    assert kitchen is not None and hall is not None
    project.set_device_space(ids["Alpha"], kitchen)
    project.set_device_space(ids["Beta"], hall)
    light = project.create_function(kitchen, "FT-1", "Light")
    lighting = project.create_trade(None, "Lighting")
    project.create_trade(None, "Heating")
    assert light is not None and lighting is not None
    project.add_trade_device(lighting, ids["Alpha"])
    addresses = [
        project.create_group_address(address, name)
        for address, name in (
            ("1/1/1", "One"),
            ("1/1/2", "Two"),
            ("1/2/1", "Three"),
            ("2/1/1", "Four"),
        )
    ]
    assert addresses[0] is not None
    project.add_function_group_address(light, addresses[0])
    project.close()


class TreeUser(TreeInput):
    """The user at the ``trees`` (keys of ``_AREAS``), side by side in one window."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, files: Path, folder: Path, *trees: str
    ) -> None:
        for name in ("p.xknx", "c.xknxcatalog"):
            shutil.copy(files / name, folder / name)
        log = LogService()
        catalog = CatalogService(folder / "c.xknxcatalog")
        self.project = ProjectService(catalog)
        self.project.set_logger(Logger(log, "project"))
        self.told: list[str] = []
        api = PluginAPI(
            API_VERSION,
            self.project,
            catalog,
            ConnectionService(),
            log,
            warn=self.told.append,
        )
        api.operations = OperationsService(api)
        self.plugin: Any = ProjectPlugin(api)
        self.project.open(folder / "p.xknx")
        self._trees = trees
        # On a Mac Ctrl+click is a right click: the same input on every system.
        imgui.get_io().config_mac_osx_behaviors = False
        # What the last frame drew: where, and whether it can be clicked.
        self.drawn: dict[str, tuple[imgui.ImVec2, imgui.ImVec2]] = {}
        self.enabled: dict[str, bool] = {}
        self.texts: list[str] = []
        self.selected: set[str] = set()
        # Whether the last drag showed the not-allowed pointer over the place it ended.
        self.refused = False
        self._record(monkeypatch)
        super().__init__(self._render_trees, _AREAS[trees[0]][1])

    def panel(self, tree: str) -> Any:
        return getattr(self.plugin, _AREAS[tree][0])

    def _render_trees(self) -> None:
        self.drawn.clear()
        self.enabled.clear()
        self.texts.clear()
        self.selected.clear()
        height = imgui.get_content_region_avail().y / len(self._trees)
        for tree in self._trees:
            imgui.begin_child(f"##{tree}", imgui.ImVec2(0, height - 5))
            self.panel(tree).render()
            imgui.end_child()
        self.plugin._parameter_reset_dialog.render()

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def record(name: str, enabled_at: int | None = None) -> None:
            real: Any = getattr(imgui, name)

            def item(label: str, *args: Any, **kwargs: Any) -> Any:
                result = real(label, *args, **kwargs)
                # In an open submenu the last item is one of the submenu.
                if name != "begin_menu" or not result:
                    low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
                    self.drawn[label] = (low, high)
                self.enabled[label] = (
                    enabled_at is None or len(args) <= enabled_at or args[enabled_at]
                )
                marked = (
                    args and args[0] & imgui.TreeNodeFlags_.selected
                    if name == "tree_node_ex"
                    else name == "selectable" and args and args[0]
                )
                if marked:
                    self.selected.add(label)
                return result

            monkeypatch.setattr(imgui, name, item)

        for name in (
            "tree_node_ex",
            "selectable",
            "button",
            "checkbox",
            "radio_button",
            "input_int",
            "input_text",
        ):
            record(name)
        record("begin_menu", 0)
        record("menu_item", 2)
        real_text = imgui.text_wrapped

        def text_wrapped(text: str) -> None:
            self.texts.append(text)
            real_text(text)

        monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)

    # -- finding -----------------------------------------------------------------------------

    def label(self, name: str) -> str:
        """The one label drawn that is ``name``, ends with it or holds it as a word."""
        for matches in (
            [label for label in self.drawn if label == name],
            [label for label in self.drawn if label.endswith(name)],
            [label for label in self.drawn if name in label.split("##")[0].split()],
        ):
            if matches:
                assert len(matches) == 1, matches
                return matches[0]
        raise AssertionError(f"{name} is not drawn: {list(self.drawn)}")

    def shows(self, name: str) -> bool:
        return any(name in label.split("##")[0].split() for label in self.drawn)

    def marked(self) -> set[str]:
        """The last word of every row shown as selected."""
        return {label.split("##")[0].split()[-1] for label in self.selected}

    def _to(self, name: str) -> None:
        # Where it is now: the project may have changed since the last frame.
        self.frames()
        low, high = self.drawn[self.label(name)]
        # Right of a node's arrow.
        x = min(low.x + 50, (low.x + high.x) / 2)
        imgui.get_io().add_mouse_pos_event(x, (low.y + high.y) / 2)
        self.frames(2)

    # -- doing -------------------------------------------------------------------------------

    def _held(self, held: tuple[imgui.Key, ...], down: bool) -> None:
        for key in held:
            imgui.get_io().add_key_event(key, down)
        self.frames()

    def press(self, name: str, *held: imgui.Key, button: int = LEFT) -> None:
        """Click the row, menu item or button ``name`` with the keys ``held`` down."""
        self._to(name)
        self._held(held, True)
        self.button(True, button)
        self.button(False, button)
        self._held(held, False)
        # Not a double click with the next one.
        self.frames(25)

    def mark(self, *names: str) -> None:
        """Mark the rows ``names`` with Ctrl held."""
        for index, name in enumerate(names):
            self.press(name, *((CTRL,) if index else ()))

    def arrow(self, name: str) -> None:
        """Open or close the node ``name`` by its arrow."""
        self.frames()
        low, high = self.drawn[self.label(name)]
        imgui.get_io().add_mouse_pos_event(low.x + 9, (low.y + high.y) / 2)
        self.frames(2)
        self.button(True)
        self.button(False)
        self.frames(25)

    def menu(self, name: str, *path: str) -> None:
        """Choose ``path`` (its submenus, then the item) in the context menu of ``name``."""
        self.press(name, button=RIGHT)
        for item in path:
            self.press(item)
        self.frames(_DIALOG_FRAMES)

    def type(self, name: str, text: str) -> None:
        """Type ``text`` in place of what the field ``name`` holds, and press Enter."""
        self.press(name)
        self.key(KEY.a, CTRL)
        imgui.get_io().add_input_characters_utf8(text)
        self.frames(2)
        self.key(KEY.enter)

    def hit(self, key: imgui.Key, *held: imgui.Key) -> None:
        """Press ``key``, and wait for the dialog it may open."""
        self.key(key, *held)
        self.frames(_DIALOG_FRAMES)

    def drag(
        self,
        name: str,
        to: str | None,
        *held: imgui.Key,
        meanwhile: Callable[[], None] | None = None,
    ) -> None:
        """Drag the row ``name`` onto the row ``to`` (None: out of the window). ``meanwhile``
        happens elsewhere while it is over that row."""
        self._to(name)
        self.button(True)
        self._held(held, True)
        pos = imgui.get_io().mouse_pos
        imgui.get_io().add_mouse_pos_event(pos.x + 12, pos.y + 4)
        self.frames(2)
        if to is None:
            imgui.get_io().add_mouse_pos_event(990, 790)
            self.frames(2)
        else:
            self._to(to)
            if meanwhile is not None:
                meanwhile()
                # The row may be in another place then.
                self._to(to)
        self.refused = imgui.get_mouse_cursor() == imgui.MouseCursor_.not_allowed
        self.button(False)
        self._held(held, False)
        self.frames(_DIALOG_FRAMES)

    def filter(self, tree: str, text: str) -> None:
        self.panel(tree)._filter_text = text
        self.frames(3)

    def frames_while_busy(self, count: int = 5) -> None:
        """Draw frames while another thread holds the project, as the online catalog does when it
        stores a product."""
        held, done = threading.Event(), threading.Event()

        def store() -> None:
            with self.project.io_lock:
                held.set()
                done.wait(60)

        thread = threading.Thread(target=store)
        thread.start()
        try:
            assert held.wait(60)
            assert self.project.devices == []
            self.frames(count)
        finally:
            done.set()
            thread.join()
        self.frames(2)

    # -- the project -------------------------------------------------------------------------

    def id(self, name: str) -> int:
        """The id of the device ``name``."""
        return next(d.node_id for d in self.project.devices if d.name == name)

    def devices(self) -> dict[str, str]:
        """Every device's place: "1.2.3", with "/" and its segment when on a sub-segment."""
        segments = {
            segment.id: segment.name
            for area in self.project.get_areas()
            for line in self.project.get_lines(area.id)
            for segment in line.segments
        }
        placed = self.project.device_segments()
        return {
            d.name
            + "'" * sum(o.name == d.name for o in self.project.devices[:index]): (
                d.individual_address or "-"
            )
            + (f"/{name}" if (name := segments.get(placed.get(d.node_id, -1))) else "")
            for index, d in enumerate(self.project.devices)
        }

    def topology(self) -> list[tuple[str, list[str]]]:
        """The areas and lines, each line with its sub-segments."""
        return [
            (
                f"{area.area_number}.{line.line_number} {line.name}".strip(),
                [segment.name for segment in line.segments],
            )
            for area in self.project.get_areas()
            for line in self.project.get_lines(area.id)
        ]

    def buildings(self) -> list[Any]:
        """The building parts: name, devices, functions, parts in them."""

        def walk(spaces: list[Any]) -> list[Any]:
            return [
                (
                    s.name,
                    [d.name for d in s.devices],
                    [f.name for f in s.functions],
                    walk(s.children),
                )
                for s in spaces
            ]

        return walk(self.project.get_space_tree())[0][3]

    def trades(self) -> list[Any]:
        def walk(trades: list[Any]) -> list[Any]:
            return [
                (t.name, [d.device.name for d in t.devices], walk(t.children))
                for t in trades
            ]

        return walk(self.project.get_trade_tree())

    def groups(self) -> list[str]:
        """Every group and group address in tree order."""

        def walk(nodes: list[Any]) -> list[str]:
            return [
                text
                for node in nodes
                for text in (
                    f"{node.address} {node.name}".strip(),
                    *walk(node.children),
                    *(f"{ga.text} {ga.name}" for ga in node.group_addresses),
                )
            ]

        return walk(self.project.get_group_range_tree())

    def state(self) -> tuple[Any, ...]:
        return (
            self.devices(),
            self.topology(),
            self.buildings(),
            self.trades(),
            self.groups(),
        )

    def steps(self) -> int:
        return len(self.project.history())


@contextmanager
def tree_user(
    monkeypatch: pytest.MonkeyPatch, files: Path, folder: Path, *trees: str
) -> Iterator[TreeUser]:
    """A user of the project :func:`build_project` made in ``files``, copied to ``folder``."""
    paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
    name_focus._Pending.tab = False  # pyright: ignore[reportPrivateUsage]
    with input_context():
        user = TreeUser(monkeypatch, files, folder, *trees)
        try:
            yield user
        finally:
            user.project.close()
            paste_special._Clipboard.copied = None  # pyright: ignore[reportPrivateUsage]
