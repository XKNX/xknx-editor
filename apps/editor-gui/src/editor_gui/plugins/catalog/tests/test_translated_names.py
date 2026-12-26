"""The local catalog shows, sorts and finds a product under its name in the product language, as the
project names the device added from it, and finds it under its main name too."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui.languages import set_product_language
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.catalog.search_words import having_words, product_search_text
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from xknxeditor.catalog import ProductSummary

from .test_delete_product import _fixture

# Drives the panel's own state in place of typing and clicking.
# pyright: reportPrivateUsage=false

_PRODUCT = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A_P-5192.2000"
_MAIN = "Button interface, 2-gang Komfort"
_GERMAN = "Tasterschnittstelle 2fach"


def product_file() -> bytes:
    """The test product with a German translation, which the original has not."""
    german = (
        '<Language Identifier="de-DE"><TranslationUnit RefId="x">'
        f'<TranslationElement RefId="{_PRODUCT}">'
        f'<Translation AttributeName="Text" Text="{_GERMAN}" />'
        "</TranslationElement></TranslationUnit></Language></Languages>"
    ).encode()
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(_fixture()) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                data = data.replace(b"</Languages>", german)
            out.writestr(name, data)
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def german() -> Iterator[None]:
    set_product_language("de-DE")
    yield
    set_product_language(None)


@pytest.fixture
def catalog(tmp_path: Path) -> CatalogService:
    service = CatalogService(tmp_path / "c.xknxcatalog")
    service.import_knxprod_data(product_file())
    return service


def _names(products: list[ProductSummary]) -> list[tuple[str | None, str | None]]:
    return [(p.name, p.main_name) for p in products]


def test_the_list_follows_the_product_language(catalog: CatalogService) -> None:
    products = catalog.get_products()
    assert _names(products) == [(_GERMAN, _MAIN)]
    # The window sorts again only for a new list.
    assert catalog.get_products() is products
    found = catalog.find_product(_PRODUCT)
    assert found is products[0]

    set_product_language("fr-FR")
    assert _names(catalog.get_products()) == [(_MAIN, _MAIN)]
    found = catalog.find_product(_PRODUCT)
    assert found is not None and found.name == _MAIN
    set_product_language("de-DE")
    assert _names(catalog.get_products()) == [(_GERMAN, _MAIN)]


def test_a_device_is_named_as_the_list_shows_it(catalog: CatalogService) -> None:
    (product,) = catalog.get_products()
    for language, name in (("de-DE", _GERMAN), ("fr-FR", _MAIN), ("en-US", _MAIN)):
        set_product_language(language)
        assert catalog.product_name(product) == name
        assert catalog.get_products()[0].name == name


def test_an_import_lists_the_names_shown(tmp_path: Path) -> None:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    imported = catalog.import_product_source_contents(product_file(), b"")
    assert _names(imported.products) == [(_GERMAN, _MAIN)]
    assert _names(catalog.import_knxprod_data(product_file())) == []
    catalog.delete_product(_PRODUCT)
    assert _names(catalog.import_knxprod_data(product_file())) == [(_GERMAN, _MAIN)]

    app = cast(Any, SimpleNamespace(_catalog_service=catalog))
    (row,) = KnxGuiApp._product_import_rows(app, imported.products, imported.new)
    assert row.product == _GERMAN


def test_an_older_catalog_shows_the_names_from_the_start(tmp_path: Path) -> None:
    path = tmp_path / "c.xknxcatalog"
    CatalogService(path).import_knxprod_data(product_file())
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE translated_names")
        db.execute("DELETE FROM catalog_markers")
    assert _names(CatalogService(path).get_products()) == [(_GERMAN, _MAIN)]


def test_the_search_finds_both_names(catalog: CatalogService) -> None:
    searched = [(product_search_text(p), p.name) for p in catalog.get_products()]
    for query in ("tasterschnitt", "button interface", "gira 2fach", "5192 button"):
        assert having_words(searched, query) == [_GERMAN]
    assert having_words(searched, "bouton") == []


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io_ = imgui.get_io()
    io_.set_ini_filename("")
    io_.display_size = imgui.ImVec2(1000, 800)
    io_.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
def test_the_window_shows_and_sorts_by_the_name_in_the_product_language(
    catalog: CatalogService, monkeypatch: pytest.MonkeyPatch
) -> None:
    def other(name: str) -> ProductSummary:
        return ProductSummary(
            product_ref_id=f"P-{name}",
            hardware2program_ref_id=f"H-{name}",
            name=name,
            order_number=None,
            application_id=None,
            manufacturer_id="M-0008",
            manufacturer_name="GIRA Giersiepen",
            main_name=name,
        )

    # Between the two names, by either.
    others = [other("Heating actuator"), other("Zone")]
    panel = CatalogPanel(
        get_products=lambda: listed,
        on_select=lambda *_args: None,
        delete_product=lambda _product: None,
        plan_delete_product=lambda _product: 0,
    )
    rows: list[str] = []
    texts: list[str] = []
    tree_node, wrapped = panel_module.tree_node, imgui.text_wrapped

    def record(label: str, flags: int = 0) -> bool:
        rows.append(label.split("##")[0].split("  (")[0])
        if not flags & imgui.TreeNodeFlags_.leaf:
            imgui.set_next_item_open(True)
        return tree_node(label, flags)

    def record_text(text: str) -> None:
        texts.append(text)
        wrapped(text)

    monkeypatch.setattr(panel_module, "tree_node", record)
    monkeypatch.setattr(imgui, "text_wrapped", record_text)

    def frame() -> list[str]:
        for _ in range(3):
            rows.clear()
            texts.clear()
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(700, 700))
            imgui.begin("Catalog")
            panel._render_local_catalog()
            panel._render_delete_modal()
            imgui.end()
            imgui.end_frame()
        return list(rows)

    listed = [*catalog.get_products(), *others]
    assert frame()[1:] == ["Heating actuator", _GERMAN, "Zone"]
    set_product_language("en-US")
    listed = [*catalog.get_products(), *others]
    assert frame()[1:] == [_MAIN, "Heating actuator", "Zone"]

    # The details of the selected product, and the question before it is deleted.
    set_product_language("de-DE")
    panel._selected_product = listed[0]
    listed = [*catalog.get_products(), *others]
    frame()
    assert panel._selected_product is listed[0]
    panel._request_delete(listed[0])
    frame()
    assert _GERMAN in texts and _MAIN not in texts
