"""Project files shared by the editor and MCP."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from sqlalchemy.exc import SQLAlchemyError

from xknxeditor.app.plugins.project.local_copy import Choice, LocalCopyConflict, Newer
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.proj import (
    InvalidProjectPassword,
    NewerProject,
    ProjectPasswordRequired,
    ProjectUnreachableError,
)

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from xknxeditor.app.plugins.project.import_failure import ImportReport
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.addressing import GroupAddressStyle
    from xknxeditor.proj.core.import_notes import ImportLoss


def recent_files(raw: object) -> list[str]:
    return (
        [p for p in cast(list[object], raw) if isinstance(p, str)]
        if isinstance(raw, list)
        else []
    )


def add_recent(path: str) -> None:
    data = load_settings("app")
    recent = [p for p in recent_files(data.get("recent_files")) if p != path]
    data["recent_files"] = [path, *recent[:9]]
    save_settings("app", data)


class OpenFailed(Exception):
    """Opening failed, possibly after the previous project was closed."""

    def __init__(self, error: Exception, previous: Path | None, switched: bool) -> None:
        super().__init__(str(error))
        self.error = error
        self.closed = previous if switched else None
        self.switched = switched


@dataclass
class ProjectFiles:
    """User-initiated switches. Internal reopens (e.g. rolling back an import) skip Open Recent."""

    project: ProjectService
    remember: Callable[[str], None] = add_recent
    prepare_views: Callable[[], None] | None = None

    def _opened(self) -> None:
        if self.prepare_views is not None:
            self.prepare_views()
        # The service completes a missing suffix and preserves the spelling of a network home.
        if self.project.path is not None:
            self.remember(str(self.project.path))

    def new(
        self, path: Path, style: GroupAddressStyle, name: str | None = None
    ) -> None:
        with self.project.switching_project():
            self.project.new(
                path, name=name, group_address_style=style, building_name=name
            )
            self._opened()

    def open(
        self,
        path: Path,
        password: str | None = None,
        on_conflict: Choice | None = None,
        newer: Newer | None = None,
    ) -> None:
        project = self.project
        with project.switching_project():
            previous, generation = project.path, project.generation
            try:
                project.open(path, password, on_conflict=on_conflict, newer=newer)
                self._opened()
            except (
                ProjectPasswordRequired,
                InvalidProjectPassword,
                LocalCopyConflict,
                NewerProject,
            ):
                # The caller can ask for the missing answer and retry.
                raise
            except (
                ProjectUnreachableError,
                ValueError,
                SQLAlchemyError,
                OSError,
            ) as exc:
                switched = project.generation != generation
                if switched:
                    # Damage can surface during the build. Never write a damaged copy back.
                    project.close(write_back=False)
                raise OpenFailed(exc, previous, switched) from exc

    def import_knxproj(
        self,
        source: Path,
        dest: Path,
        *,
        password: str | None,
        project_password: str | None,
        cancel: threading.Event | None = None,
        committing: Callable[[], None] | None = None,
        report: ImportReport | None = None,
    ) -> list[ImportLoss]:
        # Keep the database open through the last read, even when the editor exits.
        with self.project.switching_project():
            self.project.import_knxproj(
                source,
                dest,
                password=password,
                project_password=project_password,
                cancel=cancel,
                committing=committing,
                report=report,
            )
            self._opened()
            return self.project.get_import_notes()

    def close(self) -> str | None:
        """Return the write-back result of this close, never that of an earlier one."""
        if not self.project.is_open:
            return None
        self.project.close()
        return self.project.last_write_back
