"""The catalog tools with products that share a hardware program (the colours of a push button):
each does what it says for the product asked for. The product files are small ones made here."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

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
from editor_mcp.tests.server_support import _data
from xknxeditor.app.plugins.catalog.messages import S
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests._catalog_window import (
    BLACK,
    NEW,
    OLD,
    WHITE,
    Version,
    knxprod,
)


def _exported(path: Path, folder: Path) -> set[Version]:
    """The versions a new catalog gets from the exported file."""
    catalog = CatalogService(folder / "again.xknxcatalog")
    catalog.import_knxprod(path)
    return {
        (p.product_ref_id, p.hardware2program_ref_id) for p in catalog.get_products()
    }


def _entry(product: str, program: str, name: str | None) -> dict[str, str | None]:
    return {
        "product_ref_id": product,
        "hardware2program_ref_id": program,
        "name": name,
    }


@pytest.mark.parametrize("order", [(WHITE, BLACK), (BLACK, WHITE)])
async def test_an_import_names_the_product_that_is_new(
    ctx: McpContext, tmp_path: Path, order: tuple[str, str]
) -> None:
    async with Client(build_server(ctx)) as client:
        for again in (False, True):
            for product in order:
                path = tmp_path / "product.knxprod"
                path.write_bytes(knxprod((product, OLD)))
                added = await _data(client, "catalog_import_product", path=str(path))
                assert added["added_refs"] == ([] if again else [product])
                assert [
                    (v["product_ref_id"], v["hardware2program_ref_id"])
                    for v in added["added_versions"]
                ] == ([] if again else [(product, OLD)])


@pytest.mark.parametrize(("product", "name"), [(WHITE, "White"), (BLACK, "Black")])
async def test_each_product_is_exported_from_its_own_file(
    ctx: McpContext, dest: Path, tmp_path: Path, product: str, name: str
) -> None:
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client,
            EXPORT,
            hardware2program_ref_id=OLD,
            product_ref_id=product,
            dest=str(dest),
        )
    assert result == {
        "hardware2program_ref_id": OLD,
        "product_ref_id": product,
        "dest": str(dest),
        "products": [_entry(product, OLD, name)],
    }
    assert _exported(dest, tmp_path) == {(product, OLD)}


async def test_without_a_product_those_of_several_files_are_joined(
    ctx: McpContext, dest: Path, tmp_path: Path
) -> None:
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, EXPORT, hardware2program_ref_id=OLD, dest=str(dest)
        )
    assert result["products"] == [
        _entry(WHITE, OLD, "White"),
        _entry(BLACK, OLD, "Black"),
    ]
    assert _exported(dest, tmp_path) == {(WHITE, OLD), (BLACK, OLD)}


async def test_without_a_product_the_ones_with_a_file_are_named(
    ctx: McpContext, dest: Path
) -> None:
    _provide(ctx, ((WHITE, OLD), (WHITE, NEW)), ((BLACK, OLD),))
    _lose_file(ctx, BLACK, OLD)
    async with Client(build_server(ctx)) as client:
        told = await _refusal(
            client, EXPORT, hardware2program_ref_id=OLD, dest=str(dest)
        )
    assert told.startswith(S.EXPORT_KNXPROD_UNAVAILABLE.format(name="Black"))
    assert f"hold {WHITE}; pass product_ref_id" in told
    assert BLACK not in told
    assert list(dest.parent.iterdir()) == []


@pytest.mark.parametrize("product", [None, WHITE, BLACK])
async def test_a_file_with_every_product_is_exported_for_each(
    ctx: McpContext, dest: Path, tmp_path: Path, product: str | None
) -> None:
    _provide(ctx, ((WHITE, OLD), (BLACK, OLD), (WHITE, NEW)))
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client,
            EXPORT,
            hardware2program_ref_id=OLD,
            product_ref_id=product,
            dest=str(dest),
        )
    assert result["product_ref_id"] == product
    # Everything in the file, also the version of another hardware program.
    assert result["products"] == [
        _entry(WHITE, OLD, "White"),
        _entry(WHITE, NEW, "White"),
        _entry(BLACK, OLD, "Black"),
    ]
    assert _exported(dest, tmp_path) == {(WHITE, OLD), (BLACK, OLD), (WHITE, NEW)}


async def test_a_single_product_is_exported_without_naming_it(
    ctx: McpContext, dest: Path, tmp_path: Path
) -> None:
    _provide(ctx, ((WHITE, OLD),), ((WHITE, NEW),))
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, EXPORT, hardware2program_ref_id=NEW, dest=str(dest)
        )
    assert result["product_ref_id"] is None
    assert result["products"] == [_entry(WHITE, NEW, "White")]
    assert _exported(dest, tmp_path) == {(WHITE, NEW)}


async def test_a_product_of_another_program_is_not_found(
    ctx: McpContext, dest: Path
) -> None:
    _provide(ctx, ((WHITE, OLD),), ((WHITE, NEW), (BLACK, NEW)))
    async with Client(build_server(ctx)) as client:
        told = await _refusal(
            client,
            EXPORT,
            hardware2program_ref_id=OLD,
            product_ref_id=BLACK,
            dest=str(dest),
        )
    assert "no catalog product" in told and BLACK in told
    assert list(dest.parent.iterdir()) == []


async def test_the_product_left_after_a_deletion_is_not_mistaken(
    ctx: McpContext, dest: Path, tmp_path: Path
) -> None:
    """Deleting one colour leaves the other, whose program is still read from the file of the
    deleted one: that file is not exported as the one left."""
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    async with Client(build_server(ctx)) as client:
        deleted = await _data(client, "catalog_delete_product", product_ref_id=WHITE)
        assert deleted["removed_programs"] == deleted["removed_files"] == []
        listed = (await _data(client, "catalog_list_products"))["items"]
        assert [p["product_ref_id"] for p in listed] == [BLACK]
        await _data(client, EXPORT, hardware2program_ref_id=OLD, dest=str(dest))
        assert _exported(dest, tmp_path) == {(BLACK, OLD)}
        dest.unlink()
        _lose_file(ctx, BLACK, OLD)
        told = await _refusal(
            client, EXPORT, hardware2program_ref_id=OLD, dest=str(dest)
        )
    # Without the advice to ask for the deleted one.
    assert told == S.EXPORT_KNXPROD_UNAVAILABLE.format(name="Black")
    assert list(dest.parent.iterdir()) == []


async def test_a_version_only_the_file_has_is_listed_without_a_name(
    ctx: McpContext, dest: Path
) -> None:
    _provide(ctx, ((WHITE, OLD), (BLACK, OLD)))
    ctx.api.catalog.delete_product(BLACK, OLD)
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client, EXPORT, hardware2program_ref_id=OLD, dest=str(dest)
        )
    assert result["products"] == [
        _entry(WHITE, OLD, "White"),
        _entry(BLACK, OLD, None),
    ]


async def test_the_details_are_those_of_the_program(ctx: McpContext) -> None:
    """They stay the same when the product whose file they came with is deleted."""
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    tool = "catalog_get_product_details"
    async with Client(build_server(ctx)) as client:
        before = await _data(client, tool, hardware2program_ref_id=OLD)
        await _data(client, "catalog_delete_product", product_ref_id=WHITE)
        assert await _data(client, tool, hardware2program_ref_id=OLD) == before
        await _data(client, "catalog_delete_product", product_ref_id=BLACK)
        told = await _refusal(client, tool, hardware2program_ref_id=OLD)
    assert "not in the local catalog" in told


def _add(product: str) -> Callable[[Client], Any]:
    async def add(client: Client) -> int:
        added = await _data(
            client,
            "project_add_device",
            product_ref_id=product,
            hardware2program_ref_id=OLD,
        )
        return added["node_id"]

    return add


def _batch_add(product: str) -> Callable[[Client], Any]:
    async def add(client: Client) -> int:
        done = await _data(
            client,
            "project_batch",
            operations=[{"op": "add_device", "params": {"product_ref_id": product}}],
        )
        return done["results"][0]["result"]["node_id"]

    return add


@pytest.mark.parametrize("add", [_add, _batch_add])
@pytest.mark.parametrize(("product", "order"), [(WHITE, "5192 00"), (BLACK, "5192 01")])
async def test_the_product_asked_for_is_added(
    ctx: McpContext,
    tmp_path: Path,
    add: Callable[[str], Callable[[Client], Any]],
    product: str,
    order: str,
) -> None:
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await add(product)(client)
        device = await _data(client, "project_get_device", node_id=node_id)
    assert device["product_ref_id"] == product
    assert device["hardware2program_ref_id"] == OLD
    assert device["order_number"] == order
