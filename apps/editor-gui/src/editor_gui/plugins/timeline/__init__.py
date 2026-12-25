from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.plugins.timeline.plugin import TimelinePlugin

__all__ = ["TimelinePlugin"]


def __getattr__(name: str) -> type[TimelinePlugin]:
    if name == "TimelinePlugin":
        from editor_gui.plugins.timeline.plugin import TimelinePlugin

        return TimelinePlugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
