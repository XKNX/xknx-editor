from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.program_queue import (
    OperationState,
    QueueItem,
    TestView,
)
from xknxeditor.download.preflight import PreflightReport

_DRIVEN = {0x200: 0x01}


class _Queue:
    """Ends every test at once, with ``report`` or in ``state``."""

    def __init__(self) -> None:
        self.report = PreflightReport((), ())
        self.state = OperationState.FINISHED
        self.message: str | None = None
        self.driven = _DRIVEN
        self.state_key: Callable[[], str] = str
        self.during: Callable[[], object] = lambda: None
        self.on_program: Callable[..., QueueItem] = self.program

    def program(self, node_id: int, scope: Any, **options: Any) -> QueueItem:
        item = QueueItem(node_id, "1.1.5", "D", scope, ended=Future(), **options)
        item.test_view = TestView(set(), self.driven, self.state_key())
        self.during()
        item.state, item.message = self.state, self.message
        if self.state is OperationState.FINISHED:
            item.result = self.report
        assert item.ended is not None
        item.ended.set_result(item)
        return item


@pytest_asyncio.fixture
async def evaluate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[_Queue, Any, Callable[[], Any]]]:
    ctx = _build_ctx(tmp_path)
    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    queue = _Queue()
    queue.state_key = ctx.api.project.state_key
    ctx.api.queue_program = lambda *args, **options: queue.on_program(*args, **options)
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        added = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        node_id = added["node_id"]
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.5"
        )

        async def run() -> Any:
            return await _data(client, "connection_evaluate_device", node_id=node_id)

        yield queue, ctx.api.project, run
