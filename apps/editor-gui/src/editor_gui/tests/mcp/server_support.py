from __future__ import annotations

from typing import TYPE_CHECKING

from xknxeditor.app.plugins.base import PluginAPI

if TYPE_CHECKING:
    from editor_gui.plugins.project.plugin import ProjectPlugin


def _build_project_plugin(api: PluginAPI) -> ProjectPlugin:
    from editor_gui.plugins.project.plugin import ProjectPlugin

    assert api.operations is not None
    api.queue_action = api.operations.enqueue_action
    api.queue_program = api.operations.enqueue_program
    return ProjectPlugin(api)
