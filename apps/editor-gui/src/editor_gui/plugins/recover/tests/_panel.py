"""A headless Recover window with no bus or project connected."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.recover.ui import RecoverPanel
from xknxeditor.app.plugins.recover.service import RecoverService


@pytest.fixture
def recovery() -> Iterator[tuple[RecoverPanel, RecoverService]]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1100, 650)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    api = SimpleNamespace(
        connection=SimpleNamespace(xknx=None), project=SimpleNamespace(is_open=False)
    )
    service = RecoverService(api)  # type: ignore[arg-type]
    try:
        yield RecoverPanel(service), service
    finally:
        imgui.destroy_context(ctx)


def draw(panel: RecoverPanel) -> None:
    imgui.new_frame()
    imgui.set_next_window_size(imgui.ImVec2(1050, 600))
    imgui.begin("Recover")
    panel.render()
    imgui.end()
    imgui.end_frame()
