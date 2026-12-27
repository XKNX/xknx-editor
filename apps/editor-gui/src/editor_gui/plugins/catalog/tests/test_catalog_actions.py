"""Catalog actions on a project that uses the selected product."""

from __future__ import annotations

from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import panel as panel_module
from xknxeditor.app import running_tasks
from xknxeditor.app.plugins.base.api import API_VERSION, PluginAPI
from xknxeditor.app.plugins.catalog import online_catalog
from xknxeditor.app.plugins.catalog.messages import S as M
from xknxeditor.app.plugins.catalog.online_catalog import (
    OnlineCatalogClient,
    OnlineCatalogItem,
)
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _fixture,
    _project_with_device,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

from .local_rows_support import context as context
from .online_rows import _rows

# Open the selected product's confirmation as its context menu does.
# pyright: reportPrivateUsage=false


class _InlineThread(Thread):
    def start(self) -> None:
        self.run()


@pytest.fixture
def downloaded(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Serve the button archive offline and record the requested online items."""
    requested: list[str] = []

    def download(
        _client: OnlineCatalogClient, ids: list[str], _languages: list[str]
    ) -> bytes:
        requested.extend(ids)
        return _fixture().read_bytes()

    monkeypatch.setattr(OnlineCatalogClient, "download_product", download)
    return requested


@pytest.mark.usefixtures("context")
def test_confirm_delete_and_fetch_missing_application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, downloaded: list[str]
) -> None:
    catalog, project, ref = _project_with_device(tmp_path)
    (product,) = catalog.get_products()
    messages: list[str] = []
    plugin = CatalogPlugin(
        PluginAPI(
            API_VERSION,
            project,
            catalog,
            ConnectionService(),
            LogService(),
            notify=messages.append,
        )
    )
    shown: list[str] = []
    for module in (panel_module, running_tasks):
        monkeypatch.setattr(module, "threading", SimpleNamespace(Thread=_InlineThread))
    monkeypatch.setattr(imgui, "text_wrapped", shown.append)

    def frame() -> None:
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(900, 700))
        imgui.begin("Catalog")
        plugin.panels[0].render()
        imgui.end()
        imgui.end_frame()

    def confirm(choice: int) -> None:
        plugin._panel._request_delete(product)
        monkeypatch.setattr(panel_module, "dialog_buttons", lambda *_args: choice)
        frame()

    try:
        confirm(1)
        assert S.DELETE_AFFECTED(1).format(count=1) in shown
        assert (product.name or ref) in shown
        assert catalog.get_products() == [product]
        assert len(project.devices) == 1
        assert messages == []

        confirm(0)
        assert catalog.get_products() == []
        assert messages == [M.DELETE_OK.format(name=product.name or ref)]
        program = product.hardware2program_ref_id
        assert project.missing_program_refs() == [program]

        def items(_client: OnlineCatalogClient, mid: int) -> list[OnlineCatalogItem]:
            if mid != 8:
                return []
            return [
                OnlineCatalogItem(f"{program}_CI-1", "Gated", "", False),
                OnlineCatalogItem(f"{program}_CI-2", "Available", "", True),
            ]

        monkeypatch.setattr(OnlineCatalogClient, "catalog_items", items)
        monkeypatch.setattr(
            imgui,
            "button",
            lambda label, *_args: label == S.MISSING_APPS_FETCH(1).format(count=1),
        )
        frame()
        assert downloaded == [f"{program}_CI-2"]
        assert project.missing_program_refs() == []
        assert len(project.devices) == 1
    finally:
        project.close()


@pytest.mark.usefixtures("context")
def test_refresh_updates_the_current_search_and_double_click_imports_without_a_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, downloaded: list[str]
) -> None:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    project = ProjectService(catalog)
    plugin = CatalogPlugin(
        PluginAPI(API_VERSION, project, catalog, ConnectionService(), LogService())
    )
    for module in (panel_module, running_tasks):
        monkeypatch.setattr(module, "threading", SimpleNamespace(Thread=_InlineThread))

    def get(url: str) -> bytes:
        if url.endswith("/Manufacturers"):
            return b"<ids><unsignedShort>8</unsignedShort></ids>"
        if url.endswith("/Index/8"):
            return b'{"ManufacturerId":8,"Entries":[{"Id":"button","CatalogItemName":"Button","OrderNumber":"5192 00"}]}'
        return b'<KNX><Manufacturer KnxManufacturerId="8" Name="Gira"/></KNX>'

    monkeypatch.setattr(online_catalog, "_http_get", get)
    assert S.ONLINE_SEARCH_BUILD_HINT in _rows(plugin._panel, monkeypatch, "5192")
    with monkeypatch.context() as patch:
        patch.setattr(
            imgui, "button", lambda label, *_args: label == S.BTN_ONLINE_CATALOG
        )
        _rows(plugin._panel, monkeypatch, "5192")
    assert "Button  (5192 00)" in _rows(plugin._panel, monkeypatch, "5192")
    assert catalog.get_products() == []

    monkeypatch.setattr(imgui, "is_item_clicked", lambda *_args: True)
    monkeypatch.setattr(imgui, "is_mouse_double_clicked", lambda _button: True)
    _rows(plugin._panel, monkeypatch, "5192")
    plugin.poll()
    assert downloaded == ["button"]
    assert len(catalog.get_products()) == 1
    assert not project.is_open
