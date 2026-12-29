"""What the Online tab shows while browsing and searching the catalog."""

from __future__ import annotations

from dataclasses import replace

import pytest

from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from xknxeditor.app.plugins.catalog.filters import search_products
from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogItem

from .local_rows_support import _product
from .local_rows_support import context as context
from .online_rows import _rows

pytestmark = pytest.mark.usefixtures("context")


@pytest.mark.parametrize("mid", [131, 0])
def test_import_mark_distinguishes_manufacturers_and_versions(
    monkeypatch: pytest.MonkeyPatch,
    mid: int,
) -> None:
    local = [replace(_product(1), manufacturer_id="M-0083")]
    item = OnlineCatalogItem(
        "M-0083_H-1_CI-1",
        "Relay",
        "a001",
        True,
        manufacturer_id=mid,
        application_version=0x10,
    )
    other = replace(item, id="M-0002_H-2_CI-1", manufacturer_id=2, name="Switch")
    newer = replace(item, id="M-0083_H-1_CI-2", application_version=0x11)
    index = {131: [item, newer], 2: [other]}
    panel = CatalogPanel(
        get_products=lambda: local,
        on_select=lambda *_args: None,
        search_online_products=lambda query, limit, _show_hidden: search_products(
            index, query, limit, None, None
        ),
    )
    rows = _rows(panel, monkeypatch, " A001 ")
    assert len(rows) == 4
    assert [row for row in rows if S.ONLINE_ALREADY_IMPORTED in row] == [
        f"Relay  (a001)  V1.0  {S.ONLINE_ALREADY_IMPORTED}"
    ]
