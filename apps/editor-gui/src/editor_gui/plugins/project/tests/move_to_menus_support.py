from __future__ import annotations

from imgui_bundle import imgui


def _frames(render: object, count: int = 3) -> None:
    for _ in range(count):
        imgui.new_frame()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Tree")
        render.render()  # type: ignore[attr-defined]
        imgui.end()
        imgui.end_frame()
