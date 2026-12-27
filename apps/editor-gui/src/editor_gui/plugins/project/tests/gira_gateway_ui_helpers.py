"""Render the Gira gateway panel in a headless ImGui window."""

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import gira_gateway as ui
from xknxeditor.app.device import Device


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)
    monkeypatch.setattr(imgui, "text_unformatted", texts.append)
    monkeypatch.setattr(ui, "collapsing_header", lambda *_a, **_kw: False)
    ctx = imgui.create_context()
    try:
        io = imgui.get_io()
        io.set_ini_filename("")
        io.display_size = imgui.ImVec2(900, 2400)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        yield texts
    finally:
        imgui.destroy_context(ctx)


def render(
    panel: ui.GiraGatewayPanel,
    device: Device,
    monkeypatch: pytest.MonkeyPatch,
    click: str = "",
) -> None:
    monkeypatch.setattr(imgui, "button", lambda label: label == click)
    imgui.new_frame()
    imgui.begin("Gateway")
    try:
        panel.render(device, connected=True)
    finally:
        imgui.end()
        imgui.end_frame()
