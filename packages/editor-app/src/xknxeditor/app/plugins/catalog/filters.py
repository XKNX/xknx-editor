"""The online catalog's market and product language filters, kept in the catalog settings."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from xknxeditor.app.languages import PRODUCT_LANGUAGES, product_language
from xknxeditor.app.plugins.catalog.online_catalog import (
    in_language,
    in_market,
    market_for_region,
    matching_items,
    most_relevant_first,
    offered,
)
from xknxeditor.app.regional import os_region
from xknxeditor.app.settings import load_settings, save_settings

if TYPE_CHECKING:
    from xknxeditor.app.plugins.catalog.online_catalog import (
        OnlineCatalogClient,
        OnlineCatalogItem,
        OnlineMarket,
    )

_SETTINGS = "catalog"


@dataclass(frozen=True)
class HiddenProducts:
    """How many products the filters hide: only the market, only the language, or each of them."""

    market: int = 0
    language: int = 0
    both: int = 0

    def __bool__(self) -> bool:
        return bool(self.market or self.language or self.both)


class OnlineHits(NamedTuple):
    """The products a search found and the filters show, at most as many as asked for, with how
    many these are in all and how many more the filters hide."""

    items: list[OnlineCatalogItem]
    total: int
    hidden: HiddenProducts = HiddenProducts()


def _split(
    items: Iterable[OnlineCatalogItem], market: str | None, language: str | None
) -> tuple[list[OnlineCatalogItem], HiddenProducts]:
    """The ``items`` that ``market`` and ``language`` show, and how many they hide."""
    shown: list[OnlineCatalogItem] = []
    by_market = by_language = by_both = 0
    for item in items:
        if in_market(item, market):
            if in_language(item, language):
                shown.append(item)
            else:
                by_language += 1
        elif in_language(item, language):
            by_market += 1
        else:
            by_both += 1
    return shown, HiddenProducts(by_market, by_language, by_both)


def search_products(
    index: dict[int, list[OnlineCatalogItem]],
    query: str,
    limit: int | None,
    market: str | None,
    language: str | None,
) -> OnlineHits:
    """What :func:`~xknxeditor.app.plugins.catalog.online_catalog.search_index` finds that is
    offered in ``market`` and has texts in ``language`` (None for all), and what is hidden; at
    most ``limit`` products, or all of them without one."""
    shown, hidden = _split(matching_items(index, query), market, language)
    return OnlineHits(most_relevant_first(shown, query)[:limit], len(shown), hidden)


class OnlineFilters:
    def __init__(self, client: OnlineCatalogClient) -> None:
        self._client = client
        data = load_settings(_SETTINGS)
        market = data.get("market")
        # The chosen market's id, "" for all markets, None until one is chosen.
        self._market: str | None = market if isinstance(market, str) else None
        self._only_language = data.get("only_product_language") is True
        self._counts: tuple[object, tuple[int, int]] | None = None

    def markets(self) -> list[OnlineMarket] | None:
        """The markets of the product index; None when it does not list them."""
        return self._client.cached_markets()

    @property
    def market(self) -> str | None:
        """The id of the market shown, None for all. Until one is chosen, the market of the
        operating system's region when the catalog has one."""
        if self._market is not None:
            return self._market or None
        markets = self.markets()
        return market_for_region(markets, os_region()) if markets else None

    def set_market(self, market: str | None) -> None:
        self._market = market or ""
        self._save("market", self._market)

    @property
    def only_product_language(self) -> bool:
        """Whether only products with texts in the preferred product language are shown."""
        return self._only_language

    def set_only_product_language(self, only: bool) -> None:
        self._only_language = only
        self._save("only_product_language", only)

    def product_language_name(self) -> str:
        """The preferred product language's name in the current language."""
        code = product_language()
        return next(
            (lang.name() for lang in PRODUCT_LANGUAGES if lang.culture == code), code
        )

    def key(self) -> tuple[str | None, str | None]:
        """What the shown products depend on: the market and the language they need."""
        return self.market, product_language() if self._only_language else None

    def predicate(self) -> Callable[[OnlineCatalogItem], bool]:
        """Whether a product passes the filters as they are set now."""
        market, language = self.key()
        return lambda item: offered(item, market, language)

    def search(
        self,
        index: dict[int, list[OnlineCatalogItem]],
        query: str,
        limit: int | None,
        *,
        show_hidden: bool = False,
    ) -> OnlineHits:
        """The products of ``index`` found for ``query``; with ``show_hidden`` also those the
        filters hide, which stay set."""
        market, language = (None, None) if show_hidden else self.key()
        return search_products(index, query, limit, market, language)

    def hidden(self, items: Iterable[OnlineCatalogItem]) -> HiddenProducts:
        """How many of ``items`` the filters hide."""
        return _split(items, *self.key())[1]

    def counts(self) -> tuple[int, int] | None:
        """``(shown, total)`` products of the index with the filters on; None without an index."""
        index = self._client.cached_index()
        if not index:
            return None
        cache_key = (self.key(), id(index))
        if self._counts is None or self._counts[0] != cache_key:
            items = [item for items in index.values() for item in items]
            keep = self.predicate()
            shown = sum(1 for item in items if keep(item))
            self._counts = (cache_key, (shown, len(items)))
        return self._counts[1]

    @staticmethod
    def _save(key: str, value: str | bool) -> None:
        """Only the filter changed: another editor may have changed the other one."""
        data = load_settings(_SETTINGS)
        data[key] = value
        save_settings(_SETTINGS, data)
