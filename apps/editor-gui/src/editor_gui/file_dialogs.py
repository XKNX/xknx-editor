"""File dialogs: the system's own on the desktop, the page's in the browser UI (``--web``).

Both are polled the same way (``ready()``, then ``result()``), so a caller does not care which one
it got."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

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


class _Dialog[Answer](Protocol):
    def ready(self, timeout: int = ...) -> bool: ...
    def result(self) -> Answer: ...


class Asked:
    """The file dialogs a window asked with, each with what it does with the answer. The window
    calls :meth:`poll` once per frame, and what follows runs there."""

    def __init__(self) -> None:
        self._asked: dict[str, tuple[_Dialog[Any], Callable[[], object]]] = {}

    def ask[Answer](
        self,
        dialog: _Dialog[Answer],
        then: Callable[[Answer], object],
        *,
        cancelled: Callable[[], object] | None = None,
        about: str = "",
    ) -> None:
        """Call ``then`` with what the user chooses in ``dialog``, or ``cancelled`` when nothing
        was chosen. A window with several dialogs names what each is ``about``: a dialog that is
        still open about the same is forgotten."""

        def answered() -> None:
            answer = dialog.result()
            if answer:
                then(answer)
            elif cancelled is not None:
                cancelled()

        self._asked[about] = (dialog, answered)

    def waiting(self, about: str | None = None) -> bool:
        """Whether a dialog is open: any of them, or the one ``about`` this."""
        return bool(self._asked) if about is None else about in self._asked

    def poll(self) -> None:
        """Go on with the dialogs answered since the last frame."""
        for about in list(self._asked):
            dialog, answered = self._asked[about]
            if dialog.ready():
                del self._asked[about]
                answered()


# The system's dialogs that may still be shown (see ``any_open``).
_shown: list[OpenFileDialog | SaveFileDialog] = []


def _track[D: OpenFileDialog | SaveFileDialog](dialog: D) -> D:
    any_open()  # drops the closed ones
    _shown.append(dialog)
    return dialog


def any_open() -> bool:
    """Whether a dialog of the system is shown. The Finder (see ``mac_open``) and another editor
    can send a project meanwhile, which waits for its answer."""
    _shown[:] = [dialog for dialog in _shown if not dialog.ready(0)]
    return bool(_shown)


def open_file(
    title: str,
    default_path: str = "",
    filters: list[str] | None = None,
    options: pfd.opt = pfd.opt.none,
    *,
    filter_index: int = 0,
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
            filter_index=filter_index,
        )
    return _track(pfd.open_file(title, default_path, filters or [], options))


def save_file(
    title: str,
    default_path: str = "",
    filters: list[str] | None = None,
    options: pfd.opt = pfd.opt.none,
    *,
    beside_project: bool = True,
    filter_index: int = 0,
    offer_download: bool = True,
) -> SaveFileDialog:
    """Ask where to save a file. The dialog asks before the user picks an existing one, unless the
    caller does that itself (``pfd.opt.force_overwrite``). It asks about the path it returns: a
    caller that adds an extension uses :func:`with_extension`. Once the file is written, the
    caller tells it with :func:`saved`. In the browser UI it starts in the folder of the open
    project; ``beside_project=False`` for a file that does not belong to it, as a new project:
    in the folder used last."""
    hub = web.active_hub
    if hub is not None:
        from editor_gui.web.dialogs import WebSaveFile

        return WebSaveFile(
            hub,
            title,
            default_path,
            filters,
            ask_replace=not options & pfd.opt.force_overwrite,
            beside_project=beside_project,
            filter_index=filter_index,
            offer_download=offer_download,
        )
    return _track(pfd.save_file(title, default_path, filters or [], options))


def with_extension(path: str, extension: str) -> str:
    """The ``path`` a save dialog returned, with ``extension`` (".csv") added when it does not end
    with it. When that names an existing file, about which the dialog did not ask, ``path`` stays
    as the user typed it, so the file is not replaced."""
    if path.lower().endswith(extension.lower()):
        return path
    extended = f"{path}{extension}"
    return path if Path(extended).exists() else renamed(path, extended)


def renamed(chosen: str, path: str | Path) -> str:
    """``path``, where the app saves what a save dialog returned ``chosen`` for, as when it adds
    the extension."""
    if web.active_hub is not None:
        web.active_hub.renamed(Path(chosen), Path(path))
    return str(path)


def saved(path: str | Path, copy: Callable[[Path], object] | None = None) -> None:
    """The file (or folder) of a save dialog was written completely to ``path``. The browser UI
    downloads it now if the user ticked that; not told, nothing is downloaded, as after a cancel
    or a failure. For the project that is open, ``copy`` writes it as it is now to the file it is
    given (``ProjectService.copy_to``). Callable from any thread."""
    if web.active_hub is not None:
        web.active_hub.saved(Path(path), copy)


def select_folder(
    title: str,
    default_path: str = "",
    options: pfd.opt = pfd.opt.none,
    *,
    offer_download: bool = False,
) -> SelectFolderDialog:
    """Ask for a folder. ``offer_download``: for one the app writes, which the browser UI can
    download once it is told with :func:`saved`."""
    hub = web.active_hub
    if hub is not None:
        from editor_gui.web.dialogs import WebSelectFolder

        return WebSelectFolder(hub, title, default_path, offer_download=offer_download)
    return _track(pfd.select_folder(title, default_path, options))
