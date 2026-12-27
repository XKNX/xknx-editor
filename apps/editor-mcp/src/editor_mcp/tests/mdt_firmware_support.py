import asyncio
import contextlib

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.project.tests._mdt_firmware_bus import firmware_editor


@pytest.fixture
def editor(tmp_path, monkeypatch):
    with firmware_editor(tmp_path, monkeypatch) as made:
        yield made


@contextlib.asynccontextmanager
async def _client(editor, tmp_path):
    """An MCP client of the editor, whose main thread draws frame after frame meanwhile."""
    folder = tmp_path / "mcp"
    folder.mkdir()
    ctx = _build_ctx(folder)
    ctx.api = editor.api
    ctx.run_on_ui = lambda fn, *, timeout=30.0: editor.main_thread.request(fn).result(
        timeout
    )

    async def frames():
        while True:
            editor.frame()
            await asyncio.sleep(0.001)

    main = asyncio.create_task(frames())
    try:
        async with Client(build_server(ctx)) as client:
            yield client
    finally:
        main.cancel()
