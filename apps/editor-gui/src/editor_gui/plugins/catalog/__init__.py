"""Catalog services and panels."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from editor_gui.plugins.catalog.plugin import CatalogPlugin
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.catalog.ui import CatalogPanel

__all__ = [
    "CatalogPanel",
    "CatalogPlugin",
    "CatalogService",
]


def __getattr__(name: str) -> Any:
    from importlib import import_module

    modules = {
        "CatalogPlugin": "plugin",
        "CatalogService": "service",
        "CatalogPanel": "ui",
    }
    if name not in modules:
        raise AttributeError(name)
    return getattr(import_module(f"{__name__}.{modules[name]}"), name)
