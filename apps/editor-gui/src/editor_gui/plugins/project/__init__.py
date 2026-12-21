"""Project services and panels."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from editor_gui.plugins.project.history import HistoryEntry
    from editor_gui.plugins.project.plugin import ProjectPlugin
    from editor_gui.plugins.project.service import ProjectService
    from editor_gui.plugins.project.ui import (
        ConfigurePanel,
        HistoryPanel,
        TopologyPanel,
    )

__all__ = [
    "ConfigurePanel",
    "HistoryEntry",
    "HistoryPanel",
    "ProjectPlugin",
    "ProjectService",
    "TopologyPanel",
]


def __getattr__(name: str) -> Any:
    from importlib import import_module

    modules = {
        "HistoryEntry": "history",
        "ProjectPlugin": "plugin",
        "ProjectService": "service",
        "ConfigurePanel": "ui",
        "HistoryPanel": "ui",
        "TopologyPanel": "ui",
    }
    if name not in modules:
        raise AttributeError(name)
    return getattr(import_module(f"{__name__}.{modules[name]}"), name)
