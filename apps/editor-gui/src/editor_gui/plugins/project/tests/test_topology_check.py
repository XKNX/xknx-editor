"""Tools > Topology Check names what Project Health finds about individual addresses."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.health.tests.editor_support import Editor, editor
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from xknxeditor.app.device import device_label
from xknxeditor.app.plugins.health.messages import S as H
from xknxeditor.app.plugins.health.service import (
    CHECK_COUPLER_WITHOUT_FILTER_TABLE,
    CHECK_DUPLICATE_ADDRESS,
    CHECK_INVALID_ADDRESS,
    CHECK_NO_ADDRESS,
    CHECKS,
    Finding,
    HealthService,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests._couplers import segment_of
from xknxeditor.proj.core.medium import MEDIUM_TP

# pyright: reportPrivateUsage=false

__all__ = ["editor"]

_ADDRESS_CHECKS = {CHECK_NO_ADDRESS, CHECK_INVALID_ADDRESS, CHECK_DUPLICATE_ADDRESS}


class Tab:
    """The tab as the project plugin makes it, on the health service of the Health panel."""

    def __init__(self, editor: Editor, monkeypatch: pytest.MonkeyPatch) -> None:
        self.editor = editor
        self.plugin: Any = ProjectPlugin(editor.ctx.api, health=editor.health)
        self.colored: list[str] = []
        self.loading: list[str] = []
        text_colored = imgui.text_colored

        def record_colored(color: Any, text: str) -> None:
            text_colored(color, text)
            self.colored.append(text)

        def record_loading(_id: str, text: str) -> None:
            self.loading.append(text)

        monkeypatch.setattr(imgui, "text_colored", record_colored)
        monkeypatch.setattr(tools, "loading", record_loading)

    def frame(self) -> None:
        for kept in (self.colored, self.loading, self.editor.disabled):
            kept.clear()
        self.editor.rows.clear()
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Tools")
        self.plugin._tools_panel._render_topology_tab()
        imgui.end()
        imgui.end_frame()

    def shown(self) -> list[str]:
        self.frame()
        return [text for text, at in self.editor.rows.items() for _ in at]

    @property
    def says_nothing_found(self) -> bool:
        return S.TOOLS_TOPOLOGY_OK in self.colored

    def click(self, message: str, nth: int = 0) -> None:
        """Click the row ``message``, the ``nth`` of those with this text."""
        self.frame()
        at = self.editor.rows[message][nth]
        io = imgui.get_io()
        io.add_mouse_pos_event(at.x + 6, at.y + 4)
        self.frame()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frame()


@pytest.fixture
def tab(editor: Editor, monkeypatch: pytest.MonkeyPatch) -> Tab:
    return Tab(editor, monkeypatch)


def _in_health(editor: Editor) -> list[Finding]:
    return [f for f in editor.health.findings() if f.check in _ADDRESS_CHECKS]


def _unknown(editor: Editor) -> int:
    """A device without product data and without an address."""
    node = editor.project.add_device("P-1", "HP-1", "Unknown", None, no_address=True)
    assert node is not None
    return node


def _without_product_data(editor: Editor) -> list[int]:
    known = editor.add("sensor", 5)
    unknown = editor.project.add_device(
        "P-1",
        "HP-1",
        "Unknown",
        None,
        segment_id=segment_of(editor.project, 1, 1),
        address=6,
    )
    assert unknown is not None
    editor.set_number(unknown, 5)
    assert [d.node_id for d in editor.project.unloaded_devices] == [unknown]
    return [known, unknown]


def _no_address_or_product_data(editor: Editor) -> list[int]:
    return [_unknown(editor)]


def _tunnel(editor: Editor) -> list[int]:
    device, interface = editor.add("sensor", 5), editor.interface(10, 200)
    editor.set_tunnel(interface, 1, 5)
    return [device, interface]


def _two_devices(editor: Editor) -> list[int]:
    nodes = [editor.add("sensor", 5), editor.add("sensor", 6)]
    editor.set_number(nodes[1], 5)
    return nodes


def _parked(editor: Editor) -> list[int]:
    node = editor.add("sensor", 5)
    editor.project.park_device(node)
    return [node]


def _invalid(editor: Editor) -> list[int]:
    node = editor.add("sensor", 5)
    editor.set_number(node, 256)
    return [node]


def _power_supply(editor: Editor) -> list[int]:
    product = next(p for p in editor.catalog.get_products() if p.name == "sensor")
    with sqlite3.connect(editor.folder / "catalog.xknxcatalog") as db:
        db.execute(
            "UPDATE hardware_programs SET application_id = NULL WHERE id = ?",
            (product.hardware2program_ref_id,),
        )
    node = editor.project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Power supply",
        None,
        no_address=True,
    )
    assert node is not None and not editor.device(node).has_application
    return []


@pytest.mark.parametrize(
    "case",
    [
        _without_product_data,
        _no_address_or_product_data,
        _tunnel,
        _two_devices,
        _parked,
        _invalid,
        _power_supply,
    ],
)
@pytest.mark.parametrize("hidden", [False, True])
def test_the_tab_names_what_health_names(
    editor: Editor, tab: Tab, case: Callable[[Editor], list[int]], hidden: bool
) -> None:
    nodes = case(editor)
    if hidden:
        editor.health.set_checks_hidden(CHECKS, True)
    findings = _in_health(editor)
    assert sorted(f.device_node_id or 0 for f in findings) == sorted(nodes)
    assert tab.shown() == [f.message for f in findings]
    assert tab.says_nothing_found == (not nodes)
    assert editor.health.individual_address_findings() == findings


def test_a_coupler_without_a_filter_table_is_left_to_health(
    editor: Editor, tab: Tab
) -> None:
    project = editor.project
    project.set_line_medium(
        next(
            line.id
            for area in project.get_areas()
            for line in project.get_lines(area.id)
            if (area.area_number, line.line_number) == (1, 0)
        ),
        MEDIUM_TP,
    )
    editor.set_address(editor.add("line coupler", 0), "1.1.5")
    (finding,) = editor.found(CHECK_COUPLER_WITHOUT_FILTER_TABLE)
    assert finding.category == "address"
    assert tab.shown() == []
    assert tab.says_nothing_found


def test_a_click_leads_to_the_device(editor: Editor, tab: Tab) -> None:
    nodes = _two_devices(editor)
    # Both devices have the same name, so their findings have the same text.
    (message,) = {f.message for f in _in_health(editor)}
    for nth in (1, 0):
        editor.project.selected_device = None
        tab.click(message, nth)
        assert editor.led_to() == (nodes[nth], None)


def test_a_click_on_a_device_without_product_data_says_why_it_cannot_be_shown(
    editor: Editor, tab: Tab
) -> None:
    told: list[str] = []
    editor.ctx.api.warn = told.append
    _unknown(editor)
    (device,) = editor.project.unloaded_devices
    label = device_label(device)
    tab.click(H.HEALTH_NO_ADDRESS.format(device=label))
    assert told == [f"{label}: {M.DEVICE_PRODUCT_DATA_MISSING}"]


@contextmanager
def _background_task(editor: Editor) -> Iterator[None]:
    """Another thread holds the project, as while it is opened."""
    held, done = threading.Event(), threading.Event()

    def task() -> None:
        with editor.project.io_lock:
            held.set()
            done.wait(60)

    thread = threading.Thread(target=task)
    thread.start()
    try:
        assert held.wait(60)
        yield
    finally:
        done.set()
        thread.join()


def test_while_the_project_is_loading_nothing_is_said_about_it(
    editor: Editor, tab: Tab
) -> None:
    with _background_task(editor):
        assert tab.shown() == []
        assert tab.loading == [S.TOOLS_TOPOLOGY_LOADING]
        assert not tab.says_nothing_found
    tab.frame()
    assert tab.says_nothing_found and not tab.loading


def test_another_project_that_is_loading_is_not_judged_by_the_one_before(
    editor: Editor, tab: Tab
) -> None:
    tab.frame()
    assert tab.says_nothing_found
    editor.project.new(editor.folder / "other.xknx")
    with _background_task(editor):
        tab.frame()
        assert tab.loading and not tab.says_nothing_found


def test_a_task_on_the_open_project_keeps_what_is_known(
    editor: Editor, tab: Tab
) -> None:
    _two_devices(editor)
    before = tab.shown()
    assert len(before) == 2
    with _background_task(editor):
        assert tab.shown() == before
        assert not tab.loading


def test_a_view_waits_for_its_turn_after_an_edit(editor: Editor) -> None:
    health = HealthService(editor.project)
    assert health.individual_address_findings() == []
    health.may_follow = lambda: False
    nodes = _two_devices(editor)
    assert health.individual_address_findings(late=True) == []
    found = health.individual_address_findings()
    assert found is not None and [f.device_node_id for f in found] == nodes
