from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.context import McpContext
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.catalog.tests._catalog_window import Version, knxprod

EXPORT = "catalog_export_knxprod"


@pytest.fixture
def ctx(tmp_path: Path) -> McpContext:
    return _build_ctx(tmp_path)


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    (tmp_path / "out").mkdir()
    return tmp_path / "out" / "out.knxprod"


def _provide(ctx: McpContext, *files: tuple[Version, ...]) -> None:
    for versions in files:
        ctx.api.catalog.import_knxprod_data(knxprod(*versions))


def _lose_file(ctx: McpContext, product: str, program: str) -> None:
    """The stored product file that has ``product`` is gone."""
    source = ctx.api.catalog.get_product_source(product, program)
    assert source is not None
    Path(source[0]).unlink()
    ctx.api.catalog.refresh()


async def _refusal(client: Client, tool: str, **args: Any) -> str:
    result = await client.call_tool(tool, args, raise_on_error=False)
    assert result.is_error
    return result.content[0].text  # type: ignore[union-attr]
