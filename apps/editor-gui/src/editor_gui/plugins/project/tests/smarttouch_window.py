"""A user at the SmartTouch panel of the Plugin Config tab, with the mouse and the keyboard, on a
synthetic panel whose switch controls and system settings have group objects."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import smarttouch as ui
from editor_gui.plugins.project.ui.smarttouch import SmartTouchPanel
from editor_gui.widgets.tests._tree_input import input_context
from editor_gui.widgets.tests.screen import Screen
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.smarttouch_support import (
    current,
)

# The ids :func:`furnish` gives.


class Window:
    """The panel's window for the device ``node_id``. Rows and menu entries are found by the
    start (``row``) or the whole (``menu``) of their label, the others by their label."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, project: ProjectService, node_id: int
    ) -> None:
        self.project, self.node_id = project, node_id
        self.panel = SmartTouchPanel()
        self.screen = Screen(monkeypatch, self._draw)
        for name in ("invisible_button", "arrow_button", "checkbox", "radio_button"):
            self.screen.record_item(monkeypatch, imgui, name)
        self.screen.record_item(monkeypatch, imgui, "selectable", "row:")
        self.screen.record_item(monkeypatch, imgui, "menu_item", "menu:")
        self.screen.record_item(monkeypatch, ui, "tree_node", "row:")
        self.screen.record_item(monkeypatch, ui, "combo", "combo:")
        self.screen.frames(3)

    def _draw(self) -> None:
        imgui.get_io().delta_time = 1 / 60
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.get_io().display_size)
        imgui.begin("Configuration")
        self.panel.render(current(self.project, self.node_id), self.project)
        imgui.end()

    @property
    def state(self) -> Any:
        return self.panel._states[self.node_id]

    @property
    def message(self) -> str:
        """What the window says about the last change."""
        self.screen.frames(2)
        return self.state.error

    @property
    def dialogs(self) -> int:
        self.screen.frames(3)
        return len(imgui.get_current_context().open_popup_stack)

    def click(self, *labels: str) -> None:
        for label in labels:
            self.screen.click(label)

    def _row(self, item: str) -> str:
        self.screen.frames(3)
        return next(
            label
            for label in self.screen.rects
            if label.startswith("row:") and label.endswith(f"###{item}")
        )

    def select(self, *items: str) -> None:
        """Click the row of an item, by its id in the tree (e.g. ``item1000``, ``room10000``)."""
        for item in items:
            self.screen.click(self._row(item))

    def menu(self, item: str, *entries: str) -> None:
        """Choose ``entries`` in the context menu of an item, opened anew for each."""
        for entry in entries:
            self.screen._point_at(self._row(item))
            for down in (True, False):
                imgui.get_io().add_mouse_button_event(1, down)
                self.screen.frames(2)
            self.screen.click(f"menu:{entry}")

    def add(self, label: str, key: str = "") -> None:
        """Click a row of the tree that adds something."""
        self.screen.click(f"row:{label}##add{key}")

    def choose(self, combo: str, entry: str) -> None:
        self.screen.click(f"combo:{combo}")
        self.screen.frames(3)
        self.screen.click(
            next(
                label
                for label in self.screen.rects
                if label.startswith("row:")
                and label.removeprefix("row:").partition("##")[0] == entry
            )
        )

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.screen.frames(2)
        self.screen.frames(3)

    def rename(self, name: str) -> None:
        """Type ``name`` into the name dialog and press Enter."""
        self.screen.type(name, replace=True)
        self.key(imgui.Key.enter)

    def accept_links(self) -> None:
        """Confirm the question about the links a change removes."""
        self.screen.frames(4)
        assert S.SMARTTOUCH_REMOVES_LINKS in self.screen.texts
        self.screen.click(S.DALI_CONTINUE)


@contextmanager
def window_open(
    monkeypatch: pytest.MonkeyPatch, project: ProjectService, node_id: int
) -> Iterator[Window]:
    with input_context():
        # High enough for the whole tree and the parameters.
        imgui.get_io().display_size = imgui.ImVec2(1300, 1800)
        yield Window(monkeypatch, project, node_id)
