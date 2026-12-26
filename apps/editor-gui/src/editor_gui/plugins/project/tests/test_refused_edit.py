"""The reasons panels show beside a field that was refused, which Ctrl+S tells."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.test_name_limits import (
    _configure_panel,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.project.ui import refused_edit
from editor_gui.plugins.project.ui.plugin_params_panel import PluginParamsPanel

# pyright: reportPrivateUsage=false


@pytest.fixture(autouse=True)
def _context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _frames(count: int) -> None:
    for _ in range(count):
        imgui.new_frame()
        imgui.end_frame()


def test_a_reason_is_told_once_and_forgotten_when_it_is_old() -> None:
    _frames(3)
    now = imgui.get_frame_count()
    assert refused_edit.refused(None) == refused_edit.refused("") == ""
    assert refused_edit.refused("taken") == refused_edit.refused("taken") == "taken"
    assert refused_edit.refused_since(now) == ["taken"]
    _frames(2)
    # Shown on beside its field.
    refused_edit.refused("no address")
    assert refused_edit.refused_since(now) == ["taken", "no address"]
    assert refused_edit.refused_since(now + 1) == ["no address"]
    assert refused_edit.refused_since(0) == ["no address"]


def test_a_field_given_back_is_not_entered_by_the_user() -> None:
    entered: list[bool] = []

    def frame(activate: bool = False) -> int:
        imgui.new_frame()
        imgui.begin("Window")
        if activate:
            imgui.set_keyboard_focus_here()
        imgui.input_text("##field", "text")
        item = imgui.get_item_id()
        if refused_edit.entered_by_user():
            entered.append(True)
        imgui.end()
        imgui.end_frame()
        return item

    frame()
    frame(activate=True)
    item = frame()
    frame()
    assert entered == [True]
    imgui.internal.clear_active_id()
    frame()
    refused_edit.typing_goes_on(item)
    imgui.internal.activate_item_by_id(item)
    for _ in range(3):
        frame()
    assert imgui.get_current_context().active_id == item
    assert entered == [True]
    # Later the user enters it again.
    imgui.internal.clear_active_id()
    frame()
    frame(activate=True)
    for _ in range(3):
        frame()
    assert entered == [True, True]


def test_a_refused_additional_address_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    panel: Any = _configure_panel([])
    panel._on_additional_address_change = lambda *_change: "in use"
    panel._additional_buffers["address:0"] = "1.1.9"
    monkeypatch.setattr(imgui, "is_item_deactivated_after_edit", lambda: True)
    imgui.new_frame()
    imgui.begin("Window")
    panel._additional_input(cast(Any, None), 0, "address", "1.1.1")
    imgui.end()
    imgui.end_frame()
    assert panel._additional_error == "in use"
    assert refused_edit.refused_since(0) == ["in use"]


def test_a_refused_plugin_parameter_is_told_with_its_name() -> None:
    panel = PluginParamsPanel(lambda *_args: None)

    def refuse() -> None:
        raise ValueError("too large")

    device = cast(Any, SimpleNamespace(node_id=1))
    assert not panel._change(device, refuse, "Runtime")
    assert refused_edit.refused_since(0) == ["Runtime: too large"]
