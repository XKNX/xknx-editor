from __future__ import annotations

from pathlib import Path

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.catalog_shared_program_support import (
    EXPORT,
    _lose_file,
    _provide,
    _refusal,
)
from editor_mcp.tests.catalog_shared_program_support import ctx as ctx
from editor_mcp.tests.catalog_shared_program_support import dest as dest
from fastmcp import Client

from editor_gui.plugins.catalog.plugin import CatalogPlugin
from xknxeditor.app.plugins.catalog.messages import S
from xknxeditor.app.plugins.catalog.tests._catalog_window import BLACK, OLD, WHITE


async def test_a_product_without_its_file_is_refused_as_in_the_window(
    ctx: McpContext, dest: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The file of the program of both colours, the white one's, is still there.
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    _lose_file(ctx, BLACK, OLD)
    dest.write_bytes(b"an earlier export")
    async with Client(build_server(ctx)) as client:
        told = await _refusal(
            client,
            EXPORT,
            hardware2program_ref_id=OLD,
            product_ref_id=BLACK,
            dest=str(dest),
        )
    assert told == S.EXPORT_KNXPROD_UNAVAILABLE.format(name="Black")
    assert dest.read_bytes() == b"an earlier export"
    assert list(dest.parent.iterdir()) == [dest]

    # The window's answer for the same product.
    refused: list[str] = []
    monkeypatch.setattr(
        type(ctx.api), "tell_refused", lambda _api, t: refused.append(t)
    )
    (black,) = (p for p in ctx.api.catalog.get_products() if p.product_ref_id == BLACK)
    CatalogPlugin(ctx.api)._export_product(black, str(dest))  # pyright: ignore[reportPrivateUsage]
    assert refused == [told]
    assert dest.read_bytes() == b"an earlier export"
