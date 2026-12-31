"""Exchange a whole project folder of an ETS project store, so that it is never half old, half new.

The new state is put together in a work folder beside the project, ``.P-XXXX.xknxtmp`` (ETS names
its folders ``P-XXXX``, so this is always one of the editor):

- ``new``: the complete new project folder
- ``old``: the project folder of before, only while the two are exchanged

Only two renames touch the project: the folder goes to ``old``, then ``new`` takes its place. What an
editor that ended in between has left tells how far it came:

- ``old`` and ``new``: between the two renames. The project is in ``old`` and has to go back.
- anything else: the project is in its place, and the work folder is only waste. ``old`` alone is what
  a finished exchange had not deleted yet, never something to put back.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Generator, Set
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

_WORK_FOLDER = re.compile(r"\.(P-[0-9A-Fa-f]+)\.xknxtmp\Z")
_PROJECT_FOLDER = re.compile(r"P-[0-9A-Fa-f]+\Z")
_NEW = "new"
_OLD = "old"

#: Windows refuses to rename a folder while a file in it is open, also for a moment because of a
#: virus scanner.
_ATTEMPTS = 25
_PAUSE = 0.05


class ProjectFolderInUse(OSError):
    """The project folder cannot be exchanged, as another program uses it. Nothing has changed."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        super().__init__(f"the project folder is in use by another program: {folder}")


class ProjectNotPutBack(OSError):
    """An unfinished exchange could not be undone. The project is complete in ``folder``."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        super().__init__(f"the project could not be put back from {folder}")


class ProjectInTwoPlaces(OSError):
    """An unfinished exchange left the project in ``folder``, but its place is taken again."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        super().__init__(
            f"an earlier export was interrupted; the project of before is in {folder}"
        )


def _real(project_dir: Path) -> Path:
    """Where the folder really is: a link to it stays, and only the folder behind it is exchanged."""
    return Path(os.path.realpath(project_dir))


def _work_folder(target: Path) -> Path:
    return target.with_name(f".{target.name}.xknxtmp")


def _rename(source: Path, target: Path) -> None:
    for attempt in range(_ATTEMPTS):
        try:
            source.rename(target)
            return
        except PermissionError:
            if os.name != "nt" or attempt == _ATTEMPTS - 1:
                raise
            time.sleep(_PAUSE)


def _delete(folder: Path) -> None:
    """Delete a work folder, also with files that are write-protected or open for a moment."""

    def writable(
        function: Callable[..., object], path: str, error: BaseException
    ) -> None:
        if isinstance(error, FileNotFoundError):
            return
        item = Path(path)
        if (
            not isinstance(error, PermissionError)
            or function not in (os.unlink, os.rmdir)
            or item == folder
        ):
            raise error
        # Windows looks at the file itself, other systems at the folder it is in.
        for protected in (item.parent, item):
            if not protected.is_symlink():
                protected.chmod(protected.stat().st_mode | stat.S_IRWXU)
        function(path)

    for attempt in range(_ATTEMPTS):
        try:
            if os.path.lexists(folder):
                shutil.rmtree(folder, onexc=writable)
            return
        except OSError:
            if attempt == _ATTEMPTS - 1:
                raise
            time.sleep(_PAUSE)


def _is_unfinished(work: Path) -> bool:
    return not work.is_symlink() and (work / _OLD).is_dir() and (work / _NEW).is_dir()


def _put_back(target: Path) -> None:
    """Undo an exchange of ``target`` that ended between its two renames, if there is one."""
    work = _work_folder(target)
    if not _is_unfinished(work) or os.path.lexists(target):
        return
    try:
        _rename(work / _OLD, target)
    except OSError as exc:
        raise ProjectNotPutBack(work / _OLD) from exc
    logger.warning(
        "Put back the project folder of an export that was interrupted: %s", target
    )


def restore_interrupted_exports(store_root: Path) -> None:
    """Put back every project of the store that an interrupted export has left in a work folder.

    To be called before anything looks at which projects the store has. Work folders that hold no
    project stay: another editor may be writing one. The next export of the same project deletes it.
    """
    try:
        entries = list(store_root.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return
    for entry in entries:
        if match := _WORK_FOLDER.match(entry.name):
            _put_back(entry.with_name(match[1]))
        elif _PROJECT_FOLDER.match(entry.name) and entry.is_symlink():
            _put_back(_real(entry))


@contextmanager
def new_project_folder(project_dir: Path) -> Generator[Path]:
    """An empty folder to put the new state of ``project_dir`` together in, for :func:`exchange`.

    Nothing of it stays afterwards, whether it was exchanged or not.
    """
    target = _real(project_dir)
    _put_back(target)
    work = _work_folder(target)
    if _is_unfinished(work):
        raise ProjectInTwoPlaces(work / _OLD)
    _delete(work)
    try:
        new = work / _NEW
        new.mkdir(parents=True)
        yield new
    finally:
        # With both folders in it, it holds the only copy of the project.
        if not _is_unfinished(work):
            try:
                _delete(work)
            except OSError:
                logger.warning("Could not delete %s", work, exc_info=True)


def keep_the_rest(
    project_dir: Path, new: Path, dropped: Callable[[str], bool], replaced: Set[str]
) -> None:
    """Copy into ``new`` what ``project_dir`` has and ``new`` does not.

    Left out are the entries for which ``dropped`` is true, and the folders named in ``replaced``,
    which ``new`` has completely.
    """
    try:
        _keep_the_rest(project_dir, new, dropped, {name.upper() for name in replaced})
    except PermissionError as exc:
        raise ProjectFolderInUse(_real(project_dir)) from exc


def _keep_the_rest(
    project_dir: Path, new: Path, dropped: Callable[[str], bool], replaced: Set[str]
) -> None:
    for item in list(project_dir.iterdir()):
        in_new = os.path.lexists(new / item.name)
        if (item.name.upper() in replaced and in_new) or (
            dropped(item.name) and not in_new
        ):
            continue
        _keep(item, new / item.name)
    _copy_permissions(project_dir, new)


def _keep(source: Path, target: Path) -> None:
    exists = os.path.lexists(target)
    if source.is_symlink() and not exists:
        os.symlink(
            os.readlink(source), target, target_is_directory=os.path.isdir(source)
        )
    elif source.is_dir():
        target.mkdir(exist_ok=True)
        for item in list(source.iterdir()):
            _keep(item, target / item.name)
        _copy_permissions(source, target)
    elif target.is_dir():
        raise IsADirectoryError(f"a file is in the place of a folder: {source}")
    elif not exists:
        shutil.copy2(source, target)


def _copy_permissions(source: Path, target: Path) -> None:
    # Not every drive can store them, and the content does not depend on them.
    with contextlib.suppress(OSError):
        shutil.copymode(source, target)


def _put_in_free_place(new: Path, target: Path) -> None:
    taken = f"store folder already exists: {target}"
    # Only Windows refuses to rename over an empty folder.
    if os.path.lexists(target):
        raise FileExistsError(taken)
    try:
        _rename(new, target)
    except OSError as exc:
        # Which error a taken place gives depends on the system.
        if os.path.lexists(target):
            raise FileExistsError(taken) from exc
        raise


def exchange(project_dir: Path, new: Path, *, replace: bool = True) -> None:
    """Put ``new`` in the place of ``project_dir``, which keeps its old state when this fails.

    With ``replace=False`` nothing may be there: a folder that another program has created in the
    meantime stays, and :class:`FileExistsError` is raised.
    """
    target = _real(project_dir)
    if not replace:
        _put_in_free_place(new, target)
        return
    if not os.path.lexists(target):
        _rename(new, target)
        return
    try:
        _rename(target, new.with_name(_OLD))
    except PermissionError as exc:
        raise ProjectFolderInUse(target) from exc
    try:
        _rename(new, target)
    except BaseException as exc:
        _put_back(target)
        if isinstance(exc, PermissionError):
            raise ProjectFolderInUse(target) from exc
        raise
