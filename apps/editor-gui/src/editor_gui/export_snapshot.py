"""Copy the project for an export at the click, and evaluate the copy on the export's worker."""

from __future__ import annotations

import tempfile
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from editor_gui.plugins.backups.store import snapshot as snapshot_project
from editor_gui.strings import S
from xknxeditor.proj import ExportCancelled, ExportInputs

if TYPE_CHECKING:
    from collections.abc import Callable
    from threading import Event

    from editor_gui.concurrency import MainThreadExecutor
    from editor_gui.plugins.project.project_model import (
        EvaluatedExport,
        ProjectModelSnapshot,
    )
    from editor_gui.plugins.project.service import ProjectService


class OtherProjectOpen(Exception):
    """The project an export was asked for is not open any more."""


@dataclass
class ExportSnapshot:
    source: Path
    program_refs: set[str]
    password: str | None = field(repr=False)
    directory: tempfile.TemporaryDirectory[str] = field(repr=False)
    model: ProjectModelSnapshot = field(repr=False)
    project: ProjectService = field(repr=False)
    session: int

    # The devices the open project could not load either.
    unloaded: frozenset[int] = frozenset()
    # The couplers with an outdated filter table, as the open project tells them: the copy is
    # opened anew.
    outdated_couplers: frozenset[int] = frozenset()
    evaluated: EvaluatedExport | None = field(default=None, init=False, repr=False)

    def evaluate(
        self, cancel: Event, report: Callable[[float | None, str], None]
    ) -> ExportInputs:
        """Evaluate the devices of the copy, on the export's worker. Raises
        :class:`ExportCancelled` once ``cancel`` is set."""

        def progress(done: int, total: int) -> None:
            if total and not cancel.is_set():
                text = S.PROGRESS_DEVICES.format(done=done, total=total)
                report(done / total, text)

        try:
            evaluated = self.model.evaluate_export(cancel, progress)
        except Exception as exc:
            # The build of the copy stops with exceptions of its own.
            if cancel.is_set():
                raise ExportCancelled from exc
            raise
        if evaluated.unloaded - self.unloaded:
            # The copy reads the catalog later than the open project did.
            raise ValueError(
                "a product of the project was deleted from the catalog meanwhile"
            )
        self.evaluated = evaluated
        return replace(evaluated.inputs, outdated_couplers=self.outdated_couplers)

    def finish(self, main_thread: MainThreadExecutor) -> None:
        """Remove the copy at the end of the export. The open project takes over what an
        evaluation of its own would have left in it, while it is still the one exported: only
        now, because its lock would hide the products from the export."""
        self.cleanup()
        if (evaluated := self.evaluated) is None:
            return

        def take_over(action: Callable[[ProjectService], None]) -> None:
            def run() -> None:
                if self.project.download_generation == self.session:
                    action(self.project)

            main_thread.submit(run)

        take_over(lambda p: p.store_model_export_cache(evaluated.export_cache))
        # One device a request: a frame does not wait for all of them.
        for node_id in evaluated.calculated:
            take_over(lambda p, node_id=node_id: p.calculate_first(node_id))

    def cleanup(self) -> None:
        self.directory.cleanup()


def capture_export(
    project: ProjectService, lock: AbstractContextManager[object], session: int
) -> ExportSnapshot:
    """Copy the database, with what evaluating it needs, under the shared project lock. ``session``
    is the project session (``ProjectService.download_generation``) the export was asked for in:
    raises :class:`OtherProjectOpen` when it is over."""
    directory = tempfile.TemporaryDirectory(prefix="xknx_export_")
    try:
        with lock:
            if project.download_generation != session:
                raise OtherProjectOpen
            source = project.working_path
            if source is None:
                raise ValueError("No project open")
            refs = project.program_refs()
            model = project.capture_model_snapshot()
            if model is None:
                raise ValueError("No project open")
            unloaded = frozenset(d.node_id for d in project.unloaded_devices)
            outdated_couplers = project.couplers_needing_download()
            password = project.project_password
            database = Path(directory.name) / "project.xknx"
            snapshot_project(source, database)
        return ExportSnapshot(
            database,
            refs,
            password,
            directory,
            replace(model, path=database),
            project,
            session,
            unloaded,
            outdated_couplers,
        )
    except BaseException:
        directory.cleanup()
        raise
