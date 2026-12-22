from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.plugins.bus_diagram.plugin import BusDiagramPlugin

__all__ = ["BusDiagramPlugin"]


def __getattr__(name: str) -> type[BusDiagramPlugin]:
    if name == "BusDiagramPlugin":
        from editor_gui.plugins.bus_diagram.plugin import BusDiagramPlugin

        return BusDiagramPlugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
