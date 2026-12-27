from __future__ import annotations

from pathlib import Path

from editor_mcp.context import McpContext
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.connection.session import ConnectionSession


def _ctx(tmp_path: Path) -> tuple[McpContext, list[int]]:
    """Count saves made by the in-memory connection session."""
    saves: list[int] = []

    class Session(ConnectionSession):
        def save_settings(self) -> None:
            saves.append(len(self.controller.configured_connections))

    ctx = _build_ctx(tmp_path)
    ctx.live_connection = Session(ctx.api).controller
    return ctx, saves
