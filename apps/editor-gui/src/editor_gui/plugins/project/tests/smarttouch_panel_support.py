from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import smarttouch as ui
from editor_gui.plugins.project.ui.smarttouch import SmartTouchPanel
from xknxeditor.app.plugins.project.tests.smarttouch_support import current
from xknxeditor.prod.parser_v2.ui import UiNode


@contextmanager
def imgui_context(width: float = 1100, height: float = 900) -> Iterator[None]:
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, height)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        yield
    finally:
        imgui.destroy_context(context)


def draw(panel: SmartTouchPanel, proj, node_id, frames: int = 1) -> None:
    size = imgui.get_io().display_size
    for _ in range(frames):
        imgui.new_frame()
        imgui.set_next_window_size(size)
        imgui.begin("Configuration")
        panel.render(current(proj, node_id), proj)
        imgui.end()
        imgui.end_frame()


class Clicks:
    """Makes the named items report a click in the next frame drawn, and records what was
    drawn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.pending: set[str] = set()
        self.drawn: list[str] = []
        self.why: list[tuple[str, str | None]] = []
        self.trees: list[list[UiNode]] = []
        self.on_change: Callable[[Any, str, str], None] | None = None

        def wrap(real: Callable[..., Any], result: Callable[[str, Any], Any]) -> Any:
            def fake(label: str, *args: Any, **kwargs: Any) -> Any:
                self.drawn.append(label)
                value = real(label, *args, **kwargs)
                disabled = imgui.get_item_flags() & imgui.ItemFlags_.disabled
                if label in self.pending and not disabled:
                    self.pending.discard(label)
                    return result(label, value)
                return value

            return fake

        monkeypatch.setattr(
            imgui, "button", wrap(imgui.button, lambda _label, _value: True)
        )
        monkeypatch.setattr(
            imgui,
            "invisible_button",
            wrap(imgui.invisible_button, lambda _label, _value: True),
        )
        monkeypatch.setattr(
            imgui, "arrow_button", wrap(imgui.arrow_button, lambda _l, _v: True)
        )
        monkeypatch.setattr(
            ui,
            "row_selectable",
            wrap(ui.row_selectable, lambda _label, value: (True, value[1])),
        )
        monkeypatch.setattr(ui, "tree_node", wrap(ui.tree_node, lambda _l, v: v))
        real_why = ui._why_disabled  # pyright: ignore[reportPrivateUsage]

        def why(reason: str | None) -> None:
            self.why.append((self.drawn[-1], reason))
            real_why(reason)

        monkeypatch.setattr(ui, "_why_disabled", why)

        def tree(device: Any, nodes: list[UiNode], on_change: Any, **_kw: Any) -> None:
            self.trees.append(nodes)
            self.on_change = on_change

        monkeypatch.setattr(ui, "render_ui_tree", tree)

    def click(self, *labels: str) -> None:
        self.pending.update(labels)
