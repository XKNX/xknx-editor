from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.plugins.backups.plugin import BackupsPlugin

__all__ = ["BackupsPlugin"]


def __getattr__(name: str) -> type[BackupsPlugin]:
    if name == "BackupsPlugin":
        from editor_gui.plugins.backups.plugin import BackupsPlugin

        return BackupsPlugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
