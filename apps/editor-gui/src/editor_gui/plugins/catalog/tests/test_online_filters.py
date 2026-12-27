"""What the Online tab shows while browsing and searching the catalog."""

from __future__ import annotations

from pathlib import Path

import pytest

from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from xknxeditor.app.plugins.catalog import filters as filters_module
from xknxeditor.app.plugins.catalog.filters import OnlineFilters
from xknxeditor.app.plugins.catalog.online_catalog import (
    OnlineCatalogClient,
    OnlineCatalogItem,
    OnlineMarket,
    search_index,
)

from .local_rows_support import context as context
from .online_rows import _rows

pytestmark = pytest.mark.usefixtures("context")


def test_market_and_language_changes_update_the_same_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = OnlineCatalogClient(tmp_path)
    index = {
        7: [
            OnlineCatalogItem(
                "1", "Relay A", "1", True, markets=("DE",), languages=("de-DE",)
            ),
            OnlineCatalogItem(
                "2", "Relay B", "2", True, markets=("AT",), languages=("de-DE",)
            ),
            OnlineCatalogItem(
                "3", "Relay C", "3", True, markets=("AT",), languages=("fr-FR",)
            ),
        ]
    }
    monkeypatch.setattr(client, "cached_index", lambda: index)
    monkeypatch.setattr(
        client,
        "cached_markets",
        lambda: [OnlineMarket("DE", "Germany"), OnlineMarket("AT", "Austria")],
    )
    monkeypatch.setattr(filters_module, "load_settings", lambda _name: {"market": "DE"})
    monkeypatch.setattr(filters_module, "save_settings", lambda *_args: None)
    monkeypatch.setattr(filters_module, "product_language", lambda: "fr-FR")
    filters = OnlineFilters(client)
    panel = CatalogPanel(
        get_products=lambda: [],
        on_select=lambda *_args: None,
        online_filters=filters,
        search_online_products=lambda query, limit: search_index(
            index, query, limit, filters.predicate()
        ),
    )

    def results() -> list[str]:
        rows = _rows(panel, monkeypatch, "RELAY")
        return [row for row in rows if row.startswith("Relay")]

    assert results() == ["Relay A  (1)"]
    with monkeypatch.context() as patch:
        patch.setattr(panel_module, "combo", lambda *_args: (True, 2))
        assert results() == ["Relay B  (2)", "Relay C  (3)"]
    monkeypatch.setattr(
        panel_module, "checkbox", lambda *_args, **_kwargs: (True, True)
    )
    assert results() == ["Relay C  (3)"]
