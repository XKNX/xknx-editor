"""The search of the local catalog: every word has to be in the name, the order number, the version
or the manufacturer of a product, as in the online catalog beside it."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.online_catalog import OnlineCatalogItem, search_index
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from xknxeditor.catalog import ProductSummary

# Drives the panel's own state in place of typing.
# pyright: reportPrivateUsage=false


def product(
    ref: str,
    manufacturer: str | None,
    name: str | None,
    order_number: str | None,
    version: int | None = 0x10,
) -> ProductSummary:
    return ProductSummary(
        product_ref_id=ref,
        hardware2program_ref_id=f"H-{ref}",
        name=name,
        order_number=order_number,
        application_id=None,
        manufacturer_id=f"M-{manufacturer or 'none'}",
        manufacturer_name=manufacturer,
        application_version=version,
    )


PRODUCTS = [
    product("P-1", "MDT technologies", "Dimming Controller 4-fold", "AKD-0424R.02"),
    product("P-2", "MDT technologies", "Switch Actuator 8-fold", "AKS-0816.03", 0x21),
    product("P-3", "Hager Electro", "Output module 4-fold", "TXA207C - a2"),
    product("P-4", "Berker", "Push\nbutton", "8014 01 60", 0x12),
    product("P-5", "Siemens", "Actuator", None),
    product("P-6", None, None, "5WG1 670", None),
]


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.fixture
def panel(context: None) -> CatalogPanel:
    return CatalogPanel(get_products=lambda: PRODUCTS, on_select=lambda *_args: None)


def _found(panel: CatalogPanel, search: str) -> set[str]:
    """The products the window lists for ``search``."""
    panel._search = search
    imgui.new_frame()
    imgui.begin("Catalog")
    panel._render_local_catalog()
    imgui.end()
    imgui.end_frame()
    hits = panel._local_hits
    assert hits is not None
    return {found.product_ref_id for _, found in hits[2].rows}


def _found_online(search: str) -> set[str]:
    """The same products in the online catalog."""
    items = [
        OnlineCatalogItem(
            id=p.product_ref_id,
            name=p.name or "",
            order_number=p.order_number or "",
            downloadable=True,
            manufacturer_name=p.manufacturer_name or "",
            application_version=p.application_version,
        )
        for p in PRODUCTS
    ]
    return {item.id for item in search_index({1: items}, search)[0]}


@pytest.mark.parametrize(
    ("search", "refs"),
    [
        ("MDT AKD", {"P-1"}),
        ("akd mdt", {"P-1"}),
        ("fold controller  MDT", {"P-1"}),
        ("mdt", {"P-1", "P-2"}),
        ("actuator", {"P-2", "P-5"}),
        ("mdt 4-fold", {"P-1"}),
        # An order number, with and without its spaces.
        ("TXA207C - a2", {"P-3"}),
        ("TXA207C-a2", {"P-3"}),
        ("txa 207c", {"P-3"}),
        ("80140160", {"P-4"}),
        ("8014 01 60", {"P-4"}),
        ("berker 801401", {"P-4"}),
        ("5wg1670", {"P-6"}),
        # One of the words does not match.
        ("mdt akd berker", set[str]()),
        ("hager akd", set[str]()),
        # No word goes across two of the texts.
        ("actuatorv1.0", set[str]()),
    ],
)
def test_the_same_words_find_a_product_in_both_catalogs(
    panel: CatalogPanel, search: str, refs: set[str]
) -> None:
    assert _found(panel, search) == refs
    assert _found_online(search) == refs


@pytest.mark.parametrize(
    ("search", "refs"),
    [("mdt v2.1", {"P-2"}), ("1.2 push", {"P-4"}), ("mdt v1.2", set[str]())],
)
def test_the_version_is_one_of_the_words(
    panel: CatalogPanel, search: str, refs: set[str]
) -> None:
    assert _found(panel, search) == refs


def test_every_part_of_what_is_shown_finds_its_product() -> None:
    """What was found when the search was looked for in one piece."""
    manufacturers = panel_module._by_manufacturer(PRODUCTS)
    for searched in PRODUCTS:
        manufacturer = searched.manufacturer_name or searched.manufacturer_id
        for shown in (panel_module._label(searched), manufacturer):
            for start in range(len(shown)):
                for end in range(start + 1, len(shown) + 1):
                    part = shown[start:end].strip()
                    found = panel_module._matching(manufacturers, part.lower())
                    assert searched in [row for _, row in found.rows], part


def test_a_product_imported_while_searching_is_found(panel: CatalogPanel) -> None:
    assert _found(panel, "mdt dali") == set()
    new = product("P-7", "MDT technologies", "DALI Control", "SCN-DALI64")
    panel._get_products = lambda: products
    products = [*PRODUCTS, new]
    assert _found(panel, "mdt dali") == {"P-7"}
