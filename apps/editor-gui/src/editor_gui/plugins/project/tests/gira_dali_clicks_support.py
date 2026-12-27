from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import ProgramQueue


def _queued_plugin(window_project: Any, connection: Any) -> Any:
    """The project plugin with its real queue in front of ``connection``."""
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(
        connection=connection, main_thread=None, project=window_project
    )
    plugin.operations = OperationsService.__new__(OperationsService)
    plugin.operations._api = plugin._api
    plugin.operations.program_queue = ProgramQueue(
        is_busy=lambda: False,
        start=plugin.operations._start_program,
        on_finished=plugin.operations._on_operation_finished,
        error_text=plugin.operations.program_error_text,
    )
    return plugin
