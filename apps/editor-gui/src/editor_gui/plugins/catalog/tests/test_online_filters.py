"""What the Online tab shows while browsing and searching the catalog."""

from __future__ import annotations

from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from xknxeditor.app.plugins.catalog import filters as filters_module
from xknxeditor.app.plugins.catalog.filters import OnlineFilters
from xknxeditor.app.plugins.catalog.online_catalog import (
    OnlineCatalogClient,
    OnlineCatalogItem,
    OnlineIndexStatus,
    OnlineManufacturer,
    OnlineMarket,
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
    monkeypatch.setattr(
        filters_module, "change_settings", lambda *_args, **_values: None
    )
    monkeypatch.setattr(filters_module, "product_language", lambda: "fr-FR")
    filters = OnlineFilters(client)
    panel = CatalogPanel(
        get_products=lambda: [],
        on_select=lambda *_args: None,
        online_filters=filters,
        search_online_products=lambda query, limit, show_hidden: filters.search(
            index, query, limit, show_hidden=show_hidden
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


def test_no_filter_before_the_catalog_was_fetched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = OnlineIndexStatus(0, 0, None)
    options: list[str] = []

    def checkbox(label: str, value: bool, **_kwargs: object) -> tuple[bool, bool]:
        options.append(label)
        return False, value

    monkeypatch.setattr(panel_module, "checkbox", checkbox)
    monkeypatch.setattr(filters_module, "load_settings", lambda _name: {})
    panel = CatalogPanel(
        get_products=lambda: [],
        on_select=lambda *_args: None,
        online_filters=OnlineFilters(OnlineCatalogClient(tmp_path)),
        get_online_index_status=lambda: status,
        build_online_index=lambda *_args: None,
    )
    texts: list[str] = []
    monkeypatch.setattr(panel_module.imgui, "text_wrapped", texts.append)
    _rows(panel, monkeypatch)
    assert options == []
    assert S.ONLINE_INDEX_NONE in texts

    status = OnlineIndexStatus(3, 12, "2026-12-27T07:00:00")
    texts.clear()
    _rows(panel, monkeypatch)
    assert S.ONLINE_INDEX_NONE not in texts
    assert len(options) == 1


_MARKET = S.ONLINE_HIDDEN_BY_MARKET
_LANGUAGE = S.ONLINE_HIDDEN_BY_LANGUAGE
_BOTH = S.ONLINE_HIDDEN_BY_BOTH


class _Filtered:
    """The Online tab with a made-up catalog, for Germany and, if wanted, in French only."""

    def __init__(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, language: bool = False
    ) -> None:
        def item(i: str, name: str, market: str, text: str, mfr: int = 1) -> Any:
            return OnlineCatalogItem(
                i, name, i, True, mfr, markets=(market,), languages=(text,)
            )

        self.index = {
            1: [item("1", "Relay A", "DE", "fr"), item("2", "Relay B", "AT", "fr")],
            2: [
                item("3", "Dimmer A", "AT", "fr", 2),
                item("4", "Dimmer B", "DE", "de", 2),
                item("5", "Dimmer C", "AT", "de", 2),
                item("6", "Dimmer D", "AT", "de", 2),
            ],
            3: [],
        }
        self._monkeypatch = monkeypatch
        client = OnlineCatalogClient(tmp_path)
        monkeypatch.setattr(client, "cached_index", lambda: self.index)
        markets = [OnlineMarket("DE", "Germany"), OnlineMarket("AT", "Austria")]
        monkeypatch.setattr(client, "cached_markets", lambda: markets)
        stored = {"market": "DE", "only_product_language": language}
        monkeypatch.setattr(filters_module, "load_settings", lambda _name: stored)
        self.saved: list[object] = []
        monkeypatch.setattr(
            filters_module,
            "change_settings",
            lambda _name, **values: self.saved.append(values),
        )
        monkeypatch.setattr(filters_module, "product_language", lambda: "fr-FR")
        monkeypatch.setattr(Thread, "start", Thread.run)
        self.filters = OnlineFilters(client)
        self._panel = CatalogPanel(
            get_products=lambda: [],
            on_select=lambda *_args: None,
            get_online_manufacturers=lambda: [
                OnlineManufacturer(1, "Relays"),
                OnlineManufacturer(2, "Dimmers"),
                OnlineManufacturer(3, "Without"),
            ],
            fetch_online_items=lambda manufacturer: self.index[manufacturer],
            online_filters=self.filters,
            search_online_products=lambda query, limit, show_hidden: (
                self.filters.search(self.index, query, limit, show_hidden=show_hidden)
            ),
        )

    def rows(self, search: str = "") -> list[str]:
        """What is listed below the filters."""
        rows = _rows(self._panel, self._monkeypatch, search)
        return [row for row in rows if " of 6 " not in row]

    def show_hidden(self, search: str = "") -> int:
        """Click "Show Hidden Products"; how many of these buttons there are."""
        clicked: list[str] = []

        def click(label: str) -> bool:
            if label.startswith(S.ONLINE_SHOW_HIDDEN):
                clicked.append(label)
                return True
            return False

        with self._monkeypatch.context() as patch:
            patch.setattr(imgui, "button", click)
            self.rows(search)
        return len(clicked)


def test_a_search_tells_the_hidden_hits_and_shows_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = _Filtered(tmp_path, monkeypatch)
    matches = S.ONLINE_MATCH_COUNT
    assert tab.rows("relay") == [
        matches(1).format(count=1),
        _MARKET(1).format(count=1),
        "Relay A  (1)",
    ]
    assert tab.rows("dimmer a") == [_MARKET(1).format(count=1)]
    assert tab.rows("nothing") == [S.ONLINE_NOTHING_FOUND]
    assert tab.show_hidden("nothing") == 0

    assert tab.show_hidden("relay") == 1
    both = [matches(2).format(count=2), "Relay A  (1)", "Relay B  (2)"]
    assert tab.rows("relay") == both
    # Typing on keeps them; neither filter was changed.
    assert tab.rows("relay b") == [matches(1).format(count=1), "Relay B  (2)"]
    assert (tab.filters.market, tab.saved) == ("DE", [])

    # Another search begins with the filters again.
    tab.rows("")
    assert len(tab.rows("relay")) == 3
    # So does a changed filter.
    tab.show_hidden("relay")
    tab.filters.set_market("AT")
    assert _MARKET(1).format(count=1) in tab.rows("relay")


def test_each_filter_is_told_with_what_it_hides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = _Filtered(tmp_path, monkeypatch, language=True)
    hidden = [
        _MARKET(1).format(count=1),
        _LANGUAGE(1).format(count=1),
        _BOTH(2).format(count=2),
    ]
    assert tab.rows("dimmer") == hidden
    assert tab.show_hidden("dimmer") == 1
    assert len(tab.rows("dimmer")) == 5
    tab.filters.set_market(None)
    assert _LANGUAGE(3).format(count=3) in tab.rows("dimmer")


def test_a_manufacturer_whose_products_are_all_hidden_shows_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tab = _Filtered(tmp_path, monkeypatch, language=True)
    tab.rows()
    names = ["Dimmers  (M-0002)", "Relays  (M-0001)", "Without  (M-0003)"]
    hidden = [
        _MARKET(1).format(count=1),
        _LANGUAGE(1).format(count=1),
        _BOTH(2).format(count=2),
    ]
    rest = [names[1], "Relay A  (1)", names[2], S.ONLINE_NO_PRODUCTS]
    assert tab.rows() == [names[0], *hidden, *rest]
    assert tab.show_hidden() == 1
    dimmers = [f"Dimmer {n}  ({i})" for i, n in enumerate("ABCD", 3)]
    assert tab.rows() == [names[0], *dimmers, *rest]
    assert tab.saved == []
    tab.filters.set_only_product_language(False)
    assert tab.rows()[1] == "Dimmer B  (4)"
