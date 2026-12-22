from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.plugins.monitor.plugin import MonitorPlugin

__all__ = ["MonitorPlugin"]


def __getattr__(name: str) -> type[MonitorPlugin]:
    if name == "MonitorPlugin":
        from editor_gui.plugins.monitor.plugin import MonitorPlugin

        return MonitorPlugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
