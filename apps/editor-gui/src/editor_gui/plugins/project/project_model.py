"""Adapt the editor's open project to the core project model."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from editor_gui.languages import product_text_languages
from xknxeditor.prod.errors import check_cancelled
from xknxeditor.prod.gc_pause import short_lived

if TYPE_CHECKING:
    from collections.abc import Callable
    from threading import Event

    from xknxproject.models.knxproject import KNXProject

    from editor_gui.device import Device
    from editor_gui.plugins.catalog.service import CatalogService
    from editor_gui.plugins.project.service import ProjectService
    from xknxeditor.proj.core.application_digest import ApplicationDigest
    from xknxeditor.proj.core.export_inputs import ExportCacheRows


class ProjectModelUnavailable(Exception):
    """No project is open, or a background import holds it."""


@dataclass(frozen=True)
class BuiltProjectModel:
    data: dict[str, Any]
    export_cache: ExportCacheRows


@dataclass(frozen=True)
class ProjectModelSnapshot:
    """The committed project to copy and evaluate with private sessions and devices."""

    path: Path
    password: str | None = field(repr=False)
    catalog: Callable[[], CatalogService]
    language: str
    calculated_devices: frozenset[int]

    def build(self, cancel: Event) -> BuiltProjectModel:
        """The model of a private copy of the project, which is freed again: unlike the open
        project, it is not left out of the garbage collections."""
        with short_lived():
            try:
                return self._build(cancel)
            except Exception as exc:
                # The traceback refers to the copy, which would then outlast the collection.
                failure = exc.with_traceback(None)
        raise failure

    def _build(self, cancel: Event) -> BuiltProjectModel:
        from editor_gui import __version__
        from editor_gui.plugins.backups.store import snapshot
        from editor_gui.plugins.base import Logger
        from editor_gui.plugins.logger.service import LogService
        from editor_gui.plugins.project.service import ProjectService
        from xknxeditor.proj.core.project_model import CREATED_BY

        with TemporaryDirectory(prefix="xknx_model_") as folder:
            path = Path(folder) / "project.xknx"
            check_cancelled(cancel)
            snapshot(
                self.path, path, progress=lambda _done, _total: check_cancelled(cancel)
            )
            check_cancelled(cancel)
            catalog = self.catalog()
            project = ProjectService(catalog)
            project.set_logger(Logger(LogService(), "project_model"))
            project.build_cancelled = cancel.is_set
            try:
                project.open_model_snapshot(
                    path, self.password, self.calculated_devices
                )
                previous = project.model_export_cache()
                model = build_project_model(
                    project,
                    tool_version=f"{CREATED_BY} {__version__}",
                    product_languages=self.language,
                    cancel=cancel,
                )
                updates = {
                    device: row
                    for device, row in project.model_export_cache().items()
                    if previous.get(device) != row
                }
                return BuiltProjectModel(dict(model), updates)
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
