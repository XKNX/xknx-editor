"""An MCP client finds products in the online catalog as the user does in the Online tab."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.catalog import filters as filters_module
from xknxeditor.app.plugins.catalog import online_catalog as oc

_TOOL = "catalog_online_items"
_NAMES = {8: "Gira", 9: "MDT"}
_NOTHING_HIDDEN = {"market": 0, "language": 0, "both": 0}


def _entry(cid: str, name: str, order: str, language: str = "de-DE") -> dict[str, Any]:
    return {
        "Id": cid,
        "CatalogItemName": name,
        "OrderNumber": order,
        "ApplicationIdentifier": [0, 9, 1, 2, 16],
        "CatalogItemDefaultLanguage": language,
    }


# Made up: two markets, and texts in German or French.
_CATALOG: dict[int, dict[str, Any]] = {
    8: {
        "Entries": [_entry("g1", "Dimmer for MDT rails", "2172 00")],
        "Markets": [{"Id": "DE", "CatalogIds": ["g1"]}],
    },
    9: {
        "Entries": [
            _entry("m1", "Dimmer 4-fold", "AKD-0401.02"),
            _entry("m2", "Dimmer 2-fold", "AKD-0201.02"),
            _entry("m3", "Dimmer in Austria", "AKD-0301.02"),
            _entry("m4", "Variateur", "AKD-0501.02", "fr-FR"),
            _entry("m5", "Variateur in Austria", "AKD-0601.02", "fr-FR"),
            _entry("m6", "Dimmer in no market", "AKD-0701.02"),
        ],
        "Markets": [
            {"Id": "DE", "CatalogIds": ["m1", "m2", "m4"]},
            {"Id": "AT", "CatalogIds": ["m1", "m3", "m5"]},
        ],
    },
}


class _Server:
    """The online catalog's server; ``asked`` has every request made to it."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.fails: set[int] = set()

    def get(self, url: str) -> bytes:
        self.asked.append(url)
        if url.endswith("/Manufacturers"):
            ids = "".join(f"<unsignedShort>{i}</unsignedShort>" for i in _CATALOG)
            return f"<ids>{ids}</ids>".encode()
        mid = int(url.rpartition("/")[2])
        if mid in self.fails:
            raise oc.OnlineCatalogError("no route")
        return json.dumps(
            {"ManufacturerId": mid, "ManufacturerName": _NAMES[mid], **_CATALOG[mid]}
        ).encode()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> _Server:
    server = _Server()
    monkeypatch.setattr(oc, "_http_get", server.get)
    # All markets and languages, until a test sets a filter.
    monkeypatch.setattr(filters_module, "load_settings", lambda _name: {"market": ""})
    monkeypatch.setattr(
        filters_module, "change_settings", lambda *_args, **_values: None
    )
    monkeypatch.setattr(filters_module, "product_language", lambda: "de-DE")
    return server


@pytest.fixture
def ctx(tmp_path: Path, server: _Server) -> Iterator[McpContext]:
    ctx = _build_ctx(tmp_path)
    yield ctx
    ctx.api.project.close()


def _ids(result: dict[str, Any]) -> list[str]:
    return [item["id"] for item in result["items"]]


async def test_a_search_finds_what_the_window_finds_without_the_network(
    ctx: McpContext, server: _Server
) -> None:
    catalog = ctx.api.catalog
    async with Client(build_server(ctx)) as client:
        await _data(client, "catalog_refresh_online_index")
        server.asked.clear()
        for words in ("mdt akd", "AKD mdt", "dimmer", "akd-0401.02", "nothing like it"):
            result = await _data(client, _TOOL, search=words)
            window = catalog.search_online_products(words, 300, False)
            assert _ids(result) == [item.id for item in window.items]
            assert result["total"] == result["count"] == window.total
            assert result["hidden"] == _NOTHING_HIDDEN and "note" not in result
        # Over all manufacturers.
        result = await _data(client, _TOOL, search="mdt dimmer")
        assert _ids(result) == ["g1", "m2", "m3", "m1", "m6"]
        assert result["items"][3] == {
            "id": "m1",
            "name": "Dimmer 4-fold",
            "order_number": "AKD-0401.02",
            "downloadable": True,
            "download_block_reason": "",
            "application_manufacturer_id": 9,
            "application_number": 0x0102,
            "application_version": 0x10,
            "manufacturer_id": 9,
            "manufacturer_name": "MDT",
        }
        other, refused = result["items"][0], result["items"][4]
        assert not refused["downloadable"]
        assert refused["download_block_reason"] == "not offered in any market"
        assert (other["manufacturer_id"], other["manufacturer_name"]) == (8, "Gira")

        # With a manufacturer only among its products, also without the network.
        result = await _data(client, _TOOL, search="mdt dimmer", manufacturer_id=8)
        assert (_ids(result), result["total"]) == (["g1"], 1)
        assert "note" not in result
    assert server.asked == []


async def test_a_search_tells_what_the_filters_hide(
    ctx: McpContext, server: _Server
) -> None:
    async with Client(build_server(ctx)) as client:
        await _data(client, "catalog_refresh_online_index")
        filters = ctx.api.catalog.online_filters
        filters.set_market("DE")
        filters.set_only_product_language(True)
        shown = await _data(client, _TOOL, search="akd")
        assert (_ids(shown), shown["total"]) == (["m2", "m1"], 2)
        assert shown["hidden"] == {"market": 2, "language": 1, "both": 1}
        # Only what is hidden of the manufacturer searched counts.
        gira = await _data(client, _TOOL, search="dimmer", manufacturer_id=8)
        assert (_ids(gira), gira["hidden"]) == (["g1"], _NOTHING_HIDDEN)

        every = await _data(client, _TOOL, search="akd", include_hidden=True)
        assert sorted(_ids(every)) == ["m1", "m2", "m3", "m4", "m5", "m6"]
        assert (every["total"], every["hidden"]) == (6, _NOTHING_HIDDEN)
        assert filters.key() == ("DE", "de-DE")  # the window's filters stay set

        # The list of a manufacturer has the products of every market and language.
        listed = await _data(client, _TOOL, manufacturer_id=9)
        assert listed["total"] == 6 and "hidden" not in listed


async def test_a_search_tells_when_the_index_is_missing_or_unfinished(
    ctx: McpContext, server: _Server
) -> None:
    async with Client(build_server(ctx)) as client:
        for scope in ({}, {"manufacturer_id": 9}):
            result = await _data(client, _TOOL, search="akd", **scope)
            assert (result["items"], result["total"]) == ([], 0)
            assert "not fetched yet" in result["note"]
            assert "catalog_refresh_online_index" in result["note"]
        assert server.asked == []

        server.fails = {8}
        await _data(client, "catalog_refresh_online_index")
        server.asked.clear()
        result = await _data(client, _TOOL, search="akd")
        assert result["total"] == 6
        assert "still to be fetched: 1" in result["note"]
        result = await _data(client, _TOOL, search="dimmer", manufacturer_id=8)
        assert result["total"] == 0
        assert "does not have manufacturer 8" in result["note"]
        assert "catalog_refresh_online_index" in result["note"]
        assert server.asked == []


async def test_long_answers_are_read_in_parts(
    ctx: McpContext, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    many = [_entry(f"x{i:03}", f"Relay {i:03}", f"R-{i:03}") for i in range(130)]
    monkeypatch.setitem(_CATALOG, 8, {"Entries": many})
    every = [entry["Id"] for entry in many]
    async with Client(build_server(ctx)) as client:
        await _data(client, "catalog_refresh_online_index")
        # Without a limit a search returns the best 100, and says how many there are.
        result = await _data(client, _TOOL, search="relay")
        assert _ids(result) == every[:100]
        assert (result["count"], result["total"]) == (100, 130)
        for scope in ({"search": "relay"}, {"manufacturer_id": 8}):
            result = await _data(client, _TOOL, offset=100, limit=20, **scope)
            assert _ids(result) == every[100:120]
            assert (result["count"], result["total"]) == (20, 130)
            result = await _data(client, _TOOL, offset=120, **scope)
            assert (_ids(result), result["total"]) == (every[120:], 130)
            for part in ({"offset": -1}, {"limit": 0}):
                with pytest.raises(ToolError, match="offset must be 0 or more"):
                    await client.call_tool(_TOOL, {**scope, **part})
        result = await _data(client, _TOOL, search="relay", limit=120)
        assert result["count"] == 120
        # The list of a manufacturer is complete without a limit, as it always was.
        result = await _data(client, _TOOL, manufacturer_id=8)
        assert (_ids(result), result["count"], result["total"]) == (every, 130, 130)


async def test_a_manufacturer_alone_is_listed_over_the_network_as_before(
    ctx: McpContext, server: _Server
) -> None:
    async with Client(build_server(ctx)) as client:
        result = await _data(client, _TOOL, manufacturer_id=8)
        assert result == {
            "items": [
                {
                    "id": "g1",
                    "name": "Dimmer for MDT rails",
                    "order_number": "2172 00",
                    "downloadable": True,
                    "download_block_reason": "",
                    "application_manufacturer_id": 9,
                    "application_number": 0x0102,
                    "application_version": 0x10,
                }
            ],
            "count": 1,
            "total": 1,
        }
        # A search without a word is none.
        assert await _data(client, _TOOL, manufacturer_id=8, search=" ") == result
        assert [url.rpartition("/")[2] for url in server.asked] == ["8", "8"]
        for arguments in ({}, {"search": ""}, {"search": "  "}):
            with pytest.raises(ToolError, match=r"pass search .*manufacturer_id"):
                await client.call_tool(_TOOL, arguments)
        assert len(server.asked) == 2
