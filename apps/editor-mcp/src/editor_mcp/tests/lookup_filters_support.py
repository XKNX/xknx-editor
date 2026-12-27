from __future__ import annotations

from pathlib import Path

from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _data


async def _project_with_device(client: Client, tmp_path: Path) -> int:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0][
        "product_ref_id"
    ]
    return (await _data(client, "project_add_device", product_ref_id=product))[
        "node_id"
    ]
