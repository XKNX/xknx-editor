"""Shortcut labels for the desktop or browser keyboard."""

import sys

from editor_gui.strings import S


def mac_keys() -> bool:
    """Whether shortcuts are those of a Mac; in the browser view the browser's platform counts."""
    from editor_gui import web

    hub = web.active_hub
    return hub.client_mac if hub is not None else sys.platform == "darwin"


def delete_key() -> str:
    """The key that deletes, as shortcut labels name it: Delete on a Mac, else Del."""
    if mac_keys():
        return "Delete"
    return S.KEY_DELETE


def modifier_key() -> str:
    """The key shortcuts are held with, as the platform names it: Cmd on a Mac, else Ctrl."""
    if mac_keys():
        return "Cmd"
    return S.KEY_CTRL


def shortcut(key: str, *, mac: str | None = None) -> str:
    """A key combination as the platform writes it: ``Ctrl+key``, or on a Mac ``Cmd+key`` (``mac``
    replaces ``key`` there)."""
    return f"{modifier_key()}+{mac if mac and mac_keys() else key}"


class _ShortcutLabels:
    @property
    def UNDO(self) -> str:
        return shortcut("Z")

    @property
    def REDO(self) -> str:
        return shortcut("Y", mac="Shift+Z")

    @property
    def NEW(self) -> str:
        return shortcut("N")

    @property
    def OPEN(self) -> str:
        return shortcut("O")

    @property
    def EXPORT(self) -> str:
        return shortcut("E")

    @property
    def ZOOM_IN(self) -> str:
        return shortcut("+")

    @property
    def ZOOM_OUT(self) -> str:
        return shortcut("-")

    @property
    def ZOOM_RESET(self) -> str:
        return shortcut("0")

    @property
    def SETTINGS(self) -> str:
        return shortcut(",")

    @property
    def PALETTE(self) -> str:
        return shortcut("P")

    @property
    def BOLD(self) -> str:
        return shortcut("B")

    @property
    def ITALIC(self) -> str:
        return shortcut("I")

    @property
    def UNDERLINE(self) -> str:
        return shortcut("U")

    @property
    def CUT(self) -> str:
        return shortcut("X")

    @property
    def COPY(self) -> str:
        return shortcut("C")

    @property
    def PASTE(self) -> str:
        return shortcut("V")


SHORTCUT = _ShortcutLabels()
