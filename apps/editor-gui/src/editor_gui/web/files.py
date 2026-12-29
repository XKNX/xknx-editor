"""The files the browser exchanges with the app.

In the browser UI the app's files live in one folder on the server (the *file folder*): uploads land
there, a save writes there, and the browser can download what the app wrote or delete what it no
longer needs. A name the page sends only ever means a file inside that folder, and only files the
app offered can be downloaded.

Its subfolders are reached by their names, as listed: hidden ones and links that lead outside are
neither listed nor taken. A path inside it is written with "/", from the file folder on
("Customers/House/House.xknx").

This keeps the files in one place, but it does not limit who signed in. Some settings take any
folder of the server. Whoever may use the browser UI has the rights of the user the editor runs
as."""

from __future__ import annotations

import fnmatch
import itertools
import logging
import os
import threading
import unicodedata
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from xknxeditor.app.browser_files import FileInUseError as FileInUseError
from xknxeditor.app.plugins.project.project_items import natural_key

logger = logging.getLogger(__name__)

_FORBIDDEN = set('<>:"/\\|?*')
# Names Windows keeps for devices, with any extension.
_DEVICES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{port}{n}" for port in ("COM", "LPT") for n in "123456789¹²³"}
)
# The longest file name most file systems take, in bytes, and the longest extension kept when a
# name is cut.
_LONGEST_NAME = 255
_LONGEST_SUFFIX = 32
# The files SQLite keeps beside an open database.
DATABASE_SIDE_FILES = ("-wal", "-shm", "-journal")


def safe_name(name: str) -> str:
    """``name`` as a plain file name inside the file folder."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(
        "_" if ch in _FORBIDDEN or ord(ch) < 32 else ch for ch in base
    ).strip()
    cleaned = cleaned.strip(". ")
    if cleaned.split(".", 1)[0].rstrip().upper() in _DEVICES:
        cleaned = f"_{cleaned}"
    return _numbered(cleaned) if cleaned else "file"


def _numbered(name: str, number: str = "") -> str:
    """``name`` with ``number`` before its extension, its stem cut where it would be too long."""
    stem, dot, suffix = name.rpartition(".")
    if not dot or not stem or len(suffix.encode("utf-8", "replace")) > _LONGEST_SUFFIX:
        stem, end = name, number
    else:
        end = f"{number}.{suffix}"
    room = _LONGEST_NAME - len(end.encode("utf-8", "replace"))
    encoded = stem.encode("utf-8", "replace")
    if len(encoded) > room:
        stem = encoded[:room].decode("utf-8", "ignore").rstrip(". ")
    return f"{stem}{end}"


def held_open(path: Path, open_files: Iterable[Path | None]) -> bool:
    """Whether ``path`` is one of ``open_files`` or a file the database beside it keeps while
    it is open (``-wal``, ``-shm``, ``-journal``)."""
    for open_file in open_files:
        if open_file is None:
            continue
        try:
            same_folder = path.parent.resolve() == open_file.parent.resolve()
        except OSError:
            continue
        if same_folder and (
            path.name == open_file.name
            or any(path.name == f"{open_file.name}{s}" for s in DATABASE_SIDE_FILES)
        ):
            return True
    return False


def matches(name: str, patterns: list[str]) -> bool:
    """Whether ``name`` matches one of the dialog filter ``patterns`` (``*`` matches all)."""
    if not patterns:
        return True
    lowered = name.lower()
    return any(fnmatch.fnmatch(lowered, p.lower()) for p in patterns)


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    modified: float
    # A folder to go into (shown with a trailing "/", or ".." for the one above).
    folder: bool = False

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "size": self.size, "modified": self.modified}


def _same_name(name: str) -> str:
    """What two spellings of ``name`` have in common that some file systems take for the same."""
    return unicodedata.normalize("NFC", name).casefold()


def _is_link(entry: os.DirEntry[str]) -> bool:
    """Whether ``entry`` can lead out of the folder it is in."""
    return entry.is_symlink() or entry.is_junction()


class FileFolder:
    """The server folder the browser UI reads and writes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _inside(self, path: Path) -> bool:
        """Whether ``path`` is in the folder also when links are followed."""
        try:
            return path.resolve().is_relative_to(self.root.resolve())
        except (OSError, RuntimeError):  # not to be read, or links in a circle
            return False

    def usable(self, path: Path, *, folder: bool = False) -> bool:
        """Whether a file (or ``folder``) can be written at ``path``: it stays in the file folder,
        and nothing of the other kind has the name."""
        if not self._inside(path):
            return False
        if not path.exists():
            return not path.is_symlink()  # a link that leads nowhere
        return path.is_dir() == folder

    def relative(self, path: Path) -> str:
        """``path``, in the file folder, from there on ("" for the file folder itself)."""
        relative = path.relative_to(self.root).as_posix()
        return "" if relative == "." else relative

    def subfolder(self, folder: Path, name: str) -> Path | None:
        """The folder ``name`` in ``folder``, as listed there; None when there is none. A spelling
        the file system takes for the same finds it too, and gives the name as listed."""
        if name.startswith("."):
            return None
        try:
            listed = os.listdir(folder)
        except OSError:
            return None
        if name not in listed:
            alike = [n for n in listed if _same_name(n) == _same_name(name)]
            if len(alike) != 1 or not (folder / name).exists():
                return None
            name = alike[0]
        path = folder / name
        return path if path.is_dir() and self._inside(path) else None

    def folder(self, relative: str) -> Path | None:
        """The folder at ``relative`` ("Customers/House"; "" is the file folder itself); None when
        it is not one the dialogs list."""
        found: Path | None = self.root
        for part in relative.split("/"):
            if part and found is not None:
                found = self.subfolder(found, part)
        return found

    def listed_folder(self, path: Path) -> Path | None:
        """The folder ``path``, given as the app knows it, when it is in the file folder and
        listed; else None."""
        try:
            ways = [(path, self.root), (path.resolve(), self.root.resolve())]
        except (OSError, RuntimeError):
            return None
        for given, root in ways:
            if given.is_relative_to(root):
                relative = given.relative_to(root).as_posix()
                found = self.folder("" if relative == "." else relative)
                if found is not None:
                    return found
        return None

    def existing(self, folder: Path) -> Path:
        """``folder``, or when it is gone the nearest one above it that is still there."""
        while folder != self.root and not (folder.is_dir() and self._inside(folder)):
            folder = folder.parent
        return folder

    def typed(self, folder: Path, name: str) -> tuple[Path, str] | None:
        """The folder and the plain name that ``name`` means, typed while ``folder`` is shown. It
        may name folders: from ``folder`` on, or from the file folder on with a "/" in front. None
        when one of them does not exist, or it leads out of the file folder."""
        *parts, last = name.replace("\\", "/").split("/")
        if not parts:
            return folder, last
        if last.strip() in ("", ".", ".."):
            return None
        found: Path | None = folder if parts[0] else self.root
        for part in parts:
            if part in ("", "."):
                continue
            if part != "..":
                found = self.subfolder(found, part)
            else:
                found = None if found == self.root else found.parent
            if found is None:
                return None
        return found, last

    def file(self, relative: str) -> Path | None:
        """The file at ``relative``, by the names exactly as listed; None for anything else."""
        above, _, name = relative.rpartition("/")
        folder = self.folder(above)
        if folder is None or name.startswith("."):
            return None
        try:
            if name not in os.listdir(folder):
                return None
        except OSError:
            return None
        path = folder / name
        return path if path.is_file() and self._inside(path) else None

    def files(self, folder: Path | None = None) -> list[Entry]:
        """The files in the file folder (or in ``folder`` inside it), newest first."""
        return self._read_or_empty(folder)[1]

    def folders(self, folder: Path | None = None) -> list[Entry]:
        """The folders in the file folder (or in ``folder`` inside it), by name."""
        return self._read_or_empty(folder)[0]

    def _read_or_empty(self, folder: Path | None) -> tuple[list[Entry], list[Entry]]:
        try:
            return self.read(self.root if folder is None else folder)
        except OSError:
            return [], []

    def read(self, folder: Path) -> tuple[list[Entry], list[Entry]]:
        """The folders in ``folder``, by name, and its files, newest first, without hidden ones
        and links that lead outside. Raises :class:`OSError` when it cannot be read."""
        folders: list[Entry] = []
        files: list[Entry] = []
        with os.scandir(folder) as children:
            for child in children:
                if child.name.startswith("."):
                    continue
                try:
                    is_folder = child.is_dir()
                    if not is_folder and not child.is_file():
                        continue
                    if _is_link(child) and not self._inside(folder / child.name):
                        continue
                    stat = child.stat()
                except OSError:
                    continue
                into = folders if is_folder else files
                into.append(Entry(child.name, stat.st_size, stat.st_mtime, is_folder))
        folders.sort(key=lambda e: natural_key(e.name))
        files.sort(key=lambda e: e.modified, reverse=True)
        return folders, files

    def delete(
        self, relative: str, in_use: Callable[[Path], bool] | None = None
    ) -> None:
        """Delete the file ``relative``: only a file of the folder or one below it, by its name as
        listed (:class:`FileNotFoundError` for anything else), never one ``in_use`` says the app
        holds open (:class:`FileInUseError`)."""
        path = self.file(relative)
        if path is None:
            raise FileNotFoundError(relative)
        if in_use is not None and in_use(path):
            raise FileInUseError(relative)
        path.unlink()
        logger.info("web file deleted: %s", path)

    def unique_name(self, name: str, folder: Path | None = None) -> str:
        """``name``, or ``name (2)`` etc. when a file of that name exists in ``folder`` (default:
        the file folder)."""
        folder = self.root if folder is None else folder
        name = safe_name(name)
        # (A link that leads nowhere counts too.)
        if not os.path.lexists(folder / name):
            return name
        for n in itertools.count(2):
            candidate = _numbered(name, f" ({n})")
            if not os.path.lexists(folder / candidate):
                return candidate
        raise AssertionError("unreachable")


class Downloads:
    """Files the browser may fetch, by id. Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._files: dict[str, Path] = {}

    def register(self, path: Path) -> str:
        with self._lock:
            key = f"{next(self._ids)}-{os.urandom(6).hex()}"
            self._files[key] = path
        return key

    def get(self, key: str) -> Path | None:
        with self._lock:
            return self._files.get(key)


def zip_folder(folder: Path, into: Path) -> Path:
    """A ZIP archive of ``folder`` in the folder ``into``."""
    target = into / f"{folder.name}.zip"
    root = folder.resolve()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for child in sorted(folder.rglob("*")):
            # Not what a link takes from elsewhere.
            if not child.resolve().is_relative_to(root):
                continue
            rel = child.relative_to(folder.parent).as_posix()
            if child.is_file():
                archive.write(child, rel)
            elif child.is_dir() and not any(child.iterdir()):
                archive.mkdir(rel)
    return target
