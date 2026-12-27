from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import Client

from editor_mcp.tests.server_support import _FIXTURE, _data
from xknxeditor.app.plugins.project.program_queue import QueueItem


async def _devices(client: Client, tmp_path: Path, *addresses: str) -> list[int]:
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0]
    node_ids: list[int] = []
    for address in addresses:
        node_id = (
            await _data(
                client, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]
        await _data(
            client, "project_set_individual_address", node_id=node_id, address=address
        )
        node_ids.append(node_id)
    return node_ids


def _item(node_id: int, address: str, **fields: Any) -> QueueItem:
    return QueueItem(
        node_id=node_id, address=address, name="Dimmer", scope=None, **fields
    )
