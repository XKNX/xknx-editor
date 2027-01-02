"""Programming a router over MCP, without the editor's operations queue."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.tests._couplers import add, write_products
from xknxeditor.download.download import DownloadResult
from xknxeditor.proj.models import Installation


async def test_a_partial_download_writes_a_missing_backbone_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project of an earlier version has none for a router commissioned securely."""
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    write_products(tmp_path / "couplers.knxprod")
    written: list[Any] = []

    def program(*_args: Any, **options: Any) -> Future[Any]:
        written.append(options["ip_secure"])
        done: Future[Any] = Future()
        done.set_result(DownloadResult(tool_key_loaded=True, secured=True))
        return done

    async with Client(build_server(ctx)) as client:
        await _data(
            client, "catalog_import_product", path=str(tmp_path / "couplers.knxprod")
        )
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        project.set_project_password("secret")
        node_id = add(project, "secure tunnel router")
        assert project._pid is not None
        session = project._svc._state(project._pid).session
        installation = session.query(Installation).one()
        attributes = dict(installation.extra_attributes or {})
        del attributes["IPRoutingBackboneKey"]
        installation.extra_attributes = attributes
        session.commit()
        project.record_download(node_id, "full")
        monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
        monkeypatch.setattr(ctx.api.connection, "program_device", program)
        await _data(
            client, "connection_program_device", node_id=node_id, scope="PARTIAL"
        )
    backbone = project.secure_backbone()
    assert backbone is not None
    assert [config.backbone_key for config in written] == [backbone[0]]
    assert project.pending_downloads() == {}
