"""catalog_list_products searches the local catalog as its window does."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

from editor_gui.plugins.catalog.tests.test_search_words import PRODUCTS
from editor_gui.plugins.mcp.server import build_server

from .test_server import _build_ctx, _data


@pytest.mark.parametrize(
    ("filters", "refs"),
    [
        ({"name_contains": "MDT AKD"}, ["P-1"]),
        ({"name_contains": "4-fold akd mdt"}, ["P-1"]),
        ({"name_contains": "actuator"}, ["P-2", "P-5"]),
        ({"name_contains": "TXA207C-a2"}, ["P-3"]),
        ({"name_contains": "txa 207c"}, ["P-3"]),
        ({"name_contains": "mdt v2.1"}, ["P-2"]),
        ({"name_contains": "mdt akd berker"}, []),
        ({"name_contains": "actuator", "manufacturer_contains": "mdt"}, ["P-2"]),
        ({"manufacturer_contains": "MDT tech"}, ["P-1", "P-2"]),
        ({"name_contains": " "}, [p.product_ref_id for p in PRODUCTS]),
        ({}, [p.product_ref_id for p in PRODUCTS]),
    ],
)
async def test_the_words_of_a_search_find_products(
    filters: dict[str, str],
    refs: list[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _build_ctx(tmp_path)
    monkeypatch.setattr(ctx.api.catalog, "get_products", lambda: PRODUCTS)
    async with Client(build_server(ctx)) as client:
        listed = await _data(client, "catalog_list_products", **filters)
    assert [item["product_ref_id"] for item in listed["items"]] == refs
    assert listed["count"] == len(refs)
