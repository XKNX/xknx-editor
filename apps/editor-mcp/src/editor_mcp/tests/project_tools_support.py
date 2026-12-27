from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data


async def _error(client: Client, tool: str, match: str, **args: Any) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(tool, args)


def _server(tmp_path: Path) -> tuple[Any, Any]:
    ctx = _build_ctx(tmp_path)
    return build_server(ctx), ctx.api.project


async def _device(client: Client, address: str | None = None) -> int:
    products = (await _data(client, "catalog_list_products"))["items"]
    if not products:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        products = (await _data(client, "catalog_list_products"))["items"]
    node_id = (
        await _data(
            client, "project_add_device", product_ref_id=products[0]["product_ref_id"]
        )
    )["node_id"]
    if address is not None:
        await _data(
            client, "project_set_individual_address", node_id=node_id, address=address
        )
    return node_id
