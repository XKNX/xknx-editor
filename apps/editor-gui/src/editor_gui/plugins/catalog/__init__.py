"""Catalog services and panels."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from editor_gui.plugins.catalog.plugin import CatalogPlugin
    from editor_gui.plugins.catalog.ui import CatalogPanel
    from xknxeditor.app.plugins.catalog.service import CatalogService

__all__ = [
    "CatalogPanel",
    "CatalogPlugin",
    "CatalogService",
]


def __getattr__(name: str) -> Any:
    from importlib import import_module

    modules = {
        "CatalogPlugin": "editor_gui.plugins.catalog.plugin",
        "CatalogService": "xknxeditor.app.plugins.catalog.service",
        "CatalogPanel": "editor_gui.plugins.catalog.ui",
    }
    if name not in modules:
        raise AttributeError(name)
    return getattr(import_module(modules[name]), name)
