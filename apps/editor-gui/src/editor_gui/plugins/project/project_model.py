"""Adapt the editor's open project to the core project model."""

from __future__ import annotations

from typing import TYPE_CHECKING

from editor_gui.languages import product_text_languages
from xknxeditor.proj import build_project_model as build_core_model
from xknxeditor.proj.core.application_digest import (
    ApplicationDigest,
    application_digest,
)
from xknxeditor.proj.core.export_inputs import ExportInputs

if TYPE_CHECKING:
    from xknxproject.models.knxproject import KNXProject

    from editor_gui.plugins.project.service import ProjectService


class ProjectModelUnavailable(Exception):
    """No project is open, or a background import holds it."""


def build_project_model(
    project: ProjectService, *, tool_version: str, language_code: str | None = None
) -> KNXProject:
    """Collect live editor inputs and build xknxproject's model under the caller's guard."""
    digests: dict[int, ApplicationDigest] = {}
    numbers: dict[int, int] = {}
    language = product_text_languages()
    for device in project.devices:
        if device.app is None:
            continue
        digests[device.node_id] = application_digest(device.app, language)
        for co in device.get_visible_com_objects():
            if co.db_id is not None:
                numbers[co.db_id] = co.number
    inputs = project.model_source_as_exported()
    if inputs is None:
        raise ProjectModelUnavailable("no project is open")
    source, trees, arguments = inputs
    return build_core_model(
        source,
        digests,
        numbers,
        ExportInputs(trees, arguments),
        tool_version=tool_version,
        language_code=language_code,
    )


def prepare_project_model(project: ProjectService) -> None:
    """Warm the program digests on the caller's worker thread."""
    language = product_text_languages()
    for app in {
        id(d.app): d.app for d in project.devices if d.app is not None
    }.values():
        application_digest(app, language)
