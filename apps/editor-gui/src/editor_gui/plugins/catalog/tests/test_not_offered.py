"""A product no market of the online catalog offers (#449): the list says so instead of "(plugin
required)", and the server's refusal ("NotInAnyMarket") is explained with the way to load the
product instead."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from fastmcp.exceptions import ToolError
from imgui_bundle import imgui

from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.catalog.ui.panel import CatalogPanel, _online_hint
from editor_gui.strings import S as APP_S
from xknxeditor.app.plugins.catalog.online_catalog import (
    OnlineCatalogHTTPError,
    parse_catalog_items,
)

_REFUSAL = (
    "https://onlinecatalog.knx.org/Download/DownloadProduct: 400 Bad Request - "
    '{"Message":"Download not allowed","Id":"NotInAnyMarket"}'
)
_INDEX = b"""{
    "ManufacturerId": 131,
    "Entries": [
        {"Id": "offered"},
        {"Id": "plugin", "RequiresExternalSoftware": true},
        {"Id": "no-market"}
    ],
    "Markets": [{"Id": "de", "CatalogIds": ["offered", "plugin"]}]
}"""


def test_the_refusal_is_recognised() -> None:
    assert OnlineCatalogHTTPError(_REFUSAL, 400).not_offered
    assert not OnlineCatalogHTTPError(
        "DownloadProduct: 400 Bad Request", 400
    ).not_offered
    assert not OnlineCatalogHTTPError(
        "DownloadProduct: 500 NotInAnyMarket", 500
    ).not_offered


def test_the_list_says_why_a_product_is_not_downloadable() -> None:
    items = {item.id: item for item in parse_catalog_items(_INDEX)}
    offered, plugin, no_market = items["offered"], items["plugin"], items["no-market"]
    assert _online_hint(offered) == ""
    assert _online_hint(plugin) == f"  {S.ONLINE_NOT_DOWNLOADABLE}"
    assert _online_hint(no_market) == f"  {S.ONLINE_NOT_OFFERED}"


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("refusal", [True, False])
def test_the_failed_download_explains_a_product_no_market_offers(
    monkeypatch: pytest.MonkeyPatch, refusal: bool
) -> None:
    panel: Any = CatalogPanel.__new__(CatalogPanel)
    panel._online_lock = panel_module.threading.Lock()
    panel._online_downloading = {"no-market": []}
    panel._download_error = None
    panel._download_failure = ""
    panel._open_download_error = False
    panel._kept_products = []

    def download(_item: str) -> None:
        raise OnlineCatalogHTTPError(
            _REFUSAL if refusal else "DownloadProduct: 403 Forbidden",
            400 if refusal else 403,
        )

    panel._download_online_item = download
    panel._download_item("no-market")

    shown: list[str] = []
    monkeypatch.setattr(panel_module.imgui, "text_wrapped", shown.append)
    # The answer of the server below it.
    monkeypatch.setattr(panel_module, "dimmed_text", lambda _text: None)
    monkeypatch.setattr(panel_module, "begin_dialog", lambda _title, **_: True)
    monkeypatch.setattr(panel_module, "dialog_buttons", lambda *_a: None)
    monkeypatch.setattr(panel_module, "end_dialog", lambda: None)
    imgui.new_frame()
    panel._render_download_error_modal()
    imgui.end_frame()

    expected = (
        S.ONLINE_NOT_OFFERED_HELP.format(
            menu=APP_S.MENU_FILE, command=APP_S.MENU_LOAD_PRODUCT
        )
        if refusal
        else S.ONLINE_NOT_DOWNLOADABLE
    )
    assert shown == [expected]


async def test_mcp_lists_the_reason_and_explains_the_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    items = parse_catalog_items(_INDEX)
    monkeypatch.setattr(ctx.api.catalog, "online_catalog_items", lambda _mid: items)

    def refuse(
        _ids: list[str], _languages: list[str] | None = None, **_: Any
    ) -> list[Any]:
        raise OnlineCatalogHTTPError(_REFUSAL, 400)

    monkeypatch.setattr(ctx.api.catalog, "download_online_products", refuse)
    async with Client(build_server(ctx)) as client:
        listed = await _data(client, "catalog_online_items", manufacturer_id=131)
        assert {i["id"]: i["download_block_reason"] for i in listed["items"]} == {
            "offered": "",
            "plugin": "requires external software",
            "no-market": "not offered in any market",
        }
        with pytest.raises(ToolError, match=r"NotInAnyMarket.*catalog_import_product"):
            await client.call_tool(
                "catalog_download_online_products", {"catalog_item_ids": ["no-market"]}
            )
