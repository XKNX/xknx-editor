"""Ctrl+S: the project is saved with every change, so the shortcut says so (also in the browser UI,
whose page passes the key on instead of saving the page)."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.main import KnxGuiApp
from editor_gui.strings import S


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _press(app: Any, *keys: imgui.Key) -> None:
    """One frame with ``keys`` going down, then one with them up."""
    io = imgui.get_io()
    for down in (True, False):
        for key in keys:
            io.add_key_event(key, down)
        imgui.new_frame()
        KnxGuiApp._handle_shortcuts(app)
        imgui.end_frame()


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("is_open", [True, False])
def test_ctrl_s_tells_that_the_project_saves_itself(is_open: bool) -> None:
    toasts: list[str] = []
    app = SimpleNamespace(
        _project_service=SimpleNamespace(is_open=is_open),
        _flash_toast=toasts.append,
        _open_palette=lambda: None,
    )
    _press(app, imgui.Key.mod_ctrl, imgui.Key.s)
    assert toasts == ([S.SAVED_AUTOMATICALLY] if is_open else [])
    # S alone is no shortcut.
    toasts.clear()
    _press(app, imgui.Key.s)
    assert toasts == []
