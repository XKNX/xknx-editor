from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.tests.mcp.server_support import _build_project_plugin
from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem


def _setup(tmp_path: Path) -> tuple[Any, Any, ProjectPlugin, dict[int, Future[Any]]]:
    ctx = _build_ctx(tmp_path)
    plugin = _build_project_plugin(ctx.api)
    started: dict[int, Future[Any]] = {}

    def start(item: QueueItem) -> Future[Any]:
        started[item.node_id] = Future()
        return started[item.node_id]

    plugin.operations.program_queue = ProgramQueue(is_busy=lambda: False, start=start)  # pyright: ignore[reportPrivateUsage]
    return ctx, build_server(ctx), plugin, started
