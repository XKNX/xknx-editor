"""What the Online tab shows while browsing and searching the catalog."""

from __future__ import annotations

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.catalog.ui.panel import CatalogPanel


def _rows(
    panel: CatalogPanel, monkeypatch: pytest.MonkeyPatch, search: str = ""
) -> list[str]:
    """Draw the Online tab with the given search text and read its visible rows."""
    rows: list[str] = []
    tree_node = panel_module.tree_node

    def record(label: str, flags: int = 0) -> bool:
        rows.append(label.split("##")[0])
        if not flags & imgui.TreeNodeFlags_.leaf:
            imgui.set_next_item_open(True)
        return tree_node(label, flags)

    with monkeypatch.context() as patch:
        patch.setattr(panel_module, "tree_node", record)
        patch.setattr(panel_module, "filter_box", lambda *_args: search)
        patch.setattr(imgui, "text_disabled", rows.append)
        patch.setattr(panel_module, "dimmed_text", rows.append)
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Catalog")
        panel._render_online_catalog()  # pyright: ignore[reportPrivateUsage]
        imgui.end()
        imgui.end_frame()
    return rows
