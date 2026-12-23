"""File dialogs: the system's own on the desktop, the page's in the browser UI (``--web``).

Both are polled the same way (``ready()``, then ``result()``), so a caller does not care which one
it got."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import web


class OpenFileDialog(Protocol):
    def ready(self, timeout: int = ...) -> bool: ...
    def kill(self) -> bool: ...
    def result(self) -> list[str]: ...


class SaveFileDialog(Protocol):
    def ready(self, timeout: int = ...) -> bool: ...
    def kill(self) -> bool: ...
    def result(self) -> str: ...


SelectFolderDialog = SaveFileDialog

# The system's dialogs that may still be shown, on macOS only (see ``any_open``).
_shown: list[OpenFileDialog | SaveFileDialog] = []


def _track[D: OpenFileDialog | SaveFileDialog](dialog: D) -> D:
    if sys.platform == "darwin":
        any_open()  # drops the closed ones
        _shown.append(dialog)
    return dialog


def any_open() -> bool:
    """Whether a dialog of the system is shown. macOS only, where the Finder can open a project
    meanwhile (see ``mac_open``); always False elsewhere."""
    _shown[:] = [dialog for dialog in _shown if not dialog.ready(0)]
    return bool(_shown)


def open_file(
    title: str,
    default_path: str = "",
    filters: list[str] | None = None,
    options: pfd.opt = pfd.opt.none,
) -> OpenFileDialog:
    """Ask for one file to open (several with ``pfd.opt.multiselect``)."""
    hub = web.active_hub
    if hub is not None:
        from editor_gui.web.dialogs import WebOpenFile

        return WebOpenFile(
            hub,
            title,
            default_path,
            filters,
            multiselect=bool(options & pfd.opt.multiselect),
        )
    return _track(pfd.open_file(title, default_path, filters or [], options))


def save_file(
    title: str,
    default_path: str = "",
    filters: list[str] | None = None,
    options: pfd.opt = pfd.opt.none,
) -> SaveFileDialog:
    """Ask where to save a file. The dialog asks before the user picks an existing one, unless the
    caller does that itself (``pfd.opt.force_overwrite``). It asks about the path it returns: a
    caller that adds an extension uses :func:`with_extension`."""
    hub = web.active_hub
    if hub is not None:
        from editor_gui.web.dialogs import WebSaveFile

        return WebSaveFile(
            hub,
            title,
            default_path,
            filters,
            ask_replace=not options & pfd.opt.force_overwrite,
        )
    return _track(pfd.save_file(title, default_path, filters or [], options))


def with_extension(path: str, extension: str) -> str:
    """The ``path`` a save dialog returned, with ``extension`` (".csv") added when it does not end
    with it. When that names an existing file, about which the dialog did not ask, ``path`` stays
    as the user typed it, so the file is not replaced."""
    if path.lower().endswith(extension.lower()):
        return path
    extended = f"{path}{extension}"
    return path if Path(extended).exists() else extended


def select_folder(
    title: str, default_path: str = "", options: pfd.opt = pfd.opt.none
) -> SelectFolderDialog:
    """Ask for a folder."""
    hub = web.active_hub
    if hub is not None:
        from editor_gui.web.dialogs import WebSelectFolder

        return WebSelectFolder(hub, title, default_path)
    return _track(pfd.select_folder(title, default_path, options))
