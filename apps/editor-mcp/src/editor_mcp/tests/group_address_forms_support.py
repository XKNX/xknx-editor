from __future__ import annotations

from pathlib import Path

from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _data


async def _device(client: Client, tmp_path: Path) -> int:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0]
    return (
        await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
    )["node_id"]


async def _linkable(client: Client, node_id: int) -> str:
    objects = (await _data(client, "project_list_com_objects", node_id=node_id))[
        "items"
    ]
    return next(co["ref_id"] for co in objects if co["linkable"])
