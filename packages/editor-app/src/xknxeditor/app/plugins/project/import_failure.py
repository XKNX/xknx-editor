"""Why an ETS project could not be imported, and what the failed import left behind."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path

from xknxeditor.app.plugins.project.local_copy import tells_damage
from xknxeditor.proj import ProjectStorageError


class ImportReplacesSource(ProjectStorageError):
    """The new project would take the place of the file it is imported from."""


class ImportProblem(Enum):
    DAMAGED = auto()
    NO_PROJECT = auto()  # another kind of archive
    UNREADABLE = auto()  # gone, or the system does not let it be read
    REPLACES_SOURCE = auto()
    NOT_SAVED = auto()  # a full disk, a file in use, no permission
    UNEXPECTED = auto()
    # The new project was in its place already.
    AFTERWARDS = auto()


@dataclass
class ImportReport:
    """What a failed import did to the files, filled in while it runs. Whoever passes one tells
    the user what is in it: the log entries about it are then marked as shown."""

    # The new project has taken its place and was opened.
    installed: bool = False
    # Where the file is kept that was there before, when it could not be put back completely.
    kept: list[Path] = field(default_factory=list[Path])
    # An unfinished project file that could not be deleted.
    unfinished: Path | None = None
    # The project open before, when it could not be opened again.
    not_reopened: Path | None = None


def problem_of(error: Exception, report: ImportReport) -> ImportProblem:
    """Which advice fits ``error``, raised by an import."""
    # Imported here: they pull in xknxproject, which start-up does not need.
    from sqlalchemy.exc import DBAPIError
    from xknxproject.exceptions import UnexpectedFileContent

    from xknxeditor.proj.core.knxproj_import import NoProjectInFile, SourceUnreadable

    if report.installed:
        return ImportProblem.AFTERWARDS
    if isinstance(error, NoProjectInFile):
        return ImportProblem.NO_PROJECT
    if isinstance(error, UnexpectedFileContent):
        return ImportProblem.DAMAGED
    if isinstance(error, SourceUnreadable):
        return ImportProblem.UNREADABLE
    if isinstance(error, ImportReplacesSource):
        return ImportProblem.REPLACES_SOURCE
    cause = error.orig if isinstance(error, DBAPIError) else error
    if isinstance(cause, sqlite3.Error):
        # Only an error of the disk or of the access to the file.
        return (
            ImportProblem.UNEXPECTED if tells_damage(cause) else ImportProblem.NOT_SAVED
        )
    if isinstance(cause, (ProjectStorageError, OSError)):
        return ImportProblem.NOT_SAVED
    return ImportProblem.UNEXPECTED
