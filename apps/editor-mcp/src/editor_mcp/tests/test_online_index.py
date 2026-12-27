"""An MCP client fetches the online catalog as the button does, and sees how old its index is."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app import master_data
from xknxeditor.app.plugins.catalog import online_catalog as oc

_OLD = "2026-01-01T00:00:00+00:00"


class _Online:
    """The online catalog's server, with two manufacturers."""

    def __init__(self) -> None:
        self.asked: list[int] = []
        self.product = "Old"
        self.fails: set[int] = set()

    def get(self, url: str) -> bytes:
        if url.endswith("/Manufacturers"):
            return b"<ids><unsignedShort>8</unsignedShort><unsignedShort>9</unsignedShort></ids>"
        mid = int(url.rpartition("/")[2])
        self.asked.append(mid)
        if mid in self.fails:
            raise oc.OnlineCatalogError("no route")
        entry = {"Id": f"CI-{mid}", "CatalogItemName": self.product, "OrderNumber": "1"}
        return json.dumps({"ManufacturerId": mid, "Entries": [entry]}).encode()


async def test_the_index_is_fetched_anew_and_tells_its_age(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    online = _Online()
    monkeypatch.setattr(oc, "_http_get", online.get)
    monkeypatch.setattr(
        master_data,
        "master_xml_bytes",
        lambda: b'<KNX><Manufacturer KnxManufacturerId="8" Name="Gira"/></KNX>',
    )
    ctx = _build_ctx(tmp_path)
    catalog = ctx.api.catalog
    async with Client(build_server(ctx)) as client:
        status = await _data(client, "catalog_online_index_status")
        assert status == {
            "manufacturers": 0,
            "products": 0,
            "fetched_at": None,
            "remaining": 0,
            "fetching": None,
        }
        result = await _data(client, "catalog_refresh_online_index")
        assert result["finished"] and result["products"] == 2 and online.asked == [8, 9]
        assert [m.name for m in catalog.online_manufacturers() or []] == [
            "Gira",
            "M-0009",
        ]

        online.product = "New"
        path = next(tmp_path.rglob("online_catalog_index.json"))
        cache = json.loads(path.read_bytes())
        cache["fetched_at"] = _OLD
        cache["progress"]["dates"] = {"8": _OLD, "9": _OLD}
        path.write_text(json.dumps(cache), "utf-8")
        catalog.__dict__.pop("_online_client")  # as after a restart
        status = await _data(client, "catalog_online_index_status")
        assert status["fetched_at"] == _OLD

        # Out of time before the first manufacturer: the next call goes on.
        online.asked.clear()
        result = await _data(client, "catalog_refresh_online_index", max_seconds=1e-9)
        assert (result["finished"], result["remaining"]) == (False, 2)
        assert (online.asked, result["fetched_at"]) == ([], _OLD)
        online.fails = {9}
        result = await _data(client, "catalog_refresh_online_index")
        assert (result["finished"], result["failed"]) == (False, 1)
        assert result["fetched_at"] == _OLD
        online.fails = set()
        result = await _data(client, "catalog_refresh_online_index")
        assert result["finished"] and online.asked == [8, 9, 9]
        assert result["fetched_at"] > _OLD
        assert catalog.search_online_products("new")[1] == 2

        monkeypatch.setattr(catalog, "online_index_progress", lambda: (1, 2))
        status = await _data(client, "catalog_online_index_status")
        assert status["fetching"] == {"done": 1, "total": 2}
        with pytest.raises(ToolError, match="max_seconds"):
            await client.call_tool("catalog_refresh_online_index", {"max_seconds": 0})
    ctx.api.project.close()
