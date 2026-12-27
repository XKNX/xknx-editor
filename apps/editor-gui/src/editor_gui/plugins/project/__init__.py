"""Project services and panels."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from editor_gui.plugins.project.plugin import ProjectPlugin
    from editor_gui.plugins.project.ui import (
        ConfigurePanel,
        HistoryPanel,
        TopologyPanel,
    )
    from xknxeditor.app.plugins.project.history import HistoryEntry
    from xknxeditor.app.plugins.project.service import ProjectService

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
        "HistoryEntry": "xknxeditor.app.plugins.project.history",
        "ProjectPlugin": "editor_gui.plugins.project.plugin",
        "ProjectService": "xknxeditor.app.plugins.project.service",
        "ConfigurePanel": "editor_gui.plugins.project.ui",
        "HistoryPanel": "editor_gui.plugins.project.ui",
        "TopologyPanel": "editor_gui.plugins.project.ui",
    }
    if name not in modules:
        raise AttributeError(name)
    return getattr(import_module(modules[name]), name)
