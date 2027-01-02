"""Adapt the editor's open project to the core project model."""

from __future__ import annotations

import os
import shutil
import sqlite3
import weakref
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import TYPE_CHECKING, Any

from xknxeditor.app.languages import product_text_languages
from xknxeditor.prod.errors import ImportCancelled, check_cancelled
from xknxeditor.prod.gc_pause import short_lived

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from threading import Event

    from xknxproject.models.knxproject import KNXProject

    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.backups.store import BackupError
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.project.project_diff import DiffResult
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.application_digest import ApplicationDigest
    from xknxeditor.proj.core.export_inputs import ExportCacheRows, ExportInputs
    from xknxeditor.proj.core.service import FunctionCandidate


class ProjectModelUnavailable(Exception):
    """No project is open, or a background import holds it."""


@dataclass(frozen=True)
class BuiltProjectModel:
    data: dict[str, Any]
    export_cache: ExportCacheRows


@dataclass(frozen=True)
class EvaluatedExport:
    """What an archive export needs of the devices, with what the open project takes over."""

    inputs: ExportInputs
    export_cache: ExportCacheRows
    # The devices whose first evaluation changed values (see ``Device.calculate_anew``).
    calculated: frozenset[int]
    # The devices whose application could not be loaded.
    unloaded: frozenset[int] = frozenset()


@dataclass(frozen=True)
class ProjectModelSnapshot:
    """The committed project to copy and evaluate with private sessions and devices."""

    path: Path
    password: str | None = field(repr=False)
    catalog: Callable[[], CatalogService]
    language: str
    calculated_devices: frozenset[int]
    # The project's file at ``path``, to notice another one put in its place. None for a copy.
    file: os.stat_result | None = field(default=None, repr=False)
    # Why there is no copy at ``path``: evaluating the project raises it.
    error: BackupError | None = None
    scratch: Path | None = None

    def with_own_copy(self, copy_to: Callable[[Path], None]) -> ProjectModelSnapshot:
        """This snapshot with a copy of the project written by ``copy_to``, which is deleted
        with the snapshot."""
        from xknxeditor.app.plugins.backups.store import BackupError

        try:
            folder = Path(mkdtemp(prefix="xknx_model_", dir=self.scratch))
            own = replace(self, path=folder / "project.xknx", file=None)
            weakref.finalize(own, shutil.rmtree, folder, ignore_errors=True)
            copy_to(own.path)
        except (OSError, sqlite3.Error) as e:
            return replace(self, error=BackupError(str(e)))
        return own

    def settled(self, cancel: Event) -> ProjectModelSnapshot:
        """This snapshot with a copy of its own, made here from the project's file, on any
        thread. The project may have changed since the snapshot was taken."""
        if self.error is not None:
            raise self.error
        if self.file is None:
            return self
        own = self.with_own_copy(lambda path: self._copy_file(path, cancel))
        if own.error is not None:
            raise own.error
        return own

    def _copy_file(self, path: Path, cancel: Event) -> None:
        """Copy the project to ``path``."""
        from xknxeditor.app.plugins.backups.messages import S as BACKUP_S
        from xknxeditor.app.plugins.backups.store import BackupError, snapshot, still_at

        check_cancelled(cancel)
        snapshot(
            self.path, path, progress=lambda _done, _total: check_cancelled(cancel)
        )
        if self.file is not None and not still_at(self.path, self.file):
            raise BackupError(BACKUP_S.FILE_REPLACED.format(name=self.path))
        check_cancelled(cancel)

    def build(self, cancel: Event) -> BuiltProjectModel:
        """The project model."""
        from xknxeditor.app import __version__
        from xknxeditor.proj.core.project_model import CREATED_BY

        def build(project: ProjectService) -> dict[str, Any]:
            return dict(
                build_project_model(
                    project,
                    tool_version=f"{CREATED_BY} {__version__}",
                    product_languages=self.language,
                    cancel=cancel,
                )
            )

        return BuiltProjectModel(*self._evaluate(cancel, build))

    def evaluate_export(
        self, cancel: Event, progress: Callable[[int, int], None]
    ) -> EvaluatedExport:
        """The evaluated inputs for an archive export. ``progress`` is told how many devices are
        evaluated, of how many."""

        def evaluate(
            project: ProjectService,
        ) -> tuple[ExportInputs, frozenset[int], frozenset[int]]:
            # Building the devices can store calculated values, which the rows read next then
            # have.
            total = len(project.devices)
            done = 0

            def before_each(_device: Device) -> None:
                nonlocal done
                progress(done, total)
                done += 1

            inputs = project.export_inputs(before_each)
            progress(total, total)
            unloaded = frozenset(d.node_id for d in project.unloaded_devices)
            return inputs, project.calculated_devices(), unloaded

        (inputs, calculated, unloaded), updates = self._evaluate(cancel, evaluate)
        return EvaluatedExport(inputs, updates, calculated, unloaded)

    def function_candidates(self, cancel: Event) -> list[FunctionCandidate]:
        """The building functions to suggest (see ``ProjectService.function_candidates``)."""
        return self._evaluate(cancel, lambda project: project.function_candidates())[0]

    def preview_edits[T](
        self,
        cancel: Event,
        edit: Callable[[ProjectService], T],
        busy: Mapping[int | None, str],
    ) -> tuple[T, DiffResult]:
        """Make edits on a private copy: what ``edit`` gives, and how they change the project
        (``current`` is before them, ``other`` after). ``busy`` tells which devices are being
        programmed, and why an edit of theirs is refused (None: that any is). The snapshot must
        have a copy of its own (:meth:`settled`), which the edits are compared with."""
        from xknxeditor.app.concurrency import raise_on_refusal
        from xknxeditor.app.plugins.project.project_diff import DiffCanceled
        from xknxeditor.proj import ProjectService as CoreProjectService

        def run(project: ProjectService) -> tuple[T, DiffResult]:
            assert self.file is None
            project.set_programming_guard(busy.get)
            project.keep_ids_unique()
            token = raise_on_refusal.set(True)
            try:
                made = edit(project)
            finally:
                raise_on_refusal.reset(token)
            check_cancelled(cancel)
            before = CoreProjectService()
            before_id = before.open(self.path, self.password)
            try:
                return made, project.changes_since(before, before_id, cancel.is_set)
            except DiffCanceled as exc:
                raise ImportCancelled from exc
            finally:
                before.close(before_id)

        return self._evaluate(cancel, run)[0]

    def _evaluate[T](
        self, cancel: Event, evaluate: Callable[[ProjectService], T]
    ) -> tuple[T, ExportCacheRows]:
        """What ``evaluate`` gives for a private copy of the project, and the export inputs
        evaluated for it. The copy is freed again: unlike the open project, it is not left out
        of the garbage collections."""
        with short_lived():
            try:
                return self._evaluate_copy(cancel, evaluate)
            except Exception as exc:
                # The traceback refers to the copy, which would then outlast the collection.
                failure = exc.with_traceback(None)
        raise failure

    def _evaluate_copy[T](
        self, cancel: Event, evaluate: Callable[[ProjectService], T]
    ) -> tuple[T, ExportCacheRows]:
        from xknxeditor.app.plugins.base import Logger
        from xknxeditor.app.plugins.logger.service import SilentLog
        from xknxeditor.app.plugins.project.service import ProjectService

        if self.error is not None:
            raise self.error
        with TemporaryDirectory(prefix="xknx_model_", dir=self.scratch) as folder:
            path = Path(folder) / "project.xknx"
            self._copy_file(path, cancel)
            catalog = self.catalog()
            project = ProjectService(catalog)
            project.set_logger(Logger(SilentLog(), "project_model"))
            project.build_cancelled = cancel.is_set
            try:
                project.open_model_snapshot(
                    path, self.password, self.calculated_devices
                )
                previous = project.model_export_cache()
                result = evaluate(project)
                updates = {
                    device: row
                    for device, row in project.model_export_cache().items()
                    if previous.get(device) != row
                }
                return result, updates
            finally:
                try:
                    project.close_model_snapshot()
                finally:
                    catalog.close_snapshot_catalog()


def build_project_model(
    project: ProjectService,
    *,
    tool_version: str,
    language_code: str | None = None,
    product_languages: str | None = None,
    cancel: Event | None = None,
) -> KNXProject:
    """Collect live editor inputs and build xknxproject's model under the caller's guard."""
    # The Home Assistant service imports this module at startup; the model's xknxproject
    # import waits until a model is built.
    from xknxeditor.proj import build_project_model as build_core_model
    from xknxeditor.proj.core.application_digest import application_digest

    digests: dict[int, ApplicationDigest] = {}
    numbers: dict[int, int] = {}
    language = (
        product_text_languages() if product_languages is None else product_languages
    )

    def describe(device: Device) -> None:
        check_cancelled(cancel)
        if device.app is None:
            return
        digests[device.node_id] = application_digest(device.app, language)
        for co in device.get_visible_com_objects():
            if co.db_id is not None:
                numbers[co.db_id] = co.number

    # Building the devices can store calculated values, which the rows read next then have.
    _ = project.devices
    check_cancelled(cancel)
    inputs = project.model_source_as_exported(describe)
    if inputs is None:
        raise ProjectModelUnavailable("no project is open")
    source, export_inputs = inputs
    check_cancelled(cancel)
    return build_core_model(
        source,
        digests,
        numbers,
        export_inputs,
        tool_version=tool_version,
        language_code=language_code,
    )
