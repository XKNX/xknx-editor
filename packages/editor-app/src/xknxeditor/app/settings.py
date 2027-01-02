"""Small settings store: JSON files in a central per-user data directory.

Used for lightweight, non-project preferences (e.g. the last connection settings) and the
catalog database that should survive restarts, in one central location regardless of the
current working directory. Not for project data — that lives in the ``.xknx`` document."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import platformdirs

_APP_NAME = "xknx-editor"
# How often a file another program has open right now is tried again (Windows), and the pause:
# another editor replaces it at once, but a virus scanner can hold it for some tenths of a second.
_ATTEMPTS = 25
_PAUSE = 0.02
# Without it, Windows changes the line ends of what is written.
_O_BINARY: int = getattr(os, "O_BINARY", 0)


@dataclass(frozen=True, slots=True)
class SettingsProblem:
    """What the user is told about the settings files (see :func:`take_problems`): a file that is
    ``damaged`` or ``unreadable`` (its settings are the defaults), settings that are ``not_saved``,
    or a ``protection`` of the bus whose stored value cannot be used. And about the other files of
    the editor: a product catalog that was damaged and replaced (``catalog_damaged``) or cannot be
    opened, so that an empty one is used (``catalog_unusable``), and a run without a log file
    (``no_log``, with the log folder)."""

    kind: Literal[
        "damaged",
        "unreadable",
        "not_saved",
        "protection",
        "catalog_damaged",
        "catalog_unusable",
        "no_log",
    ]
    path: Path
    # Where a damaged file was kept.
    kept: Path | None = None
    # What the system says of the catalog or the log file.
    detail: str = ""


# Settings are also saved by worker threads.
_lock = threading.RLock()
_problems: list[SettingsProblem] = []
# The kinds of problems told already, by file: each one is told once.
_told: set[tuple[str, Path]] = set()
# The files that could not be read when they were loaded last.
_lost: set[Path] = set()
# What each file held when this editor loaded or saved it last.
_known: dict[Path, dict[str, Any]] = {}


def report_problem(problem: SettingsProblem) -> None:
    """Have the user told about ``problem``, once for each file. That nothing can be saved is told
    once for all of them."""
    file = problem.path.parent if problem.kind == "not_saved" else problem.path
    if problem.kind == "catalog_damaged" and problem.kept is not None:
        # The new one can be damaged as well.
        file = problem.kept
    with _lock:
        if (problem.kind, file) not in _told:
            _told.add((problem.kind, file))
            _problems.append(problem)


def _found(path: Path) -> None:
    """The file ``path`` is in order (again); damaged once more, it is told once more."""
    _lost.discard(path)
    _told.discard(("damaged", path))
    _told.discard(("unreadable", path))


def take_problems() -> list[SettingsProblem]:
    """The problems to tell the user since the last call."""
    if not _problems:
        return []
    with _lock:
        taken = list(_problems)
        _problems.clear()
        return taken


def config_dir() -> Path:
    """Central per-user data directory (settings, catalog DB, caches).

    Uses the OS per-user data location (``platformdirs``) so it is stable regardless of
    where the app is launched from. On first creation, a legacy cwd-relative ``config/``
    folder (the old location) is migrated over so existing settings and catalog survive.
    """
    path = Path(platformdirs.user_data_dir(_APP_NAME))
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
        _migrate_legacy_config(path)
    return path


def _migrate_legacy_config(target: Path) -> None:
    """Copy a legacy ``./config`` next to the launch directory into ``target`` (one-time)."""
    legacy = Path.cwd() / "config"
    if not legacy.is_dir() or legacy.resolve() == target.resolve():
        return
    try:
        for item in legacy.iterdir():
            dest = target / item.name
            if dest.exists():
                continue
            if item.is_dir():
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)
    except OSError:
        pass


def has_settings(name: str) -> bool:
    """Whether ``<name>.json`` was ever saved, readable or not."""
    return settings_file(name).exists()


def settings_file(name: str) -> Path:
    """The file ``<name>.json`` of the settings ``name``."""
    return config_dir() / f"{name}.json"


def settings_lost(name: str) -> bool:
    """Whether ``<name>.json`` could not be read when it was loaded last, so that its settings are
    not known."""
    return settings_file(name) in _lost


def _parse(raw: bytes) -> dict[str, Any] | None:
    """The settings in ``raw``, None when it is damaged."""
    try:
        data: object = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return cast(dict[str, Any], data) if isinstance(data, dict) else None


def _read(path: Path, *, patient: bool = True) -> bytes | None:
    """The content of ``path``, None when there is no such file. ``patient``: try again while
    another editor replaces it, when Windows refuses to read it."""
    for attempt in range(_ATTEMPTS):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None
        except PermissionError:
            if not patient or os.name != "nt" or attempt == _ATTEMPTS - 1:
                raise
            time.sleep(_PAUSE)
    return None


def _keep_damaged(path: Path, raw: bytes) -> Path | None:
    """Keep the damaged content of ``path`` in a file beside it, unless one holds it already; None
    when it is empty or cannot be kept."""
    if not raw:
        return None
    for number in range(1, 100):
        kept = path.with_name(
            f"{path.name}.damaged" + (f"-{number}" if number > 1 else "")
        )
        try:
            # Readable only by the user, as the settings are.
            fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
        except FileExistsError:
            with contextlib.suppress(OSError):
                if kept.read_bytes() == raw:
                    return kept
            continue
        except OSError:
            return None
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
        except OSError:
            with contextlib.suppress(OSError):
                kept.unlink()
            return None
        return kept
    return None


def load_settings(name: str) -> dict[str, Any]:
    """Load ``<config_dir>/<name>.json`` as a dict, or an empty dict if missing/unreadable.

    A damaged file is kept beside it (``<name>.json.damaged``), and the user is told about it, as
    about one that cannot be read (:func:`take_problems`)."""
    path = settings_file(name)
    with _lock:
        lost = path in _lost
        try:
            raw = _read(path, patient=not lost)
        except OSError:
            _lost.add(path)
            report_problem(SettingsProblem("unreadable", path))
            return {}
        data = {} if raw is None else _parse(raw)
        if raw is not None and data is None:
            if not lost:
                kept = _keep_damaged(path, raw)
                report_problem(SettingsProblem("damaged", path, kept))
            _lost.add(path)
            return {}
        _found(path)
        _known[path] = dict(data or {})
        return data or {}


def number(value: object, low: float, high: float) -> float | None:
    """The stored ``value`` as a number within ``low`` and ``high``; None when it is no number (a
    missing or broken setting)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value != value:
        return None
    return float(min(max(value, low), high))


def export_schema() -> str:
    """The .knxproj schema chosen as export format: "23" (the default) or "20"."""
    schema = str(load_settings("app").get("export_schema") or "23")
    return schema if schema in ("20", "23") else "23"


def save_settings(name: str, data: dict[str, Any]) -> bool:
    """Write ``data`` to ``<config_dir>/<name>.json``, readable only by the user.

    The file is replaced as a whole: another editor never reads half of it, and it stays as it was
    when the new one cannot be written (e.g. the disk is full). The user is told then, once, and the
    editor goes on (:func:`take_problems`). A file that could not be read is kept beside it.

    ``mcp.json`` holds the MCP server's bearer token, which under the default umask would otherwise
    be written world-readable (``-rw-r--r--``). The new file is only the user's from the start, so
    the content is never briefly readable by other local users.

    Returns whether it was saved.
    """
    path = settings_file(name)
    with _lock:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = _with_what_was_lost(path, data)
            _write_whole(path, json.dumps(data, indent=2).encode("utf-8"))
        except OSError:
            report_problem(SettingsProblem("not_saved", path))
            return False
        _found(path)
        _known[path] = dict(data)
        return True


def change_settings(name: str, /, **values: Any) -> bool:
    """Set ``values`` in ``<name>.json`` and leave everything else in it as it is now, also what
    another thread or another editor changed. Returns whether it was saved (see
    :func:`save_settings`)."""
    with _lock:
        return save_settings(name, {**load_settings(name), **values})


def save_changed_settings(
    name: str,
    data: dict[str, Any],
    defaults: dict[str, Any],
    *,
    by_entry: Collection[str] = (),
) -> None:
    """Save the entries of ``data`` this editor changed since it loaded or saved ``<name>.json``
    last. Everything else stays as it is in the file: what another editor changed meanwhile, and
    what a newer version stored that this one does not know. ``defaults`` are the values this editor
    used for what the file did not hold. The values of ``by_entry`` are dicts of which each entry
    counts on its own.

    For settings kept in memory and saved together. :func:`change_settings` changes a single one.
    What removes a key, or changes a list or dict in the file, still loads and saves it itself,
    without the lock in between."""
    path = settings_file(name)
    with _lock:
        before = dict(_known.get(path, {}))
        known = {**defaults, **before}
        stored = load_settings(name)
        for key, value in data.items():
            if key not in stored or key not in known or known[key] != value:
                if key in by_entry:
                    value = _changed_entries(stored.get(key), known.get(key), value)
                stored[key] = value
        # This editor still has its own values, also where another one changed the file: without
        # that they would count as changed here at the next save, and take the change back.
        _known[path] = {**stored, **data} if save_settings(name, stored) else before


def _changed_entries(stored: object, known: object, value: object) -> object:
    """The dict ``stored`` with the entries that differ between ``known`` and ``value``."""
    if not (isinstance(stored, dict) and isinstance(value, dict)):
        return value
    before = cast(dict[str, object], known if isinstance(known, dict) else {})
    after = cast(dict[str, object], value)
    others = {
        key: entry
        for key, entry in cast(dict[str, object], stored).items()
        if key in after or key not in before
    }
    changed = {
        key: entry
        for key, entry in after.items()
        if key not in before or before[key] != entry
    }
    return {**others, **changed}


def _with_what_was_lost(path: Path, data: dict[str, Any]) -> dict[str, Any]:
    """``data`` as it replaces a file that could not be read when it was loaded: with the settings
    in it when it can be read by now, else its content is kept beside it. Raises OSError, so that
    nothing is written over it, when it still cannot be read or kept."""
    if path not in _lost:
        return data
    raw = _read(path)
    if not raw:
        return data
    stored = _parse(raw)
    if stored is not None:
        return {**stored, **data}
    if _keep_damaged(path, raw) is None:
        raise OSError(errno.EIO, "the damaged file cannot be kept", str(path))
    return data


def _write_whole(path: Path, content: bytes) -> None:
    """Replace ``path`` (the file a link leads to) by ``content``, or raise and leave it."""
    path = Path(os.path.realpath(path))
    if path.exists() and not os.access(path, os.W_OK):
        raise PermissionError(errno.EACCES, "write-protected", str(path))
    try:
        # Only the user's from the start (mode 0600).
        fd, partial = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    except PermissionError:
        # No new file in the folder, but this one may be written.
        if not path.exists():
            raise
        _write_in_place(path, content)
        return
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        _replace(partial, path, content)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(partial)


def _replace(partial: str, path: Path, content: bytes) -> None:
    for attempt in range(_ATTEMPTS):
        try:
            os.replace(partial, path)
            return
        except OSError as error:
            # A file mounted into a container cannot be replaced, only written.
            if error.errno == errno.EBUSY and os.name != "nt":
                _write_in_place(path, content)
                return
            # Windows: another editor reads the file right now.
            if os.name != "nt" or attempt == _ATTEMPTS - 1:
                raise
            time.sleep(_PAUSE)


def _write_in_place(path: Path, content: bytes) -> None:
    path.write_bytes(content)
    # An existing mcp.json may still hold the token under the permissions of an older version.
    with contextlib.suppress(OSError):
        path.chmod(0o600)
