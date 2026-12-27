"""catalog_list_products searches the local catalog as its window does."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.languages import set_product_language
from xknxeditor.app.plugins.catalog.tests.search_words_support import PRODUCTS
from xknxeditor.app.plugins.catalog.tests.translated_names_support import product_file


@pytest.fixture
def product_language() -> Iterator[Callable[[str | None], None]]:
    yield set_product_language
    set_product_language(None)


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


async def test_products_are_listed_and_found_in_the_product_language(
    tmp_path: Path, product_language: Callable[[str | None], None]
) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.api.catalog.import_knxprod_data(product_file())
    german, main = "Tasterschnittstelle 2fach", "Button interface, 2-gang Komfort"
    async with Client(build_server(ctx)) as client:

        async def names(search: str) -> list[tuple[str, str]]:
            listed = await _data(client, "catalog_list_products", name_contains=search)
            return [(item["name"], item["main_name"]) for item in listed["items"]]

        product_language("de-DE")
        assert await names("Tasterschnittstelle") == [(german, main)]
        assert await names("button interface") == [(german, main)]
        # A language the product has not.
        product_language("fr-FR")
        assert await names("button interface") == [(main, main)]
        assert await names("Tasterschnittstelle") == []
