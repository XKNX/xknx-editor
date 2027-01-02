"""What failed while the editor ended, kept until the user has read it at the next start.

After the last frame no message can be shown any more, so a project that could not be written back
to its network drive, or a backup that could not be made, is noted in a small file in the app's
data folder: one per project and kind, so that several editors ending together do not get in each
other's way, and a later success takes away exactly its own note. Neither writing nor removing a
note touches the folder of the project or of the backups, which may not answer.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from xknxeditor.app.settings import save_settings, settings_file

_FOLDER = "exit_notes"

# ``not_written``: the project could not be written to its network drive; ``conflict``: it was not,
# as the file there had been changed; ``damaged``: it was not, as the local copy (``folder``) is
# damaged; ``backup``: no backup was made.
Kind = Literal["not_written", "conflict", "damaged", "backup"]
_KINDS: tuple[Kind, ...] = (
    "not_written",
    "conflict",
    "damaged",
    "backup",
)


@dataclass(frozen=True)
class ExitNote:
    """``project`` is the path of the project's file, ``folder`` that of the backups (for a write
    back empty, or the damaged local copy) and ``at`` when it failed (ISO 8601)."""

    kind: Kind
    project: str
    error: str = ""
    folder: str = ""
    at: str = ""

    @property
    def when(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self.at)
        except ValueError:
            return None


def _name(project: str, *, backup: bool) -> str:
    """The name of the note's file among the settings."""
    # Not resolved: that would ask a drive that may not answer.
    key = hashlib.sha256(os.path.normcase(project).encode("utf-8", "surrogatepass"))
    kind = "backup" if backup else "write_back"
    return f"{_FOLDER}/{kind}-{key.hexdigest()[:24]}"


def _file(project: str, *, backup: bool) -> Path:
    return settings_file(_name(project, backup=backup))


def add(kind: Kind, project: Path, error: str = "", folder: Path | None = None) -> bool:
    """Note a failure for the next start, in place of an earlier one of the same kind. Returns
    whether it was stored; never raises, as the editor ends."""
    note = ExitNote(
        kind,
        str(project),
        error,
        "" if folder is None else str(folder),
        datetime.now(UTC).isoformat(),
    )
    try:
        return save_settings(_name(note.project, backup=kind == "backup"), asdict(note))
    except (OSError, ValueError):
        return False


def settled(project: Path, *, backup: bool) -> None:
    """The project was backed up (``backup``) or written back: an earlier failure of that is not
    told any more."""
    with contextlib.suppress(OSError):
        _file(str(project), backup=backup).unlink(missing_ok=True)


def _read(path: Path) -> ExitNote | None:
    """The note in ``path``; None when it is none (damaged, or of a newer version)."""
    try:
        data: object = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    stored = cast("dict[str, Any]", data)
    values = {f.name: stored.get(f.name) for f in fields(ExitNote)}
    if values["kind"] not in _KINDS or not values["project"]:
        return None
    if not all(isinstance(value, str) for value in values.values()):
        return None
    return ExitNote(**cast("dict[str, Any]", values))


def load() -> list[ExitNote]:
    """The failures not read yet, the oldest first."""
    try:
        files = sorted(settings_file(f"{_FOLDER}/any").parent.glob("*.json"))
    except OSError:
        return []
    notes = [note for file in files if (note := _read(file)) is not None]
    return sorted(notes, key=lambda note: note.at)


def seen(note: ExitNote) -> None:
    """The user has read ``note``: it does not come again. One that another editor stored for the
    same project meanwhile stays."""
    with contextlib.suppress(OSError):
        path = _file(note.project, backup=note.kind == "backup")
        if _read(path) == note:
            path.unlink(missing_ok=True)


def text(note: ExitNote) -> str:
    """What ``note`` tells the user, with what to do."""
    # The packages of both plugins import this module.
    from xknxeditor.app.plugins.backups.messages import S as BACKUP_S
    from xknxeditor.app.plugins.project.messages import S as PROJECT_S

    if note.kind == "conflict":
        return PROJECT_S.LOCAL_COPY_CONFLICT.format(home=note.project)
    if note.kind == "damaged":
        return PROJECT_S.LOCAL_COPY_DAMAGED_NOT_WRITTEN.format(
            home=note.project, path=note.folder
        )
    if note.kind == "not_written":
        return PROJECT_S.LOCAL_COPY_NOT_WRITTEN.format(
            home=note.project, error=note.error
        )
    return BACKUP_S.NOT_BACKED_UP.format(
        project=note.project, folder=note.folder, error=note.error
    )
