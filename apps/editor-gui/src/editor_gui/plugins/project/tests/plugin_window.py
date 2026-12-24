"""A user at the Plugin Config tab of a device configured by a manufacturer's plug-in, with the
mouse and the keyboard, and what the project then keeps of the device."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import plugin_params_panel
from editor_gui.widgets.tests._tree_input import input_context
from editor_gui.widgets.tests.screen import Screen


class Dialog:
    """A file dialog the user leaves open until ``choose``."""

    def __init__(self, title: str) -> None:
        self.title = title
        self._chosen: Any = None
        self._done = False

    def choose(self, chosen: Any) -> None:
        """Choose files (or the one to save to); None: cancel."""
        self._chosen, self._done = chosen, True

    def ready(self, timeout: int = 0) -> bool:
        return self._done

    def kill(self) -> bool:
        return True

    def result(self) -> Any:
        return self._chosen


def links(project: ProjectService, node_id: int) -> list[tuple[str, str, bool]]:
    """(group object, group address, sending) of each link of the device."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    found: list[tuple[str, str, bool]] = []
    for co in device.com_objects:
        for link in project.get_links_for_com_object(co.db_id or 0):
            group = project.get_group_address(link.group_address_id)
            assert group is not None
            found.append((co.id, group.address, link.is_sending))
    return sorted(found)


def link_all(project: ProjectService, node_id: int, middle: int = 1) -> int:
    """Link each group object of the device to a group address of its own; how many."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    objects = sorted(device.com_objects, key=lambda co: co.id)
    for n, co in enumerate(objects, 1):
        assert co.db_id is not None
        group = project.create_group_address(f"3/{middle}/{n}", f"Group {n}")
        assert group is not None
        assert project.link_com_object_to_ga(co.db_id, group, is_sending=True)
    return len(objects)


def outcome(project: ProjectService, node_id: int) -> dict[str, Any]:
    """What the project keeps of the device: its plug-in data, group objects and links, and
    what the window shows of them."""
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    mapping = project.plugin_mapping(device)
    return {
        "data": {entry.name: bytes(entry.data or b"") for entry in device.binary_data},
        "shown": {
            p.ref_id: p.value
            for section in (project.plugin_sections(device, mapping) if mapping else [])
            for p in section.parameters
        },
        "objects": sorted((co.id, co.object_size) for co in device.com_objects),
        "links": links(project, node_id),
        "addresses": sorted(ga.address for ga in project.group_addresses),
    }


class Window:
    """The Plugin Config tab for the device ``node_id``, as ``plugin`` (a ``ProjectPlugin``)
    draws it."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, plugin: Any, node_id: int
    ) -> None:
        self.plugin, self.node_id = plugin, node_id
        self.project: ProjectService = plugin._api.project
        self.dialogs: list[Dialog] = []
        for name in ("open_file", "save_file", "select_folder"):
            monkeypatch.setattr(file_dialogs, name, self._dialog)
        self.screen = Screen(monkeypatch, self._draw)
        for name in ("input_text_with_hint", "input_text_multiline"):
            self.screen.record_item(monkeypatch, imgui, name)
        self.screen.record_item(monkeypatch, imgui, "selectable", "row:")
        self.screen.record_item(monkeypatch, plugin_params_panel, "combo", "combo:")
        self.screen._record_text(monkeypatch, "text_unformatted", 0)
        self.screen.frames(3)

    def _dialog(self, title: str, *args: Any, **kwargs: Any) -> Dialog:
        self.dialogs.append(Dialog(title))
        return self.dialogs[-1]

    def _draw(self) -> None:
        imgui.get_io().delta_time = 1 / 60
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.get_io().display_size)
        imgui.begin("Configuration")
        device = self.project.find_device_by_node_id(self.node_id)
        if device is not None:
            self.plugin._render_plugin_params_tab(device)
        imgui.end()

    @property
    def panel(self) -> Any:
        return self.plugin._plugin_params_panel

    @property
    def texts(self) -> list[str]:
        self.screen.frames(2)
        return list(self.screen.texts)

    @property
    def asks_about_links(self) -> bool:
        return S.SMARTTOUCH_REMOVES_LINKS in self.texts

    def show(self, section: str) -> None:
        """Select a section of the tree by its key."""
        self.panel._selected_section[self.node_id] = section
        self.screen.frames(2)

    def click(self, *labels: str) -> None:
        for label in labels:
            self.screen.click(label)

    def type(self, ref_id: str, text: str) -> None:
        """Replace the text of a field; it keeps the keyboard focus."""
        self.screen.click(f"##val_{ref_id}")
        if text:
            self.screen.type(text, replace=True)
            return
        self.key(imgui.Key.a, imgui.Key.mod_ctrl)
        self.key(imgui.Key.delete)

    def enter(self, ref_id: str, text: str) -> None:
        self.type(ref_id, text)
        self.key(imgui.Key.enter)

    def key(self, key: imgui.Key, *held: imgui.Key) -> None:
        io = imgui.get_io()
        for down in (True, False):
            for modifier in held:
                io.add_key_event(modifier, down)
            io.add_key_event(key, down)
            self.screen.frames(2)
        self.screen.frames(3)

    def choose(self, ref_id: str, entry: str) -> None:
        """Choose ``entry`` in the drop-down of a field."""
        self.screen.click(f"combo:##val_{ref_id}")
        self.screen.frames(3)
        self.screen.click(
            next(
                label
                for label in self.screen.rects
                if label.startswith("row:")
                and label.removeprefix("row:").partition("##")[0] == entry
            )
        )

    def answer(self, chosen: Path | list[Path] | None) -> None:
        """Answer the last file dialog."""
        if isinstance(chosen, list):
            self.dialogs[-1].choose([str(path) for path in chosen])
        else:
            self.dialogs[-1].choose(None if chosen is None else str(chosen))
        self.screen.frames(3)


@contextmanager
def window_open(
    monkeypatch: pytest.MonkeyPatch, plugin: Any, node_id: int
) -> Iterator[Window]:
    with input_context():
        imgui.get_io().display_size = imgui.ImVec2(1300, 1400)
        # Ctrl+A selects everything, also in a test on macOS.
        imgui.get_io().config_mac_osx_behaviors = False
        yield Window(monkeypatch, plugin, node_id)


def undone(
    project: ProjectService, node_id: int, change: Callable[[], object], steps: int = 1
) -> dict[str, Any]:
    """Make ``change``, which has to be ``steps`` undo steps that take back all of it; what
    the project kept of the device after it."""
    before, history = outcome(project, node_id), len(project.history())
    change()
    after = outcome(project, node_id)
    assert len(project.history()) == history + steps
    for _ in range(steps):
        assert project.undo()
    assert outcome(project, node_id) == before
    for _ in range(steps):
        assert project.redo()
    assert outcome(project, node_id) == after
    return after
