"""Headless frames for driving the Mass Linker buttons."""

from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

from imgui_bundle import imgui

from editor_gui.plugins.project.ui import mass_linker


@contextmanager
def mass_linker_context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename(None)
    io.display_size = imgui.ImVec2(1200, 900)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        yield
    finally:
        imgui.destroy_context(ctx)


def frame(panel: mass_linker.MassLinkerPanel, click: str) -> list[str]:
    shown: list[str] = []
    button = imgui.button
    imgui.new_frame()
    imgui.set_next_window_size(imgui.ImVec2(1100, 800))
    imgui.begin("Mass Linker")
    try:
        with (
            patch.object(
                imgui,
                "button",
                side_effect=lambda label, *args: button(label, *args) or label == click,
            ),
            patch.object(imgui, "text_disabled", side_effect=shown.append),
        ):
            panel.render()
    finally:
        imgui.end()
        imgui.end_frame()
    return shown
