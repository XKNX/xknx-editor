"""A user at the SmartTouch panel of the Plugin Config tab, with the mouse and the keyboard, on a
synthetic panel whose switch controls and system settings have group objects."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.test_smarttouch import (
    blob,
    current,
    stored_values,
    values,
)
from editor_gui.plugins.project.tests.test_smarttouch_toolbar import (
    APP_OBJECT,
    objects_xml,
)
from editor_gui.plugins.project.ui import smarttouch as ui
from editor_gui.plugins.project.ui.smarttouch import SmartTouchPanel
from editor_gui.widgets.tests._tree_input import input_context
from editor_gui.widgets.tests.screen import Screen
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.vendor.smarttouch import ROOT

# The ids :func:`furnish` gives.
LIGHT, SCENE, WIDE = 1011, 1012, 10211
PAGE, KITCHEN_PAGE = 10100, 10200
GROUND, KITCHEN, GATE = 3001, 10000, 5100


def window_app() -> Application:
    """The application with group objects; the one of the settings is there only while the clock
    (``CLOCK``) is on."""
    xml = objects_xml()
    clock = clock_ref()
    shown = f'<ComObjectRefRef RefId="{APP_OBJECT}" />'
    assert xml.count(shown) == 1
    xml = xml.replace(
        shown, f'<choose ParamRefId="{clock}"><when test="1">{shown}</when></choose>'
    )
    return parse_application_xml(xml.encode(), "M-0007")[0]


def clock_ref() -> str:
    """The parameter of the clock in the system settings."""
    block = objects_xml().split('Text="Settings 4400"')[1]
    found = re.search(r'<ParameterRefRef RefId="([^"]+)"', block)
    assert found is not None
    return found[1]


def furnish(project: ProjectService, node_id: int) -> None:
    """Two start pages, a floor with a kitchen, a room, controls, a logic function and a
    favourite control."""
    project.smarttouch_add_main_homepage(node_id)
    assert project.smarttouch_add_control(node_id, ROOT, 1, 0, "Light") == LIGHT
    assert project.smarttouch_add_control(node_id, ROOT, 9, 3, "Evening") == SCENE
    assert project.smarttouch_add_page(node_id, name="Second") == PAGE
    assert project.smarttouch_add_floor(node_id, "Ground") == GROUND
    assert project.smarttouch_add_room(node_id, GROUND, "Kitchen") == KITCHEN
    assert project.smarttouch_add_control(node_id, KITCHEN_PAGE, 1, 5, "Hob") == WIDE
    assert project.smarttouch_add_logic_function(node_id, "Gate") == GATE
    assert project.smarttouch_add_favourite(node_id, LIGHT, "Mine") == 1
    project.smarttouch_set_parameter(node_id, clock_ref(), "1")


def link_all(project: ProjectService, node_id: int, middle: int = 0) -> int:
    """Link each group object of the device to a group address of its own; how many."""
    objects = sorted(current(project, node_id).com_objects, key=lambda co: co.id)
    for n, co in enumerate(objects, 1):
        assert co.db_id is not None
        group = project.create_group_address(f"1/{middle}/{n}", f"Group {n}")
        assert group is not None
        assert project.link_com_object_to_ga(co.db_id, group, is_sending=True)
    return len(objects)


def links(project: ProjectService, node_id: int) -> list[tuple[str, str, bool]]:
    """(group object, group address, sending) of each link of the device."""
    found: list[tuple[str, str, bool]] = []
    for co in current(project, node_id).com_objects:
        assert co.db_id is not None
        for link in project.get_links_for_com_object(co.db_id):
            group = project.get_group_address(link.group_address_id)
            assert group is not None
            found.append((co.id, group.address, link.is_sending))
    return sorted(found)


def outcome(project: ProjectService, node_id: int) -> dict[str, Any]:
    """Everything the project keeps of the panel, as shown and as stored."""
    return {
        "values": values(project, node_id),
        "stored": stored_values(project, node_id),
        "navigation": blob(project, node_id),
        "panel": project.smarttouch(node_id),
        "objects": sorted(co.id for co in current(project, node_id).com_objects),
        "links": links(project, node_id),
    }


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
