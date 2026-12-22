from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from editor_gui.plugins.keyring.plugin import KeyringPlugin

__all__ = ["KeyringPlugin"]


def __getattr__(name: str) -> type[KeyringPlugin]:
    if name == "KeyringPlugin":
        from editor_gui.plugins.keyring.plugin import KeyringPlugin

        return KeyringPlugin
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
