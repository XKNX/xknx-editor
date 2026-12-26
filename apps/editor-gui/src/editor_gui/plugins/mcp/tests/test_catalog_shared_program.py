"""The catalog tools with products that share a hardware program (the colours of a push button):
each does what it says for the product asked for. The product files are small ones made here."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_gui.plugins.catalog.messages import S
from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.tests._catalog_window import (
    BLACK,
    NEW,
    OLD,
    WHITE,
    Version,
    knxprod,
)
from editor_gui.plugins.mcp.context import McpContext
from editor_gui.plugins.mcp.server import build_server

from .test_server import _build_ctx, _data

EXPORT = "catalog_export_knxprod"


@pytest.fixture
def ctx(tmp_path: Path) -> McpContext:
    return _build_ctx(tmp_path)


@pytest.fixture
def dest(tmp_path: Path) -> Path:
    (tmp_path / "out").mkdir()
    return tmp_path / "out" / "out.knxprod"


def _provide(ctx: McpContext, *files: tuple[Version, ...]) -> None:
    for versions in files:
        ctx.api.catalog.import_knxprod_data(knxprod(*versions))


def _exported(path: Path, folder: Path) -> set[Version]:
    """The versions a new catalog gets from the exported file."""
    catalog = CatalogService(folder / "again.xknxcatalog")
    catalog.import_knxprod(path)
    return {
        (p.product_ref_id, p.hardware2program_ref_id) for p in catalog.get_products()
    }


async def _refusal(client: Client, tool: str, **args: Any) -> str:
    result = await client.call_tool(tool, args, raise_on_error=False)
    assert result.is_error
    return result.content[0].text  # type: ignore[union-attr]


def _entry(product: str, program: str, name: str | None) -> dict[str, str | None]:
    return {
        "product_ref_id": product,
        "hardware2program_ref_id": program,
        "name": name,
    }


async def test_a_product_the_file_lacks_is_refused_as_in_the_window(
    ctx: McpContext, dest: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The program of both colours is read from the file it came with first: the white one's.
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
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


async def test_the_product_the_file_holds_is_exported(
    ctx: McpContext, dest: Path, tmp_path: Path
) -> None:
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    async with Client(build_server(ctx)) as client:
        result = await _data(
            client,
            EXPORT,
            hardware2program_ref_id=OLD,
            product_ref_id=WHITE,
            dest=str(dest),
        )
    assert result == {
        "hardware2program_ref_id": OLD,
        "product_ref_id": WHITE,
        "dest": str(dest),
        "products": [_entry(WHITE, OLD, "White")],
    }
    assert _exported(dest, tmp_path) == {(WHITE, OLD)}


async def test_without_a_product_the_ones_the_file_holds_are_named(
    ctx: McpContext, dest: Path
) -> None:
    _provide(ctx, ((WHITE, OLD), (WHITE, NEW)), ((BLACK, OLD),))
    async with Client(build_server(ctx)) as client:
        told = await _refusal(
            client, EXPORT, hardware2program_ref_id=OLD, dest=str(dest)
        )
    assert told.startswith(S.EXPORT_KNXPROD_UNAVAILABLE.format(name="Black"))
    assert f"holds {WHITE}; pass product_ref_id" in told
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
    ctx: McpContext, dest: Path
) -> None:
    """Deleting one colour leaves the other, whose program is still read from the file of the
    deleted one: that file is not exported as the one left."""
    _provide(ctx, ((WHITE, OLD),), ((BLACK, OLD),))
    async with Client(build_server(ctx)) as client:
        deleted = await _data(client, "catalog_delete_product", product_ref_id=WHITE)
        assert deleted["removed_programs"] == deleted["removed_files"] == []
        listed = (await _data(client, "catalog_list_products"))["items"]
        assert [p["product_ref_id"] for p in listed] == [BLACK]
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
