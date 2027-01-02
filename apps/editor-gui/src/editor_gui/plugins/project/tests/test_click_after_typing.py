"""A value typed in a field is stored when another device is clicked in the tree, also
with so little memory that the click releases the device it was typed for, and its evaluation in
the background takes longer than the window waits."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import time
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import configure, ip_secure_section
from xknxeditor.app import device as device_module
from xknxeditor.app.plugins.project import device_loading
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    IpSecureSettings,
)

from ._parameter_window import OTHER, application, open_window


def _evaluated_slowly(monkeypatch: pytest.MonkeyPatch) -> None:
    evaluate = device_module._new_dynamic_ui

    def slowly(*args: object) -> object:
        time.sleep(0.05)
        return evaluate(*args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(device_module, "_new_dynamic_ui", slowly)


@pytest.mark.parametrize("tree_first", [True, False])
@pytest.mark.parametrize("resident", [3, 1])
def test_a_click_in_the_tree_stores_what_was_typed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resident: int, tree_first: bool
) -> None:
    with open_window(tmp_path, monkeypatch) as window:
        app = application()
        a, b = window.add("Device A", app), window.add("Device B", app)
        window.project.set_resident_devices(resident)
        node = imgui.tree_node_ex

        def opened(label: str, *args: int) -> bool:
            imgui.set_next_item_open(True)
            return node(label, *args)

        def tree() -> None:
            imgui.end()
            imgui.set_next_window_pos(imgui.ImVec2(1000, 0))
            imgui.set_next_window_size(imgui.ImVec2(600, 700))
            imgui.begin("Tree")
            window.plugin._topology_panel.render()
            imgui.end()
            imgui.begin("Editor")

        def draw() -> None:
            for part in (tree, editor) if tree_first else (editor, tree):
                part()

        monkeypatch.setattr(imgui, "tree_node_ex", opened)
        editor, window.draw = window.draw, draw
        imgui.get_io().display_size = imgui.ImVec2(1600, 800)
        window.select(a)
        window.type(window.field(a, OTHER), "7")

        _evaluated_slowly(monkeypatch)
        monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
        row = next(label for label in window.rects if "Device B" in label)
        left, top, _right, bottom = window.rects[row]
        io = imgui.get_io()
        io.add_mouse_pos_event(left + 90, (top + bottom) / 2)
        window.frames(2)
        io.add_mouse_button_event(0, True)
        window.frames(2)
        io.add_mouse_button_event(0, False)
        window.frames(4)
        selected = window.project.selected_device
        assert selected is not None and selected.node_id == b
        assert window.values(OTHER) == ["7", "0"]


@pytest.mark.parametrize(
    ("field", "stored"),
    [
        ("##ip_secure_commissioning_password", ("commissioning_password", "new")),
        ("##additional_name:1", (1, "name", "new")),
    ],
)
def test_a_click_in_the_tree_stores_what_was_typed_in_the_device_panel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    stored: tuple[object, ...],
) -> None:
    """Its KNX IP Secure settings and additional addresses are only drawn for a loaded device.
    The editor, which would hold the device too, is behind another tab."""
    with open_window(tmp_path, monkeypatch) as window:
        app = application()
        a, b = window.add("Device A", app), window.add("Device B", app)
        window.project.set_resident_devices(1)
        panel = window.panel
        edits: list[tuple[object, ...]] = []
        panel._ip_secure._get = lambda _d: IpSecureSettings("auth", "comm", False, [])
        panel._ip_secure._change = lambda d, *edit: edits.append((d.node_id, *edit))
        panel._get_additional_address_count = lambda _d: 2
        panel._on_additional_address_change = lambda d, *edit: edits.append(
            (d.node_id, *edit)
        )
        for module in (configure, ip_secure_section):
            monkeypatch.setattr(module, "collapsing_header", lambda *_a, **_k: True)
        window.draw = panel.render_device
        window.select(a)
        window.frames(3)
        window.type(field, "new")
        monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
        _evaluated_slowly(monkeypatch)
        window.project.set_multi_selection(b, [b])
        window.frames(4)
        assert edits == [(a, *stored)]
