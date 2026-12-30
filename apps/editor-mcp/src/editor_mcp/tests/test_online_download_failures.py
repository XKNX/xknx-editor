"""An online download of several products can bring only some of them (#395): the MCP client reads
which ones are missing and why, instead of only the ones that arrived."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.catalog.online_catalog import (
    OnlineCatalogError,
    OnlineCatalogHTTPError,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.catalog import ProductSummary

_TOOL = "catalog_download_online_products"
_NO_MARKET = OnlineCatalogHTTPError(
    'DownloadProduct: 400 Bad Request - {"Id":"NotInAnyMarket"}', 400
)


class _Online:
    """The online service: refuses every bundle, and the items in ``failing`` on their own."""

    def __init__(self, failing: dict[str, OnlineCatalogError]) -> None:
        self.failing = failing

    def cached_index(self) -> None:
        return None

    def download_product(self, ids: list[str], languages: list[str]) -> bytes:
        if len(ids) > 1:
            raise OnlineCatalogHTTPError("DownloadProduct: 400 Bad Request", 400)
        if (error := self.failing.get(ids[0])) is not None:
            raise error
        return ids[0].encode()


def _server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failing: dict[str, OnlineCatalogError],
) -> Any:
    ctx = _build_ctx(tmp_path)

    def store(data: bytes, **_: Any) -> list[ProductSummary]:
        ref = data.decode()
        return [
            ProductSummary(
                product_ref_id=ref,
                hardware2program_ref_id=f"{ref}_HP",
                name=ref,
                order_number=ref,
                application_id=None,
                application_version=None,
                manufacturer_id="M-0083",
                manufacturer_name="MDT",
            )
        ]

    monkeypatch.setattr(ctx.api.catalog, "_online_client", _Online(failing))
    monkeypatch.setattr(ctx.api.catalog, "_import_knxprod_bytes", store)
    return build_server(ctx)


async def test_the_result_names_the_products_that_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _server(
        tmp_path,
        monkeypatch,
        {
            "SLOW": OnlineCatalogError("DownloadProduct: timed out"),
            "NOWHERE": _NO_MARKET,
        },
    )
    async with Client(server) as client:
        result = await _data(
            client, _TOOL, catalog_item_ids=["ROUTER", "SLOW", "NOWHERE", "DALI"]
        )
    assert result["added_refs"] == ["DALI", "ROUTER"]
    slow, nowhere = result["failed"]
    assert slow == {"catalog_item_id": "SLOW", "error": "DownloadProduct: timed out"}
    assert nowhere["catalog_item_id"] == "NOWHERE"
    assert "catalog_import_product" in nowhere["error"]


async def test_nothing_is_reported_when_every_product_arrives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with Client(_server(tmp_path, monkeypatch, {})) as client:
        result = await _data(client, _TOOL, catalog_item_ids=["ROUTER", "DALI"])
    assert result["added_refs"] == ["DALI", "ROUTER"]
    assert "failed" not in result


async def test_the_error_names_every_product_when_none_arrives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _server(
        tmp_path,
        monkeypatch,
        {
            "SLOW": OnlineCatalogError("DownloadProduct: timed out"),
            "NOWHERE": _NO_MARKET,
        },
    )
    async with Client(server) as client:
        with pytest.raises(ToolError) as caught:
            await client.call_tool(_TOOL, {"catalog_item_ids": ["SLOW", "NOWHERE"]})
    message = str(caught.value)
    assert "SLOW: DownloadProduct: timed out" in message
    assert "NOWHERE: the online catalog offers this product" in message


async def test_an_unreadable_archive_is_named_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    monkeypatch.setattr(ctx.api.catalog, "_online_client", _Online({}))
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError) as caught:
            # The stand-in's archives are no archives, and the real import reads them.
            await client.call_tool(_TOOL, {"catalog_item_ids": ["ROUTER", "DALI"]})
    message = str(caught.value)
    assert "ROUTER: ArchiveError: " in message
    assert "DALI: ArchiveError: " in message


async def test_no_languages_are_the_editors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _server(tmp_path, monkeypatch, {})
    asked: list[list[str]] = []
    download = _Online.download_product

    def record(self: _Online, ids: list[str], languages: list[str]) -> bytes:
        asked.append(languages)
        return download(self, ids, languages)

    monkeypatch.setattr(_Online, "download_product", record)
    async with Client(server) as client:
        await _data(client, _TOOL, catalog_item_ids=["ROUTER"])
        await _data(client, _TOOL, catalog_item_ids=["ROUTER"], language_ids=[])
    assert asked[0] == asked[1] != []


async def test_a_call_that_times_out_does_not_say_that_nothing_arrived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = _server(
        tmp_path, monkeypatch, {"SLOW": OnlineCatalogError("DownloadProduct: refused")}
    )

    def time_out(*_: Any, **__: Any) -> None:
        raise TimeoutError("still running")

    # After the downloads, as when the other products are still being imported.
    monkeypatch.setattr(ProjectService, "refresh_catalog_resolution", time_out)
    async with Client(server) as client:
        with pytest.raises(ToolError, match="still running") as caught:
            await client.call_tool(_TOOL, {"catalog_item_ids": ["SLOW", "ROUTER"]})
    assert "none of the products" not in str(caught.value)
