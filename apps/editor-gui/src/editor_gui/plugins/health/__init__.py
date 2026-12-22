from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.plugins.health.plugin import HealthPlugin

__all__ = ["HealthPlugin"]


def __getattr__(name: str) -> type[HealthPlugin]:
    if name == "HealthPlugin":
        from editor_gui.plugins.health.plugin import HealthPlugin

        return HealthPlugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
