"""What the Online tab shows while browsing and searching the catalog."""

from __future__ import annotations

from threading import Thread

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from xknxeditor.app.plugins.catalog.online_catalog import (
    OnlineCatalogError,
    OnlineCatalogItem,
    OnlineManufacturer,
)

from .local_rows_support import context as context
from .online_rows import _rows

pytestmark = pytest.mark.usefixtures("context")


def test_fetch_again_retries_a_failed_manufacturer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[int] = []

    def fetch(mid: int) -> list[OnlineCatalogItem]:
        attempts.append(mid)
        if mid == 2:
            return []
        if mid == 3:
            return [OnlineCatalogItem("switch", "Switch", "B2", True)]
        if attempts.count(mid) == 1:
            raise OnlineCatalogError("offline")
        return [OnlineCatalogItem("relay", "Relay", "A1", True)]

    panel = CatalogPanel(
        get_products=lambda: [],
        on_select=lambda *_args: None,
        get_online_manufacturers=lambda: [
            OnlineManufacturer(131, "Maker"),
            OnlineManufacturer(2, "Empty"),
            OnlineManufacturer(3, "Ready"),
        ],
        on_online_refresh=lambda: None,
        fetch_online_items=fetch,
    )
    monkeypatch.setattr(Thread, "start", Thread.run)
    _rows(panel, monkeypatch)
    failed = _rows(panel, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(
            imgui, "button", lambda label, *_args: label == S.BTN_ONLINE_CATALOG
        )
        _rows(panel, monkeypatch)
    assert "Relay  (A1)" in _rows(panel, monkeypatch)
    assert sorted(attempts) == [2, 3, 131, 131]
    assert S.ONLINE_FAILED in failed
    assert failed.count(S.ONLINE_NO_PRODUCTS) == 1
    assert "Switch  (B2)" in failed
