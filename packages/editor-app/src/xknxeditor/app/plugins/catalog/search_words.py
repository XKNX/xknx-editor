"""How the catalogs are searched: the words of a search, each of which a product has to have."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknxeditor.app.device_info import application_version_text

if TYPE_CHECKING:
    from collections.abc import Iterable

    from xknxeditor.catalog import ProductSummary


def squash(text: str) -> str:
    """Lower-case and drop all whitespace, so a query matches regardless of spacing around a
    separator: ``TXA207C-a2`` then finds the catalogue's ``TXA207C - a2``, and ``TXA 207C`` finds
    ``TXA207C``."""
    return "".join(text.lower().split())


def search_words(query: str) -> list[str]:
    """The words of ``query``, to look for in texts from :func:`squash`."""
    return query.lower().split()


def product_search_text(product: ProductSummary) -> str:
    """What the words of a search are looked for in for a product of the local catalog: its name
    as shown and its main name, order number, version and manufacturer, written as they are listed
    ("(AKD-0424)", "V1.2").
    A character no word has stands between them, so none is found across two of them."""
    order, version = product.order_number, product.application_version
    main = product.main_name if product.main_name != product.name else None
    return squash(
        f"{product.name or product.product_ref_id}\0"
        f"{main or ''}\0"
        f"{f'({order})' if order else ''}\0"
        f"{'' if version is None else f'V{application_version_text(version)}'}\0"
        f"{product.manufacturer_name or product.manufacturer_id}"
    )


def having_words[T](searched: Iterable[tuple[str, T]], query: str) -> list[T]:
    """What has every word of ``query`` in its search text, of pairs of the text and the thing."""
    left = list(searched)
    for word in search_words(query):
        left = [pair for pair in left if word in pair[0]]
    return [thing for _, thing in left]
